"""Where on a shape a measure is largest.

The largest value is inside a face, on an edge or at a corner. Inside a
face and along an edge the measure is first looked at in many places; from
each place that is higher than its neighbours Newton's method, or a search
between the neighbours, goes to the top. What ties with the best value is
kept too: a whole face or edge that is level, a level line across a face
(the top of a lying cylinder), and single points.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS
from .skin import Skin, array

_LEVEL = 1e-6    # mm: differences that do not count
_GOLDEN = (math.sqrt(5.0) - 1.0) / 2.0


class Along:
    """Height along a direction."""

    def __init__(self, direction, sign=1):
        self.way = direction / np.linalg.norm(direction) * sign

    def __call__(self, places):
        return places @ self.way

    def slope(self, _place):
        return self.way

    def most(self, corners):
        """No place in a box is higher than this."""
        return float((corners @ self.way).max())


class Away:
    """Distance from a point, an axis or a plane. square: what takes away
    the directions in which the reference is endless."""

    def __init__(self, point, square, sign=1):
        self.point, self.square, self.sign = point, square, sign

    def __call__(self, places):
        return self.sign * np.linalg.norm(
            (places - self.point) @ self.square, axis=-1)

    def slope(self, place):
        arm = (place - self.point) @ self.square
        far = np.linalg.norm(arm)
        return self.sign * arm / far if far > 1e-12 else np.zeros(3)

    def most(self, corners):
        return float(self(corners).max()) if self.sign > 0 else np.inf


class Around:
    """Angle around an axis, from -180 to 180 degrees, as the length of
    an arc whose radius is size."""

    def __init__(self, point, axis, start, size, sign=1):
        self.point, self.x = point, start
        self.y, self.axis = np.cross(axis, start), axis
        self.size, self.sign = size, sign

    def __call__(self, places):
        arms = places - self.point
        turn = np.arctan2(arms @ self.y, arms @ self.x)
        return self.sign * self.size * turn

    def slope(self, place):
        arm = place - self.point
        arm = arm - self.axis * (arm @ self.axis)
        far = arm @ arm
        return self.sign * self.size * np.cross(self.axis, arm) / far \
            if far > 1e-18 else np.zeros(3)

    def most(self, _corners):
        return np.inf


def _corners(shape):
    box = shape.BoundBox
    return np.array([(x, y, z) for x in (box.XMin, box.XMax)
                     for y in (box.YMin, box.YMax)
                     for z in (box.ZMin, box.ZMax)])


def _stops(curve, first, last, each, least):
    """Parameters to look at: some in each span of a spline."""
    knots = [k for k in getattr(curve, "getKnots", list)()
             if first < k < last]
    ends = [first, *knots, last]
    each = max(each, math.ceil(least / (len(ends) - 1)))
    return np.concatenate([np.linspace(a, b, each + 1)[:-1]
                           for a, b in zip(ends, ends[1:])] + [[last]])


class _EdgeTop:
    def __init__(self, edge, measure):
        self.edge = edge
        stops = _stops(edge.Curve, edge.FirstParameter, edge.LastParameter,
                       10, 90)
        self.places = np.array([array(edge.valueAt(t)) for t in stops])
        self.values = measure(self.places)
        self.found = []   # (value, place)
        v = self.values
        for i in range(len(v)):
            if (i and v[i - 1] > v[i]) or \
                    (i + 1 < len(v) and v[i + 1] > v[i]):
                continue
            place = self._climbed(measure, stops[max(i - 1, 0)],
                                  stops[min(i + 1, len(v) - 1)])
            best = float(measure(place))
            self.found.append((best, place) if best > v[i]
                              else (float(v[i]), self.places[i]))
        self.best = max(x[0] for x in self.found)
        self.level = self.best - v.min() < _LEVEL

    def _climbed(self, measure, a, b):
        def at(t):
            place = array(self.edge.valueAt(t))
            return float(measure(place)), place
        c, d = b - _GOLDEN * (b - a), a + _GOLDEN * (b - a)
        (fc, _p), (fd, _q) = at(c), at(d)
        for _ in range(48):
            if fc > fd:
                b, d, fd = d, c, fc
                c = b - _GOLDEN * (b - a)
                fc = at(c)[0]
            else:
                a, c, fc = c, d, fd
                d = a + _GOLDEN * (b - a)
                fd = at(d)[0]
        return at((a + b) / 2)[1]


class _FaceTop:
    def __init__(self, face, measure):
        self.face, self.measure, self.skin = face, measure, Skin(face)
        surface = face.Surface
        stops = []
        for axis, name in enumerate("UV"):
            low, high = self.skin.range[axis]
            knots = getattr(surface, f"get{name}Knots", list)()
            ends = [low, *[k for k in knots if low < k < high], high]
            each = max(min(8, math.ceil(120 / (len(ends) - 1))),
                       math.ceil(24 / (len(ends) - 1)))
            stops.append(np.concatenate(
                [np.linspace(a, b, each + 1)[:-1]
                 for a, b in zip(ends, ends[1:])] + [[high]]))
        places = np.array([[array(surface.value(u, v)) for v in stops[1]]
                           for u in stops[0]])
        self.values = measure(places)
        self.found = []   # (value, place, parameters)
        v = np.pad(self.values, 1, constant_values=-np.inf)
        around = [v[1 + i:v.shape[0] - 1 + i, 1 + j:v.shape[1] - 1 + j]
                  for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]
        tops = np.argwhere(self.values >= np.max(around, axis=0))
        if len(tops) > 60:   # level: a few stand for all
            tops = tops[np.linspace(0, len(tops) - 1, 60).astype(int)]
        apart = np.array([np.diff(s).max() for s in stops])
        for i, j in tops:
            at = self._top(np.array((stops[0][i], stops[1][j])), apart)
            if at is not None and self.skin.inside(*at, near=1e-7):
                place = self.skin.place(*at)
                self.found.append((float(measure(place)), place, at))
        self.best = max((x[0] for x in self.found), default=-np.inf)

    def _gradient(self, at):
        du, dv = (array(d) for d in self.skin.slopes.first(*at))
        way = self.measure.slope(self.skin.place(*at))
        return np.array((way @ du, way @ dv))

    def _top(self, at, apart):
        """The top near a place, whose neighbours are so far apart."""
        near, left = self._searched(at, apart, 1.0 / 16)
        at = self._climbed(near)
        if at is None or float(self.measure(self.skin.place(*at))) < \
                float(self.measure(self.skin.place(*near))) - _LEVEL:
            # not as even as Newton's method wants it: a slower way
            at = self._searched(near, left, 1e-9)[0]
        return at

    def _searched(self, at, apart, until):
        """Towards the highest neighbour, with steps that get shorter down
        to a share of what they were: (place, the last steps)."""
        low, high = self.skin.range.T
        best, step = float(self.measure(self.skin.place(*at))), apart
        ways = [np.array((i, j)) for i in (-1, 0, 1) for j in (-1, 0, 1)
                if i or j]
        for _ in range(200):
            if (step <= until * apart).all():
                break
            around = [np.clip(at + step * way, low, high) for way in ways]
            values = self.measure(np.array(
                [self.skin.place(*x) for x in around]))
            k = int(np.argmax(values))
            if values[k] > best:
                best, at = float(values[k]), around[k]
            else:
                step = step / 2
        return at, step

    def _climbed(self, at):
        """Newton's method for a level place, or None."""
        sizes = np.ptp(self.skin.range, axis=1)
        low, high = self.skin.range.T
        start = float(self.measure(self.skin.place(*at)))
        try:
            for _ in range(25):
                g = self._gradient(at)
                bend = np.empty((2, 2))
                for k in range(2):
                    h = np.zeros(2)
                    h[k] = 1e-5 * sizes[k]
                    bend[:, k] = (self._gradient(at + h)
                                  - self._gradient(at - h)) / (2 * h[k])
                # in shares of the range, so that both count the same
                scaled = bend * sizes[:, None] * sizes[None, :]
                step = np.linalg.lstsq(scaled, -g * sizes, rcond=1e-9)[0]
                step /= max(1.0, np.abs(step).max() / 0.1)
                at = at + step * sizes
                if ((at < low - 0.2 * sizes) | (at > high + 0.2 * sizes)
                        ).any():
                    return None   # the top is outside this face
                if np.abs(step).max() < 1e-12:
                    break
            value = float(self.measure(self.skin.place(*at)))
        except (*KERNEL_ERRORS, np.linalg.LinAlgError):
            return None
        return at if value >= start - _LEVEL else None

    def line(self, at):
        """The level line of the surface through a top, if there is one."""
        for axis in (0, 1):
            over = self.skin.range[axis]
            ends = []
            for x in over:
                end = np.array(at)
                end[axis] = x
                ends.append(end)
            places = np.array([self.skin.place(*(
                ends[0] + (ends[1] - ends[0]) * s))
                for s in np.linspace(0, 1, 17)])
            values = self.measure(places)
            if np.ptp(values) < _LEVEL and np.linalg.norm(
                    np.diff(places, axis=0), axis=1).sum() > 1e-4:
                iso = self.face.Surface.vIso(at[1]) if axis == 0 else \
                    self.face.Surface.uIso(at[0])
                line = iso.toShape(*over)
                return [e for e in self.face.common(line).Edges
                        if e.Length > 1e-5]
        return []


