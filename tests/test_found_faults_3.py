"""More cases that once gave a wrong result without a word, or were refused
for no reason, in the older tools."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

V = App.Vector
X, Y, UP = V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)


def _put(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def _line(*ends):
    return Part.makeLine(*(V(*p) for p in ends))


def _path(*points):
    return Part.makePolygon([V(*p) for p in points])


def _plane(doc, position, normal):
    """A plane without end."""
    plane = doc.addObject("App::Plane", "Plane")
    plane.Placement = App.Placement(V(*position),
                                    App.Rotation(UP, V(*normal)))
    return plane, [""]


def _make(doc, kind, **settings):
    """A tool with its settings, built."""
    obj = getattr(features, f"make_{kind}")(doc)
    for name, value in settings.items():
        setattr(obj, name, value)
    doc.recompute()
    return obj


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _points(shape):
    return sorted(tuple(round(x, 6) + 0.0 for x in v.Point)
                  for v in shape.Vertexes)


# -- where two elements meet -------------------------------------------------

@pytest.mark.parametrize("position, normal, at", (
    ((500, 0, 0), (1, 0, 0), 500), ((0, 0, 0), (1, 0, 0), 0),
    ((-3e4, 0, 0), (1, 0, 0), -3e4),
    ((0, 0, 1e4), (0.01, 0, 1), 1e6)))
def test_two_planes_without_end_meet_wherever_they_are(
        doc, position, normal, at):
    out = _make(doc, "intersection", Element1=_plane(doc, position, normal),
                Element2=_plane(doc, (0, 0, 0), (0, 0, 1)))
    assert not _keys(out) and out.Shape.Length > 100
    for end in out.Shape.Vertexes:
        assert end.Z == pytest.approx(0, abs=1e-6)
        assert end.X == pytest.approx(at, abs=1e-6)


def test_planes_that_lie_alike_do_not_meet(doc):
    out = _make(doc, "intersection",
                Element1=_plane(doc, (0, 0, 7), (0, 0, 1)),
                Element2=_plane(doc, (0, 0, 0), (0, 0, 1)))
    assert _keys(out) == ["no-intersection"]


@pytest.mark.parametrize("skew", (False, True))
@pytest.mark.parametrize("height", (0, 2))
def test_lines_that_are_extended_meet_where_they_come_closest(
        doc, skew, height):
    out = _make(doc, "intersection",
                Element1=(_put(doc, _line((0, 0, 0), (10, 0, 0))), "Edge1"),
                Element2=(_put(doc, _line((0, 10, height), (10, 9, height))),
                          "Edge1"),
                ExtendLinear1=True, ExtendLinear2=True,
                NonCoplanarSegments=skew)
    if height and not skew:
        assert _keys(out) == ["no-intersection"]
    else:
        assert _points(out.Shape) == [(100, 0, height / 2)]


@pytest.mark.parametrize("whole, other, at", (
    (Part.Wire([_line((0, 0, 0), (10, 0, 0))]),
     _line((20, -5, 0), (20, 5, 0)), (20, 0, 0)),
    (Part.Shell([Part.makePlane(10, 10)]),
     _line((20, 5, -5), (20, 5, 5)), (20, 5, 0))))
def test_what_consists_of_one_straight_piece_is_extended(
        doc, whole, other, at):
    out = _make(doc, "intersection", Element1=(_put(doc, whole), []),
                Element2=(_put(doc, other), []), ExtendLinear1=True)
    assert _points(out.Shape) == [at]


@pytest.mark.parametrize("how, points", (
    ("Curve", [(0, 0, 0), (5, 0, 0), (8, 0, 0)]),
    ("Points", [(0, 0, 0), (5, 0, 0), (8, 0, 0)])))
def test_a_curve_that_lies_in_a_surface_and_crosses_it_too(doc, how, points):
    curve = _path((0, 0, 0), (5, 0, 0), (5, 0, 5), (8, 0, 5), (8, 0, -5))
    out = _make(doc, "intersection", Element1=(_put(doc, curve), []),
                Element2=(_put(doc, Part.makePlane(40, 40, V(-20, -20, 0))),
                          "Face1"), CurveResult=how)
    assert _points(out.Shape) == points
    assert out.Shape.Length == pytest.approx(5 if how == "Curve" else 0)


# -- borders that do not quite touch -----------------------------------------

def _plate(x, y=0.0, z=0.0):
    return Part.makePlane(10, 10, V(x, y, z))


def _mirrored(doc, *shapes):
    """Joined with the image on the other side of x = 0."""
    return _make(doc, "symmetry", Reference=_plane(doc, (0, 0, 0), (1, 0, 0)),
                 Elements=[(_put(doc, shape), "") for shape in shapes],
                 Result="Joined")


def test_halves_join_over_a_small_gap(doc):
    out = _mirrored(doc, _plate(4e-4))
    assert len(out.Shape.Shells) == 1 and len(out.Shape.Faces) == 2
    assert not _keys(out)
    out = _mirrored(doc, Part.makeBox(10, 10, 10, V(4e-4, 0, 0)))
    assert len(out.Shape.Solids) == 1 and not _keys(out)
    out = _mirrored(doc, _line((4e-4, 0, 0), (5, 5, 0)))
    assert len(out.Shape.Wires) == 1 and len(out.Shape.Edges) == 2


def test_halves_that_only_touch_are_told(doc):
    leaning = Part.Face(_path((0, 0, 0), (10, 0, 0), (10, 10, 0),
                              (0.5, 10, 0), (0, 0, 0)))
    assert _keys(_mirrored(doc, leaning)) == ["halves-apart"]
    assert _keys(_mirrored(doc, _plate(0), _plate(1, 20))) == ["halves-apart"]
    # each half in two pieces, and both of them joined
    assert not _keys(_mirrored(doc, _plate(0), _plate(0, 20)))


@pytest.mark.parametrize("gap", (0.0, 5e-4, 5e-3))
def test_the_border_goes_on_where_a_gap_was_joined(doc, gap):
    joined = _make(doc, "join", MergingDistance="0.01 mm",
                   Elements=[(_put(doc, _plate(x)), "") for x in (
                       0, 10 + gap)])
    free = [i for i, e in enumerate(joined.Shape.Edges, 1)
            if len(joined.Shape.ancestorsOfType(e, Part.Face)) == 1]
    assert len(free) == 6
    for i in free:
        for how in ("Connected", "Whole boundary"):
            out = _make(doc, "boundary_curves", Edge=(joined, [f"Edge{i}"]),
                        Propagation=how).Shape
            assert out.ShapeType == "Wire" and out.isClosed()
            assert out.Length == pytest.approx(60, abs=0.02)
    # and it is cut at the joint or beyond it
    ends = [f"Vertex{i}" for i, v in enumerate(joined.Shape.Vertexes, 1)
            if abs(v.Y) < 1e-6 and abs(v.X - 10) > 1]
    bottom = next(i for i in free
                  if joined.Shape.Edges[i - 1].BoundBox.YMax < 1e-6)
    out = _make(doc, "boundary_curves", Edge=(joined, [f"Edge{bottom}"]),
                Limit1=(joined, [ends[0]]), Limit2=(joined, [ends[1]])).Shape
    assert out.ShapeType == "Wire" and len(out.Edges) == 2
    assert out.Length == pytest.approx(20, abs=0.02)


def test_the_border_goes_on_over_several_joined_gaps(doc):
    """The kernel makes a wire of what it can connect, without the rest."""
    turned = App.Placement(V(7, 3, 2), App.Rotation(V(1, 2, 1), 33))
    plates, x = [], 0
    for width, gap in ((60, 0.03), (35, 0.01), (80, 0.04), (50, 0)):
        plate = Part.makePlane(width, 50, V(x, 0, 0))
        plate.Placement = turned.multiply(plate.Placement)
        plates.append((_put(doc, plate), ""))
        x += width + gap
    joined = _make(doc, "join", Elements=plates, MergingDistance="0.05 mm")
    free = [i for i, e in enumerate(joined.Shape.Edges, 1)
            if len(joined.Shape.ancestorsOfType(e, Part.Face)) == 1]
    for i in free:
        out = _make(doc, "boundary_curves", Edge=(joined, [f"Edge{i}"]),
                    Propagation="Whole boundary").Shape
        assert out.ShapeType == "Wire" and out.isClosed()
        assert len(out.Edges) == 10 and out.isValid()
        assert out.Length == pytest.approx(550, abs=0.2)


# -- what the panel is told --------------------------------------------------

def test_join_tells_which_input_it_left_out(doc):
    plate = _put(doc, _plate(0))
    out = _make(doc, "join", Elements=[(plate, ["Face1", "Face99"])],
                IgnoreErroneous=True)
    assert len(out.Shape.Faces) == 1
    assert _keys(out) == ["input-skipped"]
    assert "Face99" in out.Proxy.issues()[0].message


def test_a_pick_of_several_curves_is_told(doc):
    def two(z):
        return _put(doc, Part.makeCompound([
            _line((0, y, z), (10, y, z)) for y in (0, 20)]))
    one = _put(doc, _line((0, 0, 10), (10, 0, 10)))
    blend = _make(doc, "blend_surface", Curve1=(two(0), []), Curve2=(one, []))
    assert "several-curves" in _keys(blend) and blend.Shape.Faces
    loft = _make(doc, "loft", Sections=[(two(0), ""), (one, "")])
    assert "several-curves" in _keys(loft) and loft.Shape.Faces


def test_loft_tells_that_a_support_in_between_does_nothing(doc):
    plate = _put(doc, _plate(0, z=10))
    loft = _make(doc, "loft", Sections=[
        (_put(doc, _line((0, 0, 0), (10, 0, 0))), ""), (plate, "Edge2"),
        (_put(doc, _line((0, 0, 20), (10, 0, 20))), "")],
        SectionSupports=[(plate, "Face1")], SectionSupportRows=[1],
        SectionContinuities=[0, 1, 0])
    assert "support-in-between" in _keys(loft)


def test_what_was_found_is_forgotten_at_the_next_build(doc):
    one, two = (_put(doc, Part.makeBox(1, 1, 1, V(x, 0, 0))) for x in (0, 5))
    solid = _make(doc, "make_solid", Elements=[(one, ""), (two, "")])
    assert solid.Proxy.finding == "2 separate solids."
    solid.Elements = [(one, "")]
    doc.recompute()
    assert solid.Proxy.finding == ""


# -- what was selected before the tool was started ---------------------------

def _shared_out(doc, tool, *picks):
    from freecad.GenSurf.features.slots import share_out
    slots = _make(doc, tool).Proxy.INPUT_SLOTS
    return {name: [sub for _obj, sub in taken] for name, taken in share_out(
        [(s[0], s[2], s[3], len(s) > 4 and s[4]) for s in slots],
        picks).items()}


def test_each_input_takes_the_first_selected_thing_that_fits(doc):
    box = _put(doc, Part.makeBox(10, 10, 10))
    assert _shared_out(doc, "blend_surface", (box, "Edge1"),
                       (box, "Edge5")) == {
        "Curve1": ["Edge1"], "Curve2": ["Edge5"]}
    assert _shared_out(doc, "bridge_curve", (box, "Vertex1"),
                       (box, "Vertex5")) == {
        "Point1": ["Vertex1"], "Point2": ["Vertex5"]}
    assert _shared_out(doc, "projected_curve", (box, "Face1"),
                       (box, "Edge9")) == {
        "Base": ["Edge9"], "Support": ["Face1"]}
    assert _shared_out(doc, "isoparametric_curve", (box, "Vertex1"),
                       (box, "Face2"), (box, "Face1")) == {
        "Surfaces": ["Face2", "Face1"], "Points": ["Vertex1"]}


def test_whole_objects_go_where_they_fit(doc):
    from freecad.GenSurf.features.slots import share_out
    plate = _put(doc, _plate(0)), ""
    curve = _put(doc, _line((0, 0, 1), (10, 0, 1))), ""
    datum = _plane(doc, (0, 0, 0), (0, 0, 1))[0], ""
    slots = (("Base", ("Edge", "Wire"), False, False),
             ("Support", ("Face", "Shell"), False, False))
    assert share_out(slots, [plate, curve]) == {
        "Base": [curve], "Support": [plate]}
    assert share_out(slots, [datum, curve]) == {
        "Base": [curve], "Support": [datum]}
    # what fits nowhere goes to the input that is needed, which tells why
    assert share_out(slots[:1], [plate]) == {"Base": [plate]}


# -- options without effect --------------------------------------------------

def test_options_that_do_nothing_are_hidden(doc):
    curves = _make(doc, "join", Elements=[
        (_put(doc, _line((0, 0, 0), (1, 0, 0))), "")])
    assert curves.Proxy.unused(curves) == {
        "CheckManifold", "CheckTangency", "AngularThreshold", "Simplify"}
    plates = _make(doc, "join", Elements=[(_put(doc, _plate(0)), "")])
    assert plates.Proxy.unused(plates) == {"AngularThreshold"}
    plates.CheckTangency = True
    assert not plates.Proxy.unused(plates)
    border = _make(doc, "boundary_curves", Propagation="Whole boundary")
    assert border.Proxy.unused(border) == {"Limit1", "Limit2", "CornerAngle"}
    border.Propagation = "Tangent"
    assert not border.Proxy.unused(border)


# -- a surface's own lines ---------------------------------------------------

@pytest.mark.parametrize("point, along, ends", (
    ((15, 5, 0), "V", [(10, 0, 0), (10, 10, 0)]),
    ((15, 5, 0), "U", [(0, 5, 0), (10, 5, 0)]),
    ((-3, 20, 1), "U", [(0, 10, 0), (10, 10, 0)]),
    ((4, 5, 3), "V", [(4, 0, 0), (4, 10, 0)])))
def test_a_line_through_a_point_beside_the_face_is_on_it(
        doc, point, along, ends):
    out = _make(doc, "isoparametric_curve", Where="Points", Lines=along,
                Surfaces=[(_put(doc, _plate(0)), "Face1")],
                Points=[(_put(doc, Part.Vertex(V(*point))), "Vertex1")])
    assert _points(out.Shape) == ends


# -- loft --------------------------------------------------------------------

@pytest.mark.parametrize("ruled", (False, True))
@pytest.mark.parametrize("longer, faces", ((0, 4), (1e-3, 4), (0.5, 6)))
def test_a_loft_has_no_faces_too_narrow_to_see(doc, ruled, longer, faces):
    low, high = (_put(doc, _path(
        (0, 0, z), (10, 0, z), (10, y, z), (0, y, z), (0, 0, z)))
        for z, y in ((0, 20), (10, 20 + longer)))
    out = _make(doc, "loft", Sections=[(low, ""), (high, "")],
                Matching="By length", Ruled=ruled)
    assert len(out.Shape.Faces) == faces
    assert len(out.Shape.Shells) == 1
    for section in (low, high):
        for spot in section.Shape.discretize(50):
            assert out.Shape.distToShape(Part.Vertex(spot))[0] < 1e-6


# -- revolve and extrude -----------------------------------------------------

def _revolved(doc, profile, angle="360 deg"):
    return _make(doc, "revolved_surface", Profile=(_put(doc, profile), []),
                 AxisRef=(_put(doc, _line((0, 0, -5), (0, 0, 5))), "Edge1"),
                 AngleFwd=angle)


@pytest.mark.parametrize("profile", (
    _line((-3, 0, 0), (5, 0, 8)), _line((-3, 0, 0), (5, 0, 0)),
    _path((-3, 0, 0), (0, 0, 3), (5, 0, 8)),
    Part.makeCircle(5, V(2, 0, 0), Y)))
def test_a_profile_that_crosses_its_axis_is_told(doc, profile):
    for angle in ("360 deg", "90 deg"):
        out = _revolved(doc, profile, angle)
        assert _keys(out) == ["profile-crosses-axis"] and out.Shape.isNull()


def test_a_profile_that_touches_its_axis_is_turned(doc):
    out = _revolved(doc, _path((5, 0, 0), (0, 0, 3), (5, 0, 8)))
    assert not _keys(out) and len(out.Shape.Faces) == 2
    assert out.Shape.Area == pytest.approx(
        5 * math.pi * (math.hypot(5, 3) + math.hypot(5, 5)))
    # one part of it on the axis, which gives nothing
    out = _revolved(doc, _path((5, 0, 0), (0, 0, 3), (0, 0, 6), (5, 0, 8)))
    assert not _keys(out) and len(out.Shape.Faces) == 2
    assert _keys(_revolved(doc, _line((0, 0, 0), (0, 0, 3)))) == [
        "profile-on-axis"]


def test_extrude_tells_which_direction_it_took(doc):
    def extruded(profile, **settings):
        return _make(doc, "extruded_surface",
                     Profile=(_put(doc, profile), []), **settings)
    flat = extruded(_path((0, 0, 0), (5, 0, 0), (5, 5, 0)))
    assert not flat.Proxy.finding
    straight = extruded(_line((0, 0, 0), (10, 0, 0)))
    assert "(0, 0, 1)" in straight.Proxy.finding
    assert straight.Shape.Area == pytest.approx(100)
    upright = extruded(_line((0, 0, 0), (0, 0, 10)))
    assert _keys(upright) == ["profile-along-direction"]
    upright.Direction = X
    doc.recompute()
    assert not _keys(upright) and upright.Shape.Area == pytest.approx(100)


# -- the direction that a flat face gives ------------------------------------

def _face_at(box, axis, far):
    """The name of the side of a box of 10 mm, and the way out of it."""
    for i, face in enumerate(box.Shape.Faces, 1):
        if abs(face.CenterOfMass.dot(axis) - far) < 1e-6:
            return f"Face{i}", axis if far else axis.negative()


@pytest.mark.parametrize("axis", (X, Y, UP))
@pytest.mark.parametrize("far", (0, 10))
def test_a_flat_side_of_a_solid_points_out_of_it(doc, axis, far):
    box = _put(doc, Part.makeBox(10, 10, 10))
    side, out = _face_at(box, axis, far)
    spot = _put(doc, Part.Vertex(V(5, 5, 5)))
    moved = _make(doc, "translate", Mode="Direction", Distance="3 mm",
                  Elements=[(spot, "")], DirectionRef=(box, side))
    assert (moved.Shape.Vertexes[0].Point - V(5, 5, 5)
            ).getAngle(out) < 1e-9
    # one that was made before stays where it is, also when it is upgraded
    moved.GenSurfPlaces = 2
    moved.touch()
    doc.recompute()
    before = V(moved.Shape.Vertexes[0].Point)
    assert before.dot(axis) == pytest.approx(8)
    moved.Proxy.upgrade_algorithm(moved)
    doc.recompute()
    assert moved.Shape.Vertexes[0].Point.isEqual(before, 1e-9)


# -- what is picked twice, or not quite where it should be -------------------

def test_a_face_that_is_picked_twice_counts_once(doc):
    plate, box = _put(doc, _plate(0)), _put(doc, Part.makeBox(1, 1, 1))
    healed = _make(doc, "heal", Elements=[(plate, ["Face1", "Face1"]),
                                          (plate, "")])
    assert len(healed.Shape.Faces) == 1
    solid = _make(doc, "make_solid", Elements=[
        (box, [f"Face{i}" for i in range(1, 7)]), (box, ["Face1"])])
    assert solid.Shape.ShapeType == "Solid" and not _keys(solid)
    assert solid.Shape.Volume == pytest.approx(1)


@pytest.mark.parametrize("gap", (5e-4, 9e-4, 2e-3))
def test_a_rail_may_be_as_far_off_as_join_closes(doc, gap):
    loft = _make(doc, "loft", Sections=[
        (_put(doc, _line((0, 0, z), (10, 0, z))), "") for z in (0, 10)],
        Rails=[(_put(doc, _line((0, gap, 0), (0, gap, 10))), "")])
    if gap > 1e-3:
        assert _keys(loft) == ["rail-gap"]
    else:
        assert not _keys(loft) and loft.Shape.Area == pytest.approx(100)
        for x in (0, 10):
            for z in (0, 10):
                assert loft.Shape.distToShape(
                    Part.Vertex(V(x, 0, z)))[0] < 1.1 * gap


def test_a_solid_offset_does_not_cross_itself(doc):
    bend = Part.BSplineCurve()
    bend.interpolate([V(*p) for p in (
        (30, 0, 2), (20, 0, 2), (8, 0, 3), (0, 0, 8), (-8, 0, 8),
        (-12, 0, 0), (-8, 0, -8), (0, 0, -8), (8, 0, -3), (20, 0, -2),
        (30, 0, -2))])
    sheet = _put(doc, bend.toShape().extrude(V(0, 10, 0)).Faces[0])

    def offset(distance):
        return _make(doc, "offset_surface", Source=(sheet, ["Face1"]),
                     Offset=distance, Reverse=True, MakeSolid=True)
    assert _keys(offset("2.5 mm")) == ["offset-too-far"]
    fine = offset("1.5 mm")
    assert not _keys(fine) and len(fine.Shape.Solids) == 1


def test_every_tool_names_the_picked_element_that_is_gone(doc):
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    for kind, prop in (("extract", "Elements"), ("heal", "Elements"),
                       ("join", "Elements"), ("boundary_curves", "Edge")):
        out = _make(doc, kind)
        link = (box, ["Edge99"])
        setattr(out, prop, [link] if "List" in
                out.getTypeIdOfProperty(prop) else link)
        doc.recompute()
        said = [i.message for i in out.Proxy.issues()]
        assert any("Edge99" in text for text in said), (kind, said)


def _turned_over(solid):
    return Part.makeSolid(Part.makeCompound(
        [shell.reversed() for shell in solid.Shells]))


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("inside_out", (False, True))
def test_a_solid_that_is_turned_gets_the_same_fillet(doc, turned, inside_out):
    box = Part.makeBox(20, 20, 20)
    shape = _turned_over(box) if inside_out else box
    source = _put(doc, shape.reversed() if turned else shape)
    made = _make(doc, "edge_fillet", Edges=[(source, ["Edge1"])], Radius=2)
    assert made.Shape.isValid()
    assert made.Shape.Volume == pytest.approx(
        8000 - 20 * 4 * (1 - math.pi / 4), abs=1e-6)


def test_a_solid_from_surfaces_facing_inwards_can_be_rounded(doc):
    box = Part.makeBox(20, 20, 20)
    skin = _put(doc, Part.makeShell([f.reversed() for f in box.Faces]))
    solid = _make(doc, "make_solid", Elements=[(skin, [""])])
    assert solid.Shape.Orientation == "Forward"
    assert solid.Shape.Volume == pytest.approx(8000)
    made = solid.Shape.makeFillet(2, solid.Shape.Edges[:1])
    assert made.isValid() and made.Volume < 8000


def _box_with_a_curved_wall(deep=5):
    wall = Part.BSplineSurface()
    wall.interpolate([[V(x, 35 - deep * ((x - 20) ** 2 / 400 + z * z / 1600),
                         z) for z in (-10, 10, 30, 50)]
                      for x in (-10, 5, 20, 35, 50)])
    solid, = Part.makeBox(40, 40, 40).common(
        wall.toShape().extrude(V(0, -80, 0))).Solids
    return solid, [f"Edge{i + 1}" for i, e in enumerate(solid.Edges)
                   if e.BoundBox.ZMax < 0.01 or e.BoundBox.ZLength > 20]


@pytest.mark.parametrize("deep, more", (
    (5, {}), (5, {"Along": "Changing", "EndRadius": 2}),
    (1, {"Continuity": "Curvature"})))
def test_a_corner_beside_a_curved_face_is_a_piece_of_a_ball(doc, deep, more):
    """The kernel's own patch sags there by some percent of the radius."""
    solid, edges = _box_with_a_curved_wall(deep)
    made = _make(doc, "edge_fillet", Edges=[(_put(doc, solid), edges)],
                 Radius=2, **more)
    assert made.Shape.isValid() and not _keys(made)
    if "Continuity" not in more:
        small = [f for f in made.Shape.Faces if f.Area < 8]
        assert len(small) == 4 and all(isinstance(f.Surface, Part.Sphere) and
                   f.Surface.Radius == pytest.approx(2, rel=1e-4)
                   for f in small)


def test_curvature_in_such_a_corner_works_or_is_refused_in_words(doc):
    solid, edges = _box_with_a_curved_wall()
    made = _make(doc, "edge_fillet", Edges=[(_put(doc, solid), edges)],
                 Radius=2, Continuity="Curvature")
    assert _keys(made) in ([], ["fillet-failed"])


def test_an_older_fillet_keeps_its_corners(doc):
    solid, edges = _box_with_a_curved_wall()
    made = _make(doc, "edge_fillet", Edges=[(_put(doc, solid), edges)],
                 Radius=2)
    made.GenSurfAlgo = 2
    made.touch()
    doc.recompute()
    assert not all(isinstance(f.Surface, Part.Sphere)
                   for f in made.Shape.Faces if f.Area < 8)
