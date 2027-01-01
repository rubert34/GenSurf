"""Point: every definition, measured apart from the tool's own code."""

import math

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_datum_plane, make_point

V = App.Vector


def _add(doc, shape, name="Item"):
    item = doc.addObject("Part::Feature", name)
    item.Shape = shape
    return item


def _point(doc, kind, **options):
    point = make_point(doc)
    point.PointType = kind
    for name, value in options.items():
        setattr(point, name, value)
    doc.recompute()
    return point


def _at(point):
    return [v.Point for v in point.Shape.Vertexes]


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _near(a, b, within=1e-6):
    return (V(*a) - V(*b)).Length < within


def _spline(*points, closed=False):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points], PeriodicFlag=closed)
    return curve.toShape()


WAVE = ((0, 0, 0), (20, 15, 0), (45, -10, 5), (70, 5, 12), (100, 0, 0))


def _length(edge, a, b):
    """Length of an edge between two of its points, by adding up chords."""
    u, v = sorted(edge.Curve.parameter(p) for p in (a, b))
    points = np.array([tuple(edge.valueAt(x))
                       for x in np.linspace(u, v, 20001)])
    return np.linalg.norm(np.diff(points, axis=0), axis=1).sum()


# -- by coordinates -------------------------------------------------------


def test_coordinates_in_the_axes_of_a_system(doc):
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement = App.Placement(V(10, 20, 30), App.Rotation(
        V(0, 0, 1), 90))
    point = _point(doc, "Coordinates", X=5, Y=0, Z=2, Axes=(system, [""]))
    assert _near(_at(point)[0], (10, 25, 32))
    ref = _add(doc, Part.Vertex(1, 1, 1))
    point.RefPoint = (ref, ["Vertex1"])
    doc.recompute()
    assert _near(_at(point)[0], (1, 6, 3))


def test_new_axes_leave_the_point_where_it_is(doc):
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement = App.Placement(V(10, 20, 30), App.Rotation(20, 40, 60))
    point = _point(doc, "Coordinates", X=7, Y=8, Z=9)
    assert point.Proxy.picked_at(point, "Axes", system, "", (0, 0, 0))
    doc.recompute()
    assert _near(_at(point)[0], (7, 8, 9))
    assert point.X.Value != 7


# -- on a curve -----------------------------------------------------------


@pytest.mark.parametrize("other_end", [False, True])
def test_at_a_length_of_a_curve(doc, other_end):
    edge = _spline(*WAVE)
    curve = _add(doc, edge)
    point = _point(doc, "On curve", Curve=(curve, "Edge1"), Measure="Length",
                   Length=33, FromOtherEnd=other_end)
    place, = _at(point)
    end = edge.valueAt(edge.LastParameter if other_end
                       else edge.FirstParameter)
    assert _length(edge, end, place) == pytest.approx(33, abs=1e-4)
    assert edge.distToShape(Part.Vertex(place))[0] < 1e-9


def test_a_click_puts_it_on_the_curve(doc):
    curve = _add(doc, _spline(*WAVE))
    curve.Placement.Base = V(0, 0, 50)
    there = curve.Shape.Edges[0].valueAt(1.7)
    for measure in ("Ratio", "Length"):
        point = _point(doc, "On curve", Curve=(curve, "Edge1"),
                       Measure=measure)
        assert point.Proxy.picked_at(point, "Curve", curve, "Edge1",
                                     tuple(there))
        doc.recompute()
        assert _near(_at(point)[0], there, 0.02)


def test_length_from_a_point_either_way(doc):
    curve = _add(doc, Part.makePolygon([V(0, 0, 0), V(30, 0, 0),
                                        V(30, 40, 0)]))
    start = _add(doc, Part.Vertex(30, 5, 0))
    point = _point(doc, "On curve", Curve=(curve, ""), Measure="Length",
                   RefPoint=(start, ["Vertex1"]), Length=20)
    assert _near(_at(point)[0], (30, 25, 0))
    point.Length = -20
    doc.recompute()
    assert _near(_at(point)[0], (15, 0, 0))
    point.Measure, point.Ratio = "Ratio", 0.5   # of what is left
    doc.recompute()
    assert _near(_at(point)[0], (30, 22.5, 0))
    point.FromOtherEnd = True
    doc.recompute()
    assert _near(_at(point)[0], (17.5, 0, 0))


