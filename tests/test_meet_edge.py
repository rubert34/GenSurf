"""Meet Edge: a surface changed so that one edge of it meets another surface.
The finished surface is measured here from its points alone, without any
derivative or any code of the tool."""

import math

import FreeCAD as App
import numpy as np
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_meet_edge
from freecad.GenSurf.features.meet_edge_sheet import split_spans

V = App.Vector
POSITION, TANGENT, CURVATURE = "G0 Position", "G1 Tangent", "G2 Curvature"
EDGE = 0.001, 0.05, 0.02    # mm, degrees, part of the curvature


# -- measuring ----------------------------------------------------------------


def xyz(vector):
    return np.array((vector.x, vector.y, vector.z))


def differences(x, step, low, high):
    """(places, weights of the value and two derivatives) along a line that
    stays between a lowest and a highest value."""
    k = np.arange(-3, 4)
    if x - 3 * step < low:
        k = np.arange(0, 7)
    elif x + 3 * step > high:
        k = -np.arange(0, 7)
    powers = np.vander(k * 1.0, 7, increasing=True).T
    goal = np.diag([1.0, 1.0, 2.0] + [0.0] * 4)[:, :3]
    weights = np.linalg.solve(powers, goal)
    return x + k * step, weights / step ** np.arange(3)


def bending(surface, u, v, step_u, step_v):
    """(point, normal, second derivatives along the normal with the first
    ones) of a surface, from its points."""
    a, b, c, d = surface.bounds()
    us, wu = differences(u, step_u, a, b)
    vs, wv = differences(v, step_v, c, d)
    points = np.array([[xyz(surface.value(x, y)) for y in vs] for x in us])
    got = np.einsum("ai,bj,abx->ijx", wu, wv, points)
    normal = np.cross(got[1, 0], got[0, 1])
    normal /= np.linalg.norm(normal)
    return got[0, 0], normal, got


def form(got, normal, t, b):
    """How the surface leaves its tangent plane, along t and b."""
    u, v = got[1, 0], got[0, 1]
    metric = np.array([[u @ u, u @ v], [u @ v, v @ v]])
    parts = np.linalg.solve(metric, [[u @ t, u @ b], [v @ t, v @ b]])
    second = np.array([[got[2, 0] @ normal, got[1, 1] @ normal],
                       [got[1, 1] @ normal, got[0, 2] @ normal]])
    return parts.T @ second @ parts


def speed(surface, u, v, way):
    step = 1e-6
    a, b = (surface.value(u + way[0] * s, v + way[1] * s)
            for s in (-step, step))
    return (b - a).Length / (2 * step)


def measured(surface, side, target, support=None, n=23):
    """(mm, degrees, part of the curvature) by which the side of a surface
    misses an edge and the surface it lies on. side: ("u" or "v", 0 or 1)."""
    a, b, c, d = surface.bounds()
    gap = angle = differ = most = 0.0
    size = (surface.value(a, c) - surface.value(b, d)).Length
    for f in np.linspace(0.013, 0.987, n):
        u, v = (a + f * (b - a), (c, d)[side[1]]) if side[0] == "v" else \
            ((a, b)[side[1]], c + f * (d - c))
        point = surface.value(u, v)
        gap = max(gap, target.distToShape(Part.Vertex(point))[0])
        if support is None:
            continue
        _p, mine, got = bending(surface, u, v, 1e-3 * (b - a),
                                1e-3 * (d - c))
        s, t = support.parameter(point)
        _p, other, want = bending(
            support, s, t, 1e-3 * size / speed(support, s, t, (1, 0)),
            1e-3 * size / speed(support, s, t, (0, 1)))
        along = np.cross(other, (0.3, 0.5, 0.81))
        along /= np.linalg.norm(along)
        across = np.cross(other, along)
        same = mine @ other
        angle = max(angle, math.degrees(math.atan2(
            np.linalg.norm(np.cross(mine, other)), abs(same))))
        want = form(want, other, along, across)
        have = form(got, mine, along, across) * math.copysign(1, same)
        # the largest difference in any direction
        differ = max(differ, abs(np.linalg.eigvalsh(have - want)).max())
        most = max(most, abs(np.linalg.eigvalsh(want)).max())
    return gap, angle, differ / max(most, 0.1 / size)


