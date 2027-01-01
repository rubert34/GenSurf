"""Curvature along lines: of curves, and of lines on surfaces.

The curvature of a line on a surface is worked out from the surface itself
at each place, not from the line: a section is an approximation, good
enough to say where, but its bends are noisy.

* On a plane section: the curvature of that section, in its plane.
* On the surface's own lines: how much the surface bends along them, along
  its normal. A flat face shows nothing, however its lines run.

Lines are put together from face to face, also where faces are not joined,
to compare the two sides of each place where they meet.
"""

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS
from .continuation import Slopes

_LINES_TURN = 45.0    # degrees: a surface line goes on into another
SMOOTH = 10.0         # degrees: more than that is meant to be an edge
_NEXT = 1e-4          # of the size: ends that are the same place
_MORE = 4             # places per tooth to measure lengths with
_BEND = 15.0          # degrees from one tooth to the next, at most
_TINY = 1e-9


def _array(vector):
    return np.array((vector.x, vector.y, vector.z))


def _unit(vector):
    length = np.linalg.norm(vector)
    return vector / length if length > _TINY else vector


class Stretch:
    """A piece of a line without a joint. ``curve`` gives the places;
    ``bend_at(t, place)`` the curvature there, a vector towards the centre,
    and the direction of the line."""

    def __init__(self, curve, first, last, bend_at):
        self.curve, self._bend_at = curve, bend_at
        self.first, self.last = first, last
        self.length = curve.length(first, last)
        self.points = self.bends = self.ways = None

    def at(self, t):
        place = self.curve.value(t)
        bend, way = self._bend_at(t, place)
        return _array(place), bend, way

    def sample(self, spacing):
        """Teeth at even distances, both ends included; closer in a small
        bend."""
        count = max(int(round(self.length / spacing)), 2) + 1
        ts = np.linspace(self.first, self.last, max(_MORE * count, 24))
        steps = np.diff([_array(self.curve.value(t)) for t in ts], axis=0)
        sizes = np.linalg.norm(steps, axis=1)
        along = np.concatenate(([0.0], np.cumsum(sizes)))
        ways = steps / np.maximum(sizes, 1e-300)[:, None]
        turn = np.degrees(np.arccos(np.clip(
            (ways[1:] * ways[:-1]).sum(axis=1), -1, 1))).sum()
        count = max(count, min(int(turn / _BEND), 200) + 2)
        self.ts = np.interp(np.linspace(0, along[-1], count), along, ts)
        found = [self.at(t) for t in self.ts]
        self.points, self.bends, self.ways = (
            np.array(column) for column in zip(*found))

    def reverse(self):
        for name in ("ts", "points", "bends", "ways"):
            setattr(self, name, getattr(self, name)[::-1])
        self.ways = -self.ways

    def peak(self):
        """(curvature, place) where it bends most."""
        sizes = np.linalg.norm(self.bends, axis=1)
        i = int(sizes.argmax())
        low, high = self.ts[max(i - 1, 0)], self.ts[
            min(i + 1, len(self.ts) - 1)]
        best = sizes[i], self.points[i]
        for _ in range(4):   # closer and closer
            ts = np.linspace(low, high, 9)
            tries = [self.at(t) for t in ts]
            sizes = [np.linalg.norm(bend) for _p, bend, _w in tries]
            i = int(np.argmax(sizes))
            if sizes[i] > best[0]:
                best = sizes[i], tries[i][0]
            low, high = ts[max(i - 1, 0)], ts[min(i + 1, 8)]
        return float(best[0]), best[1]


# -- curves -----------------------------------------------------------------


def of_edge(edge):
    """An edge with its own curvature."""
    curve = edge.Curve

    def bend_at(t, _place):
        d1 = _array(edge.derivative1At(t))
        speed = np.linalg.norm(d1)
        if speed < _TINY:
            return np.zeros(3), np.zeros(3)
        way = d1 / speed
        d2 = _array(edge.derivative2At(t))
        return (d2 - way * (way @ d2)) / speed ** 2, way
    return Stretch(curve, edge.FirstParameter, edge.LastParameter, bend_at)


# -- lines on surfaces ------------------------------------------------------


