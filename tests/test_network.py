"""Network: a surface through a grid of crossing curves. Known surfaces,
and the finished surface measured at places the fit did not use."""

import math
import random

import FreeCAD as App
import numpy as np
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_network

V = App.Vector
POSITION, TANGENT, CURVATURE = "G0 Position", "G1 Tangent", "G2 Curvature"


def spline(points, degree=3):
    curve = Part.BSplineCurve()
    if degree == 3:
        curve.interpolate([V(*p) for p in points])
    else:
        curve.approximate([V(*p) for p in points], DegMin=degree,
                          DegMax=degree, Tolerance=1e-6)
    return curve


def along(f, low=0.0, high=1.0, n=61):
    return spline([f(t) for t in np.linspace(low, high, n)])


def add(doc, shape):
    obj = doc.addObject("Part::Feature", "Curve")
    obj.Shape = shape if isinstance(shape, Part.Shape) else shape.toShape()
    return obj


def network(doc, curves, good=True, **options):
    obj = make_network(doc)
    obj.Curves = [(add(doc, c), "") for c in curves]
    for name, value in options.items():
        setattr(obj, name, value)
    if good:
        assert_recomputes(doc)
        assert len(obj.Shape.Faces) == 1 and obj.Shape.isValid()
    else:
        doc.recompute()
    return obj


def keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def error(obj):
    """The one error of a network that could not be built."""
    (issue,) = obj.Proxy.issues()
    return issue.key, str(issue)


def from_surface(obj, point):
    """How far a point is from the surface."""
    face = obj.Shape.Faces[0]
    u, v = face.Surface.parameter(V(*point))
    low_u, high_u, low_v, high_v = face.ParameterRange
    u, v = min(max(u, low_u), high_u), min(max(v, low_v), high_v)
    return min((face.Surface.value(u, v) - V(*point)).Length,
               face.distToShape(Part.Vertex(*point))[0])


def furthest(obj, curves, n=97):
    return max(from_surface(obj, tuple(c.value(t))) for c in curves
               for t in np.linspace(c.FirstParameter, c.LastParameter, n))


def on_surface(obj, n=29):
    """Points all over the surface."""
    face = obj.Shape.Faces[0]
    a, b, c, d = face.ParameterRange
    return [face.Surface.value(u, v) for u in np.linspace(a, b, n)
            for v in np.linspace(c, d, n)]


def line(a, b):
    return Part.LineSegment(V(*a), V(*b))


def saddle(x, y):
    return x, y, x * y / 50


def straight_grid(n, m, f=saddle, wide=60, deep=50):
    return [line(f(0, y), f(wide, y)) for y in np.linspace(0, deep, n)] + [
        line(f(x, 0), f(x, deep)) for x in np.linspace(0, wide, m)]


def ball(a, b, radius=50):
    return (radius * math.cos(a) * math.cos(b),
            radius * math.sin(a) * math.cos(b), radius * math.sin(b))


def ball_grid(n, radius=50):
    """Arcs of a ball, 90 by 90 degrees."""
    edge = math.pi / 4
    at = np.linspace(-edge, edge, n)
    return [Part.Arc(*(V(*ball(a, b, radius)) for a in (-edge, 0.1, edge)))
            for b in at] + [
        Part.Arc(*(V(*ball(a, b, radius)) for b in (-edge, 0.1, edge)))
        for a in at]


def wavy(x, y):
    return x, y, 6 * math.sin(x / 22) * math.cos(y / 19) + x * y / 900


def crooked(f, bend, n=4, m=4, wide=100, deep=80):
    """Curves over a wide x deep field that swing out by bend."""
    out = []
    for k, y in enumerate(np.linspace(0, deep, n)):
        out.append(along(lambda t, y=y, k=k: f(
            wide * t, y + bend * math.sin(2 * math.pi * t + 2 * k))))
    for k, x in enumerate(np.linspace(0, wide, m)):
        # the across curves reach the swung borders, and a little further
        out.append(along(lambda t, x=x, k=k: f(
            x + bend * math.sin(2 * math.pi * t + k) * (0 < k < m - 1),
            -bend - 2 + (deep + 2 * bend + 4) * t), n=121))
    return out


# -- position ---------------------------------------------------------------


@pytest.mark.parametrize("n, m", [(2, 2), (5, 3)])
def test_a_saddle_is_exact(doc, n, m):
    obj = network(doc, straight_grid(n, m))
    assert all(abs(p.z - p.x * p.y / 50) < 1e-6 for p in on_surface(obj))
    assert not obj.Proxy.issues()
    assert f"{n} along, {m} across" in obj.Proxy.finding


