"""Taking trims off again."""

import math

import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import (make_split, make_trim,
                                       make_untrim)

V = App.Vector


def _add(doc, shape, name="Base"):
    item = doc.addObject("Part::Feature", name)
    item.Shape = shape
    return item


def _wave(side=40):
    surface = Part.BSplineSurface()
    surface.interpolate([[V(x * side / 4, y * side / 4, math.sin(x + y / 2))
                          for y in range(5)] for x in range(5)])
    return surface.toShape()


def _edge(shape, x, y, z=None):
    """The name of the edge that passes closest to a place."""
    def far(edge):
        return edge.distToShape(Part.Vertex(x, y, z or 0))[0] \
            if z is not None else min(
                math.hypot(p.x - x, p.y - y) for p in edge.discretize(50))
    best = min(range(len(shape.Edges)), key=lambda i: far(shape.Edges[i]))
    return f"Edge{best + 1}"


def _untrim(doc, *picks, **options):
    feature = make_untrim(doc)
    feature.Elements = list(picks)
    for name, value in options.items():
        setattr(feature, name, value)
    doc.recompute()
    return feature


def _keys(feature):
    return [issue.key for issue in feature.Proxy.issues()]


def _same(one, other):
    """Does one cover the other, no more and no less?"""
    return one.Area == pytest.approx(other.Area, rel=1e-5) and \
        one.common(other).Area == pytest.approx(other.Area, rel=1e-5)


def _trimmed():
    """A free-form face with a hole, a slanted cut and a rounded corner."""
    whole = _wave()
    face = whole.cut(Part.makeCylinder(4, 40, V(12, 15, -20)))
    block = Part.makeBox(40, 120, 80, V(0, -60, -40))
    block.rotate(V(), V(0, 0, 1), 15)
    block.translate(V(34, 20, 0))
    face = face.cut(block)
    return whole, face.Faces[0]


# -- faces ------------------------------------------------------------------


def test_a_free_form_face_gets_all_of_its_surface_back(doc):
    whole, face = _trimmed()
    assert face.Area < 0.95 * whole.Area
    feature = _untrim(doc, (_add(doc, face), ["Face1"]))
    assert _same(feature.Shape, whole) and not _keys(feature)
    assert feature.Shape.Faces[0].normalAt(0.5, 0.5).dot(
        face.normalAt(0.5, 0.5)) > 0.99


def test_holes_only_and_outline_only(doc):
    whole, face = _trimmed()
    hole = whole.Area - whole.cut(Part.makeCylinder(
        4, 40, V(12, 15, -20))).Area
    base = _add(doc, face)
    feature = _untrim(doc, (base, ["Face1"]), Remove="Holes")
    assert len(feature.Shape.Faces) == 1
    assert feature.Shape.Area == pytest.approx(face.Area + hole, rel=1e-6)
    feature.Remove = "Outline"
    doc.recompute()
    assert feature.Shape.Area == pytest.approx(whole.Area - hole, rel=1e-6)
    assert len(feature.Shape.Wires) == 2


def test_a_face_that_was_never_trimmed(doc):
    feature = _untrim(doc, (_add(doc, _wave()), ["Face1"]))
    assert _keys(feature) == ["nothing-to-restore"] and feature.Shape.Faces


def test_a_turned_round_face_keeps_its_side(doc):
    _whole, face = _trimmed()
    face.reverse()
    feature = _untrim(doc, (_add(doc, face), ["Face1"]))
    assert feature.Shape.Faces[0].normalAt(0.5, 0.5).dot(
        face.normalAt(0.5, 0.5)) > 0.99


def test_a_flat_face_without_limits(doc):
    """The smallest rectangle around what is left, however it is turned."""
    points = [V(0, 0), V(30, 0), V(30, 12), V(18, 20), V(0, 20), V(0, 0)]
    face = Part.Face(Part.makePolygon(points))
    face.rotate(V(), V(1, 2, 3), 40)
    feature = _untrim(doc, (_add(doc, face), ["Face1"]))
    assert feature.Shape.Area == pytest.approx(600)
    assert "furthest points" in feature.Proxy.finding


def test_the_limits_of_a_plane_come_from_before_the_cut(doc):
    disc = _add(doc, Part.Face(Part.Wire([Part.makeCircle(20)])), "Disc")
    source = disc
    for at in (5, 12):
        cut = make_split(doc)
        cut.Element = (source, ["Face1"])
        cut.Cutters = [(_add(doc, Part.makePlane(
            80, 80, V(at, -40, -40), V(1, 0, 0))), ["Face1"])]
        doc.recompute()
        source = cut
    assert source.Shape.Area < 0.2 * disc.Shape.Area
    feature = _untrim(doc, (source, ["Face1"]))
    assert _same(feature.Shape, disc.Shape)
    assert feature.Proxy.finding == "Limits from Disc"


