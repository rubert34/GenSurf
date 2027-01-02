"""Fillets and chamfers on a part of their edges: limits, lengths that
stay sharp, only the picked edges, the fillet alone; and conic sections."""

import math

import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import (make_chamfer, make_datum_plane,
                                      make_edge_fillet)

V = App.Vector
ROUND = 1.0 - math.pi / 4.0     # what an arc takes from a square corner


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _point(doc, *at):
    return _add(doc, Part.Vertex(*at))


def _plane(doc, at, normal):
    return _add(doc, Part.Plane(V(*at), V(*normal)).toShape(
        -80, 80, -80, 80))


def _make(doc, shape, edges, limits=(), make=make_edge_fillet, **options):
    """edges: numbers in shape.Edges, or what tells them"""
    if callable(edges):
        edges = [i for i, e in enumerate(shape.Edges) if edges(e)]
    out = make(doc)
    out.Edges = [(_add(doc, shape), [f"Edge{i + 1}" for i in edges])]
    out.Limits = [(limit, ("",)) for limit in limits]
    for name, value in options.items():
        setattr(out, name, value)
    doc.recompute()
    return out


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _good(obj):
    """Nothing to say, and a closed solid."""
    assert _keys(obj) == []
    assert obj.Shape.isValid() and obj.Shape.isClosed()
    assert len(obj.Shape.Solids) == 1
    return obj.Shape


def _taken(obj, shape):
    return shape.Volume - _good(obj).Volume


@pytest.fixture
def box():
    return Part.makeBox(100, 40, 40)


def _front_top(edge):
    bounds = edge.BoundBox
    return bounds.YMax < 1e-6 and bounds.ZMin > 39


def _top(edge):
    return edge.BoundBox.ZMin > 39


@pytest.fixture
def plate():
    """With a run of a line, an arc of 20 mm and a line, all tangent."""
    half = math.sqrt(0.5)
    outline = Part.Wire([
        Part.makeLine(V(0, 0, 0), V(40, 0, 0)),
        Part.Arc(V(40, 0, 0), V(40 + 20 * half, 20 - 20 * half, 0),
                 V(60, 20, 0)).toShape(),
        Part.makeLine(V(60, 20, 0), V(60, 50, 0)),
        Part.makeLine(V(60, 50, 0), V(0, 50, 0)),
        Part.makeLine(V(0, 50, 0), V(0, 0, 0))])
    return Part.Face(outline).extrude(V(0, 0, 25))


def _arc_on_top(edge):
    return edge.BoundBox.ZMin > 24 and isinstance(edge.Curve, Part.Circle)


def _line_on_top(edge):
    return edge.BoundBox.ZMin > 24 and edge.BoundBox.YMax < 1e-6


# -- lengths that stay sharp ------------------------------------------------

@pytest.mark.parametrize("options, each", [
    ({}, ROUND * 25),
    ({"Section": "Conic"}, 25 / 6),
    ({"Size": "Width", "Width": 5 * math.sqrt(2)}, ROUND * 25)])
def test_a_length_at_each_end_stays_sharp(doc, box, options, each):
    out = _make(doc, box, _front_top, ShortAtStart=10, ShortAtEnd=25,
                **{"Radius": 5, **options})
    assert _taken(out, box) == pytest.approx(each * 65, rel=1e-4)
    assert len(out.Shape.Faces) == 9    # with one at each step
    assert [words for _at, words in out.Proxy.marks] == ["Start", "End"]


def test_a_changing_radius_reaches_its_ends_where_the_edge_ends(doc, box):
    sizes = {"Along": "Changing", "Radius": 4, "EndRadius": 10,
             "Between": "Straight"}
    whole = _make(doc, box, _front_top, **sizes)
    short = _make(doc, box, _front_top, ShortAtEnd=50, **sizes)
    half = ROUND * 50 * (4 * 4 + 4 * 7 + 7 * 7) / 3
    assert _taken(short, box) == pytest.approx(half, rel=5e-3)
    assert _taken(whole, box) > 2 * half


