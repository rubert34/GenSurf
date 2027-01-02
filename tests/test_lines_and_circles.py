"""Line and Circle: every way to find them, and the choice where several
fit."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector
UP = V(0, 0, 1)


def _obj(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _dot(doc, *xyz):
    return (_obj(doc, Part.Vertex(V(*xyz)), "Dot"), ["Vertex1"])


def _circle(doc, x, y, r):
    return (_obj(doc, Part.makeCircle(r, V(x, y, 0)), "Ring"), ["Edge1"])


def _straight(doc, a, b):
    return (_obj(doc, Part.makeLine(V(*a), V(*b)), "Straight"), ["Edge1"])


def _wave(doc, points=((0, 0), (15, 13), (30, -12), (45, 14), (60, 0))):
    curve = Part.BSplineCurve()
    curve.interpolate([V(x, y, 0) for x, y in points])
    return (_obj(doc, curve.toShape(), "Wave"), ["Edge1"])


def _flat(doc, position, normal, size=50):
    return (_obj(doc, Part.makePlane(
        size, size, V(*position), V(*normal)), "Flat"), ["Face1"])


def _line(doc, kind, **values):
    from freecad.GenSurf.features import make_line
    line = make_line(doc)
    line.LineType = kind
    for name, value in values.items():
        setattr(line, name, value)
    return line


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def _ends(line):
    edge = line.Shape.Edges[0]
    return edge.valueAt(edge.FirstParameter), edge.valueAt(
        edge.LastParameter)


def _way(line):
    a, b = _ends(line)
    return (b - a).normalize()


def _near(a, b, within=1e-7):
    return (V(a) - V(*b)).Length < within


def _touches(line, link, within=1e-6):
    """Does one end lie on the curve, with the curve's direction there?"""
    curve = link[0].Shape.Edges[0].Curve
    for end in _ends(line):
        t = curve.parameter(end)
        if (curve.value(t) - end).Length < within and \
                curve.tangent(t)[0].cross(_way(line)).Length < within:
            return True
    return False


def _fails(doc, obj, key):
    doc.recompute()
    assert not obj.isValid() or obj.Shape.isNull()
    assert _keys(obj)[0] == key, [str(i) for i in obj.Proxy.issues()]


# -- to a point or a curve ---------------------------------------------------


def test_line_from_a_point_touches_a_circle(doc):
    ring = _circle(doc, 0, 0, 10)
    line = _line(doc, "To a point or curve", From=_dot(doc, 26, 0, 0),
                 To=ring)
    assert_recomputes(doc)
    seen = []
    assert line.Proxy.fitting == 2
    for _ in range(2):
        assert _near(_ends(line)[0], (26, 0, 0))
        assert line.Shape.Length == pytest.approx(24)
        assert _touches(line, ring)
        seen.append(round(_ends(line)[1].y, 6))
        line.Proxy.another(line)
        assert_recomputes(doc)
    assert sorted(seen) == [round(-120 / 13, 6), round(120 / 13, 6)]


def test_line_touches_two_circles_in_four_ways(doc):
    one, other = _circle(doc, 0, 0, 10), _circle(doc, 50, 0, 20)
    line = _line(doc, "To a point or curve", From=one, To=other)
    assert_recomputes(doc)
    assert line.Proxy.fitting == 4
    lengths = []
    for _ in range(4):
        assert _touches(line, one) and _touches(line, other)
        lengths.append(round(line.Shape.Length, 6))
        line.Proxy.another(line)
        assert_recomputes(doc)
    outer, inner = math.sqrt(50 ** 2 - 10 ** 2), math.sqrt(50 ** 2 - 30 ** 2)
    assert sorted(lengths) == [round(x, 6) for x in (
        inner, inner, outer, outer)]


@pytest.mark.parametrize("first, second", [
    ((0, 10), (50, 20)), ((0, -10), (50, -20)), ((0, 10), (50, -20)),
    ((0, -10), (50, 20))])
def test_line_takes_the_solution_that_was_clicked(doc, first, second):
    one, other = _circle(doc, 0, 0, 10), _circle(doc, 50, 0, 20)
    line = _line(doc, "To a point or curve", From=one, To=other)
    line.Proxy.picked_at(line, "From", one[0], "Edge1", (*first, 0))
    line.Proxy.picked_at(line, "To", other[0], "Edge1", (*second, 0))
    assert_recomputes(doc)
    a, b = _ends(line)
    assert a.y * first[1] > 0 and b.y * second[1] > 0


