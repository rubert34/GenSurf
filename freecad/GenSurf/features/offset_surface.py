"""Offset Surface — a surface offset along the normals of another.

OCC entry point: BRepOffsetAPI_MakeOffsetShape via
``shape.makeOffsetShape(offset, tolerance)`` on a face or shell. The
result is an open surface offset along the source's normals; Reverse
flips the side. With MakeSolid the space between the source and the
offset is filled instead, which gives a solid; between a closed body and
its offset that is a wall all around a hollow.
"""

import math

from ..words import Words
from .base import (ERROR, GSFeature, GSFeatureError, GenSurfError,
                   KERNEL_ERRORS, WARNING, make_feature, resolve_linksub)
from .registry import register
from .sewing import border, facing_out

_LOOKS = 17     # places across a face, each way
_SHORT = 1e-3   # of the distance: how much too close the offset may be


def _tightest(shape, way):
    """The smallest radius with which a surface bends towards its normals
    (way 1) or away from them (way -1); inf where it does not."""
    bend = 0.0
    for face in shape.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        turned = -1.0 if face.Orientation == "Reversed" else 1.0
        for i in range(_LOOKS):
            for j in range(_LOOKS):
                # not on the border, where a pole may be
                u = u0 + (u1 - u0) * (i + 0.5) / _LOOKS
                v = v0 + (v1 - v0) * (j + 0.5) / _LOOKS
                if not face.isPartOfDomain(u, v):
                    continue
                try:
                    both = face.curvatureAt(u, v)
                except KERNEL_ERRORS:
                    continue
                bend = max(bend, *(way * turned * k for k in both))
    return 1.0 / bend if bend > 1e-9 else math.inf


def _nearest(result, source, reach, count=9):
    """How near an offset comes to its source; reach if nowhere nearer than
    that."""
    import Part
    out, faces = reach, []
    for face in source.Faces:
        box = face.BoundBox
        box.enlarge(reach)
        faces.append((face, box))
    for face in result.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        for i in range(count):
            for j in range(count):
                u = u0 + (u1 - u0) * (i + 0.5) / count
                v = v0 + (v1 - v0) * (j + 0.5) / count
                if not face.isPartOfDomain(u, v):
                    continue
                place = face.valueAt(u, v)
                spot = Part.Vertex(place)
                for other, box in faces:
                    if box.isInside(place):
                        out = min(out, other.distToShape(spot)[0])
    return out


