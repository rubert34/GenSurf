"""Operators that follow curves: the result lies on the curve itself,
whichever way the curves and edges were drawn."""

import itertools
import math
import os
import shutil

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector


def _obj(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _arc(z=0.0, r=100.0, backwards=False):
    pts = [V(r * math.cos(a), r * math.sin(a), z)
           for a in (0, math.pi / 4, math.pi / 2)]
    if backwards:
        pts.reverse()
    return Part.Arc(*pts).toShape()


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


# -- Point on a curve --------------------------------------------------------


@pytest.mark.parametrize("ratio", [0.0, 0.123, 0.5, 0.777, 1.0])
def test_point_lies_on_its_curve(doc, ratio):
    from freecad.GenSurf.features import make_point
    circle = _obj(doc, Part.makeCircle(100))
    point = make_point(doc)
    point.PointType = "On curve"
    point.Curve = (circle, "Edge1")
    point.Ratio = ratio
    assert_recomputes(doc)
    p = point.Shape.Vertexes[0]
    assert p.distToShape(circle.Shape)[0] < 1e-9
    angle = 2 * math.pi * ratio
    assert (p.Point - V(100 * math.cos(angle), 100 * math.sin(angle), 0)
            ).Length < 1e-6


@pytest.mark.parametrize("ahead", list(itertools.product((1, 0), repeat=3)))
def test_point_upgrade_keeps_the_end_it_measures_from(doc, ahead):
    from freecad.GenSurf.features import make_point
    ends = [V(0, 0, 0), V(30, 0, 0), V(30, 20, 0), V(80, 20, 0)]
    wire = _obj(doc, Part.Wire([
        Part.makeLine(*((a, b) if fwd else (b, a)))
        for a, b, fwd in zip(ends, ends[1:], ahead)]))
    point = make_point(doc)
    point.PointType = "On curve"
    point.Curve = (wire, "")
    point.Ratio = 0.2
    places = []
    for version in (1, 2):
        point.GenSurfAlgo = version
        assert_recomputes(doc)
        places.append(point.Shape.Vertexes[0].Point)
    assert (places[0] - places[1]).Length < 0.1


def test_loft_rail_accepts_a_section_drawn_from_a_point_on_it(doc):
    """A Point on a curve used to be up to a few hundredths of a
    millimetre off it: too far for the Loft."""
    from freecad.GenSurf.features import make_loft, make_point
    rail = _obj(doc, _arc())
    frames = []
    for ratio in (0.13, 0.61, 0.97):
        point = make_point(doc)
        point.PointType = "On curve"
        point.Curve = (rail, "Edge1")
        point.Ratio = ratio
        doc.recompute()
        p = point.Shape.Vertexes[0].Point
        frames.append(_obj(doc, Part.makeLine(p, p + V(0, 0, 30))))
    loft = make_loft(doc)
    loft.Sections = [(f, "") for f in frames]
    loft.Rails = [(rail, "")]
    assert_recomputes(doc)


# -- Line tangent to a curve -------------------------------------------------


def test_line_is_tangent_to_the_edge_its_point_lies_on(doc):
    from freecad.GenSurf.features import make_line
    corner = _obj(doc, Part.makePolygon(
        [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0)]))
    at = _obj(doc, Part.Vertex(V(10, 5, 0)))
    line = make_line(doc)
    line.LineType = "Tangent to curve"
    line.Point1 = (at, "Vertex1")
    line.DirectionRef = (corner, "")
    assert_recomputes(doc)
    edge = line.Shape.Edges[0]
    assert abs(edge.tangentAt(edge.FirstParameter).y) == pytest.approx(1)
    assert not _keys(line)

    line.GenSurfAlgo = 1  # keeps the first edge's direction, and says so
    assert_recomputes(doc)
    edge = line.Shape.Edges[0]
    assert abs(edge.tangentAt(edge.FirstParameter).x) == pytest.approx(1)
    assert _keys(line) == ["line-tangent-to-first-edge"]


# -- Sweeps: rails drawn in opposite directions ------------------------------


def _ruled(doc, rails):
    from freecad.GenSurf.features import make_sweep_line
    sweep = make_sweep_line(doc)
    sweep.Mode = "Between rails"
    sweep.Length1 = 20  # in version 1, only the overhang shows the crossing
    return sweep, 2


def _arc_radius(doc, rails):
    from freecad.GenSurf.features import make_sweep_circle
    sweep = make_sweep_circle(doc)
    sweep.Mode = "2 rails + radius"
    sweep.Radius = 60
    return sweep, 2


