"""A curve as it is seen along a direction, by heights.

The picture is two numbers for each place: how high it lies along an axis
in the picture, and how far across. A View is the picture cut into legs,
each of which only rises or only falls, and nodes between them: a highest or
lowest place, a joint, an end, or a stretch that runs level.
"""

import math
from bisect import bisect_right

import numpy as np

import Part

from .base import GenSurfError
from .loft_sections import Section
from .parallel import smooth_pieces
from .skin import array
from .smooth import basis

_TABLE = 48     # places of a leg that are looked up at once
_STRAIGHT = 1e-9    # of its size: a picture this close to a line is one


class Straight:
    """A straight piece of the picture, from 0 to 1."""
    period = None

    def __init__(self, start, end):
        self.start, self.way = start, end - start
        self.first, self.last = 0.0, 1.0

    def at(self, s, order=0):
        s = np.atleast_1d(s)
        if order == 0:
            return self.start + s[:, None] * self.way
        return np.tile(self.way * (order == 1), (len(s), 1))

    def level(self):
        return []


class Conic:
    """A circle or an ellipse: middle + x cos + y sin."""
    period = 2.0 * math.pi

    def __init__(self, middle, x, y, first, last):
        self.middle, self.x, self.y = middle, x, y
        self.first, self.last = first, last
        self.top = math.atan2(y[0], x[0])       # where it is highest
        self.rise = math.hypot(x[0], y[0])      # from its middle

    def at(self, s, order=0):
        s = np.atleast_1d(s) + 0.5 * math.pi * order
        out = np.outer(np.cos(s), self.x) + np.outer(np.sin(s), self.y)
        return out + self.middle if order == 0 else out

    def level(self):
        """Where it runs level."""
        k = math.ceil((self.first - self.top) / math.pi)
        out = []
        while self.top + k * math.pi < self.last:
            out.append(self.top + k * math.pi)
            k += 1
        return out


class Spline:
    """A B-spline in the picture. curve: the same in space."""

    def __init__(self, curve, whole, flat, first, last):
        self.curve, self.whole = curve, whole
        self.first, self.last = first, last
        self.period = last - first if whole.isPeriodic() and abs(
            last - first - whole.period()) < 1e-9 * (last - first) else None
        self.degree = curve.Degree
        self.weights = np.array(curve.getWeights())
        self.poles = flat(curve.getPoles())
        self.knots = np.repeat(curve.getKnots(), curve.getMultiplicities())
        self._rational = np.ptp(self.weights) > 1e-12 * self.weights.max()

    def _sum(self, s, order, data):
        if order > self.degree:
            return np.zeros((len(s), data.shape[1]))
        return basis(self.knots, s, order, self.degree) @ data

    def at(self, s, order=0):
        s = np.atleast_1d(s)
        if self.period:
            s = np.where((s < self.first) | (s > self.last), self.first
                         + (s - self.first) % self.period, s)
        s = np.clip(s, self.first, self.last)
        if not self._rational:
            return self._sum(s, order, self.poles)
        both = np.column_stack((self.poles * self.weights[:, None],
                                self.weights))
        d = [self._sum(s, k, both) for k in range(order + 1)]
        top, under = [x[:, :-1] for x in d], [x[:, -1:] for x in d]
        place = top[0] / under[0]
        if order == 0:
            return place
        slope = (top[1] - place * under[1]) / under[0]
        if order == 1:
            return slope
        return (top[2] - 2.0 * slope * under[1] - place * under[2]) \
            / under[0]

    def level(self):
        """Where the height neither rises nor falls: between two knots that
        is where a polynomial is zero."""
        size = 2 * self.degree - 1 if self._rational else self.degree
        k = np.arange(size + 1)
        spots = np.cos(math.pi * (k + 0.5) / (size + 1))
        turn = np.cos(math.pi * np.outer(k, k + 0.5) / (size + 1)) \
            * 2.0 / (size + 1)
        turn[0] /= 2.0
        knots = np.unique(self.knots)
        half = np.diff(knots) / 2.0
        middle = knots[:-1] + half
        s = middle[:, None] + half[:, None] * spots
        # the slope times the square of the weight has no fraction
        rate = self.at(s.ravel(), 1)[:, 0]
        if self._rational:
            rate = rate * self._sum(s.ravel(), 0,
                                    self.weights[:, None])[:, 0] ** 2
        found = rate.reshape(s.shape) @ turn.T
        least = 1e-13 * np.abs(found).max()
        out = list(knots[1:-1])
        for row, m, h in zip(found, middle, half):
            if abs(row[0]) > np.abs(row[1:]).sum():
                continue    # it cannot reach zero
            big = np.nonzero(np.abs(row) > least)[0]
            if not len(big) or big[-1] == 0:
                continue
            roots = np.polynomial.chebyshev.chebroots(row[:big[-1] + 1])
            out += [m + h * r.real for r in roots
                    if abs(r.imag) < 1e-4 and abs(r.real) <= 1.0]
        return [s for s in out if self.first < s < self.last]


