"""Surface Fillet with GenSurf's own rolling ball: three supports, contact
lines, spines, conics, supports that do not meet, and the ends."""

import math

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_surface_fillet

V = App.Vector
FLOOR = Part.makePlane(100, 50)
WALL = Part.Face(Part.makePolygon([V(0, 0, 0), V(100, 0, 0), V(100, 0, 50),
                                   V(0, 0, 50), V(0, 0, 0)]))
CORNER = {"ReverseSide1": True}   # the fillet inside the two


def _add(doc, shape):
    item = doc.addObject("Part::Feature", "Base")
    item.Shape = shape
    return item


def _fillet(doc, first, second, third=None, line=None, spine=None,
            **options):
    fillet = make_surface_fillet(doc)
    links = {"Support1": first, "Support2": second, "Support3": third,
             "ContactLine": line, "Spine": spine}
    for name, shape in links.items():
        if shape is not None:
            setattr(fillet, name, (_add(doc, shape), []))
    if third is not None:
        fillet.Touching = "Three supports"
    if line is not None:
        fillet.Size = "Contact line"
    for name, value in options.items():
        setattr(fillet, name, value)
    doc.recompute()
    return fillet


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _good(fillet, faces=None):
    assert fillet.isValid(), fillet.Proxy.issues()
    assert fillet.Shape.isValid()
    if faces is not None:
        assert len(fillet.Shape.Shells) == 1
        assert len(fillet.Shape.Faces) == faces
    return fillet.Shape


def _new(fillet):
    """The faces of the fillet itself: those that are on no support."""
    supports = [link[0].Shape for link in (
        fillet.Support1, fillet.Support2) if link]
    return [face for face in fillet.Shape.Faces if all(
        Part.Vertex(_middle(face)).distToShape(s)[0] > 1e-4
        for s in supports)]


def _middle(face):
    a, b, c, d = face.ParameterRange
    for x in (0.5, 0.4, 0.6, 0.3, 0.7):
        u, v = a + x * (b - a), c + x * (d - c)
        if face.isPartOfDomain(u, v):
            return face.valueAt(u, v)
    raise AssertionError("no place on the face")


def _touches(fillet, supports, within=2e-3):
    """Where the fillet meets what is left of its supports, both have the
    same tangent plane."""
    shape = fillet.Shape
    count = 0
    for edge in shape.Edges:
        faces = shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2 or edge.Degenerated:
            continue
        for share in (0.1, 0.5, 0.9):
            a, b = edge.ParameterRange
            point = edge.valueAt(a + share * (b - a))
            first, second = (face.normalAt(*face.Surface.parameter(point))
                             for face in faces)
            assert first.cross(second).Length < within
        count += 1
    assert count >= supports


def _sections(face, normal_at):
    """(radius, off) of sections of a face across v: how far points on it
    are from a circle through three of them, as a share of the radius."""
    a, b, c, d = face.ParameterRange
    for v in np.linspace(c, d, 9)[1:-1]:
        points = [face.valueAt(a + (b - a) * x, v)
                  for x in (0.0, 0.2, 0.5, 0.8, 1.0)]
        circle = Part.Circle(points[0], points[2], points[4])
        off = max(abs(p.distanceToPoint(circle.Location) - circle.Radius)
                  for p in points)
        yield circle, off / circle.Radius, normal_at(v)


# -- against the kernel, and against formulas -----------------------------


@pytest.mark.parametrize("side1", (False, True))
@pytest.mark.parametrize("side2", (False, True))
@pytest.mark.parametrize("second", (
    Part.makeCylinder(20, 60, V(0, 0, -25)).Faces[0],
    Part.Face(Part.makePolygon([V(-70, -20, -50), V(50, -20, -50),
                                V(70, 20, 50), V(-50, 20, 50),
                                V(-70, -20, -50)]))))
