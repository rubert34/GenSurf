"""Values that change along the rail of a sweep: lengths, angles, radii,
the conic parameter and the scale of a profile."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector
TUBE = "Center rail + radius"


def _obj(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _line(doc, a=(0, 0, 0), b=(100, 0, 0)):
    return _obj(doc, Part.makeLine(V(*a), V(*b)))


def _path(doc, *points):
    return _obj(doc, Part.makePolygon([V(*p) for p in points]))


def _ring(doc, radius=50):
    return _obj(doc, Part.makeCircle(radius))


def _sweep(kind, doc, mode, *rails, **settings):
    from freecad.GenSurf import features
    sweep = getattr(features, f"make_sweep_{kind}")(doc)
    sweep.Mode = mode
    for k, rail in enumerate(rails):
        setattr(sweep, f"Rail{k + 1}", (rail, "Edge1")
                if len(rail.Shape.Edges) == 1 else (rail, ""))
    for name, value in settings.items():
        setattr(sweep, name, value)
    return sweep


def _strip(doc, rail, **settings):
    """A strip that stands up from its rail."""
    return _sweep("line", doc, "Draft from direction", rail,
                  **{"Length1": 20, **settings})


def _tube(doc, rail, **settings):
    return _sweep("circle", doc, TUBE, rail, **{"Radius": 10, **settings})


def _issues(obj):
    return {issue.key: issue.message for issue in obj.Proxy.issues()}


def _fails(doc, obj, key, *words):
    doc.recompute()
    assert "Invalid" in obj.State
    assert key in _issues(obj)
    for word in words:
        assert word in _issues(obj)[key]


def _height(shape, x):
    """How high a strip along X is at x."""
    edges = shape.common(Part.makeLine(V(x, 0, -500), V(x, 0, 500))).Edges
    return sum(edge.Length for edge in edges)


def _cut(shape, x):
    """The edges of a cut square to X."""
    return [edge for wire in shape.slice(V(1, 0, 0), x)
            for edge in wire.Edges]


def _radius(shape, x):
    """The radius of a tube along X at x; it has to be round there."""
    found = [math.hypot(p.y, p.z) for edge in _cut(shape, x)
             for p in edge.discretize(12)]
    assert max(found) - min(found) < 2e-3
    return sum(found) / len(found)


# -- from start to end --------------------------------------------------------


def test_a_length_that_grows_evenly(doc):
    strip = _strip(doc, _line(doc), Length1Change="Linear", EndLength1=40)
    assert_recomputes(doc)
    assert not _issues(strip)
    assert len(strip.Shape.Faces) == 1
    assert strip.Shape.Area == pytest.approx(3000, abs=1e-3)
    for x in (10, 50, 90):
        assert _height(strip.Shape, x) == pytest.approx(20 + x / 5, abs=2e-3)


def test_a_smooth_change_is_level_at_both_ends(doc):
    strip = _strip(doc, _line(doc), Length1Change="Smooth", EndLength1=40)
    assert_recomputes(doc)
    face, = strip.Shape.Faces
    assert strip.Shape.Area == pytest.approx(3000, abs=0.01)
    assert _height(strip.Shape, 50) == pytest.approx(30, abs=2e-3)
    for x in (0.5, 99.5):   # next to the ends it has hardly moved
        end = 20 if x < 50 else 40
        assert _height(strip.Shape, x) == pytest.approx(end, abs=2e-3)
    assert face.Surface.Continuity in ("C2", "C3", "CN")


def test_a_cone_and_its_tip(doc):
    tube = _tube(doc, _line(doc), Radius=20, RadiusChange="Linear",
                 EndRadius=40)
    assert_recomputes(doc)
    assert tube.Shape.Area == pytest.approx(
        math.pi * 60 * math.hypot(100, 20), rel=1e-6)
    tube.EndRadius = 0
    assert_recomputes(doc)
    assert not _issues(tube)
    assert tube.Shape.isValid()
    assert tube.Shape.Area == pytest.approx(
        math.pi * 20 * math.hypot(100, 20), rel=1e-6)


def test_start_at_the_other_end(doc):
    strip = _strip(doc, _line(doc), Length1Change="Linear", EndLength1=40,
                   Length1StopAt=[25], Length1StopValues=[30],
                   FromOtherEnd=True)
    assert_recomputes(doc)
    assert _height(strip.Shape, 99) == pytest.approx(20.4, abs=2e-3)
    assert _height(strip.Shape, 75) == pytest.approx(30, abs=2e-3)
    marks = {text: point for point, text in strip.Proxy.marks}
    assert marks["Start: 20 mm"].isEqual(V(100, 0, 0), 1e-9)
    assert marks["25 %: 30 mm"].isEqual(V(75, 0, 0), 1e-9)


# -- values at places ---------------------------------------------------------


@pytest.mark.parametrize("change", ["Linear", "Smooth"])
def test_sections_are_exact_at_the_given_places(doc, change):
    tube = _tube(doc, _line(doc), RadiusChange=change, EndRadius=15,
                 RadiusStopAt=[62.5, 17.3], RadiusStopValues=[7, 25])
    assert_recomputes(doc)
    assert not _issues(tube)
    for x, radius in ((17.3, 25), (62.5, 7)):
        seen = _radius(tube.Shape, x - 1e-7)
        assert seen == pytest.approx(radius, abs=1e-4)


def test_straight_changes_have_an_edge_where_they_turn(doc):
    strip = _strip(doc, _line(doc), Length1Change="Linear", EndLength1=20,
                   Length1StopAt=[50], Length1StopValues=[60])
    assert_recomputes(doc)
    assert strip.Shape.ShapeType == "Shell" and strip.Shape.isValid()
    assert len(strip.Shape.Faces) == 2
    assert strip.Shape.Area == pytest.approx(4000, abs=1e-3)
    strip.Length1StopValues = [20]     # no turn there
    assert_recomputes(doc)
    assert len(strip.Shape.Faces) == 1


def test_a_smooth_change_never_leaves_the_values(doc):
    tube = _tube(doc, _line(doc), RadiusChange="Smooth", EndRadius=10,
                 RadiusStopAt=[45, 55], RadiusStopValues=[10, 30])
    assert_recomputes(doc)
    face, = tube.Shape.Faces
    sizes = [_radius(tube.Shape, x) for x in range(1, 100, 7)]
    assert min(sizes) > 10 - 2e-3 and max(sizes) < 30 + 2e-3


@pytest.mark.parametrize("places, values", [
    ([50], []), ([0], [5]), ([120], [5]), ([40, 40], [5, 6])])
def test_places_that_cannot_be(doc, places, values):
    strip = _strip(doc, _line(doc), Length1Change="Linear", EndLength1=40,
                   Length1StopAt=places, Length1StopValues=values)
    _fails(doc, strip, "value-stops")


# -- a drawn curve ------------------------------------------------------------


def _drawn(doc, turned=False):
    """A sketch with a line from (20, 10) to (60, 30)."""
    sketch = doc.addObject("Sketcher::SketchObject", "Drawn")
    a, b = V(20, 10, 0), V(60, 30, 0)
    sketch.addGeometry(Part.LineSegment(*((b, a) if turned else (a, b))))
    sketch.Placement = App.Placement(
        V(7, 300, -40), App.Rotation(V(1, 2, 3), 77))
    return sketch


@pytest.mark.parametrize("turned", [False, True])
def test_a_drawn_curve_above_the_axis_of_its_sketch(doc, turned):
    """Wherever the sketch is, and whichever way the curve was drawn."""
    strip = _strip(doc, _line(doc), Length1Change="Curve",
                   Length1Curve=(_drawn(doc, turned), "Edge1"))
    assert_recomputes(doc)
    assert not _issues(strip)
    for x in (1, 50, 99):
        assert _height(strip.Shape, x) == pytest.approx(
            10 + 0.2 * x, abs=2e-3)
    strip.Length1PerMm = 2
    assert_recomputes(doc)
    assert _height(strip.Shape, 50) == pytest.approx(40, abs=2e-3)
    strip.Length1PerMm = -1
    _fails(doc, strip, "value-impossible", "0 %")


def test_a_drawn_curve_above_a_line(doc):
    arc = _obj(doc, Part.Arc(V(0, 0, 90), V(50, 0, 120),
                             V(100, 0, 90)).toShape())
    tube = _tube(doc, _line(doc), RadiusChange="Curve",
                 RadiusCurve=(arc, "Edge1"))
    _fails(doc, tube, "line-needed")
    tube.RadiusLine = (_line(doc, (0, 0, 80), (5, 0, 80)), "Edge1")
    assert_recomputes(doc)
    size = (50 ** 2 + 30 ** 2) / 60
    for x in (20, 50, 77):
        exact = 10 + 30 - size + math.sqrt(size ** 2 - (x - 50) ** 2)
        assert _radius(tube.Shape, x) == pytest.approx(exact, abs=2e-3)
    assert tube.Proxy.finding == "Radius: 10 mm to 40 mm."


def test_drawn_curves_that_give_no_value(doc):
    strip = _strip(doc, _line(doc), Length1Change="Curve",
                   Length1Line=(_line(doc), "Edge1"))
    doc.recompute()
    assert "input-missing" in _issues(strip)
    back = Part.BSplineCurve()
    back.interpolate([V(0, 10, 0), V(60, 20, 0), V(40, 40, 0),
                      V(100, 50, 0)])
    for shape, words in ((back.toShape(), "goes back"),
                         (Part.makeCircle(5), "closed"),
                         (Part.makeLine(V(5, 0, 0), V(5, 9, 0)), "square")):
        strip.Length1Curve = (_obj(doc, shape), "Edge1")
        _fails(doc, strip, "drawn-value", words)


def test_a_corner_of_the_drawn_curve_makes_an_edge(doc):
    roof = _path(doc, (0, 10, 0), (25, 40, 0), (100, 10, 0))
    strip = _strip(doc, _line(doc), Length1Change="Curve",
                   Length1Curve=(roof, ""),
                   Length1Line=(_line(doc), "Edge1"))
    assert_recomputes(doc)
    assert len(strip.Shape.Faces) == 2
    assert strip.Shape.Area == pytest.approx(2500, abs=1e-3)


# -- closed rails -------------------------------------------------------------


@pytest.mark.parametrize("change, faces", [("Linear", 3), ("Smooth", 1)])
def test_a_closed_rail_ends_as_it_starts(doc, change, faces):
    tube = _tube(doc, _ring(doc), RadiusChange=change, EndRadius=3,
                 RadiusStopAt=[30, 70], RadiusStopValues=[16, 6])
    assert_recomputes(doc)
    assert not _issues(tube)
    assert "EndRadius" in tube.Proxy.unused(tube)
    assert len(tube.Shape.Faces) == faces
    assert not [edge for edge in tube.Shape.Edges if not edge.Degenerated
                and len(tube.Shape.ancestorsOfType(edge, Part.Face)) < 2
                and not any(edge.isSeam(face) for face in tube.Shape.Faces)]


def test_one_turn_on_a_closed_rail(doc):
    """One place only: the values turn there and at the start."""
    tube = _tube(doc, _ring(doc), RadiusChange="Linear",
                 RadiusStopAt=[40], RadiusStopValues=[20])
    assert_recomputes(doc)
    assert tube.Shape.isValid() and len(tube.Shape.Faces) == 2


def test_twists(doc):
    """A strip that turns about its rail is a helicoid."""
    strip = _strip(doc, _line(doc), Length1=10, AngleChange="Linear",
                   AngleTurns=2)
    assert_recomputes(doc)
    rate = 4 * math.pi / 100
    size = rate * 10
    exact = 100 / rate / 2 * (size * math.hypot(1, size) + math.asinh(size))
    assert strip.Shape.Area == pytest.approx(exact, rel=1e-4)
    strip.Rail1 = (_ring(doc), "Edge1")
    assert_recomputes(doc)
    assert strip.Shape.isValid() and len(strip.Shape.Faces) == 1
    strip.EndAngle = 90
    _fails(doc, strip, "closed-rail-angle")


# -- what cannot be -----------------------------------------------------------


def test_a_radius_too_small_for_the_rails(doc):
    arc = _sweep("circle", doc, "2 rails + radius", _line(doc),
                 _line(doc, (0, 30, 0), (100, 30, 0)), Radius=20,
                 RadiusChange="Linear", EndRadius=40)
    assert_recomputes(doc)
    arc.EndRadius = 10
    _fails(doc, arc, "value-impossible", "15 mm", "50")


def test_an_arc_that_opens_from_nothing(doc):
    arc = _sweep("circle", doc, "Center rail + angles", _line(doc),
                 _line(doc, (0, 30, 0), (100, 30, 0)), Angle1=0, Angle2=0,
                 Angle2Change="Linear", EndAngle2=180)
    assert_recomputes(doc)
    assert arc.Shape.isValid()
    arc.Angle2, arc.EndAngle2 = 90, -90
    _fails(doc, arc, "value-impossible", "shrinks to nothing", "50 %")


def test_a_tube_that_folds_says_where(doc):
    tube = _tube(doc, _ring(doc), RadiusChange="Smooth",
                 RadiusStopAt=[70], RadiusStopValues=[60])
    assert_recomputes(doc)
    assert "at 70 % of it" in _issues(tube)["tube-folds"]


# -- corners of the rail ------------------------------------------------------


@pytest.mark.parametrize("change", ["Linear", "Smooth"])
def test_a_changing_tube_turns_a_corner(doc, change):
    rail = _path(doc, (0, 0, 0), (100, 0, 0), (100, 100, 0))
    tube = _tube(doc, rail, RadiusChange=change, EndRadius=20)
    assert_recomputes(doc)
    assert not _issues(tube)
    assert tube.Shape.ShapeType == "Shell" and tube.Shape.isValid()
    assert len(tube.Shape.Faces) == 2
    open_edges = [edge for edge in tube.Shape.Edges
                  if len(tube.Shape.ancestorsOfType(edge, Part.Face)) < 2
                  and not any(edge.isSeam(f) for f in tube.Shape.Faces)]
    assert len(open_edges) == 2     # its two ends


def test_rounded_corners_need_a_level_radius(doc):
    rail = _path(doc, (0, 0, 0), (100, 0, 0), (100, 100, 0))
    tube = _tube(doc, rail, RadiusChange="Linear", EndRadius=20,
                 Corners="Rounded")
    assert_recomputes(doc)
    assert list(_issues(tube)) == ["corners-mitred"]
    tube.RadiusStopAt, tube.RadiusStopValues = [30, 70], [15, 15]
    assert_recomputes(doc)
    assert not _issues(tube)
    assert tube.Shape.ShapeType == "Shell"


def test_a_value_that_turns_at_the_corner_is_left_open(doc):
    rail = _path(doc, (0, 0, 0), (100, 0, 0), (100, 100, 0))
    tube = _tube(doc, rail, RadiusChange="Linear", EndRadius=20,
                 RadiusStopAt=[50], RadiusStopValues=[20])
    assert_recomputes(doc)
    assert "on both sides" in _issues(tube)["rail-corner"]


# -- arcs and rules that touch a surface --------------------------------------


def test_an_arc_of_changing_radius_touches_the_surface(doc):
    floor = _obj(doc, Part.makePlane(200, 300, V(-50, -150, 0)))
    arc = _sweep("circle", doc, "Rail + radius + tangent surface",
                 _line(doc, (0, 0, 20), (100, 0, 20)), Radius=20,
                 RadiusChange="Smooth", EndRadius=40,
                 TangentSurface=(floor, "Face1"))
    assert_recomputes(doc)
    face, = arc.Shape.Faces
    assert face.BoundBox.ZMin == pytest.approx(0, abs=2e-3)
    for x in (10, 50, 90):
        points = [p for edge in _cut(arc.Shape, x)
                  for p in edge.discretize(9)]
        t = x / 100
        size = 20 + 20 * t ** 3 * (10 - 15 * t + 6 * t * t)
        assert Part.Circle(points[0], points[4], points[8]).Radius == \
            pytest.approx(size, abs=0.02)


def test_a_rule_past_the_surface_it_touches(doc):
    drum = _obj(doc, Part.makeCylinder(30, 100, V(0, 80, 0), V(1, 0, 0)))
    name = next(f"Face{i + 1}" for i, face in enumerate(drum.Shape.Faces)
                if isinstance(face.Surface, Part.Cylinder))
    rule = _sweep("line", doc, "Tangent to surface", _line(doc),
                  TangentSurface1=(drum, name), Length2Change="Linear",
                  Length2=5, EndLength2=25)
    assert_recomputes(doc)
    touch = math.sqrt(80 ** 2 - 30 ** 2)
    assert rule.Shape.Area == pytest.approx(100 * (touch + 15), rel=1e-5)
    assert "2 solutions" in rule.Proxy.finding


# -- conics -------------------------------------------------------------------


def _conic(doc, **settings):
    a, b = _line(doc), _line(doc, (0, 40, 40), (100, 40, 40))
    floor = _obj(doc, Part.makePlane(100, 60, V(0, -60, 0)))
    wall = _obj(doc, Part.makePlane(60, 100, V(0, 40, 40), V(0, 1, 0),
                                    V(0, 0, 1)))
    conic = _sweep("conic", doc, "Tangent to 2 surfaces", a, b, **settings)
    conic.TangentSurface1 = (floor, "Face1")
    conic.TangentSurface2 = (wall, "Face1")
    return conic


def _crown(shape, x):
    """Where a section of the conic is highest above its chord, as a share
    of the way to the apex."""
    off = max((p.y - p.z) / math.sqrt(2) for edge in _cut(shape, x)
              for p in edge.discretize(201))
    return off / (40 / math.sqrt(2))


def test_the_conic_parameter_is_what_it_says_at_each_place(doc):
    conic = _conic(doc, Parameter=0.3, ParameterChange="Linear",
                   EndParameter=0.7)
    assert_recomputes(doc)
    assert conic.Shape.isValid()
    for x in (10, 50, 90):
        assert _crown(conic.Shape, x) == pytest.approx(
            0.3 + 0.4 * x / 100, abs=1e-3)
    conic.EndParameter = 1.2
    _fails(doc, conic, "value-impossible", "between 0.01 and 0.99")


def test_changing_angles_of_a_conic(doc):
    conic = _conic(doc, Angle1Change="Smooth", EndAngle1=20)
    assert_recomputes(doc)
    face, = conic.Shape.Faces
    for x, angle in ((0, 0), (50, 10), (100, 20)):
        u, v = face.Surface.parameter(V(x, 0, 0))
        normal = face.Surface.normal(u, v)
        lean = math.degrees(normal.getAngle(V(0, 0, 1)))
        assert min(lean, 180 - lean) == pytest.approx(angle, abs=0.05)
    assert _crown(conic.Shape, 50) > 0


def test_a_changing_angle_of_a_conic_through_rails(doc):
    conic = _sweep("conic", doc, "Through 4 rails", _line(doc),
                   _line(doc, (0, 15, 3), (100, 15, 3)),
                   _line(doc, (0, 32, 15), (100, 32, 15)))
    conic.Rail5 = (_line(doc, (0, 40, 40), (100, 40, 40)), "Edge1")
    conic.TangentSurface1 = (
        _obj(doc, Part.makePlane(100, 60, V(0, -60, 0))), "Face1")
    assert_recomputes(doc)
    conic.Angle1Change, conic.EndAngle1 = "Linear", 6
    assert_recomputes(doc)
    face, = conic.Shape.Faces
    for x in (0, 30, 100):
        normal = face.Surface.normal(*face.Surface.parameter(V(x, 0, 0)))
        lean = math.degrees(normal.getAngle(V(0, 0, 1)))
        assert min(lean, 180 - lean) == pytest.approx(
            0.06 * x, abs=0.05)


def test_angles_that_turn_a_conic_over(doc):
    conic = _conic(doc, Angle1Change="Linear", EndAngle1=120)
    doc.recompute()
    assert "%" in _issues(conic)["value-impossible"]
    conic.EndAngle1 = -120
    doc.recompute()
    assert "%" in _issues(conic)["value-impossible"]


# -- profiles -----------------------------------------------------------------


def _profile(doc, size=10):
    return _obj(doc, Part.makeLine(V(0, -size, 0), V(0, size, 0)))


def test_the_scale_of_a_profile(doc):
    sweep = _sweep("explicit", doc, "1 rail", _line(doc), Scale=2)
    sweep.Profile = (_profile(doc), "Edge1")
    assert_recomputes(doc)
    assert sweep.Shape.Area == pytest.approx(4000, abs=1e-6)
    sweep.ScaleChange, sweep.EndScale = "Linear", 1
    assert_recomputes(doc)
    assert sweep.Shape.Area == pytest.approx(3000, abs=1e-3)
    sweep.EndScale = 0
    assert_recomputes(doc)
    assert sweep.Shape.isValid()
    assert sweep.Shape.Area == pytest.approx(2000, abs=1e-3)
    sweep.EndScale = -1
    _fails(doc, sweep, "value-impossible", "more than zero")


@pytest.mark.parametrize("other", [False, True])
def test_the_scale_on_a_closed_rail(doc, other):
    """The sweep starts anew where the values turn, and the profile still
    stands where it was drawn."""
    sweep = _sweep("explicit", doc, "1 rail", _ring(doc), FromOtherEnd=other,
                   ScaleChange="Linear", ScaleStopAt=[40],
                   ScaleStopValues=[3])
    sweep.Profile = (_obj(doc, Part.makeLine(V(51, 0, 0), V(53, 0, 4))),
                     "Edge1")
    assert_recomputes(doc)
    edges = Part.Compound(sweep.Shape.Edges)
    for share, scale in ((0, 1), (0.2, 2), (0.4, 3), (0.7, 2)):
        turn = App.Rotation(V(0, 0, 1), 360 * share * (-1 if other else 1))
        place = turn.multVec(V(50 + 3 * scale, 0, 4 * scale))
        assert edges.distToShape(Part.Vertex(place))[0] < 3e-3
    distance, share = sweep.Proxy.values.near(V(0, 60, 0))
    assert distance == pytest.approx(10)
    assert share == pytest.approx(0.75 if other else 0.25)


@pytest.mark.parametrize("mode", ["1 rail", "Rail + direction"])
def test_an_angle_that_stays_the_same_changes_nothing(doc, mode):
    bend = Part.BSplineCurve()
    bend.interpolate([V(0, 0, 0), V(40, 20, 10), V(80, -10, 20),
                      V(120, 0, 0)])
    sweep = _sweep("explicit", doc, mode, _obj(doc, bend.toShape()),
                   Angle=30)
    sweep.Profile = (_profile(doc), "Edge1")
    assert_recomputes(doc)
    area, box = sweep.Shape.Area, sweep.Shape.BoundBox
    sweep.AngleChange, sweep.EndAngle = "Linear", 30
    assert_recomputes(doc)
    assert sweep.Shape.Area == pytest.approx(area, abs=1e-4)
    assert sweep.Shape.BoundBox.DiagonalLength == pytest.approx(
        box.DiagonalLength, abs=1e-4)


def test_a_profile_that_twists(doc):
    sweep = _sweep("explicit", doc, "1 rail", _line(doc),
                   AngleChange="Linear", AngleTurns=1)
    sweep.Profile = (_profile(doc), "Edge1")
    assert_recomputes(doc)
    size = 2 * math.pi / 10
    exact = 100 / (2 * math.pi / 100) * (
        size * math.hypot(1, size) + math.asinh(size))
    assert sweep.Shape.Area == pytest.approx(exact, rel=1e-5)


# -- properties ---------------------------------------------------------------


@pytest.mark.parametrize("kind", ["line", "circle", "conic", "explicit"])
def test_only_what_has_an_effect_is_shown(doc, kind):
    from freecad.GenSurf import features
    from freecad.GenSurf.features.changing import parts
    sweep = getattr(features, f"make_sweep_{kind}")(doc)
    proxy = sweep.Proxy
    for mode in sweep.getEnumerationsOfProperty("Mode"):
        sweep.Mode = mode
        for name in proxy.CHANGE.titles:
            p = parts(name)
            hidden = proxy.unused(sweep)
            assert {p["end"], p["curve"], p["per"]} <= hidden
            if name in hidden or p["change"] in hidden:
                assert p["change"] in hidden
                continue
            setattr(sweep, p["change"], "Smooth")
            assert p["end"] not in proxy.unused(sweep)
            setattr(sweep, p["change"], "Curve")
            hidden = proxy.unused(sweep)
            assert {name, p["end"]} <= hidden
            assert p["curve"] in proxy.required(sweep)
            setattr(sweep, p["change"], "Constant")


def test_another_mode_has_no_old_marks(doc):
    sweep = _sweep("explicit", doc, "1 rail", _line(doc),
                   _line(doc, (0, 10, 0), (100, 10, 0)),
                   AngleChange="Linear", EndAngle=20)
    sweep.Profile = (_obj(doc, Part.makeLine(V(), V(0, 10, 0))), "Edge1")
    assert_recomputes(doc)
    assert len(sweep.Proxy.marks) == 2
    sweep.Mode = "2 rails"
    assert_recomputes(doc)
    assert not sweep.Proxy.marks and not sweep.Proxy.finding


def test_older_sweeps_offer_no_changes(doc):
    strip = _strip(doc, _line(doc))
    strip.GenSurfAlgo = 1
    assert "Length1Change" in strip.Proxy.unused(strip)
    strip.Length1Change = "Linear"
    assert_recomputes(doc)
    assert strip.Shape.Area == pytest.approx(2000, abs=1e-6)


def test_the_end_starts_as_the_start(doc):
    strip = _strip(doc, _line(doc), Length1=33)
    strip.Length1Change = "Linear"
    strip.Proxy.option_chosen(strip, "Length1Change", "Constant")
    assert strip.EndLength1.Value == 33
    strip.EndLength1 = 5
    strip.Length1Change = "Smooth"
    strip.Proxy.option_chosen(strip, "Length1Change", "Linear")
    assert strip.EndLength1.Value == 5


def test_changes_are_saved(doc, tmp_path):
    strip = _strip(doc, _line(doc), Length1Change="Smooth", EndLength1=40,
                   Length1StopAt=[50], Length1StopValues=[60])
    assert_recomputes(doc)
    area, name = strip.Shape.Area, strip.Name
    path = str(tmp_path / "laws.FCStd")
    doc.saveAs(path)
    again = App.openDocument(path, hidden=True)
    try:
        strip = again.getObject(name)
        strip.touch()
        assert_recomputes(again)
        assert strip.Shape.Area == pytest.approx(area, abs=1e-9)
        assert len(strip.Proxy.marks) == 3
    finally:
        App.closeDocument(again.Name)
