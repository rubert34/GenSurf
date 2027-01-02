"""The foot of a moving point on a surface.

The foot of a point is where the surface's normal goes through it. As the
point moves along a curve, its foot draws a line on the surface: a curve
projected square to the surface, or a curve that is laid onto it. The foot is
followed from place to place with Newton's method, and the line goes on over
the seam of a tube, and from one face to the next where they meet smoothly.
It ends at a border, or where the surface curls around the point so that
there is no nearest place any more.
"""

import numpy as np

import FreeCAD as App
import Part

from . import smooth_spline
from .base import KERNEL_ERRORS
from .rolling import cross, unit
from .skin import Skin, array
from .smooth import Line

_SQUARE = 1e-6      # how far from square a foot may be, next to a border
_SAME = 1e-5        # of the size: places that are one
_LOOKS = 48         # at the least, along each edge of the curve
_MOST = 4000        # places that carry one piece of the line


class Foot:
    def __init__(self, t, k, at, place):
        self.t, self.k, self.at, self.place = t, k, at, place


class Feet:
    """The feet on some faces. beyond: go on past a border, where the
    surface does."""

    def __init__(self, faces, beyond=False):
        self.faces, self.beyond = faces, beyond
        self.skins = [Skin(face) for face in faces]
        self.whole = faces[0] if len(faces) == 1 else Part.Compound(faces)
        self.size = self.whole.BoundBox.DiagonalLength
        self.left = []      # where the line is beside the faces: (t, place)

    def nearest(self, t, point, close_to=None):
        """The foot at the place nearest to a point, or None where that is
        on a border and the surface goes on from there."""
        _far, pairs, _info = Part.Vertex(App.Vector(*point)).distToShape(
            self.whole)
        for _here, there in pairs:
            place = array(there)
            if close_to is not None and np.linalg.norm(
                    place - close_to) > _SAME * self.size:
                continue
            spot = Part.Vertex(there)
            for k, face in enumerate(self.faces):
                if len(self.faces) > 1 and \
                        face.distToShape(spot)[0] > 1e-7:
                    continue
                at = np.array(face.Surface.parameter(there))
                foot = self._at(t, k, at, point) or \
                    self._at_a_pole(t, k, at, point)
                if foot is not None and np.linalg.norm(
                        foot.place - place) < _SAME * self.size and \
                        self._inside(foot):
                    return foot
        return None

    def _at_a_pole(self, t, k, at, point):
        skin = self.skins[k]
        du, dv = (array(d) for d in skin.slopes.first(*at))
        place, arm = skin.place(*at), point - skin.place(*at)
        if np.linalg.norm(cross(du, dv)) < 1e-6 * self._usual(skin) and \
                np.linalg.norm(cross(arm, skin.normal(*at))) < \
                2e-3 * np.linalg.norm(arm) + 1e-9:
            return Foot(t, k, at, place)
        return None

    def _inside(self, foot):
        return self.skins[foot.k].inside(*foot.at, near=1e-7)

    def _at(self, t, k, at, point):
        """The foot on one face, from parameters near it, or None."""
        skin = self.skins[k]
        low, high = skin.range.T
        size = high - low
        for _ in range(30):
            du, dv = (array(d) for d in skin.slopes.first(*at))
            second = [array(d) for d in skin.slopes.second(*at)]
            arm = skin.place(*at) - point
            goal = np.array((arm @ du, arm @ dv))
            flat = np.array(((du @ du, du @ dv), (du @ dv, dv @ dv)))
            bend = np.array(((arm @ second[0], arm @ second[1]),
                             (arm @ second[1], arm @ second[2])))
            full = flat + bend
            dips = full[0, 0] > 0 and np.linalg.det(full) > \
                1e-9 * np.linalg.det(flat)
            try:
                step = -np.linalg.solve(full if dips else flat, goal)
            except np.linalg.LinAlgError:
                return None
            if not np.isfinite(step).all():
                return None
            step /= max(1.0, np.abs(step / size).max() / 0.1)
            at = at + step
            if (np.abs(step) < 1e-11 * size).all():
                break
        else:
            return None
        if not dips or ((at < low - size) | (at > high + size)).any():
            return None
        return Foot(t, k, at, skin.place(*at))

    def _expected(self, foot, point, after):
        """Where the foot goes when its point moves, by its slope."""
        skin = self.skins[foot.k]
        du, dv = (array(d) for d in skin.slopes.first(*foot.at))
        uu, uv, vv = (array(d) for d in skin.slopes.second(*foot.at))
        arm = foot.place - point
        full = np.array(((du @ du + arm @ uu, du @ dv + arm @ uv),
                         (du @ dv + arm @ uv, dv @ dv + arm @ vv)))
        step = np.linalg.solve(full, np.array((du @ after, dv @ after)))
        return step, du * step[0] + dv * step[1]

    def _next(self, foot, way, t):
        """The foot at t, if it can be told from the one before."""
        here, there = way(foot.t), way(t)
        try:
            step, move = self._expected(foot, here, there - here)
            new = self._at(t, foot.k, foot.at + step, there)
        except (*KERNEL_ERRORS, np.linalg.LinAlgError):
            return None
        if new is None:
            return None
        moved = new.place - foot.place
        size = np.linalg.norm(moved)
        if np.linalg.norm(moved - move) > 0.25 * size + 1e-9 * self.size:
            return None
        turn = cross(self.skins[foot.k].normal(*foot.at),
                     self.skins[foot.k].normal(*new.at))
        return new if np.linalg.norm(turn) < 0.35 else None

    def _go(self, foot, way, until):
        """(feet up to until, how it ended): "" where it gets there,
        "border", or "lost"."""
        out, step = [], until - foot.t
        least = 1e-10 * abs(step) + 1e-14
        while foot.t != until:
            t = foot.t + step
            if (until - t) * step <= 0:
                t = until
            new = self._next(foot, way, t)
            if new is None:
                new = self._over_a_pole(foot, way, t)
            if new is None:
                step /= 2
                if abs(step) < least:
                    return out, "lost"
                continue
            if not self._inside(new):
                if not self.beyond:
                    last = self._border(foot, new, way)
                    if last is not None:
                        out.append(last)
                    return out, "border"
                self.left.append((new.t, new.place))
            out.append(new)
            foot, step = new, 2 * step
        return out, ""

    def _over_a_pole(self, foot, way, t):
        """The next foot, where the parameters say nothing about the way:
        at the pole of a ball."""
        skin = self.skins[foot.k]
        du, dv = (array(d) for d in skin.slopes.first(*foot.at))
        if np.linalg.norm(cross(du, dv)) > 0.1 * self._usual(skin):
            return None
        here, there = way(foot.t), way(t)
        new = self.nearest(t, there)
        if new is None or new.k != foot.k:
            return None
        moved = np.linalg.norm(new.place - foot.place)
        if moved > 4.0 * np.linalg.norm(there - here) + 1e-9 * self.size or \
                moved > 0.05 * self.size:
            return None
        return new

    @staticmethod
    def _usual(skin):
        """The size of the surface's cells in the middle."""
        du, dv = (array(d) for d in skin.slopes.first(
            *skin.range.mean(axis=1)))
        return np.linalg.norm(cross(du, dv))

    def _between(self, a, b, way):
        """The foot half-way between two others, or None."""
        t = (a.t + b.t) / 2
        new = self._next(a, way, t) or self._next(b, way, t)
        if new is None:
            new = self.nearest(t, way(t))
            far = np.linalg.norm(a.place - b.place)
            if new is not None and max(
                    np.linalg.norm(new.place - x.place)
                    for x in (a, b)) > far:
                new = None
        return new

    def _border(self, inner, outer, way):
        """The last foot on the face, between one on it and one beside."""
        last = None
        for _ in range(60):
            t = (inner.t + outer.t) / 2
            if t in (inner.t, outer.t):
                break
            new = self._next(inner, way, t) or self._next(outer, way, t)
            if new is None:
                break
            if self._inside(new):
                inner = last = new
            else:
                outer = new
        return last

    def lines(self, way, stops):
        """The lines that the foot of way(t) draws, as lists of feet, each
        on one face. stops: places of t to look at, the ends among them."""
        out, now = [], None
        for before, t in zip([None, *stops], stops):
            while True:
                if now is None:
                    foot = self.nearest(t, way(t))
                    if foot is None:
                        break
                    now = [foot]
                    if before is not None:  # since when?
                        back, _why = self._go(foot, way, before)
                        now = back[::-1] + now
                    break
                more, why = self._go(now[-1], way, t)
                now += more
                if not why:
                    break
                out.append(now)
                last, now = now[-1], None
                step = 1e-6 * (stops[-1] - stops[0])
                if why == "border" and last.t + step < t:
                    # on the next face?
                    on = last.t + step
                    foot = self.nearest(on, way(on), last.place) if \
                        len(self.faces) > 1 or self._turns(last) else None
                    if foot is not None:
                        start = Foot(last.t, foot.k, foot.at, last.place)
                        now = [start, foot]
                        continue
        if now:
            out.append(now)
        return [line for line in out if len(line) > 1 and max(
            np.linalg.norm(foot.place - line[0].place)
            for foot in line) > 1e-6 * self.size]

    def _turns(self, foot):
        """Whether the surface is closed without repeating its parameters,
        as a spline can be."""
        surface = self.faces[foot.k].Surface
        return any(getattr(surface, f"is{n}Closed")() and not
                   getattr(surface, f"is{n}Periodic")() for n in "UV")

    def drawn(self, line, way, tolerance, closed=False):
        """The line as an edge."""
        feet = _thinned(line)
        closed = closed and np.linalg.norm(
            feet[0].place - feet[-1].place) < _SAME * self.size
        tight = [False] * (len(feet) - 1)
        for _ in range(14):
            rows = np.array([foot.place for foot in feet])
            at = np.concatenate(([0.0], np.cumsum(np.linalg.norm(
                np.diff(rows, axis=0), axis=1))))
            curve = Line(at[:-1], rows[:-1], at[-1]) if closed and \
                len(feet) > 4 else Line(at, rows)
            out, good, more = [feet[0]], [], False
            for i, (a, b) in enumerate(zip(feet, feet[1:])):
                middle = None
                if not tight[i]:
                    middle = self._between(a, b, way)
                if middle is not None:
                    miss = self._miss(curve, at[i], at[i + 1], middle.place)
                    if miss > tolerance and len(feet) < _MOST:
                        out.append(middle)
                        good += [False, False]
                        more = True
                    else:
                        good.append(True)
                else:
                    good.append(True)
                out.append(b)
            if not more:
                break
            # a place more also moves the curve beside it
            tight = [all(good[max(i - 2, 0):i + 3])
                     for i in range(len(good))]
            feet = out
        return _edge(at, rows, curve, closed and len(feet) > 4)

    @staticmethod
    def _miss(curve, a, b, place):
        """How far a place is from the curve between two others."""
        s = (a + b) / 2
        for _ in range(3):
            arm, slope = place - curve(s), curve(s, 1)
            s = min(max(s + arm @ slope / max(slope @ slope, 1e-300), a), b)
        return np.linalg.norm(place - curve(s))


