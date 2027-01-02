"""Connected curves as one path, cut into smooth pieces.

``chains`` puts edges in order, also where their ends do not quite meet. A
Chain is walked one way, piece after piece; between two pieces is a joint,
and ``Break`` says how far that joint is from smooth: by its gap, by the
angle there, or by how much the curvature jumps. Splines are cut where they
have such a place inside.

``apart`` is the distance between two paths that run side by side, measured
from both, with the place where it is largest.
"""

import math
from collections import namedtuple

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS, GenSurfError
from .rolling import cross
from .skin import array

_TOP = 0.5          # of the largest distance: what is looked at more closely
_TOPS = 40
GAP, ANGLE, JUMP = "gap", "angle", "jump"

_NO_GAP = 1e-7      # mm
_NO_ANGLE = 1e-3    # degrees
_NO_JUMP = 1e-3     # of the larger curvature
_UNSEEN = 1e-7      # mm: what a jump moves the curve over its next piece
_INSIDE = 1e-9      # of a spline's piece: where its end is asked about
_SHORTEST = 1e-7    # mm: an edge shorter than this is none

#: a place of a curve: where, which way (unit), and the curvature vector
Frame = namedtuple("Frame", "place way bend")


class Piece:
    """A smooth piece of a curve, walked from first to last (which may be
    the smaller parameter). even: the parameter grows with the length, if
    only nearly."""

    def __init__(self, curve, first, last, even=False):
        self.curve, self.first, self.last = curve, first, last
        self.sign = 1.0 if last >= first else -1.0
        self.low, self.high = min(first, last), max(first, last)
        self.length = curve.length(self.low, self.high)
        self.even = even or isinstance(curve, (Part.Line, Part.Circle))
        # a curve given by the user may have a break right at its end
        self._broken = not even and isinstance(curve, (Part.BSplineCurve,
                                                       Part.OffsetCurve))

    def part(self, first, last):
        return Piece(self.curve, first, last)

    def at(self, s):
        """The parameter after a length from the start."""
        if s <= 0.0:
            return self.first
        if s >= self.length:
            return self.last
        if self.even:
            return self.first + (self.last - self.first) * s / self.length
        try:
            t = self.curve.parameterAtDistance(self.sign * s, self.first)
        except KERNEL_ERRORS:   # it gives up on long curves
            t = self._halved(s)
        return min(max(t, self.low), self.high)

    def _halved(self, s):
        near, beyond = self.first, self.last
        for _ in range(50):
            middle = (near + beyond) / 2
            if self.before(middle) < s:
                near = middle
            else:
                beyond = middle
        return middle

    def before(self, t):
        """The length from the start to a parameter."""
        low, high = sorted((self.first, t))
        return self.curve.length(low, high) if high > low else 0.0

    def frame(self, t):
        place, d1, d2 = self.curve.getD2(t)
        size = self.high - self.low
        ahead = 1.0 if t <= self.low else -1.0 if t >= self.high else 0.0
        if ahead and self._broken:
            if d1.Length * size < 1e-6 * self.length:   # stands still
                _place, d1, d2 = self.curve.getD2(t + ahead * 1e-3 * size)
            else:       # from inside, to the end
                near, further = (self.curve.getD2(t + ahead * _INSIDE * size
                                                  * n) for n in (1, 2))
                d1, d2 = (2 * a - b for a, b in zip(near[1:], further[1:]))
        d1, d2 = array(d1), array(d2)
        speed = math.sqrt(d1 @ d1)
        if speed < 1e-300:
            return Frame(array(place), np.zeros(3), np.zeros(3))
        way = d1 / speed
        return Frame(array(place), way * self.sign,
                     (d2 - way * (d2 @ way)) / speed ** 2)

    def foot(self, point, t):
        """(distance, parameter) of the place nearest to a point, from a
        first guess."""
        low, high = self.low, self.high
        for _ in range(20):
            place, d1, d2 = self.curve.getD2(t)
            arm = place - point
            square = d1.dot(d1)
            slope = square + arm.dot(d2)
            if slope < 0.1 * square:
                slope = square
            if slope <= 0.0:
                break
            new = min(max(t - arm.dot(d1) / slope, low), high)
            done = abs(new - t) < 1e-12 * (high - low)
            t = new
            if done:
                break
        return (self.curve.value(t) - point).Length, t

    def edge(self):
        return self.curve.toShape(self.low, self.high)


