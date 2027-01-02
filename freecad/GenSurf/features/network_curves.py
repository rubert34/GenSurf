"""The curves of a Network: where they cross, which of them run the same
way, and in what order.

The curves are picked in any order. Two that cross belong to different
families; one family is called along, the other across, and "along" is the
one with the curve that was picked first. A point can take the place of the
first or last curve of a family: all curves of the other one end there, and
the surface has three sides.

Everything here works on positions: 2.5 is half-way the third piece of a
curve. Crossings are the nearest places of two curves, found from points
along both and then refined, so that curves that miss each other by a
little have them too.
"""

from collections import namedtuple

import numpy as np

from ..words import Words
from .base import GenSurfError
from .loft_frame import array, unit
from .loft_sections import AT_TANGENT, Section, split_at_breaks
from .moves import length_text

ALONG, ACROSS = "Along", "Across"
SLOT = "Curves"
_MOST_GAP = 1 / 50    # of the size: a larger gap could be anything
_FEW, _MANY = 64, 200   # points along a curve to start the search from
_TRIES = 12           # of the nearest pairs of those points
_TOUCH = 0.1          # of the distance between two curves: they meet
_NEAR = 0.05          # of the size: curves this close may be meant to cross


class Crossing(namedtuple("Crossing", "gap p q a b")):
    """Two curves at their nearest: the positions p and q, the points a and
    b on the first and the second."""

    def turned(self):
        return Crossing(self.gap, self.q, self.p, self.b, self.a)


