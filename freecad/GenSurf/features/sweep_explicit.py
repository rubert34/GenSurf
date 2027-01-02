"""Sweep Curve — a profile curve swept along a rail (the curve-profile
sweep; the unified Sweep operator replaces the four sweeps later).

Modes:
  * 1 rail — the profile keeps its orientation relative to the rail
    and turns as little as possible; with a reference surface picked,
    it follows that surface's normal (the rail must lie on it); Angle
    pre-rotates the profile about the rail tangent;
  * 2 rails — the profile follows rail 1 while rail 2 drives its
    stretch and orientation: at every station a similarity transform
    pins the profile's two ends onto the rails, and the sections are
    skinned smoothly (see sweep_engine);
  * Rail + direction — the profile keeps a fixed orientation relative
    to the picked direction; Angle pre-rotates likewise.

Along lines and arcs the kernel's BRepOffsetAPI_MakePipeShell is exact
(corrected-Frenet frame, spine support, binormal mode). Along any other
rail it leaves creases and turns the profile inexactly, so version 3 skins
the moved profile itself (see sweep_engine). The kernel still rounds the
corners of such rails.

Along one rail the angle and the scale of the profile can change (see
changing). The profile then turns about the rail and grows from it, and
such a sweep is always skinned.

Not implemented: limiting the sweep by end elements, smoothing, twist
repair and profile positioning.
"""


import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, ERROR, WARNING,
                   direction_from_link, make_feature,
                   KERNEL_ERRORS)
from .changing import Changeable, Options, checked
from .registry import register
from .loft_sections import Section
from .sweep_common import (paired_stations, rail_wire, rotation_between,
                           stations, tangents, support_faces, beside,
                           face_normal_at)
from .sweep_engine import Rails, SteadyFrame, sweep

_ON_SURFACE = 1e-2  # largest gap between a spine and its surface



def _place(rails, profile):
    """The fraction of the rail the profile stands at: where the rail
    crosses the profile's plane next to it, else the nearest point."""
    path = rails.paths[0]

    def away(f):
        return profile.distToShape(Part.Vertex(path.point_at(f)))[0]
    ends = [v.Point for v in profile.Vertexes]
    chord = ends[-1] - ends[0]
    straight = chord.Length > 1e-9 and all(
        (p - ends[0]).cross(chord).Length < 1e-7 * chord.Length
        for p in profile.discretize(9))
    # a straight profile lies in any number of planes
    plane = None if straight else profile.findPlane()
    found = []
    if plane is not None:
        normal, origin = plane.Axis, plane.Position

        def height(f):
            return (path.point_at(f) - origin).dot(normal)
        n = 200
        hs = [height(i / n) for i in range(n + 1)]
        for i in range(n):
            lo, hi = i / n, (i + 1) / n
            if abs(hs[i]) < 1e-7:
                found.append(lo)
            elif hs[i] * hs[i + 1] < 0:
                for _step in range(50):
                    mid = (lo + hi) / 2.0
                    if height(mid) * hs[i] > 0:
                        lo = mid
                    else:
                        hi = mid
                found.append(lo)
        if abs(hs[n]) < 1e-7:
            found.append(1.0)
    if found:
        return min(found, key=away)
    return rails.nearest(
        path.wire().distToShape(profile)[1][0][0])


def _exact(wire):
    """Lines and arcs only: the kernel sweeps along these exactly."""
    return all(isinstance(e.Curve, (Part.Line, Part.LineSegment, Part.Circle))
               for e in wire.Edges)


CHANGE = Options({"Angle": "Angle", "Scale": "Scale"}, twists=("Angle",))


