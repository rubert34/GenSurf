"""Where two surfaces cut each other, as a smooth curve.

The kernel draws such a curve as a polygon of up to some thousand straight
pieces. A surface built on that has as many control points, and a facet for
each piece. Here the same curve is one spline of degree 3, continuous in
curvature, through points worked out exactly: each lies on both surfaces, in
the plane square to the curve. Points are added until the spline is nowhere
further from the true curve than asked for.
"""

import FreeCAD as App
import Part
import numpy as np

from . import smooth_spline
from .base import KERNEL_ERRORS

#: mm, and share of its length, that a curve may be off the true one
CLOSE, _SHARE = 1e-5, 1e-6
#: a curve that needs more points than this has a corner: it stays as it is
_MOST = 400
#: the sine of the angle at which two surfaces only touch
_TOUCHING = 1e-4


class _Apart(Exception):
    """No exact place: the surfaces only touch, or end."""


def _place(surfaces, start):
    """(the point on both surfaces nearest to start, the direction of the
    curve there)."""
    here = first = np.array(start)
    for _ in range(12):
        rows, rises = [], []
        for surface in surfaces:
            at = surface.parameter(App.Vector(*here))
            normal = np.array(surface.normal(*at))
            rows.append(normal)
            rises.append(normal @ (np.array(surface.value(*at)) - here))
        way = np.cross(*rows)
        size = np.linalg.norm(way)
        if size < _TOUCHING:
            raise _Apart
        way /= size
        step = np.linalg.solve([*rows, way], [*rises, way @ (first - here)])
        here = here + step
        if np.linalg.norm(step) < 1e-9 * max(1.0, np.abs(here).max()):
            return here, way
    raise _Apart


def _on(faces, point, room):
    """The surface of the face that a point lies on."""
    vertex = Part.Vertex(point)
    face = min(faces, key=lambda f: f.distToShape(vertex)[0])
    off = (face.Surface.value(*face.Surface.parameter(point)) - point).Length
    if off > room:
        raise _Apart
    return face.Surface


def _spline(at, places, ways, closed):
    points = [App.Vector(*place) for place in places]
    if closed:
        return smooth_spline.through(points[:-1], closed=True, params=at)
    curve = Part.BSplineCurve()
    curve.interpolate(
        points, PeriodicFlag=False, Parameters=at, Scale=False,
        InitialTangent=App.Vector(*ways[0]),
        FinalTangent=App.Vector(*ways[-1]))
    return curve


def _drawn(edge, surfaces):
    polygon = edge.Curve.copy()
    polygon.segment(*edge.ParameterRange)
    corners = np.array([tuple(p) for p in polygon.getPoles()])
    run = np.concatenate(
        ([0.0], np.cumsum(np.linalg.norm(np.diff(corners, axis=0), axis=1))))
    length, closed = float(run[-1]), edge.isClosed()
    close = min(CLOSE, _SHARE * length)

    def solved(s):
        place, way = _place(surfaces, [np.interp(s, run, c)
                                       for c in corners.T])
        ahead = corners[min(np.searchsorted(run, s, "right"), len(run) - 1)] \
            - corners[max(np.searchsorted(run, s) - 1, 0)]
        return place, way if way @ ahead > 0 else -way

    at = [float(s) for s in np.linspace(0.0, length, 7)]
    found = {s: solved(s) for s in at}
    settled = set()
    while len(at) <= _MOST:
        if closed:
            found[at[-1]] = found[at[0]]
        curve = _spline(at, *zip(*(found[s] for s in at)), closed)
        poor = []
        for a, b in zip(at, at[1:]):
            if (a, b) in settled:
                continue
            for share in (0.25, 0.5, 0.75):
                there = np.array(curve.value(a + share * (b - a)))
                off = np.linalg.norm(_place(surfaces, there)[0] - there)
                if off > close:
                    poor.append(0.5 * (a + b))
                    break
            else:
                if off < 0.01 * close:  # its neighbours cannot spoil it
                    settled.add((a, b))
        if not poor:
            return curve
        found.update((s, solved(s)) for s in poor)
        at = sorted(at + poor)
    raise _Apart


def smooth(edge, one, two):
    """An edge in which the surfaces of two shapes cut each other, smooth; the
    edge itself where it is exact already, or where they do not cut
    clearly or not smoothly."""
    curve = edge.Curve
    if not isinstance(curve, Part.BSplineCurve) or curve.Degree > 1 or \
            curve.NbPoles < 3:
        return edge
    first, last = edge.ParameterRange
    middle = edge.valueAt(0.5 * (first + last))
    room = 10.0 * max(edge.Tolerance, CLOSE)
    try:
        curve = _drawn(edge, [_on(shape.Faces, middle, room)
                              for shape in (one, two)])
    except (_Apart, np.linalg.LinAlgError, *KERNEL_ERRORS):
        return edge
    return curve.toShape()
