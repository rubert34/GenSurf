"""Two-View Curve, Polyline and Spiral."""

import math

import FreeCAD as App
import Part
import pytest

from test_found_faults import V, Tool, _curve, _put

UP, ASIDE, AHEAD = V(0, 0, 1), V(0, 1, 0), V(1, 0, 0)


def _line(doc, *points):
    return _put(doc, Part.makePolygon([V(*p) for p in points]))


def _along(doc, way):
    return _put(doc, Part.makeLine(V(), V(way)), "Edge1")


def _places(shape, count=60):
    return [p for edge in shape.Edges for p in edge.discretize(count)]


def _off(shape, curve, way, count=60):
    """How far a shape is from a curve at most, seen along a direction."""
    wall = curve.translated(V(way) * -200).extrude(V(way) * 400)
    return max(wall.distToShape(Part.Vertex(p))[0]
               for p in _places(shape, count))


# -- Two-View Curve ----------------------------------------------------------


def _two(doc, one, two, **settings):
    return Tool(doc, "two_view_curve", Curve1=one, Curve2=two, **settings)


def test_two_lines_make_a_line(doc):
    out = _two(doc, _line(doc, (0, 0, 0), (10, 5, 0)),
               _line(doc, (0, 0, 0), (10, 0, 4)),
               Direction1=_along(doc, UP), Direction2=_along(doc, ASIDE))
    edge, = out.shape.Edges
    assert isinstance(edge.Curve, Part.Line) and not out.keys
    assert out.near(0, 0, 0) < 1e-9 and out.near(10, 5, 4) < 1e-9
    assert edge.Length == pytest.approx(math.sqrt(141), abs=1e-9)
    assert out.finding == "Exact"


@pytest.mark.parametrize("high, kind", ((10, Part.Circle), (4, Part.Ellipse)))
def test_a_round_view_and_a_straight_one_make_an_exact_curve(doc, high,
                                                             kind):
    """The circle lies in a tilted plane: then its view from above is an
    ellipse, and the other way round."""
    above = Part.Ellipse(V(), 10 * math.hypot(1, high / 10) if high == 10
                         else 10, 10).toShape()
    if high == 10:      # an ellipse that is a circle seen at 45 degrees
        long = Part.Ellipse(V(0, 10 * math.sqrt(2), 0), V(10, 0, 0), V())
        above = long.toShape()
    else:
        above = Part.makeCircle(10)
    out = _two(doc, _put(doc, above),
               _line(doc, (-20, 0, -2 * high), (20, 0, 2 * high)),
               Direction2=_along(doc, ASIDE))
    edge, = out.shape.Edges
    assert isinstance(edge.Curve, kind) and out.shape.isClosed()
    assert "Exact" in out.finding
    if kind is Part.Circle:
        assert edge.Curve.Radius == pytest.approx(10 * math.sqrt(2))
    assert _off(out.shape, above, UP) < 1e-7
    assert all(abs(p.z - high / 10 * p.x) < 1e-9 for p in _places(out.shape))


def test_a_spline_and_a_line_keep_the_poles(doc):
    above = _curve((0, 0, 0), (5, 3, 0), (12, -2, 0), (20, 4, 0))
    out = _two(doc, _put(doc, above), _line(doc, (0, 0, 0), (20, 0, 10)),
               Direction2=_along(doc, ASIDE))
    poles = out.shape.Edges[0].Curve.getPoles()
    assert len(poles) == len(above.Curve.getPoles())
    for p, q in zip(poles, above.Curve.getPoles()):
        assert (p - V(q.x, q.y, q.x / 2)).Length < 1e-9


def test_two_circles_of_one_size_make_ellipses(doc):
    rings = [_put(doc, Part.makeCircle(10, V(), way)) for way in (UP, ASIDE)]
    out = _two(doc, *rings, AllSolutions=True)
    assert [type(e.Curve) for e in out.shape.Edges] == [Part.Ellipse] * 2
    for p in _places(out.shape):
        assert abs(abs(p.y) - abs(p.z)) < 1e-9
        assert math.hypot(p.x, p.y) == pytest.approx(10, abs=1e-9)


