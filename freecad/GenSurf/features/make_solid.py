"""Make Solid — turns a closed set of surfaces into a solid.

The picked surfaces are sewn into shells. Flat openings that are left get a
flat face (optional, CapPlanarHoles); borders in the same plane that lie
inside each other are the two sides of one wall. Each closed shell is a
solid of its own, and one inside another is a hollow in it. Openings that
are not flat cannot be capped automatically: close them first with a Fill or
Blend surface and include it in the selection.
"""

import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   WARNING, make_feature, resolve_linksublist)
from .known import once
from .pieces import pieces
from .registry import register
from .sewing import border, facing_out, sew

_FLAT = 1e-5    # of the size: borders that lie in the same plane


class MakeSolid(GSFeature):
    TYPE_ID = "GenSurf::MakeSolid"
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Surfaces that enclose the solid",
         ("Face", "Shell"), False, True),
    )
    LABELS = {"CapPlanarHoles": "Close flat openings"}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Make Solid",
         "Surfaces to solidify", None),
        ("App::PropertyBool", "CapPlanarHoles", "Make Solid",
         "Close openings whose border is flat with a face", True),
    )

    def build(self, obj):
        faces = [face.copy() for face in once(
            f for shape in resolve_linksublist(obj.Elements)
            for f in shape.Faces)]
        if not faces:
            raise GSFeatureError("the selection contains no surface")

        shape = sew(faces)
        count = len(shape.Faces)
        # a flat piece closes nothing by itself
        parts = [part for part in pieces(shape) if part.findPlane() is None]
        if parts:
            shape = Part.makeCompound(parts)
        if free := border(shape):
            if not obj.CapPlanarHoles:
                raise GSFeatureError(
                    "the surfaces do not enclose a volume — there are open "
                    "boundaries")
            caps = _caps(free)
            count += len(caps)
            shape = sew(shape.Faces + caps)
        shells = [shell for shell in shape.Shells if shell.isClosed()]
        if not shells and len(shape.Faces) == 1 and not border(shape):
            shells = [Part.Shell(shape.Faces)]      # a ball
        if not shells:
            raise GSFeatureError(
                "capping did not close the volume — check for gaps between "
                "the surfaces")
        left = count - sum(len(s.Faces) for s in shells)
        if left:
            self.report(obj, GenSurfError(
                "surfaces-left-out", Words(
                    "left out, being no part of a closed volume: {} of the "
                    "surfaces",
                    left), ("Elements",),
                severity=WARNING))
        try:
            solids = solids_of(shells)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("solidification failed ({})", err))
        if len(solids) > 1:
            self.finding = Words("{} separate solids.", len(solids))
        return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def _caps(free):
    """Flat faces that close the openings."""
    groups = []     # [plane, its loops]
    for edges in Part.sortEdges(free):
        try:
            loop = Part.Wire(edges)
        except KERNEL_ERRORS:
            loop = None
        if loop is None or not loop.isClosed():
            raise GSFeatureError(
                "the border of an opening does not close")
        plane = Part.makeCompound(loop.Edges).findPlane()
        if plane is None:
            raise GSFeatureError(
                "an opening is not flat: close it with Fill, and add that "
                "surface")
        for other, loops in groups:
            if _same_plane(plane, other, loop):
                loops.append(loop)
                break
        else:
            groups.append((plane, [loop]))
    caps = []
    for _plane, loops in groups:
        try:
            caps += Part.makeFace(loops, "Part::FaceMakerBullseye").Faces
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words(
                "an opening could not be capped ({})",
                err))
    return caps


def _same_plane(plane, other, loop):
    size = loop.BoundBox.DiagonalLength
    return plane.Axis.cross(other.Axis).Length < _FLAT and abs(
        (plane.Position - other.Position).dot(other.Axis)) < _FLAT * size


def solids_of(shells):
    """A solid for each closed shell, less the shells inside it."""
    solids = [facing_out(Part.makeSolid(shell)) for shell in shells]
    solids.sort(key=lambda s: -s.Volume)
    holders = [[j for j, big in enumerate(solids[:i])
                if big.isInside(s.Vertexes[0].Point, 1e-7, False)]
               for i, s in enumerate(solids)]
    out = []
    for i, solid in enumerate(solids):
        if len(holders[i]) % 2 == 0:
            hollows = [solids[j] for j in range(i + 1, len(solids))
                       if i in holders[j]
                       and len(holders[j]) == len(holders[i]) + 1]
            out += solid.cut(hollows).Solids if hollows else [solid]
    return out


def make_make_solid(doc, name="MakeSolid"):
    return make_feature(doc, MakeSolid, name)


register(MakeSolid, make_make_solid)
