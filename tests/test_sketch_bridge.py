"""The bridge between two curve ends inside a sketch: as curved as both its
neighbours, and that it stays so, by the sketch's own constraints."""

import math

import FreeCAD as App
import Part
import pytest
import Sketcher

from freecad.GenSurf.features import sketch_bridge as sb
from freecad.GenSurf.features.base import GenSurfError

V = App.Vector
START, END, MIDDLE = 1, 2, 3


def arc(x, y, radius, first, last):
    return Part.ArcOfCircle(Part.Circle(V(x, y), V(0, 0, 1), radius),
                            math.radians(first), math.radians(last))


def spline(*poles, knots=(0, 1), degree=3, weights=None):
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        [V(*p) for p in poles],
        [degree + 1] + [1] * (len(knots) - 2) + [degree + 1], list(knots),
        False, degree, weights)
    return curve


#: curves that end at (-20, 0), and which end of them does
LEFT = {
    "line": (Part.LineSegment(V(-60, 0), V(-20, 0)), END),
    "arc": (arc(-20, -30, 30, 90, 150), START),
    "wide arc": (arc(-20, -5000, 5000, 90, 90.3), START),
    "spline": (spline((-80, 10), (-70, 20), (-50, 20), (-35, 8), (-20, 0),
                      knots=(0, .2, 1)), END),
    "straight at its end": (spline((-80, 0), (-60, 20), (-40, 0), (-30, 0),
                                   (-20, 0), knots=(0, .6, 1)), END),
    "weighted": (spline((-80, 10), (-60, 20), (-40, 9), (-20, 0),
                        weights=[1, 2, 1.5, 1]), END),
    "parabola": (spline((-60, 10), (-40, 15), (-20, 0), degree=2), END),
}
#: and what they are joined with
RIGHT = {
    "line": (Part.LineSegment(V(30, 40), V(40, 70)), START),
    "arc": (arc(50, 20, 20, 95, 200), START),
    "spline": (spline((80, 40), (60, 50), (45, 30), (25, 25)), END),
}


@pytest.fixture
def sketch():
    doc = App.newDocument("SketchBridge")
    yield doc.addObject("Sketcher::SketchObject", "Sketch")
    App.closeDocument(doc.Name)


def add(sketch, curve):
    geo = sketch.addGeometry(curve[0].copy())
    return geo, curve[1]


def apart(sketch, made, *ends):
    """How far the bridge is from continuing its neighbours: in place, in
    direction (degrees), and in curvature."""
    out = [0.0] * 3
    for at, (geo, pos) in zip((START, END), ends):
        own, other = sb.End(sketch, made, at), sb.End(sketch, geo, pos)
        for k, value in enumerate((
                own.point.distanceToPoint(other.point),
                math.degrees(own.out.getAngle(-other.out)),
                (own.bend - other.bend).Length)):
            out[k] = max(out[k], value)
    return out


def smooth(sketch, made, *ends):
    place, angle, bend = apart(sketch, made, *ends)
    return place < 1e-7 and angle < 1e-4 and bend < 1e-8


def pull(sketch, geo, pos, *by):
    sketch.moveGeometry(geo, pos, V(*by), True)
    assert sketch.solve() == 0


def rules(sketch, kind):
    return [c for c in sketch.Constraints if c.Type == kind]


@pytest.mark.parametrize("right", RIGHT)
@pytest.mark.parametrize("left", LEFT)
def test_follows_its_neighbours(sketch, left, right):
    one, two = add(sketch, LEFT[left]), add(sketch, RIGHT[right])
    made, loose = sb.bridge(sketch, sb.End(sketch, *one),
                            sb.End(sketch, *two))
    assert loose == [] and smooth(sketch, made, one, two)
    own = sb.poles_of(sketch, made)
    for geo, pos, *by in (
            (one[0], one[1], 3, 5), (two[0], two[1], -4, 2),
            (own[1], MIDDLE, 2, 1), (own[-2], MIDDLE, 0, -3),
            (one[0], one[1], -6, -2), (two[0], two[1], 1, 9)):
        pull(sketch, geo, pos, *by)
        assert smooth(sketch, made, one, two), (geo, by)
    assert sb.tidy(sketch) == (0, 0)


def test_follows_a_dimension(sketch):
    one, two = add(sketch, LEFT["arc"]), add(sketch, RIGHT["line"])
    radius = sketch.addConstraint(Sketcher.Constraint("Radius", one[0], 30))
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    for value in (12, 80, 400, 30):
        sketch.setDatum(radius, App.Units.Quantity(f"{value} mm"))
        assert sketch.solve() == 0
        assert smooth(sketch, made, one, two)
        assert sb.End(sketch, made, START).bend.Length == \
            pytest.approx(1 / value)


