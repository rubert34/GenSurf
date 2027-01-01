"""Fillets whose sides continue the curvature of the faces."""

import math

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_edge_fillet, make_surface_fillet
from freecad.GenSurf.features.base import GenSurfError
from freecad.GenSurf.features.fillet_engine import SmoothFillet
from freecad.GenSurf.features.fillet_section import LEAST_ARC, Sections

V = App.Vector


def _v(vector):
    return np.array((vector.x, vector.y, vector.z))


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _edges(shape, wanted):
    return [f"Edge{i + 1}" for i, e in enumerate(shape.Edges) if wanted(e)]


def _fillet(doc, shape, wanted, radius=2.0, **options):
    fillet = make_edge_fillet(doc)
    fillet.Edges = [(_add(doc, shape), _edges(shape, wanted))]
    fillet.Radius = radius
    fillet.Propagation = "Minimal"
    fillet.Continuity = "Curvature"
    for name, value in options.items():
        setattr(fillet, name, value)
    doc.recompute()
    return fillet


def _joins(shape, least_turn=1.0):
    """(largest angle, largest jump in curvature) over all smooth joins."""
    angle = jump = 0.0
    for edge in shape.Edges:
        faces = shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2:
            continue
        for x in (0.07, 0.3, 0.5, 0.71, 0.94):
            first, last = edge.ParameterRange
            at = first + (last - first) * x
            point = edge.valueAt(at)
            places = [f.Surface.parameter(point) for f in faces]
            a, b = (_v(f.normalAt(*p)) for f, p in zip(faces, places))
            turn = math.degrees(math.asin(min(1, np.linalg.norm(
                np.cross(a, b)))))
            if turn > least_turn or a @ b < 0:
                continue
            angle = max(angle, turn)
            across = np.cross(a, _v(edge.tangentAt(at)))
            bends = []
            for f, (u, v) in zip(faces, places):
                du, dv = _v(f.Surface.getDN(u, v, 1, 0)), _v(
                    f.Surface.getDN(u, v, 0, 1))
                p, q = np.linalg.lstsq(np.column_stack((du, dv)), across,
                                       rcond=None)[0]
                bends.append((p * p * _v(f.Surface.getDN(u, v, 2, 0))
                              + 2 * p * q * _v(f.Surface.getDN(u, v, 1, 1))
                              + q * q * _v(f.Surface.getDN(u, v, 0, 2))) @ a)
            jump = max(jump, abs(bends[0] - bends[1]))
    return angle, jump


def _along_x(edge):
    return edge.BoundBox.XLength > 30


# -- the section ------------------------------------------------------------


@pytest.mark.parametrize("before, after", [(0, 0), (0, -0.2), (-0.5, 0.1)])
def test_section_touches_where_the_ball_does(before, after):
    turn = np.radians([5.0, 60.0, 90.0, 120.0])
    found = Sections(turn, 1.5, 1.0, before, after)
    assert found.solved.all()
    points, headings, bends = found.at(np.linspace(0.0, 1.0, 801))
    assert np.allclose(points[:, -1, 0], 1.5 * np.sin(turn), atol=1e-9)
    assert np.allclose(points[:, -1, 1], 1.5 - 1.5 * np.cos(turn), atol=1e-9)
    assert np.allclose(headings[:, -1], turn, atol=1e-9)
    assert np.allclose(bends[:, 0], before)
    assert np.allclose(bends[:, -1], after)
    # nowhere tighter than the arc, and no second top on the way
    assert bends.max() <= 1.0 + 1e-12
    for row in bends:
        top = np.nonzero(row > 1.0 - 1e-12)[0]
        assert (np.diff(row[:top[0] + 1]) > -1e-12).all()
        assert (np.diff(row[top[-1]:]) < 1e-12).all()


def test_half_the_lead_in_at_a_small_angle_leaves_half_an_arc():
    found = Sections(np.radians(2.0), 1.5, 1.0, 0.0, 0.0)
    assert found.lengths[0, 1] / found.turn[0] == pytest.approx(0.5, abs=1e-3)


def test_a_sharp_angle_keeps_a_little_arc_of_a_larger_radius():
    found = Sections(np.radians(165.0), 1.5, 1.0, 0.0, 0.0)
    assert found.solved.all() and found.short.all()
    assert found.radius[0] > 1.05
    assert found.lengths[0, 1] * found.middle[0] == pytest.approx(
        LEAST_ARC * found.turn[0])


# -- edges --------------------------------------------------------------------