class _Skin:
    """A face, for the curvature along a line on it."""

    def __init__(self, face):
        self.face, self.surface = face, face.Surface
        self.slopes = Slopes(self.surface)
        self.range = np.array(face.ParameterRange).reshape(2, 2)
        self._near = 1e-4 * face.BoundBox.DiagonalLength
        self._last = None

    def parameter(self, place):
        """(u, v) of a place. Places come one after the other, so the
        search starts where the last one was."""
        if self._last is not None:
            at, goal = self._last, _array(place)
            for _ in range(5):
                miss = goal - _array(self.surface.value(*at))
                du, dv = (_array(d) for d in self.slopes.first(*at))
                e, f, g = du @ du, du @ dv, dv @ dv
                det, p, q = e * g - f * f, miss @ du, miss @ dv
                if det < 1e-12 * e * g or det < 1e-300:
                    break
                step = np.array(((g * p - f * q) / det,
                                 (e * q - f * p) / det))
                at = at + step
                if (np.abs(step) > 0.1 * np.ptp(self.range, axis=1)).any():
                    break
                if (np.abs(step) < 1e-9 * np.ptp(self.range, axis=1)).all():
                    low, high = self.range.T
                    if ((at < low) | (at > high)).any() or \
                            np.linalg.norm(miss) > self._near:
                        break   # near a border, or lost: the slow way
                    self._last = at
                    return at
        self._last = np.array(self.surface.parameter(place))
        return self._last

    def _shape(self, u, v):
        """First derivatives, normal, and how the surface leaves its
        tangent plane (the second fundamental form)."""
        middle = self.range.mean(axis=1)
        for step in (0.0, 1e-4, 1e-3, 1e-2):   # off a pole, if on one
            at = np.array((u, v)) * (1 - step) + middle * step
            du, dv = (_array(d) for d in self.slopes.first(*at))
            normal = np.cross(du, dv)
            size = np.linalg.norm(normal)
            if size > 1e-6 * max(du @ du, dv @ dv) and size > 1e-18:
                break
        normal = normal / max(size, 1e-300)
        second = [_array(d) @ normal for d in self.slopes.second(*at)]
        return du, dv, normal, second

    @staticmethod
    def _along(du, dv, second, way):
        """How much the surface bends along a direction in it."""
        e, f, g = du @ du, du @ dv, dv @ dv
        p, q = way @ du, way @ dv
        det = e * g - f * f
        if det < 1e-300:
            return 0.0
        a, b = (g * p - f * q) / det, (e * q - f * p) / det
        return second[0] * a * a + 2 * second[1] * a * b + \
            second[2] * b * b

    def section(self, edge, across):
        """A line of the face in a plane with that normal."""
        def bend_at(_t, place):
            du, dv, normal, second = self._shape(*self.parameter(place))
            way = np.cross(across, normal)
            slant = np.linalg.norm(way)
            if slant < 1e-6:   # the plane only touches the surface
                return np.zeros(3), np.zeros(3)
            way = way / slant
            inward = np.cross(way, across)   # in the plane, across the line
            return inward * (self._along(du, dv, second, way)
                             / (inward @ normal)), way
        return self._run_along(edge, bend_at)

    def own_line(self, edge, axis):
        """A line of constant v (axis 0) or u (axis 1)."""
        def bend_at(_t, place):
            du, dv, normal, second = self._shape(*self.parameter(place))
            way = _unit((du, dv)[axis])
            return normal * self._along(du, dv, second, way), way
        return self._run_along(edge, bend_at)

    @staticmethod
    def _run_along(edge, bend_at):
        """The direction that bend_at finds may be the opposite one."""
        curve = edge.Curve
        made = Stretch(curve, edge.FirstParameter, edge.LastParameter,
                       bend_at)
        at = (made.first + made.last) / 2
        ahead = _array(curve.value(at + 1e-4 * (made.last - made.first))) \
            - _array(curve.value(at))
        if made.at(at)[2] @ ahead < 0:
            def other(t, place):
                bend, way = bend_at(t, place)
                return bend, -way
            made = Stretch(curve, made.first, made.last, other)
        return made


def _edges(shape, least):
    return [e for e in shape.Edges
            if not e.Degenerated and e.Length > least]


def own_lines(faces, axes, count, least):
    """Lines of the surfaces themselves, evenly spread over each face with
    both borders. axes: 0 for lines along u, 1 for lines along v."""
    lines = []
    for face in faces:
        skin = _Skin(face)
        for axis in axes:
            along, over = skin.range[axis], skin.range[1 - axis]
            whole = getattr(face.Surface, f"is{'VU'[axis]}Closed")() and \
                np.isclose(np.ptp(over), np.ptp(np.reshape(
                    face.Surface.bounds(), (2, 2))[1 - axis]))
            for at in np.linspace(*over, count + 1)[:-1] if whole else \
                    np.linspace(*over, count):
                ends = [(x, at) if axis == 0 else (at, x) for x in along]
                try:
                    line = Part.Geom2d.Line2dSegment(*(
                        App.Base.Vector2d(*end) for end in ends)).toShape(
                            face.Surface)
                    if line.Length <= least:
                        continue
                    lines += [skin.own_line(edge, axis) for edge in
                              _edges(face.common(line), least)]
                except KERNEL_ERRORS:
                    continue   # shrunk to a point
    return lines


def sections(faces, planes, least):
    """Lines in planes, each (normal, a point of it): a list for each
    plane."""
    skins, out = [_Skin(face) for face in faces], []
    for normal, point in planes:
        across, lines = _array(normal), []
        for skin in skins:
            try:
                wires = skin.face.slice(normal, point.dot(normal))
            except KERNEL_ERRORS:
                continue
            lines += [skin.section(edge, across)
                      for wire in wires for edge in _edges(wire, least)]
        out.append(lines)
    return out


