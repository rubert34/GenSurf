"""Offset Curve on Surface and Offset Curve 3D: every place of the result at
the distance asked for, whole where it can be, and a word where it cannot."""

import math
import random

import numpy as np

import FreeCAD as App
import Part
import pytest

from test_found_faults import V, Tool, _curve, _put

L_SHAPE = ((0, 0, 0), (20, 0, 0), (20, 20, 0))
SQUARE = ((0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0), (0, 0, 0))


def _lines(*points):
    return Part.makePolygon([V(*p) for p in points])


def _on_surface(doc, curve, support=None, point=None, **settings):
    settings["Curve"] = _put(doc, curve)
    if support is not None:
        settings["Support"] = _put(doc, support)
    if point is not None:
        settings["Point"] = _put(doc, Part.Vertex(V(*point)), "Vertex1")
    return Tool(doc, "offset_curve_on_surface", **settings)


def _far(shape, source, count=30):
    """(nearest, furthest) of the places of a shape from its source."""
    found = [source.distToShape(Part.Vertex(p))[0]
             for edge in shape.Edges for p in edge.discretize(count)]
    return min(found), max(found)


def _off(shape, support, count=30):
    return max(support.distToShape(Part.Vertex(p))[0]
               for edge in shape.Edges for p in edge.discretize(count))


def _box_top(rounded="top"):
    """A box whose edges are rounded, without its bottom: the top face's
    outline, and the faces."""
    box = Part.makeBox(20, 20, 10)
    edges = [e for e in box.Edges if e.BoundBox.ZMin > 9.9] \
        if rounded == "top" else \
        [e for e in box.Edges if e.BoundBox.ZMax > 9.9]
    faces = [f for f in box.makeFillet(3, edges).Faces
             if f.BoundBox.ZMax > 1]
    top = max(faces, key=lambda f: f.BoundBox.ZMin)
    return Part.Wire(Part.sortEdges(top.Edges)[0]), Part.Shell(faces)


# -- on a plane ---------------------------------------------------------------

@pytest.mark.parametrize("other, length", ((False, 46), (True, 34)))
def test_a_sharp_corner_goes_on_or_is_cut(doc, other, length):
    out = _on_surface(doc, _lines(*L_SHAPE), Distance=3, ReverseDirection=other)
    assert out.shape.Length == pytest.approx(length, abs=1e-9)
    assert len(out.shape.Edges) == 2    # each side is one line
    assert _far(out.shape, _lines(*L_SHAPE))[0] == pytest.approx(3, abs=1e-9)
    assert not out.keys


@pytest.mark.parametrize("points", (SQUARE, SQUARE[::-1]))
def test_a_closed_curve_grows_whichever_way_it_was_drawn(doc, points):
    out = _on_surface(doc, _lines(*points), Distance=3)
    assert out.shape.isClosed() and len(out.shape.Edges) == 4
    assert out.shape.Length == pytest.approx(104, abs=1e-9)
    out = _on_surface(doc, _lines(*points), Distance=3, CornerType="Round")
    assert out.shape.isClosed()
    assert _far(out.shape, _lines(*points)) == pytest.approx((3, 3), abs=1e-9)
    assert sum(isinstance(e.Curve, Part.Circle) for e in out.shape.Edges) == 4
    out = _on_surface(doc, _lines(*points), Distance=3, ReverseDirection=True)
    assert out.shape.Length == pytest.approx(56, abs=1e-9)


def test_a_notch_narrower_than_twice_the_distance_closes(doc):
    outline = _lines((0, 0, 0), (30, 0, 0), (30, 20, 0), (18, 20, 0),
                     (18, 18, 0), (12, 18, 0), (12, 20, 0), (0, 20, 0),
                     (0, 0, 0))
    out = _on_surface(doc, outline, Distance=4)
    assert len(out.shape.Wires) == 1 and out.shape.isClosed()
    assert out.shape.Length == pytest.approx(2 * (38 + 28), abs=1e-9)
    assert "Left out" in out.finding


@pytest.mark.parametrize("distance, count", ((3, 1), (-3, 1), (8, 1),
                                             (20, 1)))
