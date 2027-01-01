"""Curvature combs on curves and surfaces."""

import math

import numpy as np
import pytest

import FreeCAD as App
import Part

from freecad.GenSurf.features import make_curvature_comb

V = App.Vector


def _add(doc, shape, name="Base"):
    item = doc.addObject("Part::Feature", name)
    item.Shape = shape
    return item


def _comb(doc, *elements, **options):
    comb = make_curvature_comb(doc)
    comb.Elements = [(e, "") if not isinstance(e, tuple) else e
                     for e in elements]
    for name, value in options.items():
        setattr(comb, name, value)
    doc.recompute()
    return comb


def _pairs(comb):
    return list(zip(comb.Teeth[::2], comb.Teeth[1::2]))


def _arc(radius, first, last, centre=V()):
    return Part.makeCircle(radius, centre, V(0, 0, 1), first, last)


def _keys(comb):
    return [issue.key for issue in comb.Proxy.issues()]


# -- curves -------------------------------------------------------------------


def test_teeth_on_an_arc_point_away_from_its_centre(doc):
    comb = _comb(doc, _add(doc, _arc(10, 0, 180)), KeepScale=True, Scale=20)
    assert len(_pairs(comb)) >= 50
    for start, tip in _pairs(comb):
        assert start.Length == pytest.approx(10)
        assert tip.Length == pytest.approx(12)
    assert "Smallest radius 10" in comb.Proxy.finding


def test_a_straight_line_has_no_curvature(doc):
    comb = _comb(doc, _add(doc, Part.makeLine(V(), V(10, 0, 0))))
    assert "No curvature" in comb.Proxy.finding
    assert not comb.Labels and not _keys(comb)


def test_the_largest_step_between_two_pieces(doc):
    """A bend of 10 goes on into one of 20, and that into a straight."""
    small = _arc(10, 90, 180)
    large = _arc(20, 0, 90, V(0, -10, 0))
    wire = Part.Wire(Part.__sortEdges__([small, large]))
    comb = _comb(doc, _add(doc, wire))
    assert "1 place: at most 0.00° and 50.0%" in comb.Proxy.finding
    assert comb.Labels == [comb.Labels[0], "50%"]
    assert comb.Places[1].distanceToPoint(V(0, 10, 0)) < 1e-6
    line = Part.makeLine(V(-10, 0, 0), V(-10, -30, 0))
    comb = _comb(doc, _add(doc, line), _add(doc, small))
    assert "0.00° and 100.0%" in comb.Proxy.finding


def test_where_a_curve_starts_to_bend_the_other_way(doc):
    curve = Part.BSplineCurve()
    curve.interpolate([V(0, 0), V(10, 6), V(20, 0), V(30, -6), V(40, 0)])
    comb = _comb(doc, _add(doc, curve.toShape()))
    assert len(comb.Turns) == 1
    assert comb.Turns[0].distanceToPoint(V(20, 0, 0)) < 0.2
    comb.Marks = False
    doc.recompute()
    assert not comb.Turns and not comb.Labels
    assert "other way once" in comb.Proxy.finding


def test_the_scale_can_be_kept(doc):
    base = _add(doc, _arc(10, 0, 90))
    free, kept = _comb(doc, base), _comb(doc, base)
    kept.KeepScale = True
    before = kept.Scale
    assert before == pytest.approx(free.Scale)
    base.Shape = _arc(30, 0, 90)
    doc.recompute()
    assert kept.Scale == before and free.Scale > 5 * before
    tooth = [b - a for a, b in _pairs(kept)][3]
    assert tooth.Length == pytest.approx(before / 30)


def test_a_sharp_spot_does_not_hide_the_rest(doc):
    """Its teeth are cut short, and it says so."""
    edges = [Part.makeLine(V(0, 0, 0), V(1, 0, 0)), _arc(
        0.01, 270, 360, V(1, 0.01, 0)), _arc(40, 90, 180, V(
            1.01 + 40, 0.01, 0))]
    comb = _comb(doc, *[_add(doc, e) for e in edges])
    assert len(comb.CutShort) > 3 and "cut short" in comb.Proxy.finding
    assert "Smallest radius 10.00 µm" in comb.Proxy.finding


# -- surfaces -----------------------------------------------------------------


@pytest.mark.parametrize("options, radius", [
    ({"Sections": "Surface lines"}, 10.0),
    ({"Sections": "Planes", "Across": "Z", "Number": 1}, 10.0),
    ({"Sections": "Planes", "Across": "X", "Number": 2},
     math.sqrt(100 - 25)),
    ({"Sections": "Planes", "Spread": "Distance", "Distance": 6}, 8.0),
])
def test_a_ball(doc, options, radius):
    comb = _comb(doc, _add(doc, Part.makeSphere(10)), **options)
    lengths = [(b - a).Length for a, b in _pairs(comb)]
    assert comb.Scale / max(lengths) == pytest.approx(radius, rel=1e-4)
    for start, tip in _pairs(comb):
        assert tip.Length > start.Length


