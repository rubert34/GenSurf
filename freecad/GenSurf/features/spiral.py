"""Spiral: a flat curve that winds around a center while its radius grows or
shrinks.

Where it starts is a point, or a radius and an angle. Two more sizes say
where it ends (Mode); the others follow from them and are told in the panel.

How the radius grows (Growth):
  * Even: by the same amount in each turn, so that the turns lie evenly
    apart;
  * Smooth: slowly at first and at the end, so that the spiral continues a
    circle at both ends without a jump in curvature;
  * Proportional: by the same factor in each turn, so that it crosses every
    line from the center at the same angle.
With a pitch (the distance from turn to turn), it is always Even.

A tool of its own and not a type of Helix: what sets a helix, its height, its
taper and its starting point on a cylinder, means nothing here, and pitch
means another thing.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import GSFeature, GenSurfError, make_feature, plane_from_link
from .circle import _plane_frame
from .moves import length_text, wrong
from .point import _vertex_point
from .registry import register
from .skin import array

_STEP = 2.0 * math.pi / 40  # angle from one knot to the next
_MOST = 1000        # turns
_SHARE = np.array((1.0, 26.0, 66.0, 26.0, 1.0)) / 120.0
_NEAR = np.arange(-2, 3)
_RISE = (0.0, 0.0, 0.0, 10.0, -15.0, 6.0)   # from 0 to 1, gently

_TURNS_RADIUS, _PITCH_TURNS, _PITCH_RADIUS, _PITCH_LENGTH, _LENGTH_RADIUS = \
    _MODES = ("End radius and turns", "Pitch and turns",
              "Pitch and end radius", "Pitch and length",
              "End radius and length")
_USES = {
    _TURNS_RADIUS: {"EndRadius", "Turns", "Growth"},
    _PITCH_TURNS: {"Pitch", "Turns", "Way"},
    _PITCH_RADIUS: {"Pitch", "EndRadius"},
    _PITCH_LENGTH: {"Pitch", "Length", "Way"},
    _LENGTH_RADIUS: {"EndRadius", "Length", "Growth"},
}
_EVEN, _SMOOTH, _PROPORTIONAL = "Even", "Smooth", "Proportional"


class Spiral(GSFeature):
    TYPE_ID = "GenSurf::Spiral"
    REQUIRED_LINKS = ("Center",)
    FIRST = ("Mode",)
    INPUT_SLOTS = (
        ("Center", "Center point", ("Vertex",), False),
        ("Support", "Plane (else level, in X and Y)", ("Face",), True),
        ("StartPoint", "Starting point (else radius and angle below)",
         ("Vertex",), True),
    )
    ENUMS = {
        "Mode": _MODES,
        "Growth": (_EVEN, _SMOOTH, _PROPORTIONAL),
        "Way": ("Outward", "Inward"),
        "Orientation": ("Counterclockwise", "Clockwise"),
    }
    SEGMENTED = ("Growth", "Way", "Orientation")
    LABELS = {"Mode": "Given", "Way": "Winds"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "Mode", "Spiral",
         "Which two sizes say where the spiral ends", None),
        ("App::PropertyLinkSub", "Center", "Spiral",
         "The point it winds around", None),
        ("App::PropertyLinkSub", "Support", "Spiral",
         "Plane that the spiral is parallel to; it goes through the center",
         None),
        ("App::PropertyLinkSub", "StartPoint", "Spiral",
         "Where the spiral starts, seen on its plane", None),
        ("App::PropertyLength", "StartRadius", "Spiral",
         "Distance from the center at the start", "10 mm"),
        ("App::PropertyAngle", "StartAngle", "Spiral",
         "Where around the center it starts, from the X direction as seen "
         "on the plane", "0 deg"),
        ("App::PropertyLength", "EndRadius", "Spiral",
         "Distance from the center at the end", "50 mm"),
        ("App::PropertyFloat", "Turns", "Spiral",
         "How many times it goes around", 5.0),
        ("App::PropertyLength", "Pitch", "Spiral",
         "Distance from one turn to the next", "8 mm"),
        ("App::PropertyLength", "Length", "Spiral",
         "Length along the spiral", "500 mm"),
        ("App::PropertyEnumeration", "Growth", "Spiral",
         "Even: turns evenly apart. Smooth: continues a circle at both ends "
         "without a jump in curvature. Proportional: each turn larger by the "
         "same factor", None),
        ("App::PropertyEnumeration", "Way", "Spiral",
         "Away from the center, or towards it", None),
        ("App::PropertyEnumeration", "Orientation", "Spiral",
         "Which way round, seen from the side the plane faces", None),
    )

    #: what the last build found out, for the panel
    finding = ""
    _sizes = None   # the sizes of the last one, whichever were given

    def unused(self, obj):
        names = set().union(*_USES.values()) - _USES[obj.Mode]
        return names | ({"StartRadius", "StartAngle"} if obj.StartPoint
                        else set())

    def mode_chosen(self, obj):
        """The spiral stays as it is when other sizes are to be given."""
        for name, value in (self._sizes or {}).items():
            if name in _USES[obj.Mode]:
                setattr(obj, name, value)

    def build(self, obj):
        self.finding, self._sizes = "", None
        center = _vertex_point(obj.Center, "Center")
        normal = App.Vector(0, 0, 1)
        if obj.Support:
            planar = plane_from_link(obj.Support)
            if planar is None:
                raise wrong("Support", "not a flat face or a plane")
            normal = App.Vector(planar[1])
            normal.normalize()
        u, v = (array(w) for w in _plane_frame(normal))
        if obj.StartPoint:
            arm = array(_vertex_point(obj.StartPoint, "Starting point")
                        - center)
            x, y = arm @ u, arm @ v
            start, angle = math.hypot(x, y), math.atan2(y, x)
        else:
            start = obj.StartRadius.getValueAs("mm").Value
            angle = math.radians(obj.StartAngle.getValueAs("deg").Value)
        law = self._law(obj, start)
        self._tell(obj, law)
        if obj.Orientation == "Clockwise":
            v, angle = -v, -angle
        flat = law.poles() * np.exp(1j * angle)
        poles = array(center) + np.outer(flat.real, u) + np.outer(flat.imag,
                                                                  v)
        count = len(poles) - 5
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots(
            [App.Vector(*pole) for pole in poles], [1] * (count + 11),
            [float(k) for k in range(-5, count + 6)], False, 5)
        curve.segment(0.0, float(count))
        return Part.Wire(curve.toShape())

    def _law(self, obj, start):
        uses = _USES[obj.Mode]
        size = {name: obj.Turns if name == "Turns" else
                getattr(obj, name).getValueAs("mm").Value
                for name in ("EndRadius", "Turns", "Pitch", "Length")}
        for name in uses & {"Turns", "Pitch", "Length"}:
            if size[name] < 1e-9:
                raise GenSurfError("size-zero", Words(
                    "{} must be larger than 0",
                    name), (name,))
        growth = obj.Growth if "Growth" in uses else _EVEN
        end, rate = size["EndRadius"], size["Pitch"] / (2.0 * math.pi)
        inward = end < start if obj.Mode == _PITCH_RADIUS else \
            obj.Way == "Inward"
        rate *= -1.0 if inward else 1.0
        if growth != _EVEN and min(start, end) < 1e-9:
            raise GenSurfError(
                "radius-zero", Words(
                    "with Growth {} both radii must be larger than 0",
                    growth), ("Growth", "StartRadius", "EndRadius"))
        if start < 1e-9 and end < 1e-9 and "EndRadius" in uses:
            raise GenSurfError("radius-zero", "both radii are 0",
                               ("StartRadius", "EndRadius"))
        if obj.Mode == _PITCH_TURNS:
            angle = 2.0 * math.pi * size["Turns"]
            end = start + rate * angle
            if end < -1e-9:
                raise GenSurfError(
                    "center-reached", Words(
                        "it reaches the center after {:.4g} turns",
                        start / size['Pitch']), ("Turns", "Pitch"))
        elif obj.Mode == _PITCH_RADIUS:
            if abs(end - start) < 1e-9:
                raise GenSurfError(
                    "radius-same", "both radii are the same, so a pitch does "
                    "not say where it ends: give the turns instead",
                    ("EndRadius",))
            angle = (end - start) / rate
        elif obj.Mode == _PITCH_LENGTH:
            end = self._end_after(start, rate, size["Length"])
            angle = (end - start) / rate
        elif obj.Mode == _LENGTH_RADIUS:
            angle = self._angle_for(growth, start, end, size["Length"])
        else:
            angle = 2.0 * math.pi * size["Turns"]
        if angle > 2.0 * math.pi * _MOST:
            raise GenSurfError(
                "too-many-turns", Words(
                    "that makes {:.0f} turns, and {} are the most",
                    angle / 2 / math.pi, _MOST), tuple(
                    uses & {"Turns", "Pitch", "Length"}))
        return _Law(growth, start, max(end, 0.0), angle)

    @staticmethod
    def _end_after(start, rate, length):
        """The radius after a length, with the turns evenly apart."""
        if rate < 0:
            most = _Law(_EVEN, start, 0.0, -start / rate).length() \
                if start else 0.0
            if length > most * (1.0 + 1e-12):
                raise GenSurfError(
                    "center-reached", Words(
                        "it reaches the center after {}",
                        length_text(most)), ("Length", "Pitch"))
        low, high = (start, start + length) if rate > 0 else (start, 0.0)
        return _halved(lambda end: _Law(
            _EVEN, start, end, (end - start) / rate).length() - length,
            low, high)

    @staticmethod
    def _angle_for(growth, start, end, length):
        """The angle with which it gets that long."""
        least = abs(end - start)
        if length <= least * (1.0 + 1e-9):
            raise GenSurfError(
                "length-too-short", Words(
                    "from one radius to the other it is {} straight, and a "
                    "spiral is longer",
                    length_text(least)),
                ("Length",))
        return _halved(lambda angle: _Law(growth, start, end, angle).length()
                       - length, 0.0, 4.0 * length / max(start, end))

    def _tell(self, obj, law):
        turns = law.angle / (2.0 * math.pi)
        pitch = abs(law.end - law.start) / turns
        self._sizes = {"EndRadius": law.end, "Turns": turns, "Pitch": pitch,
                       "Length": law.length(),
                       "Way": "Inward" if law.end < law.start else "Outward"}
        told = {
            "Turns": Words("{:.6g} turns", turns),
            "EndRadius": Words("end radius {}", length_text(law.end)),
            "Length": Words("{} long", length_text(law.length()))}
        notes = [text for name, text in told.items()
                 if name not in _USES[obj.Mode]]
        if "Pitch" not in _USES[obj.Mode] and pitch > 1e-9:
            if law.growth == _PROPORTIONAL:
                notes.append(Words(
                    "each turn {:.4g} times as large as the one before",
                    (law.end / law.start) ** (1 / turns)))
            else:
                notes.append(("" if law.growth == _EVEN else "on average ")
                             + Words(
                                 "{} from turn to turn",
                                 length_text(pitch)))
        text = joined(", ", notes)
        self.finding = text[:1].upper() + text[1:]


class _Law:
    """A radius that goes from start to end over an angle."""

    def __init__(self, growth, start, end, angle):
        self.growth, self.start, self.end = growth, start, end
        self.angle = angle

    def length(self):
        a, b, angle = self.start, self.end, self.angle
        if abs(b - a) < 1e-12 * max(a, b) or not angle:
            return max(a, b) * angle if b == a or angle else abs(b - a)
        if self.growth == _EVEN:
            rate = (b - a) / angle

            def below(r):
                return 0.5 * (r * math.hypot(r, rate) + rate * rate
                              * math.asinh(r / abs(rate)))
            return (below(b) - below(a)) / rate
        if self.growth == _PROPORTIONAL:
            factor = math.log(b / a)
            return math.hypot(angle, factor) * (b - a) / factor
        x, weights = np.polynomial.legendre.leggauss(80)
        x = (x + 1.0) / 2.0
        radius = a + (b - a) * np.polynomial.polynomial.polyval(x, _RISE)
        slope = (b - a) * 30.0 * (x * (1.0 - x)) ** 2
        return float(weights @ np.hypot(radius * angle, slope)) / 2.0

    def poles(self):
        """Control points of a quintic spline with even knots, as complex
        numbers. At the knots it is exact.

        Such a spline takes the values of a power of the angle times a turn
        to others of the same kind, so the control points are known at
        once."""
        factor = math.log(self.end / self.start) \
            if self.growth == _PROPORTIONAL else 0.0
        count = max(40, math.ceil(math.hypot(self.angle, factor) / _STEP))
        k = np.arange(-2, count + 3)
        step = complex(factor, self.angle) / count
        if self.growth == _PROPORTIONAL:
            return self.start * np.exp(step * k) / (
                _SHARE @ np.exp(step * _NEAR))
        rise = (0.0, 1.0) if self.growth == _EVEN else _RISE
        wanted = np.array(rise) * (self.end - self.start)
        wanted[0] = self.start
        # what each power of the share becomes at the knots
        size = len(wanted)
        taken = np.zeros((size, size), complex)
        for m in range(size):
            for low in range(m + 1):
                taken[m - low, m] = math.comb(m, low) * (_SHARE * (
                    _NEAR / count) ** low @ np.exp(step * _NEAR))
        powers = np.linalg.solve(taken, wanted)
        return np.polynomial.polynomial.polyval(k / count, powers) \
            * np.exp(step * k)


def _halved(f, low, high):
    """Where f, below zero at low, is zero."""
    for _ in range(200):
        middle = (low + high) / 2
        if middle in (low, high):
            break
        if f(middle) < 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def make_spiral(doc, name="Spiral"):
    return make_feature(doc, Spiral, name)


register(Spiral, make_spiral)
