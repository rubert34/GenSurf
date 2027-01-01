"""Sweeps whose section touches a surface, and conics through 3 to 5
rails, against shapes whose answer is known."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector
UP = V(0, 0, 40)


def _add(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def _post(doc, x, y, height=40):
    return _add(doc, Part.makeLine(V(x, y, 0), V(x, y, height)))


def _floor(doc):
    return _add(doc, Part.makeLine(V(0, 0, 0), V(60, 0, 0)).extrude(UP))


def _tube(doc, radius, x=0.0, span=None):
    circle = Part.Circle(V(x, 0, 0), V(0, 0, 1), radius)
    edge = Part.ArcOfCircle(circle, *span).toShape() if span \
        else circle.toShape()
    return _add(doc, edge.extrude(UP))


def _wavy(doc):
    bs = Part.BSplineSurface()
    bs.interpolate([[V(x * 12, y * 12, 6 * math.sin(x * .7)
                       + 4 * math.cos(y * .6)) for y in range(7)]
                    for x in range(7)])
    return _add(doc, bs.toShape())


def _curve(doc, *points):
    bs = Part.BSplineCurve()
    bs.interpolate([V(*p) for p in points])
    return _add(doc, bs.toShape())


def _make(kind, doc, mode, **values):
    from freecad.GenSurf import features
    obj = getattr(features, f"make_sweep_{kind}")(doc)
    obj.Mode = mode
    for name, value in values.items():
        setattr(obj, name, (value, "") if hasattr(value, "Shape") else value)
    return obj


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def _angle_along(shape, support, points):
    """The largest angle between two surfaces at points on both."""
    worst = 0.0
    for p in points:
        normals = []
        for s in (shape, support):
            face = min(s.Faces, key=lambda f: f.distToShape(
                Part.Vertex(p))[0])
            normals.append(face.Surface.normal(*face.Surface.parameter(p)))
        angle = math.degrees(normals[0].getAngle(normals[1]))
        worst = max(worst, min(angle, 180 - angle))
    return worst


def _touching_edge(shape, support):
    return next(e for e in shape.Edges if all(
        support.distToShape(Part.Vertex(p))[0] < 5e-3
        for p in e.discretize(9)))


# -- straight sections --------------------------------------------------------


@pytest.mark.parametrize("solution", [0, 1, 2])
def test_rule_touches_a_tube(doc, solution):
    rule = _make("line", doc, "Tangent to surface", Rail1=_post(doc, 30, 0),
                 TangentSurface1=_tube(doc, 10), Solution=solution)
    assert_recomputes(doc)
    assert rule.Shape.Area == pytest.approx(40 * math.sqrt(800), abs=1e-4)
    assert not _keys(rule)
    assert rule.Proxy.finding == "2 solutions: 0 to 1"


def test_rule_runs_on_past_the_rail_and_the_contact(doc):
    rule = _make("line", doc, "Tangent to surface", Rail1=_post(doc, 30, 0),
                 TangentSurface1=_tube(doc, 10), Length1=2, Length2=3)
    assert_recomputes(doc)
    assert rule.Shape.Area == pytest.approx(40 * (math.sqrt(800) + 5),
                                            abs=1e-4)


def test_rule_touches_two_tubes_in_four_ways(doc):
    """Two open belts and two crossed ones."""
    one, two = _tube(doc, 10), _tube(doc, 5, 40)
    areas = []
    for solution in range(4):
        rule = _make("line", doc, "Tangent to 2 surfaces",
                     Rail1=_post(doc, 20, 0), TangentSurface1=one,
                     TangentSurface2=two, Solution=solution)
        assert_recomputes(doc)
        areas.append(rule.Shape.Area / 40)
    assert sorted(areas) == pytest.approx(
        [math.sqrt(1600 - 225)] * 2 + [math.sqrt(1600 - 25)] * 2, abs=1e-5)


def test_rule_is_joined_with_both_surfaces(doc):
    span = (0.1, math.pi - 0.1)
    belt = _make("line", doc, "Tangent to 2 surfaces",
                 Rail1=_post(doc, 20, 0), TangentSurface1=_tube(
                     doc, 10, span=span),
                 TangentSurface2=_tube(doc, 5, 40, span), Join1=True,
                 Join2=True)
    assert_recomputes(doc)
    a = math.asin(5 / 40)
    want = math.sqrt(1575) + 10 * (math.pi / 2 - .1 + a) + 5 * (
        math.pi / 2 - a - .1)
    assert belt.Shape.ShapeType == "Shell"
    assert belt.Shape.isValid()
    assert belt.Shape.Area == pytest.approx(40 * want, abs=1e-2)
    assert not _keys(belt)


def test_whole_tube_is_not_cut_in_two(doc):
    rule = _make("line", doc, "Tangent to surface", Rail1=_post(doc, 30, 0),
                 TangentSurface1=_tube(doc, 10), Join1=True)
    assert_recomputes(doc)
    assert _keys(rule) == ["sweep-not-joined"]


def test_rule_from_a_ring_touches_a_ball_twice(doc):
    """Cones around a ball; its poles are not solutions."""
    ring = _add(doc, Part.Wire(Part.Circle(V(0, 0, 20), V(0, 0, 1),
                                           15).toShape()))
    ball = _add(doc, Part.makeSphere(10))
    areas = []
    for solution in (0, 1):
        rule = _make("line", doc, "Tangent to surface", Rail1=ring,
                     TangentSurface1=ball, Solution=solution)
        assert_recomputes(doc)
        assert rule.Proxy.finding.startswith("2 ")
        areas.append(rule.Shape.Area)
    length, at = math.sqrt(525), math.atan2(20, 15)
    near, far = (10 * math.cos(at + s * math.acos(10 / 25)) for s in (-1, 1))
    assert sorted(areas) == pytest.approx(sorted((
        math.pi * (15 + near) * length,
        math.pi * (15 ** 2 + far ** 2) / (15 - far) * length)), rel=2e-4)
    assert max(areas) == pytest.approx(math.pi * (15 + near) * length,
                                       rel=2e-5)


def test_rule_at_an_angle_from_the_way_to_a_curve(doc):
    rule = _make("line", doc, "Angle to curve", Rail1=_post(doc, 30, 0),
                 Rail2=_post(doc, 30, 20), Angle=30, Length1=10)
    assert_recomputes(doc)
    assert rule.Shape.Area == pytest.approx(400, abs=1e-6)
    far = max((v.Point for v in rule.Shape.Vertexes),
              key=lambda p: math.hypot(p.x - 30, p.y))
    assert math.degrees(math.atan2(abs(far.x - 30), far.y)) == \
        pytest.approx(30, abs=1e-6)


# -- arcs ---------------------------------------------------------------------


def test_arc_of_a_radius_touches_a_plane(doc):
    floor, rail = _floor(doc), _post(doc, 20, 15)
    areas = []
    for solution in range(4):
        arc = _make("circle", doc, "Rail + radius + tangent surface",
                    Rail1=rail, TangentSurface=floor, Radius=10,
                    Solution=solution)
        assert_recomputes(doc)
        assert arc.Shape.distToShape(floor.Shape)[0] < 1e-6
        areas.append(arc.Shape.Area / 400)
    short = math.radians(120)   # the centre is 5 below the rail
    assert sorted(areas) == pytest.approx(
        [short] * 2 + [2 * math.pi - short] * 2, abs=1e-5)


@pytest.mark.parametrize("solution, turn", [(0, 0.5), (1, 1.5)])
@pytest.mark.parametrize("join", [False, True])
def test_arc_leaves_a_plane_for_a_rail(doc, solution, turn, join):
    arc = _make("circle", doc, "2 rails + tangent surface",
                Rail1=_post(doc, 20, 0), Rail2=_post(doc, 30, 10),
                TangentSurface=_floor(doc), Solution=solution, Join=join)
    assert_recomputes(doc)
    left = (20 if solution == 0 else 40) if join else 0
    assert arc.Shape.Area == pytest.approx(
        40 * (10 * math.pi * turn + left), abs=1e-3)
    assert not _keys(arc)
    if join:
        assert arc.Shape.ShapeType == "Shell"


def test_arc_from_a_rail_on_the_surface(doc):
    floor, rail = _floor(doc), _post(doc, 20, 0)
    corners = set()
    for solution in range(4):
        arc = _make("circle", doc, "Rail on surface + radius", Rail1=rail,
                    TangentSurface=floor, Radius=10, Angle1=0, Angle2=90,
                    Solution=solution)
        assert_recomputes(doc)
        assert arc.Shape.Area == pytest.approx(40 * 5 * math.pi, abs=1e-4)
        centre = arc.Shape.BoundBox.Center
        corners.add((centre.x > 20, centre.y > 0))
    assert len(corners) == 4


def test_rail_off_its_surface_is_reported(doc):
    arc = _make("circle", doc, "Rail on surface + radius",
                Rail1=_post(doc, 20, 1), TangentSurface=_floor(doc),
                Radius=10, Angle2=90)
    assert_recomputes(doc)
    assert _keys(arc) == ["rail-off-surface"]


# -- free-form surfaces -------------------------------------------------------


@pytest.mark.parametrize("size", [0.1, 1.0, 20.0])
def test_arc_touches_a_wavy_surface_everywhere(doc, size):
    def scaled(obj):
        move = App.Matrix()
        move.scale(size, size, size)
        obj.Shape = obj.Shape.transformGeometry(move)
        return obj
    wavy = scaled(_wavy(doc))
    rail = scaled(_curve(doc, (5, 30, 24), (25, 34, 27), (45, 36, 24),
                         (65, 38, 18)))
    arc = _make("circle", doc, "Rail + radius + tangent surface", Rail1=rail,
                TangentSurface=wavy, Radius=15 * size)
    assert_recomputes(doc)
    assert arc.Shape.isValid()
    assert not _keys(arc)
    edge = _touching_edge(arc.Shape, wavy.Shape)
    assert edge.Length > 45 * size
    assert _angle_along(arc.Shape, wavy.Shape, edge.discretize(40)) < 0.1


def test_arc_along_a_wavy_surface_is_joined(doc):
    wavy = _wavy(doc)
    rail = _add(doc, wavy.Shape.Faces[0].Surface.vIso(.4).toShape())
    other = _curve(doc, (0, 40, 22), (30, 45, 25), (72, 42, 20))
    arc = _make("circle", doc, "2 rails + tangent surface", Rail1=rail,
                Rail2=other, TangentSurface=wavy)
    joined = _make("circle", doc, "2 rails + tangent surface", Rail1=rail,
                   Rail2=other, TangentSurface=wavy, Join=True)
    assert_recomputes(doc)
    assert _angle_along(arc.Shape, wavy.Shape,
                        rail.Shape.discretize(40)) < 0.1
    assert joined.Shape.ShapeType == "Shell"
    assert len(joined.Shape.Faces) == 2
    assert joined.Shape.isValid()
    assert arc.Shape.Area < joined.Shape.Area < \
        arc.Shape.Area + wavy.Shape.Area


# -- what cannot be built -----------------------------------------------------


@pytest.mark.parametrize("rail, key", [
    ((5, 0, 40), "sweep-no-contact"),      # inside the tube
    ((30, 0, 60), "sweep-contact-lost"),   # longer than the tube
])
def test_no_contact_is_explained(doc, rail, key):
    rule = _make("line", doc, "Tangent to surface",
                 Rail1=_post(doc, *rail), TangentSurface1=_tube(doc, 10))
    doc.recompute()
    assert not rule.isValid()
    assert key in _keys(rule)


# -- conics -------------------------------------------------------------------


def _ellipse(a):
    return V(20 * math.cos(a), 12 * math.sin(a), 0)


def _posts(doc, *degrees):
    return [_post(doc, *_ellipse(math.radians(d))[:2]) for d in degrees]


def _wall(doc, degrees):
    a = math.radians(degrees)
    p, d = _ellipse(a), V(-20 * math.sin(a), 12 * math.cos(a), 0)
    return _add(doc, Part.makeLine(p - d, p + d).extrude(UP))


@pytest.mark.parametrize("mode", ["Through 3 rails", "Through 4 rails",
                                  "Through 5 rails"])
def test_conic_finds_the_ellipse_again(doc, mode):
    first, *inner, last = _posts(doc, 10, 50, 80, 120, 160)
    rails = {"Rail1": first, "Rail5": last}
    if mode == "Through 3 rails":
        rails.update(Rail2=inner[1], TangentSurface1=_wall(doc, 10),
                     TangentSurface2=_wall(doc, 160))
    elif mode == "Through 4 rails":
        rails.update(Rail2=inner[0], Rail3=inner[2],
                     TangentSurface1=_wall(doc, 10))
    else:
        rails.update(Rail2=inner[0], Rail3=inner[1], Rail4=inner[2])
    conic = _make("conic", doc, mode, **rails)
    assert_recomputes(doc)
    want = Part.Ellipse(V(), 20, 12).length(math.radians(10),
                                            math.radians(160)) * 40
    assert conic.Shape.Area == pytest.approx(want, rel=1e-6)
    for p in conic.Shape.Faces[0].Surface.vIso(0.5).toShape().discretize(30) \
            + conic.Shape.Faces[0].Surface.uIso(0.5).toShape().discretize(5):
        assert (p.x / 20) ** 2 + (p.y / 12) ** 2 == pytest.approx(1,
                                                                  abs=1e-6)


def test_conic_follows_five_curved_rails(doc):
    """Ellipses that grow along a bent path; the rails start and end at
    different heights."""
    def rail(degrees, late):
        a, points = math.radians(degrees), []
        for z in range(-10 - late, 131 + late, 20):
            p = _ellipse(a) * (1 + z / 200)
            points.append((p.x + z * z / 400, p.y, z))
        return _curve(doc, *points)
    rails = [rail(d, late) for d, late in (
        (10, 0), (50, 5), (80, 3), (120, 6), (160, 2))]
    conic = _make("conic", doc, "Through 5 rails", **{
        f"Rail{k + 1}": x for k, x in enumerate(rails)})
    assert_recomputes(doc)
    assert conic.Shape.isValid()
    assert not _keys(conic)
    for obj in (rails[0], rails[-1]):
        assert max(conic.Shape.distToShape(Part.Vertex(p))[0]
                   for p in obj.Shape.discretize(40)) < 3e-3
    for obj in rails[1:-1]:   # they start before the first section
        assert max(conic.Shape.distToShape(Part.Vertex(p))[0]
                   for p in obj.Shape.discretize(40)[6:-6]) < 3e-3


def test_conic_refuses_rails_out_of_order(doc):
    a, b, c, d, e = _posts(doc, 10, 120, 80, 50, 160)
    conic = _make("conic", doc, "Through 5 rails", Rail1=a, Rail2=b, Rail3=c,
                  Rail4=d, Rail5=e)
    doc.recompute()
    assert not conic.isValid()
    assert "conic-impossible" in _keys(conic)


def test_conic_made_before_keeps_its_shape(doc):
    """Rails that reach the section plane at other shares of their
    length."""
    a, b, c, d, e = _posts(doc, 10, 50, 80, 120, 160)
    b.Shape = Part.makeLine(b.Shape.Vertexes[0].Point,
                            b.Shape.Vertexes[1].Point + V(0, 0, 10))
    conic = _make("conic", doc, "Through 5 rails", Rail1=a, Rail2=b, Rail3=c,
                  Rail4=d, Rail5=e)
    assert_recomputes(doc)
    exact = conic.Shape.Area
    conic.GenSurfAlgo = 2
    conic.touch()
    assert_recomputes(doc)
    assert conic.Shape.Area != pytest.approx(exact, rel=1e-7)


# -- the panel ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["line", "circle", "conic"])
def test_every_mode_shows_what_it_requires(doc, kind):
    from freecad.GenSurf import features
    obj = getattr(features, f"make_sweep_{kind}")(doc)
    for mode in obj.getEnumerationsOfProperty("Mode"):
        obj.Mode = mode
        hidden = obj.Proxy.unused(obj)
        assert not hidden & set(obj.Proxy.required(obj))
        assert all(hasattr(obj, name) for name in hidden)
