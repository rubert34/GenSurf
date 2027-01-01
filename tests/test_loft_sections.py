"""Loft algorithm versions 2 and 3: seam points, section directions, the
twist check, the exact skin through prepared sections, and (version 3)
the Matching modes."""

import math

import pytest

import FreeCAD as App
import Part

from conftest import assert_recomputes

V = App.Vector
CYLINDER = 2 * math.pi * 10 * 10  # side area: radius 10, height 10


def _square(doc, z, size=10, start=0, name="Sq"):
    pts = [V(-size, -size, z), V(size, -size, z), V(size, size, z),
           V(-size, size, z)]
    pts = pts[start:] + pts[:start]
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makePolygon(pts + [pts[0]])
    return obj


def _circle(doc, z, seam_deg=0.0, radius=10, name="Ci"):
    u0 = math.radians(seam_deg)
    circle = Part.Circle(V(0, 0, z), V(0, 0, 1), radius)
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.Wire([Part.Edge(circle, u0, u0 + 2 * math.pi)])
    return obj


def _loft(doc, *sections):
    from freecad.GenSurf.features import make_loft
    loft = make_loft(doc)
    loft.Sections = [(s, "") for s in sections]
    return loft


def _keys(loft):
    return [i.key for i in loft.Proxy.issues()]


def _through(shape, *objs):
    """Largest distance from the section curves to the surface."""
    return max(shape.distToShape(Part.Vertex(p))[0]
               for o in objs for p in o.Shape.discretize(40))


def test_new_lofts_use_the_current_version(doc):
    loft = _loft(doc, _square(doc, 0), _square(doc, 10))
    assert loft.GenSurfAlgo == type(loft.Proxy).ALGO_VERSION == 6
    assert loft.Matching == "By length"


def test_shifted_seam_is_matched_automatically(doc):
    loft = _loft(doc, _square(doc, 0), _square(doc, 10, start=1))
    assert_recomputes(doc)
    assert loft.Shape.Area == pytest.approx(800.0, abs=1e-6)  # no twist
    assert len(loft.Shape.Faces) == 4  # one face per edge column
    assert _keys(loft) == []


def test_picked_seam_is_kept_and_twist_warned(doc):
    s0, s1 = _square(doc, 0), _square(doc, 10)
    loft = _loft(doc, s0, s1)
    loft.SeamPoints = [(s1, "Vertex2")]  # a quarter turn round
    loft.SeamPointRows = [1]
    assert_recomputes(doc)
    assert loft.Shape.Area > 850.0  # twisted, as asked
    assert _through(loft.Shape, s0, s1) < 1e-6
    issue, = loft.Proxy.issues()
    assert issue.key == "sections-twist"
    assert "90°" in issue.message
    assert issue.faulty_properties == ("SeamPoints",)


def test_twist_limit_zero_silences_the_warning(doc):
    s0, s1 = _square(doc, 0), _square(doc, 10)
    loft = _loft(doc, s0, s1)
    loft.SeamPoints = [(s1, "Vertex2")]
    loft.SeamPointRows = [1]
    loft.TwistLimit = 0
    assert_recomputes(doc)
    assert _keys(loft) == []


def test_reversed_row_flips_that_section_and_warns(doc):
    loft = _loft(doc, _square(doc, 0), _square(doc, 10))
    loft.SectionDirections = [0, 1]
    assert_recomputes(doc)
    assert loft.Shape.Area > 1000.0  # folds through the middle
    assert _keys(loft) == ["sections-opposite"]


def test_manual_alignment_uses_sections_as_drawn(doc):
    loft = _loft(doc, _square(doc, 0), _square(doc, 10, start=1))
    loft.AutoOrient = False
    assert_recomputes(doc)
    assert loft.Shape.Area > 850.0
    assert _keys(loft) == ["sections-twist"]


def test_smooth_section_seam_matched_anywhere(doc):
    loft = _loft(doc, _circle(doc, 0), _circle(doc, 10, seam_deg=135))
    assert_recomputes(doc)
    assert loft.Shape.Area == pytest.approx(CYLINDER, rel=1e-6)
    assert len(loft.Shape.Faces) == 1  # a periodic curve is not split