def test_several_at_even_lengths(doc):
    curve = _add(doc, Part.makeLine(V(0, 0, 0), V(100, 0, 0)))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"), Measure="Length",
                   Length=15, Points=4)
    assert [p.x for p in _at(point)] == pytest.approx([15, 30, 45, 60])
    point.Points = 0
    doc.recompute()
    assert [p.x for p in _at(point)] == pytest.approx(
        [15, 30, 45, 60, 75, 90])
    point.Points = 7
    doc.recompute()
    assert _keys(point) == ["past-the-end"]
    assert "room for 6" in point.Proxy.issues()[0].message
    point.Length, point.Points = 20, 0
    doc.recompute()
    assert [p.x for p in _at(point)] == pytest.approx([20, 40, 60, 80, 100])
    point.Measure, point.Points = "Ratio", 5
    doc.recompute()
    assert [p.x for p in _at(point)] == pytest.approx([0, 25, 50, 75, 100])


@pytest.mark.parametrize("closed", [False, True])
def test_nothing_and_far_too_many(doc, closed):
    """A length of zero is the start; zero steps and a million of them
    are refused, at once."""
    curve = _add(doc, Part.makeCircle(10) if closed else _spline(*WAVE))
    axis = _add(doc, Part.makeLine(V(0, 0, 0), V(1, 0, 0)))
    begin = curve.Shape.Edges[0].Vertexes[0].Point
    for measure in ("Length", "Straight", "Direction"):
        point = _point(doc, "On curve", Curve=(curve, "Edge1"),
                       Measure=measure, DirectionRef=(axis, ["Edge1"]))
        if measure == "Direction":
            assert _keys(point) == ["length-zero"]
        else:
            assert _near(_at(point)[0], begin)
        point.Points = 0
        doc.recompute()
        assert _keys(point) == ["length-zero"]
        point.Length = -1e-3 if closed and measure == "Direction" else 1e-3
        doc.recompute()
        assert _keys(point) == ["points-many"], measure
    point.Measure, point.Points = "Ratio", 100000
    doc.recompute()
    assert _keys(point) == ["points-many"]


def test_around_a_closed_curve(doc):
    curve = _add(doc, Part.makeCircle(10))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"), Measure="Length",
                   Length=5 * math.pi, Points=0)
    assert len(_at(point)) == 3   # the fourth would be the start again
    assert _near(_at(point)[0], (0, 10, 0))
    point.Points, point.Length = 1, 25 * math.pi   # once and a quarter
    doc.recompute()
    assert _near(_at(point)[0], (0, 10, 0))
    point.Measure, point.Points = "Ratio", 4
    doc.recompute()
    assert [tuple(round(x, 6) + 0 for x in p) for p in _at(point)] == [
        (10, 0, 0), (0, 10, 0), (-10, 0, 0), (0, -10, 0)]
    start = _add(doc, Part.Vertex(0, 10, 0))
    point.RefPoint = (start, ["Vertex1"])
    point.Points, point.Ratio = 1, 0.25
    doc.recompute()
    assert _near(_at(point)[0], (-10, 0, 0))


def test_equal_straight_steps(doc):
    curve = _add(doc, _spline(*WAVE))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"),
                   Measure="Straight", Length=12, Points=0)
    places = [V(0, 0, 0)] + _at(point)
    assert len(places) > 8
    for a, b in zip(places, places[1:]):
        assert (b - a).Length == pytest.approx(12, abs=1e-7)
    assert (V(100, 0, 0) - places[-1]).Length < 12
    point.FromOtherEnd, point.Points = True, 1
    doc.recompute()
    assert (_at(point)[0] - V(100, 0, 0)).Length == pytest.approx(12)
    point.Length = 500
    doc.recompute()
    assert _keys(point) == ["past-the-end"]
    assert "100" in point.Proxy.issues()[0].message


def test_straight_steps_around_a_circle(doc):
    curve = _add(doc, Part.makeCircle(10))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"),
                   Measure="Straight", Length=10, Points=5)
    assert _near(_at(point)[1], (10 * math.cos(2 * math.pi / 3),
                                 10 * math.sin(2 * math.pi / 3), 0))
    point.Points, point.Length = 1, -10
    doc.recompute()
    assert _near(_at(point)[0], (5, -10 * math.sin(math.pi / 3), 0))


def test_distance_in_a_direction(doc):
    curve = _add(doc, Part.makeCircle(10))
    axis = _add(doc, Part.makeLine(V(0, 0, 0), V(0, 1, 0)))
    start = _add(doc, Part.Vertex(0, -10, 0))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"),
                   Measure="Direction", DirectionRef=(axis, ["Edge1"]),
                   RefPoint=(start, ["Vertex1"]), Length=4, Points=0)
    assert [p.y for p in _at(point)] == pytest.approx([-6, -2, 2, 6, 10])
    point.Points, point.Length = 1, 21
    doc.recompute()
    assert _keys(point) == ["past-the-end"]
    assert "20" in point.Proxy.issues()[0].message


