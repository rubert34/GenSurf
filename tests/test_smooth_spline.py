"""Spline, algorithm 2: the curvature is continuous at points with a
tangent and where a closed spline joins."""

import math

import FreeCAD as App
import Part
import pytest

from gensurf.features import make_loft, make_spline
from gensurf.features import spline as model
from gensurf.features.smooth_spline import through

V = App.Vector
WAVY = [V(0, 0, 0), V(30, 20, 0), V(60, 10, 5), V(100, 30, 0)]
LOOP = WAVY + [V(50, -40, 0)]
UNEVEN = [V(0, 0, 0), V(10, 6, 0), V(100, 20, 0), V(110, 14, 0),
          V(200, 0, 0)]


def bend(curve, t):
    """Curvature vector: size and direction of the bend."""
    d1, d2 = curve.getD1(t)[1], curve.getD2(t)[2]
    return d1.cross(d2).cross(d1) * (1.0 / d1.Length ** 4)


def worst_jump(curve):
    lo, hi = curve.FirstParameter, curve.LastParameter
    e = 1e-8 * (hi - lo)
    jumps = [(bend(curve, t - e) - bend(curve, t + e)).Length
             for t in curve.getKnots()[1:-1]]
    if curve.isClosed():
        jumps.append((bend(curve, hi - e) - bend(curve, lo + e)).Length)
    return max(jumps, default=0.0)


def at(curve, point):
    t = curve.parameter(point)
    assert (curve.value(t) - point).Length < 1e-7
    return t


@pytest.mark.parametrize("points", [WAVY, UNEVEN], ids=["wavy", "uneven"])
@pytest.mark.parametrize("given", [
    {1: V(1, 0, 0)}, {1: V(3, 0, 0)}, {1: V(-1, 0, 0)}, {2: V(0, .5, 0)},
    {1: V(2, .5, 0), 2: V(2, -.5, 0)}, {0: V(0, 1, 0), 2: V(1, 0, 1)}],
    ids=["one", "strong", "reversed", "weak", "neighbours", "end and inner"])
def test_curvature_is_continuous_at_tangents(points, given):
    curve = through(points, given)
    for p in points:
        at(curve, p)
    for i, d in given.items():
        assert (curve.getD1(at(curve, points[i]))[1] - d).Length < 1e-6
    assert worst_jump(curve) < 1e-5


@pytest.mark.parametrize("points", [
    LOOP, UNEVEN, LOOP[:3], WAVY[:2],
    [V(50 * math.cos(a), 50 * math.sin(a), 0) for a in (0, 1.2, 2.2, 3.5, 5)]],
    ids=["loop", "uneven", "three points", "two points", "circle"])
@pytest.mark.parametrize("given", [
    {}, {0: V(0, 1, 0)}, {1: V(1, .3, 0)}, {0: V(0, 2, 0), 1: V(1, 0, 0)}],
    ids=["free", "at the joint", "inside", "both"])
def test_closed_loop_has_no_curvature_jump(points, given):
    if len(points) == 2 and not given:
        pytest.skip("a line there and back has no curvature to compare")
    curve = through(points, given, closed=True)
    assert curve.isPeriodic() and curve.isClosed()
    for p in points:
        at(curve, p)
    for i, d in given.items():
        assert (curve.getD1(at(curve, points[i]))[1] - d).Length < 1e-6
    assert worst_jump(curve) < 1e-5


def test_closed_loop_does_not_depend_on_its_first_point():
    a = through(LOOP, closed=True).toShape()
    b = through(LOOP[2:] + LOOP[:2], closed=True).toShape()
    assert max(a.distToShape(Part.Vertex(p))[0]
               for p in b.discretize(80)) < 1e-6