def test_two_circles_of_different_size(doc):
    rings = [_put(doc, Part.makeCircle(r, V(0, 0, z), way))
             for r, z, way in ((10, 4, UP), (6, 0, ASIDE))]
    out = _two(doc, *rings)
    assert out.shape.isClosed() and len(out.shape.Edges) == 1
    assert "2 solutions: 0 to 1" in out.finding
    for p in _places(out.shape, 200):
        assert math.hypot(p.x, p.y) == pytest.approx(10, abs=1e-5)
        assert math.hypot(p.x, p.z) == pytest.approx(6, abs=1e-5)
    side = out.shape.BoundBox.Center.y
    out.obj.Solution = 1
    doc.recompute()
    assert out.obj.Shape.BoundBox.Center.y * side < 0
    out.obj.AllSolutions = True
    doc.recompute()
    assert len(out.obj.Shape.Wires) == 2
    assert out.obj.Proxy.unused(out.obj) == {"Solution"}


def test_the_closest_solution_comes_first(doc):
    """Both halves show as much of the two circles; the one on the side of
    the second circle is the first."""
    for y in (-30, 30):
        out = _two(doc, _put(doc, Part.makeCircle(10)),
                   _put(doc, Part.makeCircle(6, V(0, y, 0), ASIDE)))
        assert out.shape.BoundBox.Center.y * y > 0


def test_splines_stay_on_both_views(doc):
    above = _curve((0, 0, 0), (5, 3, 0), (12, -2, 0), (20, 4, 0))
    side = _curve((-3, 0, 1), (6, 0, 4), (12, 0, -3), (18, 0, 4))
    out = _two(doc, _put(doc, above), _put(doc, side))
    assert _off(out.shape, above, UP) < 1.5e-5
    assert _off(out.shape, side, ASIDE) < 1.5e-5
    box = out.shape.BoundBox
    assert box.XMin == pytest.approx(0, abs=1e-5)
    assert box.XMax == pytest.approx(18, abs=1e-5)
    assert "% of the first curve" in out.finding


def test_slanted_directions(doc):
    above = _curve((0, 0, 0), (5, 3, 0), (12, -2, 0), (20, 4, 0))
    side = _curve((0, 0, 1), (6, 0, 4), (12, 0, -3), (20, 0, 4))
    ways = V(0.2, 0.3, 1).normalize(), V(0.1, 1, -0.2).normalize()
    out = _two(doc, _put(doc, above), _put(doc, side),
               Direction1=_along(doc, ways[0]),
               Direction2=_along(doc, ways[1]))
    assert _off(out.shape, above, ways[0]) < 1.5e-5
    assert _off(out.shape, side, ways[1]) < 1.5e-5


def test_corners_of_both_views_are_corners(doc):
    out = _two(doc, _line(doc, (0, 0, 0), (5, 5, 0), (10, 0, 0)),
               _line(doc, (0, 0, 0), (3, 0, 6), (10, 0, 0)))
    corners = sorted(tuple(round(x, 6) for x in v.Point)
                     for v in out.shape.Vertexes)
    assert corners == [(0, 0, 0), (3, 3, 6), (5, 5, round(30 / 7, 6)),
                       (10, 0, 0)]
    assert all(isinstance(e.Curve, Part.Line) for e in out.shape.Edges)


def test_a_step_across_makes_a_straight_line(doc):
    """Where one view runs straight across, so does the result; where both
    do, a straight line joins what comes before and after."""
    step = _line(doc, (0, 0, 0), (5, 0, 0), (5, 5, 0), (10, 5, 0))
    out = _two(doc, step, _line(doc, (0, 0, 0), (10, 0, 5)),
               Direction2=_along(doc, ASIDE))
    assert out.shape.Length == pytest.approx(5 + 2 * math.hypot(5, 2.5))
    out = _two(doc, step, _line(doc, (0, 0, 0), (5, 0, 0), (5, 0, 3),
                                (10, 0, 3)))
    assert out.shape.Length == pytest.approx(10 + math.hypot(5, 3))
    assert len(out.shape.Edges) == 3


