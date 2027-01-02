"""Blend and Loft GS with a support on one side only: the other side is free,
so the surface bends one way all along."""

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_blend_surface, make_loft
from freecad.GenSurf.features.base import ALGO_PROPERTY, CONTINUITY

V = App.Vector


def _step(doc):
    """A flat shelf that ends at x = 0, z = 10, and a line at x = 20, z = 0:
    what the surface has to join."""
    shelf = doc.addObject("Part::Feature", "Shelf")
    shelf.Shape = Part.makePlane(5, 100, V(-5, 0, 10))
    line = doc.addObject("Part::Feature", "Line")
    line.Shape = Part.makeLine(V(20, 0, 0), V(20, 100, 0))
    border, = (f"Edge{i}" for i, e in enumerate(shelf.Shape.Edges, 1)
               if all(abs(v.X) < 1e-9 for v in e.Vertexes))
    return (shelf, [border]), (shelf, ["Face1"]), (line, ["Edge1"])


def _blend(doc, order, tension=1.0, turned=False, version=None):
    border, face, line = _step(doc)
    blend = make_blend_surface(doc)
    if version:
        setattr(blend, ALGO_PROPERTY, version)
    held, free = ("2", "1") if turned else ("1", "2")
    for name, value in ((f"Curve{held}", border), (f"Support{held}", face),
                        (f"Curve{free}", line),
                        (f"Continuity{held}", CONTINUITY[order]),
                        (f"Tension{held}", tension)):
        setattr(blend, name, value)
    doc.recompute()
    return blend


def _bends(obj, ys=(3.0, 50.0, 96.0)):
    """Signed curvature along the cuts at y, from the shelf to the line."""
    out = []
    for y in ys:
        wire, = obj.Shape.slice(V(0, 1, 0), y)
        points = np.array([tuple(p) for e in wire.OrderedEdges
                           for p in e.discretize(400)])[:, (0, 2)]
        if points[0, 0] > points[-1, 0]:
            points = points[::-1]
        steps = np.diff(points, axis=0)
        steps = steps[np.linalg.norm(steps, axis=1) > 1e-9]
        angles = np.unwrap(np.arctan2(steps[:, 1], steps[:, 0]))
        out.append(angles)
    return out


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("order", (1, 2))
@pytest.mark.parametrize("tension", (0.5, 1.0, 1.5))
def test_a_blend_bends_one_way_to_its_free_side(doc, order, tension, turned):
    blend = _blend(doc, order, tension, turned)
    assert blend.isValid() and blend.Shape.isValid()
    for angles in _bends(blend):
        assert abs(angles[0]) < 0.02                # leaves the shelf level
        assert np.diff(angles).max() < 1e-4         # only ever downwards
        # steeper at the end than the straight line to it
        assert angles[-1] < np.arctan2(-10, 20) - 0.05


def test_a_blend_from_before_keeps_its_shape(doc):
    for angles in _bends(_blend(doc, 2, version=3)):
        assert angles[-1] == pytest.approx(np.arctan2(-10, 20), abs=5e-3)
        assert np.diff(angles).max() > 1e-4         # the S it had


@pytest.mark.parametrize("order", (1, 2))
def test_a_loft_of_two_sections_with_one_support(doc, order):
    border, face, line = _step(doc)
    loft = make_loft(doc)
    loft.Sections = [border, line]
    loft.SectionSupports = [face]
    loft.SectionSupportRows = [0]
    loft.SectionContinuities = [order, 0]
    doc.recompute()
    assert loft.isValid() and loft.Shape.isValid()
    for angles in _bends(loft):
        assert abs(angles[0]) < 0.02
        assert np.diff(angles).max() < 1e-4


def test_two_supports_hold_both_sides(doc):
    """What is held on both sides is as it was."""
    shapes = []
    for version in (3, 4):
        blend = _blend(doc, 2, version=version)
        floor = doc.addObject("Part::Feature", "Floor")
        floor.Shape = Part.makePlane(5, 100, V(20, 0, 0))
        blend.Support2 = (floor, ["Face1"])
        blend.Continuity2 = CONTINUITY[2]
        doc.recompute()
        shapes.append(blend.Shape)
    assert shapes[0].Area == pytest.approx(shapes[1].Area, rel=1e-9)
