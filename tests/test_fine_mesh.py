"""The mesh under the zebra stripes: on the surface, whole, and pointing
the way the surface does, inside the triangles too."""

import math

import FreeCAD as App
import numpy as np
import Part
import pytest

from freecad.GenSurf.features.fine_mesh import fine_mesh

V = App.Vector


def wave(high=5.0):
    surface = Part.BSplineSurface()
    surface.interpolate([[V(x * 8, y * 8, high * math.sin(x * .7 + y * .4))
                          for y in range(8)] for x in range(9)])
    return surface.toShape()


def ball():
    return Part.makeSphere(20)


def hole():
    return wave().cut(Part.makeCylinder(12, 60, V(30, 28, -30)))


def block():
    box = Part.makeBox(9, 8, 7)
    return box.makeFillet(2, box.Edges)


SHAPES = {
    "wave": wave, "gentle": lambda: wave(0.5), "hole": hole, "ball": ball,
    "cone": lambda: Part.makeCone(20, 0, 30),
    "block": block,
}


@pytest.mark.parametrize("name", SHAPES)
def test_it_follows_the_surface(name):
    shape = SHAPES[name]()
    points, normals, triangles = fine_mesh(shape)
    assert len(points) == len(normals) and triangles.max() < len(points)
    a, b, c = (points[triangles[:, k]] for k in range(3))
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2
    assert area == pytest.approx(shape.Area, rel=2e-3)
    assert np.linalg.norm(normals, axis=1) == pytest.approx(1.0)


@pytest.mark.parametrize("name", ("wave", "gentle", "hole", "ball"))
def test_the_direction_is_true_inside_the_triangles(name):
    """A stripe is 7.5 degrees wide: 0.2 cannot be seen."""
    shape = SHAPES[name]()
    face, = shape.Faces
    points, normals, triangles = fine_mesh(shape)
    some = np.random.default_rng(1).choice(len(triangles), 120)
    for row in triangles[some]:
        between = normals[row].sum(axis=0)
        place = face.Surface.parameter(V(*points[row].mean(axis=0)))
        true = np.array(face.Surface.normal(*place))
        cos = abs(between @ true) / np.linalg.norm(between)
        assert math.degrees(math.acos(min(cos, 1.0))) < 0.2


def test_the_shape_keeps_its_own_mesh():
    shape = wave()
    before = len(shape.tessellate(0.5)[1])
    fine_mesh(shape)
    assert len(shape.tessellate(0.5)[1]) == before


def test_nothing_to_show():
    for shape in (Part.makeLine(V(), V(1, 0, 0)), Part.makeCompound([])):
        points, normals, triangles = fine_mesh(shape)
        assert len(points) == len(normals) == len(triangles) == 0