def test_a_sketch_is_seen_square_to_its_plane(doc):
    """Also one that holds a straight line only, which lies in many."""
    sketches = []
    for turn, ends in ((App.Rotation(), (V(), V(10, 5, 0))),
                       (App.Rotation(AHEAD, 90), (V(), V(10, 4, 0)))):
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(*ends))
        sketch.Placement = App.Placement(V(), turn)
        sketches.append((sketch, [""]))
    doc.recompute()
    out = _two(doc, *sketches)
    assert out.near(10, 5, 4) < 1e-7 and out.near(0, 0, 0) < 1e-7


def test_what_two_views_do_not_say_is_refused_in_words(doc):
    ring = _put(doc, Part.makeCircle(10))
    line = _line(doc, (20, 0, 0), (30, 0, 5))
    assert _two(doc, ring, line).keys == ["direction-needed"]
    out = _two(doc, ring, _put(doc, Part.makeCircle(3, V(0, 0, 8))))
    assert out.keys == ["views-parallel"]
    out = _two(doc, ring, line, Direction2=_along(doc, ASIDE))
    issue, = out.obj.Proxy.issues()
    assert issue.key == "views-apart" and "10 mm between" in issue.message
    # both straight across what the two views share
    out = _two(doc, _line(doc, (0, 0, 0), (0, 5, 0)),
               _line(doc, (0, 0, 0), (0, 0, 5)),
               Direction1=_along(doc, UP), Direction2=_along(doc, ASIDE))
    assert out.keys == ["views-edge-on"]
    # a curve that is only a point from there
    out = _two(doc, _line(doc, (0, 0, 0), (0, 0, 5)), ring,
               Direction1=_along(doc, UP), Direction2=_along(doc, ASIDE))
    assert out.keys == ["seen-as-point"]


@pytest.mark.parametrize("points, beyond", (
    (((45, 0, 30), (45, 0, 60)), None),
    (((60, 0, 30), (45, 0, 30), (45, 0, 60)), 15),     # partly back
    (((60, 0, 30), (30, 0, 30), (40, 0, 60)), 30),     # all the way back
    (((60, 0, 30), (10, 0, 30), (10, 0, 60)), 30),     # and further
))
def test_a_view_that_runs_out_and_straight_back_is_told(doc, points, beyond):
    out = _two(doc, _line(doc, (0, 0, 0), (30, 0, 30), *points),
               _line(doc, (0, 0, 0), (0, 30, 60)),
               Direction1=_along(doc, ASIDE), Direction2=_along(doc, AHEAD))
    assert out.shape.isValid()
    if beyond is None:
        assert out.keys == []
        return
    issue, = out.obj.Proxy.issues()
    assert issue.key == "view-doubles-back"
    assert f"first curve runs out by {beyond} mm" in issue.message


# -- Polyline ----------------------------------------------------------------

SQUARE = ((0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0))


def _polyline(doc, *points, **settings):
    return Tool(doc, "polyline", Points=[
        (_put(doc, Part.Vertex(V(*p)))[0], [""]) for p in points], **settings)


def _kinds(shape):
    return [type(edge.Curve).__name__ for edge in shape.Edges]


def _smooth(wire, closed=False):
    """Do all edges go on without a corner?"""
    edges = wire.OrderedEdges
    ends = []
    for edge in edges:
        a, b = edge.ParameterRange
        ways = edge.tangentAt(a), edge.tangentAt(b)
        ends.append(ways if edge.Orientation == "Forward"
                    else (-ways[1], -ways[0]))
    pairs = zip(ends, ends[1:] + ends[:1] if closed else ends[1:])
    return all(a[1].getAngle(b[0]) < 1e-6 for a, b in pairs)


def test_a_polyline_goes_from_point_to_point(doc):
    out = _polyline(doc, *SQUARE)
    assert _kinds(out.shape) == ["Line"] * 3 and not out.keys
    assert out.shape.Length == pytest.approx(30)
    assert out.finding == "30.00 mm long"
    out.obj.Closed = True
    doc.recompute()
    assert out.obj.Shape.isClosed()
    assert out.obj.Shape.Length == pytest.approx(40)


