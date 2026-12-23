"""Spline — an interpolated curve through an ordered list of points,
with optional per-point tangent directions and tensions, closable,
optionally lying on a support.

The curve is curvature continuous everywhere, also at points with a
tangent and where it closes (smooth_spline.py).

Per-point constraints use row mapping (as the Loft's supports do):
TangentRows holds 1-based point indices, TangentDirections the matching
direction references, Tensions the matching magnitudes (a negative
tension reverses the tangent). A reference gives a straight edge's
direction, a curve's tangent where the curve passes closest to the
point, or a planar face's normal. The task panel edits all of this as
one table (gensurf/ui/spline_panel.py, helpers at the end of this
module). With a
Support, the points are projected onto it (exact on planar supports; on
curved supports the spline interpolates the projected points but is not
constrained to the surface between them). Per-point curvature
directions are not implemented.
"""

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, INFO,
                   resolve_linksub, resolve_linksublist, direction_from_ref,
                   make_feature)
from .registry import register
from . import smooth_spline


class Spline(GSFeature):
    TYPE_ID = "GenSurf::Spline"
    ALGO_VERSION = 2  # 2: the curvature is continuous at tangents and
    #                      where a closed spline joins
    CUSTOM_PANEL = "spline"
    REQUIRED_LINKS = ("Points",)
    INPUT_SLOTS = (
        ("Points", "Spline points in order (2+)", ("Vertex",), False, True),
        ("Support", "Support surface (points are projected onto it)",
         ("Face",), True),
        ("TangentDirections", "Tangent directions (row-mapped)",
         ("Edge", "Face"), True, True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Points", "Spline",
         "Ordered points the spline passes through", None),
        ("App::PropertyBool", "CloseSpline", "Spline",
         "Close the spline into a periodic curve", False),
        ("App::PropertyLinkSub", "Support", "Spline",
         "Support surface: points are projected onto it", None),
        ("App::PropertyLinkSubList", "TangentDirections", "Spline",
         "Direction references for constrained points", None),
        ("App::PropertyIntegerList", "TangentRows", "Spline",
         "1-based point index for each tangent direction", []),
        ("App::PropertyFloatList", "Tensions", "Spline",
         "Tension per tangent direction (negative reverses)", []),
    )

    def build(self, obj):
        pts = []
        for shape in resolve_linksublist(obj.Points):
            if shape.ShapeType != "Vertex":
                if len(shape.Vertexes) == 1:
                    shape = shape.Vertexes[0]
                else:
                    raise GSFeatureError(
                        "spline points must be single vertices")
            p = App.Vector(shape.Point)
            if pts and (p - pts[-1]).Length < 1e-9:
                # silent dedup would desynchronize TangentRows indices
                raise GSFeatureError(
                    f"points {len(pts)} and {len(pts) + 1} coincide — "
                    "remove the duplicate pick")
            pts.append(p)
        if len(pts) < 2:
            # still being picked: idle quietly, without a stale curve
            self.report(obj, GenSurfError(
                "input-missing", "waiting for a second point",
                faulty_properties=["Points"], severity=INFO))
            obj.Shape = Part.Shape()
            return None

        face = None
        if obj.Support:
            sup = resolve_linksub(obj.Support)
            faces = [sup] if sup.ShapeType == "Face" else sup.Faces
            if not faces:
                raise GSFeatureError("support contains no surface")
            face = faces[0]
            proj = []
            for p in pts:
                u, v = face.Surface.parameter(p)
                proj.append(App.Vector(face.Surface.value(u, v)))
            pts = proj

        # per-point tangent constraints (row-mapped)
        dirs = resolve_linksublist(obj.TangentDirections)
        rows = list(obj.TangentRows or [])
        tens = list(obj.Tensions or [])
        if dirs and len(rows) != len(dirs):
            raise GSFeatureError(
                f"{len(dirs)} tangent directions but {len(rows)} row "
                "indices — set TangentRows to the point index of each")

        tangents, flags = None, None
        if dirs:
            tangents = [App.Vector(0, 0, 0)] * len(pts)
            flags = [False] * len(pts)
            for k, ref in enumerate(dirs):
                row = rows[k]
                if not 1 <= row <= len(pts):
                    raise GSFeatureError(
                        f"tangent row {row} is out of range (1 - "
                        f"{len(pts)})")
                d = tangent_from_ref(ref, pts[row - 1])
                d.normalize()
                t = tens[k] if k < len(tens) else 1.0
                if abs(t) < 0.05:
                    t = 0.05 if t >= 0 else -0.05
                # chordal parametrization: tension ~1 is the natural
                # magnitude; larger values push the curve further along
                tangents[row - 1] = d * t
                flags[row - 1] = True

        bs = Part.BSplineCurve()
        try:
            if self.algo_version(obj) >= 2:
                given = {i: d for i, d in enumerate(tangents or [])
                         if flags[i]}
                bs = smooth_spline.through(pts, given, obj.CloseSpline)
            elif tangents is not None:
                bs.interpolate(Points=pts, PeriodicFlag=obj.CloseSpline,
                               Tangents=tangents, TangentFlags=flags,
                               Scale=False)
            else:
                bs.interpolate(Points=pts, PeriodicFlag=obj.CloseSpline)
        except Part.OCCError as err:
            raise GSFeatureError(f"spline interpolation failed ({err})")
        return bs.toShape()


