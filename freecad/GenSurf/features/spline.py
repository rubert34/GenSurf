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
point, or a face's normal there. For the points listed in TangentAlong
the spline runs along the face instead: it keeps the direction it would
take by itself, laid into the face. Directions given as numbers are in
TypedDirections, with TypedRows and TypedTensions. The task panel edits
all of this as one table (ui/spline_panel.py, helpers at the end
of this module). With a
Support the spline lies on it, over joined faces too: it goes through the
feet of the points, and what is between them is the foot of the spline that
goes through them in space (feet.py). Per-point curvature directions are
not implemented.
"""

from collections import namedtuple

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (GSFeature, GSFeatureError, GenSurfError, INFO, WARNING,
                   resolve_linksub, resolve_linksublist,
                   direction_from_ref, make_feature, KERNEL_ERRORS)
from .feet import laid
from .registry import register
from . import smooth_spline

_ON = 1e-5      # mm: how closely a spline lies on its support


class Spline(GSFeature):
    TYPE_ID = "GenSurf::Spline"
    ALGO_VERSION = 3  # 2: the curvature is continuous at tangents and
    #                      where a closed spline joins; 3: all of it lies on
    #                      the support, not only its points
    CUSTOM_PANEL = "spline"
    REQUIRED_LINKS = ("Points",)
    INPUT_SLOTS = (
        ("Points", "Points, in order", ("Vertex",), False, True),
        ("Support", "Surface it lies on (optional)",
         ("Face", "Shell"), True),
        ("TangentDirections", "Tangent directions",
         ("Edge", "Face"), True, True),
    )
    ROWS = {"TangentDirections": ("TangentRows", "Tensions")}
    NUMBERED = {"Points": (
        ("TangentRows", 1, ("TangentDirections", "Tensions")),
        ("TypedRows", 1, ("TypedDirections", "TypedTensions")),
        ("TangentAlong", 1, ()))}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Points", "Spline",
         "Ordered points the spline passes through", None),
        ("App::PropertyBool", "CloseSpline", "Spline",
         "Close the spline into a periodic curve", False),
        ("App::PropertyLinkSub", "Support", "Spline",
         "Surface the spline lies on", None),
        ("App::PropertyLinkSubList", "TangentDirections", "Spline",
         "Direction references for constrained points", None),
        ("App::PropertyIntegerList", "TangentRows", "Spline",
         "1-based point index for each tangent direction", []),
        ("App::PropertyFloatList", "Tensions", "Spline",
         "Tension per tangent direction (negative reverses)", []),
        ("App::PropertyIntegerList", "TangentAlong", "Spline",
         "1-based indices of the points where the spline runs along the "
         "reference face instead of at a right angle to it", []),
        ("App::PropertyVectorList", "TypedDirections", "Spline",
         "Tangent directions given as numbers", []),
        ("App::PropertyIntegerList", "TypedRows", "Spline",
         "1-based point index for each typed direction", []),
        ("App::PropertyFloatList", "TypedTensions", "Spline",
         "Tension per typed direction (negative reverses)", []),
    )

    def build(self, obj):
        pts = []
        for shape in resolve_linksublist(obj.Points):
            if shape.ShapeType != "Vertex":
                if len(shape.Vertexes) == 1:
                    shape = shape.Vertexes[0]
                else:
                    raise GSFeatureError(
                        "a spline goes through points: pick corners or points "
                        "only")
            p = App.Vector(shape.Point)
            if pts and (p - pts[-1]).Length < 1e-9:
                # silent dedup would desynchronize TangentRows indices
                raise GSFeatureError(
                    Words(
                        "points {} and {} are at the same place: take one of "
                        "them out",
                        len(pts), len(pts) + 1))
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
                raise GSFeatureError(
                    "what is picked as the surface has no face")
            face = faces[0]
            pts = self._feet(obj, pts, faces)

        given = self._tangents(obj, pts)
        bs = Part.BSplineCurve()
        try:
            if self.algo_version(obj) >= 2:
                bs = smooth_spline.through(pts, given, obj.CloseSpline)
            elif given:
                bs.interpolate(
                    Points=pts, PeriodicFlag=obj.CloseSpline,
                    Tangents=[given.get(i, App.Vector())
                              for i in range(len(pts))],
                    TangentFlags=[i in given for i in range(len(pts))],
                    Scale=False)
            else:
                bs.interpolate(Points=pts, PeriodicFlag=obj.CloseSpline)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words(
                "spline interpolation failed ({})",
                err))
        if face is None or self.algo_version(obj) < 3 or (
                len(faces) == 1 and isinstance(face.Surface, Part.Plane)
                and self._flat(bs, face)):
            return bs.toShape()
        return self._on_support(obj, bs, faces, pts, given)

    def _feet(self, obj, pts, faces):
        """The points, brought onto the support."""
        out, beside = [], []
        for number, p in enumerate(pts, 1):
            spot = Part.Vertex(p)
            face = faces[0]
            if len(faces) > 1 and self.algo_version(obj) >= 3:
                face = min(faces, key=lambda f: f.distToShape(spot)[0])
            foot = App.Vector(face.Surface.value(*face.Surface.parameter(p)))
            if Part.Vertex(foot).distToShape(face)[0] > 1e-4:
                beside.append(str(number))
            out.append(foot)
        if beside:
            self.report(obj, GenSurfError(
                "beside-support", Words(
                    "point {} of the spline is not over the support, but "
                    "beside it or over a hole",
                    joined(', ', beside)),
                ("Points", "Support"), severity=WARNING))
        return out

    @staticmethod
    def _flat(curve, face):
        normal, place = face.Surface.Axis, face.Surface.Position
        return all(abs((p - place).dot(normal)) < 1e-7
                   for p in curve.getPoles())

    def _on_support(self, obj, curve, faces, pts, given):
        """The spline, laid onto the support."""
        whole = Part.Compound(faces)
        for _ in range(4):
            edges, feet = laid([curve.toShape()], faces, _ON, beyond=True)
            chain = self._one_chain(edges, curve, obj.CloseSpline, feet.size)
            if chain:
                break
            # too far from the support to tell where it belongs: led closer,
            # by a place on it in the middle of each such span
            pts, given = self._led(whole, curve, pts, given, obj.CloseSpline)
            curve = smooth_spline.through(pts, given, obj.CloseSpline)
        else:
            raise GenSurfError(
                "support-curls", "two points of the spline are too far apart "
                "for how the support curls between them: add a point there",
                ("Points",))
        far = max((whole.distToShape(Part.Vertex(
            App.Vector(*place)))[0] for _t, place in feet.left), default=0.0)
        if far > 1e-3 and not any(
                i.key == "beside-support" for i in self._issues):
            self.report(obj, GenSurfError(
                "leaves-support", Words(
                    "the spline leaves the support, by up to {:.3g} mm",
                    far), ("Points", "Support"), severity=WARNING))
        return edges[0] if len(edges) == 1 else Part.Wire(chain)

    @staticmethod
    def _one_chain(edges, curve, closed, size):
        """The edges in order, if they are all of the curve; or None."""
        chains = Part.sortEdges(edges, 1e-5 * size) if edges else []
        if len(chains) != 1 or len(chains[0]) != len(edges):
            return None
        if not closed:
            ends = [edges[0].valueAt(edges[0].FirstParameter),
                    edges[-1].valueAt(edges[-1].LastParameter)]
            if any(a.distanceToPoint(b) > 1e-4 for a, b in zip(
                    ends, (curve.StartPoint, curve.EndPoint))):
                return None
        return chains[0]

    @staticmethod
    def _led(support, curve, pts, given, closed):
        """(points, tangents) with a place on the support more in the middle
        of each span that is far from it."""
        knots = curve.getKnots()
        places = [curve.parameter(p) for p in pts]
        if closed:
            places.append(places[0] + knots[-1] - knots[0])
        elif len(pts) == 2:
            places = [knots[0], knots[-1]]
        out, tangents = [], {}
        for i, p in enumerate(pts):
            if i in given:
                tangents[len(out)] = given[i]
            out.append(p)
            if i + 1 == len(places):
                break
            a, b = places[i], places[i + 1]
            middle = curve.value((a + b) / 2)
            far, pairs, _info = support.distToShape(Part.Vertex(middle))
            if far > 0.02 * (pts[(i + 1) % len(pts)] - p).Length:
                out.append(pairs[0][0])
        return out, tangents

    def _tangents(self, obj, pts):
        """{point index (0-based): derivative vector} of every point with
        a tangent."""
        refs = resolve_linksublist(obj.TangentDirections)
        rows = list(obj.TangentRows or [])
        if refs and len(rows) != len(refs):
            raise GSFeatureError(
                Words(
                    "{} tangent directions but {} row indices — set "
                    "TangentRows to the point index of each",
                    len(refs), len(rows)))
        typed = list(obj.TypedDirections or [])
        typed_rows = list(obj.TypedRows or [])
        if len(typed_rows) != len(typed):
            raise GSFeatureError(
                Words(
                    "{} typed directions but {} row indices — set TypedRows "
                    "to the point index of each",
                    len(typed), len(typed_rows)))
        for row in (rows if refs else []) + typed_rows:
            if not 1 <= row <= len(pts):
                raise GSFeatureError(
                    Words(
                        "tangent row {} is out of range (1 - {})",
                        row, len(pts)))

        given, along = {}, {}
        for k, (ref, row) in enumerate(zip(refs, rows)):
            ref = _single(ref)
            tension = _tension(obj.Tensions, k)
            if row in obj.TangentAlong and ref.ShapeType == "Face":
                along[row - 1] = (tangent_from_ref(ref, pts[row - 1]),
                                  tension)
                continue
            d = tangent_from_ref(ref, pts[row - 1])
            d.normalize()
            given[row - 1] = d * tension
        for k, (d, row) in enumerate(zip(typed, typed_rows)):
            d = App.Vector(d)
            if d.Length < 1e-12:
                raise GSFeatureError(
                    Words("the typed direction at point {} is zero", row))
            d.normalize()
            given[row - 1] = d * _tension(obj.TypedTensions, k)
            along.pop(row - 1, None)
        if along:
            heading = smooth_spline.slopes(pts, given, obj.CloseSpline)
            for i, (normal, tension) in along.items():
                normal.normalize()
                d = heading[i] - normal * heading[i].dot(normal)
                if d.Length < 1e-3 * heading[i].Length:
                    raise GenSurfError(
                        "tangent-undefined",
                        Words(
                            "at point {} the spline meets the face at a "
                            "right angle, so it has no direction along it: "
                            "pick a line or a curve, or type a direction",
                            i + 1),
                        faulty_properties=["TangentDirections"])
                d.normalize()
                given[i] = d * tension
        return given


def _tension(values, k):
    """The k-th tension, 1 if not given and never close to zero. With
    chord-length parameters 1 is the natural magnitude; larger values
    push the curve further along."""
    values = list(values or [])
    t = values[k] if k < len(values) else 1.0
    if abs(t) < 0.05:
        t = 0.05 if t >= 0 else -0.05
    return t


def _single(ref):
    """The one face or curve a picked object stands for."""
    if ref.ShapeType not in ("Edge", "Face"):
        if len(ref.Faces) == 1:
            return ref.Faces[0]
        if not ref.Faces and len(ref.Edges) == 1:
            return ref.Edges[0]
    return ref


def tangent_from_ref(ref, point):
    """Tangent direction at a spline point from its reference shape: a
    straight edge's direction, a curve's tangent where it passes closest
    to the point, or a face's normal there."""
    ref = _single(ref)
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
    elif ref.ShapeType == "Face" and not isinstance(ref.Surface, Part.Plane):
        d = App.Vector(ref.normalAt(*ref.Surface.parameter(point)))
    else:
        try:
            d = App.Vector(direction_from_ref(ref))
        except GSFeatureError:
            raise GSFeatureError(
                Words(
                    "a tangent reference must be a line, a curve or a face "
                    "(got a {})",
                    ref.ShapeType))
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


