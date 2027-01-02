"""Circles and lines in a plane that meet points and curves: all there are.

To meet is to pass through a point, or to touch a curve. Every curve is cut
into pieces that are close to an arc or a straight line. For those, what
touches them follows from a formula that misses nothing: with

    S = x² + y² - r²    of a circle around (x, y) with radius r,

touching an arc, a straight line or a point is one linear equation in S, x,
y and r, and so is a given radius or centre. Three of them leave a straight
line of (S, x, y, r), on which the definition of S picks two places. What
comes out is where Newton's method starts on the curves themselves, so the
result touches those, as exactly as numbers allow.

A line that touches is found the same way from its normal and its distance
to the origin.
"""

import heapq
import math

import numpy as np

import Part

_TURN = 0.3         # radians: most that a piece turns,
_STRAY = 0.03       # and most that its directions leave those of the arc
_MOST = (240, 240, 56)      # pieces of each curve, by how many there are
_BESIDE = 0.4       # of a piece: how far outside it a start may be
_LEAST, _LARGEST = 1e-9, 1e5    # radius, in sizes of what is picked
_END = 1e-7         # mm: a contact this far past an end is on it
_ALIKE = 1e-7       # of the size: results that are one


def left(way):
    """A quarter turn to the left."""
    return np.array((-way[1], way[0]))


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


class _Piece:
    """Part of a curve that is nearly an arc: its middle, the normal to the
    left there, curvature and length."""
    __slots__ = ("edge", "a", "b", "point", "normal", "bend", "length",
                 "exact", "round")

    def __init__(self, edge, a, b, exact=False):
        self.edge, self.a, self.b, self.exact = edge, a, b, exact
        t = (a + b) / 2
        self.point, self.normal, curving = edge.frame(t)
        self.round = exact and edge.closed
        if exact:
            self.bend = curving
            self.length = (b - a) * edge.speed(t)
            return
        ends = [edge.direction(x) for x in (a, b)]
        self.length = (b - a) / 6 * (
            edge.speed(a) + 4 * edge.speed(t) + edge.speed(b))
        self.bend = math.atan2(_cross(*ends), ends[0] @ ends[1]) / \
            max(self.length, 1e-300)

    def rough(self):
        """How far it is from the arc that stands for it: 1 will do."""
        turn = self.bend * self.length
        worst = abs(turn) / _TURN
        for share in (-0.5, -0.25, 0.25, 0.5):
            angle = turn * share
            way = self.edge.direction(
                (self.a + self.b) / 2 + share * (self.b - self.a))
            # the direction that the arc has there
            there = -left(self.normal) * math.cos(angle) + \
                self.normal * math.sin(angle)
            worst = max(worst, abs(math.atan2(
                _cross(there, way), there @ way)) / _STRAY)
        return worst


class _Flat:
    """An edge, seen in the plane."""

    def __init__(self, edge, plane):
        self.curve, self.plane = edge.Curve, plane
        self.first, self.last = edge.ParameterRange
        self.closed = edge.isClosed()
        self.length = edge.Length

    def at(self, t, order=1):
        t = self.inside(t)
        found = self.curve.getD1(t) if order == 1 else self.curve.getD2(t)
        return (self.plane.flat(found[0]),
                *(self.plane.way(d) for d in found[1:]))

    def inside(self, t):
        if self.closed:
            return self.first + (t - self.first) % (self.last - self.first)
        if isinstance(self.curve, (Part.BSplineCurve, Part.BezierCurve)):
            return min(max(t, self.first), self.last)
        return t    # a line or a circle goes on

    def speed(self, t):
        return float(np.linalg.norm(self.at(t)[1]))

    def direction(self, t):
        way = self.at(t)[1]
        size = np.linalg.norm(way)
        if size < 1e-12 * self.length:      # a spline that stops for a moment
            step = 1e-6 * (self.last - self.first)
            way = self.at(min(t + step, self.last))[0] - \
                self.at(max(t - step, self.first))[0]
            size = np.linalg.norm(way)
        return way / max(size, 1e-300)

    def frame(self, t):
        """(place, normal to the left, curvature to the left)"""
        point, way, second = self.at(t, 2)
        size = max(np.linalg.norm(way), 1e-300)
        return point, left(self.direction(t)), \
            float(_cross(way, second)) / size ** 3

    def pieces(self, most):
        """Cut where it is furthest from an arc, until it is near enough
        everywhere."""
        kind = type(self.curve)
        if kind is Part.Line or kind is Part.Circle:
            return [_Piece(self, self.first, self.last, exact=True)]
        inner = [k for k in getattr(self.curve, "getKnots", list)()
                 if self.first < k < self.last]
        ends = [self.first, *inner, self.last]
        if len(ends) > most // 2:
            ends = ends[:-1:math.ceil(2 * len(ends) / most)] + ends[-1:]
        each = max(1, math.ceil(6 / (len(ends) - 1)))
        cuts = [a + (b - a) * i / each for a, b in zip(ends, ends[1:])
                for i in range(each)] + [self.last]
        heap = []

        def add(a, b):
            piece = _Piece(self, a, b)
            heapq.heappush(heap, (-piece.rough(), a, piece))
        for a, b in zip(cuts, cuts[1:]):
            add(a, b)
        while -heap[0][0] > 1 and len(heap) < most:
            piece = heapq.heappop(heap)[2]
            middle = (piece.a + piece.b) / 2
            add(piece.a, middle)
            add(middle, piece.b)
        return sorted((entry[2] for entry in heap), key=lambda p: p.a)