def test_a_tangent_changes_only_the_spans_beside_it():
    """Compared with the old curve, which has the same tangent."""
    points = [V(40 * i, 15 * math.sin(i), 0) for i in range(7)]
    old = Part.BSplineCurve()
    old.interpolate(Points=points,
                    Tangents=[V(1, 0, 0) if i == 3 else V()
                              for i in range(7)],
                    TangentFlags=[i == 3 for i in range(7)], Scale=False)
    new = through(points, {3: V(1, 0, 0)})
    knots = old.getKnots()
    assert new.getKnots() == pytest.approx(knots)
    moved = [max((old.value(a + (b - a) * k / 20)
                  - new.value(a + (b - a) * k / 20)).Length
                 for k in range(21)) for a, b in zip(knots, knots[1:])]
    assert max(moved[:2] + moved[4:]) < 1e-9
    assert 1e-4 < max(moved[2:4]) < 1.0


def test_a_strong_tangent_does_not_sharpen_the_bends():
    def tightest(curve):
        lo, hi = curve.FirstParameter, curve.LastParameter
        return max(curve.curvature(lo + (hi - lo) * (k + .5) / 800)
                   for k in range(800))
    old = Part.BSplineCurve()
    old.interpolate(Points=WAVY, Tangents=[V(), V(3, 0, 0), V(), V()],
                    TangentFlags=[False, True, False, False], Scale=False)
    assert tightest(through(WAVY, {1: V(3, 0, 0)})) < 1.05 * tightest(old)


# -- the feature -----------------------------------------------------------


def feature(doc, points, tangents=None, closed=False):
    picks = []
    for p in points:
        o = doc.addObject("Part::Feature", "P")
        o.Shape = Part.Vertex(p)
        picks.append((o, "Vertex1"))
    line = doc.addObject("Part::Feature", "L")
    line.Shape = Part.makeLine(V(0, 0, 0), V(10, 0, 0))
    sp = make_spline(doc)
    model.write_rows(sp, picks, {i: ((line, "Edge1"), t)
                                 for i, t in (tangents or {}).items()})
    sp.CloseSpline = closed
    doc.recompute()
    assert sp.isValid() and sp.Shape.isValid()
    return sp


@pytest.mark.parametrize("tangents, closed", [
    ({1: 1.0}, False), ({1: -2.0, 2: 1.0}, False), ({}, True),
    ({0: 1.0}, True)], ids=["inner", "two inner", "closed", "closed, joint"])
def test_old_splines_keep_their_shape_until_upgraded(doc, tangents, closed):
    sp = feature(doc, LOOP, tangents, closed)
    assert worst_jump(sp.Shape.Edges[0].Curve) < 1e-5
    sp.GenSurfAlgo = 1
    sp.touch()
    doc.recompute()
    old = sp.Shape.Edges[0].Curve
    assert old.Degree == 3 and worst_jump(old) > 1e-3
    sp.Proxy.upgrade_algorithm(sp)
    doc.recompute()
    assert worst_jump(sp.Shape.Edges[0].Curve) < 1e-5


@pytest.mark.parametrize("tangents", [{}, {0: 1.0, 3: 2.0}],
                         ids=["free", "both ends"])
def test_open_spline_without_inner_tangents_is_unchanged(doc, tangents):
    sp = feature(doc, WAVY, tangents)
    new = sp.Shape.Edges[0].Curve
    sp.GenSurfAlgo = 1
    sp.touch()
    doc.recompute()
    old = sp.Shape.Edges[0].Curve
    assert new.Degree == 3
    lo, hi = old.FirstParameter, old.LastParameter
    assert max((old.value(lo + (hi - lo) * k / 60)
                - new.value(lo + (hi - lo) * k / 60)).Length
               for k in range(61)) < 1e-9


def test_loft_finds_no_curvature_break_in_the_spline(doc):
    a = feature(doc, WAVY, {1: 1.0})
    b = feature(doc, [p + V(0, 0, 40) for p in WAVY], {2: 1.5})
    loft = make_loft(doc)
    loft.Sections = [(a, ""), (b, "")]
    loft.Matching = "At tangent & curvature breaks"
    doc.recompute()
    assert loft.isValid() and loft.Shape.isValid()
    assert len(loft.Shape.Faces) == 1