class Leg:
    """A stretch that only rises, or only falls, from s0 to s1."""

    def __init__(self, k, piece, s0, s1, start, end):
        self.k, self.piece, self.s0, self.s1 = k, piece, s0, s1
        self.start, self.end = start, end
        self._table = self._lengths = None

    def goes_on_as(self, other):
        return self.k == other.k and (self.end[0] > self.start[0]) == (
            other.end[0] > other.start[0])

    def joined(self, other):
        return Leg(self.k, self.piece, self.s0, other.s1, self.start,
                   other.end)

    def set_heights(self, h0, h1):
        """The heights of its nodes, which differ a little from its own."""
        self.h0, self.h1 = h0, h1
        self.low, self.high = sorted((h0, h1))

    def param(self, heights):
        """Where it is at these heights."""
        share = (np.atleast_1d(heights) - self.h0) / (self.h1 - self.h0)
        share = np.clip(share, 0.0, 1.0)
        piece = self.piece
        if isinstance(piece, Straight):
            return self.s0 + (self.s1 - self.s0) * share
        goal = self.start[0] + (self.end[0] - self.start[0]) * share
        if isinstance(piece, Conic):
            angle = np.arccos(np.clip((goal - piece.middle[0]) / piece.rise,
                                      -1.0, 1.0))
            middle = (self.s0 + self.s1) / 2 - piece.top
            turn = 2.0 * math.pi * round(middle / (2.0 * math.pi))
            s = piece.top + turn + (angle if middle > turn else -angle)
        else:
            s = self._searched(goal)
        s = np.clip(s, min(self.s0, self.s1), max(self.s0, self.s1))
        return np.where(share <= 0.0, self.s0,
                        np.where(share >= 1.0, self.s1, s))

    def _searched(self, goal):
        if self._table is None:
            low, high = sorted((self.s0, self.s1))
            knots = np.unique(self.piece.knots)
            knots = knots[(knots > low) & (knots < high)]
            s = np.unique(np.concatenate((
                np.linspace(low, high, _TABLE), knots)))
            h = self.piece.at(s)[:, 0]
            if h[-1] < h[0]:
                s, h = s[::-1], h[::-1]
            self._table = s, np.maximum.accumulate(h)
        s, h = self._table
        i = np.clip(np.searchsorted(h, goal), 1, len(h) - 1)
        below, above = s[i - 1].copy(), s[i].copy()
        gap = h[i] - h[i - 1]
        x = below + (above - below) * np.clip(np.divide(
            goal - h[i - 1], gap, out=np.full(len(goal), 0.5),
            where=gap > 0), 0.0, 1.0)
        for _ in range(60):
            miss = self.piece.at(x)[:, 0] - goal
            below = np.where(miss <= 0, x, below)
            above = np.where(miss >= 0, x, above)
            rate = self.piece.at(x, 1)[:, 0]
            step = np.divide(miss, rate, out=np.full(len(x), np.inf),
                             where=rate != 0)
            new = x - step
            inside = (new - below) * (new - above) <= 0
            new = np.where(inside, new, (below + above) / 2)
            done = np.abs(new - x).max() <= 1e-15 * (abs(s[0]) + abs(s[-1]))
            x = new
            if done:
                break
        return x

    def place(self, heights):
        return self.piece.at(self.param(heights))

    def length(self, low=None, high=None):
        """How long its picture is, or the part between two heights."""
        if self._lengths is None:
            places = self.piece.at(np.linspace(self.s0, self.s1, 33))
            steps = np.linalg.norm(np.diff(places, axis=0), axis=1)
            share = (places[:, 0] - self.start[0]) / (self.end[0]
                                                      - self.start[0])
            self._lengths = share, np.concatenate(([0.0], np.cumsum(steps)))
        if low is None:
            return self._lengths[1][-1]
        ends = (np.array((low, high)) - self.h0) / (self.h1 - self.h0)
        return abs(np.diff(np.interp(ends, *self._lengths))[0])


