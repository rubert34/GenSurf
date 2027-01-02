"""Loft — a surface through ordered section curves, optionally following
rails, with optional supports on all sides.

Without rails or supports the surface goes exactly through the sections
(loft_sections), or is ruled between them. With any of those it is built by
loft_engine: any number of rails, a support with Tangent or Curvature on
each rail along the border and on the first and last section, and an
optional spine that decides which points of the rails belong together.

Rails must touch every section, which may be picked in either direction
along them. Matching chooses how the points of the sections correspond (see
loft_sections.MATCHING).

Lofts made by earlier versions keep their geometry until upgraded:

  1. sections as FreeCAD's own loft joins them; with rails, intermediate
     stations, each moved (one rail) or moved, turned and scaled (two) onto
     the rails;
  2. each closed section gets a seam point (picked, or matched to the
     previous section) and every section a direction, with warnings when
     consecutive sections run in opposite directions or turn more than
     TwistLimit;
  3. Matching holds everywhere;
  4. the rail curves themselves are followed, not points sampled along
     them, with as many stations as that takes, in one light surface;
  5. without the control points that the shape does not need;
  6. one construction for rails and supports, as above. Until then
     supports were met approximately, along rails often not at all, and
     there could be no more than two rails, and no supports on the
     sections together with rails. The side edges could not continue the
     borders of the supports (AlignSides) either.
"""

import FreeCAD as App
import Part

from ..words import Words, joined
from . import loft_engine, loft_rails, loft_sections, skinning
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   resolve_linksublist, make_feature, curve_wires,
                   KERNEL_ERRORS)
from .matching_points import MatchingPoints
from .picks import shape_of
from .registry import register

_MAX_STATIONS = 64
_MAX_SAMPLES = 200
_RAIL_TOL = 1e-3   # stations and samples are added until the surface is
#                    this close to the rails and sections
_LIGHT_TOL = 1e-4  # the most taking out control points may change it
_RAIL_WARN = 1e-2  # a larger gap left at _MAX_STATIONS is reported