class Dot:
    """A point to pass through."""
    sides = (0,)
    contacts = False    # has it a place along a curve?
    on = False          # is the centre on it?

    def __init__(self, place):
        self.place = np.asarray(place, float)
        self.spots = self.place[None]
        self.count = 1

    def circle_rows(self, origin, size):
        x, y = (self.place - origin) / size
        return np.array([[1.0, -2 * x, -2 * y, 0.0, -(x * x + y * y)]]), \
            np.zeros(1)

    def line_rows(self, origin, size):
        return np.array([[*(self.place - origin) / size, -1.0, 0.0]]), \
            np.zeros(1)

    def circle_miss(self, c, r, _side, _t):
        arm = c - self.place
        far = np.linalg.norm(arm)
        return [far - r], [[*(arm / max(far, 1e-300)), -1.0]], None

    def line_miss(self, normal, offset, _t):
        return [normal @ self.place - offset], \
            [[left(normal) @ self.place, -1.0]], None

    def put(self, _t):
        return self.place

    def share(self, _t):
        return 0.0


class Curve:
    """A curve to touch: an edge, or several that hang together."""
    sides = (1, -1)
    contacts = True
    on = False

    def __init__(self, edges, plane):
        self.edges = [_Flat(e, plane) for e in edges]
        self.lengths = [e.length for e in self.edges]
        self.before = np.concatenate(([0.0], np.cumsum(self.lengths)))
        self.spots = np.array([e.at(t)[0] for e in self.edges
                               for t in np.linspace(e.first, e.last, 17)])
        self.straight = all(isinstance(e.curve, Part.Line)
                            for e in self.edges)

    def cut(self, most):
        """Into pieces, for the search."""
        total = self.before[-1]
        self.pieces = [(i, p) for i, e in enumerate(self.edges)
                       for p in e.pieces(max(12, round(
                           most * e.length / total)))]
        self.count = len(self.pieces)
        pieces = [p for _i, p in self.pieces]
        self.points = np.array([p.point for p in pieces])
        self.normals = np.array([p.normal for p in pieces])
        self.bends = np.array([p.bend for p in pieces])
        self.sizes = np.array([p.length for p in pieces])
        self.slack = np.array([
            np.inf if p.round else 1e-9 if p.exact else _BESIDE
            for p in pieces])

    # -- starts ------------------------------------------------------------

    def _scaled(self, origin, size):
        return (self.points - origin) / size, self.bends * size

    def circle_rows(self, origin, size):
        """For each piece and side: k/2 (S - 2 c p + p²) - n c + n p + s r
        = 0."""
        p, k = self._scaled(origin, size)
        n = self.normals
        rest = -(k / 2 * (p * p).sum(axis=1) + (n * p).sum(axis=1))
        rows = [np.column_stack((k / 2, -k[:, None] * p - n,
                                 np.full(len(k), float(s)), rest))
                for s in self.sides]
        return np.concatenate(rows), np.repeat(self.sides, len(k))

    def line_rows(self, origin, size):
        p, k = self._scaled(origin, size)
        rows = [np.column_stack((k[:, None] * p + self.normals, -k,
                                 np.full(len(k), float(s))))
                for s in self.sides]
        return np.concatenate(rows), np.repeat(self.sides, len(k))

    def _beside(self, which, normal, arm):
        """How far along its piece a contact is, as the length from the
        middle: normal is the curve's there, arm goes from the middle of
        the piece to the centre."""
        n, k = self.normals[which], self.bends[which]
        flat = np.abs(k) * self.sizes[which] < 1e-7
        angle = np.arctan2(_cross(n, normal), (n * normal).sum(axis=-1))
        with np.errstate(divide="ignore", invalid="ignore"):
            along = np.where(flat, _cross(n, arm) * -1.0, angle / k)
        return along

    def circle_contacts(self, which, sides, c, r):
        """(length from the middle of each piece, is it near the piece?)"""
        n, k, p = self.normals[which], self.bends[which], self.points[which]
        arm = c - p
        scale = 1.0 - sides * r * k
        normal = (n - k[:, None] * arm) * np.sign(scale)[:, None]
        along = self._beside(which, normal, arm)
        return along, np.abs(along) <= self.sizes[which] * (
            0.5 + self.slack[which])

    def line_contacts(self, which, sides, normal, offset):
        foot = self.points[which]
        arm = normal * (offset - (normal * foot).sum(axis=1))[:, None]
        along = self._beside(which, normal * sides[:, None], arm)
        return along, np.abs(along) <= self.sizes[which] * (
            0.5 + self.slack[which])

    def start(self, which, along):
        """(edge, parameter) of a start."""
        i, piece = self.pieces[which]
        return i, (piece.a + piece.b) / 2 + along / max(
            piece.length, 1e-300) * (piece.b - piece.a)

    # -- Newton's method ---------------------------------------------------

    def circle_miss(self, c, r, side, place):
        """(what is left to zero, slopes by x, y and r, slope by the length
        along the curve)"""
        i, t = place
        point, normal, bend = self.edges[i].frame(t)
        way = -left(normal)
        gap = point + side * r * normal - c
        return gap, [[-1.0, 0.0, side * normal[0]],
                     [0.0, -1.0, side * normal[1]]], \
            way * (1.0 - side * r * bend)

    def line_miss(self, normal, offset, place):
        i, t = place
        point, own, bend = self.edges[i].frame(t)
        way, turned = -left(own), left(normal)
        return [normal @ point - offset, normal @ way], \
            [[turned @ point, -1.0], [turned @ way, 0.0]], \
            np.array((normal @ way, bend * (normal @ own)))

    def moved(self, place, length):
        i, t = place
        edge = self.edges[i]
        span = edge.last - edge.first
        step = length / max(edge.speed(t), 1e-9 * edge.length / span)
        return i, t + min(max(step, -0.1 * span), 0.1 * span)

    def settled(self, place):
        """The place, on the edge; None where it is past an end."""
        i, t = place
        edge = self.edges[i]
        if edge.closed:
            return i, edge.inside(t)
        for end, past in ((edge.first, edge.first - t),
                          (edge.last, t - edge.last)):
            if past > 0:
                if past * edge.speed(end) > _END:
                    return None
                return i, end
        return i, t

    def put(self, place):
        i, t = place
        return self.edges[i].at(t)[0]

    def way(self, place):
        i, t = place
        return self.edges[i].direction(t)

    # -- places as a share of the length -----------------------------------

    def share(self, place):
        i, t = place
        edge = self.edges[i]
        gone = edge.curve.length(edge.first, t) if t > edge.first else 0.0
        return float((self.before[i] + gone) / self.before[-1])

    def at_share(self, share):
        want = min(max(share, 0.0), 1.0) * self.before[-1]
        i = min(int(np.searchsorted(self.before, want, side="right")) - 1,
                len(self.edges) - 1)
        edge = self.edges[i]
        t = edge.curve.parameterAtDistance(
            min(want - self.before[i], edge.length), edge.first)
        return edge.at(t)[0]

    def ends(self):
        """[(place, direction)] where its edges end."""
        return [(edge.at(t)[0], edge.direction(t)) for edge in self.edges
                if not edge.closed for t in (edge.first, edge.last)]

    @property
    def closed(self):
        return len(self.edges) == 1 and self.edges[0].closed