def test_what_would_come_too_close_is_left_out(doc, distance, count):
    wave = _curve((0, 0, 0), (5, 4, 0), (10, 0, 0), (15, -4, 0), (20, 0, 0))
    out = _on_surface(doc, wave, Distance=distance)
    assert len(out.shape.Wires) == count
    assert _far(out.shape, wave) == pytest.approx((abs(distance),) * 2,
                                                  abs=2e-5)


@pytest.mark.parametrize("distance, count", ((5, 1), (-5, 2), (7, 1), (-7, 1),
                                             (1, 1)))
def test_an_open_curve_that_comes_back_to_itself(doc, distance, count):
    """Beside a bare end, or the other side of the curve, the result stops
    although it crosses nothing there."""
    hook = _lines((0, 0, 0), (20, 0, 0), (20, 10, 0), (8, 10, 0), (8, 6, 0))
    out = _on_surface(doc, hook, Distance=distance, CornerType="Round")
    assert len(out.shape.Wires) == count
    assert _far(out.shape, hook) == pytest.approx((abs(distance),) * 2,
                                                  abs=2e-5)


@pytest.mark.parametrize("curve", (_lines(*SQUARE), Part.makeCircle(10)))
def test_further_in_than_there_is_room_is_refused(doc, curve):
    out = _on_surface(doc, curve, Distance=12, ReverseDirection=True)
    assert out.keys == ["offset-too-far"] and out.shape.isNull()


def test_several_at_once(doc):
    out = _on_surface(doc, _lines(*L_SHAPE), Distance=2, Copies=3,
                      BothSides=True)
    assert len(out.shape.Wires) == 6 and not out.keys
    lengths = sorted(w.Length for w in out.shape.Wires)
    assert lengths == pytest.approx([28, 32, 36, 44, 48, 52], abs=1e-9)
    out = _on_surface(doc, _lines(*SQUARE), Distance=3, Copies=5,
                      ReverseDirection=True)
    assert len(out.shape.Wires) == 3 and out.keys == ["offsets-missing"]


# -- through a point ----------------------------------------------------------

@pytest.mark.parametrize("points", (L_SHAPE, L_SHAPE[::-1]))
@pytest.mark.parametrize("place", ((10, 4, 0), (10, -4, 0), (25, -5, 0)))
def test_through_a_point_on_either_side(doc, points, place):
    out = _on_surface(doc, _lines(*points), point=place)
    assert out.near(*place) < 1e-6 and len(out.shape.Wires) == 1
    assert not out.keys


@pytest.mark.parametrize("arc", (False, True))
def test_through_a_point_beside_a_circle(doc, arc):
    circle = Part.makeCircle(10, V(), V(0, 0, 1), 0, 90 if arc else 360)
    for edge in (circle, circle.reversed()):
        for radius in (6, 14):
            place = (radius * math.cos(0.7), radius * math.sin(0.7), 0)
            out = _on_surface(doc, edge, point=place)
            assert out.near(*place) < 1e-6
            assert out.shape.Edges[0].Curve.Radius == pytest.approx(radius)


def test_a_point_that_cannot_be_used_is_named(doc):
    out = _on_surface(doc, _lines(*L_SHAPE), point=(10, 0, 0))
    assert out.keys == ["point-on-curve"]
    out = _on_surface(doc, _lines(*L_SHAPE), point=(-5, 3, 0))
    assert out.keys == ["point-past-the-end"]
    out = _on_surface(doc, _lines(*L_SHAPE), Part.makePlane(40, 40),
                      (10, 4, 3))
    assert "3 mm off the plane" in out.finding


# -- a distance that changes --------------------------------------------------

@pytest.mark.parametrize("change, middle", (("Linear", 3), ("Smooth", 3)))
def test_the_distance_changes_along_the_curve(doc, change, middle):
    out = _on_surface(doc, _lines((0, 0, 0), (20, 0, 0)), Distance=2,
                      DistanceChange=change, EndDistance=4)
    for x, far in ((0, 2), (10, middle), (20, 4)):
        assert out.near(x, -far, 0) < 1e-5
    flat = abs(out.shape.Edges[0].tangentAt(
        out.shape.Edges[0].FirstParameter).y)
    assert flat == pytest.approx(0 if change == "Smooth" else 0.0995, abs=1e-3)


