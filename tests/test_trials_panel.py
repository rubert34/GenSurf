"""Faults found by building whole panels: a hull side with a deck, a fender,
a door, a wing. Each needed a chain of tools to show."""

import numpy as np
import Part
import pytest
from FreeCAD import Vector

from freecad.GenSurf import features as gs


def _put(doc, shape, *subs):
    obj = doc.addObject("Part::Feature", "Given")
    obj.Shape = shape
    return obj, list(subs)


def _patch(place, us, vs):
    surface = Part.BSplineSurface()
    surface.interpolate([[Vector(*place(u, v)) for v in vs] for u in us])
    return surface.toShape()


def _curve(points):
    curve = Part.BSplineCurve()
    curve.interpolate([Vector(*p) for p in points])
    return curve.toShape()


def _make(doc, name, **properties):
    obj = getattr(gs, "make_" + name)(doc)
    for prop, value in properties.items():
        setattr(obj, prop, value)
    doc.recompute()
    return obj


STATIONS = np.linspace(0.0, 6000.0, 9)


def _topside(size=1.0):
    """The side of a hull, 6 m long."""
    def place(x, t):
        s = x / 6000.0
        return [size * c for c in (
            x, 960 - 900 * s ** 3 + t * (270 - 250 * s ** 3),
            150 + 350 * s ** 2 + t * (800 - 100 * s ** 2))]
    return _patch(place, STATIONS, (0.0, 0.33, 0.66, 1.0))


def _deck(size=1.0):
    return _patch(lambda x, y: [size * c for c in (
        x, y, 830 + 100 * (x / 6000) ** 2 - 30 * (y / 1400) ** 2)],
        np.linspace(-200, 6200, 6), np.linspace(-200, 1500, 5))


def _off(face, point):
    surface = face.Surface
    return (surface.value(*surface.parameter(point)) - point).Length


# -- an intersection was a polygon of thousands of straight pieces ----------


@pytest.mark.parametrize("size", [1.0, 0.01])
def test_an_intersection_is_one_smooth_curve_on_both_surfaces(doc, size):
    side, deck = _topside(size), _deck(size)
    line = _make(doc, "intersection", Element1=_put(doc, side, "Face1"),
                 Element2=_put(doc, deck, "Face1"))
    edge, = line.Shape.Edges
    assert edge.Curve.Continuity != "C0"
    assert edge.Curve.NbPoles < 120         # 2749 before
    assert max(_off(s.Faces[0], p) for s in (side, deck)
               for p in edge.discretize(200)) < 1.2e-5


def test_a_loft_from_an_intersection_is_light(doc):
    line = _make(doc, "intersection",
                 Element1=_put(doc, _topside(), "Face1"),
                 Element2=_put(doc, _deck(), "Face1"))
    rail = _curve([(x, 1230 - 1150 * (x / 6000) ** 3,
                    1300 + 250 * (x / 6000) ** 2) for x in STATIONS])
    loft = _make(doc, "loft", Sections=[(line, ["Edge1"]),
                                        _put(doc, rail, "Edge1")])
    assert loft.Shape.Faces[0].Surface.NbUPoles < 150       # 8252 before


def test_an_older_intersection_keeps_its_shape(doc):
    line = gs.make_intersection(doc)
    line.GenSurfAlgo = 1
    line.Element1 = _put(doc, _topside(), "Face1")
    line.Element2 = _put(doc, _deck(), "Face1")
    doc.recompute()
    assert line.Shape.Edges[0].Curve.Degree == 1


def test_a_closed_intersection_has_no_corner_where_it_starts(doc):
    waves = _patch(lambda x, y: (x, y, 5 * np.sin(x / 12) * np.cos(y / 15)),
                   np.linspace(0, 100, 15), np.linspace(0, 100, 15))
    tube = Part.makeCylinder(20, 60, Vector(50, 50, -30)).Faces[0]
    line = _make(doc, "intersection", Element1=_put(doc, waves, "Face1"),
                 Element2=_put(doc, tube, "Face1"))
    wire, = line.Shape.Wires
    assert wire.isClosed()
    for edge in wire.Edges:
        for other in wire.Edges:
            for a in edge.ParameterRange:
                for b in other.ParameterRange:
                    if (edge.valueAt(a) - other.valueAt(b)).Length < 1e-3:
                        one, two = edge.tangentAt(a), other.tangentAt(b)
                        assert abs(one.cross(two).Length) < 1e-4