def test_the_ball_agrees_with_the_kernel(doc, second, side1, side2):
    first = Part.makePlane(120, 120, V(-60, -60, 0))
    sides = {"ReverseSide1": side1, "ReverseSide2": side2, "Radius": "4 mm"}
    kernel = _good(_fillet(doc, first, second, **sides), 3)
    # what the spine, or the ends, ask for is done by the ball
    own = _good(_fillet(doc, first, second, Ends="Straight", **sides), 3)
    assert own.Area == pytest.approx(kernel.Area, rel=1e-6)
    # (at slanted borders, the ends differ a little)
    assert own.CenterOfMass.distanceToPoint(kernel.CenterOfMass) < 0.01


def test_a_ring_has_the_area_of_the_torus(doc):
    tube = Part.makeCylinder(20, 50).Faces[0]
    plane = Part.makePlane(120, 120, V(-60, -60, 0))
    fillet = _fillet(doc, plane, tube, Radius="4 mm", Ends="Straight")
    _good(fillet, 3)
    face, = _new(fillet)
    exact = 2 * math.pi * 4 * (24 * math.pi / 2 - 4)
    assert face.Area == pytest.approx(exact, rel=1e-6)
    assert any(edge.isSeam(face) for edge in face.Edges)


def test_every_crossing_of_two_tubes_gets_its_fillet(doc):
    big = Part.makeCylinder(20, 120, V(0, 0, -60)).Faces[0]
    small = Part.makeCylinder(12, 120, V(-60, 5, 0), V(1, 0, 0)).Faces[0]
    fillet = _fillet(doc, big, small, Radius="3 mm", Ends="Straight")
    shape = _good(fillet, 5)
    assert len(_new(fillet)) == 2
    _touches(fillet, 4)
    for face in _new(fillet):   # and the contact lines are on the tubes
        for edge in face.Edges:
            if edge.isSeam(face):
                continue
            for p in edge.discretize(20):
                assert min(abs(math.hypot(p.x, p.y) - 20),
                           abs(math.hypot(p.y - 5, p.z) - 12)) < 1e-4
    assert shape.Area > 20000


# -- supports that do not meet --------------------------------------------


def _roof(up=20.0, rise=20.0):
    return Part.Face(Part.makePolygon([
        V(0, 0, up), V(100, 0, up), V(100, 50, up + rise),
        V(0, 50, up + rise), V(0, 0, up)]))


def test_supports_that_do_not_meet(doc):
    fillet = _fillet(doc, FLOOR, _roof(), Radius="14 mm",
                     ReverseSide1=True)
    _good(fillet, 3)
    _touches(fillet, 2)
    face, = _new(fillet)
    for circle, off, _v in _sections(face, lambda v: None):
        assert circle.Radius == pytest.approx(14, rel=1e-6) and off < 1e-6


@pytest.mark.parametrize("radius, words", (
    (5, "10 mm at the least"), (30, "19 mm is the most")))
def test_it_says_which_radius_would_do(doc, radius, words):
    fillet = _fillet(doc, FLOOR, _roof(), Radius=radius, ReverseSide1=True)
    issue = fillet.Proxy.issues()[0]
    assert issue.key == "fillet-no-contact"
    number = float(issue.message.split("about ")[1].split(" mm")[0])
    assert number == pytest.approx(float(words.split()[0]), abs=0.5)
    assert words.split("mm ")[1] in issue.message


def test_it_says_which_side_would_do(doc):
    fillet = _fillet(doc, FLOOR, _roof(), Radius="14 mm")
    issue = fillet.Proxy.issues()[0]
    assert issue.key == "fillet-other-side"
    assert issue.faulty_properties == ("ReverseSide1",)
    fillet.ReverseSide1 = True
    doc.recompute()
    _good(fillet, 3)


# -- three supports -------------------------------------------------------


def _box_sides(width=12.0, high=30.0):
    box = Part.makeBox(100, width, high)
    at = {tuple(round(x) for x in face.normalAt(0, 0)): face
          for face in box.Faces}
    return at[0, -1, 0], at[0, 1, 0], at[0, 0, 1]


