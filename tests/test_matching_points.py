"""Points of a Loft's sections that are paired by hand."""

import math

import FreeCAD as App
import numpy as np
import Part
import pytest

from freecad.GenSurf.features import make_loft

V = App.Vector


@pytest.fixture
def doc():
    document = App.newDocument("Matching")
    yield document
    App.closeDocument(document.Name)


def _add(doc, shape):
    obj = doc.addObject("Part::Feature", "S")
    obj.Shape = shape
    return obj


def _spline(*places):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in places])
    return curve.toShape()


def _at(edge, share):
    return edge.valueAt(edge.getParameterByLength(share * edge.Length))


def _loft(doc, sections, points, **options):
    loft = make_loft(doc)
    loft.Sections = [(_add(doc, s), ["Edge1" if len(s.Edges) == 1 else ""])
                     for s in sections]
    loft.MatchingPoints = [(_add(doc, Part.Vertex(p)), ["Vertex1"])
                           for p in points]
    for name, value in options.items():
        setattr(loft, name, value)
    doc.recompute()
    return loft


def _keys(loft):
    return [issue.key for issue in loft.Proxy.issues()]


def _apart(loft, a, b):
    """How far two points are from lying on one line along the loft."""
    found = []
    for face in loft.Shape.Faces:
        if max(face.distToShape(Part.Vertex(p))[0] for p in (a, b)) < 2e-3:
            (u, _v), (w, _z) = (face.Surface.parameter(p) for p in (a, b))
            low, high = face.ParameterRange[:2]
            gap = abs(u - w) / (high - low)
            found.append(min(gap, 1 - gap) if loft.Shape.Faces[0].Surface
                         .isUClosed() else gap)
    return min(found)


def _crease(loft):
    """The sharpest angle across a line along the loft, in degrees."""
    worst = 0.0
    for face in loft.Shape.Faces:
        surface = face.Surface
        low, high = surface.bounds()[2:]
        for u in surface.getUKnots()[1:-1]:
            for v in np.linspace(low, high, 9):
                worst = max(worst, math.degrees(surface.normal(
                    u - 1e-7, v).getAngle(surface.normal(u + 1e-7, v))))
    return worst


@pytest.fixture
def three():
    return [_spline((0, 0, 0), (10, 5, 0), (20, 0, 0), (40, 3, 0)),
            _spline((0, 0, 30), (20, 8, 30), (30, 0, 30), (42, 2, 30)),
            _spline((0, 2, 60), (10, 6, 60), (33, 0, 60), (41, 3, 60))]


def test_a_set_lies_on_one_line_without_a_crease(doc, three):
    points = [_at(s, f) for s, f in zip(three, (0.3, 0.55, 0.4))]
    loft = _loft(doc, three, points)
    assert _keys(loft) == [] and loft.Shape.isValid()
    assert len(loft.Shape.Faces) == 1
    assert _apart(loft, points[0], points[1]) < 1e-6
    assert _apart(loft, points[0], points[2]) < 1e-6
    assert _crease(loft) < 0.01
    for section in three:
        for p in section.discretize(15):
            assert loft.Shape.distToShape(Part.Vertex(p))[0] < 2e-3
    before = _loft(doc, three, [])
    assert _apart(before, points[0], points[1]) > 0.1


def test_a_section_without_points_is_passed_over(doc, three):
    points = [_at(three[0], 0.3), _at(three[2], 0.5)]
    loft = _loft(doc, three, points)
    assert _keys(loft) == []
    assert _apart(loft, *points) < 1e-6
    middle = _at(three[1], 0.4)    # half-way in place, half-way in share
    assert _apart(loft, points[0], middle) < 2e-3


def test_the_order_of_the_clicks_does_not_matter(doc, three):
    a, b = three[:2]
    loft = _loft(doc, [a, b], [_at(a, 0.3), _at(a, 0.7), _at(b, 0.8),
                               _at(b, 0.55)])
    assert _keys(loft) == []
    assert _apart(loft, _at(a, 0.3), _at(b, 0.55)) < 1e-6
    assert _apart(loft, _at(a, 0.7), _at(b, 0.8)) < 1e-6


