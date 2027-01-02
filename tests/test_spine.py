"""Spine between rails: as far from one as from the other, a corner only where
both rails have one, and long enough for both; and across planes, closed."""

import math
import random

import numpy as np

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

from test_found_faults import V, Tool, _put


def _spline(*points, closed=False):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points], PeriodicFlag=closed)
    return Part.Wire([curve.toShape()])


def _lines(*points):
    return Part.makePolygon([V(*p) for p in points])


def _arc(radius, start, end, z=0.0):
    return Part.Wire([Part.makeCircle(radius, V(0, 0, z), V(0, 0, 1), start,
                                      end)])


def _between(doc, one, two, **settings):
    return Tool(doc, "spine_curve", SpineType="Between rails",
                Rail1=_put(doc, one, "Edge1" if len(one.Edges) == 1 else ""),
                Rail2=_put(doc, two, "Edge1" if len(two.Edges) == 1 else ""),
                **settings)


def _keys(out):
    return [i.key for i in out.obj.Proxy.issues()]


def _ends(out):
    edges = out.shape.Edges
    return edges[0].valueAt(edges[0].FirstParameter), edges[-1].valueAt(
        edges[-1].LastParameter)


def _distance(wire, place):
    return Part.Vertex(place).distToShape(wire)[0]


def test_between_parallel_lines_and_arcs_it_is_exact(doc):
    out = _between(doc, _lines((0, 0, 0), (100, 0, 0)),
                   _lines((100, 20, 0), (0, 20, 0)))   # the other way round
    assert isinstance(out.shape.Edges[0].Curve, Part.Line)
    first, last = _ends(out)
    assert first.distanceToPoint(V(0, 10, 0)) < 1e-9
    assert last.distanceToPoint(V(100, 10, 0)) < 1e-9
    out = _between(doc, _arc(50, 0, 120), _arc(80, 0, 120, 30))
    circle = out.shape.Edges[0].Curve
    assert isinstance(circle, Part.Circle)
    assert circle.Radius == pytest.approx(65, abs=1e-7)
    assert circle.Location.distanceToPoint(V(0, 0, 15)) < 1e-7


def test_not_by_length(doc):
    """One rail runs in waves: halfway by length would drift off."""
    wave = _spline(*[(x, 2 * math.sin(x / 8), 0) for x in range(0, 101, 5)])
    line = _lines((-5, 30, 0), (110, 30, 0))
    out = _between(doc, wave, line, FullLength=False)
    edge = out.shape.Edges[0]
    for share in np.linspace(0.02, 0.98, 25):
        place = edge.valueAt(edge.getParameterByLength(share * edge.Length))
        assert _distance(wave, place) == pytest.approx(
            _distance(line, place), abs=5e-5)


@pytest.mark.parametrize("ratio", (0.0, 0.25, 1.0))
def test_ratio(doc, ratio):
    one, two = _arc(50, 0, 90), _arc(80, 0, 90)
    out = _between(doc, one, two, Ratio=ratio)
    assert out.shape.Edges[0].Curve.Radius == pytest.approx(50 + 30 * ratio)


def test_ratio_outside_is_refused(doc):
    out = _between(doc, _arc(50, 0, 90), _arc(80, 0, 90), Ratio=1.5)
    assert _keys(out) == ["spine-ratio"]


def test_corners_that_face_each_other_give_a_corner(doc):
    out = _between(doc, _lines((0, 0, 0), (100, 0, 0), (100, 100, 0)),
                   _lines((0, 30, 0), (70, 30, 0), (70, 100, 0)))
    assert len(out.shape.Edges) == 2
    assert out.near(85, 15, 0) < 1e-7
    assert out.shape.Length == pytest.approx(170)
    assert "corner" in out.obj.Proxy.finding


def test_rings_with_corners(doc):
    def ring(x, y):
        return _lines((x, y, 0), (100 - x, y, 0), (100 - x, 60 - y, 0),
                      (x, 60 - y, 0), (x, y, 0))
    out = _between(doc, ring(0, 0), ring(20, 20))
    assert out.shape.isClosed() and len(out.shape.Edges) == 4
    assert out.shape.Length == pytest.approx(240)


