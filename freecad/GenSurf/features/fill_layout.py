"""Where the ring of a Fill lies in the plane of the two parameters.

* Flat: as the ring looks from the side from which it covers the most area.
  The best choice where the ring can be laid flat without crossing itself.
* Square: four sides become the four borders of a rectangle, so that the
  result is a surface with four sides of its own, not one that is cut.
* Round: the corners on a circle, for a ring that cannot be laid flat.

Everything is in units of the size of the ring, around its middle.
"""

import math

import numpy as np

from .fill_ring import unit

_DENSE = 48        # points of a side, for its outline
_STEEP = 0.34      # an edge seen shorter than this (70 degrees) is too steep
_ROOM = 0.06       # around the ring, of its size
_SEEN = 0.3        # a corner seen flatter than this may turn either way
_REAL = 25.0       # degrees: the ring turns this much at a real corner


def left(way):
    return np.stack((-way[..., 1], way[..., 0]), axis=-1)


def newell(points):
    """Normal to the area a closed line of points goes around, as long as
    that area is large."""
    return 0.5 * np.cross(points, np.roll(points, -1, axis=0)).sum(axis=0)


def _crosses(a, b, c, d):
    """Do the segments a-b (n) and c-d (m) cross? (n, m)"""
    def side(p, q, r):
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - \
            (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])
    a, b = a[:, None], b[:, None]
    c, d = c[None], d[None]
    return (side(a, b, c) * side(a, b, d) < 0) & \
        (side(c, d, a) * side(c, d, b) < 0)


def inside(lines, places):
    """Which places are inside an odd number of the closed lines."""
    out = np.zeros(len(places), bool)
    for line in lines:
        a, b = line, np.roll(line, -1, axis=0)
        for start in range(0, len(places), 4096):
            p = places[start:start + 4096, None]
            cut = (a[:, 1] > p[..., 1]) != (b[:, 1] > p[..., 1])
            rise = np.where(a[:, 1] == b[:, 1], 1.0, b[:, 1] - a[:, 1])
            x = a[:, 0] + (b[:, 0] - a[:, 0]) * (p[..., 1] - a[:, 1]) / rise
            out[start:start + 4096] ^= \
                (cut & (p[..., 0] < x)).sum(axis=1) % 2 == 1
    return out


class Layout:
    """at(side, shares): places in the plane and the unit way into the patch
    there. lines: the rings there, as points."""
    trimmed = True
    flat = False

    def __init__(self, loops):
        self.loops = loops
        shares = np.arange(_DENSE) / _DENSE
        self.lines = [np.concatenate([self.at(s, shares)[0] for s in loop])
                      for loop in loops]
        every = np.concatenate(self.lines)
        self.low, self.high = every.min(axis=0), every.max(axis=0)
        room = _ROOM * (self.high - self.low).max()
        self.low, self.high = self.low - room, self.high + room

    def inside(self, places):
        return inside(self.lines, places)


class Flat(Layout):
    flat = True

    def __init__(self, loops, size, middle, normal):
        self.size, self.middle = size, middle
        self.normal = normal
        longest = max((s for loop in loops for s in loop),
                      key=lambda s: np.linalg.norm(s.ends[1] - s.ends[0]))
        way = longest.ends[1] - longest.ends[0]
        way = way - (way @ normal) * normal
        if np.linalg.norm(way) < 1e-3 * size:
            way = np.eye(3)[np.argmin(np.abs(normal))]
            way = way - (way @ normal) * normal
        first = unit(way)
        self.axes = np.array((first, np.cross(normal, first)))
        self._steepest = 1.0
        super().__init__(loops)

    def project(self, points):
        return (points - self.middle) @ self.axes.T / self.size

    def at(self, side, shares):
        points, tangents = side.line(shares)
        seen = tangents @ self.axes.T
        self._steepest = min(self._steepest,
                             float(np.linalg.norm(seen, axis=1).min()))
        return self.project(points), left(unit(seen))

    def usable(self):
        """Is every ring seen at a fair angle, and does none cross itself or
        another?"""
        if self._steepest < _STEEP:
            return False
        starts = np.concatenate(self.lines)
        stops = np.concatenate([np.roll(x, -1, axis=0) for x in self.lines])
        return not _crosses(starts, stops, starts, stops).any()


