"""The inside of a surface that leaves its supports square, or curvature
continuous, is as calm as the curves it starts from: a spline through points
bends most at its points, and that must not become a crease across the
surface."""

import math
from pathlib import Path

import FreeCAD as App
import numpy as np
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_blend_surface, make_loft
from freecad.GenSurf.features.calming import Means, opening

V = App.Vector
TANGENT, CURVATURE = "G1 Tangent", "G2 Curvature"
DEMO = str(Path(__file__).parent / "data" / "GenSurf_Demo.FCStd")
# both bend towards each other at the third of their points
LOWER = ((0, 0, 0), (30, 14, 4), (60, 24, 0), (90, 12, -3), (120, 0, 0))
UPPER = ((0, 70, 20), (30, 60, 22), (60, 47, 20), (90, 61, 24), (120, 70, 20))


def strip(points, way):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape().extrude(V(*way)), curve


def put(doc, face, curve):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = face
    middle = curve.value((curve.FirstParameter + curve.LastParameter) / 2)
    gaps = [e.distToShape(Part.Vertex(middle))[0] for e in face.Edges]
    return obj, f"Edge{gaps.index(min(gaps)) + 1}"


def joined(doc, tool, continuity):
    one = put(doc, *strip(LOWER, (0, -30, 12)))
    other = put(doc, *strip(UPPER, (0, 30, 12)))
    if tool == "Blend":
        obj = make_blend_surface(doc)
        obj.Curve1, obj.Curve2 = one, other
        obj.Support1, obj.Support2 = (one[0], "Face1"), (other[0], "Face1")
        obj.Continuity1 = obj.Continuity2 = continuity
        obj.Tension1, obj.Tension2 = 1.4, 1.2
    else:
        obj = make_loft(doc)
        obj.Sections = [one, other]
        obj.SectionSupports = [(one[0], "Face1"), (other[0], "Face1")]
        obj.SectionSupportRows = [0, 1]
        order = 2 if continuity == CURVATURE else 1
        obj.SectionContinuities = [order, order]
    assert_recomputes(doc)
    return obj


def bends(surface, across):
    """The mean curvature along a line of the surface."""
    u1, u2, v1, v2 = surface.bounds()
    v = v1 + (v2 - v1) * across
    return np.array([surface.curvature(float(u), v, "Mean")
                     for u in np.linspace(u1, u2, 802)[1:-1]])


def crease(row):
    """The sharpest dip or ridge, about an eightieth of the length wide, as
    a part of the range."""
    step = row[10:] - row[:-10]
    return np.abs(step[10:] - step[:-10]).max() / np.ptp(row)


def demo(doc, size, continuity):
    """The blend of the demo model, made anew in another size. Its curves
    are splines through five points."""
    kept = App.openDocument(DEMO, hidden=True)
    try:
        old = kept.getObject("Blend")
        shapes = [link[0].Shape.getElement(link[1][0]).copy().scaled(size)
                  for link in (old.Curve1, old.Curve2)] + [
            link[0].Shape.Faces[0].copy().scaled(size)
            for link in (old.Support1, old.Support2)]
        tensions = old.Tension1, old.Tension2
    finally:
        App.closeDocument(kept.Name)
    App.setActiveDocument(doc.Name)
    parts = []
    for shape in shapes:
        parts.append(doc.addObject("Part::Feature", "In"))
        parts[-1].Shape = shape
    obj = make_blend_surface(doc)
    obj.Curve1, obj.Curve2 = (parts[0], "Edge1"), (parts[1], "Edge1")
    obj.Support1, obj.Support2 = (parts[2], "Face1"), (parts[3], "Face1")
    obj.Continuity1 = obj.Continuity2 = continuity
    obj.Tension1, obj.Tension2 = tensions
    for name in ("AlignStart1", "AlignEnd1", "AlignStart2", "AlignEnd2"):
        setattr(obj, name, False)
    assert_recomputes(doc)
    return obj


