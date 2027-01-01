"""Loft rails: contact with the sections, direction, accuracy."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector


def _obj(doc, shape, name):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def _keel(doc, name="Keel"):
    """A free-form rail, tighter towards one end."""
    bs = Part.BSplineCurve()
    bs.interpolate([V(0, 0, 0), V(0, 400, -60), V(0, 800, -50),
                    V(0, 1100, 40), V(0, 1150, 200)])
    return _obj(doc, bs.toShape(), name)


def _frame(doc, keel, frac, name):
    """A curved section starting exactly on the rail, somewhere between
    any evenly spaced samples of it."""
    edge = keel.Shape.Edges[0]
    p = edge.valueAt(edge.getParameterByLength(edge.Length * frac))
    bs = Part.BSplineCurve()
    bs.interpolate([p, p + V(90, 0, 25), p + V(130, 0, 120)])
    return _obj(doc, bs.toShape(), name)


def _hull(doc, fracs=(0.1234, 0.4321, 0.6543, 0.9071)):
    keel = _keel(doc)
    return keel, [_frame(doc, keel, f, f"Frame{i}")
                  for i, f in enumerate(fracs)]


def _loft(doc, sections, rails, version=None):
    from freecad.GenSurf.features import make_loft
    loft = make_loft(doc)
    loft.Sections = [(s, "") for s in sections]
    loft.Rails = [(r, "") for r in rails]
    if version is not None:
        loft.GenSurfAlgo = version
    return loft


def _off(shape, obj, lo=0.0, hi=1.0, n=40):
    edge = obj.Shape.Edges[0]
    return max(shape.distToShape(Part.Vertex(edge.valueAt(
        edge.getParameterByLength(
            edge.Length * (lo + (hi - lo) * i / n)))))[0]
        for i in range(n + 1))


def _error(doc, loft):
    from freecad.GenSurf.features.base import GenSurfError
    with pytest.raises(GenSurfError) as err:
        loft.Proxy.execute(loft)
    return err.value


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_rail_touching_between_samples_is_accepted(doc, version):
    """Frames drawn on a rail were refused with a gap, because the gap
    was measured from points sampled along the rail."""
    keel, frames = _hull(doc)
    loft = _loft(doc, frames, [keel], version)
    assert_recomputes(doc)
    assert loft.Shape.isValid()
    assert not loft.Proxy.issues()


def test_surface_follows_the_rail_and_the_sections(doc):
    keel, frames = _hull(doc)
    loft = _loft(doc, frames, [keel])
    assert_recomputes(doc)
    assert _off(loft.Shape, keel, 0.1234, 0.9071) < 3e-3
    assert max(_off(loft.Shape, f, n=12) for f in frames) < 3e-3
    # and stays light: not one set of control points per station
    assert len(loft.Shape.Faces) == 1
    surface = loft.Shape.Faces[0].Surface
    assert surface.NbUPoles <= 100
    assert surface.Continuity in ("C2", "C3", "CN")


def test_sections_may_run_against_the_rail(doc):
    keel, frames = _hull(doc)
    ahead = _loft(doc, frames, [keel])
    back = _loft(doc, frames[::-1], [keel])
    assert_recomputes(doc)
    assert back.Shape.Area == pytest.approx(ahead.Shape.Area, rel=1e-6)
    assert _off(back.Shape, keel, 0.1234, 0.9071) < 3e-3


def test_rail_support_works_against_the_rail(doc):
    """The support's side does not depend on the rail's direction."""
    keel, frames = _hull(doc, (0.1234, 0.4321))
    wall = _obj(doc, keel.Shape.Edges[0].extrude(V(-40, 0, 0)), "Wall")
    areas = []
    for order in (frames, frames[::-1]):
        loft = _loft(doc, order, [keel])
        loft.RailSupports = [(wall, "Face1")]
        loft.RailSupportRows = [0]
        loft.RailContinuities = [1]
        assert_recomputes(doc)
        areas.append(loft.Shape.Area)
    assert areas[0] == pytest.approx(areas[1], rel=1e-4)


def test_messages_name_the_rail_and_the_section(doc):
    keel, frames = _hull(doc)
    second = _obj(doc, keel.Shape.Edges[0].translated(V(0, 0, 0)), "Same")
    frames[2].Placement.Base = V(5, 0, 0)
    err = _error(doc, _loft(doc, frames, [second]))
    assert err.key == "rail-gap"
    assert err.faulty_properties == ("Rails", "Sections")
    assert "rail 1 does not touch section 3" in str(err)
    frames[2].Placement.Base = V(0, 0, 0)
    err = _error(doc, _loft(
        doc, [frames[1], frames[0], frames[2]], [second]))
    assert err.key == "rail-order"
    assert "sections 1 and 2" in str(err)


def test_lofts_that_built_before_keep_the_sampled_rail(doc):
    """Rails met at their ends always worked; before version 4 they are
    still sampled, so those Lofts keep their exact geometry."""
    from freecad.GenSurf.features import loft_rails
    keel = _keel(doc)
    ends = [_frame(doc, keel, f, f"End{f}").Shape.Wires or
            [Part.Wire([doc.getObject(f"End{i}").Shape.Edges[0]])]
            for i, f in enumerate((0, 1))]
    wires = [w[0] for w in ends]
    rail = Part.Wire([keel.Shape.Edges[0]])
    (old, _hits), = loft_rails.place([rail], wires, sampled_first=True)
    (new, _hits), = loft_rails.place([rail], wires)
    assert isinstance(old, loft_rails.PolylineRail)
    assert isinstance(new, loft_rails.CurveRail)


def test_contact_search_without_curve_distance(doc):
    """The fallback finds a contact to well within the tolerance."""
    from freecad.GenSurf.features import loft_rails
    keel, frames = _hull(doc)
    rail = loft_rails.CurveRail(Part.Wire([keel.Shape.Edges[0]]))
    for frame, want in zip(frames, (0.1234, 0.4321, 0.6543, 0.9071)):
        gap, frac = rail.search_contact(
            Part.Wire([frame.Shape.Edges[0]]))
        assert gap < loft_rails.TOUCH_TOL * 0.1
        assert frac == pytest.approx(want, abs=1e-6)


def test_corner_in_a_rail_was_rounded(doc):
    rail = _obj(doc, Part.makePolygon(
        [V(0, 0, 0), V(0, 0, 50), V(0, 80, 50)]), "Bent")
    low = _obj(doc, Part.makeLine(V(0, 0, 0), V(30, 0, 0)), "Low")
    high = _obj(doc, Part.makeLine(V(0, 80, 50), V(30, 80, 50)), "High")
    loft = _loft(doc, [low, high], [rail], version=5)
    assert_recomputes(doc)
    assert [i.key for i in loft.Proxy.issues()] == ["rail-deviation"]
    loft = _loft(doc, [low, high], [rail])   # now there is an edge
    assert_recomputes(doc)
    assert not loft.Proxy.issues()
    assert len(loft.Shape.Faces) == 2
    assert _off(loft.Shape, rail) < 1e-6


def test_skin_allows_rows_that_shrink_to_a_point():
    from freecad.GenSurf.features import skinning
    rows = [[V(math.cos(a) * r, math.sin(a) * r, 10 - r)
             for a in (0, 0.4, 0.8, 1.2, 1.5)] for r in (10, 7, 3, 0)]
    surface, along = skinning.skin(rows)
    assert along[0] == 0.0 and along[-1] == pytest.approx(1.0)
    face = surface.toShape()
    assert face.isValid()
    assert max(face.distToShape(Part.Vertex(p))[0]
               for row in rows for p in row) < 1e-7


def test_loft_keeps_only_the_control_points_it_needs(doc):
    """Rows are added evenly until the surface is close enough; most are
    not needed, and every later cut would have to work through them."""
    keel, frames = _hull(doc)
    now = _loft(doc, frames, [keel], version=5)
    before = _loft(doc, frames, [keel], version=4)
    newest = _loft(doc, frames, [keel])
    for loft in (now, before, newest):
        loft.Stations, loft.Samples = 40, 80   # far more than it needs
    assert_recomputes(doc)
    light = now.Shape.Faces[0].Surface
    dense = before.Shape.Faces[0].Surface

    def size(surface):
        return surface.NbUPoles * surface.NbVPoles

    assert size(light) < 0.4 * size(dense), (size(light), size(dense))
    assert light.UDegree == light.VDegree == 3
    assert set(light.getUMultiplicities()[1:-1]) <= {1}   # curvature
    assert set(light.getVMultiplicities()[1:-1]) <= {1}   # continuous
    u0, u1, v0, v1 = dense.bounds()
    for i in range(60):
        for j in range(60):
            u, v = u0 + (u1 - u0) * i / 59, v0 + (v1 - v0) * j / 59
            assert (light.value(u, v) - dense.value(u, v)).Length <= 1e-4
    assert _off(now.Shape, keel, 0.1234, 0.9071) < 1e-2
    assert size(newest.Shape.Faces[0].Surface) < 0.4 * size(dense)


def test_lighten_drops_what_carries_no_shape():
    from freecad.GenSurf.features import skinning
    rows = [[V(x * 10, y * 10, 0.01 * (x * 10) ** 2) for x in range(12)]
            for y in range(12)]
    dense, _along = skinning.skin(rows)
    light = skinning.lighten(dense, 1e-6)
    assert dense.NbVPoles == 14   # the input is untouched
    assert light.NbVPoles == 4    # straight in that direction
    assert skinning._change(dense, light) <= 1e-6


def test_lighten_leaves_exact_arcs_alone():
    from freecad.GenSurf.features import skinning
    arc = Part.ArcOfCircle(Part.Circle(V(), V(0, 0, 1), 10), 0, 1).toNurbs()
    arcs = []
    for z in range(4):
        curve = arc.copy()
        curve.translate(V(0, 0, z * 5))
        arcs.append(curve)
    surface, _along = skinning.skin_curves(arcs)
    assert skinning.lighten(surface, 1e-3) is surface
