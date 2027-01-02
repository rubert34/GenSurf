"""What Translate, Rotate, Scale, Symmetry and Reposition share.

Each of them moves any number of elements by one rule, once or several
times over, and gives the moved elements alone or together with the ones
they came from. A tool only says what the rule is (``steps``): one
placement or matrix for every copy.

The result stays as exact as its source. A move, a turn, a mirror image and
a scaling by one ratio keep a circle a circle and a plane a plane. Only a
ratio that differs from one direction to another turns them into free-form
ones, still without any loss.
"""

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GenSurfError, axis_from_link, plane_from_link,
                   resolve_linksub)
from .picks import datum, place_of
from .split import one_by_one

ALIKE = 1e-9   # ratios that differ by less are one
ORIGINAL = "Both"


def copies_property(group):
    return ("App::PropertyInteger", "Copies", group,
            "How many: each one is moved on from the one before", 1)


def spacing_property(group, what):
    return ("App::PropertyEnumeration", "Spacing", group,
            Words(
                "Between copies: the {} is from each one to the next. To the "
                "last copy: the {} is shared out evenly",
                what, what), None)


def result_property(group, done):
    return ("App::PropertyEnumeration", "Result", group,
            Words(
                "The {} elements alone, or both: the original ones are in "
                "the result too",
                done), None)


SPACINGS = ("Between copies", "To the last copy")


class Moved(GSFeature):
    """A tool that gives its elements somewhere else."""

    REQUIRED_LINKS = ("Elements",)
    #: slots that take an edge or a corner that is clicked, as a curve or a
    #: point of its own, and else the whole object
    BORDERS = ("Elements",)
    #: what the last build found out, for the panel
    finding = ""

    def steps(self, obj, shapes):
        """The placement or matrix of every copy."""
        raise NotImplementedError

    def hides(self, obj):
        """An element that was moved is hidden, one that was repeated or
        mirrored stays."""
        repeated = getattr(obj, "Copies", 1) > 1
        return () if repeated and obj.Result != ORIGINAL else ("Elements",)

    def build(self, obj):
        self.finding = ""
        shapes = [resolve_linksub(link) for link in one_by_one(obj.Elements)]
        exact = self.PLACED or self.algo_version(obj) >= 2
        moved = [image(shape, step, exact)
                 for step in self.steps(obj, shapes) for shape in shapes]
        return self._together(obj, shapes, moved)

    def _together(self, obj, shapes, moved):
        if obj.Result == ORIGINAL:
            moved = [s.copy() for s in shapes] + moved
        out = moved[0] if len(moved) == 1 else Part.makeCompound(moved)
        if self.PLACED:
            # FreeCAD gives the shape the Placement of the object at every
            # recompute, so a position has to be put there
            obj.Placement = out.Placement
        return out


def count(obj):
    return max(int(obj.Copies), 1)


def image(shape, step, exact=True):
    """The shape moved by a placement or a matrix."""
    if isinstance(step, App.Placement):
        out = shape.copy()
        out.Placement = step.multiply(out.Placement)
        return out
    if shape.ShapeType == "Vertex":
        return Part.Vertex(step.multVec(shape.Point))
    if exact and alike(step):
        out = shape.copy()
        out.transformShape(step, True)
        return out
    return shape.transformGeometry(step)


def alike(matrix):
    """Does it keep every shape similar (one ratio, mirrored or not)?"""
    columns = [App.Vector(*(matrix.A[4 * row + col] for row in range(3)))
               for col in range(3)]
    size = columns[0].Length
    return all(abs(c.Length - size) <= ALIKE * size for c in columns) and \
        all(abs(columns[i].dot(columns[i - 1])) <= ALIKE * size ** 2
            for i in range(3))


def stretch(frame, ratios):
    """Scaled along the axes of a placement, away from its origin."""
    x, y, z = ratios
    return frame.toMatrix().multiply(App.Matrix(
        x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1)).multiply(
            frame.inverse().toMatrix())


def along(direction, origin):
    """A placement whose Z axis is the direction."""
    return App.Placement(
        origin, App.Rotation(App.Vector(0, 0, 1), App.Vector(direction)))


# -- picks --------------------------------------------------------------------


def wrong(prop, text):
    return GenSurfError("pick-unfit", text, (prop,))


def point_of(obj, prop):
    """Where a picked point is."""
    linked, _subs = link = getattr(obj, prop)
    if datum(linked) == "Point":
        return place_of(linked).Base
    shape = resolve_linksub(link)
    if shape.ShapeType != "Vertex" and len(shape.Vertexes) == 1 \
            and not shape.Edges:
        shape = shape.Vertexes[0]
    if shape.ShapeType != "Vertex":
        raise wrong(prop, Words("{} is not a point", linked.Label))
    return App.Vector(shape.Point)


def axes_of(obj, prop):
    """The placement of a picked coordinate system or datum plane; that of
    the document where nothing is picked."""
    link = getattr(obj, prop)
    if not link:
        return App.Placement()
    linked = link[0]
    if datum(linked) in ("Axes", "Plane"):
        return App.Placement(place_of(linked))
    if getattr(linked, "GSType", "") == "GenSurf::DatumPlane":
        surface = resolve_linksub(link).Faces[0].Surface
        place = App.Placement(surface.Position, surface.Rotation)
        return place
    raise wrong(prop, Words(
        "{} has no axes: pick a coordinate system or a datum plane",
        linked.Label))


def reference(obj, prop):
    """("Point" | "Line" | "Plane", position, direction or None)."""
    link = getattr(obj, prop)
    plane = plane_from_link(link)
    if plane is not None:
        return "Plane", App.Vector(plane[0]), unit(plane[1])
    linked = link[0]
    shape = None if datum(linked) else resolve_linksub(link)
    if datum(linked) == "Point" or shape is not None and not shape.Edges \
            and len(shape.Vertexes) == 1:
        return "Point", point_of(obj, prop), None
    if datum(linked) == "Line" or shape is not None and \
            len(shape.Edges) == 1 and isinstance(shape.Edges[0].Curve,
                                                 Part.Line):
        base, direction = axis_from_link(link)
        return "Line", App.Vector(base), unit(direction)
    raise wrong(prop, Words(
        "{} is neither a point, nor a straight line, nor a flat face or plane",
        linked.Label))


def unit(vector):
    vector = App.Vector(vector)
    if vector.Length < 1e-12:
        raise GenSurfError("direction-null", "the direction has no length")
    return vector.normalize()


def length_text(value):
    """A length as the user has FreeCAD show it."""
    return App.Units.Quantity(value, App.Units.Length).UserString


def angle_text(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") + "°"