def test_line_stays_the_same_solution_when_the_model_changes(doc):
    wave, ring = _wave(doc), _circle(doc, 70, 5, 4)
    line = _line(doc, "To a point or curve", From=wave, To=ring)
    assert_recomputes(doc)
    count = line.Proxy.fitting
    assert count == 6
    for _ in range(count):
        line.Proxy.another(line)
        assert_recomputes(doc)
        before = _ends(line)
        for step in range(1, 6):
            ring[0].Shape = Part.makeCircle(4 + 0.1 * step, V(
                70 + 0.2 * step, 5 - 0.1 * step, 0))
            assert_recomputes(doc)
            now = _ends(line)
            assert all((a - b).Length < 2 for a, b in zip(now, before))
            before = now
        ring[0].Shape = Part.makeCircle(4, V(70, 5, 0))
        assert_recomputes(doc)


def test_line_keeps_its_solution_in_a_file(doc, tmp_path):
    line = _line(doc, "To a point or curve", From=_circle(doc, 0, 0, 10),
                 To=_circle(doc, 50, 0, 20))
    assert_recomputes(doc)
    for _ in range(2):
        line.Proxy.another(line)
    assert_recomputes(doc)
    name, before = line.Name, _ends(line)
    path = str(tmp_path / "choice.FCStd")
    doc.saveAs(path)
    again = App.openDocument(path)
    try:
        line = again.getObject(name)
        line.touch()
        assert_recomputes(again)
        assert all(_near(a, b) for a, b in zip(_ends(line), before))
    finally:
        App.closeDocument(again.Name)


def test_line_from_a_point_on_the_curve(doc):
    ring = _circle(doc, 0, 0, 10)
    line = _line(doc, "To a point or curve", From=_dot(doc, 0, 10, 0),
                 To=ring, Length="7 mm")
    assert_recomputes(doc)
    assert _near(_ends(line)[0], (0, 10, 0))
    assert abs(_way(line).x) == pytest.approx(1)
    assert line.Shape.Length == pytest.approx(7)
    assert "Length" not in line.Proxy.unused(line)


@pytest.mark.parametrize("at, key", [
    ((3, 0, 0), "nothing-touches"), ((30, 0, 5), "off-plane")])
def test_line_says_why_nothing_touches(doc, at, key):
    line = _line(doc, "To a point or curve", From=_dot(doc, *at),
                 To=_circle(doc, 0, 0, 10))
    _fails(doc, line, key)


def test_line_cannot_touch_a_straight_line(doc):
    line = _line(doc, "To a point or curve", From=_dot(doc, 0, 9, 0),
                 To=_straight(doc, (0, 0, 0), (9, 0, 0)))
    _fails(doc, line, "nothing-to-touch")


# -- along a direction -------------------------------------------------------


@pytest.mark.parametrize("angle", [0, 30, 90, -45, 200])
def test_line_at_an_angle_to_a_line(doc, angle):
    base = _straight(doc, (0, 0, 0), (40, 0, 0))
    line = _line(doc, "Along a direction", From=_dot(doc, 10, 0, 0),
                 DirectionRef=base, Support=_flat(doc, (0, 0, 0), (0, 0, 1)),
                 Angle=angle)
    assert_recomputes(doc)
    turn = math.radians(angle)
    assert _near(_way(line), (math.cos(turn), math.sin(turn), 0))
    assert line.Shape.Length == pytest.approx(20)


def test_line_at_an_angle_leads_away_from_the_line(doc):
    for y in (5, -5):
        line = _line(doc, "Along a direction", From=_dot(doc, 10, y, 0),
                     DirectionRef=_straight(doc, (0, 0, 0), (40, 0, 0)),
                     Angle=90)
        assert_recomputes(doc)
        assert _near(_way(line), (0, y / 5, 0))


def test_line_at_an_angle_to_a_curve(doc):
    wave = _wave(doc)
    curve = wave[0].Shape.Edges[0].Curve
    at = curve.value(1.0 * (curve.FirstParameter + curve.LastParameter) / 3)
    line = _line(doc, "Along a direction", From=_dot(doc, *at),
                 DirectionRef=wave, Angle=90)
    assert_recomputes(doc)
    along = curve.tangent(curve.parameter(at))[0]
    assert abs(_way(line).dot(along)) < 1e-9
    assert abs(_way(line).z) < 1e-9


def test_line_at_an_angle_on_a_surface(doc):
    drum = (_obj(doc, Part.makeCylinder(10, 40)), ["Face1"])
    line = _line(doc, "Along a direction", From=_dot(doc, 0, 10, 5),
                 DirectionRef=_straight(doc, (0, 0, 0), (0, 0, 9)),
                 Support=drum, Angle=30)
    assert_recomputes(doc)
    way = _way(line)
    assert abs(way.y) < 1e-9       # touches the cylinder
    assert way.z == pytest.approx(math.cos(math.radians(30)))


def test_line_needs_a_plane_for_its_angle(doc):
    line = _line(doc, "Along a direction", From=_dot(doc, 0, 0, 0), Angle=30)
    _fails(doc, line, "plane-open")


