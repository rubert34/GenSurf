"""More cases that once gave a wrong result without a word, or were refused
for no reason: fillets, chamfers, offset curves, and models that change."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

V = App.Vector
ROUND = 1.0 - math.pi / 4.0     # what an arc takes from a square corner


def _put(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def _edge(shape, *middle):
    """The name of the edge with its middle at a place."""
    return "Edge%d" % (1 + min(range(len(shape.Edges)), key=lambda i: shape.
                               Edges[i].CenterOfMass.distanceToPoint(
                                   V(*middle))))


def _rounded(doc, shape, middles, kind="edge_fillet", limits=(), **settings):
    """A fillet or chamfer on the edges with these middles."""
    out = getattr(features, f"make_{kind}")(doc)
    source = _put(doc, shape)
    out.Edges = [(source, [_edge(source.Shape, *m) for m in middles])]
    out.Limits = [(_put(doc, limit), ("",)) for limit in limits]
    for name, value in settings.items():
        setattr(out, name, value)
    doc.recompute()
    return out


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _sharp(obj, *places):
    """Is the edge still there, at each of these places?"""
    skin = Part.makeCompound(obj.Shape.Faces)
    return [skin.distToShape(Part.Vertex(V(*p)))[0] < 1e-6 for p in places]


# -- fillets and chamfers ------------------------------------------------------

@pytest.mark.parametrize("size", (8.0, 10.0, 14.0))
@pytest.mark.parametrize("between", ("Smooth", "Straight"))
def test_a_changing_radius_on_an_edge_of_any_length(doc, size, between):
    box = Part.makeBox(size, size, size)
    out = _rounded(doc, box, [(size / 2, 0, size)], Along="Changing",
                   Radius=size / 10, EndRadius=size / 5, Between=between)
    assert not _keys(out) and out.Shape.isValid()
    low, high = size / 10, size / 5
    straight = ROUND * size * (low * low + low * high + high * high) / 3
    assert box.Volume - out.Shape.Volume == pytest.approx(
        straight, rel=5e-3 if between == "Straight" else 0.05)


@pytest.mark.parametrize("kind, settings", (
    ("edge_fillet", {"Radius": 0.004}), ("chamfer", {"Length1": 0.004})))
def test_tiny_solids_with_spline_faces(doc, kind, settings):
    for size in (0.1, 0.05, 0.02):
        box = Part.makeBox(size, size, size).toNurbs()
        out = _rounded(doc, box, [(size / 2, 0, size), (0, size / 2, size),
                                  (0, 0, size / 2)], kind, **settings)
        assert not _keys(out), size
        assert out.Shape.isValid() and not any(_sharp(
            out, (size / 2, 0, size), (0, size / 2, size), (0, 0, size / 2)))


@pytest.mark.parametrize("settings", (
    {"Section": "Conic", "ConicParameter": 0.3}, {"Continuity": "Curvature"}))
def test_a_face_keeps_its_hole_beside_an_eased_fillet(doc, settings):
    block = Part.makeBox(60, 50, 30).cut(Part.makeBox(
        30, 20, 20, V(15, 15, 15)))
    taken = []
    for shape in (block, block.toNurbs()):      # planes, and splines
        out = _rounded(doc, shape, [(0, 0, 15)], Radius=2, **settings)
        assert not _keys(out) and out.Shape.isValid()
        taken.append(block.Volume - out.Shape.Volume)
    assert taken[1] == pytest.approx(taken[0], rel=1e-4)


@pytest.mark.parametrize("kind", ("edge_fillet", "chamfer"))
def test_other_pieces_of_the_object_stay(doc, kind):
    box, other = Part.makeBox(10, 10, 10), Part.makeBox(5, 5, 5, V(20, 0, 0))
    sheet = Part.makePlane(10, 10, V(0, 30, 0))
    size = {"edge_fillet": "Radius", "chamfer": "Length1"}[kind]
    for more, faces in ((other, 6), (sheet, 1)):
        for settings in ({}, {"ShortAtStart": 3}):
            out = _rounded(doc, Part.makeCompound([box, more]),
                           [(5, 0, 10)], kind, **{size: 2}, **settings)
            assert not _keys(out)
            assert len(out.Shape.Faces) == 7 + len(settings) + faces
            assert out.Shape.Area > more.Area + 0.9 * box.Area


@pytest.mark.parametrize("kind", ("edge_fillet", "chamfer"))
@pytest.mark.parametrize("result", ("Combined", "Separate"))
def test_one_fillet_reaches_a_corner_where_another_stops_short(
        doc, kind, result):
    box = Part.makeBox(100, 40, 40)
    size = {"edge_fillet": "Radius", "chamfer": "Length1"}[kind]
    share = {"edge_fillet": ROUND, "chamfer": 0.5}[kind]
    out = _rounded(doc, box, [(50, 0, 40), (0, 20, 40)], kind,
                   [Part.Vertex(30, 0, 40)], OtherStretch=True,
                   Result=result, **{size: 4})
    assert not _keys(out)
    if result == "Separate":
        assert len(out.Shape.Faces) == 2
        return
    assert _sharp(out, (10, 0, 40), (80, 0, 40), (0, 2, 40), (0, 30, 40)) \
        == [True, False, False, False]
    assert box.Volume - out.Shape.Volume == pytest.approx(
        share * 16 * (70 + 40), rel=1e-4)


@pytest.mark.parametrize("kind", ("edge_fillet", "chamfer"))
def test_minimal_keeps_every_picked_edge(doc, kind):
    """One whose corner belongs to an edge that was not picked, too."""
    half = math.sqrt(0.5)
    plate = Part.Face(Part.Wire([
        Part.makeLine(V(0, 0, 0), V(40, 0, 0)),
        Part.Arc(V(40, 0, 0), V(40 + 20 * half, 20 - 20 * half, 0),
                 V(60, 20, 0)).toShape(),
        Part.makeLine(V(60, 20, 0), V(60, 50, 0)),
        Part.makeLine(V(60, 50, 0), V(0, 50, 0)),
        Part.makeLine(V(0, 50, 0), V(0, 0, 0))])).extrude(V(0, 0, 25))
    arc = next(e for e in plate.Edges if isinstance(e.Curve, Part.Circle)
               and e.BoundBox.ZMin > 24).CenterOfMass
    out = _rounded(doc, plate, [tuple(arc), (0, 0, 12.5)], kind,
                   Propagation="Minimal")
    assert not _keys(out)
    spot = V(40 + 20 * half, 20 - 20 * half, 25)
    assert _sharp(out, (0, 0, 12), (0, 0, 24), tuple(spot), (20, 0, 25)) \
        == [False, False, False, True]


@pytest.mark.parametrize("lengths", ((1, 1), (1, 0.6), (0.6, 1)))
@pytest.mark.parametrize("order", (1, -1))
def test_a_chamfer_around_an_inner_corner(doc, lengths, order):
    """The kernel gives a valid solid with a face far out of it for some."""
    angle = Part.Face(Part.makePolygon([
        V(0, 0, 0), V(50, 0, 0), V(50, 0, 12), V(12, 0, 12), V(12, 0, 50),
        V(0, 0, 50), V(0, 0, 0)])).extrude(V(0, 60, 0))
    inner, up, along = (12, 30, 12), (12, 0, 31), (31, 0, 12)
    for picks, taken in (((up, inner), 38 - 60), ((inner, along), 38 - 60),
                         ((up, inner, along), 76 - 60)):
        out = _rounded(doc, angle, picks[::order], "chamfer",
                       Mode="Length1/Length2", Length1=lengths[0],
                       Length2=lengths[1])
        assert not _keys(out) and out.Shape.isValid()
        assert angle.Volume - out.Shape.Volume == pytest.approx(
            lengths[0] * lengths[1] / 2 * taken, abs=2)
        box = angle.BoundBox
        box.enlarge(1e-3)
        assert all(box.isInside(p) for p in out.Shape.tessellate(0.1)[0])


# -- models that change --------------------------------------------------------

@pytest.mark.parametrize("tool, pick", (
    ("edge_fillet", "Edges"), ("chamfer", "Edges"), ("extend", "Boundary"),
    ("untrim", "Elements"), ("point", "Element")))
def test_a_lost_pick_is_named_by_every_tool(doc, tool, pick):
    source = _put(doc, Part.makeBox(10, 10, 10))
    out = getattr(features, f"make_{tool}")(doc)
    if tool == "point":
        out.PointType = "Center"
    several = pick.endswith("s")
    out.__setattr__(pick, [(source, ("Edge9",))] if several else
                    (source, ["Edge9"]))
    source.Shape = Part.makePlane(10, 10)
    doc.recompute()
    (issue,) = out.Proxy.issues()
    assert issue.key == "input-gone" and "Edge9 of" in issue.message


@pytest.mark.parametrize("tool", ("offset_curve_on_surface",
                                  "offset_curve_3d"))
def test_an_empty_input_is_named(doc, tool):
    source = _put(doc, Part.makeLine(V(), V(10, 0, 0)))
    out = getattr(features, f"make_{tool}")(doc)
    out.Curve = (source, [])
    doc.recompute()
    assert not _keys(out)
    source.Shape = Part.Shape()
    doc.recompute()
    assert _keys(out) == ["input-empty"]


# -- smooth curve --------------------------------------------------------------

@pytest.mark.parametrize("keep", ("Edge1", "Edge2", "Vertex2", "Vertex3"))
@pytest.mark.parametrize("gap", (V(0, 0.005, 0), V(-0.005, 0.001, 0)))
@pytest.mark.parametrize("change", ("Whole curve", "Around breaks"))
def test_what_is_kept_beside_a_gap(doc, change, gap, keep):
    """The gap is closed by the other side alone, also where both overlap."""
    source = _put(doc, Part.makeCompound([
        Part.Arc(V(-20, 0, 0), V(-10, 1, 0), V(0, 0, 0)).toShape(),
        Part.makeLine(gap, gap + V(12, -2.4, 0))]))
    out = features.make_smooth_curve(doc)
    out.Curve = [(source, ("Edge1", "Edge2"))]
    out.Keep = [(source, (keep,))]
    out.Change, out.LargestDeviation = change, 0.05
    doc.recompute()
    assert not _keys(out) and len(out.Shape.Wires) == 1
    assert len(out.Shape.Wires[0].Edges) == len(out.Shape.Edges)
    assert min(edge.Length for edge in out.Shape.Edges) > 1.0
    kept = source.Shape.getElement(keep)
    for point in [kept.Point] if keep[0] == "V" else kept.discretize(20):
        assert out.Shape.distToShape(Part.Vertex(point))[0] < 1e-7


def test_the_length_is_not_measured_at_each_place(monkeypatch):
    """It took nine tenths of the time: a square with Whole curve and all
    angles smoothed stopped FreeCAD for more than a minute."""
    from freecad.GenSurf.features.curve_chain import Piece, apart
    runs = []
    for bulge in (1.0, 1.01):
        curve = Part.BSplineCurve()
        curve.interpolate([V(), V(10, bulge, 0), V(20, -bulge, 0)])
        runs.append([Piece(curve, 0.0, curve.LastParameter)])
    measured, before = [], Piece.before
    monkeypatch.setattr(Piece, "before", lambda self, t: (
        measured.append(t), before(self, t))[1])
    off, _where = apart(*runs, 200)
    assert 0.009 < off < 0.02
    assert len(measured) < 10


# -- picks that are no more than a point ---------------------------------------

@pytest.mark.parametrize("shape", (
    Part.makeCone(10, 0, 20), Part.makeSphere(10)))
def test_the_tip_of_a_cone_is_not_a_curve(doc, shape):
    """An edge without length stopped the geometry kernel."""
    source = _put(doc, shape)
    poles = [n for n, edge in enumerate(shape.Edges, 1) if edge.Degenerated]
    assert poles
    out = features.make_two_view_curve(doc)
    out.Curve2 = (_put(doc, Part.makeLine(V(-20, 0, 3), V(20, 0, 3))), [])
    for prop in ("Direction1", "Direction2"):
        out.__setattr__(prop, (_put(doc, Part.makeLine(
            V(), V(0, 0, 1) if prop[-1] == "1" else V(0, 1, 0))), ["Edge1"]))
    out.Curve1 = (source, [f"Edge{poles[0]}"])
    doc.recompute()
    assert _keys(out) == ["no-curve"]
    out.Curve1 = (source, [])       # all of it: its poles do not count
    doc.recompute()
    assert "internal" not in _keys(out)
    out.Curve1 = (_put(doc, Part.makeCircle(10)), [])
    out.Direction1 = (source, [f"Edge{poles[0]}"])
    doc.recompute()
    assert _keys(out) and "internal" not in _keys(out)


def test_a_polyline_through_an_empty_object(doc):
    out = features.make_polyline(doc)
    out.Points = [(doc.addObject("Part::Feature", "Empty"), ("",)),
                  (_put(doc, Part.Vertex(V(1, 2, 3))), ("Vertex1",))]
    doc.recompute()
    assert _keys(out) == ["input-empty"]


def test_an_arc_between_twice_the_same_point(doc):
    """Both picks are reached at one point: no arc, but a whole circle."""
    source = _put(doc, Part.makeCircle(10))
    out = features.make_circle(doc)
    out.CircleType, out.Radius = "Through or touching", 4
    out.First, out.Second = (source, ["Vertex1"]), (source, ["Edge1"])
    for extent in ("Arc", "Other arc"):
        out.Extent = extent
        doc.recompute()
        assert _keys(out) == ["arc-without-length"], extent
    out.Extent = "Whole"
    doc.recompute()
    assert not _keys(out)
    assert out.Shape.Edges[0].Curve.Radius == pytest.approx(4)
