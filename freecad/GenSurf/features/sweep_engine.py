"""The sweep engine: smooth surfaces along rails (sweep algorithm 2).

A sweep operator says what its section is at one position along the
rails; sweep() does the rest:

  * Rails runs all rails together: position f (0 to 1) is a fraction of
    each rail's own length, measured on the curve itself. Rails drawn in
    the opposite direction are turned, closed ones start side by side.
  * Sections are B-spline curves with the same structure at every
    position (arcs and conics are exact rational curves), so they join
    into one smooth, curvature-continuous surface (see skinning).
  * Stations start evenly spaced. Halfway between two of them the
    surface is compared with the exact section, and a station is added
    there when it is further than _TOL away: a rail gets many stations
    where it bends and few where it is straight.
  * Where a rail has a corner the surface is cut in two faces (legs).
    Sections that need the rail's direction are mitred there, or rounded
    (see sweep_corners). Rails with the same number of corners run from
    corner to corner together.
  * A value of the section that changes along the rails (see changing)
    gets a station where it is given, and the surface an edge where the
    change has a corner.

Section planes: arcs and conics between two rails lie in the plane that
holds both rail points and is otherwise square to the rails, so the
surface touches both rails wherever they run.
"""

import bisect
import functools
import math

import FreeCAD as App
import Part

from ..words import Words
from . import skinning
from .base import GSFeatureError, GenSurfError, WARNING
from .loft_sections import AT_TANGENT, Section, split_at_breaks

_TOL = 1e-3        # stations are added until the surface is this close
_SMALL = 1e-4      # the same, of the length of a short rail
_WARN = 1e-2       # a larger gap left at _MOST stations is reported
_FEW, _MOST = 25, 400
_WRAP = 4          # stations repeated past the ends of closed rails
_MEET = 1e-7       # rails closer than this meet
_TWO_PI = 2.0 * math.pi


