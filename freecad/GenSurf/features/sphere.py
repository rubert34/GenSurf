"""Sphere — a spherical surface.

Center point + optional axis (straight edge; planar face normal also
accepted) + radius. Limitation: either the whole sphere, or a patch
bounded by parallel start/end angles (latitude, -90..90 measured from
the equator) and meridian start/end angles (longitude around the axis).
"""

import math

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError,
                   axis_from_link, direction_from_link, make_feature)
from .registry import register
from .point import _vertex_point


class Sphere(GSFeature):
    TYPE_ID = "GenSurf::Sphere"
    REQUIRED_LINKS = ("Center",)
    INPUT_SLOTS = (
        ("Center", "Center point", ("Vertex",), False),
        ("Axis", "Axis: straight edge or flat face (else Z)", ("Edge", "Face"),
         True),
    )
    ENUMS = {
        "Limitation": ("Angles", "Whole sphere"),
    }
    LABELS = {"Limitation": "Keep",
              "ParallelStart": "From latitude", "ParallelEnd": "To latitude",
              "MeridianStart": "From longitude",
              "MeridianEnd": "To longitude"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Center", "Sphere",
         "Center point", None),
        ("App::PropertyLinkSub", "Axis", "Sphere",
         "Axis: straight edge, or planar face normal", None),
        ("App::PropertyDistance", "Radius", "Sphere",
         "Radius of the sphere", "20 mm"),
        ("App::PropertyEnumeration", "Limitation", "Sphere",
         "A part between angles, or the whole sphere", None),
        ("App::PropertyAngle", "ParallelStart", "Sphere",
         "Lowest latitude: 0° is the equator, -90° the bottom", "-45 deg"),
        ("App::PropertyAngle", "ParallelEnd", "Sphere",
         "Highest latitude: 90° is the top", "45 deg"),
        ("App::PropertyAngle", "MeridianStart", "Sphere",
         "Where it starts around the axis", "0 deg"),
        ("App::PropertyAngle", "MeridianEnd", "Sphere",
         "Where it ends around the axis", "180 deg"),
    )

    def unused(self, obj):
        return {"ParallelStart", "ParallelEnd", "MeridianStart",
                "MeridianEnd"} if obj.Limitation == "Whole sphere" else set()

    def build(self, obj):
        center = _vertex_point(obj.Center, "Center")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")

        d = App.Vector(0, 0, 1)
        if obj.Axis:
            try:
                _base, d = axis_from_link(obj.Axis)
                d = App.Vector(d)
            except GSFeatureError:
                d = App.Vector(direction_from_link(obj.Axis))
        if d.Length < 1e-12:
            raise GSFeatureError("the axis has no length")
        d.normalize()

        # exact analytic sphere in place — no transform, no approximation
        surf = Part.Sphere()
        surf.Radius = radius
        surf.Center = center
        surf.Axis = d

        if obj.Limitation == "Whole sphere":
            return surf.toShape()

        p0 = obj.ParallelStart.getValueAs("deg").Value
        p1 = obj.ParallelEnd.getValueAs("deg").Value
        if not -90 - 1e-9 <= p0 < p1 <= 90 + 1e-9:
            raise GSFeatureError(
                "the latitudes have to go up, from -90° at the lowest to 90° "
                "at the highest")
        m0 = obj.MeridianStart.getValueAs("deg").Value
        m1 = obj.MeridianEnd.getValueAs("deg").Value
        span = (m1 - m0) % 360.0
        if span < 1e-9:
            span = 360.0

        patch = surf.toShape(
            math.radians(m0), math.radians(m0 + span),
            math.radians(p0), math.radians(p1))
        if patch.isNull() or not patch.Faces:
            raise GSFeatureError("sphere limitation produced no patch")
        return patch


def make_sphere(doc, name="Sphere"):
    return make_feature(doc, Sphere, name)


register(Sphere, make_sphere)