def test_a_slanted_section_of_a_tube_is_an_ellipse(doc):
    """The curvature is that of the section, in its plane."""
    tube = Part.makeCylinder(10, 60, V(0, 0, -30)).Faces[0]
    slant = _add(doc, Part.makeLine(V(), V(0, 1, 1)))
    comb = _comb(doc, _add(doc, tube), Sections="Planes", Across="Picked",
                 DirectionRef=(slant, "Edge1"), Number=1, Samples=100)
    wide = 10 * math.sqrt(2)
    sizes = [comb.Scale / (b - a).Length for a, b in _pairs(comb)]
    assert min(sizes) == pytest.approx(100 / wide, rel=1e-3)
    assert max(sizes) == pytest.approx(wide ** 2 / 10, rel=1e-3)
    across = V(0, 1, 1)
    for start, tip in _pairs(comb):
        assert abs((tip - start).dot(across)) < 1e-9


def test_a_flat_face_shows_nothing_however_its_lines_run(doc):
    surface = Part.BSplineSurface()
    surface.interpolate([[V(x * 10 + y * y, y * 10 + x * x, 0)
                          for y in range(4)] for x in range(4)])
    comb = _comb(doc, _add(doc, surface.toShape()))
    assert "No curvature" in comb.Proxy.finding


def test_separate_surfaces_are_compared_where_they_meet(doc):
    """A quarter of a tube of 10 goes on flat: tangent, not more."""
    bend = _arc(10, 0, 90).extrude(V(0, 0, 20))
    flat = Part.makeLine(V(0, 10, 0), V(-20, 10, 0)).extrude(V(0, 0, 20))
    comb = _comb(doc, _add(doc, bend), _add(doc, flat), Sections="Planes",
                 Across="Z", Number=3)
    assert len(comb.Counts) == 3
    assert "3 places: at most 0.00° and 100.0%" in comb.Proxy.finding


def test_lines_stop_at_a_hole(doc):
    plate = Part.makeCylinder(50, 40, V(), V(0, 0, 1), 60).Faces[0]
    plate = plate.cut(Part.makeCylinder(
        6, 100, V(0, 0, 20), V(math.cos(math.pi / 6), 0.5, 0))).Faces[0]
    comb = _comb(doc, _add(doc, plate), Lines="U", Number=3)
    assert len(comb.Counts) == 4   # the one in the middle is in two parts
    face = plate.Faces[0]
    assert all(face.distToShape(Part.Vertex(start))[0] < 1e-6
               for start, _tip in _pairs(comb))


def test_planes_square_to_a_spine(doc):
    tube = Part.makeTorus(30, 5, V(), V(0, 0, 1), -180, 180, 90)
    spine = _add(doc, _arc(30, 0, 90))
    comb = _comb(doc, _add(doc, tube.Faces[0]), Sections="Across spine",
                 Spine=(spine, "Edge1"), Number=5)
    lengths = [(b - a).Length for a, b in _pairs(comb)]
    assert np.ptp(lengths) < 1e-6
    assert comb.Scale / lengths[0] == pytest.approx(5)
    assert len(comb.Counts) == 5


def test_the_border(doc):
    face = Part.Face(Part.Wire([Part.makeCircle(7)]))
    comb = _comb(doc, _add(doc, face), Sections="Border")
    assert "Smallest radius 7" in comb.Proxy.finding


def test_no_plane_meets_it(doc):
    plate = _add(doc, Part.makePlane(4, 4, V(1, 1, 1)))
    comb = _comb(doc, plate, Sections="Planes", Across="Z",
                 Spread="Distance", Distance=10)
    assert _keys(comb) == ["comb-no-lines"]
    comb.Across, comb.Distance = "X", 0.01
    doc.recompute()
    assert _keys(comb) == ["comb-many"] and len(comb.Counts) == 200


# -- the object ---------------------------------------------------------------


def test_options_are_shown_where_they_matter(doc):
    curve = _add(doc, _arc(5, 0, 90))
    face = _add(doc, Part.makeSphere(5))
    comb = _comb(doc, curve)
    hidden = comb.Proxy.unused(comb)
    assert {"Sections", "Number", "Lines", "Scale"} <= hidden
    assert not {"Samples", "Size"} & hidden
    comb = _comb(doc, face, Sections="Planes", Across="Picked")
    hidden = comb.Proxy.unused(comb)
    assert {"Lines", "Spine", "Distance"} <= hidden
    assert not {"DirectionRef", "Number", "Spread"} & hidden
    assert comb.Proxy.required(comb) == ("Elements", "DirectionRef")


def test_a_comb_from_before(doc):
    """It had one curve, and teeth of a fixed scale if one was given."""
    base = _add(doc, _arc(10, 0, 90))
    comb = make_curvature_comb(doc)
    for name in ("Elements", "KeepScale"):
        comb.removeProperty(name)
    comb.addProperty("App::PropertyLinkSub", "Curve", "Comb", "")
    comb.Curve, comb.Scale = (base, "Edge1"), 20
    comb.Proxy.onDocumentRestored(comb)
    assert not hasattr(comb, "Curve") and comb.KeepScale
    comb.touch()
    doc.recompute()
    start, tip = _pairs(comb)[0]
    assert (tip - start).Length == pytest.approx(2)