class Rails:
    """The rails, turned to run together and split at their corners."""

    def __init__(self, wires):
        # cut at the corners, so that they are ends of pieces
        paths = [split_at_breaks(Section.from_wire(w), AT_TANGENT)[0]
                 for w in wires]
        first = paths[0]
        self.paths = [first]
        for path in paths[1:]:
            if first.closed and path.closed:
                path = path.rotated(self._facing(first, path))
            back = path.reversed()
            if self._apart(first, back) < \
                    self._apart(first, path) * (1.0 - 1e-6):
                path = back
            self.paths.append(path)
        self.ring = all(path.closed for path in self.paths)
        self.shift = 0.0  # where rail 1 starts here, along its own length
        self.steady = True  # no value of the section changes along them
        self.uncut = None   # (rail 1, by how much divide() restarted it)
        own = [self._corners(path) for path in self.paths]
        if self.ring and any(own) and \
                not any(self._corner_at_start(p) for p in self.paths):
            # start at a corner rather than halfway along a smooth stretch
            paired = len({len(c) for c in own}) == 1
            seam = min(c[0] for c in own if c)
            self.shift = own[0][0] if paired else seam
            self.paths = [path.rotated(c[0] if paired else seam)
                          for path, c in zip(self.paths, own)]
            own = [self._corners(path) for path in self.paths]
        if len({len(c) for c in own}) == 1:  # corner to corner
            common = [sum(f) / len(own) for f in zip(*own)]
        else:  # by length
            common = sorted({round(f, 9) for c in own for f in c})
            own = [common] * len(self.paths)
        ends = [0.0] + common + [1.0]
        # a closed path runs on over its seam unless it has a corner there
        self.closed = self.ring and not common and \
            not any(self._corner_at_start(p) for p in self.paths)
        self.legs = [
            Leg([(path, ([0.0] + c + [1.0])[k], ([0.0] + c + [1.0])[k + 1])
                 for path, c in zip(self.paths, own)],
                ends[k], ends[k + 1], self.closed)
            for k in range(len(ends) - 1)]

    @staticmethod
    def _apart(a, b, n=24):
        return sum((a.point_at(i / n) - b.point_at(i / n)).Length
                   for i in range(n + 1))

    @staticmethod
    def _corners(path):
        """Length fractions of the corners between the ends of path."""
        split, joints = split_at_breaks(path, AT_TANGENT)
        fractions = [sum(split.lengths[:k]) / split.length for k in joints]
        return [f for f in fractions if 1e-6 < f < 1.0 - 1e-6]

    @staticmethod
    def _corner_at_start(path):
        return path.closed and \
            path.tangent_at(0.0).dot(path.tangent_at(1.0)) \
            < math.cos(math.radians(0.5))

    def _facing(self, first, path):
        """Where the closed path should start: next to the start of
        first, at a corner if that is one."""
        corners = self._corners(path)
        if self._corner_at_start(path):
            corners.append(0.0)
        if corners and self._corner_at_start(first):
            return min(corners, key=lambda f: (path.point_at(f)
                                               - first.start()).Length)
        return path.nearest_fraction(first.start())

    def share(self, leg, f):
        """(the share of the length of rail 1, from its own start, at a
        position; how much further on a leg is that runs on past its end);
        on a ring the share goes on past 1."""
        if leg.ring:
            return self.shift + f, 0.0
        own, past = leg.on_rail(f)
        return self.shift + own, past / self.paths[0].length

    def divide(self, kinks, stations):
        """Cut the legs at some shares of the length of rail 1, and put
        stations at others."""
        if kinks and self.closed:  # start at one of them
            seam = (kinks[0] - self.shift) % 1.0
            self.uncut = self.paths[0], seam
            self.paths = [path.rotated(seam) for path in self.paths]
            self.shift += seam
            self.closed = False
            self.legs = [Leg([(path, 0.0, 1.0) for path in self.paths],
                             0.0, 1.0, False)]
            self.legs[0].creased = True
        for share in kinks:
            own = (share - self.shift) % 1.0
            for k, leg in enumerate(self.legs):
                if leg.holds(own):
                    self.legs[k:k + 1] = leg.cut(own)
                    break
        for leg in self.legs:
            owns = [(share - self.shift) % 1.0 for share in stations]
            leg.stations = sorted({leg.position(own) for own in owns
                                   if leg.holds(own)})

    def nearest(self, point):
        """The fraction of rail 1 nearest to a point."""
        if self.uncut is None:
            return self.paths[0].nearest_fraction(point)
        path, seam = self.uncut     # the search needs its own start
        return (path.nearest_fraction(point) - seam) % 1.0

    def tightest_bend(self, n=2000):
        """Largest curvature along rail 1 (0 when it is straight)."""
        return max(c.curvature(a + (b - a) * i / n)
                   for c, a, b in self.paths[0].pieces
                   for i in range(n + 1))

    def bend(self, leg, f):
        """The curvature of rail 1 at a position."""
        path = self.paths[0]
        own, _past = leg.on_rail(f)
        k, u = path.locate(own)
        return path.pieces[k][0].curvature(u)

    def joints(self):
        """Pairs of legs that meet at a corner."""
        pairs = list(zip(range(len(self.legs)), range(1, len(self.legs))))
        if self.ring and not self.closed:
            pairs.append((len(self.legs) - 1, 0))
        return pairs


