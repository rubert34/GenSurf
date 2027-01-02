"""Point — a point, or several, defined in one of eight ways (PointType):

  * Coordinates — X, Y and Z, from a point and in the axes that are picked;
  * On curve — at a share or a length of it, at a straight distance or at a
    distance in a direction, from an end or from a point;
  * On plane — at two distances from a point, or dropped onto a surface
    from there;
  * On surface — at a place in percent, or from a point a length over the
    surface in a direction;
  * Center — of a round edge, a sphere or a ring;
  * Centroid — where a curve, a surface or a solid balances;
  * Parallel — where a flat curve runs along a direction;
  * Between — two points, straight or along a curve.

Not implemented: two points joined over a surface, a walk from one face to
the next.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   KERNEL_ERRORS, curve_wires, direction_from_link,
                   make_feature, not_empty, plane_from_link,
                   resolve_linksub)
from .moves import axes_of, length_text, point_of, unit, wrong
from .picks import datum, frame, place_of, shape_of
from .registry import register
from .skin import array
from .turns import on_face
from .walks import Course, across, few_enough

RATIO, LENGTH, STRAIGHT, TOWARDS = MEASURES = (
    "Ratio", "Length", "Straight", "Direction")
_NEEDS = {   # definition: (what it needs, what it can use)
    "Coordinates": ((), ("X", "Y", "Z", "RefPoint", "Axes")),
    "On curve": (("Curve",), (
        "Measure", "Ratio", "Length", "DirectionRef", "RefPoint",
        "FromOtherEnd", "Points")),
    "On plane": (("Support",), ("RefPoint", "Across", "Up", "DropOnto")),
    "On surface": (("Support",), (
        "RefPoint", "DirectionRef", "Length", "PositionU", "PositionV")),
    "Center": (("Element",), ()),
    "Centroid": (("Element",), ()),
    "Parallel": (("Curve", "DirectionRef"), ("SeenOn",)),
    "Between": (("RefPoint", "Point2"), (
        "Ratio", "Curve", "OtherWay", "Points")),
}
_ON = 1e-3   # mm: a point this close to a curve is on it
_ROUND = 1e-5   # of its radius: a spline this close to a circle is one


def _vertex_point(link, what):
    if not link:
        raise GSFeatureError(Words("{}: pick a point", what))
    linked, subs = link
    if datum(linked) == "Point":
        return place_of(linked).Base
    shape = shape_of(linked, *subs[:1])
    not_empty(linked, shape)
    if shape.ShapeType != "Vertex":
        if len(shape.Vertexes) == 1:
            shape = shape.Vertexes[0]
        else:
            raise GSFeatureError(Words("{}: pick a single point", what))
    return App.Vector(shape.Point)


class Point(GSFeature):
    TYPE_ID = "GenSurf::Point"
    # 2: On curve gives a point of the curve itself
    # 3: On curve measures from RefPoint, On surface stays on the face
    ALGO_VERSION = 3
    SEVERAL = False   # the panel offers to keep one point
    FIRST = ("PointType", "Measure")
    INPUT_SLOTS = (
        ("Curve", "Curve: click where the point goes", ("Edge", "Wire"),
         True),
        ("Support", "Plane or surface: click where the point goes",
         ("Face",), True),
        ("Element", "Element", ("Edge", "Face", "Wire", "Shell", "Solid"),
         True),
        ("RefPoint", "From point", ("Vertex",), True),
        ("Point2", "To point", ("Vertex",), True),
        ("DirectionRef", "Direction: line, or plane for its normal",
         ("Edge", "Face"), True),
        ("SeenOn", "Plane to look at a curve that is not flat", ("Face",),
         True),
        ("DropOnto", "Surface to drop it onto", ("Face",), True),
        ("Axes", "Axes: coordinate system or plane", ("Face",), True),
    )
    ENUMS = {"PointType": tuple(_NEEDS), "Measure": MEASURES}
    SEGMENTED = ("Measure",)
    LABELS = {"PointType": "Type", "Ratio": "Ratio (0 to 1)",
              "PositionU": "Position U (%)", "PositionV": "Position V (%)",
              "FromOtherEnd": "Start at the other end",
              "OtherWay": "Other way round"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "PointType", "Point",
         "How the point is defined", None),
        ("App::PropertyEnumeration", "Measure", "Point",
         "On curve: by a share of its length, a length along it, a straight "
         "distance, or a distance in a direction", None),
        ("App::PropertyDistance", "X", "Point", "X coordinate", "0 mm"),
        ("App::PropertyDistance", "Y", "Point", "Y coordinate", "0 mm"),
        ("App::PropertyDistance", "Z", "Point", "Z coordinate", "0 mm"),
        ("App::PropertyLinkSub", "Axes", "Point",
         "Coordinate system or plane in whose axes X, Y and Z are; nothing: "
         "those of the document", None),
        ("App::PropertyLinkSub", "Curve", "Point",
         "Curve that the point is on. Between: the curve to go along, both "
         "points are on it", None),
        ("App::PropertyLinkSub", "Element", "Point",
         "Center: a circle, an ellipse, a sphere or a ring. Centroid: a "
         "curve, a surface or a solid", None),
        ("App::PropertyLinkSub", "Support", "Point",
         "Plane or surface that the point is on. A click on it puts the "
         "point there", None),
        ("App::PropertyLinkSub", "RefPoint", "Point",
         "Point to start from. Nothing: the origin, the start of the curve, "
         "or the place on the surface", None),
        ("App::PropertyLinkSub", "Point2", "Point",
         "The other one of two points", None),
        ("App::PropertyLinkSub", "DirectionRef", "Point",
         "Direction to go in, or to run along: a line, an axis, or a plane "
         "for its normal", None),
        ("App::PropertyLinkSub", "SeenOn", "Point",
         "For a curve that is not flat: the plane on which it is looked at",
         None),
        ("App::PropertyLinkSub", "DropOnto", "Point",
         "Surface onto which the point is dropped, square to the plane",
         None),
        ("App::PropertyFloat", "Ratio", "Point",
         "Share of the way, 0 at the start and 1 at the end", 0.5),
        ("App::PropertyDistance", "Length", "Point",
         "Distance from the start; negative goes the other way", "0 mm"),
        ("App::PropertyDistance", "Across", "Point",
         "Distance along the first axis of the plane. On a flat face that "
         "is X of the document, seen on the face", "0 mm"),
        ("App::PropertyDistance", "Up", "Point",
         "Distance along the other axis of the plane", "0 mm"),
        ("App::PropertyFloat", "PositionU", "Point",
         "Place along U, in percent of the surface's range", 50.0),
        ("App::PropertyFloat", "PositionV", "Point",
         "Place along V, in percent of the surface's range", 50.0),
        ("App::PropertyBool", "FromOtherEnd", "Point",
         "Start from the other end of the curve", False),
        ("App::PropertyBool", "OtherWay", "Point",
         "Around a closed curve: the longer way", False),
        ("App::PropertyInteger", "Points", "Point",
         "How many. Ratio: spread evenly, with the ends. Between: spread "
         "evenly, without them. By a distance: each that much further; 0 "
         "gives as many as there is room for", 1),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        needs = _NEEDS[obj.PointType][0]
        if obj.PointType == "Center" and obj.Curve and not obj.Element:
            return ("Curve",)   # from before there was Element
        if obj.PointType == "On curve" and obj.Measure == TOWARDS or \
                obj.PointType == "On surface" and obj.RefPoint and \
                obj.Length.Value:
            needs += ("DirectionRef",)
        return needs

    def called(self, obj, prop):
        """What an input is called in this definition."""
        if prop == "RefPoint" and obj.PointType != "Between":
            return {"On curve": "From point (else the end of the curve)",
                    "Coordinates": "From point (else the origin)"}.get(
                        obj.PointType, "From point (optional)")
        if prop == "Axes":
            return "Axes: coordinate system or plane (optional)"
        if prop == "SeenOn":
            return "Plane to look at a curve that is not flat (optional)"
        if prop == "DropOnto":
            return "Surface to drop it onto (optional)"
        if prop == "Curve" and obj.PointType == "Between":
            return "Curve to go along (optional)"
        return None

    def unused(self, obj):
        kind = obj.PointType
        needs, may = _NEEDS[kind]
        names = {spec[1] for spec in self.PROPERTIES} - {"PointType"} \
            - set(needs) - set(may)
        if kind == "On curve":
            if obj.Measure != TOWARDS:
                names.add("DirectionRef")
            names.add("Length" if obj.Measure == RATIO else "Ratio")
            if obj.RefPoint and obj.Measure == TOWARDS:
                names.add("FromOtherEnd")
            if obj.Measure == RATIO and obj.Points > 1:
                names.add("Ratio")
        elif kind == "On surface":
            names |= {"PositionU", "PositionV"} if obj.RefPoint else \
                {"DirectionRef", "Length"}
        elif kind == "Center" and obj.Curve and not obj.Element:
            names.discard("Curve")
        elif kind == "Between":
            if not obj.Curve:
                names.add("OtherWay")
            if obj.Points > 1:
                names.add("Ratio")
        return names

    # -- picks -------------------------------------------------------------

    def adopt(self, obj, picks):
        """Choose the definition that fits [(object, sub-element)]."""
        kinds = {}
        for source, sub in picks:
            kinds.setdefault(_kind(source, sub), []).append(
                (source, [sub] if sub else []))
        for known, name, slots in _GUESSES:
            if {k: len(v) for k, v in kinds.items()} != known:
                continue
            obj.PointType = name
            for kind, props in slots.items():
                for prop, link in zip(props, kinds[kind]):
                    setattr(obj, prop, link)
            return

    def picked_at(self, obj, prop, picked, sub, place):
        """A click in the 3D view: on a plane or a surface it says where
        the point goes. New axes leave the point where it is. True if there
        is nothing left to do for the panel."""
        if prop == "Axes":
            return self._other_axes(obj, (picked, [sub] if sub else []))
        link = (picked, [sub] if sub else [])
        if prop == "Curve" and obj.PointType == "On curve" and sub and \
                not obj.RefPoint and obj.Points == 1:
            return self._clicked_on_curve(obj, link, place)
        if prop != "Support" or obj.RefPoint and obj.PointType != "On plane":
            return False
        again = bool(obj.Support) and obj.Support[0] is picked and \
            list(obj.Support[1]) == link[1]
        place = App.Vector(*place)
        if not datum(picked):
            place = frame(picked).inverse().multVec(place)
        if obj.PointType == "On plane":
            obj.Support = link
            if plane_from_link(link) is None:
                return True
            start, across_, up = self._on_it(obj)
            obj.Across = (place - start).dot(across_)
            obj.Up = (place - start).dot(up)
            return again
        face = shape_of(picked, sub)
        if face.ShapeType == "Face" and face.distToShape(
                Part.Vertex(place))[0] < 0.02 * face.BoundBox.DiagonalLength:
            low, high = np.array(face.ParameterRange).reshape(2, 2).T
            at = (np.array(on_face(face, place)) - low) / (high - low)
            obj.PositionU, obj.PositionV = (
                float(x) for x in np.round(np.clip(at, 0, 1) * 100, 3))
        return again

    @staticmethod
    def _clicked_on_curve(obj, link, place):
        picked, subs = link
        again = bool(obj.Curve) and obj.Curve[0] is picked and \
            list(obj.Curve[1]) == subs
        place = App.Vector(*place)
        if not datum(picked):
            place = frame(picked).inverse().multVec(place)
        course = Course(curve_wires(shape_of(picked, *subs))[0])
        at, far = course.nearest(place)
        if far < 0.02 * course.length:
            walked = course.walked(at)
            if obj.FromOtherEnd:
                walked = course.length - walked
            obj.Ratio = round(walked / course.length, 4)
            if obj.Measure == LENGTH:
                obj.Length = round(walked, 3)
        return again

    def _other_axes(self, obj, link):
        before = self._coordinates(obj)[0]
        known, obj.Axes = obj.Axes, link
        try:
            place = axes_of(obj, "Axes")
        except GenSurfError:
            obj.Axes = known
            raise
        start = point_of(obj, "RefPoint") if obj.RefPoint else place.Base
        obj.X, obj.Y, obj.Z = place.Rotation.inverted().multVec(
            before - start)
        return True

    # -- geometry ----------------------------------------------------------

    def build(self, obj):
        self.finding = ""
        points = getattr(self, "_" + obj.PointType.lower().replace(" ", "_"))(
            obj)
        # several places where one may be meant
        self.SEVERAL = obj.PointType == "Parallel" and len(points) > 1
        spots = [Part.Vertex(p) for p in points]
        return spots[0] if len(spots) == 1 else Part.makeCompound(spots)

    def _coordinates(self, obj):
        place = axes_of(obj, "Axes")
        start = point_of(obj, "RefPoint") if obj.RefPoint else place.Base
        return [start + place.Rotation.multVec(App.Vector(
            obj.X.Value, obj.Y.Value, obj.Z.Value))]

    def _on_curve(self, obj):
        wire = curve_wires(resolve_linksub(obj.Curve))[0]
        version = self.algo_version(obj)
        if version < 2:
            return [_on_a_chord(wire, min(max(obj.Ratio, 0.0), 1.0))]
        course = Course(wire)
        start, begins = (len(course.pieces), course.length) \
            if obj.FromOtherEnd else (0, 0.0)
        way = -1 if obj.FromOtherEnd else 1
        if obj.RefPoint and version < 3:
            self.report(obj, GenSurfError(
                "point-not-used", "measured from the end of the curve, like "
                "the version that saved this file did; right-click the Point "
                "and choose Upgrade to current algorithm to measure from the "
                "picked point", ("RefPoint",), severity=WARNING))
        elif obj.RefPoint:
            start, far = course.nearest(point_of(obj, "RefPoint"))
            begins = course.walked(start)
            if far > _ON:
                self.finding = Words(
                    "From the nearest point of the curve, {} from the picked "
                    "one",
                    length_text(far))
        count = few_enough(max(int(obj.Points), 0))
        if obj.Measure == RATIO:
            rest = course.length if course.closed or not obj.RefPoint else (
                begins if way < 0 else course.length - begins)
            count = max(count, 1)
            if count > 1:
                steps = count if course.closed else count - 1
                shares = [k / steps for k in range(count)]
            else:
                shares = [min(max(obj.Ratio, 0.0), 1.0)]
            lengths = [begins + way * rest * share for share in shares]
            if course.closed:
                lengths = [x if 0 <= x <= course.length
                           else x % course.length for x in lengths]
            places = [course.section.point_at(min(max(
                x / course.length, 0.0), 1.0)) for x in lengths]
            walked = lengths
        else:
            amount = obj.Length.getValueAs("mm").Value
            if obj.Measure == TOWARDS:
                if not amount:
                    raise GenSurfError("length-zero", "the distance is zero",
                                       ("Length",))
                found = course.towards(start, unit(direction_from_link(
                    obj.DirectionRef)), amount, count)
            elif count != 1 and not amount:
                raise GenSurfError("length-zero", "the distance is zero",
                                   ("Length",))
            else:
                walk = course.along if obj.Measure == LENGTH \
                    else course.straight
                found = walk(start, way * amount, count)
            places = [course.point(at) for at in found]
            walked = [course.walked(at) for at in found]
        whole = Words("The curve is {} long", length_text(course.length))
        told = Words(
            "{} points. {}",
            len(places), whole) if len(places) != 1 else \
            Words(
                "{}: the point is at {}, {:.4g} %",
                whole, length_text(walked[0]), 100 * walked[0] / course.length)
        self.finding = joined("\n", filter(None, (self.finding, told)))
        return places

    def _on_it(self, obj):
        """(where to start, first axis, second axis) on the plane."""
        linked = obj.Support[0]
        position, normal = plane_from_link(obj.Support)
        normal = unit(normal)
        if datum(linked) == "Plane":
            place = place_of(linked)
            start, across_, up = (place.Base, *(
                place.Rotation.multVec(App.Vector(*axis))
                for axis in ((1, 0, 0), (0, 1, 0))))
        else:
            # as the document's axes look on it, whichever side it faces
            # and however it was drawn
            axes = [App.Vector(*axis) for axis in (
                (1, 0, 0), (0, 1, 0), (0, 0, 1))]
            flat = [a - normal * a.dot(normal) for a in axes]
            first = 0 if flat[0].Length > 1e-6 else 1
            across_ = unit(flat[first])
            up = normal.cross(across_)
            rising = [up.dot(axes[k]) for k in (2, 1)]
            if rising[0 if abs(rising[0]) > 1e-6 else 1] < 0:
                up = up.negative()
            start = App.Vector(0, 0, 0)
        if obj.RefPoint:
            start = point_of(obj, "RefPoint")
        return start - normal * (start - position).dot(normal), across_, up

    def _on_plane(self, obj):
        if plane_from_link(obj.Support) is None:
            raise wrong("Support", "not a flat face or a plane: On surface "
                        "takes any face")
        start, across_, up = self._on_it(obj)
        point = start + across_ * obj.Across.Value + up * obj.Up.Value
        if not obj.DropOnto:
            return [point]
        target = resolve_linksub(obj.DropOnto)
        normal = across_.cross(up)
        reach = target.BoundBox.DiagonalLength + (
            target.BoundBox.Center - point).Length + 1.0
        line = Part.makeLine(point - normal * reach, point + normal * reach)
        hits = [v.Point for v in target.section(line).Vertexes] or [
            pair[0] for pair in target.distToShape(line)[1]
            if (pair[0] - pair[1]).Length < 1e-7]
        if not hits:
            raise wrong("DropOnto", "the surface is not above or below the "
                        "point")
        hit = min(hits, key=lambda h: (h - point).Length)
        self.finding = Words(
            "Dropped by {}",
            length_text((hit - point).Length))
        return [hit]

    def _on_surface(self, obj):
        face = resolve_linksub(obj.Support)
        if face.ShapeType != "Face":
            if len(face.Faces) != 1:
                raise wrong("Support", "pick one face")
            face = face.Faces[0]
        surface = face.Surface
        if not obj.RefPoint:
            low, high = np.array(face.ParameterRange).reshape(2, 2).T
            at = low + (high - low) * np.clip(
                (obj.PositionU, obj.PositionV), 0, 100) / 100
            point = surface.value(*at)
            if face.distToShape(Part.Vertex(point))[0] > 1e-5:
                self.report(obj, GenSurfError(
                    "point-off-face", "the surface is trimmed off at this "
                    "place", ("PositionU", "PositionV"), severity=WARNING))
            return [point]
        start = point_of(obj, "RefPoint")
        length = obj.Length.getValueAs("mm").Value
        if self.algo_version(obj) < 3 and not length:
            return [surface.value(*surface.parameter(start))]
        far, pairs, _info = face.distToShape(Part.Vertex(start))
        foot = pairs[0][0]
        if far > _ON:
            self.finding = Words(
                "The picked point is {} away from the surface",
                length_text(far))
        if not length:
            return [foot]
        return [across(face, foot, unit(direction_from_link(
            obj.DirectionRef)), length)]

    def _center(self, obj):
        shape = resolve_linksub(obj.Element or obj.Curve)
        prop = "Element" if obj.Element else "Curve"
        items = shape.Faces or shape.Edges
        if len(items) == 1 or shape.ShapeType == "Wire":
            found = _middle(items[0])
            if found is not None and all(
                    (_middle(i) or App.Vector(1e9, 0, 0)).isEqual(
                        found, 1e-6) for i in items[1:]):
                return [found]
        raise wrong(prop, "this has no center: pick a circle, an ellipse, a "
                    "sphere or a ring, or take Centroid")

    def _centroid(self, obj):
        shape = resolve_linksub(obj.Element)
        for parts, size, what in (
                (shape.Solids, "Volume", "volume"),
                (shape.Faces, "Area", "surface"),
                (shape.Edges, "Length", "length")):
            if parts:
                weights = [getattr(p, size) for p in parts]
                total = sum(weights)
                if total < 1e-12:
                    break
                middle = sum((p.CenterOfMass * w for p, w in zip(
                    parts, weights)), App.Vector()) / total
                self.finding = Words("Of its {}", what)
                return [middle]
        raise wrong("Element", "this is only a point")

    def _parallel(self, obj):
        wire = curve_wires(resolve_linksub(obj.Curve))[0]
        direction = unit(direction_from_link(obj.DirectionRef))
        if obj.SeenOn:
            plane = plane_from_link(obj.SeenOn)
            if plane is None:
                raise wrong("SeenOn", "not a flat face or a plane")
            normal = unit(plane[1])
        else:
            plane = wire.findPlane(1e-5 * max(wire.Length, 1e-3))
            if plane is None:
                raise wrong("SeenOn", "the curve is not flat: pick the plane "
                            "to look at it on")
            normal = unit(plane.Axis)
            if all(isinstance(e.Curve, Part.Line) for e in wire.Edges):
                normal = None   # straight, or only corners
        if normal is not None:
            direction = direction - normal * direction.dot(normal)
            if direction.Length < 1e-6:
                raise wrong("DirectionRef", "the direction is square to the "
                            "plane of the curve")
        course = Course(wire)
        places, straight = ([], [0]) if normal is None else \
            course.parallel(unit(direction), normal)
        if not places:
            raise GenSurfError(
                "nowhere-parallel", "the curve has only straight pieces"
                if normal is None else "a straight piece runs along it all "
                "the way" if straight else
                "the curve runs nowhere along this direction",
                ("DirectionRef",))
        self.finding = Words(
            "{} places",
            len(places)) if len(places) > 1 else ""
        if straight:
            self.finding = joined("\n", filter(None, (
                self.finding, "Straight pieces that run along it are left "
                "out")))
        return [course.point(at) for at in places]

    def _between(self, obj):
        first, last = point_of(obj, "RefPoint"), point_of(obj, "Point2")
        count = few_enough(max(int(obj.Points), 1))
        shares = [k / (count + 1) for k in range(1, count + 1)] \
            if count > 1 else [obj.Ratio]
        if not obj.Curve:
            self.finding = Words(
                "They are {} apart",
                length_text((last - first).Length))
            return [first * (1 - r) + last * r for r in shares]
        course = Course(curve_wires(resolve_linksub(obj.Curve))[0])
        ends = []
        for prop, point in (("RefPoint", first), ("Point2", last)):
            at, far = course.nearest(point)
            if far > _ON:
                raise wrong(prop, Words(
                    "the point is {} away from the curve",
                    length_text(far)))
            ends.append(at)
        if not all(0 <= r <= 1 for r in shares):
            raise GenSurfError("ratio-outside", "along a curve the ratio is "
                               "from 0 to 1", ("Ratio",))
        return [course.point(course.between(*ends, r, obj.OtherWay))
                for r in shares]


def _on_a_chord(wire, ratio):
    """Version 1: a point on the chord between two samples, up to a few
    hundredths of a millimetre off a long curve."""
    pts = wire.discretize(Number=200)
    acc = [0.0]
    for a, b in zip(pts, pts[1:]):
        acc.append(acc[-1] + (b - a).Length)
    target = acc[-1] * ratio
    for i in range(1, len(acc)):
        if acc[i] >= target:
            span = acc[i] - acc[i - 1] or 1.0
            w = (target - acc[i - 1]) / span
            return pts[i - 1] * (1 - w) + pts[i] * w
    return pts[-1]


def _middle(item):
    """The center of a round edge or face, or None."""
    if item.ShapeType == "Face":
        surface = item.Surface
        return App.Vector(surface.Center) if isinstance(
            surface, (Part.Sphere, Part.Toroid)) else None
    curve = item.Curve
    if isinstance(curve, (Part.Circle, Part.Ellipse)):
        return App.Vector(curve.Location)
    if isinstance(curve, Part.Line):
        return None
    points = [item.valueAt(u) for u in np.linspace(
        item.FirstParameter, item.LastParameter, 12)[:-1]]
    try:   # a spline may be a circle, too
        circle = Part.Circle(points[0], points[4], points[8])
    except KERNEL_ERRORS:
        return None
    axis = array(circle.Axis)
    for p in points:
        out = array(p - circle.Location)
        if abs(np.linalg.norm(out) - circle.Radius) > \
                _ROUND * circle.Radius or abs(out @ axis) > \
                _ROUND * circle.Radius:
            return None
    return App.Vector(circle.Location)


_GUESSES = (   # what was selected, the definition, and where it goes
    ({"Point": 1}, "Coordinates", {"Point": ("RefPoint",)}),
    ({"Axes": 1}, "Coordinates", {"Axes": ("Axes",)}),
    ({"Point": 2}, "Between", {"Point": ("RefPoint", "Point2")}),
    ({"Point": 2, "Curve": 1}, "Between", {
        "Point": ("RefPoint", "Point2"), "Curve": ("Curve",)}),
    ({"Point": 2, "Round": 1}, "Between", {
        "Point": ("RefPoint", "Point2"), "Round": ("Curve",)}),
    ({"Curve": 1}, "On curve", {"Curve": ("Curve",)}),
    ({"Line": 1}, "On curve", {"Line": ("Curve",)}),
    ({"Curve": 1, "Point": 1}, "On curve", {
        "Curve": ("Curve",), "Point": ("RefPoint",)}),
    ({"Line": 1, "Point": 1}, "On curve", {
        "Line": ("Curve",), "Point": ("RefPoint",)}),
    ({"Round": 1, "Point": 1}, "On curve", {
        "Round": ("Curve",), "Point": ("RefPoint",)}),
    ({"Curve": 1, "Line": 1}, "Parallel", {
        "Curve": ("Curve",), "Line": ("DirectionRef",)}),
    ({"Round": 1, "Line": 1}, "Parallel", {
        "Round": ("Curve",), "Line": ("DirectionRef",)}),
    ({"Round": 1}, "Center", {"Round": ("Element",)}),
    ({"Ball": 1}, "Center", {"Ball": ("Element",)}),
    ({"Plane": 1}, "On plane", {"Plane": ("Support",)}),
    ({"Plane": 1, "Point": 1}, "On plane", {
        "Plane": ("Support",), "Point": ("RefPoint",)}),
    ({"Surface": 1}, "On surface", {"Surface": ("Support",)}),
    ({"Surface": 1, "Point": 1}, "On surface", {
        "Surface": ("Support",), "Point": ("RefPoint",)}),
    ({"Body": 1}, "Centroid", {"Body": ("Element",)}),
)


def _kind(source, sub):
    """What a pick is, for _GUESSES."""
    if datum(source):
        return datum(source)
    shape = shape_of(source, sub)
    if len(shape.Faces) == 1:
        surface = shape.Faces[0].Surface
        return "Plane" if isinstance(surface, Part.Plane) else "Ball" \
            if isinstance(surface, (Part.Sphere, Part.Toroid)) else "Surface"
    if shape.Faces:
        return "Body"
    if len(shape.Edges) == 1:
        curve = shape.Edges[0].Curve
        return "Line" if isinstance(curve, Part.Line) else "Round" \
            if isinstance(curve, (Part.Circle, Part.Ellipse)) else "Curve"
    if shape.Edges:
        return "Curve"
    return "Point" if len(shape.Vertexes) == 1 else ""


def make_point(doc, name="Point"):
    return make_feature(doc, Point, name)


register(Point, make_point)
