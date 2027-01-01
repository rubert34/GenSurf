"""Fillets whose size changes along the edge, or is given as a width; and
how far a fillet follows the edges that are picked."""

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import (make_chamfer, make_edge_fillet,
                                      make_surface_fillet)
from freecad.GenSurf.features.fillet_radii import (SMOOTH, STRAIGHT, Chain,
                                                   Course)

V = App.Vector
CHANGING = {"Along": "Changing", "Radius": "4 mm", "EndRadius": "12 mm"}


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _fillet(doc, shape, edges, make=make_edge_fillet, **options):
    """edges: numbers in shape.Edges, or what tells them"""
    if callable(edges):
        edges = [i for i, e in enumerate(shape.Edges) if edges(e)]
    fillet = make(doc)
    fillet.Edges = [(_add(doc, shape), [f"Edge{i + 1}" for i in edges])]
    for name, value in options.items():
        setattr(fillet, name, value)
    doc.recompute()
    return fillet


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _across(shape, edge, share):
    """(radius, width) of the fillet in the plane square to where the edge
    was, at a share of its length."""
    at = edge.getParameterByLength(edge.Length * share)
    place, normal = edge.valueAt(at), edge.tangentAt(at)
    best = None
    for wire in shape.slice(normal, place.dot(normal)):
        for piece in wire.Edges:
            points = [piece.valueAt(piece.FirstParameter + k * (
                piece.LastParameter - piece.FirstParameter))
                for k in (0.0, 0.5, 1.0)]
            try:
                radius = Part.Circle(*points).Radius
            except Part.OCCError:   # straight
                continue
            far = piece.distToShape(Part.Vertex(place))[0]
            if radius < 1e3 and (best is None or far < best[0]):
                best = far, radius, points[0].distanceToPoint(points[2])
    return best[1:]


def _box(scale=1.0):
    return Part.makeBox(100 * scale, 40 * scale, 40 * scale)


def _front_top(edge):
    box = edge.BoundBox
    return box.YMax < 1e-6 and box.ZLength < 1e-6 and box.ZMax > 1


def _start(edge):
    return edge.valueAt(edge.FirstParameter).x


def _wedge():
    """The angle between two faces goes from 90° to about 130° along one
    edge, which is straight."""
    return Part.makeLoft([Part.makePolygon([V(*p, z) for p in places])
                          for z, places in (
        (0, ((0, 0), (40, 0), (0, 40), (0, 0))),
        (100, ((0, 0), (40, 0), (-25, 30), (0, 0))))], True, True)


def _post():
    """A slanted post on a plate: an ellipse where they meet, and an angle
    that changes all the way round."""
    return Part.makeBox(100, 60, 20).fuse(Part.makeCylinder(
        12, 50, V(40, 30, 10), V(.5, 0, 1)))


def _foot(edge):
    return abs(edge.CenterOfMass.z - 20) < 1e-3 and isinstance(
        edge.Curve, Part.Ellipse)


# -- how the size changes -----------------------------------------------


def test_a_course_meets_its_stops_and_stays_between_them():
    stops = [(0, 4), (.2, 9), (.35, 9), (.5, 3), (.8, 5), (1, 12)]
    for change in (SMOOTH, STRAIGHT):
        course = Course(stops, change)
        at = np.linspace(0, 1, 2001)
        size = course(at)
        for share, wanted in stops:
            assert float(course(share)) == pytest.approx(wanted)
        for (a, p), (b, q) in zip(stops, stops[1:]):
            inside = size[(at >= a) & (at <= b)]
            assert min(p, q) - 1e-9 <= inside.min()
            assert inside.max() <= max(p, q) + 1e-9
            assert (np.diff(inside) * (q - p) >= -1e-12).all()


def test_a_smooth_course_has_no_jump_in_curvature():
    course = Course([(0, 4), (.3, 6), (.7, 11), (1, 12)])
    for at in (.3, .7):
        step = 1e-4
        left = course(at - step * np.arange(3.0))
        right = course(at + step * np.arange(3.0))
        assert (left[0] - left[1]) == pytest.approx(
            right[1] - right[0], rel=1e-3)
        bends = [(s[0] - 2 * s[1] + s[2]) / step ** 2 for s in (left, right)]
        assert abs(bends[0] - bends[1]) < 0.5


def test_a_closed_course_ends_as_it_starts():
    course = Course([(0, 2), (.3, 6), (.6, 3)], closed=True)
    assert float(course(0)) == pytest.approx(2)
    assert float(course(1)) == pytest.approx(2)
    step = 1e-4
    assert (course(step) - course(0)) == pytest.approx(
        course(1) - course(1 - step), abs=1e-6)