def test_a_fillet_with_continuous_curvature_can_stop_short(doc, box):
    whole = _make(doc, box, _front_top, Continuity="Curvature")
    short = _make(doc, box, _front_top, Continuity="Curvature",
                  ShortAtStart=40)
    assert _taken(short, box) == pytest.approx(
        0.6 * _taken(whole, box), rel=1e-5)


def test_lengths_longer_than_the_edge_are_refused(doc, box):
    out = _make(doc, box, _front_top, ShortAtStart=60, ShortAtEnd=50)
    assert _keys(out) == ["fillet-too-short"] and out.Shape.isNull()
    out.ShortAtStart, out.ShortAtEnd = -1, 0
    doc.recompute()
    assert _keys(out) == ["fillet-too-short"]


def test_three_edges_of_a_corner_stop_short_of_it_or_at_their_other_end(
        doc, box):
    def at_corner(edge):
        return any(v.Point.distanceToPoint(V(0, 0, 40)) < 1e-6
                   for v in edge.Vertexes)
    whole = _make(doc, box, at_corner)
    for option in ("ShortAtStart", "ShortAtEnd"):
        out = _make(doc, box, at_corner, **{option: 15})
        assert 0.5 < _taken(out, box) / _taken(whole, box) < 1.0


# -- limits -----------------------------------------------------------------

def test_a_point_ends_it_and_it_can_be_on_the_other_side(doc, box):
    limit = _point(doc, 30, 0, 40)
    one = _make(doc, box, _front_top, [limit])
    other = _make(doc, box, _front_top, [limit], OtherStretch=True)
    lengths = [_taken(out, box) / (ROUND * 25) for out in (one, other)]
    assert sorted(lengths) == pytest.approx([30, 70], rel=1e-4)


def test_it_is_between_its_limits_or_beside_them(doc, box):
    limits = [_point(doc, 30, 0, 40), _plane(doc, (80, 0, 40), (1, 0, 0))]
    for other, length in ((False, 50), (True, 50)):
        out = _make(doc, box, _front_top, limits, OtherStretch=other)
        assert _taken(out, box) == pytest.approx(
            ROUND * 25 * length, rel=1e-4)
    assert len(out.Shape.Faces) == 6 + 2 + 2


@pytest.mark.parametrize("normal", [(1, 0.4, 0.3), (1, -0.5, 0.6)])
def test_a_slanted_plane_divides_it_in_two(doc, box, normal):
    limit = _plane(doc, (45, 0, 40), normal)
    parts = [_taken(_make(doc, box, _front_top, [limit], OtherStretch=x),
                    box) for x in (False, True)]
    assert sum(parts) == pytest.approx(ROUND * 25 * 100, rel=1e-4)
    assert min(parts) > 0.3 * sum(parts)


def test_a_curved_surface_and_a_datum_plane_are_limits_too(doc, box):
    tube = _add(doc, Part.makeCylinder(20, 80, V(50, 0, 0)).Faces[0])
    out = _make(doc, box, _front_top, [tube])
    assert _taken(out, box) == pytest.approx(ROUND * 25 * 40, rel=2e-2)
    plane = make_datum_plane(doc)
    plane.Support = (_plane(doc, (0, 0, 0), (1, 0, 0)), ["Face1"])
    plane.Offset = 30
    doc.recompute()
    out = _make(doc, box, _front_top, [plane])
    length = _taken(out, box) / (ROUND * 25)
    assert min(abs(length - 30), abs(length - 70)) < 1e-3
    out.Limits = [(doc.addObject("Part::Feature", "Empty"), ("",))]
    doc.recompute()
    assert _keys(out) == ["input-empty"]


def test_the_planes_and_the_point_of_an_origin_are_limits(doc):
    block = Part.makeBox(100, 40, 40, V(-30, 0, 0))
    part = doc.addObject("App::Part", "Part")
    doc.recompute()
    kinds = {item.TypeId: [] for item in part.Origin.OriginFeatures}
    for item in part.Origin.OriginFeatures:
        kinds[item.TypeId].append(item)
    across = [plane for plane in kinds["App::Plane"] if "YZ" in plane.Name]

    def bottom(edge):
        return edge.BoundBox.YMax < 1e-6 and edge.BoundBox.ZMax < 1e-6
    for limit in across + kinds.get("App::Point", []):
        out = _make(doc, block, bottom, [limit])
        length = _taken(out, block) / (ROUND * 25)
        assert min(abs(length - 30), abs(length - 70)) < 1e-3


