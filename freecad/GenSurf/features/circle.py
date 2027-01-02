"""Circle — a circle or an arc, placed in one of three ways (CircleType):

  * Around a center — a point, or a curve that the center is on;
  * Around an axis;
  * Through or touching — two picks: each is a point that it goes through,
    or a curve that it touches.

Its size is a rule of its own (SizeBy): a radius, a diameter, or up to one
more point or curve. So the three ways cover, among others, a circle through
three points, one that touches three curves, and a fillet between two.

Extent: the whole circle, an arc between two angles, the arc from the first
to the second pick, or the rest of the circle.

Not implemented: circles that follow a curved surface. Projected Curve puts a
flat one there.
"""

import math

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (GSFeature, GenSurfError, WARNING, axis_from_link,
                   make_feature, plane_from_link, resolve_linksub)
from .choosing import Choosing, choice_properties
from .in_plane import (ON, Pick, foot_on, is_point, is_straight, kind_of,
                       nearest_on, picked_plane, plane_of)
from .line_axes import axis_of
from .meeting import Radius, Track, centred, circles, touching_there
from .moves import length_text, unit, wrong
from .picks import datum
from .registry import register

CENTER, AXIS, TOUCHING = _TYPES = (
    "Around a center", "Around an axis", "Through or touching")
RADIUS, DIAMETER, UP_TO = _SIZES = ("Radius", "Diameter", "Up to")
WHOLE, ANGLES, ARC, OTHER = _EXTENTS = (
    "Whole", "Angles", "Arc", "Other arc")
_NEEDS = {CENTER: ("Center",), AXIS: ("Axis",), TOUCHING: ("First", "Second")}
_ONLY = {"Center": (CENTER, AXIS), "Axis": (AXIS,), "OnAxis": (AXIS,),
         "First": (TOUCHING,), "Second": (TOUCHING,),
         "Support": (CENTER, TOUCHING)}

_TWO_PI = 2.0 * math.pi
_TRIES = 6          # times that the radius is doubled or halved to find one


def _plane_frame(normal):
    """Stable (u, v) in-plane frame for angle measurement."""
    n = App.Vector(normal)
    n.normalize()
    u = App.Vector(1, 0, 0) - n * n.x
    if u.Length < 1e-9:
        u = App.Vector(0, 1, 0) - n * n.y
    u.normalize()
    return u, n.cross(u)


