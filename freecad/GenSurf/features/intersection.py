"""Intersection — the common geometry of two elements of any dimension:
  * curve x curve      — points; when the curves overlap, CurveResult
    returns the shared curve or its end points;
  * curve x surface    — points; a part that lies on the surface is
    treated like one that two curves share;
  * surface x surface  — intersection curve(s), smooth (see crossing.py);
  * surface x solid    — SurfaceResult returns the section curves
    (Contour) or the part of the surface inside the solid (Surface).

Options:
  * ExtendLinear1/2 — straight edges and planar faces are treated as
    unbounded, so they intersect even when their drawn extent is short.
    Two datum planes are, with or without it;
  * NonCoplanarSegments — two skew lines give the midpoint of their
    common perpendicular.
Not implemented: extrapolating the result along the first element.
"""

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   is_datum_plane, make_feature, resolve_linksub,
                   shape_beside)
from .crossing import smooth
from .picks import shape_of
from .registry import register
from .sewing import chained


_ENDLESS = 1e5   # mm: half the length that stands for an endless line
_PARALLEL = 1e-9    # the sine of the angle between two that never meet
_JOINED = 1e-4   # mm: ends of curves this close to each other are one point


def _linear(shape):
    """(the one straight edge or flat face a shape is, its middle, its
    direction or normal), or None."""
    if len(shape.Faces) == 1 and not shape.Solids:
        face = shape.Faces[0]
        if isinstance(face.Surface, Part.Plane):
            return face, face.CenterOfMass, face.Surface.Axis
    elif len(shape.Edges) == 1 and not shape.Faces:
        edge = shape.Edges[0]
        if isinstance(edge.Curve, Part.Line) and edge.Vertexes:
            return edge, (edge.Vertexes[0].Point + edge.Vertexes[-1].Point) \
                * 0.5, App.Vector(edge.Curve.Direction)
    return None


def _reach(a, b):
    """How far from their middles two lines or planes without end meet, or
    pass each other; 0 where they are parallel or something else."""
    a, b = _linear(a), _linear(b)
    if a is None or b is None:
        return 0.0
    (a, at, way), (b, to, other) = a, b
    gap = to - at
    if a.ShapeType != b.ShapeType:      # a line and a plane
        if a.ShapeType == "Face":
            way, other, gap = other, way, gap.negative()
        lean = way.dot(other)
        if abs(lean) < _PARALLEL:
            return 0.0
        ahead = gap.dot(other) / lean
        return max(abs(ahead), (way * ahead - gap).Length)
    across = way.cross(other)
    lean = across.Length
    if lean < _PARALLEL:
        return 0.0
    if a.ShapeType == "Face":
        return gap.Length + max(abs(gap.dot(way)),
                                abs(gap.dot(other))) / lean
    return max(abs(gap.cross(w).dot(across)) for w in (way, other)) / lean ** 2


def _extend_linear(shape, other, least):
    """Extend straight edges / planar faces beyond the combined extents, and
    at least so far each way."""
    linear = _linear(shape)
    if linear is None:
        return shape  # only *linear* supports are extended
    span = least or _span(shape, other)
    shape, middle, way = linear
    if shape.ShapeType == "Edge":
        return Part.makeLine(middle - way * span, middle + way * span)
    u = way.cross(App.Vector(0, 0, 1))
    if u.Length < 1e-9:
        u = way.cross(App.Vector(0, 1, 0))
    u.normalize()
    v = way.cross(u)
    corner = middle - u * span - v * span
    return Part.makePlane(2 * span, 2 * span, corner, way, u)


def _span(shape, other):
    """Half the length with which an endless one passes both."""
    bb = shape.BoundBox
    bb.add(other.BoundBox)
    return max(bb.DiagonalLength, 1.0) * 2.0


def _wires_or_compound(edges):
    sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
    wires = [Part.Wire(g) for g in sorter(edges)]
    return wires[0] if len(wires) == 1 else Part.makeCompound(wires)


def _cut_lines(obj, edges, one, two):
    """The curves along which two surfaces cut each other, as wires."""
    if obj.Proxy.algo_version(obj) < 2:
        return _wires_or_compound(edges)
    wires = chained([smooth(edge, one, two) for edge in edges], _JOINED)
    return wires[0] if len(wires) == 1 else Part.makeCompound(wires)


