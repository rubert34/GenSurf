"""Straight lines that the picked geometry has in itself: the axis of
something round, the line where two planes meet, and the one midway between
two lines.

Each function gives (first point, direction, length or None): None where
nothing says how long the line is.
"""

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError, axis_from_link, plane_from_link, \
    resolve_linksub
from .moves import unit, wrong
from .picks import datum
from .skin import array

_LONG = (Part.Ellipse, Part.Hyperbola, Part.Parabola)
_NONE = "this has no axis: pick a circle, an ellipse, or a cylinder, a " \
    "cone, a ring or another turned face"


def has_long_axis(link):
    """Is it an ellipse or the like, with axes in its plane too?"""
    if not link or datum(link[0]):
        return False
    try:
        shape = resolve_linksub(link)
    except GenSurfError:    # gone: the build says so
        return False
    return not shape.Faces and bool(shape.Edges) and \
        isinstance(shape.Edges[0].Curve, _LONG)


def axis_of(obj, prop, which):
    link = getattr(obj, prop)
    if datum(link[0]) == "Line":
        start, way = axis_from_link(link)
        return App.Vector(start), unit(way), None
    if datum(link[0]):
        raise wrong(prop, _NONE)
    shape = resolve_linksub(link)
    if len(shape.Faces) == 1:
        return _of_face(shape.Faces[0], prop)
    if shape.Faces or not shape.Edges:
        raise wrong(prop, _NONE)
    edge = shape.Edges[0]
    curve = edge.Curve
    if isinstance(curve, Part.Line) and len(shape.Edges) == 1:
        a, b = (edge.valueAt(t) for t in edge.ParameterRange)
        return a, unit(b - a), (b - a).Length
    if isinstance(curve, _LONG):
        way = {"Long": curve.XAxis, "Short": curve.YAxis}.get(
            which, curve.Axis)
        return App.Vector(curve.Location), unit(way), None
    circle = circle_of(shape.Edges)
    if circle is None:
        raise wrong(prop, _NONE)
    return App.Vector(circle.Location), unit(circle.Axis), None


def circle_of(edges):
    """The circle that all these edges are on, also where a spline draws
    it, or None."""
    circle = next((e.Curve for e in edges
                   if isinstance(e.Curve, Part.Circle)), None)
    if circle is None:
        points = [edges[0].valueAt(float(t)) for t in np.linspace(
            *edges[0].ParameterRange, 8)]
        try:
            circle = Part.Circle(points[0], points[2], points[5])
        except Part.OCCError:
            return None
    centre, normal = array(circle.Location), array(circle.Axis)
    near = 1e-5 * circle.Radius
    for edge in edges:
        for t in np.linspace(*edge.ParameterRange, 12):
            arm = array(edge.valueAt(float(t))) - centre
            if abs(np.linalg.norm(arm) - circle.Radius) > near or \
                    abs(arm @ normal) > near:
                return None
    return circle


def _of_face(face, prop):
    surface = face.Surface
    if isinstance(surface, (Part.Cylinder, Part.Cone, Part.Toroid)):
        base, way = App.Vector(surface.Center), unit(surface.Axis)
    elif isinstance(surface, Part.SurfaceOfRevolution):
        base, way = App.Vector(surface.Location), unit(surface.Direction)
    elif isinstance(surface, Part.Sphere):
        raise wrong(prop, "a ball has an axis in every direction: take its "
                    "center with Point, and a direction")
    else:
        raise wrong(prop, _NONE)
    u0, u1, v0, v1 = face.ParameterRange
    along = [(edge.valueAt(float(t)) - base).dot(way)
             for edge in face.Edges if not edge.Degenerated
             for t in np.linspace(*edge.ParameterRange, 33)] + \
        [(surface.value(u0, float(v)) - base).dot(way)
         for v in np.linspace(v0, v1, 65)]
    low, high = min(along), max(along)
    return base + way * low, way, high - low if high - low > 1e-6 else None


def where_planes_meet(obj, props):
    """(first point, direction, None, angle between the planes)"""
    found = []
    for prop in props:
        link = getattr(obj, prop)
        plane = plane_from_link(link)
        if plane is None:
            raise wrong(prop, "this is not a flat face or a plane")
        base = App.Vector(plane[0])
        middle = base if datum(link[0]) else \
            resolve_linksub(link).Faces[0].CenterOfMass
        found.append((base, unit(plane[1]), App.Vector(middle)))
    (a, one, seen_a), (b, other, seen_b) = found
    line = one.cross(other)
    if line.Length < 1e-9:
        raise GenSurfError("planes-parallel", "the planes are parallel and "
                           "never meet", props)
    meet = a + line.cross(one) * (
        (b - a).dot(other) / line.cross(one).dot(other))
    way = unit(line)
    middle = (seen_a + seen_b) * 0.5
    angle = np.degrees(np.arctan2(line.Length, abs(one.dot(other))))
    return meet + way * (middle - meet).dot(way), way, None, float(angle)


class Pair:
    """Two straight lines, seen together. places: where each one was
    clicked, as a share of its length."""

    def __init__(self, obj, props, places):
        self.lines = [_seen(getattr(obj, p), s) for p, s in zip(
            props, places)]
        (a, one, _), (b, other, _) = self.lines
        self.square = one.cross(other)
        self.parallel = self.square.Length < 1e-7
        gap = b - a
        if self.parallel:
            gap = gap - one * gap.dot(one)
            if gap.Length < 1e-7:
                raise GenSurfError("lines-alike", "both are the same line",
                                   props)
            self.apart = gap.Length
            middle = (self.lines[0][2] + self.lines[1][2]) * 0.5
            self.start = a + gap * 0.5 + one * (middle - a).dot(one)
            return
        size = self.square.dot(self.square)
        self.feet = (a + one * (gap.cross(other).dot(self.square) / size),
                     b + other * (gap.cross(one).dot(self.square) / size))
        self.apart = (self.feet[1] - self.feet[0]).Length
        self.start = (self.feet[0] + self.feet[1]) * 0.5

    def sides(self):
        """1 or -1 for each line: the way from where they meet to where it
        was clicked."""
        return [1 if (seen - foot).dot(way) >= 0 else -1
                for (_base, way, seen), foot in zip(self.lines, self.feet)]

    def halved(self, sides):
        """(direction that halves the angle between these sides of the
        lines, that angle)"""
        one, other = (line[1] * side for line, side in zip(
            self.lines, sides))
        return unit(one + other), float(np.degrees(np.arctan2(
            self.square.Length, one.dot(other))))


def _seen(link, place):
    """(a point of the line, its direction, where it was clicked)"""
    base, way = axis_from_link(link)
    base, way = App.Vector(base), unit(way)
    if datum(link[0]):
        return base, way, base
    edge = resolve_linksub(link).Edges[0]
    if len(edge.Vertexes) < 2:      # without ends
        return base, way, base
    first, last = edge.ParameterRange
    return base, way, edge.valueAt(first + place * (last - first))