@pytest.mark.parametrize("at, far", [((0, 10, 5), 0), ((0, 25, 5), 15)])
def test_line_square_to_a_surface(doc, at, far):
    drum = (_obj(doc, Part.makeCylinder(10, 40)), ["Face1"])
    line = _line(doc, "Along a direction", From=_dot(doc, *at),
                 DirectionRef=drum, Length="6 mm")
    assert_recomputes(doc)
    assert _near(_ends(line)[0], at) and _near(_way(line), (0, 1, 0))
    assert ("15" in line.Proxy.finding) == bool(far)


def test_line_along_a_direction_touches_a_curve(doc):
    wave = _wave(doc)
    line = _line(doc, "Along a direction", From=wave,
                 Direction=V(1, 0, 0))
    assert_recomputes(doc)
    assert line.Proxy.fitting == 3      # its two tops and its bottom
    for _ in range(3):
        assert _touches(line, wave) and _near(_way(line), (1, 0, 0))
        line.Proxy.another(line)
        assert_recomputes(doc)
    line.Direction = V(1, 0, 1)
    _fails(doc, line, "off-plane")


def test_line_reversed(doc):
    line = _line(doc, "Along a direction", From=_dot(doc, 1, 2, 3),
                 Direction=V(0, 0, 2), Reverse=True)
    assert_recomputes(doc)
    assert _near(_ends(line)[1], (1, 2, -17))


# -- axes, planes, midway ----------------------------------------------------


def test_line_is_the_axis_of_round_things(doc):
    cone = Part.makeCone(10, 4, 30, V(5, 0, 2), V(0, 1, 0))
    ball = Part.makeSphere(5)
    for shape, start, end in (
            (Part.makeCylinder(3, 12, V(1, 1, 1)), (1, 1, 1), (1, 1, 13)),
            (cone, (5, 0, 2), (5, 30, 2)),
            (Part.makeTorus(20, 4), (0, 0, -4), (0, 0, 4))):
        line = _line(doc, "Axis", Element=(_obj(doc, shape), ["Face1"]))
        assert_recomputes(doc)
        assert {tuple(round(x, 6) for x in p) for p in _ends(line)} == \
            {start, end}
        assert "Length" in line.Proxy.unused(line)
    line = _line(doc, "Axis", Element=(_obj(doc, ball), ["Face1"]))
    _fails(doc, line, "pick-unfit")


def test_line_is_an_axis_of_an_ellipse(doc):
    oval = (_obj(doc, Part.Ellipse(V(9, 3, 0), V(0, 8, 0), V(
        0, 0, 0)).toShape()), ["Edge1"])
    line = _line(doc, "Axis", Element=oval, Length="5 mm")
    curve = oval[0].Shape.Edges[0].Curve
    for which, way in (("Square to it", curve.Axis), ("Long", curve.XAxis),
                       ("Short", curve.YAxis)):
        line.Which = which
        assert_recomputes(doc)
        assert _near(_ends(line)[0], curve.Location)
        assert _near(_way(line), way)
    assert "Which" not in line.Proxy.unused(line)


def test_line_is_the_axis_of_a_spline_that_is_round(doc):
    ring = Part.makeCircle(7, V(1, 2, 3)).toNurbs()
    line = _line(doc, "Axis", Element=(_obj(doc, ring), ["Edge1"]))
    assert_recomputes(doc)
    assert _near(_ends(line)[0], (1, 2, 3), 1e-5)
    assert abs(_way(line).z) == pytest.approx(1)


def test_line_where_planes_meet(doc):
    one = _flat(doc, (0, 0, 5), (0, 0, 1))
    other = _flat(doc, (10, 0, 0), (1, 0, 1))
    line = _line(doc, "Where planes meet", Plane1=one, Plane2=other)
    assert_recomputes(doc)
    for end in _ends(line):
        assert end.z == pytest.approx(5)
        assert end.x + end.z == pytest.approx(10)
    assert "45" in line.Proxy.finding
    line.Plane2 = _flat(doc, (0, 0, 9), (0, 0, -1))
    _fails(doc, line, "planes-parallel")


def test_line_halves_an_angle_both_ways(doc):
    line = _line(doc, "Midway", Line1=_straight(doc, (0, 0, 0), (9, 0, 0)),
                 Line2=_straight(doc, (0, 9, 0), (0, 0, 0)))
    assert_recomputes(doc)
    half = math.sqrt(0.5)
    assert _near(_way(line), (half, half, 0))
    line.Proxy.another(line)
    assert_recomputes(doc)
    assert abs(_way(line).dot(V(half, half, 0))) < 1e-9
    line.Line2[0].Shape = Part.makeLine(V(1, 9, 0), V(0, 0, 0))
    assert_recomputes(doc)      # still the same one of the two
    assert abs(_way(line).dot(V(half, -half, 0))) > 0.99


