"""Split, Trim and Surface Fillet on joined faces, on both sides."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf.features import (make_offset_surface, make_split,
                              make_surface_fillet, make_trim)
from freecad.GenSurf.features.base import GenSurfError
from freecad.GenSurf.features.cutting import Cut

V = App.Vector


def _add(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _curve(points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def _ribs():
    """Half frames of a small hull: keel at x = 0, open at the top."""
    return [[(0, y, k * 60), (200 - k * 50, y, 150 + k * 20),
             (350 - k * 60, y, 500)] for k, y in enumerate((0, 600, 1200))]


def _hull(two_faces):
    if two_faces:
        halves = []
        for s in (1, -1):
            wires = [Part.Wire(_curve([(s * x, y, z) for x, y, z in rib]))
                     for rib in _ribs()]
            halves.append(Part.makeLoft(wires, False, False).Faces[0])
        shape = Part.makeCompound(halves)
        shape.sewShape()
        return shape.Shells[0]
    wires = []
    for a, b, c in _ribs():
        wires.append(Part.Wire(_curve(
            [(-c[0], c[1], c[2]), (-b[0], b[1], b[2]), a, b, c])))
    return Part.makeLoft(wires, False, False).Faces[0]


def _sheet(top_y=900, top=500):
    """A sloping flat sheet across the hull."""
    return Part.makeRuledSurface(
        Part.makeLine(V(-800, 300, -300), V(800, 300, -300)),
        Part.makeLine(V(-800, top_y, top), V(800, top_y, top))).Faces[0]


def _wall(x, y=(-50, 50)):
    """An upright sheet at x, facing along x."""
    return Part.makeLine(V(x, y[0], -50), V(x, y[1], -50)).extrude(
        V(0, 0, 100))


def _build(obj):
    return obj.Proxy.build(obj)


def _halves(obj, slot=0):
    """What is kept on either side of one cutter."""
    found = []
    for side in (0, 1):
        obj.OtherSides = [0] * slot + [side]
        found.append(_build(obj))
    obj.OtherSides = []
    return found


@pytest.mark.parametrize("two_faces", [False, True])
@pytest.mark.parametrize("distance", [20, -20])
def test_split_an_offset_surface(doc, two_faces, distance):
    """An offset is a shell even when it has one face; it used to be
    refused ("does not fully traverse")."""
    offset = make_offset_surface(doc)
    offset.Source = (_add(doc, _hull(two_faces)), [])
    offset.Offset = distance
    offset.Shape = _build(offset)
    assert offset.Shape.ShapeType == "Shell"

    split = make_split(doc)
    split.Element = (offset, [])
    split.Cutters = [(_add(doc, _sheet(top=900)), ["Face1"])]
    front, back = _halves(split)
    assert front.isValid() and back.isValid()
    assert len(front.Shells) <= 1 and len(back.Shells) <= 1
    assert math.isclose(front.Area + back.Area, offset.Shape.Area,
                        rel_tol=1e-4)
    # one is at the front of the hull, the other at the back
    assert abs(front.CenterOfMass.y - back.CenterOfMass.y) > 200


def test_split_sides_agree_for_a_face_and_a_shell(doc):
    face = _hull(False)
    sheet = _add(doc, _sheet())
    kept = []
    for shape in (face, Part.makeShell([face])):
        split = make_split(doc)
        split.Element = (_add(doc, shape), [])
        split.Cutters = [(sheet, ["Face1"])]
        kept.append(_build(split))
    assert math.isclose(kept[0].Area, kept[1].Area, rel_tol=1e-6)


@pytest.mark.parametrize("two_faces", [False, True])
def test_trim_sheet_and_hull(doc, two_faces):
    """The parts of the sheet inside and outside the hull are on opposite
    sides, though both centres lie on the same side of the hull."""
    hull = _hull(two_faces)
    sheet = _sheet()
    trim = make_trim(doc)
    trim.Elements = [(_add(doc, hull), ""),
                     (_add(doc, sheet), ["Face1"])]

    areas = {}
    for one in (False, True):
        for two in (False, True):
            trim.OtherSides = [int(one), int(two)]
            result = _build(trim)
            assert result.isValid()
            areas[one, two] = result.Area
    # each choice keeps one part of each: opposite choices add up to all
    for one in (False, True):
        assert math.isclose(areas[one, False] + areas[not one, True],
                            hull.Area + sheet.Area, rel_tol=1e-5)
    assert abs(areas[False, False] - areas[False, True]) > 1e5


def test_trim_result_is_joined_along_the_cut(doc):
    hull, sheet = _hull(True), _sheet()
    trim = make_trim(doc)
    trim.Elements = [(_add(doc, hull), ""),
                     (_add(doc, sheet), ["Face1"])]
    best = min(_halves(trim, 1), key=lambda r: r.Area)
    assert best.ShapeType == "Shell"   # the sheet's part inside the hull
    counts = {}
    for face in best.Faces:
        for edge in face.Edges:
            counts[edge.hashCode()] = counts.get(edge.hashCode(), 0) + 1
    on_cut = [e for e in best.Edges if all(
        sheet.distToShape(Part.Vertex(e.valueAt(
            e.FirstParameter + t * (e.LastParameter - e.FirstParameter))))[0]
        < 1e-4 for t in (0.2, 0.5, 0.8)) and e.valueAt(
            (e.FirstParameter + e.LastParameter) / 2).z < 499]
    assert on_cut and all(counts[e.hashCode()] == 2 for e in on_cut)


def test_trim_names_the_element_that_is_not_cut_through(doc):
    trim = make_trim(doc)
    trim.Elements = [(_add(doc, _hull(True)), ""),
                     (_add(doc, _sheet(top=700)), ["Face1"])]  # sticks out
    trim.ExtendCuts = False
    with pytest.raises(GenSurfError) as info:
        _build(trim)
    assert info.value.key == "not-cut-through"
    hull, sheet = (obj.Label for obj, _subs in trim.Elements)
    assert f"{hull} does not go all the way through {sheet}" \
        in str(info.value)
    assert "Cut GS" in str(info.value)

    split = make_split(doc)   # which does work
    split.Element = trim.Elements[0]
    split.Cutters = [trim.Elements[1]]
    assert _build(split).Faces


def test_trim_sheet_by_a_solid(doc):
    """The solid's lids lie in the sheet and must not decide the side."""
    sheet = Part.makePlane(30, 30, V(-10, -10, 5))
    box = Part.makeBox(10, 10, 10)
    base = Part.makePlane(10, 10)
    up, down = (base.makeOffsetShape(d, 1e-6, False, False, 0, 0, True)
                for d in (10, -10))
    down.translate(V(0, 0, 10))
    # FreeCAD marks one of the two as inside out
    assert {up.Orientation, down.Orientation} == {"Forward", "Reversed"}
    for solid in (box, up, down):
        cut = Cut(solid, sheet)
        sides = {round(p.Area): cut.side(p, 1) for p in cut.pieces(1)}
        assert sorted(sides) == [100, 800]
        assert sides[100] < 0 < sides[800]   # inside, outside the box

    trim = make_trim(doc)
    trim.Elements = [(_add(doc, box), ""),
                     (_add(doc, sheet), "")]
    doc.recompute()
    assert trim.Shape.Faces
    assert [i.key for i in trim.Proxy.issues()] == ["solid-trimmed"]


