"""The definitions of a datum plane."""

import math

import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_datum_plane

V = App.Vector


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _point(doc, *at):
    return _add(doc, Part.Vertex(*at)), ["Vertex1"]


def _line(doc, start, end):
    return _add(doc, Part.makeLine(V(*start), V(*end))), ["Edge1"]


def _flat(doc, at=(0, 0, 0), normal=(0, 0, 1), size=20):
    """A square with its middle at a place."""
    face = Part.Plane(V(*at), V(*normal)).toShape(-size, size, -size, size)
    return _add(doc, face), ["Face1"]


def _plane(doc, kind, **options):
    plane = make_datum_plane(doc)
    plane.PlaneType = kind
    for name, value in options.items():
        setattr(plane, name, value)
    doc.recompute()
    return plane


def _holds(plane, *points, face=0):
    surface = plane.Shape.Faces[face].Surface
    return all(abs((V(*p) - surface.Position).dot(surface.Axis)) < 1e-9
               for p in points)


def _faces(plane, way, face=0):
    axis = plane.Shape.Faces[face].Surface.Axis
    return (axis - V(*way).normalize()).Length < 1e-9


def _keys(plane):
    return [issue.key for issue in plane.Proxy.issues()]


# -- from a plane -------------------------------------------------------------


def test_offset_is_outwards_from_a_solid(doc):
    box = _add(doc, Part.makeBox(10, 10, 10))
    for number in range(1, 7):
        plane = _plane(doc, "Offset", Support=(box, [f"Face{number}"]),
                       Offset=3)
        centre = plane.Shape.CenterOfMass
        assert (centre - V(5, 5, 5)).Length == pytest.approx(8)
    # a plane in a file from before keeps its place
    plane = _plane(doc, "Offset", Support=(box, ["Face1"]), Offset=3)
    plane.GenSurfAlgo = 1
    plane.touch()
    doc.recompute()
    assert plane.Shape.CenterOfMass.x == pytest.approx(
        3 * box.Shape.Face1.Surface.Axis.x)


def test_several_offsets(doc):
    plane = _plane(doc, "Offset", Support=_flat(doc), Offset=4, Planes=3)
    assert [round(f.CenterOfMass.z, 9) for f in plane.Shape.Faces] == \
        [4, 8, 12]


def test_parallel_through_a_point(doc):
    plane = _plane(doc, "Parallel", Support=_flat(doc, normal=(1, 0, 2)),
                   Point=_point(doc, 3, 4, 5))
    assert _holds(plane, (3, 4, 5)) and _faces(plane, (1, 0, 2))


def test_at_an_angle(doc):
    base, edge = _flat(doc), _line(doc, (0, 5, 0), (10, 5, 0))
    plane = _plane(doc, "At an Angle", Support=base, Line=edge)
    assert _holds(plane, (0, 5, 0), (10, 5, 0), (0, 5, 9))   # upright
    plane.Angle = 30
    plane.Planes = 3
    doc.recompute()
    for k in range(3):
        a = math.radians(30 * (k + 1))
        assert _holds(plane, (0, 5, 0), (10, 5, 0), (
            0, 5 + math.cos(a), math.sin(a)), face=k)


def test_at_an_angle_about_a_slanted_line(doc):
    plane = _plane(doc, "At an Angle", Support=_flat(doc), Angle=60,
                   Line=_line(doc, (0, 0, 0), (10, 0, 5)))
    assert _holds(plane, (0, 0, 0), (10, 0, 5))
    axis = plane.Shape.Faces[0].Surface.Axis
    assert abs(axis.z) == pytest.approx(0.5)
    plane.Angle = 20   # the line itself climbs at 26.6 degrees
    doc.recompute()
    assert _keys(plane) == ["out-of-reach"]


def test_midway_between_parallel_planes(doc):
    plane = _plane(doc, "Midway", Support=_flat(doc),
                   Support2=_flat(doc, (4, 0, 12), (0, 0, -1)))
    assert _holds(plane, (0, 0, 6))
    plane.Planes = 3
    doc.recompute()
    assert [round(f.CenterOfMass.z, 9) for f in plane.Shape.Faces] == \
        [3, 6, 9]


