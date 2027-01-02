"""Edge Fillet with edges that stay untouched, which the fillet ends on
where it is wider than the face beside it; with a spine; and with corners
that reach further than the fillets do by themselves."""

import math
import re

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_edge_fillet

V = App.Vector


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _prism(points, length=40.0, last=None):
    """A solid with this outline (x, z) at y = 0, and another one, or the
    same, at y = length"""
    def outline(points, y):
        points = [V(x, y, z) for x, z in points]
        return Part.makePolygon(points + points[:1])
    return Part.makeLoft([outline(points, 0.0), outline(
        last or points, length)], True, True)


def _ledge(wide, last=None):
    """A block with a step of that width along its front edge"""
    return _prism([(0, 0), (20, 0), (20, 20), (wide, 20), (wide, 10),
                   (0, 10)], last=last and [
                       (0, 0), (20, 0), (20, 20), (last, 20), (last, 10),
                       (0, 10)])


def _edge(shape, *points):
    """The name of the edge that goes through these points"""
    return next(f"Edge{i + 1}" for i, e in enumerate(shape.Edges) if all(
        e.distToShape(Part.Vertex(*p))[0] < 1e-6 for p in points))


def _make(doc, shape, edge, untouched=(), **options):
    base = _add(doc, shape)
    out = make_edge_fillet(doc)
    out.Edges = [(base, [edge])]
    if untouched:
        out.Untouched = [(base, list(untouched))]
    for name, value in options.items():
        setattr(out, name, value)
    doc.recompute()
    return out


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _good(obj):
    assert _keys(obj) == []
    assert obj.Shape.isValid() and obj.Shape.isClosed()
    assert len(obj.Shape.Solids) == 1
    return obj.Shape


def _off(line, shape):
    """How far an edge is from those of a shape"""
    edges = Part.makeCompound(shape.Edges)
    return max(edges.distToShape(Part.Vertex(line.valueAt(
        line.FirstParameter + x * (line.LastParameter - line.FirstParameter)
    )))[0] for x in np.linspace(0.01, 0.99, 21))


def _taken(wide, radius):
    """What the fillet takes off a square corner, per length, if it ends on
    an edge that is this far from it"""
    turn = math.acos((radius - wide) / radius)      # of the arc
    height = math.sqrt(radius ** 2 - (radius - wide) ** 2)
    # the corner as far down as the contact line, less what is left of it
    return wide * height - (radius ** 2 * turn / 2.0
                            - (radius - wide) * height / 2.0)


@pytest.mark.parametrize("radius", (4.0, 5.0, 9.0))
def test_the_fillet_ends_on_the_untouched_edge(doc, radius):
    shape = _ledge(3.0)
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    out = _make(doc, shape, _edge(shape, (0, 0, 10), (0, 40, 10)), [name],
                Radius=radius)
    solid = _good(out)
    assert _off(shape.getElement(name), solid) < 1e-6
    assert shape.Volume - solid.Volume == pytest.approx(
        40.0 * _taken(3.0, radius), rel=1e-5)
    assert "one untouched edge" in out.Proxy.finding


def test_an_edge_that_is_far_enough_changes_nothing(doc):
    shape = _ledge(8.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (8, 0, 10), (8, 40, 10))
    plain = _make(doc, shape, edge, Radius=5)
    with_it = _make(doc, shape, edge, [name], Radius=5)
    assert _good(with_it).Volume == pytest.approx(
        _good(plain).Volume, rel=1e-7)
    assert "does not get as far" in with_it.Proxy.finding


def test_a_step_that_gets_wider(doc):
    """First the fillet ends on the edge, and then on the face."""
    shape = _ledge(2.0, 8.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (2, 0, 10), (8, 40, 10))
    solid = _good(_make(doc, shape, edge, [name], Radius=5))
    assert _off(shape.getElement(name), solid) < 1e-6
    # the radius is the distance from the axis, which is straight only
    # where the fillet touches the face: from y = 20 on
    for y in (22.0, 30.0, 39.0):
        cut = solid.slice(V(0, 1, 0), y)
        arcs = [e for wire in cut for e in wire.Edges
                if e.distToShape(Part.Vertex(5 - 5 * math.sqrt(0.5), y,
                                             5 + 5 * math.sqrt(0.5)))[0]
                < 1e-4]
        assert len(arcs) == 1
    wide = np.linspace(2.0, 5.0, 2001)
    ys = (wide[1:] + wide[:-1]) / 2.0
    wanted = 20.0 * np.mean([_taken(w, 5.0) for w in ys]) \
        + 20.0 * 25.0 * (1.0 - math.pi / 4.0)
    # the ball that rolls on a slanted edge is a little ahead of the plane
    assert shape.Volume - solid.Volume == pytest.approx(wanted, rel=0.02)


