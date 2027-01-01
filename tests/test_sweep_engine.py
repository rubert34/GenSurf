"""Sweep algorithm version 2: accuracy, smoothness, corners, rings."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector


def _obj(doc, shape, name="In"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _spline(doc, *pts, closed=False):
    bs = Part.BSplineCurve()
    if closed:
        bs.interpolate([V(*p) for p in pts], PeriodicFlag=True)
    else:
        bs.interpolate([V(*p) for p in pts])
    return _obj(doc, bs.toShape())


def _keel(doc):
    """Long, with a tight bend near its end."""
    return _spline(doc, (0, 0, 0), (0, 400, -60), (0, 800, -50),
                   (0, 1100, 40), (0, 1150, 200))


def _sheer(doc):
    """Not parallel to the keel, drawn the other way round."""
    return _spline(doc, (30, 1200, 260), (120, 900, 200), (180, 450, 160),
                   (150, 0, 170))


def _sweep(kind, doc, mode, rails, **settings):
    from freecad.GenSurf import features
    sweep = getattr(features, f"make_sweep_{kind}")(doc)
    sweep.Mode = mode
    for k, rail in enumerate(rails):
        setattr(sweep, f"Rail{k + 1}", (rail, "Edge1")
                if len(rail.Shape.Edges) == 1 else (rail, ""))
    for name, value in settings.items():
        setattr(sweep, name, value)
    return sweep


def _off(shape, obj, n=60):
    return max(shape.distToShape(Part.Vertex(p))[0]
               for p in obj.Shape.discretize(n))


def _keys(obj):
    return [i.key for i in obj.Proxy.issues()]


def _profile(doc):
    bs = Part.BSplineCurve()
    bs.interpolate([V(0, 0, 0), V(90, 0, 40), V(150, 0, 170)])
    return _obj(doc, bs.toShape())


@pytest.mark.parametrize("degrees, poles", [
    (0, 7), (1e-6, 7), (45, 7), (120, 7), (121, 11), (240, 11), (300, 15),
    (360, 15)])
def test_arcs_are_exact(degrees, poles):
    from freecad.GenSurf.features import sweep_engine
    span = math.radians(degrees)
    centre = V(3, 4, 5)
    arc, = sweep_engine.arcs([(centre, V(10, 0, 0), V(0, 0, 1), span)])
    assert arc.NbPoles == poles
    assert arc.Continuity in ("C2", "CN")
    for i in range(101):
        p = arc.value(i / 100) - centre
        assert p.Length == pytest.approx(10, abs=1e-12)
    end = arc.value(1.0) - centre
    assert (end - V(10 * math.cos(span), 10 * math.sin(span), 0)
            ).Length < 1e-11


def test_conics_are_exact():
    from freecad.GenSurf.features import sweep_engine
    half = sweep_engine.conic(V(0, 0, 0), V(0, 0, 5), 0.0, V(10, 0, 0))
    w = math.sqrt(0.5)
    quarter = sweep_engine.conic(V(5, 0, 0), V(5, 5, 0) * w, w, V(0, 5, 0))
    for i in range(41):
        assert (half.value(i / 40) - V(5, 0, 0)).Length == \
            pytest.approx(5, abs=1e-12)
        assert quarter.value(i / 40).Length == pytest.approx(5, abs=1e-12)


@pytest.mark.parametrize("kind, mode, settings", [
    ("line", "Between rails", {"Length1": 0, "Length2": 0}),
    ("circle", "2 rails + radius", {"Radius": 300}),
    ("circle", "2 rails + radius", {"Radius": 300, "Solution": 3}),
    ("circle", "Center rail + angles", {"Angle1": 0, "Angle2": 50}),
    ("explicit", "2 rails", {}),
])
def test_sweep_stays_on_long_unparallel_rails(doc, kind, mode, settings):
    """25 stations joined by flat strips missed such rails by
    millimetres."""
    keel, sheer = _keel(doc), _sheer(doc)
    sweep = _sweep(kind, doc, mode, [keel, sheer], **settings)
    if kind == "explicit":
        sweep.Profile = (_profile(doc), "Edge1")
    assert_recomputes(doc)
    assert not _keys(sweep)
    assert sweep.Shape.isValid()
    face, = sweep.Shape.Faces
    assert face.Surface.Continuity in ("C2", "C3", "CN")
    on = [sheer] if "Center" in mode else [keel, sheer]
    assert max(_off(sweep.Shape, rail) for rail in on) < 3e-3


def test_three_and_five_rails_are_all_followed(doc):
    keel, sheer = _keel(doc), _sheer(doc)
    chine = _spline(doc, (110, 0, 40), (140, 430, 20), (90, 880, 60),
                    (20, 1180, 210))
    arc = _sweep("circle", doc, "Through 3 rails", [keel, chine, sheer])
    low = _spline(doc, (60, 0, 8), (80, 420, -30), (50, 850, -5),
                  (8, 1165, 205))
    high = _spline(doc, (140, 0, 100), (170, 440, 90), (110, 890, 130),
                   (26, 1190, 235))
    conic = _sweep("conic", doc, "Through 5 rails",
                   [keel, low, chine, high, sheer])
    conic.GenSurfAlgo = 2   # no exact conic passes these everywhere
    assert_recomputes(doc)
    assert max(_off(arc.Shape, r) for r in (keel, chine, sheer)) < 3e-3
    assert max(_off(conic.Shape, r)
               for r in (keel, low, chine, high, sheer)) < 3e-3


def test_arc_keeps_its_radius_between_stations(doc):
    keel, sheer = _keel(doc), _sheer(doc)
    sweep = _sweep("circle", doc, "2 rails + radius", [keel, sheer],
                   Radius=300)
    assert_recomputes(doc)
    surface = sweep.Shape.Faces[0].Surface
    u0, u1, v0, v1 = surface.bounds()
    for j in range(1, 60):
        v = v0 + (v1 - v0) * j / 60
        a, b, c = (surface.value(u0 + (u1 - u0) * t, v)
                   for t in (0, 0.5, 1))
        assert Part.Circle(a, b, c).Radius == pytest.approx(300, abs=0.02)


def test_conic_is_tangent_to_both_surfaces(doc):
    from freecad.GenSurf.features import make_sweep_conic
    keel, sheer = _keel(doc), _sheer(doc)
    floor = _obj(doc, keel.Shape.Edges[0].extrude(V(-80, 0, 20)))
    wall = _obj(doc, sheer.Shape.Edges[0].extrude(V(15, 0, 90)))
    sweep = make_sweep_conic(doc)
    sweep.Rail1, sweep.Rail2 = (keel, "Edge1"), (sheer, "Edge1")
    sweep.TangentSurface1 = (floor, "Face1")
    sweep.TangentSurface2 = (wall, "Face1")
    assert_recomputes(doc)
    assert not _keys(sweep)
    face, = sweep.Shape.Faces
    for rail, support in ((keel, floor), (sheer, wall)):
        for p in rail.Shape.discretize(40):
            normals = []
            for f in (face, support.Shape.Faces[0]):
                u, v = f.Surface.parameter(p)
                normals.append(f.Surface.normal(u, v))
            angle = math.degrees(normals[0].getAngle(normals[1]))
            assert min(angle, 180 - angle) < 0.05


def test_tube_is_round_everywhere(doc):
    keel = _keel(doc)
    tube = _sweep("circle", doc, "Center rail + radius", [keel], Radius=9)
    assert_recomputes(doc)
    assert not _keys(tube)
    assert len(tube.Shape.Faces) == 1
    for p in keel.Shape.discretize(80)[3:-3]:
        assert tube.Shape.distToShape(Part.Vertex(p))[0] == \
            pytest.approx(9, abs=3e-3)


def test_tube_that_folds_is_reported(doc):
    arc = _obj(doc, Part.makeCircle(20, V(), V(0, 0, 1), 0, 90))
    tube = _sweep("circle", doc, "Center rail + radius", [arc], Radius=25)
    assert_recomputes(doc)
    assert _keys(tube) == ["tube-folds"]
    tube.Radius = 15
    assert_recomputes(doc)
    assert not _keys(tube)


def test_ring_is_a_closed_torus(doc):
    circle = _obj(doc, Part.makeCircle(50))
    ring = _sweep("circle", doc, "Center rail + radius", [circle],
                  Radius=10)
    assert_recomputes(doc)
    assert ring.Shape.isValid()
    # the sweep's 0.001 mm on a 10 mm radius allows 2e-4
    assert ring.Shape.Area == pytest.approx(4 * math.pi ** 2 * 500,
                                            rel=1e-4)
    shell = Part.Shell(ring.Shape.Faces)
    assert shell.isClosed()
    solid = Part.Solid(shell)
    assert solid.isValid()
    assert abs(solid.Volume) == pytest.approx(
        2 * math.pi ** 2 * 50 * 100, rel=1e-4)


def test_ring_has_no_kink_at_its_seam(doc):
    """A loop out of plane: the tube must also close without a twist."""
    loop = _spline(doc, (60, 0, 0), (0, 50, 25), (-70, 0, -10),
                   (0, -45, 30), closed=True)
    ring = _sweep("circle", doc, "Center rail + radius", [loop], Radius=6)
    assert_recomputes(doc)
    surface = ring.Shape.Faces[0].Surface
    u0, u1, v0, v1 = surface.bounds()
    for i in range(17):
        u = u0 + (u1 - u0) * i / 16
        assert (surface.value(u, v0) - surface.value(u, v1)).Length < 1e-6
        kink = surface.normal(u, v0).getAngle(surface.normal(u, v1))
        assert math.degrees(kink) < 0.02
    assert Part.Shell(ring.Shape.Faces).isClosed()


def test_closed_rail_ends_where_it_starts(doc):
    """The measured length stopped 0.0005 mm short on this loop."""
    from freecad.GenSurf.features.loft_sections import Section
    loop = _spline(doc, (60, 0, 0), (0, 50, 25), (-70, 0, -10),
                   (0, -45, 30), closed=True)
    path = Section.from_wire(Part.Wire(loop.Shape.Edges))
    assert (path.point_at(1.0) - path.point_at(0.0)).Length < 1e-9


def test_closed_rails_with_a_corner_start_there(doc):
    """Drawn from the middle of a smooth arc: no extra face edge there."""
    def drop(z):
        c = 20 * math.sqrt(0.5)
        return _obj(doc, Part.Wire([
            Part.Arc(V(-20, 0, z), V(-c, -c, z), V(0, -20, z)).toShape(),
            Part.makeLine(V(0, -20, z), V(40, 0, z)),
            Part.makeLine(V(40, 0, z), V(0, 20, z)),
            Part.Arc(V(0, 20, z), V(-c, c, z), V(-20, 0, z)).toShape()]))
    low, high = drop(0), drop(15)
    band = _sweep("line", doc, "Between rails", [low, high], Length1=0,
                  Length2=0)
    assert_recomputes(doc)
    assert len(band.Shape.Faces) == 3
    assert len(band.Shape.Shells) == 1
    assert band.Shape.Area == pytest.approx(low.Shape.Length * 15, rel=5e-5)
    assert all(_off(band.Shape, r) < 1.5e-3 for r in (low, high))


def test_closed_rails_with_different_starts_are_lined_up(doc):
    low = _obj(doc, Part.makeCircle(50))
    high = _obj(doc, Part.makeCircle(50))
    high.Placement = App.Placement(V(0, 0, 20),
                                   App.Rotation(V(0, 0, 1), 130))
    band = _sweep("line", doc, "Between rails", [low, high], Length1=0,
                  Length2=0)
    assert_recomputes(doc)
    assert band.Shape.Area == pytest.approx(2 * math.pi * 50 * 20, rel=1e-5)


def test_corner_in_the_rails_makes_two_faces(doc):
    low = _obj(doc, Part.makePolygon([V(0, 0, 0), V(40, 0, 0),
                                      V(40, 30, 0)]))
    high = _obj(doc, Part.makePolygon([V(0, 0, 10), V(40, 0, 10),
                                       V(40, 30, 10)]))
    band = _sweep("line", doc, "Between rails", [low, high], Length1=0,
                  Length2=0)
    assert_recomputes(doc)
    assert len(band.Shape.Faces) == 2
    assert len(band.Shape.Shells) == 1
    assert band.Shape.Area == pytest.approx(700, rel=1e-9)
    assert not _keys(band)


def _elbow(z=0, inset=0):
    """An L of 40 by 30 mm; inset moves it into the bend."""
    return Part.makePolygon([V(0, inset, z), V(40 - inset, inset, z),
                             V(40 - inset, 30, z)])


def _curved_elbow():
    return Part.Wire([
        Part.makeLine(V(0, 0, 0), V(40, 0, 0)),
        Part.Arc(V(40, 0, 0), V(46, 16, 0), V(40, 30, 0)).toShape()])


def _tube(doc, rail, radius, **settings):
    tube = _sweep("circle", doc, "Center rail + radius", [_obj(doc, rail)],
                  Radius=radius, **settings)
    assert_recomputes(doc)
    return tube


def test_tube_turns_a_corner_with_a_mitre(doc):
    tube = _tube(doc, _elbow(), 5)
    assert not _keys(tube)
    assert tube.Shape.isValid()
    assert len(tube.Shape.Shells) == 1
    assert [type(f.Surface).__name__ for f in tube.Shape.Faces] == \
        ["Cylinder"] * 2
    # what the mitre removes inside the bend it adds outside
    assert tube.Shape.Area == pytest.approx(2 * math.pi * 5 * 70, rel=1e-6)


def test_tube_turns_a_corner_rounded(doc):
    tube = _tube(doc, _elbow(), 5, Corners="Rounded")
    assert not _keys(tube)
    assert len(tube.Shape.Shells) == 1
    assert len(tube.Shape.Faces) == 3
    # both legs lose 2 r^2 inside; a quarter of a sphere closes the rest
    assert tube.Shape.Area == pytest.approx(
        2 * math.pi * 5 * 70 - 4 * 25 + math.pi * 25, rel=1e-6)


@pytest.mark.parametrize("corners", ["Mitred", "Rounded"])
@pytest.mark.parametrize("lift", [0, 12])
def test_ring_with_corners_closes_into_a_solid(doc, corners, lift):
    ring = _tube(doc, Part.makePolygon([
        V(0, 0, 0), V(40, 0, 0), V(40, 30, lift), V(0, 30, -lift),
        V(0, 0, 0)]), 3, Corners=corners)
    assert not _keys(ring)
    shell, = ring.Shape.Shells
    assert shell.isClosed()
    assert Part.Solid(shell).isValid()


def test_ring_with_one_corner_closes_into_a_solid(doc):
    c = 10 * math.sqrt(3)
    ring = _tube(doc, Part.Wire([
        Part.makeLine(V(c, 10, 0), V(0, 40, 0)),
        Part.makeLine(V(0, 40, 0), V(-c, 10, 0)),
        Part.Arc(V(-c, 10, 0), V(0, -20, 0), V(c, 10, 0)).toShape()]), 2)
    assert not _keys(ring)
    shell, = ring.Shape.Shells
    assert shell.isClosed()
    assert Part.Solid(shell).isValid()


@pytest.mark.parametrize("corners", ["Mitred", "Rounded"])
def test_tube_corner_next_to_a_curved_leg(doc, corners):
    """The halves differ inside the bend: a flat cut leaves a gap."""
    tube = _tube(doc, _curved_elbow(), 4, Corners=corners)
    assert not _keys(tube)
    assert tube.Shape.isValid()
    assert len(tube.Shape.Shells) == 1
    for p in tube.Rail1[0].Shape.discretize(60)[4:-4]:
        away = tube.Shape.distToShape(Part.Vertex(p))[0]
        assert away == pytest.approx(4, abs=3e-3)


def test_corner_after_a_spline_is_exact(doc):
    """The spline's measured length put the corner 4 microns off, and the
    next leg started with a side step."""
    from freecad.GenSurf.features.sweep_engine import Rails
    bs = Part.BSplineCurve()
    bs.interpolate([V(0, 0, 0), V(20, 14, 0), V(40, 0, 0)])
    rail = Part.Wire([bs.toShape(),
                      Part.makeLine(V(40, 0, 0), V(70, 20, 10))])
    before, after = Rails([rail]).legs
    assert (before.points(before.end)[0] - V(40, 0, 0)).Length < 1e-9
    assert (after.points(after.start)[0] - V(40, 0, 0)).Length < 1e-9
    tube = _tube(doc, rail, 3)
    assert not _keys(tube)
    assert len(tube.Shape.Shells) == 1


def test_many_corners(doc):
    """On short legs the direction after a corner was read from the leg
    before it, so the corner was not seen."""
    from freecad.GenSurf.features import sweep_corners
    from freecad.GenSurf.features.sweep_engine import Rails
    rail = Part.makePolygon(
        [V(50 * math.cos(i / 20), 50 * math.sin(i / 20), 0)
         for i in range(101)])
    assert len(sweep_corners.find(
        Rails([rail]), lambda leg, f: leg.points(f),
        lambda leg, f: leg.tangent(f))) == 99
    tube = _tube(doc, rail, 5)
    assert not _keys(tube)
    assert tube.Shape.isValid()
    assert len(tube.Shape.Shells) == 1
    assert len(tube.Shape.Faces) == 100


def test_corner_too_sharp_is_left_open_and_reported(doc):
    tube = _tube(doc, Part.makePolygon([V(0, 0, 0), V(40, 0, 0),
                                        V(0, 7, 0)]), 2)
    assert _keys(tube) == ["rail-corner"]
    assert len(tube.Shape.Faces) == 2


def test_leg_shorter_than_its_mitres_is_reported(doc):
    tube = _tube(doc, Part.makePolygon([V(0, 0, 0), V(40, 0, 0),
                                        V(40, 3, 0), V(80, 3, 0)]), 5)
    assert _keys(tube) == ["rail-corner"]


@pytest.mark.parametrize("rails, settings, area", [
    # a quarter arc of radius 5 around the elbow
    ([_elbow(0), _elbow(5)], {"Mode": "Center rail + angles",
                              "Angle1": -45, "Angle2": 45},
     math.pi / 2 * 5 * 70),
    ([_elbow(0), _elbow(12)], {"Mode": "2 rails + radius", "Radius": 9},
     None),
    ([_elbow(0), _elbow(0, 8)], {"Mode": "2 rails + radius", "Radius": 9},
     None),
], ids=["angles", "stacked", "frame"])
def test_arcs_turn_a_corner(doc, rails, settings, area):
    rails = [_obj(doc, r) for r in rails]
    mode = settings["Mode"]
    sweep = _sweep("circle", doc, mode, rails,
                   **{k: v for k, v in settings.items() if k != "Mode"})
    assert_recomputes(doc)
    assert not _keys(sweep)
    assert len(sweep.Shape.Faces) == 2
    assert len(sweep.Shape.Shells) == 1
    if area:
        assert sweep.Shape.Area == pytest.approx(area, rel=1e-5)
    else:
        assert max(_off(sweep.Shape, r) for r in rails) < 3e-3


@pytest.mark.parametrize("angle, slope", [(0, 0), (30, 0), (-30, 0),
                                          (20, 9)])
def test_drafted_strips_turn_a_corner(doc, angle, slope):
    rail = _obj(doc, Part.makePolygon([V(0, 0, 0), V(40, 0, slope),
                                       V(40, 30, 0)]))
    sweep = _sweep("line", doc, "Draft from direction", [rail], Length1=6,
                   Angle=angle)
    assert_recomputes(doc)
    assert not _keys(sweep)
    assert len(sweep.Shape.Faces) == 2
    assert len(sweep.Shape.Shells) == 1
    if not slope:  # leaning out by 6 sin(angle) makes both strips longer
        lean = 6 * math.sin(math.radians(angle))
        assert sweep.Shape.Area == pytest.approx(6 * (70 + lean), rel=1e-6)


def test_conic_turns_a_corner(doc):
    from freecad.GenSurf.features import make_sweep_conic
    sheet = Part.Face(Part.makePolygon([
        V(-9, -9, 0), V(90, -9, 0), V(90, 90, 0), V(-9, 90, 0),
        V(-9, -9, 0)]))
    sweep = make_sweep_conic(doc)
    rails = [_obj(doc, _elbow(0)), _obj(doc, _elbow(12))]
    sweep.Rail1, sweep.Rail2 = ((r, "") for r in rails)
    sweep.TangentSurface1 = (_obj(doc, sheet), "Face1")
    sweep.TangentSurface2 = (_obj(doc, sheet.translated(V(0, 0, 12))),
                             "Face1")
    assert_recomputes(doc)
    assert not _keys(sweep)
    assert len(sweep.Shape.Shells) == 1
    assert max(_off(sweep.Shape, r) for r in rails) < 3e-3


def test_corners_are_paired_with_corners(doc):
    """By length, the corners of an outer and an inner frame drift
    apart."""
    rails = [_obj(doc, _elbow(0)), _obj(doc, _elbow(0, 8))]
    band = _sweep("line", doc, "Between rails", rails, Length1=0, Length2=0)
    assert_recomputes(doc)
    assert len(band.Shape.Faces) == 2
    assert band.Shape.Area == pytest.approx(40 * 30 - 32 * 22, rel=1e-9)


@pytest.mark.parametrize("mode", ["1 rail", "Rail + direction"])
def test_curve_profile_turns_with_the_rail_at_a_corner(doc, mode):
    """It kept its orientation, so the second leg came out flat."""
    sweep = _sweep("explicit", doc, mode, [_obj(doc, _elbow())])
    sweep.Profile = (_obj(doc, Part.makeLine(V(0, 0, 0), V(0, 3, 3))),
                     "Edge1")
    assert_recomputes(doc)
    assert sweep.Shape.Area == pytest.approx(3 * math.sqrt(2) * 67, rel=1e-6)


def test_profile_corner_stays_sharp(doc):
    keel, sheer = _keel(doc), _sheer(doc)
    bent = _obj(doc, Part.makePolygon([V(0, 0, 0), V(120, 0, 20),
                                       V(150, 0, 170)]))
    sweep = _sweep("explicit", doc, "2 rails", [keel, sheer])
    sweep.Profile = (bent, "")
    assert_recomputes(doc)
    assert len(sweep.Shape.Faces) == 2
    assert len(sweep.Shape.Shells) == 1
    # the profile itself is the first section
    assert _off(sweep.Shape, bent) < 1e-6
    assert max(_off(sweep.Shape, r) for r in (keel, sheer)) < 3e-3


@pytest.mark.parametrize("kind, mode, settings", [
    ("line", "Between rails", {"Length1": 0, "Length2": 0}),
    ("circle", "2 rails + radius", {"Radius": 300}),
    ("explicit", "2 rails", {}),
])
def test_rails_may_meet_at_an_end(doc, kind, mode, settings):
    keel = _spline(doc, (0, 0, 0), (0, 400, -60), (0, 900, 200))
    sheer = _spline(doc, (150, 0, 170), (110, 450, 180), (0, 900, 200))
    sweep = _sweep(kind, doc, mode, [keel, sheer], **settings)
    if kind == "explicit":
        sweep.Profile = (_profile(doc), "Edge1")
    assert_recomputes(doc)
    assert sweep.Shape.isValid()
    assert max(_off(sweep.Shape, r) for r in (keel, sheer)) < 3e-3


def test_radius_too_small_says_where(doc):
    from freecad.GenSurf.features.base import GenSurfError
    sweep = _sweep("circle", doc, "2 rails + radius",
                   [_keel(doc), _sheer(doc)], Radius=50)
    with pytest.raises(GenSurfError, match="% of their length"):
        sweep.Proxy.execute(sweep)


def test_version_1_sweeps_keep_their_stations(doc):
    keel, sheer = _keel(doc), _sheer(doc)
    sweep = _sweep("circle", doc, "2 rails + radius", [keel, sheer],
                   Radius=400)
    sweep.GenSurfAlgo = 1
    sheer.Shape = sheer.Shape.Edges[0].Curve.toShape().reversed()
    doc.recompute()
    assert len(sweep.Shape.Faces) == 24
    assert sweep.Proxy.upgrade_algorithm(sweep)
    assert_recomputes(doc)
    assert len(sweep.Shape.Faces) == 1


def test_profile_angle_turns_about_the_rails_own_direction(doc):
    """It turned about the mean direction of the rail's first eighth."""
    arc = _obj(doc, Part.makeCircle(100, V(), V(0, 0, 1), 0, 90))
    sweep = _sweep("explicit", doc, "Rail + direction", [arc], Angle=90)
    sweep.Profile = (_obj(doc, Part.makeLine(
        V(100, 0, 0), V(100, 0, 8))), "Edge1")
    assert_recomputes(doc)
    # square to the rail at its start: the upright line turns radial
    ends = (V(108, 0, 0), V(92, 0, 0))
    assert min((v.Point - end).Length for v in sweep.Shape.Vertexes
               for end in ends) < 1e-6