def test_square_to_circle_matches_plain_loft(doc):
    sq, ci = _square(doc, 0), _circle(doc, 10)
    loft = _loft(doc, sq, ci)
    assert_recomputes(doc)
    plain = Part.makeLoft([sq.Shape, ci.Shape])
    assert loft.Shape.Area == pytest.approx(plain.Area, rel=1e-6)
    assert _through(loft.Shape, sq, ci) < 1e-6
    assert loft.Shape.isValid()


def test_three_sections_pass_exactly_and_match_plain_loft(doc):
    secs = (_square(doc, 0), _square(doc, 5, size=14), _square(doc, 10))
    loft = _loft(doc, *secs)
    assert_recomputes(doc)
    plain = Part.makeLoft([s.Shape for s in secs])
    assert loft.Shape.Area == pytest.approx(plain.Area, rel=1e-6)
    assert _through(loft.Shape, *secs) < 1e-6
    assert len(loft.Shape.Shells) == 1


def test_ruled_closed_sections(doc):
    secs = (_square(doc, 0), _square(doc, 5, size=14), _square(doc, 10))
    loft = _loft(doc, *secs)
    loft.Ruled = True
    assert_recomputes(doc)
    side = math.hypot(5, 4)  # slant height of each band
    assert loft.Shape.Area == pytest.approx(
        2 * 4 * (20 + 28) / 2 * side, rel=1e-6)
    assert len(loft.Shape.Faces) == 8


def test_open_and_closed_sections_cannot_mix(doc):
    line = doc.addObject("Part::Feature", "L")
    line.Shape = Part.makeLine(V(0, 0, 10), V(10, 0, 10))
    loft = _loft(doc, _square(doc, 0), line)
    doc.recompute()
    assert "Invalid" in str(loft.State)
    assert _keys(loft) == ["sections-mixed"]


def test_seam_must_be_a_point(doc):
    s0, s1 = _square(doc, 0), _square(doc, 10)
    loft = _loft(doc, s0, s1)
    loft.SeamPoints = [(s1, "Edge1")]
    loft.SeamPointRows = [1]
    doc.recompute()
    assert _keys(loft) == ["seam-not-a-point"]


def test_end_support_path_matches_seams_too(doc):
    """Closed sections with a G1 end support (the sampled path): the
    second circle's seam is a third of a turn away, and the surface
    still continues the cylinder instead of twisting."""
    cyl = doc.addObject("Part::Feature", "Cyl")
    cyl.Shape = Part.makeCylinder(10, 10, V(0, 0, -10)).Faces[0]
    loft = _loft(doc, _circle(doc, 0), _circle(doc, 10, seam_deg=120))
    loft.SectionSupports = [(cyl, "Face1")]
    loft.SectionSupportRows = [0]
    loft.SectionContinuities = [1, 0]
    assert_recomputes(doc)
    radii = [math.hypot(p.x, p.y) for w in loft.Shape.slice(V(0, 0, 1), 5)
             for p in w.discretize(24)]
    assert min(radii) > 9.5  # an untwisted mid-section stays round

    loft.GenSurfAlgo = 1  # the old path takes the seams as drawn
    assert_recomputes(doc)
    radii = [math.hypot(p.x, p.y) for w in loft.Shape.slice(V(0, 0, 1), 5)
             for p in w.discretize(24)]
    assert min(radii) < 9.0  # twisted: the waist narrows


def test_version_1_keeps_plain_loft_and_flags_seam_settings(doc):
    from freecad.GenSurf.features.base import WARNING
    s0, s1 = _square(doc, 0), _square(doc, 10, start=1)
    loft = _loft(doc, s0, s1)
    loft.GenSurfAlgo = 1
    loft.SectionDirections = [0, 1]
    assert_recomputes(doc)
    plain = Part.makeLoft([s0.Shape, s1.Shape])
    assert loft.Shape.Area == pytest.approx(plain.Area, rel=1e-9)
    issue, = loft.Proxy.issues()
    assert (issue.key, issue.severity) == ("loft-upgrade-for-seams",
                                           WARNING)

    loft.Proxy.upgrade_algorithm(loft)
    assert loft.GenSurfAlgo == type(loft.Proxy).ALGO_VERSION == 6
    assert_recomputes(doc)
    assert _keys(loft) == ["sections-opposite"]


# -- Matching (algorithm version 3) ----------------------------------------