def test_an_inner_edge(doc):
    """A narrow floor between a wall and a slope that goes down."""
    shape = _prism([(-5, -5), (10, -5), (10, -2), (3, 0), (0, 0), (0, 12),
                    (-5, 12)])
    name = _edge(shape, (3, 0, 0), (3, 40, 0))
    solid = _good(_make(doc, shape, _edge(shape, (0, 0, 0), (0, 40, 0)),
                        [name], Radius=7))
    assert _off(shape.getElement(name), solid) < 1e-6
    assert solid.Volume - shape.Volume == pytest.approx(
        40.0 * _taken(3.0, 7.0), rel=1e-5)


def _boss(offset=0.0, inner=17.0):
    return Part.makeCylinder(20, 10).fuse(Part.makeCylinder(
        inner, 10, V(offset, 0, 10))).removeSplitter()


def _rim(shape, radius, height):
    return next(f"Edge{i + 1}" for i, e in enumerate(shape.Edges)
                if isinstance(e.Curve, Part.Circle)
                and abs(e.Curve.Radius - radius) < 1e-9
                and abs(e.BoundBox.ZMin - height) < 1e-6)


@pytest.mark.parametrize("offset, inner, radius", (
    (0.0, 17.0, 6.0), (3.0, 14.0, 5.0), (3.0, 14.0, 9.0)))
def test_closed_edges(doc, offset, inner, radius):
    shape = _boss(offset, inner)
    name = _rim(shape, inner, 10)
    solid = _good(_make(doc, shape, _rim(shape, 20, 10), [name],
                        Radius=radius))
    assert _off(shape.getElement(name), solid) < 1e-6
    assert solid.Volume < shape.Volume