def test_two_lengths_settle_it(sketch):
    """What is left open is the length of the two handles, and no more."""
    one = add(sketch, LEFT["spline"])
    for pole in sb.poles_of(sketch, one[0]):
        place = sketch.getPoint(pole, MIDDLE)
        for kind, value in (("DistanceX", place.x), ("DistanceY", place.y)):
            sketch.addConstraint(Sketcher.Constraint(
                kind, pole, MIDDLE, value))
    outside = sketch.Document.addObject("Part::Feature", "Outside")
    outside.Shape = Part.Edge(RIGHT["arc"][0])
    sketch.addExternal("Outside", "Edge1")
    two = -3, RIGHT["arc"][1]
    sketch.solve()
    assert sketch.FullyConstrained
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    own = sb.poles_of(sketch, made)
    for at, pole in ((START, own[1]), (END, own[-2])):
        assert not sketch.FullyConstrained
        sketch.addConstraint(Sketcher.Constraint(
            "Distance", made, at, pole, MIDDLE, 14.0))
        assert sketch.solve() == 0 and not sketch.RedundantConstraints
    assert sketch.FullyConstrained and smooth(sketch, made, one, two)


def test_tangent_only(sketch):
    one, two = add(sketch, LEFT["arc"]), add(sketch, RIGHT["arc"])
    before = sketch.GeometryCount
    made, loose = sb.bridge(sketch, sb.End(sketch, *one),
                            sb.End(sketch, *two), sb.TANGENT)
    place, angle, bend = apart(sketch, made, one, two)
    assert place < 1e-7 and angle < 1e-4 and bend > 1e-3 and not loose
    assert sketch.Geometry[made].Degree == 3
    # the curve, its poles and its two knots: no helpers
    assert sketch.GeometryCount == before + 1 + 4 + 2


def test_helpers_are_construction_and_out_of_the_way(sketch):
    one, two = add(sketch, LEFT["spline"]), add(sketch, RIGHT["arc"])
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    for geo in range(made + 1, sketch.GeometryCount):
        assert sketch.getConstruction(geo)
    shown = [c.Type for c in sketch.Constraints
             if not c.InVirtualSpace and
             c.Type not in ("InternalAlignment", "Weight", "Equal")]
    assert shown == ["Tangent", "Tangent"]
    sketch.recompute()
    assert len(sketch.Shape.Edges) == 3 and len(sketch.Shape.Wires) == 1


def test_an_ellipse_is_met_as_it_is_now(sketch):
    """Nothing can hold the curvature there: the bridge has it at first, and
    says so."""
    ellipse = Part.ArcOfEllipse(Part.Ellipse(V(-45, -12), 25, 12), .4, 2.8)
    one, two = add(sketch, (ellipse, START)), add(sketch, RIGHT["line"])
    made, loose = sb.bridge(sketch, sb.End(sketch, *one),
                            sb.End(sketch, *two))
    assert [end.geo for end in loose] == [one[0]]
    assert smooth(sketch, made, one, two)
    pull(sketch, two[0], two[1], 5, 5)
    place, angle, _ = apart(sketch, made, one, two)
    assert place < 1e-7 and angle < 1e-4


def test_references_from_outside(sketch):
    """Projected edges: a line and an arc are followed, when they change
    too."""
    doc = sketch.Document
    box = doc.addObject("Part::Feature", "Outside")
    box.Shape = Part.Compound([
        Part.makeLine(V(-60, 0, 5), V(-20, 0, 5)),
        Part.Edge(arc(50, 20, 20, 95, 200))])
    doc.recompute()
    sketch.addExternal("Outside", "Edge1")
    sketch.addExternal("Outside", "Edge2")
    line = sb.nearest_end(sketch, -3, V(-20, 0))
    bow = sb.nearest_end(sketch, -4, arc(50, 20, 20, 95, 200).StartPoint)
    assert (line.kind, bow.kind) == ("line", "arc")
    made, loose = sb.bridge(sketch, line, bow)
    ends = (line.geo, line.pos), (bow.geo, bow.pos)
    assert loose == [] and smooth(sketch, made, *ends)
    box.Shape = Part.Compound([
        Part.makeLine(V(-60, 5, 5), V(-25, 0, 5)),
        Part.Edge(arc(50, 25, 28, 95, 200))])
    doc.recompute()
    assert sketch.isValid() and smooth(sketch, made, *ends)


def test_one_curve_with_itself(sketch):
    """An open arc closed by a bridge."""
    geo = sketch.addGeometry(arc(0, 0, 20, 30, 250))
    made, _ = sb.bridge(sketch, sb.End(sketch, geo, END),
                        sb.End(sketch, geo, START))
    assert smooth(sketch, made, (geo, END), (geo, START))
    sketch.recompute()
    assert sketch.Shape.Wires[0].isClosed()


def test_starts_as_even_as_the_neighbours(sketch):
    """In the gap of a circle it is nearly the rest of that circle."""
    geo = sketch.addGeometry(arc(0, 0, 20, 30, 330))
    made, _ = sb.bridge(sketch, sb.End(sketch, geo, END),
                        sb.End(sketch, geo, START))
    curve = sketch.Geometry[made]
    for k in range(21):
        assert curve.value(k / 20).Length == pytest.approx(20, abs=0.002)