def tangent_from_ref(ref, point):
    """Tangent direction at a spline point from its reference shape: a
    straight edge's direction, a curve's tangent where it passes closest
    to the point, or a planar face's normal."""
    if ref.ShapeType not in ("Edge", "Face"):
        if len(ref.Faces) == 1:
            ref = ref.Faces[0]
        elif not ref.Faces and len(ref.Edges) == 1:
            ref = ref.Edges[0]
    if ref.ShapeType == "Edge" and not isinstance(ref.Curve, Part.Line):
        u = ref.Curve.parameter(point)
        lo, hi = ref.FirstParameter, ref.LastParameter
        if ref.Curve.isPeriodic():
            # a closed curve's parameter wraps: take the turn that lies
            # on this edge (an arc from 300 to 360 degrees, a point at 0)
            period = ref.Curve.period()
            while u < lo - 1e-9:
                u += period
            while u > hi + 1e-9 and u - period >= lo - 1e-9:
                u -= period
        u = min(max(u, lo), hi)
        d = App.Vector(ref.tangentAt(u))
    else:
        try:
            d = App.Vector(direction_from_ref(ref))
        except GSFeatureError:
            raise GSFeatureError(
                "a tangent reference must be a line, a curve or a planar "
                f"face (got a {ref.ShapeType})")
    if d.Length < 1e-12:
        raise GSFeatureError("the tangent reference has no direction here")
    return d


def make_spline(doc, name="Spline"):
    return make_feature(doc, Spline, name)


register(Spline, make_spline)


# -- row helpers for the task panel (no Qt, tested headless) ---------------


def _flat(links):
    out = []
    for linked, subs in (links or []):
        for sub in (list(subs) if subs else [""]):
            out.append((linked, sub))
    return out


def point_entries(obj):
    """The spline's points in order, as (object, sub-element) pairs."""
    return _flat(obj.Points)


def tangent_entries(obj):
    """{point index (0-based): ((object, sub-element), tension)}."""
    refs = _flat(obj.TangentDirections)
    rows = list(obj.TangentRows or [])
    tens = list(obj.Tensions or [])
    return {row - 1: (ref, tens[k] if k < len(tens) else 1.0)
            for k, (ref, row) in enumerate(zip(refs, rows))}


def write_rows(obj, points, tangents):
    """Write the points and the tangents (keyed by 0-based point index)
    back to the row-mapped properties, dropping tangents of rows that no
    longer exist."""
    def link(pick):
        linked, sub = pick
        return (linked, [sub] if sub else [""])
    keys = sorted(k for k in tangents if 0 <= k < len(points))
    obj.Points = [link(p) for p in points]
    obj.TangentDirections = [link(tangents[k][0]) for k in keys]
    obj.TangentRows = [k + 1 for k in keys]
    obj.Tensions = [float(tangents[k][1]) for k in keys]


def insert_point(obj, index, pick):
    """Insert a point before position `index`; tangents move with their
    points."""
    points, tangents = point_entries(obj), tangent_entries(obj)
    points.insert(index, pick)
    write_rows(obj, points, {k if k < index else k + 1: v
                             for k, v in tangents.items()})


def remove_point(obj, index):
    """Remove the point at `index` and its tangent."""
    points, tangents = point_entries(obj), tangent_entries(obj)
    del points[index]
    write_rows(obj, points, {k if k < index else k - 1: v
                             for k, v in tangents.items() if k != index})


def replace_point(obj, index, pick):
    """Put another point at `index`; its tangent stays."""
    points = point_entries(obj)
    points[index] = pick
    write_rows(obj, points, tangent_entries(obj))


def set_tangent(obj, index, ref, tension=None):
    """Give the point at `index` a tangent reference (keeping its tension
    unless one is given)."""
    tangents = tangent_entries(obj)
    old = tangents.get(index, (None, 1.0))[1]
    tangents[index] = (ref, old if tension is None else float(tension))
    write_rows(obj, point_entries(obj), tangents)


def clear_tangent(obj, index):
    tangents = tangent_entries(obj)
    tangents.pop(index, None)
    write_rows(obj, point_entries(obj), tangents)


def set_tension(obj, index, magnitude):
    """Set the tension's size, keeping its direction."""
    tangents = tangent_entries(obj)
    if index in tangents:
        ref, old = tangents[index]
        sign = -1.0 if old < 0 else 1.0
        tangents[index] = (ref, sign * abs(float(magnitude)))
        write_rows(obj, point_entries(obj), tangents)


def reverse_tangent(obj, index):
    tangents = tangent_entries(obj)
    if index in tangents:
        ref, old = tangents[index]
        tangents[index] = (ref, -old)
        write_rows(obj, point_entries(obj), tangents)
