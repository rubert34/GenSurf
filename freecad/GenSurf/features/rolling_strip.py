"""The surface a rolling ball leaves behind (``rolling``).

Each ball gives one section (``rolling_section``), from where it touches
the first wall to where it touches the second one. Along the track these
curves are joined by cubics, with as many sections as it takes.

The surface is divided where the ball goes from one face of a wall to the
next: there its bend changes at once.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError
from .continuation import Slopes
from .rolling import Ball, cross, unit
from .rolling_section import Arc
from .skin import array
from .smooth import Cubic, Line, Through, basis

_CLOSE = 2e-6        # of the radius: fit between the sections
_LEAST = 1e-7        # mm
_SECTIONS = 257      # at the most, in each part
_SAME = 1e-5         # of the radius: places that count as one


class Path:
    """Where a ball is at any length s along its track."""

    def __init__(self, track):
        self.track, self.rolling = track, track.rolling
        self.closed = track.closed
        self.at = track.places()
        self.start, self.end = self.at[0], self.at[-1]
        self.length = self.end - self.start
        self._split()

    def ball(self, s, part=None):
        """The ball at s. part: on the faces of that part."""
        i = int(np.clip(np.searchsorted(self.at, s, "right") - 1, 0,
                        len(self.at) - 2))
        a, b = self.track.balls[i], self.track.balls[i + 1]
        t = (s - self.at[i]) / (self.at[i + 1] - self.at[i])
        near = a if t < 0.5 else b
        guess = Ball(a.centre * (1 - t) + b.centre * t,
                     a.radius * (1 - t) + b.radius * t, near.touches,
                     near.plane)
        if part is not None:
            guess.touches = self._on_part(guess, part, i)
        for start in (guess, near, b if near is a else a):
            if start is not guess and part is not None:
                start = Ball(start.centre, start.radius, guess.touches,
                             start.plane)
            ball = self.track.solve(s, start)
            if ball is not None:
                break
        if ball is None:
            raise GenSurfError(
                "fillet-no-contact", "the fillet cannot be followed along "
                "the whole way", ("Support1", "Support2"))
        ball.share = s
        return ball

    def _on_part(self, guess, part, i):
        """The touches nearest to ball i that are on the faces of part."""
        out = []
        for wall, number in enumerate(part.faces):
            found = None
            for k in sorted(range(len(self.at)), key=lambda k: abs(k - i)):
                touch = self.track.balls[k].touches[wall]
                if touch.number == number:
                    found = touch
                    break
            out.append(found or guess.touches[wall])
        return out

    # -- where faces change -----------------------------------------------

    def _split(self):
        """The parts between changes of face, and where each wall is left
        at the start and at the end."""
        balls, walls = self.track.balls, len(self.rolling.walls)
        count = len(balls)
        faces = [[b.touches[w].number for w in range(walls)] for b in balls]
        cuts = []
        for k in range(count - 1):
            for w in range(walls):
                if faces[k][w] != faces[k + 1][w]:
                    cuts.append(self._crossing(k, w, faces[k][w]))
        # the first and the last ball may be off the walls
        self.leaves = [[self.start] * walls, [self.end] * walls]
        if not self.closed:
            on = [self.track.on(b) for b in balls]
            for w in range(walls):
                inner = [k for k in range(count) if on[k][w]]
                if not inner:
                    continue
                if inner[0] > 0:
                    k = inner[0]
                    self.leaves[0][w] = self._crossing(
                        k - 1, w, faces[k][w], True)
                if inner[-1] < count - 1:
                    k = inner[-1]
                    self.leaves[1][w] = self._crossing(k, w, faces[k][w])
        stops = [self.start]
        ends = [s for leave in self.leaves for s in leave]
        cuts += [s for s in self.track.joints
                 if self.start < s < self.end and min(
                     abs(s - end) for end in ends) > 1e-4 * self.length]
        for cut in sorted(cuts):
            if cut - stops[-1] > 1e-6 * self.length:
                stops.append(cut)
        if self.end - stops[-1] < 1e-6 * self.length and len(stops) > 1:
            stops.pop()
        stops.append(self.end)
        self.parts = []
        for low, high in zip(stops, stops[1:]):
            middle = int(np.argmin(np.abs(self.at - (low + high) / 2)))
            inner = [k for k in range(count) if low < self.at[k] < high]
            k = min(inner, key=lambda k: abs(k - middle)) if inner else None
            self.parts.append(_Part(low, high, faces[k] if k is not None
                                    else self._faces_at((low + high) / 2)))

    def _faces_at(self, s):
        ball = self.ball(s)
        self.rolling.carried_on(ball)
        return [t.number for t in ball.touches]

    def _crossing(self, k, wall, number, entering=False):
        """s between ball k and the next, where a wall's face number ends
        (or begins)."""
        low, high = self.at[k], self.at[k + 1]
        faces = [t.number for t in self.track.balls[
            k + 1 if entering else k].touches]
        part = _Part(low, high, faces)
        for _ in range(60):
            middle = (low + high) / 2
            inside = self.track.on(self.ball(middle, part))[wall]
            if inside != entering:
                low = middle
            else:
                high = middle
            if high - low < 1e-10 * max(self.length, 1.0):
                break
        return (low + high) / 2


class _Part:
    """A stretch of the track on the same faces."""

    def __init__(self, low, high, faces):
        self.low, self.high, self.faces = low, high, list(faces)


class Strip:
    """The surface between two places of a path, one for each part."""

    def __init__(self, path, low=None, high=None, section=None):
        self.path, self.section = path, section or Arc()
        self.low = path.start if low is None else low
        self.high = path.end if high is None else high
        self.closed = path.closed and low is None and high is None
        self.parts = []
        for part in path.parts:
            a, b = max(part.low, self.low), min(part.high, self.high)
            if b - a > 1e-7 * path.length:
                self.parts.append(_Patch(self, _Part(a, b, part.faces)))

    def bend(self):
        """The largest angle (degrees) at which two parts meet."""
        out = 0.0
        after = self.parts[1:] + (self.parts[:1] if self.closed else [])
        for a, b in zip(self.parts, after):
            sides = (Slopes(a.surface()), a.high), (
                Slopes(b.surface()), b.low)
            for u in np.linspace(0.0, 1.0, 9):
                normals = [unit(cross(*(array(d) for d in slopes.first(
                    u, v)))) for slopes, v in sides]
                out = max(out, np.linalg.norm(cross(*normals)))
        return math.degrees(math.asin(min(1.0, out)))

    def balls(self, at, part):
        return [self.path.ball(s, part) for s in at]


class _Patch:
    """One B-spline surface: u across, v along."""

    def __init__(self, strip, part):
        self.strip, self.part = strip, part
        self.low, self.high = part.low, part.high
        self.whole = strip.closed and len(strip.path.parts) == 1
        self.rolling = strip.path.rolling
        self._fit()

    def _fit(self):
        size = min(b.radius for b in self.strip.path.track.balls)
        self.same = _SAME * size
        close = max(_CLOSE * size, _LEAST)
        at = self._stations()
        balls = self.strip.balls(at, self.part)
        self.section = self.strip.section.fitted(self.rolling, balls)
        degree, knots = self.section.degree, self.section.knots
        places = np.linspace(0.0, 1.0, 2 * degree - 3 if degree > 2 else 5)
        self._powers, self._rises = (
            basis(knots, places, order, degree) for order in (0, 1))
        rows = self.section.rows(self.rolling, balls)
        self.straight = not self.whole and self._is_straight(at, rows)
        while not self.straight:
            self._through(at, rows)
            between = (at[1:] + at[:-1]) / 2
            new = self.section.rows(self.rolling, self.strip.balls(
                between, self.part))
            off = self._off(between, new)
            self.off = off.max()
            if self.off < close or len(at) > _SECTIONS:
                break
            more = self._where(at, off > 0.3 * close)
            order = np.argsort(np.concatenate((at, between[more])))
            at = np.concatenate((at, between[more]))[order]
            rows = np.concatenate((rows, new[more]))[order]
        if self.straight:
            self.knots = np.array((self.low,) * 2 + (self.high,) * 2)
            self.poles, self.off = rows[[0, -1]], 0.0

    def _stations(self):
        """Where the first sections are. Where a wall ends has to be one of
        them: in between, the surface may be a little early or late."""
        at = np.linspace(self.low, self.high, 9 if self.whole else 5)
        if self.strip.closed:
            return at
        fixed = [self.low]
        for s in sorted(s for leave in self.strip.path.leaves for s in leave):
            if fixed[-1] + self.same < s < self.high - self.same:
                fixed.append(s)
        fixed = np.array(fixed + [self.high])
        near = 0.3 * (at[1] - at[0])
        free = [s for s in at if np.abs(fixed - s).min() > near]
        return np.union1d(fixed, free)

    @staticmethod
    def _where(at, poor):
        """Which steps to halve: the poor ones, and those that would then
        be much longer than their neighbour."""
        more = poor.copy()
        for _ in range(len(more)):
            size = np.diff(at) / np.where(more, 2.0, 1.0)
            long = np.zeros_like(more)
            long[1:] |= size[1:] > 2.5 * size[:-1]
            long[:-1] |= size[:-1] > 2.5 * size[1:]
            if not (long & ~more).any():
                break
            more |= long
        return more

    def _places(self, rows):
        """Points of the sections: (section, place, xyz)"""
        out = np.einsum("vp,spx->svx", self._powers, rows)
        return out[:, :, :3] / out[:, :, 3:]

    def _off(self, s, rows):
        """How far the surface is from sections. Measured square to it, as
        it does not matter if it gets to a place a little sooner or later;
        its two borders, the contact lines, square to themselves."""
        poles = self._at(s)
        exact, mine = self._places(rows), self._places(poles)
        across = self._slope(mine, self._rises, poles, poles)
        along = self._slope(mine, self._powers, poles, self._at(s, 1))
        normal = np.cross(across, along)
        size = np.linalg.norm(normal, axis=2, keepdims=True)
        miss = exact - mine
        off = np.abs(np.einsum("svx,svx->sv", miss, normal
                               / np.maximum(size, 1e-300)))
        for border in (0, -1):
            way = along[:, border]
            way = way / np.maximum(np.linalg.norm(
                way, axis=1, keepdims=True), 1e-300)
            off[:, border] = np.linalg.norm(np.cross(
                miss[:, border], way), axis=1)
        return off.max(axis=1)

    def _slope(self, places, rises, poles, rates):
        """The derivative at some places of the sections: rises and rates
        make that of place times weight."""
        weight = np.einsum("vp,sp->sv", self._powers, poles[:, :, 3])
        rate = np.einsum("vp,spx->svx", rises, rates)
        return (rate[..., :3] - places * rate[..., 3:]) / weight[..., None]

    def _at(self, s, order=0):
        return np.einsum("sq,qpx->spx", basis(
            self.knots, s, order, 1 if self.straight else 3), self.poles)

    def _is_straight(self, at, rows):
        share = ((at - at[0]) / (at[-1] - at[0]))[:, None, None]
        return np.abs(rows[0] + share * (rows[-1] - rows[0])
                      - rows).max() < 1e-10 * (1.0 + np.abs(rows).max())

    def _through(self, at, rows):
        flat = rows.reshape(len(rows), -1)
        if self.whole:
            flat[-1] = flat[0]
            ring = Line(at[:-1], flat[:-1], at[-1] - at[0])
            ends = [ring(at[0], order)[None] for order in (1, 2)]
            cubic = Cubic(at, 2, 2)
            poles = cubic.inverse @ np.concatenate([flat] + ends + ends)
            self.knots = cubic.knots
        else:
            smooth = Through(at)
            poles, self.knots = smooth.matrix @ flat, smooth.knots
        self.poles = poles.reshape(-1, *rows.shape[1:])

    def surface(self):
        weights = self.poles[:, :, 3]
        places = self.poles[:, :, :3] / weights[:, :, None]
        u, mu = np.unique(self.section.knots, return_counts=True)
        v, mv = np.unique(self.knots, return_counts=True)
        plain = np.ptp(weights) < 1e-14
        out = Part.BSplineSurface()
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in places.swapaxes(0, 1)],
            mu.tolist(), mv.tolist(), u.tolist(), v.tolist(), False, False,
            self.section.degree, 1 if self.straight else 3,
            *([] if plain else [weights.T.tolist()]))
        if self.whole:   # so that it is closed, with a seam
            out.setVPeriodic()
            out.removeVKnot(1, 1, _CLOSE * self.poles[:, :, 3].max())
        return out