def test_trim_cuts_once(doc, monkeypatch):
    """One cut serves both elements: it is the slow part on dense
    surfaces."""
    from freecad.GenSurf.features import cut_extension as module, cutting
    made = []

    class Counting(cutting.Cut):
        def __init__(self, *args, **options):
            made.append(args)
            super().__init__(*args, **options)

    monkeypatch.setattr(module, "Cut", Counting)
    monkeypatch.setattr(cutting, "_closest_normal", None)  # no search
    trim = make_trim(doc)
    trim.Elements = [(_add(doc, _hull(True)), ""),
                     (_add(doc, _sheet()), ["Face1"])]
    assert _build(trim).Faces
    assert len(made) == 1


def test_split_joined_curves(doc):
    corner = Part.Wire([Part.makeLine(V(0, 0, 0), V(6, 0, 0)),
                        Part.makeLine(V(6, 0, 0), V(6, 8, 0)),
                        Part.makeLine(V(6, 8, 0), V(20, 8, 0))])
    wall = _wall(10)
    split = make_split(doc)
    split.Element = (_add(doc, corner), [])
    split.Cutters = [(_add(doc, wall), ["Face1"])]
    a, b = _halves(split)
    assert sorted((round(a.Length, 6), round(b.Length, 6))) == [10.0, 18.0]