def assert_meets(found, order):
    for got, limit in list(zip(found, EDGE))[:order + 1]:
        assert got <= limit, found


# -- shapes -------------------------------------------------------------------


def through(f, n=7, m=7):
    surface = Part.BSplineSurface()
    surface.interpolate([[V(*f(x, y)) for y in np.linspace(0, 1, m)]
                         for x in np.linspace(0, 1, n)])
    return surface


def ball(radius, *limits):
    surface = Part.Sphere()
    surface.Radius = radius
    return surface.toShape(*limits)


def moved(face, shift, axis=(0, 1, 0), angle=0.0):
    face = face.copy()
    face.Placement = App.Placement(V(*shift), App.Rotation(
        V(*axis), angle)).multiply(face.Placement)
    return face


def named(shape, point):
    """The edge of a shape nearest to a point."""
    spot = Part.Vertex(V(*point))
    gaps = [edge.distToShape(spot)[0] for edge in shape.Edges]
    return f"Edge{gaps.index(min(gaps)) + 1}"


def add(doc, shape):
    obj = doc.addObject("Part::Feature", "Shape")
    obj.Shape = shape
    return obj


def meet(doc, face, at, target, where, order=TANGENT, good=True, **options):
    """at, where: points next to the two edges."""
    source, other = add(doc, face), add(doc, target)
    obj = make_meet_edge(doc)
    obj.Edge = source, [named(source.Shape, at)]
    obj.Target = [(other, named(other.Shape, where) if target.Faces else "")]
    obj.Continuity = order
    for name, value in options.items():
        setattr(obj, name, value)
    if good:
        assert_recomputes(doc)
        assert len(obj.Shape.Faces) == 1 and obj.Shape.isValid()
    else:
        doc.recompute()
    return obj


def surface_of(obj):
    return obj.Shape.Faces[0].Surface


def keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def error(obj):
    (issue,) = [i for i in obj.Proxy.issues() if i.severity == "Error"]
    return issue.key, str(issue)


def said(obj, key):
    return next(str(i) for i in obj.Proxy.issues() if i.key == key)


def poles(surface):
    return np.array([[xyz(p) for p in row] for row in surface.getPoles()])


def ball_case(size=1.0):
    """A piece of a ball, 1 mm and 2 degrees off where it came from."""
    radius = 50 * size
    piece = moved(ball(radius, -0.5, 0.5, 0, 0.6), (size, 0, 0), angle=2)
    return piece, (radius, 0, 0), ball(radius, -0.5, 0.5, -0.6, 0), \
        (radius, 0, 0)


def saddle_case(doc, **options):
    """A wavy plate to a curved line cut across a saddle."""
    def height(x, y):
        return x * y / 50 + x * x / 80 - y ** 3 / 9000
    target = through(lambda a, b: (
        60 * a - 30, 60 * b - 30, height(60 * a - 30, 60 * b - 30)), 13, 13)
    line = Part.Geom2d.BSplineCurve2d()
    line.interpolate([App.Base.Vector2d(a, 0.5 + 0.06 * math.sin(3 * a))
                      for a in np.linspace(0.05, 0.95, 7)])
    edge = line.toShape(target)
    first, last = edge.ParameterRange

    def plate(a, b):
        p = edge.valueAt(first + a * (last - first))
        return (p.x + 0.4, p.y + 40 * b + 0.3, p.z + 0.5
                + 12 * b + 2 * math.sin(3 * a + 2 * b) * b)
    source, support, curve = (add(doc, s) for s in (
        through(plate).toShape(), target.toShape(), edge))
    obj = make_meet_edge(doc)
    obj.Edge = source, [named(source.Shape, plate(0.5, 0))]
    obj.Target, obj.Support = [(curve, "Edge1")], [(support, "Face1")]
    for name, value in options.items():
        setattr(obj, name, value)
    assert_recomputes(doc)
    return obj, edge, target, source


# -- how well it meets --------------------------------------------------------


@pytest.mark.parametrize("order", [0, 1, 2])
@pytest.mark.parametrize("size", [0.1, 1.0, 10.0])
def test_ball_to_ball(doc, order, size):
    face, at, target, where = ball_case(size)
    obj = meet(doc, face, at, target, where,
               (POSITION, TANGENT, CURVATURE)[order])
    edge = target.Edges[int(named(target, where)[4:]) - 1]
    found = measured(surface_of(obj), ("v", 0), edge, target.Surface)
    assert_meets(found, order)
    if order == 0:
        assert found[1] == pytest.approx(2.0, abs=0.02)   # as it was
    assert not keys(obj)