class Circle(Choosing, GSFeature):
    TYPE_ID = "GenSurf::Circle"
    ALGO_VERSION = 2    # 2: without a support the plane goes through both
    #                        points, however they lie
    FIRST = ("CircleType", "SizeBy")
    CLICKED = ("Center", "First", "Second", "UpTo")
    INPUT_SLOTS = (
        ("Axis", "Axis: a line, a round face or edge",
         ("Edge", "Wire", "Face"), True),
        ("Center", "Center: a point, or a curve that it is on",
         ("Vertex", "Edge", "Wire"), True),
        ("First", "First: a point, or a curve to touch",
         ("Vertex", "Edge", "Wire"), True),
        ("Second", "Second: a point, or a curve to touch",
         ("Vertex", "Edge", "Wire"), True),
        ("UpTo", "Up to: a point, or a curve to touch",
         ("Vertex", "Edge", "Wire"), True),
        ("Support", "Plane or surface to lie in", ("Face",), True),
    )
    ENUMS = {"CircleType": _TYPES, "SizeBy": _SIZES, "Extent": _EXTENTS}
    SEGMENTED = ("SizeBy", "Extent")
    LABELS = {"CircleType": "Type", "SizeBy": "Size", "Extent": "Keep",
              "Start": "From angle", "End": "To angle",
              "OnAxis": "Center moved onto the axis"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "CircleType", "Circle",
         "How the circle is placed", None),
        ("App::PropertyEnumeration", "SizeBy", "Circle",
         "What its size follows from: a number, or one more point or curve",
         None),
        ("App::PropertyLinkSub", "Center", "Circle",
         "Its center. A curve: the center is somewhere on it, where the "
         "circle has this radius and touches what it goes up to", None),
        ("App::PropertyLinkSub", "Axis", "Circle",
         "The circle is square to this axis", None),
        ("App::PropertyLinkSub", "First", "Circle",
         "A point that it goes through, or a curve that it touches. An arc "
         "starts here", None),
        ("App::PropertyLinkSub", "Second", "Circle",
         "A point that it goes through, or a curve that it touches. An arc "
         "ends here", None),
        ("App::PropertyLinkSub", "UpTo", "Circle",
         "One more point that it goes through, or curve that it touches",
         None),
        ("App::PropertyLinkSub", "Support", "Circle",
         "The plane of the circle. A curved surface: the plane that touches "
         "it at the center", None),
        ("App::PropertyDistance", "Radius", "Circle", "Radius", "20 mm"),
        ("App::PropertyDistance", "Diameter", "Circle", "Diameter",
         "40 mm"),
        ("App::PropertyBool", "OnAxis", "Circle",
         "The circle is around the axis, at the height of the center that is "
         "picked. Off: it is around that center itself, square to the axis",
         True),
        ("App::PropertyEnumeration", "Extent", "Circle",
         "The whole circle, from one angle to another, the arc from the "
         "first to the second pick, or the rest of the circle", None),
        ("App::PropertyAngle", "Start", "Circle",
         "Where the arc starts", "0 deg"),
        ("App::PropertyAngle", "End", "Circle",
         "Where the arc ends", "180 deg"),
        *choice_properties("Circle"),
    )

    #: what the last build found out, for the panel
    finding = ""

    # -- panel -------------------------------------------------------------

    @staticmethod
    def _sliding(obj):
        """Is the center on a curve, instead of at a point?"""
        return obj.CircleType == CENTER and bool(obj.Center) and \
            not is_point(obj.Center)

    def required(self, obj):
        more = obj.SizeBy == UP_TO or self._sliding(obj)
        return _NEEDS[obj.CircleType] + (("UpTo",) if more else ())

    def unused(self, obj):
        names = {name for name, types in _ONLY.items()
                 if obj.CircleType not in types}
        sliding = self._sliding(obj)
        if obj.SizeBy != UP_TO and not sliding:
            names.add("UpTo")
        if obj.SizeBy == DIAMETER or obj.SizeBy == UP_TO and not sliding:
            names.add("Radius")
        if obj.SizeBy != DIAMETER:
            names.add("Diameter")
        if not obj.Center:
            names.add("OnAxis")
        if obj.Extent != ANGLES:
            names |= {"Start", "End"}
        return names

    def option_chosen(self, obj, name, _before=None):
        """From a radius to a diameter and back, the circle stays."""
        if name != "SizeBy" or obj.Shape.isNull():
            return
        radius = obj.Shape.Edges[0].Curve.Radius
        if obj.SizeBy == RADIUS:
            obj.Radius = radius
        elif obj.SizeBy == DIAMETER:
            obj.Diameter = 2.0 * radius

    def adopt(self, obj, picks):
        """Choose the definition that fits [(object, sub-element)]."""
        known = [(kind_of(source, sub), (source, [sub] if sub else []))
                 for source, sub in picks]
        planes = [link for kind, link in known if kind == "Plane"]
        rest = [(kind, link) for kind, link in known
                if kind in ("Point", "Line", "Round", "Curve", "Turned")]
        if len(planes) > 1 or len(rest) > 3 or \
                len(planes) + len(rest) < len(known):
            return
        # a point comes first, where there is one: it is the center
        rest.sort(key=lambda pick: pick[0] != "Point")
        kinds = [kind for kind, _link in rest]
        slots = ()
        if kinds[:1] == ["Point"] and len(kinds) < 3:
            turned = kinds[1:] in (["Line"], ["Turned"])
            obj.CircleType = AXIS if turned else CENTER
            slots = ("UpTo", "Axis") if turned else ("Center", "UpTo")
        elif len(kinds) == 1 and kinds != ["Curve"]:
            obj.CircleType, slots = AXIS, ("Axis",)
        elif "Turned" not in kinds and kinds:
            obj.CircleType = TOUCHING
            slots = ("First", "Second", "UpTo")
        for prop, (_kind, link) in zip(slots, rest):
            setattr(obj, prop, link)
        if obj.UpTo:
            obj.SizeBy = UP_TO
        if planes:
            obj.Support = planes[0]

    # -- geometry ----------------------------------------------------------

    def build(self, obj):
        self.fitting, self._told = 0, []
        find = {CENTER: self._around, AXIS: self._about,
                TOUCHING: self._between}[obj.CircleType]
        circle, ends, middle = find(obj)
        if obj.SizeBy == UP_TO and not self._sliding(obj):
            self._told.append(Words("Radius {}", length_text(circle.Radius)))
        self.finding = joined("\n", self._told)
        if obj.Extent == WHOLE:
            return circle.toShape()
        if obj.Extent == ANGLES:
            return self._from_to(circle, obj.Start.Value, obj.End.Value)
        if ends is None:
            raise GenSurfError(
                "arc-without-ends", "only a circle with a first and a second "
                "pick has an arc between them: choose Whole or Angles",
                ("Extent",))
        return self._arc(circle, *ends, middle, obj.Extent == OTHER)

    @staticmethod
    def _from_to(circle, start, end):
        a0, a1 = math.radians(start), math.radians(end)
        if abs(a1 - a0) < 1e-9 or abs(abs(a1 - a0) - _TWO_PI) < 1e-9:
            return circle.toShape()
        u, v = _plane_frame(circle.Axis)
        t0, t1 = (circle.parameter(circle.Location + (
            u * math.cos(a) + v * math.sin(a)) * circle.Radius)
            for a in (a0, a1))
        if t1 <= t0 + 1e-12:
            t1 += _TWO_PI
        return Part.ArcOfCircle(circle, t0, t1).toShape()

    @staticmethod
    def _arc(circle, first, second, middle, other):
        """From one place to another, over the middle one; the short way
        where there is none."""
        ta, tb = circle.parameter(first), circle.parameter(second)
        span = (tb - ta) % _TWO_PI
        if min(span, _TWO_PI - span) < 1e-9:
            raise GenSurfError(
                "arc-without-length", "both picks are reached at the same "
                "point, so there is no arc between them: choose Whole or "
                "Angles", ("Extent",))
        turned = span > math.pi if middle is None else \
            (circle.parameter(middle) - ta) % _TWO_PI > span + 1e-9
        start = ta
        if turned:
            start, span = tb, _TWO_PI - span
        if other:
            start, span = (start + span) % _TWO_PI, _TWO_PI - span
        return Part.ArcOfCircle(circle, start, start + span).toShape()

    @staticmethod
    def _radius(obj):
        name = DIAMETER if obj.SizeBy == DIAMETER else RADIUS
        radius = getattr(obj, name).Value / (2.0 if name == DIAMETER else 1.0)
        if radius < 1e-9:
            raise GenSurfError("radius-too-small", Words(
                "the {} must be larger than zero",
                name.lower()), (name,))
        return radius

    def _normal(self, obj, place, chord=None, name=""):
        """The circle's axis, at a place. chord: from there to another point
        that should be in its plane, which name holds."""
        up = App.Vector(0, 0, 1)
        if obj.Support:
            planar = plane_from_link(obj.Support)
            up = unit(planar[1]) if planar else foot_on(
                resolve_linksub(obj.Support), place, "Support")[1]
        if chord is None or chord.Length < 1e-9:
            return up
        off = abs(chord.dot(up))
        if off < 1e-7 * max(chord.Length, 1.0):
            return up
        if obj.Support or self.algo_version(obj) < 2:
            self._passes_by(obj, off, name, "Support")
            return up
        # as level as a plane through both points can be
        for way in (up, App.Vector(1, 0, 0)):
            along = way.dot(chord) / chord.dot(chord)
            normal = way - chord * along
            if normal.Length > 1e-6:
                normal.normalize()
                return normal
        return up

    def _passes_by(self, obj, off, *names):
        self.report(obj, GenSurfError(
            "point-off-plane", Words(
                "the point is {} off the plane of the circle: the circle "
                "passes over or under it",
                length_text(off)), names,
            severity=WARNING))

    # around a center ......................................................

    def _around(self, obj):
        if self._sliding(obj):
            return self._on_a_curve(obj)
        center = Pick(obj, "Center")
        place = center.point
        if obj.SizeBy != UP_TO:
            return Part.Circle(place, self._normal(obj, place),
                               self._radius(obj)), None, None
        target = Pick(obj, "UpTo")
        if target.point is None:
            plane = plane_of([center, target], picked_plane(obj, "Support"))
            return self._touching(obj, plane, [
                *centred(plane.flat(place)), target.element(plane)],
                {2: "UpTo"})
        chord = target.point - place
        normal = self._normal(obj, place, chord, "UpTo")
        return self._through_from(place, normal, chord, ("Center", "UpTo"))

    @staticmethod
    def _through_from(place, normal, chord, names):
        arm = chord - normal * chord.dot(normal)    # seen in the plane
        if arm.Length < 1e-9:
            raise GenSurfError("points-alike", "the point is where the "
                               "center is, so the circle has no size", names)
        return Part.Circle(place, normal, arm.Length), None, None

    def _on_a_curve(self, obj):
        radius = self._radius(obj)
        center, target = Pick(obj, "Center"), Pick(obj, "UpTo")
        plane = plane_of([center, target], picked_plane(obj, "Support"))
        return self._touching(obj, plane, [
            Track(center.edges, plane, radius), target.element(plane),
            Radius(radius)], {0: "Center", 1: "UpTo"})

    # around an axis .......................................................

    def _about(self, obj):
        base, way = self._axis(obj)
        target = Pick(obj, "UpTo") if obj.SizeBy == UP_TO else None
        place = base
        if obj.Center:
            center = Pick(obj, "Center")
            if center.point is None:
                raise wrong("Center", "around an axis, the center has to be "
                            "a point")
            place = center.point
        elif target is not None:
            place = target.point or App.Vector(*target.cloud[0])
        if not obj.Center or obj.OnAxis:
            place = base + way * (place - base).dot(way)
        if target is None:
            return Part.Circle(place, way, self._radius(obj)), None, None
        if target.point is None:
            plane = plane_of([target], (place, way), "Axis")
            return self._touching(obj, plane, [
                *centred(plane.flat(place)), target.element(plane)],
                {2: "UpTo"})
        chord = target.point - place
        off = abs(chord.dot(way))
        if off > 1e-7 * max(chord.Length, 1.0):
            self._passes_by(obj, off, "UpTo", "Center")
        return self._through_from(place, way, chord, ("Axis", "UpTo"))

    @staticmethod
    def _axis(obj):
        link = obj.Axis
        if datum(link[0]) or is_straight(resolve_linksub(link)):
            base, way = axis_from_link(link)
            return App.Vector(base), App.Vector(way)
        return axis_of(obj, "Axis", None)[:2]

    # through or touching ..................................................

    def _between(self, obj):
        names = ["First", "Second"]
        if obj.SizeBy == UP_TO:
            names.append("UpTo")
        picks = [Pick(obj, name) for name in names]
        points = [pick.point for pick in picks]
        if None not in points:
            return self._through_three(*points) if len(points) == 3 else \
                self._through_two(obj, *points)
        plane = plane_of(picks, picked_plane(obj, "Support"))
        elements = [pick.element(plane) for pick in picks]
        self._at_its_point(plane, picks, elements)
        if len(picks) == 2:
            elements.append(Radius(self._radius(obj)))
        return self._touching(obj, plane, elements, dict(enumerate(names)))

    def _at_its_point(self, plane, picks, elements):
        """A point that is on one of the curves: the curve is touched
        there."""
        for i, dot in enumerate(picks):
            for k, curve in enumerate(picks):
                if dot.point is None or curve.point is not None:
                    continue
                far, _place, way = nearest_on(curve.edges, dot.point,
                                              curve.name)
                if far < ON:
                    self._told.append("The point is on the curve: the circle "
                                      "touches it there")
                    elements[i], elements[k] = touching_there(
                        plane.flat(dot.point), plane.way(way))
                    return

    def _through_two(self, obj, p1, p2):
        normal = self._normal(obj, p1, p2 - p1, "Second")
        radius = self._radius(obj)
        chord = p2 - p1
        chord = chord - normal * chord.dot(normal)
        half = chord.Length * 0.5
        if half < 1e-9:
            raise GenSurfError("points-alike", "the two points coincide",
                               ("First", "Second"))
        if radius < half - 1e-9:
            raise self._too_small(obj, 2.0 * half)
        side = normal.cross(chord)
        side.normalize()
        rise = math.sqrt(max(radius * radius - half * half, 0.0))
        self.fitting, self.taken = 2, obj.Solution % 2
        if self.taken:
            side = -side
        return Part.Circle(p1 + chord * 0.5 + side * rise, normal, radius), \
            (p1, p2), None

    @staticmethod
    def _through_three(p1, p2, over):
        """The ends of its arc, and the point that the arc goes over."""
        a, b = over - p1, p2 - p1
        normal = a.cross(b)
        if normal.Length < 1e-9:
            raise GenSurfError("points-in-line", "the three points are in "
                               "one straight line", ("First", "Second",
                                                     "UpTo"))
        normal.normalize()
        # where the lines square to the middles of its chords meet
        square = a.cross(b)
        center = p1 + (b * a.dot(a) - a * b.dot(b)).cross(square) * (
            1.0 / (2 * square.dot(square)))
        return Part.Circle(center, normal, (p1 - center).Length), (p1, p2), \
            over

    # touching curves ......................................................

    def _touching(self, obj, plane, elements, names):
        """names: {number of an element: the slot that it is in}"""
        found, endless = circles(elements)
        if not found:
            raise self._nothing(obj, elements, tuple(names.values()),
                                endless)
        slots = [names.get(k) for k in range(len(elements))]
        met = self.choose(obj, found, slots, elements)
        circle = Part.Circle(plane.place(met.main), plane.normal, met.size)
        if obj.CircleType != TOUCHING:
            return circle, None, None
        ends = tuple(plane.place(spot) for spot in met.spots[:2])
        return circle, ends, plane.place(met.spots[2]) \
            if met.spots[2] is not None else None

    @staticmethod
    def _too_small(obj, apart):
        name = DIAMETER if obj.SizeBy == DIAMETER else RADIUS
        least = apart if name == DIAMETER else apart / 2.0
        return GenSurfError(
            "radius-too-small", Words(
                "they are {} apart, so the {} has to be at least {}",
                length_text(apart), name.lower(), length_text(least)),
            (name,))

    def _nothing(self, obj, elements, names, endless):
        """Why there is no circle, and what would help."""
        if endless:
            return GenSurfError(
                "endless-choice", "there is no end of circles that do this, "
                "because the curves run side by side: take a point for one "
                "of them", names)
        if not isinstance(elements[-1], Radius):
            return GenSurfError(
                "nothing-touches", "no circle can do this. Either the places "
                "where it would touch are past the ends of the curves: "
                "extend them. Or one of the picks is shut off from the "
                "others: move it", names)
        radius = elements[-1].value
        if names == ("First", "Second"):
            apart = _apart(obj)
            if radius < apart / 2.0 * (1.0 - 1e-9):
                return self._too_small(obj, apart)
        name, times = (DIAMETER, 2.0) if obj.SizeBy == DIAMETER else (
            RADIUS, 1.0)
        fits = _nearest_radius(elements, radius)
        return GenSurfError(
            "nothing-touches", Words(
                "no circle with this {} does this. No other size was found "
                "that does either: the places where it would touch may be "
                "past the ends of the curves, so extend them", name.lower())
            if fits is None else
            Words("no circle with this {} does this. {} would do",
                  name.lower(), length_text(fits * times)),
            (name, *names))