class Leg:
    """All rails between two corners. Past its ends a leg runs on
    straight (closed rails run on around the ring)."""

    def __init__(self, spans, start, end, ring):
        self.spans = spans  # (path, first fraction, last fraction)
        self.start, self.end, self.ring = start, end, ring
        self.stations = []     # positions that have to be exact
        self.creased = False   # does it start where a change has a corner?

    def on_rail(self, f):
        """(fraction of rail 1, distance past the end of the leg)"""
        return self._on(self.spans[0], f)

    def holds(self, own):
        """Is a fraction of rail 1 between the ends of the leg?"""
        _path, a, b = self.spans[0]
        return a + 1e-9 < own < b - 1e-9

    def position(self, own):
        _path, a, b = self.spans[0]
        return self.start + (self.end - self.start) * (own - a) / (b - a)

    def cut(self, own):
        """The two legs before and after a fraction of rail 1."""
        f = self.position(own)
        t = (f - self.start) / (self.end - self.start)
        inner = [a + (b - a) * t for _path, a, b in self.spans]
        one = Leg([(path, a, c) for (path, a, _b), c in zip(
            self.spans, inner)], self.start, f, False)
        two = Leg([(path, c, b) for (path, _a, b), c in zip(
            self.spans, inner)], f, self.end, False)
        one.creased, two.creased = self.creased, True
        return one, two

    def _on(self, span, f):
        """(fraction of the path, distance past the end of the leg)"""
        path, a, b = span
        if self.ring:
            return (f if 0.0 <= f <= 1.0 else f % 1.0), 0.0
        if f == self.end:
            return b, 0.0
        own = a + (b - a) * (f - self.start) / (self.end - self.start)
        inside = min(max(own, a), b)
        return inside, (own - inside) * path.length

    def _directions(self, f):
        out = []
        for span in self.spans:
            path, a, b = span
            own, _past = self._on(span, f)
            # at a corner, the direction on this side of it
            out.append(path.tangent_at(own, after=own - a < b - own))
        return out

    def points(self, f):
        out = []
        for k, span in enumerate(self.spans):
            own, past = self._on(span, f)
            p = span[0].point_at(own)
            if past:
                p = p + self._directions(f)[k] * past
            out.append(p)
        return out

    def tangent(self, f):
        """Direction of rail 1."""
        return self._directions(f)[0]

    def heading(self, f):
        """Mean direction of the rails."""
        ways = self._directions(f)
        mean = App.Vector()
        for way in ways:
            mean += way
        return mean if mean.Length > 1e-6 else ways[0]

    def straight(self):
        """Is rail 1 a straight line from end to end?"""
        path, a, b = self.spans[0]
        p = self.points(self.start)[0]
        way = self.points(self.end)[0] - p
        steps = [path.point_at(a + (b - a) * i / 16.0) - p
                 for i in range(1, 16)]
        return way.Length > 1e-9 and all(
            step.cross(way).Length < 1e-9 * way.Length for step in steps)

    def speed(self, f, normal):
        """How far every rail moves along normal per unit of f, at
        least."""
        return min(way.dot(normal) * path.length * (b - a)
                   / (self.end - self.start)
                   for way, (path, a, b) in zip(self._directions(f),
                                                self.spans))


def across(heading, chord):
    """Unit normal of the plane that holds chord and is otherwise square
    to heading; None where the rails meet (no chord)."""
    if chord.Length < _MEET:
        return None
    c = App.Vector(chord)
    c.normalize()
    normal = heading - c * heading.dot(c)
    if normal.Length < 1e-6 * heading.Length:
        raise GSFeatureError(
            "the line between the rails runs along them; the section "
            "plane is undefined there")
    normal.normalize()
    return normal


def crossing(leg, k, f, point, normal):
    """Where rail k goes through a plane, next to position f. Past its ends
    a rail runs on straight."""
    def gap(x):
        place = leg.points(x)[k]
        return (place - point).dot(normal), place
    size = 1e-10 * (1.0 + leg.spans[k][0].length)
    (a, place), x = gap(f), f
    step = 1e-3 * (leg.end - leg.start)
    b, _place = gap(x + step)
    for _ in range(40):
        if abs(a) <= size:
            return place
        if abs(b - a) < 1e-14:
            break
        step = max(-0.1, min(0.1, -a * step / (b - a)))
        x += step
        new, place = gap(x)
        # the next slope is that from here back to the last place
        b, a, step = a, new, -step
    raise GSFeatureError(
        Words(
            "rail {} does not go through the plane of the section at {:.0f} "
            "% of the rails",
            k + 1, f * 100))


def _turned(ref, t1, t2):
    """ref (square to t1) after the least turn that takes t1 to t2."""
    axis = t1.cross(t2)
    if axis.Length > 1e-12:
        ref = App.Rotation(axis, math.degrees(t1.getAngle(t2))).multVec(ref)
    ref = ref - t2 * ref.dot(t2)
    ref.normalize()
    return ref


def _carried(leg, fs, ref):
    """ref, square to rail 1 at fs[0], carried along to every fraction
    with the least turning (double reflection)."""
    out = [ref]
    p, t = leg.points(fs[0])[0], leg.tangent(fs[0])
    for f in fs[1:]:
        q, t2 = leg.points(f)[0], leg.tangent(f)
        step = q - p
        size = step.dot(step)
        if size > 1e-18:
            r1 = ref - step * (2.0 * step.dot(ref) / size)
            t1 = t - step * (2.0 * step.dot(t) / size)
            turn = t2 - t1
            size = turn.dot(turn)
            ref = r1 - turn * (2.0 * turn.dot(r1) / size) \
                if size > 1e-18 else r1
        ref = ref - t2 * ref.dot(t2)
        ref.normalize()
        out.append(ref)
        p, t = q, t2
    return out