class Strand:
    """A picked curve (a Section), or a picked point."""

    def __init__(self, label, section=None, point=None):
        self.label, self.section = label, section
        self.point = None if point is None else array(point)
        self.name = label
        self.count = 0 if section is None else len(section.pieces)
        self.closed = section is not None and section.closed
        if section is None:
            self.places, self.points = np.zeros(1), self.point[None]
        else:
            self.places, self.points = self._walk()
        steps = np.linalg.norm(np.diff(self.points, axis=0), axis=1)
        self.step = float(steps.max()) if len(steps) else 0.0

    def _walk(self):
        """Places all along the curve, and the points there."""
        places = []
        for k, (curve, a, b) in enumerate(self.section.pieces):
            spans = 1
            if hasattr(curve, "getKnots"):
                low, high = min(a, b), max(a, b)
                spans += sum(low < t < high for t in curve.getKnots())
            n = min(max(_FEW // self.count, 2 * spans, 4), _MANY)
            places.append(k + np.arange(n) / n)
        places = np.append(np.concatenate(places), float(self.count))
        return places, np.array([self.at(p)[0] for p in places])

    def at(self, place):
        """(point, its derivative by the position)"""
        if self.section is None:
            return self.point, np.zeros(3)
        k = int(min(max(place, 0.0), self.count - 1e-12))
        curve, a, b = self.section.pieces[k]
        point, rate = curve.getD1(a + (b - a) * (place - k))[:2]
        return array(point), array(rate) * (b - a)

    def middle(self):
        """A point to put the name at, away from where others cross."""
        return self.points[int(0.43 * len(self.points))]

    def length_to(self, place):
        k = int(min(max(place, 0.0), self.count - 1e-12))
        curve, a, b = self.section.pieces[k]
        t = a + (b - a) * (place - k)
        return sum(self.section.lengths[:k]) + curve.length(
            min(a, t), max(a, t))

    def part(self, low, high):
        """The Section between two places."""
        pieces = []
        for k, (curve, a, b) in enumerate(self.section.pieces):
            first, last = max(low - k, 0.0), min(high - k, 1.0)
            if last - first > 1e-9:
                pieces.append((curve, a + (b - a) * first,
                               a + (b - a) * last))
        return Section(pieces, False, self.section.wire_edges)


# -- where two curves meet --------------------------------------------------


def _meet(one, two, p, q):
    """The nearest places to p and q, by Newton's method."""
    (a, da), (b, db) = one.at(p), two.at(q)
    rest = b - a
    gap = rest.dot(rest)
    for _step in range(60):
        down = da.dot(rest), -db.dot(rest)
        free = [n > 0 and not (x <= 0.0 and d < 0 or x >= n and d > 0)
                for n, x, d in ((one.count, p, down[0]),
                                (two.count, q, down[1]))]
        m = np.array([[da.dot(da), -da.dot(db)], [-da.dot(db), db.dot(db)]])
        move = np.zeros(2)
        if all(free):
            m += np.eye(2) * 1e-12 * np.trace(m)
            move = np.linalg.solve(m, down)
        elif free[0]:
            move[0] = down[0] / m[0, 0]
        elif free[1]:
            move[1] = down[1] / m[1, 1]
        move /= max(1.0, np.abs(move).max() / 0.25)
        for _half in range(12):
            new_p = min(max(p + move[0], 0.0), float(one.count))
            new_q = min(max(q + move[1], 0.0), float(two.count))
            (a2, da2), (b2, db2) = one.at(new_p), two.at(new_q)
            less = (b2 - a2).dot(b2 - a2)
            if less <= gap:
                break
            move /= 2.0
        else:
            break
        still = abs(new_p - p) + abs(new_q - q) < 1e-13
        p, q, a, da, b, db = new_p, new_q, a2, da2, b2, db2
        rest, gap = b - a, less
        if still:
            break
    return Crossing(float(np.sqrt(gap)), p, q, a, b)


def crossings(one, two, limit):
    """Where two curves come within limit of each other, the nearest
    first; or the one place where they are nearest."""
    middle = one.points[0]
    a, b = one.points - middle, two.points - middle
    away = np.sqrt(np.maximum((a * a).sum(axis=1)[:, None]
                              + (b * b).sum(axis=1) - 2 * a @ b.T, 0.0))
    low = away <= away.min() + 1e-12
    wide = np.pad(away, 1, constant_values=np.inf)
    valley = np.ones(away.shape, bool)
    n, m = away.shape
    for i in (0, 1, 2):
        for j in (0, 1, 2):
            valley &= away <= wide[i:i + n, j:j + m]
    low |= valley & (away <= limit + one.step + two.step)
    found = sorted(zip(away[low], *np.nonzero(low)))[:_TRIES]
    met = sorted((_meet(one, two, one.places[i], two.places[j])
                  for _gap, i, j in found), key=lambda c: c.gap)
    out = []    # the nearest first: a search can end at the end of a curve
    for c in met:
        if not any(np.linalg.norm(c.a - o.a) <= 2 * max(limit, o.gap)
                   + 1e-6 * (one.step + two.step) for o in out):
            out.append(c)
    return [c for c in out if c.gap <= limit] or out[:1]


# -- the two families -------------------------------------------------------


class Crossings:
    """All curves and where they meet: table[i][j] holds the crossings of
    strand i with strand j."""

    def __init__(self, strands, limit, scale=1.0):
        """limit: the largest gap; scale: how many of the units used here
        make a millimetre, for the messages."""
        self.strands, self.scale = strands, scale
        corners = np.concatenate([s.points for s in strands])
        self.size = float(np.linalg.norm(np.ptp(corners, axis=0)))
        self.limit = min(limit, self.size * _MOST_GAP)
        self.misses = []    # the crossings with too large a gap
        n = len(strands)
        self.table = [[None] * n for _ in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                met = crossings(strands[i], strands[j], self.limit)
                self.table[i][j] = met
                self.table[j][i] = [c.turned() for c in met]
        self._at_points()

    def text(self, length):
        """A length for a message, with small ones in full."""
        length /= self.scale
        if length < 1e-4:
            return "under 0.0001 mm"
        return length_text(length) if length >= 1 else \
            f"{length:.4f}".rstrip("0") + " mm"

    def _at_points(self):
        """Curves that meet in a picked point do not cross there."""
        for k, strand in enumerate(self.strands):
            if strand.section is not None:
                continue
            those = [i for i, row in enumerate(self.table[k])
                     if row and row[0].gap <= self.limit]
            for i in those:
                for j in those:
                    if i != j:
                        self.table[i][j] = [
                            c for c in self.table[i][j] if np.linalg.norm(
                                c.a - strand.point) > 3 * self.limit]

    def families(self):
        """(along, across): the numbers of the strands of each."""
        n = len(self.strands)
        cross = np.zeros((n, n))
        for i in range(n):
            for j in range(n):
                if i != j and self.table[i][j]:
                    gap = self.table[i][j][0].gap
                    cross[i, j] = 1.0 if gap <= self.limit else 0.5 * max(
                        0.0, 1 - gap / (_NEAR * self.size))
        best = None
        for seed in range(n):
            side = np.where(cross[seed] > 0, -1.0, 1.0)
            side[seed] = 1.0
            while True:
                pull = side * (cross @ side)   # above 0: better over there
                worst = int(pull.argmax())
                if pull[worst] <= 1e-9:
                    break
                side[worst] = -side[worst]
            score = -side @ cross @ side
            if best is None or score > best[0] + 1e-9:
                best = score, side
        side = best[1]
        first = next(i for i, s in enumerate(self.strands)
                     if s.section is not None)
        return [np.nonzero(side == side[first])[0].tolist(),
                np.nonzero(side != side[first])[0].tolist()]


class Family:
    """The curves that run one way, in order. walks: a Section each, from
    the first crossing to the last, or None for a point; shares[i][j]: how
    far along curve i the j-th one of the other family crosses it, as a
    share of its length; spots[i][j]: where that is."""

    def __init__(self, kind, strands):
        self.kind, self.strands = kind, strands
        self.walks, self.shares, self.spots = [], [], []
        self.unused = []    # the ends that stick out: lists of points
        self.closed = False

    def names(self):
        return [s.name for s in self.strands]


def _fail(key, message):
    raise GenSurfError(key, message, [SLOT])


def _stops_short(strand, place, rest):
    """Whether the curve ends at the place, and would go on along rest."""
    if strand.section is None or strand.closed:
        return False
    way = -1.0 if place <= 1e-9 else 1.0 if place >= strand.count - 1e-9 \
        else 0.0
    return way * unit(strand.at(place)[1]).dot(unit(rest)) > 0.7


def _named(strand):
    """Along 2 (Sketch.Edge3)"""
    return f"{strand.name} ({strand.label})" if strand.label else strand.name


class Grid:
    """The curves sorted into a grid. along and across: a Family each;
    gaps[i][j], angles[i][j]: of along curve i with across curve j."""

    def __init__(self, found):
        self.found = found
        self.strands = found.strands
        families = found.families()
        for members, kind in zip(families, (ALONG, ACROSS)):
            curves = [i for i in members
                      if self.strands[i].section is not None]
            for k, i in enumerate(members):
                self.strands[i].name = f"{kind} {k + 1}"
            if not curves:
                _fail("network-one-way", "these curves only run one way; a "
                      "network needs at least two curves each way that "
                      "cross each other. Loft joins curves that do not")
            if len(members) < 2:
                _fail("network-one-way", Words(
                    "only one curve runs {}, {}; a network needs at least "
                    "two each way",
                    kind.lower(), self.strands[members[0]].label))
        self._closed(families)
        self._complete(*families)
        self._order(families)
        self._cut(families)

    def _closed(self, families):
        """Which family goes round, if any."""
        self.round = None
        for k, members in enumerate(families):
            kinds = {self.strands[i].closed for i in members}
            if kinds == {True, False}:
                one, other = (next(
                    self.strands[i] for i in members
                    if self.strands[i].closed is closed)
                    for closed in (True, False))
                _fail("network-half-closed", Words(
                    "{} is closed and {} is not, though they run the same "
                    "way; either all of them or none can be",
                    _named(one), _named(other)))
            if kinds == {True}:
                if self.round is not None:
                    _fail("network-ring", "the curves are closed both ways; "
                          "Network can close one way only: split the curves "
                          "of one direction, and make two surfaces")
                self.round = k
        if self.round is not None:
            others = families[1 - self.round]
            if len(others) < 3:
                _fail("network-few", "a closed network needs at least 3 "
                      "curves across the closed ones, better 4. Loft with "
                      "rails works with fewer")
            if any(self.strands[i].section is None
                   for i in families[self.round]):
                _fail("network-cap", "a closed network cannot end in a "
                      "point; Revolve, or Fill, closes such an end")

    def _complete(self, along, across):
        """Every curve of one family has to cross every one of the other,
        once."""
        found, missing = self.found, []
        for i in along:
            for j in across:
                met = found.table[i][j]
                if not met or met[0].gap > found.limit:
                    missing.append((met[0].gap if met else np.inf, i, j))
        found.misses = [found.table[i][j][0] for _gap, i, j in missing
                        if found.table[i][j]]
        if missing:
            self._miss(*min(missing), len(missing))
        for i in along:
            for j in across:
                if len(found.table[i][j]) > 1:
                    _fail("network-twice", Words(
                        "{} and {} cross more than once; each pair may cross "
                        "only once",
                        _named(self.strands[i]), _named(self.strands[j])))

    def _miss(self, gap, i, j, count):
        found = self.found
        one, two = self.strands[i], self.strands[j]
        if not found.table[i][j]:
            _fail("network-point", Words(
                "{} and {} only meet in the picked point, where the surface "
                "ends",
                _named(one), _named(two)))
        met = found.table[i][j][0]
        more = Words(" {} more pairs miss each other too.", count - 1) \
            if count > 2 else " Another pair misses each other too." \
            if count == 2 else ""
        ends = [_stops_short(one, met.p, met.b - met.a),
                _stops_short(two, met.q, met.a - met.b)]
        if any(ends):
            short, other = (one, two) if ends[0] else (two, one)
            _fail("network-short", Words(
                "{} ends {} before {}. Extend it, or remove it.{}",
                _named(short), found.text(gap), _named(other), more))
        _fail("network-gap", Words(
            "{} and {} miss each other by {}. The limit is {}.{}",
            _named(one), _named(two), found.text(gap),
            found.text(found.limit), more))

    def _place(self, i, j):
        """Where strand j crosses strand i, as a share of its length."""
        strand = self.strands[i]
        at = self.found.table[i][j][0].p
        if (i, j) not in self._shares:
            self._shares[i, j] = strand.length_to(at) / strand.section.length
        return self._shares[i, j]

    def _order(self, families):
        """Sort each family as it crosses the other. The border that was
        picked first comes first."""
        self._shares = {}
        orders = []
        for k, members in enumerate(families):
            others = [i for i in families[1 - k]
                      if self.strands[i].section is not None]
            # a closed curve starts at the first of those that cross it
            start = min(members)
            base = others[0]
            if self.round == 1 - k:
                def key(j, i=base):
                    return (self._place(i, j) - self._place(i, start)) % 1.0
            else:
                def key(j, i=base):
                    return self._place(i, j)
            order = sorted(members, key=key)
            if self.round == 1 - k:
                if order[1] > order[-1]:
                    order = order[:1] + order[:0:-1]
            elif order[0] > order[-1]:
                order.reverse()
            orders.append(order)
        for members, kind in zip(orders, (ALONG, ACROSS)):
            for n, i in enumerate(members):
                self.strands[i].name = f"{kind} {n + 1}"
        self._turn = {}     # whether a curve is walked the other way
        for k, members in enumerate(orders):
            self._apart(members, orders[1 - k])
        for k, members in enumerate(orders):
            for i in orders[1 - k]:
                if self.strands[i].section is not None:
                    self._in_order(i, members, self.round == 1 - k)
        families[:] = orders

    def _apart(self, members, others):
        """Curves of one family must not cross inside the network."""
        for n, i in enumerate(members):
            for j in members[n + 1:]:
                if None in (self.strands[i].section,
                            self.strands[j].section):
                    continue
                # in a dense network they may run closer than the limit
                apart = np.mean([np.linalg.norm(
                    self.found.table[i][k][0].a - self.found.table[j][k][0].a)
                    for k in others])
                close = min(self.found.limit, _TOUCH * apart)
                for met in self.found.table[i][j]:
                    if met.gap <= close and all(
                            self._inside(a, x, others)
                            for a, x in ((i, met.p), (j, met.q))):
                        _fail("network-same-way", Words(
                            "{} and {} cross each other. Curves that run the "
                            "same way must not; for a surface with three "
                            "sides pick the point where they meet as well",
                            _named(self.strands[i]), _named(self.strands[j])))

    def _inside(self, i, place, others):
        at = [self.found.table[i][j][0].p for j in others]
        return self.strands[i].closed or \
            min(at) - 1e-9 <= place <= max(at) + 1e-9

    def _in_order(self, i, members, closed):
        """Curve i has to pass the members in their order, forwards or
        backwards."""
        at = np.array([self._place(i, j) for j in members])
        if closed:
            at = (at - at[0]) % 1.0
            back = (at[0] - at) % 1.0
            turned = at[1] > at[-1]
            at = back if turned else at
        else:
            turned = at[0] > at[-1]
            at = -at if turned else at
        wrong = np.nonzero(np.diff(at) <= 0)[0]
        if len(wrong):
            one, two = (self.strands[members[wrong[0] + n]] for n in (0, 1))
            _fail("network-tangled", Words(
                "the curves are tangled: {} and {} come in a different order "
                "on {}",
                _named(one), _named(two), _named(self.strands[i])))
        self._turn[i] = turned

    def _cut(self, families):
        """The curves from their first crossing to their last one."""
        out = []
        for k, members in enumerate(families):
            family = Family((ALONG, ACROSS)[k],
                            [self.strands[i] for i in members])
            family.closed = self.round == k
            others = families[1 - k]
            for i in members:
                strand = self.strands[i]
                met = [self.found.table[i][j][0] for j in others]
                family.spots.append(np.array([c.a for c in met]))
                if strand.section is None:
                    family.walks.append(None)
                    family.shares.append(None)
                    continue
                shares = np.array([self._place(i, j) for j in others])
                if family.closed:
                    section = strand.section.rotated(shares[0])
                    shares = (shares - shares[0]) % 1.0
                    if self._turn[i]:
                        shares = -shares % 1.0
                else:
                    low, high = min(c.p for c in met), max(c.p for c in met)
                    section = strand.part(low, high)
                    shares = np.abs(shares - shares[0]) * \
                        strand.section.length / section.length
                    shares[-1] = 1.0
                    self._ends(family, strand, low, high)
                if self._turn[i]:
                    section = section.reversed()
                self._smooth(strand, section, family.closed)
                family.walks.append(section)
                family.shares.append(shares)
            out.append(family)
        self.along, self.across = out
        self._measure(families)

    def _ends(self, family, strand, low, high):
        for keep in (strand.places < low, strand.places > high):
            points = strand.points[keep]
            edge = strand.at(low if keep[0] else high)[0]
            if len(points) and np.linalg.norm(
                    np.ptp(np.vstack((points, edge)), axis=0)) > \
                    2 * self.found.limit:
                family.unused.append(np.vstack(
                    (points, edge) if keep[0] else (edge, points)))

    def _smooth(self, strand, section, closed):
        """Corners are not for this tool."""
        split, joints = split_at_breaks(section, AT_TANGENT)
        spot = None
        if joints:
            curve, a, _b = split.pieces[joints[0]]
            spot = curve.value(a)
        elif closed:
            (c1, a1, b1), (c2, a2, b2) = split.pieces[-1], split.pieces[0]
            before = unit(array(c1.getD1(b1)[1])) * np.sign(b1 - a1)
            after = unit(array(c2.getD1(a2)[1])) * np.sign(b2 - a2)
            if before.dot(after) < np.cos(np.radians(0.5)):
                spot = c2.value(a2)
        if spot is not None:
            at = ", ".join(f"{x / self.found.scale:.2f}" for x in spot)
            _fail("network-corner", Words(
                "{} has a corner at ({}). A network needs smooth curves: "
                "round the corner, or make one surface on each side of it",
                _named(strand), at))

    def _measure(self, families):
        """Gaps and crossing angles, along by across."""
        table = self.found.table
        rows = [[table[i][j][0] for j in families[1]] for i in families[0]]
        self.gaps = np.array([[c.gap for c in row] for row in rows])
        self.angles = np.full(self.gaps.shape, 90.0)
        for n, row in enumerate(rows):
            for m, met in enumerate(row):
                a = self.along.strands[n].at(met.p)[1]
                b = self.across.strands[m].at(met.q)[1]
                if a.any() and b.any():
                    self.angles[n, m] = np.degrees(np.arccos(
                        min(abs(unit(a).dot(unit(b))), 1.0)))

    def worst(self, table):
        """(the largest number in the table, the names of its pair)"""
        n, m = np.unravel_index(int(np.argmax(table)), table.shape)
        return float(table[n, m]), _named(self.along.strands[n]), \
            _named(self.across.strands[m])