def _arc_three(doc, rails):
    from freecad.GenSurf.features import make_sweep_circle
    sweep = make_sweep_circle(doc)
    sweep.Mode = "Through 3 rails"
    return sweep, 3


def _conic_five(doc, rails):
    from freecad.GenSurf.features import make_sweep_conic
    sweep = make_sweep_conic(doc)
    sweep.Mode = "Through 5 rails"
    return sweep, 5


def _curve_two(doc, rails):
    from freecad.GenSurf.features import make_sweep_explicit
    sweep = make_sweep_explicit(doc)
    sweep.Mode = "2 rails"
    sweep.Profile = (_obj(doc, Part.makeLine(
        V(100, 0, 0), V(100, 0, 20))), "Edge1")
    return sweep, 2


@pytest.mark.parametrize(
    "make", [_ruled, _arc_radius, _arc_three, _conic_five, _curve_two])
def test_sweep_rails_may_be_drawn_in_opposite_directions(doc, make):
    def rails(backwards):
        return [_obj(doc, _arc(20 * k, 100 + 8 * k * (4 - k),
                               backwards and k % 2 == 1)) for k in range(5)]

    areas = {}
    for name, inputs, version in (("same way", rails(False), 2),
                                  ("opposite", rails(True), 2),
                                  ("version 1", rails(True), 1)):
        sweep, count = make(doc, inputs)
        for k in range(count):
            setattr(sweep, f"Rail{k + 1}", (inputs[k], "Edge1"))
        sweep.GenSurfAlgo = version
        assert_recomputes(doc)
        areas[name] = sweep.Shape.Area
        warned = "rail-runs-backwards" in _keys(sweep)
        assert warned == (name == "version 1")
    assert areas["opposite"] == pytest.approx(areas["same way"], rel=1e-6)
    assert areas["version 1"] != pytest.approx(areas["same way"], rel=1e-2)


def test_ruled_sweep_between_rails_that_meet(doc):
    from freecad.GenSurf.features import make_sweep_line
    a = _obj(doc, Part.makeLine(V(0, 0, 0), V(100, 0, 0)))
    b = _obj(doc, Part.makeLine(V(0, 40, 0), V(100, 0, 0)))
    sweep = make_sweep_line(doc)
    sweep.Mode = "Between rails"
    sweep.Rail1, sweep.Rail2 = (a, "Edge1"), (b, "Edge1")
    sweep.Length1 = sweep.Length2 = 0
    assert_recomputes(doc)
    assert sweep.Shape.isValid()
    assert sweep.Shape.Area == pytest.approx(2000, rel=1e-6)


def test_sweep_spine_must_lie_on_the_surface_all_along(doc):
    """A spine that only crosses the surface passed the check, which
    looked at the nearest point."""
    from freecad.GenSurf.features import make_sweep_explicit
    from freecad.GenSurf.features.base import GenSurfError
    plate = _obj(doc, Part.makePlane(100, 100))
    sweep = make_sweep_explicit(doc)
    sweep.Mode = "1 rail"
    sweep.Profile = (_obj(doc, Part.makeLine(
        V(10, 50, -20), V(10, 60, -20))), "Edge1")
    sweep.Rail1 = (_obj(doc, Part.makeLine(
        V(10, 50, -20), V(90, 50, 20))), "Edge1")
    sweep.ReferenceSurface = (plate, "Face1")
    with pytest.raises(GenSurfError) as err:
        sweep.Proxy.execute(sweep)
    assert err.value.key == "spine-off-surface"
    assert err.value.faulty_properties == ("Rail1", "ReferenceSurface")


# -- Blend: side edges at the supports' corners ------------------------------


_CORNERS = ("AlignStart1", "AlignEnd1", "AlignStart2", "AlignEnd2")


@pytest.mark.parametrize("aligned", [True, False])
def test_blend_is_tangent_up_to_its_corners(doc, aligned):
    """The side edges turned back into the support where its face uses
    the border edge backwards."""
    from freecad.GenSurf.features import make_blend_surface

    def shell(r, z):
        obj = _obj(doc, Part.makeCylinder(
            r, 20, V(0, 0, z), V(0, 0, 1), 90).Faces[0], "Shell")
        return obj

    def rim(obj, z):
        for i, e in enumerate(obj.Shape.Edges):
            if all(abs(v.Point.z - z) < 1e-6 for v in e.Vertexes):
                return (obj, f"Edge{i + 1}")

    low, high = shell(100, 0), shell(120, 60)
    blend = make_blend_surface(doc)
    blend.Curve1, blend.Support1 = rim(low, 20), (low, "Face1")
    blend.Curve2, blend.Support2 = rim(high, 60), (high, "Face1")
    blend.Continuity1 = blend.Continuity2 = "G1 Tangent"
    for name in _CORNERS:
        setattr(blend, name, aligned)
    assert_recomputes(doc)
    face = blend.Shape.Faces[0]
    for r, z in ((100, 20), (120, 60)):
        for i in range(31):
            a = math.pi / 2 * i / 30
            p = V(r * math.cos(a), r * math.sin(a), z)
            u, v = face.Surface.parameter(p)
            assert (face.Surface.value(u, v) - p).Length < 1e-3
            lean = face.Surface.normal(u, v).z  # the supports are upright
            assert abs(math.degrees(math.asin(lean))) < 0.05

    if aligned:
        blend.GenSurfAlgo = 1
        assert_recomputes(doc)
        assert _keys(blend) == ["blend-corner-turned"]