def _apart(obj):
    shapes = [Pick(obj, name) for name in ("First", "Second")]
    one, other = (Part.Vertex(pick.point) if pick.point is not None
                  else Part.makeCompound(pick.edges) for pick in shapes)
    return one.distToShape(other)[0]


def _nearest_radius(elements, radius):
    """A radius near this one with which there is a circle, or None."""
    *others, _given = elements

    def fits(value):
        for element in others:
            if isinstance(element, Track):
                element.radius = value
        return bool(circles([*others, Radius(value)])[0])
    # what is possible ends where a circle touches the end of a curve
    limits = [met.size for k, element in enumerate(others)
              if element.contacts and not element.on and not others[1 - k].on
              for end in element.ends()
              for met in circles([*touching_there(*end), others[1 - k]])[0]]
    for limit in sorted(limits, key=lambda x: abs(x - radius)):
        value = _rounded(limit, fits)
        if value is not None:
            return value
    for k in range(1, 2 * _TRIES + 1):      # a little more, a little less...
        factor = 2.0 ** ((k + 1) // 2 * (1 if k % 2 else -1))
        if fits(radius * factor):
            break
    else:
        return None
    no, yes = radius, radius * factor
    for _ in range(7):
        middle = (no + yes) / 2.0
        no, yes = (no, middle) if fits(middle) else (middle, yes)
    return _rounded(yes, fits) or yes


def _rounded(value, fits):
    """A number close to this one that is short to type, and fits."""
    for digits in (2, 3, 4):
        step = 10.0 ** (math.floor(math.log10(value)) + 1 - digits)
        for near in (math.floor(value / step), math.ceil(value / step)):
            if near > 0 and fits(near * step):
                return near * step
    return None


def make_circle(doc, name="Circle"):
    return make_feature(doc, Circle, name)


register(Circle, make_circle)
