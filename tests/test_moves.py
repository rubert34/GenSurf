"""Translate, Rotate, Scale, Symmetry and Reposition."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features as gs

V = App.Vector
TURNED = App.Placement(V(10, 20, 5), App.Rotation(V(1, 2, 3), 50))


def put(doc, shape, name="P"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def dot(doc, *at):
    return put(doc, Part.Vertex(V(*at)), "Dot"), ["Vertex1"]


def rod(doc, a, b):
    return put(doc, Part.makeLine(V(*a), V(*b)), "Rod"), ["Edge1"]


def made(maker, doc, *elements, **values):
    obj = maker(doc)
    obj.Elements = [(e, "") for e in elements]
    for name, value in values.items():
        setattr(obj, name, value)
    doc.recompute()
    return obj


def ok(obj):
    assert "Invalid" not in obj.State, [i.describe() for i in
                                        obj.Proxy.issues()]
    assert obj.Shape.isValid()
    return obj


def keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def near(a, b, tol=1e-9):
    assert (V(a) - V(*b)).Length < tol, (a, b)


def middles(obj):
    return [s.BoundBox.Center for s in obj.Shape.SubShapes]


def kinds(shape):
    return {type(f.Surface).__name__ for f in shape.Faces} | \
        {type(e.Curve).__name__ for e in shape.Edges if not e.Degenerated}


# -- Translate ----------------------------------------------------------------


def test_translate_between_points(doc):
    box = put(doc, Part.makeBox(1, 1, 1))
    obj = ok(made(gs.make_translate, doc, box, Mode="Points",
                  From=dot(doc, 1, 1, 1), Onto=dot(doc, 4, 5, 1)))
    near(obj.Shape.BoundBox.Center, (3.5, 4.5, 0.5))
    assert obj.Proxy.finding.startswith("Distance 5")


def test_translate_along_axes(doc):
    box = put(doc, Part.makeBox(1, 1, 1))
    obj = ok(made(gs.make_translate, doc, box, Mode="X Y Z", X=1, Y=2, Z=3))
    near(obj.Shape.BoundBox.Center, (1.5, 2.5, 3.5))
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement = App.Placement(V(7, 7, 7), App.Rotation(V(0, 0, 1),
                                                              90))
    obj.Axes = (system, [])
    doc.recompute()
    near(obj.Shape.BoundBox.Center, (-1.5, 1.5, 3.5))


def test_translate_several_elements_several_times(doc):
    box = put(doc, Part.makeBox(1, 1, 1))
    ring = put(doc, Part.makeCircle(3))
    obj = ok(made(gs.make_translate, doc, box, ring, Distance=10, Copies=3))
    assert [round(m.z, 6) for m in middles(obj)] == \
        [10.5, 10, 20.5, 20, 30.5, 30]
    obj.Spacing = "To the last copy"
    obj.Result = "Both"
    doc.recompute()
    assert [round(m.z, 4) for m in middles(obj)[::2]] == \
        [0.5, 3.8333, 7.1667, 10.5]
    assert obj.Placement.isIdentity()
    obj.Elements, obj.Copies, obj.Result = [(box, "")], 1, "Moved"
    doc.recompute()
    near(obj.Shape.BoundBox.Center, (0.5, 0.5, 10.5))


def test_moved_elements_follow_their_source(doc):
    box = put(doc, Part.makeBox(1, 1, 1))
    box.Placement = TURNED
    obj = ok(made(gs.make_translate, doc, box, Distance=10, Copies=2))
    near(obj.Shape.Solids[1].CenterOfMass,
         tuple(box.Shape.CenterOfMass + V(0, 0, 20)))
    box.Placement.Base = V()
    doc.recompute()
    near(obj.Shape.Solids[1].CenterOfMass,
         tuple(box.Shape.CenterOfMass + V(0, 0, 20)))


# -- Rotate -------------------------------------------------------------------


def turned(doc, start, end, **values):
    """(where From is after the turn, the feature)"""
    obj = made(gs.make_rotate, doc, start[0], Mode="Onto",
               AxisRef=rod(doc, (0, 0, 0), (0, 0, 1)), From=start, Onto=end,
               **values)
    return ok(obj).Shape, obj


def test_rotate_a_point_behind_a_point(doc):
    shape, obj = turned(doc, dot(doc, 5, 0, 1), dot(doc, 3, 3, 8))
    near(shape.Vertexes[0].Point, (5 / math.sqrt(2), 5 / math.sqrt(2), 1))
    assert obj.Proxy.finding == "Angle 45°"
    obj.Opposite = True
    doc.recompute()
    near(obj.Shape.Vertexes[0].Point, (-5 / math.sqrt(2),
                                       -5 / math.sqrt(2), 1))


def test_rotate_a_point_on_to_a_plane(doc):
    wall = put(doc, Part.makePlane(50, 50, V(3, -25, -25), V(1, 0, 0)))
    shape, obj = turned(doc, dot(doc, 0, 5, 1), (wall, ["Face1"]))
    near(shape.Vertexes[0].Point, (3, 4, 1))
    obj.Opposite = True
    doc.recompute()
    near(obj.Shape.Vertexes[0].Point, (3, -4, 1))
    wall.Placement.Base.x = 9
    doc.recompute()
    assert keys(obj) == ["out-of-reach"]


@pytest.mark.parametrize("end", ("line", "plane"))
def test_rotate_a_line_parallel(doc, end):
    """About a slanting axis, and the line is not square to it."""
    wall = put(doc, Part.makePlane(20, 20, V(0, 0, 0), V(1, 1, 0)))
    target = (wall, ["Face1"]) if end == "plane" else \
        rod(doc, (0, 0, 0), (1, -1, 0))
    for other in (False, True):
        shape, _obj = turned(doc, rod(doc, (4, 0, 0), (9, 1, 0)), target,
                             Opposite=other)
        way = shape.Edges[0].tangentAt(0)
        assert abs(way.dot(V(1, 1, 0))) < 1e-9


def test_rotate_plane_on_to_plane_takes_the_smaller_turn(doc):
    one = put(doc, Part.makePlane(20, 20, V(0, 0, 0), V(1, 0, 0)))
    other = put(doc, Part.makePlane(20, 20, V(0, 0, 0), V(-1, 0.2, 0)))
    shape, obj = turned(doc, (one, ["Face1"]), (other, ["Face1"]))
    normal = shape.Faces[0].normalAt(0, 0)
    assert normal.cross(V(-1, 0.2, 0)).Length < 1e-9
    assert obj.Proxy.finding.startswith("Angle -11.3")


def test_rotate_through_points(doc):
    box = put(doc, Part.makeBox(1, 1, 1))
    obj = ok(made(gs.make_rotate, doc, box, Mode="Points",
                  Centre=dot(doc, 0, 0, 0), From=dot(doc, 2, 0, 0),
                  Onto=dot(doc, 0, 0, 7)))
    near(obj.Shape.BoundBox.Center, (-0.5, 0.5, 0.5))
    obj.Onto = dot(doc, -3, 0, 0)
    doc.recompute()
    assert keys(obj) == ["points-in-line"]


def test_copies_around_the_circle(doc):
    """A whole turn is shared out with the original counted in."""
    obj = made(gs.make_rotate, doc, dot(doc, 1, 0, 0)[0], Angle=360,
               AxisRef=rod(doc, (0, 0, 0), (0, 0, 1)), Copies=3,
               Spacing="To the last copy", Result="Both")
    points = {(round(v.X, 6) + 0.0, round(v.Y, 6) + 0.0)
              for v in ok(obj).Shape.Vertexes}
    assert points == {(1, 0), (0, 1), (-1, 0), (0, -1)}
    obj.Angle = 90
    doc.recompute()
    near(obj.Shape.Vertexes[-1].Point, (0, 1, 0))


def test_what_lies_on_the_axis(doc):
    obj = made(gs.make_rotate, doc, dot(doc, 1, 0, 0)[0], Mode="Onto",
               AxisRef=rod(doc, (0, 0, 0), (0, 0, 1)),
               From=dot(doc, 0, 0, 4), Onto=dot(doc, 1, 1, 1))
    assert keys(obj) == ["pick-unfit"]
    flat = put(doc, Part.makePlane(5, 5))
    obj.From, obj.Onto = dot(doc, 1, 0, 0), (flat, ["Face1"])
    doc.recompute()
    assert keys(obj) == ["pick-unfit"]


# -- Scale --------------------------------------------------------------------


def test_scaling_evenly_keeps_the_kinds(doc):
    block = Part.makeCylinder(5, 20).fuse(Part.makeTorus(20, 3))
    obj = ok(made(gs.make_scale, doc, put(doc, block), Ratio=-2,
                  Reference=dot(doc, 1, 2, 3)))
    assert kinds(obj.Shape) == kinds(block)
    assert obj.Shape.Volume == pytest.approx(8 * block.Volume, rel=1e-9)
    near(obj.Shape.BoundBox.Center, (3, 6, 9 - 2 * block.BoundBox.Center.z),
         1e-6)


def test_scale_to_a_size(doc):
    box = put(doc, Part.makeBox(20, 30, 40))
    obj = ok(made(gs.make_scale, doc, box, Mode="Size", Size=100,
                  Reference=dot(doc, 0, 0, 0),
                  Measure=[dot(doc, 0, 0, 0), dot(doc, 0, 0, 40)]))
    assert obj.Shape.BoundBox.XLength == pytest.approx(50)
    assert "ratio 2.5" in obj.Proxy.finding
    # a slanted edge: with a plane, its height is what gets the size
    obj.Measure = [rod(doc, (0, 0, 0), (30, 0, 40))]
    obj.Reference = (put(doc, Part.makePlane(9, 9)), ["Face1"])
    doc.recompute()
    assert [round(x, 6) for x in (obj.Shape.BoundBox.XLength,
                                  obj.Shape.BoundBox.ZLength)] == [20, 100]
    # and with a line, how far it reaches away from it
    obj.Reference = rod(doc, (0, 0, 0), (0, 0, 1))
    doc.recompute()
    assert [round(x, 4) for x in (obj.Shape.BoundBox.XLength,
                                  obj.Shape.BoundBox.ZLength)] == \
        [round(20 * 100 / 30, 4), 40]
    obj.Measure = [rod(doc, (0, 0, 0), (0, 0, 9))]
    doc.recompute()
    assert keys(obj) == ["pick-unfit"]


def test_scale_by_axis(doc):
    ring = put(doc, Part.makeCircle(5))
    obj = ok(made(gs.make_scale, doc, ring, Mode="X Y Z", RatioX=2,
                  RatioY=0.5, Centre=dot(doc, 5, 0, 0)))
    box = obj.Shape.optimalBoundingBox(False)
    assert [round(x, 5) for x in (box.XMin, box.XMax, box.YMin, box.YMax)] \
        == [-15, 5, -2.5, 2.5]
    obj.RatioY = obj.RatioZ = 2   # all the same: still a circle
    doc.recompute()
    assert kinds(obj.Shape) == {"Circle"}
    obj.RatioZ = 0
    doc.recompute()
    assert keys(obj) == ["ratio-zero"]


def test_scale_in_turned_axes(doc):
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement = TURNED
    edge = Part.makeLine(TURNED.multVec(V(0, 0, 0)),
                         TURNED.multVec(V(1, 1, 1)))
    obj = ok(made(gs.make_scale, doc, put(doc, edge), Mode="X Y Z",
                  Axes=(system, []), RatioX=2, RatioY=3, RatioZ=4))
    near(obj.Shape.Vertexes[1].Point, TURNED.multVec(V(2, 3, 4)))
    near(obj.Shape.Vertexes[0].Point, TURNED.Base)


def test_repeated_scaling(doc):
    obj = ok(made(gs.make_scale, doc, put(doc, Part.makeCircle(1)),
                  Ratio=3, Copies=3, Reference=dot(doc, 0, 0, 0)))
    assert [round(e.Curve.Radius, 9) for e in obj.Shape.Edges] == [3, 9, 27]


# -- Symmetry -----------------------------------------------------------------


def test_mirrored_shapes_keep_their_kinds(doc):
    cup = Part.makeCylinder(5, 20).cut(Part.makeCone(4, 1, 10))
    source = put(doc, cup)
    source.Placement = TURNED
    wall = put(doc, Part.makePlane(50, 50, V(0, 0, 0), V(1, 2, 3)))
    for about in ((wall, ["Face1"]), rod(doc, (1, 2, 3), (5, 5, 5)),
                  dot(doc, 9, 9, 9)):
        obj = ok(made(gs.make_symmetry, doc, source, Reference=about))
        assert kinds(obj.Shape) == kinds(cup)
        assert obj.Shape.Volume == pytest.approx(cup.Volume, rel=1e-9)
        back = ok(made(gs.make_symmetry, doc, obj, Reference=about))
        near(back.Shape.Solids[0].CenterOfMass,
             tuple(source.Shape.Solids[0].CenterOfMass), 1e-7)


def half(tilt):
    """Half an arch that arrives at the plane x = 0 with a tilt."""
    curve = Part.BSplineCurve()
    way = V(math.cos(math.radians(tilt)), 0, math.sin(math.radians(tilt)))
    curve.interpolate([V(-40, 0, 0), V(-20, 0, 14), V(0, 0, 20)],
                      InitialTangent=V(1, 0, 1), FinalTangent=way)
    return curve.toShape()


@pytest.mark.parametrize("tilt", (0, 3))
def test_joined_halves_and_their_angle(doc, tilt):
    middle = put(doc, Part.makePlane(200, 200, V(0, -100, -100),
                                     V(1, 0, 0))), ["Face1"]
    curve = ok(made(gs.make_symmetry, doc, put(doc, half(tilt)),
                    Reference=middle, Result="Joined"))
    assert curve.Shape.ShapeType == "Wire" and len(curve.Shape.Edges) == 2
    sheet = ok(made(gs.make_symmetry, doc, put(
        doc, half(tilt).extrude(V(0, 30, 0))), Reference=middle,
        Result="Joined"))
    assert sheet.Shape.ShapeType == "Shell" and len(sheet.Shape.Faces) == 2
    assert len(sheet.Shape.Edges) == 7   # one of them shared
    for obj in (curve, sheet):
        angle = float(obj.Proxy.finding.split()[-1].rstrip("°"))
        assert angle == pytest.approx(2 * tilt, abs=1e-3)
        assert ("smooth" in obj.Proxy.finding) == (tilt == 0)


def test_joined_solids_are_one(doc):
    box = put(doc, Part.makeBox(10, 10, 10))
    obj = ok(made(gs.make_symmetry, doc, box, Reference=(box, ["Face1"]),
                  Result="Joined"))
    assert obj.Shape.ShapeType == "Solid" and len(obj.Shape.Faces) == 6
    assert obj.Shape.Volume == pytest.approx(2000)


def test_halves_that_do_not_fit(doc):
    plate = put(doc, Part.makePlane(10, 10, V(5, 0, 0)))
    wall = put(doc, Part.makePlane(50, 50, V(0, 0, 0), V(1, 0, 0)))
    obj = ok(made(gs.make_symmetry, doc, plate, Result="Joined",
                  Reference=(wall, ["Face1"])))
    assert keys(obj) == ["halves-apart"] and len(obj.Shape.Faces) == 2
    wall.Placement.Base.x = 8
    doc.recompute()
    assert "halves-cross" in keys(obj)


def test_a_curve_in_the_plane_is_not_doubled(doc):
    path = Part.makePolygon([V(0, 0, 0), V(0, 0, 9), V(5, 0, 9)])
    wall = put(doc, Part.makePlane(50, 50, V(0, 0, 0), V(1, 0, 0)))
    obj = ok(made(gs.make_symmetry, doc, put(doc, path), Result="Joined",
                  Reference=(wall, ["Face1"])))
    assert len(obj.Shape.Edges) == 3


# -- Reposition ---------------------------------------------------------------


def test_reposition(doc):
    a, b = (doc.addObject("Part::LocalCoordinateSystem", n) for n in "AB")
    a.Placement, b.Placement = TURNED, App.Placement(
        V(-5, 0, 9), App.Rotation(V(0, 1, 0), 30))
    box = put(doc, Part.makeBox(1, 2, 3))
    box.Placement = TURNED
    obj = ok(made(gs.make_reposition, doc, box, From=(a, []), Onto=(b, [])))
    near(obj.Shape.CenterOfMass, b.Placement.multVec(V(0.5, 1, 1.5)))
    a.Placement = App.Placement()
    doc.recompute()
    near(obj.Shape.CenterOfMass, (b.Placement * TURNED).multVec(
        V(0.5, 1, 1.5)))
    obj.Onto = (box, ["Face1"])
    doc.recompute()
    assert keys(obj) == ["pick-unfit"]


# -- what is picked -----------------------------------------------------------


def test_axes_of_a_moved_coordinate_system(doc):
    """FreeCAD's axes say nothing themselves about where they are."""
    system = doc.addObject("Part::LocalCoordinateSystem", "Axes")
    system.Placement = App.Placement(V(10, 0, 0), App.Rotation())
    upright = next(f for f in system.OriginFeatures if f.Role == "Z_Axis")
    side = next(f for f in system.OriginFeatures if f.Role == "YZ_Plane")
    source = dot(doc, 0, 0, 0)[0]
    turn = made(gs.make_rotate, doc, source, AxisRef=(upright, []),
                Angle=180)
    flip = made(gs.make_symmetry, doc, source, Reference=(side, []))
    for x in (10, -3):
        system.Placement.Base.x = x
        doc.recompute()
        for obj in (turn, flip):
            near(ok(obj).Shape.Vertexes[0].Point, (2 * x, 0, 0))
    move = ok(made(gs.make_translate, doc, source, Distance=4,
                   DirectionRef=(upright, [])))
    near(move.Shape.Vertexes[0].Point, (0, 0, 4))


