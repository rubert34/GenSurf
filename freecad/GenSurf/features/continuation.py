"""Curves and surfaces continued past their ends, exactly.

A spline is a chain of polynomial (or rational) pieces, and the last piece
also has values past its end. ``grown_curve`` and ``grown_surface`` return
the same geometry over a longer range: what was there stays what it was,
at the same parameters, and the last piece simply runs on. Nothing is
fitted. The control points near the end are recomputed by de Boor's
algorithm with the new end among its arguments (the blossom of the last
piece); weights go through it together with the points, so a circle stored
as a spline stays on its circle.

Lines, circles, planes, cylinders and the like have no end of their own.
Extrusions, revolutions and offsets are continued through the curve or
surface they are made from.
"""

import FreeCAD as App
import numpy as np
import Part

from .base import GenSurfError

#: the part that was there may move by rounding only, in mm
_SAME = 1e-7

#: extra pieces tried when one piece cannot hold the continuation: an arc of
#: 180 degrees or more cannot be one piece with positive weights
_PIECES = (0, 1, 2, 4, 8, 16)


class Unusable(GenSurfError):
    """The exact continuation does not reach as far as asked."""

    def __init__(self):
        super().__init__(
            "continuation-unusable",
            "the exact continuation runs off to infinity before it gets "
            "that far; use a shorter length, or Tangent or Curvature",
            ("Length", "Mode"))


def _blossom(points, knots, degree, args):
    """The last piece's blossom at args: points (n, dim) and the full knot
    vector of a curve, degree arguments."""
    last = len(points) - 1
    d = [points[last - degree + j] for j in range(degree + 1)]
    for r in range(1, degree + 1):
        x = args[r - 1]
        for j in range(degree, r - 1, -1):
            i = last - degree + j
            lo, hi = knots[i], knots[i + degree + 1 - r]
            f = (x - lo) / (hi - lo)
            d[j] = d[j - 1] * (1.0 - f) + d[j] * f
    return d[degree]


def _run_on(points, knots, degree, end, pieces):
    """(points, knots) of the spline with its last piece run on to end.
    points: (n, dim), homogeneous when rational."""
    close = knots[-1]
    inner = list(knots[:-(degree + 1)])
    if pieces:
        inner += [close + (end - close) * k / pieces for k in range(pieces)]
    new = inner + [end] * (degree + 1)
    count = len(new) - degree - 1
    out = []
    for i in range(count):
        window = new[i + 1:i + 1 + degree]
        if i < len(points) and window == list(knots[i + 1:i + 1 + degree]) \
                and (not degree or window[-1] < close):
            out.append(points[i])
        else:
            out.append(_blossom(points, knots, degree, window))
    return np.array(out), new


def _stretch(points, knots, degree, start, end, pieces):
    """The same, towards both ends where start or end lies outside."""
    if end > knots[-1]:
        points, knots = _run_on(points, knots, degree, end, pieces)
    if start < knots[0]:
        points, knots = _run_on(points[::-1], [-k for k in knots[::-1]],
                                degree, -start, pieces)
        points, knots = points[::-1], [-k for k in knots[::-1]]
    return points, knots


def _packed(knots):
    """(distinct knots, multiplicities)."""
    values, mults = [], []
    for k in knots:
        if values and k == values[-1]:
            mults[-1] += 1
        else:
            values.append(k)
            mults.append(1)
    return values, mults


def _homogeneous(poles, weights):
    poles = np.array([[*p] for p in poles])
    weights = np.array(weights)[:, None]
    return np.hstack([poles * weights, weights])


def _cartesian(points):
    """(poles, weights), or None when a weight is not positive."""
    weights = points[..., 3]
    if weights.min() <= 1e-9 * abs(weights).max():
        return None
    poles = points[..., :3] / weights[..., None]
    return poles, weights


# -- curves ---------------------------------------------------------------


def as_spline(curve):
    return curve.toBSpline() if isinstance(curve, Part.BezierCurve) \
        else curve


