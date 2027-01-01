"""Where a surface is extended from: one picked edge of one face.

At every point of the edge a ``Border`` knows the way out, in the tangent
plane of the surface, and can follow it in each of the three ways:

* Natural: a straight line in the parameters of the surface, run on past
  its border. Along the sides of an untrimmed surface that is the very
  line its control points would follow.
* Tangent: a straight line in space.
* Curvature: an arc with the curvature the surface has in that direction.

The way out crosses the edge as the surface's own parameter lines do, or
at a right angle where the edge is not one of them. Towards its ends it
turns so that the extension goes on along the neighbouring edge. Two
faces that share that edge then extend into the same line, and meet.
Lengths are measured square to the edge, so the new edge of a flat plate
is parallel to the old one whatever its sides do.
"""

import math

import FreeCAD as App

from .base import GenSurfError, KERNEL_ERRORS
from .continuation import Slopes, parameter_after
from .cutting import inward
from .extend_reach import folded

_TOUCH = 1e-6
_SAME = 1e-6

#: a neighbouring edge that leaves the picked one at less than this is no
#: side to follow (it is more of the same outline)
_SHALLOW = math.radians(25.0)


def _unit(vector):
    vector = App.Vector(vector)
    length = vector.Length
    if length < 1e-12:
        raise GenSurfError(
            "end-not-smooth", "the surface has no direction at a point of "
            "the picked edge", ("Boundary",))
    return vector * (1.0 / length)


def leaving(edge, point):
    """The direction in which an edge, run on, would leave one end."""
    first, last = edge.ParameterRange
    at_last = (edge.valueAt(last) - point).Length <= \
        (edge.valueAt(first) - point).Length
    d = edge.derivative1At(last if at_last else first)
    return _unit(d if at_last else d * -1.0)


class Station:
    """A point of the edge and the surface there."""

    def __init__(self, border, t):
        self.t = t
        self.u, self.v = border.uv(t)
        self.su, self.sv = border.slopes.first(self.u, self.v)
        self.normal = _unit(self.su.cross(self.sv))
        self.point = border.surface.value(self.u, self.v)
        self.along = _unit(border.edge.derivative1At(t))
        self.out = _unit(self.normal.cross(self.along)) * border.sign

    def components(self, d):
        """(a, b) with a * su + b * sv = d."""
        e, f, g = (self.su.dot(self.su), self.su.dot(self.sv),
                   self.sv.dot(self.sv))
        p, q = d.dot(self.su), d.dot(self.sv)
        det = e * g - f * f
        return (p * g - q * f) / det, (q * e - p * f) / det


class Border:
    def __init__(self, face, edge):
        self.face, self.edge, self.surface = face, edge, face.Surface
        self.slopes = Slopes(self.surface)
        self.first, self.last = edge.ParameterRange
        self.closed = (edge.valueAt(self.first)
                       - edge.valueAt(self.last)).Length < _TOUCH
        found = face.curveOnSurface(edge)
        self.pcurve = found[0] if found else None
        self.sign = 1.0
        side = inward(face, edge)
        if side is None:
            raise GenSurfError(
                "no-side", "cannot tell on which side of the picked edge "
                "the surface lies", ("Boundary",))
        middle = Station(self, (self.first + self.last) / 2.0)
        self.sign = -1.0 if side[1].dot(middle.out) > 0.0 else 1.0
        self.crossing = self._crossing()
        self.turns = (0.0, 0.0)
        self.stretch = [1.0, 1.0]  # of the length, at both ends

    def uv(self, t):
        if self.pcurve is None:
            return self.surface.parameter(self.edge.valueAt(t))
        p = self.pcurve.value(t)
        return p.x, p.y

    def at(self, t):
        return Station(self, t)

    def _crossing(self):
        """(0 or 1, +1 or -1): the parameter that leads across the edge,
        and which way; None when the edge is not a parameter line."""
        spots = [self.uv(self.first + (self.last - self.first) * f)
                 for f in (0.0, 0.21, 0.5, 0.77, 1.0)]
        box = self.face.ParameterRange
        for k in (0, 1):
            have = [s[k] for s in spots]
            if max(have) - min(have) < 1e-7 * (box[2 * k + 1] - box[2 * k]):
                s = self.at((self.first + self.last) / 2.0)
                lead = (s.su, s.sv)[k].dot(s.out)
                return k, math.copysign(1.0, lead)
        return None

    # -- the way out ------------------------------------------------------

    def _own_angle(self, s):
        """Angle from the edge to the way out, before its ends."""
        if self.crossing is None:
            return math.pi / 2.0
        k, way = self.crossing
        d = (s.su, s.sv)[k] * way
        return math.atan2(d.dot(s.out), d.dot(s.along))

    def settle(self, neighbours):
        """Turn the way out towards its ends. neighbours(point): the edge
        of the face that meets this one there, and its border when it is
        extended too; or None."""
        turns = []
        for t in (self.first, self.last):
            s = self.at(t)
            turns.append(0.0)
            found = neighbours(s.point)
            if found is None:
                continue
            edge, border = found
            if border is None:
                d = leaving(edge, s.point)
            else:  # both sides of a corner: meet on the line between them
                other = border.at(border.parameter_at(s.point))
                d = s.out + other.out
                if d.Length < 0.3:
                    continue
            angle = math.atan2(d.dot(s.out), d.dot(s.along))
            if _SHALLOW < angle < math.pi - _SHALLOW:
                turns[-1] = angle - self._own_angle(s)
        self.turns = tuple(turns)

    def parameter_at(self, point):
        return min((self.first, self.last),
                   key=lambda t: (self.edge.valueAt(t) - point).Length)

    def angle(self, s):
        f = (s.t - self.first) / (self.last - self.first)
        return self._own_angle(s) + (1.0 - f) * self.turns[0] \
            + f * self.turns[1]

    def agree(self, other, point):
        """Go equally far as another face's border where the two meet:
        measured square to their own edges, they might not."""
        mine, its = self.parameter_at(point), other.parameter_at(point)
        a = math.sin(self.angle(self.at(mine)))
        b = math.sin(other.angle(other.at(its)))
        full = (1.0 / a + 1.0 / b) / 2.0
        self.stretch[int(mine == self.last)] = full * a
        other.stretch[int(its == other.last)] = full * b

    def path(self, t, mode="Natural"):
        return (Exact if mode == "Natural" else
                Straight if mode == "Tangent" else Bent)(self, self.at(t))

    def runs_as(self, mode, length):
        """Is the exact continuation the same as Tangent or Curvature?"""
        try:
            for f in (0.0, 0.37, 0.81, 1.0):
                t = self.first + (self.last - self.first) * f
                exact, other = self.path(t), self.path(t, mode)
                for part in (0.5, 1.0):
                    if (exact.point(length * part)
                            - other.point(length * part)).Length > _SAME:
                        return False
        except (GenSurfError, *KERNEL_ERRORS):
            return False
        return True