def test_line_between_parallel_and_passing_lines(doc):
    base = _straight(doc, (0, 0, 0), (10, 0, 0))
    line = _line(doc, "Midway", Line1=base,
                 Line2=_straight(doc, (20, 6, 0), (4, 6, 0)))
    assert_recomputes(doc)
    assert all(end.y == pytest.approx(3) for end in _ends(line))
    assert not _keys(line)
    line.Line2 = _straight(doc, (5, -5, 8), (5, 5, 8))
    assert_recomputes(doc)
    assert _near(_ends(line)[0], (5, 0, 4))
    assert _keys(line) == ["lines-apart"]


# -- the ends ----------------------------------------------------------------


def _upright(doc, **values):
    return _line(doc, "Along a direction", From=_dot(doc, 0, 0, 0), **values)


def test_line_up_to_elements(doc):
    ball = Part.makeSphere(10, V(0, 0, 40))
    tilted = _flat(doc, (100, 0, 30), (1, 0, 1))   # far beside the line
    cases = (
        (_dot(doc, 5, 0, 12), 12), (tilted, 130),
        (_straight(doc, (-5, 0, 7), (-1, 0, 7)), 7),
        ((_obj(doc, ball), ["Face1"]), 30),
        (_flat(doc, (-9, -9, -8), (0, 0, 1)), -8))
    for target, z in cases:
        line = _upright(doc, EndAt="Up to", EndUpTo=target)
        assert_recomputes(doc)
        a, b = _ends(line)
        assert _near(a, (0, 0, 0)) and _near(b, (0, 0, z)), z


def test_line_between_two_elements(doc):
    line = _upright(doc, StartAt="Up to", EndAt="Up to",
                    StartUpTo=_flat(doc, (0, 0, -4), (0, 0, 1)),
                    EndUpTo=(_obj(doc, Part.makeSphere(
                        10, V(0, 0, 40))), ["Face1"]))
    assert_recomputes(doc)
    assert [round(p.z, 7) for p in _ends(line)] == [-4, 30]


def test_line_up_to_something_it_misses(doc):
    line = _upright(doc, EndAt="Up to",
                    EndUpTo=_straight(doc, (3, -9, 7), (3, 9, 7)))
    _fails(doc, line, "not-reached")
    assert "3" in str(line.Proxy.issues()[0])
    line.EndUpTo = _flat(doc, (5, 0, 0), (1, 0, 0))
    _fails(doc, line, "not-reached")


def test_line_without_end(doc):
    line = _upright(doc, EndAt="Endless", Start="5 mm")
    assert_recomputes(doc)
    assert [p.z for p in _ends(line)] == pytest.approx([-5, 1e5])
    line.StartAt = "Endless"
    assert_recomputes(doc)
    assert line.Shape.Length == pytest.approx(2e5)
    assert {"Length", "Start", "End"} <= line.Proxy.unused(line)


def test_line_the_same_on_both_sides(doc):
    line = _upright(doc, BothSides=True, Length="8 mm", End="1 mm")
    assert_recomputes(doc)
    assert [p.z for p in _ends(line)] == pytest.approx([-9, 9])


def test_line_ends_that_cross(doc):
    line = _upright(doc, Length="8 mm", End="-10 mm")
    _fails(doc, line, "ends-crossed")
    line.End = "-8 mm"
    _fails(doc, line, "length-zero")


# -- what is selected first, and old files -----------------------------------


def test_line_finds_the_definition_for_a_selection(doc):
    from freecad.GenSurf.features import make_line
    dot, ring = _dot(doc, 0, 0, 0), _circle(doc, 50, 0, 20)
    flat = _flat(doc, (0, 0, 0), (0, 0, 1))
    beam = _straight(doc, (0, 0, 0), (9, 0, 0))
    for picks, kind, filled in (
            ((dot, ring), "To a point or curve", ("From", "To")),
            ((flat, dot), "Along a direction", ("DirectionRef", "From")),
            ((beam, beam), "Midway", ("Line1", "Line2")),
            ((ring,), "Axis", ("Element",)),
            ((flat, flat), "Where planes meet", ("Plane1", "Plane2"))):
        line = make_line(doc)
        line.Proxy.adopt(line, [(o, subs[0]) for o, subs in picks])
        assert line.LineType == kind
        for prop, pick in zip(filled, picks):
            assert getattr(line, prop)[0] is pick[0]


def _old(doc, rule, version, **values):
    """A line as a file of an earlier version has it."""
    from freecad.GenSurf import migrations
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    from freecad.GenSurf.features.line import Line
    line = doc.addObject("Part::FeaturePython", "OldLine")
    for kind, name in (("LinkSub", "Point1"), ("LinkSub", "Point2"),
                       ("LinkSub", "DirectionRef"), ("Vector", "Direction"),
                       ("Distance", "Length"), ("Distance", "Start"),
                       ("Distance", "End"), ("Bool", "MirroredExtent"),
                       ("Integer", ALGO_PROPERTY), ("String", "GSType")):
        line.addProperty(f"App::Property{kind}", name)
    line.addProperty("App::PropertyEnumeration", "LineType")
    line.LineType = ["Point-Point", "Point-Direction", "Tangent to curve",
                     "Normal to surface"]
    line.LineType = rule
    line.GSType = Line.TYPE_ID
    setattr(line, ALGO_PROPERTY, version)
    line.Direction, line.Length = V(0, 0, 1), 20
    for name, value in values.items():
        setattr(line, name, value)
    proxy = Line.__new__(Line)
    proxy.Type = Line.TYPE_ID
    line.Proxy = proxy
    migrations.migrate(line, proxy)
    proxy.ensure_properties(line, restored=True)
    return line