def test_one_radius_for_all_corners_and_others_for_some(doc):
    out = _polyline(doc, *SQUARE, Radius=2, Closed=True)
    assert _kinds(out.shape).count("Circle") == 4
    assert out.shape.Length == pytest.approx(40 - 16 + 4 * math.pi)
    assert _smooth(out.shape, closed=True)
    out = _polyline(doc, *SQUARE, Radius=2, Closed=True, OwnCorners=[1, 3],
                    OwnRadii=[0.0, 5.0])
    radii = sorted(e.Curve.Radius for e in out.shape.Edges
                   if isinstance(e.Curve, Part.Circle))
    assert radii == pytest.approx([2, 2, 5])
    assert out.near(0, 0, 0) < 1e-9     # this one stays sharp


def test_arcs_that_fill_the_lines_meet_each_other(doc):
    out = _polyline(doc, *SQUARE, Radius=5, Closed=True)
    assert _kinds(out.shape) == ["Circle"] * 4 and out.shape.isClosed()
    assert out.shape.Length == pytest.approx(10 * math.pi)


@pytest.mark.parametrize("closed", (False, True))
def test_a_radius_without_room_is_told_with_the_largest_one(doc, closed):
    points = ((0, 0, 0), (10, 0, 0), (13, 8, 2), (0, 12, 5), (-4, 3, 0))
    out = _polyline(doc, *points, Radius=6, Closed=closed)
    assert out.keys == ["radius-too-large"] and out.shape.isNull()
    message = out.obj.Proxy.issues()[0].message
    most = float(message.split("For all corners, it is ")[1].split()[0])
    for radius, fits in ((most, True), (most * 1.001, False)):
        out.obj.Radius = radius
        doc.recompute()
        assert (not out.obj.Proxy.issues()) == fits
    # and for one corner, with the others as they are
    out = _polyline(doc, *points, Radius=0.5, Closed=closed,
                    OwnCorners=[3], OwnRadii=[50.0])
    message = out.obj.Proxy.issues()[0].message
    assert message.startswith("point 3: there is no room for a radius of 50")
    most = float(message.split("The largest one is ")[1].split()[0])
    for radius, fits in ((most, True), (most * 1.001, False)):
        out.obj.OwnRadii = [radius]
        doc.recompute()
        assert (not out.obj.Proxy.issues()) == fits


def test_a_radius_whose_neighbours_take_all_the_room(doc):
    points = ((0, 0, 0), (10, 0, 0), (10, 10, 0), (20, 10, 0))
    out = _polyline(doc, *points, Radius=12)
    message = out.obj.Proxy.issues()[0].message
    assert message.startswith("point 2") and "next to point 3" in message
    most = float(message.split("all of them is ")[1].split()[0])
    assert most == 5
    out.obj.Radius = most
    doc.recompute()
    assert not out.obj.Proxy.issues()
    assert _smooth(out.obj.Shape)


def test_points_at_one_place_count_once(doc):
    out = _polyline(doc, (0, 0, 0), (5, 0, 0), (5, 0, 0), (5, 5, 0), Radius=1)
    assert out.keys == ["points-coincide"]
    assert "points 2 and 3" in out.obj.Proxy.issues()[0].message
    assert _kinds(out.shape) == ["Line", "Circle", "Line"]
    # the first one at the end again: closed
    out = _polyline(doc, *SQUARE, SQUARE[0], Radius=1)
    assert out.shape.isClosed() and not out.keys
    assert _kinds(out.shape).count("Circle") == 4


def test_corners_that_do_not_turn_or_turn_back(doc):
    out = _polyline(doc, (0, 0, 0), (5, 0, 0), (10, 0, 0), (10, 9, 0),
                    Radius=3)
    assert _kinds(out.shape) == ["Line", "Line", "Circle", "Line"]
    back = (0, 0, 0), (5, 0, 0), (2, 0, 0)
    assert _polyline(doc, *back).keys == ["polyline-back"]
    out = _polyline(doc, *back, Radius=1)
    assert out.keys == ["radius-too-large"]
    assert "no radius fits" in out.obj.Proxy.issues()[0].message


