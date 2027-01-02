"""Cases that once gave a wrong result without a word, or were refused for no
reason: each tool on shapes it is not usually tried on."""

import math
import random

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

V = App.Vector
UP = V(0, 0, 1)


def _put(doc, shape, *subs):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj, list(subs)


def _curve(*points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def _waves(count=6, step=5.0, high=2.0):
    sheet = Part.BSplineSurface()
    sheet.interpolate([[V(i * step, j * step,
                          math.sin(i) * math.cos(j) * high)
                        for j in range(count)] for i in range(count)])
    return sheet.toShape()


class Tool:
    """A tool with its settings, built."""

    def __init__(self, doc, kind, **settings):
        self.obj = obj = getattr(features, f"make_{kind}")(doc)
        for name, value in settings.items():
            setattr(obj, name, value)
        doc.recompute()
        self.shape = obj.Shape
        self.keys = [issue.key for issue in obj.Proxy.issues()]
        self.finding = getattr(obj.Proxy, "finding", "")

    def near(self, *point):
        return self.shape.distToShape(Part.Vertex(V(*point)))[0]


def _away(shape, other, count=40):
    """How far the edges of a shape are from another one, at most."""
    return max(other.distToShape(Part.Vertex(p))[0]
               for edge in shape.Edges for p in edge.discretize(count))


# -- joining, closing, filling -----------------------------------------------

@pytest.mark.parametrize("kind", ("join", "heal"))
@pytest.mark.parametrize("gap", (0.0, 2e-6, 5e-4))
def test_gaps_within_the_merging_distance_close(doc, kind, gap):
    plates = [_put(doc, Part.makePlane(10, 10, V(x, 0, 0)))[0]
              for x in (0, 10 + gap)]
    out = Tool(doc, kind, Elements=[(p, "") for p in plates],
               MergingDistance="0.01 mm")
    assert len(out.shape.Shells) == 1 and len(out.shape.Faces) == 2
    assert not out.keys


@pytest.mark.parametrize("continuity", ("G1 Tangent", "G2 Curvature"))
def test_a_blend_joins_to_its_neighbours(doc, continuity):
    strips = []
    for points, y in ((((0, 0, 0), (5, 0, 2), (10, 0, 0)), -8),
                      (((0, 10, 3), (4, 10, 5), (10, 10, 3)), 8)):
        face = _curve(*points).extrude(V(0, y, 0)).Faces[0]
        at = points[0][1]
        edge = next(f"Edge{i}" for i, e in enumerate(face.Edges, 1)
                    if abs(e.BoundBox.YMin - at) < 1e-3
                    and abs(e.BoundBox.YMax - at) < 1e-3)
        strips.append((_put(doc, face)[0], edge))
    (one, edge1), (two, edge2) = strips
    blend = Tool(doc, "blend_surface", Curve1=(one, [edge1]),
                 Support1=(one, ["Face1"]), Curve2=(two, [edge2]),
                 Support2=(two, ["Face1"]), Continuity1=continuity,
                 Continuity2=continuity)
    out = Tool(doc, "join", Elements=[(one, ""), (blend.obj, ""), (two, "")])
    assert len(out.shape.Shells) == 1 and len(out.shape.Faces) == 3


def test_join_tells_what_only_touches(doc):
    plates = [_put(doc, Part.makePlane(10, 10))[0],
              _put(doc, Part.makePlane(10, 10, V(5, 0, 0), V(1, 0, 0)))[0]]
    out = Tool(doc, "join", Elements=[(p, "") for p in plates])
    assert out.keys == ["not-joined"]


def test_make_solid_keeps_everything(doc):
    boxes = [_put(doc, Part.makeBox(10, 10, 10))[0],
             _put(doc, Part.makeBox(1, 1, 1, V(20, 0, 0)))[0]]
    out = Tool(doc, "make_solid", Elements=[(b, "") for b in boxes])
    assert out.shape.Volume == pytest.approx(1001)
    assert "2 separate solids" in out.finding
    # a hole stays a hole when the open ends are closed
    block = Part.makeBox(10, 10, 10).cut(Part.makeCylinder(2, 10, V(5, 5, 0)))
    sides = Part.makeCompound([
        f for f in block.Faces if f.BoundBox.ZLength > 1])
    out = Tool(doc, "make_solid", Elements=[(_put(doc, sides)[0], "")])
    assert out.shape.Volume == pytest.approx(1000 - 40 * math.pi)


@pytest.mark.parametrize("face, volume", (
    (Part.makeCylinder(5, 10).Faces[0], 250 * math.pi),
    (Part.makeSphere(5, V(), UP, 0, 90).Faces[0], 250 * math.pi / 3)))
def test_make_solid_from_one_round_face(doc, face, volume):
    out = Tool(doc, "make_solid", Elements=[(_put(doc, face)[0], "")])
    assert out.shape.Volume == pytest.approx(volume)


def test_fill_tells_which_point_it_misses(doc):
    outline = _put(doc, Part.makePolygon([
        V(0, 0, 0), V(10, 0, 0), V(10, 10, 3), V(0, 10, 0), V(0, 0, 0)]))[0]
    for point, missed in ((V(5, 5, 6), False), (V(25, 5, 6), True)):
        spot = _put(doc, Part.Vertex(point))[0]
        out = Tool(doc, "fill", Boundary=[(outline, "")],
                   PassingPoints=[(spot, "")])
        assert ("points-missed" in out.keys) == missed
        assert (out.near(*point) > 0.01) == missed


# -- borders and inputs ------------------------------------------------------

def test_the_seam_of_a_tube_is_no_border(doc):
    tube = Part.makeCylinder(5, 10).Faces[0]
    ring = next(i for i, e in enumerate(tube.Edges, 1) if e.isClosed())
    for how in ("Tangent", "Connected", "Whole boundary"):
        out = Tool(doc, "boundary_curves", Propagation=how,
                   Edge=_put(doc, tube, f"Edge{ring}"))
        assert out.shape.Length == pytest.approx(10 * math.pi)


def test_one_limit_shortens_an_open_boundary(doc):
    plate = Part.makePlane(10, 10)
    edge = next(i for i, e in enumerate(plate.Edges, 1)
                if e.BoundBox.YMax < 1e-6)
    point = _put(doc, Part.Vertex(V(3, 0, 0)), "Vertex1")
    out = Tool(doc, "boundary_curves", Propagation="None", Limit1=point,
               Edge=_put(doc, plate, f"Edge{edge}"))
    assert out.shape.Length == pytest.approx(7)
    out = Tool(doc, "boundary_curves", Propagation="Connected", Limit1=point,
               Edge=_put(doc, plate, f"Edge{edge}"))
    assert out.shape.Length == pytest.approx(40)
    assert "second" in out.finding


def test_a_deleted_input_is_reported(doc):
    source = _put(doc, _curve((0, 0, 0), (5, 2, 0), (10, 0, 0)), "Edge1")
    out = Tool(doc, "extruded_surface", Profile=source, Direction=UP,
               LengthFwd="5 mm")
    doc.removeObject(source[0].Name)
    doc.recompute()
    assert "Invalid" in out.obj.State
    (issue,) = out.obj.Proxy.issues()
    assert issue.key == "input-missing"
    assert "last result" in issue.message


def test_a_lost_face_is_named(doc):
    box = _put(doc, Part.makeBox(1, 1, 1))[0]
    out = Tool(doc, "offset_surface", Source=(box, ["Face9"]), Offset="1 mm")
    (issue,) = out.obj.Proxy.issues()
    assert issue.key == "input-gone" and "Face9" in issue.message


def test_spine_takes_two_faces_of_one_object(doc):
    box = _put(doc, Part.makeBox(10, 10, 10))[0]
    out = Tool(doc, "spine_curve", Sections=[(box, "Face5"), (box, "Face6")])
    assert out.shape.Length == pytest.approx(10)
    assert out.near(5, 5, 0) < 1e-6 and out.near(5, 5, 10) < 1e-6


def test_a_datum_plane_has_no_end(doc):
    plane = Tool(doc, "datum_plane", PlaneType="Equation", EquationA=1.0,
                 EquationB=0.0, EquationC=0.0, EquationD=500.0, Size="10 mm")
    x = plane.shape.BoundBox.XMin
    face = plane.obj, ["Face1"]
    pieces = Part.makeCompound([Part.makePlane(5, 5, V(x - 100, 0, 0)),
                                Part.makePlane(5, 5, V(x - 50, 300, 0))])
    near = Tool(doc, "nearest_piece", Source=_put(doc, pieces),
                Reference=face)
    assert near.shape.BoundBox.YMin == pytest.approx(300)
    line = Part.makeLine(V(x - 50, 300, 0), V(x + 50, 300, 0))
    met = Tool(doc, "intersection", Element1=_put(doc, line, "Edge1"),
               Element2=face)
    assert met.near(x, 300, 0) < 1e-6
    line = Part.makeLine(V(x - 9, 300, 0), V(x - 9, 310, 5))
    laid = Tool(doc, "projected_curve", Base=_put(doc, line, "Edge1"),
                Support=face)
    assert laid.near(x, 310, 5) < 1e-6


# -- curves ------------------------------------------------------------------

@pytest.mark.parametrize("turns", (3, 50, 100))
def test_a_helix_with_many_turns(doc, turns):
    out = Tool(doc, "helix", Pitch="1 mm", Revolutions=float(turns),
               StartPoint=_put(doc, Part.Vertex(V(7, 0, 0)), "Vertex1"),
               Axis=_put(doc, Part.makeLine(V(), UP), "Edge1"))
    for edge in out.shape.Edges:
        for p in edge.discretize(300):
            assert math.hypot(p.x, p.y) == pytest.approx(7, abs=1e-5)
    assert out.shape.Length == pytest.approx(
        turns * math.hypot(14 * math.pi, 1), rel=1e-7)


def test_crossings_beside_a_shared_piece(doc):
    one = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0)])
    two = Part.makePolygon([V(5, 0, 0), V(15, 0, 0), V(15, 5, 0),
                            V(5, 5, 0)])
    out = Tool(doc, "intersection", Element1=_put(doc, one),
               Element2=_put(doc, two))
    assert out.near(10, 5, 0) < 1e-6
    assert out.near(7, 0, 0) < 1e-6