class Break:
    """How two places that should continue each other differ. size: the
    length over which a jump of the curvature would show."""

    def __init__(self, before, after, size):
        self.gap = float(np.linalg.norm(after.place - before.place))
        self.angle = math.degrees(math.atan2(
            np.linalg.norm(cross(before.way, after.way)),
            before.way @ after.way))
        larger = max(np.linalg.norm(before.bend), np.linalg.norm(after.bend))
        differ = np.linalg.norm(after.bend - before.bend)
        seen = larger > 0.0 and differ * size ** 2 / 8.0 > _UNSEEN
        self.jump = min(float(differ / larger), 1.0) if seen else 0.0

    @property
    def kind(self):
        """What is wrong first of all, or None."""
        return GAP if self.gap > _NO_GAP else \
            ANGLE if self.angle > _NO_ANGLE else \
            JUMP if self.jump > _NO_JUMP else None


def _smooth_pieces(curve, first, last):
    """A curve cut where it has a break inside."""
    cuts = []
    if isinstance(curve, Part.BSplineCurve):
        low, high = min(first, last), max(first, last)
        near = 1e-9 * (high - low)
        knots = curve.getKnots()
        for k, t in enumerate(knots):
            if not low + near < t < high - near or \
                    curve.getMultiplicity(k + 1) < max(1, curve.Degree - 1):
                continue
            left = Piece(curve, max(low, knots[k - 1]), t)
            right = Piece(curve, t, min(high, knots[k + 1]))
            if Break(left.frame(t), right.frame(t),
                     min(left.length, right.length)).kind:
                cuts.append(t)
        if last < first:
            cuts.reverse()
    ends = [first, *cuts, last]
    return [Piece(curve, a, b) for a, b in zip(ends, ends[1:])]


class Chain:
    """Smooth pieces, each starting where the one before it ends."""

    def __init__(self, pieces, closed):
        self.pieces, self.closed = pieces, closed
        self.length = sum(p.length for p in pieces)

    def joints(self):
        """(i, k) of the pieces on both sides of each joint."""
        count = len(self.pieces)
        return [(i, (i + 1) % count)
                for i in range(count if self.closed else count - 1)]

    def breach(self, i, k):
        a, b = self.pieces[i], self.pieces[k]
        return Break(a.frame(a.last), b.frame(b.first),
                     min(a.length, b.length))


def _ends(edge):
    first, last = edge.ParameterRange
    return edge.Curve.value(first), edge.Curve.value(last)


def _pairs(edges, reach):
    """Which ends of edges belong together: {end: end}, an end being
    (number of the edge, 0 or 1)."""
    places = np.array([array(p) for e in edges for p in _ends(e)])
    sizes = np.repeat([e.Length for e in edges], 2)
    along = places[:, np.argmax(np.ptp(places, axis=0))]
    order = np.argsort(along, kind="stable")
    found = []
    for n, a in enumerate(order):
        for b in order[n + 1:]:
            if along[b] - along[a] > max(reach, 10 * _NO_GAP):
                break
            far = float(np.linalg.norm(places[a] - places[b]))
            most = sizes[a] / 10.0 if a // 2 == b // 2 else \
                min(sizes[a], sizes[b]) / 2.0
            if far <= 10 * _NO_GAP or far <= min(reach, most):
                found.append((far, int(min(a, b)), int(max(a, b))))
    found.sort()
    meets = {}
    for far, a, b in found:
        if a in meets or b in meets:
            if far <= _NO_GAP:
                raise GenSurfError(
                    "curve-branches", "more than two of the curves meet in "
                    "one point: pick the ones that follow each other",
                    ("Curve",))
            continue
        meets[a], meets[b] = b, a
    return meets