def grown_curve(curve, start, end):
    """The curve, with at least the range start .. end, at the same
    parameters."""
    curve = as_spline(curve)
    if isinstance(curve, Part.OffsetCurve):
        return Part.OffsetCurve(
            grown_curve(curve.BasisCurve, start, end), curve.OffsetValue,
            curve.OffsetDirection)
    if not isinstance(curve, Part.BSplineCurve) or curve.isPeriodic():
        return curve
    first, last = curve.FirstParameter, curve.LastParameter
    start, end = min(start, first), max(end, last)
    if start == first and end == last:
        return curve
    points = _homogeneous(curve.getPoles(), curve.getWeights())
    for pieces in _PIECES:
        new, knots = _stretch(points, curve.KnotSequence, curve.Degree,
                              start, end, pieces)
        split = _cartesian(new)
        if split is None:
            continue
        values, mults = _packed(knots)
        out = Part.BSplineCurve()
        out.buildFromPolesMultsKnots(
            [App.Vector(*p) for p in split[0]], mults, values, False,
            curve.Degree, list(split[1]), curve.isRational())
        if _same(curve.value, out.value, _spots(curve.getKnots())):
            return out
    raise Unusable()


def _spots(knots):
    """Parameters in the first and the last piece, where rounding shows."""
    pairs = {(knots[0], knots[1]), (knots[-2], knots[-1])}
    return [a + (b - a) * f for a, b in pairs for f in (0.1, 0.5, 0.9, 1.0)]


def _same(old, new, spots):
    return all((old(t) - new(t)).Length < _SAME for t in spots)


# -- surfaces -------------------------------------------------------------


def grown_surface(surface, u1, u2, v1, v2):
    """The surface with at least the given range, at the same parameters.
    A direction that is periodic stays as it is."""
    if isinstance(surface, Part.BezierSurface):
        surface = surface.toBSpline()
    if isinstance(surface, Part.BSplineSurface):
        return _grown_spline(surface, u1, u2, v1, v2)
    if isinstance(surface, Part.RectangularTrimmedSurface):
        return grown_surface(surface.BasisSurface, u1, u2, v1, v2)
    if isinstance(surface, Part.OffsetSurface):
        basis = surface.BasisSurface
        grown = grown_surface(basis, u1, u2, v1, v2)
        return surface if grown is basis else \
            Part.OffsetSurface(grown, surface.OffsetValue)
    if isinstance(surface, Part.SurfaceOfExtrusion):
        basis = surface.BasisCurve
        grown = grown_curve(basis, u1, u2)
        return surface if grown is basis else \
            Part.SurfaceOfExtrusion(grown, surface.Direction)
    if isinstance(surface, Part.SurfaceOfRevolution):
        basis = surface.BasisCurve
        grown = grown_curve(basis, v1, v2)
        return surface if grown is basis else \
            Part.SurfaceOfRevolution(grown, surface.Location,
                                     surface.Direction)
    return surface


def _grown_spline(surface, u1, u2, v1, v2):
    a1, a2, b1, b2 = surface.bounds()
    u1, u2 = (a1, a2) if surface.isUPeriodic() else (min(u1, a1), max(u2, a2))
    v1, v2 = (b1, b2) if surface.isVPeriodic() else (min(v1, b1), max(v2, b2))
    if (u1, u2, v1, v2) == (a1, a2, b1, b2):
        return surface
    weights = np.array(surface.getWeights())[..., None]
    poles = np.array([[[*p] for p in row] for row in surface.getPoles()])
    net = np.concatenate([poles * weights, weights], axis=2)
    spots = [(u, v) for u in _spots(surface.getUKnots())
             for v in _spots(surface.getVKnots())]
    u_knots = surface.getUKnots(), surface.getUMultiplicities()
    v_knots = surface.getVKnots(), surface.getVMultiplicities()
    for pieces in _PIECES:
        new = net
        if (u1, u2) != (a1, a2):
            new, u_knots = _along(new, surface.UKnotSequence,
                                  surface.UDegree, u1, u2, pieces)
        new = new.transpose(1, 0, 2)
        if (v1, v2) != (b1, b2):
            new, v_knots = _along(new, surface.VKnotSequence,
                                  surface.VDegree, v1, v2, pieces)
        split = _cartesian(new.transpose(1, 0, 2))
        if split is None:
            continue
        out = Part.BSplineSurface()
        rational = np.ptp(weights) > 1e-12 * weights.max()
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in split[0]],
            u_knots[1], v_knots[1], u_knots[0], v_knots[0],
            surface.isUPeriodic(), surface.isVPeriodic(), surface.UDegree,
            surface.VDegree, *([[list(r) for r in split[1]]]
                               if rational else []))
        if _same(lambda s: surface.value(*s), lambda s: out.value(*s),
                 spots):
            return out
    raise Unusable()