def test_midway_between_faces_that_meet(doc):
    """Between the two, whatever side they face; Opposite is square to
    it."""
    box = _add(doc, Part.makeBox(10, 10, 10))
    top = [f"Face{i + 1}" for i, f in enumerate(box.Shape.Faces)
           if f.CenterOfMass.z > 9]
    right = [f"Face{i + 1}" for i, f in enumerate(box.Shape.Faces)
             if f.CenterOfMass.x > 9]
    plane = _plane(doc, "Midway", Support=(box, top), Support2=(box, right))
    assert _holds(plane, (10, 0, 10), (0, 0, 0))
    plane.Opposite = True
    doc.recompute()
    assert _holds(plane, (10, 0, 10), (9, 0, 11))
    # blunt: still between the two faces
    slope = _flat(doc, (20, 0, 5), (0.5, 0, math.sqrt(0.75)), 3)
    flat = _flat(doc, (-20, 0, 0), size=3)
    plane = _plane(doc, "Midway", Support=flat, Support2=slope, Planes=2)
    surfaces = [f.Surface for f in plane.Shape.Faces]
    sides = [[(V(*p) - s.Position).dot(s.Axis) for p in (
        (-20, 0, 0), (20, 0, 5))] for s in surfaces]
    assert all(a * b < 0 for a, b in sides)
    turns = [V(0, 0, 1), *(s.Axis for s in surfaces),
             V(0.5, 0, math.sqrt(0.75))]
    steps = [math.acos(min(1, abs(a.dot(b)))) for a, b in
             zip(turns, turns[1:])]
    assert steps == pytest.approx([steps[0]] * 3)


def test_midway_of_one_plane(doc):
    flat = _flat(doc)
    assert _keys(_plane(doc, "Midway", Support=flat, Support2=flat)) == \
        ["planes-alike"]


# -- through ------------------------------------------------------------------


def test_three_points(doc):
    points = (1, 0, 0), (0, 2, 0), (0, 0, 3)
    a, b, c = (_point(doc, *p) for p in points)
    plane = _plane(doc, "Three Points", Point=a, Point2=b, Point3=c)
    assert _holds(plane, *points) and _faces(plane, (6, 3, 2))
    plane.Reverse = True
    doc.recompute()
    assert _holds(plane, *points) and _faces(plane, (-6, -3, -2))
    plane.Point3 = _point(doc, 2, -2, 0)
    doc.recompute()
    assert _keys(plane) == ["points-in-line"]


def test_two_lines(doc):
    first = _line(doc, (0, 0, 0), (10, 0, 0))
    plane = _plane(doc, "Two Lines", Line=first,
                   Line2=_line(doc, (0, 0, 0), (0, 3, 3)))
    assert _holds(plane, (10, 0, 0), (0, 3, 3)) and not _keys(plane)
    plane.Line2 = _line(doc, (0, 5, 5), (7, 5, 5))      # parallel
    doc.recompute()
    assert _holds(plane, (10, 0, 0), (0, 5, 5)) and not _keys(plane)
    plane.Line2 = _line(doc, (0, 0, 4), (0, 10, 4))     # passes above
    doc.recompute()
    assert _holds(plane, (10, 0, 0), (0, 7, 0))
    assert _keys(plane) == ["lines-apart"]
    plane.Line2 = first
    doc.recompute()
    assert _keys(plane) == ["lines-alike"]


def test_point_and_line(doc):
    edge = _line(doc, (0, 0, 0), (10, 0, 0))
    plane = _plane(doc, "Point and Line", Line=edge,
                   Point=_point(doc, 0, 1, 1))
    assert _holds(plane, (10, 0, 0), (0, 1, 1))
    plane.Point = _point(doc, 30, 0, 0)
    doc.recompute()
    assert _keys(plane) == ["points-in-line"]