def test_too_few_points(doc):
    assert _polyline(doc, (0, 0, 0)).keys == ["input-missing"]
    out = _polyline(doc, (0, 0, 0), (5, 0, 0), Closed=True)
    assert out.keys == ["polyline-too-short"]


def test_radii_stay_with_their_points(doc):
    from freecad.GenSurf.features import polyline as model
    obj = _polyline(doc, *SQUARE).obj
    model.set_radius(obj, 1, 2.0)
    model.set_radius(obj, 2, 3.0)
    new = _put(doc, Part.Vertex(V(5, -3, 0)))[0]
    model.insert_point(obj, 1, (new, ""))
    assert model.radius_entries(obj) == {3: 2.0, 4: 3.0}
    model.remove_point(obj, 2)
    assert model.radius_entries(obj) == {3: 3.0}
    assert len(model.point_entries(obj)) == 4
    model.set_radius(obj, 2, None)
    assert model.radius_entries(obj) == {}


# -- Spiral ------------------------------------------------------------------


def _spiral(doc, **settings):
    settings.setdefault("Center", _put(doc, Part.Vertex(V(1, 2, 3))))
    return Tool(doc, "spiral", **settings)


def _radius(shape, share, center=V(1, 2, 3)):
    edge, = shape.Edges
    a, b = edge.ParameterRange
    return (edge.valueAt(a + share * (b - a)) - center).Length


def _length(shape):
    """Measured with many straight steps, and their error taken off."""
    edge, = shape.Edges
    a, b = edge.ParameterRange
    sums = []
    for count in (4000, 8000):
        points = [edge.valueAt(a + (b - a) * i / count)
                  for i in range(count + 1)]
        sums.append(sum(p.distanceToPoint(q)
                        for p, q in zip(points, points[1:])))
    return sums[1] + (sums[1] - sums[0]) / 3


def test_a_spiral_with_turns_evenly_apart(doc):
    out = _spiral(doc, StartRadius=10, EndRadius=50, Turns=5)
    assert not out.keys
    for share in (0, 0.1, 0.37, 0.5, 0.93, 1):
        assert _radius(out.shape, share) == pytest.approx(10 + 40 * share,
                                                          abs=1e-7)
    assert out.shape.BoundBox.ZLength < 1e-7
    assert "8.00 mm from turn to turn" in out.finding
    edge, = out.shape.Edges
    assert (edge.valueAt(edge.FirstParameter) - V(11, 2, 3)).Length < 1e-9
    assert edge.tangentAt(edge.FirstParameter).y > 0.9   # counterclockwise


@pytest.mark.parametrize("mode", (
    "Pitch and turns", "Pitch and end radius", "Pitch and length",
    "End radius and length"))
@pytest.mark.parametrize("way", ("Outward", "Inward"))
def test_all_modes_say_the_same_spiral(doc, mode, way):
    """The sizes that one spiral tells of make the same one again."""
    radii = (10, 50) if way == "Outward" else (50, 10)
    first = _spiral(doc, StartRadius=radii[0], EndRadius=radii[1], Turns=4)
    sizes = dict(Pitch=10, Turns=4, EndRadius=radii[1],
                 Length=_length(first.shape), Way=way)
    other = _spiral(doc, StartRadius=radii[0], Mode=mode, **sizes)
    assert not other.keys
    for share in (0.0, 0.3, 0.8, 1.0):
        points = [e.valueAt(a + share * (b - a)) for e in (
            first.shape.Edges[0], other.shape.Edges[0])
            for a, b in (e.ParameterRange,)]
        assert points[0].distanceToPoint(points[1]) < 1e-5


