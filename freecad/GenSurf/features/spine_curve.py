"""Spine: the curve that the moving planes of a sweep, loft or fillet stay
square to.

Across planes — it crosses ordered planes (or the planes of flat curves) at
right angles. Each gives a place, the middle of the face or curve, and a
direction. A start point replaces the first place. Closed: back to the first
one.

Between rails — it runs as far from one rail as from the other (or at another
ratio), see middle_line.py. Where one rail is longer, it goes on straight until
the plane across its end has passed the ends of both, so that what is built on
it is not cut short; without FullLength it ends where the rails stop being
beside each other.
"""

import FreeCAD as App
import Part

from ..words import Words, joined
from . import smooth_spline
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   curve_wires, plane_from_link, resolve_linksub,
                   make_feature, KERNEL_ERRORS)
from .middle_line import MiddleLine
from .moves import length_text
from .picks import shape_of
from .registry import register
from .point import _vertex_point

_RAILS = "Between rails"


def _section_frame(entry):
    """(anchor, normal) for one Sections entry (obj, subs)."""
    linked, subs = entry
    planar = plane_from_link((linked, subs))
    if planar is not None:
        position, normal = planar
        if linked.TypeId != "App::Plane":  # which has no middle
            position = shape_of(linked, *subs).Faces[0].CenterOfMass
        return App.Vector(position), App.Vector(normal)

    shape = shape_of(linked, *subs)
    edges = shape.Edges
    if not edges:
        raise GSFeatureError(
            Words("section {} is neither a plane nor a curve", linked.Label))
    plane = Part.makeCompound(edges).findPlane()
    if plane is None:
        raise GSFeatureError(
            Words(
                "{} is not flat, so it gives the spine no plane to cross",
                linked.Label))
    total = sum(e.Length for e in edges)
    anchor = App.Vector(0, 0, 0)
    for e in edges:
        anchor += e.CenterOfMass * (e.Length / total)
    return anchor, App.Vector(plane.Axis)


def _face_each_other(links):
    """Whether two curves lie across the way from one to the other, as
    sections do, and not beside it."""
    try:
        (one, n1), (two, n2) = (_section_frame(link) for link in links)
    except GSFeatureError:      # not flat, or straight
        return False
    way = two - one
    return way.Length > 1e-9 and min(
        abs(way.dot(n)) for n in (n1, n2)) > 0.7 * way.Length


