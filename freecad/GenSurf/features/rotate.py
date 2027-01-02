"""Rotate — elements turned about an axis, any number of them, once or
repeated.

* Angle: by an angle;
* Onto: until one element lies on another. A point comes to lie on a plane,
  or behind another point; a line becomes parallel to a line or a plane, a
  plane to a plane. The smaller turn is taken, Opposite takes the other;
* Points: about a centre, from one point to another, in the plane of the
  three.

The geometry itself is not touched: a circle stays a circle.
"""

import math

import FreeCAD as App

from ..words import Words
from .base import GenSurfError, axis_from_link, make_feature
from .moves import (ORIGINAL, SPACINGS, Moved, angle_text, copies_property,
                    count, length_text, point_of, reference, result_property,
                    spacing_property, unit, wrong)
from .registry import register

_ALONG = 1e-6   # sine of an angle that counts as none


class Rotate(Moved):
    TYPE_ID = "GenSurf::Rotate"
    PLACED = True
    INPUT_SLOTS = (
        ("Elements", "Elements to rotate", None, False, True),
        ("AxisRef", "Axis: straight edge or datum axis", ("Edge",), False),
        ("Centre", "Center: a point", ("Vertex",), False),
        ("From", "From: point, line or plane", ("Vertex", "Edge", "Face"),
         False),
        ("Onto", "Onto: point, line or plane", ("Vertex", "Edge", "Face"),
         False),
    )
    ENUMS = {"Mode": ("Angle", "Onto", "Points"),
             "Spacing": SPACINGS, "Result": ("Rotated", ORIGINAL)}
    FIRST = ("Mode",)
    LABELS = {"Mode": "Turn by"}
    SEGMENTED = ("Mode", "Spacing", "Result")
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Rotate",
         "Elements to rotate; they stay as they are. An edge of a surface "
         "or a corner can be clicked by itself; a face stands for the whole "
         "object", None),
        ("App::PropertyEnumeration", "Mode", "Rotate",
         "Angle: by an angle. Onto: until one element lies on another. "
         "Points: about a centre, from one point to another", None),
        ("App::PropertyLinkSub", "AxisRef", "Rotate",
         "Straight edge or datum axis to rotate around", None),
        ("App::PropertyLinkSub", "Centre", "Rotate",
         "The point around which it turns, in the plane of the three points",
         None),
        ("App::PropertyLinkSub", "From", "Rotate",
         "What is turned on to the other", None),
        ("App::PropertyLinkSub", "Onto", "Rotate",
         "Where it comes to lie", None),
        ("App::PropertyAngle", "Angle", "Rotate",
         "Rotation angle; a negative one turns the other way", "45 deg"),
        ("App::PropertyBool", "Opposite", "Rotate",
         "The other of the two positions that fit", False),
        copies_property("Rotate"),
        spacing_property("Rotate", "angle"),
        result_property("Rotate", "rotated"),
    )

    def required(self, obj):
        return {"Angle": ("Elements", "AxisRef"),
                "Onto": ("Elements", "AxisRef", "From", "Onto"),
                "Points": ("Elements", "Centre", "From", "Onto")}[obj.Mode]

    def unused(self, obj):
        names = {"Angle": {"Centre", "From", "Onto", "Opposite"},
                 "Onto": {"Centre", "Angle"},
                 "Points": {"AxisRef", "Angle", "Opposite"}}[obj.Mode]
        return names if obj.Copies > 1 else names | {"Spacing"}

    def _turn(self, obj):
        """(point on the axis, its direction, angle in degrees)"""
        if obj.Mode == "Points":
            centre, start, end = (point_of(obj, name) for name in
                                  ("Centre", "From", "Onto"))
            one, other = start - centre, end - centre
            axis = one.cross(other)
            if axis.Length <= _ALONG * one.Length * other.Length:
                raise GenSurfError(
                    "points-in-line", "the three points are in one line, so "
                    "the plane to turn in is open",
                    ("Centre", "From", "Onto"))
            return centre, unit(axis), math.degrees(one.getAngle(other))
        base, axis = axis_from_link(obj.AxisRef)
        base, axis = App.Vector(base), unit(axis)
        if obj.Mode == "Angle":
            return base, axis, obj.Angle.getValueAs("deg").Value
        return base, axis, math.degrees(_onto(obj, base, axis))

    def steps(self, obj, _shapes):
        base, axis, angle = self._turn(obj)
        if obj.Mode != "Angle":
            self.finding = Words("Angle {}", angle_text(angle))
        copies = count(obj)
        if obj.Spacing == SPACINGS[1]:
            # around the whole circle the last one is next to the original
            around = abs(angle) > 1e-9 and \
                abs(math.remainder(angle, 360.0)) < 1e-9
            angle /= copies + 1 if around and copies > 1 else copies
        return [App.Placement(App.Vector(), App.Rotation(axis, angle * k),
                              base) for k in range(1, copies + 1)]