def _thinned(line):
    """Without feet that are all but one with their neighbour, as the last
    ones before an end are."""
    way = sum(np.linalg.norm(b.place - a.place)
              for a, b in zip(line, line[1:]))
    out = [line[0]]
    for foot in line[1:-1]:
        if np.linalg.norm(foot.place - out[-1].place) > 1e-4 * way:
            out.append(foot)
    while len(out) > 1 and np.linalg.norm(
            line[-1].place - out[-1].place) < 1e-4 * way:
        out.pop()
    return out + [line[-1]]


def _edge(at, rows, curve, closed):
    points = [App.Vector(*row) for row in rows]
    far = np.linalg.norm(rows[-1] - rows[0])
    straight = (rows[-1] - rows[0]) / max(far, 1e-300)
    off = rows - rows[0]
    if far > 1e-9 and np.linalg.norm(
            off - np.outer(off @ straight, straight), axis=1).max() < 1e-9:
        return Part.makeLine(points[0], points[-1])
    spline = Part.BSplineCurve()
    if closed:
        spline = smooth_spline.through(
            points[:-1], closed=True, params=[float(s) for s in at])
    elif len(points) == 2:
        spline.interpolate(points)
    else:
        spline.interpolate(
            points, PeriodicFlag=False, Parameters=[float(s) for s in at],
            InitialTangent=App.Vector(*unit(curve(at[0], 1))),
            FinalTangent=App.Vector(*unit(curve(at[-1], 1))), Scale=False)
    return spline.toShape()


def _places(edge):
    """Where to look at an edge: in each span of a spline, at the joints."""
    first, last = edge.ParameterRange
    inner = [k for k in getattr(edge.Curve, "getKnots", list)()
             if first + 1e-9 * (last - first) < k
             < last - 1e-9 * (last - first)]
    ends = [first, *inner, last]
    each = max(2, -(-_LOOKS // (len(ends) - 1)))
    return [float(t) for a, b in zip(ends, ends[1:])
            for t in np.linspace(a, b, each + 1)[:-1]] + [float(last)]


def laid(edges, faces, tolerance, beyond=False):
    """(edges on the faces under these ones, the Feet)."""
    feet = Feet(faces, beyond)
    out = []
    for edge in edges:
        if edge.Degenerated:
            continue

        def way(t, edge=edge):
            return array(edge.valueAt(t))
        places = _places(edge)
        lines = feet.lines(way, places)
        round_ = edge.isClosed() and len(lines) == 1 and \
            lines[0][0].t == places[0] and lines[0][-1].t == places[-1]
        out += [feet.drawn(line, way, tolerance, round_) for line in lines]
    return out, feet