def test_split_joined_curves_at_their_corner(doc):
    corner = Part.Wire([Part.makeLine(V(0, 0, 0), V(6, 0, 0)),
                        Part.makeLine(V(6, 0, 0), V(12, 8, 0))])
    wall = _wall(6)
    split = make_split(doc)
    split.Element = (_add(doc, corner), [])
    split.Cutters = [(_add(doc, wall), ["Face1"])]
    a, b = _halves(split)
    assert sorted((round(a.Length, 6), round(b.Length, 6))) == [6.0, 10.0]


def test_split_a_closed_loop_of_curves(doc):
    loop = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0),
                             V(0, 10, 0), V(0, 0, 0)])
    wall = _wall(4)
    split = make_split(doc)
    split.Element = (_add(doc, loop), [])
    split.Cutters = [(_add(doc, wall), ["Face1"])]
    a, b = _halves(split)
    assert sorted((round(a.Length, 6), round(b.Length, 6))) == [18.0, 22.0]


def test_split_joined_faces_by_a_curve_on_them(doc):
    flat = Part.makePlane(10, 10)
    shell = Part.makeShell([flat, flat.translated(V(10, 0, 0))])
    split = make_split(doc)
    split.Element = (_add(doc, shell), [])
    split.Cutters = [(_add(doc, Part.makeLine(V(-1, 4, 0), V(21, 4, 0))), "")]
    a, b = _halves(split)
    assert sorted((round(a.Area, 6), round(b.Area, 6))) == [80.0, 120.0]


def test_split_along_an_edge_the_faces_share(doc):
    flat = Part.makePlane(10, 10)
    shell = Part.makeShell([flat, flat.translated(V(10, 0, 0))])
    wall = _wall(10)
    split = make_split(doc)
    split.Element = (_add(doc, shell), [])
    split.Cutters = [(_add(doc, wall), ["Face1"])]
    a, b = _halves(split)
    assert math.isclose(a.Area, 100.0) and math.isclose(b.Area, 100.0)
    assert abs(a.CenterOfMass.x - b.CenterOfMass.x) > 9


def test_split_a_solid(doc):
    box = Part.makeBox(10, 10, 10)
    wall = _wall(3)
    split = make_split(doc)
    split.Element = (_add(doc, box), [])
    split.Cutters = [(_add(doc, wall), ["Face1"])]
    a, b = _halves(split)
    assert len(a.Solids) == len(b.Solids) == 1
    assert sorted((round(a.Volume, 6), round(b.Volume, 6))) == [300.0, 700.0]


def test_a_cut_that_stops_inside_is_refused():
    flat = Part.makePlane(10, 10)
    shell = Part.makeShell([flat, flat.translated(V(10, 0, 0))])
    short = _wall(4, (-2, 5))
    with pytest.raises(GenSurfError) as info:
        Cut(shell, short).pieces()
    assert info.value.key == "not-cut-through"


def test_a_near_miss_says_by_how_much(doc):
    """Offsetting moves the top edge of a hull: a sheet that ended level
    with it can stop just short of the offset's."""
    offset = _hull(True).makeOffsetShape(20, 1e-6)
    with pytest.raises(GenSurfError) as info:
        Cut(offset, _sheet()).pieces()
    assert 1.0 < info.value.short < 3.0
    assert "mm before the border" in str(info.value)

    far = _sheet()
    far.translate(V(0, 5000, 0))
    with pytest.raises(GenSurfError) as info:
        Cut(offset, far).pieces()
    assert "do not cross" in str(info.value)


