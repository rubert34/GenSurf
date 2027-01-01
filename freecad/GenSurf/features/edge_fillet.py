"""Edge Fillet — rounds picked edges of a surface or shell at a constant
radius.

Propagation Tangency extends each picked edge along its tangent-
continuous chain; Minimal fillets exactly the picked edges. All picked
edges must belong to the same surface object.

Continuity Curvature gives sides without a jump in curvature, and still a
true arc in the middle; Surface Fillet has the same options, from here.

Not implemented: variable radius, conic sections, edges to keep,
limiting elements, corner setbacks, spine-driven fillets and trimmed
ribbons.
"""

import math


from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   make_feature, KERNEL_ERRORS)
from .fillet_engine import SmoothFillet
from .picks import shape_of, split_path, whole_of
from .registry import register
from .extract import _edges_shared_vertex, _edges_smooth, _propagate

_SMOOTH_TOL = math.radians(2.0)


def edges_on_one_object(links, what):
    """(shape, [edges]) for a LinkSubList whose picks must all live on
    the same document object."""
    if not links:
        raise GSFeatureError(f"{what}: pick at least one edge")
    source, path = links[0][0], None
    edges = []
    for linked, subs in links:
        if linked is not source:
            raise GSFeatureError(
                f"{what}: all edges must belong to the same surface "
                f"({source.Label} vs {linked.Label})")
        for sub in (subs if subs else ("",)):
            if not sub:
                raise GSFeatureError(
                    f"{what}: pick individual edges, not whole objects")
            if path not in (None, split_path(sub)[0]):
                raise GSFeatureError(
                    f"{what}: all edges must belong to the same surface")
            path = split_path(sub)[0]
            shape = shape_of(source, sub)
            if shape.ShapeType != "Edge":
                raise GSFeatureError(
                    f"{what}: expected an edge, got {shape.ShapeType}")
            edges.append(shape)
    return whole_of(source, path), edges


def propagate_tangent(shape, edges):
    """Extend the picked edges along tangent-continuous chains."""
    return _propagate(
        edges, shape.Edges, _edges_shared_vertex, _edges_smooth,
        "Tangent continuity", _SMOOTH_TOL)


#: options that Edge Fillet and Surface Fillet share
CONTINUITY = ("Tangent", "Curvature")
RADIUS_OF = ("Arc in the middle", "Round fillet it replaces")
SIDE_OPTIONS = (
    ("App::PropertyEnumeration", "Continuity", "Fillet",
     "Tangent: a round fillet. Curvature: sides that continue the "
     "curvature of the faces, and a true arc in the middle", None),
    ("App::PropertyPercent", "LeadIn", "Fillet",
     "How much further out the fillet starts than a round one with the "
     "radius of its arc. More of it: softer sides, and less of an arc", 50),
    ("App::PropertyEnumeration", "RadiusOf", "Fillet",
     "What the radius is that of: the arc in the middle, or the round "
     "fillet that touches the faces along the same lines", None),
)
SIDE_BUTTONS = ("Continuity", "RadiusOf")
SIDE_ENUMS = {"Continuity": CONTINUITY, "RadiusOf": RADIUS_OF}
LEAST_LEAD, MOST_LEAD = 5, 90


def unused_side_options(obj):
    """What a round fillet has no use for."""
    return {"LeadIn", "RadiusOf"} if obj.Continuity == "Tangent" else set()


def smooth_fillet(feature, obj, shape, edges):
    """shape with curvature-continuous fillets along edges; says in the
    panel what came out."""
    radius = obj.Radius.getValueAs("mm").Value
    if not LEAST_LEAD <= obj.LeadIn <= MOST_LEAD:
        raise GenSurfError(
            "fillet-lead-in", f"the lead-in has to be between {LEAST_LEAD} "
            f"and {MOST_LEAD} %", ("LeadIn",))
    wider = 1.0 + obj.LeadIn / 100.0
    if obj.RadiusOf == RADIUS_OF[0]:
        ball = radius * wider
    else:
        ball, radius = radius, radius / wider
    fillet = SmoothFillet(shape, edges, ball, radius)
    result = fillet.build()
    least, most = fillet.radii
    arc = fillet.arcs
    feature.finding = (
        f"Arc in the middle: radius {_mm(least)}"
        + (f" to {_mm(most)}" if most > least * 1.001 else "")
        + f" over {arc[0]:.0%}"
        + (f" to {arc[1]:.0%}" if arc[1] - arc[0] > 0.01 else "")
        + f" of the turn. Same contact lines as a round fillet of "
        f"{_mm(ball)}.\nAlong the contact lines: tangent within "
        f"{max(fillet.angle, 0.001):.1g}°, curvature within "
        f"{max(fillet.bend, 0.001):.1%} of that of the arc.")
    if most > radius * 1.001:
        feature.report(obj, GenSurfError(
            "fillet-sharp-angle", "where the faces meet at a sharp angle "
            f"or bend towards each other, a radius of {_mm(radius)} leaves "
            f"no arc in the middle: it goes up to {_mm(most)} there. Less "
            "lead-in keeps the radius", ("LeadIn", "Radius"),
            severity=WARNING))
    return result


def _mm(value):
    return f"{value:.4g} mm"


class EdgeFillet(GSFeature):
    TYPE_ID = "GenSurf::EdgeFillet"
    HIDE_INPUTS = ("Edges",)
    REQUIRED_LINKS = ("Edges",)
    INPUT_SLOTS = (
        ("Edges", "Edge(s) to fillet", ("Edge",), False, True),
    )
    ENUMS = {
        "Propagation": ("Tangency", "Minimal"),
        **SIDE_ENUMS,
    }
    SEGMENTED = SIDE_BUTTONS
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Edges", "Fillet",
         "Edges to round (on one surface object)", None),
        ("App::PropertyDistance", "Radius", "Fillet",
         "Fillet radius", "5 mm"),
        ("App::PropertyEnumeration", "Propagation", "Fillet",
         "Tangency follows smooth edge chains; Minimal only the picks",
         None),
    ) + SIDE_OPTIONS

    #: what the last recompute measured, for the panel
    finding = ""

    def unused(self, obj):
        return unused_side_options(obj)

    def build(self, obj):
        self.finding = ""
        shape, picked = edges_on_one_object(obj.Edges, "edges to fillet")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")
        if obj.Propagation == "Tangency":
            picked = propagate_tangent(shape, picked)
        if obj.Continuity == "Curvature":
            return smooth_fillet(self, obj, shape, picked)
        try:
            result = shape.makeFillet(radius, picked)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(
                f"fillet of radius {radius} mm failed — it may be too "
                f"large for this geometry ({err})")
        if result.isNull() or not result.Faces:
            raise GSFeatureError("fillet produced no surface")
        return result


def make_edge_fillet(doc, name="EdgeFillet"):
    return make_feature(doc, EdgeFillet, name)


register(EdgeFillet, make_edge_fillet)