def test_a_version_2_point_ignores_its_other_point_and_says_so(doc):
    curve = _add(doc, Part.makeLine(V(0, 0, 0), V(100, 0, 0)))
    start = _add(doc, Part.Vertex(50, 0, 0))
    point = _point(doc, "On curve", Curve=(curve, "Edge1"), Ratio=0.5,
                   RefPoint=(start, ["Vertex1"]))
    assert _near(_at(point)[0], (75, 0, 0))
    point.GenSurfAlgo = 2
    doc.recompute()
    assert _near(_at(point)[0], (50, 0, 0))
    assert _keys(point) == ["point-not-used"]


# -- on a plane -----------------------------------------------------------


@pytest.mark.parametrize("number", range(1, 7))
def test_the_axes_on_a_face_are_those_of_the_document(doc, number):
    """Whichever side it faces, first is X (or Y), and up is up."""
    box = _add(doc, Part.makeBox(10, 20, 30))
    point = _point(doc, "On plane", Support=(box, [f"Face{number}"]),
                   Across=3, Up=4)
    place, = _at(point)
    face = box.Shape.Faces[number - 1]
    normal = face.normalAt(0, 0)
    flat = [abs(c) < 0.5 for c in normal]
    wanted = [c * n * n for c, n in zip(face.CenterOfMass, normal)]
    first, second = [k for k in range(3) if flat[k]]
    wanted[first], wanted[second] = 3, 4
    assert _near(place, wanted)


def test_on_a_plane_from_a_point_and_by_a_click(doc):
    box = _add(doc, Part.makeBox(10, 10, 10))
    plane = make_datum_plane(doc)
    plane.PlaneType, plane.Support = "Offset", (box, ["Face6"])
    plane.Offset = 5
    start = _add(doc, Part.Vertex(2, 3, 50))
    point = _point(doc, "On plane", Support=(plane, ["Face1"]),
                   RefPoint=(start, ["Vertex1"]))
    assert _near(_at(point)[0], (2, 3, 15))
    assert point.Proxy.picked_at(point, "Support", plane, "Face1",
                                 (8, 1, 15))
    doc.recompute()
    assert _near(_at(point)[0], (8, 1, 15))
    assert point.Across.Value == pytest.approx(6)


def test_dropped_onto_a_surface(doc):
    floor = _add(doc, Part.makePlane(40, 40, V(-20, -20, 30)))
    ball = _add(doc, Part.makeSphere(10))
    point = _point(doc, "On plane", Support=(floor, ["Face1"]), Across=6,
                   DropOnto=(ball, ["Face1"]))
    assert _near(_at(point)[0], (6, 0, 8))
    point.Across = 15
    doc.recompute()
    assert _keys(point) == ["pick-unfit"]


# -- on a surface ---------------------------------------------------------


def _skins():
    tube = Part.makeCylinder(10, 200, V(0, 0, -100)).Faces[0]
    ball = Part.makeSphere(10).Faces[0]
    return {"tube": tube, "spline tube": tube.toNurbs().Faces[0],
            "ball": ball, "spline ball": ball.toNurbs().Faces[0]}


@pytest.mark.parametrize("name", list(_skins()))
@pytest.mark.parametrize("length", [7.0, 31.0, -18.0])
def test_a_length_over_a_surface(doc, name, length):
    """On a cylinder the shortest way is a helix, on a ball a great
    circle, whatever surface describes them."""
    skin = _add(doc, _skins()[name])
    start = _add(doc, Part.Vertex(10, 0, 0))
    way = V(0, 3, 4)
    axis = _add(doc, Part.makeLine(V(0, 0, 0), way))
    point = _point(doc, "On surface", Support=(skin, ["Face1"]),
                   RefPoint=(start, ["Vertex1"]), Length=length,
                   DirectionRef=(axis, ["Edge1"]))
    assert not _keys(point)
    if "tube" in name:
        turn = 0.6 * length / 10
        wanted = (10 * math.cos(turn), 10 * math.sin(turn), 0.8 * length)
    else:
        turn = length / 10
        wanted = V(10, 0, 0) * math.cos(turn) + way.normalize() * (
            10 * math.sin(turn))
    assert _near(_at(point)[0], wanted, 1e-5)


