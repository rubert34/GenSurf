"""Helix — a helical curve about an axis.

Axis + starting point define the cylinder: the radius is the point's
distance to the axis and the helix starts exactly at the point (plus
StartingAngle). HelixType picks two of pitch / revolutions / height;
Orientation sets the winding sense, TaperAngle with Way Inward/Outward
makes it conical. ReverseDirection winds down the axis instead of up.

Not implemented: a pitch law and a radius profile law.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GSFeature, GSFeatureError, axis_from_link, make_feature
from .registry import register
from .point import _vertex_point
from .skin import array

_EACH_TURN = 24

_TYPES = ("Pitch and Revolution", "Height and Pitch",
          "Height and Revolution")


class Helix(GSFeature):
    TYPE_ID = "GenSurf::Helix"
    REQUIRED_LINKS = ("StartPoint", "Axis")
    INPUT_SLOTS = (
        ("StartPoint", "Starting point", ("Vertex",), False),
        ("Axis", "Axis: straight edge or datum axis", ("Edge",), False),
    )
    ENUMS = {
        "HelixType": _TYPES,
        "Orientation": ("Counterclockwise", "Clockwise"),
        "Way": ("Inward", "Outward"),
    }
    LABELS = {"HelixType": "Given", "Revolutions": "Turns",
              "StartingAngle": "Start angle", "Way": "Taper goes",
              "ReverseDirection": "Down the axis"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "HelixType", "Helix",
         "Which two of pitch, turns and height are given; the third follows",
         None),
        ("App::PropertyLinkSub", "StartPoint", "Helix",
         "Where the helix starts; its distance to the axis is the radius",
         None),
        ("App::PropertyLinkSub", "Axis", "Helix",
         "The line that the helix winds around", None),
        ("App::PropertyDistance", "Pitch", "Helix",
         "Distance from one turn to the next, along the axis", "5 mm"),
        ("App::PropertyFloat", "Revolutions", "Helix",
         "How many times it goes around", 5.0),
        ("App::PropertyDistance", "Height", "Helix",
         "How long it is along the axis", "25 mm"),
        ("App::PropertyEnumeration", "Orientation", "Helix",
         "Which way round, seen from the end it climbs to", None),
        ("App::PropertyAngle", "StartingAngle", "Helix",
         "Starts this far around the axis from the starting point", "0 deg"),
        ("App::PropertyAngle", "TaperAngle", "Helix",
         "Angle between the side of the cone that it lies on and the axis; "
         "0: a cylinder", "0 deg"),
        ("App::PropertyEnumeration", "Way", "Helix",
         "Inward: narrower along the axis. Outward: wider", None),
        ("App::PropertyBool", "ReverseDirection", "Helix",
         "Go the other way along the axis", False),
    )

    def unused(self, obj):
        idle = {"Pitch and Revolution": "Height", "Height and Pitch":
                "Revolutions"}.get(obj.HelixType, "Pitch")
        return {idle} if obj.TaperAngle.Value else {idle, "Way"}

    def build(self, obj):
        base, d = axis_from_link(obj.Axis)
        p = _vertex_point(obj.StartPoint, "Starting point")
        w = p - base
        foot = base + d * w.dot(d)
        radial = p - foot
        radius = radial.Length
        if radius < 1e-9:
            raise GSFeatureError("the starting point lies on the axis")

        kind = obj.HelixType
        pitch = obj.Pitch.getValueAs("mm").Value
        height = obj.Height.getValueAs("mm").Value
        revs = obj.Revolutions
        if kind == "Pitch and Revolution":
            if pitch < 1e-9 or revs < 1e-9:
                raise GSFeatureError(
                    "pitch and turns have to be larger than 0")
            height = pitch * revs
        elif kind == "Height and Pitch":
            if pitch < 1e-9 or height < 1e-9:
                raise GSFeatureError(
                    "height and pitch have to be larger than 0")
        else:  # Height and Revolution
            if height < 1e-9 or revs < 1e-9:
                raise GSFeatureError(
                    "height and turns have to be larger than 0")
            pitch = height / revs

        taper = obj.TaperAngle.getValueAs("deg").Value
        if obj.Way == "Inward":
            taper = -taper
        if taper <= -90 + 1e-9 or taper >= 90 - 1e-9:
            raise GSFeatureError("the taper angle has to be less than 90°")
        # an inward taper must not shrink the radius through zero
        end_radius = radius + height * math.tan(math.radians(taper))
        if end_radius < 1e-6:
            raise GSFeatureError(
                Words(
                    "taper angle {}° shrinks the radius to zero before the "
                    "helix ends (height {} mm)",
                    abs(taper), height))

        # the frame: from the axis to the starting point, and on around it
        axis = App.Vector(d)
        if obj.ReverseDirection:
            axis = axis.negative()
        u = radial - axis * radial.dot(axis)
        u.normalize()
        v = axis.cross(u)
        if obj.Orientation == "Clockwise":
            v = v.negative()
        start = math.radians(obj.StartingAngle.getValueAs("deg").Value)
        if obj.Orientation == "Clockwise":
            start = -start
        return Part.Wire(_coil(
            array(foot), [array(w) for w in (u, v, axis)], radius, end_radius,
            height, height / pitch, start).toShape())


def _coil(foot, frame, radius, end_radius, height, turns, start):
    """The helix as one smooth curve, within a hundred millionth of its
    radius. (The kernel's own goes wrong beyond about 40 turns.)

    With even knots, a spline whose poles lie on a helix takes each knot to
    a helix too, only a little smaller. So the poles are known at once: on
    one that is larger by as much."""
    count = max(4, math.ceil(_EACH_TURN * turns))
    step = 2.0 * math.pi * turns / count
    near = np.arange(-2, 3)
    share = np.array((1.0, 26.0, 66.0, 26.0, 1.0)) / 120.0
    turn = np.exp(1j * step * near)
    shrinks = (share @ turn).real
    grows = (end_radius - radius) / count
    k = np.arange(-2, count + 3)
    flat = (radius + grows * k - grows * (share @ (near * turn)) / shrinks) \
        / shrinks * np.exp(1j * (start + step * k))
    u, v, axis = frame
    poles = foot + np.outer(flat.real, u) + np.outer(flat.imag, v) \
        + np.outer(height * k / count, axis)
    knots = np.arange(-5, count + 6)
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        [App.Vector(*pole) for pole in poles], [1] * len(knots),
        [float(k) for k in knots], False, 5)
    curve.segment(0.0, float(count))
    return curve


def make_helix(doc, name="Helix"):
    return make_feature(doc, Helix, name)


register(Helix, make_helix)