def test_a_chain_knows_its_places():
    wire = Part.Wire([Part.makeLine(V(0, 0, 0), V(30, 0, 0)),
                      Part.makeCircle(10, V(30, 10, 0), V(0, 0, 1), 270, 360)])
    chain = Chain(wire.Edges[1], wire.Edges)
    shares = [chain.near(chain.place(x))[1] for x in (0, .2, .55, .9, 1)]
    assert np.allclose(shares, (0, .2, .55, .9, 1), atol=1e-5)
    chain.turn()
    assert chain.near(V(0, 0, 0))[1] == pytest.approx(
        1 - shares[0] if shares[0] > .5 else 1, abs=1e-5)


# -- radius -------------------------------------------------------------


@pytest.mark.parametrize("scale", [0.1, 1.0, 20.0])
@pytest.mark.parametrize("change", [SMOOTH, STRAIGHT])
def test_the_radius_is_the_one_asked_for_everywhere(doc, scale, change):
    shape = _box(scale)
    fillet = _fillet(doc, shape, _front_top, Between=change, **{
        "Along": "Changing", "Radius": 4 * scale, "EndRadius": 12 * scale,
        "StopAt": [30.0], "StopSizes": [3.0 * scale]})
    assert not _keys(fillet)
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1
    assert len(fillet.Shape.Faces) == 7
    course = Course([(0, 4), (.3, 3), (1, 12)], change)
    edge = next(e for e in shape.Edges if _front_top(e))
    for share in (.01, .1, .3, .45, .6, .8, .99):
        radius, _width = _across(fillet.Shape, edge, share)
        assert radius == pytest.approx(float(course(share)) * scale,
                                       rel=1e-3)


@pytest.mark.parametrize("number", range(12))
def test_it_starts_where_the_edge_does(doc, number):
    """The kernel has its own idea of which end comes first."""
    shape = _box()
    edge = shape.Edges[number]
    for other_end in (False, True):
        fillet = _fillet(doc, shape, [number], FromOtherEnd=other_end,
                         **CHANGING)
        assert not _keys(fillet)
        ends = [_across(fillet.Shape, edge, x)[0] for x in (.01, .99)]
        assert ends == pytest.approx(
            (12, 4) if other_end else (4, 12), rel=1e-2)
        start = edge.valueAt(edge.LastParameter if other_end
                             else edge.FirstParameter)
        place, words = fillet.Proxy.marks[0]
        assert words == "Start: 4 mm"
        assert place.distanceToPoint(start) < 1e-9


def test_around_a_rim_it_ends_as_it_starts(doc):
    shape = Part.makeCylinder(20, 30)
    fillet = _fillet(doc, shape, lambda e: e.isClosed() and
                     e.BoundBox.ZMin > 29, Along="Changing", Radius=2,
                     StopAt=[50.0], StopSizes=[6.0])
    assert not _keys(fillet)
    assert "EndRadius" in fillet.Proxy.unused(fillet)
    rim = next(e for e in shape.Edges if e.BoundBox.ZMin > 29)
    for share, wanted in ((.001, 2), (.25, 4), (.5, 6), (.75, 4)):
        assert _across(fillet.Shape, rim, share)[0] == pytest.approx(
            wanted, rel=1e-3)


def test_along_lines_and_arcs_from_any_of_them(doc):
    box = _box()
    shape = box.makeFillet(10, [e for e in box.Edges
                                if e.BoundBox.ZLength > 39])
    ring = [i for i, e in enumerate(shape.Edges) if e.BoundBox.ZMin > 39.99]
    assert len(ring) == 8
    for number in ring[:4]:
        fillet = _fillet(doc, shape, [number], Along="Changing", Radius=2,
                         StopAt=[50.0], StopSizes=[7.0])
        assert not _keys(fillet)
        assert len(fillet.Shape.Faces) == 18 and fillet.Shape.isValid()
        run, = fillet.Proxy.runs
        assert run.closed and len(run.edges) == 8
        course = Course([(0, 2), (.5, 7)], closed=True)
        for i in ring:
            edge = shape.Edges[i]
            middle = edge.valueAt(edge.getParameterByLength(edge.Length / 2))
            assert _across(fillet.Shape, edge, .5)[0] == pytest.approx(
                float(course(run.near(middle)[1])), rel=2e-3)


