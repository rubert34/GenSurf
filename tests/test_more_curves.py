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