@pytest.mark.parametrize("ends", ((3, 5), (5, 3), (0, 4)))
def test_the_distance_changes_round_a_corner(doc, ends):
    for other in (False, True):
        for corners in ("Sharp", "Round"):
            out = _on_surface(doc, _lines(*L_SHAPE), Distance=ends[0],
                              DistanceChange="Linear", EndDistance=ends[1],
                              CornerType=corners, ReverseDirection=other)
            assert len(out.shape.Wires) == 1 and not out.keys
            places = [v.Point for v in out.shape.Vertexes]
            for end, far in zip((V(0, 0, 0), V(20, 20, 0)), ends):
                assert min((p - end).Length for p in places) == \
                    pytest.approx(far, abs=1e-6)


def test_a_closed_curve_needs_one_distance(doc):
    out = _on_surface(doc, _lines(*SQUARE), Distance=1,
                      DistanceChange="Linear", EndDistance=4)
    assert out.keys == ["closed-curve-changes"]


# -- on faces -----------------------------------------------------------------

@pytest.mark.parametrize("mode", ("Euclidean", "Geodesic"))
@pytest.mark.parametrize("corners", ("Sharp", "Round"))
@pytest.mark.parametrize("distance", (1, 8))
@pytest.mark.parametrize("rounded", ("top", "all"))
def test_over_rounded_edges(doc, mode, corners, distance, rounded):
    outline, faces = _box_top(rounded)
    out = _on_surface(doc, outline, faces, Distance=distance,
                      DistanceMode=mode, CornerType=corners,
                      ReverseDirection=True)    # outwards, over the edges
    assert not out.keys and len(out.shape.Wires) == 1
    assert out.shape.isClosed() and out.shape.isValid()
    assert _off(out.shape, faces) < 2e-5
    near, far = _far(out.shape, outline)
    if mode == "Euclidean" and corners == "Round":
        assert (near, far) == pytest.approx((distance,) * 2, abs=1e-4)
    elif distance == 8:     # half way down the sides
        arc = 3 * math.pi / 2
        down = 3 + 8 - arc if mode == "Geodesic" else \
            math.sqrt(64 - 9)
        assert out.near(10, 0, 10 - down) < 1e-4


@pytest.mark.parametrize("mode", ("Euclidean", "Geodesic"))
def test_on_a_ball(doc, mode):
    ball = Part.makeSphere(10).Faces[0]
    source = Part.makeCircle(3, V(0, 0, math.sqrt(91)))
    out = _on_surface(doc, source, ball, Distance=5, DistanceMode=mode)
    assert out.shape.isClosed() and _off(out.shape, ball) < 2e-5
    angle = 5 / 10 if mode == "Geodesic" else 2 * math.asin(5 / 20)
    radius = 10 * math.sin(math.asin(0.3) + angle)
    assert out.shape.Length == pytest.approx(2 * math.pi * radius, abs=1e-3)
    out = _on_surface(doc, source, ball, Distance=5, DistanceMode=mode,
                      ReverseDirection=True)
    assert out.keys == ["offset-too-far"]   # over the pole and beyond


def test_up_to_the_border(doc):
    line = Part.makeLine(V(5, 10, 0), V(15, 10, 0))
    out = _on_surface(doc, line, Part.makePlane(20, 20), Distance=4,
                      ToBorder=True)
    assert out.shape.Length == pytest.approx(20, abs=1e-5)
    outline, faces = _box_top()
    line = Part.makeLine(V(5, 10, 10), V(15, 10, 10))
    out = _on_surface(doc, line, faces, Distance=4, ToBorder=True)
    assert out.shape.BoundBox.ZMin == pytest.approx(0, abs=1e-5)
    assert out.shape.Length == pytest.approx(14 + 3 * math.pi + 14, abs=1e-3)
    tube = Part.makeCylinder(10, 20).Faces[0]
    ring = Part.makeCircle(10, V(0, 0, 5), V(0, 0, 1), 0, 90)
    out = _on_surface(doc, ring, tube, Distance=4, ToBorder=True)
    assert "no border" in out.finding


def test_the_panel_starts_on_the_side_that_is_there(doc):
    tube = Part.makeCylinder(10, 20)
    for height, other in ((0, True), (20, False)):
        ring = Part.makeCircle(10, V(0, 0, height))
        out = _on_surface(doc, ring, tube.Faces[0], Distance=5)
        out.obj.Proxy.filled(out.obj, "Support")
        doc.recompute()
        box = out.obj.Shape.BoundBox
        assert box.ZMin == pytest.approx(5 if other else 15, abs=1e-5)