def test_a_tube(doc):
    """A hole on its seam is a hole too; a slanted rim is its outline."""
    tube = Part.makeCylinder(10, 30).Faces[0]
    drilled = tube.cut(Part.makeCylinder(3, 40, V(0, 0, 10), V(1, 0, 0)))
    slant = Part.makeBox(80, 80, 40, V(-40, -40, 0))
    slant.rotate(V(), V(1, 0, 0), 20)
    slant.translate(V(0, 0, 25))
    drilled = drilled.cut(slant).Faces[0]
    base = _add(doc, drilled)
    feature = _untrim(doc, (base, ["Face1"]), Remove="Holes")
    assert feature.Shape.Area == pytest.approx(
        tube.cut(slant).Area, rel=1e-6)
    feature.Remove = "Everything"
    doc.recompute()
    top = drilled.BoundBox.ZMax
    assert feature.Shape.Area == pytest.approx(2 * math.pi * 10 * top,
                                               rel=1e-4)


def test_a_bite_out_of_the_rim_of_a_tube(doc):
    """On the seam, where the flat picture of a tube jumps a whole turn."""
    tube = Part.makeCylinder(10, 30).Faces[0]
    for middle in (V(10, 0, 30), V(0, 10, 30)):
        bitten = tube.cut(Part.makeSphere(6, middle)).Faces[0]
        names = [f"Edge{i + 1}" for i, e in enumerate(bitten.Edges)
                 if 20 < e.CenterOfMass.z < 29.9]
        feature = _untrim(doc, (_add(doc, bitten), names))
        assert feature.Shape.Area == pytest.approx(tube.Area)


def test_a_piece_of_a_tube_goes_all_the_way_round(doc):
    quarter = Part.makeCylinder(10, 30, V(), V(0, 0, 1), 90).Faces[0]
    base = (_add(doc, quarter), ["Face1"])
    assert _keys(_untrim(doc, base)) == ["nothing-to-restore"]
    feature = _untrim(doc, base, FullTurn=True)
    assert feature.Shape.Area == pytest.approx(4 * quarter.Area)


# -- edges --------------------------------------------------------------------


def test_one_edge_of_a_free_form_face(doc):
    """The sides beside a slanted cut go on to the corners."""
    whole, face = _trimmed()
    base = _add(doc, face)
    hole = whole.Area - whole.cut(Part.makeCylinder(
        4, 40, V(12, 15, -20))).Area
    names = [f"Edge{i + 1}" for i, e in enumerate(face.Edges)
             if e.BoundBox.XMin > 20 and e.BoundBox.YLength > 20]
    feature = _untrim(doc, (base, names))
    assert feature.Shape.Area == pytest.approx(whole.Area - hole, rel=1e-5)
    # the other edges are where they were
    assert len(feature.Shape.Wires) == 2


def test_one_hole_of_two(doc):
    plate = Part.makePlane(40, 20)
    for x in (10, 30):
        plate = plate.cut(Part.makeCylinder(3, 10, V(x, 10, -5)))
    plate = plate.Faces[0]
    feature = _untrim(doc, (_add(doc, plate), [_edge(plate, 13, 10)]))
    assert len(feature.Shape.Wires) == 2
    assert feature.Shape.Area == pytest.approx(800 - 9 * math.pi)


@pytest.mark.parametrize("points, edge, area", [
    # a corner cut off: the sides meet again
    ([(0, 0), (30, 0), (30, 12), (22, 20), (0, 20)], (26, 16), 600),
    # a notch in a side: the side is whole again
    ([(0, 0), (10, 0), (15, 6), (20, 0), (30, 0), (30, 20), (0, 20)],
     (12, 2.4, 18, 2.4), 600),
    # the end of a strip, cut at an angle: square, as far as it went
    ([(0, 0), (30, 0), (22, 20), (0, 20)], (26, 10), 600),
])
def test_an_edge_of_a_flat_face(doc, points, edge, area):
    face = Part.Face(Part.makePolygon(
        [V(*p) for p in points] + [V(*points[0])]))
    names = [_edge(face, *edge[i:i + 2]) for i in range(0, len(edge), 2)]
    feature = _untrim(doc, (_add(doc, face), names))
    assert feature.Shape.Area == pytest.approx(area)
    assert not _keys(feature)