def test_lines_that_meet_far_away(doc):
    out = Tool(doc, "intersection", ExtendLinear1=True, ExtendLinear2=True,
               Element1=_put(doc, Part.makeLine(V(), V(10, 0, 0)), "Edge1"),
               Element2=_put(doc, Part.makeLine(V(0, 10, 0), V(10, 9, 0)),
                             "Edge1"))
    assert out.near(100, 0, 0) < 1e-6


def test_a_bridge_that_closes_a_curve(doc):
    arc = _put(doc, Part.makeCircle(5, V(), UP, 0, 200))[0]
    out = Tool(doc, "bridge_curve", Point1=(arc, ["Vertex1"]),
               Point2=(arc, ["Vertex2"]), TrimElements=True)
    assert out.shape.isClosed() and len(out.shape.Edges) == 2


@pytest.mark.parametrize("place", (
    App.Placement(), App.Placement(V(100, 0, 0), App.Rotation()),
    App.Placement(V(3, 2, 1), App.Rotation(UP, 20))))
def test_curve_fillet_on_a_moved_object(doc, place):
    lines = _put(doc, Part.makePolygon([V(0, 20, 0), V(), V(20, 0, 0)]))[0]
    lines.Placement = place
    out = Tool(doc, "curve_fillet", Element1=(lines, ["Edge1"]),
               Element2=(lines, ["Edge2"]), Radius="2 mm")
    assert out.shape.Length == pytest.approx(math.pi)
    assert out.near(*place.multVec(V(2, 0, 0))) < 1e-7