class Tangent(namedtuple("Tangent", "source tension along")):
    """A point's tangent: its source is a picked (object, sub-element)
    or a typed direction (a vector)."""
    __slots__ = ()

    def __new__(cls, source, tension=1.0, along=False):
        return super().__new__(cls, source, float(tension), bool(along))

    @property
    def typed(self):
        return isinstance(self.source, App.Vector)


def tangent_entries(obj):
    """{point index (0-based): Tangent}."""
    def at(values, k):
        return values[k] if k < len(values) else 1.0
    along = list(obj.TangentAlong or [])
    tens, typed_tens = list(obj.Tensions or []), list(obj.TypedTensions or [])
    out = {row - 1: Tangent(ref, at(tens, k), row in along)
           for k, (ref, row) in enumerate(zip(
               _flat(obj.TangentDirections), obj.TangentRows or []))}
    out.update({row - 1: Tangent(App.Vector(d), at(typed_tens, k))
                for k, (d, row) in enumerate(zip(
                    obj.TypedDirections or [], obj.TypedRows or []))})
    return out


def write_rows(obj, points, tangents):
    """Write the points and the tangents (keyed by 0-based point index)
    back to the row-mapped properties, dropping tangents of rows that no
    longer exist."""
    def link(pick):
        linked, sub = pick
        return (linked, [sub] if sub else [""])
    tangents = {k: Tangent(*t) for k, t in tangents.items()
                if 0 <= k < len(points)}
    picked = sorted(k for k, t in tangents.items() if not t.typed)
    typed = sorted(k for k, t in tangents.items() if t.typed)
    obj.Points = [link(p) for p in points]
    obj.TangentDirections = [link(tangents[k].source) for k in picked]
    obj.TangentRows = [k + 1 for k in picked]
    obj.Tensions = [tangents[k].tension for k in picked]
    obj.TangentAlong = [k + 1 for k in picked if tangents[k].along]
    obj.TypedDirections = [tangents[k].source for k in typed]
    obj.TypedRows = [k + 1 for k in typed]
    obj.TypedTensions = [tangents[k].tension for k in typed]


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
    if tension is None:
        tension = tangents[index].tension if index in tangents else 1.0
    tangents[index] = Tangent(ref, tension)
    write_rows(obj, point_entries(obj), tangents)


