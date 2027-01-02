"""Blend — a surface connecting two curves, with controllable
continuity to their support surfaces on each side:

  * G0 Position  — the blend simply reaches the curve;
  * G1 Tangent   — the blend leaves the support tangentially (cross
                   tangent = support normal x curve tangent);
  * G2 Curvature — additionally matches the support's cross-boundary
                   curvature (sampled by finite differences on the
                   support).

It is the surface that a Loft makes between two sections with supports
(loft_engine), with two differences: it leaves a support square to the
curve, and Tension says how far it follows each support (1 = as far as
suits the distance to the other curve).

It is square right at the curve. Further in, each place follows the mean of
a stretch of the curve (calming): what bends sharply at one point of a curve
would otherwise crease the blend from there to the other side.

At each of its four corners a side edge of the blend can continue the
border of the support that ends there (AlignStart1 .. AlignEnd2), or leave
square to the curve. What the two corners of a curve ask for is shared out
evenly along it. Start is the end where curve 1 starts, for both curves.
With Position, or without a support, a blend goes straight across.

Blends made by earlier versions keep their geometry until upgraded:

  1. a side edge turned back into the support where the face uses its
     border backwards;
  2. only the outer fifth of the blend turned with its side edges, so it
     bulged there, with Position too; curvature was compared square to the
     curve, whichever way the blend went.
"""

from collections import namedtuple

import FreeCAD as App
import Part

from ..words import Words, joined
from . import loft_engine, loft_sections, skinning
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   CONTINUITY, resolve_linksub, make_feature, curve_wires,
                   KERNEL_ERRORS)
from .registry import register


#: a corner of the blend: curve (1 or 2), "Start" or "End", the option that
#: aligns it, where it is, and the direction in which the border of the
#: support would go on (None: no border ends there)
Corner = namedtuple("Corner", "side end option point border")


_ENDS = ("Start", "End")


def _only_meets(sides):
    """What to say of curves with a continuity but no support."""
    if not sides:
        return ""
    return Words(
        "Curve {}: no support is given, so the surface only meets the curve.",
        joined(' and ', sides))


