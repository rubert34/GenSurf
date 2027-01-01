"""Extremum, Nearest Piece and Isoparametric Curve."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector


def _add(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def _make(kind, doc, **values):
    from freecad.GenSurf import features
    obj = getattr(features, f"make_{kind}")(doc)
    for name, value in values.items():
        if hasattr(value, "Shape"):
            several = obj.getTypeIdOfProperty(name).endswith("List")
            value = [(value, [""])] if several else (value, "")
        setattr(obj, name, value)
    return obj


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def _at(obj):
    return tuple(round(c, 5) + 0.0 for c in obj.Shape.Vertexes[0].Point)


def _wavy():
    bs = Part.BSplineSurface()
    bs.interpolate([[V(x * 12, y * 12, 6 * math.sin(x * .7)
                       + 4 * math.cos(y * .6)) for y in range(7)]
                    for x in range(7)])
    return bs.toShape()


# -- Extremum -----------------------------------------------------------------


@pytest.mark.parametrize("turn", [0, 37])
def test_top_and_bottom_of_a_ball(doc, turn):
    """Also where the top is not at the ball's own pole."""
    ball = Part.makeSphere(10, V(1, 2, 3))
    ball.rotate(V(1, 2, 3), V(1, 1, 0), turn)
    ball = _add(doc, ball)
    for keep, z in (("Largest", 13), ("Smallest", -7)):
        top = _make("extremum", doc, Element=ball, Keep=keep)
        assert_recomputes(doc)
        assert top.Shape.ShapeType == "Vertex"
        assert _at(top) == (1, 2, z)
        assert top.Value == pytest.approx(z)
        assert not _keys(top)


@pytest.mark.parametrize("size", [0.01, 1, 1000])
def test_height_along_a_picked_direction(doc, size):
    ball = _add(doc, Part.makeSphere(10 * size))
    way = _add(doc, Part.makeLine(V(), V(1, 2, 2)))
    top = _make("extremum", doc, Element=ball, Along="Picked",
                DirectionRef=(way, "Edge1"))
    assert_recomputes(doc)
    far = (top.Shape.Point - V(10, 20, 20) * (size / 3)).Length
    assert far < 1e-5 * max(size, 1)


def test_level_parts_come_out_whole(doc):
    lying = _add(doc, Part.makeCylinder(5, 20, V(), V(1, 0, 0)))
    box = _add(doc, Part.makeBox(10, 20, 30))
    line = _make("extremum", doc, Element=lying)
    face = _make("extremum", doc, Element=box)
    edge = _make("extremum", doc, Element=box, Tie1="+X")
    point = _make("extremum", doc, Element=box, Tie1="+X", Tie2="-Y")
    assert_recomputes(doc)
    assert line.Shape.ShapeType == "Edge"
    assert line.Shape.Length == pytest.approx(20)
    assert line.Shape.BoundBox.ZMin == pytest.approx(5)
    assert face.Shape.ShapeType == "Face"
    assert face.Shape.Area == pytest.approx(200)
    assert edge.Shape.ShapeType == "Edge"
    assert edge.Shape.Length == pytest.approx(20)
    assert _at(point) == (10, 0, 30)


def test_distance_from_a_point_an_axis_and_a_plane(doc):
    torus = _add(doc, Part.makeTorus(20, 5))
    axis = _add(doc, Part.makeLine(V(0, 0, -9), V(0, 0, 9)))
    spot = _add(doc, Part.Vertex(3, 0, 0))
    wide = _make("extremum", doc, Element=torus, Measure="Distance",
                 From=axis)
    neck = _make("extremum", doc, Element=torus, Measure="Distance",
                 From=axis, Keep="Smallest")
    away = _make("extremum", doc, Element=torus, Measure="Distance",
                 From=spot)
    assert_recomputes(doc)
    assert wide.Value == pytest.approx(25, abs=1e-6)
    assert wide.Shape.Length == pytest.approx(50 * math.pi)
    assert neck.Value == pytest.approx(15, abs=1e-6)
    assert _at(away) == (-25, 0, 0)
    flat = _make("extremum", doc, Element=torus, Measure="Distance",
                 From=_add(doc, Part.makePlane(5, 5)))
    assert_recomputes(doc)
    assert flat.Value == pytest.approx(5)
    assert _keys(flat) == ["extremum-tie"]   # a circle above, one below