# -- put together -----------------------------------------------------------


class Joint:
    """Where two stretches meet: what changes there."""

    def __init__(self, before, after, typical):
        self.point = before.points[-1]
        turn = np.clip(before.ways[-1] @ after.ways[0], -1.0, 1.0)
        self.angle = float(np.degrees(np.arccos(turn)))
        a, b = before.bends[-1], after.bends[0]
        most = max(np.linalg.norm(a), np.linalg.norm(b))
        self.step = 0.0 if most < 1e-3 * typical else \
            float(np.linalg.norm(a - b) / most)


def chained(stretches, near, turn=180.0):
    """Lines: lists of stretches, each starting where the one before it
    ends. The one that goes on straightest is taken."""
    left, lines = list(stretches), []
    least = np.cos(np.radians(turn)) - 1e-9

    def follower(end, way):
        found = None
        for stretch in left:
            for flip in (False, True):
                i = -1 if flip else 0
                if np.linalg.norm(stretch.points[i] - end) > near:
                    continue
                ahead = way @ stretch.ways[i] * (-1 if flip else 1)
                if ahead >= least and (found is None or ahead > found[0]):
                    found = ahead, stretch, flip
        return found

    while left:
        line = [left.pop(0)]
        for _ in range(2):   # on from the end, then from the start
            while True:
                found = follower(line[-1].points[-1], line[-1].ways[-1])
                if found is None:
                    break
                _ahead, stretch, flip = found
                left.remove(stretch)
                if flip:
                    stretch.reverse()
                line.append(stretch)
            for stretch in line:
                stretch.reverse()
            line.reverse()
        lines.append(line)
    return lines


class Comb:
    """The teeth on lines, and what they say."""

    def __init__(self, lines, near):
        self.lines = lines
        pieces = [s for line in lines for s in line]
        points = np.vstack([s.points for s in pieces])
        self.size = float(np.linalg.norm(np.ptp(points, axis=0)))
        sizes = np.concatenate([np.linalg.norm(s.bends, axis=1)
                                for s in pieces])
        shares = np.concatenate([np.full(len(s.ts), s.length / len(s.ts))
                                 for s in pieces])
        #: 95 percent of the length bends less than that; a few sharp
        #: places are not to make the rest invisible
        order = np.argsort(sizes)
        upto = np.cumsum(shares[order])
        self.typical = float(sizes[order][np.searchsorted(
            upto, 0.95 * upto[-1])])
        if self.typical * self.size < 1e-6:   # mostly straight or flat
            self.typical = float(sizes.max())
        self.flat = self.typical * self.size < 1e-6
        self.joints = []
        for line in lines:
            pairs = list(zip(line, line[1:]))
            if np.linalg.norm(line[-1].points[-1]
                              - line[0].points[0]) < near:
                pairs.append((line[-1], line[0]))   # all the way round
            self.joints += [Joint(a, b, self.typical) for a, b in pairs]
        self.peak = None if self.flat else max(
            (s.peak() for s in sorted(pieces, key=lambda s: -np.linalg.norm(
                s.bends, axis=1).max())[:3]), key=lambda found: found[0])

    def scale(self):
        """Tooth length for a curvature of 1, for teeth in proportion to
        the lines."""
        return 0.0 if self.flat else 0.15 * self.size / self.typical

    def teeth(self, scale, longest):
        """For each line (starts, tips, which of them are cut short)."""
        out = []
        for line in self.lines:
            starts = np.vstack([s.points for s in line])
            arms = -scale * np.vstack([s.bends for s in line])
            sizes = np.linalg.norm(arms, axis=1)
            short = sizes > longest
            arms[short] *= (longest / sizes[short])[:, None]
            out.append((starts, starts + arms, short))
        return out

    def turning_points(self):
        """Where the lines start to bend the other way."""
        out = []
        for line in self.lines:
            for s in line:
                sizes = np.linalg.norm(s.bends, axis=1)
                clear = np.flatnonzero(sizes > 1e-3 * self.typical)
                for i, j in zip(clear, clear[1:]):
                    if s.bends[i] @ s.bends[j] < 0 and j - i < 4:
                        share = sizes[i] / (sizes[i] + sizes[j])
                        out.append(s.points[i] + share * (
                            s.points[j] - s.points[i]))
        return out

    def smooth_joints(self):
        return [j for j in self.joints if j.angle < SMOOTH]


def comb_of(groups, teeth, turn=180.0):
    """groups: lists of stretches that may go on into each other."""
    everything = [s for group in groups for s in group]
    if not everything:
        return None
    longest = max(s.length for s in everything)
    spacing = longest / teeth
    for stretch in everything:
        stretch.sample(spacing)
    points = np.vstack([s.points for s in everything])
    near = _NEXT * float(np.linalg.norm(np.ptp(points, axis=0)))
    return Comb([line for group in groups
                 for line in chained(group, near, turn)], near)