@pytest.mark.parametrize("order", [1, 2])
def test_saddle_with_a_cut_line(doc, order):
    obj, edge, target, _source = saddle_case(
        doc, Continuity=(None, TANGENT, CURVATURE)[order])
    assert_meets(measured(surface_of(obj), ("v", 0), edge, target), order)


@pytest.mark.parametrize("target, where", [
    (moved(Part.makePlane(40, 40).Faces[0], (-20, -42, 1)), (0, -2, 1)),
    (ball(80, -1.8, -1.35, 0.2, 0.9), (0, -20, 75)),
    (moved(Part.makeCylinder(45, 40, V(), V(0, 1, 0), 60).Faces[0],
           (0, -42, -43), (0, 1, 0), -30), (0, -2, 0))])
def test_cylinder_to_plane_ball_and_cylinder(doc, target, where):
    """A piece of an exact cylinder, by its curved edge."""
    pipe = Part.makeCylinder(30, 50, V(), V(0, 1, 0), 60).Faces[0]
    face = moved(pipe, (0, 0, -30), (0, 1, 0), -30)
    at = face.Vertexes[0].Point
    at = min((e.valueAt(sum(e.ParameterRange) / 2) for e in face.Edges),
             key=lambda p: p.y)
    edge = target.Edges[int(named(target, where)[4:]) - 1]
    obj = meet(doc, face, at, target, where, CURVATURE, Ends="End to end")
    surface = surface_of(obj)
    found = [measured(surface, (way, end), edge, target.Surface)
             for way in "uv" for end in (0, 1)]
    assert_meets(min(found), 2)


def test_a_flat_plate_turned_by_five_degrees(doc):
    """How far the middle moves: 0.2 of the reach times the tangent."""
    plate = moved(Part.makePlane(100, 100).Faces[0], (0, 0, 0), (1, 0, 0), 5)
    floor = moved(Part.makePlane(100, 50).Faces[0], (0, -50, 0))
    obj = meet(doc, plate, (50, 0, 0), floor, (50, 0, 0))
    place, text = obj.Proxy.marks().moved
    assert float(text.split()[0]) == pytest.approx(1.7, abs=0.2)
    assert place[1] == pytest.approx(33, abs=6)
    assert not keys(obj)


# -- what does not change -----------------------------------------------------


def test_the_opposite_edge_and_all_beyond_the_reach_stay(doc):
    obj, _edge, _target, source = saddle_case(
        doc, Continuity=CURVATURE, Reach=60)
    after, before = surface_of(obj), source.Shape.Faces[0].Surface
    a, b, c, d = before.bounds()
    for u in np.linspace(a, b, 15):
        for v in np.linspace(c + 0.65 * (d - c), d, 9):
            assert (after.value(u, v) - before.value(u, v)).Length < 1e-12
            for n in (1, 2):
                assert (after.getDN(u, v, 0, n)
                        - before.getDN(u, v, 0, n)).Length < 1e-9
    # the control points there are the same, but for rounding
    same = before.copy()
    same.insertUKnots(after.getUKnots(), after.getUMultiplicities(), 0, False)
    same.insertVKnots(after.getVKnots(), after.getVMultiplicities(), 0, False)
    change = np.abs(poles(after) - poles(same)).max(axis=(0, 2))
    assert change[-4:].max() < 1e-13 and change[0] > 0.1


def test_a_second_time_changes_nothing(doc):
    face, at, target, where = ball_case()
    first = meet(doc, face, at, target, where, CURVATURE)
    again = meet(doc, first.Shape.Faces[0], where, target, where, CURVATURE)
    assert keys(again) == ["meet-already"]
    assert "Nothing was changed" in again.Proxy.finding
    assert (poles(surface_of(again)) == poles(surface_of(first))).all()


def test_the_inputs_stay_as_they_are(doc):
    face, at, target, where = ball_case()
    obj = meet(doc, face, at, target, where)
    source, other = obj.Edge[0], obj.Target[0][0]
    assert source.Shape.isPartner(face) and other.Shape.isPartner(target)
    assert obj.Proxy.hides(obj) == ("Edge",)


