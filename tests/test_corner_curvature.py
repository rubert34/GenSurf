"""Three eased or conic fillets that meet beside a strongly curved wall.

The kernel ends its round strips there at a right angle to the edge, which
is not quite where a ball that rests on all three faces touches two of them.
"""

import math

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_edge_fillet
from freecad.GenSurf.features.fillet_corner import resting
from freecad.GenSurf.features.fillet_engine import (ConicFillet, RoundFillet,
                                                    SmoothFillet, _Side)
from freecad.GenSurf.features.kernel_fillets import rounded

V = App.Vector
EASED, CONIC = "Curvature", 0.55


def _v(vector):
    return np.array(tuple(vector))


def _walled(deep):
    """A cube of 40 mm whose back wall is bent in two directions; the edges
    at the bottom and the upright ones."""
    wall = Part.BSplineSurface()
    wall.interpolate([[V(x, 35 - deep * ((x - 20) / 20) ** 2
                         - deep * z * z / 1600, z)
                       for z in (-10, 10, 30, 50)]
                      for x in (-10, 5, 20, 35, 50)])
    block = Part.makeBox(40, 40, 40).common(
        wall.toShape().extrude(V(0, -80, 0))).Solids[0]
    return block, [e for e in block.Edges if e.BoundBox.ZMax < 0.01
                   or e.BoundBox.ZLength > 20]


def _made(block, edges, radius, kind):
    return SmoothFillet(block, edges, 1.5 * radius, radius) \
        if kind == EASED else ConicFillet(block, edges, radius, kind)


def _across(face, point, along):
    """(normal, curvature across the direction along) at a point."""
    surface = face.Surface
    u, v = surface.parameter(point)
    du, dv, uu, uv, vv = (_v(surface.getDN(u, v, *k)) for k in (
        (1, 0), (0, 1), (2, 0), (1, 1), (0, 2)))
    normal = np.cross(du, dv)
    normal /= np.linalg.norm(normal)
    way = np.cross(normal, along)
    a, b = np.linalg.lstsq(np.column_stack((du, dv)),
                           way / np.linalg.norm(way), rcond=None)[0]
    return normal, (a * a * uu + 2 * a * b * uv + b * b * vv) @ normal


def _joins(shape, sharp):
    """(largest angle in degrees, largest jump in curvature) over all edges
    that sharp does not pick."""
    angle = jump = 0.0
    for edge in shape.Edges:
        faces = shape.ancestorsOfType(edge, Part.Face)
        if edge.Degenerated or len(faces) != 2 or sharp(edge):
            continue
        for x in np.linspace(0.03, 0.97, 15):
            at = edge.FirstParameter + x * (
                edge.LastParameter - edge.FirstParameter)
            (n, a), (m, b) = (_across(f, edge.valueAt(at), _v(
                edge.tangentAt(at))) for f in faces)
            angle = max(angle, math.degrees(math.atan2(
                np.linalg.norm(np.cross(n, m)), abs(n @ m))))
            jump = max(jump, abs(a - math.copysign(1.0, n @ m) * b))
    return angle, jump


def _on_top(edge):
    return edge.BoundBox.ZMin > 39.99


@pytest.mark.parametrize("deep, radius, kind", [
    (5, 2, EASED), (5, 2, CONIC), (8, 3, EASED), (8, 3, 0.6), (3, 1, 0.4)])
def test_corners_beside_a_strongly_curved_wall(deep, radius, kind):
    block, edges = _walled(deep)
    made = _made(block, edges, radius, kind)
    shape = made.build()
    assert len(made.corners) == 4
    assert shape.isValid() and len(shape.Solids) == 1
    assert len(shape.Faces) == 18
    assert shape.Volume < block.Volume
    assert max(e.Tolerance for e in shape.Edges) < 1e-3 * radius
    angle, jump = _joins(shape, _on_top)
    assert angle < 0.1
    if kind == EASED:       # as on a plain box
        assert jump * radius < 0.01


@pytest.mark.parametrize("options", [
    {"Continuity": "Curvature"},
    {"Section": "Conic", "ConicParameter": CONIC}])