def set_direction(obj, index, direction):
    """Give the point at `index` a typed direction, as it is written: an
    earlier Reverse does not carry over, the size of the tension does."""
    tangents = tangent_entries(obj)
    tension = abs(tangents[index].tension) if index in tangents else 1.0
    tangents[index] = Tangent(App.Vector(direction), tension)
    write_rows(obj, point_entries(obj), tangents)


def clear_tangent(obj, index):
    tangents = tangent_entries(obj)
    tangents.pop(index, None)
    write_rows(obj, point_entries(obj), tangents)


def _alter(obj, index, change):
    tangents = tangent_entries(obj)
    if index in tangents:
        tangents[index] = change(tangents[index])
        write_rows(obj, point_entries(obj), tangents)


def set_along(obj, index, along):
    """Run along the reference face, or leave it at a right angle."""
    _alter(obj, index, lambda t: t._replace(along=bool(along)))


def set_tension(obj, index, magnitude):
    """Set the tension's size, keeping its direction."""
    size = abs(float(magnitude))
    _alter(obj, index,
           lambda t: t._replace(tension=-size if t.tension < 0 else size))


def reverse_tangent(obj, index):
    _alter(obj, index, lambda t: t._replace(tension=-t.tension))


def on_face(tangent):
    """Whether the tangent comes from a face (Right angle / Along)."""
    if tangent is None or tangent.typed:
        return False
    try:
        linked, sub = tangent.source
        shape = resolve_linksub((linked, [sub] if sub else []))
        return _single(shape).ShapeType == "Face"
    except Exception:  # a broken reference is reported by the feature
        return False


def direction_text(direction):
    """A typed direction as shown in the panel: 0, 1, 0."""
    return ", ".join(f"{c:g}" for c in direction)


def read_direction(text):
    """The vector typed as three numbers, separated by commas,
    semicolons or spaces."""
    parts = text.replace(",", " ").replace(";", " ").split()
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        numbers = []
    if len(numbers) != 3:
        raise GSFeatureError("type three numbers, such as 0, 1, 0")
    direction = App.Vector(*numbers)
    if direction.Length < 1e-12:
        raise GSFeatureError(
            "a direction needs at least one number other than 0")
    return direction
