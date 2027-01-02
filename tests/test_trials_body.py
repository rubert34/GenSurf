"""Faults that showed when whole products were built: closed bodies, made
with one tool after the other, and changed at the beginning."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

V = App.Vector


def _put(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _make(doc, kind, **settings):
    """A tool with its settings, built."""
    obj = getattr(features, f"make_{kind}")(doc)
    for name, value in settings.items():
        setattr(obj, name, value)
    doc.recompute()
    return obj


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _top(height):
    """An arched strip over the walls of a box."""
    bow = Part.Arc(V(-10, 30, 14), V(-10, 0, height), V(-10, -30, 14))
    return bow.toShape().extrude(V(120, 0, 0))


def _box_with_arched_top(doc, height=18):
    top = _put(doc, _top(height), "Top")
    walls = _put(doc, Part.makePolygon(
        [V(0, -20, 0), V(100, -20, 0), V(100, 20, 0), V(0, 20, 0),
         V(0, -20, 0)]).extrude(V(0, 0, 40)), "Walls")
    floor = _put(doc, Part.makePlane(140, 80, V(-20, -40, 0)), "Floor")
    skin = _make(doc, "trim", Elements=[(o, [""])
                                        for o in (top, walls, floor)])
    return top, _make(doc, "make_solid", Elements=[(skin, [""])])


def _upright(shape):
    return [f"Edge{i + 1}" for i, e in enumerate(shape.Edges)
            if e.BoundBox.ZMin < 0.01 and e.BoundBox.ZMax > 5]


# -- what was picked is found again ------------------------------------------

def test_fillets_follow_when_the_start_of_a_trimmed_body_changes(doc):
    top, body = _box_with_arched_top(doc)
    corners = _upright(body.Shape)
    assert len(corners) == 4
    fillet = _make(doc, "edge_fillet", Edges=[(body, corners)], Radius=6)
    assert not _keys(fillet)
    for height in (22, 16, 19):
        top.Shape = _top(height)
        doc.recompute()
        assert not _keys(fillet)
        assert list(fillet.Edges[0][1]) == corners
        lost = body.Shape.Volume - fillet.Shape.Volume
        # four corners, each a square less a quarter of a disc, as high as
        # the arch is there
        rise = height - 14
        bend = (30 ** 2 + rise ** 2) / (2 * rise)
        high = height - bend + math.sqrt(bend ** 2 - 19 ** 2)
        assert lost == pytest.approx((4 - math.pi) * 36 * high, rel=0.02)


def test_no_result_has_names_by_chance(doc):
    _top_, body = _box_with_arched_top(doc)
    before = dict(body.Shape.ElementMap)
    body.touch()
    doc.recompute()
    assert dict(body.Shape.ElementMap) == before


# -- a wall all around -------------------------------------------------------

@pytest.mark.parametrize("distance", (-1.5, 1.5))
@pytest.mark.parametrize("shape", (
    Part.makeBox(20, 30, 40), Part.makeSphere(20),
    Part.makeCylinder(10, 30)), ids=("box", "ball", "can"))
def test_the_wall_of_a_closed_body(doc, shape, distance):
    source = _put(doc, shape)
    skin = _make(doc, "offset_surface", Source=(source, []), Offset=distance)
    wall = _make(doc, "offset_surface", Source=(source, []), Offset=distance,
                 MakeSolid=True)
    assert not _keys(wall)
    assert wall.Shape.ShapeType == "Solid" and len(wall.Shape.Shells) == 2
    other = Part.makeSolid(Part.makeShell(skin.Shape.Faces))
    assert wall.Shape.Volume == pytest.approx(
        abs(abs(other.Volume) - shape.Volume), rel=1e-6)
    middle = shape.BoundBox.Center
    assert not wall.Shape.isInside(middle, 1e-6, True)

    # cut in two, it is two halves of a housing
    sheet = _put(doc, Part.makePlane(
        200, 200, V(-100, -100, middle.z + 1)))
    halves = [_make(doc, "split", Element=(wall, []),
                    Cutters=[(sheet, ["Face1"])], OtherSides=[side])
              for side in (0, 1)]
    assert sum(h.Shape.Volume for h in halves) == pytest.approx(
        wall.Shape.Volume, rel=1e-6)
    assert all(h.Shape.isValid() and len(h.Shape.Solids) == 1
               for h in halves)


@pytest.mark.parametrize("solid", (False, True))
def test_a_face_that_has_no_offset_is_named(doc, solid):
    bent = Part.BSplineCurve()
    bent.buildFromPolesMultsKnots(
        [V(0, 0, 0), V(10, 0, 0), V(20, 9, 0)], [2, 1, 2], [0, 1, 2],
        False, 1)
    folded = Part.BSplineSurface()
    other = bent.copy()
    other.translate(V(0, 0, 10))
    folded.buildFromNSections([bent, other])
    flat = Part.makePlane(10, 10, V(0, 0, 0), V(0, -1, 0))
    source = _put(doc, Part.makeCompound([flat, folded.toShape()]))
    out = _make(doc, "offset_surface", Source=(source, ["Face2"]), Offset=1,
                MakeSolid=solid)
    assert _keys(out) == ["face-kinked"]
    assert "Face2 of In" in out.Proxy.issues()[0].message


@pytest.mark.parametrize("distance", (-4, 4))
def test_the_wall_of_a_dome(doc, distance):
    bow = Part.Arc(V(100, 0, 0), V(100 * math.cos(0.8), 0,
                                   100 * math.sin(0.8)), V(0, 0, 100))
    dome = bow.toShape().revolve(V(), V(0, 0, 1), 360)
    wall = _make(doc, "offset_surface", Source=(_put(doc, dome), []),
                 Offset=distance, MakeSolid=True)
    assert not _keys(wall)
    assert wall.Shape.ShapeType == "Solid" and wall.Shape.isValid()
    other = 100 + distance
    assert wall.Shape.Volume == pytest.approx(
        2 / 3 * math.pi * abs(other ** 3 - 100 ** 3), rel=1e-4)


def _oval(doc, centre, ways, sizes, count=14):
    """A closed spline through points of an ellipse."""
    curve = Part.BSplineCurve()
    curve.interpolate([
        V(*centre) + ways[0] * (sizes[0] * math.cos(t))
        + ways[1] * (sizes[1] * math.sin(t))
        for t in (2 * math.pi * k / count for k in range(count))],
        PeriodicFlag=True)
    return _put(doc, curve.toShape(), "Oval")


def _lofted_solid(doc, ovals):
    loft = _make(doc, "loft", Sections=[(o, ["Edge1"]) for o in ovals])
    ends = [Part.Face(Part.Wire(o.Shape.Edges))
            for o in (ovals[0], ovals[-1])]
    return Part.makeSolid(Part.makeShell(loft.Shape.Faces + ends))


@pytest.mark.parametrize("beside", (0.0, 0.003, 0.01))
def test_a_housing_is_cut_along_the_seam_of_a_fillet(doc, beside):
    """The seam of a round fillet is right beside the cut, nearer than the
    fillet is exact: the kernel lost the solid, and the tool said that the
    cutter did not go all the way through."""
    across, along, up = V(0, 1, 0), V(1, 0, 0), V(0, 0, 1)
    barrel = _lofted_solid(doc, [
        _oval(doc, (x, 0, 0), (across, up), sizes) for x, *sizes in (
            (0, 30, 30), (40, 36, 37), (100, 32, 33), (160, 24, 24))])
    grip = _lofted_solid(doc, [
        _oval(doc, (x, 0, z), (along, across), sizes) for z, x, *sizes in (
            (-10, 55, 20, 15), (-60, 50, 17, 14), (-130, 40, 19, 16))])
    body = _put(doc, barrel.fuse(grip), "Body")
    junction = [f"Edge{i + 1}" for i, e in enumerate(body.Shape.Edges)
                if e.BoundBox.ZMin > -45 and e.BoundBox.ZMax < -20
                and e.BoundBox.YLength > 10 and e.BoundBox.XLength > 5]
    assert junction
    fillet = _make(doc, "edge_fillet", Edges=[(body, junction)], Radius=8)
    assert not _keys(fillet)
    plane = _put(doc, Part.makePlane(400, 400, V(-50, beside, 200),
                                     V(0, -1, 0)), "Middle")
    for other in (0, 1):
        half = _make(doc, "split", Element=(fillet, []),
                     Cutters=[(plane, ["Face1"])], OtherSides=[other])
        assert not _keys(half)
        assert half.Shape.isValid()
        assert half.Shape.Volume == pytest.approx(
            fillet.Shape.Volume / 2, rel=3e-3)


def test_a_fillet_leaves_its_input_as_exact_as_it_was(doc):
    """The kernel's fillet gave a corner of the loft below a tolerance of
    101 mm; a Make Solid on a mirrored copy of it was then refused."""
    lines = []
    for i in range(3):
        half, top = 30.0 * (1 + 0.15 * i), 20.0 * 1.3 ** i
        bow = Part.BSplineCurve()
        bow.interpolate([V(50 * i, 8 - half, top), V(50 * i, 0, 1.5 * top),
                         V(50 * i, half - 8, top)])
        lines.append(_put(doc, Part.Wire([
            Part.makeLine(V(50 * i, -half, 0), V(50 * i, 8 - half, top)),
            bow.toShape(),
            Part.makeLine(V(50 * i, half - 8, top), V(50 * i, half, 0))])))
    loft = _make(doc, "loft", Sections=[(line, [""]) for line in lines],
                 Matching="By parameter")
    count = len(loft.Shape.Edges)

    def loosest():
        return max(v.Tolerance for v in loft.Shape.Vertexes)

    assert loosest() < 1e-5
    for number in range(1, count + 1):
        edge = loft.Shape.Edges[number - 1]
        if edge.BoundBox.XLength < 90:
            continue
        _make(doc, "edge_fillet", Edges=[(loft, [f"Edge{number}"])],
              Radius=1.5)
        assert loosest() < 1e-5
    middle = _put(doc, Part.makePlane(400, 400, V(-100, -200, 0)), "Middle")
    tube = _make(doc, "symmetry", Elements=[(loft, [""])],
                 Reference=(middle, ["Face1"]), Result="Joined")
    solid = _make(doc, "make_solid", Elements=[(tube, [""])])
    assert not _keys(solid)
    assert solid.Shape.isValid() and solid.Shape.Volume > 4e5
