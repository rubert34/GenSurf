"""Line — a straight line, found in one of five ways (LineType):

  * To a point or curve — from one pick to another. Each is a point that the
    line goes through, or a curve that it touches;
  * Along a direction — from a point, or touching a curve. The direction is
    that of a line or of a curve at the point, or square to a plane or a
    surface there, or given by its X, Y and Z. It can be laid into a plane
    or onto a surface, and turned by an angle in there;
  * Axis — of a round face or edge;
  * Where planes meet;
  * Midway — between two lines: halves their angle, or the space between.

Each end has a rule of its own: a distance, up to an element, or endless.

Not implemented: lines that follow a curved surface. Those are curves, and a
matter for a tool of their own.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from . import line_before
from .base import (GSFeature, GenSurfError, WARNING, axis_from_link,
                   direction_from_link, make_feature, plane_from_link,
                   resolve_linksub)
from .choosing import Choosing, choice_properties
from .in_plane import (ON, Pick, foot_on, is_point, is_straight, kind_of,
                       nearest_on, picked_plane, plane_of, upwards)
from .line_axes import Pair, axis_of, has_long_axis, where_planes_meet
from .line_ends import ENDLESS, end_at, reached
from .meeting import Along, left, lines
from .moves import angle_text, length_text, point_of, unit, wrong
from .picks import datum
from .registry import register

TO, ALONG, AXIS, PLANES, MIDWAY = _TYPES = (
    "To a point or curve", "Along a direction", "Axis", "Where planes meet",
    "Midway")
DISTANCE, UP_TO, NO_END = _ENDS = ("Distance", "Up to", "Endless")
_NEEDS = {   # definition: (what it needs, what it can use)
    TO: (("From", "To"), ("Support", "Length")),
    ALONG: (("From",), ("DirectionRef", "Direction", "Angle", "Support",
                        "Length", "Reverse")),
    AXIS: (("Element",), ("Which", "Length", "Reverse")),
    PLANES: (("Plane1", "Plane2"), ("Length", "Reverse")),
    MIDWAY: (("Line1", "Line2"), ("From", "Length", "Reverse")),
}
_ENDING = {"StartAt", "Start", "StartUpTo", "EndAt", "End", "EndUpTo",
           "BothSides"}
_NO_LENGTH = 1e-7   # mm


class Line(Choosing, GSFeature):
    TYPE_ID = "GenSurf::Line"
    # 2: tangent to the edge the point lies on
    # 3: square to a surface from the point itself, also where that is off
    #    the surface; outwards from a flat face
    ALGO_VERSION = 3
    FIRST = ("LineType",)
    CLICKED = ("From", "To", "Line1", "Line2")
    INPUT_SLOTS = (
        ("From", "From: a point, or a curve to touch",
         ("Vertex", "Edge", "Wire"), True),
        ("To", "To: a point, or a curve to touch",
         ("Vertex", "Edge", "Wire"), True),
        ("DirectionRef", "Direction: along a line or curve, square to a face",
         ("Edge", "Wire", "Face"), True),
        ("Element", "Round face or edge", ("Edge", "Wire", "Face"), True),
        ("Plane1", "First plane", ("Face",), True),
        ("Plane2", "Second plane", ("Face",), True),
        ("Line1", "First line", ("Edge",), True),
        ("Line2", "Second line", ("Edge",), True),
        ("Support", "Plane or surface to lie in", ("Face",), True),
        ("StartUpTo", "Start: up to", ("Vertex", "Edge", "Wire", "Face"),
         True),
        ("EndUpTo", "End: up to", ("Vertex", "Edge", "Wire", "Face"), True),
    )
    ENUMS = {"LineType": _TYPES, "StartAt": _ENDS, "EndAt": _ENDS,
             "Which": ("Square to it", "Long", "Short")}
    SEGMENTED = ("StartAt", "EndAt", "Which")
    LABELS = {"LineType": "Type", "StartAt": "Start", "EndAt": "End",
              "Start": "Before the start", "End": "Past the end",
              "BothSides": "Same on both sides", "Which": "Axis"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "LineType", "Line",
         "How the line is found", None),
        ("App::PropertyLinkSub", "From", "Line",
         "Where it starts: a point that it goes through, or a curve that it "
         "touches. Midway: the point beside which it starts", None),
        ("App::PropertyLinkSub", "To", "Line",
         "Where it ends: a point that it goes through, or a curve that it "
         "touches", None),
        ("App::PropertyLinkSub", "DirectionRef", "Line",
         "A straight line or an axis for its direction, a curve for its "
         "direction at the point, or a plane or a surface to be square to "
         "it. Nothing: X, Y and Z below", None),
        ("App::PropertyVector", "Direction", "Line",
         "Direction, where none is picked", App.Vector(0, 0, 1)),
        ("App::PropertyLinkSub", "Support", "Line",
         "Plane that the line is laid into, or surface whose touching plane "
         "at the point it is laid into", None),
        ("App::PropertyAngle", "Angle", "Line",
         "Turned away from the direction by this much, in the plane or on "
         "the surface that it lies in, else in the plane of the curve. 90 is "
         "square to it", "0 deg"),
        ("App::PropertyLinkSub", "Element", "Line",
         "Cylinder, cone, ring or other turned face, circle, ellipse or arc",
         None),
        ("App::PropertyEnumeration", "Which", "Line",
         "Of an ellipse: the axis square to it, or one of the two in its "
         "plane", None),
        ("App::PropertyLinkSub", "Plane1", "Line",
         "Flat face or plane", None),
        ("App::PropertyLinkSub", "Plane2", "Line",
         "The other flat face or plane", None),
        ("App::PropertyLinkSub", "Line1", "Line",
         "Straight edge or axis", None),
        ("App::PropertyLinkSub", "Line2", "Line",
         "The other straight edge or axis", None),
        ("App::PropertyDistance", "Length", "Line",
         "How long it is", "20 mm"),
        ("App::PropertyEnumeration", "StartAt", "Ends",
         "Where it starts: at a distance before its first point, at another "
         "element, or nowhere", None),
        ("App::PropertyDistance", "Start", "Ends",
         "So far before its first point", "0 mm"),
        ("App::PropertyLinkSub", "StartUpTo", "Ends",
         "Point, curve, plane or surface where it starts", None),
        ("App::PropertyEnumeration", "EndAt", "Ends",
         "Where it ends: after a distance, at another element, or nowhere",
         None),
        ("App::PropertyDistance", "End", "Ends",
         "So far past its last point", "0 mm"),
        ("App::PropertyLinkSub", "EndUpTo", "Ends",
         "Point, curve, plane or surface where it ends", None),
        ("App::PropertyBool", "BothSides", "Ends",
         "It goes as far back from its first point as it goes forward",
         False),
        ("App::PropertyBool", "Reverse", "Line",
         "The other way", False),
        *choice_properties("Line"),
    )

    #: what the last build found out, for the panel
    finding = ""
    #: nothing that is picked says how long it is
    _open = True

    # -- panel -------------------------------------------------------------

    def required(self, obj):
        hidden = self.unused(obj)
        return _NEEDS[obj.LineType][0] + tuple(
            prop for rule, prop in (("StartAt", "StartUpTo"),
                                    ("EndAt", "EndUpTo"))
            if getattr(obj, rule) == UP_TO and prop not in hidden)

    def unused(self, obj):
        needs, may = _NEEDS[obj.LineType]
        names = {spec[1] for spec in self.PROPERTIES} - {"LineType"} \
            - _ENDING - set(needs) - set(may)
        if obj.BothSides:
            names |= {"StartAt", "Start", "StartUpTo"}
        for rule, distance, prop in (("StartAt", "Start", "StartUpTo"),
                                     ("EndAt", "End", "EndUpTo")):
            if getattr(obj, rule) != UP_TO:
                names.add(prop)
            if getattr(obj, rule) != DISTANCE:
                names.add(distance)
        names |= self._said_twice(obj)
        if obj.DirectionRef:
            names.add("Direction")
        if obj.LineType == TO and all(
                link and is_point(link) for link in (obj.From, obj.To)):
            names.add("Support")
        if not (obj.LineType == AXIS and has_long_axis(obj.Element)):
            names.add("Which")
        return names

    def _said_twice(self, obj):
        """Length and End say the same where nothing that is picked has a
        length."""
        if obj.EndAt != DISTANCE:
            return {"Length"}
        if obj.LineType in (TO, AXIS):
            if not self._open:
                return {"Length"}
            return {"End"} if not obj.End.Value else set()
        return set() if obj.End.Value else {"End"}

    def adopt(self, obj, picks):
        """Choose the definition that fits [(object, sub-element)]."""
        kinds = {}
        for source, sub in picks:
            kinds.setdefault(kind_of(source, sub), []).append(
                (source, [sub] if sub else []))
        for known, name, slots in _GUESSES:
            if {kind: len(links) for kind, links in kinds.items()} != known:
                continue
            obj.LineType = name
            for kind, props in slots.items():
                for prop, link in zip(props, kinds[kind]):
                    setattr(obj, prop, link)
            return

    # -- geometry ----------------------------------------------------------

    def build(self, obj):
        self._told, self.fitting = [], 0
        find = {TO: self._to, ALONG: self._along, AXIS: self._axis,
                PLANES: self._planes, MIDWAY: self._midway}[obj.LineType]
        start, way, length = line_before.span(self, obj) \
            if line_before.applies(self, obj) else find(obj)
        self._open = length is None
        if obj.Reverse and obj.LineType != TO:
            start, way = start + way * (length or 0.0), way.negative()
        a, b = self._ends(obj, start, way, length)
        self.finding = joined("\n", self._told)
        if abs(b - a) < _NO_LENGTH:
            raise GenSurfError("length-zero", "both ends are at the same "
                               "place", ("Length", "Start", "End"))
        return Part.makeLine(start + way * a, start + way * b)

    def _ends(self, obj, start, way, length):
        """Where it begins and ends, as lengths from the first point."""
        if obj.EndAt == NO_END:
            b = ENDLESS
        elif obj.EndAt == UP_TO:
            b = self._up_to(obj, "EndUpTo", start, way, length or 0.0, 1,
                            1e-6 if length is None else 0.0)
        else:
            if length is None:
                length = obj.Length.Value
                if length < 1e-9:
                    raise GenSurfError(
                        "length-zero", "the length must be larger than zero. "
                        "Reverse turns the line round", ("Length",))
            b = length + obj.End.Value
        if obj.BothSides:
            return -b, b
        if obj.StartAt == NO_END:
            a = -ENDLESS
        elif obj.StartAt == UP_TO:
            a = self._up_to(obj, "StartUpTo", start, way, 0.0, -1)
        else:
            a = -obj.Start.Value
            if b < 0 and obj.EndAt == UP_TO:    # it lies behind, so the
                a = -a                          # line goes there instead
        if b < a and obj.EndAt != UP_TO:
            raise GenSurfError(
                "ends-crossed", Words(
                    "the line would end {} before it starts: change the "
                    "distances",
                    length_text(a - b)),
                ("Length", "Start", "End"))
        return a, b

    def _up_to(self, obj, prop, start, way, natural, onward, leave=0.0):
        lengths, remark = reached(obj, prop, start, way)
        found = end_at(lengths, natural, onward, leave)
        if found is None:
            raise GenSurfError(
                "already-there", "the line starts on what it should go up "
                "to, and does not meet it again", (prop,))
        if remark:
            self._told.append(remark)
        return found

    def _to(self, obj):
        picks = [Pick(obj, name) for name in ("From", "To")]
        ends = [pick.point for pick in picks]
        if None not in ends:
            way = ends[1] - ends[0]
            if way.Length < _NO_LENGTH:
                raise GenSurfError("points-alike", "the two points coincide",
                                   ("From", "To"))
            return ends[0], unit(way), way.Length
        for pick, other in (picks, picks[::-1]):
            _can_be_touched(pick)
            if pick.point is not None:
                far, _place, way = nearest_on(other.edges, pick.point,
                                            other.name)
                if far < ON:
                    self._told.append("The point is on the curve: the line "
                                      "touches it there")
                    return pick.point, way, None
        plane = plane_of(picks, picked_plane(obj, "Support"))
        elements = [pick.element(plane) for pick in picks]
        met = self._touching(obj, elements, ("From", "To"))
        a, b = (pick.point or plane.place(spot)
                for pick, spot in zip(picks, met.spots))
        return a, unit(b - a), (b - a).Length

    def _touching(self, obj, elements, names):
        found = [met for met in lines(elements)[0]
                 if any(spot is None for spot in met.spots) or
                 np.linalg.norm(met.spots[1] - met.spots[0]) > _NO_LENGTH]
        if not found:
            raise GenSurfError(
                "nothing-touches", "no straight line can do this: " + (
                    "one is inside the other, or the place where the line "
                    "would touch is past the end of a curve. Extend that "
                    "curve, or move one of them" if len(names) > 1 else
                    "nowhere does the curve run in this direction. Extend "
                    "it, or change the direction or the angle"), names)
        return self.choose(obj, found, names, elements)

    def _along(self, obj):
        pick = Pick(obj, "From")
        if pick.point is None:
            return self._touching_along(obj, pick)
        start = pick.point
        way, normal = self._direction(obj, start)
        if obj.Support:
            normal = self._standing(obj, start)
            flat = way - normal * way.dot(normal)
            if flat.Length < 1e-6:
                raise wrong("Support", "the direction is square to this, so "
                            "it cannot lie in it")
            lean = math.degrees(math.atan2(abs(way.dot(normal)),
                                           flat.Length))
            if lean > 1e-4:
                self._told.append(Words(
                    "Laid in from {} above or below",
                    angle_text(lean)))
            way = unit(flat)
        if not obj.Angle.Value:
            return start, way, None
        if normal is None:
            raise GenSurfError(
                "plane-open", "the angle can be measured in many planes: "
                "pick the plane or the surface that the line lies in",
                ("Support",))
        turn = math.radians(obj.Angle.Value)
        return start, unit(way * math.cos(turn) +
                           normal.cross(way) * math.sin(turn)), None

    def _direction(self, obj, start):
        """(direction at a point, normal of the plane that it can be turned
        in, or None)"""
        link = obj.DirectionRef
        if not link:
            return unit(obj.Direction), None
        kind = datum(link[0])
        shape = None if kind else resolve_linksub(link)
        if kind == "Plane":
            return unit(direction_from_link(link)), None
        if kind == "Line" or shape is not None and is_straight(shape):
            base, way = axis_from_link(link)
            way = unit(way)
            arm = start - App.Vector(base)
            square = way.cross(arm)
            # a positive angle leads away from the line, on either side
            return way, None if square.Length < ON else unit(square)
        if shape is not None and shape.Faces:
            return self._square_to(shape, start), None
        if shape is None or not shape.Edges:
            raise wrong("DirectionRef", "this has no direction: pick a line, "
                        "a curve, a plane or a surface")
        edges = [e for e in shape.Edges if not e.Degenerated]
        far, _place, way = nearest_on(edges, start, "DirectionRef")
        self._told.append("The direction is that of the curve " + (
            "at the point" if far < ON else Words(
                "where it is nearest to the point, {} away",
                length_text(far))))
        flat = Part.makeCompound(edges).findPlane(
            1e-5 * max(shape.BoundBox.DiagonalLength, 1e-3))
        return way, None if flat is None else upwards(unit(flat.Axis))

    def _square_to(self, shape, start):
        foot, normal = foot_on(shape, start, "DirectionRef")
        far = (foot - start).Length
        if far > ON and not isinstance(shape.Faces[0].Surface, Part.Plane):
            self._told.append(Words(
                "Square to the surface where it is nearest to the point, {} "
                "away",
                length_text(far)))
        return normal

    def _standing(self, obj, start):
        """Normal of the plane or surface to lie in, near a point."""
        plane = plane_from_link(obj.Support)
        if plane is not None:
            return unit(plane[1])
        foot, normal = foot_on(resolve_linksub(obj.Support), start, "Support")
        far = (foot - start).Length
        if far > ON:
            self._told.append(Words(
                "Laid parallel to the surface where it is nearest to the "
                "point, {} away",
                length_text(far)))
        return normal

    def _touching_along(self, obj, pick):
        """It touches a curve, and runs in a direction."""
        _can_be_touched(pick)
        link = obj.DirectionRef
        if link and not datum(link[0]) and plane_from_link(link) is None \
                and not is_straight(resolve_linksub(link)):
            raise wrong("DirectionRef", "where a curve is touched, the "
                        "direction has to be that of a straight line, or "
                        "square to a plane")
        way = unit(direction_from_link(link) if link else obj.Direction)
        plane = plane_of([pick], picked_plane(obj, "Support"))
        flat = plane.way(way)
        size = np.linalg.norm(flat)
        if size < 1.0 - 1e-6:
            raise GenSurfError(
                "off-plane", "the direction leads out of the plane of the "
                "curve, where nothing can touch it", (
                    "DirectionRef" if link else "Direction", "From"))
        turn = math.radians(obj.Angle.Value)
        flat = (flat * math.cos(turn) + left(flat) * math.sin(turn)) / size
        met = self._touching(obj, [pick.element(plane), Along(flat)],
                             ("From",))
        start = plane.place(met.spots[0])
        return start, unit(plane.place(met.spots[0] + flat) - start), None

    def _axis(self, obj):
        return axis_of(obj, "Element", obj.Which)

    def _planes(self, obj):
        *line, angle = where_planes_meet(obj, ("Plane1", "Plane2"))
        self._told.append(Words("The planes meet at {}", angle_text(angle)))
        return line

    def _midway(self, obj):
        names = ("Line1", "Line2")
        pair = Pair(obj, names, [float(obj.Choice.get(name, 0.5))
                                 for name in names])
        start = pair.start
        if pair.parallel:
            way = pair.lines[0][1]
            self._told.append(Words(
                "The lines are parallel, {} apart",
                length_text(pair.apart)))
        else:
            if pair.apart > ON:
                self.report(obj, GenSurfError(
                    "lines-apart", Words(
                        "the lines pass each other at a distance of {}: this "
                        "one is halfway",
                        length_text(pair.apart)),
                    names, severity=WARNING))
            sides = self.remembered(obj, names)
            if sides is None:
                one, other = pair.sides()
                sides = [one, -other if obj.Solution % 2 else other]
                self.remember(obj, names, sides)
            self.fitting, self.taken = 2, obj.Solution % 2
            way, angle = pair.halved(sides)
            self._told.append(Words(
                "It halves an angle of {}",
                angle_text(angle)))
        if obj.From:
            start = start + way * (point_of(obj, "From") - start).dot(way)
        return start, way, None


def _can_be_touched(pick):
    if pick.straight:
        raise GenSurfError(
            "nothing-to-touch", "nothing but the straight line itself "
            "touches a straight line: pick a curve, or a point",
            (pick.name,))


_GUESSES = (   # what was selected, the definition, and where it goes
    ({"Point": 1}, ALONG, {"Point": ("From",)}),
    ({"Point": 2}, TO, {"Point": ("From", "To")}),
    *(({"Point": 1, kind: 1}, ALONG, {
        "Point": ("From",), kind: ("DirectionRef",)})
      for kind in ("Line", "Plane", "Surface", "Turned")),
    *(({"Point": 1, kind: 1}, TO, {"Point": ("From",), kind: ("To",)})
      for kind in ("Curve", "Round")),
    *(({kind: 1, "Line": 1}, ALONG, {
        kind: ("From",), "Line": ("DirectionRef",)})
      for kind in ("Curve", "Round")),
    ({"Curve": 1}, ALONG, {"Curve": ("DirectionRef",)}),
    ({"Curve": 2}, TO, {"Curve": ("From", "To")}),
    ({"Round": 2}, TO, {"Round": ("From", "To")}),
    ({"Curve": 1, "Round": 1}, TO, {"Curve": ("From",), "Round": ("To",)}),
    ({"Line": 1}, ALONG, {"Line": ("DirectionRef",)}),
    ({"Line": 2}, MIDWAY, {"Line": ("Line1", "Line2")}),
    ({"Plane": 1}, ALONG, {"Plane": ("DirectionRef",)}),
    ({"Plane": 2}, PLANES, {"Plane": ("Plane1", "Plane2")}),
    ({"Surface": 1}, ALONG, {"Surface": ("DirectionRef",)}),
    ({"Turned": 1}, AXIS, {"Turned": ("Element",)}),
    ({"Round": 1}, AXIS, {"Round": ("Element",)}),
)


def make_line(doc, name="Line"):
    return make_feature(doc, Line, name)


register(Line, make_line)