@pytest.mark.parametrize("inside", (False, True))
def test_datum_lines_and_planes(doc, inside):
    """A datum line has no ends."""
    line = doc.addObject("Part::DatumLine", "Line")
    line.Placement = App.Placement(V(10, 0, 0), App.Rotation())
    lift = V()
    if inside:
        part = doc.addObject("App::Part", "Box")
        part.addObject(line)
        part.Placement.Base = lift = V(5, 0, 0)
    obj = ok(made(gs.make_rotate, doc, dot(doc, 0, 0, 0)[0], Angle=180,
                  AxisRef=(line, [])))
    near(obj.Shape.Vertexes[0].Point, tuple(V(20, 0, 0) + lift * 2))


def test_files_from_before(doc):
    """One element, and mirror images and scalings as free-form shapes."""
    ball = put(doc, Part.makeSphere(5, V(9, 0, 0)))
    wall = put(doc, Part.makePlane(5, 5, V(0, 0, 0), V(1, 0, 0)))
    for maker, slot in ((gs.make_symmetry, "Reference"),
                        (gs.make_scale, "Reference"),
                        (gs.make_translate, "DirectionRef")):
        obj = maker(doc)
        for name in ("Elements", "Result", "Mode"):
            if hasattr(obj, name):
                obj.removeProperty(name)
        obj.addProperty("App::PropertyLinkSub", "Source", "Old", "")
        obj.Source = (ball, [])
        setattr(obj, slot, (wall, ["Face1"]))
        obj.GenSurfAlgo = 1
        obj.Proxy.onDocumentRestored(obj)
        doc.recompute()
        assert not hasattr(ok(obj), "Source")
        assert [o.Name for o, _s in obj.Elements] == [ball.Name]
        old = {"Sphere"} if slot == "DirectionRef" else {"BSplineSurface"}
        assert {type(f.Surface).__name__ for f in obj.Shape.Faces} == old
        obj.Proxy.upgrade_algorithm(obj)
        doc.recompute()
        if maker is gs.make_symmetry:
            assert kinds(ok(obj).Shape) >= {"Sphere"}