def test_flat_curve(doc):
    ring = _add(doc, Part.Wire([Part.makeCircle(5, V(1, 2, 3),
                                                V(1, 1, 1))]))
    plane = _plane(doc, "Flat Curve", Curve=(ring, ["Edge1"]))
    assert _holds(plane, (1, 2, 3)) and _faces(plane, (1, 1, 1))
    # a straight side of a sketch stands for the sketch
    frame = _add(doc, Part.makePolygon(
        [V(0, 0, 7), V(9, 0, 7), V(9, 5, 7), V(0, 0, 7)]))
    plane.Curve = (frame, ["Edge1"])
    doc.recompute()
    assert _holds(plane, (0, 0, 7)) and _faces(plane, (0, 0, 1))
    plane.Curve = _line(doc, (0, 0, 0), (1, 2, 3))
    doc.recompute()
    assert _keys(plane) == ["points-in-line"]
    plane.Curve = (_add(doc, Part.makeHelix(4, 8, 5)), ["Edge1"])
    doc.recompute()
    assert _keys(plane) == ["curve-not-flat"]


def test_best_fit(doc):
    at = (0, 0, 1), (10, 0, -1), (10, 10, 1), (0, 10, -1)
    plane = _plane(doc, "Best Fit", Points=[_point(doc, *p) for p in at])
    assert _holds(plane, (0, 0, 0)) and _faces(plane, (0, 0, 1))
    assert "1.00" in plane.Proxy.finding
    line = Part.BSplineCurve()
    line.interpolate([V(0, 0, 0), V(5, 9, 0), V(10, 0, 0), V(15, 9, 0)])
    plane.Points = [(_add(doc, line.toShape()), ["Edge1"])]
    doc.recompute()
    assert _holds(plane, (5, 9, 0), (10, 0, 0))
    plane.Points = [_point(doc, *p) for p in at[:2]]
    doc.recompute()
    assert _keys(plane) == ["input-missing"]


# -- on something -------------------------------------------------------------


def test_across_a_curve(doc):
    arc = (_add(doc, Part.makeCircle(10, V(), V(0, 0, 1), 0, 180)),
           ["Edge1"])
    plane = _plane(doc, "Across a Curve", Curve=arc)
    assert _holds(plane, (0, 10, 0)) and _faces(plane, (-1, 0, 0))
    plane.Ratio = 0.0
    doc.recompute()
    assert _holds(plane, (10, 0, 0)) and _faces(plane, (0, 1, 0))
    plane.Point = _point(doc, 0, 14, 3)   # beside the curve
    doc.recompute()
    assert _holds(plane, (0, 14, 3)) and _faces(plane, (-1, 0, 0))
    plane.Point = None
    plane.Planes = 5
    doc.recompute()
    assert len(plane.Shape.Faces) == 5
    assert all(_holds(plane, (0, 0, 0), face=k) for k in range(5))
    # not twice where a closed curve starts
    plane.Curve = (_add(doc, Part.makeCircle(10)), ["Edge1"])
    plane.Planes = 4
    doc.recompute()
    assert [tuple(round(x) for x in f.CenterOfMass) for f in
            plane.Shape.Faces] == [
                (10, 0, 0), (0, 10, 0), (-10, 0, 0), (0, -10, 0)]


def test_tangent_at_a_point(doc):
    ball = (_add(doc, Part.makeSphere(5)), ["Face1"])
    plane = _plane(doc, "Tangent", Surface=ball, Point=_point(doc, 3, 4, 0))
    assert _holds(plane, (3, 4, 0)) and _faces(plane, (3, 4, 0))
    plane.Point = _point(doc, 6, 8, 0)
    doc.recompute()
    assert _holds(plane, (3, 4, 0)) and "5.00" in plane.Proxy.finding


@pytest.mark.parametrize("shape", [Part.makeCylinder(5, 20),
                                   Part.makeCone(2, 6, 20)])