def _lost(first, last, t):
    return math.atan2(first.cross(last).dot(t), first.dot(last))


class TurningFrame:
    """A direction square to rail 1 that turns as little as possible
    along it; on closed rails it comes back to where it started."""

    def __init__(self, rails, n=64):
        legs = rails.legs
        joints = rails.joints()
        corners = [(a, b) for a, b in joints if not legs[b].creased]
        side = None
        if corners:  # start on the axis of the first corner
            last, b = corners[0][0], legs[corners[0][1]]
            side = legs[last].tangent(legs[last].end).cross(
                b.tangent(b.start))
            if side.Length > 1e-6:
                side.normalize()
                for a in legs[last::-1]:
                    steps = [a.end + (a.start - a.end) * i / n
                             for i in range(n + 1)]
                    side = _carried(a, steps, side)[-1]
            else:
                side = None
        t = legs[0].tangent(legs[0].start)
        if side is None:
            side = t.cross(App.Vector(0, 0, 1))
            if side.Length < 0.1:
                side = t.cross(App.Vector(1, 0, 0))
            side.normalize()
        self.starts = {id(legs[0]): side}
        for a, b in joints:
            a, b = legs[a], legs[b]
            steps = [a.start + (a.end - a.start) * i / n
                     for i in range(n + 1)]
            last = _turned(_carried(a, steps, self.starts[id(a)])[-1],
                           a.tangent(a.end), b.tangent(b.start))
            if id(b) in self.starts:  # back at the start of the ring
                self.lost = _lost(side, last, t)
            else:
                self.starts[id(b)] = last
        if not (rails.ring and joints):
            self.lost = 0.0

    def __call__(self, leg, fs):
        ref = self.starts[id(leg)]
        later = [f for f in fs if f >= leg.start]
        sooner = [f for f in fs if f < leg.start][::-1]
        refs = _carried(leg, [leg.start] + sooner, ref)[:0:-1] + \
            _carried(leg, [leg.start] + later, ref)[1:]
        lost = self.lost
        if leg.ring:  # as the very same steps add it up
            lap = [r for f, r in zip(fs, refs) if 0.0 <= f <= 1.0]
            lost = _lost(lap[0], lap[-1], leg.tangent(0.0))
        if not lost:
            return refs
        out = []
        for f, ref in zip(fs, refs):
            t = leg.tangent(f)
            a = -lost * f
            out.append(ref * math.cos(a) + t.cross(ref) * math.sin(a))
        return out


class SteadyFrame(TurningFrame):
    """The same direction, but the same at a position whichever others
    are asked for: sections that are not round show every difference."""

    def __init__(self, rails, n=512):
        super().__init__(rails, n)
        self.steps, self.lap = {}, {}
        for leg in rails.legs:
            fs = [leg.start + (leg.end - leg.start) * i / n
                  for i in range(n + 1)]
            refs = _carried(leg, fs, self.starts[id(leg)])
            self.steps[id(leg)] = fs, refs
            self.lap[id(leg)] = _lost(refs[0], refs[-1], leg.tangent(0.0)) \
                if leg.ring else self.lost

    def __call__(self, leg, fs):
        steps, refs = self.steps[id(leg)]
        lost, out = self.lap[id(leg)], []
        for f in fs:
            own = f % 1.0 if leg.ring and not 0.0 <= f <= 1.0 else f
            i = min(max(bisect.bisect(steps, own) - 1, 0), len(steps) - 1)
            ref = _carried(leg, [steps[i], own], refs[i])[-1]
            if lost:
                t, a = leg.tangent(own), -lost * own
                ref = ref * math.cos(a) + t.cross(ref) * math.sin(a)
            out.append(ref)
        return out


# -- section curves -----------------------------------------------------------


def _curve(poles, mults, knots, degree, weights=None):
    curve = Part.BSplineCurve()
    if weights is None:
        curve.buildFromPolesMultsKnots(poles, mults, knots, False, degree)
    else:
        curve.buildFromPolesMultsKnots(poles, mults, knots, False, degree,
                                       weights)
    return curve


def line(a, b):
    return _curve([a, b], [2, 2], [0.0, 1.0], 1)