class Track(Curve):
    """A curve that the centre is on. Only together with a radius."""
    sides = (0,)
    on = True

    def __init__(self, edges, plane, radius):
        super().__init__(edges, plane)
        self.radius = radius

    def circle_rows(self, origin, size):
        rows, sides = super().circle_rows(origin, size)
        k = self.bends * size
        rows[:, 4] -= k / 2 * (self.radius / size) ** 2
        return rows, sides

    def circle_contacts(self, which, sides, c, r):
        return super().circle_contacts(which, sides, c, np.zeros_like(r))

    def circle_miss(self, c, r, _side, place):
        return super().circle_miss(c, r, 0, place)


class _Given:
    """What is known from the start."""
    sides, contacts, on = (0,), False, False
    count, spots = 1, np.zeros((0, 2))

    def put(self, _t):
        return None

    def share(self, _t):
        return 0.0


class Fixed(_Given):
    """One rule for centre and radius: the centre goes so far in a
    direction, by times the radius more on the sides of 1, less on those of
    -1. spot: where the circle meets what the rule stands for."""

    def __init__(self, way, value, by=0.0, sides=(1,), spot=None):
        self.way, self.value = np.asarray(way, float), float(value)
        self.by, self.sides, self.spot = by, sides, spot
        if spot is not None:
            self.spots = np.array([spot])

    def circle_rows(self, origin, size):
        value = (self.value - self.way @ origin) / size
        return np.array([[0.0, *self.way, side * self.by, value]
                         for side in self.sides]), np.array(self.sides, float)

    def circle_miss(self, c, r, side, _t):
        by = side * self.by
        return [self.way @ c + by * r - self.value], [[*self.way, by]], None

    def put(self, _t):
        return self.spot