def test_a_corner_of_one_rail_is_passed_smoothly(doc):
    out = _between(doc, _lines((0, 0, 0), (100, 0, 0), (100, 100, 0)),
                   _spline((0, 30, 0), (50, 32, 0), (68, 50, 0), (70, 100, 0)))
    assert _keys(out) == ["spine-tight"]
    edges = out.shape.Edges
    ways = [e.tangentAt(t) for e in edges for t in np.linspace(
        e.FirstParameter, e.LastParameter, 400)]
    assert max(math.degrees(a.getAngle(b))
               for a, b in zip(ways, ways[1:])) < 6


def test_full_length(doc):
    """Planes across its ends have passed the ends of both rails."""
    one, two = _lines((0, 0, 0), (100, 0, 0)), _lines((30, 20, 0), (60, 20, 0))
    out = _between(doc, one, two)
    assert [p.x for p in _ends(out)] == pytest.approx([0, 100])
    assert "rail 1" in out.obj.Proxy.finding
    out = _between(doc, one, two, FullLength=False)
    assert [p.x for p in _ends(out)] == pytest.approx([30, 60])


def test_direction_follows_rail_1(doc):
    one, two = _arc(50, 0, 90), _arc(80, 0, 90)
    first, last = _ends(_between(doc, one, two))
    assert first.distanceToPoint(V(65, 0, 0)) < 1e-7
    first, last = _ends(_between(doc, one, two, ReverseDirection=True))
    assert first.distanceToPoint(V(0, 65, 0)) < 1e-7


def test_rails_that_only_cross_are_refused(doc):
    out = _between(doc, _lines((0, 0, 0), (100, 0, 0)),
                   _lines((50, -50, 30), (50, 50, 30)))
    assert _keys(out) == ["spine-apart"]


def test_closed_rails(doc):
    one = Part.Wire([Part.makeCircle(50)])
    out = _between(doc, one, Part.Wire([Part.makeCircle(80, V(0, 0, 40))]))
    assert out.shape.isClosed()
    assert out.shape.Edges[0].Curve.Radius == pytest.approx(65)
    two = Part.Wire([Part.Ellipse(V(0, 0, 40), 80, 70).toShape()])
    out = _between(doc, one, two)
    edge = out.shape.Edges[0]
    assert edge.isClosed()
    a, b = edge.FirstParameter, edge.LastParameter
    assert edge.tangentAt(a).getAngle(edge.tangentAt(b)) < 1e-6
    for t in np.linspace(a, b, 17):
        place = edge.valueAt(t)
        assert _distance(one, place) == pytest.approx(
            _distance(two, place), abs=1e-4)


@pytest.mark.parametrize("size", (0.01, 1.0, 5000.0))
def test_any_size(doc, size):
    def scaled(*points):
        return _spline(*[[size * x for x in p] for p in points])
    one = scaled((0, 0, 0), (1, .3, .1), (2, 0, 0), (3, .2, 0))
    two = scaled((0, .6, 0), (1, .8, .2), (2, .5, .1), (3, .8, 0))
    out = _between(doc, one, two)
    edges = out.shape.Edges
    edge = max(edges, key=lambda e: e.Length)
    for share in np.linspace(0.1, 0.9, 9):
        place = edge.valueAt(edge.getParameterByLength(share * edge.Length))
        assert _distance(one, place) == pytest.approx(
            _distance(two, place), abs=max(1e-6 * size, 1e-7))


def test_random_rails(doc):
    rolled = random.Random(7)
    for _ in range(12):
        shape = [rolled.uniform(-8, 8) for _ in range(6)]
        one, two = (_spline(*[
            (20 * i + rolled.uniform(-3, 3), y + off + rolled.uniform(-3, 3),
             rolled.uniform(-5, 5)) for i, y in enumerate(shape)])
            for off in (0, 20))
        out = _between(doc, one, two)
        assert set(_keys(out)) <= {"spine-tight"}
        assert out.shape.isValid()
        if _keys(out):
            continue
        edge = max(out.shape.Edges, key=lambda e: e.Length)
        for share in np.linspace(0.15, 0.85, 7):
            place = edge.valueAt(edge.getParameterByLength(
                share * edge.Length))
            assert _distance(one, place) == pytest.approx(
                _distance(two, place), abs=5e-5)


