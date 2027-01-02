"""Translate — elements moved along, any number of them, once or repeated.

* Direction: along a straight edge, an axis, the normal of a flat face, or
  a typed vector, by a distance;
* Points: as far as from one point to another;
* X Y Z: by a distance along each axis of the document, or of a picked
  coordinate system.

The geometry itself is not touched: a circle stays a circle.
"""

import FreeCAD as App

from ..words import Words
from .base import direction_from_link, make_feature
from .moves import (ORIGINAL, SPACINGS, Moved, axes_of, copies_property,
                    count, length_text, point_of, result_property,
                    spacing_property, unit)
from .registry import register


class Translate(Moved):
    TYPE_ID = "GenSurf::Translate"
    PLACED = True
    INPUT_SLOTS = (
        ("Elements", "Elements to translate", None, False, True),
        ("DirectionRef",
         "Direction: straight edge, axis or flat face (optional)",
         ("Edge", "Face"), True),
        ("From", "From: a point", ("Vertex",), False),
        ("Onto", "To: a point", ("Vertex",), False),
        ("Axes", "Axes: coordinate system or plane (else X, Y and Z)", None,
         True),
    )
    ENUMS = {"Mode": ("Direction", "Points", "X Y Z"),
             "Spacing": SPACINGS, "Result": ("Moved", ORIGINAL)}
    FIRST = ("Mode",)
    LABELS = {"Mode": "Move by"}
    SEGMENTED = ("Mode", "Spacing", "Result")
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Translate",
         "Elements to translate; they stay as they are. An edge of a surface "
         "or a corner can be clicked by itself; a face stands for the whole "
         "object", None),
        ("App::PropertyEnumeration", "Mode", "Translate",
         "Direction: by a distance along a direction. Points: as far as "
         "from one point to another. X Y Z: along three axes", None),
        ("App::PropertyLinkSub", "DirectionRef", "Translate",
         "Straight edge, axis, flat face or plane that gives the direction",
         None),
        ("App::PropertyVector", "Direction", "Translate",
         "Direction, when none is picked", App.Vector(0, 0, 1)),
        ("App::PropertyDistance", "Distance", "Translate",
         "How far; a negative distance goes the other way", "10 mm"),
        ("App::PropertyLinkSub", "From", "Translate",
         "The point that is moved", None),
        ("App::PropertyLinkSub", "Onto", "Translate",
         "The point where it goes", None),
        ("App::PropertyLinkSub", "Axes", "Translate",
         "Coordinate system whose axes X, Y and Z follow; the document's "
         "when none is picked", None),
        ("App::PropertyDistance", "X", "Translate", "Along X", "0 mm"),
        ("App::PropertyDistance", "Y", "Translate", "Along Y", "0 mm"),
        ("App::PropertyDistance", "Z", "Translate", "Along Z", "0 mm"),
        copies_property("Translate"),
        spacing_property("Translate", "distance"),
        result_property("Translate", "moved"),
    )

    def required(self, obj):
        return ("Elements", "From", "Onto") if obj.Mode == "Points" \
            else ("Elements",)

    def unused(self, obj):
        by_mode = {
            "Direction": {"DirectionRef", "Direction", "Distance"},
            "Points": {"From", "Onto"}, "X Y Z": {"Axes", "X", "Y", "Z"}}
        names = set().union(*(by_mode[m] for m in by_mode if m != obj.Mode))
        if obj.DirectionRef:
            names.add("Direction")
        if obj.Copies < 2:
            names.add("Spacing")
        return names

    def _way(self, obj):
        if obj.Mode == "Points":
            way = point_of(obj, "Onto") - point_of(obj, "From")
            self.finding = Words("Distance {}", length_text(way.Length))
            return way
        if obj.Mode == "X Y Z":
            return axes_of(obj, "Axes").Rotation.multVec(App.Vector(
                *(getattr(obj, axis).getValueAs("mm").Value
                  for axis in "XYZ")))
        direction = direction_from_link(obj.DirectionRef) \
            if obj.DirectionRef else obj.Direction
        return unit(direction) * obj.Distance.getValueAs("mm").Value

    def steps(self, obj, _shapes):
        way, copies = self._way(obj), count(obj)
        if obj.Spacing == SPACINGS[1]:
            way = way * (1.0 / copies)
        return [App.Placement(way * k, App.Rotation())
                for k in range(1, copies + 1)]


def make_translate(doc, name="Translate"):
    return make_feature(doc, Translate, name)


register(Translate, make_translate)