def _along(net, knots, degree, start, end, pieces):
    """Run the first direction of a net of points on; also returns its
    knots, packed."""
    rows, knots = _stretch(net.reshape(net.shape[0], -1), list(knots),
                           degree, start, end, pieces)
    return rows.reshape(len(rows), *net.shape[1:]), _packed(knots)


# -- derivatives -----------------------------------------------------------


class Slopes:
    """First and second derivatives of a surface, also past its border.

    ``surface.getDN`` of an offset surface answers for the surface it is
    offset from, so those go through a face, which answers for itself. It
    does not know the mixed second derivative: that one is the change of
    the first, over a small step."""

    _STEP = 1e-4

    def __init__(self, surface):
        self._surface = surface
        self._face = None
        if isinstance(surface, Part.OffsetSurface):
            self._face = surface.toShape().Faces[0]
            u1, u2, v1, v2 = surface.bounds()
            self._step = self._STEP * min(v2 - v1, 1e3)

    def first(self, u, v):
        if self._face is not None:
            return self._face.derivative1At(u, v)
        return self._surface.getDN(u, v, 1, 0), \
            self._surface.getDN(u, v, 0, 1)

    def second(self, u, v):
        """(uu, uv, vv)"""
        if self._face is not None:
            uu, vv = self._face.derivative2At(u, v)
            h = self._step
            uv = (self._face.derivative1At(u, v + h)[0]
                  - self._face.derivative1At(u, v - h)[0]) * (0.5 / h)
            return uu, uv, vv
        return tuple(self._surface.getDN(u, v, *n)
                     for n in ((2, 0), (1, 1), (0, 2)))


# -- is the continuation any good? ----------------------------------------


def bend(d1, d2):
    """Curvature from the first two derivatives of a curve."""
    speed = d1.Length
    return d1.cross(d2).Length / speed ** 3 if speed > 1e-12 else 0.0


def length_between(speed, start, end):
    """Arc length by Simpson's rule, with more points until it settles;
    speed(t) >= 0."""
    steps, values = 8, None
    before = None
    while True:
        h = (end - start) / steps
        if values is None:
            values = [speed(start + h * i) for i in range(steps + 1)]
        else:  # the old points are every other new one
            new = [speed(start + h * i) for i in range(1, steps, 2)]
            values = [x for pair in zip(values, new) for x in pair] \
                + values[-1:]
        total = abs(h) / 3.0 * (
            values[0] + values[-1] + 4.0 * sum(values[1:-1:2])
            + 2.0 * sum(values[2:-1:2]))
        if before is not None and (
                abs(total - before) <= 1e-9 * total or steps >= 1024):
            return total
        before = total
        steps *= 2


def parameter_after(speed, start, length, way=1.0):
    """The parameter reached from start after an arc length, going up
    (way 1) or down (-1)."""
    first = speed(start)
    if first < 1e-12:
        raise GenSurfError(
            "end-not-smooth", "the curve or surface comes to a standstill "
            "at this end, so its direction there is not defined",
            ("Boundary",))
    step = length / first
    low, high = 0.0, None
    for _try in range(60):
        have = length_between(speed, start, start + way * step)
        if abs(have - length) <= 1e-10 * max(length, 1.0):
            break
        if have < length:
            low = step
        else:
            high = step
        slope = speed(start + way * step)
        guess = step + (length - have) / slope if slope > 1e-9 * first \
            else -1.0
        if guess <= low or (high is not None and guess >= high):
            guess = (low + high) / 2.0 if high is not None else step * 2.0
        if guess > 1e7 * length / first:
            raise Unusable()
        step = guess
    return start + way * step

