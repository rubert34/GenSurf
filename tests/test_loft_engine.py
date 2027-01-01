"""Loft with any number of rails, a spine, and supports on all sides:
everything is measured on the finished surface."""

import itertools
import math

import FreeCAD as App
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_loft
from freecad.GenSurf.features.base import GenSurfError, WARNING
from freecad.GenSurf.features.continuation import Slopes

V = App.Vector


def put(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def through(*points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def line(*points):
    return Part.makePolygon([V(*p) for p in points])


def loft(doc, sections, rails=(), rail_supports=(), end_supports=(),
         **options):
    """rail_supports, end_supports: {row: (face, continuity)}."""
    obj = make_loft(doc)
    obj.Sections = [(put(doc, s), "") for s in sections]
    obj.Rails = [(put(doc, r), "") for r in rails]
    for supports, name, count in (
            (dict(rail_supports), "Rail", len(rails)),
            (dict(end_supports), "Section", len(sections))):
        setattr(obj, name + "Supports",
                [(put(doc, f), "Face1") for f, _c in supports.values()])
        setattr(obj, name + "SupportRows", list(supports))
        setattr(obj, name + "Continuities",
                [supports.get(k, (None, 0))[1] for k in range(count)])
    for name, value in options.items():
        setattr(obj, name, value)
    return obj


def keys(obj):
    return sorted({i.key for i in obj.Proxy.issues()})


def off(shape, curve, n=60):
    wire = Part.Wire(Part.__sortEdges__(curve.Edges))
    return max(shape.distToShape(Part.Vertex(p))[0]
               for p in wire.discretize(n))


def holds(obj, *curves):
    """The surface goes through the curves, all along them."""
    assert obj.Shape.isValid()
    return max(off(obj.Shape, c) for c in curves) < 1.5e-3


# -- supports on four sides -------------------------------------------------


def height(x, y):
    return 18 * math.sin(math.pi * x / 100) * math.sin(
        math.pi * y / 100 * .9 + .2) + .0022 * (x - 40) ** 2 \
        + 9 * math.sin(y / 45)


def patch(x0, x1, y0, y1, n=31):
    surface = Part.BSplineSurface()
    surface.interpolate([[V(
        x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1),
        height(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1)))
        for j in range(n)] for i in range(n)])
    return surface.toShape()


def border(at):
    return through(*[(*at(i / 60), height(*at(i / 60))) for i in range(61)])


SIDES = (lambda t: (100 * t, 0), lambda t: (100 * t, 100),
         lambda t: (0, 100 * t), lambda t: (100, 100 * t))


@pytest.fixture(scope="module")
def four_sides():
    """Curves and neighbours of a square hole in a smooth surface."""
    return [border(s) for s in SIDES], [
        patch(-2, 102, -40, 0), patch(-2, 102, 100, 140),
        patch(-40, 0, -2, 102), patch(100, 140, -2, 102)]


def normal_and_bend(surface, point, along):
    """Normal, and normal curvature square to a border."""
    u, v = surface.parameter(point)
    slopes = Slopes(surface)
    du, dv = slopes.first(u, v)
    uu, uv, vv = slopes.second(u, v)
    normal = du.cross(dv).normalize()
    way = normal.cross(along).normalize()
    e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
    p, q = way.dot(du), way.dot(dv)
    a, b = (p * g - q * f) / (e * g - f * f), (q * e - p * f) / (
        e * g - f * f)
    return normal, normal.dot(uu * a * a + uv * (2 * a * b) + vv * b * b)


def mismatch(face, support, curve):
    """(degrees, difference in curvature), the largest along a border."""
    edge = curve.Edges[0]
    first, last = edge.ParameterRange
    angle = bend = 0.0
    for i in range(1, 24):
        t = first + (last - first) * i / 24
        point, along = edge.valueAt(t), edge.tangentAt(t)
        (n1, k1), (n2, k2) = (normal_and_bend(s.Surface, point, along)
                              for s in (face, support.Faces[0]))
        cos = n1.dot(n2)
        angle = max(angle, math.degrees(math.acos(min(abs(cos), 1.0))))
        bend = max(bend, abs(k1 * math.copysign(1, cos) - k2))
    return angle, bend