def conic(p, middle, weight, q):
    """The exact conic from p to q, as a cubic. middle is the apex times
    weight; a zero weight puts the apex at infinity (half an ellipse,
    middle being the way from the chord to its crown)."""
    w1 = (1.0 + 2.0 * weight) / 3.0
    return _curve([p, (p + middle * 2.0) * (1.0 / (3.0 * w1)),
                   (middle * 2.0 + q) * (1.0 / (3.0 * w1)), q],
                  [4, 4], [0.0, 1.0], 3, [1.0, w1, w1, 1.0])


@functools.lru_cache(maxsize=4096)
def _unit_arc(span, k):
    """Exact arc of the unit circle from angle 0 to span as a sextic
    rational B-spline of k equal pieces joined with continuous curvature:
    ([(x, y, weight)], multiplicities, knots).

    One piece, from -h to h, is the angle 2 atan(N/D) with
    N = a t + b t^3 and D = 1 + c t^2 for t from -1 to 1. a, b and c make
    the weight level and the angle's acceleration zero at both ends,
    which is what lets equal pieces join smoothly."""
    half = span / (2.0 * k)
    tan = math.tan(half / 2.0)
    c = -3.0 * tan * tan / (6.0 + 5.0 * tan * tan)
    a, b = tan * (1.0 + 2.0 * c / 3.0), tan * c / 3.0

    def times(p, q):
        out = [0.0] * 7
        for i, x in enumerate(p):
            for j, y in enumerate(q):
                if x and y:
                    out[i + j] += x * y
        return out

    num, den = [0.0, a, 0.0, b], [1.0, 0.0, c]
    nn, dd, nd = times(num, num), times(den, den), times(num, den)

    def bernstein(power):
        """Bezier ordinates on 0..1 of a sextic in t = 2 s - 1."""
        in_s = [0.0] * 7
        for j, x in enumerate(power):
            for i in range(j + 1):
                in_s[i] += x * math.comb(j, i) * 2.0 ** i \
                    * (-1.0) ** (j - i)
        return [sum(in_s[j] * math.comb(i, j) / math.comb(6, j)
                    for j in range(i + 1)) for i in range(7)]

    xs = bernstein([d - n for d, n in zip(dd, nn)])
    ys = bernstein([2.0 * v for v in nd])
    ws = bernstein([d + n for d, n in zip(dd, nn)])
    poles, weights = [], []
    for piece in range(k):
        mid = half * (2 * piece + 1)
        co, si = math.cos(mid), math.sin(mid)
        for x, y, w in list(zip(xs, ys, ws))[1 if piece else 0:]:
            poles.append(App.Vector((x * co - y * si) / w,
                                    (x * si + y * co) / w, 0))
            weights.append(w)
    arc = _curve(poles, [7] + [6] * (k - 1) + [7],
                 [i / k for i in range(k + 1)], 6, weights)
    for i in range(k, 1, -1):
        arc.removeKnot(i, 4, 1e-9)
    return ([(p.x, p.y, w) for p, w in zip(arc.getPoles(),
                                           arc.getWeights())],
            arc.getMultiplicities(), arc.getKnots())


def arcs(data):
    """Section curves of arcs given as (centre, start - centre, axis,
    span); a zero start vector is an arc shrunk to its centre."""
    k = max(1, math.ceil(max(d[3] for d in data) / (_TWO_PI / 3.0) - 1e-9))
    out = []
    for centre, start, axis, span in data:
        side = axis.cross(start)
        unit, mults, knots = _unit_arc(round(span, 14), k)
        out.append(_curve([centre + start * x + side * y
                           for x, y, _w in unit],
                          mults, knots, 6, [w for _x, _y, w in unit]))
    return out


# -- the sweep ----------------------------------------------------------------


def _probes(curve, n=5):
    a, b = curve.FirstParameter, curve.LastParameter
    return [curve.value(a + (b - a) * i / (n - 1)) for i in range(n)]