class BlendSurface(GSFeature):
    TYPE_ID = "GenSurf::BlendSurface"
    ALGO_VERSION = 4  # 2: side edges continue the supports' borders
    #                   whichever way those edges run; 3: loft_engine;
    #                   4: a side without a support is free
    REQUIRED_LINKS = ("Curve1", "Curve2")
    INPUT_SLOTS = (
        ("Curve1", "First curve", ("Edge", "Wire"), False),
        ("Support1", "First surface to continue (optional)", ("Face",), True),
        ("Curve2", "Second curve", ("Edge", "Wire"), False),
        ("Support2", "Second surface to continue (optional)", ("Face",), True),
    )
    ENUMS = {
        "Continuity1": CONTINUITY,
        "Continuity2": CONTINUITY,
        "Matching": ("By length", "By parameter"),
    }
    ADVANCED = ("Matching", "AutoOrient", "Samples")
    LABELS = {"ReverseTangent1": "Other side 1",
              "ReverseTangent2": "Other side 2",
              "AutoOrient": "Match directions", "Samples": "Sections"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Curve1", "Blend",
         "First boundary curve", None),
        ("App::PropertyLinkSub", "Support1", "Blend",
         "Support surface of the first curve", None),
        ("App::PropertyLinkSub", "Curve2", "Blend",
         "Second boundary curve", None),
        ("App::PropertyLinkSub", "Support2", "Blend",
         "Support surface of the second curve", None),
        ("App::PropertyEnumeration", "Continuity1", "Blend",
         "How it meets the first surface. Without one it only meets the "
         "curve", None),
        ("App::PropertyEnumeration", "Continuity2", "Blend",
         "How it meets the second surface. Without one it only meets the "
         "curve", None),
        ("App::PropertyBool", "AlignStart1", "Blend",
         "At the start of curve 1, the side edge continues the border of "
         "its support", True),
        ("App::PropertyBool", "AlignEnd1", "Blend",
         "At the end of curve 1, the side edge continues the border of "
         "its support", True),
        ("App::PropertyBool", "AlignStart2", "Blend",
         "At curve 2, on the side where curve 1 starts, the side edge "
         "continues the border of its support", True),
        ("App::PropertyBool", "AlignEnd2", "Blend",
         "At curve 2, on the side where curve 1 ends, the side edge "
         "continues the border of its support", True),
        ("App::PropertyFloat", "Tension1", "Blend",
         "How long the surface keeps the direction it starts in on this "
         "side: 1 is natural, more holds it longer (0.1 to 5)", 1.0),
        ("App::PropertyFloat", "Tension2", "Blend",
         "How long the surface keeps the direction it starts in on this "
         "side: 1 is natural, more holds it longer (0.1 to 5)", 1.0),
        ("App::PropertyBool", "ReverseTangent1", "Blend",
         "Leaves the first surface to its other side", False),
        ("App::PropertyBool", "ReverseTangent2", "Blend",
         "Leaves the second surface to its other side", False),
        ("App::PropertyEnumeration", "Matching", "Blend",
         "Which points of the two curves are joined: those at equal shares "
         "of the length, or at equal shares of the curves' own parameter",
         None),
        ("App::PropertyBool", "AutoOrient", "Blend",
         "Have the second curve run the same way as the first. Off: as it "
         "was drawn", True),
        ("App::PropertyInteger", "Samples", "Blend",
         "How many sections the surface is fitted to. More follow detailed "
         "curves more closely, and take longer", 24),
    )
    CUSTOM_PANEL = "blend"
    #: on/off options shown as buttons in one row: (label, tooltip, options)
    TOGGLES = (
        ("Align sides 1", "Side edges continue the border of the first "
         "support; the corners are named in the 3D view",
         (("AlignStart1", "Start"), ("AlignEnd1", "End"))),
        ("Align sides 2", "Side edges continue the border of the second "
         "support; the corners are named in the 3D view",
         (("AlignStart2", "Start"), ("AlignEnd2", "End"))),
    )

    #: the corners found by the last recompute
    corners = ()

    # -- geometry helpers --------------------------------------------------

    @staticmethod
    def _sample(wire, n, matching):
        if matching == "By parameter" and len(wire.Edges) == 1:
            edge = wire.Edges[0]
            f, l = edge.FirstParameter, edge.LastParameter
            return [edge.valueAt(f + (l - f) * i / (n - 1)) for i in range(n)]
        return wire.discretize(Number=n)

    @staticmethod
    def _polyline_tangents(pts):
        tangents = []
        for i in range(len(pts)):
            a = pts[max(i - 1, 0)]
            b = pts[min(i + 1, len(pts) - 1)]
            t = b.sub(a)
            if t.Length < 1e-12:
                t = App.Vector(1, 0, 0)
            t.normalize()
            tangents.append(t)
        return tangents

    @staticmethod
    def _surface_point(surface, near):
        u, v = surface.parameter(near)
        return surface.value(u, v)

    @staticmethod
    def _border_continuation(support, corner, curve_tangent, version=2):
        """Direction continuing the support's side border past a corner
        of the blend curve, or None if no border edge meets it.

        Version 1 took an edge's first vertex for its start, which is
        its end when the face uses the edge backwards: the blend then
        turned back into the support at that corner."""
        ct = App.Vector(curve_tangent)
        ct.normalize()
        for e in support.Edges:
            first, last = e.FirstParameter, e.LastParameter
            if version < 2:
                ends = ((e.Vertexes[0].Point, first, True),
                        (e.Vertexes[-1].Point, last, False))
            else:
                ends = ((e.valueAt(first), first, True),
                        (e.valueAt(last), last, False))
            for end, param, at_start in ends:
                if (end - corner).Length > 1e-6:
                    continue
                t = App.Vector(e.tangentAt(param))
                t.normalize()
                if not at_start:
                    t = t.negative()  # point from the corner into the edge
                if abs(t.dot(ct)) > 0.9:
                    continue  # that's the blend curve itself
                return t.negative()  # continuation OUT of the support
        return None

    def _end_condition(self, point, edge_tangent, support, continuity,
                       tension, length, toward, reverse=False,
                       border=None):
        """First and second derivative of the blend curve at one end,
        for a [0,1] parametrization of span ~length. ``border`` is an
        optional (direction, weight) steering the departure toward the
        support's border continuation (side-edge alignment)."""

        def steer(direction, normal=None):
            if border is None:
                return direction
            bdir, w = border
            mixed = direction * (1.0 - w) + bdir * w
            if normal is not None:  # stay in the support tangent plane
                mixed = mixed - normal * mixed.dot(normal)
            if mixed.Length < 1e-9:
                return direction
            mixed.normalize()
            return mixed

        m = max(tension, 0.05) * length
        zero = App.Vector(0, 0, 0)
        if continuity == CONTINUITY[0] or support is None:
            d = App.Vector(toward)
            if d.Length < 1e-12:
                return zero, zero
            d.normalize()
            return steer(d) * m, zero

        u, v = support.Surface.parameter(point)
        normal = support.normalAt(u, v)
        cross = normal.cross(edge_tangent)
        if cross.Length < 1e-9:
            d = App.Vector(toward)
            if d.Length < 1e-12:
                return zero, zero  # coincident sample points
            d.normalize()
            return d * m, zero
        cross.normalize()
        if cross.dot(toward) < 0:
            cross = cross.negative()

        # the support surface lies opposite `cross` — always sample there
        inward = cross.negative()
        tangent = cross.negative() if reverse else cross
        tangent = steer(tangent, normal)

        first = tangent * m
        second = zero
        if continuity == CONTINUITY[2]:
            # sample the support's cross-boundary section inward and take a
            # one-sided finite-difference second derivative
            h = max(length * 0.01, 1e-3)
            q1 = self._surface_point(support.Surface, point + inward * h)
            q2 = self._surface_point(support.Surface, point + inward * (2 * h))
            k = (point - q1 * 2 + q2).multiply(1.0 / (h * h))
            second = k.multiply(m * m)
        return first, second

    # -- build -------------------------------------------------------------

    def build(self, obj):
        wires1 = curve_wires(resolve_linksub(obj.Curve1))
        wires2 = curve_wires(resolve_linksub(obj.Curve2))
        if len(wires1) > 1 or len(wires2) > 1:
            self.report(obj, GenSurfError(
                "several-curves", "more than one curve is picked on a side: "
                "the first one is used",
                [f"Curve{k}" for k, wires in enumerate((wires1, wires2), 1)
                 if len(wires) > 1], severity=WARNING))
        w1, w2 = wires1[0], wires2[0]

        sup1 = resolve_linksub(obj.Support1, expect="Face") \
            if obj.Support1 else None
        sup2 = resolve_linksub(obj.Support2, expect="Face") \
            if obj.Support2 else None

        self.finding = ""
        if self.algo_version(obj) >= 3:
            return self._build_as_loft(obj, (w1, w2), (sup1, sup2))

        n = min(max(int(obj.Samples), 5), 200)
        pts1 = self._sample(w1, n, obj.Matching)
        pts2 = self._sample(w2, n, obj.Matching)

        if obj.AutoOrient:
            straight = (pts1[0] - pts2[0]).Length \
                + (pts1[-1] - pts2[-1]).Length
            flipped = (pts1[0] - pts2[-1]).Length + (pts1[-1] - pts2[0]).Length
            if flipped < straight:
                pts2 = list(reversed(pts2))

        tan1 = self._polyline_tangents(pts1)
        tan2 = self._polyline_tangents(pts2)

        # side-edge alignment: continuation of each support's border
        # edge at the four corners, faded over the outer sections
        self.corners = []
        corners = {}
        version = self.algo_version(obj)
        turned = False
        for side, sup, pts, tan in ((1, sup1, pts1, tan1),
                                    (2, sup2, pts2, tan2)):
            for end, idx in (("Start", 0), ("End", n - 1)):
                d = None if sup is None else self._border_continuation(
                    sup, pts[idx], tan[idx], version)
                corner = Corner(side, end, f"Align{end}{side}", pts[idx], d)
                self.corners.append(corner)
                if d is None or not getattr(obj, corner.option):
                    continue
                corners[(side, end)] = d
                if version < 2:
                    now = self._border_continuation(sup, pts[idx], tan[idx])
                    turned |= now is not None and now.dot(d) < 0
        if turned:
            self.report(obj, GenSurfError(
                "blend-corner-turned",
                "a side edge of the blend turns back into its support; "
                "right-click the Blend and choose Upgrade to current "
                "algorithm", [c.option for c in self.corners],
                severity=WARNING))
        zone = max(2, n // 5)

        def border_for(side, i):
            import math as _math
            if (side, "Start") in corners and i < zone:
                w = 0.5 * (1 + _math.cos(_math.pi * i / zone))
                return (corners[(side, "Start")], w)
            if (side, "End") in corners and i > n - 1 - zone:
                w = 0.5 * (1 + _math.cos(_math.pi * (n - 1 - i) / zone))
                return (corners[(side, "End")], w)
            return None

        sections = []
        for i, (p0, p1, t0, t1) in enumerate(zip(pts1, pts2, tan1, tan2)):
            length = max((p1 - p0).Length, 1e-6)
            v0, a0 = self._end_condition(
                p0, t0, sup1, obj.Continuity1, obj.Tension1,
                length, p1 - p0, obj.ReverseTangent1, border_for(1, i))
            v1_in, a1 = self._end_condition(
                p1, t1, sup2, obj.Continuity2, obj.Tension2,
                length, p0 - p1, obj.ReverseTangent2, border_for(2, i))
            v1 = v1_in.negative()  # P'(1) points out of the blend, into side 2

            # quintic Hermite -> Bezier poles
            poles = [
                p0,
                p0 + v0 * 0.2,
                p0 + v0 * 0.4 + a0 * 0.05,
                p1 - v1 * 0.4 + a1 * 0.05,
                p1 - v1 * 0.2,
                p1,
            ]
            bez = Part.BezierCurve()
            bez.setPoles(poles)
            sections.append(bez)

        if any((a - b).Length < 1e-7 for a, b in zip(pts1, pts2)):
            # the curves meet: a section is a point, which makeLoft refuses
            return skinning.skin_curves(
                [bez.toBSpline() for bez in sections])[0].toShape()
        sections = [Part.Wire([bez.toShape()]) for bez in sections]
        try:
            surface = Part.makeLoft(sections, False, False)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("blend loft failed: {}", err))
        if surface.isNull() or not surface.Faces:
            raise GSFeatureError("blend produced no surface")
        return surface


    def _build_as_loft(self, obj, wires, supports):
        """Algorithm versions 3 and up."""
        matched = loft_sections.match(loft_sections.prepare(
            wires, {}, [], obj.AutoOrient), obj.Matching)
        ends, alone = {}, []
        for i, support in enumerate(supports):
            side = i + 1
            order = CONTINUITY.index(getattr(obj, f"Continuity{side}"))
            if order and support is None:
                alone.append(str(side))
            if order and support is not None:
                ends[i] = loft_engine.End(
                    support, order, f"Support{side}",
                    [k for k, end in enumerate(("Start", "End"))
                     if getattr(obj, f"Align{end}{side}")], True,
                    max(getattr(obj, f"Tension{side}"), 0.05),
                    getattr(obj, f"ReverseTangent{side}"),
                    self.algo_version(obj) >= 4)
        try:
            if not ends:
                self.corners = [Corner(side, end, f"Align{end}{side}",
                                       None, None)
                                for side in (1, 2) for end in _ENDS]
                self.finding = _only_meets(alone)
                return loft_sections.skin_matched(matched, True)
            loft = loft_engine.Loft(
                matched, [], {}, ends, None, False,
                min(max(int(obj.Samples), 8), 100), names=("curve 1",
                                                           "curve 2"))
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("blend failed: {}", err))
        borders = loft.runs[0].borders
        self.corners = [
            Corner(i + 1, end, f"Align{end}{i + 1}", *(
                App.Vector(*v) for v in borders[i][k]))
            if k in borders.get(i, ()) else
            Corner(i + 1, end, f"Align{end}{i + 1}", None, None)
            for i in (0, 1) for k, end in enumerate(_ENDS)]
        for issue in loft.issues:
            self.report(obj, issue)
        self.finding = joined("\n", filter(
            None, (loft.measured(), _only_meets(alone))))
        return loft.shape()

    def unused(self, obj):
        """Options without effect at the moment; the panel hides them."""
        names = set()
        for side in (1, 2):
            free = not getattr(obj, f"Support{side}")
            if free:
                names.add(f"Continuity{side}")
            if free or self.algo_version(obj) >= 3 and getattr(
                    obj, f"Continuity{side}") == CONTINUITY[0]:
                names |= {f"{name}{side}" for name in (
                    "AlignStart", "AlignEnd", "Tension", "ReverseTangent")}
        return names


def make_blend_surface(doc, name="Blend"):
    return make_feature(doc, BlendSurface, name)


register(BlendSurface, make_blend_surface)
