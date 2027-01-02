"""Picked points and curves, as they lie in one plane.

Line and Circle take a point or a curve in the same slot: what is picked
there is either passed through or touched. Together the picks say which
plane that happens in, unless one is given.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import (GenSurfError, KERNEL_ERRORS, plane_from_link,
                   resolve_linksub)
from .meeting import Curve, Dot
from .moves import length_text, point_of, unit, wrong
from .picks import datum, shape_of
from .skin import array
from .touching import Plane

_FLAT = 1e-5        # of its size: how far a curve may leave the plane,
_NEVER = 1e-4       # but never further than this, in mm
_ALWAYS = 1e-6      # mm
ON = 1e-5           # mm: a point this close to a curve is on it
_LOOKS = 48         # at the least, along each smooth stretch of a curve


class Pick:
    """What is in a slot: a point, or the edges of a curve."""

    def __init__(self, obj, name):
        self.name = name
        link = getattr(obj, name)
        self.point, self.edges = None, []
        if is_point(link):
            self.point = point_of(obj, name)
            self.cloud = np.array([array(self.point)])
            return
        if datum(link[0]):
            raise wrong(name, Words(
                "{} is neither a point nor a curve with a beginning and an "
                "end",
                link[0].Label))
        shape = resolve_linksub(link)
        self.edges = [e for e in shape.Edges if not e.Degenerated]
        if not self.edges or shape.Faces:
            raise wrong(name, Words(
                "{} is neither a point nor a curve",
                link[0].Label))
        self.cloud = np.array([array(e.valueAt(t)) for e in self.edges
                               for t in np.linspace(*e.ParameterRange, 15)])

    @property
    def straight(self):
        return bool(self.edges) and all(
            isinstance(e.Curve, Part.Line) for e in self.edges)

    def element(self, plane):
        return Dot(plane.flat(self.point)) if self.point is not None \
            else Curve(self.edges, plane)

    def axis(self):
        """The direction square to a round edge: that of its plane."""
        for edge in self.edges:
            if isinstance(edge.Curve, (Part.Circle, Part.Ellipse)):
                return App.Vector(edge.Curve.Axis)
        return None


def is_point(link):
    """Is a point picked, and not a curve? The panel asks this also when
    what was picked is gone, and then shows what a point needs."""
    if datum(link[0]):
        return datum(link[0]) == "Point"
    try:
        shape = resolve_linksub(link)
    except GenSurfError:
        return True
    return not shape.Edges and len(shape.Vertexes) == 1


def upwards(normal):
    """The one of two opposite directions that is always the same one."""
    parts = np.round(array(normal), 9)
    return normal if parts[np.abs(parts).argmax()] > 0 else \
        normal.negative()


def picked_plane(obj, prop):
    """(position, normal) of the plane in a slot, None where it is empty."""
    link = getattr(obj, prop)
    if not link:
        return None
    plane = plane_from_link(link)
    if plane is None:
        raise wrong(prop, "this has to be a flat face or a plane: what "
                    "touches a curve lies in a plane with it")
    return plane


def plane_of(picks, given=None, prop="Support"):
    """The plane that the picks lie in. given: (position, normal) of the one
    that they have to lie in, which comes from the slot prop."""
    cloud = np.concatenate([pick.cloud for pick in picks])
    size = float(np.ptp(cloud, axis=0).max())
    if given is not None:
        plane = Plane(App.Vector(given[0]), unit(given[1]))
    else:
        axes = [a for a in (pick.axis() for pick in picks) if a is not None]
        if axes:
            normal = axes[0]
        else:
            _u, sizes, ways = np.linalg.svd(cloud - cloud.mean(axis=0),
                                            full_matrices=False)
            if len(sizes) < 3 or sizes[1] <= 1e-7 * sizes[0]:
                raise GenSurfError(
                    "plane-open", "all of it is in one straight line, so "
                    "there are many planes through it: pick the one that is "
                    "meant", (prop,))
            normal = App.Vector(*ways[2])
        plane = Plane(App.Vector(*picks[0].cloud[0]), upwards(unit(normal)))
    within = max(_ALWAYS, min(_FLAT * size, _NEVER))
    for pick in picks:
        far = max(abs(plane.height(App.Vector(*p))) for p in pick.cloud)
        if far > within:
            raise GenSurfError(
                "off-plane", Words(
                    "this is up to {} off the plane ",
                    length_text(far))
                + ("that is picked" if given is not None else
                   "of the others") +
                ": bring it into the plane first, for instance with "
                "Projected Curve", (pick.name, prop) if given is not None
                else [pick.name for pick in picks])
    return plane


# -- near a point ---------------------------------------------------------


def lowest(curve, first, last, base, way=None):
    """[(distance, parameter)] where a curve comes closest to a point, or to
    the line through it along way: every such place, the ends included."""
    base = array(base)
    off = np.eye(3) if way is None else np.eye(3) - np.outer(
        array(way), array(way))
    inner = [k for k in getattr(curve, "getKnots", list)()
             if first < k < last]
    ends = [first, *inner, last]
    each = max(8, _LOOKS // (len(ends) - 1))
    at = np.concatenate([np.linspace(a, b, each + 1)[:-1]
                         for a, b in zip(ends, ends[1:])] + [[last]])

    def rise(t):
        """Half the slope of the squared distance."""
        place, slope = curve.getD1(float(t))
        return float(off @ (array(place) - base) @ array(slope))

    def far(t):
        return float(np.linalg.norm(off @ (array(curve.value(float(t)))
                                           - base)))
    rises = [rise(t) for t in at]
    found = []
    if rises[0] >= 0:
        found.append(at[0])
    for a, b, one, other in zip(at, at[1:], rises, rises[1:]):
        if not (one < 0 <= other):
            continue
        for _ in range(70):
            middle = (a + b) / 2
            if middle in (a, b):
                break
            if rise(middle) < 0:
                a = middle
            else:
                b = middle
        found.append((a + b) / 2)
    if rises[-1] < 0:
        found.append(at[-1])
    return [(far(t), float(t)) for t in found]


def nearest_on(edges, point, prop):
    """(distance, place, direction there) of the nearest place of a curve,
    the way it is drawn."""
    found = []
    for edge in edges:
        far, t = min(lowest(edge.Curve, *edge.ParameterRange, point))
        found.append((far, t, edge))
    far, t, edge = min(found, key=lambda f: f[0])
    try:
        return far, edge.Curve.value(t), unit(edge.tangentAt(t))
    except (GenSurfError, *KERNEL_ERRORS):
        raise wrong(prop, "the curve has no direction at its nearest place")


def foot_on(shape, point, prop):
    """(nearest place of a face, its normal there, outwards)"""
    if len(shape.Faces) != 1:
        raise wrong(prop, "pick one face")
    face = shape.Faces[0]
    _far, pairs, _info = face.distToShape(Part.Vertex(point))
    foot = App.Vector(pairs[0][0])
    try:
        return foot, unit(face.normalAt(*face.Surface.parameter(foot)))
    except (GenSurfError, *KERNEL_ERRORS):
        raise wrong(prop, "the surface has no direction at its nearest "
                    "place")


# -- what a pick is, to guess what is meant with it -----------------------


def is_straight(shape):
    """Is it one straight edge?"""
    return not shape.Faces and len(shape.Edges) == 1 and \
        isinstance(shape.Edges[0].Curve, Part.Line)


def kind_of(source, sub):
    """Point, Line, Round (a circle or an ellipse), Curve, Plane, Turned (a
    face with an axis) or Surface; "" for anything else."""
    if datum(source) or getattr(source, "Shape", None) is None:
        return datum(source)
    shape = shape_of(source, sub)
    if len(shape.Faces) == 1:
        surface = shape.Faces[0].Surface
        return "Plane" if isinstance(surface, Part.Plane) else "Turned" \
            if isinstance(surface, (
                Part.Cylinder, Part.Cone, Part.Toroid,
                Part.SurfaceOfRevolution)) else "Surface"
    if shape.Faces:
        return ""
    if is_straight(shape):
        return "Line"
    if shape.Edges:
        return "Round" if len(shape.Edges) == 1 and isinstance(
            shape.Edges[0].Curve, (Part.Circle, Part.Ellipse)) else "Curve"
    return "Point" if len(shape.Vertexes) == 1 else ""