def test_objects_of_the_first_version_keep_their_result(doc):
    obj = Tool(doc, "offset_curve_on_surface").obj
    obj.GenSurfAlgo = 1
    obj.Curve, obj.Distance = _put(doc, _lines(*L_SHAPE)), 3
    doc.recompute()
    assert obj.Shape.Length == pytest.approx(46, abs=1e-6)
    assert {"Copies", "ToBorder", "DistanceChange"} <= obj.Proxy.unused(obj)


# -- seen along a direction ---------------------------------------------------

def _seen(doc, curve, offset, way=(0, 0, 1), **settings):
    return Tool(doc, "offset_curve_3d", Curve=_put(doc, curve),
                Direction=V(*way), Offset=offset, **settings)


def test_corners_seen_along_a_direction(doc):
    out = _seen(doc, _lines(*L_SHAPE), 3)
    assert out.shape.Length == pytest.approx(34, abs=1e-9)
    out = _seen(doc, _lines(*L_SHAPE), -3)
    assert out.shape.Length == pytest.approx(46, abs=1e-9)
    out = _seen(doc, _lines(*SQUARE), -3, CornerType="Round")
    assert out.shape.isClosed()
    assert out.shape.Length == pytest.approx(80 + 6 * math.pi, abs=1e-9)
    assert _seen(doc, Part.makeCircle(10), 12).keys == ["offset-too-far"]


def test_heights_stay_as_they_are(doc):
    rising = _curve((0, 0, 0), (10, 3, 4), (20, 0, 9), (30, -3, 6))
    out = _seen(doc, rising, 2)
    drop = App.Matrix()
    drop.scale(1, 1, 0)
    flat = [s.transformGeometry(drop) for s in (rising, out.shape)]
    assert _far(flat[1], flat[0]) == pytest.approx((2, 2), abs=2e-5)
    edge = out.shape.Edges[0]
    for share in (0.0, 0.3, 0.7, 1.0):
        x = edge.FirstParameter + share * (edge.LastParameter
                                           - edge.FirstParameter)
        place = edge.valueAt(x)
        foot = flat[0].distToShape(Part.Vertex(V(place.x, place.y, 0)))[1]
        over = Part.makeLine(foot[0][0] - V(0, 0, 50),
                             foot[0][0] + V(0, 0, 50))
        high = rising.distToShape(over)[1][0][0].z
        assert place.z == pytest.approx(high, abs=1e-4)


def test_the_ends_of_two_cut_sides_meet_half_way_up(doc):
    steps = _lines((0, 0, 0), (20, 0, 0), (20, 20, 10))
    out = _seen(doc, steps, 3)
    assert len(out.shape.Wires) == 1 and out.shape.isValid()
    corner = out.shape.Edges[0].Vertexes[-1].Point
    assert (corner.x, corner.y) == pytest.approx((17, 3), abs=1e-6)
    assert 0 < corner.z < 1.5


# -- curves that pass over themselves, seen along the direction --------------

@pytest.mark.parametrize("other, radius", ((False, 3), (True, 7)))
def test_a_coil_stays_a_coil(doc, other, radius):
    coil = Part.Wire(Part.makeHelix(4, 20, 5).Edges)
    out = _seen(doc, coil, 2, ReverseDirection=other)
    assert not out.keys and len(out.shape.Wires) == 1
    places = [p for e in out.shape.Edges for p in e.discretize(200)]
    assert max(abs(math.hypot(p.x, p.y) - radius) for p in places) < 1e-3
    assert (min(p.z for p in places), max(p.z for p in places)) == \
        pytest.approx((0, 20), abs=1e-3)


def test_what_passes_over_is_not_cut(doc):
    loop = _lines((0, 0, 0), (20, 0, 0), (20, 20, 8), (10, 20, 8),
                  (10, -10, 8))
    out = _seen(doc, loop, 1)
    assert not out.keys and len(out.shape.Wires) == 1
    assert len(out.shape.Edges) == 4
    assert max(v.Z for v in out.shape.Vertexes) == pytest.approx(8)