def test_curve_fillet_keeps_the_rest_of_a_curve(doc):
    bent = _put(doc, Part.makePolygon([V(0, 20, 0), V(20, 20, 0),
                                       V(20, 0, 0)]))
    line = _put(doc, Part.makeLine(V(20, 0, 0), V(50, 0, 0)))
    out = Tool(doc, "curve_fillet", Element1=bent, Element2=line,
               Radius="2 mm", TrimElement1=True, TrimElement2=True)
    assert out.shape.Length == pytest.approx(70 - 4 + math.pi)


def test_curve_fillet_touches_or_says_why_not(doc):
    arc = Part.makeCircle(10, V(), UP, 0, 90)
    line = Part.makeLine(V(0, 0, 0), V(30, 4, 0))
    out = Tool(doc, "curve_fillet", Element1=_put(doc, arc),
               Element2=_put(doc, line), Radius="2 mm")
    (edge,) = out.shape.Edges
    ends = [v.Point for v in edge.Vertexes]
    for curve in (arc, line):
        assert min(curve.distToShape(Part.Vertex(p))[0] for p in ends) < 1e-7
    high = Part.makeLine(V(0, 0, 5), V(0, 20, 5))
    out = Tool(doc, "curve_fillet", Element1=_put(
        doc, Part.makeLine(V(), V(20, 0, 0))), Element2=_put(doc, high),
        Radius="2 mm")
    assert out.shape.isNull() and out.keys


@pytest.mark.parametrize("kind, names", (
    ("Through or touching", ("First", "Second")),
    ("Around a center", ("Center", "UpTo"))))