class Radius(Fixed):
    def __init__(self, radius):
        super().__init__((0.0, 0.0), radius, by=1.0)


def centred(place):
    """The rules for a circle around a place."""
    return [Fixed((1.0, 0.0), place[0]), Fixed((0.0, 1.0), place[1])]


def touching_there(place, way):
    """The rules for a circle that touches a curve at this place, where it
    runs this way."""
    way = np.asarray(way, float) / np.linalg.norm(way)
    return [Fixed(way, way @ place, spot=place),
            Fixed(left(way), left(way) @ place, -1.0, (1, -1), place)]


class Along(_Given):
    """The direction of a line."""

    def __init__(self, way):
        self.way = np.asarray(way, float)
        self.way /= np.linalg.norm(self.way)

    def line_rows(self, _origin, _size):
        return np.array([[*self.way, 0.0, 0.0]]), np.zeros(1)

    def line_miss(self, normal, _offset, _t):
        return [normal @ self.way], [[left(normal) @ self.way, 0.0]], None


class Met:
    """A circle (centre, radius) or a line (normal, offset) that fits:
    where it meets each element, as a place on it and in the plane, and on
    which side of each curve it is."""

    def __init__(self, main, size, sides, places, elements):
        self.main, self.size = np.array(main), size
        self.sides, self.places = tuple(int(s) for s in sides), places
        self.spots = [e.put(t) for e, t in zip(elements, places)]
        self.shares = [e.share(t) for e, t in zip(elements, places)]


def circles(elements):
    """(all circles that meet three elements, are there endlessly many?)"""
    return _solved(elements, "circle")


def lines(elements):
    """(all lines that meet two elements, are there endlessly many?)"""
    return _solved(elements, "line")


def _solved(elements, kind):
    curves = [e for e in elements if e.contacts]
    for curve in curves:
        curve.cut(_MOST[len(curves) - 1])
    cloud = np.concatenate([e.spots for e in elements])
    origin = (cloud.min(axis=0) + cloud.max(axis=0)) / 2
    size = max(float(np.ptp(cloud, axis=0).max()), 1e-9, *(
        e.value for e in elements if isinstance(e, Radius)))
    starts, endless = _starts(elements, kind, origin, size)
    found, tried = [], set()
    for start in starts:
        main, r, sides, places = start
        # the same start comes out of pieces that are next to each other
        key = (*(round(float(x), 7) for x in (*main / size, r / size)),
               *sides, *(None if p is None else p[0] for p in places))
        if key in tried:
            continue
        tried.add(key)
        met = _newton(elements, kind, main, r, sides, places, size)
        if met is not None and not any(_same(met, other, size, kind)
                                       for other in found):
            found.append(met)
    found.sort(key=lambda m: (tuple(-s for s in m.sides), m.shares))
    return found, endless and not found


