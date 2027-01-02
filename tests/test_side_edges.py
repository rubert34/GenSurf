"""The side edges of a Loft and a Blend go on where the borders of the
supports end."""

import math

import FreeCAD as App
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_blend_surface, make_loft

V = App.Vector
POSITION, TANGENT, CURVATURE = "G0 Position", "G1 Tangent", "G2 Curvature"


def flat(edges):
    return Part.Face(Part.Wire(Part.__sortEdges__(edges)))


def quad(*points):
    points = [V(*p) for p in points]
    return Part.Face(Part.makePolygon(points + points[:1]))


def edge_at(obj, point):
    """Name of the edge of obj whose middle is at the point."""
    gaps = [(e.valueAt(sum(e.ParameterRange) / 2) - V(*point)).Length
            for e in obj.Shape.Edges]
    assert min(gaps) < 1e-6
    return obj, f"Edge{gaps.index(min(gaps)) + 1}"


def put(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def joined(doc, tool, one, other, continuity, aligned=True, told=(),
           **options):
    """A Loft or a Blend between an edge of each, given by its middle."""
    (face1, at1), (face2, at2) = one, other
    a, b = put(doc, face1), put(doc, face2)
    if tool == "Loft":
        obj = make_loft(doc)
        obj.Sections = [edge_at(a, at1), edge_at(b, at2)]
        obj.SectionSupports = [(a, "Face1"), (b, "Face1")]
        obj.SectionSupportRows = [0, 1]
        order = (POSITION, TANGENT, CURVATURE).index(continuity)
        obj.SectionContinuities = [order, order]
        obj.AlignSides = aligned
    else:
        obj = make_blend_surface(doc)
        obj.Curve1, obj.Curve2 = edge_at(a, at1), edge_at(b, at2)
        obj.Support1, obj.Support2 = (a, "Face1"), (b, "Face1")
        obj.Continuity1 = obj.Continuity2 = continuity
        for name in ("AlignStart1", "AlignEnd1", "AlignStart2",
                     "AlignEnd2"):
            setattr(obj, name, aligned)
    for name, value in options.items():
        setattr(obj, name, value)
    assert_recomputes(doc)
    assert obj.Shape.isValid()
    assert [i.key for i in obj.Proxy.issues()] == list(told)
    return obj


def leaving(shape, corner):
    """Direction and curvature of the side edge of shape at a corner,
    where its sections run upwards."""
    corner = V(*corner)
    for e in shape.Edges:
        for u, way in zip(e.ParameterRange, (1, -1)):
            if (e.valueAt(u) - corner).Length < 1e-3:
                out = e.tangentAt(u) * way
                if abs(out.z) < 0.9:
                    return out, e.curvatureAt(u)
    raise AssertionError("no edge starts there")


def angle(a, b):
    return math.degrees(V(a).getAngle(V(b)))


# a strip that lies in the plane x = 20, with a bend to get round: between
# its parts is all in that plane, so only the side edges show whether the
# surface follows
BACK = quad((20, 15, 0), (20, 60, 0), (20, 60, -5), (20, 15, -5)), \
    (20, 15, -2.5)
DOWN = V(0, -math.cos(math.radians(13)), -math.sin(math.radians(13)))
DEEP = V(0, math.sin(math.radians(13)), -math.cos(math.radians(13)))
START = V(20, -14.6, -3.4)
FRONT = quad(START, START + DEEP * 5, START + DEEP * 5 + DOWN * 25,
             START + DOWN * 25), tuple(START + DEEP * 2.5)


@pytest.mark.parametrize("continuity", (TANGENT, CURVATURE))
@pytest.mark.parametrize("tool", ("Loft", "Blend"))
def test_side_edges_of_a_flat_strip(doc, tool, continuity):
    obj = joined(doc, tool, BACK, FRONT, continuity)
    for corner in ((20, 15, 0), (20, 15, -5)):
        assert angle(leaving(obj.Shape, corner)[0], (0, -1, 0)) < 0.02
    for corner in (START, START + DEEP * 5):
        assert angle(leaving(obj.Shape, corner)[0], DOWN * -1) < 0.02
    if continuity == CURVATURE:    # the borders are straight
        assert leaving(obj.Shape, (20, 15, 0))[1] < 1e-4


def test_without_it_they_go_straight(doc):
    obj = joined(doc, "Loft", BACK, FRONT, CURVATURE, False)
    edge, = [e for e in obj.Shape.Edges
             if e.BoundBox.ZMax > -1e-6 and e.Length > 20]
    assert edge.Length == pytest.approx(V(20, 15, 0).distanceToPoint(START))


def test_a_loft_fits_the_blend_beside_it(doc):
    """They share a border of the surfaces they start from."""
    top = quad((0, 15, 0), (20, 15, 0), (20, 60, 0), (0, 60, 0)), (10, 15, 0)
    low = quad(START, START + DOWN * 25, START + DOWN * 25 - V(20, 0, 0),
               START - V(20, 0, 0)), tuple(START - V(10, 0, 0))
    blend = joined(doc, "Blend", top, low, CURVATURE)
    loft = joined(doc, "Loft", BACK, FRONT, CURVATURE)
    edge, = [e for e in blend.Shape.Edges if e.BoundBox.XMin > 19.99]
    assert max(loft.Shape.distToShape(Part.Vertex(p))[0]
               for p in edge.discretize(50)) < 5e-3


@pytest.mark.parametrize("tool", ("Loft", "Blend"))
def test_a_skewed_strip_stays_even(doc, tool):
    """Every corner asks for the same: so does everything in between."""
    lean = V(20, 0, 20)
    a, b = V(0, 0, 0), V(0, 0, 50)
    one = quad(a, b, b - lean, a - lean), (0, 0, 25)
    other = quad(a + lean, b + lean, b + lean * 2, a + lean * 2), \
        tuple(lean + V(0, 0, 25))
    obj = joined(doc, tool, one, other, CURVATURE)
    surface = obj.Shape.Faces[0].Surface
    assert obj.Shape.Area == pytest.approx(1000, rel=1e-6)
    u0, u1, v0, v1 = surface.bounds()
    for f in (0, .1, .3, .5, .8, 1):
        row = surface.uIso(u0 + f * (u1 - u0)).toShape()
        if row.Length > 30 and abs(row.BoundBox.XLength) < 1e-6:
            row = surface.vIso(v0 + f * (v1 - v0)).toShape()
        assert angle(row.tangentAt(row.FirstParameter),
                     lean) % 180 == pytest.approx(0, abs=0.05)


@pytest.mark.parametrize("tool", ("Loft", "Blend"))
def test_side_edges_take_up_the_bend_of_a_border(doc, tool):
    """The upper border of the first support is an arc of radius 60."""
    arc = Part.Arc(V(-50, 0, 30 - 60 + math.sqrt(60 ** 2 - 50 ** 2)),
                   V(-25, 0, 30 - 60 + math.sqrt(60 ** 2 - 25 ** 2)),
                   V(0, 0, 30)).toShape()
    far = arc.valueAt(arc.FirstParameter)
    one = flat([arc, Part.makeLine(V(0, 0, 30), V(0, 0, 0)),
                Part.makeLine(V(0, 0, 0), V(-50, 0, 0)),
                Part.makeLine(V(-50, 0, 0), far)]), (0, 0, 15)
    other = quad((50, 20, 0), (50, 20, 30), (80, 20, 30), (80, 20, 0)), \
        (50, 20, 15)
    obj = joined(doc, tool, one, other, CURVATURE)
    way, bend = leaving(obj.Shape, (0, 0, 30))
    assert angle(way, (1, 0, 0)) < 0.02
    assert bend == pytest.approx(1 / 60, rel=0.02)
    assert leaving(obj.Shape, (0, 0, 0))[1] < 2e-4
    obj = joined(doc, tool, one, other, CURVATURE, False)
    assert leaving(obj.Shape, (0, 0, 30))[1] < 2e-4


def test_a_rail_knows_its_own_way(doc):
    """The side with a rail follows it; the other side its supports."""
    rail = Part.BSplineCurve()
    rail.interpolate([V(20, 15, 0), V(20, 2, 3), START])
    obj = joined(doc, "Loft", BACK, FRONT, TANGENT,
                 Rails=[(put(doc, rail.toShape()), "Edge1")])
    assert max(obj.Shape.distToShape(Part.Vertex(p))[0]
               for p in rail.toShape().discretize(50)) < 2e-3
    assert angle(leaving(obj.Shape, (20, 15, -5))[0], (0, -1, 0)) < 0.02


@pytest.mark.parametrize("tool", ("Loft", "Blend"))
def test_position_goes_straight_across(doc, tool):
    """Supports or not, and whatever the corners are told. A Blend used to
    bulge at its ends."""
    obj = joined(doc, tool, BACK, FRONT, POSITION)
    low = Part.makeRuledSurface(
        Part.makeLine(V(20, 15, 0), V(20, 15, -5)),
        Part.makeLine(START, START + DEEP * 5))
    assert obj.Shape.Area == pytest.approx(low.Area, rel=1e-6)
    if tool == "Blend":
        assert {"AlignStart1", "Tension2"} <= obj.Proxy.unused(obj)
    else:
        assert obj.Proxy.unused(obj) == {"AlignSides", "Samples", "Stations"}


def test_a_blend_that_leaves_backwards(doc):
    """Then the side edges run back along the borders; all in one plane,
    the surface folds."""
    obj = joined(doc, "Blend", BACK, FRONT, TANGENT, told=["loft-folds"],
                 ReverseTangent1=True)
    for corner in ((20, 15, 0), (20, 15, -5)):
        assert angle(leaving(obj.Shape, corner)[0], (0, 1, 0)) < 0.02


def test_blends_keep_their_shape_until_upgraded(doc):
    obj = joined(doc, "Blend", BACK, FRONT, POSITION)
    straight = obj.Shape.Area
    obj.GenSurfAlgo = 2
    assert_recomputes(doc)
    bulging = obj.Shape.Area
    assert bulging > straight * 1.001
    assert obj.Proxy.upgrade_algorithm(obj)
    assert_recomputes(doc)
    assert obj.Shape.Area == pytest.approx(straight)