@pytest.mark.parametrize("order", (sb.TANGENT, sb.CURVATURE))
def test_stays_inside_a_corner(sketch, order):
    one = add(sketch, (Part.LineSegment(V(0, 0), V(90, 0)), END))
    two = add(sketch, (Part.LineSegment(V(100, 60), V(100, 99)), START))
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two),
                        order)
    for pole in sketch.Geometry[made].getPoles():
        assert pole.x < 100 + 1e-9 and pole.y > -1e-9


def test_a_bridge_from_a_bridge(sketch):
    one, two = add(sketch, LEFT["arc"]), add(sketch, RIGHT["line"])
    first, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    sketch.delConstraint(next(
        n for n, c in enumerate(sketch.Constraints) if c.Type == "Tangent"
        and two[0] in (c.First, c.Second)))     # let go of the line
    sketch.solve()
    other = add(sketch, (arc(70, -20, 15, 100, 200), START))
    second, loose = sb.bridge(sketch, sb.End(sketch, first, END),
                              sb.End(sketch, *other))
    assert not loose and smooth(sketch, second, (first, END), other)
    pull(sketch, other[0], other[1], -4, 6)
    assert smooth(sketch, second, (first, END), other)
    assert smooth(sketch, first, one, (second, START))


def test_kept_in_a_file(sketch, tmp_path):
    one, two = add(sketch, LEFT["spline"]), add(sketch, RIGHT["arc"])
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    path = str(tmp_path / "bridge.FCStd")
    sketch.Document.recompute()
    sketch.Document.saveAs(path)
    doc = App.openDocument(path)
    try:
        again = doc.getObject("Sketch")
        assert again.solve() == 0
        pull(again, two[0], two[1], 3, 7)
        assert smooth(again, made, one, two)
        assert sb.tidy(again) == (0, 0)
        again.delGeometry(one[0])
        assert sb.tidy(again)[1] == 1       # the tags are still there
    finally:
        if doc.Name != sketch.Document.Name:
            App.closeDocument(doc.Name)


@pytest.mark.parametrize("left", ("arc", "spline", "weighted"))
def test_helpers_go_with_what_they_need(sketch, left):
    one, two = add(sketch, LEFT[left]), add(sketch, RIGHT["arc"])
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    helpers = len(sb._tags(sketch)) - 1
    sketch.delGeometry(one[0])
    gone, lost = sb.tidy(sketch)
    assert gone == helpers - 6 and lost == 1    # the arc's are still at work
    made, two = made - 1, (two[0] - 1, two[1])
    assert sketch.solve() == 0
    assert (sb.End(sketch, made, END).bend
            - sb.End(sketch, *two).bend).Length < 1e-8
    sketch.delGeometry(made)
    assert sb.tidy(sketch) == (6, 0) and sb._tags(sketch) == []


def test_what_it_refuses(sketch):
    circle = sketch.addGeometry(Part.Circle(V(0, 0), V(0, 0, 1), 5))
    line = sketch.addGeometry(Part.LineSegment(V(10, 0), V(20, 0)))
    next_one = sketch.addGeometry(Part.LineSegment(V(20, 0), V(30, 9)))
    with pytest.raises(GenSurfError) as err:
        sb.nearest_end(sketch, circle, V(5, 0))
    assert err.value.key == "no-ends"
    with pytest.raises(GenSurfError) as err:
        sb.bridge(sketch, sb.End(sketch, line, END),
                  sb.End(sketch, next_one, START))
    assert err.value.key == "ends-together"


def test_the_end_nearest_to_the_click(sketch):
    line = sketch.addGeometry(Part.LineSegment(V(10, 0), V(20, 0)))
    assert sb.nearest_end(sketch, line, V(12, 3)).pos == START
    assert sb.nearest_end(sketch, line, V(16, -3)).pos == END


def test_says_when_a_neighbour_was_made_different(sketch):
    """The knots and weights of a spline are not in the constraints."""
    one, two = add(sketch, LEFT["weighted"]), add(sketch, RIGHT["line"])
    sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    assert sb.tidy(sketch) == (0, 0)
    pole = sb.poles_of(sketch, one[0])[1]
    sketch.addConstraint(Sketcher.Constraint("Weight", pole, 4.0))
    assert sketch.solve() == 0
    assert sb.tidy(sketch) == (0, 1)


def test_a_copy_does_not_harm_the_first(sketch):
    """FreeCAD copies the helpers, but not all that holds them."""
    one, two = add(sketch, LEFT["arc"]), add(sketch, RIGHT["arc"])
    made, _ = sb.bridge(sketch, sb.End(sketch, *one), sb.End(sketch, *two))
    sketch.addCopy(list(range(sketch.GeometryCount)), V(200, 0), False)
    sketch.solve()
    assert sb.tidy(sketch) == (12, 2)
    assert len([t for t in sb._tags(sketch) if t != "1:curve"]) == 12
    pull(sketch, one[0], one[1], 3, -4)
    assert smooth(sketch, made, one, two)