def _same(a, b, size, kind):
    """One result? Two that touch a curve at two places are not."""
    near = _ALIKE * size
    if kind == "line":
        flip = 1.0 if a.main @ b.main > 0 else -1.0
        alike = np.linalg.norm(a.main - flip * b.main) < _ALIKE and \
            abs(a.size - flip * b.size) < near
    else:
        alike = np.linalg.norm(a.main - b.main) < near * 10 and \
            abs(a.size - b.size) < near * 10
    return alike and all(p is None or np.linalg.norm(p - q) < 1e-3 * size
                         for p, q in zip(a.spots, b.spots))


def _starts(elements, kind, origin, size):
    """Circles or lines that meet the pieces, near enough to them."""
    given = [getattr(e, f"{kind}_rows")(origin, size) for e in elements]
    sides = [s for _rows, s in given]
    width = given[0][0].shape[1] - 1
    out, endless = [], False
    slack = 1e-11 if all(len(e.edges) == e.count for e in elements
                         if e.contacts) else 2e-3
    # the first element piece by piece keeps the tables small
    for i in range(len(given[0][0])):
        rest = np.stack(np.meshgrid([i], *(
            np.arange(len(rows)) for rows, _s in given[1:]),
            indexing="ij"), axis=-1).reshape(-1, len(given))
        table = np.stack([rows[rest[:, k]] for k, (rows, _s)
                          in enumerate(given)], axis=1)
        table = table / np.abs(table[:, :, :width]).max(
            axis=2, keepdims=True)
        values, which, many = _places(table, width, kind, slack)
        endless |= many
        if not len(which):
            continue
        chosen = rest[which]
        out += _near(elements, kind, values, chosen, sides, origin, size)
    return out, endless


def _square(*rows):
    """What is square to all these rows, one less than they are long."""
    if len(rows) == 2:
        return np.cross(*rows)
    a, b, c = (row.T for row in rows)
    one = {(i, j): b[i] * c[j] - b[j] * c[i]
           for i in range(4) for j in range(i + 1, 4)}
    return np.stack([
        a[1] * one[2, 3] - a[2] * one[1, 3] + a[3] * one[1, 2],
        a[2] * one[0, 3] - a[0] * one[2, 3] - a[3] * one[0, 2],
        a[0] * one[1, 3] - a[1] * one[0, 3] + a[3] * one[0, 1],
        a[1] * one[0, 2] - a[0] * one[1, 2] - a[2] * one[0, 1]], axis=-1)


def _places(table, width, kind, slack):
    """(solutions, row of the table that each comes from, endlessly many?)
    of as many linear equations as leave a straight line, and the square
    that picks places on it."""
    rows = [table[:, k, :width] for k in range(table.shape[1])]
    far = [table[:, k, width] for k in range(table.shape[1])]
    way = _square(*rows)
    size = np.linalg.norm(way, axis=1)
    loose = size < 1e-9
    base = np.zeros_like(way)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        way = way / size[:, None]
        for k, (row, value) in enumerate(zip(rows, far)):
            own = _square(*(r for j, r in enumerate(rows) if j != k), way)
            base += own * (value / (own * row).sum(axis=1))[:, None]
    endless = False
    for k in np.flatnonzero(loose)[:50]:    # do they say the same?
        a, b = table[k, :, :width], table[k, :, width]
        near = np.linalg.lstsq(a, b, rcond=1e-8)[0]
        endless |= bool(np.abs(a @ near - b).max() < 1e-8)
    base[loose] = np.nan
    if kind == "circle":    # S = x² + y² - r²
        form = np.diag((0.0, 1.0, 1.0, -1.0))
        slope = np.array((-1.0, 0.0, 0.0, 0.0))
        level = 0.0
    else:                   # the normal has length 1
        form, slope, level = np.diag((1.0, 1.0, 0.0)), np.zeros(3), -1.0
    bent = way @ form
    two = (bent * way).sum(axis=1)
    one = 2 * (bent * base).sum(axis=1) + way @ slope
    none = ((base @ form) * base).sum(axis=1) + base @ slope + level
    inner = one * one - 4 * two * none
    # an exact fit counts, and the pieces may just miss what the curve meets
    near = slack * (one * one + 4 * np.abs(two) * (1.0 + (
        base * base).sum(axis=1)))
    inner = np.where((inner < 0) & (inner > -near), 0.0, inner)
    out, which = [], []
    good = np.isfinite(inner) & (inner >= 0)
    root = np.sqrt(np.where(good, inner, 0.0))
    half = -0.5 * (one + np.where(one >= 0, root, -root))
    with np.errstate(divide="ignore", invalid="ignore"):
        for share in (half / two, none / half):
            fine = good & np.isfinite(share)
            out.append(base[fine] + share[fine, None] * way[fine])
            which.append(np.flatnonzero(fine))
    return np.concatenate(out), np.concatenate(which), endless