def test_a_rib_gets_a_round_top(doc):
    fillet = _fillet(doc, *_box_sides())
    shape = _good(fillet, 3)
    assert shape.Area == pytest.approx(100 * (48 + 6 * math.pi), rel=1e-7)
    assert shape.optimalBoundingBox(False).ZMax == pytest.approx(
        30, abs=1e-5)
    _touches(fillet, 2)
    assert "Radius 6 mm" in fillet.Proxy.finding


@pytest.mark.parametrize("scale", (0.01, 1.0, 1000.0))
def test_the_size_of_the_model_does_not_matter(doc, scale):
    sides = [face.scaled(scale) for face in _box_sides()]
    shape = _good(_fillet(doc, *sides), 3)
    assert shape.Area == pytest.approx(
        100 * (48 + 6 * math.pi) * scale ** 2, rel=1e-6)


def _wavy_rib():
    def curve(*points):
        out = Part.BSplineCurve()
        out.interpolate([V(*p) for p in points])
        return out.toShape()
    first = curve((0, 0, 0), (30, 8, 0), (70, -6, 0), (100, 0, 0))
    second = curve((0, 12, 0), (30, 24, 0), (70, 10, 0), (100, 18, 0))
    walls = first.extrude(V(0, 0, 30)), second.extrude(V(0, 3, 30))
    tops = [max(w.Edges, key=lambda e: e.BoundBox.ZMin) for w in walls]
    return (*walls, Part.makeRuledSurface(*tops))


def test_the_radius_follows_three_supports(doc):
    sides = _wavy_rib()
    fillet = _fillet(doc, *sides)
    _good(fillet, 3)
    _touches(fillet, 2)
    face, = _new(fillet)
    radii = []
    for circle, off, _v in _sections(face, lambda v: None):
        assert off < 1e-5
        ring = circle.toShape()
        for side in sides:   # the circle touches all three
            assert ring.distToShape(side)[0] < 1e-4 * circle.Radius
        radii.append(circle.Radius)
    assert max(radii) > 1.2 * min(radii)


def test_an_arc_stands_up_where_the_radius_changes(doc):
    """Walls that open up touch the growing ball a little behind its
    centre. An arc through such places can lean over along the fillet."""
    near = Part.Face(Part.makePolygon([
        V(0, 0, 0), V(100, -2, 0), V(100, -2, 30), V(0, 0, 30), V()]))
    far = Part.Face(Part.makePolygon([
        V(0, 12, 0), V(100, 15, 0), V(100, 14.9, 30), V(0, 11.9, 30),
        V(0, 12, 0)]))
    top = Part.makePlane(100, 30, V(0, -8, 30))
    fillet = _fillet(doc, near, far, top)
    _good(fillet, 3)
    _touches(fillet, 2)
    face, = _new(fillet)
    for circle, off, _v in _sections(face, lambda v: None):
        assert off < 1e-5
        assert circle.Axis.cross(V(1, 0, 0)).Length < 0.05
        assert circle.toShape().distToShape(top)[0] < 1e-4


def test_three_supports_need_the_third(doc):
    first, second, top = _box_sides()
    fillet = _fillet(doc, first, second, Touching="Three supports")
    assert fillet.Shape.isNull()
    fillet.Support3 = (_add(doc, top), [])
    doc.recompute()
    _good(fillet, 3)