# -- ends ---------------------------------------------------------------------


@pytest.mark.parametrize("length, ends, far", [
    (120, "Nearest", None), (120, "End to end", None),
    (80, "Nearest", 10.0), (80, "End to end", None)])
def test_a_target_of_another_length(doc, length, ends, far):
    plate = moved(Part.makePlane(100, 60).Faces[0], (-50, 0, 0))
    floor = moved(Part.makePlane(length, 30).Faces[0], (-length / 2, -30, 0),
                  (1, 0, 0), 0)
    obj = meet(doc, moved(plate, (0, 0, 0), (1, 0, 0), 8), (0, 0, 0), floor,
               (0, 0, 0), CURVATURE, Ends=ends)
    corners = sorted(v.Point.x for v in obj.Shape.Vertexes)
    edge = floor.Edges[int(named(floor, (0, 0, 0))[4:]) - 1]
    surface = surface_of(obj)
    assert_meets(measured(surface, ("v", 0), edge, floor.Surface), 2)
    reach = 50 if (length, ends) == (120, "Nearest") else length / 2
    assert corners[0] == pytest.approx(-max(reach, 50), abs=1e-3)
    low = min(p.x for p in (surface.value(u, surface.bounds()[2])
                            for u in surface.bounds()[:2]))
    assert low == pytest.approx(-reach, abs=1e-3)
    if far is None:
        assert "meet-short" not in keys(obj)
    else:
        told = said(obj, "meet-short")
        assert float(told.split()[-2]) == pytest.approx(far, abs=0.01)


# -- both edges ---------------------------------------------------------------


def test_both_opposite_edges_at_once(doc):
    strip = moved(Part.makePlane(60, 50).Faces[0], (0, 1, 2), (1, 0, 0), 3)
    floor = moved(Part.makePlane(60, 40).Faces[0], (0, -40, 0))
    dome = Part.Cylinder()
    dome.Radius = 70
    wall = moved(dome.toShape(0.3, 0.9, 0, 60), (0, 75, -66), (0, 1, 0), 90)
    edges = wall.Edges
    near = min(edges, key=lambda e: e.valueAt(sum(e.ParameterRange) / 2).y)
    where = near.valueAt(sum(near.ParameterRange) / 2)
    other = add(doc, wall)
    obj = meet(doc, strip, (30, 1, 2), floor, (30, 0, 0), TANGENT,
               OppositeTarget=[(other, named(other.Shape, where))],
               OppositeContinuity=CURVATURE)
    surface = surface_of(obj)
    first = floor.Edges[int(named(floor, (30, 0, 0))[4:]) - 1]
    assert_meets(measured(surface, ("v", 0), first, floor.Surface), 1)
    assert_meets(measured(surface, ("v", 1), near, wall.Surface), 2)
    assert [name for name, _rows in obj.Proxy.table] == [
        "edge", "opposite edge"]


# -- what it says -------------------------------------------------------------


def line_and_arc(radius=30.0):
    return Part.Wire([
        Part.makeLine(V(-40, 0, 0), V(0, 0, 0)),
        Part.Arc(V(0, 0, 0), V(radius * math.sin(0.5), 0, radius * (
            1 - math.cos(0.5))), V(radius * math.sin(1), 0, radius * (
                1 - math.cos(1)))).toShape()])


def test_a_jump_of_the_curvature_is_said_where_it_is(doc):
    """The surfaces beside a line and an arc that follow each other."""
    bent = line_and_arc().extrude(V(0, -30, 0))
    plate = through(lambda a, b: (64 * a - 40, 40 * b, 9 * a * a + 1))
    obj = make_meet_edge(doc)
    source, other = add(doc, plate.toShape()), add(doc, bent)
    obj.Edge = source, [named(source.Shape, (-8, 0, 3))]
    obj.Target = [(other, [named(bent, (-20, 0, 0)),
                           named(bent, (15, 0, 4))])]
    obj.Continuity = CURVATURE
    assert_recomputes(doc)
    told = said(obj, "meet-bend-jumps")
    share = float(told.split("%")[-2].split()[-1])
    assert "100 %" in told and share == pytest.approx(
        100 * 40 / 70, abs=1)
    obj.Continuity = TANGENT
    assert_recomputes(doc)
    assert "meet-bend-jumps" not in keys(obj)
    for f in np.linspace(0.02, 0.98, 31):    # no crease to either
        surface = surface_of(obj)
        a, b, c, _d = surface.bounds()
        point = surface.value(a + f * (b - a), c)
        normal = surface.normal(a + f * (b - a), c)
        face = min(bent.Faces, key=lambda s: s.distToShape(
            Part.Vertex(point))[0])
        other = face.Surface.normal(*face.Surface.parameter(point))
        turn = math.degrees(normal.getAngle(other))
        assert min(turn, 180 - turn) < 0.05