class SweepExplicit(Changeable, GSFeature):
    TYPE_ID = "GenSurf::SweepExplicit"
    ALGO_VERSION = 3  # 2: smooth, exact sections (see sweep_engine)
    #                   3: the same along one rail
    REQUIRED_LINKS = ("Profile", "Rail1")
    INPUT_SLOTS = (
        ("Profile", "Profile curve or sketch", ("Edge", "Wire"), False),
        ("Rail1", "Rail 1", ("Edge", "Wire"), False),
        ("Rail2", "Rail 2",
         ("Edge", "Wire"), True),
        ("ReferenceSurface", "Surface that the rail lies on (optional)",
         ("Face",), True),
        ("Direction",
         "Direction: straight edge, axis or flat face (else X Y Z below)",
         ("Edge", "Face"), True),
        ("Spine", "Spine (else rail 1)", ("Edge", "Wire"), True),
    ) + CHANGE.slots
    CHANGE = CHANGE
    CHANGES_SINCE = 3
    FIRST = ("Mode",)
    ENUMS = {
        "Mode": ("1 rail", "2 rails",
                 "Rail + direction"),
        "Corners": ("Mitred", "Rounded"),
        **CHANGE.enums,
    }
    SEGMENTED = CHANGE.buttons
    LABELS = {"Mode": "Type", "DirectionVector": "Direction",
              **CHANGE.labels}
    PROPERTIES = CHANGE.into((
        ("App::PropertyEnumeration", "Mode", "Sweep",
         "How the profile is carried along the rail", None),
        ("App::PropertyLinkSub", "Profile", "Sweep",
         "Profile curve", None),
        ("App::PropertyLinkSub", "Rail1", "Sweep",
         "Rail curve", None),
        ("App::PropertyLinkSub", "Rail2", "Sweep",
         "Second rail (2 rails mode)", None),
        ("App::PropertyLinkSub", "ReferenceSurface", "Sweep",
         "Reference surface the sweeping frame follows", None),
        ("App::PropertyLinkSub", "Direction", "Sweep",
         "Direction reference (Rail + direction mode)", None),
        ("App::PropertyVector", "DirectionVector", "Sweep",
         "Explicit direction (no reference picked)",
         App.Vector(0, 0, 1)),
        ("App::PropertyLinkSub", "Spine", "Sweep",
         "Optional spine (defaults to rail 1)", None),
        ("App::PropertyAngle", "Angle", "Sweep",
         "Rotation of the profile about the rail tangent", "0 deg"),
        ("App::PropertyFloat", "Scale", "Sweep",
         "Size of the profile: 1 is as drawn. It grows from the rail", 1.0),
        ("App::PropertyEnumeration", "Corners", "Sweep",
         "How the outside of a corner in the rail is closed (1 rail, "
         "Rail + direction): in a sharp edge, or rounded", None),
    ))


    def required(self, obj):
        return self.REQUIRED_LINKS + (
            ("Rail2",) if obj.Mode == "2 rails" else ()) + self.drawn(obj)

    def unused(self, obj):
        names = {
            "1 rail": {"Rail2", "Direction", "DirectionVector"},
            "2 rails": {"ReferenceSurface", "Direction", "DirectionVector",
                        "Spine", "Corners", "Scale"},
            "Rail + direction": {"Rail2", "ReferenceSurface"}}[obj.Mode]
        if obj.Direction:
            names.add("DirectionVector")
        if self.algo_version(obj) < self.CHANGES_SINCE:
            names.add("Scale")
        out = self.idle(obj, names)
        if obj.Mode == "2 rails":   # a fixed angle only
            out |= set(self.idle(obj, names | {"Angle"})) - {"Angle"}
        return out

    def _tell_gap(self, obj, end, rail):
        gap = rail.distToShape(Part.Vertex(end))[0]
        if gap > 1e-3:
            self.report(obj, GenSurfError(
                "profile-off-rail", Words(
                    "the profile ends {:.3g} mm away from rail curve 2, so "
                    "it is made larger or smaller to reach it",
                    gap),
                ("Profile", "Rail2"), severity=WARNING))

    def _between_rails(self, obj, profile, wires):
        """Version 2: the profile itself, moved, turned and scaled so its
        ends stay on the two rails."""
        rails = Rails(wires)
        path = Section.from_wire(profile)
        if path.closed:
            raise GSFeatureError("the profile is closed — the "
                                 "2 rails mode needs an open one")
        p0 = rails.paths[0].start()
        if (path.end() - p0).Length < (path.start() - p0).Length:
            path = path.reversed()  # its start goes on rail 1
        self._tell_gap(obj, path.end(), wires[1])
        joints = path.breaks()
        curve = path.bspline([0.0] + joints + [1.0])
        start, base = path.start(), path.end() - path.start()
        poles = [p - start for p in curve.getPoles()]

        def section(leg, f):
            p, q = leg.points(f)
            target = q - p
            size = target.Length
            if size < 1e-7:
                if 1e-6 < f < 1.0 - 1e-6:
                    raise GSFeatureError(
                        Words(
                            "the rails touch at {:.0f} % of their length",
                            f * 100))
                moved = [p] * len(poles)
            else:
                rot = rotation_between(base, target)
                scale = size / base.Length
                moved = [p + rot.multVec(v) * scale for v in poles]
            out = curve.copy()
            for i, pole in enumerate(moved):
                out.setPole(i + 1, pole)
            return out
        return sweep(self, obj, rails,
                     lambda leg, fs: [section(leg, f) for f in fs],
                     cuts=joints)

    @staticmethod
    def _scaled(obj, profile, spine):
        """The profile, larger or smaller, where it stands on the rail."""
        if obj.Scale < 1e-9:
            raise GenSurfError("profile-scale", "the scale has to be more "
                               "than zero", ("Scale",))
        rails = Rails([spine])
        profile = profile.copy()
        profile.scale(obj.Scale, rails.paths[0].point_at(
            _place(rails, profile)))
        return profile

    def _along_rail(self, obj, profile, rails, side):
        """Version 3: the profile itself, moved and turned with the rail.
        side(leg, fs): the direction, square to the rail, that the
        profile keeps to; None to turn as little as possible."""
        at = self.along(obj, rails)
        self.finding = self.found()
        checked(at, ("Scale",), lambda leg, f, at_end: at(
            "Scale", leg, f) > (-1e-9 if at_end else 1e-9),
            "the scale is not more than zero")
        turns, grows = at.changing("Angle"), at.changing("Scale")
        path = Section.from_wire(profile)
        joints = path.breaks()
        curve = path.bspline([0.0] + joints + [1.0])
        fixed = side is not None and obj.Mode == "Rail + direction"
        if side is None:
            side = SteadyFrame(rails)

        def refuse(f):
            what, prop = ("direction", "Direction") if fixed else \
                ("normal of the reference surface", "ReferenceSurface")
            raise GenSurfError(
                "rail-along-direction",
                Words(
                    "the rail runs along the {} at {:.0f} % of its length, "
                    "so the profile has no position there",
                    what, f * 100),
                ("Rail1", prop))

        def frames(leg, fs):
            """(rail point, across, side, up) at every position"""
            out = []
            for f, s in zip(fs, side(leg, fs)):
                t = leg.tangent(f)
                if fixed:  # turns about the direction only
                    t = t - s * t.dot(s)
                else:
                    s = s - t * s.dot(t)
                if min(t.Length, s.Length) < 1e-6:
                    refuse(f)
                t.normalize()
                s.normalize()
                out.append((leg.points(f)[0], t, s, t.cross(s)))
            return out

        if fixed:  # it would turn over between two positions
            for leg in rails.legs:
                fs = [leg.start + (leg.end - leg.start) * i / 200
                      for i in range(201)]
                ways = [way[1] for way in frames(leg, fs)]
                for f, a, b in zip(fs, ways, ways[1:]):
                    if a.dot(b) < -0.9:
                        refuse(f)

        f0 = _place(rails, profile)
        home = next(leg for leg in rails.legs if f0 <= leg.end + 1e-12)
        p, t, s, b = frames(home, [f0])[0]
        arms, axis = [q - p for q in curve.getPoles()], home.tangent(f0)

        def turned(angle):
            """The profile, turned about the rail where it stands, in the
            directions of the frame there"""
            turn = App.Rotation(axis, angle)
            return [(q.dot(t), q.dot(s), q.dot(b))
                    for q in map(turn.multVec, arms)]
        fixed_poles = None if turns else turned(
            obj.Angle.getValueAs("deg").Value)

        def sections(leg, fs):
            out = []
            for f, (p, t, s, b) in zip(fs, frames(leg, fs)):
                moved = curve.copy()
                poles = turned(at("Angle", leg, f)) if turns else fixed_poles
                size = at("Scale", leg, f) if grows else 1.0
                for i, (x, y, z) in enumerate(poles):
                    if grows:
                        x, y, z = x * size, y * size, z * size
                    moved.setPole(i + 1, p + t * x + s * y + b * z)
                out.append(moved)
            return out
        return sweep(self, obj, rails, sections, cuts=joints,
                     normal=lambda leg, f: frames(leg, [f])[0][1])

    def _two_rails_morph(self, obj, profile, g1):
        from .sweep_common import loft_sections, STATIONS
        p_pts = stations(g1)
        q_pts = paired_stations(self, obj, p_pts, "Rail2", "rail curve 2")
        prof_pts = [App.Vector(v) for v in profile.discretize(STATIONS)]
        e1, e2 = prof_pts[0], prof_pts[-1]
        # anchor the profile end nearest to rail 1
        if (e1 - p_pts[0]).Length > (e2 - p_pts[0]).Length:
            prof_pts.reverse()
            e1, e2 = e2, e1
        self._tell_gap(obj, e2, rail_wire(obj.Rail2, "rail curve 2"))
        base = e2 - e1
        if base.Length < 1e-9:
            raise GSFeatureError("the profile is closed — the "
                                 "2 rails mode needs an open one")
        sections = []
        for p, q in zip(p_pts, q_pts):
            target = q - p
            if target.Length < 1e-9:
                raise GSFeatureError("the rails touch")
            scale = target.Length / base.Length
            rot = rotation_between(base, target)
            pts = [p + rot.multVec(v - e1) * scale for v in prof_pts]
            bs = Part.BSplineCurve()
            try:
                bs.interpolate(pts)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(Words("section morph failed ({})", err))
            sections.append(Part.Wire([bs.toShape()]))
        return loft_sections(sections)

    def _spine_leaves_surface(self, obj, away):
        old = self.algo_version(obj) < 2
        err = GenSurfError(
            "spine-off-surface",
            Words(
                "the spine curve must lie on the reference surface all along "
                "(it leaves it by up to {:.3f} mm)",
                away),
            ["Spine" if obj.Spine else "Rail1", "ReferenceSurface"],
            severity=WARNING if old else ERROR)
        if not old:
            raise err
        self.report(obj, err)

    def build(self, obj):
        profile = rail_wire(obj.Profile, "profile")
        rail = rail_wire(obj.Rail1, "rail curve")
        mode = obj.Mode
        self.forget()
        moving = self.changes(obj, "Angle", "Scale")

        spine = rail
        if obj.Spine and mode != "2 rails":
            spine = rail_wire(obj.Spine, "spine")

        if "Scale" not in self.unused(obj) and obj.Scale != 1.0 and \
                not self.changes(obj, "Scale"):
            profile = self._scaled(obj, profile, spine)
        angle = obj.Angle.getValueAs("deg").Value
        given = profile
        if abs(angle) > 1e-9 and not moving:
            pts = stations(rail, 9)
            tg = tangents(pts)[0]
            if self.algo_version(obj) >= 2:  # not the mean of a stretch
                tg = Section.from_wire(rail).tangent_at(0.0)
            profile = profile.copy()
            profile.rotate(pts[0], tg, angle)

        ps = Part.BRepOffsetAPI.MakePipeShell(spine)
        if self.algo_version(obj) >= 2:  # it did not turn at a corner
            ps.setTransitionMode(2 if obj.Corners == "Rounded" else 1)
        with_contact = False
        side = None
        if mode == "Rail + direction":
            if obj.Direction:
                d = App.Vector(direction_from_link(obj.Direction))
            else:
                d = App.Vector(obj.DirectionVector)
            if d.Length < 1e-12:
                raise GSFeatureError("the direction is 0, 0, 0")
            d.normalize()
            ps.setBiNormalMode(d)

            def side(_leg, fs):
                return [d] * len(fs)
        elif mode == "2 rails":
            # OCC's auxiliary spine only twists the profile, it never
            # stretches it to the second rail — station-morph instead:
            # a similarity transform anchors the profile's ends to the
            # two rails at every station.
            if not obj.Rail2:
                raise GSFeatureError(
                    "the 2 rails mode needs rail curve 2")
            if self.algo_version(obj) >= 2:
                return self._between_rails(
                    obj, profile,
                    [rail, rail_wire(obj.Rail2, "rail curve 2")])
            return self._two_rails_morph(obj, profile, rail)
        else:  # 1 rail
            if obj.ReferenceSurface:
                faces = support_faces(obj.ReferenceSurface,
                                      "reference surface")
                face = faces[0] if len(faces) == 1 else Part.Shell(faces)
                # validate the curve the pipe shell actually follows
                if spine.distToShape(face)[0] > 1e-4:
                    raise GSFeatureError(
                        "the spine curve must lie on the reference "
                        "surface")
                # the distance above is the smallest: check all along
                away = max(face.distToShape(Part.Vertex(p))[0]
                           for p in stations(spine))
                if away > _ON_SURFACE:
                    self._spine_leaves_surface(obj, away)
                ps.setSpineSupport(face)

                def side(leg, fs):
                    return [face_normal_at(faces, leg.points(f)[0],
                                           beside(leg, f))
                            for f in fs]

        if self.algo_version(obj) >= 3 and (moving or not _exact(spine)):
            rails = Rails([spine])
            # only the kernel rounds the corners of any profile
            rounded = obj.Corners == "Rounded" and rails.joints()
            if rounded and moving:
                self.report(obj, GenSurfError(
                    "corners-mitred", "the corners of the rail are mitred: "
                    "they can only be rounded for a profile that stays the "
                    "same", ("Corners",), severity=WARNING))
            if moving or not rounded:
                return self._along_rail(obj, given, rails, side)
        ps.add(profile, with_contact, False)
        if not ps.isReady():
            raise GSFeatureError("the sweep could not be prepared — "
                                 "check profile and rail positions")
        try:
            ps.build()
            result = ps.shape()
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words("sweep failed ({})", err))
        if result.isNull() or not result.Faces:
            raise GSFeatureError("sweep produced no surface")
        return result


def make_sweep_explicit(doc, name="SweepExplicit"):
    return make_feature(doc, SweepExplicit, name)


register(SweepExplicit, make_sweep_explicit)