def highest(shape, measure):
    """(value, [shapes]) of everything that ties for the largest value."""
    points = [(float(measure(array(v.Point))), array(v.Point))
              for v in shape.Vertexes]
    best = max((v for v, _p in points), default=-np.inf)
    edges, faces = [], []
    for part, kind, kept in (
            *((e, _EdgeTop, edges) for e in _once(shape.Edges)),
            *((f, _FaceTop, faces) for f in shape.Faces)):
        if kind is _EdgeTop and part.Degenerated:
            continue
        if measure.most(_corners(part)) < best - _LEVEL:
            continue   # cannot be there
        top = kind(part, measure)
        best = max(best, top.best)
        kept.append(top)
    edges = [e for e in edges if e.best > best - _LEVEL]
    faces = [f for f in faces if f.best > best - _LEVEL]
    out = []
    for top in faces:
        whole = [e for e in top.face.Edges if not e.Degenerated]
        if top.values.min() > best - _LEVEL or (
                isinstance(top.face.Surface, Part.Plane) and all(
                    any(e.edge.isSame(w) and e.level for e in edges)
                    for w in whole)):
            out.append(top.face)
    out += [e.edge for e in edges if e.level and not any(
        e.edge.isSame(w) for f in out for w in f.Edges)]
    spots = [x for top in faces for x in top.found if x[0] > best - _LEVEL]
    for top in faces:
        for value, place, at in top.found:
            if value > best - _LEVEL and not _on(out, place):
                out += top.line(at)
    spots += [x for top in edges for x in top.found if x[0] > best - _LEVEL]
    spots += [x for x in points if x[0] > best - _LEVEL]
    for spot in spots:
        if not _on(out, spot[1]):
            out.append(Part.Vertex(App.Vector(*spot[1])))
    return best, out


def _once(edges):
    out = {}
    for edge in edges:
        if not any(edge.isSame(e) for e in out.get(edge.hashCode(), ())):
            out.setdefault(edge.hashCode(), []).append(edge)
    return [e for group in out.values() for e in group]


def _on(shapes, place):
    spot = Part.Vertex(App.Vector(*place))
    return any(s.distToShape(spot)[0] < 1e-4 for s in shapes)