@pytest.mark.parametrize("two_faces", [False, True])
@pytest.mark.parametrize("distance", [20, -20])
def test_offset_filled_to_a_solid(doc, two_faces, distance):
    hull = _hull(two_faces)
    offset = make_offset_surface(doc)
    offset.Source = (_add(doc, hull), [])
    offset.Offset = distance
    offset.MakeSolid = True
    solid = _build(offset)
    assert solid.ShapeType == "Solid" and solid.isValid()
    assert solid.Volume > 0
    assert math.isclose(solid.Volume, hull.Area * 20, rel_tol=0.04)

    offset.Offset = 0
    with pytest.raises(GenSurfError) as info:
        _build(offset)
    assert info.value.key == "no-thickness"


def test_split_a_filled_offset(doc):
    offset = make_offset_surface(doc)
    offset.Source = (_add(doc, _hull(True)), [])
    offset.Offset = 20
    offset.MakeSolid = True
    offset.Shape = _build(offset)
    split = make_split(doc)
    split.Element = (offset, [])
    split.Cutters = [(_add(doc, _sheet(top=900)), ["Face1"])]
    a, b = _halves(split)
    assert len(a.Solids) == len(b.Solids) == 1
    assert math.isclose(a.Volume + b.Volume, offset.Shape.Volume,
                        rel_tol=1e-4)
    assert abs(a.CenterOfMass.y - b.CenterOfMass.y) > 200


def _strip(*points, up=60):
    """An upright wall over a polyline, one face per segment."""
    lines = [Part.makeLine(V(*a, 0), V(*b, 0))
             for a, b in zip(points, points[1:])]
    faces = [line.extrude(V(0, 0, up)) for line in lines]
    if len(faces) == 1:
        return faces[0]
    shape = Part.makeCompound(faces)
    shape.sewShape()
    return shape.Shells[0]


def _level(*xs):
    """A level sheet at half the height of a _strip, split at xs."""
    faces = [Part.makePlane(b - a, 140, V(a, -70, 30))
             for a, b in zip(xs, xs[1:])]
    if len(faces) == 1:
        return faces[0]
    shape = Part.makeCompound(faces)
    shape.sewShape()
    return shape.Shells[0]


def _fillet(doc, first, second, radius=3, side1=False, side2=False):
    fillet = make_surface_fillet(doc)
    fillet.Support1 = (_add(doc, first), [])
    fillet.Support2 = (_add(doc, second), [])
    fillet.Radius = radius
    fillet.ReverseSide1, fillet.ReverseSide2 = side1, side2
    return fillet


def _ribbons(shape, radius):
    """The cylinder faces of the fillet, after checking that each meets
    its neighbours without a crease."""
    found = [f for f in shape.Faces if isinstance(f.Surface, Part.Cylinder)
             and math.isclose(f.Surface.Radius, radius, rel_tol=1e-9)]
    checked = 0
    for ribbon in found:
        for other in shape.Faces:
            if not isinstance(other.Surface, Part.Plane):
                continue
            for edge in ribbon.Edges:
                if any(edge.isSame(e) for e in other.Edges):
                    p = edge.valueAt(sum(edge.ParameterRange) / 2.0)
                    a, b = (f.normalAt(*f.Surface.parameter(p))
                            for f in (ribbon, other))
                    assert abs(a.dot(b)) > 1 - 1e-9
                    checked += 1
    assert checked == 2 * len(found)
    return found


ZIGZAG = ((-50, 0), (-20, 10), (10, -5), (30, 8), (50, 0))


@pytest.mark.parametrize("side1", (False, True))
@pytest.mark.parametrize("side2", (False, True))
def test_surface_fillet_runs_across_joined_faces(doc, side1, side2):
    fillet = _fillet(doc, _level(-50, 50), _strip(*ZIGZAG), 3, side1, side2)
    doc.recompute()
    assert not fillet.Proxy.issues()
    assert fillet.Shape.isValid() and len(fillet.Shape.Shells) == 1
    assert len(_ribbons(fillet.Shape, 3)) == 4