def test_old_lines_stay_as_they_were(doc):
    """What a file holds does not move, until it is upgraded."""
    drum = (_obj(doc, Part.makeCylinder(10, 40)), ["Face1"])
    box = Part.makeBox(10, 10, 10)
    bottom = next(f"Face{i + 1}" for i, f in enumerate(box.Faces)
                  if f.normalAt(0, 0).z < -0.5)
    line = _old(doc, "Point-Point", 1, Point1=_dot(doc, 0, 0, 0),
                Point2=_dot(doc, 10, 0, 0), Start=2, End=3)
    beside = _old(doc, "Normal to surface", 2, Point1=_dot(doc, 0, 25, 5),
                  DirectionRef=drum, MirroredExtent=True)
    inward = _old(doc, "Point-Direction", 2, Point1=_dot(doc, 0, 0, 0),
                  DirectionRef=(_obj(doc, box), [bottom]))
    corner = (_obj(doc, Part.makePolygon(
        [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0)])), [""])
    first = _old(doc, "Tangent to curve", 1, Point1=_dot(doc, 10, 5, 0),
                 DirectionRef=corner)
    assert_recomputes(doc)
    assert line.LineType == "To a point or curve"
    assert [p.x for p in _ends(line)] == pytest.approx([-2, 13])
    assert [p.y for p in _ends(beside)] == pytest.approx([-10, 30])
    axis = inward.DirectionRef[0].Shape.getElement(bottom).Surface.Axis
    assert _near(_way(inward), axis)
    assert abs(_way(first).x) == pytest.approx(1)
    assert _keys(first) == ["line-tangent-to-first-edge"]
    for old in (beside, first):
        assert old.Proxy.upgrade_algorithm(old)
    assert_recomputes(doc)
    assert [p.y for p in _ends(beside)] == pytest.approx([5, 45])
    assert abs(_way(first).y) == pytest.approx(1)


def test_an_old_line_takes_new_options(doc):
    line = _old(doc, "Point-Direction", 2, Point1=_dot(doc, 0, 0, 0),
                DirectionRef=_straight(doc, (0, 0, 0), (9, 0, 0)))
    line.Support = _flat(doc, (0, 0, 0), (0, 0, 1))
    line.Angle = 90
    assert_recomputes(doc)
    assert _near(_way(line), (0, 1, 0))


# -- Circle ------------------------------------------------------------------


def _round(doc, kind, size="Radius", **values):
    from freecad.GenSurf.features import make_circle
    circle = make_circle(doc)
    circle.CircleType, circle.SizeBy = kind, size
    for name, value in values.items():
        setattr(circle, name, value)
    return circle


def _curve(obj):
    return obj.Shape.Edges[0].Curve


def _fits(circle, link, within=1e-6):
    """Does it go through the point, or touch the curve?"""
    got, shape = _curve(circle), link[0].Shape
    if shape.ShapeType == "Vertex":
        return abs((shape.Point - got.Location).Length - got.Radius) < within
    curve = shape.Edges[0].Curve
    seen = [curve.value(t) for t in _spread(shape.Edges[0], 4000)]
    far = [(p - got.Location).Length - got.Radius for p in seen]
    # touching: it gets this close, and stays on one side there
    k = min(range(len(far)), key=lambda i: abs(far[i]))
    near = far[max(k - 5, 0):k + 6]
    return abs(far[k]) < 1e-3 and (
        min(near) > -within or max(near) < within)


def _spread(edge, count):
    a, b = edge.ParameterRange
    return [a + (b - a) * i / count for i in range(count + 1)]


def _every(doc, circle, *links):
    """Go through the solutions; every one has to fit. Their radii."""
    assert_recomputes(doc)
    radii = []
    for _ in range(circle.Proxy.fitting):
        assert all(_fits(circle, link) for link in links)
        radii.append(round(_curve(circle).Radius, 6))
        circle.Proxy.another(circle)
        assert_recomputes(doc)
    return sorted(radii)


def test_circle_touches_three_circles_in_eight_ways(doc):
    picks = [_circle(doc, 0, 0, 10), _circle(doc, 30, 0, 8),
             _circle(doc, 12, 40, 5)]
    circle = _round(doc, "Through or touching", "Up to", First=picks[0],
                    Second=picks[1], UpTo=picks[2])
    assert len(set(_every(doc, circle, *picks))) == 8