def _rectangle(doc, z, half_x, half_y, name="Re"):
    pts = [V(-half_x, -half_y, z), V(half_x, -half_y, z),
           V(half_x, half_y, z), V(-half_x, half_y, z)]
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makePolygon(pts + [pts[0]])
    return obj


def _rounded(doc, z, half, radius, name="Ro"):
    """A square with rounded corners: 4 lines and 4 tangent arcs."""
    h, r = half, radius
    edges = []
    corners = [(h - r, h - r, 0), (-(h - r), h - r, 90),
               (-(h - r), -(h - r), 180), (h - r, -(h - r), 270)]
    for cx, cy, a0 in corners:
        edges.append(Part.makeCircle(r, V(cx, cy, z), V(0, 0, 1), a0,
                                     a0 + 90))
    edges += [Part.makeLine(V(h, -(h - r), z), V(h, h - r, z)),
              Part.makeLine(V(h - r, h, z), V(-(h - r), h, z)),
              Part.makeLine(V(-h, h - r, z), V(-h, -(h - r), z)),
              Part.makeLine(V(-(h - r), -h, z), V(h - r, -h, z))]
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.Wire(Part.__sortEdges__(edges))
    return obj


def _corner_line_on_surface(shape):
    """Distance from the surface to the midpoint of the straight line
    joining corner (20,-10,0) of the rectangle to corner (10,-10,10) of
    the square: zero when the corners pair up."""
    return shape.distToShape(Part.Vertex(V(15, -10, 5)))[0]


def test_by_length_and_at_vertices_on_rectangle_to_square(doc):
    rect = _rectangle(doc, 0, 20, 10)
    square = _square(doc, 10)
    loft = _loft(doc, rect, square)
    loft.AutoOrient = False  # both start at their (-x, -y) corner
    assert_recomputes(doc)
    assert len(loft.Shape.Faces) == 6  # cut at both sections' corners
    assert _corner_line_on_surface(loft.Shape) > 0.1

    loft.Matching = "At vertices"
    assert_recomputes(doc)
    assert len(loft.Shape.Faces) == 4  # corners pair up
    assert _corner_line_on_surface(loft.Shape) < 1e-6
    assert _through(loft.Shape, rect, square) < 1e-6


def test_version_2_keeps_edge_to_edge_rule(doc):
    rect = _rectangle(doc, 0, 20, 10)
    square = _square(doc, 10)
    loft = _loft(doc, rect, square)
    loft.AutoOrient = False
    loft.GenSurfAlgo = 2
    assert_recomputes(doc)
    assert len(loft.Shape.Faces) == 4
    assert _corner_line_on_surface(loft.Shape) < 1e-6

    loft.Matching = "At tangent breaks"  # unknown to version 2
    assert_recomputes(doc)
    assert _keys(loft) == ["loft-upgrade-for-matching"]
    assert len(loft.Shape.Faces) == 4  # built as before


def test_at_vertices_needs_as_many_segments(doc):
    from freecad.GenSurf.features.base import GenSurfError
    loft = _loft(doc, _square(doc, 0), _circle(doc, 10))
    loft.Matching = "At vertices"
    doc.recompute()
    assert "Invalid" in str(loft.State)
    issue, = loft.Proxy.issues()
    assert issue.key == "matching-count"
    assert "section 1 has 4" in issue.describe()
    assert "section 2 has 1" in issue.describe()
    assert isinstance(issue, GenSurfError)


def test_tangent_breaks_ignore_smooth_joints(doc):
    a = _rounded(doc, 0, 10, 2, name="RoA")
    b = _rounded(doc, 10, 12, 5, name="RoB")
    loft = _loft(doc, a, b)
    loft.Matching = "At tangent breaks"
    assert_recomputes(doc)  # no tangent break: one segment, joints paired
    assert len(loft.Shape.Faces) == 8
    assert _through(loft.Shape, a, b) < 1e-6

    loft.Matching = "At tangent & curvature breaks"
    assert_recomputes(doc)  # line-to-arc joints: eight segments
    assert len(loft.Shape.Faces) == 8

    square = _square(doc, 20, name="SqC")
    loft.Sections = [(a, ""), (square, "")]
    loft.Matching = "At tangent breaks"
    doc.recompute()
    assert _keys(loft) == ["matching-count"]  # 1 segment against 4