class SpineCurve(GSFeature):
    TYPE_ID = "GenSurf::SpineCurve"
    ALGO_VERSION = 2  # the curvature is continuous at the planes
    REQUIRED_LINKS = ("Sections",)
    INPUT_SLOTS = (
        ("Sections", "Planes or flat curves, in order",
         ("Face", "Edge", "Wire"), False, True),
        ("StartPoint", "Start point (else the middle of the first)",
         ("Vertex",), True),
        ("Rail1", "Rail 1", ("Edge", "Wire"), False),
        ("Rail2", "Rail 2", ("Edge", "Wire"), False),
    )
    ENUMS = {"SpineType": ("Across planes", _RAILS)}
    SEGMENTED = ("SpineType",)
    FIRST = ("SpineType",)
    LABELS = {"SpineType": "Type", "Ratio": "Ratio (0 to 1)",
              "FullLength": "Full length",
              "ReverseDirection": "Other way round"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "SpineType", "Spine",
         "Across planes: crosses them at right angles. Between rails: runs "
         "in the middle of two curves", None),
        ("App::PropertyLinkSubList", "Sections", "Spine",
         "Planes or flat curves that the spine crosses, in order", None),
        ("App::PropertyLinkSub", "StartPoint", "Spine",
         "Where it starts, on the first of them", None),
        ("App::PropertyBool", "Closed", "Spine",
         "From the last plane back to the first", False),
        ("App::PropertyLinkSub", "Rail1", "Spine",
         "The first curve; the spine runs in its direction", None),
        ("App::PropertyLinkSub", "Rail2", "Spine",
         "The second curve", None),
        ("App::PropertyFloat", "Ratio", "Spine",
         "How the distances to the rails are shared: 0.5 is the middle, 0 "
         "lies on rail 1 and 1 on rail 2", 0.5),
        ("App::PropertyBool", "FullLength", "Spine",
         "Go on straight until planes across the spine have passed the ends "
         "of both rails: what is built along it is then not cut short", True),
        ("App::PropertyBool", "ReverseDirection", "Spine",
         "Run from the other end", False),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        return ("Rail1", "Rail2") if obj.SpineType == _RAILS else (
            "Sections",)

    def unused(self, obj):
        return {"Sections", "StartPoint", "Closed"} \
            if obj.SpineType == _RAILS else {
                "Rail1", "Rail2", "Ratio", "FullLength"}

    def adopt(self, obj, picks):
        """What was selected before: two curves beside each other are rails,
        all else are planes to cross."""
        links = [(source, [sub] if sub else []) for source, sub in picks]
        shapes = [None if plane_from_link(link) else resolve_linksub(link)
                  for link in links]
        if len(links) == 2 and all(
                s is not None and s.Edges for s in shapes) and \
                not _face_each_other(links):
            obj.SpineType = _RAILS
            obj.Rail1, obj.Rail2 = links
            return
        taken = []
        for (source, subs), shape in zip(links, shapes):
            if shape is None or shape.Edges:
                taken.append((source, subs or [""]))
            elif obj.StartPoint is None and shape.Vertexes:
                obj.StartPoint = source, subs
        if taken:
            obj.Sections = taken

    def build(self, obj):
        self.finding = ""
        if obj.SpineType == _RAILS:
            return self._between(obj)
        return self._across(obj)

    def _between(self, obj):
        if not 0.0 <= obj.Ratio <= 1.0:
            raise GenSurfError("spine-ratio", "the ratio must be between 0 "
                               "(on rail 1) and 1 (on rail 2)", ("Ratio",))
        wires = []
        for name in ("Rail1", "Rail2"):
            found = curve_wires(resolve_linksub(getattr(obj, name)))
            if len(found) > 1:
                raise GenSurfError(
                    "spine-pieces", "this rail is in pieces that do not "
                    "touch: pick one connected curve", (name,))
            wires += found
        middle = MiddleLine(*wires, obj.Ratio, obj.ReverseDirection)
        try:
            edges = middle.edges(obj.FullLength)
            shape = edges[0] if len(edges) == 1 else Part.Wire(edges)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words(
                "the spine could not be drawn ({})",
                err))
        for place in middle.bridged:
            self.report(obj, GenSurfError(
                "spine-tight", Words(
                    "a rail bends too sharply near ({:.1f}, {:.1f}, {:.1f}) "
                    "for a place beside all of it: the spine goes on "
                    "smoothly there, and is not exactly in the middle",
                    place.x, place.y, place.z), ("Rail1", "Rail2"),
                severity=WARNING))
        self.finding = joined("\n", self._notes(middle))
        return shape

    @staticmethod
    def _notes(middle):
        out = []
        if middle.corners:
            many = len(middle.corners)
            out.append(
                "The rails have corners, so the spine has one too: surfaces "
                "along it break there." if many == 1 else
                Words("The rails have corners, so the spine has {}: surfaces "
                      "along it break there.", many))
        for number, rest, start in middle.longer():
            out.append(Words(
                "At its start, rail {} is {} longer." if start else
                "At its end, rail {} is {} longer.",
                number, length_text(rest)))
        return out

    def _across(self, obj):
        frames = [_section_frame((linked, [sub] if sub else []))
                  for linked, subs in obj.Sections for sub in subs or ("",)]
        closed = obj.Closed
        if len(frames) < 2 + closed:
            raise GSFeatureError("a closed spine needs at least three planes"
                                 if closed else
                                 "a spine needs at least two sections")

        pts = [f[0] for f in frames]
        if obj.StartPoint:
            pts[0] = _vertex_point(obj.StartPoint, "Start point")

        last = len(pts) - 1
        for i in range(len(pts) if closed else last):
            k = (i + 1) % len(pts)
            if (pts[k] - pts[i]).Length < 1e-9:
                raise GSFeatureError(Words(
                    "sections {} and {} coincide",
                    i + 1, k + 1))

        # orient each normal along the local travel direction
        tangents = []
        for i, (_anchor, n) in enumerate(frames):
            prev_pt = pts[i - 1] if i > 0 or closed else pts[i]
            next_pt = pts[(i + 1) % len(pts)] if i < last or closed \
                else pts[i]
            travel = next_pt - prev_pt
            d = App.Vector(n)
            if d.Length < 1e-12:
                raise GSFeatureError(Words("section {} gives no plane", i + 1))
            d.normalize()
            if d.dot(travel) < 0:
                d = d.negative()
            if obj.ReverseDirection:
                d = d.negative()
            # chordal parametrization wants unit-magnitude tangents
            tangents.append(d)

        if obj.ReverseDirection:
            pts = pts[::-1]
            tangents = tangents[::-1]
        if closed:      # the first place stays the start
            pts = pts[-1:] + pts[:-1] if obj.ReverseDirection else pts
            tangents = tangents[-1:] + tangents[:-1] \
                if obj.ReverseDirection else tangents

        bs = Part.BSplineCurve()
        try:
            if self.algo_version(obj) >= 2:
                bs = smooth_spline.through(
                    pts, dict(enumerate(tangents)), closed)
            else:       # the curvature jumped at each plane
                bs.interpolate(Points=pts, PeriodicFlag=closed,
                               Tangents=tangents,
                               TangentFlags=[True] * len(pts), Scale=False)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("spine interpolation failed ({})", err))
        return bs.toShape()


def make_spine_curve(doc, name="Spine"):
    return make_feature(doc, SpineCurve, name)


register(SpineCurve, make_spine_curve)