class Square(Layout):
    trimmed = False

    def __init__(self, loop, groups, size):
        """groups: the sides of the ring, between its four corners."""
        lengths = [sum(s.length for s in g) for g in groups]
        self.box = np.array(((lengths[0] + lengths[2]) / 2,
                             (lengths[1] + lengths[3]) / 2)) / size
        a, b = self.box
        rim = np.array(((0, 0), (a, 0), (a, b), (0, b)), float)
        self._where = {}
        for k, group in enumerate(groups):
            start, stop, gone = rim[k], rim[(k + 1) % 4], 0.0
            for side in group:
                low = start + (stop - start) * gone / lengths[k]
                gone += side.length
                high = start + (stop - start) * gone / lengths[k]
                self._where[id(side)] = low, high
        super().__init__([loop])
        self.low, self.high = np.zeros(2), self.box

    def at(self, side, shares):
        low, high = self._where[id(side)]
        way = unit(high - low)
        shares = np.asarray(shares)[:, None]
        return low + shares * (high - low), \
            np.broadcast_to(left(way), (len(shares), 2))

    def inside(self, places):
        return np.ones(len(places), bool)


class Round(Layout):
    def __init__(self, loop, groups, size):
        """groups: the sides between real corners (one group without a
        corner: a whole circle)."""
        lengths = np.array([sum(s.length for s in g) for g in groups])
        total = lengths.sum()
        radius = total / size / (2 * math.pi)
        gaps = 2 * math.pi * lengths / total
        starts = np.concatenate(([0.0], np.cumsum(gaps)))
        count = len(groups)
        #: how much of the circle's turn a side keeps
        keep = {1: 1.0, 2: 0.5, 3: 0.25}.get(count, 0.0)
        self._where = {}
        for k, group in enumerate(groups):
            gone = 0.0
            for side in group:
                share = side.length / lengths[k]
                self._where[id(side)] = (starts[k], gaps[k], keep * gaps[k],
                                         gone, share, radius)
                gone += share
        super().__init__([loop])

    def at(self, side, shares):
        start, gap, turn, gone, share, radius = self._where[id(side)]
        x = gone + share * np.asarray(shares)
        ends = [radius * np.array((math.cos(a), math.sin(a)))
                for a in (start, start + gap)]
        chord = ends[1] - ends[0]
        if turn < 1e-6:
            way = unit(chord)
            return ends[0] + x[:, None] * chord, \
                np.broadcast_to(left(way), (len(x), 2))
        if gap > 2 * math.pi - 1e-9:
            angle = start + gap * x
            out = np.stack((np.cos(angle), np.sin(angle)), axis=-1)
            return radius * out, -out
        bow = np.linalg.norm(chord) / (2 * math.sin(turn / 2))
        aim = math.atan2(chord[1], chord[0]) - math.pi / 2
        angle = aim + turn * (x - 0.5)
        out = np.stack((np.cos(angle), np.sin(angle)), axis=-1)
        middle = (ends[0] + ends[1]) / 2 - bow * math.cos(turn / 2) * \
            np.array((math.cos(aim), math.sin(aim)))
        return middle + bow * out, -out


def split_at_corners(loop, found):
    """The sides between the real corners of a ring, from a corner on."""
    real = [k for k, c in enumerate(found) if c.turn > _REAL]
    if not real:
        return [loop]
    first = real[0] + 1
    order = loop[first:] + loop[:first]
    ends = [(k - first) % len(loop) for k in real[1:]] + [len(loop) - 1]
    groups, start = [], 0
    for end in sorted(ends):
        groups.append(order[start:end + 1])
        start = end + 1
    return groups


def four_sides(loop, found, normal):
    """The four sides of a ring that is fit for a surface with four borders
    of its own, or None. normal: to the area in the ring."""
    groups = split_at_corners(loop, found)
    if len(groups) != 4:
        return None
    turns = []
    for corner in found:
        if corner.turn > _REAL:
            if not 30.0 < corner.turn < 150.0:
                return None
            turns.append(corner.way @ normal)
    if min(turns) < -_SEEN and max(turns) > _SEEN:
        return None    # one of them points inwards
    lengths = [sum(s.length for s in g) for g in groups]
    for a, b in ((0, 2), (1, 3)):
        if not 0.2 < lengths[a] / lengths[b] < 5.0:
            return None
    return groups
