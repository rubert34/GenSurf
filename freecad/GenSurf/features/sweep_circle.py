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
    and the zero direction, and the arc spans Angle 1 to Angle 2;
  * 2 rails + tangent surface — the arc leaves rail 1 along the surface
    that rail 1 lies on, and ends on rail 2;
  * Rail + radius + tangent surface — an arc of given radius from rail 1
    to where it touches the surface;
  * Rail on surface + radius — arcs of given radius that touch the
    surface along rail 1, from Angle 1 to Angle 2 measured from there.

At a corner of the rails the arcs are mitred; a tube can be rounded
instead (Corners; see sweep_corners).

Not implemented: radius and angle laws, end limits. An arc of given radius
that touches two surfaces is a Surface Fillet.
"""


import math

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   make_feature)
from .registry import register
from .skin import array
from .sweep_contacts import (Contact, OnSurface, Rolling, joined, solutions,
                             surfaces)
from .sweep_engine import Rails, TurningFrame, across, arcs, conic, sweep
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


THREE, TWO_RADIUS, TUBE, AROUND, TWO_TOUCH, RADIUS_TOUCH, ON = MODES = (
    "Through 3 rails", "2 rails + radius", "Center rail + radius",
    "Center rail + angles", "2 rails + tangent surface",
    "Rail + radius + tangent surface", "Rail on surface + radius")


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
        ("TangentSurface", "Surface to touch", ("Face",), True),
    )
    FIRST = ("Mode",)
    LABELS = {"Join": "Join with surface", "Angle1": "Angle 1",
              "Angle2": "Angle 2"}
    ENUMS = {
        "Mode": MODES,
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
         "Where the arc starts", "0 deg"),
        ("App::PropertyAngle", "Angle2", "Sweep",
         "Where the arc ends", "180 deg"),
        ("App::PropertyInteger", "Solution", "Sweep",
         "Another of the possible arcs: 0 is the first one", 0),
        ("App::PropertyEnumeration", "Corners", "Sweep",
         "How a tube (Center rail + radius) turns a corner of its rail: "
         "in a sharp edge, or around a piece of a sphere", None),
        ("App::PropertyLinkSub", "TangentSurface", "Sweep",
         "Surface that the arc touches", None),
        ("App::PropertyBool", "Join", "Sweep",
         "Cut the surface off where the arc touches it, and join the part "
         "that carries on smoothly", False),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        names = {THREE: ("Rail2", "Rail3"), TWO_RADIUS: ("Rail2",),
                 AROUND: ("Rail2",), TWO_TOUCH: ("Rail2", "TangentSurface"),
                 RADIUS_TOUCH: ("TangentSurface",),
                 ON: ("TangentSurface",)}
        return ("Rail1",) + names.get(obj.Mode, ())

    def unused(self, obj):
        used = {
            THREE: {"Rail2", "Rail3"},
            TWO_RADIUS: {"Rail2", "Radius", "Solution"},
            TUBE: {"Radius", "Corners"}, AROUND: {"Rail2", "Angle1",
                                                  "Angle2"},
            TWO_TOUCH: {"Rail2", "TangentSurface", "Solution", "Join"},
            RADIUS_TOUCH: {"TangentSurface", "Radius", "Solution", "Join"},
            ON: {"TangentSurface", "Radius", "Solution", "Angle1", "Angle2",
                 "Join"},
        }[obj.Mode]
        return {"Rail2", "Rail3", "Radius", "Angle1", "Angle2", "Solution",
                "Corners", "TangentSurface", "Join"} - used

    def build(self, obj):
        """Version 2: exact arcs at any position along the rails."""
        if self.algo_version(obj) < 2:
            return self._build_v1(obj)
        self.finding = ""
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
        elif mode == TWO_TOUCH:
            if not obj.Rail2:
                raise GSFeatureError(f"'{mode}' needs rail curve 2")
            wires.append(rail_wire(obj.Rail2, "rail curve 2"))
        if "surface" in mode and not obj.TangentSurface:
            raise GSFeatureError("pick the surface that the arc is to touch")
        radius = obj.Radius.getValueAs("mm").Value
        if "radius" in mode and radius < 1e-9:
            raise GSFeatureError("radius is zero")

        rails = Rails(wires)
        if mode == TWO_TOUCH:
            return self._along_surface(obj, rails)
        if mode == RADIUS_TOUCH:
            return self._to_surface(obj, rails, radius)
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
        if mode == ON:
            return self._on_surface(obj, rails, radius, a1, span)
        return sweep(self, obj, rails, lambda leg, fs: arcs(
            [self._around(leg, f, a1, span) for f in fs]),
            normal=lambda leg, f: across(leg.tangent(f), way(leg, f)))

    # -- arcs that touch a surface --------------------------------------------

    def _finish(self, obj, rails, shape, skins, place, way):
        """The sweep, joined with its surface if asked for. way: from the
        place that is touched into the part of the surface to keep."""
        if not obj.Join:
            return shape
        return joined(self, obj, shape, [(skins, array(place), array(way),
                                          "Join")])

    def _along_surface(self, obj, rails):
        """From rail 1, along the surface there, to rail 2."""
        touch = OnSurface(self, obj, rails, obj.TangentSurface,
                          "TangentSurface")
        other = obj.Solution % 2
        self.finding = solutions(2)

        def start(leg, f):
            """(rail 1, chord, normal of the section, way along the
            surface towards rail 2)"""
            p, q = leg.points(f)
            n = across(leg.heading(f), q - p)
            if n is None:
                raise GSFeatureError("the rails meet: no arc leaves the "
                                     "surface there")
            d = touch.normal(p).cross(n)
            if d.Length < 1e-9:
                raise GSFeatureError("the surface lies in the plane of the "
                                     "section")
            d.normalize()
            return p, q - p, n, d if d.dot(q - p) > 0 else d.negative()

        def short(leg, f):
            p, chord, _n, d = start(leg, f)
            # as a conic it can go through a straight line
            weight = min(d.dot(chord) / chord.Length, 1.0)
            if weight < 1e-6:
                raise GSFeatureError("rail 2 is square above the surface: "
                                     "half a circle, or none")
            return conic(p, p * weight + d * (chord.Length / 2), weight,
                         p + chord)

        def long(leg, f):
            p, chord, n, d = start(leg, f)
            up = n.cross(d)
            high = chord.dot(up)
            if abs(high) < 1e-9 * chord.Length:
                raise GSFeatureError("rail 2 is level with the surface: the "
                                     "longer arc never comes back to it")
            to_centre = up * (chord.Length ** 2 / (2 * high))
            # it leaves the other way
            axis = n if high < 0 else n.negative()
            a, b = to_centre.negative(), chord - to_centre
            span = math.atan2(a.cross(b).dot(axis), a.dot(b)) % _TWO_PI
            return p + to_centre, a, axis, span
        shape = sweep(
            self, obj, rails,
            (lambda leg, fs: arcs([long(leg, f) for f in fs])) if other else
            (lambda leg, fs: [short(leg, f) for f in fs]),
            normal=section_normal)
        leg = rails.legs[len(rails.legs) // 2]
        p, _chord, _n, d = start(leg, (leg.start + leg.end) / 2)
        return self._finish(obj, rails, shape, touch.skins, p,
                            d if other else d.negative())

    def _to_surface(self, obj, rails, radius):
        """From rail 1 to where a circle of the radius touches."""
        skins = surfaces(obj.TangentSurface, "TangentSurface")
        contact = Contact(rails, [skins], [Rolling(radius, 1),
                                           Rolling(radius, -1)],
                          obj.Solution, ["TangentSurface", "Radius"])
        longer = obj.Solution // contact.count % 2
        self.finding = solutions(2 * contact.count)

        def raw(leg, f):
            p, t = leg.points(f)[0], leg.tangent(f)
            found = contact.at(leg, f)
            centre = App.Vector(*found.problem.centre(
                array(t), found.places[0], found.normals[0]))
            a, b = p - centre, App.Vector(*found.places[0]) - centre
            return centre, a, t, math.atan2(a.cross(b).dot(t), a.dot(b))
        # which way round is settled once, so that it cannot change
        turn = raw(*contact.middle)[3]
        ahead = (turn > 0) != bool(longer)

        def arc(leg, f):
            centre, a, t, span = raw(leg, f)
            return centre, a, t if ahead else t.negative(), (
                span if ahead else -span) % _TWO_PI
        shape = sweep(self, obj, rails, lambda leg, fs: arcs(
            [arc(leg, f) for f in fs]), normal=lambda leg, f: leg.tangent(f))
        centre, a, axis, span = arc(*contact.middle)
        end = a * math.cos(span) + axis.cross(a) * math.sin(span)
        return self._finish(obj, rails, shape, skins, centre + end,
                            axis.cross(end).normalize())

    def _on_surface(self, obj, rails, radius, first, span):
        """Around a circle that touches the surface at rail 1."""
        touch = OnSurface(self, obj, rails, obj.TangentSurface,
                          "TangentSurface")
        number = obj.Solution % 4
        self.finding = solutions(4)
        below, back = -1.0 if number & 1 else 1.0, number & 2

        def arc(leg, f):
            p, t = leg.points(f)[0], leg.tangent(f)
            up = touch.normal(p)
            up = (up - t * up.dot(t)) * below
            if up.Length < 1e-9:
                raise GSFeatureError("the surface lies in the plane of the "
                                     "section")
            up.normalize()
            axis = t.negative() if back else t
            down = up * -radius
            start = down * math.cos(first) + axis.cross(down) * math.sin(
                first)
            return p + up * radius, start, axis, span
        shape = sweep(self, obj, rails, lambda leg, fs: arcs(
            [arc(leg, f) for f in fs]), normal=lambda leg, f: leg.tangent(f))
        leg = rails.legs[len(rails.legs) // 2]
        centre, start, axis, _span = arc(leg, (leg.start + leg.end) / 2)
        way = axis.cross(start).normalize()
        if obj.Join and math.sin(first / 2.0) ** 2 > 1e-12:
            self.report(obj, GenSurfError(
                "sweep-not-joined", "the arc starts away from the surface: "
                "set Angle 1 to 0 to join them", ("Angle1", "Join"),
                severity=WARNING))
            return shape
        return self._finish(obj, rails, shape, touch.skins, centre + start,
                            way.negative())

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
