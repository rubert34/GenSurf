"""Where a point is on a part of a curve or surface.

A circle counts from 0 to 360 degrees, but an arc of it may run from 270
to 450: the kernel then says 0 for a point in its middle. Here the turn
that lies on the part is taken. And it finds the place at a distance along
an ellipse, a parabola or an offset curve only roughly, up to 2 % of the
length away.
"""

import math

_NEAR = 1e-9


def _turned(at, low, high, period):
    if low - _NEAR <= at <= high + _NEAR:
        return at
    return at + round(((low + high) / 2.0 - at) / period) * period


def on_stretch(curve, point, low, high):
    """The parameter of a point on the stretch of a curve from low to
    high: of the place nearest to it, its end if that is beyond."""
    at = curve.parameter(point)
    if curve.isPeriodic():
        at = _turned(at, low, high, curve.period())
    return min(max(at, low), high)


def at_length(curve, start, length):
    """The parameter that far along a curve from the parameter start;
    backwards for a length below zero."""
    at = curve.parameterAtDistance(length, start)
    if not math.isfinite(at):   # a hyperbola
        at = start + length / max(curve.getD1(start)[1].Length, 1e-300)
    for _ in range(30):
        done = curve.length(min(start, at), max(start, at)) \
            if at != start else 0.0
        step = (length - math.copysign(done, at - start)) / max(
            curve.getD1(at)[1].Length, 1e-300)
        if at + step == at or abs(step) < 1e-14 * abs(at - start):
            break
        at += step
        if abs(step) < 1e-9 * abs(at - start):
            break   # the next one would be too small to matter
    return at


def on_edge(edge, point):
    return on_stretch(edge.Curve, point, *edge.ParameterRange)


def on_face(face, point):
    """The parameters of a point on a face, in the range of the face
    where the surface goes round; beside the face they can be outside."""
    surface = face.Surface
    low_u, high_u, low_v, high_v = face.ParameterRange
    u, v = surface.parameter(point)
    if surface.isUPeriodic():
        u = _turned(u, low_u, high_u, surface.UPeriod())
    if surface.isVPeriodic():
        v = _turned(v, low_v, high_v, surface.VPeriod())
    return u, v
