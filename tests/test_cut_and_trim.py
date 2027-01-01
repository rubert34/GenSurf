"""Cut and Trim with several cutters, with cutters that stop short, and
the choice of what is kept."""

import math

import FreeCAD as App
import Part
import pytest

from conftest import assert_recomputes
from freecad.GenSurf.features import make_split, make_trim
from freecad.GenSurf.features.base import GenSurfError
from freecad.GenSurf.features.cut_extension import cut_through
from freecad.GenSurf.features.cutting import Cut

V = App.Vector
BOTH = ("Picked part", "The rest", "All parts")


def put(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def wave():
    """A free-form surface of 100 x 100."""
    surface = Part.BSplineSurface()
    surface.interpolate(
        [[V(20 * i, 20 * j, 8 * math.sin(i * .7) + 5 * math.cos(j * .6))
          for j in range(6)] for i in range(6)])
    return surface.toShape()


def wall(a, b, z=(-60, 60)):
    """An upright sheet from a to b."""
    return Part.makeLine(V(*a, z[0]), V(*b, z[0])).extrude(
        V(0, 0, z[1] - z[0]))


def along(f):
    """A point on a slanted line across the surface."""
    return -20 + 140 * f, 30 + 40 * f


def cut(doc, element, *cutters, **options):
    obj = make_split(doc)
    obj.Element = (put(doc, element), [])
    obj.Cutters = [(put(doc, c), "") for c in cutters]
    for name, value in options.items():
        setattr(obj, name, value)
    assert_recomputes(doc)
    return obj


def sizes(obj):
    return sorted(round(p.shape.Area or p.shape.Length, 1)
                  for p in obj.Proxy.portions)


def true_area(shape):
    """The kernel's own area is off by up to 0.05 % for a face whose border
    has many pieces."""
    points, triangles = shape.tessellate(0.005)
    return sum((points[j] - points[i]).cross(points[k] - points[i]).Length
               for i, j, k in triangles) / 2


def same_parts(obj, cut_by_a_larger_one):
    mine = sorted(true_area(p.shape) for p in obj.Proxy.portions)
    want = sorted(map(true_area, cut_by_a_larger_one.parts(0)))
    return len(mine) == len(want) and all(
        math.isclose(a, b, rel_tol=1e-5) for a, b in zip(mine, want))


def refused(obj):
    with pytest.raises(GenSurfError) as caught:
        obj.Proxy.build(obj)
    return caught.value


# -- cutters that stop short --------------------------------------------------


@pytest.mark.parametrize("first, last, height", [
    (0.0, 0.6, (-60, 60)), (0.4, 0.6, (-60, 60)), (0.0, 0.855, (-60, 60)),
    (0.0, 1.0, (25, 60))])
def test_a_short_plane_cuts_as_if_it_were_larger(doc, first, last, height):
    """One end inside, both, one that misses by a hair, and one that stops
    above the surface."""
    whole = Cut(wave(), wall(along(0), along(1)))
    obj = cut(doc, wave(), wall(along(first), along(last), height))
    assert len(obj.Proxy.portions) == 2
    for mine, want in zip(obj.Proxy.portions, whole.parts(0)):
        assert mine.shape.isValid()
        assert math.isclose(mine.shape.Area, want.Area, rel_tol=1e-5)
    # the border of the cut lies in the plane of the cutter
    normal = V(-40, 140, 0).normalize()
    on_cut = [e for e in obj.Shape.Edges if abs(
        (e.CenterOfMass - V(*along(0), 0)).dot(normal)) < 5]
    assert on_cut
    for edge in on_cut:
        for p in edge.discretize(9):
            assert abs((p - V(*along(0), 0)).dot(normal)) < 1e-6


def test_a_short_cylinder_and_a_short_free_form_cutter(doc):
    def part(angle):
        return Part.makeCylinder(60, 300, V(0, 0, -150), V(0, 0, 1),
                                 angle).Faces[0]
    assert same_parts(cut(doc, wave(), part(50)), Cut(wave(), part(90)))

    curve = Part.BezierCurve()
    curve.setPoles([V(-10, 20, -60), V(40, 20, -60), V(60, 40, -60),
                    V(90, 150, -60)])
    full = curve.toShape().extrude(V(0, 0, 120))
    curve.segment(0.0, 0.5)
    short = curve.toShape().extrude(V(0, 0, 120))
    assert same_parts(cut(doc, wave(), short), Cut(wave(), full))


def test_short_curves_on_a_surface(doc):
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, Part.makeLine(V(20, 20, 0), V(40, 40, 0)))
    assert sizes(obj) == [5000.0, 5000.0]
    # an arc goes on along its circle
    arc = Part.makeCircle(80, V(), V(0, 0, 1), 20, 60)
    obj = cut(doc, plate, arc)
    assert sizes(obj) == [round(10000 - 1600 * math.pi, 1),
                          round(1600 * math.pi, 1)]
    # on a curved surface it goes straight ahead where it must
    whole = Cut(wave(), wall(along(0), along(1)))
    line, = [e for e in whole.images[0].Edges if e in whole.shared[0]]
    a, b = line.ParameterRange
    obj = cut(doc, wave(), line.Curve.toShape(a + .3 * (b - a),
                                              a + .7 * (b - a)))
    assert len(obj.Proxy.portions) == 2