def sweep(feature, obj, rails, curves_at, probes_at=None, cuts=(),
          normal=None, tube=None, rounded=False):
    """The surface of the sections curves_at(leg, [f, ...]) along the
    rails.
    probes_at(leg, f): points the surface must pass through at f
    (default: points of the section).
    cuts: fractions across the sections where they have a corner, to
    make a face on each side.
    normal(leg, f): normal of the section plane, for sections that need
    the rail's direction. At a corner of the rails such sections differ
    on both sides, and are joined with a mitre (see sweep_corners).
    tube: radius of a full circle around rail 1, which makes straight
    legs true cylinders; a function of leg and f if it changes. rounded:
    round the tube's corners instead."""
    from . import sweep_corners
    if probes_at is None:
        def probes_at(leg, f):
            return _probes(curves_at(leg, [f])[0])
    corners = sweep_corners.find(rails, probes_at, normal)
    runs, worst = [], (0.0, 0.0)
    off = _TOL if rails.steady else min(
        _TOL, _SMALL * rails.paths[0].length)
    for k, leg in enumerate(rails.legs):
        before = sum(c.before for c in corners if c.b == k)
        after = sum(c.after for c in corners if c.a == k)
        if rounded:
            before = after = 0.0
        try:
            run = Cylinder(leg, curves_at, tube, before, after) \
                if tube and rails.steady and leg.straight() else \
                _smooth_run(curves_at, probes_at, leg, before, after, off)
        except GSFeatureError:
            if not before and not after:
                raise
            # no section past the corner: leave it open
            run = _smooth_run(curves_at, probes_at, leg, 0.0, 0.0, off)
            for c in corners:
                c.open = c.open or k in (c.a, c.b)
        runs.append(run)
        worst = max(worst, run.gap)
    if worst[0] > _WARN:
        feature.report(obj, GenSurfError(
            "sweep-deviation",
            Words(
                "the sweep is up to {:.3f} mm away from its exact section at "
                "{:.0f} % of the rail's length",
                worst[0], worst[1] * 100),
            ["Rail1"], severity=WARNING))
    if corners:
        faces = sweep_corners.join(rails, runs, corners, probes_at, tube,
                                   rounded)
        left = [c for c in corners if c.open]
        if left:
            p = left[0].point
            more = Words(
                " and {} more",
                len(left) - 1) if len(left) > 1 else ""
            why = ("the corner is too sharp, or the rail too short or too "
                   "curved next to it. Round it with Curve Fillet"
                   if rails.steady else
                   "the section changes too much there. Round the corner "
                   "with Curve Fillet, or give the same value at a place on "
                   "both sides of it")
            feature.report(obj, GenSurfError(
                "rail-corner",
                Words(
                    "the two sides of the sweep could not be joined at the "
                    "rail's corner near ({:.6g}, {:.6g}, {:.6g}){}, and are "
                    "left open there; {}",
                    p.x, p.y, p.z, more, why), ["Rail1"],
                severity=WARNING))
    else:
        faces = [face for run in runs for face in run.faces(cuts)]
    if len(faces) == 1 and not rails.joints():
        return faces[0]
    if not corners:
        return sewn(faces, 1e-6)
    shape = sewn(faces, 2.0 * _TOL)
    if shape.ShapeType != "Shell" and not any(c.open for c in corners):
        # neighbours share their edges already, but sewing them all at
        # once can mix some up
        shell = Part.Shell(faces)
        if shell.isValid():
            shape = shell
    return shape


def sewn(faces, tolerance):
    comp = Part.Compound(faces)
    comp.sewShape(tolerance)
    return comp.Shells[0] if len(comp.Shells) == 1 and \
        len(comp.Shells[0].Faces) == len(comp.Faces) else comp


class Run:
    """The smooth surface of one leg."""

    def __init__(self, surface, gap, v_start, v_end):
        self.surface = surface
        self.gap = gap  # (largest distance from an exact section, where)
        self.v_start, self.v_end = v_start, v_end  # at the leg's ends

    def face(self, flush_start, flush_end):
        """The face, cut off square at a flush end instead of running on
        past the corner."""
        u0, u1, v0, v1 = self.surface.bounds()
        surface = self.surface.copy()
        lo = self.v_start if flush_start else v0
        hi = self.v_end if flush_end else v1
        if lo > v0 or hi < v1:
            surface.segment(u0, u1, lo, hi)
        return surface.toShape()

    def faces(self, cuts):
        return _faces(self.surface, cuts)

    def halves(self):
        u0, u1, v0, v1 = self.surface.bounds()
        middle = (self.v_start + self.v_end) / 2.0
        out = []
        for lo, hi in ((v0, middle), (middle, v1)):
            surface = self.surface.copy()
            surface.segment(u0, u1, lo, hi)
            out.append(Run(surface, self.gap, max(self.v_start, lo),
                           min(self.v_end, hi)))
        return out