def test_where_the_kernel_puts_it_beside_the_place(doc):
    """Around the foot of a slanted post it is off by half a percent of the
    length, unless it is measured and corrected."""
    shape = _post()
    fillet = _fillet(doc, shape, _foot, Along="Changing", Radius=3,
                     StopAt=[50.0], StopSizes=[6.0])
    assert not _keys(fillet)
    edge = next(e for e in shape.Edges if _foot(e))
    course = Course([(0, 3), (.5, 6)], closed=True)
    for share in (.06, .145, .3, .4, .7):
        assert _across(fillet.Shape, edge, share)[0] == pytest.approx(
            float(course(share)), rel=5e-4)


def test_fillets_that_meet_start_at_the_corner_they_share(doc):
    shape = _box()
    corner = V(0, 0, 0)
    edges = [i for i, e in enumerate(shape.Edges)
             if any(v.Point.isEqual(corner, 1e-9) for v in e.Vertexes)]
    fillet = _fillet(doc, shape, edges, Along="Changing", Radius=4,
                     EndRadius=8)
    assert not _keys(fillet)
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1
    starts = {tuple(place) for place, words in fillet.Proxy.marks
              if words.startswith("Start")}
    assert len(starts) == 1
    assert any(isinstance(f.Surface, Part.Sphere) and
               f.Surface.Radius == pytest.approx(4)
               for f in fillet.Shape.Faces)


def test_an_open_shell_stays_one(doc):
    shell = Part.makeShell([f for f in _box().Faces
                            if f.CenterOfMass.z > 39
                            or f.CenterOfMass.y < 1e-6])
    fillet = _fillet(doc, shell, lambda e: len(
        shell.ancestorsOfType(e, Part.Face)) == 2, **CHANGING)
    assert not _keys(fillet)
    assert fillet.Shape.ShapeType == "Shell" and len(fillet.Shape.Faces) == 3


def test_it_works_between_two_surfaces(doc):
    floor = Part.makePlane(100, 60, V(0, -30, 0))
    wall = Part.makePlane(60, 100, V(0, 0, 30), V(0, 1, 0), V(1, 0, 0))
    wall = Part.makePolygon([V(0, 0, -30), V(100, 0, -30), V(100, 0, 30),
                             V(0, 0, 30), V(0, 0, -30)])
    fillet = make_surface_fillet(doc)
    fillet.Support1 = (_add(doc, floor), ["Face1"])
    fillet.Support2 = (_add(doc, Part.Face(wall)), ["Face1"])
    for name, value in CHANGING.items():
        setattr(fillet, name, value)
    doc.recompute()
    assert not _keys(fillet)
    assert len(fillet.Shape.Faces) == 3
    seam = Part.makeLine(V(0, 0, 0), V(100, 0, 0))
    found = sorted(_across(fillet.Shape, seam, x)[0] for x in (.01, .5, .99))
    assert found == pytest.approx((4, 8, 12), rel=1e-2)


def test_nothing_is_left_behind(doc):
    before = set(App.listDocuments())
    fillet = _fillet(doc, _box(), _front_top, **CHANGING)
    assert not _keys(fillet)
    fillet.EndRadius = 80   # fails
    doc.recompute()
    assert set(App.listDocuments()) == before
    assert App.ActiveDocument.Name == doc.Name


# -- width --------------------------------------------------------------


def test_a_width_stays_the_same_while_the_angle_changes(doc):
    shape = _wedge()
    assert shape.isValid()

    def upright(edge):
        box = edge.BoundBox
        return box.XLength + box.YLength < 1e-6 and box.XMax < 1
    edge = next(e for e in shape.Edges if upright(e))
    fillet = _fillet(doc, shape, upright, Size="Width", Width=7)
    assert not _keys(fillet)
    found = [_across(fillet.Shape, edge, x) for x in (.02, .3, .5, .7, .98)]
    assert [width for _r, width in found] == pytest.approx([7] * 5, rel=1e-4)
    radii = [radius for radius, _w in found]
    assert max(radii) > 1.3 * min(radii)
    assert "Width as given" in fillet.Proxy.finding


def test_a_width_around_a_slanted_post(doc):
    shape = _post()
    fillet = _fillet(doc, shape, _foot, Size="Width", Width=6)
    assert not _keys(fillet)
    edge = next(e for e in shape.Edges if _foot(e))
    for share in (.06, .2, .35, .5, .8):
        assert _across(fillet.Shape, edge, share)[1] == pytest.approx(
            6, rel=3e-4)


