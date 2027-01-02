"""Edge Fillet — rounds picked edges of a surface, a shell or a solid.

Propagation Tangency extends each picked edge along its tangent-
continuous chain; Minimal fillets exactly the picked edges. All picked
edges must belong to the same surface object. Limits end the fillet before
its edges do (``stretches``).

The size, constant or changing along the edge, and the way the fillet meets
the faces are options it shares with Surface Fillet (``fillet_options``).

What the kernel cannot do is left to GenSurf's own rolling ball
(``edge_rolled``): untouched edges, which the fillet rests on where it is
wider than the face beside it, and sections square to a spine.

Where three or more of the edges meet, the fillets may end before the
corner, which a surface of its own closes (``corner_reach``).
"""

import Part

from ..words import Words, joined
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   make_feature)
from .fillet_options import (BUTTONS, CURVATURE, ENUMS, LABELS, OPTIONS,
                             ROUGH, SECTION, SECTIONS, Rounding)
from .fillet_radii import smooth_run
from . import edge_rolled, stretches
from .corner_reach import WiderCorners, corners
from .picks import shape_of, split_path, whole_of
from .registry import register
from .sewing import facing_out


def edges_on_one_object(links, what):
    """(shape, [edges]) for a LinkSubList whose picks must all live on
    the same document object."""
    if not links:
        raise GSFeatureError(Words("{}: pick at least one edge", what))
    source, path = links[0][0], None
    edges = []
    for linked, subs in links:
        if linked is not source:
            raise GSFeatureError(
                Words(
                    "{}: all edges must belong to the same surface ({} vs {})",
                    what, source.Label, linked.Label))
        for sub in (subs if subs else ("",)):
            if not sub:
                raise GSFeatureError(
                    Words(
                        "{}: pick individual edges, not whole objects",
                        what))
            if path not in (None, split_path(sub)[0]):
                raise GSFeatureError(
                    Words(
                        "{}: all edges must belong to the same surface",
                        what))
            path = split_path(sub)[0]
            shape = shape_of(source, sub)
            if shape.ShapeType != "Edge":
                raise GSFeatureError(
                    Words(
                        "{}: expected an edge, got {}",
                        what, shape.ShapeType))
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
            "every-edge", Words(
                "an earlier version took all connected edges, {} instead of "
                "the {} that run on smoothly. To put that right, right-click "
                "the object and choose Upgrade to current algorithm",
                len(every), len(smooth)), ("Propagation",),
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
    ) + edge_rolled.SLOTS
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
    ) + OPTIONS + SECTION + stretches.options("Fillet") \
        + edge_rolled.OPTIONS + (
        ("App::PropertyLength", "CornerReach", "Fillet",
         "Where three or more of the edges meet: how far before the corner "
         "the fillets end. A smooth surface closes the corner. 0: the "
         "fillets go up to it", "0 mm"),
    )
    #: how many corners there are that CornerReach has an effect on
    corner_count = None

    def unused(self, obj):
        out = super().unused(obj) | self.unused_limits(obj)
        if edge_rolled.wants_rolling(obj) or \
                self.corner_count == 0 and not obj.CornerReach.Value:
            out.add("CornerReach")
        return out

    def hides(self, obj):
        return ["Edges"] if obj.Result == stretches.COMBINED else []

    def build(self, obj):
        shape, picked = edges_on_one_object(obj.Edges, "edges to fillet")
        self.untouched = self._untouched(obj)
        edges = spread_edges(self, obj, shape, picked)
        only = picked if obj.Propagation == "Minimal" and \
            self.algo_version(obj) >= 3 else None
        return self.on_stretches(
            obj, shape, edges, self.chains_of(obj, edges, inner_edges(shape)),
            only)

    @staticmethod
    def _untouched(obj):
        if not obj.Untouched:
            return []
        if any(source is not obj.Edges[0][0] for source, _s in obj.Untouched):
            raise GenSurfError(
                "untouched-elsewhere", "the untouched edges have to be on "
                "the same object as the edges to round", ("Untouched",))
        return edges_on_one_object(obj.Untouched, "untouched edges")[1]

    def on_edges(self, obj, shape, edges, chains, only):
        if edge_rolled.wants_rolling(obj):
            return edge_rolled.RolledEdges(self, obj, self.untouched).build(
                shape, chains)
        found = corners(shape, chains)
        self.corner_count = len(found)
        try:
            whole = self.rounded(obj, shape, edges, chains, only)
            return self._with_reach(obj, shape, whole, found), self.size
        except GenSurfError as err:
            if err.key == "fillet-failed":
                err.message += ". If it would run over an edge beside it, " \
                    "pick that one as an untouched edge: the fillet then " \
                    "ends there"
            raise

    def _with_reach(self, obj, shape, whole, found):
        """The same with the corners made again, as CornerReach says."""
        reach = obj.CornerReach.getValueAs("mm").Value
        if not reach:
            return whole
        if not found:
            self._add("There is no corner where three of these edges meet: "
                      "Corner Reach changes nothing.")
            return whole
        order = 2 if obj.Continuity == CURVATURE else 1
        made = WiderCorners(shape, whole, found, self.size, reach, order)
        whole = made.build()
        self._add(("A smooth surface closes the corner" if len(found) == 1
                   else Words("Smooth surfaces close {} corners", len(found)))
                  + Words(", tangent within {:.1g}°", max(made.angle, 0.001))
                  + (Words(", curvature within {:.1%}", max(made.bend, 0.001))
                     if order == 2 else "") + ".")
        if made.angle > ROUGH:
            self.report(obj, GenSurfError(
                "corner-not-smooth", Words(
                    "the surface at the corner has an angle of up to {:.1f}° "
                    "with what is around it: another corner reach may make "
                    "it smoother",
                    made.angle), ("CornerReach",),
                severity=WARNING))
        return whole

    def _add(self, words):
        self.finding = joined("\n", filter(None, (self.finding, words)))


def make_edge_fillet(doc, name="EdgeFillet"):
    return make_feature(doc, EdgeFillet, name)


register(EdgeFillet, make_edge_fillet)
