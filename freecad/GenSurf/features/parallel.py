"""A curve parallel to another one, on a plane or on a surface.

Each smooth piece of the source is moved sideways by the distance: a lane.
Where the source turns away from that side, the gap between two lanes is
closed by an arc or by going on until they meet; where it turns towards it,
they are cut where they cross. What is left is cut wherever it crosses
itself, and a stretch that comes closer to the source than the distance is
taken out: that removes the loops which appear where the source bends more
tightly than the distance, or comes back to itself.
"""

import math

import numpy as np

import Part

from . import smooth_spline
from .base import GenSurfError, KERNEL_ERRORS
from .grounds import Spot
from .smooth import Line

FIT = 1e-5          # mm: how closely a lane is drawn
_MOST = 500         # places that carry one lane
_SAME = 1e-7        # mm
_SHARPEST = 20.0    # times the distance: how far a sharp corner may stick out
_IN_LINE = 2e-3     # radians: two lanes that go straight towards each other
_KINKS = 40         # times one lane may pass on to other faces
_LOOSE = 1e-5       # of the distance: how much too close a stretch may come
_LOOP = 1.1 * math.pi   # a curve that passes over itself has turned further
_ROUND = 1.75 * math.pi # a round of a coil that gets wider, and nearly so


class Piece:
    """A smooth piece of the source, walked from 0 to 1."""

    def __init__(self, curve, first, last, before, size, whole):
        self.curve, self.first, self.last = curve, first, last
        self.before, self.size, self.whole = before, size, whole

    def at(self, x):
        t = self.first + (self.last - self.first) * x
        return t, self.curve.value(t)

    def tangent(self, x):
        for y in (x, min(max(x, 1e-6), 1.0 - 1e-6),
                  min(max(x, 1e-3), 1.0 - 1e-3)):
            way = self.curve.getD1(self.first + (self.last - self.first)
                                   * y)[1]
            if way.Length > 1e-9 * self.size:
                return way if self.last > self.first else way.negative()
        raise GenSurfError("no-tangent", "the curve has no direction at one "
                           "of its places", ("Curve",))

    def share(self, x):
        """How much of the whole source lies before a place of it."""
        t = self.first + (self.last - self.first) * x
        low, high = min(self.first, t), max(self.first, t)
        gone = self.curve.length(low, high) if high > low else 0.0
        return (self.before + gone) / self.whole

    def stops(self):
        """Where to look at it: in each span of a spline."""
        inner = []
        if isinstance(self.curve, Part.BSplineCurve):
            span = self.last - self.first
            inner = sorted((k - self.first) / span
                           for k in self.curve.getKnots())
            inner = [x for x in inner if 1e-6 < x < 1.0 - 1e-6]
        ends = [0.0, *inner, 1.0]
        each = max(3, -(-24 // (len(ends) - 1)))
        return [float(x) for a, b in zip(ends, ends[1:])
                for x in np.linspace(a, b, each + 1)[:-1]] + [1.0]


def smooth_pieces(section):
    """The source cut at its corners, those inside a spline too."""
    out, before = [], 0.0
    for curve, first, last in section.pieces:
        ends = [first, last]
        if isinstance(curve, Part.BSplineCurve):
            low, high = sorted(ends)
            for k, m in zip(curve.getKnots(), curve.getMultiplicities()):
                if low + 1e-9 < k < high - 1e-9 and m >= curve.Degree:
                    e = 1e-7 * (high - low)
                    a, b = curve.tangent(k - e)[0], curve.tangent(k + e)[0]
                    if a.getAngle(b) > 1e-5:
                        ends.append(k)
            ends = sorted(ends, reverse=last < first)
        for a, b in zip(ends, ends[1:]):
            size = curve.length(min(a, b), max(a, b))
            out.append(Piece(curve, a, b, before, size, section.length))
            before += size
    return out


class Lane:
    """A stretch of the offset curve. at(x), from 0 to 1, gives a Spot, or
    None where there is no place. height: how high its source lies, for a
    curve that is moved as seen along a direction."""

    def __init__(self, at, kind, piece=None, height=None, center=None):
        self.at, self.kind, self.piece = at, kind, piece
        self.height = height or (lambda x: 0.0)
        self.center = center
        self.turns = None           # where it begins and stops to run back
        self.own = None             # the place of the source it belongs to
        self.low, self.high = 0.0, 1.0
        self.joined = False         # to the one after it
        self.smooth = False         # where it joins itself
        self.folded = False         # runs backwards: the source bends more
                                    # tightly there than the distance allows
        self.tight = False          # next to such a one
        self.xs = self.rows = self.ons = self.line = None

    def drawn(self):
        """The lane looked at so closely that a cubic through the places
        follows it. It comes in several where its places are reached over
        other faces, because it may have a kink there; none if there is
        nothing of it."""
        stops = self.piece.stops() if self.piece else \
            list(np.linspace(0.0, 1.0, 9))
        if self.kind == "line":
            stops = [0.0, 0.5, 1.0]
        stops = [x for x in stops if self.low < x < self.high]
        spots = [(x, self.at(x)) for x in (self.low, *stops, self.high)]
        folded, turns = self.turns(spots) if self.turns else (False, [])
        if turns:
            spots = sorted({x: (x, spot) for x, spot in (
                *spots, *((x, self.at(x)) for x in turns))}.values(),
                key=lambda s: s[0])
        out = []
        for low, high in zip([self.low] + turns, turns + [self.high]):
            lanes = self._fitted([
                stretch for run in self._there(
                    [s for s in spots if low <= s[0] <= high])
                for stretch in self._by_path(run, _KINKS)])
            for lane in lanes:
                lane.folded = folded
            folded = not folded
            if out and lanes:
                out[-1].joined = np.linalg.norm(
                    out[-1].rows[-1] - lanes[0].rows[0]) < FIT
            out += lanes
        for lane in out:
            lane.tight = any(one.folded for one in out)
        return out

    def _fitted(self, groups):
        """Lanes through groups of places."""
        out = []
        for group in groups:
            lane = Lane(self.at, self.kind, self.piece, self.height,
                        self.center)
            lane.own = self.own
            lane._fit([x for x, _s in group], [s for _x, s in group])
            if out:
                out[-1].joined = np.linalg.norm(
                    out[-1].rows[-1] - lane.rows[0]) < FIT
            out.append(lane)
        return out

    def from_both_ends(self, count):
        """(lanes from its start, lanes up to its end), each with so many
        stretches between kinks; no second list if the first is all."""
        spots = self._there([(float(x), self.at(float(x)))
                             for x in np.linspace(0.0, 1.0, 9)])
        if not spots or spots[0][0][0] > 0.0 or spots[-1][-1][0] < 1.0:
            return [], []
        front = self._by_path(spots[0], count)
        if front and front[-1][-1][0] >= 1.0:
            return self._fitted(front), None
        turned = Lane(lambda x: self.at(1.0 - x), self.kind)
        turned.own = self.own and (lambda x: self.own(1.0 - x))
        back = turned._by_path([(1.0 - x, s) for x, s in
                                reversed(spots[-1])], count)
        return self._fitted(front), self._fitted(
            [[(1.0 - x, s) for x, s in reversed(group)]
             for group in reversed(back)])

    def _there(self, spots):
        """Places in groups, without those that are missing: each group
        goes on up to where that begins."""
        groups, now = [], []
        for (a, one), (b, two) in zip(spots, spots[1:]):
            if one is not None and not now:
                now = [(a, one)]
            if one is not None and two is not None:
                now.append((b, two))
                continue
            if one is None and two is None:
                continue
            x, y = a, b     # from a place to none, or the other way
            for _ in range(20):
                middle = (x + y) / 2
                new = self.at(middle)
                if (new is None) == (one is None):
                    x = middle
                else:
                    y = middle
            if one is not None:
                if x > a:
                    now.append((x, self.at(x)))
                groups.append(now)
                now = []
            else:
                now = [(y, self.at(y)), (b, two)] if y < b else [(b, two)]
        groups.append(now)
        return [g for g in groups if len(g) > 1]

    def _by_path(self, spots, most):
        """Places in groups that were reached over the same faces, each
        going on up to where that changes; no more than so many."""
        groups, now, last = [], [spots[0]], spots[0]
        for x, spot in spots[1:]:
            while spot.path != last[1].path:
                (a, one), (b, two) = last, (x, spot)
                for _ in range(34):
                    middle = (a + b) / 2
                    new = self.at(middle)
                    if new is None or middle in (a, b) or \
                            np.linalg.norm(one.point - two.point) < 1e-8:
                        break
                    if new.path == one.path:
                        a, one = middle, new
                    else:
                        b, two = middle, new
                start = now[0][1]
                if self._nothing(now[0], (a, one)):
                    # hardly anything: it goes on as what follows
                    now = [(now[0][0], Spot(start.state, start.point,
                                            start.way, start.on, two.path))]
                else:
                    if a > now[-1][0]:
                        now.append((a, one))
                    groups.append(now)
                    if len(groups) == most:
                        return groups
                    now = [(b, two)]
                last = b, two
            if x > now[-1][0]:
                now.append((x, spot))
            last = x, spot
        if groups and self._nothing(now[0], now[-1]):
            if now[-1][0] - groups[-1][-1][0] < 1e-5:
                groups[-1][-1] = now[-1]
        elif len(now) > 1:
            groups.append(now)
        return groups

    def _nothing(self, start, end):
        """Whether a stretch is too small to draw."""
        (a, one), (b, two) = start, end
        if np.linalg.norm(one.point - two.point) > 20 * FIT:
            return False
        middle = self.at((a + b) / 2)
        return middle is None or \
            np.linalg.norm(middle.point - one.point) < 20 * FIT

    def _fit(self, xs, spots):
        if len(xs) == 2:
            x = (xs[0] + xs[1]) / 2
            new = self.at(x)
            if new is not None:
                xs, spots = [xs[0], x, xs[1]], [spots[0], new, spots[1]]
        # beside the faces it is only looked at, not drawn
        sure = [not (one.on or two.on) and b - a < 1 / 24 for a, b, one, two
                in zip(xs, xs[1:], spots, spots[1:])]
        for _ in range(12):
            rows = [s.point for s in spots]
            line = Line(np.array(xs), np.array(rows))
            new_xs, new_spots, good, more = [xs[0]], [spots[0]], [], False
            for i in range(len(xs) - 1):
                x = (xs[i] + xs[i + 1]) / 2
                size = np.linalg.norm(rows[i + 1] - rows[i])
                good.append(True)
                if not sure[i] and len(xs) < _MOST and \
                        xs[i + 1] - xs[i] > 1e-7:
                    spot = self.at(x)
                    if spot is not None and (np.linalg.norm(
                            spot.point - line(x)) > FIT if spot.on
                            or spots[i].on or spots[i + 1].on else
                            xs[i + 1] - xs[i] >= 1 / 24):
                        new_xs.append(x)
                        new_spots.append(spot)
                        good[-1:] = [False, False]
                        more = True
                new_xs.append(xs[i + 1])
                new_spots.append(spots[i + 1])
            if not more:
                break
            sure = [all(good[max(i - 2, 0):i + 3]) for i in range(len(good))]
            xs, spots = new_xs, new_spots
        self.xs = np.array(xs)
        if len(rows) != len(xs):
            rows = [s.point for s in spots]
            line = Line(np.array(xs), np.array(rows))
        self.rows, self.line = np.array(rows), line
        self.ons = np.array([s.on for s in spots])
        self.low, self.high = xs[0], xs[-1]

    def cut(self, low=None, high=None):
        """Keep only what is between two places."""
        low = self.low if low is None else low
        high = self.high if high is None else high
        keep = (self.xs > low + 1e-12) & (self.xs < high - 1e-12)
        inner, first, last = self.xs[keep], self.at(low), self.at(high)
        self.xs = np.concatenate(([low], inner, [high]))
        self.ons = np.concatenate(([first.on], self.ons[keep], [last.on]))
        self.rows = np.array([first.point, *(self.line(x) for x in inner),
                              last.point])
        self.low, self.high = low, high

    def length(self):
        return np.linalg.norm(np.diff(self.rows, axis=0), axis=1).sum()


class Source:
    """The curve that the distances are measured to."""

    def __init__(self, ground, pieces, closed):
        self.ground, self.pieces, self.closed = ground, pieces, closed
        self.seen, self.where = [], []
        self.begin, self.xs = [], []    # of each piece
        for i, piece in enumerate(self.pieces):
            xs = piece.stops()
            if len(xs) < 65 and not isinstance(piece.curve, Part.Line):
                xs = list(np.linspace(0, 1, 65))

            def place(x, piece=piece):
                return self.ground.seen(piece.at(x)[1])
            rows = [place(x) for x in xs]
            # closer where it bends, so that straight lines follow it
            for _ in range(6 if not isinstance(piece.curve, Part.Line)
                           else 0):
                middle = [(a + b) / 2 for a, b in zip(xs, xs[1:])]
                there = [place(x) for x in middle]
                more = [k for k, p in enumerate(there) if np.linalg.norm(
                    2 * p - rows[k] - rows[k + 1]) > 0.02 *
                    np.linalg.norm(rows[k + 1] - rows[k])]
                if not more or len(xs) > 2 * _MOST:
                    break
                for k in reversed(more):
                    xs.insert(k + 1, middle[k])
                    rows.insert(k + 1, there[k])
            self.begin.append(len(self.where))
            self.xs.append(np.array(xs))
            self.where += [(i, float(x)) for x in xs]
            self.seen += rows
        self.seen = np.array(self.seen)

    def foot(self, place, low, high):
        """((piece, x), distance) of the nearest place of the source,
        through space, between two that were looked at."""
        (i, a), (j, b) = self.where[low], self.where[high]
        found = []      # at a corner or joint: the best of its sides
        for n in range(i, j + 1):
            x, y = a if n == i else 0.0, b if n == j else 1.0
            if y > x:
                found.append(self._least(place, n, x, y))
        return min(found, key=lambda f: f[1]) if found else \
            ((i, a), np.linalg.norm(place - self.seen[low]))

    def place(self, foot):
        return self.ground.seen(self.pieces[foot[0]].at(foot[1])[1])

    def same_dip(self, gap, i, own):
        """Whether the source comes nearer and nearer from one of its places
        to its stretch i: then the way along the surface to that stretch is
        no other one."""
        first = self.begin[own[0]]
        j = first + int(np.searchsorted(self.xs[own[0]], own[1]))
        j = min(max(j - 1, 0), len(gap) - 1)
        rounds = [gap[j:i + 1] if j <= i else gap[i:j + 1][::-1]]
        if self.closed:
            rounds.append(np.concatenate((gap[j:], gap[:i + 1])) if j > i else
                          np.concatenate((gap[i:], gap[:j + 1]))[::-1])
        return any((np.diff(g) <= 1e-3 * gap[j]).all() for g in rounds)

    def at(self, foot):
        return self.ground.spot(self.pieces[foot[0]].at(foot[1])[1])

    def _least(self, place, i, a, b):
        piece = self.pieces[i]
        if isinstance(piece.curve, Part.Line):
            start, end = (self.ground.seen(piece.at(x)[1])
                          for x in (0.0, 1.0))
            arm = end - start
            x = min(max(float((place - start) @ arm / (arm @ arm)), a), b)
            return (i, x), float(np.linalg.norm(start + x * arm - place))
        if self.ground.exact and \
                self.ground.kind(piece.curve) == "circle":
            plane, curve = self.ground.plane, piece.curve
            out = plane.place(place) - curve.Location
            out -= curve.Axis * out.dot(curve.Axis)
            span, full = piece.last - piece.first, 2.0 * math.pi
            best = [a, b]
            if out.Length > 1e-12:
                turn = (curve.parameter(curve.Location + out)
                        - piece.first) / span
                best += [x for x in (turn + k * full / abs(span)
                                     for k in (-2, -1, 0, 1, 2)) if a < x < b]
            short, x = min((float(np.linalg.norm(
                plane.flat(piece.at(x)[1]) - place)), x) for x in best)
            return (i, x), short

        def far(x):
            return np.linalg.norm(
                self.ground.seen(piece.at(x)[1]) - place)
        xs = np.linspace(a, b, 8)       # there may be two dips
        k = int(np.argmin([far(x) for x in xs]))
        a, b = float(xs[max(k - 1, 0)]), float(xs[min(k + 1, 7)])
        found = self._settled(piece, place, float(xs[k]), a, b)
        if found is not None:
            return (i, found), far(found)
        shrink = (math.sqrt(5.0) - 1.0) / 2.0
        c, d = b - shrink * (b - a), a + shrink * (b - a)
        fc, fd = far(c), far(d)
        for _ in range(28):
            if fc < fd:
                b, d, fd = d, c, fc
                c = b - shrink * (b - a)
                fc = far(c)
            else:
                a, c, fc = c, d, fd
                d = a + shrink * (b - a)
                fd = far(d)
        x = (a + b) / 2
        best = min((far(y), y) for y in (x, 0.0 if x < 1e-5 else x,
                                         1.0 if x > 1 - 1e-5 else x))
        return (i, best[1]), best[0]

    def _settled(self, piece, place, x, low, high):
        """The nearest place of a piece, from one close to it, or None."""
        way, span = self.ground.seen_way, piece.last - piece.first
        for _ in range(12):
            point, one, two = piece.curve.getD2(piece.first + span * x)
            arm = self.ground.seen(point) - place
            one, two = way(one) * span, way(two) * span * span
            rise, bend = float(arm @ one), float(one @ one + arm @ two)
            if bend <= 0:
                return None
            new = min(max(x - rise / bend, low), high)
            if abs(new - x) < 1e-11:
                return new
            x = new
        return None

    def at_end(self, foot):
        """Whether a place of the source is one of its open ends."""
        i, x = foot
        return not self.closed and (
            i == 0 and x < 1e-6 or
            i == len(self.pieces) - 1 and x > 1.0 - 1e-6)

    def way_to(self, foot, place, short):
        """The distance from the source along the surface."""
        (_i, x), piece = foot, self.pieces[foot[0]]
        best, before = math.inf, None
        for _ in range(12):
            spot = self.ground.spot(piece.at(x)[1])
            found = self.ground.reach(spot, place)
            if found is None:       # a guess: the way bends this much
                return best if best < math.inf else 1.25 * short
            size, way = found
            best = min(best, size)
            along = self.ground.tangent(spot, piece.tangent(x))
            move = (way @ along) * size
            if abs(move) < 1e-4 * size:     # it matters by its square
                break
            move /= piece.size
            if before is not None and (move - before[1]) * (x - before[0]) < 0:
                slope = (move - before[1]) / (x - before[0])
                before, move = (x, move), min(max(
                    -move / slope, -5 * abs(move)), 5 * abs(move))
            else:
                before = x, move
            new = min(max(x + move, 0.0), 1.0)
            if new == x:
                break
            x = new
        return best

    def around(self, foot):
        """The piece of a place, or the two pieces that meet there."""
        i, x = foot
        out, last = [foot], len(self.pieces) - 1
        if x < 1e-6 and (i or self.closed):
            out.append((i - 1 if i else last, 1.0))
        elif x > 1.0 - 1e-6 and (i < last or self.closed):
            out.append((i + 1 if i < last else 0, 0.0))
        return out

    def outward(self):
        """1.0 if the side of a closed curve in a plane is its outside, -1.0
        if it is its inside."""
        x, y = self.seen[:, 0], self.seen[:, 1]
        area = np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)
        return 1.0 if area > 0 else -1.0

    def crossed(self):
        """Whether the curve, in a plane, crosses itself."""
        start, end = self.seen[:-1], self.seen[1:]
        step = end - start

        def turn(a, d, b):
            return d[:, None, 0] * (b[None, :, 1] - a[:, None, 1]) - \
                d[:, None, 1] * (b[None, :, 0] - a[:, None, 0])
        one = turn(start, step, start) * turn(start, step, end) < 0
        n = len(start)
        apart = np.abs(np.arange(n)[:, None] - np.arange(n)[None])
        if self.closed:
            apart = np.minimum(apart, n - apart)
        return bool((one & one.T & (apart > 2)).any())

    def levels(self, height, most):
        """For a curve that is seen along a direction: take down how high it
        lies, how far along and how far round each place is, and where it
        passes over itself, so that over() can tell. There half the least
        height between is enough to be another level; elsewhere it is the
        distance."""
        self.high = np.array([height(self.pieces[i].at(x)[1])
                              for i, x in self.where])
        steps = np.diff(self.seen, axis=0)
        size = np.linalg.norm(steps, axis=1)
        self.gone = np.concatenate(([0.0], np.cumsum(size)))
        ways = np.arctan2(steps[:, 1], steps[:, 0])
        bends = np.abs((np.diff(ways) + math.pi) % (2 * math.pi) - math.pi)
        # of each place, half of the bend at it on either side
        self.turned = np.concatenate((
            [0.0], np.cumsum(np.concatenate((bends, [0.0])))))
        self.turned[1:-1] -= bends / 2
        self.round = self.length = math.inf
        if self.closed:
            self.length = self.gone[-1]
            self.round = self.turned[-1] + abs(
                (ways[0] - ways[-1] + math.pi) % (2 * math.pi) - math.pi)
        self.level = most
        middle = (self.seen[:-1] + self.seen[1:]) / 2
        gone, turned, high = ((row[:-1] + row[1:]) / 2 for row in
                              (self.gone, self.turned, self.high))
        least, passing = math.inf, {}

        def side(start, step, place):
            return step[..., 0] * (place[..., 1] - start[..., 1]) - \
                step[..., 1] * (place[..., 0] - start[..., 0])
        for i in range(len(size) - 1):
            a, b, rest = self.seen[i], self.seen[i + 1], slice(i + 1, None)
            far = np.linalg.norm(middle[rest] - middle[i], axis=1)
            near = far < (size[rest] + size[i]) / 2
            c, d = self.seen[i + 1:-1], self.seen[i + 2:]
            cross = (side(a, b - a, c) * side(a, b - a, d) < 0) & \
                (side(c, d - c, a) * side(c, d - c, b) < 0)
            cross[:1] = False       # the next one begins where this ends
            found = i + 1 + np.nonzero(near & (cross | (self._apart(
                turned[rest], turned[i], self.round) > _LOOP)))[0]
            if len(found):
                least = min(least, np.abs(high[found] - high[i]).min())
                for j in found:
                    # the offsets cross that far from where the curve does
                    half = self._apart(ways[j], ways[i], 2 * math.pi) / 2
                    half = min(half, math.pi / 2 - half) if \
                        cross[j - i - 1] else math.pi / 4
                    reach = most * (3.0 + 1.5 / max(math.tan(half), 0.02))
                    pair = tuple(round(v / most) for v in (gone[i], gone[j]))
                    for key in (pair, pair[::-1]):
                        passing[key] = max(reach, passing.get(key, 0.0))
        self.passing = np.array([(i * most, j * most, reach) for (i, j), reach
                                 in sorted(passing.items())]).reshape(-1, 3)
        if 0.02 * most < least < math.inf:
            self.level = min(most, least / 2)

    @staticmethod
    def _apart(one, two, whole):
        apart = np.abs(one - two)
        return np.minimum(apart, whole - apart)

    def lies(self, own):
        """(how far along, how far round, how high) one of its places is."""
        first, xs = self.begin[own[0]], self.xs[own[0]]
        part = slice(first, first + len(xs))
        return [float(np.interp(own[1], xs, row[part]))
                for row in (self.gone, self.turned, self.high)]

    def over(self, gone, turned, high, other):
        """Whether places (as lies() tells of them) pass over another one or
        under it, and so do not come near it."""
        apart = self._apart(turned, other[1], self.round)
        out = apart > _ROUND
        if len(self.passing):
            _from, to, reach = self.passing.T
            near = self._apart(_from, other[0], self.length) < reach
            if near.any():
                out |= (apart > 0.75 * math.pi) & (self._apart(
                    gone[:, None], to[near][None], self.length)
                    < reach[near][None]).any(axis=1)
        return out & (np.abs(high - other[2]) > self.level)

    def nearest(self, place):
        """((piece, x), distance) of the nearest place of it."""
        far = np.linalg.norm(self.seen - place, axis=1)
        last = len(far) - 1
        found = [self.foot(place, max(i - 1, 0), min(i + 1, last))
                 for i in np.argsort(far)[:3]]
        foot, short = min(found, key=lambda f: f[1])
        if not self.ground.exact and not self.ground.straight:
            short = self.way_to(foot, place, short)
        return foot, short


class Parallel:
    """distance: signed, as a function of the share of the source."""

    def __init__(self, ground, pieces, closed, distance, round_corners,
                 to_border=False, height=None, constant=True):
        self.ground, self.pieces, self.closed = ground, pieces, closed
        self.distance, self.round = distance, round_corners
        self.height = height or (lambda point: 0.0)
        self.constant = constant
        self.beside = False     # some of it was beside the faces
        self.open = False       # a corner could not be closed
        self.bevelled = False   # a corner was too sharp to go on to its tip
        self.unended = False    # no border was met on the way to it
        self.steep = False      # two sides of very different heights meet
        self.source = Source(ground, pieces, closed)
        self.crossed = ground.exact and self.source.crossed()
        self.most = max(abs(distance(s)) for s in np.linspace(0, 1, 9))
        # where the distance grows, a place lies this much nearer to a corner
        # ahead of it, and that is right
        rise = 0.0 if constant else np.abs(np.diff(
            [distance(s) for s in np.linspace(0, 1, 65)])).max() * 64
        self.slant = 1.0 / math.hypot(1.0, rise / sum(
            piece.size for piece in pieces))
        self.seen_from = height is not None
        if self.seen_from:
            self.source.levels(height, self.most)
        self.loops = False      # something came too close, and is left out
        self.lanes = self._lanes(to_border)
        self.nodes, self.heights = [], []
        # faces: as closely as the lanes are drawn
        self.loose = _LOOSE if ground.exact else \
            max(_LOOSE, 3.0 * FIT / max(self.most, FIT))
        self.false = set()      # nodes where nothing of the result ends

    def too_close(self, place, own=None, loose=_LOOSE):
        """Whether a place is nearer to the source than it should be. own:
        (piece, place on it) that it was measured from."""
        room, want, _foot = self._room(place, own, loose)
        return room < 1.0 - loose - _SAME / max(want, 1e-9)

    def _room(self, place, own, loose=_LOOSE, tight=True):
        """(how far a place is from the source, as a share of what it should
        be at least; that distance; where), for the worst of its places but
        the one it was measured from. tight: that one may not be nearest."""
        found = (math.inf, 1.0, None)
        arms = self.source.seen - place
        far = np.linalg.norm(arms, axis=1)
        n = len(far)
        most = self.most
        # to each stretch between two of them
        steps = np.diff(self.source.seen, axis=0)
        size = np.einsum("ij,ij->i", steps, steps)
        share = np.clip(-np.einsum("ij,ij->i", arms[:-1], steps)
                        / np.maximum(size, 1e-300), 0.0, 1.0)
        gap = np.linalg.norm(arms[:-1] + share[:, None] * steps, axis=1)
        close = gap - 0.02 * np.sqrt(size) < most
        if self.seen_from and own is not None:
            source = self.source
            close &= ~source.over(source.gone[:-1], source.turned[:-1],
                                  source.high[:-1], source.lies(own))
        for i in np.nonzero(close)[0]:
            around = gap[max(i - 1, 0):i + 2]
            if gap[i] > around.min():
                continue
            foot, short = self.source.foot(place, max(i - 1, 0),
                                           min(i + 2, n - 1))
            want = self.slant * abs(
                self.distance(self.pieces[foot[0]].share(foot[1])))
            if short > 1.1 * want or short >= found[0] * want:
                continue
            if own is not None and np.linalg.norm(
                    self.source.place(foot) - self.source.place(own)) \
                    < 1e-3 * want:
                continue
            if short < want * (1.0 - loose) and not (
                    self.ground.exact or self.ground.straight):
                if not tight and own is not None and \
                        self.source.same_dip(gap, i, own):
                    continue
                short = self.source.way_to(foot, place, short)
            found = min(found, (short / max(want, 1e-300), want, foot),
                        key=lambda f: f[0])
        return found

    # -- lanes ---------------------------------------------------------------

    def _along(self, piece):
        ground, height = self.ground, self.height

        def at(x):
            spot, way = ground.along(piece, x)
            if way is None:
                return None
            d = self.distance(piece.share(x)) if not self.constant else \
                self.distance(0.0)
            return ground.go(spot, ground.side(spot, way), d)
        kind, center = "free", None
        if ground.exact and self.constant:
            kind = ground.kind(piece.curve)
            if kind == "circle":
                center = ground.spot(piece.curve.Location).point
        lane = Lane(at, kind, piece, lambda x: height(piece.at(x)[1]),
                    center)
        number = self.pieces.index(piece)
        lane.own = lambda x: (number, x)
        if kind != "line":
            lane.turns = lambda spots: self._turns(lane, piece, spots)
        return lane

    def _turns(self, lane, piece, spots):
        """(whether the lane runs backwards at first, where it turns round):
        the source bends there as tightly as the distance."""
        ground = self.ground
        if ground.exact:
            def speed(x):
                t, _p = piece.at(x)
                one, two = (ground.plane.way(v)
                            for v in piece.curve.getD2(t)[1:])
                size = math.hypot(*one)
                if size < 1e-12:
                    return 1.0
                bend = (one[0] * two[1] - one[1] * two[0]) / size ** 3
                if piece.last < piece.first:
                    bend = -bend
                return 1.0 + bend * self.distance(
                    0.0 if self.constant else piece.share(x))
            xs = [float(x) for (a, _s), (b, _t) in zip(spots, spots[1:])
                  for x in np.linspace(a, b, 9)[:-1]] + [spots[-1][0]]
        else:
            def speed(x):
                h = 1e-4
                low, high = max(x - h, 0.0), min(x + h, 1.0)
                one, two = lane.at(low), lane.at(high)
                if one is None or two is None:
                    return 1.0
                _s, way = ground.along(piece, x)
                return 1.0 if way is None else (
                    (two.point - one.point) @ way) / (
                    (high - low) * piece.size)
            known = []
            for (a, one), (b, two) in zip(spots, spots[1:]):
                if one is None or two is None:
                    continue
                _s, way = ground.along(piece, (a + b) / 2)
                if way is not None:
                    known.append(((a + b) / 2, ((two.point - one.point) @ way)
                                  / ((b - a) * piece.size)))
            if not known or min(known, key=lambda k: k[1])[1] > 0.2:
                return False, []
        if ground.exact:
            known = [(x, speed(x)) for x in xs if lane.low <= x <= lane.high]
        if lane.kind == "circle":
            return known[0][1] < 0, []
        more = []       # dips between two places
        for (a, f), (b, g), (c, h) in zip(known, known[1:], known[2:]):
            if g > min(f, h) or g < 0 or g > 0.5 and not ground.exact:
                continue
            for _ in range(24 if ground.exact else 8):  # its lowest place
                one, two = (2 * a + c) / 3, (a + 2 * c) / 3
                a, c = (a, two) if speed(one) < speed(two) else (one, c)
            more.append(((a + c) / 2, speed((a + c) / 2)))
        known = sorted({*known, *more})
        out = []
        for (a, f), (b, g) in zip(known, known[1:]):
            if (f < 0) == (g < 0):
                continue
            for _ in range(50 if ground.exact else 14):
                middle = (a + b) / 2
                a, b = (middle, b) if (speed(middle) < 0) == (f < 0) else \
                    (a, middle)
            if lane.low + 1e-9 < a < lane.high - 1e-9:
                out.append(a)
        return known[0][1] < 0, out

    def _ahead(self, lane, size, backwards):
        """A lane going straight on from the end of another one, or back
        from its start."""
        ground, x = self.ground, lane.low if backwards else lane.high
        start, up = lane.at(x), lane.height(x)
        if self.constant:
            way = ground.forward(start, start.way)
        else:
            slope = lane.line(x, 1)
            way = ground.tangent(start, slope) if ground.exact is False \
                else slope / np.linalg.norm(slope)

        def at(x):
            return ground.walk(start, way,
                               size * (x - 1.0 if backwards else x))
        new = Lane(at, "line" if ground.exact else "free",
                   height=lambda x: up)
        if lane.own:
            own = lane.own(x)
            new.own = lambda x: own
        return new

    def _fan(self, start, before, angle):
        """An arc around a corner."""
        ground, d, up = self.ground, self._corner_distance, self._up
        side = ground.side(start, before)

        def at(x):
            return ground.around(
                start, ground.turned(start, side, angle * x), d)
        return Lane(at, "circle" if ground.exact else "free",
                    height=lambda x: up, center=start.point)

    def _lanes(self, to_border):
        main = [self._along(p).drawn() for p in self.pieces]
        out = []
        count = len(main)
        if not self.closed and to_border and main[0]:
            out += self._to_border(main[0][0], True)
        for i, lanes in enumerate(main):
            out += lanes
            j = (i + 1) % count
            if j <= i and not self.closed or not lanes or not main[j]:
                continue
            one, two = lanes[-1], main[j][0]
            if one.high < 1.0 or two.low > 0.0:
                continue        # the surface ended in between
            out += self._corner(one, two, self.pieces[i], self.pieces[j])
        if not self.closed and to_border and main[-1]:
            more = self._to_border(main[-1][-1], False)
            if more:
                out[-1].joined = True
            out += more
        if out and not self.closed:
            out[-1].joined = False
        return out

    def _corner(self, one, two, before, after):
        """The lanes between two others; the two are cut where they meet."""
        spot, a = self.ground.along(before, 1.0)
        next_spot, b = self.ground.along(after, 0.0)
        if a is None or b is None:
            return []
        d = self._corner_distance = self.distance(before.share(1.0))
        self._up = self.height(before.at(1.0)[1])
        angle = self.ground.angle(spot, a, next_spot, b)  # towards the side
        gap = np.linalg.norm(one.rows[-1] - two.rows[0])
        if gap < 0.1 * FIT:
            one.joined = True
            one.smooth = abs(angle) < 1e-6
            return []
        if angle * d > 0:       # they cross
            met = not one.folded and not two.folded and \
                not self.crossed and self._met(one, two, d, angle)
            if met:
                one.cut(high=met[0])
                two.cut(low=met[1])
                one.joined = True
            return []
        reach = abs(d * math.tan(angle / 2.0)) if \
            abs(angle) < math.pi - 1e-3 else math.inf
        if not self.round and reach < _SHARPEST * abs(d):
            new = self._tip(one, two, reach)
            if new:
                one.joined = True
                return new
        if not self.round:
            self.bevelled = True
        fan = self._fan(spot, a, angle)
        fan.own = one.own and (lambda _x, own=one.own(1.0): own)
        if self.ground.exact:
            lanes = fan.drawn()
        else:
            lanes = self._round(fan)
        if lanes:
            one.joined = lanes[-1].joined = True
        else:
            self.open = True
        return lanes

    def _round(self, fan):
        """A round corner on faces, where there may be a fold in between:
        drawn from both ends up to where the two meet."""
        for count in (2, 5):
            front, back = fan.from_both_ends(count)
            if back is None:
                return front
            if front and back and self._cut_where_they_meet(front, back):
                for lane in front + back:
                    lane.joined = True
                return front + back
        return []

    def _met(self, one, two, d, angle):
        """Where two lanes cross near the corner between them, or None."""
        reach = abs(d * math.tan(angle / 2.0)) if \
            abs(angle) < math.pi - 1e-3 else math.inf
        x = 1.0 - reach / one.piece.size
        y = reach / two.piece.size
        if x < 0.0 or y > 1.0:
            return None
        found = self._crossing(one, x, two, y)
        if found is None or not (one.low < found[0] < 1.0 and
                                 0.0 < found[1] < two.high) or max(
                (1.0 - found[0]) * one.piece.size,
                found[1] * two.piece.size) > 3.0 * reach + 0.3 * abs(d):
            return None     # or another one, further off
        return found

    def _tip(self, one, two, reach):
        """The lanes that go on from a corner until they meet."""
        straight = self._in_line(one, two)
        if straight:
            return straight
        exact = self.ground.exact and self.constant
        for factor in (1.0,) if exact else (1.5, 4.0):
            new = [self._ahead(one, factor * reach, False).drawn(),
                   self._ahead(two, factor * reach, True).drawn()]
            if not all(new) or new[0][0].low > 0.0 or \
                    new[1][-1].high < 1.0:
                return None
            if not exact and not self._cut_where_they_meet(*new):
                continue
            new = new[0] + new[1]
            for lane in new:
                lane.joined = True
            return new
        return None     # an arc instead

    def _in_line(self, one, two):
        """One lane from the end of another to the start of the next, where
        these go straight towards each other."""
        ground = self.ground
        start, goal = one.at(one.high), two.at(two.low)
        found = None if ground.exact else ground.way(start, goal.point)
        if not found:
            return None
        size, way = found
        for spot, lane, x, to in ((start, one, one.high, way),
                                  (goal, two, two.low, None)):
            if to is None:
                to = ground.walk(start, way, size).way
            ahead = ground.tangent(spot, lane.line(x, 1))
            if ahead is None or ahead @ to < math.cos(_IN_LINE):
                return None
        up, down = one.height(one.high), two.height(two.low)
        lanes = Lane(lambda x: ground.walk(start, way, size * x), "free",
                     height=lambda x: up + (down - up) * x).drawn()
        for lane in lanes:
            lane.joined = True
        return lanes

    def _cut_where_they_meet(self, ones, twos):
        """Shorten two rows of lanes, the first at its end, the second at
        its start; False if they do not meet."""
        near = []
        for i, one in enumerate(ones):
            for j, two in enumerate(twos):
                far = np.linalg.norm(one.rows[:, None] - two.rows[None],
                                     axis=2)
                m, n = np.unravel_index(far.argmin(), far.shape)
                near.append((i - j, far[m, n], i, j, one.xs[m], two.xs[n]))
        for _order, _far, i, j, x, y in sorted(near):   # the first meeting
            met = self._crossing(ones[i], x, twos[j], y)
            if met is None or i == 0 and met[0] < 1e-9 or \
                    j == len(twos) - 1 and met[1] > 1.0 - 1e-9:
                continue
            del ones[i + 1:], twos[:j]
            for lanes, end, want in ((ones, -1, {"high": met[0]}),
                                     (twos, 0, {"low": met[1]})):
                lane, x = lanes[end], next(iter(want.values()))
                if min(x - lane.low, lane.high - x) > 1e-9:
                    lane.cut(**want)
                elif (x - lane.low < 1e-9) == (end == -1):
                    lanes.pop(end)      # nothing of this one is left
            if ones and twos:
                return True
            return False
        return False

    def _to_border(self, lane, start):
        """The lane from an open end to where the faces end."""
        size = 0.25 * self._extent()
        probe = self._ahead(lane, size, start)

        def on(share):
            spot = probe.at(1.0 - share if start else share)
            return spot is not None and self.ground.holds(spot)
        if not on(0.0) or not on(1e-6):
            return []
        low, high = 0.0, None
        for k in range(1, 65):
            if on(k / 16.0):
                low = k / 16.0
            else:
                high = k / 16.0
                break
        if high is None:
            self.unended = True
            return []
        for _ in range(45):
            middle = (low + high) / 2
            low, high = (middle, high) if on(middle) else (low, middle)
        lanes = self._ahead(lane, size * low, start).drawn()
        for lane in lanes:
            lane.joined = True
        return lanes

    def _extent(self):
        faces = [self.ground.face] if self.ground.exact else \
            self.ground.faces
        return Part.Compound(faces).BoundBox.DiagonalLength

    # -- crossings -----------------------------------------------------------

    def _crossing(self, one, x, two, y):
        """(x, y) where two lanes cross, from places near it; or None.
        First on the curves through their places, then exactly."""
        size = max(np.ptp(one.rows, axis=0).max(),
                   np.ptp(two.rows, axis=0).max(), 1e-9)
        for exact, rounds in ((False, 25), (True, 12)):
            for _ in range(rounds):
                if exact:
                    a, b = one.at(x), two.at(y)
                    if a is None or b is None:
                        return None
                    p, q = a.point, b.point
                    if np.linalg.norm(q - p) < 1e-10 * size:
                        return x, y
                else:
                    p, q = one.line(x), two.line(y)
                slopes = np.stack((one.line(x, 1), -two.line(y, 1)), axis=1)
                step = np.linalg.lstsq(slopes, q - p, rcond=1e-12)[0]
                if not np.isfinite(step).all():
                    return None
                most = np.abs(step).max()
                old = x, y
                x, y = (min(max(v + d / max(1.0, most / 0.1), lane.low),
                            lane.high)
                        for v, d, lane in ((x, step[0], one),
                                           (y, step[1], two)))
                if max(abs(x - old[0]), abs(y - old[1])) < 1e-12:
                    break
            a, b = (one.at(x).point, two.at(y).point) if exact else \
                (one.line(x), two.line(y))
            near = 1e-6 * size + 1e-7 if exact else 1e-4 * size + 20 * FIT
            if min(x - one.low, one.high - x, y - two.low,
                   two.high - y) < 1e-9:    # at an end, maybe on a fold
                near = max(near, 2 * FIT)
            if np.linalg.norm(a - b) > near:
                return None
        return x, y

    def _crossings(self):
        """[(lane, x, lane, y)] of all places where the lanes cross."""
        ends, who, lies = [], [], []
        for k, lane in enumerate(self.lanes):
            if lane.folded:
                continue
            xs, rows = self._finely(lane)
            for i in range(len(xs) - 1):
                ends.append((rows[i], rows[i + 1]))
                who.append((k, i, xs[i], xs[i + 1]))
                if self.seen_from:
                    lies.append(self.source.lies(
                        lane.own((xs[i] + xs[i + 1]) / 2)))
        if not ends:
            return []

        def add(out, found):
            if found and all(f[0] != found[0] or f[2] != found[2] or
                             abs(f[1] - found[1]) > 1e-7 or
                             abs(f[3] - found[3]) > 1e-7 for f in out):
                out.append(found)
        ends = np.array(ends)
        start, step = ends[:, 0], ends[:, 1] - ends[:, 0]
        size = np.linalg.norm(step, axis=1)
        low = ends.min(axis=1) - 0.1 * size[:, None]
        high = ends.max(axis=1) + 0.1 * size[:, None]
        lies, out, steep = np.array(lies), [], []
        for m in range(len(ends)):
            near = m + 1 + np.nonzero(
                (low[m + 1:] <= high[m]).all(axis=1) &
                (high[m + 1:] >= low[m]).all(axis=1))[0]
            if self.seen_from and len(near):    # not what passes over it
                over = self.source.over(*lies[near].T, lies[m])
                folds = [self._round_a_fold(who[m][0], who[n][0])
                         for n in near[over]]
                steep += [(m, n) for n in near[over][folds]]
                near = near[~over]
            if not len(near):
                continue
            for n, s1, t1 in self._hits(start, step, size, m, near):
                add(out, self._confirmed(who[m], s1, who[n], t1))
        # where the lane goes on after a fold, much higher or lower: only the
        # first meeting closes the fold
        closing = {}
        for m, n in steep:
            for _n, s1, t1 in self._hits(start, step, size, m,
                                         np.array([n])):
                found = self._confirmed(who[m], s1, who[n], t1)
                if found:
                    (k, x, n, y), last = found, len(self.lanes) - 1
                    gap = self.lanes[k].high - x + y - self.lanes[n].low \
                        if n - k != last - 1 or last == 2 else \
                        x - self.lanes[k].low + self.lanes[n].high - y
                    if gap < closing.get((k, n), (math.inf,))[0]:
                        closing[k, n] = gap, found
        for _gap, found in closing.values():
            self.steep = True
            add(out, found)
        return out

    @staticmethod
    def _hits(start, step, size, m, near):
        """[(number, share, share)] of the straight lines, of some, that
        another one crosses or nearly."""
        d, e = step[m], step[near]
        w = start[near] - start[m]
        a, b, c = d @ d, e @ d, np.einsum("ij,ij->i", e, e)
        p, q = w @ d, np.einsum("ij,ij->i", w, e)
        det = a * c - b * b
        with np.errstate(divide="ignore", invalid="ignore"):
            s = (p * c - q * b) / det
            t = (p * b - q * a) / det
            gap = np.linalg.norm(w + t[:, None] * e - s[:, None] * d, axis=1)
        hit = (det > 1e-12 * a * c) & (s > -0.1) & (s < 1.1) & \
            (t > -0.1) & (t < 1.1) & \
            (gap < 0.2 * np.minimum(size[m], size[near]) + 1e-9)
        return zip(near[hit], s[hit], t[hit])

    def _round_a_fold(self, k, n):
        """Whether there is nothing but a fold between two lanes."""
        count = len(self.lanes)
        return any(self.lanes[(i + 1) % count].folded
                   and (i + 2) % count == j and (self.closed or i + 2 == j)
                   for i, j in ((k, n), (n, k)))

    def _finely(self, lane):
        """(params, places) of a lane, so many that straight lines between
        them follow it."""
        xs, rows = np.array(lane.xs, dtype=float), np.array(lane.rows)
        if lane.kind == "line":
            return xs[[0, -1]], rows[[0, -1]]
        near = max(2e-4 * self.most, 2 * FIT)
        for _ in range(6):
            middle = (xs[:-1] + xs[1:]) / 2
            places = np.array([lane.line(x) for x in middle])
            off = np.linalg.norm(places - (rows[:-1] + rows[1:]) / 2, axis=1)
            at = np.nonzero((off > near) & (np.diff(xs) > 1e-7))[0]
            if not len(at) or len(xs) > 4 * _MOST:
                break
            xs = np.insert(xs, at + 1, middle[at])
            rows = np.insert(rows, at + 1, places[at], axis=0)
        return xs, rows

    def _confirmed(self, first, s, second, t):
        (k, i, a, b), (n, j, c, d) = first, second
        one, two = self.lanes[k], self.lanes[n]
        if k == n and abs(i - j) <= 1:
            return None
        x, y = a + s * (b - a), c + t * (d - c)
        found = self._crossing(one, min(max(x, one.low), one.high), two,
                               min(max(y, two.low), two.high))
        if found is None:
            return None
        x, y = found
        if k == n and abs(x - y) < 1e-6:
            return None
        last = len(self.lanes) - 1
        follows = one.joined and (n == k + 1) or \
            two.joined and k == 0 and n == last
        if follows:     # the joint itself is no crossing
            a = one.at(x).point
            joint = one.rows[-1] if n == k + 1 and one.joined else \
                two.rows[-1]
            if np.linalg.norm(a - joint) < 20 * FIT:
                return None
        if k == n and self.closed and len(self.lanes) == 1 and \
                min(x, y) < 1e-6 and max(x, y) > 1.0 - 1e-6:
            return None
        return k, x, n, y

    # -- what is left --------------------------------------------------------

    def _borders(self):
        """Places where a lane passes the border of the faces."""
        out = []
        if self.ground.exact:
            return out
        for k, lane in enumerate(self.lanes):
            on = lane.ons
            for i in range(len(on) - 1):
                if on[i] == on[i + 1]:
                    continue
                a, b = lane.xs[i], lane.xs[i + 1]
                for _ in range(45):
                    middle = (a + b) / 2
                    spot = lane.at(middle)
                    same = (spot is not None and spot.on) == on[i]
                    a, b = (middle, b) if same else (a, middle)
                out.append((k, a if on[i] else b))
        return out

    def _split(self, run):
        """A stretch cut where it begins or stops being too close to the
        source. Beside an open end, and where the source comes back with its
        other side, that happens without a crossing."""
        known = []
        for part, (k, a, b, _s, _e) in enumerate(run):
            lane = self.lanes[k]
            xs = self._looked_at(lane, a, b)
            room = [self._room_at(lane, x) for x in xs]
            for i in range(1, len(xs) - 1):     # a dip between two places
                if not 1.0 - self.loose <= room[i] < 1.05 or \
                        room[i] > min(room[i - 1], room[i + 1]):
                    continue
                low, high = xs[i - 1], xs[i + 1]
                for _ in range(14 if self.ground.exact else 8):
                    one, two = (2 * low + high) / 3, (low + 2 * high) / 3
                    if self._room_at(lane, one) < self._room_at(lane, two):
                        high = two
                    else:
                        low = one
                known.append((part, (low + high) / 2, self._crowded(
                    lane, (low + high) / 2)))
            known += [(part, x, r < 1.0 - self.loose - _SAME)
                      for x, r in zip(xs, room)]
        known.sort(key=lambda k: k[:2])
        out, rest = [], list(run)
        for (part, a, one), (other, b, two) in zip(known, known[1:]):
            if one == two:
                continue
            lane = self.lanes[run[part][0]]
            if other != part:       # before or after the joint
                end = run[part][2]
                if self._crowded(lane, end, 0.0) != one:
                    b = end
                else:
                    part, a = other, run[other][1]
                    lane = self.lanes[run[other][0]]
            for _ in range(40 if self.ground.exact else 22):
                middle = (a + b) / 2
                same = self._crowded(lane, middle, 0.0) == one
                a, b = (middle, b) if same else (a, middle)
            x, node = b if one else a, len(self.nodes)
            self.nodes.append(lane.at(x).point)
            self.heights.append(lane.height(x))
            if self._under_a_tip(lane, x):
                self.false.add(node)
            at = part - (len(run) - len(rest))
            k, low, high, start, end = rest[at]
            if not low < x < high:
                continue
            out.append(rest[:at] + [(k, low, x, start, node)])
            rest = [(k, x, high, node, end)] + rest[at + 1:]
        return out + [rest]

    def _looked_at(self, lane, a, b):
        """Where to look at a stretch of a lane: evenly, and where it passes
        the ends and joints of the source."""
        size = lane.length() * (b - a) / (lane.high - lane.low)
        rim = min(1e-3, 1e-3 * self.most / max(size, 1e-9)) * (b - a)
        xs = [float(x) for x in lane.xs if a + rim < x < b - rim]
        count = int(min(max(4 * size / max(self.most, 1e-9), 12),
                        200 if self.ground.exact else 40))
        if len(xs) < count:
            xs = [float(x) for x in np.linspace(a, b, count + 2)[1:-1]]
        rows = np.array([lane.line(x) for x in xs])
        places = [self.source.seen[i] for i, (_n, x)
                  in enumerate(self.source.where) if x in (0.0, 1.0)]
        more = []
        for place in places:
            far = np.linalg.norm(rows - place, axis=1)
            i = int(np.argmin(far))
            if far[i] > 2 * self.most:
                continue
            low, high = xs[i - 1] if i else a, xs[i + 1] \
                if i + 1 < len(rows) else b
            for _ in range(20):
                one, two = (2 * low + high) / 3, (low + 2 * high) / 3
                if np.linalg.norm(lane.line(one) - place) < \
                        np.linalg.norm(lane.line(two) - place):
                    high = two
                else:
                    low = one
            middle = (low + high) / 2
            if a + rim < middle < b - rim:
                more.append(middle)
        return sorted({a + rim, *xs, *more, b - rim})

    def _under_a_tip(self, lane, x):
        """Whether a stretch gets too close to a sharp corner there: what
        follows is still covered by the tip of that corner."""
        if self.round:
            return False
        _room, _want, foot = self._room_of(lane, x)
        return foot is not None and not self.source.at_end(foot) and \
            any(abs(foot[1] - end) * self.pieces[foot[0]].size < 1e-5
                for end in (0.0, 1.0)) and len(self.pieces) > 1

    def _room_at(self, lane, x):
        return self._room_of(lane, x)[0]

    def _room_of(self, lane, x, loose=_LOOSE):
        # only where it gets slow can it be about to turn round
        tight = lane.tight and np.linalg.norm(lane.line(x, 1)) \
            < 0.5 * lane.piece.size
        return self._room(self._place(lane, x),
                          lane.own(x) if lane.own else None, loose, tight)

    def _place(self, lane, x):
        """A place of a lane: on faces the drawn one, which is found
        sooner."""
        return lane.at(x).point if self.ground.exact else lane.line(x)

    def _crowded(self, lane, x, loose=None):
        loose = self.loose if loose is None else loose
        room, want, _foot = self._room_of(lane, x, loose)
        return room < 1.0 - loose - _SAME / max(want, 1e-9)

    def stretches(self):
        """The lanes cut at every crossing, without what is too close to the
        source or beside the faces: lists of (lane, from, to, start node,
        end node), a node being a place where a cut was made, or None."""
        if not self.lanes:
            return []
        cuts = {k: [] for k in range(len(self.lanes))}
        for k, x, n, y in self._crossings():
            node = len(self.nodes)
            self.nodes.append((self.lanes[k].at(x).point
                               + self.lanes[n].at(y).point) / 2)
            self.heights.append((self.lanes[k].height(x)
                                 + self.lanes[n].height(y)) / 2)
            cuts[k].append((x, node))
            cuts[n].append((y, node))
        for k, x in self._borders():
            self.nodes.append(self.lanes[k].at(x).point)
            self.heights.append(self.lanes[k].height(x))
            cuts[k].append((x, len(self.nodes) - 1))
        runs, now, carried = [], [], None
        for k, lane in enumerate(self.lanes):
            x, start, carried = lane.low, carried, None
            if lane.folded:
                if now:
                    runs.append(now)
                now = []
                continue
            for y, node in sorted(cuts[k]):
                if y - x > 1e-9:
                    now.append((k, x, y, start, node))
                elif now and now[-1][4] is None:
                    now[-1] = (*now[-1][:4], node)
                if now:
                    runs.append(now)
                now, x, start = [], y, node
            if lane.high - x > 1e-9:
                now.append((k, x, lane.high, start, None))
            elif lane.joined:
                carried = start     # the next one starts at the cut
            if not lane.joined:
                if now:
                    runs.append(now)
                now = []
        if now:     # goes on at the start
            if runs and runs[0][0][0] == 0 and runs[0][0][3] is None:
                runs[0] = now + runs[0]
            else:
                runs.append(now)
        if not self.closed or self.crossed:
            runs = [part for run in runs for part in self._split(run)]
        return self._whole(self._once(
            [run for run in runs if not self._at_a_cusp(run)
             and self._good(run)]))

    def _whole(self, runs):
        """Without crumbs: what is left alone between two places that are
        too close, and is short compared with the distance."""
        def nodes(run):
            return {run[0][3], run[-1][4]} - {None}

        def size(run):
            return sum(self.lanes[k].length() * (b - a) / (
                self.lanes[k].high - self.lanes[k].low)
                for k, a, b, _s, _e in run)
        out = []
        for run in runs:
            mine = nodes(run)
            if mine and size(run) < self.most / 8 and not any(
                    mine & nodes(other) for other in runs
                    if other is not run):
                self.loops = True
            else:
                out.append(run)
        return out

    def _at_a_cusp(self, run):
        """Whether a stretch leads from a cut to where its lane turns round:
        that is always too close, if only by a hair."""
        count = len(self.lanes)
        for node, other, (k, *_), step in (
                (run[-1][4], run[0][3], run[-1], 1),
                (run[0][3], run[-1][4], run[0], -1)):
            n = k + step
            if node is None and other is not None and (
                    self.closed or 0 <= n < count):
                n %= count
                if self.lanes[n].folded and \
                        self.lanes[k if step == 1 else n].joined:
                    return True
        return False

    def _once(self, runs):
        """Without the stretches that lie on another one: two straight
        sides in line both reach over a notch that the distance closes."""
        out, seen = [], []
        for run in runs:
            (k, a, *_), (n, _a, b, *_) = run[0], run[-1]
            (m, c, d, *_) = run[len(run) // 2]
            ends = [self.lanes[k].line(a), self.lanes[n].line(b)]
            middle = self.lanes[m].line((c + d) / 2)
            if run[0][3] is not None and run[-1][4] is not None and any(
                    len(run) == count and
                    np.linalg.norm(middle - there) < 20 * FIT and
                    min(np.abs(np.subtract(ends, two)).max(),
                        np.abs(np.subtract(ends[::-1], two)).max())
                    < 20 * FIT for count, there, two in seen):
                continue
            seen.append((len(run), middle, ends))
            out.append(run)
        return out

    def _good(self, run):
        """Whether a stretch belongs to the result, judged in three
        places."""
        if run[0][3] in self.false or run[-1][4] in self.false:
            self.loops = True
            return False
        sizes, places = [], []
        for k, a, b, _s, _e in run:
            lane = self.lanes[k]
            xs = np.linspace(a, b, 9)
            rows = np.array([lane.line(x) for x in xs])
            sizes.append(np.linalg.norm(np.diff(rows, axis=0), axis=1))
            places.append((lane, xs))
        whole = sum(s.sum() for s in sizes)
        if whole < 20 * FIT:    # nothing to draw: its ends are one place
            start, end = run[0][3], run[-1][4]
            if start is not None and end is not None:
                self.nodes[end] = self.nodes[start]
                self.heights[end] = self.heights[start]
            return False
        for share in (0.5, 0.21, 0.83):
            left = share * whole
            for size, (lane, xs) in zip(sizes, places):
                if left <= size.sum() or lane is places[-1][0]:
                    gone = np.concatenate(([0.0], np.cumsum(size)))
                    x = np.interp(left, gone, xs)
                    break
                left -= size.sum()
            spot = lane.at(float(x))
            if spot is None or not spot.on:
                self.beside = True
                return False
            own = lane.own(float(x)) if lane.own else None
            if self.too_close(spot.point, own):
                self.loops = True
                return False
        return True

    # -- drawing -------------------------------------------------------------

    def edges(self, run):
        """The edges of a stretch, in space."""
        loop = run[0][3] is None and run[-1][4] is None and \
            self.closed and self.lanes[run[-1][0]].joined and \
            (run[-1][0] + 1) % len(self.lanes) == run[0][0]
        count = len(run)
        places, highs = [], []      # of each joint: before run[i]
        for i in range(count + 1):
            before = run[i - 1] if i or loop else None
            after = run[i % count] if i < count or loop else None
            node = after[3] if i < count else before[4]
            known = [(self.lanes[part[0]], x) for part, x in (
                (before, before and before[2]), (after, after and after[1]))
                if part]
            places.append(self.nodes[node] if node is not None else
                          known[0][0].at(known[0][1]).point)
            highs.append(self.heights[node] if node is not None else
                         sum(lane.height(x) for lane, x in known)
                         / len(known))
        out = []
        for i, (k, a, b, _s, _e) in enumerate(run):
            lane = self.lanes[k]
            whole = loop and count == 1
            out.append(self._edge(lane, a, b, places[i:i + 2],
                                  highs[i:i + 2], whole))
        return self._straightened(out, [self.lanes[part[0]] for part in run],
                                  loop)

    @staticmethod
    def _straightened(edges, lanes, loop):
        """A line and what makes it longer, up to a corner, as one line."""
        left = []       # (edge, whether it only makes one longer)
        for edge, lane in zip(edges, lanes):
            left.append((edge, lane.kind == "line" and lane.piece is None))

        def one(first, second):
            a, b = first[0], second[0]
            if not (first[1] or second[1]) or not all(
                    isinstance(e.Curve, Part.Line) for e in (a, b)):
                return None
            start, middle, end = (a.Vertexes[0].Point, a.Vertexes[-1].Point,
                                  b.Vertexes[-1].Point)
            if (end - start).Length < 1e-7 or \
                    middle.distanceToLine(start, end - start) > 1e-9 or \
                    (middle - start).dot(end - middle) < 0:
                return None
            return Part.makeLine(start, end), first[1] and second[1]

        i = 0
        while i < len(left) and len(left) > 2 - (not loop):
            j = (i + 1) % len(left)
            if j == 0 and not loop:
                break
            new = one(left[i], left[j])
            if new is None:
                i += 1
                continue
            left[i] = new
            del left[j]
            if j == 0:
                break
        return [edge for edge, _longer in left]

    def _edge(self, lane, a, b, places, highs, whole):
        put = self.ground.put
        led = [abs(h - lane.height(x)) > 1e-9
               for h, x in zip(highs, (a, b))]
        ends = [put(p, h) for p, h in zip(places, highs)]
        if lane.kind == "line" and not any(led):
            return Part.makeLine(*ends)
        lane = self._on_faces(lane, a, b)
        middle = (a + b) / 2
        if lane.kind == "circle" and not any(led) and \
                abs(lane.height(middle) - highs[0]) < 1e-9:
            center = put(lane.center, highs[0])
            if whole:
                return Part.makeCircle((ends[0] - center).Length, center,
                                       self.ground.plane.normal)
            return Part.Arc(ends[0], put(lane.at(middle).point, highs[0]),
                            ends[1]).toShape()
        height, xs = self._height(lane, a, b, highs)
        inner = sorted(float(x) for x in {*lane.xs, *xs}
                       if a + 1e-6 < x < b - 1e-6)
        if not inner:
            inner = [middle]
        points, xs = [ends[0]], [a]
        for x in inner:
            point = put(lane.line(x), height(x))
            if point.distanceToPoint(points[-1]) > 1e-6:
                points.append(point)
                xs.append(x)
        while len(points) > 2 and \
                points[-1].distanceToPoint(ends[1]) < 1e-6:
            points.pop()
            xs.pop()
        curve = Part.BSplineCurve()
        xs = [float(x) for x in (*xs, b)]
        if whole and lane.smooth:
            return smooth_spline.through(
                points, closed=True, params=xs).toShape()
        e = 1e-5 * (b - a)
        slopes = []
        for x, y in ((a, a + e), (b - e, b)):
            rise = (height(y) - height(x)) / e
            slopes.append(put(lane.line(a if x == a else b, 1), rise)
                          - put(np.zeros(len(places[0])), 0.0))
        curve.interpolate(points + [ends[1]], PeriodicFlag=False,
                          Parameters=xs, InitialTangent=slopes[0],
                          FinalTangent=slopes[1], Scale=False)
        return curve.toShape()

    @staticmethod
    def _on_faces(lane, a, b):
        """The lane from its places on the faces alone. Where it passes the
        border it has a kink, and a curve through places on both sides would
        end in a tiny curl there."""
        if lane.ons is None or lane.ons.all():
            return lane
        xs = [float(x) for x in np.linspace(a, b, 9)]
        spots = [lane.at(x) for x in xs]
        if any(spot is None for spot in spots):
            return lane
        inside = Lane(lane.at, lane.kind, lane.piece, lane.height,
                      lane.center)
        inside._fit(xs, spots)
        return inside

    def _height(self, lane, a, b, highs):
        """(the height along a stretch, led over to what the next one has at
        its ends; where to look at it)."""
        offs = [h - lane.height(x) for h, x in zip(highs, (a, b))]
        if max(map(abs, offs)) < 1e-9:
            return lane.height, ()
        size = lane.length() * (b - a) / (lane.high - lane.low)
        part = min(0.5, 2.0 * self.most / size)

        def at(x):
            s = (x - a) / (b - a)
            out = lane.height(x)
            for off, t in zip(offs, (s, 1.0 - s)):
                if t < part:
                    t /= part
                    out += off * (1.0 - t ** 3 * (10 - 15 * t + 6 * t * t))
            return out
        shares = [part * k / 8 for k in range(1, 9)]
        while shares[-1] < 0.3:     # and closer there than far away
            shares.append(1.5 * shares[-1])
        shares = np.array(shares)
        return at, a + (b - a) * np.concatenate((shares, 1.0 - shares))


def wires(edges):
    """Edges made into wires, one wire each where they hang together."""
    out = []
    for chain in Part.sortEdges(edges, 1e-5):
        try:
            out.append(Part.Wire(chain))
        except KERNEL_ERRORS:
            out += [Part.Wire([edge]) for edge in chain]
    return out