def test_the_surface_may_end_before(doc):
    skin = _add(doc, Part.makeCylinder(10, 20).Faces[0].toNurbs().Faces[0])
    start = _add(doc, Part.Vertex(10, 0, 5))
    axis = _add(doc, Part.makeLine(V(0, 0, 0), V(0, 3, 4)))
    point = _point(doc, "On surface", Support=(skin, ["Face1"]),
                   RefPoint=(start, ["Vertex1"]), Length=50,
                   DirectionRef=(axis, ["Edge1"]))
    assert _keys(point) == ["past-the-border"]
    assert "18.75" in point.Proxy.issues()[0].message


def test_a_click_puts_it_on_the_surface(doc):
    skin = _add(doc, _skins()["spline ball"])
    skin.Placement.Base = V(5, 0, 0)
    point = make_point(doc)
    point.PointType = "On surface"
    there = V(5, 0, 0) + V(1, 2, 2).normalize() * 10
    assert not point.Proxy.picked_at(point, "Support", skin, "Face1",
                                     tuple(there))
    point.Support = (skin, ["Face1"])
    doc.recompute()
    assert _near(_at(point)[0], there, 1e-3)
    assert point.Proxy.picked_at(point, "Support", skin, "Face1",
                                 (5, -10, 0))
    doc.recompute()
    assert _near(_at(point)[0], (5, -10, 0), 1e-3)


def test_a_hole_is_pointed_out(doc):
    plate = Part.makePlane(20, 20, V(-10, -10, 0)).cut(
        Part.makeCylinder(3, 2, V(0, 0, -1)))
    point = _point(doc, "On surface", Support=(
        _add(doc, plate), ["Face1"]))
    assert _keys(point) == ["point-off-face"]


# -- the rest -------------------------------------------------------------


def test_centers(doc):
    circle = Part.makeCircle(7, V(1, 2, 3))
    ellipse = Part.Ellipse(V(4, 5, 6), 9, 3).toShape()
    arc = Part.Arc(V(11, 0, 0), V(1, 10, 0), V(-9, 0, 0)).toShape()
    for shape, wanted in (
            (circle, (1, 2, 3)), (circle.toNurbs().Edges[0], (1, 2, 3)),
            (ellipse, (4, 5, 6)), (arc, (1, 0, 0)),
            (Part.makeSphere(5, V(3, 3, 3)).Faces[0], (3, 3, 3)),
            (Part.makeTorus(10, 2, V(0, 0, 4)).Faces[0], (0, 0, 4))):
        point = _point(doc, "Center", Element=(_add(doc, shape), [""]))
        assert _near(_at(point)[0], wanted), shape
    for shape in (_spline(*WAVE), Part.makePlane(4, 4),
                  Part.makeLine(V(0, 0, 0), V(1, 0, 0))):
        assert _keys(_point(doc, "Center", Element=(
            _add(doc, shape), [""]))) == ["pick-unfit"]


def test_centroids(doc):
    half = Part.makeCylinder(6, 10, V(0, 0, 0), V(0, 0, 1), 180)
    arc = Part.Arc(V(6, 0, 0), V(0, 6, 0), V(-6, 0, 0)).toShape()
    for shape, height in ((half, 8 / math.pi), (arc, 12 / math.pi),
                          (Part.Face(Part.Wire([arc, Part.makeLine(
                              V(-6, 0, 0), V(6, 0, 0))])), 8 / math.pi)):
        point = _point(doc, "Centroid", Element=(_add(doc, shape), [""]))
        assert _at(point)[0].y == pytest.approx(height, rel=1e-6)


def test_where_a_curve_runs_along_a_direction(doc):
    axis = _add(doc, Part.makeLine(V(0, 0, 0), V(1, 1, 0)))
    ring = _add(doc, Part.makeCircle(10))
    point = _point(doc, "Parallel", Curve=(ring, "Edge1"),
                   DirectionRef=(axis, ["Edge1"]))
    half = 10 / math.sqrt(2)
    assert sorted(tuple(round(c, 6) for c in p) for p in _at(point)) == [
        (round(-half, 6), round(half, 6), 0),
        (round(half, 6), round(-half, 6), 0)]
    assert point.Proxy.SEVERAL
    wave = _spline(*((x, y, 0) for x, y, _z in WAVE))
    along = _add(doc, Part.makeLine(V(0, 0, 0), V(1, 0, 0)))
    point = _point(doc, "Parallel", Curve=(_add(doc, wave), "Edge1"),
                   DirectionRef=(along, ["Edge1"]))
    assert len(_at(point)) == 3
    for place in _at(point):
        way = wave.tangentAt(wave.Curve.parameter(place))
        assert abs(way.y) < 1e-7