def test_the_tool_makes_them(doc, options):
    block, edges = _walled(5)
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = block
    fillet = make_edge_fillet(doc)
    fillet.Edges = [(item, [f"Edge{i + 1}" for i, e in enumerate(block.Edges)
                            if any(e.isSame(x) for x in edges)])]
    fillet.Radius = 2
    for name, value in options.items():
        setattr(fillet, name, value)
    doc.recompute()
    assert not fillet.Proxy.issues()
    assert fillet.Shape.isValid() and len(fillet.Shape.Faces) == 18


def _turn(shape, edge):
    """The angle between the faces in the middle of an edge, in degrees."""
    faces = shape.ancestorsOfType(edge, Part.Face)
    if edge.Degenerated or len(faces) != 2:
        return 180.0
    at = sum(edge.ParameterRange) / 2
    a, b = (_across(f, edge.valueAt(at), _v(edge.tangentAt(at)))[0]
            for f in faces)
    return math.degrees(math.acos(min(1.0, abs(a @ b))))


def _bent(*walls):
    """A block whose walls towards x, y and z are bent, each by its five
    numbers, or flat; and the three edges where these meet."""
    block = Part.makeBox(25, 25, 25)
    for axis, bend in enumerate(walls):
        if bend is None:
            size = [60, 60, 60]
            size[axis] = 10
            tool = Part.makeBox(*size)
        else:
            def place(u, v):
                x, y = (u - 5) / 5, (v - 5) / 5
                out = np.array((10 + bend[0] * x * x + bend[1] * y * y
                                + bend[2] * x * y + bend[3] * x / 2
                                + bend[4] * y / 2, u, v))
                return V(*np.roll(out, axis))
            wall = Part.BSplineSurface()
            at = (-5, 1, 7, 13, 19)
            wall.interpolate([[place(u, v) for v in at] for u in at])
            back = [0, 0, 0]
            back[axis] = -60
            tool = wall.toShape().extrude(V(*back))
        block = block.common(tool)
    block = block.Solids[0]
    tip = min((v.Point for v in block.Vertexes),
              key=lambda p: p.distanceToPoint(V(10, 10, 10)))
    return block, [e for e in block.Edges if min(
        v.Point.distanceToPoint(tip) for v in e.Vertexes) < 1e-6]


@pytest.mark.parametrize("walls, radius, kind", [
    (((-1.7, -1.0, 0.2, -1.0, 1.3), None, None), 0.9, EASED),
    (((-1.7, -1.0, 0.2, -1.0, 1.3), None, None), 0.9, CONIC),
    # here what the kernel puts in the corner passes for a strip
    ((None, (-0.2, 1.0, 0.0, 0.3, -0.1), (0.7, -0.5, -1.0, 0.3, 1.0)),
     0.9, CONIC)])
def test_strips_that_end_beside_each_other(walls, radius, kind):
    """The corner has a fourth, very short side on a curved wall."""
    block, edges = _bent(*walls)
    assert len(edges) == 3
    made = _made(block, edges, radius, kind)
    shape = made.build()
    assert len(made.corners) == 1 and len(made.strips) == 3
    assert len(made.gone) == 1
    assert shape.isValid() and len(shape.Solids) == 1
    assert max(e.Tolerance for e in shape.Edges) < 1e-3 * radius
    smooth = [e for e in shape.Edges if _turn(shape, e) < 20.0]
    assert len(smooth) == 9     # both sides of each strip, and its end
    angle, jump = _joins(shape, lambda e: not any(
        e.isSame(x) for x in smooth))
    assert angle < 0.2
    if kind == EASED:
        assert jump * radius < 0.01


def test_a_ball_rests_on_three_faces():
    block, edges = _walled(8)
    ball = 3.0
    made = RoundFillet(block, rounded(block, edges, ball), ball)
    for index in made.corners:
        corner = made.faces[index]
        centre = _v(corner.Surface.Center)
        tips = [_v(v.Point) for v in corner.Vertexes]
        sides = [_Side(min(block.Faces, key=lambda f: f.distToShape(
            Part.Vertex(App.Vector(*tip)))[0]), tip, centre) for tip in tips]
        found, places = resting(sides, ball, tips)
        assert np.linalg.norm(found - centre) < 1e-3
        for side, place in zip(sides, places):
            leaves = (found - place) / ball
            assert np.linalg.norm(leaves) == pytest.approx(1.0, abs=1e-12)
            normal = _v(side.surface.normal(*side.surface.parameter(
                App.Vector(*place))))
            assert abs(normal @ leaves) == pytest.approx(1.0, abs=1e-12)