def test_circle_touches_the_sides_of_a_triangle(doc):
    """One circle inside; those outside touch where the sides have ended."""
    corners = [(0, 0, 0), (30, 0, 0), (0, 40, 0)]
    sides = [_straight(doc, corners[i], corners[i - 1]) for i in range(3)]
    circle = _round(doc, "Through or touching", "Up to", First=sides[0],
                    Second=sides[1], UpTo=sides[2])
    assert _every(doc, circle, *sides) == [10]
    assert "10" in circle.Proxy.finding
    circle.Extent = "Arc"
    assert_recomputes(doc)
    arc = circle.Shape.Length
    circle.Extent = "Other arc"
    assert_recomputes(doc)
    assert arc + circle.Shape.Length == pytest.approx(20 * math.pi)


@pytest.mark.parametrize("radius, count", [(6, 1), (8, 2), (40, 8)])
def test_circle_touches_two_circles_with_a_radius(doc, radius, count):
    picks = [_circle(doc, 0, 0, 10), _circle(doc, 30, 0, 8)]
    circle = _round(doc, "Through or touching", First=picks[0],
                    Second=picks[1], Radius=radius)
    assert _every(doc, circle, *picks) == [radius] * count


def test_circle_says_which_radius_would_do(doc):
    picks = [_circle(doc, 0, 0, 10), _circle(doc, 30, 0, 8)]
    circle = _round(doc, "Through or touching", First=picks[0],
                    Second=picks[1], Radius=4)
    _fails(doc, circle, "radius-too-small")
    assert " 6.00 mm" in str(circle.Proxy.issues()[0])
    arc = (_obj(doc, Part.makeCircle(20, V(), UP, 80, 100)), ["Edge1"])
    beam = _straight(doc, (-3, 0, 0), (3, 0, 0))
    circle = _round(doc, "Through or touching", First=arc, Second=beam,
                    Radius=30)
    _fails(doc, circle, "nothing-touches")
    circle.Radius = float(str(circle.Proxy.issues()[0]).split(
        " mm would do")[0].split()[-1])
    doc.recompute()
    assert _fits(circle, arc, 1e-2) and _fits(circle, beam, 1e-2)


def test_circle_says_which_radius_would_do_at_a_point(doc):
    """Only inside the arc, near its end, is there a place for it."""
    arc = (_obj(doc, Part.makeCircle(20, V(), UP, 80, 100)), ["Edge1"])
    circle = _round(doc, "Through or touching", First=_dot(doc, 0, 5, 0),
                    Second=arc, Radius=60)
    _fails(doc, circle, "nothing-touches")
    circle.Radius = float(str(circle.Proxy.issues()[0]).split(
        " mm would do")[0].split()[-1])
    doc.recompute()
    assert _fits(circle, arc, 1e-2)


def test_circle_has_no_end_of_choices_between_rings(doc):
    circle = _round(doc, "Through or touching", First=_circle(doc, 0, 0, 10),
                    Second=_circle(doc, 0, 0, 20), Radius=5)
    _fails(doc, circle, "endless-choice")


def test_circle_through_points_and_touching(doc):
    ring, dot = _circle(doc, 0, 0, 10), _dot(doc, 30, 5, 0)
    other = _dot(doc, 25, -15, 0)
    circle = _round(doc, "Through or touching", "Up to", First=dot,
                    Second=other, UpTo=ring)
    assert len(_every(doc, circle, ring, dot, other)) == 2
    circle = _round(doc, "Through or touching", First=dot, Second=ring,
                    Radius=25)
    assert len(_every(doc, circle, ring, dot)) == 4


def test_circle_touches_a_curve_at_a_point_of_it(doc):
    beam, dot = _straight(doc, (0, 0, 0), (50, 0, 0)), _dot(doc, 20, 0, 0)
    circle = _round(doc, "Through or touching", First=dot, Second=beam,
                    Radius=7)
    _fails(doc, circle, "plane-open")
    circle.Support = _flat(doc, (0, 0, 0), (0, 0, 1))
    assert _every(doc, circle, beam) == [7, 7]
    assert abs(_curve(circle).Location.x - 20) < 1e-9
    ring = _circle(doc, 30, 40, 10)
    circle = _round(doc, "Through or touching", "Up to", First=dot,
                    Second=beam, UpTo=ring)
    assert len(_every(doc, circle, beam, ring)) == 2
    assert abs(_curve(circle).Location.x - 20) < 1e-9


def test_circle_takes_the_solution_that_was_clicked(doc):
    one, other = _circle(doc, 0, 0, 10), _circle(doc, 30, 0, 8)
    circle = _round(doc, "Through or touching", First=one, Second=other,
                    Radius=40)
    for side in (1, -1):
        circle.Proxy.picked_at(circle, "First", one[0], "Edge1",
                               (3, 9.5 * side, 0))
        circle.Proxy.picked_at(circle, "Second", other[0], "Edge1",
                               (28, 7.7 * side, 0))
        assert_recomputes(doc)
        assert _curve(circle).Location.y * side > 0