def _bend_at(blend, side, end):
    """Angle between a side edge of the blend and the border of the
    support that meets it at one corner."""
    curve = getattr(blend, f"Curve{side}")
    support = getattr(blend, f"Support{side}")[0].Shape
    edge = curve[0].Shape.getElement(curve[1][0])
    first = blend.Curve1[0].Shape.getElement(blend.Curve1[1][0])
    start = first.valueAt(first.FirstParameter)
    if first.Orientation == "Reversed":
        start = first.valueAt(first.LastParameter)
    ends = sorted((v.Point for v in edge.Vertexes),
                  key=lambda p: (p - start).Length)
    corner = ends[0 if end == "Start" else 1]

    def leaving(shape):
        out = []
        for e in shape.Edges:
            for u, sign in ((e.FirstParameter, 1), (e.LastParameter, -1)):
                if (e.valueAt(u) - corner).Length < 1e-3:
                    d = e.tangentAt(u) * sign
                    along = edge.tangentAt(edge.Curve.parameter(corner))
                    out.append((abs(d.dot(along)), d))
        return min(out, key=lambda o: o[0])[1]
    return math.degrees(leaving(blend.Shape).getAngle(
        leaving(support) * -1))


@pytest.mark.parametrize("on", [(), (0,), (1,), (2,), (3,), (0, 3),
                                (0, 1, 2, 3)])
def test_each_corner_of_a_blend_is_aligned_by_itself(on, tmp_path):
    path = str(tmp_path / "demo.FCStd")
    shutil.copyfile(os.path.join(os.path.dirname(__file__), "data",
                                 "GenSurf_Demo.FCStd"), path)
    doc = App.openDocument(path)
    try:
        blend = doc.getObject("Blend")
        for k, name in enumerate(_CORNERS):
            setattr(blend, name, k in on)
        assert_recomputes(doc)
        assert blend.Shape.isValid()
        for k, (side, end) in enumerate(((1, "Start"), (1, "End"),
                                         (2, "Start"), (2, "End"))):
            bend = _bend_at(blend, side, end)
            if k in on:
                assert bend < 0.05
            else:
                assert bend > 10.0
        assert [(c.side, c.end) for c in blend.Proxy.corners] == [
            (1, "Start"), (1, "End"), (2, "Start"), (2, "End")]
        assert all(c.border is not None for c in blend.Proxy.corners)
    finally:
        App.closeDocument(doc.Name)


def test_blend_between_curves_that_meet(doc):
    from freecad.GenSurf.features import make_blend_surface
    a = _obj(doc, Part.Arc(V(0, 0, 0), V(50, 10, 0), V(100, 0, 0)).toShape())
    b = _obj(doc, Part.Arc(V(0, 40, 0), V(50, 45, 9), V(100, 0, 0)).toShape())
    blend = make_blend_surface(doc)
    blend.Curve1, blend.Curve2 = (a, "Edge1"), (b, "Edge1")
    assert_recomputes(doc)
    assert blend.Shape.isValid()
    assert max(blend.Shape.distToShape(Part.Vertex(p))[0]
               for o in (a, b) for p in o.Shape.discretize(20)) < 1e-2


# -- sketches with a stray, invisible line -----------------------------------


def test_stray_tiny_line_is_not_a_curve(doc):
    from freecad.GenSurf.features.base import curve_wires
    line = Part.makeLine(V(0, 0, 0), V(50, 0, 0))
    dust = Part.makeLine(V(9, 9, 0), V(9, 9 + 2e-7, 0))
    assert len(curve_wires(Part.makeCompound([dust, line]))) == 1
    assert len(curve_wires(Part.makeCompound([dust]))) == 1
    other = Part.makeLine(V(0, 5, 0), V(50, 5, 0))
    assert len(curve_wires(Part.makeCompound([other, line]))) == 2