def test_there_can_be_several_places_for_a_ball(doc):
    big = Part.makeCylinder(20, 120, V(0, 0, -60)).Faces[0]
    small = Part.makeCylinder(9, 120, V(-60, 0, 0), V(1, 0, 0)).Faces[0]
    plane = Part.makePlane(200, 200, V(-100, -100, 12), V(0.2, 0.1, 1))
    fillet = _fillet(doc, big, small, plane, JoinSupport1=False,
                     JoinSupport2=False)
    assert fillet.isValid()
    count = fillet.Proxy.solutions
    assert count > 1 and f"Solution 0 of 0 to {count - 1}" in \
        fillet.Proxy.finding
    assert "Solution" not in fillet.Proxy.unused(fillet)
    sizes = []
    for number in range(count):
        fillet.Solution = number
        doc.recompute()
        sizes.append(fillet.Shape.Area)
    assert len({round(size, 3) for size in sizes}) == count
    one = _fillet(doc, *_box_sides())
    assert "Solution" in one.Proxy.unused(one)


def test_no_ball_between_three_supports(doc):
    first, second, _top = _box_sides()
    far = Part.makePlane(5, 5, V(300, 300, 300))
    fillet = _fillet(doc, first, second, far)
    assert _keys(fillet) == ["fillet-no-contact"]


# -- contact lines --------------------------------------------------------


def _line(*points):
    if len(points) == 2:
        return Part.makeLine(V(*points[0]), V(*points[1]))
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def test_a_contact_line_gives_the_radius(doc):
    fillet = _fillet(doc, FLOOR, WALL, line=_line((0, 8, 0), (100, 8, 0)),
                     **CORNER)
    shape = _good(fillet, 3)
    assert shape.Area == pytest.approx(
        50 * 200 - 1600 + 400 * math.pi, rel=1e-7)


@pytest.mark.parametrize("swapped", (False, True))
def test_the_fillet_touches_along_a_wavy_line(doc, swapped):
    line = _line((0, 8, 0), (30, 12, 0), (60, 6, 0), (100, 10, 0))
    first, second = (WALL, FLOOR) if swapped else (FLOOR, WALL)
    fillet = _fillet(doc, first, second, line=line,
                     **{f"ReverseSide{2 if swapped else 1}": True})
    _good(fillet, 3)
    _touches(fillet, 2)
    face, = _new(fillet)
    for p in line.discretize(40):
        assert Part.Vertex(p).distToShape(face)[0] < 1e-4
    # the exact area, from sections in planes of the line's points
    places = np.array([tuple(p) for p in line.discretize(4001)])
    turn = np.linspace(0, math.pi / 2, 201)
    grid = np.stack((
        np.repeat(places[:, :1], len(turn), axis=1),
        places[:, 1:2] * (1 - np.sin(turn)),
        places[:, 1:2] * (1 - np.cos(turn))), axis=2)
    across = np.cross(grid[1:, 1:] - grid[:-1, :-1],
                      grid[1:, :-1] - grid[:-1, 1:])
    exact = np.linalg.norm(across, axis=2).sum() / 2
    assert face.Area == pytest.approx(exact, rel=1e-5)


@pytest.mark.parametrize("seed", range(10))
def test_rounding_leaves_no_edge_without_length(doc, seed):
    """The same a few millionths of a millionth away: an end of the fillet
    then lies just short of, or beyond, the end of its contact line."""
    near = np.random.default_rng(seed).uniform(-1e-10, 1e-10, (4, 2))
    line = _line(*((x + dx, y + dy, 0) for (x, y), (dx, dy) in zip(
        ((0, 8), (30, 12), (60, 6), (100, 10)), near)))
    fillet = _fillet(doc, WALL, FLOOR, line=line, ReverseSide2=True)
    shape = _good(fillet, 3)
    assert min(edge.Length for edge in shape.Edges) > 1.0


def test_a_short_contact_line_goes_straight_on(doc):
    fillet = _fillet(doc, FLOOR, WALL, line=_line((20, 8, 0), (70, 8, 0)),
                     **CORNER)
    shape = _good(fillet, 3)
    assert shape.Area == pytest.approx(
        50 * 200 - 1600 + 400 * math.pi, rel=1e-7)