class Loft(GSFeature):
    TYPE_ID = "GenSurf::Loft"
    ALGO_VERSION = 7  # 2: seam points, directions, exact skin;
    #                   3: Matching; 4: rails followed on the curve itself;
    #                   5: no more control points than needed;
    #                   6: one construction for rails and supports;
    #                   7: of two sections, one without a support is free
    CUSTOM_PANEL = "loft"
    REQUIRED_LINKS = ("Sections",)
    INPUT_SLOTS = (
        ("Sections", "Sections, in order",
         ("Edge", "Wire"), False, True),
        ("Rails", "Rails (optional)",
         ("Edge", "Wire"), True, True),
    )
    ADVANCED = ("TwistLimit", "AutoOrient", "Samples", "Stations")
    LABELS = {"TwistLimit": "Warn of twist above",
              "AutoOrient": "Match directions",
              "Samples": "Points on each section",
              "Stations": "Sections in between"}
    ENUMS = {
        "Matching": loft_sections.MATCHING,
    }
    ROWS = {"Sections": ("SectionContinuities", "SectionDirections"),
            "Rails": ("RailContinuities",),
            "SectionSupports": ("SectionSupportRows",),
            "RailSupports": ("RailSupportRows",),
            "SeamPoints": ("SeamPointRows",)}
    NUMBERED = {"Sections": (
                    ("SectionSupportRows", 0, ("SectionSupports",)),
                    ("SeamPointRows", 0, ("SeamPoints",))),
                "Rails": (("RailSupportRows", 0, ("RailSupports",)),)}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Sections", "Loft",
         "Ordered section curves", None),
        ("App::PropertyLinkSubList", "Rails", "Loft",
         "Rail curves the surface must follow", None),
        ("App::PropertyLinkSub", "Spine", "Loft",
         "Curve along the loft: the planes across it decide which points "
         "of the rails belong together (default: from section to "
         "section)", None),
        ("App::PropertyLinkSubList", "RailSupports", "Loft",
         "Support surfaces for rails (see RailSupportRows)", None),
        ("App::PropertyIntegerList", "RailSupportRows", "Loft",
         "Rail index for each RailSupports entry", None),
        ("App::PropertyIntegerList", "RailContinuities", "Loft",
         "Per-rail continuity: 0 = G0 Position, 1 = G1 Tangent, "
         "2 = G2 Curvature", None),
        ("App::PropertyLinkSubList", "SectionSupports", "Loft",
         "Support surfaces for sections (see SectionSupportRows)", None),
        ("App::PropertyIntegerList", "SectionSupportRows", "Loft",
         "Section index for each SectionSupports entry", None),
        ("App::PropertyIntegerList", "SectionContinuities", "Loft",
         "Per-section continuity: 0 = G0 Position, 1 = G1 Tangent, "
         "2 = G2 Curvature "
         "(only the first and last sections take effect)", None),
        ("App::PropertyBool", "AlignSides", "Loft",
         "Where no rail runs along a side, its edge continues the borders "
         "of the supports of the first and last section, in their "
         "direction, and with Curvature in their bend too; off: it goes "
         "straight for the other section", True),
        ("App::PropertyLinkSubList", "SeamPoints", "Loft",
         "Seam points of closed sections, vertices or points (see "
         "SeamPointRows); other closed sections are matched "
         "automatically", None),
        ("App::PropertyIntegerList", "SeamPointRows", "Loft",
         "Section index for each SeamPoints entry", None),
        ("App::PropertyIntegerList", "SectionDirections", "Loft",
         "Per-section direction: 0 = as aligned automatically (or as "
         "drawn when AutoOrient is off), 1 = reversed", None),
        ("App::PropertyAngle", "TwistLimit", "Loft",
         "Say so when the surface turns around the loft by more than this "
         "angle from one section to the next; 0: never", 45.0),
        ("App::PropertyEnumeration", "Matching", "Loft",
         "How points on consecutive sections pair up: by length, by "
         "parameter, or segment by segment between vertices, tangent "
         "breaks, or tangent & curvature breaks (those need the same "
         "number of segments on every section)", None),
        ("App::PropertyLinkSubList", "MatchingPoints", "Loft",
         "Vertices or points on the sections that belong together: the "
         "surface runs from one to the next. Each belongs to the section it "
         "lies on", None),
        ("App::PropertyBool", "Ruled", "Loft",
         "Straight lines from each section to the next", False),
        ("App::PropertyBool", "AutoOrient", "Loft",
         "Each section starts and runs as the one before it does. Off: as it "
         "was drawn", True),
        ("App::PropertyInteger", "Samples", "Loft",
         "With rails or supports: how many points of each section the "
         "surface is fitted to. More follow a detailed section more closely, "
         "and take longer. With rails more are taken by themselves where a "
         "section needs them", 24),
        ("App::PropertyInteger", "Stations", "Loft",
         "With rails or supports: how many sections are worked out between "
         "one that was picked and the next. More follow a winding rail more "
         "closely. More are added by themselves where the surface would "
         "leave a rail", 8),
    )

    def unused(self, obj):
        """Options without effect at the moment; the panel hides them."""
        rows = list(obj.SectionSupportRows or [])
        conts = list(obj.SectionContinuities or [])
        ends = {0, len(self._entries_flat(obj.Sections)) - 1}
        if any(row in ends and row < len(conts) and conts[row]
               for row in rows):
            return set()
        fitted = obj.Rails or self.algo_version(obj) < 3
        return {"AlignSides"} if fitted else {
            "AlignSides", "Samples", "Stations"}

    @staticmethod
    def _without_support(obj):
        """In words, the rows that are Position for want of a support."""
        rows = [f"{what} {k + 1}" for what, conts, supported in (
                    ("section", obj.SectionContinuities,
                     obj.SectionSupportRows),
                    ("rail", obj.RailContinuities, obj.RailSupportRows))
                for k, cont in enumerate(conts or [])
                if cont and k not in (supported or [])]
        return Words("Position, without a support: {}.", joined(', ', rows)) \
            if rows else ""

    # -- shared sampling helpers ------------------------------------------

    @staticmethod
    def _entries_flat(links):
        out = []
        for linked, subs in (links or []):
            for sub in (subs if subs else ("",)):
                out.append((linked, sub))
        return out

    def _as_wires(self, obj, shapes, prop):
        wires = []
        for shape in shapes:
            ws = curve_wires(shape)
            if len(ws) > 1:
                self.report(obj, GenSurfError(
                    "several-curves", Words(
                        "pick {} consists of {} separate curves: the first "
                        "one is used",
                        len(wires) + 1, len(ws)),
                    [prop], severity=WARNING))
            wires.append(ws[0])
        return wires

    @staticmethod
    def _sample(wire, n, matching):
        if matching == loft_sections.BY_PARAMETER and len(wire.Edges) == 1:
            edge = wire.Edges[0]
            f, l = edge.FirstParameter, edge.LastParameter
            return [edge.valueAt(f + (l - f) * i / (n - 1))
                    for i in range(n)]
        return wire.discretize(Number=n)

    @staticmethod
    def _orient(sampled):
        """Sequentially flip each sampled section to match the previous."""
        out = [sampled[0]]
        for pts in sampled[1:]:
            prev = out[-1]
            straight = (prev[0] - pts[0]).Length + (prev[-1] - pts[-1]).Length
            flipped = (prev[0] - pts[-1]).Length + (prev[-1] - pts[0]).Length
            out.append(list(reversed(pts)) if flipped < straight else pts)
        return out

    # -- guided skinning ---------------------------------------------------

    @staticmethod
    def _similarity(a1, a2, b1, b2):
        """Transform mapping segment (a1,a2) onto (b1,b2):
        returns point-mapper. Falls back to translation when degenerate."""
        v0, v1 = a2 - a1, b2 - b1
        if v0.Length < 1e-9 or v1.Length < 1e-9:
            t = b1 - a1
            return lambda p: p + t
        scale = v1.Length / v0.Length
        axis = v0.cross(v1)
        if axis.Length < 1e-12:
            rot = App.Rotation()
            if v0.dot(v1) < 0:  # opposite: rotate 180 about any normal
                normal = v0.cross(App.Vector(0, 0, 1))
                if normal.Length < 1e-9:
                    normal = v0.cross(App.Vector(0, 1, 0))
                rot = App.Rotation(normal, 180)
        else:
            import math
            ang = math.degrees(v0.getAngle(v1))
            rot = App.Rotation(axis, ang)
        return lambda p: b1 + rot.multVec(p - a1) * scale

    @staticmethod
    def _row_support(entries, rows, conts, k, what):
        """(face, continuity) for row k of a (supports, rows, conts)
        triple; (None, 0) for Position, and without a support."""
        cont = conts[k] if k < len(conts) else 0
        if cont <= 0:
            return None, 0
        flat = []
        for linked, subs in (entries or []):
            for sub in (subs if subs else ("",)):
                flat.append((linked, sub))
        for (linked, sub), row in zip(flat, rows or []):
            if row == k:
                shape = shape_of(linked, sub)
                if shape.ShapeType != "Face":
                    faces = shape.Faces
                    if len(faces) != 1:
                        raise GSFeatureError(
                            Words(
                                "{} {} support must be a single face",
                                what, k + 1))
                    shape = faces[0]
                return shape, cont
        return None, 0

    @classmethod
    def _rail_support_of(cls, obj, k):
        """(face, continuity) for rail row k, or (None, 0)."""
        return cls._row_support(
            obj.RailSupports, obj.RailSupportRows,
            list(obj.RailContinuities or []), k, "rail")

    @staticmethod
    def _rail_cross(support, point, rail_dir):
        """Support cross-boundary direction at a rail point, oriented
        away from the support's interior."""
        surf = support.Surface
        u, v = surf.parameter(point)
        normal = support.normalAt(u, v)
        cross = normal.cross(rail_dir)
        if cross.Length < 1e-9:
            return None
        cross.normalize()
        eps = 0.5
        if support.distToShape(Part.Vertex(point + cross * eps))[0] \
                < eps * 0.5:
            cross = cross.negative()
        return cross

    def _guided_loft(self, obj, section_pts, section_wires, rail_wires,
                     fine_pts=None):
        """fine_pts: denser points of the sections. The stations are
        chosen with the few points of section_pts, which is much faster,
        and the surface is then built with these."""
        current = self.algo_version(obj) >= 4
        rails = loft_rails.place(rail_wires, section_wires,
                                 sampled_first=not current)
        g_supports = [self._rail_support_of(obj, k)
                      for k in range(len(rail_wires))]
        least = min(max(int(obj.Stations), 1), _MAX_STATIONS)
        counts = [least] * (len(section_pts) - 1)

        if not current or obj.Ruled or any(c for _face, c in g_supports):
            wires = [self._station_wire(base, anchors, g_supports)
                     for base, anchors in
                     self._stations(section_pts, rails, counts)]
            return Part.makeLoft(wires, False, obj.Ruled)

        gaps = [None] * len(counts)
        while True:
            rows = [base for base, _anchors in
                    self._stations(section_pts, rails, counts)]
            surface, along = skinning.skin(rows)
            first = 0
            for i, k in enumerate(counts):
                if gaps[i] is None:
                    gaps[i] = self._rail_gap(
                        surface, along[first], along[first + k + 1],
                        rails, i, k)
                first += k + 1
            loose = [i for i, (gap, _row) in enumerate(gaps)
                     if gap > _RAIL_TOL and counts[i] < _MAX_STATIONS]
            if not loose:
                break
            for i in loose:
                counts[i] = min(counts[i] * 2, _MAX_STATIONS)
                gaps[i] = None
        gap, row = max(gaps)
        if gap > _RAIL_WARN:
            i = gaps.index((gap, row))
            self.report(obj, GenSurfError(
                "rail-deviation",
                Words(
                    "the surface leaves rail {} by up to {:.3f} mm between "
                    "sections {} and {} (it rounds a corner in a rail); a "
                    "section added there would hold it closer",
                    row, gap, i + 1,
                    i + 2), ["Rails", "Sections"], severity=WARNING))
        if fine_pts:
            surface, _along = skinning.skin(
                [base for base, _anchors in
                 self._stations(fine_pts, rails, counts)])
        if self.algo_version(obj) >= 5:
            surface = skinning.lighten(surface, _LIGHT_TOL)
        return surface.toShape()

    @staticmethod
    def _rail_gap(surface, v0, v1, rails, i, k):
        """(largest gap, rail number) between the surface and the rails
        on span i (V from v0 to v1), midway between its k stations."""
        u0, u1, _v0, _v1 = surface.bounds()
        part = surface.copy()
        part.segment(u0, u1, v0, v1)
        face = part.toShape()
        worst = (0.0, 1)
        for r, (rail, hits) in enumerate(rails):
            f0, f1 = hits[i][0], hits[i + 1][0]
            for j in range(k + 1):
                f = f0 + (f1 - f0) * (j + 0.5) / (k + 1)
                gap = face.distToShape(Part.Vertex(rail.point(f)))[0]
                worst = max(worst, (gap, r + 1))
        return worst

    def _stations(self, section_pts, rails, counts):
        """[(points, anchors)] of every station: the sections and, on
        span i, counts[i] stations between them; anchors are (rail
        index, point on the rail, rail direction)."""
        out = []
        for i, k in enumerate(counts):
            p_a, p_b = section_pts[i], section_pts[i + 1]
            # w = 0 .. 1 across the span; skip w=0 after the first span
            # so shared sections appear exactly once
            for j in range(0 if i == 0 else 1, k + 2):
                w = j / (k + 1)
                base = [pa * (1 - w) + pb * w for pa, pb in zip(p_a, p_b)]
                anchors = []
                on_blend = []  # where the straight blend has that point
                for r, (rail, hits) in enumerate(rails):
                    (f0, p0), (f1, p1) = hits[i], hits[i + 1]
                    f = f0 * (1 - w) + f1 * w
                    on_blend.append(p0 * (1 - w) + p1 * w)
                    anchors.append((r, rail.point(f), rail.direction(f)))
                if len(rails) == 1:
                    shift = anchors[0][1] - on_blend[0]
                    base = [p + shift for p in base]
                else:
                    mapper = self._similarity(
                        on_blend[0], on_blend[1],
                        anchors[0][1], anchors[1][1])
                    base = [mapper(p) for p in base]
                out.append((base, anchors))
        return out

    def _station_wire(self, base, anchors, g_supports):
        """Station curve; ends gain support tangency/curvature when the
        matching rail carries a support.

        A constrained end needs room to curve: interpolation samples
        inside the constraint's influence zone are dropped, and the
        tangent magnitude (Scale=False) spans that zone.
        """
        from .extend_first import _osculating_continue

        total = sum((b - a).Length for a, b in zip(base, base[1:]))
        influence = total * 0.30

        conditions = []  # (at_start, tangent_vec, phantom_or_None)
        for k, gp, gdir in anchors:
            sup, cont = g_supports[k] if k < len(g_supports) else (None, 0)
            if sup is None:
                continue
            cross = self._rail_cross(sup, gp, gdir)
            if cross is None:
                continue
            at_start = (base[0] - gp).Length <= (base[-1] - gp).Length
            phantom = None
            if cont >= 2:
                surf = sup.Surface
                h = max(influence * 0.1, 1e-3)

                def spt(p):
                    u, v = surf.parameter(p)
                    return surf.value(u, v)
                q1 = spt(gp - cross * h)
                q2 = spt(gp - cross * (2 * h))
                phantom = _osculating_continue(
                    [q2, q1, gp], influence * 0.25)
            conditions.append((at_start, cross * influence, phantom))

        if not conditions:
            bs = Part.BSplineCurve()
            bs.interpolate(base)
            return Part.Wire([bs.toShape()])

        # clear the influence zones (keep the endpoints themselves)
        start_c = next((c for c in conditions if c[0]), None)
        end_c = next((c for c in conditions if not c[0]), None)

        acc = [0.0]
        for a, b in zip(base, base[1:]):
            acc.append(acc[-1] + (b - a).Length)

        kept = []
        for i, p in enumerate(base):
            a = acc[i]
            if start_c and 0 < a < influence and i != len(base) - 1:
                continue
            if end_c and 0 < (total - a) < influence and i != 0:
                continue
            kept.append(p)
        if len(kept) < 4:  # keep it interpolable
            kept = [base[0], base[len(base) // 2], base[-1]]

        pts = list(kept)
        tangents = [App.Vector(0, 0, 0)] * len(pts)
        flags = [False] * len(pts)
        if start_c:
            tangents[0], flags[0] = start_c[1], True
            if start_c[2] is not None:
                pts.insert(1, start_c[2])
                tangents.insert(1, App.Vector(0, 0, 0))
                flags.insert(1, False)
        if end_c:
            tangents[-1], flags[-1] = end_c[1].negative(), True
            if end_c[2] is not None:
                pts.insert(len(pts) - 1, end_c[2])
                tangents.insert(len(tangents) - 1, App.Vector(0, 0, 0))
                flags.insert(len(flags) - 1, False)

        bs = Part.BSplineCurve()
        bs.interpolate(Points=pts, Tangents=tangents, TangentFlags=flags,
                       Scale=False)
        return Part.Wire([bs.toShape()])

    # -- end-continuity constrained loft -----------------------------------

    @staticmethod
    def _end_condition(support, point, section_tangent, away_hint, m,
                       order):
        """(tangent_vector, phantom_point_or_None) at one extreme
        section: the cross-boundary direction of the support (scaled to
        m), and for Curvature an extra point on the support's osculating
        continuation to shape the initial curvature."""
        from .extend_first import _osculating_continue

        surf = support.Surface
        u, v = surf.parameter(point)
        normal = support.normalAt(u, v)
        cross = normal.cross(section_tangent)
        if cross.Length < 1e-9:
            return None, None
        cross.normalize()
        eps = max(m * 0.05, 0.05)
        probe = point + cross * eps
        if support.distToShape(Part.Vertex(probe))[0] < eps * 0.5:
            cross = cross.negative()
        # prefer leaving toward the rest of the surface when possible
        if away_hint is not None and cross.dot(away_hint) < 0 \
                and abs(cross.dot(away_hint)) > 0.5 * away_hint.Length:
            pass  # keep support-side logic authoritative

        phantom = None
        if order == 2:
            q1p = surf.parameter(point - cross * eps)
            q1 = surf.value(*q1p)
            q2p = surf.parameter(point - cross * (2 * eps))
            q2 = surf.value(*q2p)
            phantom = _osculating_continue([q2, q1, point], m * 0.08)
        return cross * m, phantom

    def _constrained_loft(self, obj, sampled, sup_first, c_first,
                          sup_last, c_last):
        n_sec = len(sampled)
        nu = len(sampled[0])

        def section_tangent(pts, u):
            a = pts[max(u - 1, 0)]
            b = pts[min(u + 1, nu - 1)]
            t = b - a
            if t.Length < 1e-12:
                t = App.Vector(1, 0, 0)
            t.normalize()
            return t

        longitudinals = []
        for u in range(nu):
            pts = [sampled[i][u] for i in range(n_sec)]
            params = [0.0]
            for a, b in zip(pts, pts[1:]):
                params.append(params[-1] + max((b - a).Length, 1e-9))
            total = params[-1]
            params = [p / total for p in params]

            tangents = [App.Vector(0, 0, 0)] * len(pts)
            flags = [False] * len(pts)
            extra_pts, extra_params = [], []

            if sup_first is not None and c_first > 0:
                m = max((pts[1] - pts[0]).Length, 1e-6)
                t0 = section_tangent(sampled[0], u)
                vec, phantom = self._end_condition(
                    sup_first, pts[0], t0, pts[1] - pts[0], m, c_first)
                if vec is not None:
                    tangents[0], flags[0] = vec, True
                    if phantom is not None:
                        extra_pts.append((1, phantom))
                        extra_params.append(0.08 * params[1])
            if sup_last is not None and c_last > 0:
                m = max((pts[-1] - pts[-2]).Length, 1e-6)
                t1 = section_tangent(sampled[-1], u)
                vec, phantom = self._end_condition(
                    sup_last, pts[-1], t1, pts[-2] - pts[-1], m, c_last)
                if vec is not None:
                    # curve runs toward the last point: exit derivative
                    tangents[-1], flags[-1] = vec.negative(), True
                    if phantom is not None:
                        extra_pts.append((len(pts) - 1, phantom))
                        extra_params.append(
                            1.0 - 0.08 * (1.0 - params[-2]))

            # merge phantoms by PARAMETER: sequential index-based inserts
            # desynchronize when both extremes carry a phantom (the
            # second index was computed against the un-grown list)
            entries = list(zip(params, pts, tangents, flags))
            entries += [(par, p, App.Vector(0, 0, 0), False)
                        for (_idx, p), par in zip(extra_pts, extra_params)]
            entries.sort(key=lambda z: z[0])
            all_params = [z[0] for z in entries]
            all_pts = [z[1] for z in entries]
            all_tans = [z[2] for z in entries]
            all_flags = [z[3] for z in entries]

            bs = Part.BSplineCurve()
            bs.interpolate(Points=all_pts, Parameters=all_params,
                           Tangents=all_tans, TangentFlags=all_flags)
            longitudinals.append((bs, all_params[0], all_params[-1]))

        # stations: evaluate every longitudinal at a shared t grid
        k = min(max(int(obj.Stations), 2), 64)
        n_st = (n_sec - 1) * (k + 1) + 1
        stations = []
        for s in range(n_st):
            t = s / (n_st - 1)
            row = []
            for bs, t0, t1 in longitudinals:
                row.append(bs.value(t0 + t * (t1 - t0)))
            st = Part.BSplineCurve()
            st.interpolate(row)
            stations.append(Part.Wire([st.toShape()]))
        return Part.makeLoft(stations, False, False)

    # -- build -------------------------------------------------------------

    measured = ""   # how close the last surface came, for the panel

    def build(self, obj):
        self.measured = self._without_support(obj)
        sections = resolve_linksublist(obj.Sections)
        if len(sections) < 2:
            raise GSFeatureError("pick at least two section curves")
        wires = self._as_wires(obj, sections, "Sections")

        rails_raw = resolve_linksublist(obj.Rails) if obj.Rails else []
        current = self.algo_version(obj) >= 6
        if not current and any(obj.RailContinuities or []):
            self.report(obj, GenSurfError(
                "loft-upgrade-for-supports",
                "supports along rails need the current Loft algorithm; the "
                "surface may miss its rails and sections. Right-click the "
                "Loft and choose Upgrade to current algorithm",
                ["RailSupports"], severity=WARNING))
        if len(rails_raw) > 2 and not current:
            raise GSFeatureError(
                "up to two rails are supported for now")
        rail_wires = self._as_wires(obj, rails_raw, "Rails") \
            if rails_raw else []

        # end-continuity constraints apply to the first and last sections
        sec_conts = list(obj.SectionContinuities or [])
        n_rows = len(self._entries_flat(obj.Sections))
        for mid in range(1, max(n_rows - 1, 1)):
            if mid < len(sec_conts) and sec_conts[mid] > 0:
                self.report(obj, GenSurfError(
                    "support-in-between", Words(
                        "the support of section {} has no effect: only the "
                        "first and the last section can have one",
                        mid + 1), ["SectionSupports"], severity=WARNING))
        sup_first, c_first = self._row_support(
            obj.SectionSupports, obj.SectionSupportRows, sec_conts,
            0, "section")
        sup_last, c_last = self._row_support(
            obj.SectionSupports, obj.SectionSupportRows, sec_conts,
            n_rows - 1, "section") if n_rows > 1 else (None, 0)
        constrained = (c_first > 0) or (c_last > 0)
        if constrained and rail_wires and not current:
            raise GSFeatureError(
                "support continuity combined with rails is not "
                "supported yet — use one or the other")

        if obj.Matching not in (loft_sections.BY_LENGTH,
                                loft_sections.BY_PARAMETER) and \
                self.algo_version(obj) < 3:
            self.report(obj, GenSurfError(
                "loft-upgrade-for-matching",
                Words(
                    "Matching \"{}\" needs the current Loft algorithm (until "
                    "then the sections are matched by length); right-click "
                    "the Loft and choose Upgrade to current algorithm",
                    obj.Matching), ["Matching"], severity=WARNING))
        if obj.MatchingPoints and not current:
            self.report(obj, GenSurfError(
                "loft-upgrade-for-matching",
                "matching points need the current Loft algorithm; "
                "right-click the Loft and choose Upgrade to current "
                "algorithm", ["MatchingPoints"], severity=WARNING))
        if self.algo_version(obj) >= 2:
            return self._build_prepared(obj, wires, rail_wires, constrained,
                                        sup_first, c_first, sup_last, c_last)
        if obj.SeamPoints or any(obj.SectionDirections or []):
            self.report(obj, GenSurfError(
                "loft-upgrade-for-seams",
                "seam points and reversed sections need the current Loft "
                "algorithm; right-click the Loft and choose Upgrade to "
                "current algorithm", ["SeamPoints", "SectionDirections"],
                severity=WARNING))

        if constrained:
            n = min(max(int(obj.Samples), 8), _MAX_SAMPLES)
            sampled = [self._sample(w, n, obj.Matching) for w in wires]
            if obj.AutoOrient:
                sampled = self._orient(sampled)
            try:
                return self._constrained_loft(
                    obj, sampled, sup_first, c_first, sup_last, c_last)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(Words("constrained loft failed: {}", err))

        if not rail_wires:
            loft_wires = wires
            if obj.AutoOrient:
                n = min(max(int(obj.Samples), 8), _MAX_SAMPLES)
                sampled = self._orient(
                    [self._sample(w, n, obj.Matching) for w in wires])
                # rebuild only the wires that need flipping
                loft_wires = []
                for w, pts in zip(wires, sampled):
                    if (w.Vertexes[0].Point - pts[0]).Length > 1e-9 \
                            and len(w.Vertexes) > 1:
                        rev = w.copy()
                        rev.reverse()
                        loft_wires.append(rev)
                    else:
                        loft_wires.append(w)
            try:
                return Part.makeLoft(loft_wires, False, obj.Ruled)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(Words("loft failed: {}", err))

        n = min(max(int(obj.Samples), 8), _MAX_SAMPLES)
        sampled = [self._sample(w, n, obj.Matching) for w in wires]
        if obj.AutoOrient:
            sampled = self._orient(sampled)
        try:
            return self._guided_loft(obj, sampled, wires, rail_wires)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("loft along rails failed: {}", err))


    # -- algorithm version 2 -----------------------------------------------

    @staticmethod
    def _seam_points(obj):
        """{section row: point} from SeamPoints / SeamPointRows."""
        seams = {}
        flat = Loft._entries_flat(obj.SeamPoints)
        for (linked, sub), row in zip(flat, obj.SeamPointRows or []):
            shape = shape_of(linked, sub)
            if len(shape.Vertexes) != 1:
                raise GenSurfError(
                    "seam-not-a-point",
                    Words(
                        "the seam point of section {} must be a corner or a "
                        "point",
                        row + 1), ["SeamPoints"])
            seams[row] = shape.Vertexes[0].Point
        return seams

    @staticmethod
    def _matching_picks(obj):
        """[(name, point)]"""
        out = []
        for linked, sub in Loft._entries_flat(obj.MatchingPoints):
            shape = shape_of(linked, sub)
            name = f"{linked.Label}.{sub}" if sub else linked.Label
            if len(shape.Vertexes) != 1 or shape.Edges:
                raise GenSurfError(
                    "matching-point-off",
                    Words(
                        "{} is not a corner or a point",
                        name), ["MatchingPoints"])
            out.append((name, shape.Vertexes[0].Point))
        return out

    def _build_prepared(self, obj, wires, rail_wires, constrained,
                        sup_first, c_first, sup_last, c_last):
        seams, chosen = self._seam_points(obj), None
        if obj.MatchingPoints and self.algo_version(obj) >= 6:
            chosen = MatchingPoints(self._matching_picks(obj), wires)
            seams = chosen.seams(wires, seams)
            for issue in chosen.issues:
                self.report(obj, issue)
        sections = loft_sections.prepare(
            wires, seams, list(obj.SectionDirections or []),
            obj.AutoOrient)
        limit = float(getattr(obj.TwistLimit, "Value", obj.TwistLimit))
        if chosen and chosen.count:
            limit = 0.0   # the turn was asked for
        for issue in loft_sections.check(sections, limit):
            self.report(obj, issue)

        n = min(max(int(obj.Samples), 8), _MAX_SAMPLES)
        if self.algo_version(obj) >= 3:
            matched = loft_sections.match(sections, obj.Matching)
            marks = chosen.sets(sections) if chosen else []
            if self.algo_version(obj) >= 6 and (
                    constrained or rail_wires or marks):
                return self._build_on_rails(
                    obj, matched, rail_wires, marks, {
                        end: support for end, support in (
                            (0, (sup_first, c_first)),
                            (1, (sup_last, c_last))) if support[1]})
            try:
                if not constrained and not rail_wires:
                    return loft_sections.skin_matched(matched, obj.Ruled)
                sampled = [loft_sections.sample_matched(matched, i, n)
                           for i in range(len(matched.sections))]
                if constrained:
                    return self._constrained_loft(
                        obj, sampled, sup_first, c_first, sup_last, c_last)
                fine = None
                if self.algo_version(obj) >= 4:
                    m = loft_sections.enough_samples(
                        matched, n, _RAIL_TOL, _MAX_SAMPLES)
                    if m > n:
                        fine = [loft_sections.sample_matched(matched, i, m)
                                for i in range(len(matched.sections))]
                return self._guided_loft(
                    obj, sampled, [s.wire() for s in matched.sections],
                    rail_wires, fine)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(Words("loft failed: {}", err))

        by_parameter = obj.Matching == loft_sections.BY_PARAMETER
        try:
            if constrained:
                sampled = [s.samples(n, by_parameter) for s in sections]
                return self._constrained_loft(
                    obj, sampled, sup_first, c_first, sup_last, c_last)
            if not rail_wires:
                return loft_sections.skin(sections, obj.Ruled)
            sampled = [s.samples(n, by_parameter) for s in sections]
            return self._guided_loft(
                obj, sampled, [s.wire() for s in sections], rail_wires)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("loft failed: {}", err))


    def _build_on_rails(self, obj, matched, rail_wires, marks,
                        end_supports):
        """Algorithm versions 6 and up: see loft_engine."""
        section_wires = [s.wire() for s in matched.sections]
        rails = []
        for k, wire in enumerate(rail_wires):
            rail = loft_rails.CurveRail(wire)
            points = [p for _f, p in rail.hits(section_wires, k + 1)]
            rails.append((loft_sections.split_at_breaks(
                rail.path, loft_sections.AT_TANGENT)[0], points))
        ends = {end: loft_engine.End(
                    face, order, "SectionSupports",
                    (0, 1) if obj.AlignSides else (),
                    freely=self.algo_version(obj) >= 7)
                for end, (face, order) in end_supports.items()}
        supports = {k: self._rail_support_of(obj, k)
                    for k in range(len(rails))}
        spine = None
        if obj.Spine:
            wire, = self._as_wires(
                obj, resolve_linksublist([obj.Spine]), "Spine")
            spine = loft_sections.Section.from_wire(wire)
        try:
            loft = loft_engine.Loft(
                matched, rails,
                {k: s for k, s in supports.items() if s[1]}, ends,
                spine, obj.Ruled, min(max(int(obj.Samples), 8), 100),
                min(max(int(obj.Stations), 1), _MAX_STATIONS), marks=marks)
            for issue in loft.issues:
                self.report(obj, issue)
            self.measured = joined("\n", filter(None, (
                loft.measured(), self.measured)))
            return loft.shape()
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("loft failed: {}", err))


def make_loft(doc, name="Loft"):
    return make_feature(doc, Loft, name)


register(Loft, make_loft)