@pytest.mark.parametrize("first", (0, 1, 2))
def test_every_side_can_have_its_own_continuity(doc, four_sides, first):
    """All 81 combinations, each side measured against what it asks."""
    curves, neighbours = four_sides
    obj = loft(doc, curves[:2], curves[2:],
               {0: (neighbours[2], 1), 1: (neighbours[3], 1)},
               {0: (neighbours[0], 1), 1: (neighbours[1], 1)},)
    for rest in itertools.product((0, 1, 2), repeat=3):
        orders = (first, *rest)
        obj.SectionContinuities = orders[:2]
        obj.RailContinuities = orders[2:]
        shape = obj.Proxy.build(obj)
        face, = shape.Faces
        for order, curve, support in zip(orders, curves, neighbours):
            assert max(shape.distToShape(Part.Vertex(p))[0]
                       for p in curve.discretize(9)) < 1e-3, orders
            angle, bend = mismatch(face, support, curve)
            if order:
                assert angle < 0.02, orders
            if order == 2:
                assert bend < 1e-4, orders


def test_the_panel_can_say_how_close_it_is(doc, four_sides):
    curves, neighbours = four_sides
    obj = loft(doc, curves[:2], curves[2:], {0: (neighbours[2], 2)})
    assert_recomputes(doc)
    assert obj.Proxy.measured.startswith("Measured, at most: 0.00")
    assert "° from tangent" in obj.Proxy.measured
    assert "% from the curvature" in obj.Proxy.measured
    obj.Rails = []
    obj.RailSupports = []
    obj.RailSupportRows = obj.RailContinuities = []
    assert_recomputes(doc)   # the plain loft has nothing to measure
    assert obj.Proxy.measured == ""


def test_end_supports_without_rails(doc, four_sides):
    """Also with a section between: it keeps its place."""
    curves, neighbours = four_sides
    middle = border(lambda t: (100 * t, 55))
    obj = loft(doc, [curves[0], middle, curves[1]], end_supports={
        0: (neighbours[0], 2), 2: (neighbours[1], 1)})
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert holds(obj, curves[0], middle, curves[1])
    face, = obj.Shape.Faces
    angle, bend = mismatch(face, neighbours[0], curves[0])
    assert angle < 0.02 and bend < 1e-4
    assert mismatch(face, neighbours[1], curves[1])[0] < 0.02


# -- where not everything can hold ------------------------------------------


def test_a_section_at_an_angle_to_the_support_of_a_rail(doc):
    """A wall on a floor: the sections are kept, and the wall becomes
    tangent a little further on."""
    sections = [line((x, 0, 0), (x, 0, 80)) for x in (0, 100)]
    rails = [line((0, 0, z), (100, 0, z)) for z in (0, 80)]
    floor = Part.makePlane(100, 50)
    obj = loft(doc, sections, rails, {0: (floor, 1)})
    assert_recomputes(doc)
    issues = obj.Proxy.issues()
    assert [i.key for i in issues] == ["support-clash"] * 2
    assert all(i.severity == WARNING for i in issues)
    assert "section 2 meets the support of rail 1 at 90.0°" in str(issues[1])
    assert holds(obj, *sections, *rails)
    surface = obj.Shape.Faces[0].Surface
    for x in (20, 50, 80):   # level, and leading away from the floor
        normal = surface.normal(*surface.parameter(V(x, 0, 0)))
        assert abs(normal.z) > 1 - 1e-7
        assert obj.Shape.slice(V(1, 0, 0), x)[0].BoundBox.YMax < 1e-6


def test_a_rail_at_an_angle_to_the_support_of_a_section(doc):
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rails = [through((x, 0, 0), (x, 50, 10), (x, 100, 0)) for x in (0, 100)]
    floor = Part.makePlane(100, 40, V(0, -40, 0))
    obj = loft(doc, ends, rails, end_supports={0: (floor, 1)})
    assert_recomputes(doc)
    assert keys(obj) == ["support-clash"]
    assert holds(obj, *ends, *rails)
    surface = obj.Shape.Faces[0].Surface
    assert abs(surface.normal(*surface.parameter(V(50, 0, 0))).z) > 1 - 1e-7


def test_small_differences_are_no_clash(doc, four_sides):
    """Curves drawn through points are never exactly on their neighbour."""
    curves, neighbours = four_sides
    obj = loft(doc, curves[:2], curves[2:],
               {0: (neighbours[2], 2), 1: (neighbours[3], 2)})
    assert_recomputes(doc)
    assert not obj.Proxy.issues()


def test_a_support_away_from_its_rail_is_reported(doc):
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rail = line((0, 0, 0), (0, 100, 0))
    obj = loft(doc, ends, [rail],
               {0: (Part.makePlane(50, 100, V(-50, 0, -2)), 1)})
    assert_recomputes(doc)
    issue, = obj.Proxy.issues()
    assert issue.key == "off-support" and "2 mm" in str(issue)


def test_a_support_needs_a_rail_along_the_border(doc):
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    obj = loft(doc, ends, [line((50, 0, 0), (50, 100, 0))],
               {0: (Part.makePlane(50, 100), 1)})
    with pytest.raises(GenSurfError) as caught:
        obj.Proxy.build(obj)
    assert caught.value.key == "rail-support-inside"


