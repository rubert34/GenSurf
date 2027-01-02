"""Sweep Conic — a conic arc built at every station and skinned smoothly
along the rails (see sweep_engine).

Modes:
  * Tangent to 2 surfaces — an exact conic (rational quadratic Bezier)
    from rail 1 to rail 2; the end tangents come from the two tangent
    surfaces, rotated by Angle 1/2 out of their tangent planes, and
    Parameter sets the fullness (0.5 = parabola);
  * Through 3 rails — through rail 2, and tangent to a surface at both
    ends;
  * Through 4 rails — through rails 2 and 3, and tangent to a surface at
    rail 1;
  * Through 5 rails — through all of them.

The section plane holds the first and the last rail and is otherwise
square to the rails. The rails between them are met where they go through
that plane. Algorithm 2 took a spline through five points instead, one
on each rail at the same share of its length.

The conic parameter and both angles can change along rail 1 (see
changing).

Not implemented: end limits.
"""


import math

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, make_feature, KERNEL_ERRORS)
from .changing import Changeable, Options, checked
from .registry import register
from .skinning import through_points
from .sweep_circle import section_normal
from .conic_fit import through
from .sweep_engine import Rails, across, conic, crossing, sweep
from .sweep_common import (paired_stations, rail_wire, stations, tangents,
                           support_face, support_faces, beside,
                           face_normal_at, project_to_plane,
                           loft_sections, conic_arc)


def _intersect_lines(p, d1, q, d2, n):
    """Intersection of two coplanar lines (plane normal n), or None
    when they are parallel."""
    w = q - p
    denom = d1.cross(d2).dot(n)
    if abs(denom) < 1e-9:
        return None
    s = w.cross(d2).dot(n) / denom
    return p + d1 * s


def _last_normal(leg, f):
    """Normal of the plane through the first and the last rail."""
    points = leg.points(f)
    return across(leg.heading(f), points[-1] - points[0])


_QUARTER = math.sqrt(0.5)  # rational weight of an exact conic quarter


def _parallel_tangent_conic(p, q, d1, n, rho):
    """Conic from p to q whose end tangents are parallel (no finite
    apex): the half-ellipse with conjugate diameters chord/2 and the
    bulge d1·b, built exactly as two conic quarters."""
    from .sweep_common import conic_arc
    rho = min(max(rho, 0.01), 0.99)
    chord = q - p
    m = p + chord * 0.5
    b = chord.Length * 0.5 * rho / (1.0 - rho)
    shoulder = m + d1 * b
    cd = App.Vector(chord)
    cd.normalize()
    w_rho = _QUARTER / (1.0 + _QUARTER)  # weight -> conic parameter
    a1 = _intersect_lines(p, d1, shoulder, cd, n)
    a2 = _intersect_lines(q, d1, shoulder, cd, n)
    if a1 is None or a2 is None:
        raise GSFeatureError(
            "the conic tangents are parallel to the chord — the "
            "section is degenerate")
    return [conic_arc(p, a1, shoulder, w_rho),
            conic_arc(shoulder, a2, q, w_rho)]


TANGENT, THREE, FOUR, FIVE = MODES = (
    "Tangent to 2 surfaces", "Through 3 rails", "Through 4 rails",
    "Through 5 rails")
_ANGLES = ("Angle1", "Angle2")
_LEAST, _MOST = 0.01, 0.99   # of the conic parameter
_RAILS = {THREE: ("Rail1", "Rail2", "Rail5"),
          FOUR: ("Rail1", "Rail2", "Rail3", "Rail5"),
          FIVE: ("Rail1", "Rail2", "Rail3", "Rail4", "Rail5")}


CHANGE = Options({"Angle1": "First angle", "Angle2": "Last angle",
                  "Parameter": "Conic parameter"})