def test_a_closed_curve_that_stays_open_is_reported(doc):
    steep = _lines((0, 0, 0), (12, 0, 0), (12.5, 0.4, 16), (0, 11, 15),
                   (0, 0, 0))
    out = _seen(doc, steep, 1)
    assert all(w.isClosed() for w in out.shape.Wires) or \
        "offset-open" in out.keys


# -- curves of all sorts ------------------------------------------------------

def _near(places, rows):
    """How far places are from a curve given as many places in a row: the
    kernel's own distance to a spline is not always right."""
    steps = np.diff(rows, axis=0)
    size = np.maximum((steps * steps).sum(1), 1e-300)
    out = []
    for place in places:
        share = np.clip(((place - rows[:-1]) * steps).sum(1) / size, 0, 1)
        out.append(np.linalg.norm(rows[:-1] + share[:, None] * steps - place,
                                  axis=1).min())
    return np.array(out)


def _rows(shape, count):
    return [np.array([tuple(p) for p in e.discretize(count)])
            for e in shape.Edges]


def _any_curve(chance, size):
    def place():
        return V(size * chance.uniform(-1, 1),
                 size * chance.uniform(-1, 1), 0)
    kind = chance.choice(("lines", "spline", "closed", "arcs"))
    if kind == "lines":
        return Part.makePolygon([place() for _ in range(4)])
    if kind == "arcs":
        a, b, c, d, e = (place() for _ in range(5))
        return Part.Wire([Part.Arc(a, b, c).toShape(),
                          Part.Arc(c, d, e).toShape()])
    curve, places = Part.BSplineCurve(), [place() for _ in range(5)]
    if kind == "closed":
        places = [V(math.cos(a), math.sin(a), 0)
                  * (size * chance.uniform(0.4, 1))
                  for a in np.linspace(0, 2 * math.pi, 8)[:-1]]
    curve.interpolate(places, PeriodicFlag=kind == "closed")
    return Part.Wire([curve.toShape()])


@pytest.mark.parametrize("seed", range(6))
def test_curves_of_all_sorts_on_a_plane(doc, seed):
    chance = random.Random(seed)
    for _ in range(8):
        curve = _any_curve(chance, 20)
        distance = chance.choice((-8, -2, 0.5, 3))
        rounded = chance.random() < 0.5
        out = _on_surface(doc, curve, Part.makePlane(200, 200, V(-100, -100)),
                          Distance=distance,
                          CornerType="Round" if rounded else "Sharp")
        keys = set(out.keys)
        assert keys <= {"offset-too-far"}
        if keys:
            continue
        rows = _rows(curve, 6000)
        places = np.concatenate(_rows(out.shape, 15))
        far = np.min([_near(places, row) for row in rows], axis=0)
        assert far.min() > abs(distance) * 0.998
        if rounded:
            assert far.max() < abs(distance) * 1.002


@pytest.mark.parametrize("seed", range(4))
def test_curves_of_all_sorts_on_a_tube_and_a_wavy_face(doc, seed):
    chance = random.Random(seed)
    waves = Part.BSplineSurface()
    waves.interpolate([[V(5 * i - 15, 5 * j - 15,
                          2 * math.sin(i) * math.cos(j)) for j in range(7)]
                       for i in range(7)])
    for face in (Part.makeCylinder(10, 30).Faces[0], waves.toShape().Faces[0]):
        (a, b), (c, d) = face.ParameterRange[:2], face.ParameterRange[2:]
        flat = Part.Geom2d.BSplineCurve2d()
        flat.interpolate([App.Base.Vector2d(
            a + (b - a) * chance.uniform(0.2, 0.8),
            c + (d - c) * chance.uniform(0.2, 0.8)) for _ in range(4)])
        curve = Part.Wire([flat.toShape(face.Surface)])
        distance = chance.choice((-2, 1, 3))
        out = _on_surface(doc, curve, face, Distance=distance,
                          CornerType="Round")
        keys = set(out.keys)
        assert keys <= {"offset-too-far", "offset-beside-support"}
        if keys:
            continue
        places = np.concatenate(_rows(out.shape, 15))
        far = _near(places, _rows(curve, 6000)[0])
        assert far.min() > abs(distance) * 0.998
        assert far.max() < abs(distance) * 1.002
        assert _off(out.shape, face, 15) < 1e-4