def test_a_contact_ring_around_a_tube(doc):
    tube = Part.makeCylinder(20, 50).Faces[0]
    plane = Part.makePlane(120, 120, V(-60, -60, 0))
    ring = Part.Ellipse(V(), 32, 26).toShape()
    fillet = _fillet(doc, plane, tube, line=ring)
    _good(fillet, 3)
    _touches(fillet, 2)
    assert "6 mm to 12 mm" in fillet.Proxy.finding


def test_a_contact_ring_may_pass_beyond_the_support(doc):
    """It is cut as far as the ring is on it, wherever that is."""
    tube = Part.makeCylinder(20, 50).Faces[0]
    plane = Part.makePlane(100, 50, V(-50, -28, 0))
    for turn in range(0, 360, 60):
        ring = Part.Circle(V(), V(0, 0, 1), 26).toShape()
        ring.rotate(V(), V(0, 0, 1), turn)
        fillet = _fillet(doc, plane, tube, line=ring)
        _good(fillet)
        assert _keys(fillet) == []
        assert len(fillet.Shape.Faces) == 3


def test_a_spine_of_tiny_straight_pieces_counts_as_smooth(doc):
    """Sections made by the kernel often are like that."""
    tube = Part.makeCylinder(20, 50).Faces[0]
    plane = Part.makePlane(120, 120, V(-60, -60, 0))
    circle = Part.Circle(V(), V(0, 0, 1), 20).toShape()
    ring = Part.makePolygon(circle.discretize(181))
    fillet = _fillet(doc, plane, tube, Radius="4 mm", spine=ring)
    _good(fillet, 3)
    face, = _new(fillet)
    assert face.Area == pytest.approx(
        2 * math.pi * 4 * (24 * math.pi / 2 - 4), rel=1e-5)


def test_a_spine_that_bends_too_tightly(doc):
    """Its sections would cross each other: it ends there, and says so."""
    spine = Part.Arc(V(0, 0, 4), V(50, 0, -6), V(100, 0, 4)).toShape()
    tight = Part.BSplineCurve()
    tight.interpolate([V(*p) for p in (
        (0, 0, 0), (35, 0, 0), (50, 9, 0), (65, 0, 0), (100, 0, 0))])
    good = _fillet(doc, FLOOR, WALL, spine=spine, Radius="6 mm", **CORNER)
    assert _keys(good) == []
    fillet = _fillet(doc, FLOOR, WALL, spine=tight.toShape(),
                     Radius="12 mm", **CORNER)
    assert "spine-tight" in _keys(fillet)


def test_long_contact_lines_are_exact_on_the_supports(doc):
    """What the kernel makes of a long line in the parameters of a face can
    be a quarter of a millimetre off; such edges have a large tolerance."""
    cone = Part.makeCone(22, 6, 80, V(0, 0, -40)).Faces[0]
    ring = Part.makeTorus(30, 9).Faces[0]
    ring.Placement = App.Placement(V(-6, 9, 3), App.Rotation(
        V(0.4, 1, 0.2), 65))
    spine = cone.section(ring)
    wires = [Part.Wire(w) for w in Part.sortEdges(spine.Edges)]
    wire = max(wires, key=lambda w: w.Length)
    for flips in ((False, False), (False, True), (True, False),
                  (True, True)):
        fillet = _fillet(doc, cone, ring, spine=wire, Radius="2 mm",
                         ReverseSide1=flips[0], ReverseSide2=flips[1])
        if fillet.isValid():
            assert max(e.Tolerance for e in fillet.Shape.Edges) < 1e-3


def test_a_contact_line_has_to_be_on_a_support(doc):
    fillet = _fillet(doc, FLOOR, WALL, line=_line((0, 8, 3), (100, 8, 3)),
                     **CORNER)
    assert _keys(fillet) == ["line-off"]
    assert "3 mm" in fillet.Proxy.issues()[0].message


# -- a spine --------------------------------------------------------------


