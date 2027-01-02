"""Inputs that are deleted, and places on parts of closed curves."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf.features import (
    make_boundary_curves, make_loft, make_polyline, make_spline,
    make_split, make_translate, make_trim)
from freecad.GenSurf.features import loft_sections, turns

V = App.Vector
UP = V(0, 0, 1)


@pytest.fixture
def doc():
    document = App.newDocument("Deleted")
    document.UndoMode = 1
    yield document
    App.closeDocument(document.Name)


def _shape(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _delete(doc, name):
    doc.openTransaction("Delete")
    doc.removeObject(name)
    doc.commitTransaction()
    doc.recompute()


def _keys(feature):
    return [issue.key for issue in feature.Proxy.issues()]


def _moved(doc):
    _shape(doc, "Body", Part.makeBox(1, 1, 1))
    _shape(doc, "Way", Part.makeLine(V(), V(5, 0, 0)))
    move = make_translate(doc)
    move.Elements = [(doc.Body, [""])]
    move.DirectionRef = (doc.Way, ["Edge1"])
    move.Distance = 10
    doc.recompute()
    assert move.Shape.BoundBox.XMin == pytest.approx(10)
    return move


def test_a_deleted_direction_is_said_and_nothing_moves(doc):
    move = _moved(doc)
    _delete(doc, "Way")
    assert _keys(move) == ["input-deleted"]
    assert "Way" in move.Proxy.issues()[0].message
    assert move.Shape.BoundBox.XMin == pytest.approx(10)
    doc.recompute()
    move.touch()
    doc.recompute()
    assert _keys(move) == ["input-deleted"]   # it does not wear off


def test_another_pick_or_ok_ends_it(doc):
    move = _moved(doc)
    _delete(doc, "Way")
    _shape(doc, "Other", Part.makeLine(V(), V(0, 3, 0)))
    move.DirectionRef = (doc.Other, ["Edge1"])
    doc.recompute()
    assert _keys(move) == []
    assert move.Shape.BoundBox.YMin == pytest.approx(10)
    _delete(doc, "Other")
    from freecad.GenSurf.features import deleted
    deleted.forget(move)      # what OK does
    doc.recompute()
    assert _keys(move) == []
    assert move.Shape.BoundBox.ZMin == pytest.approx(10)


def test_undo_brings_it_back(doc):
    move = _moved(doc)
    _delete(doc, "Way")
    doc.undo()
    doc.recompute()
    assert move.DirectionRef[0].Name == "Way"
    assert list(move.DeletedInputs) == []
    assert _keys(move) == []
    doc.redo()
    doc.recompute()
    assert _keys(move) == ["input-deleted"]


def test_it_is_still_known_in_a_saved_file(doc, tmp_path):
    move = _moved(doc)
    name = move.Name
    _delete(doc, "Way")
    path = str(tmp_path / "deleted.FCStd")
    doc.saveAs(path)
    again = App.openDocument(path)
    try:
        move = again.getObject(name)
        move.touch()
        again.recompute()
        assert _keys(move) == ["input-deleted"]
        assert move.Shape.BoundBox.XMin == pytest.approx(10)
    finally:
        if again.Name != doc.Name:
            App.closeDocument(again.Name)


def _wall(doc, name, x):
    return _shape(doc, name, Part.makePlane(30, 30, V(x, -5, -15),
                                            V(1, 0, 0)))


def test_the_side_of_a_cutter_stays_with_it(doc):
    _shape(doc, "Plate", Part.makePlane(20, 10))
    cut = make_split(doc)
    cut.Element = (doc.Plate, ["Face1"])
    cut.Cutters = [(_wall(doc, "Left", 5), ["Face1"]),
                   (_wall(doc, "Right", 15), ["Face1"])]
    doc.recompute()
    for sides in ([0, 1], [1, 0]):
        cut.OtherSides = sides
        doc.recompute()
        if cut.Shape.Area == pytest.approx(100):
            break
    assert cut.Shape.Area == pytest.approx(100)
    _delete(doc, "Left")
    assert cut.Shape.Area == pytest.approx(150)
    assert _keys(cut) == ["input-deleted"]


def test_trim_keeps_the_sides_of_the_others(doc):
    """Three walls and a floor between them: without the second wall the
    others keep the part they had."""
    for k, x in enumerate((0, 5, 20)):
        _wall(doc, f"Wall{k}", x)
    _shape(doc, "Floor", Part.makePlane(40, 20, V(-10, 0, 0)))
    trim = make_trim(doc)
    trim.Elements = [(doc.getObject(n), ["Face1"])
                     for n in ("Wall0", "Wall1", "Wall2", "Floor")]
    doc.recompute()
    slot = trim.Proxy.side_slot
    sides = [0] * 12
    sides[slot(3, 0)], sides[slot(3, 2)], sides[slot(2, 3)] = 1, 1, 1
    trim.OtherSides = sides
    _delete(doc, "Wall1")
    sides = list(trim.OtherSides)
    assert len(sides) == 6
    assert [k for k, side in enumerate(sides) if side] == sorted(
        (slot(2, 0), slot(2, 1), slot(1, 2)))


def test_a_tangent_stays_at_its_point(doc):
    for k, p in enumerate((V(), V(10, 5, 0), V(20, 0, 0), V(30, 5, 0))):
        _shape(doc, f"P{k + 1}", Part.Vertex(p))
    _shape(doc, "Up", Part.makeLine(V(), V(0, 1, 0)))
    line = make_spline(doc)
    line.Points = [(doc.getObject(f"P{k}"), ["Vertex1"])
                   for k in (1, 2, 3, 4)]
    line.TangentDirections = [(doc.Up, ["Edge1"])]
    line.TangentRows, line.Tensions = [3], [2.0]
    line.TypedDirections, line.TypedRows = [V(1, 0, 0)], [2]
    line.TypedTensions = [1.0]
    doc.recompute()
    _delete(doc, "P2")
    assert list(line.TangentRows) == [2]
    assert list(line.Tensions) == [2.0]
    assert list(line.TypedRows) == [] and list(line.TypedDirections) == []
    edge = line.Shape.Edges[0]
    at = edge.Curve.parameter(V(20, 0, 0))
    assert abs(edge.tangentAt(at).y) == pytest.approx(1)
    _delete(doc, "Up")
    assert list(line.TangentRows) == [] and list(line.Tensions) == []


def test_loft_rows_follow_their_sections(doc):
    for k in range(4):
        _shape(doc, f"Ring{k}", Part.makeCircle(5 + k, V(0, 0, 10 * k)))
    _shape(doc, "Seam", Part.Vertex(V(0, 7, 20)))
    _shape(doc, "End", Part.makePlane(4, 4))
    loft = make_loft(doc)
    loft.Sections = [(doc.getObject(f"Ring{k}"), ["Edge1"])
                     for k in range(4)]
    loft.SeamPoints, loft.SeamPointRows = [(doc.Seam, ["Vertex1"])], [2]
    loft.SectionSupports = [(doc.End, ["Face1"])]
    loft.SectionSupportRows = [3]
    loft.SectionContinuities = [0, 0, 0, 1]
    loft.SectionDirections = [0, 0, 1, 0]
    _delete(doc, "Ring1")
    assert list(loft.SeamPointRows) == [1]
    assert list(loft.SectionSupportRows) == [2]
    assert list(loft.SectionContinuities) == [0, 0, 1]
    assert list(loft.SectionDirections) == [0, 1, 0]
    _delete(doc, "Seam")
    assert list(loft.SeamPointRows) == []


# -- places on parts of closed curves ------------------------------------


def test_rails_on_arcs_that_pass_the_start_of_their_circle(doc):
    sections = [_shape(doc, f"Arc{k}", Part.makeCircle(
        5, V(40 * k, 0, 0), V(1, 0, 0), -90, 90)) for k in (0, 1)]
    ends = [[s.Shape.valueAt(t) for t in s.Shape.ParameterRange]
            for s in sections]
    rails = []
    for k in (0, 1):
        a, b = ends[0][k], ends[1][k]
        middle = (a + b) / 2 + (a - V(a.x, 0, 0)).normalize() * 3
        rails.append(_shape(doc, f"Rail{k}", Part.Arc(
            a, middle, b).toShape()))
    loft = make_loft(doc)
    loft.Sections = [(s, ["Edge1"]) for s in sections]
    loft.Rails = [(r, ["Edge1"]) for r in rails]
    doc.recompute()
    assert _keys(loft) == []
    for rail in rails:
        for p in rail.Shape.discretize(9):
            assert loft.Shape.distToShape(Part.Vertex(p))[0] < 1e-3


def test_a_limit_on_such_an_arc(doc):
    arc = Part.makeCircle(5, V(), UP, -90, 90)
    half = Part.Face(Part.Wire([arc, Part.makeLine(
        arc.valueAt(arc.LastParameter), arc.valueAt(arc.FirstParameter))]))
    plate = _shape(doc, "Half", half)
    number = next(k for k, e in enumerate(half.Edges, 1)
                  if isinstance(e.Curve, Part.Circle))
    at = 5 * math.sqrt(0.5)
    point = _shape(doc, "Stop", Part.Vertex(V(at, at, 0)))
    edge = make_boundary_curves(doc)
    edge.Edge = (plate, [f"Edge{number}"])
    edge.Propagation = "None"
    edge.Limit1 = (point, ["Vertex1"])
    doc.recompute()
    whole = 5 * math.pi
    assert min(abs(edge.Shape.Length - share * whole)
               for share in (0.25, 0.75)) < 1e-6


@pytest.mark.parametrize("curve, low, high", [
    (Part.Ellipse(V(), 10, 6), 0.0, 2 * math.pi),
    (Part.Ellipse(V(), 10, 0.5), 1.0, 5.0),
    (Part.Hyperbola(V(), 3, 2), -1.5, 1.5),
    (Part.Parabola(), -3.0, 3.0),
    (Part.Circle(V(), UP, 3), 4.0, 9.0)])
def test_a_place_at_a_length(curve, low, high):
    """The kernel misses it by up to 2 % on an ellipse."""
    if isinstance(curve, Part.Parabola):
        curve.Focal = 0.5
    whole = curve.length(low, high)
    for share in (0.0, 0.1, 0.5, 0.8, 1.0):
        on = turns.at_length(curve, low, share * whole)
        back = turns.at_length(curve, high, -share * whole)
        assert (curve.length(low, on) if on > low else 0.0) == \
            pytest.approx(share * whole, abs=1e-9)
        assert (curve.length(back, high) if back < high else 0.0) == \
            pytest.approx(share * whole, abs=1e-9)


def test_half_way_an_ellipse():
    wire = Part.Wire(Part.Ellipse(V(), 10, 0.5).toShape())
    section = loft_sections.Section.from_wire(wire)
    for share, place in ((0.25, V(0, 0.5, 0)), (0.5, V(-10, 0, 0)),
                         (0.75, V(0, -0.5, 0))):
        assert (section.point_at(share) - place).Length < 1e-9


def test_the_alignment_table_follows_the_curve():
    spline = Part.BSplineCurve()
    spline.interpolate([V(10 * math.cos(a), (7 + math.sin(3 * a))
                          * math.sin(a), 0) for a in (
        2 * math.pi * k / 13 for k in range(13))], PeriodicFlag=True)
    for shape in (spline.toShape(), Part.Ellipse(V(), 10, 4).toShape()):
        section = loft_sections.Section.from_wire(Part.Wire(shape))
        table = loft_sections._Around(section)
        shares = [0.0, 0.013, 0.2, 0.47, 0.731, 0.999]
        for share, place in zip(shares, table(shares)):
            assert (section.point_at(share) - V(*place)).Length < 1e-5


def test_a_corner_of_a_polyline_keeps_its_own_radius(doc):
    places = (0, 0), (80, 0), (80, 60), (150, 70), (180, 0)
    points = []
    for x, y in places:
        point = doc.addObject("Part::Feature", "Point")
        point.Shape = Part.Vertex(x, y, 0)
        points.append(point)
    line = make_polyline(doc)
    line.Points = [(point, ["Vertex1"]) for point in points]
    line.Radius, line.OwnCorners, line.OwnRadii = 5, [2, 4], [15, 9]
    doc.recompute()
    doc.removeObject(points[1].Name)
    doc.recompute()
    assert (line.OwnCorners, line.OwnRadii) == ([3], [9])
    radii = [round(edge.Curve.Radius, 9) for edge in line.Shape.Edges
             if isinstance(edge.Curve, Part.Circle)]
    assert radii == [5, 9]
