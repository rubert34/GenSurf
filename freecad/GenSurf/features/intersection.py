"""Intersection — the common geometry of two elements of any dimension:
  * curve x curve      — points; when the curves overlap, CurveResult
    returns the shared curve or its end points;
  * curve x surface    — points (or the curve itself when it lies on the
    surface);
  * surface x surface  — intersection curve(s);
  * surface x solid    — SurfaceResult returns the section curves
    (Contour) or the part of the surface inside the solid (Surface).

Options:
  * ExtendLinear1/2 — straight edges and planar faces are treated as
    unbounded, so they intersect even when their drawn extent is short;
  * NonCoplanarSegments — two skew lines give the midpoint of their
    common perpendicular.
Not implemented: extrapolating the result along the first element.
"""

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   is_datum_plane, make_feature, resolve_linksub,
                   shape_beside)
from .registry import register


_ENDLESS = 1e5   # mm: half the length that stands for an endless line


def _extend_linear(shape, other, far):
    """Extend straight edges / planar faces beyond the combined extents, or
    as far as it makes sense."""
    bb = shape.BoundBox
    bb.add(other.BoundBox)
    span = _ENDLESS if far else max(bb.DiagonalLength, 1.0) * 2.0

    if shape.ShapeType == "Edge" and isinstance(shape.Curve, Part.Line):
        d = App.Vector(shape.Curve.Direction)
        c = (shape.Vertexes[0].Point + shape.Vertexes[-1].Point) * 0.5
        return Part.makeLine(c - d * span, c + d * span)
    if shape.ShapeType == "Face" and isinstance(shape.Surface, Part.Plane):
        pos = shape.CenterOfMass
        n = shape.Surface.Axis
        u = n.cross(App.Vector(0, 0, 1))
        if u.Length < 1e-9:
            u = n.cross(App.Vector(0, 1, 0))
        u.normalize()
        v = n.cross(u)
        corner = pos - u * span - v * span
        return Part.makePlane(2 * span, 2 * span, corner, n, u)
    return shape  # only *linear* supports are extended


def _wires_or_compound(edges):
    sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
    wires = [Part.Wire(g) for g in sorter(edges)]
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


def _vertices_result(points, what):
    uniq = _apart(points)
    if not uniq:
        raise GSFeatureError(f"no intersection found ({what})")
    verts = [Part.Vertex(p) for p in uniq]
    return verts[0] if len(verts) == 1 else Part.makeCompound(verts)


class Intersection(GSFeature):
    TYPE_ID = "GenSurf::Intersection"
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
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element1", "Intersection",
         "First element", None),
        ("App::PropertyLinkSub", "Element2", "Intersection",
         "Second element", None),
        ("App::PropertyBool", "ExtendLinear1", "Intersection",
         "Extend the first element's linear supports for intersection",
         False),
        ("App::PropertyBool", "ExtendLinear2", "Intersection",
         "Extend the second element's linear supports for intersection",
         False),
        ("App::PropertyEnumeration", "CurveResult", "Intersection",
         "Curves intersection with common area: resulting element", None),
        ("App::PropertyEnumeration", "SurfaceResult", "Intersection",
         "Surface-part intersection: resulting element", None),
        ("App::PropertyBool", "NonCoplanarSegments", "Intersection",
         "Intersect non coplanar line segments (midpoint of the common "
         "perpendicular)", False),
    )

    def build(self, obj):
        both = obj.ExtendLinear1 and obj.ExtendLinear2
        try:
            return self._between(obj, *self._elements(obj))
        except GenSurfError as err:
            if not both or err.key != "no-intersection":
                raise
        # two that are extended can meet far away from both
        return self._between(obj, *self._elements(obj, far=True))

    @staticmethod
    def _elements(obj, far=False):
        links = obj.Element1, obj.Element2
        # a plane without end reaches past the other one; two of them, past
        # the place where each is
        somewhere = Part.Vertex(App.Vector())
        a = None if is_datum_plane(links[0]) else resolve_linksub(links[0])
        b = shape_beside(links[1], a or somewhere)
        a = a or shape_beside(links[0], b)
        if obj.ExtendLinear1:
            a = _extend_linear(a, b, far)
        if obj.ExtendLinear2:
            b = _extend_linear(b, a, far)
        return a, b

    def _between(self, obj, a, b):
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
                crossed = [v.Point for v in sec.Vertexes
                           if overlap.distToShape(v)[0] > 1e-6]
                if obj.CurveResult == "Curve":
                    shared = _wires_or_compound(overlap.Edges)
                    return Part.makeCompound([shared, *(
                        Part.Vertex(p) for p in _apart(crossed))]) \
                        if crossed else shared
                pts = [v.Point for wire in _wires_or_compound(
                    overlap.Edges).Wires for v in _ends(wire)]
                return _vertices_result(pts + crossed,
                                        "common-area end points")

            if sec.Vertexes:
                return _vertices_result(
                    [v.Point for v in sec.Vertexes], "curve intersection")

            if obj.NonCoplanarSegments:
                dist, pts, _info = a.distToShape(b)
                p1, p2 = pts[0]
                return Part.Vertex((p1 + p2) * 0.5)
            raise GenSurfError(
                "no-intersection", "the curves do not intersect (for skew "
                "line segments, enable 'Intersect non coplanar line "
                "segments')")

        # -- curve x surface (either order) --------------------------------
        if a_curve or b_curve:
            curve, surf = (a, b) if a_curve else (b, a)
            sec = curve.section(surf)
            if sec.Edges:  # curve lying on the surface
                return _wires_or_compound(sec.Edges)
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
            return _wires_or_compound(sec.Edges)

        # -- surface x surface ---------------------------------------------
        sec = a.section(b)
        if sec.Edges:
            return _wires_or_compound(sec.Edges)
        if sec.Vertexes:  # touching at points only
            return _vertices_result(
                [v.Point for v in sec.Vertexes], "surface tangency points")
        raise GenSurfError("no-intersection", "the surfaces do not intersect")


def make_intersection(doc, name="Intersect"):
    return make_feature(doc, Intersection, name)


register(Intersection, make_intersection)