def test_surface_fillet_with_both_supports_joined(doc):
    fillet = _fillet(doc, _level(-50, 5, 50), _strip((-50, 0), (0, 10),
                                                     (50, 0)))
    doc.recompute()
    assert len(_ribbons(fillet.Shape, 3)) == 3
    assert fillet.Shape.isValid() and len(fillet.Shape.Shells) == 1


def test_each_side_of_a_wavy_wall_can_be_filleted(doc):
    """Algorithm 1 gave the same side of the sheet for both settings."""
    wall = _curve([(-50, 0, 0), (-20, 12, 0), (15, -6, 0),
                   (50, 5, 0)]).extrude(V(0, 0, 60))
    fillet = _fillet(doc, _level(-50, 50), wall)
    a = _build(fillet)
    fillet.ReverseSide1 = True
    b = _build(fillet)
    assert a.BoundBox.YMax - b.BoundBox.YMax > 30 or \
        b.BoundBox.YMax - a.BoundBox.YMax > 30


@pytest.mark.parametrize("wall", (
    ((-20, 0), (80, 0)), ((-50, 0), (0, 10), (30, 0)), ((-20, 0), (20, 0))))
def test_surface_fillet_refuses_a_wall_that_stops_short(doc, wall):
    """The kernel takes it, and cuts away half of the sheet."""
    fillet = _fillet(doc, _level(-50, 50), _strip(*wall))
    with pytest.raises(GenSurfError) as err:
        _build(fillet)
    assert err.value.key == "not-cut-through"
    assert "mm before the border" in str(err.value)


def test_surface_fillet_refusals_name_the_reason(doc):
    far = _strip(*ZIGZAG).translated(V(0, 0, 200))
    with pytest.raises(GenSurfError) as err:
        _build(_fillet(doc, _level(-50, 50), far))
    assert err.value.key == "fillet-no-contact"
    with pytest.raises(GenSurfError) as err:
        _build(_fillet(doc, _level(-50, 50),
                       _strip((-50, 0), (0, 40), (50, 0)), 60))
    assert err.value.key == "fillet-failed"


def test_an_old_surface_fillet_keeps_its_first_face(doc):
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    flat = Part.makePlane(10, 10)
    shell = Part.makeShell([flat, flat.translated(V(0, 10, 0))])
    fillet = _fillet(doc, shell, _wall(5, (0, 10)), 1)
    setattr(fillet, ALGO_PROPERTY, 1)
    doc.recompute()
    assert [i.key for i in fillet.Proxy.issues()] == ["first-face-only"]
    assert len(_ribbons(fillet.Shape, 1)) == 1
    setattr(fillet, ALGO_PROPERTY, 2)
    fillet.Support2 = (_add(doc, _wall(5, (0, 20))), [])
    doc.recompute()
    assert not fillet.Proxy.issues()
    assert len(_ribbons(fillet.Shape, 1)) == 2


def test_a_refused_offset_is_explained(doc, monkeypatch):
    """FreeCAD has two kinds of kernel error; both get GenSurf's message."""
    from freecad.GenSurf.features import offset_surface
    from freecad.GenSurf.features.base import KERNEL_ERRORS

    class Failing:
        ShapeType = "Face"
        Faces = ()

        def __init__(self, error):
            self.error = error

        def makeOffsetShape(self, *_args):
            raise self.error("kernel message")

    offset = make_offset_surface(doc)
    for error in KERNEL_ERRORS:
        monkeypatch.setattr(offset_surface, "resolve_linksub",
                            lambda _link, e=error: Failing(e))
        with pytest.raises(GenSurfError) as info:
            _build(offset)
        assert "offset failed at 1.0 mm" in str(info.value)


def test_older_trims_keep_their_sides(doc):
    """Algorithm 1 judged a piece by its centre; single faces keep that
    until upgraded."""
    trim = make_trim(doc)
    trim.Elements = [(_add(doc, _hull(False)), ["Face1"]),
                     (_add(doc, _sheet()), ["Face1"])]
    now = _build(trim).Area
    trim.GenSurfAlgo = 1
    assert _build(trim).Area > now + 1e5   # it kept the whole sheet