def test_the_border_of_a_cut_that_was_carried_on_is_smooth(doc):
    trim = _make(doc, "trim", OtherSides=[0, 0],
                 Elements=[_put(doc, _topside(), "Face1"),
                           _put(doc, _deck(), "Face1")])
    assert trim.Shape.isValid() and len(trim.Shape.Faces) == 2
    assert all(edge.Curve.Degree > 1 for edge in trim.Shape.Edges)


# -- a curvature fillet along a long chine stayed open on one side ----------


def test_a_long_curvature_fillet_is_joined_to_both_surfaces(doc):
    def line(y, z):
        return _curve([(x, y(x / 6000), z(x / 6000)) for x in STATIONS])
    chine = _put(doc, line(lambda s: 960 - 900 * s ** 3,
                           lambda s: 150 + 350 * s ** 2), "Edge1")
    keel = _put(doc, line(lambda s: 0, lambda s: 450 * s ** 4 - 50), "Edge1")
    sheer = _put(doc, line(lambda s: 1230 - 1150 * s ** 3,
                           lambda s: 950 + 250 * s ** 2), "Edge1")
    bottom = _make(doc, "loft", Sections=[keel, chine])
    side = _make(doc, "loft", Sections=[chine, sheer])
    fillet = _make(doc, "surface_fillet", Support1=(bottom, ["Face1"]),
                   Support2=(side, ["Face1"]), Radius=100,
                   Continuity="Curvature")
    shape = fillet.Shape
    assert shape.ShapeType == "Shell" and len(shape.Faces) == 3
    strip = next(f for f in shape.Faces if f.Surface.NbVPoles > 3)
    for edge in strip.Edges:
        if edge.Length > 1000:      # a contact line: 0.02 mm off before
            assert max(min(_off(s.Shape.Faces[0], p) for s in (bottom, side))
                       for p in edge.discretize(400)) < 2e-3


# -- cut along a line that an offset curve carried up to the border ---------


def test_a_line_offset_up_to_the_border_cuts_the_surface(doc):
    def height(x, y):
        return 800 + 90 * np.sin(np.pi * (x + 150) / 2400) \
            - 1.2e-4 * y * y * (1 + x / 2500)

    def point(x, y):
        y *= 1 - 0.15 * x / 1000
        return x, y, height(x, y)
    places, steps = np.linspace(0, 1000, 6), np.linspace(0, 480, 6)
    curves = [_curve([point(x, y) for x in places]) for y in (0, 240, 480)] \
        + [_curve([point(x, y) for y in steps]) for x in (0, 350, 700, 1000)]
    half = _make(doc, "network", LargestGap=1,
                 Curves=[_put(doc, c, "Edge1") for c in curves])
    face = half.Shape.Faces[0]
    middle = min(range(4), key=lambda i: abs(face.Edges[i].BoundBox.YMax))
    line = _make(doc, "offset_curve_on_surface", Distance=180, ToBorder=True,
                 DistanceMode="Geodesic", Support=(half, ["Face1"]),
                 Curve=(half, [f"Edge{middle + 1}"]))
    if line.Shape.isNull():
        line.ReverseDirection = True
        doc.recompute()
    ends = [v.Point for v in line.Shape.OrderedVertexes]
    for end in (ends[0], ends[-1]):     # 0.0001 mm beside it before
        assert face.distToShape(Part.Vertex(end))[0] < 2e-7
    for edge in line.Shape.Edges:       # curled up at its end before
        assert max(edge.curvatureAt(t) for t in edge.ParameterRange) < 1e-2
        assert edge.Curve.NbPoles < 60
    cut = _make(doc, "split", Element=(half, ["Face1"]),
                Cutters=[(line, [""])], Keep="All parts")
    assert len(cut.Shape.Faces) == 2