def test_sections_are_square_to_the_spine(doc):
    spine = _line((0, 0, 0), (50, 4, 0), (100, 0, 0))
    fillet = _fillet(doc, FLOOR, WALL, spine=spine, Radius="6 mm", **CORNER)
    _good(fillet, 3)
    face, = _new(fillet)
    for circle, off, _v in _sections(face, lambda v: None):
        assert circle.Radius == pytest.approx(6, rel=1e-5) and off < 1e-5
        place = spine.valueAt(spine.Curve.parameter(circle.Location))
        way = spine.tangentAt(spine.Curve.parameter(circle.Location))
        assert abs((circle.Location - place).normalize() * way) < 1e-4
        assert circle.Axis.cross(way).Length < 1e-4


def test_a_round_spine_makes_the_ring_of_the_ball(doc):
    tube = Part.makeCylinder(20, 50).Faces[0]
    plane = Part.makePlane(120, 120, V(-60, -60, 0))
    fillet = _fillet(doc, plane, tube, Radius="4 mm",
                     spine=Part.Circle(V(), V(0, 0, 1), 20).toShape())
    _good(fillet, 3)
    face, = _new(fillet)
    assert face.Area == pytest.approx(
        2 * math.pi * 4 * (24 * math.pi / 2 - 4), rel=1e-6)


def test_a_spine_with_a_corner_is_refused(doc):
    corner = Part.makePolygon([V(0, 0, 0), V(50, 20, 0), V(100, 0, 0)])
    fillet = _fillet(doc, FLOOR, WALL, spine=corner, **CORNER)
    assert _keys(fillet) == ["curve-corner"]


# -- sections -------------------------------------------------------------


@pytest.mark.parametrize("fullness", (0.2, 0.5, 0.8))
def test_a_conic_goes_through_its_shoulder(doc, fullness):
    fillet = _fillet(doc, FLOOR, WALL, Radius="10 mm", Section="Conic",
                     ConicParameter=fullness, **CORNER)
    _good(fillet, 3)
    _touches(fillet, 2)
    # from half-way between the contact lines towards the corner
    here = 5 * (1 - fullness)
    spot = Part.Vertex(V(50, here, here))
    assert spot.distToShape(fillet.Shape)[0] < 1e-6


def test_a_conic_cannot_turn_by_half_a_circle(doc):
    fillet = _fillet(doc, *_box_sides(), Section="Conic")
    assert _keys(fillet) == ["fillet-conic"]


@pytest.mark.parametrize("what", ("apart", "three", "line"))
def test_sides_that_continue_the_curvature(doc, what):
    options = {"Continuity": "Curvature"}
    if what == "apart":
        fillet = _fillet(doc, FLOOR, _roof(), Radius="10 mm",
                         ReverseSide1=True, **options)
    elif what == "three":
        fillet = _fillet(doc, *_wavy_rib(), **options)
    else:
        fillet = _fillet(doc, FLOOR, WALL, line=_line(
            (0, 8, 0), (30, 12, 0), (60, 6, 0), (100, 10, 0)), **options,
            **CORNER)
    _good(fillet, 3)
    _touches(fillet, 2)
    assert "Arc in the middle" in fillet.Proxy.finding
    face, = _new(fillet)
    surface, v = face.Surface, sum(face.ParameterRange[2:]) / 2
    line = surface.vIso(v)
    at = [line.curvature(u) for u in (0.0, 0.5, 1.0)]
    assert at[0] < 0.03 * at[1] and at[2] < 0.03 * at[1]


# -- the ends -------------------------------------------------------------


SHORT = Part.makePlane(60, 50, V(20, 0, 0))


@pytest.mark.parametrize("ends, low, high", (
    ("Shortest", 20, 80), ("Longest", 0, 100), ("Straight", 0, 100),
    ("Smooth", 0, 100)))