class SweepConic(Changeable, GSFeature):
    TYPE_ID = "GenSurf::SweepConic"
    # 2: smooth, exact sections (see sweep_engine); 3: exact through 5 rails
    ALGO_VERSION = 3
    REQUIRED_LINKS = ("Rail1",)
    INPUT_SLOTS = (
        ("Rail1", "Rail 1", ("Edge", "Wire"), False),
        ("Rail2", "Rail 2", ("Edge", "Wire"), True),
        ("Rail3", "Rail 3", ("Edge", "Wire"), True),
        ("Rail4", "Rail 4", ("Edge", "Wire"), True),
        ("Rail5", "Last rail", ("Edge", "Wire"), True),
        ("TangentSurface1", "Surface to touch at rail 1", ("Face",), True),
        ("TangentSurface2", "Surface to touch at the last rail", ("Face",),
         True),
    ) + CHANGE.slots
    CHANGE = CHANGE
    FIRST = ("Mode",)
    ENUMS = {"Mode": MODES, **CHANGE.enums}
    SEGMENTED = CHANGE.buttons
    LABELS = {"Mode": "Type", **CHANGE.titles, **CHANGE.labels}
    PROPERTIES = CHANGE.into((
        ("App::PropertyEnumeration", "Mode", "Sweep",
         "How the conic section is constrained", None),
        ("App::PropertyLinkSub", "Rail1", "Sweep",
         "Rail curve 1", None),
        ("App::PropertyLinkSub", "Rail2", "Sweep",
         "Rail curve 2", None),
        ("App::PropertyLinkSub", "Rail3", "Sweep",
         "Rail curve 3 (four or five rails)", None),
        ("App::PropertyLinkSub", "Rail4", "Sweep",
         "Rail curve 4 (five rails)", None),
        ("App::PropertyLinkSub", "Rail5", "Sweep",
         "Last rail curve (three rails or more)", None),
        ("App::PropertyLinkSub", "TangentSurface1", "Sweep",
         "Tangent surface at rail 1", None),
        ("App::PropertyLinkSub", "TangentSurface2", "Sweep",
         "Tangent surface at the last rail", None),
        ("App::PropertyAngle", "Angle1", "Sweep",
         "Angle to the surface at rail 1; 0: smooth", "0 deg"),
        ("App::PropertyAngle", "Angle2", "Sweep",
         "Angle to the surface at the last rail; 0: smooth", "0 deg"),
        ("App::PropertyFloat", "Parameter", "Sweep",
         "How full the section is: 0.5 is a parabola, less an ellipse, more "
         "a hyperbola",
         0.5),
    ))


    def required(self, obj):
        return self._picked(obj) + self.drawn(obj)

    @staticmethod
    def _picked(obj):
        """The rails and surfaces of the mode."""
        if obj.Mode == TANGENT:
            return ("Rail1", "Rail2", "TangentSurface1", "TangentSurface2")
        return _RAILS[obj.Mode] + {
            THREE: ("TangentSurface1", "TangentSurface2"),
            FOUR: ("TangentSurface1",)}.get(obj.Mode, ())

    def unused(self, obj):
        names = {"Rail1", "Rail2", "Rail3", "Rail4", "Rail5",
                 "TangentSurface1", "TangentSurface2"} - set(
                     self._picked(obj))
        if obj.Mode != TANGENT:
            names.add("Parameter")
        for k in (1, 2):
            if f"TangentSurface{k}" in names:
                names.add(f"Angle{k}")
        return self.idle(obj, names)

    @staticmethod
    def _tangent_dir(face, p, n, toward, angle_rad, near=None):
        """In-station-plane tangent at p from a tangent surface,
        oriented toward the other rail, rotated by the angle."""
        ns = face_normal_at(face, p, near)
        t = ns.cross(n)  # surface-plane ∩ station-plane direction
        if t.Length < 1e-9:
            raise GSFeatureError(
                "the tangent surface is parallel to the station plane")
        t.normalize()
        if t.dot(toward) < 0:
            t = t.negative()
        if abs(angle_rad) > 1e-12:
            e = n.cross(t)
            t = t * math.cos(angle_rad) + e * math.sin(angle_rad)
        return t

    def build(self, obj):
        """Version 2: exact conics at any position along the rails."""
        if self.algo_version(obj) < 2:
            return self._build_v1(obj)
        self.forget()
        if obj.Mode in (THREE, FOUR) or \
                obj.Mode == FIVE and self.algo_version(obj) > 2:
            return self._through_rails(obj)
        if obj.Mode == "Through 5 rails":
            names = [f"Rail{k}" for k in range(1, 6)]
            if not all(getattr(obj, name) for name in names):
                raise GSFeatureError("'Through 5 rails' needs all five")
            rails = Rails([rail_wire(getattr(obj, name), "rail curve "
                                     + name[-1]) for name in names])
            return sweep(self, obj, rails, lambda leg, fs: through_points(
                [leg.points(f) for f in fs]), lambda leg, f: leg.points(f))

        if not obj.Rail2:
            raise GSFeatureError("pick rail curve 2")
        if not (obj.TangentSurface1 and obj.TangentSurface2):
            raise GSFeatureError(
                "the tangent conic needs both tangent surfaces")
        rails = Rails([rail_wire(obj.Rail1, "rail curve 1"),
                       rail_wire(obj.Rail2, "rail curve 2")])
        faces = (support_faces(obj.TangentSurface1, "tangent surface 1"),
                 support_faces(obj.TangentSurface2, "tangent surface 2"))
        at = self.along(obj, rails)
        self.finding = self.found()
        checked(at, ("Parameter",), lambda leg, f, _end: _LEAST - 1e-9 < at(
            "Parameter", leg, f) < _MOST + 1e-9, lambda leg, f: Words(
                "the conic parameter is {:.4g}, and has to be between {} and "
                "{},",
                at('Parameter', leg, f), _LEAST, _MOST))
        kinds = set()  # does the section have an apex?

        def ways(leg, f, n):
            """The directions of the conic at its ends."""
            p, q = leg.points(f)
            angles = [math.radians(at(name, leg, f)) for name in _ANGLES]
            return (self._tangent_dir(faces[0], p, n, q - p, angles[0],
                                      beside(leg, f)),
                    self._tangent_dir(faces[1], q, n, p - q, angles[1],
                                      beside(leg, f, 1)))

        def section(leg, f):
            p, q = leg.points(f)
            chord = q - p
            n = across(leg.heading(f), chord)
            rho = min(max(at("Parameter", leg, f), _LEAST), _MOST)
            weight = rho / (1.0 - rho)
            if n is None:
                return conic(p, p * weight, weight, q)
            d1, d2 = ways(leg, f, n)
            apex = _intersect_lines(p, d1, q, d2, n)
            kinds.add(apex is not None)
            if len(kinds) > 1:
                raise GSFeatureError(
                    Words(
                        "the two tangent directions become parallel at "
                        "{:.0f} % of the rails, where the conic has no apex; "
                        "change Angle 1 or Angle 2",
                        f * 100))
            if apex is None:  # half an ellipse
                return conic(p, d1 * (chord.Length * 0.5 * weight), 0.0, q)
            return conic(p, apex * weight, weight, q)
        self._keeps_its_side(at, ways)
        return sweep(self, obj, rails,
                     lambda leg, fs: [section(leg, f) for f in fs],
                     normal=section_normal)

    @staticmethod
    def _keeps_its_side(at, ways):
        """Changing angles must not turn the apex over to the other side,
        where the conic would jump."""
        before = None
        if not at.changing(*_ANGLES):
            return
        for leg, f, _end in at.everywhere():
            n = section_normal(leg, f)
            if n is None:
                continue
            p, q = leg.points(f)
            d1, d2 = ways(leg, f, n)
            # the sides of the chord, and how the directions turn
            sides = [d.cross(w).dot(n) > 0 for d, w in (
                (d1, q - p), (d2, q - p), (d1, d2))]
            if before is not None and sides != before:
                raise at.refuse(
                    leg, f, "the angles turn the ends of the conic over, so "
                    "there is none", _ANGLES)
            before = sides

    def _through_rails(self, obj):
        """Exact conics through the rails, tangent where surfaces are."""
        names = _RAILS[obj.Mode]
        if not all(getattr(obj, name) for name in names):
            raise GSFeatureError(Words(
                "'{}' needs the last rail and all those before it",
                obj.Mode))
        rails = Rails([rail_wire(getattr(obj, name),
                                 Words(
                                     "rail curve {}",
                                     name[-1])) for name in names])
        at = self.along(obj, rails)
        self.finding = self.found()
        ends = [None, None]
        for k in range({THREE: 2, FOUR: 1}.get(obj.Mode, 0)):
            link = getattr(obj, f"TangentSurface{k + 1}")
            if not link:
                raise GSFeatureError("pick the surface that the conic is "
                                     "tangent to at rail 1"
                                     + (" and at the last rail" if k else ""))
            ends[k] = (support_faces(link, Words("tangent surface {}", k + 1)),
                       _ANGLES[k])

        def section(leg, f):
            points = leg.points(f)
            p, chord = points[0], points[-1] - points[0]
            n = across(leg.heading(f), chord)
            if n is None:
                raise GSFeatureError("the first and the last rail meet: "
                                     "the conic has no size there")
            points[1:-1] = [crossing(leg, k, f, p, n)
                            for k in range(1, len(points) - 1)]
            ways = [end and self._tangent_dir(
                        end[0], place, n, toward, math.radians(at(
                            end[1], leg, f)), beside(leg, f, k))
                    for end, place, toward, k in zip(
                        ends, (p, points[-1]), (chord, chord.negative()),
                        (0, -1))]
            return through(points, n, *ways,
                           where=Words(" ({:.0f} % of the rails)", f * 100))
        return sweep(self, obj, rails,
                     lambda leg, fs: [section(leg, f) for f in fs],
                     normal=_last_normal)

    def _build_v1(self, obj):
        mode = obj.Mode
        g1 = rail_wire(obj.Rail1, "rail curve 1")
        p_pts = stations(g1)
        sections = []

        if mode == "Tangent to 2 surfaces":
            if not obj.Rail2:
                raise GSFeatureError("pick rail curve 2")
            if not (obj.TangentSurface1 and obj.TangentSurface2):
                raise GSFeatureError(
                    "the tangent conic needs both tangent surfaces")
            q_pts = paired_stations(self, obj, p_pts, "Rail2",
                                    "rail curve 2")
            tg = tangents(p_pts)
            f1 = support_face(obj.TangentSurface1, "tangent surface 1")
            f2 = support_face(obj.TangentSurface2, "tangent surface 2")
            a1 = math.radians(obj.Angle1.getValueAs("deg").Value)
            a2 = math.radians(obj.Angle2.getValueAs("deg").Value)
            rho = obj.Parameter
            for p, q, n in zip(p_pts, q_pts, tg):
                q2 = project_to_plane(q, p, n)
                chord = q2 - p
                if chord.Length < 1e-9:
                    raise GSFeatureError("the rails touch")
                d1 = self._tangent_dir(f1, p, n, chord, a1)
                d2 = self._tangent_dir(f2, q2, n, chord.negative(), a2)
                apex = _intersect_lines(p, d1, q2, d2, n)
                if apex is None:  # parallel tangents: half-ellipse
                    sections.append(Part.Wire(
                        _parallel_tangent_conic(p, q2, d1, n, rho)))
                else:
                    sections.append(Part.Wire(
                        [conic_arc(p, apex, q2, rho)]))
            return loft_sections(sections)

        # Through 5 rails
        others = [obj.Rail2, obj.Rail3, obj.Rail4, obj.Rail5]
        if not all(others):
            raise GSFeatureError("'Through 5 rails' needs all five")
        rails = [p_pts] + [
            paired_stations(self, obj, p_pts, f"Rail{k}",
                            Words("rail curve {}", k)) for k in range(2, 6)]
        for k in range(len(p_pts)):
            pts = [rails[j][k] for j in range(5)]
            bs = Part.BSplineCurve()
            try:
                bs.interpolate(pts)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(
                    Words("section interpolation failed ({})", err))
            sections.append(Part.Wire([bs.toShape()]))
        return loft_sections(sections)


def make_sweep_conic(doc, name="SweepConic"):
    return make_feature(doc, SweepConic, name)


register(SweepConic, make_sweep_conic)