def test_a_plane_cuts_off_half_of_a_closed_run(doc, box):
    whole = _make(doc, box, _top)
    out = _make(doc, box, _top, [_plane(doc, (50, 0, 0), (1, 0, 0))])
    assert _taken(out, box) == pytest.approx(0.5 * _taken(whole, box))


def test_a_limit_beside_the_edge_says_so(doc, box):
    out = _make(doc, box, _front_top, [_point(doc, 30, 5, 45)])
    assert _keys(out) == ["limits-off-edge"]
    out = _make(doc, box, _front_top, [_plane(doc, (0, 0, 90), (0, 0, 1))])
    assert _keys(out) == ["limits-miss"]
    assert box.Volume - out.Shape.Volume == pytest.approx(ROUND * 2500)


def test_a_round_edge_takes_a_pair_of_limits(doc):
    tube = Part.makeCylinder(20, 40)
    # the first is where the faces have their seam
    places = [_point(doc, 20, 0, 40), _point(doc, 0, 20, 40)]
    out = _make(doc, tube, _top, places[:1])
    assert _keys(out) == ["limits-closed-edge"]
    whole = _make(doc, tube, _top)
    for other, share in ((False, 0.25), (True, 0.75)):
        out = _make(doc, tube, _top, places, OtherStretch=other)
        assert _taken(out, tube) == pytest.approx(
            share * _taken(whole, tube), rel=1e-4)


def test_a_round_edge_can_stay_sharp_from_where_it_starts(doc):
    tube = Part.makeCylinder(20, 40)
    whole = _make(doc, tube, _top)
    out = _make(doc, tube, _top, ShortAtEnd=10 * math.pi)
    assert _taken(out, tube) == pytest.approx(
        0.75 * _taken(whole, tube), rel=1e-4)


def test_where_two_pipes_meet(doc):
    tee = Part.makeCylinder(20, 100, V(-50, 0, 0), V(1, 0, 0)).fuse(
        Part.makeCylinder(12, 60))
    edge = [i for i, e in enumerate(tee.Edges)
            if not isinstance(e.Curve, (Part.Line, Part.Circle))]
    whole = _make(doc, tee, edge, Radius=3)
    half = _make(doc, tee, edge, [_plane(doc, (0, 0, 20), (1, 0, 0))],
                 Radius=3)
    assert -_taken(half, tee) == pytest.approx(
        -0.5 * _taken(whole, tee), rel=2e-3)    # it adds


def test_an_inner_corner_is_filled_up_to_the_limits(doc):
    outline = Part.makePolygon([
        V(0, 0, 0), V(50, 0, 0), V(50, 0, 12), V(12, 0, 12), V(12, 0, 50),
        V(0, 0, 50), V(0, 0, 0)])
    angle = Part.Face(outline).extrude(V(0, 60, 0))
    out = _make(doc, angle, lambda e: e.BoundBox.YLength > 59 and
                e.CenterOfMass.distanceToPoint(V(12, 30, 12)) < 1e-6,
                Radius=6, ShortAtStart=10, ShortAtEnd=20)
    assert -_taken(out, angle) == pytest.approx(ROUND * 36 * 30, rel=1e-4)