def chains(edges, reach):
    """Edges in the order in which they hang together, one Chain each.
    reach: the largest gap between two of them."""
    unique = []
    for edge in edges:
        if edge.Degenerated or edge.Length < _SHORTEST or \
                any(edge.isSame(other) for other in unique):
            continue
        unique.append(edge)
    if not unique:
        raise GenSurfError("no-curve", "there is no curve in what was "
                           "picked", ("Curve",))
    meets = _pairs(unique, reach)
    left = list(range(len(unique)))
    out = []
    while left:
        # from the first edge back to where its chain begins
        start = 2 * left[0]
        if unique[left[0]].Orientation == "Reversed":
            start += 1
        here, closed = start, False
        while here in meets:
            here = meets[here] ^ 1
            if here == start:
                closed = True
                break
        pieces, begin = [], here
        while True:
            edge = unique[here // 2]
            left.remove(here // 2)
            ends = edge.ParameterRange
            pieces += _smooth_pieces(edge.Curve, ends[here % 2],
                                     ends[1 - here % 2])
            there = here ^ 1
            if there not in meets or meets[there] == begin:
                break
            here = meets[there]
        out.append(Chain(pieces, closed))
    return out


# -- how far two paths are from each other ---------------------------------


def _spread(run, count):
    """Places along a run of pieces, their ends among them: (piece number,
    parameter, share of the whole length)."""
    whole = sum(p.length for p in run)
    done, out = 0.0, []
    for k, piece in enumerate(run):
        each = max(2, math.ceil(count * piece.length / max(whole, 1e-300)))
        for i in range(each + 1):
            s = piece.length * i / each
            out.append((k, piece.at(s), (done + s) / max(whole, 1e-300)))
        done += piece.length
    return out


def _there(run, share):
    """(piece number, parameter) at a share of the length of a run."""
    left = share * sum(p.length for p in run)
    for k, piece in enumerate(run):
        if left <= piece.length or k == len(run) - 1:
            return k, piece.at(left)
        left -= piece.length


def _from_run(run, point, k, t):
    """(distance of a point from a run, piece number, parameter), downhill
    from a first guess."""
    best, came = (math.inf, k, t), 0
    while True:
        piece = run[k]
        far, t = piece.foot(point, t)
        if far >= best[0] - 1e-13:
            return best
        best = far, k, t
        step = 1 if t == piece.last else -1 if t == piece.first else 0
        if not step or step == -came or not 0 <= k + step < len(run):
            return best
        k, came = k + step, step
        t = run[k].first if step > 0 else run[k].last


def _before_gaps(here, there):
    """Where `here` passes the gaps of `there`, as (piece number, parameter
    on one side, on the other side)."""
    whole = sum(p.length for p in there)
    done, out = 0.0, []
    for one, two in zip(there, there[1:]):
        done += one.length
        a, b = one.curve.value(one.last), two.curve.value(two.first)
        if (a - b).Length > _NO_GAP:
            (_f, k, s), (_g, n, t) = (
                _from_run(here, p, *_there(here, done / whole))
                for p in (a, b))
            out += [(k, s, t)] if k == n else [
                (k, s, here[k].last), (n, here[n].first, t)]
    return out


def _one_way(here, there, count):
    """(largest distance from the other one, its place), places of `here`
    being looked at."""
    spots = _spread(here, count)
    whole = max(sum(piece.length for piece in here), 1e-300)

    def far(k, t, share):
        """share: about where that is, of the whole length; to measure it
        for each place would take nearly all of the time."""
        point = here[k].curve.value(t)
        return _from_run(there, point, *_there(there, share))[0], point

    def share_of(k, t):
        return (sum(p.length for p in here[:k]) + here[k].before(t)) / whole
    found = [far(*spot) for spot in spots]
    best = max(found, key=lambda f: f[0])
    # the top may lie between two places, and beside a lower one
    offs = [-1.0] + [f[0] for f in found] + [-1.0]
    tops = [n for n in range(len(found))
            if offs[n + 1] >= max(offs[n], offs[n + 2], _TOP * best[0])]
    tops = sorted(tops, key=lambda n: -found[n][0])[:_TOPS]
    between = [(spots[n], spots[m]) for n in tops for m in (n - 1, n + 1)
               if 0 <= m < len(spots) and spots[m][0] == spots[n][0]]
    between += [((k, a, share_of(k, a)), (k, b, share_of(k, b)))
                for k, a, b in _before_gaps(here, there)]
    for (k, a, one), (_k, b, two) in between:
        low, high = 0.0, 1.0
        for _ in range(16):
            x, y = low + 0.382 * (high - low), low + 0.618 * (high - low)
            fx, fy = (far(k, a + (b - a) * z, one + (two - one) * z)
                      for z in (x, y))
            best = max(best, fx, fy, key=lambda f: f[0])
            low, high = (low, y) if fx[0] > fy[0] else (x, high)
    return best


def apart(new, old, count=32):
    """(largest distance between two runs of pieces, where), as seen from
    both of them."""
    return max(_one_way(new, old, count), _one_way(old, new, count),
               key=lambda f: f[0])


def roughly_apart(new, old, count=12):
    """The same at a few places only, for a search."""
    return max(
        _from_run(there, here[k].curve.value(t), *_there(there, share))[0]
        for here, there in ((new, old), (old, new))
        for k, t, share in _spread(here, count))


def vector(row):
    return App.Vector(*(float(x) for x in row))


def rounded_up(number):
    """A number of two digits that is not below another."""
    step = 10.0 ** (math.floor(math.log10(number)) - 1)
    return math.ceil(number / step * (1.0 - 1e-9)) * step