def test_tangent_breaks_inside_one_bspline(doc):
    """A square drawn as one degree-1 B-spline breaks at its corners like
    a four-edge square; At vertices sees only one edge."""
    pts = [V(-10, -10, 0), V(10, -10, 0), V(10, 10, 0), V(-10, 10, 0)]
    bs = Part.BSplineCurve()
    bs.buildFromPolesMultsKnots(pts + [pts[0]], [2, 1, 1, 1, 2],
                                [0, 1, 2, 3, 4], False, 1)
    one = doc.addObject("Part::Feature", "OneSpline")
    one.Shape = Part.Wire([bs.toShape()])
    square = _square(doc, 10, size=6)
    loft = _loft(doc, one, square)
    loft.AutoOrient = False
    loft.Matching = "At tangent breaks"
    assert_recomputes(doc)
    assert len(loft.Shape.Faces) == 4
    assert _through(loft.Shape, one, square) < 1e-6

    loft.Matching = "At vertices"
    doc.recompute()
    assert _keys(loft) == ["matching-count"]


def test_matching_applies_on_the_sampled_paths(doc):
    """Rails and end supports sample the sections: At vertices still
    pairs the corners there."""
    from freecad.GenSurf.features import loft_sections
    rect = _rectangle(doc, 0, 20, 10)
    square = _square(doc, 10)
    sections = loft_sections.prepare([rect.Shape.Wires[0],
                                      square.Shape.Wires[0]], {}, [], False)
    matched = loft_sections.match(sections, "At vertices")
    assert matched.bounds[0] == pytest.approx(matched.bounds[1])
    n = 25
    pts = [loft_sections.sample_matched(matched, i, n) for i in (0, 1)]
    for t in matched.bounds[0][1:-1]:
        k = round(t * (n - 1))
        if abs(k / (n - 1) - t) < 1e-9:  # a sample right on a joint
            for p, o in zip((pts[0][k], pts[1][k]), (rect, square)):
                assert min((p - v.Point).Length
                           for v in o.Shape.Vertexes) < 1e-6

    # open sections with their peak at different places, two rails
    def poly(name, *xyz):
        o = doc.addObject("Part::Feature", name)
        o.Shape = Part.makePolygon([V(*p) for p in xyz])
        return o
    low = poly("Low", (0, 0, 0), (10, 8, 0), (20, 0, 0))
    high = poly("High", (0, 0, 10), (5, 8, 10), (20, 0, 10))
    rails = [poly("RailA", (0, 0, 0), (0, 0, 10)),
             poly("RailB", (20, 0, 0), (20, 0, 10))]
    loft = _loft(doc, low, high)
    loft.Rails = [(r, "") for r in rails]
    loft.AutoOrient = False
    loft.Matching = "At vertices"
    assert_recomputes(doc)
    peak_line = loft.Shape.distToShape(Part.Vertex(V(7.5, 8, 5)))[0]
    loft.Matching = "By length"
    assert_recomputes(doc)
    # the rails path makes one smooth face, which rounds the crease a
    # little (about 0.1); by length misses the corner line by about 1
    assert peak_line < 0.25 < \
        loft.Shape.distToShape(Part.Vertex(V(7.5, 8, 5)))[0]


def test_by_parameter_on_several_edges(doc):
    loft = _loft(doc, _rectangle(doc, 0, 20, 10), _square(doc, 10))
    loft.AutoOrient = False
    loft.Matching = "By parameter"
    assert_recomputes(doc)
    assert loft.Shape.isValid()


def test_coupling_is_migrated_to_matching(doc):
    loft = _loft(doc, _square(doc, 0), _square(doc, 10))
    # fake a Loft saved when the setting was "Coupling"
    loft.removeProperty("Matching")
    loft.addProperty("App::PropertyEnumeration", "Coupling", "Loft", "old")
    loft.Coupling = ["ArcLength", "Ratio"]
    loft.Coupling = "Ratio"
    loft.Proxy.onDocumentRestored(loft)
    assert not hasattr(loft, "Coupling")
    assert loft.Matching == "By parameter"
    assert loft.getEnumerationsOfProperty("Matching") == \
        list(loft.Proxy.ENUMS["Matching"])