def test_a_circle_goes_through_its_points(doc, kind, names):
    ends = [V(), V(8, 0, 8)]
    picks = {name: _put(doc, Part.Vertex(p), "Vertex1")
             for name, p in zip(names, ends)}
    size = "Up to" if "UpTo" in names else "Radius"
    out = Tool(doc, "circle", CircleType=kind, SizeBy=size, Radius="10 mm",
               **picks)
    assert out.near(8, 0, 8) < 1e-7 and not out.keys
    flat = _put(doc, Part.makePlane(40, 40, V(-10, -10, 0)), "Face1")
    out = Tool(doc, "circle", CircleType=kind, SizeBy=size, Radius="10 mm",
               Support=flat, **picks)
    assert "point-off-plane" in out.keys


@pytest.mark.parametrize("points, length", (
    (((6, -3, 0), (6, 3, 0)), None),
    (((-3, 0, 7), (3, 0, 7)), 10 * math.atan(3 / 7))))
def test_projection_runs_over_a_pole_and_a_seam(doc, points, length):
    ball = Part.makeSphere(5).Faces[0]
    out = Tool(doc, "projected_curve", Support=_put(doc, ball, "Face1"),
               Base=_put(doc, Part.makeLine(*(V(*p) for p in points))))
    assert len(out.shape.Edges) == 1
    assert _away(out.shape, ball) < 1e-5
    if length:
        assert out.shape.Length == pytest.approx(length, abs=1e-5)


def test_projection_of_a_ring_stays_closed(doc):
    tube = Part.makeCylinder(5, 40, V(0, 0, -20)).Faces[0]
    ring = Part.makeCircle(3, V(8, 0, 0), V(1, 0, 0))
    out = Tool(doc, "projected_curve", Base=_put(doc, ring),
               Support=_put(doc, tube, "Face1"))
    assert out.shape.isClosed() and len(out.shape.Edges) == 1
    assert max(out.near(5 * 8 / math.hypot(8, y), 5 * y / math.hypot(8, y), z)
               for y, z in ((3 * math.cos(a), 3 * math.sin(a))
                            for a in range(7))) < 1e-5


def test_projection_goes_on_across_faces(doc):
    box = Part.makeBox(20, 20, 10)
    box = box.makeFillet(3, [e for e in box.Edges
                             if e.BoundBox.ZMin > 10 - 1e-6])
    top = Part.Shell([f for f in box.Faces if f.BoundBox.ZMax > 9])
    line = Part.makeLine(V(-3, 8, 14), V(23, 12, 14))
    out = Tool(doc, "projected_curve", Base=_put(doc, line),
               Support=_put(doc, top))
    assert len(out.shape.Edges) == 3 and len(out.shape.Wires) == 1
    assert _away(out.shape, top) < 1e-4


def test_older_projections_stay_as_they_were(doc):
    line = Part.makeLine(V(0, 2, 8), V(20, 20, 8))
    out = Tool(doc, "projected_curve", Base=_put(doc, line),
               Support=_put(doc, _waves(), "Face1"))
    assert _away(out.shape, _waves()) < 1e-5
    out.obj.GenSurfAlgo = 1
    out.obj.touch()
    doc.recompute()
    kernel = _waves().project([line])
    assert out.obj.Shape.Length == pytest.approx(kernel.Length)


def test_a_spline_lies_on_its_support(doc):
    tube = Part.makeCylinder(10, 20).Faces[0]
    for count, closed in ((3, False), (6, True)):
        ring = [V(10 * math.cos(a), 10 * math.sin(a), 10 + 3 * math.sin(a))
                for a in (k * math.pi / 3 for k in range(count))]
        out = Tool(doc, "spline", CloseSpline=closed,
                   Support=_put(doc, tube, "Face1"),
                   Points=[(_put(doc, Part.Vertex(p))[0], "Vertex1")
                           for p in ring])
        assert _away(out.shape, tube) < 2e-5
        assert out.shape.isClosed() == closed
        assert max(out.near(*p) for p in ring) < 1e-5


def test_a_spline_tells_which_point_is_beside_its_support(doc):
    plate = Part.makePlane(10, 10)
    out = Tool(doc, "spline", Support=_put(doc, plate, "Face1"), Points=[
        (_put(doc, Part.Vertex(V(x, 5, 1)))[0], "Vertex1")
        for x in (2, 8, 14)])
    assert "beside-support" in out.keys


# -- surfaces ----------------------------------------------------------------

