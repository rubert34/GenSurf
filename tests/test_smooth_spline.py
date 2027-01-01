"""Spline, algorithm 2: the curvature is continuous at points with a
tangent and where a closed spline joins."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf.features import make_loft, make_spline
from freecad.GenSurf.features import spline as model
from freecad.GenSurf.features.smooth_spline import through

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


# -- tangents along a face, typed directions -------------------------------


def direction_at(sp, point):
    curve = sp.Shape.Edges[0].Curve
    d = curve.getD1(at(curve, point))[1]
    return d.normalize()


def shape_object(doc, shape, name):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


@pytest.mark.parametrize("face, normal", [
    (Part.makePlane(200, 200, V(-50, -50, 0), V(0, 0, 1)), V(0, 0, 1)),
    (Part.makePlane(200, 200, V(30, 20, 0), V(1, 2, 3)), V(1, 2, 3)),
    (Part.makeSphere(math.hypot(30, 20)).Faces[0], V(30, 20, 0)),
    (Part.makeCylinder(20, 100, V(0, 0, 0), V(1, 0, 0)).Faces[0],
     V(0, 1, 0))],
    ids=["plane", "tilted plane", "sphere", "cylinder"])
@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
def test_tangent_along_a_face(doc, face, normal, closed):
    """In the face, and there as close as possible to where the spline
    heads by itself."""
    points = [V(0, 0, 8), WAVY[1], V(60, 10, -9), WAVY[3]]
    free = direction_at(feature(doc, points, closed=closed), points[1])
    sp = feature(doc, points, closed=closed)
    ref = shape_object(doc, face, "Face")
    model.set_tangent(sp, 1, (ref, "Face1"))
    doc.recompute()
    normal = V(normal).normalize()
    leaving = direction_at(sp, points[1])
    assert abs(leaving.dot(normal)) == pytest.approx(1.0)  # right angle

    model.set_along(sp, 1, True)
    doc.recompute()
    assert sp.isValid()
    d = direction_at(sp, points[1])
    assert abs(d.dot(normal)) < 1e-6
    best = (free - normal * free.dot(normal)).normalize()
    assert (d - best).Length < 1e-6
    assert worst_jump(sp.Shape.Edges[0].Curve) < 1e-5

    model.reverse_tangent(sp, 1)
    model.set_tension(sp, 1, 2.0)
    doc.recompute()
    assert (direction_at(sp, points[1]) + best).Length < 1e-6
    assert list(sp.TangentAlong) == [2] and list(sp.Tensions) == [-2.0]


def test_no_direction_along_a_face_met_at_a_right_angle(doc):
    sp = feature(doc, [V(0, 0, 0), V(0, 0, 10), V(0, 0, 30)])
    ref = shape_object(doc, Part.makePlane(9, 9), "Face")
    model.set_tangent(sp, 1, (ref, "Face1"))
    model.set_along(sp, 1, True)
    doc.recompute()
    assert not sp.isValid()
    assert [i.key for i in sp.Proxy.issues()] == ["tangent-undefined"]


def test_typed_direction(doc):
    sp = feature(doc, WAVY)
    model.set_direction(sp, 1, V(0, 5, 0))
    model.set_tension(sp, 1, 1.5)
    doc.recompute()
    curve = sp.Shape.Edges[0].Curve
    d = curve.getD1(at(curve, WAVY[1]))[1]
    assert (d - V(0, 1.5, 0)).Length < 1e-6  # only its direction counts
    assert worst_jump(curve) < 1e-5
    model.reverse_tangent(sp, 1)
    doc.recompute()
    assert (direction_at(sp, WAVY[1]) + V(0, 1, 0)).Length < 1e-6
    model.set_direction(sp, 1, V(1, 0, 0))  # as written, not reversed
    doc.recompute()
    assert (direction_at(sp, WAVY[1]) - V(1, 0, 0)).Length < 1e-6
    assert list(sp.TypedTensions) == [1.5]


def test_typed_directions_in_old_splines(doc):
    """The older curve takes the same tangents."""
    sp = feature(doc, WAVY)
    sp.GenSurfAlgo = 1
    model.set_direction(sp, 1, V(1, 0, 0))
    doc.recompute()
    assert sp.isValid() and sp.Shape.Edges[0].Curve.Degree == 3
    assert (direction_at(sp, WAVY[1]) - V(1, 0, 0)).Length < 1e-6


def test_every_kind_of_tangent_moves_with_its_point(doc):
    sp = feature(doc, WAVY, {0: 1.0})
    ref = shape_object(doc, Part.makePlane(9, 9), "Face")
    model.set_tangent(sp, 1, (ref, "Face1"))
    model.set_along(sp, 1, True)
    model.set_direction(sp, 3, V(0, 1, 0))
    extra = shape_object(doc, Part.Vertex(V(-20, 0, 0)), "Extra")
    model.insert_point(sp, 0, (extra, "Vertex1"))
    assert list(sp.TangentRows) == [2, 3] and list(sp.TangentAlong) == [3]
    assert list(sp.TypedRows) == [5]
    doc.recompute()
    assert sp.isValid()
    model.remove_point(sp, 2)
    assert list(sp.TangentRows) == [2] and list(sp.TangentAlong) == []
    assert list(sp.TypedRows) == [4]
    # one tangent per point: the last one given counts
    model.set_direction(sp, 1, V(0, 0, 1))
    assert not sp.TangentRows and list(sp.TypedRows) == [2, 4]
    model.set_tangent(sp, 1, (ref, "Face1"))
    assert list(sp.TangentRows) == [2] and list(sp.TypedRows) == [4]
    model.clear_tangent(sp, 3)
    assert not sp.TypedRows and not sp.TypedDirections


def test_an_axis_of_the_document_gives_a_direction(doc):
    part = doc.addObject("App::Part", "Part")
    doc.recompute()
    axis = next(o for o in part.Origin.OriginFeatures
                if o.Name.startswith("Y_Axis"))
    sp = feature(doc, WAVY)
    model.set_tangent(sp, 1, (axis, ""))
    doc.recompute()
    assert sp.isValid()
    assert (direction_at(sp, WAVY[1]) - V(0, 1, 0)).Length < 1e-6


@pytest.mark.parametrize("text, expected", [
    ("0, 1, 0", (0, 1, 0)), ("1 0.5 -2", (1, .5, -2)),
    ("1;2;3", (1, 2, 3)), (" 1e1,0,0 ", (10, 0, 0))])
def test_reading_a_typed_direction(text, expected):
    assert tuple(model.read_direction(text)) == expected
    assert tuple(model.read_direction(
        model.direction_text(V(*expected)))) == expected


@pytest.mark.parametrize("text", ["", "1, 2", "a, b, c", "0, 0, 0",
                                  "1, 2, 3, 4"])
def test_a_typed_direction_that_makes_no_sense(text):
    with pytest.raises(model.GSFeatureError):
        model.read_direction(text)