def test_a_kink_is_an_error_where_it_is(doc):
    turn = math.radians(5)
    bent = Part.makePolygon([V(0, 0, 0), V(40, 0, 0), V(
        40 + 60 * math.cos(turn), 0, 60 * math.sin(turn))])
    plate = moved(Part.makePlane(100, 50).Faces[0], (0, 1, 1))
    obj = meet(doc, plate, (50, 1, 1), bent, None, POSITION, good=False)
    key, text = error(obj)
    assert key == "meet-kink" and "5.0°" in text and "40 %" in text
    wall = bent.extrude(V(0, -30, 0))
    other = add(doc, wall)
    obj.Target = [(other, [named(wall, (20, 0, 0)), named(
        wall, (70, 0, 2.6))])]
    obj.Continuity = TANGENT
    doc.recompute()
    assert error(obj)[0] == "meet-kink"


def test_a_surface_square_to_the_target(doc):
    floor = moved(Part.makePlane(100, 50).Faces[0], (0, -50, 0))
    for angle, key in ((88, "meet-square"), (70, "meet-steep")):
        plate = moved(Part.makePlane(100, 100).Faces[0], (0, 0, 0),
                      (1, 0, 0), angle)
        obj = meet(doc, plate, (50, 0, 0), floor, (50, 0, 0),
                   good=angle < 85)
        assert key in keys(obj)
        assert f"{angle}°" in said(obj, key)
        doc.removeObject(obj.Name)


def test_a_plain_curve_gives_a_position_only(doc):
    plate = moved(Part.makePlane(100, 50).Faces[0], (0, 1, 1))
    curve = Part.makeLine(V(0, 0, 0), V(100, 0, 0))
    obj = meet(doc, plate, (50, 1, 1), curve, None, good=False)
    assert error(obj)[0] == "meet-plain-curve"
    obj.Proxy.filled(obj, "Target")
    assert obj.Continuity == POSITION
    assert {"Continuity", "Tension", "OtherSide"} <= obj.Proxy.unused(obj)
    assert_recomputes(doc)
    assert measured(surface_of(obj), ("v", 0), curve)[0] < 0.001


def test_edges_that_cannot_be_moved(doc):
    floor = moved(Part.makePlane(100, 50).Faces[0], (0, -50, 0))
    plate = moved(Part.makePlane(100, 100).Faces[0], (0, 1, 1))
    hole = plate.cut(Part.makeCylinder(20, 20, V(50, 50, -5)))
    obj = meet(doc, hole, (50, 1, 1), floor, (50, 0, 0), good=False)
    assert error(obj)[0] == "meet-cut-surface"
    obj.Edge = obj.Edge[0], [named(obj.Edge[0].Shape, (50, 30, 1))]
    doc.recompute()
    assert error(obj)[0] == "meet-cut-edge"
    box = add(doc, Part.makeBox(10, 10, 10))
    obj.Edge = box, ["Edge1"]
    doc.recompute()
    assert error(obj)[0] == "meet-edge-inside"
    curve = add(doc, Part.makeLine(V(0, 0, 9), V(9, 0, 9)))
    obj.Edge = curve, ["Edge1"]
    doc.recompute()
    assert error(obj)[0] == "meet-edge-alone"