def test_crooked_curves_in_a_plane_stay_flat(doc):
    curves = crooked(lambda x, y: (x, y, 0.0), 4)
    obj = network(doc, curves)
    assert max(abs(p.z) for p in on_surface(obj)) < 1e-6
    assert obj.Shape.BoundBox.YMin < -3


@pytest.mark.parametrize("n, off", [(3, 0.003), (4, 0.0015)])
def test_a_ball(doc, n, off):
    obj = network(doc, ball_grid(n))
    assert max(abs(p.Length - 50) for p in on_surface(obj, 41)) < off
    assert furthest(obj, [s.Shape.Curve.trim(*s.Shape.ParameterRange)
                          for s, _ in obj.Curves]) < 0.001


def _as_rational(arc):
    """A quarter of a circle or less, as a rational spline of degree 2."""
    a, b = arc.value(arc.FirstParameter), arc.value(arc.LastParameter)
    half = (arc.LastParameter - arc.FirstParameter) / 2
    center, middle = arc.toShape().Curve.Location, (a + b) / 2
    corner = center + (middle - center) / math.cos(half) ** 2
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots([a, corner, b], [3, 3], [0, 1], False, 2,
                                   [1, math.cos(half), 1])
    return curve


def _rebuilt(curves, way):
    curves = list(curves)
    if way == "shuffled":
        random.Random(4).shuffle(curves)
    elif way == "reversed":
        for c in curves[::2]:
            c.reverse()
    elif way == "swapped":
        curves = curves[4:] + curves[:4]
    elif way == "rational":
        curves = [_as_rational(c) for c in curves]
        assert curves[0].isRational()
    elif way == "degrees":
        curves = [spline([tuple(c.value(t)) for t in np.linspace(
            c.FirstParameter, c.LastParameter, 90)], 3 + k % 5)
            for k, c in enumerate(curves)]
    elif way == "distorted":
        curves = [spline([tuple(c.value(c.FirstParameter + (
            c.LastParameter - c.FirstParameter) * t ** 1.7))
            for t in np.linspace(0, 1, 120)]) for c in curves]
    return curves


@pytest.mark.parametrize("way", ["shuffled", "reversed", "swapped",
                                 "rational", "degrees", "distorted"])
def test_how_the_curves_were_made_does_not_matter(doc, way):
    plain = network(doc, ball_grid(4))
    other = network(doc, _rebuilt(ball_grid(4), way))
    assert max(from_surface(other, tuple(p))
               for p in on_surface(plain, 15)) < 0.002


def test_no_crease_along_inner_curves(doc):
    """Curves divided differently: the slope and the bend of the surface
    do not jump where another curve crosses."""
    obj = network(doc, crooked(wavy, 4))
    unevenness = float(obj.Proxy.finding.split("crossings: ")[1].split()[0])
    assert 10 < unevenness < 20
    surface = obj.Shape.Surface
    u_knots, v_knots = surface.getUKnots(), surface.getVKnots()
    assert max(surface.getUMultiplicities()[1:-1]) == 1
    assert max(surface.getVMultiplicities()[1:-1]) == 1
    step = 1e-7
    for u in u_knots[1:-1]:
        for v in np.linspace(v_knots[0], v_knots[-1], 9):
            a, b = surface.normal(u - step, v), surface.normal(u + step, v)
            assert math.degrees(a.getAngle(b)) < 0.02
            a, b = (surface.curvature(w, v, "Mean")
                    for w in (u - step, u + step))
            assert abs(a - b) < 0.01 * max(abs(a), 1e-3)


@pytest.mark.parametrize("where, off_along, off_across", [
    ("Halfway", 0.010, 0.010), ("Stay on along", 0, 0.020),
    ("Stay on across", 0.020, 0)])
def test_gaps_are_shared_as_asked(doc, where, off_along, off_across):
    lines = [line((0, y, 0), (100, y, 0)) for y in (0, 25, 50, 80)]
    across = [line((x, 0, 0.02), (x, 80, 0.02)) for x in (0, 30, 65, 100)]
    obj = network(doc, lines + across, LargestGap=0.03, WhereMissed=where)
    assert furthest(obj, lines) == pytest.approx(off_along, abs=0.0015)
    assert furthest(obj, across) == pytest.approx(off_across, abs=0.0015)
    assert keys(obj) == ["network-gaps"]
    assert "Largest gap 0.02 mm" in obj.Proxy.finding
    assert "WhereMissed" not in obj.Proxy.unused(obj)