@pytest.mark.parametrize("continuity", (TANGENT, CURVATURE))
@pytest.mark.parametrize("size", (0.05, 1.0, 40.0))
def test_no_crease_across_a_blend(doc, continuity, size):
    surface = demo(doc, size, continuity).Shape.Faces[0].Surface
    for across in (0.35, 0.5, 0.65):    # was up to 1.2 of the range
        assert crease(bends(surface, across)) < 0.25


def test_a_ring_stays_a_ring(doc):
    """What turns evenly along the borders is not evened out."""
    rings = []
    for (r1, z1), (r2, z2) in (((50, 0), (45, -20)), ((80, 30), (100, 32))):
        line = Part.LineSegment(V(r1, 0, z1), V(r2, 0, z2)).toShape()
        rings.append(doc.addObject("Part::Feature", "Ring"))
        rings[-1].Shape = line.revolve(V(), V(0, 0, 1), 140)
    obj = make_blend_surface(doc)
    for k, ring, height in ((1, rings[0], 0), (2, rings[1], 30)):
        name = next(f"Edge{i + 1}" for i, e in enumerate(ring.Shape.Edges)
                    if all(abs(e.valueAt(u).z - height) < 1e-6
                           for u in np.linspace(*e.ParameterRange, 3)))
        setattr(obj, f"Curve{k}", (ring, name))
        setattr(obj, f"Support{k}", (ring, "Face1"))
        setattr(obj, f"Continuity{k}", CURVATURE)
    assert_recomputes(doc)
    surface = obj.Shape.Faces[0].Surface
    u1, u2, v1, v2 = surface.bounds()
    for v in np.linspace(v1, v2, 7):
        places = [surface.value(float(u), float(v))
                  for u in np.linspace(u1, u2, 25)]
        assert np.ptp([math.hypot(p.x, p.y) for p in places]) < 1e-3
        assert np.ptp([p.z for p in places]) < 1e-3


@pytest.mark.parametrize("tool", ("Blend", "Loft"))
@pytest.mark.parametrize("continuity", (TANGENT, CURVATURE))
def test_the_edges_meet_as_closely_as_before(doc, tool, continuity):
    obj = joined(doc, tool, continuity)
    surface = obj.Shape.Faces[0].Surface
    u1, u2, v1, v2 = surface.bounds()
    supports = [o.Shape.Faces[0].Surface for o in doc.Objects
                if o.Name.startswith("In")]
    for v, support in zip((v1, v2), supports):
        for u in np.linspace(u1, u2, 101):
            u = float(u)
            at = surface.value(u, v)
            x, y = support.parameter(at)
            assert at.distanceToPoint(support.value(x, y)) < 1e-3
            mine, its = surface.normal(u, v), support.normal(x, y)
            assert math.degrees(math.asin(min(
                mine.cross(its).Length, 1.0))) < 0.03
            if continuity == CURVATURE:
                most = max(abs(support.curvature(x, y, k))
                           for k in ("Max", "Min"))
                assert abs(abs(surface.curvature(u, v, "Mean"))
                           - abs(support.curvature(x, y, "Mean"))
                           ) < 0.02 * max(most, 0.01)


def test_means():
    at = np.linspace(0.0, 2.0, 81)
    straight = Means(at, np.column_stack((3 * at - 1, at * 0 + 2)))
    places, reach = np.array([0.5, 1.0, 1.7]), np.array([0.4, 0.0, 0.3])
    assert np.allclose(straight.around(places, reach),
                       np.column_stack((3 * places - 1, [2, 2, 2])))
    bow = Means(at, (at ** 3 - at ** 2)[:, None])
    for reach in (1e-5, 1e-2, 0.5):    # what is smooth stays
        assert bow.around(np.array([1.3]), np.array([reach]))[
            0, 0] == pytest.approx(1.3 ** 3 - 1.3 ** 2, abs=1e-7)
    bent = Means(at, np.abs(at - 1)[:, None])
    assert bent.around(np.array([1.0]), np.array([0.6]))[
        0, 0] == pytest.approx(0.6 / 9, abs=1e-3)


def test_nothing_changes_at_the_border_itself():
    assert opening(0.0) == 0.0 and opening(1.0) == 1.0
    assert opening(1e-4) < 2e-7