def test_an_open_shell_keeps_its_step_open_if_asked(doc, box):
    shell = Part.Shell([f for f in box.Faces if f.CenterOfMass.z > 39
                        or f.CenterOfMass.y < 1])
    closed = _make(doc, shell, _front_top, ShortAtStart=30)
    left = _make(doc, shell, _front_top, ShortAtStart=30, CloseSteps=False)
    assert _keys(closed) == _keys(left) == []
    assert len(closed.Shape.Faces) == len(left.Shape.Faces) + 1
    assert closed.Shape.Area - left.Shape.Area == pytest.approx(ROUND * 25)
    shown = [f.normalAt(0, 0).dot(f.CenterOfMass - V(50, 20, 20)) > 0
             for f in left.Shape.Faces if isinstance(f.Surface, Part.Plane)]
    before = [f.normalAt(0, 0).dot(f.CenterOfMass - V(50, 20, 20)) > 0
              for f in shell.Faces]
    assert set(shown) == set(before)


# -- alone ------------------------------------------------------------------

def test_the_fillet_alone(doc, box):
    out = _make(doc, box, _front_top, Result="Separate", ShortAtStart=40)
    assert _keys(out) == [] and len(out.Shape.Faces) == 1
    assert out.Shape.Area == pytest.approx(math.pi / 2 * 5 * 60)
    assert out.Proxy.hides(out) == []
    out.Result = "Combined"
    assert out.Proxy.hides(out) == ["Edges"]


# -- only the picked edges --------------------------------------------------

def test_minimal_rounds_the_picked_edge_only(doc, plate):
    line = _make(doc, plate, _line_on_top, Propagation="Minimal")
    assert _taken(line, plate) == pytest.approx(ROUND * 25 * 40, rel=1e-4)
    arc = _make(doc, plate, _arc_on_top, Propagation="Minimal")
    both = _make(doc, plate, lambda e: _line_on_top(e) or _arc_on_top(e),
                 Propagation="Minimal")
    assert _taken(both, plate) == pytest.approx(
        _taken(line, plate) + _taken(arc, plate), rel=1e-4)


def test_minimal_with_a_changing_radius_has_it_on_the_picked_edge(
        doc, plate):
    out = _make(doc, plate, _arc_on_top, Propagation="Minimal",
                Along="Changing", Radius=3, EndRadius=6)
    _good(out)
    places = {words: at for at, words in out.Proxy.marks}
    assert {words.split(":")[0] for words in places} == {"Start", "End"}
    for words, at in places.items():
        size = 3 if words.startswith("Start") else 6
        assert min(at.distanceToPoint(p) for p in (
            V(40, 0, 25), V(60, 20, 25))) < 1e-6
        corner = Part.Vertex(at).distToShape(out.Shape.Faces[
            _round_face(out.Shape)])[0]
        assert corner == pytest.approx(size * (math.sqrt(2) - 1), rel=1e-2)


def _round_face(shape):
    return [i for i, f in enumerate(shape.Faces)
            if isinstance(f.Surface, Part.BSplineSurface)][0]


def test_an_older_minimal_fillet_keeps_running_on(doc, plate):
    out = _make(doc, plate, _arc_on_top, Propagation="Minimal")
    new = _taken(out, plate)
    out.GenSurfAlgo = 2
    out.touch()
    doc.recompute()
    assert plate.Volume - out.Shape.Volume > 2 * new


# -- chamfers ---------------------------------------------------------------

def test_chamfers_have_the_same_limits(doc, box, plate):
    out = _make(doc, box, _front_top, [_point(doc, 30, 0, 40)],
                make_chamfer, Length1=4, OtherStretch=True)
    taken = _taken(out, box)
    assert min(abs(taken - 8 * 30), abs(taken - 8 * 70)) < 1e-3
    out = _make(doc, plate, _line_on_top, (), make_chamfer, Length1=4,
                Propagation="Minimal", ShortAtStart=5, ShortAtEnd=5)
    assert _taken(out, plate) == pytest.approx(8 * 30, rel=1e-4)
    out = _make(doc, box, _front_top, (), make_chamfer, Length1=90)
    assert _keys(out) == ["chamfer-failed"]


# -- conic sections ---------------------------------------------------------

def _conic_share(parameter):
    """Of the square a conic takes from a right corner: integrated."""
    weight = parameter / (1.0 - parameter)
    points = []
    for k in range(20001):
        t = k / 20000
        a, b, c = (1 - t) ** 2, 2 * weight * t * (1 - t), t * t
        points.append((a / (a + b + c), c / (a + b + c)))
    return sum((x0 - x1) * (y0 + y1) / 2
               for (x0, y0), (x1, y1) in zip(points, points[1:]))