@pytest.mark.parametrize("solid", (False, True))
def test_an_offset_larger_than_the_radius_is_refused(doc, solid):
    tube = _put(doc, Part.makeCylinder(5, 10).Faces[0], "Face1")
    out = Tool(doc, "offset_surface", Source=tube, Offset="-3 mm",
               MakeSolid=solid)
    assert not out.keys
    out = Tool(doc, "offset_surface", Source=tube, Offset="-6 mm",
               MakeSolid=solid)
    assert out.keys == ["offset-too-far"] and out.shape.isNull()
    if solid:   # one from an older file stays, and is pointed out
        out.obj.GenSurfAlgo = 1
        out.obj.touch()
        doc.recompute()
        assert not out.obj.Shape.isNull()
        assert [i.key for i in out.obj.Proxy.issues()] == ["offset-too-far"]


def test_smallest_distance_is_the_smallest(doc):
    dice = random.Random(1)
    for _ in range(12):
        sheet = Part.BSplineSurface()
        sheet.interpolate([[V(i * 5, j * 5, dice.uniform(-4, 4))
                            for j in range(7)] for i in range(7)])
        point = V(dice.uniform(0, 30), dice.uniform(0, 30),
                  dice.uniform(-8, 8))
        out = Tool(doc, "extremum", Element=_put(doc, sheet.toShape()),
                   Keep="Smallest", Measure="Distance",
                   From=_put(doc, Part.Vertex(point), "Vertex1"))
        assert out.obj.Value <= 0.01 + min(
            (sheet.value(u / 60, v / 60) - point).Length
            for u in range(61) for v in range(61))


def test_a_sweep_follows_both_faces_of_its_surface(doc):
    slope = Part.Face(Part.makePolygon([
        V(20, 0, 0), V(30, 0, 5), V(30, 10, 5), V(20, 10, 0), V(20, 0, 0)]))
    both = Part.Shell([Part.makePlane(20, 10), slope])
    rail = Part.makePolygon([V(0, 10, 0), V(20, 10, 0), V(30, 10, 5)])
    out = Tool(doc, "sweep_line", Mode="Angle to surface", Angle=90,
               Rail1=_put(doc, rail), ReferenceSurface=_put(doc, both),
               Length1="5 mm")
    for face, spot in zip(both.Faces, (V(10, 10, 0), V(25, 10, 2.5))):
        made = min(out.shape.Faces,
                   key=lambda f: f.distToShape(Part.Vertex(spot))[0])
        normals = [f.normalAt(*f.Surface.parameter(spot))
                   for f in (face, made)]
        assert abs(normals[0].dot(normals[1])) < 1e-4


def test_a_sweep_tells_when_its_profile_misses_rail_2(doc):
    profile = _curve((0, 0, 0), (0, 5, 3), (0, 10, 0))
    rails = [_put(doc, Part.makeLine(V(0, y, 0), V(40, y, 0)))
             for y in (0, 10, 12)]
    for rail, missed in ((rails[1], False), (rails[2], True)):
        out = Tool(doc, "sweep_explicit", Mode="2 rails", Rail1=rails[0],
                   Profile=_put(doc, profile), Rail2=rail)
        assert ("profile-off-rail" in out.keys) == missed


def test_a_blend_without_support_says_so(doc):
    ends = [_put(doc, Part.makePlane(10, 10, V(0, y, z)), edge)
            for y, z, edge in ((0, 0, "Edge2"), (20, 5, "Edge4"))]
    out = Tool(doc, "blend_surface", Curve1=ends[0], Curve2=ends[1],
               Continuity1="G1 Tangent", Continuity2="G0 Position")
    assert out.finding.startswith("Curve 1: no support is given")


@pytest.mark.parametrize("edge", range(1, 7))
def test_extend_beside_an_inside_corner(doc, edge):
    flat = Part.makePlane(10, 10).cut(
        Part.makeBox(4, 4, 4, V(6, 6, -1))).Faces[0]
    length = flat.Edges[edge - 1].Length
    out = Tool(doc, "extend", Boundary=_put(doc, flat, f"Edge{edge}"),
               Length="1 mm", Propagation="None")
    assert len(out.shape.Faces) == 1 and out.shape.isValid()
    assert out.shape.Area == pytest.approx(84 + length)


def test_extend_a_curved_face_with_an_inside_corner(doc):
    face = _waves().cut(Part.makeBox(40, 40, 40, V(12, 7, -5))).Faces[0]
    out = Tool(doc, "extend", Boundary=_put(doc, face, "Edge1"),
               Mode="Natural", Length="3 mm", Propagation="None")
    assert len(out.shape.Faces) == 1 and out.shape.isValid()
    assert out.shape.Area == pytest.approx(face.Area + 75, rel=0.01)