# -- a profile along one rail (version 3) -------------------------------------


def _small_profile(doc, rail, at=0.0, size=8.0):
    """A bent profile square to the rail, starting on it, and the
    direction from its start to its end."""
    edge = rail.Shape.Edges[0]
    u = edge.Curve.parameterAtDistance(edge.Length * at,
                                       edge.FirstParameter)
    p, t = edge.valueAt(u), edge.tangentAt(u)
    x = t.cross(V(0, 0, 1)).normalize()
    bs = Part.BSplineCurve()
    bs.interpolate([p, p + x * (size / 2) + x.cross(t) * (size / 5),
                    p + x * size])
    return _obj(doc, bs.toShape()), x


def _winding(doc):
    """Bends to and fro, up and down."""
    return _spline(doc, *[(40 * math.sin(i * .9), i * 100,
                           25 * math.cos(i * .7)) for i in range(7)])


def _creases(surface):
    """Largest angle between the sides of a knot along the rail."""
    u0, u1, v0, v1 = surface.bounds()
    step, worst = (v1 - v0) * 1e-7, 0.0
    for v in surface.getVKnots()[1:-1]:
        for u in (u0, (u0 + u1) / 2, u1):
            a, b = (surface.getDN(u, v + d, 0, 1) for d in (-step, step))
            worst = max(worst, math.degrees(a.getAngle(b)))
    return worst


