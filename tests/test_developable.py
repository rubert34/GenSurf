"""Developable Surface and its Flat Shape: exact panels where one exists,
measured on the shapes themselves, and honest words where none does."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf.features.base import GenSurfError
from freecad.GenSurf.features.developable_engine import SPREAD, STOP, panel
from freecad.GenSurf.features.flat_shape import Unrolled

V = App.Vector
SHEER = [(0, 0, 900), (1000, 560, 760), (2000, 850, 670), (3000, 930, 640),
         (4000, 860, 660), (4800, 740, 700)]
CHINE = [(250, 0, 250), (1000, 300, 170), (2000, 560, 110),
         (3000, 650, 95), (4000, 610, 110), (4750, 530, 140)]
KEEL = [(250, 0, 250), (1000, 0, 60), (2000, 0, 0), (3000, 0, -5),
        (4000, 0, 10), (4750, 0, 40)]


def _spline(points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return Part.Wire([curve.toShape()])


def _curve(fn, start, end, count=120):
    return _spline([fn(start + (end - start) * i / count)
                    for i in range(count + 1)])


def _polygon(points):
    return Part.makePolygon([V(*p) for p in points])


def _circle(radius, z, center=(0, 0), tilt=0.0):
    return Part.Wire([Part.Circle(
        V(center[0], center[1], z), V(math.sin(tilt), 0, math.cos(tilt)),
        radius).toShape()])


def _measured_twist(shape):
    """Largest angle between the normals at the two ends of a ruling,
    taken from the faces."""
    worst = 0.0
    for face in shape.Faces:
        surface = face.Surface
        if isinstance(surface, Part.Plane):
            continue
        u0, u1, v0, v1 = surface.bounds()
        for i in range(1, 300):
            v = v0 + (v1 - v0) * i / 300
            line = surface.value(u1, v) - surface.value(u0, v)
            speeds = [surface.getDN(u, v, 0, 1) for u in (u0, u1)]
            total = sum(s.Length for s in speeds)
            if line.Length < 1e-4 or \
                    min(s.Length for s in speeds) < 1e-3 * total:
                continue  # a cone: one end does not move
            worst = max(worst, line.cross(speeds[0]).getAngle(
                line.cross(speeds[1])))
    return math.degrees(worst)


def _off_rails(shape, *wires):
    edges = Part.makeCompound(shape.Edges)
    return max(edges.distToShape(Part.Vertex(p))[0]
               for w in wires for p in w.discretize(60))


def _check(wire1, wire2, faces=None, folds=0):
    """An exact panel on both rails, whose flat shape has the same area
    and the same edges."""
    found = panel(wire1, wire2)
    shape = found.shape(found.tolerance)
    assert shape.isValid()
    assert shape.ShapeType in ("Face", "Shell")
    assert math.degrees(found.twist) < 0.02
    assert _measured_twist(shape) < 0.02
    assert _off_rails(shape, wire1, wire2) < 2e-3
    assert len(found.folds) == folds
    if faces is not None:
        assert len(shape.Faces) == faces
    flat = Unrolled(found)
    face = flat.face()
    assert face is not None
    assert face.Area == pytest.approx(shape.Area, rel=2e-5)
    lengths = sum(w.Length for w in (wire1, wire2))
    sides = [(found.stretches[k].p[i] - found.stretches[k].q[i])
             for k, i in ((0, 0), (-1, -1))]
    lengths += sum(float((s @ s) ** 0.5) for s in sides)
    assert face.OuterWire.Length == pytest.approx(lengths, rel=2e-5)
    assert flat.stretch < 2e-5
    return found, shape, flat


def test_cylinder_unrolls_to_its_known_outline():
    def cut(z):
        return _curve(lambda t: (100 * math.cos(t), 100 * math.sin(t),
                                 z(100 * math.cos(t))), 0, math.pi)
    _found, shape, flat = _check(
        cut(lambda x: 0), cut(lambda x: 200 + 0.6 * x), faces=1)
    surface = shape.Faces[0].Surface
    u0, u1, v0, v1 = surface.bounds()
    for i in range(41):
        p = surface.value((u0 + u1) / 2, v0 + (v1 - v0) * i / 40)
        assert math.hypot(p.x, p.y) == pytest.approx(100, abs=1e-3)
    # rail 1 unrolls to a straight line, and rail 2 to a cosine above it
    start, end = flat.a[0], flat.a[-1]
    along = (end - start) / math.hypot(*(end - start))
    assert math.hypot(*(end - start)) == pytest.approx(100 * math.pi, abs=1e-3)
    for a, b in list(zip(flat.a, flat.b))[::20]:
        run = float((a - start) @ along)
        assert abs(math.hypot(*(a - start)) - run) < 1e-3
        assert abs(float((b - a) @ along)) < 1e-2
        assert math.hypot(*(b - a)) == pytest.approx(
            200 + 60 * math.cos(run / 100), abs=1e-3)


def test_cone_and_tangent_surface():
    def cone(k):
        def at(t):
            r = (300.0 if k else 200.0) / (1 - k * math.cos(t))
            return r * math.cos(t), r * math.sin(t), r
        return _curve(at, 0, 2.6)
    _check(cone(0.0), cone(0.3), faces=1)

    def ramp(s):  # along the tangents of a helix
        size = math.hypot(100, 40)
        return _curve(lambda t: (
            100 * math.cos(t) - s * 100 * math.sin(t) / size,
            100 * math.sin(t) + s * 100 * math.cos(t) / size,
            40 * t + s * 40 / size), 0, 2.5)
    _check(ramp(30), ramp(120), faces=1)


def test_hull_panels_are_exact_with_fans_at_their_ends():
    found, _shape, _flat = _check(_spline(SHEER), _spline(CHINE), faces=3)
    assert found.unused() == pytest.approx((0, 0), abs=1e-6)
    _check(_spline(CHINE), _spline(KEEL), faces=2)  # they meet at the bow


def test_a_rail_drawn_the_other_way_changes_nothing():
    one = panel(_spline(SHEER), _spline(CHINE))
    other = panel(_spline(SHEER), _spline(CHINE[::-1]))
    assert other.shape(1e-3).Area == pytest.approx(one.shape(1e-3).Area,
                                                   rel=1e-6)


@pytest.mark.parametrize("scale", [0.008, 10.0])
def test_size_does_not_matter(scale):
    def scaled(points):
        return _spline([tuple(c * scale for c in p) for p in points])
    found = panel(scaled(SHEER), scaled(CHINE))
    assert math.degrees(found.twist) < 0.02
    assert found.shape(found.tolerance).isValid()


def test_a_rail_joined_from_pieces_of_uneven_pace():
    """A single edge whose parameter runs ten times faster on one half,
    as after joining curves (from a deck reported on the forum)."""
    def joined(points):
        whole = Part.BSplineCurve()
        whole.interpolate([V(*p) for p in points])
        first, last = whole.FirstParameter, whole.LastParameter
        middle = first + 0.4 * (last - first)
        one, two = whole.copy(), whole.copy()
        one.segment(first, middle)
        two.segment(middle, last)
        two.setKnots([middle + 10 * (k - middle) for k in two.getKnots()])
        poles = one.getPoles() + two.getPoles()[1:]
        mults = one.getMultiplicities()[:-1] + [3] + \
            two.getMultiplicities()[1:]
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots(
            poles, mults, one.getKnots() + two.getKnots()[1:], False, 3)
        return Part.Wire([curve.toShape()])
    for points in (SHEER, CHINE):
        assert joined(points).Length == pytest.approx(
            _spline(points).Length, rel=1e-9)
    found, shape, _flat = _check(joined(SHEER), joined(CHINE), faces=3)
    assert found.rails[0].length == pytest.approx(_spline(SHEER).Length,
                                                  rel=1e-7)
    assert shape.Area == pytest.approx(
        panel(_spline(SHEER), _spline(CHINE)).shape(1e-3).Area, rel=1e-5)


def test_stop_leaves_the_end_of_a_rail_unused():
    fans = panel(_spline(SHEER), _spline(CHINE))
    stop = panel(_spline(SHEER), _spline(CHINE), STOP, STOP)
    assert len(stop.stretches) == len(fans.stretches) - 2
    assert stop.unused()[0] > 100.0
    assert stop.unused()[1] == pytest.approx(0.0, abs=1e-6)
    assert stop.shape(1e-3).Area < fans.shape(1e-3).Area


#: a keel that carries on up the stem, past the chine that ends on it
STEM = KEEL[::-1] + [(0, 0, 420), (-150, 0, 700)]


def _meeting(past=True):
    """The chine and the keel line; they meet where the chine ends."""
    keel = _spline(STEM)
    edge = keel.Edges[0]
    at = edge.Curve.parameter(V(*CHINE[0]))
    if not past:
        keel = Part.Wire([Part.Edge(edge.Curve, edge.FirstParameter, at)])
    return _spline(CHINE), keel, edge.Curve.length(at, edge.LastParameter)


@pytest.mark.parametrize("swapped", (False, True))
def test_the_panel_ends_where_the_rails_meet(swapped):
    chine, keel, tail = _meeting()
    _same, short, _tail = _meeting(past=False)
    rails = (keel, chine) if swapped else (chine, keel)
    found, wanted = panel(*rails), panel(chine, short)
    shape = found.shape(found.tolerance)
    assert shape.isValid()
    assert shape.Area == pytest.approx(
        wanted.shape(wanted.tolerance).Area, rel=1e-5)
    assert found.unused()[0 if swapped else 1] == pytest.approx(tail,
                                                               rel=1e-4)
    assert not found.folds
    face = Unrolled(found).face()
    assert face.Area == pytest.approx(shape.Area, rel=1e-3)
    # without the rule the panel turns back at the stem
    with pytest.raises(GenSurfError) as error:
        panel(*rails, meet=False)
    assert error.value.key == "panel-folds-back"


def test_spread_reaches_the_ends_without_a_fan():
    rails = _spline(SHEER), _spline(CHINE)
    fans = panel(*rails)
    extra = [k for k in (0, -1) if fans.stretches[k].kind]
    assert extra
    found = panel(*rails, SPREAD, SPREAD)
    assert len(found.stretches) < len(fans.stretches)
    assert found.unused() == pytest.approx((0.0, 0.0), abs=1e-6)
    shape = found.shape(found.tolerance)
    assert shape.isValid()
    assert _off_rails(shape, *rails) < 2e-3
    # the twist is what the line between the ends of the rails has
    ends = max(math.degrees(abs(s.turn[i])) for s, i in
               ((found.stretches[0], 0), (found.stretches[-1], -1)))
    assert math.degrees(found.twist) < 1.3 * ends + 0.3


def test_square_to_round_is_flats_and_corner_cones():
    square = _polygon([(-100, -100, 0), (100, -100, 0), (100, 100, 0),
                       (-100, 100, 0), (-100, -100, 0)])
    found, shape, _flat = _check(square, _circle(60, 150))
    assert found.closed
    flats = [f for f in shape.Faces if isinstance(f.Surface, Part.Plane)]
    # four triangles, the one that was cut open in two halves
    assert len(flats) == 5 and len(shape.Faces) == 9
    assert sum(f.Area for f in flats) == pytest.approx(
        4 * 0.5 * 200 * math.hypot(150, 40), rel=1e-6)


def test_half_square_to_half_round_is_symmetric():
    square = _polygon([(-100, 0, 0), (-100, 100, 0), (100, 100, 0),
                       (100, 0, 0)])
    arc = Part.Wire([Part.Arc(V(-60, 0, 150), V(0, 60, 150),
                              V(60, 0, 150)).toShape()])
    _found, shape, _flat = _check(square, arc, faces=5)
    areas = [f.Area for f in shape.Faces]
    assert sorted(areas) == pytest.approx(
        sorted(f.mirror(V(), V(1, 0, 0)).Area for f in shape.Faces))
    assert abs(shape.CenterOfMass.x) < 1e-3


def test_tilted_circles_close():
    found, shape, _flat = _check(_circle(100, 0),
                                 _circle(60, 150, (20, 0), 0.3), faces=1)
    assert found.closed
    # open only along the two rails
    assert sum(e.Length for e in shape.Edges if len(
        shape.ancestorsOfType(e, Part.Face)) == 1) > 0


def test_corners_that_face_each_other_fold():
    _check(_polygon([(0, 0, 0), (100, 0, 0), (100, 80, 0)]),
           _polygon([(0, 0, 50), (100, 0, 50), (100, 80, 50)]),
           faces=2, folds=1)


def test_flat_rails_give_a_flat_panel():
    _found, shape, _flat = _check(
        _curve(lambda x: (x, 20 * math.sin(x / 40), 0), 0, 200),
        _curve(lambda x: (x, 100 + 10 * math.cos(x / 30), 0), 0, 200))
    assert shape.BoundBox.ZLength < 1e-6


# -- the features -------------------------------------------------------------


def _object(doc, wire, name="Rail"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = wire
    return obj


def _surface(doc, wire1, wire2):
    from freecad.GenSurf.features import make_developable
    obj = make_developable(doc)
    obj.Rail1 = (_object(doc, wire1), "")
    obj.Rail2 = (_object(doc, wire2), "")
    return obj


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def test_the_flat_shape_follows_and_stays_where_it_is_put(doc):
    from freecad.GenSurf.features import make_flat_shape
    from freecad.GenSurf.features.flat_shape import flat_shape_of
    obj = _surface(doc, _spline(SHEER), _spline(CHINE))
    flat = make_flat_shape(doc, obj)
    doc.recompute()
    assert obj.State == ["Up-to-date"] and _keys(obj) == []
    assert obj.Twist.Value < 0.02 and obj.Stretch == 0.0
    assert flat_shape_of(obj) is flat
    assert obj.Proxy.verdict(obj)[0] == "Flattens exactly"
    assert flat.Shape.Faces[0].Area == pytest.approx(obj.Shape.Area, rel=2e-5)
    assert len(flat.Shape.Edges) > 4 + 10  # its outline and bending lines
    box = flat.Shape.BoundBox
    assert box.ZLength < 1e-6
    assert box.YMax < obj.Shape.BoundBox.YMin  # beside the model

    flat.Placement.Base = V(10, 20, 30)
    obj.Start = STOP
    obj.BendLines = 0
    doc.recompute()
    assert flat.Placement.Base == V(10, 20, 30)
    assert flat.Shape.BoundBox.ZMin == pytest.approx(30, abs=1e-6)
    assert flat.Shape.ShapeType == "Face"
    assert "Rail 1" in obj.Proxy.verdict(obj)[1]


def test_surfaces_saved_before_keep_what_they_spanned(doc):
    chine, keel, _tail = _meeting()
    surface = _surface(doc, chine, keel)
    doc.recompute()
    assert not _keys(surface)
    assert "where the rails meet" in surface.Proxy.verdict(surface)[1]
    surface.GenSurfAlgo = 1
    surface.touch()
    doc.recompute()
    assert "panel-folds-back" in _keys(surface)
    surface.Proxy.upgrade_algorithm(surface)
    doc.recompute()
    assert not _keys(surface)


def test_rails_that_allow_no_panel_are_said_so(doc):
    obj = _surface(doc, _polygon([(0, 0, 0), (200, 0, 0)]),
                   _polygon([(0, 0, 100), (180, 90, 100)]))
    doc.recompute()
    assert _keys(obj) == ["not-developable"]
    assert obj.Twist.Value == pytest.approx(26.565, abs=0.01)
    assert obj.Stretch > 0.5
    assert obj.Proxy.verdict(obj)[0] == "Does not flatten exactly"


def test_one_open_and_one_closed_rail_is_refused(doc):
    obj = _surface(doc, _circle(100, 0), _spline(SHEER))
    doc.recompute()
    assert _keys(obj) == ["rails-open-and-closed"]


def test_saved_and_reopened(doc, tmp_path):
    from freecad.GenSurf.features import make_flat_shape
    obj = _surface(doc, _spline(SHEER), _spline(CHINE))
    flat = make_flat_shape(doc, obj)
    doc.recompute()
    area = flat.Shape.Faces[0].Area
    path = str(tmp_path / "panel.FCStd")
    doc.saveCopy(path)
    again = App.openDocument(path)
    try:
        flat = again.getObject(flat.Name)
        flat.touch()  # alone: the surface has to be worked out again
        again.recompute()
        assert flat.Shape.Faces[0].Area == pytest.approx(area, rel=1e-9)
    finally:
        App.closeDocument(again.Name)