def test_what_was_selected_decides_the_type(doc):
    tool = Tool(doc, "spine_curve").obj
    one = _put(doc, _lines((0, 0, 0), (100, 0, 0)))[0]
    two = _put(doc, _arc(80, 0, 90))[0]
    tool.Proxy.adopt(tool, [(one, "Edge1"), (two, "Edge1")])
    assert tool.SpineType == "Between rails"
    assert tool.Rail1[0] is one and tool.Rail2[0] is two
    tool = Tool(doc, "spine_curve").obj
    rings = [_put(doc, Part.Wire([Part.makeCircle(5, V(0, 0, z))]))[0]
             for z in (0, 30)]
    tool.Proxy.adopt(tool, [(r, "Edge1") for r in rings])
    assert tool.SpineType == "Across planes" and len(tool.Sections) == 2
    tool = Tool(doc, "spine_curve").obj
    box = _put(doc, Part.makeBox(10, 10, 10))[0]
    tool.Proxy.adopt(tool, [(box, "Face5"), (box, "Face6"),
                            (box, "Vertex1")])
    assert tool.SpineType == "Across planes" and tool.StartPoint[0] is box


def test_closed_across_planes(doc):
    planes = []
    for i in range(4):
        angle = math.pi / 2 * i
        x = V(math.cos(angle), math.sin(angle), 0)
        planes.append(_put(doc, Part.Face(Part.makePolygon([
            x * 40 + V(0, 0, -5), x * 60 + V(0, 0, -5), x * 60 + V(0, 0, 5),
            x * 40 + V(0, 0, 5), x * 40 + V(0, 0, -5)])))[0])
    for back in (False, True):
        out = Tool(doc, "spine_curve", Closed=True, ReverseDirection=back,
                   Sections=[(p, "Face1") for p in planes])
        edge = out.shape.Edges[0]
        assert edge.isClosed()
        start = edge.FirstParameter
        assert edge.valueAt(start).distanceToPoint(V(50, 0, 0)) < 1e-7
        assert edge.tangentAt(start).y == pytest.approx(-1 if back else 1)
        for p in planes:
            middle = p.Shape.CenterOfMass
            t = edge.Curve.parameter(middle)
            assert edge.valueAt(t).distanceToPoint(middle) < 1e-7
            normal = p.Shape.normalAt(0, 0)
            assert abs(edge.tangentAt(t).dot(normal)) > 1 - 1e-9


def test_a_loft_takes_it(doc):
    """What a spine is for."""
    one = _spline((0, 0, 0), (50, 20, 30), (100, -10, 10), (150, 10, 0))
    two = _spline((0, 40, 0), (50, 55, 15), (100, 30, 40), (150, 50, 0))
    spine = _between(doc, one, two).obj
    App.ActiveDocument.recompute()
    edge = Part.Wire(spine.Shape.Edges)
    assert edge.isValid() and edge.Length > 140


def _bends(curve, t, after):
    """The curvature vector just before or after a place."""
    if curve.isPeriodic() and abs(t - curve.FirstParameter) < 1e-12 \
            and not after:
        t = curve.LastParameter
    t += 1e-9 * (1 if after else -1) * (
        curve.LastParameter - curve.FirstParameter)
    first, second = curve.getDN(t, 1), curve.getDN(t, 2)
    return first.cross(second) * (1.0 / first.Length ** 3)


@pytest.mark.parametrize("closed", (False, True))
def test_across_planes_the_curvature_goes_on(doc, closed):
    planes = []
    for turn in range(0, 360 if closed else 200, 60):
        disc = doc.addObject("Part::Feature", "Section")
        place = App.Rotation(App.Vector(0, 0, 1), turn).multVec(
            App.Vector(50 + turn % 90 / 9, 0, turn % 80 / 10))
        disc.Shape = Part.makeFace(Part.Wire(Part.makeCircle(
            5, place, App.Rotation(App.Vector(0, 0, 1), turn).multVec(
                App.Vector(0, 1, 0.1)))))
        planes.append((disc, ["Face1"]))
    spine = features.make_spine_curve(doc)
    spine.SpineType = "Across planes"
    spine.Sections = planes
    spine.Closed = closed
    doc.recompute()
    curve, = (edge.Curve for edge in spine.Shape.Edges)
    knots = curve.getKnots()
    for t in knots[:-1] if closed else knots[1:-1]:
        before, after = _bends(curve, t, False), _bends(curve, t, True)
        assert (before - after).Length < 1e-4 * max(
            before.Length, after.Length, 1e-3)
    spine.GenSurfAlgo = 1
    spine.touch()
    doc.recompute()
    assert spine.Shape.isValid()