def test_a_profile_on_a_helix_turns_as_the_exact_solution(doc):
    """The direction that turns least falls behind the helix's own normal
    by torsion times length. The kernel's sweep was 1.5 mm off."""
    radius, pitch = 80.0, 60.0
    rail = _obj(doc, Part.makeHelix(pitch, 2 * pitch, radius))
    profile, x = _small_profile(doc, rail)
    sweep = _sweep("explicit", doc, "1 rail", [rail],
                   Profile=(profile, "Edge1"))
    assert_recomputes(doc)
    edge = rail.Shape.Edges[0]
    c = pitch / (2 * math.pi)
    torsion = c / (radius ** 2 + c ** 2)

    def helix(f):
        u = edge.Curve.parameterAtDistance(edge.Length * f,
                                           edge.FirstParameter)
        p, t = edge.valueAt(u), edge.tangentAt(u)
        n = V(-p.x, -p.y, 0).normalize()
        return p, n, t.cross(n)
    _p, n, b = helix(0)
    start = math.atan2(x.dot(b), x.dot(n))
    for i in range(9):
        p, n, b = helix(i / 8)
        a = start - torsion * edge.Length * i / 8
        end = p + (n * math.cos(a) + b * math.sin(a)) * 8
        assert sweep.Shape.distToShape(Part.Vertex(end))[0] < 2e-3