def test_where_one_support_ends_first(doc, ends, low, high):
    fillet = _fillet(doc, SHORT, WALL, Radius="5 mm", Ends=ends, **CORNER)
    _good(fillet, 3)
    face, = _new(fillet)
    box = face.optimalBoundingBox(False)
    assert box.XMin == pytest.approx(low, abs=1e-5)
    assert box.XMax == pytest.approx(high, abs=1e-5)
    square = 2.5 * math.pi * (high - low)
    if ends in ("Shortest", "Longest"):
        assert face.Area == pytest.approx(square, rel=1e-6)
    else:
        assert face.Area == pytest.approx(2.5 * math.pi * 80, rel=1e-6)


def test_smooth_ends_go_on_as_the_borders_do(doc):
    slanted = Part.Face(Part.makePolygon([
        V(0, 0, 0), V(100, 0, 0), V(80, 50, 0), V(-10, 50, 0), V(0, 0, 0)]))
    fillet = _fillet(doc, slanted, WALL, Radius="5 mm", **CORNER,
                     JoinSupport1=True, Ends="Smooth", Section="Conic",
                     ConicParameter=0.4)
    _good(fillet, 3)
    face, = _new(fillet)
    ends = [e for e in face.Edges if e.Length < 15]
    assert len(ends) == 2
    for edge in ends:
        tips = [(edge.valueAt(t), edge.tangentAt(t))
                for t in edge.ParameterRange]
        for point, way in tips:
            border = V(0, 0, 1) if abs(point.y) < 1e-6 else (
                V(-10, 50, 0) if point.x < 50 else V(-20, 50, 0))
            assert way.cross(border.normalize()).Length < 1e-3


@pytest.mark.parametrize("first, second, faces", (
    (True, False, 2), (False, True, 2), (False, False, 1)))
def test_supports_may_stay_as_they_are(doc, first, second, faces):
    fillet = _fillet(doc, FLOOR, WALL, Radius="5 mm", JoinSupport1=first,
                     JoinSupport2=second, **CORNER)
    assert fillet.isValid() and len(fillet.Shape.Faces) == faces
    assert fillet.Proxy.hides(fillet) == [
        name for name, cut in (("Support1", first), ("Support2", second))
        if cut]
    assert not _keys(fillet)


def test_each_support_is_cut_up_to_its_own_border(doc):
    low = Part.Face(Part.makePolygon([V(30, 0, 8), V(60, 0, 8), V(60, 0, 40),
                                      V(30, 0, 40), V(30, 0, 8)]))
    fillet = _fillet(doc, FLOOR, low, Radius="12 mm", Ends="Shortest",
                     **CORNER)
    shape = _good(fillet, 3)
    assert shape.Area == pytest.approx(
        100 * 38 + 30 * 28 + 30 * 6 * math.pi, rel=1e-6)


def test_a_ball_that_runs_into_a_support(doc):
    """The fillet then ends inside them. That is said, and they stay."""
    bent = Part.makePolygon([V(0, 0, 0), V(60, 0, 0), V(60, 40, 0)])
    fillet = _fillet(doc, FLOOR, bent.extrude(V(0, 0, 50)), Radius="5 mm",
                     Ends="Straight")
    assert fillet.isValid()
    assert set(_keys(fillet)) == {"support-uncut", "fillet-blocked"}
    along, other = sorted(fillet.Shape.Faces, key=lambda f: f.BoundBox.XMin)
    assert along.optimalBoundingBox(False).XMax == pytest.approx(55, abs=.02)
    assert other.optimalBoundingBox(False).YMin == pytest.approx(5, abs=.02)


# -- a size that changes --------------------------------------------------