# -- rails ------------------------------------------------------------------


def frames():
    return [through((0, y, 0), (w * .55, y, h * .15), (w * .95, y, h * .55),
                    (w, y, h))
            for y, w, h in ((0, 60, 40), (150, 90, 60), (320, 80, 65),
                            (400, 40, 70))]


def stringer(ribs, *parts):
    """A curve through a point of each rib, at a part of its length."""
    parts = parts * len(ribs) if len(parts) == 1 else parts
    return through(*[tuple(r.valueAt(r.getParameterByLength(r.Length * p)))
                     for r, p in zip(ribs, parts)])


@pytest.mark.parametrize("parts", [
    (0.5,), (0, 0.4, 1), (0, 0.2, 0.5, 0.8, 1)])
def test_any_number_of_rails(doc, parts):
    ribs = frames()
    rails = [stringer(ribs, p) for p in parts]
    obj = loft(doc, ribs, rails)
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert holds(obj, *ribs, *rails)
    surface = obj.Shape.Faces[0].Surface
    assert surface.NbUPoles < 50 and surface.NbVPoles < 50
    assert set(surface.getUMultiplicities()[1:-1]) == {1}
    assert set(surface.getVMultiplicities()[1:-1]) == {1}


def test_a_rail_is_a_line_of_the_surface(doc):
    """It may cross the sections at different parts of their length."""
    ribs = frames()
    rails = [stringer(ribs, 0), stringer(ribs, .3, .45, .6, .5),
             stringer(ribs, 1)]
    obj = loft(doc, ribs, rails)
    assert_recomputes(doc)
    assert holds(obj, *ribs, *rails)
    surface = obj.Shape.Faces[0].Surface
    us = [surface.parameter(p)[0] for p in rails[1].discretize(9)]
    assert max(us) - min(us) < 1e-3


def test_a_rail_shapes_the_surface_between_others(doc):
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rails = [through((0, 0, 0), (-5, 50, 10), (0, 100, 0)),
             through((50, 0, 0), (50, 50, 30), (50, 100, 0)),
             through((100, 0, 0), (110, 50, 5), (100, 100, 0))]
    obj = loft(doc, ends, rails)
    assert_recomputes(doc)
    assert holds(obj, *ends, *rails)


def test_a_rail_from_the_end_into_the_sections(doc):
    """One or two rails may leave the border."""
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rails = [through((0, 0, 0), (10, 50, 10), (30, 100, 0)),
             through((100, 0, 0), (100, 50, 5), (100, 100, 0))]
    for some in (rails[:1], rails):
        obj = loft(doc, ends, some)
        assert_recomputes(doc)
        assert holds(obj, *ends, *some)


def test_rails_that_cross_are_refused(doc):
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    obj = loft(doc, ends, [
        through((20, 0, 0), (50, 50, 10), (80, 100, 0)),
        through((80, 0, 0), (50, 50, -10), (20, 100, 0)),
        through((50, 0, 0), (50, 100, 0))])
    with pytest.raises(GenSurfError) as caught:
        obj.Proxy.build(obj)
    assert caught.value.key == "rail-crossing"


@pytest.mark.parametrize("count", (1, 2, 3, 4))
def test_closed_sections_with_rails(doc, count):
    """The seam is at the first rail, and cannot be felt."""
    sizes = ((30, 0, 0), (20, 10, 50), (35, 0, 110))
    rings = [Part.makeCircle(r, V(x, 0, z)) for r, x, z in sizes]
    rails = [through(*[(x + r * math.cos(a), r * math.sin(a), z)
                       for r, x, z in sizes])
             for a in (.5 + 2 * math.pi * k / count for k in range(count))]
    obj = loft(doc, rings, rails)
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert holds(obj, *rings, *rails)
    surface = obj.Shape.Faces[0].Surface
    u0, u1, v0, v1 = surface.bounds()
    for i in range(9):
        v = v0 + (v1 - v0) * i / 8
        assert surface.normal(u0, v).getAngle(
            surface.normal(u1, v)) < math.radians(0.02)


def test_corners_of_sections_are_edges(doc):
    rows = ((40, 30, 0), (60, 20, 50), (50, 40, 100))
    boxes = [line((0, 0, z), (w, 0, z), (w, h, z), (0, h, z), (0, 0, z))
             for w, h, z in rows]
    rail = through(*[(w, h, z) for w, h, z in rows])
    obj = loft(doc, boxes, [rail], Matching="At vertices")
    assert_recomputes(doc)
    assert len(obj.Shape.Faces) == 4
    assert holds(obj, *boxes, rail)
    for face in obj.Shape.Faces:   # walls, not rounded into each other
        surface = face.Surface
        assert surface.NbUPoles == 4