def _apart(points):
    """The points, each place once."""
    uniq = []
    for p in points:
        if all((p - q).Length > 1e-7 for q in uniq):
            uniq.append(p)
    return uniq


def _ends(wire):
    """The ends of what two curves share; a closed one has none, and gives
    the vertex where it starts."""
    vertexes = wire.OrderedVertexes
    return vertexes[:1] if wire.isClosed() else \
        [vertexes[0], vertexes[-1]]


def _in_common(edges, points, how):
    """What two elements share: the curve along which they are together, or
    its ends, and the other places where they meet."""
    shared = _wires_or_compound(edges)
    known = [v.Point for e in edges for v in e.Vertexes]
    crossed = [p for p in points
               if all((p - q).Length > 1e-6 for q in known)
               and shared.distToShape(Part.Vertex(p))[0] > 1e-6]
    if how == "Curve":
        return Part.makeCompound([shared, *(
            Part.Vertex(p) for p in _apart(crossed))]) if crossed else shared
    ends = [v.Point for wire in shared.Wires for v in _ends(wire)]
    return _vertices_result(ends + crossed, "common-area end points")


def _vertices_result(points, what):
    uniq = _apart(points)
    if not uniq:
        raise GSFeatureError(Words("no intersection found ({})", what))
    verts = [Part.Vertex(p) for p in uniq]
    return verts[0] if len(verts) == 1 else Part.makeCompound(verts)


