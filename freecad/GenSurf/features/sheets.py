"""One face, to walk on: where a step straight ahead leads, and where the
way leaves the face.

Straight ahead means as a thread pulled tight lies (a geodesic). On a plane,
a cylinder and a ball that has a formula; on any other surface it is followed
in steps whose error is kept small.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS
from .rolling import cross, unit
from .skin import Skin, array

_CLOSE = 1e-9       # of the length: how closely a way is followed
_ROUND = 1e-6       # of the usual: a pole, where parameters say nothing

# Dormand and Prince's method, fifth order, with an estimate of the error
_A = ((1 / 5,), (3 / 40, 9 / 40), (44 / 45, -56 / 15, 32 / 9),
      (19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729),
      (9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656),
      (35 / 384, 0.0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84))
_E = (71 / 57600, 0.0, -71 / 16695, 71 / 1920, -17253 / 339200, 22 / 525,
      -1 / 40)


class Border:
    """The edges around a face, as lines in its parameters, to find where a
    way leaves it and where it enters the next face."""

    def __init__(self, face, skin):
        self.edges, parts, self.who = [], [], []
        surface, around = face.Surface, [None, None]
        for axis, name in enumerate("UV"):
            if getattr(surface, f"is{name}Periodic")():
                around[axis] = getattr(surface, f"{name}Period")()
        for edge in face.Edges:
            flat = self.drawn_on(face, edge)
            if edge.Degenerated or flat is None:
                continue
            curve, a, b = flat
            shifts = [[0.0] if p is None else [0.0, p, -p] for p in around]
            if edge.isSeam(face):
                across = 0 if np.ptp([curve.value(t).x for t in (a, b)]) < \
                    np.ptp([curve.value(t).y for t in (a, b)]) else 1
                if around[across] is not None:
                    continue        # no border: the surface goes on
                size = np.ptp(skin.range[across])
                shifts[across] = [0.0, size, -size]
            ts = np.linspace(a, b, 2 if "Line" in type(curve).__name__
                             else 65)
            row = np.array([(p.x, p.y) for p in map(curve.value, ts)])
            for du in shifts[0]:
                for dv in shifts[1]:
                    moved = row + (du, dv)
                    parts.append(np.concatenate((moved[:-1], moved[1:]),
                                                axis=1))
                    self.who += [(len(self.edges), t, u - t)
                                 for t, u in zip(ts, ts[1:])]
            self.edges.append(edge)
        self.parts = np.concatenate(parts) if parts else np.zeros((0, 4))

    @staticmethod
    def drawn_on(face, edge):
        try:
            return face.curveOnSurface(edge)
        except KERNEL_ERRORS:
            return None

    def met(self, old, new):
        """[(edge, its parameter, share of the way)] where a straight line
        in the parameters meets the border, the nearest first."""
        if not len(self.parts):
            return []
        step = new - old
        start, along = self.parts[:, :2], self.parts[:, 2:] \
            - self.parts[:, :2]
        gap = start - old
        det = step[0] * along[:, 1] - step[1] * along[:, 0]
        with np.errstate(divide="ignore", invalid="ignore"):
            s = (gap[:, 0] * along[:, 1] - gap[:, 1] * along[:, 0]) / det
            t = (gap[:, 0] * step[1] - gap[:, 1] * step[0]) / det
        hit = np.nonzero((s > 1e-9) & (s < 1.02) & (t > -0.02)
                         & (t < 1.02))[0]
        out = []
        for i in hit[np.argsort(s[hit])][:6]:
            k, at, size = self.who[i]
            out.append((self.edges[k], at + size * float(t[i]), float(s[i])))
        return out


class Sheet:
    """size: how large all faces are together, for what counts as small."""

    def __init__(self, face, size):
        self.face, self.surface, self.size = face, face.Surface, size
        self.skin = Skin(face)
        self.turn = -1.0 if face.Orientation == "Reversed" else 1.0
        self.ball = isinstance(self.surface, Part.Sphere)
        self.exact = isinstance(self.surface, (Part.Plane, Part.Cylinder))
        middle = self.skin.range.mean(axis=1)
        du, dv = (array(d) for d in self.skin.slopes.first(*middle))
        self.usual = np.linalg.norm(cross(du, dv))
        normal = self.skin.normal(*middle)
        self._level = normal * self.turn if isinstance(
            self.surface, Part.Plane) else None
        if self.ball:
            self.center = array(self.surface.Center)
            out = self.skin.place(*middle) - self.center
            self._out = math.copysign(self.turn, normal @ out)
        self._border = None
        self.closed = [
            i for i, name in enumerate("UV")
            if getattr(self.surface, f"is{name}Closed")() and not
            getattr(self.surface, f"is{name}Periodic")()]
        ends = np.array(self.surface.bounds(), float).reshape(2, 2)
        for i, name in enumerate("UV"):
            if getattr(self.surface, f"is{name}Periodic")() or \
                    np.ptp(ends[i]) > 1e50:
                ends[i] = -math.inf, math.inf
        self._width = np.where(np.isfinite(ends[:, 0]),
                               np.ptp(ends, axis=1), 1.0)
        slack = 1e-9 * self._width
        self._ends = ends + np.column_stack((-slack, slack))

    @property
    def border(self):
        if self._border is None:
            self._border = Border(self.face, self.skin)
        return self._border

    def holds(self, at, near=1e-7):
        return self.skin.inside(float(at[0]), float(at[1]), near)

    def inside(self, at):
        """The same, quicker, but it may be wrong right at the border."""
        return self.face.isPartOfDomain(*self.skin.in_range(at))

    def parameter(self, place):
        return np.array(self.surface.parameter(App.Vector(*place)))

    def normal(self, at):
        """Unit normal on the side that the face shows."""
        if self._level is not None:
            return self._level
        if self.ball:
            return unit(self.skin.place(*at) - self.center) * self._out
        near, _du, _dv, out = self.skin._frame(*at)
        move = near - np.asarray(at, float)
        if move.any():      # at a pole: from two places beside it
            out = unit(2.0 * out - self.skin.normal(*(near + move)))
        return out * self.turn

    # -- steps -------------------------------------------------------------

    def step(self, at, place, way, step, length, close=None):
        """((parameters, place, direction, length), next step): straight
        ahead, by less than asked where that is needed to be close enough.
        length: of the whole way; close: how closely, as a share of it. None
        at a pole."""
        if self.ball:
            return self._on_ball(place, way, step), step
        if self.exact:
            return self._unrolled(at, way, step), step
        return self._stepped(at, way, step, length, close or _CLOSE)

    def moved(self, at, place, way, step):
        """One step."""
        new = self.step(at, place, way, step, max(step, 1e-300))[0]
        if new is None and step <= 2e-3 * self.size:
            new = self.hop(at, place, way, step)
        return new

    def _on_ball(self, place, way, step):
        radius = self.surface.Radius
        out, turn = place - self.center, step / radius
        c, s = math.cos(turn), math.sin(turn)
        new = self.center + out * c + way * (radius * s)
        return self.parameter(new), new, unit(way * c - out * (s / radius)), \
            step

    def _unrolled(self, at, way, step):
        """A plane, or a cylinder laid flat: straight in the parameters."""
        slopes, to = self.skin.slopes, App.Vector(*way)
        du, dv = slopes.first(float(at[0]), float(at[1]))
        a, b = to.dot(du) / du.dot(du), to.dot(dv) / dv.dot(dv)
        new = float(at[0]) + a * step, float(at[1]) + b * step
        du, dv = slopes.first(*new)
        return np.array(new), self.skin.place(*new), \
            unit(array(du * a + dv * b)), step

    def past(self, at):
        """Whether the surface itself has ended, not only the face."""
        return ((at < self._ends[:, 0]) | (at > self._ends[:, 1])).any()

    def last(self, at, place, way, step):
        """(parameters, place, direction, length) at the end of the surface,
        for a step that leads over it."""
        ends = self._ends

        def over(there):
            return float(np.max(np.maximum(
                ends[:, 0] - there, there - ends[:, 1]) / self._width))
        found = (np.asarray(at, float), place, way, 0.0)
        low, before = 0.0, over(found[0])
        high, after = step, over(self.moved(at, place, way, step)[0])
        for i in range(40):
            if before > -1e-10 or high - low < 1e-12 * self.size:
                break
            share = before / (before - after) if i % 4 != 3 else 0.5
            middle = low + share * (high - low)
            new = self.moved(at, place, way, middle)
            if new is None or new[3] < middle * (1.0 - 1e-9):
                break
            now = over(new[0])
            if now > 0.0:
                high, after = middle, now
            else:
                low, before, found = middle, now, new
                if now > -1e-10:
                    break
        return found

    def hop(self, at, place, way, step):
        """A short step through space, where the parameters are no help."""
        try:
            new_at = self.parameter(place + way * step)
        except KERNEL_ERRORS:
            return None
        new = self.skin.place(*new_at)
        chord = new - place
        size = np.linalg.norm(chord)
        if size < 0.2 * step:
            return None
        there = 2.0 * chord / size - way
        normal = self.skin.normal(*new_at)
        return new_at, new, unit(there - normal * (there @ normal)), size

    def _bend(self, u, v, a, b):
        """How the speed in the parameters changes, going straight."""
        slopes = self.skin.slopes
        du, dv = slopes.first(u, v)
        uu, uv, vv = slopes.second(u, v)
        e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
        det = e * g - f * f
        if det < (_ROUND * self.usual) ** 2:
            return None
        aa, ab, bb = a * a, 2.0 * a * b, b * b
        p = aa * uu.dot(du) + ab * uv.dot(du) + bb * vv.dot(du)
        q = aa * uu.dot(dv) + ab * uv.dot(dv) + bb * vv.dot(dv)
        return a, b, (f * q - g * p) / det, (f * p - e * q) / det

    def _stepped(self, at, way, step, length, close):
        """((parameters, place, direction, length), next step), the step
        made smaller until it is close enough; (None, 0) at a pole."""
        slopes = self.skin.slopes
        u, v = float(at[0]), float(at[1])
        du, dv = slopes.first(u, v)
        e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
        det = e * g - f * f
        if det < (1e2 * _ROUND * self.usual) ** 2:
            return None, 0.0
        to = App.Vector(*way)
        p, q = to.dot(du), to.dot(dv)
        now = (u, v, (g * p - f * q) / det, (e * q - f * p) / det)
        first = self._bend(*now)
        if first is None:
            return None, 0.0
        (ul, uh), (vl, vh) = self.skin.limits
        scale = (uh - ul, vh - vl, (uh - ul) / length, (vh - vl) / length)
        step = float(step)
        for _ in range(40):
            rates = [first]
            for row in _A:
                mid = [x + step * sum([c * r[i] for c, r in zip(row, rates)])
                       for i, x in enumerate(now)]
                if (abs(mid[0] - (ul + uh) / 2) > 1.5 * (uh - ul) or
                        abs(mid[1] - (vl + vh) / 2) > 1.5 * (vh - vl)) and \
                        not self._endless(mid):
                    rates = None
                    break
                bend = self._bend(*mid)
                if bend is None:
                    rates = None
                    break
                rates.append(bend)
            if rates is None:
                if step < 1e-4 * self.size:
                    return None, 0.0
                step /= 4.0
                continue
            error = max([abs(step * sum([c * r[i] for c, r in
                                         zip(_E, rates)])) / scale[i]
                         for i in range(4)]) / close
            if error <= 1.0:
                du, dv = slopes.first(mid[0], mid[1])
                there = (du * mid[2] + dv * mid[3]).normalize()
                more = step * min(5.0, 0.9 * max(error, 1e-8) ** -0.2)
                return (np.array(mid[:2]), self.skin.place(*mid[:2]),
                        array(there), step), more
            step *= max(0.2, 0.9 * error ** -0.2)
            if step < 1e-6 * self.size:
                return None, 0.0
        return None, 0.0

    def _endless(self, at):
        low, high = self.skin.range.T
        return all(getattr(self.surface, f"is{n}Periodic")() or
                   isinstance(self.surface, Part.Cone) or
                   abs(at[i] - (low[i] + high[i]) / 2)
                   <= 0.6 * (high[i] - low[i]) for i, n in enumerate("UV"))
