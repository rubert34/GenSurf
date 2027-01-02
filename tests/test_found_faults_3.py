"""More cases that once gave a wrong result without a word, or were refused
for no reason, in the older tools."""

import math

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features

V = App.Vector
X, Y, UP = V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)


def _put(doc, shape):
    obj = doc.addObject("Part::Feature", "In")
    obj.Shape = shape
    return obj


def _line(*ends):
    return Part.makeLine(*(V(*p) for p in ends))


def _path(*points):
    return Part.makePolygon([V(*p) for p in points])


def _plane(doc, position, normal):
    """A plane without end."""
    plane = doc.addObject("App::Plane", "Plane")
    plane.Placement = App.Placement(V(*position),
                                    App.Rotation(UP, V(*normal)))
    return plane, [""]


def _make(doc, kind, **settings):
    """A tool with its settings, built."""
    obj = getattr(features, f"make_{kind}")(doc)
    for name, value in settings.items():
        setattr(obj, name, value)
    doc.recompute()
    return obj


def _keys(obj):
    return [issue.key for issue in obj.Proxy.issues()]


def _points(shape):
    return sorted(tuple(round(x, 6) + 0.0 for x in v.Point)
                  for v in shape.Vertexes)


# -- where two elements meet -------------------------------------------------

@pytest.mark.parametrize("position, normal, at", (
    ((500, 0, 0), (1, 0, 0), 500), ((0, 0, 0), (1, 0, 0), 0),
    ((-3e4, 0, 0), (1, 0, 0), -3e4),
    ((0, 0, 1e4), (0.01, 0, 1), 1e6)))
def test_two_planes_without_end_meet_wherever_they_are(
        doc, position, normal, at):
    out = _make(doc, "intersection", Element1=_plane(doc, position, normal),
                Element2=_plane(doc, (0, 0, 0), (0, 0, 1)))
    assert not _keys(out) and out.Shape.Length > 100
    for end in out.Shape.Vertexes:
        assert end.Z == pytest.approx(0, abs=1e-6)
        assert end.X == pytest.approx(at, abs=1e-6)


def test_planes_that_lie_alike_do_not_meet(doc):
    out = _make(doc, "intersection", Element1=_plane(doc, (0, 0, 7), (0, 0, 1)),
                Element2=_plane(doc, (0, 0, 0), (0, 0, 1)))
    assert _keys(out) == ["no-intersection"]


@pytest.mark.parametrize("skew", (False, True))
@pytest.mark.parametrize("height", (0, 2))
def test_lines_that_are_extended_meet_where_they_come_closest(
        doc, skew, height):
    out = _make(doc, "intersection",
                Element1=(_put(doc, _line((0, 0, 0), (10, 0, 0))), "Edge1"),
                Element2=(_put(doc, _line((0, 10, height), (10, 9, height))),
                          "Edge1"),
                ExtendLinear1=True, ExtendLinear2=True,
                NonCoplanarSegments=skew)
    if height and not skew:
        assert _keys(out) == ["no-intersection"]
    else:
        assert _points(out.Shape) == [(100, 0, height / 2)]


@pytest.mark.parametrize("whole, other, at", (
    (Part.Wire([_line((0, 0, 0), (10, 0, 0))]),
     _line((20, -5, 0), (20, 5, 0)), (20, 0, 0)),
    (Part.Shell([Part.makePlane(10, 10)]),
     _line((20, 5, -5), (20, 5, 5)), (20, 5, 0))))
def test_what_consists_of_one_straight_piece_is_extended(
        doc, whole, other, at):
    out = _make(doc, "intersection", Element1=(_put(doc, whole), []),
                Element2=(_put(doc, other), []), ExtendLinear1=True)
    assert _points(out.Shape) == [at]


@pytest.mark.parametrize("how, points", (
    ("Curve", [(0, 0, 0), (5, 0, 0), (8, 0, 0)]),
    ("Points", [(0, 0, 0), (5, 0, 0), (8, 0, 0)])))
def test_a_curve_that_lies_in_a_surface_and_crosses_it_too(doc, how, points):
    curve = _path((0, 0, 0), (5, 0, 0), (5, 0, 5), (8, 0, 5), (8, 0, -5))
    out = _make(doc, "intersection", Element1=(_put(doc, curve), []),
                Element2=(_put(doc, Part.makePlane(40, 40, V(-20, -20, 0))),
                          "Face1"), CurveResult=how)
    assert _points(out.Shape) == points
    assert out.Shape.Length == pytest.approx(5 if how == "Curve" else 0)


# -- borders that do not quite touch -----------------------------------------

def _plate(x, y=0.0, z=0.0):
    return Part.makePlane(10, 10, V(x, y, z))


def _mirrored(doc, *shapes):
    """Joined with the image on the other side of x = 0."""
    return _make(doc, "symmetry", Reference=_plane(doc, (0, 0, 0), (1, 0, 0)),
                 Elements=[(_put(doc, shape), "") for shape in shapes],
                 Result="Joined")


def test_halves_join_over_a_small_gap(doc):
    out = _mirrored(doc, _plate(4e-4))
    assert len(out.Shape.Shells) == 1 and len(out.Shape.Faces) == 2
    assert not _keys(out)
    out = _mirrored(doc, Part.makeBox(10, 10, 10, V(4e-4, 0, 0)))
    assert len(out.Shape.Solids) == 1 and not _keys(out)
    out = _mirrored(doc, _line((4e-4, 0, 0), (5, 5, 0)))
    assert len(out.Shape.Wires) == 1 and len(out.Shape.Edges) == 2


def test_halves_that_only_touch_are_told(doc):
    leaning = Part.Face(_path((0, 0, 0), (10, 0, 0), (10, 10, 0),
                              (0.5, 10, 0), (0, 0, 0)))
    assert _keys(_mirrored(doc, leaning)) == ["halves-apart"]
    assert _keys(_mirrored(doc, _plate(0), _plate(1, 20))) == ["halves-apart"]
    # each half in two pieces, and both of them joined
    assert not _keys(_mirrored(doc, _plate(0), _plate(0, 20)))


@pytest.mark.parametrize("gap", (0.0, 5e-4, 5e-3))
def test_the_border_goes_on_where_a_gap_was_joined(doc, gap):
    joined = _make(doc, "join", MergingDistance="0.01 mm",
                   Elements=[(_put(doc, _plate(x)), "") for x in (
                       0, 10 + gap)])
    free = [i for i, e in enumerate(joined.Shape.Edges, 1)
            if len(joined.Shape.ancestorsOfType(e, Part.Face)) == 1]
    assert len(free) == 6
    for i in free:
        for how in ("Connected", "Whole boundary"):
            out = _make(doc, "boundary_curves", Edge=(joined, [f"Edge{i}"]),
                        Propagation=how).Shape
            assert out.ShapeType == "Wire" and out.isClosed()
            assert out.Length == pytest.approx(60, abs=0.02)
    # and it is cut at the joint or beyond it
    ends = [f"Vertex{i}" for i, v in enumerate(joined.Shape.Vertexes, 1)
            if abs(v.Y) < 1e-6 and abs(v.X - 10) > 1]
    bottom = next(i for i in free
                  if joined.Shape.Edges[i - 1].BoundBox.YMax < 1e-6)
    out = _make(doc, "boundary_curves", Edge=(joined, [f"Edge{bottom}"]),
                Limit1=(joined, [ends[0]]), Limit2=(joined, [ends[1]])).Shape
    assert out.ShapeType == "Wire" and len(out.Edges) == 2
    assert out.Length == pytest.approx(20, abs=0.02)