@pytest.mark.parametrize("mode", ("1 rail", "Rail + direction"))
def test_a_profile_along_a_winding_rail_has_no_crease(doc, mode):
    rail = _winding(doc)
    profile, _x = _small_profile(doc, rail)
    sweep = _sweep("explicit", doc, mode, [rail],
                   Profile=(profile, "Edge1"))
    assert_recomputes(doc)
    face, = sweep.Shape.Faces
    assert face.Surface.Continuity in ("C2", "CN")
    assert _creases(face.Surface) < 0.01
    assert _off(sweep.Shape, rail) < 2e-3
    assert _off(sweep.Shape, profile) < 2e-3
    for offset in (2, -2):  # refused before
        assert face.makeOffsetShape(offset, 1e-3).isValid()


@pytest.mark.parametrize("at", (0.0, 0.4, 1.0))
def test_the_sweep_passes_through_its_profile(doc, at):
    rail = _winding(doc)
    profile, _x = _small_profile(doc, rail, at)
    sweep = _sweep("explicit", doc, "1 rail", [rail],
                   Profile=(profile, "Edge1"))
    assert_recomputes(doc)
    assert _off(sweep.Shape, profile) < 2e-3
    assert _off(sweep.Shape, rail) < 2e-3


def test_a_straight_profile_beside_the_rail_stays_in_place(doc):
    rail = _winding(doc)
    edge = rail.Shape.Edges[0]
    u = edge.Curve.parameterAtDistance(edge.Length * 0.4,
                                       edge.FirstParameter)
    p, t = edge.valueAt(u), edge.tangentAt(u)
    x = t.cross(V(0, 0, 1)).normalize()
    beside = _obj(doc, Part.makeLine(p + x * 10, p + x * 18))
    sweep = _sweep("explicit", doc, "1 rail", [rail],
                   Profile=(beside, "Edge1"))
    assert_recomputes(doc)
    assert _off(sweep.Shape, beside) < 2e-3
    gaps = [sweep.Shape.distToShape(Part.Vertex(q))[0]
            for q in rail.Shape.discretize(20)]
    assert max(abs(gap - 10) for gap in gaps) < 5e-3


