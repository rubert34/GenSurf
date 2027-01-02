"""Picks on results in which FreeCAD gives some elements random names."""

import re

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features as F
from freecad.GenSurf.features import base, steady_names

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


def _numbered(obj, kind="Edge"):
    return [element for name, element in obj.Shape.ElementMap.items()
            if re.search(r";D[0-9a-f]+;:H", name) and element.startswith(kind)]


@pytest.mark.parametrize("make", (_mirrored, _joined))
def test_names_stay_when_the_source_changes(doc, make):
    source = _add(doc, _roof(20))
    obj = make(doc, source)
    doc.recompute()
    first = dict(obj.Shape.ElementMap)
    assert _numbered(obj)       # this is such a result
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
    """The random names in a file are kept."""
    source = _add(doc, _roof(20))
    with monkeypatch.context() as older:
        older.setattr(base, "steady", lambda shape, before=None: shape)
        obj = make(doc, source)
        doc.recompute()
    first = dict(obj.Shape.ElementMap)
    assert any(RANDOM.search(name) for name in first)
    source.Shape = _roof(23)
    doc.recompute()
    assert dict(obj.Shape.ElementMap) == first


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
                 if element.startswith("Face")
                 and steady_names._COUNTED.search(name)]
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


@pytest.mark.parametrize("name, wanted", (
    ("Edge2;:H956,E;D4ce;:H956:5,E", "Edge2;:H956,E;D0102;:H956:6,E"),
    ("Edge2;D4ce;:H956:5,E;:H:f,E", "Edge2;D0102;:H956:6,E;:H:10,E"),
    ("Face1;SHL;D1118;:H,F;:H763,F", "Face1;SHL;D0102;:H,F;:H763,F"),
))
def test_lengths_in_a_name_are_corrected(name, wanted):
    assert steady_names._numbered(name, 1, 2) == wanted