class Cylinder:
    """The tube around a straight leg."""

    gap = (0.0, 0.0)

    def __init__(self, leg, curves_at, radius, before, after):
        self.leg, self.radius = leg, radius
        self.lo, self.hi = leg.start - before, leg.end + after
        first = curves_at(leg, [leg.start])[0]
        self.seam = first.value(first.FirstParameter) \
            - leg.points(leg.start)[0]

    def face(self, flush_start, flush_end):
        lo = self.leg.start if flush_start else self.lo
        hi = self.leg.end if flush_end else self.hi
        p, q = self.leg.points(lo)[0], self.leg.points(hi)[0]
        circle = Part.Circle(p, q - p, self.radius)
        circle.XAxis = self.seam
        return circle.toShape().extrude(q - p)

    def faces(self, _cuts):
        return [self.face(True, True)]


def _smooth_run(curves_at, probes_at, leg, before, after, off):
    """The surface of a leg, running on by the fractions before and
    after past its ends. off: how far it may be from an exact section."""
    sure = off < _TOL
    start, end = leg.start, leg.end
    count = max(3, math.ceil(_FEW * (end - start)))
    fs = [start + (end - start) * i / (count - 1) for i in range(count)]
    fs[-1] = end
    if leg.stations:  # in the place of those next to them
        room = (end - start) / (count - 1) / 4.0
        fs = sorted({start, end, *leg.stations, *(f for f in fs if all(
            abs(f - x) > room for x in leg.stations))})
    if before:
        fs = [start - before] + fs
    if after:
        fs += [end + after]
    gaps = {}
    while True:
        if leg.ring:  # run on past the seam, so it is as smooth as the rest
            all_fs = [f - 1.0 for f in fs[-1 - _WRAP:-1]] + fs + \
                [f + 1.0 for f in fs[1:1 + _WRAP]]
        else:
            all_fs = fs
        surface, along = skinning.skin_curves(curves_at(leg, all_fs))
        if leg.ring:
            along = along[_WRAP:-_WRAP]
            u0, u1, _v0, _v1 = surface.bounds()
            surface.segment(u0, u1, along[0], along[-1])
            _close(surface)
        extra = []
        for i, (a, b) in enumerate(zip(fs, fs[1:])):
            mid = (a + b) / 2.0
            if (a, b) not in gaps:
                gaps[a, b] = _gap(surface, along[i], along[i + 1],
                                  probes_at(leg, mid), sure)
            if gaps[a, b] > off:
                extra.append(mid)
        if not extra or len(fs) + len(extra) > _MOST:
            break
        fs = sorted(fs + extra)
    gap = max((gaps[a, b], (a + b) / 2.0) for a, b in zip(fs, fs[1:]))
    return Run(surface, gap, along[fs.index(start)], along[fs.index(end)])


def _close(surface):
    """Make both ends of a ring the very same curve: they agree to about
    1e-12 mm, but only identical ones count as closed."""
    last = surface.NbVPoles
    for i in range(1, surface.NbUPoles + 1):
        surface.setPole(i, last, surface.getPole(i, 1),
                        surface.getWeight(i, 1))


def _gap(surface, v0, v1, points, sure):
    """How far the surface is from the points. sure: on models of less
    than a millimetre the kernel can measure too much, so look again."""
    u0, u1, _v0, _v1 = surface.bounds()
    part = surface.copy()
    part.segment(u0, u1, v0, v1)
    face = part.toShape()
    gap = max(face.distToShape(Part.Vertex(p))[0] for p in points)
    if sure and gap > 1e-7:
        gap = min(gap, max((part.value(*part.parameter(p)) - p).Length
                           for p in points))
    return gap


def _faces(surface, cuts):
    u0, u1, v0, v1 = surface.bounds()
    us = [u0] + [u0 + (u1 - u0) * c for c in cuts] + [u1]
    faces = []
    for a, b in zip(us, us[1:]):
        part = surface.copy()
        if cuts:
            part.segment(a, b, v0, v1)
        faces.append(part.toShape())
    return faces
