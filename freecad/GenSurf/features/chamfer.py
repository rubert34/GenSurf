"""Chamfer — bevels picked edges of a surface or shell.

Modes: Length1/Angle (second distance derived as L1·tan(angle)) and
Length1/Length2. Reverse swaps which side gets which length.
Propagation Tangency/Minimal and the limits as in Edge Fillet.

Not implemented: chordal-length and height-based modes, a hold curve,
and corner capping.
"""

import math

from ..words import Words
from . import stretches
from .base import (GenSurfError, GSFeature, GSFeatureError, make_feature)
from .edge_fillet import edges_on_one_object, inner_edges, spread_edges
from .fillet_radii import chains
from .kernel_fillets import bevelled
from .registry import register


class Chamfer(stretches.OnStretches, GSFeature):
    TYPE_ID = "GenSurf::Chamfer"
    # 2: Tangency follows smooth chains only; 3: Minimal stops where the
    # picked edges do
    ALGO_VERSION = 3
    HIDE_INPUTS = ("Edges",)
    REQUIRED_LINKS = ("Edges",)
    INPUT_SLOTS = (
        ("Edges", "Edges to chamfer", ("Edge",), False, True),
        stretches.SLOT,
    )
    ENUMS = {
        "Mode": ("Length1/Angle", "Length1/Length2"),
        "Propagation": ("Tangency", "Minimal"),
        **stretches.ENUMS,
    }
    SEGMENTED = stretches.BUTTONS
    LABELS = {"Mode": "Given", "Reverse": "Swap sides", **stretches.LABELS}
    CUSTOM_PANEL = "marked"
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Edges", "Chamfer",
         "Edges to bevel (on one surface object)", None),
        ("App::PropertyEnumeration", "Mode", "Chamfer",
         "Which two sizes are given", None),
        ("App::PropertyDistance", "Length1", "Chamfer",
         "How far it goes from the edge on the first face", "1 mm"),
        ("App::PropertyDistance", "Length2", "Chamfer",
         "How far it goes from the edge on the second face", "1 mm"),
        ("App::PropertyAngle", "Angle", "Chamfer",
         "Angle between the chamfer and the first face", "45 deg"),
        ("App::PropertyBool", "Reverse", "Chamfer",
         "The first length goes to the other face", False),
        ("App::PropertyEnumeration", "Propagation", "Chamfer",
         "Tangency: also the edges that continue the picked ones smoothly. "
         "Minimal: only the picked ones",
         None),
    ) + stretches.options("Chamfer")

    def unused(self, obj):
        return self.unused_limits(obj) | {
            "Length2" if obj.Mode == "Length1/Angle" else "Angle"}

    def hides(self, obj):
        return ["Edges"] if obj.Result == stretches.COMBINED else []

    def build(self, obj):
        self.marks = ()
        shape, picked = edges_on_one_object(obj.Edges, "edges to chamfer")
        self._lengths(obj)      # to say what is wrong with them first
        edges = spread_edges(self, obj, shape, picked)
        only = picked if obj.Propagation == "Minimal" and \
            self.algo_version(obj) >= 3 else None
        return self.on_stretches(
            obj, shape, edges, chains(edges, inner_edges(shape)), only)

    @staticmethod
    def _lengths(obj):
        """The lengths that go to the kernel, in its order."""
        d1 = obj.Length1.getValueAs("mm").Value
        if d1 < 1e-9:
            raise GSFeatureError("length 1 is zero")
        if obj.Mode == "Length1/Angle":
            ang = obj.Angle.getValueAs("deg").Value
            if not 0 < ang < 90:
                raise GSFeatureError(
                    "the chamfer angle must be between 0 and 90 degrees")
            d2 = d1 * math.tan(math.radians(ang))
        else:
            d2 = obj.Length2.getValueAs("mm").Value
            if d2 < 1e-9:
                raise GSFeatureError("length 2 is zero")
        return (d2, d1) if obj.Reverse else (d1, d2)

    def on_edges(self, obj, shape, edges, _chains, _only):
        d1, d2 = self._lengths(obj)
        result = bevelled(shape, edges, d1, d2, self.algo_version(obj) >= 3)
        if result is None:
            raise GenSurfError(
                "chamfer-failed", Words(
                    "no chamfer of {:.4g} x {:.4g} mm fits here: it is too "
                    "large for the faces beside the edge, or these run on "
                    "smoothly and there is no corner to cut",
                    d1, d2),
                ("Edges", "Length1", "Length2"))
        return result, max(d1, d2)


def make_chamfer(doc, name="Chamfer"):
    return make_feature(doc, Chamfer, name)


register(Chamfer, make_chamfer)
