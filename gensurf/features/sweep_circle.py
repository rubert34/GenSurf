"""Sweep Arc — an exact circle or circular arc built at every station and
skinned smoothly along the rails (see sweep_engine).

Modes:
  * Through 3 rails — the arc through rails 1, 2 and 3 at each station;
  * 2 rails + radius — an arc of given radius through rails 1 and 2, in
    the plane that holds both rail points and is otherwise square to the
    rails; Solution selects the center side and the arc or its complement;
  * Center rail + radius — full circles centered on rail 1, in the
    plane normal to it (a tube);
  * Center rail + angles — arcs around rail 1; rail 2 gives the radius
    and the zero direction, and the arc spans Angle 1 to Angle 2.

At a corner of the rails the arcs are mitred; a tube can be rounded
instead (Corners; see sweep_corners).

Not implemented: arcs tangent to surfaces, radius and angle laws, end
limits.
"""


import math

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   make_feature)
from .registry import register
from .sweep_engine import Rails, TurningFrame, across, arcs, sweep
from .sweep_common import (paired_stations, rail_wire, stations, tangents,
                           project_to_plane, loft_sections)

_TWO_PI = 2.0 * math.pi


def _circumcircle(p1, p2, p3):
    n = (p2 - p1).cross(p3 - p1)
    if n.Length < 1e-9:
        raise GSFeatureError("the three rails are locally collinear")
    n.normalize()
    a, b = p2 - p1, p3 - p1
    axb = a.cross(b)
    c = p1 + (b * a.dot(a) - a * b.dot(b)).cross(axb) * \
        (1.0 / (2 * axb.dot(axb)))
    return c, n, (p1 - c).Length


def _arc_through(c, n, r, pa, pm, pb):
    """Arc from pa to pb passing through pm on circle (c, n, r)."""
    circ = Part.Circle(c, n, r)
    ta, tm, tb = (circ.parameter(p) for p in (pa, pm, pb))
    span = (tb - ta) % _TWO_PI
    if span < 1e-9:
        span = _TWO_PI
    if (tm - ta) % _TWO_PI > span + 1e-9:
        ta, span = tb, _TWO_PI - span
    return Part.ArcOfCircle(circ, ta, ta + span).toShape()


def way(leg, f):
    """From rail 1 to rail 2."""
    p, q = leg.points(f)
    return q - p


def section_normal(leg, f):
    """Normal of the plane of an arc or conic between two rails."""
    return across(leg.heading(f), way(leg, f))


