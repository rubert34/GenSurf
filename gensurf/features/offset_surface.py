"""Offset Surface — a surface offset along the normals of another.

OCC entry point: BRepOffsetAPI_MakeOffsetShape via
``shape.makeOffsetShape(offset, tolerance)`` on a face or shell. The
result is an open surface offset along the source's normals; Reverse
flips the side. With MakeSolid the space between the source and the
offset is filled instead, which gives a solid.
"""

from .base import (GSFeature, GSFeatureError, GenSurfError,
                   resolve_linksub, make_feature, KERNEL_ERRORS)
from .registry import register


class OffsetSurface(GSFeature):
    TYPE_ID = "GenSurf::OffsetSurface"
    REQUIRED_LINKS = ("Source",)
    INPUT_SLOTS = (
        ("Source", "Surface to offset", ("Face", "Shell"), False),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Source", "Offset",
         "Face or shell to offset", None),
        ("App::PropertyDistance", "Offset", "Offset",
         "Offset distance along the surface normal", "1 mm"),
        ("App::PropertyBool", "Reverse", "Offset",
         "Offset to the other side", False),
        ("App::PropertyBool", "MakeSolid", "Offset",
         "Fill the space between the surface and its offset: the result "
         "is a solid", False),
    )

    def build(self, obj):
        import Part
        src = resolve_linksub(obj.Source)
        if src.ShapeType not in ("Face", "Shell"):
            faces = src.Faces
            if not faces:
                raise GSFeatureError(
                    f"source contains no surface (got {src.ShapeType})")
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
        if solid:
            return self._filled(src, offset)

        try:
            result = src.makeOffsetShape(offset, 1e-6)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(
                f"offset failed at {offset} mm — surface may self-intersect "
                f"at this distance ({err})")
        if result.isNull() or not result.Faces:
            raise GSFeatureError("offset produced no surface")
        return result

    @staticmethod
    def _filled(src, offset):
        """The solid between a surface and its offset."""
        import Part
        # sharp edges between faces: rounded first, then extended
        for join in (0, 2):
            try:
                result = src.makeOffsetShape(
                    offset, 1e-6, False, False, 0, join, True)
            except KERNEL_ERRORS:
                continue
            if result.isNull() or len(result.Solids) != 1 \
                    or not result.isValid():
                continue
            solid = result.Solids[0]
            if solid.Volume < 0:   # inside out: turn its skin over
                solid = Part.Solid(solid.Shells[0].reversed())
            return solid
        raise GenSurfError(
            "offset-not-filled",
            f"the space up to the offset at {offset:g} mm cannot be "
            "filled: try a smaller distance or the other side",
            ("Offset", "MakeSolid"))


def make_offset_surface(doc, name="Offset"):
    return make_feature(doc, OffsetSurface, name)


register(OffsetSurface, make_offset_surface)
