"""Extremum — where an element is highest, farthest or turned the most.

What is measured:
* Height: along X, Y, Z or a picked direction;
* Distance: from a point, an axis or a plane;
* Angle: around an axis, from a start direction, -180 to 180 degrees.

The result is a point, or a whole edge or face where that is level. Where
several places tie, all are kept, or two more directions in turn choose
among them.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import (WARNING, GenSurfError, GSFeature, axis_from_link,
                   direction_from_link, make_feature, resolve_linksub)
from .moves import angle_text, length_text, point_of, reference, unit, wrong
from .peaks import Along, Around, Away, highest
from .picks import datum, whole_of
from .registry import register
from .skin import array

HEIGHT, DISTANCE, ANGLE = MEASURES = ("Height", "Distance", "Angle")
LARGEST, SMALLEST = "Largest", "Smallest"
PICKED = "Picked"
_WAYS = {"X": App.Vector(1, 0, 0), "Y": App.Vector(0, 1, 0),
         "Z": App.Vector(0, 0, 1)}
ALL = "Keep all"
TIES = (ALL, "+X", "-X", "+Y", "-Y", "+Z", "-Z", "+Picked", "-Picked")


class Extremum(GSFeature):
    TYPE_ID = "GenSurf::Extremum"
    REQUIRED_LINKS = ("Element",)
    INPUT_SLOTS = (
        ("Element", "Curve, surface or solid", ("Edge", "Wire", "Face",
                                                "Shell", "Solid"), False),
        ("DirectionRef", "Direction: straight edge, axis, flat face",
         ("Edge", "Face"), True),
        ("From", "From: point, straight edge, axis, plane",
         ("Vertex", "Edge", "Face"), True),
        ("Axis", "Axis: straight edge or datum axis", ("Edge",), True),
        ("Start", "Start of the angle: point or direction",
         ("Vertex", "Edge", "Face"), True),
        ("Direction2", "Second direction", ("Edge", "Face"), True),
        ("Direction3", "Third direction", ("Edge", "Face"), True),
    )
    ENUMS = {"Measure": MEASURES, "Keep": (LARGEST, SMALLEST),
             "Along": ("X", "Y", "Z", PICKED), "Tie1": TIES, "Tie2": TIES}
    SEGMENTED = ("Measure", "Keep", "Along")
    FIRST = ("Measure", "Keep", "Along")
    LABELS = {"Whole": "Whole element", "Tie1": "Where level",
              "Tie2": "Still level"}
    RESULTS = ("Value",)
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element", "Extremum",
         "Curve, surface or solid to look at", None),
        ("App::PropertyBool", "Whole", "Extremum",
         "Look at the whole element, not only at the face or edge picked",
         False),
        ("App::PropertyEnumeration", "Measure", "Extremum",
         "Height along a direction, distance from something, or angle "
         "around an axis", None),
        ("App::PropertyEnumeration", "Keep", "Extremum",
         "Where it is largest, or smallest", None),
        ("App::PropertyEnumeration", "Along", "Extremum",
         "The direction in which the height is measured", None),
        ("App::PropertyLinkSub", "DirectionRef", "Extremum",
         "Straight edge, axis, flat face or plane that gives the direction",
         None),
        ("App::PropertyLinkSub", "From", "Extremum",
         "What the distance is measured from; a line or plane counts as "
         "endless", None),
        ("App::PropertyLinkSub", "Axis", "Extremum",
         "The axis the angle turns around", None),
        ("App::PropertyLinkSub", "Start", "Extremum",
         "Where the angle is 0: a point, a straight edge or a flat face",
         None),
        ("App::PropertyEnumeration", "Tie1", "Extremum",
         "Where several places are level: keep all, or go on to the one "
         "farthest in this direction", None),
        ("App::PropertyLinkSub", "Direction2", "Extremum",
         "Gives the second direction", None),
        ("App::PropertyEnumeration", "Tie2", "Extremum",
         "The same once more, for what is still level", None),
        ("App::PropertyLinkSub", "Direction3", "Extremum",
         "Gives the third direction", None),
        ("App::PropertyFloat", "Value", "Extremum",
         "The largest or smallest value: millimetres, or degrees", 0.0),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        names = ["Element"]
        if obj.Measure == HEIGHT and obj.Along == PICKED:
            names.append("DirectionRef")
        elif obj.Measure == DISTANCE:
            names.append("From")
        elif obj.Measure == ANGLE:
            names.append("Axis")
        if "Picked" in obj.Tie1:
            names.append("Direction2")
        if obj.Tie1 != ALL and "Picked" in obj.Tie2:
            names.append("Direction3")
        return tuple(names)

    def unused(self, obj):
        names = {"DirectionRef", "From", "Axis", "Direction2",
                 "Direction3"} - set(self.required(obj))
        if obj.Measure != HEIGHT:
            names.add("Along")
        if obj.Measure != ANGLE:
            names.add("Start")
        if obj.Tie1 == ALL:
            names.add("Tie2")
        link = obj.Element
        if link and (not link[1] or not link[1][0]
                     or link[1][0].endswith(".")):
            names.add("Whole")
        return names

    def _measure(self, obj, shape):
        sign = 1 if obj.Keep == LARGEST else -1
        if obj.Measure == HEIGHT:
            way = direction_from_link(obj.DirectionRef) \
                if obj.Along == PICKED else _WAYS[obj.Along]
            return Along(array(unit(way)), sign)
        if obj.Measure == DISTANCE:
            kind, point, way = reference(obj, "From")
            square = np.eye(3)
            if kind != "Point":
                along = np.outer(array(way), array(way))
                square = along if kind == "Plane" else square - along
            return Away(array(point), square, sign)
        base, way = axis_from_link(obj.Axis)
        base, way = array(base), array(unit(way))
        if obj.Start:
            linked = obj.Start[0]
            if datum(linked) == "Point" or not datum(linked) and \
                    not resolve_linksub(obj.Start).Edges:
                start = array(point_of(obj, "Start")) - base
            else:
                start = array(direction_from_link(obj.Start))
        else:   # from X, or from Y around an axis along X
            start = np.array((1.0, 0, 0) if abs(way[0]) < 0.9
                             else (0, 1.0, 0))
        start = start - way * (start @ way)
        size = np.linalg.norm(start)
        if size < 1e-9:
            raise wrong("Start", "the start of the angle is on the axis, or "
                        "along it")
        return Around(base, way, start / size,
                      max(shape.BoundBox.DiagonalLength, 1e-3), sign)

    def build(self, obj):
        self.finding = ""
        linked, subs = obj.Element
        shape = whole_of(linked, subs[0]) if obj.Whole and subs else \
            resolve_linksub(obj.Element)
        measure = self._measure(obj, shape)
        best, found = highest(shape, measure)
        value = best if obj.Keep == LARGEST else -best
        if obj.Measure == ANGLE:
            value = math.degrees(value / measure.size)
            if abs(value) > 180 - 1e-6:
                self.report(obj, GenSurfError(
                    "extremum-behind", "the element crosses the side "
                    "opposite the start, where the angle jumps from 180° to "
                    "-180°; pick another start", ("Start",),
                    severity=WARNING))
        for tie, prop in ((obj.Tie1, "Direction2"), (obj.Tie2, "Direction3")):
            if tie == ALL:
                break
            way = direction_from_link(getattr(obj, prop)) \
                if "Picked" in tie else _WAYS[tie[1]]
            _best, found = highest(
                Part.makeCompound(found),
                Along(array(unit(way)), 1 if tie[0] == "+" else -1))
        obj.Value = value
        text = angle_text(value) if obj.Measure == ANGLE else \
            length_text(value)
        self.finding = f"{obj.Measure}: {text}"
        kinds = [s.ShapeType for s in found]
        if len(found) > 1:
            self.report(obj, GenSurfError(
                "extremum-tie", Words(
                    "{} places tie; set 'Where level' to choose one",
                    len(found)), ("Tie1",), severity=WARNING))
        elif kinds != ["Vertex"]:
            self.finding += Words(" along a whole {}", kinds[0].lower())
        return found[0].copy() if len(found) == 1 else \
            Part.makeCompound([s.copy() for s in found])


def make_extremum(doc, name="Extremum"):
    obj = make_feature(doc, Extremum, name)
    obj.Along = "Z"
    return obj


register(Extremum, make_extremum)
