"""Fill: a surface inside a ring of edges that continues its neighbours.

What the surface does at its edges is checked here with the kernel's own
evaluations of the two shapes, not with what the feature says of itself."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf.features import make_fill
from freecad.GenSurf.features.base import WARNING

V = App.Vector


def body(doc, shape, name="body"):
    out = doc.addObject("Part::Feature", name)
    out.Shape = shape
    return out


def curve(points):
    spline = Part.BSplineCurve()
    spline.interpolate([V(*p) for p in points])
    return spline.toShape()


def edge_at(shape, point):
    """Name of the edge that goes through a point."""
    far = [e.distToShape(Part.Vertex(point))[0] for e in shape.Edges]
    return f"Edge{far.index(min(far)) + 1}"


def opening(doc, surface, corners):
    """A surface with a hole between corners given by their parameters:
    (the object, names of the edges of the hole)."""
    flat = App.Base.Vector2d
    line = Part.Geom2d.Line2dSegment
    middles = [surface.value((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
               for a, b in zip(corners, corners[1:] + corners[:1])]
    middle = [sum(c[k] for c in corners) / len(corners) for k in (0, 1)]
    pieces = []
    for (a, b) in zip(corners, corners[1:] + corners[:1]):
        far = [[middle[k] + 1.6 * (p[k] - middle[k]) for k in (0, 1)]
               for p in (a, b)]
        rim = a, b, far[1], far[0]
        piece = Part.Face(surface, Part.Wire([
            line(flat(*p), flat(*q)).toShape(surface)
            for p, q in zip(rim, rim[1:] + rim[:1])]))
        piece.validate()
        pieces.append(piece)
    around = body(doc, Part.Compound(pieces), "around")
    return around, [edge_at(around.Shape, m) for m in middles]


def across(face, point, tangent):
    """Normal of a face at a point, and its curvature across an edge."""
    surface = face.Surface
    u, v = surface.parameter(point)
    normal = surface.normal(u, v)
    way = normal.cross(tangent).normalize()
    one = surface.getDN(u, v, 1, 0), surface.getDN(u, v, 0, 1)
    e, f, g = one[0].dot(one[0]), one[0].dot(one[1]), one[1].dot(one[1])
    p, q = way.dot(one[0]), way.dot(one[1])
    det = e * g - f * f
    a, b = (g * p - f * q) / det, (e * q - f * p) / det
    bend = a * a * surface.getDN(u, v, 2, 0).dot(normal) + \
        2 * a * b * surface.getDN(u, v, 1, 1).dot(normal) + \
        b * b * surface.getDN(u, v, 0, 2).dot(normal)
    return normal, bend


def compared(fill, source, name, shares=(0.1, 0.3, 0.5, 0.7, 0.9)):
    """Worst angle in degrees and difference in curvature, in 1/mm."""
    edge = source.Shape.getElement(name)
    near = next(f for f in source.Shape.Faces
                if any(e.isSame(edge) for e in f.Edges))
    first, last = edge.ParameterRange
    angle = bend = gap = 0.0
    for share in shares:
        at = first + share * (last - first)
        point, tangent = edge.valueAt(at), edge.tangentAt(at)
        gap = max(gap, fill.Shape.distToShape(Part.Vertex(point))[0])
        (n, k), (m, o) = (across(f, point, tangent)
                          for f in (near, fill.Shape.Faces[0]))
        if n.dot(m) < 0:
            m, o = m * -1, -o
        angle = max(angle, math.degrees(math.atan2(n.cross(m).Length,
                                                   n.dot(m))))
        bend = max(bend, abs(k - o))
    return gap, angle, bend


def ball(radius=50.0):
    return Part.makeSphere(radius).Faces[0].Surface


def ring(count, middle=(0.6, 0.5), size=0.35):
    return [(middle[0] + size * math.cos(0.3 + 2 * math.pi * k / count),
             middle[1] + size * math.sin(0.3 + 2 * math.pi * k / count))
            for k in range(count)]


def keys(obj):
    return [i.key for i in obj.Proxy.issues()]


@pytest.mark.parametrize("sides", [3, 4, 5, 7])
@pytest.mark.parametrize("order", [1, 2])
def test_it_continues_the_surface_around_the_hole(doc, sides, order):
    around, names = opening(doc, ball(), ring(sides))
    fill = make_fill(doc)
    setattr(fill, ("", "BoundaryTangent", "BoundaryCurvature")[order],
            [(around, names)])
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    for name in names:
        gap, angle, bend = compared(fill, around, name)
        assert gap < 1e-3 and angle < 0.01
        if order == 2:
            assert bend < 0.02 / 50        # 2 % of the ball's own
    # the ball itself is the calmest continuation, nearly
    points = fill.Shape.tessellate(0.5)[0]
    worst = max(abs(p.Length - 50) for p in points)
    assert worst < (0.02 if order == 2 else 0.3)
    assert len(fill.Proxy.measured) == sides
    assert all(e.good for e in fill.Proxy.measured)


@pytest.mark.parametrize("scale", [1e-3, 1.0, 100.0])
def test_sizes(doc, scale):
    around, names = opening(doc, ball(50 * scale), ring(5))
    fill = make_fill(doc)
    fill.BoundaryCurvature = [(around, names)]
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    worst = max(abs(p.Length - 50 * scale)
                for p in fill.Shape.tessellate(0.5 * scale)[0])
    assert worst < 0.02 * scale


def wavy(x, y):
    return 4 * math.sin(x / 9) + 3 * math.cos(y / 11)


def four_curves(doc):
    corners = [(-15, -12), (18, -14), (16, 15), (-14, 13)]
    edges = []
    for p, q in zip(corners, corners[1:] + corners[:1]):
        flat = [(p[0] + (q[0] - p[0]) * t / 20, p[1] + (q[1] - p[1]) * t / 20)
                for t in range(21)]
        edges.append(curve([(x, y, wavy(x, y)) for x, y in flat]))
    return body(doc, Part.Compound(edges), "ring")


ALL4 = ["Edge1", "Edge2", "Edge3", "Edge4"]


def test_four_sides_or_trimmed(doc):
    """A ring of four gets a surface whose own borders are its edges."""
    fill = make_fill(doc)
    fill.Boundary = [(four_curves(doc), ALL4)]
    areas = {}
    for layout, whole in (("Automatic", True), ("Four Sides", True),
                          ("Trimmed", False)):
        fill.Layout = layout
        doc.recompute()
        face = fill.Shape.Faces[0]
        natural = face.Surface.toShape().Area
        assert fill.Shape.isValid() and not fill.Proxy.issues()
        assert (abs(natural - face.Area) < 1e-6 * natural) == whole
        areas[layout] = face.Area
    assert areas["Automatic"] == pytest.approx(areas["Trimmed"], rel=0.03)


def test_four_sides_of_a_ring_of_five_is_said(doc):
    around, names = opening(doc, ball(), ring(5))
    fill = make_fill(doc)
    fill.BoundaryTangent = [(around, names)]
    fill.Layout = "Four Sides"
    doc.recompute()
    assert fill.Shape.isValid() and keys(fill) == ["layout-not-four"]


def test_a_quarter_of_a_tube_is_a_tube(doc):
    """Two arcs and two lines: nothing calmer than the cylinder."""
    arcs = [Part.makeCircle(20, V(0, 0, z), V(0, 0, 1), 0, 90)
            for z in (0, 30)]
    lines = [Part.makeLine(V(*p, 0), V(*p, 30)) for p in ((20, 0), (0, 20))]
    fill = make_fill(doc)
    fill.Boundary = [(body(doc, Part.Compound(arcs + lines)), ALL4)]
    doc.recompute()
    assert all(abs(math.hypot(p.x, p.y) - 20) < 1e-3
               for p in fill.Shape.Faces[0].tessellate(0.1)[0])
    assert fill.Shape.Area == pytest.approx(math.pi * 10 * 30, rel=1e-5)


def test_flat_ring_with_holes(doc):
    """The largest ring is the outline, whatever the order of the picks."""
    plate = body(doc, Part.Compound([
        Part.makeCircle(4, V(20, 0, 0)),
        Part.makePolygon([V(-30, -20, 0), V(40, -20, 0), V(40, 20, 0),
                          V(-30, 20, 0), V(-30, -20, 0)]),
        Part.makeCircle(6, V(-10, 2, 0))]), "plate")
    fill = make_fill(doc)
    fill.Boundary = [(plate, ["Edge6", "Edge1", "Edge2", "Edge5", "Edge3",
                              "Edge4"])]
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    assert isinstance(fill.Shape.Faces[0].Surface, Part.Plane)
    assert fill.Shape.Area == pytest.approx(
        70 * 40 - math.pi * (16 + 36), rel=1e-9)


def test_hole_inside_a_curved_ring(doc):
    """A hole keeps its own continuity: here it is only passed through."""
    around, names = opening(doc, ball(), ring(5))
    surface = around.Shape.Faces[0].Surface
    flat = App.Base.Vector2d
    hole = Part.Geom2d.Circle2d(flat(0.6, 0.5), 0.08).toShape(surface)
    inner = body(doc, Part.Wire([hole]), "inner")
    fill = make_fill(doc)
    fill.Boundary = [(inner, ["Edge1"])]
    fill.BoundaryCurvature = [(around, names)]
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    assert len(fill.Shape.Faces[0].Wires) == 2
    assert max(abs(p.Length - 50)
               for p in fill.Shape.tessellate(0.2)[0]) < 0.02


def test_two_rings_side_by_side_are_an_error(doc):
    both = body(doc, Part.Compound([Part.makeCircle(4, V(20, 0, 0)),
                                    Part.makeCircle(5, V(-20, 0, 0))]))
    fill = make_fill(doc)
    fill.Boundary = [(both, ["Edge1", "Edge2"])]
    doc.recompute()
    assert keys(fill) == ["ring-apart"]


@pytest.mark.parametrize("gap, closed", [(0.05, True), (0.3, False)])
def test_gaps(doc, gap, closed):
    points = [(0, 0, 0), (40, 0, 0), (40, 30, 4), (0, 30, 0)]
    lines = [Part.makeLine(V(*points[k]), V(*points[(k + 1) % 4]))
             for k in (1, 2, 3)]
    lines.append(Part.makeLine(V(0, 0, 0), V(40 - gap, 0, 0)))
    fill = make_fill(doc)
    fill.Boundary = [(body(doc, Part.Compound(lines)), ALL4)]
    doc.recompute()
    if closed:
        assert fill.Shape.isValid() and not fill.Proxy.issues()
        assert "0.05 mm" in fill.Proxy.finding
        fill.CloseGaps = 0.01
        doc.recompute()
    (issue,) = fill.Proxy.issues()
    assert issue.key == "ring-gap" and f"{gap:g} mm" in issue.message
    assert "0, 0)" in issue.message and len(issue.sub_elements) == 2


def test_open_ring_says_where(doc):
    lines = Part.makePolygon([V(0, 0, 0), V(40, 0, 0), V(40, 30, 0)])
    fill = make_fill(doc)
    fill.Boundary = [(body(doc, lines), ["Edge1", "Edge2"])]
    doc.recompute()
    assert keys(fill)[0] in ("ring-open", "ring-gap")
    assert "(" in fill.Proxy.issues()[0].message


def test_points_and_curves_inside(doc):
    fill = make_fill(doc)
    fill.Boundary = [(four_curves(doc), ALL4)]
    places = V(0, 0, 9), V(6, 3, 7)
    points = body(doc, Part.Compound([Part.Vertex(p) for p in places]))
    line = curve([(-8 + 1.6 * k, 3 * math.sin(k / 2), 8) for k in range(11)])
    for layout in ("Four Sides", "Trimmed"):
        fill.Layout = layout
        fill.PassingCurves = []
        fill.PassingPoints = [(points, ["Vertex1", "Vertex2"])]
        doc.recompute()
        assert not fill.Proxy.issues()
        assert all(fill.Shape.distToShape(Part.Vertex(p))[0] < 1e-4
                   for p in places)
        fill.PassingPoints = []
        fill.PassingCurves = [(body(doc, line), ["Edge1"])]
        doc.recompute()
        assert not fill.Proxy.issues()
        assert max(fill.Shape.distToShape(Part.Vertex(p))[0]
                   for p in line.discretize(40)) < 5e-3


def test_within_is_calmer(doc):
    fill = make_fill(doc)
    fill.Boundary = [(four_curves(doc), ALL4)]
    fill.PassingPoints = [(body(doc, Part.Vertex(V(0, 0, 9))), ["Vertex1"])]
    doc.recompute()
    exact = fill.Shape.Area
    fill.PassWithin = 0.5
    doc.recompute()
    far = fill.Shape.distToShape(Part.Vertex(V(0, 0, 9)))[0]
    assert 0.2 < far <= 0.5 and fill.Shape.Area < exact
    assert not fill.Proxy.issues()


def test_point_outside_the_ring_is_said(doc):
    fill = make_fill(doc)
    fill.Boundary = [(four_curves(doc), ALL4)]
    doc.recompute()
    area = fill.Shape.Area
    fill.PassingPoints = [(body(doc, Part.Vertex(V(40, 0, 0))), ["Vertex1"])]
    doc.recompute()
    assert keys(fill) == ["points-missed"]
    assert fill.Shape.Area == pytest.approx(area, rel=1e-9)


@pytest.mark.parametrize("height", [3.0, -3.0])
def test_bulge_keeps_the_edges(doc, height):
    around, names = opening(doc, ball(), ring(5))
    fill = make_fill(doc)
    fill.BoundaryCurvature = [(around, names)]
    fill.Bulge = height
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    for name in names:
        gap, angle, bend = compared(fill, around, name)
        assert gap < 1e-3 and angle < 0.01 and bend < 0.02 / 50
    moved = [p.Length - 50 for p in fill.Shape.tessellate(0.1)[0]]
    most = max(moved) if height > 0 else min(moved)
    assert most == pytest.approx(height, rel=0.06)
    assert fill.Proxy.unused(fill) == {"PassWithin"}


def test_an_edge_picked_twice_counts_once(doc):
    """In two lists, or as the same line of another object: the higher
    continuity counts, and the panel says so."""
    around, names = opening(doc, ball(), ring(5))
    loose = body(doc, around.Shape.getElement(names[1]).copy(), "loose")
    fill = make_fill(doc)
    fill.BoundaryTangent = [(around, names)]
    doc.recompute()
    area = fill.Shape.Area
    fill.Boundary = [(around, [names[0]]), (loose, ["Edge1"])]
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    assert fill.Shape.Area == pytest.approx(area, rel=1e-9)
    assert "Picked twice" in fill.Proxy.finding
    assert "loose.Edge1" in fill.Proxy.finding
    assert len(fill.Proxy.measured) == 5
    assert all(compared(fill, around, n)[1] < 0.01 for n in names)


def test_a_curve_needs_a_neighbour(doc):
    """An edge of no surface cannot be continued; a face picked as its
    neighbour can."""
    around, names = opening(doc, ball(), ring(4))
    loose = body(doc, Part.Compound(
        [around.Shape.getElement(n).copy() for n in names]), "loose")
    fill = make_fill(doc)
    fill.BoundaryTangent = [(loose, ALL4)]
    doc.recompute()
    assert keys(fill) == ["edge-alone"]
    fill.Supports = [(around, ["Face1", "Face2", "Face3", "Face4"])]
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.issues()
    assert all(compared(fill, around, n)[1] < 0.01 for n in names)


def test_corner_that_cannot_be_smooth_is_named(doc):
    """Two neighbours that lean 2 degrees differently where they meet: both
    are continued away from that corner, and the corner is named."""
    lean = math.tan(math.radians(2))
    flat = [V(0, 0, 0), V(40, 0, 0), V(40, 30, 0), V(0, 30, 0)]
    first = Part.Face(Part.makePolygon(
        [flat[0], flat[1], V(40, -20, 0), V(0, -20, 0), flat[0]]))
    second = Part.Face(Part.makePolygon(
        [flat[1], flat[2], V(60, 30, 20 * lean), V(60, 0, 20 * lean),
         flat[1]]))
    near = body(doc, Part.Compound([first, second]), "near")
    rest = body(doc, Part.makePolygon([flat[2], flat[3], flat[0]]), "rest")
    picks = [edge_at(near.Shape, V(20, 0, 0)), edge_at(near.Shape,
                                                       V(40, 15, 0))]
    fill = make_fill(doc)
    fill.Boundary = [(rest, ["Edge1", "Edge2"])]
    fill.BoundaryTangent = [(near, picks)]
    doc.recompute()
    (issue,) = fill.Proxy.issues()
    assert issue.key == "corner-disagrees" and issue.severity == WARNING
    assert "(40, 0, 0)" in issue.message and "2°" in issue.message
    for name in picks:
        assert compared(fill, near, name, (0.2, 0.5, 0.8))[1] < 0.2


def test_normal_follows_the_neighbour(doc):
    around, names = opening(doc, ball(), ring(5))
    fill = make_fill(doc)
    fill.BoundaryTangent = [(around, names)]
    doc.recompute()
    face = fill.Shape.Faces[0]
    u, v = face.Surface.parameter(around.Shape.Faces[0].Surface.value(.6, .5))
    there = face.valueAt(u, v)
    other = around.Shape.Faces[0]
    assert face.normalAt(u, v).dot(
        other.normalAt(*other.Surface.parameter(there))) > 0.99


@pytest.mark.parametrize("version", [1, 2])
def test_earlier_versions_keep_their_way(doc, version):
    """A fill saved before hides what it does not know, and is still made
    by the kernel's solvers."""
    fill = make_fill(doc)
    fill.Boundary = [(four_curves(doc), ALL4)]
    doc.recompute()
    new = fill.Shape.copy()
    fill.GenSurfAlgo = version
    fill.touch()
    doc.recompute()
    assert fill.Shape.isValid() and not fill.Proxy.measured
    assert "Bulge" in fill.Proxy.unused(fill)
    assert fill.Shape.Faces[0].Surface.UDegree != \
        new.Faces[0].Surface.UDegree or \
        fill.Shape.Faces[0].Surface.NbUPoles != new.Faces[0].Surface.NbUPoles
