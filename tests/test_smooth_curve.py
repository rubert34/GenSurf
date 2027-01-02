"""Smooth Curve: breaks taken out within the largest deviation, the rest left
as it is, and nothing claimed that was not measured. What the tool says is
measured here again, from the result alone."""

import math
import random

import numpy as np

import FreeCAD as App
import Part
import pytest

from test_found_faults import V, Tool, _put, _waves

CURVED, TANGENT, CLOSED = "G2 Curvature", "G1 Tangent", "G0 Position"
WHOLE = {"Change": "Whole curve"}


def _line(a, b):
    return Part.makeLine(V(*a), V(*b))


def _arc(a, b, c):
    return Part.Arc(V(*a), V(*b), V(*c)).toShape()


def _bent(angle, size=50.0):
    """Two lines that meet at an angle, in degrees."""
    a = math.radians(angle)
    return [_line((0, 0, 0), (size, 0, 0)), _line(
        (size, 0, 0), (size + size * math.cos(a), size * math.sin(a), 0))]


def _ring(count, radius=20.0):
    return Part.makePolygon([
        V(radius * math.cos(2 * math.pi * n / count),
          radius * math.sin(2 * math.pi * n / count), 0)
        for n in range(count + 1)]).Edges


def _smooth(doc, edges, **settings):
    shape = edges if isinstance(edges, Part.Shape) else \
        Part.makeCompound(edges)
    given = {"Curve": [_put(doc, shape, *(
        f"Edge{n + 1}" for n in range(len(shape.Edges))))]}
    out = Tool(doc, "smooth_curve", **given, **settings)
    out.source = shape
    return out


def _sides(edge, backwards):
    """(place, direction, curvature vector) at the start and the end."""
    first, last = edge.ParameterRange
    inside = 1e-9 * (last - first)
    found = []
    for t, near in ((first, first + inside), (last, last - inside)):
        d1, d2 = (np.array(d(near)) for d in (
            edge.derivative1At, edge.derivative2At))
        way = d1 / np.linalg.norm(d1)
        found.append((np.array(edge.valueAt(t)), -way if backwards else way,
                      (d2 - way * (d2 @ way)) / (d1 @ d1)))
    return found[::-1] if backwards else found


def _breaks(shape):
    """(gap, angle, difference of the curvature) at each joint."""
    out = []
    for wire in shape.Wires:
        sides = []
        for edge in wire.OrderedEdges:
            sides.append(_sides(edge, edge.Orientation == "Reversed"))
        if not wire.isClosed():
            pairs = zip(sides, sides[1:])
        else:
            pairs = zip(sides, sides[1:] + sides[:1])
        for (_s, (p, t, c)), ((q, u, d), _e) in pairs:
            out.append((np.linalg.norm(p - q), math.degrees(math.atan2(
                np.linalg.norm(np.cross(t, u)), t @ u)),
                np.linalg.norm(c - d)))
    return np.array(out).reshape(-1, 3)


