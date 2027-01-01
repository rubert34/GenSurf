"""Extend: that what was there stays, that the two parts join as smoothly
as asked, and that the added part follows the rule it should and ends
where it should."""

import math

import FreeCAD as App
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_extend
from freecad.GenSurf.features.base import GenSurfError
from freecad.GenSurf.features.boundary_curves import free_boundary_edges
from freecad.GenSurf.features.continuation import (
    Slopes, grown_curve, grown_surface)
from freecad.GenSurf.features.continuity import breaks

V = App.Vector
MODES = ("Natural", "Tangent", "Curvature")


# -- helpers ----------------------------------------------------------------


def put(doc, shape, name="Source"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def edge_names(obj, test):
    return [f"Edge{i}" for i, e in enumerate(obj.Shape.Edges, 1) if test(e)]


def vertex_name(obj, point):
    return min((f"Vertex{i}" for i in range(1, len(obj.Shape.Vertexes) + 1)),
               key=lambda n: (obj.Shape.getElement(n).Point - point).Length)


def extend(obj, subs, **options):
    """A recomputed Extend with the given properties."""
    ex = make_extend(obj.Document)
    ex.Boundary = (obj, subs)
    for name, value in options.items():
        setattr(ex, name, value)
    assert_recomputes(obj.Document)
    return ex


def refused(obj, subs, **options):
    """The key of the error."""
    ex = make_extend(obj.Document)
    ex.Boundary = (obj, subs)
    for name, value in options.items():
        setattr(ex, name, value)
    with pytest.raises(GenSurfError) as caught:
        ex.Proxy.execute(ex)
    obj.Document.removeObject(ex.Name)
    return caught.value.key


def warnings(ex):
    return [issue.key for issue in ex.Proxy.issues()]


def along(edge, count=9):
    a, b = edge.ParameterRange
    return [edge.valueAt(a + (b - a) * i / (count - 1)) for i in range(count)]


def spline():
    curve = Part.BSplineCurve()
    curve.interpolate([V(0, 0, 0), V(5, 3, 0), V(12, 1, 2), V(20, 4, 0)])
    return curve


def wave():
    """A free-form surface 100 x 100."""
    points = [[V(20 * i, 20 * j, 8 * math.sin(i * .7) + 5 * math.cos(j * .6))
               for j in range(6)] for i in range(6)]
    surface = Part.BSplineSurface()
    surface.interpolate(points)
    return surface


def at_x(x):
    return lambda e: all(abs(p.x - x) < 1e-6 for p in along(e, 5))


def covers(shape, points):
    return max(shape.distToShape(Part.Vertex(p))[0] for p in points)


# -- the mathematics ----------------------------------------------------------


def test_a_grown_curve_is_the_same_curve_over_a_longer_range():
    curve = spline()
    first, last = curve.FirstParameter, curve.LastParameter
    grown = grown_curve(curve, first - 3.0, last + 5.0)
    assert (grown.FirstParameter, grown.LastParameter) == (
        first - 3.0, last + 5.0)
    assert (grown.NbPoles, grown.Degree) == (curve.NbPoles, curve.Degree)
    for i in range(41):  # the kernel evaluates the same formula beyond
        t = first - 3.0 + (last - first + 8.0) * i / 40
        assert (grown.value(t) - curve.value(t)).Length < 1e-10


@pytest.mark.parametrize("degrees, beyond", [
    (90, 0.5), (90, 2.9), (170, 1.0), (260, 2.9)])
def test_a_circle_stored_as_a_spline_stays_on_its_circle(degrees, beyond):
    arc = Part.makeCircle(50, V(), V(0, 0, 1), 0, degrees) \
        .toNurbs().Edges[0].Curve
    assert arc.isRational()
    grown = grown_curve(arc, arc.FirstParameter, arc.LastParameter + beyond)
    assert min(grown.getWeights()) > 0.0
    for i in range(61):
        t = (arc.LastParameter + beyond) * i / 60
        assert abs(grown.value(t).Length - 50.0) < 1e-10


def test_a_grown_surface_is_the_same_surface_over_a_larger_range():
    surface = wave()
    grown = grown_surface(surface, -0.2, 1.3, 0.0, 1.4)
    assert grown.bounds() == (-0.2, 1.3, 0.0, 1.4)
    assert grown.NbUPoles == surface.NbUPoles
    for u in (-0.2, 0.0, 0.5, 1.0, 1.3):
        for v in (0.0, 0.4, 1.0, 1.4):
            assert (grown.value(u, v) - surface.value(u, v)).Length < 1e-9


def test_a_closed_spline_surface_grows_along_its_axis():
    tube = Part.makeCylinder(10, 20).toNurbs().Faces[0].Surface
    u1, u2, v1, v2 = tube.bounds()
    grown = grown_surface(tube, u1, u2, v1, v2 + 10.0)
    for i in range(13):
        p = grown.value(u1 + (u2 - u1) * i / 12, v2 + 10.0)
        assert abs(math.hypot(p.x, p.y) - 10.0) < 1e-9


def test_slopes_of_an_offset_surface():
    """FreeCAD's getDN answers for the surface it is offset from."""
    offset = Part.OffsetSurface(wave(), 3.0)
    slopes, h = Slopes(offset), 1e-5
    for u in (0.5, 1.05):
        du, dv = slopes.first(u, 0.4)
        assert (du - (offset.value(u + h, .4) - offset.value(u - h, .4))
                * (0.5 / h)).Length < 1e-6
        assert (dv - (offset.value(u, .4 + h) - offset.value(u, .4 - h))
                * (0.5 / h)).Length < 1e-6
        mixed = (slopes.first(u + h, .4)[1] - slopes.first(u - h, .4)[1]) \
            * (0.5 / h)
        assert (slopes.second(u, 0.4)[1] - mixed).Length < 1e-3


# -- curves -------------------------------------------------------------------


def test_circle_from_an_imported_file(doc):
    """5.2 mm off after 30 mm, before: the weights were ignored."""
    obj = put(doc, Part.makeCircle(50, V(), V(0, 0, 1), 0, 90).toNurbs())
    ex = extend(obj, [vertex_name(obj, V(0, 50, 0))], Length="30 mm")
    edge, = ex.Shape.Edges
    assert all(abs(p.Length - 50.0) < 1e-9 for p in along(edge, 41))
    end = min(along(edge, 2), key=lambda p: p.x)
    angle = math.atan2(end.y, end.x) - math.pi / 2
    assert math.isclose(angle * 50.0, 30.0, rel_tol=1e-6)


@pytest.mark.parametrize("mode", MODES)
def test_curve_combined_or_separate(doc, mode):
    obj = put(doc, spline().toShape())
    names = [vertex_name(obj, V(20, 4, 0))]
    whole = extend(obj, names, Length="4 mm", Mode=mode)
    added = extend(obj, names, Length="4 mm", Mode=mode, Result="Separate")
    assert len(whole.Shape.Edges) == (1 if mode == "Natural" else 2)
    assert len(added.Shape.Edges) == 1
    assert math.isclose(added.Shape.Length, 4.0, rel_tol=1e-6)
    assert math.isclose(whole.Shape.Length, obj.Shape.Length + 4.0,
                        rel_tol=1e-6)
    assert covers(whole.Shape, along(obj.Shape.Edges[0])) < 1e-7
    assert covers(whole.Shape, along(added.Shape.Edges[0])) < 1e-7


def test_curve_joins_as_smoothly_as_asked(doc):
    obj = put(doc, spline().toShape())
    edge = obj.Shape.Edges[0]
    end = edge.LastParameter
    for mode in ("Tangent", "Curvature"):
        ex = extend(obj, [vertex_name(obj, V(20, 4, 0))], Length="4 mm",
                    Mode=mode, Result="Separate")
        new = ex.Shape.Edges[0]
        t = min(new.ParameterRange,
                key=lambda t: (new.valueAt(t) - V(20, 4, 0)).Length)
        assert new.tangentAt(t).cross(edge.tangentAt(end)).Length < 1e-9
        # and it leaves the curve instead of going back over it
        assert (new.CenterOfMass - V(20, 4, 0)).dot(
            edge.tangentAt(end)) > 1.0
        assert math.isclose(
            new.curvatureAt(t),
            edge.curvatureAt(end) if mode == "Curvature" else 0.0,
            abs_tol=1e-9)


def test_curve_where_modes_are_the_same_stays_one_curve(doc):
    line = put(doc, Part.makeLine(V(), V(10, 0, 0)))
    arc = put(doc, Part.makeCircle(10, V(), V(0, 0, 1), 0, 90))
    a = extend(line, ["Vertex2"], Mode="Tangent", Length="5 mm")
    b = extend(arc, [vertex_name(arc, V(0, 10, 0))], Mode="Curvature",
               Length="5 mm")
    assert len(a.Shape.Edges) == len(b.Shape.Edges) == 1


def test_both_ends_of_a_curve(doc):
    obj = put(doc, spline().toShape())
    ex = extend(obj, ["Vertex1", "Vertex2"], Length="3 mm")
    assert len(ex.Shape.Edges) == 1
    assert math.isclose(ex.Shape.Length, obj.Shape.Length + 6.0,
                        rel_tol=1e-6)
    ex.Result = "Separate"
    assert_recomputes(doc)
    assert math.isclose(ex.Shape.Length, 6.0, rel_tol=1e-6)


def test_a_cut_curve_gets_back_what_was_cut_off(doc):
    curve = spline()
    obj = put(doc, Part.Edge(curve, 0.0, curve.LastParameter / 2))
    end = curve.value(curve.LastParameter / 2)
    ex = extend(obj, [vertex_name(obj, end)], Length="5 mm")
    assert covers(curve.toShape(), along(ex.Shape.Edges[0], 21)) < 1e-9


def test_curve_up_to_plane_surface_and_curve(doc):
    obj = put(doc, spline().toShape())
    wall = put(doc, Part.makePlane(40, 40, V(25, -20, -20), V(1, 0, 0)))
    for mode in MODES[:2]:
        ex = extend(obj, [vertex_name(obj, V(20, 4, 0))], Mode=mode,
                    Limit="Up to", UpTo=(wall, ["Face1"]))
        assert math.isclose(max(v.X for v in ex.Shape.Vertexes), 25.0,
                            abs_tol=1e-6)
    line = put(doc, Part.makeLine(V(), V(10, 0, 0)))
    other = put(doc, Part.makeLine(V(15, -5, 0), V(18, 5, 0)))
    ex = extend(line, ["Vertex2"], Limit="Up to", UpTo=(other, ["Edge1"]))
    assert math.isclose(ex.Shape.Length, 16.5, abs_tol=1e-6)


def test_curve_shortened_past_an_edge(doc):
    wire = Part.Wire([Part.makeLine(V(-10, 0, 0), V()),
                      Part.makeCircle(5, V(0, 5, 0), V(0, 0, 1), 270, 360)])
    obj = put(doc, wire)
    ex = extend(obj, [vertex_name(obj, V(5, 5, 0))], Length="-9 mm")
    assert math.isclose(ex.Shape.Length, wire.Length - 9.0, rel_tol=1e-9)


# -- shortening -------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_surfaces_can_be_shortened(doc, mode):
    """An outline, a hole, and corners between picked edges."""
    plate = put(doc, Part.makePlane(40, 30).cut(
        Part.makeCylinder(5, 2, V(20, 15, -1))).Faces[0])
    right = edge_names(plate, lambda e: e.BoundBox.XMin > 39)
    top = edge_names(plate, lambda e: e.BoundBox.YMin > 29)
    hole = edge_names(plate, lambda e: abs(e.Length - 10 * math.pi) < 1e-3)
    size = plate.Shape.Area
    for edges, less in ((right, 90), (right + top, 90 + 120 - 9),
                        (hole, math.pi * (64 - 25))):
        ex = extend(plate, edges, Length="-3 mm", Mode=mode,
                    Propagation="None")
        face, = ex.Shape.Faces
        assert face.isValid()
        assert face.Area == pytest.approx(size - less, rel=1e-6)


def test_shortened_to_an_element_that_crosses(doc):
    """Up to: on to the element, or back to it, whichever is nearer."""
    wall = put(doc, Part.makePlane(90, 90, V(15, -45, -45), V(1, 0, 0)))
    line = put(doc, Part.makeLine(V(), V(40, 0, 0)))
    to_wall = dict(Limit="Up to", UpTo=(wall, ["Face1"]))
    for end, length in ((V(40, 0, 0), 15), (V(), 25)):
        ex = extend(line, [vertex_name(line, end)], **to_wall)
        assert ex.Shape.Length == pytest.approx(length)
    assert refused(line, ["Vertex1"], Result="Separate",
                   **to_wall) == "nothing-separate"
    plate = put(doc, Part.makePlane(40, 30))
    right = edge_names(plate, lambda e: e.BoundBox.XMin > 39)
    ex = extend(plate, right, Propagation="None", **to_wall)
    assert ex.Shape.Area == pytest.approx(15 * 30)
    # past the edge between two joined faces
    pair = Part.makeShell([Part.makePlane(20, 30),
                           Part.makePlane(20, 30, V(20, 0, 0))])
    pair.sewShape()
    pair = put(doc, pair)
    right = edge_names(pair, lambda e: e.BoundBox.XMin > 39)
    ex = extend(pair, right, Propagation="None", **to_wall)
    assert ex.Shape.Area == pytest.approx(15 * 30)
    assert "next face" in str(_error(pair, right, Length="-25 mm"))


def _error(obj, subs, **options):
    ex = make_extend(obj.Document)
    ex.Boundary = (obj, subs)
    for name, value in options.items():
        setattr(ex, name, value)
    with pytest.raises(GenSurfError) as caught:
        ex.Proxy.build(ex)
    obj.Document.removeObject(ex.Name)
    return caught.value


def test_up_to_takes_the_nearer_way_around(doc):
    """A quarter circle and a plane that its circle meets on both sides:
    back is 30 degrees, ahead is 150."""
    arc = put(doc, Part.makeCircle(10, V(), V(0, 0, 1), 0, 90))
    a = math.radians(60)
    plane = put(doc, Part.makePlane(1, 1, V(10 * math.cos(a), 0, 0),
                                    V(1, 0, 0)))
    ex = extend(arc, [vertex_name(arc, V(0, 10, 0))], Limit="Up to",
                UpTo=(plane, ["Face1"]))
    assert ex.Shape.Length == pytest.approx(10 * a)
    beyond = put(doc, Part.makePlane(1, 1, V(-5, 0, 0), V(1, 0, 0)))
    ex.UpTo = (beyond, ["Face1"])
    assert_recomputes(doc)
    assert ex.Shape.Length == pytest.approx(10 * 2 * a)


def test_both_ends_to_one_element(doc):
    """One end back to it, the other on to it."""
    ring = put(doc, Part.makeCylinder(10, 40, V(0, 0, -20)).Faces[0])
    line = put(doc, Part.makeLine(V(-5, 0, 0), V(25, 0, 0)))
    ex = extend(line, ["Vertex1", "Vertex2"], Limit="Up to",
                UpTo=(ring, ["Face1"]))
    assert ex.Shape.BoundBox.XMin == pytest.approx(-10)
    assert ex.Shape.BoundBox.XMax == pytest.approx(10)


def test_curves_that_cannot_be_extended(doc):
    circle = put(doc, Part.makeCircle(5))
    assert refused(circle, ["Vertex1"]) == "not-an-end"
    arc = put(doc, Part.makeCircle(10, V(), V(0, 0, 1), 0, 90))
    assert refused(arc, ["Vertex1"], Length="50 mm") == "closes"
    line = put(doc, Part.makeLine(V(), V(10, 0, 0)))
    assert refused(line, ["Edge1"]) == "pick-a-border"
    assert refused(line, ["Vertex1"], Length="-3 mm",
                   Result="Separate") == "nothing-separate"
    assert refused(line, ["Vertex1"], Length="-30 mm") == "nothing-left"
    behind = put(doc, Part.makePlane(9, 9, V(20, -4, -4), V(1, 0, 0)))
    assert refused(line, ["Vertex1"], Limit="Up to",
                   UpTo=(behind, ["Face1"])) == "out-of-reach"


def start_of(poles, share):
    """(the first part of a Bezier curve, its end)"""
    curve = Part.BezierCurve()
    curve.setPoles([V(x, y, 0) for x, y in poles])
    curve.segment(0.0, share)
    return curve.toShape(), curve.value(1.0)


def test_curling_continuation_is_reported(doc):
    edge, end = start_of([(0, 0), (14, 10), (4, 10), (18, 0)], 0.3)
    obj = put(doc, edge)
    assert not warnings(extend(obj, [vertex_name(obj, end)],
                               Length="1 mm"))
    far = extend(obj, [vertex_name(obj, end)], Length="8 mm")
    assert warnings(far) == ["continuation-curls"]


def test_continuation_through_a_cusp_is_refused(doc):
    edge, end = start_of([(0, 0), (20, 10), (0, 10), (20, 0)], 0.3)
    obj = put(doc, edge)
    assert refused(obj, [vertex_name(obj, end)],
                   Length="8 mm") == "continuation-folds"


# -- surfaces --------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_surface_combined_or_separate(doc, mode):
    obj = put(doc, wave().toShape())
    name = edge_names(obj, at_x(100))
    whole = extend(obj, name, Length="12 mm", Mode=mode)
    added = extend(obj, name, Length="12 mm", Mode=mode, Result="Separate")
    assert len(whole.Shape.Faces) == (1 if mode == "Natural" else 2)
    assert len(added.Shape.Faces) == 1
    assert math.isclose(whole.Shape.Area, obj.Shape.Area + added.Shape.Area,
                        rel_tol=1e-5)
    # what was there has not moved
    face = obj.Shape.Faces[0]
    spots = [face.valueAt(u, v) for u in (0, .3, 1) for v in (0, .6, 1)]
    assert covers(whole.Shape, spots) < 1e-7
    # the two join as smoothly as asked
    angle, ratio = breaks(obj.Shape.getElement(name[0]), face,
                          added.Shape.Faces[0])
    assert angle < 1e-3
    assert ratio < 1e-3 or mode == "Tangent"
    assert covers(whole.Shape, [p for e in added.Shape.Edges
                                for p in along(e, 5)]) < 1e-5


def test_surface_follows_its_own_formula(doc):
    surface = wave()
    obj = put(doc, surface.toShape())
    ex = extend(obj, edge_names(obj, at_x(100)), Length="12 mm")
    assert ex.Shape.Faces[0].Surface.NbUPoles == surface.NbUPoles
    assert len(ex.Shape.Edges) == 4
    for v in (0.1, 0.5, 0.8):
        p = surface.value(1.1, v)  # the kernel runs on past the border
        assert covers(ex.Shape, [p]) < 1e-7


def test_surface_length_is_even_when_asked(doc):
    """A fan: its parameter lines are twice as far apart at one end."""
    fan = Part.BSplineSurface()
    fan.interpolate([[V(100 - 20 * (5 - i) * (1 + .2 * j), 20 * j,
                        .002 * (i * 20) ** 2) for j in range(6)]
                     for i in range(6)])
    obj = put(doc, fan.toShape())
    name = edge_names(obj, at_x(100))
    old = obj.Shape.getElement(name[0])
    for even in (False, True):
        ex = extend(obj, name, Length="12 mm", Result="Separate",
                    EvenLength=even)
        new = max(ex.Shape.Edges, key=lambda e: e.CenterOfMass.x)
        gaps = [old.distToShape(Part.Vertex(p))[0] for p in along(new, 17)]
        assert math.isclose(gaps[8], 12.0, abs_tol=0.05)  # the middle
        assert max(gaps) - min(gaps) < 0.01 if even \
            else max(gaps) - min(gaps) > 5.0


@pytest.mark.parametrize("mode", MODES)
def test_all_sides_of_a_plate(doc, mode):
    """Picked together, the corners are filled, and a plane stays one."""
    obj = put(doc, Part.makePlane(20, 20))
    names = edge_names(obj, lambda e: True)
    ex = extend(obj, names, Length="5 mm", Mode=mode)
    assert len(ex.Shape.Faces) == 1 and len(ex.Shape.Edges) == 4
    assert math.isclose(ex.Shape.Area, 900.0, rel_tol=1e-9)
    ex.Result = "Separate"
    assert_recomputes(doc)
    assert math.isclose(ex.Shape.Area, 500.0, rel_tol=1e-9)


def test_slanted_sides_go_on_and_the_edge_stays_parallel(doc):
    obj = put(doc, Part.Face(Part.makePolygon(
        [V(0, 0, 0), V(20, 0, 0), V(15, 10, 0), V(0, 10, 0), V(0, 0, 0)])))
    top = edge_names(obj, lambda e: all(p.y == 10 for p in along(e, 3)))
    ex = extend(obj, top, Length="2 mm")
    assert len(ex.Shape.Edges) == 4
    assert {(round(v.X, 6), round(v.Y, 6)) for v in ex.Shape.Vertexes} == {
        (0, 0), (20, 0), (14, 12), (0, 12)}


def test_disc_and_hole(doc):
    disc = put(doc, Part.Face(Part.Wire(Part.makeCircle(10))))
    ex = extend(disc, ["Edge1"], Length="2 mm")
    assert math.isclose(ex.Shape.Area, math.pi * 144, rel_tol=1e-9)
    assert isinstance(ex.Shape.Edges[0].Curve, Part.Circle)
    plate = Part.makePlane(20, 20).cut(
        Part.makeCylinder(4, 10, V(10, 10, -5)))
    obj = put(doc, plate)
    ring = edge_names(obj, lambda e: e.Length > 21)
    smaller = extend(obj, ring, Length="2 mm")
    assert math.isclose(smaller.Shape.Area, 400 - math.pi * 4, rel_tol=1e-9)
    assert refused(obj, ring, Length="5 mm") == "edge-vanishes"
    # a hole elsewhere stays
    side = extend(obj, edge_names(obj, at_x(20)), Length="5 mm")
    assert math.isclose(side.Shape.Area, 500 - math.pi * 16, rel_tol=1e-9)


@pytest.mark.parametrize("mode", MODES)
def test_trimmed_edge_of_a_free_form_surface(doc, mode):
    """The picked edge is not a border of the underlying surface."""
    surface = wave()
    wall = Part.Plane(V(60, 50, 0), V(1, .4, 0)).toShape(-200, 200, -200, 200)
    parts = [f for s in surface.toShape().generalFuse([wall])[1][0]
             for f in s.Faces]
    face = min(parts, key=lambda f: f.CenterOfMass.x)
    obj = put(doc, face)
    cut = max(range(len(face.Edges)),
              key=lambda i: face.Edges[i].CenterOfMass.x)
    ex = extend(obj, [f"Edge{cut + 1}"], Length="6 mm", Mode=mode)
    added = extend(obj, [f"Edge{cut + 1}"], Length="6 mm", Mode=mode,
                   Result="Separate")
    assert math.isclose(ex.Shape.Area, face.Area + added.Shape.Area,
                        rel_tol=1e-5)
    if mode == "Natural":  # gives back what was cut off
        assert len(ex.Shape.Faces) == 1
        assert covers(surface.toShape(), [
            p for e in added.Shape.Edges for p in along(e)]) < 1e-5
    else:
        angle, ratio = breaks(face.Edges[cut], face, added.Shape.Faces[0])
        assert angle < 1e-2
        assert ratio < 1e-2 or mode == "Tangent"


@pytest.mark.parametrize("mode", MODES)
def test_slanted_tube(doc, mode):
    wall = Part.Plane(V(0, 0, 12), V(.3, 0, 1)).toShape(-50, 50, -50, 50)
    parts = [f for s in Part.makeCylinder(10, 20).Faces[0]
             .generalFuse([wall])[1][0] for f in s.Faces]
    face = min(parts, key=lambda f: f.CenterOfMass.z)
    obj = put(doc, face)
    rim = edge_names(obj, lambda e: e.Length > 30 and e.CenterOfMass.z > 5)
    ex = extend(obj, rim, Length="5 mm", Mode=mode)
    assert len(ex.Shape.Faces) == (1 if mode == "Natural" else 2)
    assert ex.Shape.isValid()
    assert ex.Shape.Area > face.Area + 300


def test_surface_that_closes_or_folds(doc):
    half = put(doc, Part.makeCylinder(10, 20, V(), V(0, 0, 1), 180).Faces[0])
    straight = edge_names(half, lambda e: abs(e.Length - 20) < 1e-6)[:1]
    ex = extend(half, straight, Length="50 mm")
    assert warnings(ex) == ["closes"]
    assert math.isclose(ex.Shape.Area, 400 * math.pi, rel_tol=1e-6)
    cone = put(doc, Part.makeCone(10, 5, 10).Faces[0])
    rim = edge_names(cone, lambda e: abs(e.CenterOfMass.z - 10) < 1e-6)
    extend(cone, rim, Length="5 mm")
    assert refused(cone, rim, Length="15 mm") == "continuation-folds"


def test_offset_surface(doc):
    face = wave().toShape().makeOffsetShape(3, 1e-3).Faces[0]
    obj = put(doc, face)
    edge = max(range(4), key=lambda i: face.Edges[i].CenterOfMass.x)
    ex = extend(obj, [f"Edge{edge + 1}"], Length="8 mm", EvenLength=True,
                Result="Separate")
    new = max(ex.Shape.Edges, key=lambda e: e.CenterOfMass.x)
    gaps = [face.distToShape(Part.Vertex(p))[0] for p in along(new)]
    assert min(gaps) > 7.99 and max(gaps) < 8.01


@pytest.mark.parametrize("mode", MODES)
def test_surface_up_to(doc, mode):
    """The new border lies on the element, so the two are watertight."""
    obj = put(doc, wave().toShape())
    name = edge_names(obj, at_x(100))
    wall = put(doc, Part.makePlane(9, 9, V(118, 50, 0), V(1, .1, .2)))
    ball = put(doc, Part.makeSphere(80, V(190, 50, 0)))
    for target in (wall, ball):
        ex = extend(obj, name, Mode=mode, Limit="Up to",
                    UpTo=(target, ["Face1"]))
        new = max(free_boundary_edges(ex.Shape),
                  key=lambda e: e.CenterOfMass.x)
        surface = target.Shape.Faces[0].Surface
        for p in along(new):
            assert (surface.value(*surface.parameter(p)) - p).Length < 1e-6
        assert len(ex.Shape.Faces) == (1 if mode == "Natural" else 2)
        assert ex.Shape.Area > obj.Shape.Area


def test_tube_up_to_a_slanted_plane(doc):
    obj = put(doc, Part.makeCylinder(10, 20).Faces[0])
    rim = edge_names(obj, lambda e: abs(e.CenterOfMass.z - 20) < 1e-6)
    wall = put(doc, Part.makePlane(9, 9, V(0, 0, 35), V(.4, 0, 1)))
    ex = extend(obj, rim, Limit="Up to", UpTo=(wall, ["Face1"]))
    assert len(ex.Shape.Faces) == 1
    assert math.isclose(ex.Shape.Area, 20 * math.pi * 35, rel_tol=1e-6)


def test_up_to_something_it_does_not_meet(doc):
    obj = put(doc, wave().toShape())
    name = edge_names(obj, at_x(100))
    small = put(doc, Part.makeSphere(5, V(120, 50, 0)))
    assert refused(obj, name, Limit="Up to",
                   UpTo=(small, ["Face1"])) == "out-of-reach"
    behind = put(doc, Part.makePlane(9, 9, V(-50, 0, 0), V(1, 0, 0)))
    assert refused(obj, name, Limit="Up to",
                   UpTo=(behind, ["Face1"])) == "out-of-reach"
    waiting = extend(obj, name, Limit="Up to")
    assert warnings(waiting) == ["input-missing"] and waiting.Shape.isNull()


# -- joined surfaces --------------------------------------------------------


def two_walls(doc):
    """Two faces that run smoothly into each other, 10 high."""
    a, b = Part.BSplineCurve(), Part.BSplineCurve()
    a.interpolate([V(0, 0, 0), V(5, 3, 0), V(12, 1, 0), V(20, 4, 0)])
    b.interpolate([V(20, 4, 0), V(25, 6, 0), V(33, 4, 0)],
                  InitialTangent=a.tangent(a.LastParameter)[0],
                  FinalTangent=V(1, -.5, 0))
    return put(doc, Part.Wire([a.toShape(), b.toShape()])
               .extrude(V(0, 0, 10)))


def test_one_pick_follows_the_smooth_border(doc):
    obj = two_walls(doc)
    top = edge_names(obj, lambda e: abs(e.CenterOfMass.z - 10) < 1e-6)
    length = sum(obj.Shape.getElement(n).Length for n in top)
    ex = extend(obj, top[:1], Length="4 mm")
    assert ex.Shape.ShapeType == "Shell" and len(ex.Shape.Faces) == 2
    assert len(free_boundary_edges(ex.Shape)) == 6
    assert math.isclose(ex.Shape.Area, obj.Shape.Area + 4 * length,
                        rel_tol=1e-5)
    ex.Propagation = "None"  # the other face stays in the result
    assert_recomputes(doc)
    assert len(ex.Shape.Faces) == 2
    assert math.isclose(
        ex.Shape.Area, obj.Shape.Area
        + 4 * obj.Shape.getElement(top[0]).Length, rel_tol=1e-5)


@pytest.mark.parametrize("mode", MODES)
def test_strips_of_neighbours_meet(doc, mode):
    """A surface cut by a slanted wall: the common edge is no parameter
    line, and the two extensions still share their side."""
    wall = Part.Plane(V(50, 50, 0), V(.3, 1, 0)).toShape(-200, 200, -200, 200)
    faces = [f for s in wave().toShape().generalFuse([wall])[1][0]
             for f in s.Faces]
    obj = put(doc, Part.Shell(faces))
    ex = extend(obj, edge_names(obj, at_x(100)), Length="10 mm", Mode=mode)
    assert not warnings(ex)
    assert ex.Shape.ShapeType == "Shell" and ex.Shape.isValid()
    shared = len(ex.Shape.Edges) - len(free_boundary_edges(ex.Shape))
    assert shared == (2 if mode == "Natural" else 4)


def test_neighbours_with_different_mathematics(doc):
    wall = Part.Plane(V(60, 50, 0), V(1, .4, 0)).toShape(-200, 200, -200, 200)
    parts = [f for s in wave().toShape().generalFuse([wall])[1][0]
             for f in s.Faces]
    first = put(doc, min(parts, key=lambda f: f.CenterOfMass.x))
    cut = max(range(4), key=lambda i: first.Shape.Edges[i].CenterOfMass.x)
    both = extend(first, [f"Edge{cut + 1}"], Mode="Curvature",
                  Length="20 mm")
    side = [f"Edge{i}" for i, e in enumerate(both.Shape.Edges, 1)
            if e.CenterOfMass.y > 90]
    assert len(side) == 2
    for mode in MODES:
        ex = extend(both, side, Mode=mode, Length="15 mm")
        if mode == "Natural":  # they part, which is said
            assert warnings(ex) == ["strips-part"]
        else:
            assert not warnings(ex)
            assert ex.Shape.ShapeType == "Shell"


def test_picks_that_leave_a_doubt(doc):
    obj = two_walls(doc)
    middle = [f"Edge{i}" for i, e in enumerate(obj.Shape.Edges, 1)
              if at_x(20)(e)]
    assert refused(obj, middle) == "between-faces"
    ex = extend(obj, middle, Element=(obj, ["Face1"]), Length="3 mm")
    assert len(ex.Shape.Faces) == 1
    tube = put(doc, Part.makeCylinder(5, 10).Faces[0])
    seam = edge_names(tube, lambda e: abs(e.Length - 10) < 1e-6)
    assert refused(tube, seam) == "closed-here"
    # a border curve taken from the surface, with the surface as element
    plate = put(doc, Part.makePlane(20, 20))
    border = put(doc, Part.makeLine(V(20, 0, 0), V(20, 20, 0)))
    assert refused(border, ["Edge1"]) == "pick-a-border"
    ex = extend(border, ["Edge1"], Element=(plate, []), Length="5 mm")
    assert math.isclose(ex.Shape.Area, 500.0, rel_tol=1e-9)


def test_older_features_extend_only_what_was_picked(doc):
    """A feature saved before there was a choice."""
    obj = two_walls(doc)
    ex = extend(obj, edge_names(obj, lambda e: abs(
        e.CenterOfMass.z - 10) < 1e-6)[:1], Length="4 mm")
    for name in ("Propagation", "Limit", "UpTo", "Result", "EvenLength",
                 "GenSurfAlgo"):
        ex.setPropertyStatus(name, "-LockDynamic")
        ex.removeProperty(name)
    ex.Proxy.onDocumentRestored(ex)
    assert (ex.Propagation, ex.GenSurfAlgo) == ("None", 1)
    ex.touch()
    assert_recomputes(doc)
    assert len(ex.Shape.Faces) == 1  # as it was


def test_what_the_panel_hides(doc):
    line = put(doc, Part.makeLine(V(), V(10, 0, 0)))
    plate = put(doc, Part.makePlane(20, 20))
    ex = make_extend(doc)
    assert ex.Proxy.unused(ex) == {"UpTo"}
    ex.Boundary = (line, ["Vertex1"])
    assert ex.Proxy.unused(ex) == {"UpTo", "EvenLength", "Propagation"}
    ex.Boundary = (plate, ["Edge1"])
    ex.Limit = "Up to"
    assert ex.Proxy.unused(ex) == {"Length", "EvenLength"}