def test_where_a_curve_that_is_not_flat_does(doc):
    wave = _spline(*WAVE)
    along = _add(doc, Part.makeLine(V(0, 0, 0), V(1, 0, 0)))
    point = _point(doc, "Parallel", Curve=(_add(doc, wave), "Edge1"),
                   DirectionRef=(along, ["Edge1"]))
    assert _keys(point) == ["pick-unfit"]
    floor = _add(doc, Part.makePlane(10, 10))
    point.SeenOn = (floor, ["Face1"])
    doc.recompute()
    assert not _keys(point) and len(_at(point)) >= 2
    for place in _at(point):
        assert abs(wave.tangentAt(wave.Curve.parameter(place)).y) < 1e-7


def test_straight_pieces_are_not_points(doc):
    slot = Part.Wire([
        Part.makeLine(V(0, 0, 0), V(20, 0, 0)),
        Part.Arc(V(20, 0, 0), V(25, 5, 0), V(20, 10, 0)).toShape(),
        Part.makeLine(V(20, 10, 0), V(0, 10, 0)),
        Part.Arc(V(0, 10, 0), V(-5, 5, 0), V(0, 0, 0)).toShape()])
    up = _add(doc, Part.makeLine(V(0, 0, 0), V(0, 1, 0)))
    point = _point(doc, "Parallel", Curve=(_add(doc, slot), ""),
                   DirectionRef=(up, ["Edge1"]))
    assert sorted(round(p.x, 6) for p in _at(point)) == [-5, 25]
    square = _add(doc, Part.makePolygon([V(0, 0, 0), V(5, 0, 0),
                                         V(5, 5, 0)]))
    point.Curve = (square, "")
    doc.recompute()
    assert _keys(point) == ["nowhere-parallel"]


def test_between_along_a_curve(doc):
    ring = _add(doc, Part.makeCircle(10))
    a, b = (_add(doc, Part.Vertex(*p)) for p in ((10, 0, 0), (0, -10, 0)))
    point = _point(doc, "Between", RefPoint=(a, ["Vertex1"]),
                   Point2=(b, ["Vertex1"]), Curve=(ring, "Edge1"))
    half = 10 / math.sqrt(2)
    assert _near(_at(point)[0], (half, -half, 0))
    point.OtherWay = True
    doc.recompute()
    assert _near(_at(point)[0], (-half, half, 0))
    point.Points = 2
    doc.recompute()
    assert [round(p.x, 6) + 0 for p in _at(point)] == [0, -10]
    b.Shape = Part.Vertex(0, -12, 0)
    doc.recompute()
    assert _keys(point) == ["pick-unfit"]
    point.Curve = None
    doc.recompute()
    assert [tuple(round(c, 6) for c in p) for p in _at(point)] == [
        (6.666667, -4, 0), (3.333333, -8, 0)]


def test_what_is_selected_decides(doc):
    ring = _add(doc, Part.makeCircle(10))
    line = _add(doc, Part.makeLine(V(0, 0, 0), V(9, 0, 0)))
    wave = _add(doc, _spline(*WAVE))
    a, b = (_add(doc, Part.Vertex(*p)) for p in ((0, 0, 0), (100, 0, 0)))
    box = _add(doc, Part.makeBox(5, 5, 5))
    ball = _add(doc, Part.makeSphere(5))
    tube = _add(doc, Part.makeCylinder(5, 5))
    for picks, kind in (
            ([(ring, "Edge1")], "Center"), ([(line, "Edge1")], "On curve"),
            ([(wave, "Edge1"), (a, "Vertex1")], "On curve"),
            ([(a, "Vertex1")], "Coordinates"),
            ([(a, "Vertex1"), (b, "Vertex1")], "Between"),
            ([(a, "Vertex1"), (b, ""), (wave, "Edge1")], "Between"),
            ([(ring, "Edge1"), (line, "Edge1")], "Parallel"),
            ([(box, "Face1")], "On plane"), ([(box, "")], "Centroid"),
            ([(ball, "Face1")], "Center"), ([(tube, "Face1")], "On surface"),
            ([(tube, "Face1"), (a, "")], "On surface")):
        point = make_point(doc)
        point.Proxy.adopt(point, picks)
        assert point.PointType == kind
        doc.recompute()
        assert not _keys(point), (kind, _keys(point))
        assert _at(point)


def test_every_definition_asks_for_what_it_needs(doc):
    point = make_point(doc)
    for kind in point.getEnumerationsOfProperty("PointType"):
        point.PointType = kind
        doc.recompute()
        assert set(_keys(point)) <= {"input-missing"}
        assert not set(point.Proxy.required(point)) & \
            point.Proxy.unused(point)
