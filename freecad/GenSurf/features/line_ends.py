"""Where a straight line meets what it should end at.

Places on the line are lengths from a point of it, negative before it. A
plane, a flat face and a straight line are taken without their borders; a
curved face, too, where the line misses the face but not the surface it is
cut from. A point that is beside the line stops it where it is nearest.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import (GenSurfError, axis_from_link, plane_from_link,
                   resolve_linksub)
from .in_plane import lowest
from .moves import length_text, point_of
from .picks import datum

#: mm: how far an endless line goes each way. FreeCAD can hold one without
#: ends, but cannot then fit the view to the model any more.
ENDLESS = 1e5
_TOUCH = 1e-6       # mm: lines that meet
_ALONG = 1e-9       # sine of an angle that counts as none


def _missed(prop, what, far):
    return GenSurfError(
        "not-reached", Words(
            "the line passes {} at a distance of {}",
            what, length_text(far)), (prop,))


def _parallel(prop, what):
    return GenSurfError(
        "not-reached", Words(
            "the line runs parallel to {} and never gets there",
            what), (prop,))


def _on_plane(prop, base, way, position, normal):
    slope = way.dot(normal)
    if abs(slope) < _ALONG * normal.Length:
        raise _parallel(prop, "the plane")
    return (position - base).dot(normal) / slope


def _on_line(prop, base, way, start, other):
    """Where two straight lines meet."""
    square = way.cross(other)
    between = start - base
    if square.Length < _ALONG:
        raise _parallel(prop, "the other one")
    far = abs(between.dot(square)) / square.Length
    if far > _TOUCH:
        raise _missed(prop, "the other one", far)
    return between.cross(other).dot(square) / square.dot(square)


def _on_faces(prop, base, way, shape):
    """(lengths, a remark)"""
    ray = Part.Line(base, base + way)
    on, beside = [], []
    for face in shape.Faces:
        met, _along = ray.intersect(face.Surface) or ((), ())
        for point in met:
            place = App.Vector(point.X, point.Y, point.Z)
            length = (place - base).dot(way)
            hit = face.distToShape(Part.Vertex(place))[0] < _TOUCH
            (on if hit else beside).append(length)
    if on:
        return on, ""
    if len(shape.Faces) == 1 and beside:
        return beside, "It ends where the surface would go on, beside the " \
            "face"
    size = max(shape.BoundBox.DiagonalLength, 1.0)
    middle = (shape.BoundBox.Center - base).dot(way)
    ray = Part.makeLine(base + way * (middle - 2 * size),
                        base + way * (middle + 2 * size))
    raise _missed(prop, "it", shape.distToShape(ray)[0])


def _on_curve(prop, base, way, shape):
    met, nearest = [], np.inf
    for edge in shape.Edges:
        if edge.Degenerated:
            continue
        for far, t in lowest(edge.Curve, *edge.ParameterRange, base, way):
            nearest = min(nearest, far)
            if far < _TOUCH:
                met.append((edge.Curve.value(t) - base).dot(way))
    if not met:
        raise _missed(prop, "the curve", nearest)
    return met


def reached(obj, prop, base, way):
    """(lengths at which the line gets to what is picked, a remark)"""
    link = getattr(obj, prop)
    plane = plane_from_link(link)
    if plane is not None:
        return [_on_plane(prop, base, way, *map(App.Vector, plane))], ""
    if datum(link[0]) == "Line":
        start, other = axis_from_link(link)
        return [_on_line(prop, base, way, start, App.Vector(other))], ""
    if datum(link[0]) == "Point":
        points = [point_of(obj, prop)]
    else:
        shape = resolve_linksub(link)
        if shape.Faces:
            return _on_faces(prop, base, way, shape)
        if len(shape.Edges) == 1 and isinstance(shape.Edges[0].Curve,
                                                Part.Line):
            curve = shape.Edges[0].Curve
            return [_on_line(prop, base, way, curve.Location,
                             App.Vector(curve.Direction))], ""
        if shape.Edges:
            return _on_curve(prop, base, way, shape), ""
        points = [v.Point for v in shape.Vertexes]
    lengths = [(p - base).dot(way) for p in points]
    far = (points[0] - base - way * lengths[0]).Length
    return lengths, "" if far < _TOUCH else \
        Words("It ends beside the point, {} from it", length_text(far))


def end_at(lengths, natural, onward, leave=0.0):
    """The one of these lengths where a line ends: the first that it gets to
    when it goes on from its natural end (onward 1), or back from its start
    (-1); else the nearest. leave: at least this far on."""
    ahead = [x for x in lengths if (x - natural) * onward > leave - 1e-9]
    pool = ahead or [x for x in lengths if abs(x - natural) >= leave]
    return min(pool, key=lambda x: abs(x - natural)) if pool else None
