"""Projection — a curve projected onto a support surface.

Along the normals each point goes to the nearest place whose normal points
at it (see feet.py); on planes, and in files from before algorithm 2, the
kernel does it (``shape.project``). In a direction it is
``shape.makeParallelProjection``.
"""

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, curve_wires,
                   is_datum_plane, make_feature, resolve_linksub,
                   shape_beside)
from .feet import laid
from .registry import register

_CLOSE = 1e-5   # mm: how closely the curve follows the exact one


class ProjectedCurve(GSFeature):
    TYPE_ID = "GenSurf::ProjectedCurve"
    ALGO_VERSION = 2    # 2: own way along the normals, across joined faces
    SEVERAL = True   # the panel offers to keep one piece
    REQUIRED_LINKS = ("Base", "Support")
    INPUT_SLOTS = (
        ("Base", "Curve or sketch to project", ("Edge", "Wire"), False),
        ("Support", "Surface to project onto", ("Face", "Shell"), False),
    )
    ENUMS = {
        "Mode": ("Normal", "Direction"),
    }
    LABELS = {"Mode": "Project", "Direction": "Along"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Base", "Projection",
         "Edge or wire to project", None),
        ("App::PropertyLinkSub", "Support", "Projection",
         "Surface to project onto", None),
        ("App::PropertyEnumeration", "Mode", "Projection",
         "Normal: each point goes the shortest way to the surface. "
         "Direction: all of them go the same way",
         None),
        ("App::PropertyVector", "Direction", "Projection",
         "Direction as three numbers; only their proportion counts",
         App.Vector(0, 0, 1)),
    )

    #: what the last build found out, for the panel
    finding = ""

    def unused(self, obj):
        return {"Direction"} if obj.Mode == "Normal" else set()

    def build(self, obj):
        self.finding = ""
        base = resolve_linksub(obj.Base)
        wires = curve_wires(base)
        support = shape_beside(obj.Support, base) if \
            is_datum_plane(obj.Support) else \
            resolve_linksub(obj.Support)
        if not support.Faces:
            raise GSFeatureError("what is picked as the surface has no face")

        faces = support.Faces
        curved = [f for f in faces if not isinstance(f.Surface, Part.Plane)]
        if obj.Mode == "Normal" and self.algo_version(obj) >= 2 and curved:
            return self._squarely(obj, wires, faces)
        results = []
        for wire in wires:
            if obj.Mode == "Direction":
                d = obj.Direction
                if d.Length < 1e-12:
                    raise GSFeatureError("the direction is 0, 0, 0")
                projected = support.makeParallelProjection(wire, d)
            else:
                projected = support.project([wire])
            if not projected.isNull() and projected.Edges:
                results.append(projected)

        if not results:
            raise GSFeatureError(
                "the curve misses the surface in this direction")
        return results[0] if len(results) == 1 else Part.makeCompound(results)

    def _squarely(self, obj, wires, faces):
        """Each point of the curve at the nearest place where the surface's
        normal goes through it."""
        edges, feet = laid([e for wire in wires for e in wire.Edges], faces,
                           _CLOSE)
        if not edges:
            raise GenSurfError(
                "no-foot", "no part of the surface lies squarely under the "
                "curve",
                ("Base", "Support"))
        found = [Part.Wire(chain) for chain in Part.sortEdges(
            edges, 1e-5 * feet.size)]
        if len(found) > len(wires):
            self.finding = Words(
                "{} pieces: between them nothing of the surface lies "
                "squarely under the curve, or it bends so much that the "
                "nearest place jumps.",
                len(found))
        return found[0] if len(found) == 1 else Part.makeCompound(found)


def make_projected_curve(doc, name="Project"):
    return make_feature(doc, ProjectedCurve, name)


register(ProjectedCurve, make_projected_curve)