def test_a_half_plane_cuts_a_tube_all_around(doc):
    """There is no border to run to: the cut meets itself."""
    tube = Part.makeCylinder(20, 100).Faces[0]
    half = Part.Plane(V(0, 0, 50), V(0, 0, 1)).toShape(-30, 10, -30, 30)
    obj = cut(doc, tube, half)
    assert sizes(obj) == [round(2000 * math.pi, 1)] * 2


def test_across_joined_faces(doc):
    faces = Cut(wave(), Part.Plane(V(50, 50, 0), V(.3, 1, 0)).toShape(
        -300, 300, -300, 300)).images[0].Faces
    shell = Part.Shell(faces)
    assert same_parts(cut(doc, shell, wall((60, -10), (60, 60))),
                      Cut(shell, wall((60, -10), (60, 110))))


def test_solids_and_curves(doc):
    box = Part.makeBox(50, 50, 50)
    obj = cut(doc, box, wall((-10, 20), (40, 20), (-10, 60)))
    assert round(obj.Shape.Volume) in (20 * 2500, 30 * 2500)
    line = Part.makeLine(V(), V(100, 0, 0))
    obj = cut(doc, line, wall((30, 5), (30, 40)))
    assert sizes(obj) == [30.0, 70.0]


def test_when_the_cutter_is_really_elsewhere(doc):
    obj = make_split(doc)
    obj.Element = (put(doc, wave()), [])
    obj.Cutters = [(put(doc, wall((120, 0), (140, 100))), "")]
    assert refused(obj).key == "not-cut-through"


def test_extending_can_be_switched_off(doc):
    obj = cut(doc, wave(), wall(along(0), along(.6)))
    obj.ExtendCuts = False
    assert refused(obj).key == "not-cut-through"


def test_nothing_is_added_where_the_cut_goes_through():
    assert not cut_through([wave(), wall(along(0), along(1))]).traces


# -- several cutters ----------------------------------------------------------


def test_strips(doc):
    plate = Part.makePlane(100, 100)
    walls = [wall((x, -10), (x, 110)) for x in (20, 50, 90)]
    obj = cut(doc, plate, *walls)
    assert sizes(obj) == [1000.0, 2000.0, 3000.0, 4000.0]
    found = set()
    for _n in range(4):
        obj.Proxy.pick_next(obj)
        doc.recompute()
        found.add(round(obj.Shape.Area))
    assert found == {1000, 2000, 3000, 4000}
    # in any order
    obj.Cutters = list(reversed(obj.Cutters))
    doc.recompute()
    assert sizes(obj) == [1000.0, 2000.0, 3000.0, 4000.0]


def test_a_cutter_may_end_at_another_one(doc):
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, wall((50, -10), (50, 110)),
              wall((50, 40), (110, 40)))
    assert sizes(obj) == [2000.0, 3000.0, 5000.0]
    for portion in list(obj.Proxy.portions):   # each can be had alone
        obj.Proxy.pick(obj, portion)
        doc.recompute()
        assert math.isclose(obj.Shape.Area, portion.shape.Area)


def test_short_cutters_stop_at_each_other(doc):
    """The second one starts next to the first: it must not run across."""
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, wall((50, 10), (50, 80)), wall((52, 40), (90, 40)))
    assert sizes(obj) == [2000.0, 3000.0, 5000.0]
    # and a corner made of two
    obj = cut(doc, plate, wall((50, -10), (50, 50)),
              wall((50, 50), (110, 50)))
    assert sizes(obj) == [2500.0, 7500.0]


def test_a_useless_cutter_is_named_and_left_out(doc):
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, wall((50, -10), (50, 110)),
              wall((120, 0), (140, 100)))
    issue, = obj.Proxy.issues()
    assert issue.key == "cutter-unused"
    assert obj.Cutters[1][0].Label in str(issue)
    assert sizes(obj) == [5000.0, 5000.0]
    # one that leaves a slit, too
    obj.Cutters = [obj.Cutters[0],
                   (put(doc, wall((60, 40), (80, 40))), "")]
    obj.ExtendCuts = False
    doc.recompute()
    assert [i.key for i in obj.Proxy.issues()] == ["cutter-unused"]
    assert all(len(p.shape.Edges) == 4 for p in obj.Proxy.portions)


# -- what is kept -------------------------------------------------------------


