"""Picks on results in which FreeCAD gives some elements random names."""

import re

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features as F
from freecad.GenSurf.features import base

V = App.Vector
RANDOM = re.compile(r";D[1-9a-f][0-9a-f]*;:H")


def _roof(width):
    """Two faces: a curved one that ends in y = width, and a flat rim."""
    arc = Part.BSplineCurve()
    arc.interpolate([V(0, 0, 10), V(0, width / 2, 8), V(0, width, 0)])
    return Part.makeShell([
        arc.toShape().extrude(V(50, 0, 0)).Faces[0],
        Part.makePlane(50, 10, V(0, width, 0))])


def _add(doc, shape, name="Source"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _mirrored(doc, source):
    plane = _add(doc, Part.makePlane(400, 400, V(-140, 0, -150),
                                     V(0, 1, 0)), "Plane")
    obj = F.make_symmetry(doc)
    obj.Elements = [(source, [""])]
    obj.Reference = (plane, ["Face1"])
    obj.Result = "Joined"
    return obj


def _joined(doc, source):
    wall = _add(doc, Part.makePlane(50, 10, V(0, 0, 10), V(0, -1, 0)), "Wall")
    obj = F.make_join(doc)
    obj.Elements = [(source, [""]), (wall, [""])]
    return obj


@pytest.mark.parametrize("make", (_mirrored, _joined))
def test_names_stay_when_the_source_changes(doc, make):
    source = _add(doc, _roof(20))
    obj = make(doc, source)
    doc.recompute()
    first = dict(obj.Shape.ElementMap)
    assert not any(RANDOM.search(name) for name in first)
    for width in (23, 20):
        source.Shape = _roof(width)
        doc.recompute()
        assert dict(obj.Shape.ElementMap) == first


@pytest.mark.parametrize("make", (_mirrored, _joined))
def test_every_edge_can_be_picked_and_followed(doc, make):
    source = _add(doc, _roof(20))
    obj = make(doc, source)
    doc.recompute()
    curves = []
    for i in range(len(obj.Shape.Edges)):
        curve = F.make_extract(doc)
        curve.Elements = [(obj, [f"Edge{i + 1}"])]
        curves.append(curve)
    doc.recompute()
    source.Shape = _roof(23)
    doc.recompute()
    for i, curve in enumerate(curves):
        assert not curve.Proxy.issues()
        edge = obj.Shape.Edges[i]
        assert (curve.Shape.BoundBox.Center - edge.BoundBox.Center).Length \
            < 1e-6


def test_a_mirrored_design_follows(doc):
    """Symmetry, Fill at its end, and a change at the beginning."""
    source = _add(doc, _roof(20))
    half = _mirrored(doc, source)
    doc.recompute()
    ends = [f"Edge{i + 1}" for i, e in enumerate(half.Shape.Edges)
            if e.BoundBox.XMax < 1e-6 and e.BoundBox.ZMax > 1]
    assert len(ends) == 2
    line = _add(doc, Part.makeLine(V(0, 20, 0), V(0, -20, 0)), "Line")
    fill = F.make_fill(doc)
    fill.Boundary = [(half, [end]) for end in ends] + [(line, ["Edge1"])]
    doc.recompute()
    area = fill.Shape.Area
    source.Shape = _roof(25)
    line.Shape = Part.makeLine(V(0, 25, 0), V(0, -25, 0))
    doc.recompute()
    assert not fill.Proxy.issues()
    assert fill.Shape.Area > area + 10


@pytest.mark.parametrize("make", (_mirrored, _joined))
def test_picks_of_an_older_version_hold(doc, make, monkeypatch):
    """Picks that a file holds by random names go over to lasting ones."""
    source = _add(doc, _roof(20))
    curves = []
    with monkeypatch.context() as older:
        older.setattr(base, "steady", lambda obj, shape: shape)
        older.setattr(base, "renew", lambda obj: None)
        obj = make(doc, source)
        doc.recompute()
        for i in range(len(obj.Shape.Edges)):
            curves.append(F.make_extract(doc))
            curves[-1].Elements = [(obj, [f"Edge{i + 1}"])]
        doc.recompute()
    for width in (23, 31):
        source.Shape = _roof(width)
        doc.recompute()
        for edge, curve in zip(obj.Shape.Edges, curves):
            assert not curve.Proxy.issues()
            assert (curve.Shape.BoundBox.Center - edge.BoundBox.Center
                    ).Length < 1e-6


def _prism(sides):
    ring = Part.makePolygon([
        App.Rotation(V(0, 0, 1), 360.0 * i / sides).multVec(V(10, 0, 0))
        for i in range(sides + 1)])
    solid = Part.Face(ring).extrude(V(0, 0, 20))
    return Part.makeShell(solid.Faces)     # all its faces are "Face1"


def test_more_of_the_same_name_are_other_names(doc):
    """No pick goes over to another face when there is one more of them."""
    source = _add(doc, _prism(5))
    solid = F.make_make_solid(doc)
    solid.Elements = [(source, [""])]

    def names(sides):
        source.Shape = _prism(sides)
        doc.recompute()
        names = [name for name, element in solid.Shape.ElementMap.items()
                 if element.startswith("Face")]
        assert len(names) >= sides
        return set(names)

    five = names(5)
    assert not five & names(6)
    assert names(5) == five


def test_the_source_keeps_its_names(doc):
    """A source of FreeCAD's own may have random names, too."""
    obj = _joined(doc, _add(doc, _roof(20)))
    shape = obj.Proxy.build(obj)
    assert any(RANDOM.search(name) for name in shape.ElementMap)
    source = _add(doc, shape, "Plain")
    doc.recompute()
    names = dict(source.Shape.ElementMap)
    join = F.make_join(doc)
    join.Elements = [(source, [""])]
    doc.recompute()
    assert not any(RANDOM.search(name) for name in join.Shape.ElementMap)
    assert dict(source.Shape.ElementMap) == names


def test_a_pick_on_a_changing_fillet_follows_the_box(doc):
    """FreeCAD makes this fillet in an object of its own for the moment; the
    names told of that object, so that each recompute gave new ones. And a
    name that the document had dropped stopped the next recompute."""
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 100, 40, 30
    doc.recompute()

    def upright(length):
        edges = first.Shape.Edges
        return "Edge%d" % (1 + min(range(len(edges)), key=lambda i: (
            edges[i].CenterOfMass - App.Vector(length, 40, 15)).Length))

    first = F.make_edge_fillet(doc)
    first.Edges = [(box, ["Edge1"])]
    doc.recompute()
    first.Along = "Changing"
    doc.recompute()
    second = F.make_edge_fillet(doc)
    second.Edges = [(first, [upright(100)])]
    second.Radius = 2
    doc.recompute()
    assert second.isValid()
    for sizes in ([5.0], [4.0], [5.0]):
        first.StopAt, first.StopSizes = [30.0], sizes
        doc.recompute()
        assert first.isValid() and second.isValid()
        assert second.Edges[0][1] == (upright(100),)
    names = dict(first.Shape.ElementMap)
    first.touch()
    doc.recompute()
    assert dict(first.Shape.ElementMap) == names
    before = second.Shape.Volume
    box.Length = 120
    doc.recompute()
    assert second.isValid() and second.Edges[0][1] == (upright(120),)
    assert second.Shape.Volume == pytest.approx(before + 24000, abs=400)
