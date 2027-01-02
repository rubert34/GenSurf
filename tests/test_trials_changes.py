"""Whole designs that change at the beginning: a pick further down means the
same edge afterwards, or the tool says that it is gone."""

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features as F

V = App.Vector


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _edge(obj, *middle):
    """The name of the edge with its middle at a place."""
    edges = obj.Shape.Edges
    return "Edge%d" % (1 + min(range(len(edges)), key=lambda i: edges[
        i].CenterOfMass.distanceToPoint(V(*middle))))


def _middle(obj):
    return obj.Shape.BoundBox.Center


def _picked(doc, source, *middle):
    """An Extract of the edge with its middle at a place."""
    obj = F.make_extract(doc)
    obj.Elements = [(source, [_edge(source, *middle)])]
    doc.recompute()
    assert not _keys(obj)
    return obj


def _sketch(doc, points, turned=None):
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    if turned:
        sketch.Placement = turned
    _redraw(sketch, points, range(1, len(points)))
    return sketch


def _redraw(sketch, points, numbers):
    """Lines through the points; those that were there keep their number, as
    they do when a sketch is edited."""
    sketch.Geometry = [Part.LineSegment(V(*a, 0), V(*b, 0))
                       for a, b in zip(points, points[1:])]
    for shift in (1000, 0):     # no number twice on the way
        for k, number in enumerate(numbers):
            sketch.setGeometryId(k, number + shift)


def _gutter(width, cut=False):
    """A channel in section, one side of it in two lines or one."""
    middle = [(-width / 2 + 4, 8)] if cut else []
    return [(-width / 2, 0), *middle, (-width / 2 + 10, 20),
            (width / 2 - 10, 20), (width / 2, 0)]


def _three_sections(doc, width):
    turn = App.Rotation(V(0, 1, 0), V(0, 0, 1), V(1, 0, 0), "ZXY")
    sketches = [_sketch(doc, _gutter(width), App.Placement(
        V(50 * k, 0, 0), turn)) for k in range(3)]
    loft = F.make_loft(doc)
    loft.Sections = [(sketch, [""]) for sketch in sketches]
    doc.recompute()
    return sketches, loft


def test_one_more_line_in_the_sections_of_a_loft(doc):
    sketches, loft = _three_sections(doc, 60)
    line = _picked(doc, loft, 50, 20, 20)

    def draw(width, cut):
        for sketch in sketches:
            _redraw(sketch, _gutter(width, cut),
                    (1, 9, 2, 3) if cut else (1, 2, 3))
        doc.recompute()

    draw(80, False)
    assert not _keys(line)
    assert (_middle(line) - V(50, 30, 20)).Length < 1e-3
    draw(90, True)
    if not _keys(line):
        assert (_middle(line) - V(50, 35, 20)).Length < 1e-3
    else:
        assert _keys(line) == ["input-gone"]
        assert "Loft" in line.Proxy.issues()[0].message
    draw(60, False)
    assert not _keys(line)
    assert (_middle(line) - V(50, 20, 20)).Length < 1e-3


def _box(doc, width):
    """A solid from a sketch, and the corners of the sketch."""
    sketch = _sketch(doc, _corners(width))
    skin = F.make_extruded_surface(doc)
    skin.Profile = (sketch, [""])
    skin.LengthFwd = 30
    solid = F.make_make_solid(doc)
    solid.Elements = [(skin, [""])]
    doc.recompute()
    assert solid.Shape.Volume == pytest.approx(width * 50 * 30)
    return sketch, solid


def _corners(width, cut=False):
    return [(0, 0), (width, 0), *([(width, 25)] if cut else []),
            (width, 50), (0, 50), (0, 0)]


def test_a_fillet_on_a_closed_solid_follows(doc):
    """Its edge moves with the sketch, there and back."""
    sketch, solid = _box(doc, 80)
    fillet = F.make_edge_fillet(doc)
    fillet.Edges = [(solid, [_edge(solid, 80, 50, 15)])]
    fillet.Radius = 4
    doc.recompute()
    volume = fillet.Shape.Volume
    for width in (200, 30, 80):
        _redraw(sketch, _corners(width), (1, 2, 3, 4))
        doc.recompute()
        assert not _keys(fillet)
        left = solid.Shape.Volume - fillet.Shape.Volume
        assert left == pytest.approx(30 * 16 * (1 - 3.14159265 / 4), rel=1e-5)
        assert not fillet.Shape.isInside(V(width - .5, 49.5, 15), 1e-6, True)
    assert fillet.Shape.Volume == pytest.approx(volume, abs=1e-6)


@pytest.mark.parametrize("width", (80, 110))
def test_one_more_face_of_a_closed_solid(doc, width):
    """No pick goes over to another edge, whether or not the size changes
    at the same time."""
    sketch, solid = _box(doc, 80)
    places = [(x, y, 15) for x in (0, 1) for y in (0, 50)]
    lines = [_picked(doc, solid, 80 * x, y, z) for x, y, z in places]
    _redraw(sketch, _corners(width, True), (1, 2, 9, 3, 4))
    doc.recompute()
    for (x, y, z), line in zip(places, lines):
        assert _keys(line) == ["input-gone"] or (
            _middle(line) - V(width * x, y, z)).Length < 1e-6
    _redraw(sketch, _corners(80), (1, 2, 3, 4))
    doc.recompute()
    for (x, y, z), line in zip(places, lines):
        assert not _keys(line)
        assert (_middle(line) - V(80 * x, y, z)).Length < 1e-6


def test_names_are_the_same_in_a_copy_and_after_reopening(doc, tmp_path):
    _sketches, loft = _three_sections(doc, 60)
    line = _picked(doc, loft, 50, 20, 20)

    def names(obj):
        return sorted(name.split(";")[0] for name in obj.Shape.ElementMap)

    first = names(loft)
    path = str(tmp_path / "chain.FCStd")
    doc.saveAs(path)
    copy = App.newDocument("Copy")
    try:
        copy.copyObject(doc.Objects, False)
        for each in copy.Objects:
            each.touch()
        copy.recompute()
        assert names(copy.getObject(loft.Name)) == first
        assert not _keys(copy.getObject(line.Name))
    finally:
        App.closeDocument(copy.Name)
    name, loft_name, line_name = doc.Name, loft.Name, line.Name
    App.closeDocument(name)
    again = App.openDocument(path)
    try:
        for each in again.Objects:
            each.touch()
        again.recompute()
        assert names(again.getObject(loft_name)) == first
        assert not _keys(again.getObject(line_name))
    finally:
        App.closeDocument(again.Name)


def test_a_skin_with_a_pole_is_mirrored_and_joined(doc):
    """The edge at a pole has no length, and cannot be walked along."""
    half = doc.addObject("Part::Feature", "Half")
    half.Shape = Part.makeSphere(10, V(), V(0, 0, 1), 0, 90, 360).Faces[0]
    plane = doc.addObject("Part::Feature", "Plane")
    plane.Shape = Part.makePlane(40, 40, V(-20, -20, 0))
    both = F.make_symmetry(doc)
    both.Elements = [(half, [""])]
    both.Reference = (plane, ["Face1"])
    both.Result = "Joined"
    doc.recompute()
    assert not _keys(both)
    assert both.Shape.Area == pytest.approx(4 * 3.14159265 * 100, rel=1e-6)
