"""Heal — repair and sanitize surfaces.

Pipeline (each step optional where noted):
  1. ShapeFix on every input (invalid geometry, missing/broken pcurves,
     same-parameter repair) with the working precision set from
     MergingDistance;
  2. join borders up to MergingDistance apart into shells;
  3. remove edges smaller than SmallEdgeThreshold (optional);
  4. merge co-surface faces (UnifySameDomain, optional 'Simplify');
  5. encode G1/G2 regularity flags on the result's edges.

Not implemented: closing visible gaps between faces. Use Fill or Blend to
bridge them. (The OCC FaceConnect gap-stitcher is exposed but crashes; not
used.)
"""

import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   WARNING, make_feature, resolve_linksublist)
from .known import once
from .registry import register
from .sewing import sew


class Heal(GSFeature):
    TYPE_ID = "GenSurf::Heal"
    HIDE_INPUTS = ("Elements",)
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Surfaces to heal", ("Face", "Shell"), False, True),
    )
    LABELS = {"MergingDistance": "Close gaps up to",
              "FixSmallEdges": "Take out short edges",
              "SmallEdgeThreshold": "Shorter than",
              "Simplify": "Merge faces that are one"}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Heal",
         "Surfaces to repair", None),
        ("App::PropertyDistance", "MergingDistance", "Heal",
         "Precision of the repairs; borders closer than this become one",
         "0.001 mm"),
        ("App::PropertyBool", "FixSmallEdges", "Heal",
         "Take out edges that are shorter than the length below", False),
        ("App::PropertyDistance", "SmallEdgeThreshold", "Heal",
         "Edges shorter than this are taken out", "0.1 mm"),
        ("App::PropertyBool", "Simplify", "Heal",
         "Take out edges between faces that lie on the same surface", False),
    )

    def unused(self, obj):
        return set() if obj.FixSmallEdges else {"SmallEdgeThreshold"}

    def build(self, obj):
        faces = [face.copy() for face in once(
            f for shape in resolve_linksublist(obj.Elements)
            for f in shape.Faces)]
        if not faces:
            raise GSFeatureError("the selection contains no surface")

        prec = max(obj.MergingDistance.getValueAs("mm").Value, 1e-7)

        # 1. per-face geometry repair
        healed = []
        for f in faces:
            try:
                fx = Part.ShapeFix.Shape(f)
                fx.Precision = prec
                fx.MaxTolerance = max(prec, 1e-4)
                fx.perform()
                out = fx.shape()
                healed.extend(out.Faces if out.Faces else [f])
            except KERNEL_ERRORS:
                healed.append(f)

        # 2. join the borders that are close enough
        result = sew(healed, prec)

        # 3. small-edge removal
        if obj.FixSmallEdges:
            thr = obj.SmallEdgeThreshold.getValueAs("mm").Value
            try:
                cleaned = Part.ShapeFix.removeSmallEdges(result, thr)
                if cleaned is not None and not cleaned.isNull() \
                        and cleaned.Faces:
                    result = cleaned
            except KERNEL_ERRORS:
                self.report(obj, GenSurfError(
                    "small-edges-kept", "the small edges could not be "
                    "removed: they are still there", ("FixSmallEdges",),
                    severity=WARNING))

        # 4. same-surface face merging
        if obj.Simplify:
            try:
                uni = Part.ShapeUpgrade.UnifySameDomain(result)
                uni.build()
                merged = uni.shape()
                if not merged.isNull() and merged.Faces:
                    result = merged
            except KERNEL_ERRORS:
                self.report(obj, GenSurfError(
                    "not-simplified", "the faces could not be merged: they "
                    "are still separate", ("Simplify",), severity=WARNING))

        # 5. continuity flags for downstream tangency-aware tools
        try:
            Part.ShapeFix.encodeRegularity(result)
        except KERNEL_ERRORS:
            pass

        if result.isNull() or not result.Faces:
            raise GSFeatureError("healing produced no surface")
        return result


def make_heal(doc, name="Heal"):
    return make_feature(doc, Heal, name)


register(Heal, make_heal)