def test_a_point_without_a_partner_waits(doc, three):
    a, b = three[:2]
    alone = _loft(doc, [a, b], [_at(a, 0.3)])
    assert _keys(alone) == ["matching-points-wait"]
    assert alone.Shape.isValid()
    loft = _loft(doc, [a, b], [_at(a, 0.3), _at(a, 0.7), _at(b, 0.5)])
    assert _keys(loft) == ["matching-points-wait"]
    assert _apart(loft, _at(a, 0.3), _at(b, 0.5)) < 1e-6


def test_a_point_beside_the_sections_is_refused(doc, three):
    loft = _loft(doc, three, [_at(three[0], 0.3), V(0, 0, 15)])
    assert _keys(loft) == ["matching-point-off"]


def test_points_that_squeeze_a_section_are_refused(doc, three):
    a, b = three[:2]
    loft = _loft(doc, [a, b], [_at(a, 0.02), _at(b, 0.9)])
    assert _keys(loft) == ["matching-points-tangled"]


def test_closed_sections_start_at_the_first_point(doc):
    rings = [Part.makeCircle(10), Part.Ellipse(V(0, 0, 25), 12, 7).toShape(),
             Part.makeCircle(8, V(3, 0, 50))]
    first = [_at(r, f) for r, f in zip(rings, (0.1, 0.25, 0.2))]
    second = [_at(r, f) for r, f in zip(rings, (0.6, 0.7, 0.8))]
    loft = _loft(doc, rings, first + second[::-1])
    assert _keys(loft) == [] and loft.Shape.isValid()
    for row in (first, second):
        assert _apart(loft, row[0], row[1]) < 1e-6
        assert _apart(loft, row[0], row[2]) < 1e-6
    assert _crease(loft) < 0.01


def test_corners_of_a_square_on_a_circle(doc):
    corners = [V(-10, -10, 0), V(10, -10, 0), V(10, 10, 0), V(-10, 10, 0)]
    places = [V(9 * math.cos(t), 9 * math.sin(t), 30) for t in map(
        math.radians, (225, 315, 45, 135))]
    square = Part.makePolygon([*corners, corners[0]])
    loft = _loft(doc, [square, Part.makeCircle(9, V(0, 0, 30))],
                 corners + places)
    assert _keys(loft) == [] and loft.Shape.isValid()
    assert len(loft.Shape.Faces) == 4
    for corner, place in zip(corners, places):   # an edge runs between
        edge = Part.makeLine(corner, place)
        assert min(e.distToShape(Part.Vertex(edge.valueAt(
            edge.LastParameter / 2)))[0] for e in loft.Shape.Edges) < 2e-3


def test_with_a_rail_and_a_support(doc, three):
    rail = _spline((0, 0, 0), (-2, 0, 15), (0, 0, 30), (-2, 2, 45),
                   (0, 2, 60))
    points = [_at(s, f) for s, f in zip(three, (0.3, 0.55, 0.4))]
    loft = _loft(doc, three, points, Rails=[(_add(doc, rail), ["Edge1"])])
    assert _keys(loft) == []
    assert _apart(loft, points[0], points[1]) < 1e-6
    for p in rail.discretize(9):
        assert loft.Shape.distToShape(Part.Vertex(p))[0] < 2e-3


def test_an_older_loft_says_that_it_needs_the_upgrade(doc, three):
    plain = _loft(doc, three, [])
    plain.GenSurfAlgo = 5
    plain.touch()
    doc.recompute()
    area = plain.Shape.Area
    plain.MatchingPoints = [
        (_add(doc, Part.Vertex(_at(s, f))), ["Vertex1"])
        for s, f in zip(three, (0.3, 0.55, 0.4))]
    doc.recompute()
    assert _keys(plain) == ["loft-upgrade-for-matching"]
    assert plain.Shape.Area == pytest.approx(area, rel=1e-12)
