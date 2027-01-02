"""Edge Fillet — rounds picked edges of a surface, a shell or a solid.

Propagation Tangency extends each picked edge along its tangent-
continuous chain; Minimal fillets exactly the picked edges. All picked
edges must belong to the same surface object. Limits end the fillet before
its edges do (``stretches``).

The size, constant or changing along the edge, and the way the fillet meets
the faces are options it shares with Surface Fillet (``fillet_options``).

Not implemented: edges to keep, corner setbacks, spine-driven fillets.
"""

import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   make_feature)
from .fillet_options import (BUTTONS, ENUMS, LABELS, OPTIONS, SECTION,
                             SECTIONS, Rounding)
from .fillet_radii import smooth_run
from . import stretches
from .picks import shape_of, split_path, whole_of
from .registry import register
from .sewing import facing_out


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
    whole = whole_of(source, path)
    return facing_out(whole) if whole.ShapeType == "Solid" else whole, edges


def spread_edges(feature, obj, shape, edges):
    """The edges that Propagation adds to the picked ones. Algorithm 1 of
    Edge Fillet and Chamfer took every connected edge for a smooth
    continuation; objects made with it stay what they are."""
    if obj.Propagation != "Tangency":
        return edges
    smooth = smooth_run(edges, shape.Edges)
    if feature.algo_version(obj) >= 2:
        return smooth
    every = smooth_run(edges, shape.Edges, "Connected")
    if len(every) > len(smooth):
        feature.report(obj, GenSurfError(
            "every-edge", "an earlier version took all connected edges, "
            f"{len(every)} instead of the {len(smooth)} that run on "
            "smoothly. To put that right, right-click the object and choose "
            "Upgrade to current algorithm", ("Propagation",),
            severity=WARNING))
    return every


def inner_edges(shape):
    """The edges between two faces."""
    return [e for e in shape.Edges if not e.Degenerated
            and len(shape.ancestorsOfType(e, Part.Face)) == 2]


class EdgeFillet(Rounding, stretches.OnStretches, GSFeature):
    TYPE_ID = "GenSurf::EdgeFillet"
    # 2: Tangency follows smooth chains only; 3: Minimal stops where the
    # picked edges do
    ALGO_VERSION = 3
    HIDE_INPUTS = ("Edges",)
    REQUIRED_LINKS = ("Edges",)
    INPUT_SLOTS = (
        ("Edges", "Edge(s) to fillet", ("Edge",), False, True),
        stretches.SLOT,
    )
    ENUMS = {"Propagation": ("Tangency", "Minimal"), **ENUMS,
             "Section": SECTIONS, **stretches.ENUMS}
    SEGMENTED = BUTTONS + ("Section",) + stretches.BUTTONS
    LABELS = {**LABELS, **stretches.LABELS}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Edges", "Fillet",
         "Edges to round (on one surface object)", None),
        ("App::PropertyEnumeration", "Propagation", "Fillet",
         "Tangency follows smooth edge chains; Minimal only the picks",
         None),
    ) + OPTIONS + SECTION + stretches.options("Fillet")

    def unused(self, obj):
        return super().unused(obj) | self.unused_limits(obj)

    def hides(self, obj):
        return ["Edges"] if obj.Result == stretches.COMBINED else []

    def build(self, obj):
        shape, picked = edges_on_one_object(obj.Edges, "edges to fillet")
        edges = spread_edges(self, obj, shape, picked)
        only = picked if obj.Propagation == "Minimal" and \
            self.algo_version(obj) >= 3 else None
        return self.on_stretches(
            obj, shape, edges, self.chains_of(obj, edges, inner_edges(shape)),
            only)

    def on_edges(self, obj, shape, edges, chains, only):
        return self.rounded(obj, shape, edges, chains, only), self.size


def make_edge_fillet(doc, name="EdgeFillet"):
    return make_feature(doc, EdgeFillet, name)


register(EdgeFillet, make_edge_fillet)