def test_circle_stays_the_same_solution_when_the_model_changes(doc):
    wave, ring = _wave(doc), _circle(doc, 30, 10, 6)
    circle = _round(doc, "Through or touching", First=wave, Second=ring,
                    Radius=9)
    assert_recomputes(doc)
    assert circle.Proxy.fitting > 3
    for _ in range(circle.Proxy.fitting):
        circle.Proxy.another(circle)
        assert_recomputes(doc)
        before = _curve(circle).Location
        for step in range(1, 5):
            circle.Radius = 9 + 0.05 * step
            assert_recomputes(doc)
            now = _curve(circle).Location
            assert (now - before).Length < 2
            before = now
        circle.Radius = 9
        assert_recomputes(doc)


def test_circle_around_a_center_touches(doc):
    center, ring = _dot(doc, 3, 1, 0), _circle(doc, 0, 0, 10)
    circle = _round(doc, "Around a center", "Up to", Center=center,
                    UpTo=ring)
    assert _every(doc, circle, ring) == [
        round(10 - math.sqrt(10), 6), round(10 + math.sqrt(10), 6)]
    assert _near(_curve(circle).Location, (3, 1, 0))
    circle.Extent = "Arc"
    _fails(doc, circle, "arc-without-ends")


def test_circle_with_its_center_on_a_curve(doc):
    rail = _straight(doc, (-50, 0, 0), (50, 0, 0))
    wall = _straight(doc, (0, -50, 0), (0, 50, 0))
    circle = _round(doc, "Around a center", Center=rail, UpTo=wall, Radius=5)
    assert _every(doc, circle, wall) == [5, 5]
    assert abs(_curve(circle).Location.x) == pytest.approx(5)
    assert "UpTo" in circle.Proxy.required(circle)


def test_circle_on_a_surface(doc):
    drum = (_obj(doc, Part.makeCylinder(10, 40)), ["Face1"])
    circle = _round(doc, "Around a center", Center=_dot(doc, 0, 10, 5),
                    Support=drum, Radius=3)
    assert_recomputes(doc)
    assert abs(_curve(circle).Axis.y) == pytest.approx(1)


def test_circle_around_an_axis(doc):
    drum = (_obj(doc, Part.makeCylinder(10, 40)), ["Face1"])
    circle = _round(doc, "Around an axis", "Diameter", Axis=drum,
                    Diameter=8)
    assert_recomputes(doc)
    assert _curve(circle).Radius == pytest.approx(4)
    assert _near(_curve(circle).Location, (0, 0, 0))
    circle.Center = _dot(doc, 7, 0, 12)
    assert_recomputes(doc)
    assert _near(_curve(circle).Location, (0, 0, 12))
    circle.OnAxis = False
    assert_recomputes(doc)
    assert _near(_curve(circle).Location, (7, 0, 12))
    circle.Center, circle.SizeBy = None, "Up to"
    ring = (_obj(doc, Part.makeCircle(3, V(20, 0, 9))), ["Edge1"])
    circle.UpTo = ring
    assert _every(doc, circle, ring) == [17, 23]
    assert _curve(circle).Location.z == pytest.approx(9)


def test_circle_stays_when_radius_becomes_diameter(doc):
    circle = _round(doc, "Around a center", Center=_dot(doc, 0, 0, 0),
                    Radius=12)
    assert_recomputes(doc)
    for size, radius in (("Diameter", 12), ("Radius", 12)):
        circle.SizeBy = size
        circle.Proxy.option_chosen(circle, "SizeBy")
        assert_recomputes(doc)
        assert _curve(circle).Radius == pytest.approx(radius)
    assert circle.Diameter.Value == pytest.approx(24)


def test_circle_finds_the_definition_for_a_selection(doc):
    from freecad.GenSurf.features import make_circle
    dot, ring = _dot(doc, 0, 0, 0), _circle(doc, 50, 0, 20)
    flat = _flat(doc, (0, 0, 0), (0, 0, 1))
    beam = _straight(doc, (0, 30, 0), (9, 30, 0))
    center, axis, touching = "Around a center", "Around an axis", \
        "Through or touching"
    for picks, kind, size, filled in (
            ((dot,), center, "Radius", ("Center",)),
            ((flat, dot), center, "Radius", ("Support", "Center")),
            ((ring, dot), center, "Up to", ("UpTo", "Center")),
            ((beam, dot), axis, "Up to", ("Axis", "UpTo")),
            ((ring, beam), touching, "Radius", ("First", "Second")),
            ((ring, beam, ring), touching, "Up to", (
                "First", "Second", "UpTo")),
            ((dot, dot, dot), touching, "Up to", (
                "First", "Second", "UpTo"))):
        circle = make_circle(doc)
        circle.Proxy.adopt(circle, [(o, subs[0]) for o, subs in picks])
        assert (circle.CircleType, circle.SizeBy) == (kind, size)
        for prop, pick in zip(filled, picks):
            assert getattr(circle, prop)[0] is pick[0]


