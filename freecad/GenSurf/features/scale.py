"""Scale — elements made larger or smaller, any number of them, once or
repeated.

The reference decides in which directions:

* point — in all of them, away from the point;
* plane — square to the plane, which stays where it is;
* line — away from the line, lengths along it stay.

How much is a ratio (a negative one also mirrors), or follows from a size:
pick an edge or two points and say how long that should be. X Y Z takes a
ratio for each axis of the document, or of a picked coordinate system.

Algorithm versions: 2 keeps circles, planes, cylinders… what they are
wherever all directions get the same ratio; 1 made them free-form.
"""

import FreeCAD as App

from ..words import Words
from .base import GenSurfError, make_feature, resolve_linksub
from .moves import (ORIGINAL, Moved, along, axes_of, copies_property, count,
                    length_text, point_of, reference, result_property,
                    stretch, wrong)
from .picks import datum, place_of
from .registry import register
from .split import one_by_one


class Scale(Moved):
    TYPE_ID = "GenSurf::Scale"
    ALGO_VERSION = 2
    INPUT_SLOTS = (
        ("Elements", "Elements to scale", None, False, True),
        ("Reference", "Away from: point, plane or line",
         ("Vertex", "Face", "Edge"), False),
        ("Measure", "Measured: an edge, or two points",
         ("Edge", "Vertex"), False, True),
        ("Centre", "Center: a point (optional)", ("Vertex",), True),
        ("Axes", "Axes: coordinate system or plane (else X, Y and Z)", None,
         True),
    )
    ENUMS = {"Mode": ("Ratio", "Size", "X Y Z"),
             "Result": ("Scaled", ORIGINAL)}
    FIRST = ("Mode",)
    LABELS = {"Mode": "Scale by"}
    SEGMENTED = ("Mode", "Result")
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Scale",
         "Elements to scale; they stay as they are. An edge of a surface "
         "or a corner can be clicked by itself; a face stands for the whole "
         "object", None),
        ("App::PropertyEnumeration", "Mode", "Scale",
         "Ratio: by a number. Size: so that something picked gets the size "
         "you say. X Y Z: a ratio for each axis", None),
        ("App::PropertyLinkSub", "Reference", "Scale",
         "Point: in all directions; plane: along its normal; line: away "
         "from it", None),
        ("App::PropertyFloat", "Ratio", "Scale",
         "Scaling ratio (a negative one also mirrors)", 2.0),
        ("App::PropertyLinkSubList", "Measure", "Scale",
         "An edge, or two points, whose size is known", None),
        ("App::PropertyLength", "Size", "Scale",
         "The size it should get. With a plane or a line as reference, the "
         "part that is scaled counts", "100 mm"),
        ("App::PropertyLinkSub", "Centre", "Scale",
         "The point that stays; the origin of the axes when none is picked",
         None),
        ("App::PropertyLinkSub", "Axes", "Scale",
         "Coordinate system for X, Y and Z; the document's when none is "
         "picked", None),
        ("App::PropertyFloat", "RatioX", "Scale", "Ratio along X", 1.0),
        ("App::PropertyFloat", "RatioY", "Scale", "Ratio along Y", 1.0),
        ("App::PropertyFloat", "RatioZ", "Scale", "Ratio along Z", 1.0),
        copies_property("Scale"),
        result_property("Scale", "scaled"),
    )

    def required(self, obj):
        return {"Ratio": ("Elements", "Reference"),
                "Size": ("Elements", "Reference", "Measure"),
                "X Y Z": ("Elements",)}[obj.Mode]

    def unused(self, obj):
        own = {"Centre", "Axes", "RatioX", "RatioY", "RatioZ"}
        return {"Ratio": own | {"Measure", "Size"},
                "Size": own | {"Ratio"},
                "X Y Z": {"Reference", "Measure", "Ratio", "Size"}}[obj.Mode]

    def steps(self, obj, _shapes):
        if obj.Mode == "X Y Z":
            frame = axes_of(obj, "Axes")
            if obj.Centre:
                frame = App.Placement(point_of(obj, "Centre"),
                                      frame.Rotation)
            ratios = [_usable(getattr(obj, name), name)
                      for name in ("RatioX", "RatioY", "RatioZ")]
        else:
            kind, origin, way = reference(obj, "Reference")
            if obj.Mode == "Size":
                ratio = self._to_size(obj, kind, way)
            else:
                ratio = _usable(obj.Ratio, "Ratio")
            frame = App.Placement(origin, App.Rotation()) \
                if way is None else along(way, origin)
            ratios = {"Point": (ratio,) * 3, "Plane": (1.0, 1.0, ratio),
                      "Line": (ratio, ratio, 1.0)}[kind]
        return [stretch(frame, [r ** k for r in ratios])
                for k in range(1, count(obj) + 1)]

    def _to_size(self, obj, kind, way):
        now = self._measured(obj, kind, way)
        size = obj.Size.getValueAs("mm").Value
        if now < 1e-6:
            raise wrong("Measure", "what is measured has no size in the "
                        "direction that is scaled")
        if size < 1e-6:
            raise GenSurfError("size-zero", "the size is zero", ("Size",))
        self.finding = (Words(
            "{} becomes {}: ratio {:.6g}",
            length_text(now), length_text(size), size / now))
        return size / now

    @staticmethod
    def _measured(obj, kind, way):
        """How large the picked thing is, in the scaled directions."""
        links = one_by_one(obj.Measure)
        ends = []
        for link in links:
            if datum(link[0]) == "Point":
                ends.append(place_of(link[0]).Base)
                continue
            shape = resolve_linksub(link)
            if len(links) == 1 and len(shape.Edges) == 1:
                if kind == "Point":
                    return shape.Edges[0].Length
                edge = shape.Edges[0]
                ends = [edge.valueAt(p) for p in edge.ParameterRange]
            elif shape.ShapeType == "Vertex" or \
                    not shape.Edges and len(shape.Vertexes) == 1:
                ends.append(App.Vector(shape.Vertexes[0].Point))
        if len(ends) != 2:
            raise wrong("Measure", "pick either one edge or two points")
        span = ends[1] - ends[0]
        if kind == "Point":
            return span.Length
        level = abs(span.dot(way))
        return level if kind == "Plane" else \
            (span - way * span.dot(way)).Length


def _usable(ratio, name):
    if abs(ratio) < 1e-9:
        raise GenSurfError("ratio-zero", "a ratio of zero would leave "
                           "nothing", (name,))
    return float(ratio)


def make_scale(doc, name="Scale"):
    return make_feature(doc, Scale, name)


register(Scale, make_scale)
