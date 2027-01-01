"""Picks are read where the user sees them: inside moved containers,
through links to containers, from a container of one's own, and again
after a container has moved."""

import FreeCAD as App
import Part
import pytest

from freecad.GenSurf import features as gs

V = App.Vector
UP = App.Placement(V(40, -25, 80), App.Rotation(V(1, 2, 3), 50))
ASIDE = App.Placement(V(-300, 10, 5), App.Rotation(V(0, 1, 1), -70))


def _spline(points):
    curve = Part.BSplineCurve()
    curve.interpolate([V(*p) for p in points])
    return curve.toShape()


def _shapes():
    low = _spline([(0, 0, 0), (40, 8, 5), (100, 0, 0)])
    high = _spline([(0, 60, 10), (50, 66, 22), (100, 60, 10)])
    return {
        "low": low, "high": high,
        "face": Part.makeRuledSurface(low, high),
        "plane": Part.makePlane(200, 200, V(-50, -50, -5)),
        "box": Part.makeBox(30, 20, 10),
        "line": Part.makeLine(V(0, 0, 0), V(0, 0, 50)),
        "mark": Part.makeLine(V(0, 0, -5), V(60, 20, -5)),
        "wall": Part.Face(Part.makePolygon([
            V(50, y, z) for y, z in ((-200, -200), (200, -200), (200, 200),
                                     (-200, 200), (-200, -200))])),
    }


def _loft(doc, p):
    obj = gs.make_loft(doc)
    obj.Sections = [p("low"), p("high")]
    return obj


def _blend(doc, p):
    obj = gs.make_blend_surface(doc)
    obj.Curve1, obj.Curve2 = p("low"), p("high")
    return obj


def _developable(doc, p):
    obj = gs.make_developable(doc)
    obj.Rail1, obj.Rail2 = p("low"), p("high")
    return obj


def _join(doc, p):
    obj = gs.make_join(doc)
    obj.Elements = [p("face"), p("box", "Face1")]
    obj.CheckConnectivity = False
    return obj


def _extract(doc, p):
    obj = gs.make_extract(doc)
    obj.Elements = [p("box", "Face1")]
    obj.Propagations, obj.Complementary = [0], True
    return obj


def _boundary(doc, p):
    obj = gs.make_boundary_curves(doc)
    obj.Edge = p("face", "Edge1")
    return obj


def _extend(doc, p):
    obj = gs.make_extend(doc)
    obj.Boundary = p("face", "Edge1")
    return obj


def _fill(doc, p):
    obj = gs.make_fill(doc)
    obj.Boundary = [p("box", f"Edge{k}") for k in (1, 2, 3, 4)]
    return obj


def _bridge(doc, p):
    obj = gs.make_bridge_curve(doc)
    obj.Point1, obj.Point2 = p("low", "Vertex2"), p("high", "Vertex2")
    obj.TrimElements = True
    return obj


def _edge_fillet(doc, p):
    obj = gs.make_edge_fillet(doc)
    obj.Edges = [p("box", "Edge1")]
    obj.Radius = 2
    return obj


def _split(doc, p):
    obj = gs.make_split(doc)
    obj.Element, obj.Cutters = p("face"), [p("wall")]
    return obj


def _point(doc, p):
    obj = gs.make_point(doc)
    obj.PointType = "Between"
    obj.RefPoint, obj.Point2 = p("low", "Vertex1"), p("high", "Vertex2")
    return obj


def _plane(doc, p):
    obj = gs.make_datum_plane(doc)
    obj.Support = p("box", "Face6")
    return obj


def _rotate(doc, p):
    obj = gs.make_rotate(doc)
    obj.Elements, obj.AxisRef = [p("face")], p("line", "Edge1")
    return obj


def _scale(doc, p):
    obj = gs.make_scale(doc)
    obj.Elements, obj.Reference = [p("face")], p("box", "Vertex1")
    return obj


def _one_face(doc, p):
    obj = gs.make_extract(doc)
    obj.Elements = [p("box", "Face1")]
    return obj


def _one_edge(doc, p):
    obj = gs.make_extract(doc)
    obj.Elements = [p("box", "Edge1")]
    return obj