def test_a_folded_profile_keeps_its_edges_sharp(doc):
    rail = _winding(doc)
    profile, x = _small_profile(doc, rail)
    p = rail.Shape.Edges[0].valueAt(rail.Shape.Edges[0].FirstParameter)
    up = x.cross(rail.Shape.Edges[0].tangentAt(
        rail.Shape.Edges[0].FirstParameter))
    corners = [p, p + x * 8, p + x * 8 + up * 8, p + up * 8, p]
    square = _obj(doc, Part.Wire([Part.makeLine(a, b) for a, b
                                  in zip(corners, corners[1:])]))
    sweep = _sweep("explicit", doc, "1 rail", [rail], Profile=(square, ""))
    assert_recomputes(doc)
    assert sweep.Shape.isValid() and len(sweep.Shape.Shells) == 1
    assert len(sweep.Shape.Faces) == 4
    assert all(_creases(f.Surface) < 0.01 for f in sweep.Shape.Faces)


def test_lines_and_arcs_stay_with_the_exact_kernel_sweep(doc):
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    rail = _obj(doc, Part.Arc(V(0, 0, 0), V(60, 25, 0),
                              V(120, 0, 0)).toShape())
    profile, _x = _small_profile(doc, rail)
    sweep = _sweep("explicit", doc, "1 rail", [rail],
                   Profile=(profile, "Edge1"))
    new = sweep.Proxy.build(sweep)
    setattr(sweep, ALGO_PROPERTY, 2)
    old = sweep.Proxy.build(sweep)
    assert math.isclose(new.Area, old.Area, rel_tol=1e-12)


def test_an_old_profile_sweep_keeps_its_shape(doc):
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    rail = _winding(doc)
    profile, _x = _small_profile(doc, rail)
    sweep = _sweep("explicit", doc, "1 rail", [rail],
                   Profile=(profile, "Edge1"))
    setattr(sweep, ALGO_PROPERTY, 2)
    old = sweep.Proxy.build(sweep).Faces[0].Surface
    setattr(sweep, ALGO_PROPERTY, 3)
    new = sweep.Proxy.build(sweep).Faces[0].Surface
    assert old.Continuity == "C0"
    assert new.NbVPoles < old.NbVPoles / 2


def test_a_rail_along_the_direction_is_explained(doc):
    from freecad.GenSurf.features.base import GenSurfError
    rail = _spline(doc, (0, 0, 0), (20, 0, 30), (0, 0, 60), (-20, 0, 30))
    flat = _obj(doc, Part.makeLine(V(0, 0, 0), V(0, 8, 0)))
    sweep = _sweep("explicit", doc, "Rail + direction", [rail],
                   Profile=(flat, "Edge1"), DirectionVector=V(0, 0, 1))
    with pytest.raises(GenSurfError) as err:
        sweep.Proxy.build(sweep)
    assert err.value.key == "rail-along-direction"