def test_angle_around_an_axis(doc):
    arc = _add(doc, Part.ArcOfCircle(Part.Circle(V(), V(0, 0, 1), 10),
                                     .3, 2.2).toShape())
    axis = _add(doc, Part.makeLine(V(), V(0, 0, 1)))
    along_y = _add(doc, Part.makeLine(V(), V(0, 1, 0)))
    for start, turn in ((None, 0), (along_y, 90)):
        for keep, angle in (("Largest", 2.2), ("Smallest", .3)):
            end = _make("extremum", doc, Element=arc, Measure="Angle",
                        Axis=axis, Keep=keep)
            if start:
                end.Start = (start, "")
            assert_recomputes(doc)
            assert end.Value == pytest.approx(math.degrees(angle) - turn)
            assert not _keys(end)
    ring = _add(doc, Part.Circle(V(), V(0, 0, 1), 10).toShape())
    end = _make("extremum", doc, Element=ring, Measure="Angle", Axis=axis)
    assert_recomputes(doc)
    assert "extremum-behind" in _keys(end)


def test_equal_humps_tie_until_a_direction_chooses(doc):
    bs = Part.BSplineCurve()
    bs.interpolate([V(0, 0, 0), V(10, 0, 8), V(20, 0, -3), V(30, 0, 8),
                    V(40, 0, 0)])
    curve = _add(doc, bs.toShape())
    both = _make("extremum", doc, Element=curve)
    right = _make("extremum", doc, Element=curve, Tie1="+X")
    assert_recomputes(doc)
    assert len(both.Shape.Vertexes) == 2
    assert _keys(both) == ["extremum-tie"]
    assert right.Shape.Point.x > 30
    assert not _keys(right)


@pytest.mark.parametrize("keep, sign", [("Largest", 1), ("Smallest", -1)])
def test_nothing_on_a_wavy_surface_is_higher(doc, keep, sign):
    wavy = _wavy()
    top = _make("extremum", doc, Element=_add(doc, wavy), Keep=keep)
    assert_recomputes(doc)
    surface = wavy.Faces[0].Surface
    best = max(sign * surface.value(i / 300, j / 300).z
               for i in range(301) for j in range(301))
    assert sign * top.Value >= best - 1e-9
    assert sign * top.Value < best + 1e-2
    assert wavy.distToShape(top.Shape)[0] < 1e-6


def test_whole_element_or_just_the_picked_face(doc):
    box = _add(doc, Part.makeBox(10, 20, 30))
    low = next(f"Face{i + 1}" for i, f in enumerate(box.Shape.Faces)
               if f.CenterOfMass.z < 1e-9)
    face = _make("extremum", doc, Element=(box, low))
    whole = _make("extremum", doc, Element=(box, low), Whole=True)
    assert_recomputes(doc)
    assert (face.Value, whole.Value) == (pytest.approx(0), pytest.approx(30))


# -- Nearest Piece ------------------------------------------------------------


def _three(doc):
    return _add(doc, Part.makeCompound([
        Part.makeBox(2, 2, 2, V(x, 0, 0)) for x in (0, 10, 30)]))


@pytest.mark.parametrize("keep, rank, x", [
    ("Nearest", 1, 31), ("Nearest", 2, 11), ("Nearest", 3, 1),
    ("Farthest", 1, 1)])
def test_piece_by_distance(doc, keep, rank, x):
    piece = _make("nearest_piece", doc, Source=_three(doc),
                  Reference=_add(doc, Part.Vertex(31, 5, 0)), Keep=keep,
                  Rank=rank)
    assert_recomputes(doc)
    assert piece.Shape.ShapeType == "Solid"
    assert piece.Shape.BoundBox.Center.x == pytest.approx(x)
    assert piece.Proxy.finding.startswith("3 pieces")