def _symmetry(doc, p):
    obj = gs.make_symmetry(doc)
    obj.Elements, obj.Reference = [p("face")], p("box", "Face6")
    return obj


def _translate(doc, p):
    obj = gs.make_translate(doc)
    obj.Elements, obj.DirectionRef = [p("face")], p("line", "Edge1")
    return obj


def _revolve(doc, p):
    obj = gs.make_revolved_surface(doc)
    obj.Profile, obj.AxisRef = p("high"), p("line", "Edge1")
    return obj


def _project(doc, p):
    obj = gs.make_projected_curve(doc)
    obj.Base, obj.Support = p("low"), p("plane")
    return obj


def _intersect(doc, p):
    obj = gs.make_intersection(doc)
    obj.Element1, obj.Element2 = p("face"), p("wall")
    return obj


def _sweep(doc, p):
    obj = gs.make_sweep_explicit(doc)
    obj.Profile, obj.Rail1 = p("line", "Edge1"), p("low")
    return obj


def _offset_on_surface(doc, p):
    obj = gs.make_offset_curve_on_surface(doc)
    obj.Curve, obj.Support, obj.Distance = p("mark"), p("plane"), 7.0
    return obj


TOOLS = (_offset_on_surface, _loft, _blend, _developable, _join, _extract,
         _boundary, _extend, _fill, _bridge, _edge_fillet, _split, _point,
         _plane, _rotate, _scale, _sweep, _one_face, _one_edge, _symmetry,
         _translate, _revolve, _project, _intersect)


def _place(doc):
    """The sources at the top level, and a picker of them."""
    for name, shape in _shapes().items():
        doc.addObject("Part::Feature", name).Shape = shape


def _picker(doc, through=None):
    def pick(name, sub=""):
        if through is None:
            return doc.getObject(name), (sub,) if sub else ("",)
        return through, (f"{name}.{sub}",)
    return pick


def _features(doc, pick):
    out = {}
    for make in TOOLS:
        obj = make(doc, pick)
        out[make.__name__] = obj
    doc.recompute()
    return out


def _marks(obj):
    """Points that tell where a shape is, in the space of the document."""
    assert obj.State == ["Up-to-date"], (obj.Name, obj.State)
    shape = obj.Shape.copy()
    shape.transformShape(gs.picks.frame(obj).toMatrix(), True)
    if obj.GSType == "GenSurf::DatumPlane":  # turned in itself as it likes
        face = shape.Faces[0]
        return [face.CenterOfMass, face.CenterOfMass + face.normalAt(0, 0)]
    return [v.Point for v in shape.Vertexes]


def _same(first, second, move):
    first = [move.multVec(p) for p in first]
    return len(first) == len(second) and all(
        min((p - q).Length for q in second) < 1e-4 for p in first)


@pytest.fixture
def wanted(doc):
    """{tool: points} with everything at the top level."""
    _place(doc)
    return {name: _marks(obj)
            for name, obj in _features(doc, _picker(doc)).items()}


def _container(doc, place, held=(), name="Part"):
    part = doc.addObject("App::Part", name)
    part.Placement = place
    for obj in held:
        part.addObject(obj)
    return part


def _sources(doc):
    return [doc.getObject(name) for name in _shapes()]


def _wrong(found, wanted, move):
    return [name for name, obj in found.items()
            if not _same(wanted[name], _marks(obj), move)]


def test_sources_moved_themselves(doc, wanted):
    for source in _sources(doc):
        source.Placement = UP
    found = _features(doc, _picker(doc))
    assert not _wrong(found, wanted, UP)
    for obj in found.values():  # and a file of an earlier version
        obj.GenSurfPlaces = 1
        obj.touch()
    doc.recompute()
    left = _wrong(found, wanted, UP)
    assert "_one_face" in left
    assert left == [name for name, obj in found.items()
                    if [i.key for i in obj.Proxy.issues()]
                    == ["move-ignored"]]


def test_sources_in_a_moved_container(doc, wanted):
    _container(doc, UP, _sources(doc))
    assert not _wrong(_features(doc, _picker(doc)), wanted, UP)


def test_containers_in_containers(doc, wanted):
    inner = _container(doc, UP, _sources(doc))
    _container(doc, ASIDE, [inner])
    assert not _wrong(_features(doc, _picker(doc)), wanted,
                      ASIDE.multiply(UP))