def test_a_bite_out_of_a_disc(doc):
    disc = Part.Face(Part.Wire([Part.makeCircle(10)]))
    face = disc.cut(Part.makeBox(20, 40, 10, V(4, -20, -5))).Faces[0]
    base = _add(doc, face)
    feature = _untrim(doc, (base, [_edge(face, 4, 0)]))
    assert feature.Shape.Area == pytest.approx(disc.Area)
    bite = disc.cut(Part.makeCylinder(4, 10, V(10, 0, -5))).Faces[0]
    feature = _untrim(doc, (_add(doc, bite), [_edge(bite, 6, 0)]),
                      Gap="Straight across")
    chord = [v.Point for v in bite.Vertexes]
    half = math.asin((chord[0] - chord[1]).Length / 20)
    assert feature.Shape.Area == pytest.approx(
        100 * (math.pi - half + math.sin(half) * math.cos(half)))


def test_the_other_faces_stay(doc):
    left = Part.makePlane(20, 20)
    right = Part.makePlane(20, 20, V(20, 0, 0)).cut(Part.makeCylinder(
        3, 10, V(30, 10, -5)))
    shell = Part.makeShell([left, right.Faces[0]])
    shell.sewShape()
    feature = _untrim(doc, (_add(doc, shell), [_edge(shell, 33, 10)]))
    assert len(feature.Shape.Faces) == 2 and len(feature.Shape.Shells) == 1
    assert feature.Shape.Area == pytest.approx(800)
    middle = _untrim(doc, (_add(doc, shell), [_edge(shell, 20, 10)]))
    assert _keys(middle) == ["edge-shared"]


def test_a_hole_drilled_in_a_solid(doc):
    """The edge belongs to the face that it is a hole of."""
    block = Part.makeBox(20, 20, 20).cut(Part.makeCylinder(
        4, 20, V(10, 10, 0)))
    base = _add(doc, block)
    feature = _untrim(doc, (base, [_edge(block, 14, 10, 20)]))
    assert feature.Shape.Area == pytest.approx(400)
    assert feature.Proxy.hides(feature) == ()


# -- curves -------------------------------------------------------------------


def test_a_curve(doc):
    line = Part.BSplineCurve()
    line.interpolate([V(0, 0), V(10, 5), V(20, 0), V(30, 5)])
    whole = line.toShape()
    piece = line.toShape(*(whole.FirstParameter + x * whole.Length
                           for x in (0.2, 0.7)))
    for shape in (piece, piece.reversed()):
        feature = _untrim(doc, (_add(doc, shape), ["Edge1"]))
        assert feature.Shape.Length == pytest.approx(whole.Length)
    arc = _add(doc, Part.makeCircle(5, V(), V(0, 0, 1), 20, 90))
    assert _keys(_untrim(doc, (arc, ["Edge1"]))) == ["nothing-to-restore"]
    feature = _untrim(doc, (arc, ["Edge1"]), FullTurn=True)
    assert feature.Shape.Length == pytest.approx(10 * math.pi)


def test_a_line_from_before_the_cut(doc):
    line = _add(doc, Part.makeLine(V(), V(30, 0, 0)), "Long")
    cut = make_split(doc)
    cut.Element = (line, ["Edge1"])
    cut.Cutters = [(_add(doc, Part.makePlane(
        20, 20, V(12, -10, -10), V(1, 0, 0))), ["Face1"])]
    doc.recompute()
    assert cut.Shape.Length < 29
    feature = _untrim(doc, (cut, ["Edge1"]))
    assert feature.Shape.Length == pytest.approx(30)
    assert feature.Proxy.finding == "Limits from Long"


def test_a_trim_gives_back_each_of_its_elements(doc):
    """A patch with corners: back to the patch, not to the larger surface
    it is a part of."""
    patch = _wave().cut(Part.makeBox(60, 60, 60, V(30, -10, -30))).Faces[0]
    first = _add(doc, patch, "Patch")
    corners = [V(15, 0, -9), V(15, 40, -9), V(15, 40, 9), V(15, 0, 9)]
    wall = _add(doc, Part.Face(Part.makePolygon(corners + corners[:1])),
                "Wall")
    trim = make_trim(doc)
    trim.Elements = [(first, ["Face1"]), (wall, ["Face1"])]
    doc.recompute()
    assert len(trim.Shape.Faces) == 2
    whole = [patch.Area, wall.Shape.Area]
    names = ["Face1", "Face2"]
    assert all(f.Area < 0.9 * max(whole) for f in trim.Shape.Faces)
    feature = _untrim(doc, (trim, names))
    assert sorted(f.Area for f in feature.Shape.Faces) == pytest.approx(
        sorted(whole))
    assert "Limits from Patch" in feature.Proxy.finding


def test_options_are_shown_where_they_matter(doc):
    base = _add(doc, _wave())
    for names, hidden in ((["Face1"], {"Gap"}), (["Edge1"], {"Remove"}),
                          (["Face1", "Edge1"], set())):
        feature = make_untrim(doc)
        feature.Elements = [(base, names)]
        assert feature.Proxy.unused(feature) == hidden