def test_piece_near_a_datum_plane(doc):
    plane = doc.addObject("App::Plane", "Datum")
    plane.Placement = App.Placement(V(12, 0, 0),
                                    App.Rotation(V(0, 1, 0), 90))
    piece = _make("nearest_piece", doc, Source=_three(doc))
    piece.Reference = (plane, "")
    assert_recomputes(doc)
    assert piece.Shape.BoundBox.Center.x == pytest.approx(11)


def test_tie_and_rank_are_explained(doc):
    source = _three(doc)
    half = _add(doc, Part.Vertex(6, 1, 1))
    tie = _make("nearest_piece", doc, Source=source, Reference=half)
    assert_recomputes(doc)
    assert _keys(tie) == ["piece-tie"]
    tie.Rank = 4
    doc.recompute()
    assert not tie.isValid()


def test_what_hangs_together_is_one_piece(doc):
    lines = Part.makeCompound([
        Part.makeLine(V(0, 0, 0), V(5, 0, 0)),
        Part.makeLine(V(20, 0, 0), V(25, 0, 0)),
        Part.makeLine(V(5, 0, 0), V(5, 5, 0))])
    faces = Part.makeCompound(Part.makeBox(5, 5, 5).Faces
                              + [Part.makePlane(3, 3, V(20, 0, 0))])
    origin = _add(doc, Part.Vertex(0, 0, 0))
    wire = _make("nearest_piece", doc, Source=_add(doc, lines),
                 Reference=origin)
    shell = _make("nearest_piece", doc, Source=_add(doc, faces),
                  Reference=origin)
    assert_recomputes(doc)
    assert (wire.Shape.ShapeType, len(wire.Shape.Edges)) == ("Wire", 2)
    assert (shell.Shape.ShapeType, len(shell.Shape.Faces)) == ("Shell", 6)


def test_piece_is_chosen_again_when_the_number_changes(doc):
    """A wavy curve through a plane: the crossing near the reference
    stays, however many there are."""
    wave = _add(doc, Part.makePolygon([V(x, 0, (-1) ** x * 3)
                                       for x in range(6)]))
    flat = _add(doc, Part.makePlane(20, 20, V(-5, -10, 0)))
    cross = _make("intersection", doc)
    cross.Element1, cross.Element2 = (wave, ""), (flat, "Face1")
    piece = _make("nearest_piece", doc, Source=cross,
                  Reference=_add(doc, Part.Vertex(5, 0, 0)))
    assert_recomputes(doc)
    assert _at(piece) == (4.5, 0, 0)
    wave.Shape = Part.makePolygon([V(x, 0, (-1) ** x * 3)
                                   for x in range(9)])
    assert_recomputes(doc)
    assert piece.Shape.Point.x in (pytest.approx(4.5), pytest.approx(5.5))


# -- Isoparametric Curve ------------------------------------------------------


def test_lines_of_simple_surfaces_stay_simple(doc):
    tube = _add(doc, Part.makeCylinder(10, 40))
    side = next(f"Face{i + 1}" for i, f in enumerate(tube.Shape.Faces)
                if isinstance(f.Surface, Part.Cylinder))
    iso = _make("isoparametric_curve", doc, Surfaces=[(tube, [side])],
                Lines="Both", PositionU=25, PositionV=75)
    assert_recomputes(doc)
    ring, line = iso.Shape.Edges
    assert isinstance(ring.Curve, Part.Circle)
    assert ring.BoundBox.ZMin == pytest.approx(30)
    assert isinstance(line.Curve, Part.Line)
    assert line.Length == pytest.approx(40)
    assert line.BoundBox.Center.y == pytest.approx(10)


def test_line_stops_at_a_hole_unless_trims_are_ignored(doc):
    plate = Part.makePlane(40, 40).cut(
        Part.makeCylinder(5, 2, V(20, 20, -1)))
    iso = _make("isoparametric_curve", doc, Surfaces=_add(doc, plate))
    assert_recomputes(doc)
    assert sorted(e.Length for e in iso.Shape.Edges) == \
        pytest.approx([15, 15])
    iso.IgnoreTrims = True
    assert_recomputes(doc)
    assert [e.Length for e in iso.Shape.Edges] == pytest.approx([40])