def test_one_edge_of_a_box(doc):
    box = Part.makeBox(40, 30, 20)
    fillet = _fillet(doc, box, lambda e: _along_x(e) and
                     e.BoundBox.Center.y < 1 and e.BoundBox.Center.z > 19)
    shape = fillet.Shape
    assert not fillet.Proxy.issues()
    assert shape.isValid() and len(shape.Solids) == 1
    assert len(shape.Faces) == 7
    assert max(_joins(shape)) < 1e-9
    # between a round fillet of the arc's radius and one of the ball's
    edge = [box.Edges[int(fillet.Edges[0][1][0][4:]) - 1]]
    assert box.makeFillet(3, edge).Volume < shape.Volume < \
        box.makeFillet(2, edge).Volume
    # a true arc of 2 mm in the middle, that starts 3 mm from the edge
    new = next(f for f in shape.Faces if not isinstance(
        f.Surface, Part.Plane)).Surface
    for u in (0.4, 0.45, 0.5, 0.55, 0.6):
        assert 1.0 / new.vIso(20).curvature(u) == pytest.approx(2.0, rel=2e-3)
    ends = [new.value(u, 20) for u in (0, 1)]
    assert sorted(round(p.z, 6) for p in ends) == [17, 20]
    assert "radius 2 mm over 39%" in fillet.Proxy.finding


def test_the_radius_may_be_that_of_the_equal_round_fillet(doc):
    box = Part.makeBox(40, 30, 20)
    first = _fillet(doc, box, _along_x, 2.0)
    second = _fillet(doc, box, _along_x, 3.0, 
                     RadiusOf="Round fillet it replaces")
    assert second.Shape.Volume == pytest.approx(first.Shape.Volume, rel=1e-9)


def test_more_lead_in_leaves_less_of_an_arc(doc):
    box = Part.makeBox(40, 30, 20)
    volumes = [_fillet(doc, box, _along_x, 3.0, LeadIn=lead, RadiusOf=
                       "Round fillet it replaces").Shape.Volume
               for lead in (10, 40, 70)]
    assert volumes == sorted(volumes)   # closer and closer to the edge


def test_every_edge_of_a_box(doc):
    fillet = _fillet(doc, Part.makeBox(40, 30, 20), lambda e: True)
    shape = fillet.Shape
    assert shape.isValid() and len(shape.Solids) == 1 and \
        len(shape.Faces) == 26
    angle, jump = _joins(shape)
    assert angle < 0.03 and jump < 0.002    # an arc has 0.5


@pytest.mark.parametrize("size", [0.02, 7.0, 300.0])
def test_corners_are_joined_at_any_size(size):
    box = Part.makeBox(40 * size, 30 * size, 20 * size)
    shape = SmoothFillet(box, box.Edges, 3 * size, 2 * size).build()
    assert shape.isValid() and shape.Shells[0].isClosed()
    assert len([e for e in shape.Edges if not e.Degenerated]) == 48
    assert max(e.Tolerance for e in shape.Edges) < 1e-4 * 3 * size


@pytest.mark.parametrize("angle", [30.0, 75.0, 150.0])
def test_any_angle(doc, angle):
    a = math.radians(angle)
    block = Part.Face(Part.makePolygon([
        V(), V(40, 0, 0), V(40 * math.cos(a), 40 * math.sin(a), 0), V()
    ])).extrude(V(0, 0, 30))
    fillet = _fillet(doc, block, lambda e: e.BoundBox.DiagonalLength > 29 and
                     e.BoundBox.Center.distanceToPoint(V(0, 0, 15)) < 1e-6,
                     1.0)
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1
    assert max(_joins(fillet.Shape)) < 1e-6
    # no room for an arc of 1 mm at the sharpest: said, not hidden
    assert [i.key for i in fillet.Proxy.issues()] == (
        ["fillet-sharp-angle"] if angle == 30.0 else [])


def test_a_corner_of_slanted_faces(doc):
    base = [V(0, 0, 0), V(40, 0, 0), V(55, 30, 0), V(5, 35, 0), V(0, 0, 0)]
    block = Part.Face(Part.makePolygon(base)).extrude(V(6, 4, 25))
    shape = _fillet(doc, block, lambda e: True).Shape
    assert shape.isValid() and len(shape.Solids) == 1
    angle, jump = _joins(shape)
    assert angle < 0.05 and jump < 0.005


def test_two_edges_meet_in_a_mitre(doc):
    box = Part.makeBox(40, 30, 20)
    corner = V(40, 30, 20)
    shape = _fillet(doc, box, lambda e: e.BoundBox.ZMin > 19 and min(
        v.Point.distanceToPoint(corner) for v in e.Vertexes) < 1e-6).Shape
    assert shape.isValid() and len(shape.Solids) == 1
    assert len(shape.Faces) == 8