class Path:
    """One way out of the edge. Lengths are given square to the edge and
    followed along the path (``full``)."""

    def __init__(self, border, station):
        self.border, self.station = border, station
        angle = border.angle(station)
        slant = math.sin(angle)
        self.out = station.along * math.cos(angle) + station.out * slant
        f = (station.t - border.first) / (border.last - border.first)
        self.share = ((1.0 - f) * border.stretch[0]
                      + f * border.stretch[1]) / slant

    def full(self, length):
        return length * self.share


class Exact(Path):
    def __init__(self, border, station):
        super().__init__(border, station)
        self.step = station.components(self.out)

    def _at(self, x):
        return (self.station.u + self.step[0] * x,
                self.station.v + self.step[1] * x)

    def derivatives(self, x):
        slopes, at, (a, b) = self.border.slopes, self._at(x), self.step
        su, sv = slopes.first(*at)
        uu, uv, vv = slopes.second(*at)
        return su * a + sv * b, uu * (a * a) + uv * (2.0 * a * b) \
            + vv * (b * b)

    def _speed(self, x):
        su, sv = self.border.slopes.first(*self._at(x))
        return (su * self.step[0] + sv * self.step[1]).Length

    def reach(self, length):
        """The path's own parameter after a length (negative: inwards)."""
        full = self.full(length)
        if full == 0.0:
            return 0.0
        return parameter_after(self._speed, 0.0, abs(full),
                               math.copysign(1.0, full))

    def uv(self, length):
        return self._at(self.reach(length))

    def point(self, length):
        return self.border.surface.value(*self.uv(length))

    def check(self, length, reach, steps=12):
        """Does the surface stay in order on the way?"""
        s, end = self.station, self.reach(length)
        before = s.su.cross(s.sv)
        size = before.Length
        for i in range(1, steps + 1):
            su, sv = self.border.slopes.first(*self._at(end * i / steps))
            now = su.cross(sv)
            if now.dot(before) <= 0.0 or now.Length < 1e-4 * size:
                raise folded()
            before = now
        reach.judge(self.derivatives, 0.0, end)


class Straight(Path):
    def point(self, length):
        return self.station.point + self.out * self.full(length)

    def row(self, length, _arcs):
        return [self.station.point, self.point(length)], [1.0, 1.0]


class Bent(Path):
    def __init__(self, border, station):
        super().__init__(border, station)
        a, b = station.components(self.out)
        uu, uv, vv = border.slopes.second(station.u, station.v)
        second = uu * (a * a) + uv * (2.0 * a * b) + vv * (b * b)
        self.bend = second.dot(station.normal)  # signed

    def _at(self, x):
        k, s = self.bend, self.station
        if abs(k * x) < 1e-9:
            return s.point + self.out * x
        return s.point + self.out * (math.sin(k * x) / k) \
            + s.normal * ((1.0 - math.cos(k * x)) / k)

    def point(self, length):
        return self._at(self.full(length))

    def turn(self, length):
        return abs(self.bend * self.full(length))

    def row(self, length, arcs):
        """Poles and weights of the arc, as quadratic pieces."""
        full, k = self.full(length), self.bend
        half = k * full / arcs / 2.0
        poles, weights = [self.station.point], [1.0]
        for i in range(arcs):
            x = full * i / arcs
            way = self.out * math.cos(k * x) \
                + self.station.normal * math.sin(k * x)
            reach = full / arcs / 2.0 if abs(half) < 1e-9 \
                else math.tan(half) / k
            poles += [self._at(x) + way * reach,
                      self._at(full * (i + 1) / arcs)]
            weights += [math.cos(half), 1.0]
        return poles, weights