@pytest.mark.parametrize("parameter", [0.1, 0.3, math.sqrt(2) - 1, 0.5,
                                       0.7, 0.9])
def test_a_conic_fillet_takes_what_it_should(doc, box, parameter):
    out = _make(doc, box, _front_top, Radius=8, Section="Conic",
                ConicParameter=parameter)
    assert _taken(out, box) == pytest.approx(
        _conic_share(parameter) * 64 * 100, rel=1e-4)


def test_a_conic_fillet_around_a_rim_is_exact(doc):
    tube = Part.makeCylinder(20, 40)
    out = _make(doc, tube, _top, Section="Conic")
    # a parabola takes r²/6 of the section, and its middle is at r/5
    assert _taken(out, tube) == pytest.approx(
        25 / 6 * 2 * math.pi * (20 - 5 / 5), rel=1e-6)


@pytest.mark.parametrize("parameter", [0.25, 0.5, 0.75])
def test_conic_fillets_meet_smoothly_at_a_corner(doc, box, parameter):
    out = _make(doc, box, lambda _edge: True, Radius=6, Section="Conic",
                ConicParameter=parameter)
    shape = _good(out)
    assert len(shape.Faces) == 6 + 12 + 8
    worst = float(out.Proxy.finding.split("within ")[1].split("°")[0])
    assert worst <= 0.5


def test_a_corner_of_extreme_conics_is_refused(doc, box):
    out = _make(doc, box, _top, Section="Conic", ConicParameter=0.9)
    _good(out)      # two edges at each corner are no problem
    out = _make(doc, box, lambda _edge: True, Section="Conic",
                ConicParameter=0.9)
    assert _keys(out) == ["fillet-conic"]


def test_a_conic_fillet_that_changes_with_a_limit(doc, box):
    out = _make(doc, box, _front_top, [_point(doc, 50, 0, 40)],
                Section="Conic", Along="Changing", Radius=4, EndRadius=4)
    assert _taken(out, box) == pytest.approx(16 / 6 * 50, rel=1e-3)


def test_no_conic_when_curvature_is_continuous(doc, box):
    out = _make(doc, box, _front_top, Section="Conic",
                Continuity="Curvature")
    assert {"Section", "ConicParameter"} <= out.Proxy.unused(out)
    _good(out)


# -- corners of faces that are not equally steep --------------------------------


def _leaning(corners):
    face = Part.Face(Part.makePolygon(
        [V(*p, 0) for p in corners + corners[:1]]))
    return face.extrude(V(6, -3, 30))


SQUARE = [(0, -30), (28, 4), (-2, 30), (-30, 3)]
NARROW = [(40, 2), (-10, 33), (-8, -16)]


@pytest.mark.parametrize("corners", (SQUARE, NARROW))
@pytest.mark.parametrize("options", (
    {"Section": "Conic", "ConicParameter": 0.1},
    {"Section": "Conic", "ConicParameter": 0.5},
    {"Section": "Conic", "ConicParameter": 0.9},
    {"Continuity": "Curvature"},
    {"Continuity": "Curvature", "Along": "Changing", "EndRadius": 2.4}))
def test_strips_that_meet_at_uneven_corners(doc, corners, options):
    shape = _leaning(corners)
    out = _make(doc, shape, lambda e: e.BoundBox.ZMin > 29.999, Radius=2.4,
                **options)
    taken = _taken(out, shape)
    assert 0 < taken < 2.0 * 200 * 2.4 ** 2
    assert len(out.Shape.Faces) == len(shape.Faces) + len(corners)
    mesh = Part.Solid(out.Shape.Shells[0]).tessellate(0.01)
    points, triangles = mesh
    volume = abs(sum(points[a].dot(points[b].cross(points[c]))
                     for a, b, c in triangles)) / 6.0
    assert volume == pytest.approx(out.Shape.Volume, rel=1e-3)