def test_what_a_click_means(doc):
    """An edge or a corner goes by itself, a face stands for the object."""
    from freecad.GenSurf.features.picks import meant
    box = put(doc, Part.makeBox(10, 10, 10), "Box")
    wire = put(doc, Part.makePolygon([V(), V(5, 0, 0), V(5, 5, 0)]), "Wire")
    spot, _sub = dot(doc, 1, 2, 3)
    plane = gs.make_datum_plane(doc)
    plane.PlaneType = "Equation"
    doc.recompute()
    move = gs.make_translate(doc).Proxy
    for source, sub, taken in (
            (box, "Face1", ""), (box, "Edge3", "Edge3"), (box, "", ""),
            (box, "Vertex2", "Vertex2"), (wire, "Edge1", ""),
            (wire, "Vertex1", "Vertex1"), (spot, "Vertex1", ""),
            (plane, "Edge1", ""), (plane, "Face1", "")):
        assert meant(move, "Elements", source, sub) == taken, (
            source.Label, sub)
    nearest = gs.make_nearest_piece(doc).Proxy
    assert meant(nearest, "Source", box, "Edge3") == ""
    assert meant(move, "DirectionRef", box, "Face1") == "Face1"


@pytest.mark.parametrize("sub, kind", [("Edge1", "Edge"),
                                       ("Vertex1", "Vertex")])
def test_an_edge_or_a_corner_moves_by_itself(doc, sub, kind):
    box = put(doc, Part.makeBox(10, 10, 10), "Box")
    box.Placement = TURNED
    doc.recompute()
    for maker, values in (
            (gs.make_translate, {"Distance": 5}),
            (gs.make_rotate, {"AxisRef": rod(doc, (0, 0, 0), (0, 0, 9)),
                              "Angle": 30}),
            (gs.make_scale, {"Reference": dot(doc, 0, 0, 0), "Ratio": 2}),
            (gs.make_symmetry, {"Reference": dot(doc, 0, 0, 0)})):
        obj = maker(doc)
        obj.Elements = [(box, (sub,))]
        for name, value in values.items():
            setattr(obj, name, value)
        doc.recompute()
        ok(obj)
        assert obj.Shape.ShapeType == kind, maker.__name__
        # it follows the box
        before = obj.Shape.BoundBox.Center
        box.Placement.Base += V(0, 0, 3)
        doc.recompute()
        assert (obj.Shape.BoundBox.Center - before).Length > 2.0