class Intersection(GSFeature):
    TYPE_ID = "GenSurf::Intersection"
    ALGO_VERSION = 2  # 2: smooth curves, not polygons
    SEVERAL = True   # the panel offers to keep one piece
    REQUIRED_LINKS = ("Element1", "Element2")
    INPUT_SLOTS = (
        ("Element1", "First element",
         ("Edge", "Wire", "Face", "Shell"), False),
        ("Element2", "Second element",
         ("Edge", "Wire", "Face", "Shell"), False),
    )
    ENUMS = {
        "CurveResult": ("Curve", "Points"),
        "SurfaceResult": ("Contour", "Surface"),
    }
    LABELS = {"ExtendLinear1": "First goes on without end",
              "ExtendLinear2": "Second goes on without end",
              "CurveResult": "Where they overlap",
              "SurfaceResult": "Inside the solid",
              "NonCoplanarSegments": "Meet halfway if they miss"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element1", "Intersection",
         "First element", None),
        ("App::PropertyLinkSub", "Element2", "Intersection",
         "Second element", None),
        ("App::PropertyBool", "ExtendLinear1", "Intersection",
         "Treat the first element, a straight line or a flat face, as if it "
         "had no end", False),
        ("App::PropertyBool", "ExtendLinear2", "Intersection",
         "Treat the second element, a straight line or a flat face, as if it "
         "had no end", False),
        ("App::PropertyEnumeration", "CurveResult", "Intersection",
         "Where the two run along each other: the shared curve, or the "
         "points where it ends", None),
        ("App::PropertyEnumeration", "SurfaceResult", "Intersection",
         "Contour: the curve where the surface goes into the solid. Surface: "
         "the part of the surface inside it", None),
        ("App::PropertyBool", "NonCoplanarSegments", "Intersection",
         "Two lines that pass each other give the point halfway between them",
         False),
    )

    def unused(self, obj):
        """What has no effect on the kinds of elements that were picked."""
        names = {"ExtendLinear1", "ExtendLinear2", "CurveResult",
                 "SurfaceResult", "NonCoplanarSegments"}
        links = obj.Element1, obj.Element2
        try:
            shapes = [shape_of(link[0], *link[1][:1]) for link in links
                      if link and not is_datum_plane(link)]
        except Exception:  # noqa: BLE001 - gone: the build tells
            return names
        for k, link in enumerate(links, 1):
            if link and not is_datum_plane(link) and \
                    _linear(shape_of(link[0], *link[1][:1])) is not None:
                names.discard(f"ExtendLinear{k}")
        if all(links):
            curves = [not shape.Faces for shape in shapes]
            if any(curves):
                names.discard("CurveResult")
            if len(curves) == 2 and all(curves):
                names.discard("NonCoplanarSegments")
            if any(shape.Solids for shape in shapes):
                names.discard("SurfaceResult")
        return names

    def build(self, obj):
        links = obj.Element1, obj.Element2
        # a plane without end reaches past the other one; two of them, past
        # the place where each is
        datums = [is_datum_plane(link) for link in links]
        somewhere = Part.Vertex(App.Vector())
        a = None if datums[0] else resolve_linksub(links[0])
        b = shape_beside(links[1], a or somewhere)
        a = a or shape_beside(links[0], b)
        extend = [on or all(datums)
                  for on in (obj.ExtendLinear1, obj.ExtendLinear2)]

        def extended(least=None):
            one = _extend_linear(a, b, least) if extend[0] or least else a
            return one, _extend_linear(b, one, least) \
                if extend[1] or least else b
        endless = all(on or datum for on, datum in zip(extend, datums))
        reach = _reach(a, b) if endless else 0.0
        try:
            return self._between(obj, *extended(),
                                 beyond=reach > _span(a, b))
        except GenSurfError as err:
            if not endless or err.key != "no-intersection":
                raise
        # two without end can meet far away from both
        return self._between(obj, *extended(max(_ENDLESS, 2.0 * reach)))

    @staticmethod
    def _between(obj, a, b, beyond=False):
        """What the two share. beyond: where they come nearest to each other
        is past their ends."""
        a_curve = bool(a.Edges) and not a.Faces and not a.Solids
        b_curve = bool(b.Edges) and not b.Faces and not b.Solids

        # -- curve x curve -------------------------------------------------
        if a_curve and b_curve:
            overlap = None
            try:
                overlap = a.common(b)
            except KERNEL_ERRORS:
                pass
            sec = a.section(b)
            if overlap is not None and overlap.Edges:
                return _in_common(
                    overlap.Edges, [v.Point for v in sec.Vertexes],
                    obj.CurveResult)

            if sec.Vertexes:
                return _vertices_result(
                    [v.Point for v in sec.Vertexes], "curve intersection")

            if obj.NonCoplanarSegments and not beyond:
                dist, pts, _info = a.distToShape(b)
                p1, p2 = pts[0]
                return Part.Vertex((p1 + p2) * 0.5)
            raise GenSurfError(
                "no-intersection", "the curves do not intersect. Meet "
                "halfway if they miss gives the point between two lines that "
                "pass each other")

        # -- curve x surface (either order) --------------------------------
        if a_curve or b_curve:
            curve, surf = (a, b) if a_curve else (b, a)
            sec = curve.section(surf)
            if sec.Edges:  # curve lying on the surface
                return _in_common(
                    sec.Edges, [v.Point for v in sec.Vertexes],
                    obj.CurveResult)
            if not sec.Vertexes:
                raise GenSurfError("no-intersection",
                                   "the curve does not intersect the surface")
            return _vertices_result(
                [v.Point for v in sec.Vertexes], "curve-surface")

        # -- surface x solid -----------------------------------------------
        if a.Solids or b.Solids:
            surf, solid = (a, b) if b.Solids else (b, a)
            if obj.SurfaceResult == "Surface":
                com = surf.common(solid)
                if not com.Faces:
                    raise GSFeatureError(
                        "the surface does not pass through the part")
                faces = com.Faces
                return faces[0] if len(faces) == 1 else \
                    Part.makeCompound(faces)
            sec = surf.section(solid)
            if not sec.Edges:
                raise GSFeatureError(
                    "the surface does not intersect the part")
            return _cut_lines(obj, sec.Edges, surf, solid)

        # -- surface x surface ---------------------------------------------
        sec = a.section(b)
        if sec.Edges:
            return _cut_lines(obj, sec.Edges, a, b)
        if sec.Vertexes:  # touching at points only
            return _vertices_result(
                [v.Point for v in sec.Vertexes], "surface tangency points")
        raise GenSurfError("no-intersection", "the surfaces do not intersect")


def make_intersection(doc, name="Intersect"):
    return make_feature(doc, Intersection, name)


register(Intersection, make_intersection)