class Node:
    """What lies between two legs. before, after: where the one arrives
    and the other leaves; they differ where the curve runs level between.
    through: the curve runs on smoothly, as one piece.
    level: the places it goes through there, if it runs level."""

    def __init__(self, before, after, through=False, level=()):
        self.before, self.after = before, after
        self.through = through
        ends = before[1], after[1]
        across = [place[1] for place in level]
        #: how far it runs beyond both of them, and straight back
        self.beyond = max([0.0, *(x - max(ends) for x in across),
                           *(min(ends) - x for x in across)])
        self.height = (before[0] + after[0]) / 2

    def side(self, after):
        return self.after if after else self.before


class View:
    """A wire as seen along a direction.

    up: the axis in the picture that heights are measured along, a unit
    vector square to the direction. legs[i] lies between nodes[i] and
    nodes[i + 1]; a closed curve has as many nodes as legs."""

    def __init__(self, wire, along, up, near):
        self.along, self.up, self.near = along, up, near
        self.across = np.cross(along, up)
        self.frame = np.stack((up, self.across), axis=1)
        section = Section.from_wire(wire)
        self.closed = section.closed
        self.pieces, self.turned = [], []
        for piece in smooth_pieces(section):
            seen = self._seen(piece.curve, *sorted((piece.first,
                                                    piece.last)))
            self.pieces.append(seen)
            self.turned.append(piece.last < piece.first)
        self._as_one_line()
        self._cut()

    def flat(self, points):
        return np.array([tuple(p) for p in points]) @ self.frame

    def _seen(self, curve, first, last):
        if isinstance(curve, Part.Line):
            return Straight(*self.flat((curve.value(first),
                                        curve.value(last))))
        if isinstance(curve, (Part.Circle, Part.Ellipse)):
            long, short = (curve.Radius,) * 2 if isinstance(
                curve, Part.Circle) else (curve.MajorRadius,
                                          curve.MinorRadius)
            seen = Conic(array(curve.Location) @ self.frame,
                         array(curve.XAxis) * long @ self.frame,
                         array(curve.YAxis) * short @ self.frame,
                         first, last)
        else:
            whole = curve if isinstance(curve, Part.BSplineCurve) else \
                curve.toBSpline(first, last)
            part = whole.copy()
            part.segment(first, last)
            seen = Spline(part, whole, self.flat, first, last)
        return self._straightened(seen)

    def _straightened(self, seen):
        """A line, if it looks like one and does not come back."""
        if isinstance(seen, Spline):
            places = seen.poles
        else:
            places = seen.at(np.linspace(seen.first, seen.last, 9))
        way = places[-1] - places[0]
        size = np.linalg.norm(way)
        if size < self.near:
            return seen
        off = (places - places[0]) @ np.stack((way, (-way[1], way[0])),
                                              axis=1) / size
        if np.abs(off[:, 1]).max() > _STRAIGHT * size or \
                (np.diff(off[:, 0]) < 0).any():
            return seen
        return Straight(places[0], places[-1])

    def _as_one_line(self):
        """A curve seen from its edge looks like a line that it runs over
        more than once: once is enough."""
        rows = np.concatenate([p.at(np.linspace(p.first, p.last, 33))
                               for p in self.pieces])
        middle = rows.mean(axis=0)
        _u, sizes, ways = np.linalg.svd(rows - middle, full_matrices=False)
        self.size = float(np.abs(rows - middle).max())
        if self.size < self.near:
            raise GenSurfError("seen-as-point", "seen along its direction it "
                               "is only a point, because it runs along it")
        if sizes[1] > _STRAIGHT * sizes[0] or len(self.pieces) == 1 and \
                isinstance(self.pieces[0], Straight):
            return
        ends = []
        for sign in (-1.0, 1.0):
            far = []
            for p in self.pieces:
                s = np.array([p.first, p.last, *self._furthest(p, ways[0])])
                far += list((p.at(s) - middle) @ ways[0])
            ends.append(middle + ways[0] * sign * max(sign * x for x in far))
        self.pieces, self.turned = [Straight(*ends)], [False]
        self.closed = False

    @staticmethod
    def _furthest(piece, way):
        """Where a piece that looks straight turns back."""
        if isinstance(piece, Conic):
            top = math.atan2(piece.y @ way, piece.x @ way)
            return [top + k * math.pi for k in range(-4, 5)
                    if piece.first < top + k * math.pi < piece.last]
        return piece.level() if isinstance(piece, Spline) else []

    def _cut(self):
        self.legs, gaps = [], [[]]      # gaps: what runs level between legs
        for k, (piece, turned) in enumerate(zip(self.pieces, self.turned)):
            stops = np.array([piece.first, *sorted(piece.level()),
                              piece.last])
            places = piece.at(stops)
            if turned:
                stops, places = stops[::-1], places[::-1]
            for i in range(len(stops) - 1):
                rise, across = places[i + 1] - places[i]
                if abs(rise) > self.near:
                    leg = Leg(k, piece, *stops[i:i + 2], *places[i:i + 2])
                    if self.legs and not gaps[-1] and \
                            self.legs[-1].goes_on_as(leg):
                        self.legs[-1] = self.legs[-1].joined(leg)
                    else:
                        self.legs.append(leg)
                        gaps.append([])
                elif abs(across) > self.near:
                    gaps[-1] += [places[i], places[i + 1]]
        if not self.legs:
            across = [p[1] for p in gaps[0]]
            self.nodes = [Node(gaps[0][int(np.argmin(across))],
                               gaps[0][int(np.argmax(across))])]
        elif self.closed:
            gaps[0] = gaps.pop() + gaps[0]
            self.nodes = [self._node(self.legs[i - 1], gap, leg)
                          for i, (gap, leg) in enumerate(
                              zip(gaps, self.legs))]
        else:
            self.nodes = [self._node(before, gap, after)
                          for before, gap, after in zip(
                              [None, *self.legs], gaps, [*self.legs, None])]

    def _node(self, before, ends, after):
        arrives = before.end if before is not None else \
            ends[0] if ends else after.start
        leaves = after.start if after is not None else \
            ends[-1] if ends else before.end
        through = False
        if before is not None and after is not None and not ends and \
                before.k == after.k:
            shift = before.s1 - after.s0
            if abs(shift) <= 1e-9 * abs(after.s1 - after.s0):
                through = True
            elif before.piece.period and len(self.pieces) == 1 and \
                    abs(abs(shift) - before.piece.period) < \
                    1e-9 * before.piece.period:
                a = before.piece.at(before.s1, 1)[0]
                b = after.piece.at(after.s0, 1)[0]
                through = a @ b > 0 and abs(a[0] * b[1] - a[1] * b[0]) < \
                    1e-7 * (a @ b)
        return Node(arrives, leaves, through, ends)

    def settle(self):
        """Once the heights of the nodes are known."""
        for i, leg in enumerate(self.legs):
            leg.set_heights(self.nodes[i].height,
                            self.nodes[(i + 1) % len(self.nodes)].height)

    def heights(self):
        found = [node.height for node in self.nodes]
        return min(found), max(found)


def level_out(views, near):
    """Nodes at almost the same height get the same one."""
    nodes = sorted((node for view in views for node in view.nodes),
                   key=lambda node: node.height)
    starts = []
    for node in nodes:
        if not starts or node.height - starts[-1] > near:
            starts.append(node.height)
    groups = [[] for _ in starts]
    for node in nodes:
        groups[bisect_right(starts, node.height) - 1].append(node)
    for group in groups:
        height = (group[0].height + group[-1].height) / 2
        for node in group:
            node.height = height
    for view in views:
        view.settle()