class SweepCircle(GSFeature):
    TYPE_ID = "GenSurf::SweepCircle"
    ALGO_VERSION = 2  # 2: smooth, exact sections (see sweep_engine)
    REQUIRED_LINKS = ("Rail1",)
    INPUT_SLOTS = (
        ("Rail1", "Rail curve 1 / center curve", ("Edge", "Wire"),
         False),
        ("Rail2", "Rail curve 2 / reference curve", ("Edge", "Wire"),
         True),
        ("Rail3", "Rail curve 3 (three rails)", ("Edge", "Wire"),
         True),
    )
    ENUMS = {
        "Mode": ("Through 3 rails", "2 rails + radius",
                 "Center rail + radius", "Center rail + angles"),
        "Corners": ("Mitred", "Rounded"),
    }
    PROPERTIES = (
        ("App::PropertyEnumeration", "Mode", "Sweep",
         "How the circle is constructed at each station", None),
        ("App::PropertyLinkSub", "Rail1", "Sweep",
         "Rail 1 / center curve", None),
        ("App::PropertyLinkSub", "Rail2", "Sweep",
         "Rail 2 / reference curve", None),
        ("App::PropertyLinkSub", "Rail3", "Sweep",
         "Rail 3 (three rails)", None),
        ("App::PropertyDistance", "Radius", "Sweep",
         "Circle radius (radius-based modes)", "20 mm"),
        ("App::PropertyAngle", "Angle1", "Sweep",
         "Arc start angle (Center rail + angles mode)", "0 deg"),
        ("App::PropertyAngle", "Angle2", "Sweep",
         "Arc end angle (Center rail + angles mode)", "180 deg"),
        ("App::PropertyInteger", "Solution", "Sweep",
         "Cycles the possible arcs (two rails and radius)", 0),
        ("App::PropertyEnumeration", "Corners", "Sweep",
         "How a tube (Center rail + radius) turns a corner of its rail: "
         "in a sharp edge, or around a piece of a sphere", None),
    )

    def build(self, obj):
        """Version 2: exact arcs at any position along the rails."""
        if self.algo_version(obj) < 2:
            return self._build_v1(obj)
        mode = obj.Mode
        wires = [rail_wire(obj.Rail1, "rail curve 1")]
        if mode == "Through 3 rails":
            if not (obj.Rail2 and obj.Rail3):
                raise GSFeatureError("'Through 3 rails' needs rails 2 and 3")
            wires += [rail_wire(obj.Rail2, "rail curve 2"),
                      rail_wire(obj.Rail3, "rail curve 3")]
        elif mode == "2 rails + radius":
            if not obj.Rail2:
                raise GSFeatureError(
                    "'2 rails + radius' needs rail curve 2")
            wires.append(rail_wire(obj.Rail2, "rail curve 2"))
        elif mode == "Center rail + angles":
            if not obj.Rail2:
                raise GSFeatureError(
                    "'Center rail + angles' needs the reference curve "
                    "(rail curve 2)")
            wires.append(rail_wire(obj.Rail2, "reference curve"))
        radius = obj.Radius.getValueAs("mm").Value
        if "radius" in mode and radius < 1e-9:
            raise GSFeatureError("radius is zero")

        rails = Rails(wires)
        if mode == "Through 3 rails":
            return sweep(self, obj, rails, lambda leg, fs: arcs(
                [self._through(leg, f) for f in fs]))
        if mode == "2 rails + radius":
            sol = obj.Solution % 4
            return sweep(self, obj, rails, lambda leg, fs: arcs(
                [self._between(leg, f, radius, sol) for f in fs]),
                normal=section_normal)
        if mode == "Center rail + radius":
            bend = rails.tightest_bend()
            if bend * radius > 1.0:
                self.report(obj, GenSurfError(
                    "tube-folds",
                    f"the rail bends to a radius of {1.0 / bend:.3g} mm, "
                    f"tighter than the tube's {radius:.6g} mm, so the "
                    "tube folds into itself there", ["Radius", "Rail1"],
                    severity=WARNING))
            frame = TurningFrame(rails)
            return sweep(self, obj, rails, lambda leg, fs: arcs(
                [(leg.points(f)[0], side * radius, leg.tangent(f), _TWO_PI)
                 for f, side in zip(fs, frame(leg, fs))]),
                normal=lambda leg, f: leg.tangent(f), tube=radius,
                rounded=obj.Corners == "Rounded")

        a1 = math.radians(obj.Angle1.getValueAs("deg").Value)
        a2 = math.radians(obj.Angle2.getValueAs("deg").Value)
        span = (a2 - a1) % _TWO_PI
        if span < 1e-9:
            span = _TWO_PI
        return sweep(self, obj, rails, lambda leg, fs: arcs(
            [self._around(leg, f, a1, span) for f in fs]),
            normal=lambda leg, f: across(leg.tangent(f), way(leg, f)))

    @staticmethod
    def _through(leg, f):
        """The arc from rail 1 through rail 2 to rail 3."""
        p, q, r = leg.points(f)
        if max((q - p).Length, (r - p).Length) < 1e-7:
            return p, App.Vector(), App.Vector(0, 0, 1), 0.0
        c, n, _radius = _circumcircle(p, q, r)
        start, end = p - c, r - c
        span = math.atan2(start.cross(end).dot(n), start.dot(end))
        return c, start, n, span % _TWO_PI

    @staticmethod
    def _between(leg, f, radius, solution):
        """The arc of the radius from rail 1 to rail 2. solution: bit 0
        puts the centre on the other side, bit 1 takes the longer arc."""
        p, q = leg.points(f)
        chord = q - p
        n = across(leg.heading(f), chord)
        if n is None:
            return p, App.Vector(), App.Vector(0, 0, 1), 0.0
        half = chord.Length / 2.0
        if radius < half - 1e-9:
            raise GSFeatureError(
                f"radius {radius:.6g} mm is smaller than half the "
                f"distance between the rails ({half:.3f} mm at "
                f"{f * 100:.0f} % of their length)")
        side = n.cross(chord)
        side.normalize()
        if solution & 1:
            side, n = side.negative(), n.negative()
        c = p + chord * 0.5 + side * math.sqrt(
            max(radius * radius - half * half, 0.0))
        span = 2.0 * math.asin(min(half / radius, 1.0))
        if solution & 2:
            n, span = n.negative(), _TWO_PI - span
        return c, p - c, n, span

    @staticmethod
    def _around(leg, f, a1, span):
        """The arc around rail 1, measured from the way to rail 2."""
        p, q = leg.points(f)
        out = q - p
        n = across(leg.tangent(f), out)
        if n is None:
            return p, App.Vector(), App.Vector(0, 0, 1), span
        start = out * math.cos(a1) + n.cross(out) * math.sin(a1)
        return p, start, n, span

    def _build_v1(self, obj):
        mode = obj.Mode
        g1 = rail_wire(obj.Rail1, "rail curve 1")
        p_pts = stations(g1)
        sections = []

        if mode == "Through 3 rails":
            if not (obj.Rail2 and obj.Rail3):
                raise GSFeatureError("'Through 3 rails' needs rails 2 and 3")
            q_pts = paired_stations(self, obj, p_pts, "Rail2",
                                    "rail curve 2")
            r_pts = paired_stations(self, obj, p_pts, "Rail3",
                                    "rail curve 3")
            for p, q, r in zip(p_pts, q_pts, r_pts):
                c, n, rad = _circumcircle(p, q, r)
                sections.append(Part.Wire([_arc_through(c, n, rad,
                                                        p, q, r)]))
            return loft_sections(sections)

        if mode == "2 rails + radius":
            if not obj.Rail2:
                raise GSFeatureError(
                    "'2 rails + radius' needs rail curve 2")
            radius = obj.Radius.getValueAs("mm").Value
            if radius < 1e-9:
                raise GSFeatureError("radius is zero")
            q_pts = paired_stations(self, obj, p_pts, "Rail2",
                                    "rail curve 2")
            tg = tangents(p_pts)
            sol = obj.Solution % 4
            for p, q, n in zip(p_pts, q_pts, tg):
                q2 = project_to_plane(q, p, n)
                chord = q2 - p
                half = chord.Length * 0.5
                if half < 1e-9:
                    raise GSFeatureError("the rails touch")
                if radius < half - 1e-9:
                    raise GSFeatureError(
                        f"radius {radius} mm is smaller than half the "
                        f"rail distance ({half:.3f} mm)")
                m = p + chord * 0.5
                w = n.cross(chord)
                w.normalize()
                if sol & 1:
                    w = -w
                c = m + w * math.sqrt(max(radius * radius
                                          - half * half, 0.0))
                circ = Part.Circle(c, n, radius)
                ta, tb = circ.parameter(p), circ.parameter(q2)
                span = (tb - ta) % _TWO_PI
                if span > math.pi:  # default to the minor arc
                    ta, span = tb, _TWO_PI - span
                if sol & 2:  # complementary arc
                    ta, span = (ta + span) % _TWO_PI, _TWO_PI - span
                sections.append(Part.Wire(
                    [Part.ArcOfCircle(circ, ta, ta + span).toShape()]))
            return loft_sections(sections)

        if mode == "Center rail + radius":
            radius = obj.Radius.getValueAs("mm").Value
            if radius < 1e-9:
                raise GSFeatureError("radius is zero")
            tg = tangents(p_pts)
            for p, n in zip(p_pts, tg):
                sections.append(Part.Wire(
                    [Part.Circle(p, n, radius).toShape()]))
            return loft_sections(sections)

        # Center rail + angles
        if not obj.Rail2:
            raise GSFeatureError(
                "'Center rail + angles' needs the reference curve "
                "(rail curve 2)")
        q_pts = paired_stations(self, obj, p_pts, "Rail2",
                                "reference curve")
        tg = tangents(p_pts)
        a1 = math.radians(obj.Angle1.getValueAs("deg").Value)
        a2 = math.radians(obj.Angle2.getValueAs("deg").Value)
        span = (a2 - a1) % _TWO_PI
        if span < 1e-9:
            span = _TWO_PI
        for p, q, n in zip(p_pts, q_pts, tg):
            u = project_to_plane(q, p, n) - p
            radius = u.Length
            if radius < 1e-9:
                raise GSFeatureError(
                    "the reference curve touches the center curve")
            u.normalize()
            v = n.cross(u)
            start = p + (u * math.cos(a1) + v * math.sin(a1)) * radius
            circ = Part.Circle(p, n, radius)
            t0 = circ.parameter(start)
            sections.append(Part.Wire(
                [Part.ArcOfCircle(circ, t0, t0 + span).toShape()]))
        return loft_sections(sections)


def make_sweep_circle(doc, name="SweepCircle"):
    return make_feature(doc, SweepCircle, name)


register(SweepCircle, make_sweep_circle)