class OffsetSurface(GSFeature):
    TYPE_ID = "GenSurf::OffsetSurface"
    ALGO_VERSION = 2    # 2: an offset that crosses itself is refused
    REQUIRED_LINKS = ("Source",)
    INPUT_SLOTS = (
        ("Source", "Surface to offset", ("Face", "Shell"), False),
    )
    LABELS = {"Offset": "Distance", "Reverse": "Other side"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Source", "Offset",
         "Face or shell to offset", None),
        ("App::PropertyDistance", "Offset", "Offset",
         "Distance from the surface, at a right angle to it everywhere",
         "1 mm"),
        ("App::PropertyBool", "Reverse", "Offset",
         "Offset to the other side", False),
        ("App::PropertyBool", "MakeSolid", "Offset",
         "Fill the space between the surface and its offset: the result "
         "is a solid", False),
    )

    def build(self, obj):
        import Part
        src = picked = resolve_linksub(obj.Source)
        if src.ShapeType not in ("Face", "Shell"):
            faces = src.Faces
            if not faces:
                raise GSFeatureError(
                    Words(
                        "source contains no surface (got {})",
                        src.ShapeType))
            src = faces[0] if len(faces) == 1 else Part.makeShell(faces)

        offset = obj.Offset.getValueAs("mm").Value
        if obj.Reverse:
            offset = -offset
        solid = getattr(obj, "MakeSolid", False)
        if abs(offset) < 1e-9:
            if solid:
                raise GenSurfError(
                    "no-thickness", "a solid needs an offset distance",
                    ("Offset",))
            return src.copy()
        radius = _tightest(src, 1 if offset > 0 else -1)
        if radius < abs(offset) * (1.0 + 1e-6):
            self._too_far(
                obj, Words(
                    "the surface bends with a radius of {:.4g} mm on that "
                    "side, so an offset of {:g} mm would cross itself",
                    radius, abs(offset)))
        try:
            result = src.makeOffsetShape(offset, 1e-6)
        except KERNEL_ERRORS as err:
            self._kinked(obj, picked.Faces, offset)
            if solid:   # the offset alone is not needed
                return self._filled(src, offset)
            raise GSFeatureError(
                Words(
                    "offset failed at {} mm — surface may self-intersect at "
                    "this distance ({})",
                    offset, err))
        if result.isNull() or not result.Faces:
            if solid:
                return self._filled(src, offset)
            raise GSFeatureError("offset produced no surface")
        near = _nearest(result, src, abs(offset))
        if near < abs(offset) * (1.0 - _SHORT) - 1e-4:
            self._too_far(
                obj, Words(
                    "the offset comes as close as {:.4g} mm to the surface "
                    "instead of {:g} mm, because another part of the surface "
                    "is in its way",
                    near, abs(offset)))
        if not solid:
            return result
        if not border(src) and not border(result):
            return self._wall(src, result)
        return self._filled(src, offset)

    @staticmethod
    def _kinked(obj, faces, offset):
        """An error if one of the faces has no offset at any distance: there
        is a kink in it, however small."""
        for number, face in enumerate(faces, 1):
            if getattr(face.Surface, "Continuity", "") != "C0":
                continue
            try:
                face.makeOffsetShape(offset / 100, 1e-6)
            except KERNEL_ERRORS:
                source, subs = obj.Source
                name = f"Face{number}" if not subs or not subs[0] else \
                    subs[0].rsplit(".", 1)[-1]
                raise GenSurfError(
                    "face-kinked", Words(
                        "{} of {} has a kink inside, maybe a very small one, "
                        "and a face with a kink has no offset at any "
                        "distance: make that face again, or leave it out",
                        name,
                        source.Label), ("Source",), ((source.Name, name),))

    def _too_far(self, obj, why):
        """An error; in an old file, where it was shown, a warning."""
        issue = GenSurfError(
            "offset-too-far", why + ": use a smaller distance",
            ("Offset",), severity=ERROR if self.algo_version(obj) >= 2
            else WARNING)
        if issue.severity == ERROR:
            raise issue
        if not any(i.key == issue.key for i in self._issues):
            self.report(obj, issue)

    @classmethod
    def _wall(cls, *skins):
        """The solid between two closed skins, one inside the other."""
        import Part
        try:
            inner, outer = sorted(
                (facing_out(Part.makeSolid(Part.makeShell(skin.Faces)))
                 for skin in skins), key=lambda body: body.Volume)
            wall = Part.makeSolid(Part.makeCompound(
                outer.Shells + [s.reversed() for s in inner.Shells]))
        except KERNEL_ERRORS:
            wall = None
        if wall is None or not wall.isValid() or wall.Volume <= 0:
            raise cls._not_filled()
        return wall

    @classmethod
    def _filled(cls, src, offset):
        """The solid between a surface and its offset."""
        import Part
        # sharp edges between faces: rounded first, then extended
        for join in (0, 2):
            try:
                result = src.makeOffsetShape(
                    offset, 1e-6, False, False, 0, join, True)
            except KERNEL_ERRORS:
                continue
            if result.isNull() or not result.isValid():
                continue
            solids = result.Solids
            if not solids and len(result.Shells) == 1 and not border(result):
                # of a dome or a tube it gives the closed skin alone
                solids = [Part.makeSolid(result.Shells[0])]
            if len(solids) == 1:
                return facing_out(solids[0])
        raise cls._not_filled()

    @staticmethod
    def _not_filled():
        return GenSurfError(
            "offset-not-filled",
            "the space up to the offset cannot be filled: try a smaller "
            "distance or the other side", ("Offset", "MakeSolid"))


def make_offset_surface(doc, name="Offset"):
    return make_feature(doc, OffsetSurface, name)


register(OffsetSurface, make_offset_surface)