def _old_circle(doc, kind, limit, second=False, **values):
    """A circle as a file of an earlier version has it."""
    from freecad.GenSurf import migrations
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    from freecad.GenSurf.features.circle import Circle
    circle = doc.addObject("Part::FeaturePython", "OldCircle")
    for ptype, name in (*(("LinkSub", n) for n in (
            "Center", "Point1", "Point2", "Point3", "Support", "Axis")),
            ("Distance", "Radius"), ("Bool", "SecondSolution"),
            ("Angle", "Start"), ("Angle", "End"),
            ("Integer", ALGO_PROPERTY), ("String", "GSType")):
        circle.addProperty(f"App::Property{ptype}", name)
    for name, options in (
            ("CircleType", ["Center and radius", "Center and point",
                            "Two points and radius", "Three points",
                            "Center and axis"]),
            ("Limitation", ["Whole circle", "Start/End angles",
                            "Trimmed ends", "Complementary"])):
        circle.addProperty("App::PropertyEnumeration", name)
        setattr(circle, name, options)
    circle.CircleType, circle.Limitation = kind, limit
    circle.GSType, circle.SecondSolution = Circle.TYPE_ID, second
    setattr(circle, ALGO_PROPERTY, 2)
    circle.Radius, circle.Start, circle.End = 20, 30, 120
    for name, value in values.items():
        setattr(circle, name, value)
    proxy = Circle.__new__(Circle)
    proxy.Type = Circle.TYPE_ID
    circle.Proxy = proxy
    migrations.migrate(circle, proxy)
    proxy.ensure_properties(circle, restored=True)
    return circle


def test_old_circles_stay_as_they_were(doc):
    a, b, c = _dot(doc, 0, 0, 0), _dot(doc, 10, 0, 0), _dot(doc, 5, 5, 0)
    axis = _straight(doc, (0, 0, 0), (0, 0, 10))
    whole = _old_circle(doc, "Center and radius", "Whole circle", Center=b,
                        Point1=c)
    angles = _old_circle(doc, "Center and point", "Start/End angles",
                         Center=a, Point1=b)
    rise = math.sqrt(20 ** 2 - 5 ** 2)
    first = _old_circle(doc, "Two points and radius", "Trimmed ends",
                        Point1=a, Point2=b)
    second = _old_circle(doc, "Two points and radius", "Complementary", True,
                         Point1=a, Point2=b)
    three = _old_circle(doc, "Three points", "Trimmed ends", Point1=a,
                        Point2=c, Point3=b)
    about = _old_circle(doc, "Center and axis", "Whole circle", Axis=axis,
                        Point1=_dot(doc, 4, 0, 5), Center=b)
    assert_recomputes(doc)
    for circle, place, radius, turn in (
            (whole, (10, 0, 0), 20, 2 * math.pi),
            (angles, (0, 0, 0), 10, math.pi / 2),
            (first, (5, rise, 0), 20, 2 * math.asin(0.25)),
            (second, (5, -rise, 0), 20, 2 * math.pi - 2 * math.asin(0.25)),
            (three, (5, 0, 0), 5, math.pi),
            (about, (0, 0, 5), 4, 2 * math.pi)):
        assert _near(_curve(circle).Location, place, 1e-9), circle.CircleType
        assert _curve(circle).Radius == pytest.approx(radius)
        assert circle.Shape.Length == pytest.approx(turn * radius)
    start = _ends(angles)[0]
    assert _near(start, (10 * math.cos(math.pi / 6), 5, 0))
    assert three.Shape.distToShape(c[0].Shape)[0] < 1e-9
    assert not hasattr(first, "Point1") and first.Extent == "Arc"


def test_the_panel_can_open_when_a_pick_is_gone(doc):
    """What was picked has disappeared: the build says so, and the panel can
    still ask what it needs."""
    box, ring = _obj(doc, Part.makeBox(9, 9, 9)), _circle(doc, 30, 0, 5)
    far = (box, ["Vertex8"])
    made = [_round(doc, "Around a center", Center=far),
            _round(doc, "Through or touching", First=far, Second=ring,
                   Radius=40),
            _line(doc, "To a point or curve", From=far, To=ring),
            _line(doc, "Axis", Element=ring)]
    assert_recomputes(doc)
    box.Shape = ring[0].Shape = Part.Vertex(V())
    doc.recompute()
    for obj in made:
        assert _keys(obj) == ["input-gone"]
        assert obj.Proxy.unused(obj) and obj.Proxy.required(obj)