def test_a_gap_that_is_too_large_is_refused(doc):
    curves = straight_grid(3, 4, lambda x, y: (x, y, 0.0))
    curves[5] = along(lambda t: (40, 50 * t, 0.35 * (1 - math.cos(
        2 * math.pi * t)) / 2))     # meets the first and the last
    curves[1] = line((0, 25, 0), (60, 25, 0))
    key, text = error(network(doc, curves, good=False))
    assert key == "network-gap"
    assert "Along 2" in text and "Across 3" in text and "0.35 mm" in text
    assert "limit is 0.02 mm" in text


def test_a_curve_that_stops_short_is_named(doc):
    curves = straight_grid(4, 3, lambda x, y: (x, y, 0.0))
    curves[6] = line((60, 0, 0), (60, 45.9, 0))
    key, text = error(network(doc, curves, good=False))
    assert key == "network-short"
    assert "Across 3" in text and "4.1" in text and "Along 4" in text


def test_curves_of_one_direction_must_not_cross(doc):
    flat = [line((0, 0, 0), (60, 0, 0)), line((0, 20, 0), (60, 40, 0)),
            line((0, 40, 0), (60, 20, 0))]
    flat += [line((x, -5, 0), (x, 45, 0)) for x in (0, 20, 45, 60)]
    key, text = error(network(doc, flat, good=False))
    assert key == "network-same-way"
    assert "Along 2" in text and "Along 3" in text


def test_a_pair_must_not_cross_twice(doc):
    curves = straight_grid(3, 3, lambda x, y: (x, y, 0.0))
    curves[1] = along(lambda t: (
        60 * t + 25 * math.sin(2 * math.pi * t), 15 + 20 * t, 0))
    key, text = error(network(doc, curves, good=False))
    assert key == "network-twice" and "Along 2" in text


def test_curves_that_only_run_one_way(doc):
    lines = [line((0, y, 0), (60, y, 0)) for y in (0, 20, 40)]
    key, text = error(network(doc, lines, good=False))
    assert key == "network-one-way" and "Loft" in text


def test_a_corner_in_a_curve_is_refused(doc):
    curves = straight_grid(2, 3, lambda x, y: (x, y, 0.0))
    curves[0] = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(60, 0, 20)])
    curves[3] = line((30, 0, 5), (30, 50, 0))
    curves[4] = line((60, 0, 20), (60, 50, 0))
    key, text = error(network(doc, curves, good=False))
    assert key == "network-corner" and "20.00, 0.00, 0.00" in text


@pytest.mark.parametrize("size", [0.1, 10])
def test_size_does_not_matter(doc, size):
    """The same network at another size gives the same surface."""
    plain = network(doc, crooked(wavy, 3))
    curves = crooked(wavy, 3)
    for c in curves:
        c.scale(V(), size)
    other = network(doc, curves)
    for a, b in zip(on_surface(plain, 13), on_surface(other, 13)):
        assert (a - b / size).Length < 0.01
    assert keys(plain) == keys(other)
    assert furthest(other, curves[:4], 41) < 0.001


def test_ends_that_stick_out_are_cut_off(doc):
    flat = [line((-9, y, 0), (70, y, 0)) for y in (0, 20, 50)]
    flat += [line((x, -5, 0), (x, 70, 0)) for x in (0, 25, 60)]
    obj = network(doc, flat)
    assert obj.Shape.Area == pytest.approx(3000, rel=1e-6)


def test_a_point_makes_three_sides(doc):
    """An eighth of a ball: the curves of one direction end in its pole."""
    at = np.linspace(0, math.pi / 2, 4)
    up = [Part.Arc(*(V(*ball(a, b)) for b in (0, 0.8, math.pi / 2)))
          for a in at]
    round_ = [Part.Arc(*(V(*ball(a, b)) for a in (0, 0.8, math.pi / 2)))
              for b in np.linspace(0, math.pi / 3, 3)]
    obj = network(doc, [*up, *round_, Part.Vertex(0, 0, 50)])
    assert keys(obj) == ["network-point"]
    assert max(abs(p.Length - 50) for p in on_surface(obj)) < 0.02
    assert obj.Shape.Area == pytest.approx(math.pi * 50 ** 2 / 2, rel=1e-4)


def test_shallow_and_uneven_crossings_are_reported(doc):
    flat = [line((0, y, 0), (100, y, 0)) for y in (0, 40)]
    flat += [line((x, 0, 0), (x + 60, 40, 0)) for x in (0, 40)]
    obj = network(doc, flat)
    assert keys(obj) == ["network-shallow"]
    assert "34°" in str(obj.Proxy.issues()[0])
    flat = [line((0, 0, 0), (100, 0, 0)), line((0, 40, 0), (100, 40, 0)),
            line((0, 0, 0), (0, 40, 0)), line((70, 0, 0), (30, 40, 0)),
            line((100, 0, 0), (100, 40, 0))]
    assert keys(network(doc, flat)) == ["network-uneven"]