def _near(elements, kind, values, chosen, sides, origin, size):
    """Those that meet each curve near the piece they are made for."""
    if kind == "circle":
        main, far = values[:, 1:3] * size + origin, values[:, 3] * size
        keep = (far > 0.1 * _LEAST * size) & (far < _LARGEST * size)
    else:
        main = values[:, :2]
        main = main / np.linalg.norm(main, axis=1)[:, None]
        far = values[:, 2] * size + main @ origin
        keep = np.isfinite(far)
    places = []
    for k, element in enumerate(elements):
        if not element.contacts:
            places.append(None)
            continue
        which = chosen[:, k] % element.count
        along, near = getattr(element, f"{kind}_contacts")(
            which, sides[k][chosen[:, k]], main, far)
        keep &= near & np.isfinite(along)
        places.append((which, along))
    return [(main[n], float(far[n]),
             [sides[k][chosen[n, k]] for k in range(len(elements))],
             [None if p is None else elements[k].start(
                 int(p[0][n]), float(p[1][n]))
              for k, p in enumerate(places)])
            for n in np.flatnonzero(keep)]


def _newton(elements, kind, main, r, sides, places, size):
    """The circle or line that meets the curves themselves, or None."""
    count = 3 if kind == "circle" else 2
    main, places = np.array(main, float), list(places)
    curves = [k for k, e in enumerate(elements) if e.contacts]
    best = np.inf
    for _ in range(60):
        gaps, rows = [], []
        for k, element in enumerate(elements):
            args = (main, r, sides[k], places[k]) if kind == "circle" else (
                main, r, places[k])
            try:
                gap, slopes, along = getattr(element, f"{kind}_miss")(*args)
            except Part.OCCError:
                return None
            for j, (g, slope) in enumerate(zip(gap, slopes)):
                row = np.zeros(count + len(curves))
                row[:count] = slope
                if along is not None:
                    row[count + curves.index(k)] = along[j]
                if kind == "line" and element.contacts and j == 1:
                    g, row = g * size, row * size
                gaps.append(g)
                rows.append(row)
        gaps, rows = np.array(gaps), np.array(rows)
        miss = np.abs(gaps).max()
        if not np.isfinite(miss):
            return None
        scales = np.full(rows.shape[1], 1.0)
        if kind == "line":
            scales[0] = 1.0 / size      # an angle among lengths
        step = np.linalg.lstsq(rows * scales, -gaps, rcond=1e-13)[0] * scales
        long = np.abs(step / scales).max()
        if miss < 1e-12 * size or miss < 1e-9 * size and \
                miss >= 0.5 * best:
            break
        best = min(best, miss)
        step *= min(1.0, 0.3 * size / max(long, 1e-300)) \
            if kind == "line" or long > 10 * max(size, r) else 1.0
        if kind == "circle":
            main, r = main + step[:2], r + step[2]
        else:
            turn = min(max(step[0], -0.3), 0.3)
            main = main * math.cos(turn) + left(main) * math.sin(turn)
            r += step[1]
        for k, length in zip(curves, step[count:]):
            places[k] = elements[k].moved(places[k], length)
    else:
        if miss > 1e-9 * size:
            return None
    if kind == "circle" and not max(_LEAST * size, 1e-7) < r < \
            _LARGEST * size:
        return None
    for k in curves:
        places[k] = elements[k].settled(places[k])
        if places[k] is None:
            return None
    return Met(main, r, sides, places, elements)