def _apart(one, other, count=200):
    return max(b.distToShape(Part.Vertex(p))[0]
               for a, b in ((one, other), (other, one))
               for edge in a.Edges
               for p in edge.discretize(max(5, count // len(a.Edges))))


def _kinds(shape):
    return [type(edge.Curve).__name__ for edge in shape.Edges]


def _is_within(out, limit=0.01):
    """The deviation told is the one there is, and allowed."""
    told = out.obj.MeasuredDeviation
    assert told <= limit * (1 + 1e-6)
    assert _apart(out.shape, out.source) == pytest.approx(told, rel=0.05)


# -- around breaks -----------------------------------------------------------

@pytest.mark.parametrize("continuity", (CURVED, TANGENT))
def test_a_slight_angle_goes_and_the_lines_stay_lines(doc, continuity):
    out = _smooth(doc, _bent(2), Continuity=continuity)
    assert not out.keys
    assert _kinds(out.shape) == ["Line", "BSplineCurve", "Line"]
    found = _breaks(out.shape)
    assert found[:, 0].max() < 1e-7 and found[:, 1].max() < 1e-4
    assert found[:, 2].max() < 1e-6
    _is_within(out)
    assert out.near(0, 0, 0) < 1e-12
    assert "1 angle" in out.finding


def test_the_place_of_the_largest_deviation_is_marked(doc):
    out = _smooth(doc, _bent(2))
    place = [p for p, _text, what in out.obj.Proxy.marks if what == "off"]
    assert len(place) == 1
    far = max(s.distToShape(Part.Vertex(place[0]))[0]
              for s in (out.shape, out.source))
    assert far == pytest.approx(out.obj.MeasuredDeviation, rel=1e-3)


def test_a_sharper_corner_stays_and_is_named(doc):
    out = _smooth(doc, _bent(30))
    assert _kinds(out.shape) == ["Line", "Line"]
    assert "1 corner" in out.finding and "30°" in out.finding
    assert not out.keys
    out.obj.AnglesUpTo = 31
    out.obj.LargestDeviation = "0.5 mm"
    doc.recompute()
    assert _kinds(out.obj.Shape) == ["Line", "BSplineCurve", "Line"]


def test_a_jump_of_the_curvature_goes_up_to_the_share_given(doc):
    edges = [_line((0, 0, 0), (50, 0, 0)),
             _arc((50, 0, 0), (57.0710678118655, 2.92893218813452, 0),
                  (60, 10, 0))]
    out = _smooth(doc, edges)
    assert _kinds(out.shape) == ["Line", "BSplineCurve", "Circle"]
    assert _breaks(out.shape)[:, 2].max() < 1e-6
    _is_within(out)
    out.obj.JumpsUpTo = 50      # from a line to an arc it is 100 %
    doc.recompute()
    assert _kinds(out.obj.Shape) == ["Line", "Circle"]
    out.obj.JumpsUpTo, out.obj.Continuity = 100, TANGENT
    doc.recompute()
    assert _kinds(out.obj.Shape) == ["Line", "Circle"]
    assert "Nothing to take out" in out.obj.Proxy.finding


@pytest.mark.parametrize("second, kinds", (
    (((50, .012, 0), (90, .012, 0)), ["Line", "BSplineCurve", "Line"]),
    (((50.015, 0, 0), (90, 0, 0)), ["Line", "Line"]),
    (((50.005, .003, 0), (50, 40, 0)), ["Line", "Line"])),
    ids=("beside", "in line", "at a corner"))
def test_a_gap_closes(doc, second, kinds):
    out = _smooth(doc, [_line((0, 0, 0), (50, 0, 0)), _line(*second)])
    assert not out.keys
    assert len(out.shape.Wires) == 1 and _kinds(out.shape) == kinds
    assert _breaks(out.shape)[:, 0].max() < 1e-7
    assert "1 gap" in out.finding
    assert 0.0 < out.obj.MeasuredDeviation <= 0.01


def test_position_only_closes_gaps(doc):
    edges = _bent(2)
    edges[1].translate(V(0, .01, 0))
    out = _smooth(doc, edges, Continuity=CLOSED)
    assert len(out.shape.Wires) == 1
    assert _breaks(out.shape)[:, 1].max() == pytest.approx(2, abs=1e-3)


def test_a_sliver_between_two_lines_goes(doc):
    edges = [_line((0, 0, 0), (50, 0, 0)), _line((50, 0, 0), (50.01, .008, 0)),
             _line((50.01, .008, 0), (90, .008, 0))]
    out = _smooth(doc, edges)
    assert _kinds(out.shape) == ["Line", "BSplineCurve", "Line"]
    assert not out.keys
    _is_within(out)


def test_what_is_smooth_stays_as_it_is(doc):
    plate = Part.makePlane(40, 20)
    outline = plate.makeOffset2D(4).OuterWire
    out = _smooth(doc, outline, Continuity=TANGENT)
    assert sorted(_kinds(out.shape)) == ["Circle"] * 4 + ["Line"] * 4
    assert out.shape.isClosed() and out.obj.MeasuredDeviation == 0
    assert out.shape.Length == pytest.approx(outline.Length, rel=1e-12)
    out = _smooth(doc, [Part.makeCircle(5)], **WHOLE)
    assert _kinds(out.shape) == ["Circle"] and out.shape.isClosed()


def test_a_break_inside_a_spline_is_found(doc):
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        [V(0, 0, 0), V(20, 0, 0), V(40, 1, 0), V(60, 1, 0)],
        [2, 1, 1, 2], [0, 1, 2, 3], False, 1)
    out = _smooth(doc, [curve.toShape()])
    assert "2 angles" in out.finding and not out.keys
    assert len(out.shape.Edges) == 5
    assert _breaks(out.shape)[:, 1].max() < 1e-4


# -- too little room ---------------------------------------------------------

@pytest.mark.parametrize("gap", (.05, .09))
def test_the_deviation_it_takes_is_told_and_is_enough(doc, gap):
    out = _smooth(doc, [_line((0, 0, 0), (50, 0, 0)),
                        _line((50, gap, 0), (90, gap, 0))])
    assert out.keys == ["deviation-too-small"]
    assert len(out.shape.Wires) == 2
    text = [i.message for i in out.obj.Proxy.issues()][0]
    enough = float(text.split(" mm is enough")[0].split()[-1])
    assert gap / 2 <= enough < 0.6 * gap
    out.obj.LargestDeviation = enough
    doc.recompute()
    assert not out.obj.Proxy.issues() and len(out.obj.Shape.Wires) == 1


def test_a_whole_curve_that_cannot_be_says_what_it_takes(doc):
    edges = [_line((0, 0, 0), (50, 0, 0)), _line((50, .05, 0), (90, .05, 0))]
    out = _smooth(doc, edges, **WHOLE)
    assert out.keys
    assert all("mm is enough" in i.message for i in out.obj.Proxy.issues())


def test_no_deviation_is_refused(doc):
    assert _smooth(doc, _bent(2), LargestDeviation=0).keys == ["no-deviation"]


# -- what is to stay ---------------------------------------------------------

def test_a_kept_edge_and_a_kept_point_do_not_change(doc):
    edges = _bent(2)
    out = _smooth(doc, edges, Keep=[_put(doc, edges[0], "Edge1")])
    assert _kinds(out.shape) == ["Line", "BSplineCurve", "Line"]
    for share in (0.0, 0.5, 1.0):
        assert out.near(50 * share, 0, 0) < 1e-9
    assert out.obj.MeasuredDeviation <= 0.01
    out = _smooth(doc, edges, Keep=[
        _put(doc, Part.Vertex(V(50, 0, 0)), "Vertex1")])
    assert _kinds(out.shape) == ["Line", "Line"]
    assert "Kept as asked" in out.finding


def test_what_is_kept_has_to_be_on_the_curve(doc):
    out = _smooth(doc, _bent(2), Keep=[
        _put(doc, Part.Vertex(V(50, 1, 0)), "Vertex1")])
    assert out.keys == ["keep-not-on-curve"]


@pytest.mark.parametrize("change", ("Around breaks", "Whole curve"))
def test_the_result_stays_on_the_surface(doc, change):
    pipe = Part.makeCylinder(20, 60).Faces[0]

    def on(u, v):
        return V(20 * math.cos(u), 20 * math.sin(u), v)
    spots = ((.5, 10), (1.2, 12), (1.9, 15))
    edges = []
    for (u, v), (w, x) in zip(spots, spots[1:]):
        curve = Part.BSplineCurve()
        curve.interpolate([on(u + (w - u) * n / 40, v + (x - v) * n / 40)
                           for n in range(41)])
        edges.append(curve.toShape())
    out = _smooth(doc, edges, Support=_put(doc, pipe, "Face1"),
                  Change=change)
    assert not out.keys
    assert max(pipe.distToShape(Part.Vertex(p))[0]
               for e in out.shape.Edges for p in e.discretize(60)) < 1e-5
    assert _breaks(out.shape)[:, 1].max(initial=0.0) < 1e-3
    _is_within(out)


def test_a_curve_beside_its_surface_is_refused(doc):
    out = _smooth(doc, _bent(2), Support=_put(doc, _waves(), "Face1"))
    assert out.keys == ["curve-off-support"]


# -- the whole curve ---------------------------------------------------------

def test_a_ring_of_lines_becomes_one_closed_curve(doc):
    out = _smooth(doc, _ring(100), **WHOLE)
    assert not out.keys
    assert len(out.shape.Edges) == 1 and out.shape.isClosed()
    gap, angle, jump = _breaks(out.shape)[0]
    assert gap < 1e-7 and angle < 1e-4 and jump < 1e-6
    _is_within(out)


def _bends(edge):
    first, last = edge.ParameterRange
    return [edge.curvatureAt(first + (last - first) * n / 300)
            for n in range(301)]


@pytest.mark.parametrize("limit", (.0055, .01, .1))
def test_the_ring_is_round_and_no_further_off_than_it_has_to_be(doc, limit):
    out = _smooth(doc, _ring(100), LargestDeviation=limit, **WHOLE)
    bends = _bends(out.shape.Edges[0])
    assert max(bends) - min(bends) < 0.02 * 0.05
    assert out.obj.MeasuredDeviation < .02      # the lines are .0099 off


def test_more_deviation_makes_it_smoother(doc):
    rng = random.Random(2)
    points = [V(n, 5 * math.sin(n / 8) + rng.gauss(0, .004), 0)
              for n in range(60)]
    steps = []
    for limit in (.01, .05):
        out = _smooth(doc, Part.makePolygon(points), AnglesUpTo=10,
                      LargestDeviation=limit, **WHOLE)
        assert len(out.shape.Edges) == 1
        steps.append(np.square(np.diff(_bends(out.shape.Edges[0]))).sum())
    assert steps[1] < steps[0], steps


def test_noise_goes_and_corners_stay(doc):
    rng = random.Random(4)
    side = [V(n, rng.gauss(0, .003), 0) for n in range(41)]
    other = [V(40 + rng.gauss(0, .003), n, 0) for n in range(1, 31)]
    out = _smooth(doc, Part.makePolygon(side + other), **WHOLE)
    assert len(out.shape.Edges) == 2 and not out.keys
    assert "1 corner" in out.finding
    assert out.near(40, side[-1].y, 0) < 1e-7
    _is_within(out)


@pytest.mark.parametrize("keeps, bend", ((CLOSED, None), (CURVED, 0.05)))
def test_the_ends_keep_what_was_asked(doc, keeps, bend):
    arc = _arc((20, 0, 0), (14.142135623731, 14.142135623731, 0), (0, 20, 0))
    points = arc.discretize(9)
    edges = [_arc(points[0], arc.valueAt(arc.FirstParameter + (
        arc.LastParameter - arc.FirstParameter) / 16), points[1])]
    edges += Part.makePolygon(points[1:]).Edges
    out = _smooth(doc, edges, LargestDeviation=.5, AnglesUpTo=15,
                  StartKeeps=keeps, EndKeeps=CLOSED, **WHOLE)
    assert len(out.shape.Edges) == 1
    assert out.near(20, 0, 0) < 1e-9 and out.near(0, 20, 0) < 1e-9
    _place, way, curved = _sides(out.shape.Edges[0], False)[0]
    if bend:
        assert abs(way[1]) == pytest.approx(1, abs=1e-9)
        assert np.linalg.norm(curved) == pytest.approx(bend, rel=1e-4)


# -- picks, sizes, doing it again --------------------------------------------

def test_separate_curves_and_branches(doc):
    far = _line((0, 50, 0), (50, 50, 0))
    out = _smooth(doc, [*_bent(2), far])
    assert len(out.shape.Wires) == 2 and "2 separate curves" in out.finding
    out = _smooth(doc, [*_bent(2), _line((50, 0, 0), (50, -20, 0))])
    assert out.keys == ["curve-branches"]


@pytest.mark.parametrize("size", (.02, 1, 400))
@pytest.mark.parametrize("change", ("Around breaks", "Whole curve"))
def test_any_size_any_order_twice(doc, size, change):
    edges = _bent(3, 50 * size)
    edges = [e.copy() for e in reversed(edges)]
    out = _smooth(doc, edges, LargestDeviation=.01 * size, Change=change,
                  GapsUpTo=.1 * size)
    assert not out.keys
    _is_within(out, .01 * size)
    length = out.shape.Length
    out.obj.touch()
    doc.recompute()
    assert out.obj.Shape.Length == pytest.approx(length, rel=1e-13)


def test_a_moved_curve_is_smoothed_where_it_is(doc):
    obj, _subs = _put(doc, Part.makeCompound(_bent(2)))
    obj.Placement = App.Placement(V(5, 6, 7), App.Rotation(V(1, 2, 3), 40))
    out = Tool(doc, "smooth_curve", Curve=[(obj, "")])
    assert not out.keys
    assert _apart(out.shape, obj.Shape) <= 0.0101


def test_only_options_that_do_something_are_shown(doc):
    out = _smooth(doc, _bent(2))
    hidden = out.obj.Proxy.unused
    assert hidden(out.obj) == {"StartKeeps", "EndKeeps"}
    out.obj.Continuity = CLOSED
    assert {"AnglesUpTo", "JumpsUpTo"} <= hidden(out.obj)
    out.obj.Change = "Whole curve"
    assert hidden(out.obj) == {"Continuity", "JumpsUpTo"}
    ring = _smooth(doc, _ring(40), LargestDeviation=.1, AnglesUpTo=10,
                   **WHOLE)
    assert {"StartKeeps", "EndKeeps"} <= ring.obj.Proxy.unused(ring.obj)