@pytest.mark.parametrize("growth", ("Even", "Smooth", "Proportional"))
def test_the_length_that_is_asked_for(doc, growth):
    out = _spiral(doc, Mode="End radius and length", StartRadius=10,
                  EndRadius=40, Length=700, Growth=growth)
    assert _length(out.shape) == pytest.approx(700, abs=1e-4)
    assert _radius(out.shape, 1) == pytest.approx(40, abs=1e-7)


def test_growth(doc):
    """Smooth goes on like a circle at both ends; Proportional crosses
    every line from the center at the same angle."""
    smooth = _spiral(doc, StartRadius=10, EndRadius=40, Turns=3,
                     Growth="Smooth").shape.Edges[0]
    for at, r in zip(smooth.ParameterRange, (10, 40)):
        assert smooth.curvatureAt(at) == pytest.approx(1 / r, rel=1e-4)
        arm = smooth.valueAt(at) - V(1, 2, 3)
        assert abs(smooth.tangentAt(at).dot(arm)) / r < 1e-5
    even = _spiral(doc, StartRadius=10, EndRadius=40, Turns=3).shape.Edges[0]
    arm = even.valueAt(even.FirstParameter) - V(1, 2, 3)
    assert abs(even.tangentAt(even.FirstParameter).dot(arm)) / 10 > 0.1
    same = _spiral(doc, StartRadius=10, EndRadius=40, Turns=3,
                   Growth="Proportional")
    edge, = same.shape.Edges
    a, b = edge.ParameterRange
    angles = [edge.tangentAt(a + s * (b - a)).getAngle(
        edge.valueAt(a + s * (b - a)) - V(1, 2, 3))
        for s in (0.05, 0.4, 0.77)]
    assert max(angles) - min(angles) < 1e-6
    assert _radius(same.shape, 1 / 3) == pytest.approx(10 * 4 ** (1 / 3),
                                                       abs=1e-5)


def test_where_it_starts_and_which_way_round(doc):
    wall = _put(doc, Part.makePlane(20, 20, V(5, 0, 0), AHEAD), "Face1")
    out = _spiral(doc, Support=wall, StartPoint=_put(
        doc, Part.Vertex(V(9, 2, 9))), EndRadius=20, Turns=1)
    box = out.shape.BoundBox
    assert box.XLength < 1e-7 and box.XMin == pytest.approx(1)
    assert out.near(1, 2, 9) < 1e-7     # the point, seen on the plane
    assert out.obj.Proxy.unused(out.obj) >= {"StartRadius", "StartAngle"}
    for way, sign in (("Counterclockwise", 1), ("Clockwise", -1)):
        edge, = _spiral(doc, StartAngle=90, Orientation=way).shape.Edges
        start = edge.FirstParameter
        assert (edge.valueAt(start) - V(1, 12, 3)).Length < 1e-7
        assert edge.tangentAt(start).x * sign < 0


def test_spirals_that_cannot_be(doc):
    for key, settings in (
            ("center-reached", dict(Mode="Pitch and turns", Way="Inward",
                                    StartRadius=20, Pitch=8, Turns=3)),
            ("center-reached", dict(Mode="Pitch and length", Way="Inward",
                                    StartRadius=20, Length=900)),
            ("length-too-short", dict(Mode="End radius and length",
                                      Length=39)),
            ("radius-same", dict(Mode="Pitch and end radius", EndRadius=10)),
            ("radius-zero", dict(Growth="Proportional", StartRadius=0)),
            ("too-many-turns", dict(Turns=1e5)),
            ("size-zero", dict(Turns=0))):
        assert _spiral(doc, **settings).keys == [key]
    out = _spiral(doc, StartRadius=0, EndRadius=30, Turns=3)
    assert not out.keys and out.near(1, 2, 3) < 1e-9


def test_another_mode_keeps_the_spiral(doc):
    obj = _spiral(doc, StartRadius=10, EndRadius=50, Turns=5).obj
    before = obj.Shape.Length
    for mode in ("Pitch and length", "Pitch and turns",
                 "End radius and length", "End radius and turns"):
        obj.Mode = mode
        obj.Proxy.mode_chosen(obj)
        doc.recompute()
        assert obj.Shape.Length == pytest.approx(before, abs=1e-4)
