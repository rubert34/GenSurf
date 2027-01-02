"""Extend — curves and surfaces continued past their ends.

Pick end points of a curve, or border edges of a surface. It is continued

* Natural: by its own mathematics, exactly. An arc stays on its circle,
  a spline keeps following the formula of its last piece. What had been
  cut off comes back first;
* Tangent: straight on;
* Curvature: in an arc that bends as much as the element does at the
  border,

for a length, or up to another element. Combined gives the element and
its extension in one: a single curve or surface wherever the extension
lies on the element's own curve or surface, otherwise two pieces joined.
Separate gives the extension alone.

The geometry is in ``extend_curve``, ``extend_surface``, ``extend_border``
(the way out of an edge), ``extend_reach`` (how far) and ``continuation``
(the mathematics). Algorithm versions: 1 is in ``extend_first``.

Not implemented: lengths that vary along the edge, and sides at a right
angle to it instead of along the neighbouring edges.
"""

import math

from . import extend_first
from .base import (GSFeature, GenSurfError, make_feature, plane_from_link,
                   resolve_linksub)
from .boundary_curves import free_boundary_edges
from .extend_curve import extension
from .extend_reach import Reach
from .extend_surface import Extension
from .extract import (PROPAGATION, _edges_shared_vertex, _edges_smooth,
                      _propagate)
from .picks import shape_of, whole_of
from .registry import register

_SMOOTH = math.radians(2.0)


class Extend(GSFeature):
    TYPE_ID = "GenSurf::Extend"
    ALGO_VERSION = 2
    HIDE_INPUTS = ("Boundary", "Element")
    REQUIRED_LINKS = ("Boundary",)
    INPUT_SLOTS = (
        ("Boundary", "End points of a curve, or edges of a surface",
         ("Vertex", "Edge"), False, True),
        ("Element", "Element to extend (else the one of the edge or point)",
         ("Face", "Edge", "Wire"), True),
        ("UpTo", "Up to: a surface, plane or curve",
         ("Face", "Edge", "Wire"), False),
    )
    ENUMS = {
        "Mode": ("Natural", "Tangent", "Curvature"),
        "Limit": ("Length", "Up to"),
        "Propagation": ("Tangent", "None", "Connected"),
        "Result": ("Combined", "Separate"),
    }
    SEGMENTED = ("Mode", "Limit", "Result")
    LABELS = {"Mode": "Goes on"}
    SIGNS = {"Length": ("Extend", "Shorten")}   # what + and - do
    PROPERTIES = (
        ("App::PropertyLinkSub", "Boundary", "Extend",
         "End points of a curve, or free edges of a surface", None),
        ("App::PropertyLinkSub", "Element", "Extend",
         "The curve or surface to extend, when the pick alone leaves a "
         "doubt (an edge between two faces, or a border curve)", None),
        ("App::PropertyEnumeration", "Mode", "Extend",
         "Natural: the element's own curve goes on, exactly. Tangent: "
         "straight on. Curvature: an arc, bent as the element is at the "
         "border", None),
        ("App::PropertyEnumeration", "Limit", "Extend",
         "By a length, or up to a surface, plane or curve: on to it, or "
         "back to it where it crosses the element", None),
        ("App::PropertyDistance", "Length", "Extend",
         "How far to extend, square to the edge. A negative length "
         "shortens: as much is taken off", "10 mm"),
        ("App::PropertyLinkSub", "UpTo", "Extend",
         "Where the element should end. A flat face or plane counts as "
         "endless", None),
        ("App::PropertyEnumeration", "Propagation", "Extend",
         "Tangent: also the edges that continue the picked one smoothly. "
         "Connected: every edge connected to it. None: only the picked "
         "ones", None),
        ("App::PropertyBool", "EvenLength", "Extend",
         "Natural surfaces: the same length all along the edge. Off, the "
         "length is exact in the middle and the surface stays untrimmed",
         False),
        ("App::PropertyEnumeration", "Result", "Extend",
         "Combined: the element with its extension. Separate: the "
         "extension alone", None),
    )

    def required(self, obj):
        return self.REQUIRED_LINKS if obj.Limit == "Length" else \
            (*self.REQUIRED_LINKS, "UpTo")

    def unused(self, obj):
        """Inputs and options without effect at the moment; the panel
        hides them."""
        names = {"UpTo"} if obj.Limit == "Length" else \
            {"Length", "EvenLength"}
        if obj.Mode != "Natural":
            names.add("EvenLength")
        subs = obj.Boundary[1] if obj.Boundary else ()
        if subs and all(s.rsplit(".", 1)[-1].startswith("Vertex")
                        for s in subs):
            names |= {"EvenLength", "Propagation"}
        return names

    def build(self, obj):
        if self.algo_version(obj) < 2:
            return extend_first.build(obj)
        linked, subs = obj.Boundary
        if not subs or not subs[0]:
            raise GenSurfError(
                "pick-a-border", "pick the end point of a curve or the edge "
                "of a surface, not the whole object", ("Boundary",))
        picked = [shape_of(linked, sub) for sub in subs]
        kinds = {p.ShapeType for p in picked}
        element = resolve_linksub(obj.Element) if obj.Element \
            else whole_of(linked, subs[0])
        reach = self._reach(obj)
        separate = obj.Result == "Separate"
        if kinds == {"Vertex"}:
            if element.Faces:
                raise GenSurfError(
                    "corner-ambiguous", "the corner of a surface is "
                    "ambiguous, as two edges meet there: pick the edge to "
                    "extend past", ("Boundary",))
            return extension(element, [p.Point for p in picked], reach,
                             separate)
        if kinds != {"Edge"}:
            raise GenSurfError(
                "pick-a-border", "pick either end points of a curve or "
                "edges of a surface", ("Boundary",))
        if not element.Faces:
            raise GenSurfError(
                "pick-a-border", "that is a curve: to extend it, pick its "
                "end point. To extend a surface whose border it is, choose "
                "the surface as the element", ("Boundary", "Element"))
        return Extension(element, self._spread(element, picked,
                                               obj.Propagation),
                         reach, separate).build()

    def _reach(self, obj):
        wish = dict(mode=obj.Mode, even=obj.EvenLength,
                    report=lambda issue: self.report(obj, issue))
        if obj.Limit == "Length":
            length = obj.Length.getValueAs("mm").Value
            if abs(length) < 1e-9:
                raise GenSurfError("length-zero", "the length is zero",
                                   ("Length",))
            if length < 0.0 and obj.Result == "Separate":
                raise GenSurfError(
                    "nothing-separate", "a negative length shortens the "
                    "element, so there is no separate extension; choose "
                    "Combined", ("Length", "Result"))
            return Reach(length=length, **wish)
        plane = plane_from_link(obj.UpTo)
        return Reach(target=None if plane else resolve_linksub(obj.UpTo),
                     plane=plane, **wish)

    @staticmethod
    def _spread(element, edges, propagation):
        level = PROPAGATION.index(propagation)
        if not level:
            return edges
        free = free_boundary_edges(element)
        seeds = [e for e in edges if any(e.isSame(f) for f in free)]
        if len(seeds) < len(edges):  # picked on another object
            return edges
        return _propagate(seeds, free, _edges_shared_vertex, _edges_smooth,
                          level, _SMOOTH)


def make_extend(doc, name="Extend"):
    return make_feature(doc, Extend, name)


register(Extend, make_extend)