def test_sources_through_a_link_to_their_container(doc, wanted):
    part = _container(doc, UP, _sources(doc))
    link = doc.addObject("App::Link", "Link")
    link.LinkedObject = part
    link.Placement = ASIDE
    found = _features(doc, _picker(doc, link))
    assert not _wrong(found, wanted, ASIDE)


def test_moved_link_to_one_object(doc, wanted):
    links = {}
    for source in _sources(doc):
        link = links[source.Name] = doc.addObject("App::Link", "Link")
        link.LinkedObject = source
        link.Placement = UP

    def pick(name, sub=""):
        return links[name], (sub,) if sub else ("",)
    assert not _wrong(_features(doc, pick), wanted, UP)


def test_a_feature_in_a_container_of_its_own(doc, wanted):
    found = _features(doc, _picker(doc))
    for set_ in doc.findObjects("App::DocumentObjectGroup"):
        set_.Group = []
    # addObject would bring a feature and its sources together
    _container(doc, UP).Group = _sources(doc)
    _container(doc, ASIDE, name="Home").Group = list(found.values())
    doc.recompute()
    for name, home in (("low", "Part"), (found["_loft"].Name, "Home")):
        held_by = gs.picks.containers(doc.getObject(name))
        assert [c.Name for c in held_by] == [home]
    assert not _wrong(found, wanted, UP)


def test_together_in_one_container_nothing_changes(doc, wanted):
    part = _container(doc, UP, _sources(doc))
    found = _features(doc, _picker(doc))
    for obj in found.values():
        part.addObject(obj)
        obj.touch()
    doc.recompute()
    assert not _wrong(found, wanted, UP)
    assert not any(obj.Proxy.issues() for obj in found.values())


def test_the_container_moves_afterwards(doc, wanted):
    part = _container(doc, App.Placement(), _sources(doc))
    found = _features(doc, _picker(doc))
    part.Placement = UP  # touches none of the objects it holds
    doc.recompute()
    assert not _wrong(found, wanted, UP)
    assert doc.recompute() == 0  # and then it is at rest


def test_the_container_moves_after_reopening(doc, tmp_path):
    _place(doc)
    _container(doc, UP, _sources(doc))
    obj = _loft(doc, _picker(doc))
    doc.recompute()
    before = _marks(obj)
    path = str(tmp_path / "moved.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    again = App.openDocument(path)
    try:
        obj = again.getObject("Loft")
        assert again.recompute() == 0
        again.getObject("Part").Placement = ASIDE
        again.recompute()
        assert _same([UP.inverse().multVec(p) for p in before], _marks(obj),
                     ASIDE)
    finally:
        App.closeDocument(again.Name)
        App.newDocument("test")


def test_an_origin_plane_of_a_moved_container(doc):
    part = _container(doc, UP)
    doc.recompute()
    plane = next(o for o in part.Origin.OriginFeatures
                 if o.TypeId == "App::Plane" and "XY" in o.Name)
    obj = gs.make_datum_plane(doc)
    obj.Support = (plane, "")
    obj.Offset = 0
    doc.recompute()
    face = obj.Shape.Faces[0]
    assert (face.CenterOfMass - UP.Base).Length < 1e-6
    normal = UP.Rotation.multVec(V(0, 0, 1))
    assert abs(face.normalAt(0, 0).dot(normal)) > 1 - 1e-9


def test_saved_features_stay_and_say_so(doc, wanted):
    _container(doc, UP, _sources(doc))
    found = _features(doc, _picker(doc))
    for obj in found.values():
        obj.GenSurfPlaces = 1  # as in a file of an earlier version
        obj.touch()
    doc.recompute()
    assert not _wrong(found, wanted, App.Placement())
    for obj in found.values():
        assert [i.key for i in obj.Proxy.issues()] == ["move-ignored"]
        assert obj.Proxy.can_upgrade(obj)
        assert obj.Proxy.upgrade_algorithm(obj)
    doc.recompute()
    assert not _wrong(found, wanted, UP)
    assert not any(obj.Proxy.can_upgrade(obj) for obj in found.values())