@pytest.mark.parametrize("inner", [False, True])
def test_a_round_rim_stays_a_surface_of_revolution(doc, inner):
    rod = Part.makeCylinder(10, 40)
    if inner:
        rod = rod.fuse(Part.makeBox(60, 60, 10, V(-30, -30, -10)))
        rod = rod.removeSplitter()
    shape = _fillet(doc, rod, lambda e: isinstance(e.Curve, Part.Circle) and
                    abs(e.Curve.Location.z - (0 if inner else 40)) < 1e-6
                    ).Shape
    assert shape.isValid() and len(shape.Solids) == 1
    assert any(isinstance(f.Surface, Part.SurfaceOfRevolution)
               for f in shape.Faces)
    assert max(_joins(shape)) < 1e-5


def test_slanted_and_round_ends(doc):
    block = Part.makeBox(40, 30, 20).cut(
        Part.makeCylinder(15, 60, V(45, 0, -10)))
    wedge = Part.Face(Part.makePolygon([
        V(-1, -1, -1), V(1, -1, -1), V(8, -1, 21), V(-1, -1, 21),
        V(-1, -1, -1)])).extrude(V(0, 40, 0))
    block = block.cut(wedge)
    fillet = _fillet(doc, block, lambda e: e.BoundBox.XLength > 15 and
                     e.BoundBox.ZMin > 19 and e.BoundBox.YMax < 1)
    assert len(fillet.Edges[0][1]) == 1
    shape = fillet.Shape
    assert shape.isValid() and len(shape.Solids) == 1
    assert max(_joins(shape)) < 1e-6


def test_crossing_pipes(doc):
    pipes = Part.makeCylinder(10, 60, V(0, 0, -30)).fuse(
        Part.makeCylinder(7, 40, V(0, 0, 0), V(1, 0, 0)))
    fillet = _fillet(doc, pipes, lambda e: isinstance(
        e.Curve, Part.BSplineCurve))
    assert fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1
    angle, jump = _joins(fillet.Shape)
    assert angle < 0.05 and jump < 0.005


def test_a_bent_shell(doc):
    line = Part.BSplineCurve()
    line.interpolate([V(0, 0, 0), V(20, 4, 2), V(40, 0, 0)])
    shell = Part.makeCompound([line.toShape().extrude(V(0, 40, 0)),
                               line.toShape().extrude(V(0, -5, 40))])
    shell.sewShape()
    shell = shell.Shells[0]
    shape = _fillet(doc, shell, lambda e: len(shell.ancestorsOfType(
        e, Part.Face)) == 2).Shape
    assert shape.isValid() and len(shape.Shells) == 1 and \
        len(shape.Faces) == 3
    assert max(_joins(shape)) < 1e-4


def test_no_room(doc):
    fillet = _fillet(doc, Part.makeBox(40, 30, 20), _along_x, 9.0)
    assert [i.key for i in fillet.Proxy.issues()] == ["fillet-failed"]


def test_a_round_fillet_is_what_it_was(doc):
    box = Part.makeBox(40, 30, 20)
    fillet = _fillet(doc, box, _along_x, 2.0, Continuity="Tangent")
    assert fillet.Proxy.unused(fillet) == {"LeadIn", "RadiusOf"}
    assert fillet.Shape.Volume == pytest.approx(box.makeFillet(2.0, [
        e for e in box.Edges if _along_x(e)]).Volume)


def test_between_two_surfaces(doc):
    fillet = make_surface_fillet(doc)
    fillet.Support1 = (_add(doc, Part.makePlane(60, 60, V(-30, -30, 0))), [])
    fillet.Support2 = (_add(doc, Part.makePlane(
        60, 60, V(0, -30, -30), V(1, 0, 0), V(0, 1, 0))), [])
    fillet.Radius = 4
    fillet.Continuity = "Curvature"
    doc.recompute()
    assert not fillet.Proxy.issues()
    assert len(fillet.Shape.Faces) == 3 and fillet.Shape.isValid()
    assert max(_joins(fillet.Shape)) < 1e-9


def test_lead_in_has_limits(doc):
    with pytest.raises(GenSurfError) as err:
        fillet = _fillet(doc, Part.makeBox(40, 30, 20), _along_x, LeadIn=2)
        fillet.Proxy.build(fillet)
    assert err.value.key == "fillet-lead-in"