def test_closed_edges(doc):
    """The round edge of a cone to a cylinder, and to something open."""
    cone = Part.makeCone(30, 20, 40, V(0, 0, 2)).Faces[0]
    tube = Part.makeCylinder(31, 40, V(0, 0, -40)).Faces[0]
    obj = meet(doc, cone, (-30, 0, 2), tube, (-31, 0, 0), CURVATURE)
    edge = tube.Edges[int(named(tube, (-31, 0, 0))[4:]) - 1]
    surface = surface_of(obj)
    assert_meets(measured(surface, ("v", 0), edge, tube.Surface), 2)
    a, b, c, d = surface.bounds()
    for v in np.linspace(c, d, 7):      # it still closes, smoothly
        assert (surface.value(a, v) - surface.value(b, v)).Length < 1e-6
        turn = math.degrees(surface.normal(a, v).getAngle(
            surface.normal(b, v)))
        assert turn < 0.02
    open_target = add(doc, Part.makeLine(V(0, 0, 0), V(9, 0, 0)))
    obj.Target, obj.Continuity = [(open_target, "Edge1")], POSITION
    doc.recompute()
    assert error(obj)[0] == "meet-closed"


def test_an_edge_between_two_faces_needs_a_support(doc):
    box = Part.makeBox(100, 50, 30, V(0, -50, -30))
    plate = moved(Part.makePlane(100, 60).Faces[0], (0, 2, 1), (1, 0, 0), 4)
    obj = meet(doc, plate, (50, 2, 1), box, (50, 0, 0), good=False)
    assert error(obj)[0] == "meet-two-supports"
    top = next(k for k, f in enumerate(box.Faces, 1)
               if f.CenterOfMass.z > -1e-6)
    obj.Support = [(obj.Target[0][0], f"Face{top}")]
    assert_recomputes(doc)
    edge = box.Edges[int(named(box, (50, 0, 0))[4:]) - 1]
    assert_meets(measured(surface_of(obj), ("v", 0), edge,
                          box.Faces[top - 1].Surface), 1)


def test_a_target_that_runs_away_from_the_edge(doc):
    plate = Part.makePlane(100, 50).Faces[0]
    ahead = Part.makeLine(V(150, 0, 0), V(150, -80, 0))
    obj = meet(doc, plate, (50, 0, 0), ahead, None, POSITION, good=False)
    assert error(obj)[0] == "meet-beside"


def test_a_bezier_surface_and_its_own_edge(doc):
    """Weights and all it is changed only within the reach."""
    bent = Part.BezierSurface()
    bent.increase(3, 2)
    for i in range(1, 5):
        for j in range(1, 4):
            bent.setPole(i, j, V(30 * i, 25 * j - 24, i * j), 1 + (i * j) % 3)
    floor = moved(Part.makePlane(200, 50).Faces[0], (0, -50, 0))
    obj = meet(doc, bent.toShape(), (75, 1, 2), floor, (75, 0, 0), Reach=50)
    surface = surface_of(obj)
    edge = floor.Edges[int(named(floor, (75, 0, 0))[4:]) - 1]
    assert_meets(measured(surface, ("v", 0), edge, floor.Surface), 1)
    assert all((surface.value(u, v) - bent.value(u, v)).Length < 1e-12
               for u in (0, 0.3, 0.9) for v in (0.7, 0.9, 1))
    obj.Target = [(obj.Edge[0], obj.Edge[1][0])]
    doc.recompute()
    assert error(obj)[0] == "meet-itself"


def test_what_it_warns_of(doc):
    """Turned back over the target; joined neighbours; folded."""
    plate = moved(Part.makePlane(100, 50).Faces[0], (0, 0, 2))
    under = Part.makePlane(100, 50).Faces[0]
    obj = meet(doc, plate, (50, 0, 2), under, (50, 0, 0))
    assert "meet-over-target" in keys(obj)
    pair = plate.fuse(moved(plate, (100, 0, 0)))
    floor = moved(under, (0, -50, 0))
    obj = meet(doc, pair, (50, 0, 2), floor, (50, 0, 0))
    assert keys(obj) == ["meet-sides"] and "2 mm" in said(obj, "meet-sides")
    assert obj.Proxy.hides(obj) == ()     # the other face would go too
    beyond = moved(floor, (0, 80, 0))
    obj = meet(doc, under, (50, 0, 0), beyond, (50, 80, 0), good=False)
    assert error(obj)[0] == "meet-folds"


def test_knots_next_to_each_other_stay_of_similar_width():
    stops = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
    new = split_spans(stops, {(0.75, 1.0): 16}, 1e-4)
    width = np.diff(np.union1d(stops, new))
    assert (width[1:] / width[:-1]).min() > 0.39
    assert width[-1] == pytest.approx(1 / 64) and width[0] > 0.1
