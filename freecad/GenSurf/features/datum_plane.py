"""Plane — a datum plane, defined in one of twelve ways (PlaneType).

From a plane: Offset (at a distance), Parallel (through a point), At an
Angle (about a line), Midway (between two planes).
Through: Three Points, Two Lines, Point and Line, Flat Curve (the plane a
curve lies in), Best Fit (closest to any number of points and curves).
On something: Across a Curve, Tangent (to a surface).
Equation: a x + b y + c z = d.

Datum planes are endless: what depends on one reads the plane, not its
border. The face that the object holds is for FreeCAD's own tools; on the
screen a plane is always as large (ui.plane_view).

Planes gives several at once: one offset or angle after the other, or
shared out evenly between two planes or along a curve.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   KERNEL_ERRORS, axis_from_link, curve_wires, make_feature,
                   plane_from_link, resolve_linksub, resolve_linksublist)
from .loft_sections import Section
from .moves import angle_text, axes_of, length_text, point_of, unit, wrong
from .picks import datum, place_of, shape_of
from .registry import register

_NEEDS = {   # definition: (what it needs, what it can use)
    "Offset": (("Support",), ("Offset", "Planes")),
    "Parallel": (("Support", "Point"), ()),
    "At an Angle": (("Support", "Line"), ("Angle", "Planes")),
    "Midway": (("Support", "Support2"), ("Opposite", "Planes")),
    "Three Points": (("Point", "Point2", "Point3"), ()),
    "Two Lines": (("Line", "Line2"), ()),
    "Point and Line": (("Line", "Point"), ()),
    "Flat Curve": (("Curve",), ()),
    "Best Fit": (("Points",), ()),
    "Across a Curve": (("Curve",), ("Point", "Ratio", "Planes")),
    "Tangent": (("Surface",), ("Point", "Support", "Opposite")),
    "Equation": ((), (
        "EquationA", "EquationB", "EquationC", "EquationD", "Point", "Axes")),
}
# FreeCAD takes a property called A or C for a unit, hence EquationA
_ALWAYS = {"PlaneType", "Reverse"}   # Size: in the property editor
_FLAT = 1e-5      # of its length: how far a flat curve may leave its plane
_ALONG = 1e-9     # sine of an angle that counts as none


class DatumPlane(GSFeature):
    TYPE_ID = "GenSurf::DatumPlane"
    ALGO_VERSION = 2  # 2: a face of a solid is left on its outer side
    VIEW = "plane"
    FIRST = ("PlaneType",)
    INPUT_SLOTS = (
        ("Support", "Plane or flat face", ("Face",), False),
        ("Support2", "Second plane or flat face", ("Face",), False),
        ("Surface", "Surface to touch", ("Face",), False),
        ("Line", "Line or axis", ("Edge",), False),
        ("Line2", "Second line or axis", ("Edge",), False),
        ("Curve", "Curve", ("Edge", "Wire"), False),
        ("Point", "Point", ("Vertex",), False),
        ("Point2", "Second point", ("Vertex",), False),
        ("Point3", "Third point", ("Vertex",), False),
        ("Points", "Points and curves", ("Vertex", "Edge", "Wire"), False,
         True),
        ("Axes", "Coordinate system (else that of the document)", (), True),
    )
    ENUMS = {"PlaneType": tuple(_NEEDS)}
    LABELS = {"PlaneType": "Type", "Ratio": "Ratio (0 to 1)",
              "EquationA": "a", "EquationB": "b", "EquationC": "c",
              "EquationD": "d", "Opposite": "Other way round"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "PlaneType", "Plane",
         "How the plane is defined", None),
        ("App::PropertyLinkSub", "Support", "Plane",
         "Flat face or datum plane to start from; for Tangent, the plane "
         "that the new one is parallel to", None),
        ("App::PropertyLinkSub", "Support2", "Plane",
         "The other flat face or datum plane", None),
        ("App::PropertyLinkSub", "Surface", "Plane",
         "The surface that the plane touches", None),
        ("App::PropertyLinkSub", "Line", "Plane",
         "Straight edge or datum axis in the plane", None),
        ("App::PropertyLinkSub", "Line2", "Plane",
         "The other straight edge or datum axis", None),
        ("App::PropertyLinkSub", "Curve", "Plane",
         "The curve that the plane holds, or stands across", None),
        ("App::PropertyLinkSub", "Point", "Plane",
         "A point of the plane", None),
        ("App::PropertyLinkSub", "Point2", "Plane",
         "The second point", None),
        ("App::PropertyLinkSub", "Point3", "Plane",
         "The third point", None),
        ("App::PropertyLinkSubList", "Points", "Plane",
         "Three points or more, or curves, that the plane comes as close to "
         "as it can", None),
        ("App::PropertyLinkSub", "Axes", "Plane",
         "The coordinate system that x, y and z are measured in", None),
        ("App::PropertyDistance", "Offset", "Plane",
         "Distance from the plane, along its normal", "0 mm"),
        ("App::PropertyAngle", "Angle", "Plane",
         "Angle to the plane, turning about the line", "90 deg"),
        ("App::PropertyFloat", "Ratio", "Plane",
         "Where on the curve, without a point: 0 is its start, 1 its end",
         0.5),
        ("App::PropertyFloat", "EquationA", "Plane",
         "a in a x + b y + c z = d", 0.0),
        ("App::PropertyFloat", "EquationB", "Plane",
         "b in a x + b y + c z = d", 0.0),
        ("App::PropertyFloat", "EquationC", "Plane",
         "c in a x + b y + c z = d", 1.0),
        ("App::PropertyFloat", "EquationD", "Plane",
         "d in a x + b y + c z = d, in mm; a point sets it instead", 0.0),
        ("App::PropertyInteger", "Planes", "Plane",
         "How many. Offset and At an Angle: each a step further. Midway and "
         "Across a Curve: shared out evenly", 1),
        ("App::PropertyBool", "Opposite", "Plane",
         "The other of the two planes that fit", False),
        ("App::PropertyBool", "Reverse", "Plane",
         "Offset: to the other side. Else: the same plane, facing the other "
         "way", False),
        ("App::PropertyLength", "Size", "Display",
         "Of the face that FreeCAD's own tools work with, from the middle to "
         "a side. On the screen a plane is always as large", "50 mm"),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        needs = _NEEDS[obj.PlaneType][0]
        if obj.PlaneType == "Tangent" and not obj.Support:
            needs += ("Point",)
        return needs

    def called(self, obj, prop):
        """What an input is called in this definition."""
        if prop == "Point" and prop in _NEEDS[obj.PlaneType][1]:
            return {"Across a Curve": "Point (else the ratio below)",
                    "Equation": "Point (else the number d)"}.get(
                        obj.PlaneType)
        return None

    def unused(self, obj):
        needs, may = _NEEDS[obj.PlaneType]
        names = {spec[1] for spec in self.PROPERTIES} - _ALWAYS - set(needs) \
            - set(may)
        if obj.PlaneType == "Tangent" and (obj.Point or obj.Support):
            names.add("Support" if obj.Point else "Point")
        if obj.PlaneType == "Across a Curve":
            if obj.Planes > 1:
                names |= {"Point", "Ratio"}
            elif obj.Point:
                names |= {"Ratio", "Planes"}
        if obj.PlaneType == "Equation" and obj.Point:
            names.add("EquationD")
        return names

    # -- what was selected before the tool was started ---------------------

    def adopt(self, obj, picks):
        """Choose the definition that fits [(object, sub-element)], and
        fill it in. Nothing where none does."""
        kinds = {}
        for source, sub in picks:
            kind = _kind(source, sub)
            kinds.setdefault(kind, []).append((source, [sub] if sub else []))
        counts = {kind: len(links) for kind, links in kinds.items()}
        points = counts.get("Point", 0)
        if set(counts) <= {"Point", "Line", "Curve"} and (
                points > 3 or sum(counts.values()) > 2 and len(counts) > 1):
            obj.PlaneType = "Best Fit"
            obj.Points = [(s, subs or [""]) for links in kinds.values()
                          for s, subs in links]
            return
        for known, (name, slots) in _GUESSES:
            if counts != known:
                continue
            if name == "Flat Curve" and not _is_flat(
                    curve_wires(resolve_linksub(kinds["Curve"][0]))[0]):
                name = "Across a Curve"
            obj.PlaneType = name
            for kind, props in slots.items():
                for prop, link in zip(props, kinds[kind]):
                    setattr(obj, prop, link)
            return

    # -- geometry ----------------------------------------------------------

    def build(self, obj):
        self.finding = ""
        count = max(int(obj.Planes), 1) \
            if "Planes" not in self.unused(obj) else 1
        planes = getattr(self, "_" + obj.PlaneType.lower().replace(" ", "_"))(
            obj, count)
        size = obj.Size.getValueAs("mm").Value
        turned = obj.Reverse and obj.PlaneType != "Offset"
        faces = [_patch(centre, -normal if turned else normal, size, way)
                 for centre, normal, way in planes]
        return faces[0] if len(faces) == 1 else Part.makeCompound(faces)

    def _base(self, obj, prop="Support"):
        """(a point of the plane, its normal, the middle of what is seen)
        of a picked plane: a flat face, an object with only one, or a datum
        plane, which has no shape but a Placement."""
        link = getattr(obj, prop)
        linked = link[0]
        if datum(linked) == "Plane":
            place = place_of(linked)
            normal = place.Rotation.multVec(App.Vector(0, 0, 1))
            return place.Base, normal, place.Base
        plane = plane_from_link(link)
        if plane is None:
            raise GSFeatureError(Words(
                "{} is not a flat face or a datum plane: pick one",
                linked.Label))
        shape = resolve_linksub(link)
        face = shape if shape.ShapeType == "Face" else shape.Faces[0]
        normal = plane[1]
        if prop == "Support" and self.algo_version(obj) < 2:
            normal = face.Surface.Axis
        return plane[0], normal, face.CenterOfMass

    def _offset(self, obj, count):
        position, normal, middle = self._base(obj)
        offset = obj.Offset.getValueAs("mm").Value
        if obj.Reverse:
            offset = -offset
        foot = middle - normal * (middle - position).dot(normal)
        return [(foot + normal * (offset * k), normal, None)
                for k in range(1, count + 1)]

    def _parallel(self, obj, _count):
        return [(point_of(obj, "Point"), self._base(obj)[1], None)]

    def _at_an_angle(self, obj, count):
        """Planes through the line. Where it is not parallel to the plane,
        the angle between the two planes is still the one asked for."""
        position, normal, middle = self._base(obj)
        start, way, _middle = _line(obj, "Line")
        slope = normal - way * normal.dot(way)
        if slope.Length < 1e-6:
            raise wrong("Line", "the line is square to the plane, and so is "
                        "every plane through it")
        least, slope = slope.Length, unit(slope)
        centre = start + way * (middle - start).dot(way)
        out = []
        for k in range(1, count + 1):
            angle = obj.Angle.getValueAs("deg").Value * k
            share = math.cos(math.radians(angle)) / least
            if abs(share) > 1.0 + 1e-9:
                raise GenSurfError(
                    "out-of-reach", Words(
                        "the line leaves the plane at {}, and no plane "
                        "through it is closer to it than that",
                        angle_text(math.degrees(math.acos(least)))),
                    ("Angle", "Line"))
            turn = math.copysign(math.acos(max(-1.0, min(1.0, share))),
                                 math.sin(math.radians(angle)))
            out.append((centre, App.Rotation(way, math.degrees(turn)).multVec(
                slope), way))
        return out

    def _midway(self, obj, count):
        one, other = self._base(obj), self._base(obj, "Support2")
        first, second = unit(one[1]), unit(other[1])
        line = first.cross(second)
        centre = (one[2] + other[2]) * 0.5
        if line.Length < 1e-7:
            apart = (other[0] - one[0]).dot(first)
            if abs(apart) < 1e-7:
                raise GenSurfError("planes-alike", "both are the same plane",
                                   ("Support", "Support2"))
            self.finding = Words("They are {} apart", length_text(abs(apart)))
            foot = centre - first * (centre - one[0]).dot(first)
            return [(foot + first * (apart * k / (count + 1)), first, None)
                    for k in range(1, count + 1)]
        way = unit(line)
        # a point that both planes hold, near the middle
        sine = line.dot(line)
        rows = (one[0].dot(first), other[0].dot(second))
        meet = second.cross(line) * (rows[0] / sine) + line.cross(first) * (
            rows[1] / sine)
        meet += way * (centre - meet).dot(way)
        # the sides of the two planes that are seen, from there
        sides = []
        for normal, middle in ((first, one[2]), (second, other[2])):
            side = way.cross(normal)
            height = (middle - meet).dot(side)
            sides.append((side * (-1.0 if height < 0 else 1.0),
                          abs(height) < 1e-7))
        (a, a_open), (b, b_open) = sides
        if (a_open or b_open) and a.dot(b) < -1e-9:
            b = b.negative()   # seen on both sides: the smaller angle
        if obj.Opposite:
            b = b.negative()
        full = math.atan2(way.dot(a.cross(b)), a.dot(b))
        self.finding = Words(
            "They meet at {}",
            angle_text(math.degrees(abs(full))))
        out = []
        for k in range(1, count + 1):
            turn = App.Rotation(way, math.degrees(full) * k / (count + 1))
            out.append((meet, turn.multVec(first), way))
        return out

    def _three_points(self, obj, _count):
        names = ("Point", "Point2", "Point3")
        a, b, c = (point_of(obj, name) for name in names)
        normal = (b - a).cross(c - a)
        if normal.Length <= 1e-9 * max((b - a).Length, (c - a).Length) ** 2:
            raise GenSurfError("points-in-line", "the three points are in "
                               "one line, so the plane is open", names)
        return [((a + b + c) / 3.0, unit(normal), b - a)]

    def _two_lines(self, obj, _count):
        a, one, mid_a = _line(obj, "Line")
        b, other, mid_b = _line(obj, "Line2")
        between = b - a
        normal = one.cross(other)
        if normal.Length < 1e-7:   # parallel
            normal = one.cross(between)
            if normal.Length < 1e-7 * max(between.Length, 1.0):
                raise GenSurfError("lines-alike", "both are the same line, "
                                   "so the plane is open", ("Line", "Line2"))
        normal = unit(normal)
        apart = abs(between.dot(normal))
        if apart > 1e-6:
            self.report(obj, GenSurfError(
                "lines-apart", Words(
                    "the lines pass each other at {}: the plane holds the "
                    "first one and is parallel to the second",
                    length_text(apart)), ("Line2",), severity=WARNING))
        middle = (mid_a + mid_b) * 0.5
        return [(middle - normal * (middle - a).dot(normal), normal, one)]

    def _point_and_line(self, obj, _count):
        start, way, middle = _line(obj, "Line")
        point = point_of(obj, "Point")
        normal = way.cross(point - start)
        if normal.Length < 1e-7 * max((point - start).Length, 1.0):
            raise GenSurfError("points-in-line", "the point is on the line, "
                               "so the plane is open", ("Point", "Line"))
        return [((middle + point) * 0.5, unit(normal), way)]

    def _flat_curve(self, obj, _count):
        wire = self._wire(obj)
        points = _sampled(wire)
        centre, normal, far, round_ = _fitted(points)
        if not round_:
            raise GenSurfError("points-in-line", "the curve is straight, so "
                               "the plane is open", ("Curve",))
        if far > _FLAT * wire.Length:
            raise GenSurfError(
                "curve-not-flat", Words(
                    "the curve leaves its plane by up to {}; Best Fit gives "
                    "the closest plane",
                    length_text(far)),
                ("Curve",))
        plane = wire.findPlane(2 * _FLAT * wire.Length)
        if plane is not None:
            exact = App.Vector(plane.Axis)
            centre = centre - exact * (centre - plane.Position).dot(exact)
            normal = exact if exact.dot(normal) > 0 else exact.negative()
        return [(centre, normal, None)]

    def _best_fit(self, obj, _count):
        points = []
        for shape in resolve_linksublist(obj.Points):
            if shape.Edges:
                points += [p for wire in curve_wires(shape)
                           for p in _sampled(wire)]
            else:
                points += [v.Point for v in shape.Vertexes]
        if len(points) < 3:
            raise GenSurfError("input-missing", "three points are needed, or "
                               "a curve", ("Points",))
        centre, normal, far, round_ = _fitted(points)
        if not round_:
            raise GenSurfError("points-in-line", "all of it is in one line, "
                               "so the plane is open", ("Points",))
        self.finding = Words(
            "The farthest point is {} away",
            length_text(far)) \
            if far > 1e-7 else "Everything lies in the plane"
        return [(centre, normal, None)]

    def _wire(self, obj):
        """The picked curve. A straight piece of a curve stands for the
        whole of it in Flat Curve."""
        linked, subs = obj.Curve
        shape = resolve_linksub(obj.Curve)
        if obj.PlaneType == "Flat Curve" and subs and len(
                shape.Edges) == 1 and isinstance(
                    shape.Edges[0].Curve, Part.Line):
            whole = shape_of(linked)
            if not whole.Faces:
                shape = whole
        return curve_wires(shape)[0]

    def _across_a_curve(self, obj, count):
        wire = self._wire(obj)
        section = Section.from_wire(wire)
        if count > 1:
            steps = count if wire.isClosed() else count - 1
            places = [k / steps for k in range(count)]
        elif obj.Point:
            point = point_of(obj, "Point")
            _far, _pairs, info = wire.distToShape(Part.Vertex(point))
            foot = _pairs[0][0]
            edge = min(wire.Edges, key=lambda e: e.distToShape(
                Part.Vertex(foot))[0])
            try:
                way = edge.tangentAt(edge.Curve.parameter(foot))
            except KERNEL_ERRORS:
                raise wrong("Point", "the curve has no direction there")
            return [(point, unit(way), None)]
        else:
            places = [min(max(obj.Ratio, 0.0), 1.0)]
        return [(section.point_at(x), unit(section.tangent_at(x)), None)
                for x in places]

    def _tangent(self, obj, _count):
        face = resolve_linksub(obj.Surface)
        if face.ShapeType != "Face":
            if len(face.Faces) != 1:
                raise wrong("Surface", "pick one face")
            face = face.Faces[0]
        surface = face.Surface
        if obj.Point:
            return [self._touch(obj, face, surface)]
        normal = unit(self._base(obj)[1])
        if obj.Opposite:
            normal = normal.negative()
        if isinstance(surface, Part.Cylinder):
            if abs(normal.dot(unit(surface.Axis))) > 1e-6:
                raise wrong("Support", "no plane parallel to this one "
                            "touches the cylinder along a line: pick one "
                            "that its axis is parallel to, or a point")
            middle, axis = face.CenterOfMass, unit(surface.Axis)
            centre = surface.Center + axis * (
                middle - surface.Center).dot(axis)
            return [(centre + normal * surface.Radius, normal, axis)]
        if isinstance(surface, Part.Sphere):
            return [(surface.Center + normal * surface.Radius, normal, None)]
        raise wrong("Support", "only for a cylinder or a sphere: pick a "
                    "point on the surface instead")

    def _touch(self, obj, face, surface):
        """Through the point, where that is beside a cylinder or a cone; at
        the closest point of the surface otherwise."""
        point = point_of(obj, "Point")
        sides = {Part.Cylinder: _beside_cylinder, Part.Cone: _beside_cone}
        beside = sides.get(type(surface))
        found = beside(surface, point, obj.Opposite) if beside else None
        if found:
            return found
        far, pairs, _info = face.distToShape(Part.Vertex(point))
        foot = pairs[0][0]
        try:
            normal = face.normalAt(*surface.parameter(foot))
        except KERNEL_ERRORS:
            raise wrong("Point", "the surface has no direction there")
        if far > 1e-6:
            self.finding = Words(
                "Touches the surface where it is closest to the point, {} "
                "away",
                length_text(far))
        return foot, unit(normal), None

    def _equation(self, obj, _count):
        place = axes_of(obj, "Axes")
        normal = App.Vector(obj.EquationA, obj.EquationB, obj.EquationC)
        size = normal.Length
        if size < 1e-12:
            raise GenSurfError("direction-null", "a, b and c are all zero",
                               ("EquationA", "EquationB", "EquationC"))
        if obj.Point:
            point = point_of(obj, "Point")
            own = place.inverse().multVec(point)
            self.finding = f"d = {normal.dot(own):.6g}"
            centre = point
        else:
            centre = place.multVec(normal * (obj.EquationD / size ** 2))
        return [(centre, place.Rotation.multVec(unit(normal)), None)]


_GUESSES = (   # what was selected, the definition, and where it goes
    ({"Plane": 1}, ("Offset", {"Plane": ("Support",)})),
    ({"Plane": 2}, ("Midway", {"Plane": ("Support", "Support2")})),
    ({"Plane": 1, "Point": 1}, ("Parallel", {
        "Plane": ("Support",), "Point": ("Point",)})),
    ({"Plane": 1, "Line": 1}, ("At an Angle", {
        "Plane": ("Support",), "Line": ("Line",)})),
    ({"Plane": 1, "Surface": 1}, ("Tangent", {
        "Plane": ("Support",), "Surface": ("Surface",)})),
    ({"Point": 3}, ("Three Points", {
        "Point": ("Point", "Point2", "Point3")})),
    ({"Line": 2}, ("Two Lines", {"Line": ("Line", "Line2")})),
    ({"Line": 1, "Point": 1}, ("Point and Line", {
        "Line": ("Line",), "Point": ("Point",)})),
    ({"Line": 1}, ("Across a Curve", {"Line": ("Curve",)})),
    ({"Curve": 1}, ("Flat Curve", {"Curve": ("Curve",)})),
    ({"Curve": 1, "Point": 1}, ("Across a Curve", {
        "Curve": ("Curve",), "Point": ("Point",)})),
    ({"Surface": 1}, ("Tangent", {"Surface": ("Surface",)})),
    ({"Surface": 1, "Point": 1}, ("Tangent", {
        "Surface": ("Surface",), "Point": ("Point",)})),
)


def _kind(source, sub):
    """"Point", "Line", "Curve", "Plane", "Surface" or ""."""
    if datum(source):
        return datum(source)
    shape = shape_of(source, sub)
    if len(shape.Faces) == 1:
        return "Plane" if isinstance(shape.Faces[0].Surface, Part.Plane) \
            else "Surface"
    if shape.Faces:
        return ""
    if len(shape.Edges) == 1 and isinstance(shape.Edges[0].Curve, Part.Line):
        return "Line"
    if shape.Edges:
        return "Curve"
    return "Point" if len(shape.Vertexes) == 1 else ""


def _patch(centre, normal, size, way=None):
    """The square that is shown, with a side along way."""
    plane = Part.Plane(centre, normal)
    if way is not None:
        x = way - normal * way.dot(normal)
        if x.Length > _ALONG:
            x = unit(x)
            plane = Part.Plane(centre, centre + x, centre + normal.cross(x))
    return plane.toShape(-size, size, -size, size)


def _line(obj, prop):
    """(a point of a picked line, its direction, the middle of it)"""
    link = getattr(obj, prop)
    start, way = axis_from_link(link)
    start = App.Vector(start)
    middle = start
    if not datum(link[0]):
        ends = [v.Point for v in resolve_linksub(link).Vertexes]
        if len(ends) == 2:
            middle = (ends[0] + ends[1]) * 0.5
    return start, unit(way), middle


def _sampled(wire):
    """Points along a wire that show its shape, in order."""
    points = []
    for edge in wire.OrderedEdges:
        straight = isinstance(edge.Curve, Part.Line)
        new = edge.discretize(Number=3 if straight else 50)
        if edge.Orientation == "Reversed":
            new.reverse()
        points += new
    return points


def _fitted(points):
    """(middle, normal, distance of the farthest point, is there only one
    such plane?) of the plane closest to all points. It faces the side from
    which they run anticlockwise; if that is open, along the axis of the
    document that is nearest to it."""
    cloud = np.array([tuple(p) for p in points])
    middle = cloud.mean(axis=0)
    cloud = cloud - middle
    _u, sizes, axes = np.linalg.svd(cloud, full_matrices=False)
    normal = axes[2]
    turning = np.cross(cloud, np.roll(cloud, -1, axis=0)).sum(axis=0) @ normal
    if abs(turning) < 1e-6 * sizes[0] * sizes[1]:
        turning = normal[np.abs(normal).argmax()]
    if turning < 0:
        normal = -normal
    return App.Vector(*middle), App.Vector(*normal), float(
        np.abs(cloud @ normal).max()), bool(sizes[1] > 1e-7 * sizes[0])


def _is_flat(wire):
    _middle, _normal, far, round_ = _fitted(_sampled(wire))
    return round_ and far <= _FLAT * wire.Length


def _beside_cylinder(surface, point, opposite):
    axis = unit(surface.Axis)
    arm = point - surface.Center
    height = axis * arm.dot(axis)
    return _beside(surface.Center + height, axis, arm - height,
                   surface.Radius, 0.0, opposite)


def _beside_cone(surface, point, opposite):
    axis = unit(surface.Axis)
    slope = surface.SemiAngle
    if slope < 0:
        axis, slope = axis.negative(), -slope
    arm = point - surface.Apex
    height = arm.dot(axis)
    radius = height * math.tan(slope)   # of the cone, beside the point
    return _beside(surface.Apex + axis * height, axis, arm - axis * height,
                   radius, slope, opposite)


def _beside(centre, axis, arm, radius, slope, opposite):
    """The plane through a point beside a cylinder or a cone that touches
    it, one of two; None for a point inside. arm: from the axis to the
    point."""
    far = arm.Length
    if far < abs(radius) * (1.0 - 1e-9) or far < 1e-12:
        return None
    turn = math.acos(max(-1.0, min(1.0, radius / far)))
    out = App.Rotation(axis, math.degrees(turn) * (
        -1.0 if opposite else 1.0)).multVec(unit(arm))
    normal = out * math.cos(slope) - axis * math.sin(slope)
    return centre + out * radius, unit(normal), axis


def make_datum_plane(doc, name="Plane"):
    return make_feature(doc, DatumPlane, name)


register(DatumPlane, make_datum_plane)