def test_keep_one_part_the_rest_or_all(doc):
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, wall((50, -10), (50, 110)),
              wall((-10, 40), (110, 40)))
    smallest = min(obj.Proxy.portions, key=lambda p: p.shape.Area)
    obj.Proxy.pick(obj, smallest)
    areas, counts = [], []
    for keep in BOTH:
        obj.Keep = keep
        doc.recompute()
        areas.append(round(obj.Shape.Area))
        counts.append(len(obj.Shape.Faces))
    assert areas == [2000, 8000, 10000]
    assert counts == [1, 3, 4]


def test_the_choice_survives_a_change(doc):
    """It is a side, not a place: the cutter may pass the middle of the
    part that was picked."""
    plate = Part.makePlane(100, 100)
    obj = cut(doc, plate, wall((70, -10), (70, 110)))
    left = min(obj.Proxy.portions, key=lambda p: p.shape.CenterOfMass.x)
    obj.Proxy.pick(obj, left)
    for x in (70, 10, 95):
        obj.Cutters[0][0].Shape = wall((x, -10), (x, 110))
        doc.recompute()
        assert math.isclose(obj.Shape.Area, 100 * x)
        assert obj.Shape.BoundBox.XMin == pytest.approx(0, abs=1e-6)


# -- Trim ---------------------------------------------------------------------


def trim(doc, *elements, **options):
    obj = make_trim(doc)
    obj.Elements = [(put(doc, e), "") for e in elements]
    for name, value in options.items():
        setattr(obj, name, value)
    assert_recomputes(doc)
    return obj


def test_trim_three_walls_to_a_corner(doc):
    floor = Part.makePlane(100, 100, V(-50, -50, 0))
    side = wall((0, -50), (0, 50), (-50, 50))
    back = wall((-50, 0), (50, 0), (-50, 50))
    obj = trim(doc, floor, side, back)
    assert len(obj.Proxy.portions) == 12
    for portion in obj.Proxy.portions:   # the corner x, y, z > 0
        box = portion.shape.BoundBox
        if min(box.XMin, box.YMin, box.ZMin) > -1e-6:
            obj.Proxy.pick(obj, portion)
    doc.recompute()
    assert obj.Shape.ShapeType == "Shell"
    assert math.isclose(obj.Shape.Area, 3 * 2500)
    assert len(obj.Shape.Edges) == 9     # three are shared
    found, now = obj.Proxy.choices(obj)
    assert len(found) == 64 and now >= 0


def test_trim_with_a_wall_that_stops_inside(doc):
    """The cut runs on to the border; no surface is added."""
    floor = Part.makePlane(100, 100)
    side = wall((50, -10), (50, 70), (-20, 20))
    obj = trim(doc, floor, side)
    assert sizes(obj) == [1600.0, 1600.0, 5000.0, 5000.0]
    assert math.isclose(obj.Shape.Area, 6600.0)
    obj.ExtendCuts = False
    assert refused(obj).key == "not-cut-through"


def test_trim_waits_for_a_second_element(doc):
    obj = make_trim(doc)
    obj.Elements = [(put(doc, wave()), "")]
    assert_recomputes(doc)
    assert [i.key for i in obj.Proxy.issues()] == ["input-missing"]


# -- files from before --------------------------------------------------------


def restored(obj, removed, added):
    """obj as an older version saved it, opened again."""
    for name in removed:
        obj.setPropertyStatus(name, "-LockDynamic")
        obj.removeProperty(name)
    for kind, name, value in added:
        obj.addProperty(kind, name, "Old", "")
        setattr(obj, name, value)
    obj.Proxy.onDocumentRestored(obj)
    obj.touch()
    obj.Document.recompute()


def test_older_files(doc):
    plate, side = put(doc, Part.makePlane(100, 100)), \
        put(doc, wall((30, 0), (30, 100)))
    new = ("OtherSides", "ExtendCuts")
    kept = []
    for flip in (False, True):
        obj = make_split(doc)
        obj.Element = (plate, [])
        restored(obj, ("Cutters", "Keep", *new), (
            ("App::PropertyLinkSub", "Cutter", (side, ["Face1"])),
            ("App::PropertyBool", "KeepOtherSide", flip)))
        assert list(obj.OtherSides) == [int(flip)]
        assert not hasattr(obj, "KeepOtherSide") and not obj.ExtendCuts
        assert obj.Keep == "Picked part"
        kept.append(round(obj.Shape.Area))
    assert sorted(kept) == [3000, 7000]
    obj = make_trim(doc)
    restored(obj, ("Elements", *new), (
        ("App::PropertyLinkSub", "Element1", (plate, [])),
        ("App::PropertyLinkSub", "Element2", (side, ["Face1"])),
        ("App::PropertyBool", "KeepOtherSide1", True),
        ("App::PropertyBool", "KeepOtherSide2", False)))
    assert list(obj.OtherSides) == [1, 0] and not obj.ExtendCuts
    assert [o.Name for o, _s in obj.Elements] == [plate.Name, side.Name]
    assert round(obj.Shape.Area) in (3000 + 6000, 7000 + 6000)