def test_tangent_from_a_point_beside(doc, shape):
    """Two planes: both hold the point and only touch the surface."""
    side = next(i for i, f in enumerate(shape.Faces)
                if not isinstance(f.Surface, Part.Plane))
    plane = _plane(doc, "Tangent", Point=_point(doc, 12, 0, 10),
                   Surface=(_add(doc, shape), [f"Face{side + 1}"]))
    found = []
    for opposite in (False, True):
        plane.Opposite = opposite
        doc.recompute()
        surface = plane.Shape.Faces[0].Surface
        found.append(surface.Axis)
        assert _holds(plane, (12, 0, 10))
        heights = [(p - surface.Position).dot(surface.Axis)
                   for p in shape.Faces[side].tessellate(0.001)[0]]
        assert max(heights) == pytest.approx(0, abs=1e-3)
        assert min(heights) < -3
    assert found[0].y * found[1].y < 0


def test_tangent_and_parallel(doc):
    rod = (_add(doc, Part.makeCylinder(5, 20)), ["Face1"])
    plane = _plane(doc, "Tangent", Surface=rod,
                   Support=_flat(doc, normal=(1, 0, 0)))
    assert _holds(plane, (5, 0, 0)) and _faces(plane, (1, 0, 0))
    plane.Opposite = True
    doc.recompute()
    assert _holds(plane, (-5, 0, 0)) and _faces(plane, (-1, 0, 0))
    plane.Support = _flat(doc)
    doc.recompute()
    assert _keys(plane) == ["pick-unfit"]


def test_equation(doc):
    plane = _plane(doc, "Equation", EquationA=1, EquationB=2,
                   EquationC=2, EquationD=18)
    assert _holds(plane, (18, 0, 0), (0, 9, 0), (0, 0, 9))
    plane.Point = _point(doc, 3, 0, 0)
    doc.recompute()
    assert _holds(plane, (3, 0, 0)) and "d = 3" in plane.Proxy.finding
    plane.EquationA = plane.EquationB = plane.EquationC = 0
    doc.recompute()
    assert _keys(plane) == ["direction-null"]


# -- what the panel shows, and what was selected before -----------------------


def test_only_what_matters_is_asked_for(doc):
    plane = make_datum_plane(doc)
    for kind in plane.getEnumerationsOfProperty("PlaneType"):
        plane.PlaneType = kind
        proxy = plane.Proxy
        assert not set(proxy.required(plane)) & proxy.unused(plane)
    plane.PlaneType = "Three Points"
    shown = {s[0] for s in plane.Proxy.INPUT_SLOTS} - \
        plane.Proxy.unused(plane)
    assert shown == {"Point", "Point2", "Point3"}


def test_the_selection_chooses_the_definition(doc):
    flat, other = _flat(doc), _flat(doc, (0, 0, 5))
    wall = _flat(doc, normal=(1, 0, 0))
    points = [_point(doc, *p) for p in (
        (1, 0, 0), (0, 2, 0), (0, 0, 3), (4, 4, 4))]
    edge = _line(doc, (0, 0, 0), (10, 2, 0))
    ring = _add(doc, Part.makeCircle(5)), ["Edge1"]
    coil = _add(doc, Part.makeHelix(4, 8, 5)), ["Edge1"]
    rod = _add(doc, Part.makeCylinder(5, 20)), ["Face1"]
    for picks, kind in (
            ([flat], "Offset"), ([flat, other], "Midway"),
            ([points[3], flat], "Parallel"), ([edge, flat], "At an Angle"),
            (points[:3], "Three Points"), (points, "Best Fit"),
            ([edge, points[1]], "Point and Line"), ([ring], "Flat Curve"),
            ([coil], "Across a Curve"), ([edge], "Across a Curve"),
            ([points[0], ring], "Across a Curve"),
            ([rod, points[3]], "Tangent"), ([rod, wall], "Tangent")):
        plane = make_datum_plane(doc)
        plane.Proxy.adopt(plane, [(o, subs[0]) for o, subs in picks])
        doc.recompute()
        assert plane.PlaneType == kind
        assert plane.Shape.Faces and not _keys(plane), kind


def test_what_follows_a_plane_reads_all_of_them(doc):
    from freecad.GenSurf.features.base import plane_from_link
    plane = _plane(doc, "Offset", Support=_flat(doc), Offset=4, Planes=3)
    assert plane_from_link((plane, ["Face2"]))[0].z == pytest.approx(8)
    assert plane_from_link((plane, [])) is None