def test_what_it_would_run_over_is_said(doc):
    shape = _ledge(3.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    far = _edge(shape, (20, 0, 20), (20, 40, 20))
    over = _edge(shape, (3, 0, 10), (3, 40, 10))
    out = _make(doc, shape, edge, [far], Radius=5)
    assert _keys(out) == ["fillet-over-edge"]
    text = out.Proxy.issues()[0].message
    assert over + " " in text and "up to about 2.9" in text
    out.Untouched = None
    doc.recompute()
    assert "untouched edge" in out.Proxy.issues()[0].message


def test_a_conic_ends_there_too(doc):
    shape = _ledge(3.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    flat, full = (_good(_make(
        doc, shape, edge, [name], Radius=5, Section="Conic",
        ConicParameter=parameter)) for parameter in (0.2, 0.7))
    assert full.Volume > flat.Volume
    for solid in (flat, full):
        assert _off(shape.getElement(name), solid) < 1e-6


def test_curvature_needs_a_face(doc):
    shape = _ledge(3.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    out = _make(doc, shape, edge, [name], Radius=5, Continuity="Curvature")
    assert _keys(out) == ["fillet-rim-curvature"]


def test_a_size_that_changes(doc):
    """From 2 to 6 mm on a step of 4 mm: on the face, then on the edge."""
    shape = _ledge(4.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (4, 0, 10), (4, 40, 10))
    out = _make(doc, shape, edge, [name], Radius=2, EndRadius=6,
                Along="Changing")
    solid = _good(out)
    assert _off(shape.getElement(name), solid) < 1e-6
    sizes = []
    for y in (0.0, 40.0):
        end = min(solid.Faces, key=lambda f: abs(f.CenterOfMass.y - y))
        arc = max((e for e in end.Edges if e.Vertexes[0].Z != 0),
                  key=lambda e: e.Length if not e.Curve.TypeId.endswith(
                      "Line") else 0.0)
        sizes.append(1.0 / arc.curvatureAt(sum(arc.ParameterRange) / 2.0))
    assert sorted(sizes) == pytest.approx([2.0, 6.0], rel=1e-3)


def test_a_width(doc):
    shape = _ledge(3.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    solid = _good(_make(doc, shape, edge, [name], Size="Width", Width=5))
    touch = math.sqrt(25.0 - 9.0)       # below the edge that is rounded
    places = {round(v.Z, 4) for v in solid.Vertexes
              if abs(v.X) < 1e-6 and v.Z > 1.0}
    assert places == {round(10.0 - touch, 4)}


def test_limits_and_untouched_edges(doc):
    shape = _ledge(3.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    out = _make(doc, shape, edge, [name], Radius=5, ShortAtStart=10)
    assert shape.Volume - _good(out).Volume == pytest.approx(
        30.0 * _taken(3.0, 5.0), rel=1e-5)


def test_an_open_surface(doc):
    """Without end faces the fillet ends where the faces do."""
    shape = Part.makeShell([face for face in _ledge(3.0).Faces
                            if abs(face.normalAt(0, 0).y) < 0.5])
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    name = _edge(shape, (3, 0, 10), (3, 40, 10))
    out = _make(doc, shape, edge, [name], Radius=5)
    assert _keys(out) == [] and out.Shape.isValid()
    assert len(out.Shape.Shells) == 1
    assert len(out.Shape.Faces) == len(shape.Faces)
    assert _off(shape.getElement(name), out.Shape) < 1e-6


def _spine(doc, *points):
    return _add(doc, Part.makePolygon([V(*p) for p in points]).Edges[0])


def test_a_spine_along_the_edge_is_the_ball(doc):
    shape = _ledge(8.0)
    edge = _edge(shape, (0, 0, 10), (0, 40, 10))
    line = _spine(doc, (50, -5, 0), (50, 60, 0))
    plain = _good(_make(doc, shape, edge, Radius=5))
    led = _good(_make(doc, shape, edge, Radius=5, Spine=(line, ["Edge1"])))
    assert led.Volume == pytest.approx(plain.Volume, rel=1e-6)


def test_sections_are_square_to_the_spine(doc):
    """An edge that goes up, seen along a level line: circles there."""
    low = [(0, 0), (20, 0), (20, 10), (0, 10)]
    high = [(0, 0), (20, 0), (20, 30), (0, 30)]
    shape = _prism(low, last=high)
    edge = _edge(shape, (0, 0, 10), (0, 40, 30))
    line = _spine(doc, (50, 0, 0), (50, 40, 0))
    solid = _good(_make(doc, shape, edge, Radius=5, Spine=(
        line, ["Edge1"])))
    for y in (8.0, 20.0, 33.0):
        top = 10.0 + y / 2.0
        place = V(5 - 5 * math.sqrt(0.5), y, top - 5 + 5 * math.sqrt(0.5))
        assert solid.distToShape(Part.Vertex(place))[0] < 1e-4
        for x in (20.0, 70.0):
            turn = math.radians(x)
            place = V(5 - 5 * math.cos(turn), y,
                      top - 5 + 5 * math.sin(turn))
            skin = Part.makeCompound(solid.Faces)
            assert skin.distToShape(Part.Vertex(place))[0] < 1e-4


def test_a_spine_and_an_untouched_edge(doc):
    low = [(0, 0), (20, 0), (20, 20), (3, 20), (3, 10), (0, 10)]
    high = [(0, 0), (20, 0), (20, 40), (3, 40), (3, 30), (0, 30)]
    shape = _prism(low, last=high)
    edge = _edge(shape, (0, 0, 10), (0, 40, 30))
    name = _edge(shape, (3, 0, 10), (3, 40, 30))
    line = _spine(doc, (50, 0, 0), (50, 40, 0))
    solid = _good(_make(doc, shape, edge, [name], Radius=5, Spine=(
        line, ["Edge1"])))
    assert _off(shape.getElement(name), solid) < 1e-6
    assert shape.Volume - solid.Volume == pytest.approx(
        40.0 * _taken(3.0, 5.0), rel=1e-4)


def test_one_run_of_edges_only_with_a_spine(doc):
    shape = _ledge(8.0)
    base = _add(doc, shape)
    out = make_edge_fillet(doc)
    out.Edges = [(base, [_edge(shape, (0, 0, 10), (0, 40, 10)),
                         _edge(shape, (20, 0, 20), (20, 40, 20))])]
    out.Radius = 2
    out.Spine = (_spine(doc, (50, 0, 0), (50, 40, 0)), ["Edge1"])
    doc.recompute()
    assert _keys(out) == ["spine-one-run"]


def test_two_edges_beside_each_other(doc):
    """Both round off onto the same narrow strip's two borders."""
    shape = _prism([(0, 0), (30, 0), (30, 10), (27, 10), (27, 20), (3, 20),
                    (3, 10), (0, 10)])
    base = _add(doc, shape)
    out = make_edge_fillet(doc)
    out.Edges = [(base, [_edge(shape, (0, 0, 10), (0, 40, 10)),
                         _edge(shape, (30, 0, 10), (30, 40, 10))])]
    names = [_edge(shape, (3, 0, 10), (3, 40, 10)),
             _edge(shape, (27, 0, 10), (27, 40, 10))]
    out.Untouched = [(base, names)]
    out.Radius = 5
    doc.recompute()
    solid = _good(out)
    for name in names:
        assert _off(shape.getElement(name), solid) < 1e-6
    assert shape.Volume - solid.Volume == pytest.approx(
        80.0 * _taken(3.0, 5.0), rel=1e-5)


# -- corners ---------------------------------------------------------------

def _rounded(doc, shape, corner, reach, **options):
    """All edges at a corner, or, without one, all edges"""
    base = _add(doc, shape)
    out = make_edge_fillet(doc)
    out.Edges = [(base, [f"Edge{i + 1}" for i, e in enumerate(
        shape.Edges) if corner is None or any(
            v.Point.distanceToPoint(V(*corner)) < 1e-6
            for v in e.Vertexes)])]
    out.Radius, out.CornerReach = 3, reach
    for name, value in options.items():
        setattr(out, name, value)
    doc.recompute()
    return out


def _steepest(solid, near, reach):
    """The largest angle, in degrees, along the edges of the surface at a
    corner"""
    face = min((f for f in solid.Faces
                if f.Surface.TypeId == "Part::GeomBSplineSurface"),
               key=lambda f: f.CenterOfMass.distanceToPoint(V(*near)))
    assert face.CenterOfMass.distanceToPoint(V(*near)) < reach
    assert len(face.OuterWire.Edges) >= 6
    worst = 0.0
    for edge in face.Edges:
        other = next(f for f in solid.ancestorsOfType(edge, Part.Face)
                     if not f.isSame(face))
        for x in np.linspace(0.02, 0.98, 15):
            p = edge.valueAt(edge.FirstParameter + x * (
                edge.LastParameter - edge.FirstParameter))
            one, two = (f.normalAt(*f.Surface.parameter(p))
                        for f in (face, other))
            worst = max(worst, math.degrees(one.getAngle(two)))
    return worst


STEP = Part.makeBox(40, 30, 20).cut(Part.makeBox(20, 15, 10, V(20, 15, 10)))


@pytest.mark.parametrize("shape, corner", (
    (Part.makeBox(40, 30, 20), (0, 0, 0)),
    (Part.makeCylinder(20, 30, V(), V(0, 0, 1), 120), (20, 0, 30)),
    (STEP, (20, 15, 10)),       # an inner corner
    (STEP, (20, 15, 20)),       # one inner edge and two outer ones
), ids=("box", "round side", "inner", "both"))
def test_a_corner_with_more_reach(doc, shape, corner):
    plain = _good(_rounded(doc, shape, corner, 0))
    out = _rounded(doc, shape, corner, 8)
    solid = _good(out)
    assert _steepest(solid, corner, 8) < 0.1
    assert "smooth surface closes the corner" in out.Proxy.finding
    # a fillet is as it was, up to that far from the corner
    for face in plain.Faces:
        for p in face.tessellate(1.0)[0]:
            if p.distanceToPoint(V(*corner)) > 12.0:
                assert solid.distToShape(Part.Vertex(p))[0] < 1e-4


def test_all_corners_of_a_box(doc):
    shape = Part.makeBox(40, 30, 20)
    out = _rounded(doc, shape, None, 5, Radius=2)
    solid = _good(out)
    assert len(solid.Faces) == 26
    assert "close 8 corners" in out.Proxy.finding
    # the same from all sides
    middle = solid.CenterOfMass
    assert (middle - V(20, 15, 10)).Length < 1e-4


def test_a_corner_that_continues_the_curvature(doc):
    out = _rounded(doc, Part.makeBox(40, 30, 20), (0, 0, 0), 9,
                   Continuity="Curvature")
    assert _steepest(_good(out), (0, 0, 0), 9) < 0.1
    assert "curvature within" in out.Proxy.finding.splitlines()[-1]


def test_reaches_that_do_not_work_say_what_would(doc):
    shape = Part.makeBox(40, 30, 20)
    out = _rounded(doc, shape, None, 2, Radius=2)
    assert _keys(out) == ["corner-reach-short"]
    least = float(re.search(r"about ([\d.]+) mm",
                            out.Proxy.issues()[0].message)[1])
    assert 2.0 < least < 2.2
    out.CornerReach = least
    doc.recompute()
    _good(out)
    out.CornerReach = 10
    doc.recompute()
    assert _keys(out) == ["corner-reach-long"]
    assert "less than 10 mm" in out.Proxy.issues()[0].message


def test_corner_reach_shows_only_where_there_is_a_corner(doc):
    shape = Part.makeBox(40, 30, 20)
    out = _make(doc, shape, "Edge1", Radius=3)
    assert "CornerReach" in out.Proxy.unused(out)
    out.CornerReach = 8
    doc.recompute()
    assert "changes nothing" in out.Proxy.finding
    both = _rounded(doc, shape, (0, 0, 0), 0)
    assert "CornerReach" not in both.Proxy.unused(both)