def test_corners_of_rails_are_edges(doc):
    """Between the sections and on one."""
    ends = [line((0, y, 0), (50, y, 0)) for y in (0, 100)]
    rails = [line((0, 0, 0), (0, 30, 10), (0, 60, 0), (0, 100, 0)),
             line((50, 0, 0), (50, 45, 10), (50, 100, 0))]
    obj = loft(doc, ends, rails)
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert len(obj.Shape.Faces) == 4
    assert holds(obj, *ends, *rails)
    roof = [*ends[:1], line((0, 50, 20), (50, 50, 20)), *ends[1:]]
    obj = loft(doc, roof, [line(*[(x, 0, 0), (x, 50, 20), (x, 100, 0)])
                           for x in (0, 50)])
    assert_recomputes(doc)
    assert len(obj.Shape.Faces) == 2
    assert obj.Shape.Area == pytest.approx(
        100 * math.hypot(50, 20), rel=1e-9)


def test_ruled_with_rails(doc):
    ribs = frames()
    obj = loft(doc, ribs, [stringer(ribs, 0), stringer(ribs, 1)],
               Ruled=True)
    assert_recomputes(doc)
    assert len(obj.Shape.Faces) == 3
    assert holds(obj, *ribs)


# -- which points belong together -------------------------------------------


def rows_at(obj, *vs):
    surface = obj.Shape.Faces[0].Surface
    u0, u1, _v0, _v1 = surface.bounds()
    return [(surface.value(u0, v), surface.value(u1, v)) for v in vs]


def test_planes_pair_the_rails(doc):
    """One rail is straight, the other runs out and back: points at the
    same height between the sections belong together, not those at the same
    part of the length."""
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rails = [line((0, 0, 0), (0, 100, 0)),
             through((100, 0, 0), (108, 25, 0), (125, 45, 0), (112, 60, 0),
                     (100, 100, 0))]
    obj = loft(doc, ends, rails)
    assert_recomputes(doc)
    for a, b in rows_at(obj, .2, .35, .5, .8):
        assert a.y == pytest.approx(b.y, abs=2e-3)
    # a spine that leans pairs them along slanted planes
    obj.Spine = (put(doc, through((50, 0, 0), (65, 50, 0), (50, 100, 0))),
                 [""])
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert holds(obj, *ends, *rails)
    (a, b), = rows_at(obj, .2)
    assert abs(a.y - b.y) > 1


def test_sections_around_an_axis(doc):
    """The planes turn with the sections."""
    ends = [through((60, 0, 0), (75, 0, 15), (100, 0, 0)),
            through((0, 60, 0), (0, 75, 15), (0, 100, 0))]
    rails = [Part.makeCircle(r, V(), V(0, 0, 1), 0, 90) for r in (60, 100)]
    obj = loft(doc, ends, rails)
    assert_recomputes(doc)
    assert holds(obj, *ends, *rails)
    for a, b in rows_at(obj, .2, .5, .7):
        assert math.atan2(a.y, a.x) == pytest.approx(
            math.atan2(b.y, b.x), abs=1e-4)


def test_a_rail_that_starts_sideways(doc):
    """Planes cannot pair it: that falls back to length."""
    ends = [line((0, y, 0), (100, y, 0)) for y in (0, 100)]
    rails = [line((0, 0, 0), (0, 100, 0)),
             through((100, 0, 0), (130, 10, 0), (135, 20, 0), (110, 40, 0),
                     (100, 100, 0))]
    obj = loft(doc, ends, rails)
    assert_recomputes(doc)
    assert holds(obj, *ends, *rails)
    assert keys(obj) == ["loft-folds"]   # it runs below the first section
    obj.Spine = (put(doc, line((50, 0, 0), (50, 100, 0))), [""])
    assert_recomputes(doc)
    assert keys(obj) == ["loft-folds", "spine-unused"]


# -- earlier versions -------------------------------------------------------


def test_earlier_lofts_keep_their_surface_and_say_so(doc, four_sides):
    curves, neighbours = four_sides
    obj = loft(doc, curves[:2], curves[2:], {0: (neighbours[2], 1)})
    obj.GenSurfAlgo = 5
    assert_recomputes(doc)
    assert "loft-upgrade-for-supports" in keys(obj)
    obj.Proxy.upgrade_algorithm(obj)
    assert_recomputes(doc)
    assert not obj.Proxy.issues()
    assert holds(obj, *curves)
