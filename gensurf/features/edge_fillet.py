"""Edge Fillet — rounds picked edges of a surface or shell at a constant
radius.

Propagation Tangency extends each picked edge along its tangent-
continuous chain; Minimal fillets exactly the picked edges. All picked
edges must belong to the same surface object.

Not implemented: variable radius, conic sections, edges to keep,
limiting elements, corner setbacks, spine-driven fillets and trimmed
ribbons — the constant-radius core covers the overwhelming share of
real use.
"""

import math

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, make_feature, KERNEL_ERRORS)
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


class EdgeFillet(GSFeature):
    TYPE_ID = "GenSurf::EdgeFillet"
    HIDE_INPUTS = ("Edges",)
    REQUIRED_LINKS = ("Edges",)
    INPUT_SLOTS = (
        ("Edges", "Edge(s) to fillet", ("Edge",), False, True),
    )
    ENUMS = {
        "Propagation": ("Tangency", "Minimal"),
    }
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Edges", "Fillet",
         "Edges to round (on one surface object)", None),
        ("App::PropertyDistance", "Radius", "Fillet",
         "Fillet radius", "5 mm"),
        ("App::PropertyEnumeration", "Propagation", "Fillet",
         "Tangency follows smooth edge chains; Minimal only the picks",
         None),
    )

    def build(self, obj):
        shape, picked = edges_on_one_object(obj.Edges, "edges to fillet")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")
        if obj.Propagation == "Tangency":
            picked = propagate_tangent(shape, picked)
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