def test_line_through_points(doc):
    wavy = _add(doc, _wavy())
    surface = wavy.Shape.Faces[0].Surface
    on, off = surface.value(.3, .6), surface.value(.7, .2) + V(0, 0, 2)
    points = _add(doc, Part.makeCompound([Part.Vertex(on),
                                          Part.Vertex(off)]))
    iso = _make("isoparametric_curve", doc, Surfaces=wavy, Where="Points",
                Points=[(points, ["Vertex1", "Vertex2"])], Lines="V")
    assert_recomputes(doc)
    assert len(iso.Shape.Edges) == 2
    assert iso.Shape.distToShape(Part.Vertex(on))[0] < 1e-6
    assert "away from the surface" in iso.Proxy.finding
    assert all(e.Curve.Degree == surface.VDegree for e in iso.Shape.Edges)
    for p in iso.Shape.Edges[0].discretize(20):
        assert surface.parameter(p)[0] == pytest.approx(.3, abs=1e-6)


def test_lines_are_spread_between_the_borders(doc):
    flat = _add(doc, Part.makePlane(60, 40))
    iso = _make("isoparametric_curve", doc, Surfaces=flat, Lines="U",
                Where="Evenly spread", Number=3)
    assert_recomputes(doc)
    assert [e.BoundBox.YMin for e in iso.Shape.Edges] == \
        pytest.approx([10, 20, 30])


@pytest.mark.parametrize("rounded", [False, True])
def test_line_runs_all_round_a_box(doc, rounded):
    """Over sharp edges and over fillets."""
    box = Part.makeBox(10, 20, 30)
    if rounded:
        box = box.makeFillet(2, box.Edges)
    box = _add(doc, box)
    side = next(i for i, f in enumerate(box.Shape.Faces)
                if f.BoundBox.XMax < 1e-6)
    across = "U" if abs(box.Shape.Faces[side].Surface.uIso(0).tangent(0)[
        0].z) > 0.5 else "V"
    iso = _make("isoparametric_curve", doc, Lines=across, Whole=True,
                Surfaces=[(box, [f"Face{side + 1}"])])
    other = _make("isoparametric_curve", doc, Whole=True,
                  Lines="UV".replace(across, ""),
                  Surfaces=[(box, [f"Face{side + 1}"])])
    assert_recomputes(doc)
    for ring, want in ((iso, 60), (other, 80)):
        assert ring.Shape.isClosed()
        assert ring.Shape.Length == pytest.approx(
            want - (16 - 4 * math.pi if rounded else 0), abs=1e-4)
    iso.RunOn = False
    assert_recomputes(doc)
    assert len(iso.Shape.Edges) == 1


def test_a_click_places_the_line(doc):
    flat = _add(doc, Part.makePlane(60, 40))
    flat.Placement.Base = V(0, 0, 7)
    iso = _make("isoparametric_curve", doc, Lines="Both")
    assert not iso.Proxy.picked_at(iso, "Surfaces", flat, "Face1",
                                   (15, 30, 7))
    iso.Surfaces = [(flat, ["Face1"])]
    assert (iso.PositionU, iso.PositionV) == (25, 75)
    assert iso.Proxy.picked_at(iso, "Surfaces", flat, "Face1", (30, 10, 7))
    assert (iso.PositionU, iso.PositionV) == (50, 25)
    assert_recomputes(doc)
    assert {round(e.Length) for e in iso.Shape.Edges} == {40, 60}


@pytest.mark.parametrize("kind, mode", [
    ("extremum", "Measure"), ("isoparametric_curve", "Where")])
def test_modes_show_what_they_require(doc, kind, mode):
    from freecad.GenSurf import features
    obj = getattr(features, f"make_{kind}")(doc)
    for value in obj.getEnumerationsOfProperty(mode):
        setattr(obj, mode, value)
        hidden = obj.Proxy.unused(obj)
        assert not hidden & set(obj.Proxy.required(obj))
        assert all(hasattr(obj, name) for name in hidden)
