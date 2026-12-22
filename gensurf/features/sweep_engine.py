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
  * Where a rail has a corner the surface is cut in two faces.

Section planes: arcs and conics between two rails lie in the plane that
holds both rail points and is otherwise square to the rails, so the
surface touches both rails wherever they run.
"""

import functools
import math

import FreeCAD as App
import Part

from . import skinning
from .base import GSFeatureError, GenSurfError, WARNING
from .loft_sections import AT_TANGENT, Section, split_at_breaks

_TOL = 1e-3        # stations are added until the surface is this close
_WARN = 1e-2       # a larger gap left at _MOST stations is reported
_FEW, _MOST = 25, 400
_WRAP = 4          # stations repeated past the ends of closed rails
_MEET = 1e-7       # rails closer than this meet
_TWO_PI = 2.0 * math.pi


class Rails:

    def __init__(self, wires):
        paths = [Section.from_wire(w) for w in wires]
        first = paths[0]
        self.paths = [first]
        for path in paths[1:]:
            if first.closed and path.closed:
                path = path.rotated(path.nearest_fraction(first.start()))
            back = path.reversed()
            if self._apart(first, back) < \
                    self._apart(first, path) * (1.0 - 1e-6):
                path = back
            self.paths.append(path)
        self.breaks = self._breaks()
        # a closed path runs on over its seam unless it has a corner there
        self.closed = all(
            path.closed and path.tangent_at(0.0).dot(path.tangent_at(1.0))
            > math.cos(math.radians(0.5)) for path in self.paths)
        if self.closed and self.breaks:  # start at a corner instead
            seam = self.breaks[0]
            self.paths = [path.rotated(seam) for path in self.paths]
            self.closed, self.breaks = False, self._breaks()

    def _breaks(self):
        """Length fractions where any of the rails has a corner."""
        corners = {round(f, 9) for path in self.paths
                   for f in self._corners(path)}
        return sorted(f for f in corners if 1e-6 < f < 1.0 - 1e-6)

    @staticmethod
    def _apart(a, b, n=24):
        return sum((a.point_at(i / n) - b.point_at(i / n)).Length
                   for i in range(n + 1))

    @staticmethod
    def _corners(path):
        split, joints = split_at_breaks(path, AT_TANGENT)
        return [sum(split.lengths[:k]) / split.length for k in joints]

    def _on(self, f):
        return f % 1.0 if self.closed and not 0.0 <= f <= 1.0 else f

    def points(self, f):
        return [path.point_at(self._on(f)) for path in self.paths]

    def tangent(self, f):
        """Direction of rail 1."""
        return self.paths[0].tangent_at(self._on(f))

    def heading(self, f):
        """Mean direction of the rails."""
        mean = App.Vector()
        for path in self.paths:
            mean += path.tangent_at(self._on(f))
        return mean if mean.Length > 1e-6 else self.tangent(f)

    def tightest_bend(self, n=2000):
        """Largest curvature along rail 1 (0 when it is straight)."""
        return max(c.curvature(a + (b - a) * i / n)
                   for c, a, b in self.paths[0].pieces
                   for i in range(n + 1))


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


def turning_frame(rails, fs):
    """A direction square to rail 1 at every fraction, turning as little
    as possible from one to the next (double reflection); on closed
    rails it comes back to where it started."""
    t = rails.tangent(fs[0])
    side = t.cross(App.Vector(0, 0, 1))
    if side.Length < 0.1:
        side = t.cross(App.Vector(1, 0, 0))
    side.normalize()

    def carried(fractions, ref):
        out = [ref]
        p, t = rails.points(fractions[0])[0], rails.tangent(fractions[0])
        for f in fractions[1:]:
            q, t2 = rails.points(f)[0], rails.tangent(f)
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

    refs = carried(fs, side)
    if not rails.closed:
        return refs
    inside = [f for f in fs if 0.0 <= f <= 1.0]
    lap = carried(inside, refs[fs.index(inside[0])])
    t = rails.tangent(0.0)
    lost = math.atan2(lap[0].cross(lap[-1]).dot(t), lap[0].dot(lap[-1]))
    out = []
    for f, ref in zip(fs, refs):
        t = rails.tangent(f)
        a = -lost * f
        out.append(ref * math.cos(a) + t.cross(ref) * math.sin(a))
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


def sweep(feature, obj, rails, curves_at, probes_at=None, cuts=()):
    """The surface of the sections curves_at([f, ...]) along the rails.
    probes_at(f): points the surface must pass through at f (default:
    points of the section). cuts: fractions across the sections where
    they have a corner, to make a face on each side."""
    if probes_at is None:
        def probes_at(f):
            return _probes(curves_at([f])[0])
    ends = [0.0] + rails.breaks + [1.0]
    wrap = rails.closed and not rails.breaks
    faces, worst = [], (0.0, 0.0)
    for start, end in zip(ends, ends[1:]):
        surface, gap = _smooth_run(curves_at, probes_at, start, end, wrap)
        worst = max(worst, gap)
        faces += _faces(surface, cuts)
    if worst[0] > _WARN:
        feature.report(obj, GenSurfError(
            "sweep-deviation",
            f"the sweep is up to {worst[0]:.3f} mm away from its exact "
            f"section at {worst[1] * 100:.0f} % of the rail's length",
            ["Rail1"], severity=WARNING))
    if len(faces) == 1:
        return faces[0]
    comp = Part.Compound(faces)
    comp.sewShape()
    return comp.Shells[0] if len(comp.Shells) == 1 else comp


def _smooth_run(curves_at, probes_at, start, end, wrap):
    """(surface, (largest gap, where)) between two corners of the rails."""
    count = max(5, math.ceil(_FEW * (end - start)))
    fs = [start + (end - start) * i / (count - 1) for i in range(count)]
    fs[-1] = end
    gaps = {}
    while True:
        if wrap:  # run on past the seam, so it is as smooth as the rest
            all_fs = [f - 1.0 for f in fs[-1 - _WRAP:-1]] + fs + \
                [f + 1.0 for f in fs[1:1 + _WRAP]]
        else:
            all_fs = fs
        surface, along = skinning.skin_curves(curves_at(all_fs))
        if wrap:
            along = along[_WRAP:-_WRAP]
            u0, u1, _v0, _v1 = surface.bounds()
            surface.segment(u0, u1, along[0], along[-1])
            _close(surface)
        extra = []
        for i, (a, b) in enumerate(zip(fs, fs[1:])):
            mid = (a + b) / 2.0
            if (a, b) not in gaps:
                gaps[a, b] = _gap(surface, along[i], along[i + 1],
                                  probes_at(mid))
            if gaps[a, b] > _TOL:
                extra.append(mid)
        if not extra or len(fs) + len(extra) > _MOST:
            break
        fs = sorted(fs + extra)
    return surface, max((gaps[a, b], (a + b) / 2.0)
                        for a, b in zip(fs, fs[1:]))


def _close(surface):
    """Make both ends of a ring the very same curve: they agree to about
    1e-12 mm, but only identical ones count as closed."""
    last = surface.NbVPoles
    for i in range(1, surface.NbUPoles + 1):
        surface.setPole(i, last, surface.getPole(i, 1),
                        surface.getWeight(i, 1))


def _gap(surface, v0, v1, points):
    u0, u1, _v0, _v1 = surface.bounds()
    part = surface.copy()
    part.segment(u0, u1, v0, v1)
    face = part.toShape()
    return max(face.distToShape(Part.Vertex(p))[0] for p in points)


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


def rail_corner(feature, obj):
    """Report that a mode which needs the rail's direction met a corner
    in a rail and fell back to separate steps."""
    feature.report(obj, GenSurfError(
        "rail-corner",
        "a rail has a corner, where this kind of section has no "
        "direction; the sweep is built in flat steps instead of one "
        "smooth surface. Round the corner (Curve Fillet), or sweep each "
        "side on its own", ["Rail1"], severity=WARNING))