class _Mark:
    """A picked point, line or plane as the axis sees it."""

    def __init__(self, obj, prop, base, axis):
        self.prop, self.plane = prop, None
        self.arm = self.line = None
        kind, at, way = reference(obj, prop)
        if kind == "Plane":
            self.plane = way, way.dot(at - base)
            self.line = way.cross(axis)   # where the plane cuts across
            if self.line.Length < _ALONG:
                raise wrong(prop, "the plane is square to the axis, so "
                            "turning changes nothing for it")
            return
        if kind == "Line" and way.cross(axis).Length > _ALONG:
            self.line = way
            return
        self.arm = at - base   # a point, or a line beside the axis
        if self.arm.cross(axis).Length < 1e-9 * max(self.arm.Length, 1.0):
            raise wrong(prop, "it lies on the axis, so turning does not "
                        "move it")


def _across(vector, axis):
    return vector - axis * vector.dot(axis)


def _onto(obj, base, axis):
    """The turn, in radians, that puts From on to Onto."""
    start = _Mark(obj, "From", base, axis)
    end = _Mark(obj, "Onto", base, axis)
    if end.plane is not None and start.plane is None:
        # a point has to reach the plane, a line to be parallel to it
        normal, height = end.plane
        vector = start.arm if start.arm is not None else start.line
        angles = _reach(normal, vector, axis,
                        height if start.arm is not None else 0.0)
    else:
        one, other = (_across(mark.line if mark.arm is None else mark.arm,
                              axis) for mark in (start, end))
        angle = math.atan2(axis.dot(one.cross(other)), one.dot(other))
        if start.arm is not None and end.arm is not None:
            turned = angle - math.copysign(math.pi, angle)
            return turned if obj.Opposite else angle
        angles = [math.remainder(angle, math.pi)]
        angles.append(angles[0] - math.copysign(math.pi, angles[0]))
    angles.sort(key=lambda a: (round(abs(a), 9), -a))
    return angles[bool(obj.Opposite)]


def _reach(normal, vector, axis, height):
    """The two turns about the axis after which vector is as high above the
    plane through the axis point as asked."""
    flat = _across(vector, axis)
    a, b = normal.dot(flat), normal.dot(axis.cross(flat))
    c = height - normal.dot(axis) * vector.dot(axis)
    most = math.hypot(a, b)
    if abs(c) > most * (1.0 + 1e-12):
        raise GenSurfError(
            "out-of-reach", Words(
                "it cannot reach the plane by turning about this axis: {} "
                "are missing at best",
                length_text(abs(c) - most)),
            ("From", "Onto"))
    middle = math.atan2(b, a)
    half = math.acos(max(-1.0, min(1.0, c / most)))
    return [math.remainder(middle + s * half, 2 * math.pi) for s in (1, -1)]


def make_rotate(doc, name="Rotate"):
    return make_feature(doc, Rotate, name)


register(Rotate, make_rotate)