def test_a_width_can_change(doc):
    shape = _box()
    fillet = _fillet(doc, shape, _front_top, Size="Width", Along="Changing",
                     Width=6, EndWidth=12)
    assert not _keys(fillet)
    edge = next(e for e in shape.Edges if _front_top(e))
    found = sorted(_across(fillet.Shape, edge, x)[1] for x in (.001, .5, .999))
    assert found == pytest.approx((6, 9, 12), rel=1e-4)


# -- curvature-continuous sides -----------------------------------------


@pytest.mark.parametrize("options", [
    CHANGING, {**CHANGING, "Between": STRAIGHT},
    {**CHANGING, "StopAt": [40.0], "StopSizes": [9.0]},
    {"Size": "Width", "Width": 6}], ids=str)
def test_smooth_sides_with_any_size(doc, options):
    from test_smooth_fillet import _joins
    fillet = _fillet(doc, _box(), _front_top, Continuity="Curvature",
                     **options)
    assert not _keys(fillet)
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1
    angle, jump = _joins(fillet.Shape)
    assert angle < 1e-2 and jump < 1e-4


def test_smooth_sides_around_a_slanted_post(doc):
    from test_smooth_fillet import _joins
    for options in ({"Along": "Changing", "Radius": 2, "StopAt": [50.0],
                     "StopSizes": [5.0]}, {"Size": "Width", "Width": 6}):
        fillet = _fillet(doc, _post(), _foot, Continuity="Curvature",
                         **options)
        assert not _keys(fillet)
        angle, jump = _joins(fillet.Shape)
        assert angle < 1e-2 and jump < 1e-3


def test_smooth_sides_in_a_corner(doc):
    shape = _box()
    edges = [i for i, e in enumerate(shape.Edges) if any(
        v.Point.Length < 1e-9 for v in e.Vertexes)]
    fillet = _fillet(doc, shape, edges, Continuity="Curvature",
                     Along="Changing", Radius=3, EndRadius=6)
    assert not _keys(fillet)
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1


# -- refusals -----------------------------------------------------------


@pytest.mark.parametrize("options, key", [
    ({"Radius": 0}, "fillet-size"),
    ({**CHANGING, "EndRadius": 0}, "fillet-size"),
    ({**CHANGING, "StopAt": [50.0]}, "fillet-stops"),
    ({**CHANGING, "StopAt": [100.0], "StopSizes": [5.0]}, "fillet-stops"),
    ({**CHANGING, "StopAt": [50.0, 50.0], "StopSizes": [5.0, 6.0]},
     "fillet-stops"),
    ({**CHANGING, "EndRadius": 60}, "fillet-failed"),
    ({**CHANGING, "Between": STRAIGHT, "StopAt": [50.0],
      "StopSizes": [5.0], "Continuity": "Curvature"}, "fillet-kinks"),
])
def test_what_cannot_be_is_refused_with_a_reason(doc, options, key):
    fillet = _fillet(doc, _box(), _front_top, **options)
    assert _keys(fillet) == [key]


def test_too_large_a_radius_says_what_fits(doc):
    fillet = _fillet(doc, _box(), _front_top, Radius=55)
    issue, = fillet.Proxy.issues()
    assert issue.key == "fillet-failed" and "about 39 mm" in issue.message


# -- which edges --------------------------------------------------------


@pytest.mark.parametrize("make", [make_edge_fillet, make_chamfer])
def test_tangency_stops_at_a_corner(doc, make):
    fillet = _fillet(doc, _box(), _front_top, make)
    assert fillet.Propagation == "Tangency"
    assert not _keys(fillet)
    assert len(fillet.Shape.Faces) == 7


@pytest.mark.parametrize("make", [make_edge_fillet, make_chamfer])
def test_an_old_one_keeps_all_its_edges_and_says_so(doc, make):
    fillet = _fillet(doc, _box(), _front_top, make)
    fillet.GenSurfAlgo = 1
    doc.recompute()
    assert _keys(fillet) == ["every-edge"]
    assert len(fillet.Shape.Faces) > 20
    assert fillet.Proxy.upgrade_algorithm(fillet)
    doc.recompute()
    assert not _keys(fillet) and len(fillet.Shape.Faces) == 7


def test_tangency_goes_on_round_a_smooth_ring(doc):
    box = _box()
    shape = box.makeFillet(10, [e for e in box.Edges
                                if e.BoundBox.ZLength > 39])
    number = next(i for i, e in enumerate(shape.Edges)
                  if e.BoundBox.ZMin > 39.99)
    fillet = _fillet(doc, shape, [number], make_chamfer)
    assert len(fillet.Shape.Faces) == 18