@pytest.mark.parametrize("between", ("Smooth", "Straight"))
def test_the_size_changes_between_supports_that_are_apart(doc, between):
    fillet = _fillet(doc, FLOOR, _roof(), Along="Changing",
                     Radius="12 mm", EndRadius="16 mm", Between=between,
                     ReverseSide1=True)
    _good(fillet, 3)
    face, = _new(fillet)
    found = [(c.Location.x, c.Radius) for c, off, _v in _sections(
        face, lambda v: None) if off < 1e-4]
    assert len(found) == 7
    for x, radius in found:
        t = x / 100
        share = t if between == "Straight" else \
            t ** 3 * (10 - 15 * t + 6 * t * t)
        assert radius == pytest.approx(12 + 4 * share, rel=1e-3)
    assert [words for _p, words in fillet.Proxy.marks] == [
        "Start: 12 mm", "End: 16 mm"]
    first, last = (place for place, _w in fillet.Proxy.marks)
    assert first.x < 1 and last.x > 99


def test_the_start_can_be_the_other_end(doc):
    fillet = _fillet(doc, FLOOR, _roof(), Along="Changing",
                     Radius="12 mm", EndRadius="16 mm", ReverseSide1=True,
                     FromOtherEnd=True)
    _good(fillet, 3)
    first, last = (place for place, _w in fillet.Proxy.marks)
    assert first.x > 99 and last.x < 1


def test_a_click_finds_its_place_on_the_fillet(doc):
    fillet = _fillet(doc, FLOOR, _roof(), Along="Changing",
                     Radius="12 mm", EndRadius="16 mm", ReverseSide1=True)
    run, = fillet.Proxy.runs
    assert run.near(V(30, 1, 10))[1] == pytest.approx(0.3, abs=0.01)
    assert fillet.Proxy.size_at(fillet, 0.5) == pytest.approx(14)


def test_a_width_across_supports_that_are_apart(doc):
    fillet = _fillet(doc, FLOOR, _roof(), Size="Width", Width="24 mm",
                     ReverseSide1=True)
    _good(fillet, 3)
    face, = _new(fillet)
    a, b, c, d = face.ParameterRange
    for v in np.linspace(c, d, 7):
        assert face.valueAt(a, v).distanceToPoint(
            face.valueAt(b, v)) == pytest.approx(24, rel=1e-6)


# -- the panel's side -----------------------------------------------------


def test_options_without_an_effect_are_hidden(doc):
    fillet = make_surface_fillet(doc)
    proxy = fillet.Proxy
    assert {"Support3", "ContactLine", "Solution", "ConicParameter"} <= \
        proxy.unused(fillet)
    assert not {"Spine", "Ends", "JoinSupport1"} & proxy.unused(fillet)
    fillet.Size = "Contact line"
    assert "ContactLine" not in proxy.unused(fillet)
    assert {"Radius", "Width", "Along"} <= proxy.unused(fillet)
    assert proxy.required(fillet) == ("Support1", "Support2", "ContactLine")
    fillet.Touching = "Three supports"
    assert {"Radius", "Size", "ContactLine", "ReverseSide1"} <= \
        proxy.unused(fillet)
    assert proxy.required(fillet) == ("Support1", "Support2", "Support3")


def test_it_comes_back_the_same_from_a_file(doc, tmp_path):
    fillet = _fillet(doc, *_box_sides(), Continuity="Curvature")
    area, name = fillet.Shape.Area, fillet.Name
    path = str(tmp_path / "three.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    again = App.openDocument(path)
    try:
        fillet = again.getObject(name)
        fillet.touch()
        again.recompute()
        assert _good(fillet, 3).Area == pytest.approx(area, rel=1e-9)
        assert fillet.Touching == "Three supports"
    finally:
        App.closeDocument(again.Name)


def test_supports_that_have_been_moved(doc):
    fillet = _fillet(doc, *_box_sides())
    plain = fillet.Shape.Area
    place = App.Placement(V(100, -50, 20), App.Rotation(V(1, 2, 3), 77))
    for name in ("Support1", "Support2", "Support3"):
        getattr(fillet, name)[0].Placement = place
    doc.recompute()
    shape = _good(fillet, 3)
    assert shape.Area == pytest.approx(plain, rel=1e-7)
    there = place.multVec(V(50, 6, 30))
    assert Part.Vertex(there).distToShape(shape)[0] < 1e-6
