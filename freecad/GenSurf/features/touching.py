"""Circles in a plane that touch curves.

Seen in the plane, the centre of a circle of a given radius that touches a
curve lies on the curve's offset, on one side or the other. Where the offsets
of two curves cross, a circle touches both. The crossings are first found
between the offsets as polylines, then with Newton's method on the curves
themselves.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .skin import array

_LEAST, _MOST = 64, 600     # places looked at along a curve


def turned(v):
    """Vectors in the plane, a quarter turn to the left."""
    return np.stack((-v[..., 1], v[..., 0]), axis=-1)


class Plane:
    """Places in space as two numbers, and back."""

    def __init__(self, position, normal):
        place = App.Rotation(App.Vector(0, 0, 1), normal)
        self.origin = array(position)
        self.x, self.y = (array(place.multVec(App.Vector(*v)))
                          for v in ((1, 0, 0), (0, 1, 0)))
        self.normal = App.Vector(normal)
        self.normal.normalize()
        self.axes = np.stack((self.x, self.y), axis=1)

    def flat(self, vector):
        return (array(vector) - self.origin) @ self.axes

    def way(self, vector):
        return array(vector) @ self.axes

    def place(self, pair):
        return App.Vector(*(self.origin + self.axes @ np.asarray(pair)))

    def height(self, vector):
        return float((array(vector) - self.origin) @ array(self.normal))


class Seen:
    """An edge as it looks in the plane."""

    def __init__(self, edge, plane):
        self.curve, self.plane = edge.Curve, plane
        self.first, self.last = edge.ParameterRange
        self.closed = edge.isClosed()
        inner = [k for k in getattr(self.curve, "getKnots", list)()
                 if self.first < k < self.last]
        ends = [self.first, *inner, self.last]
        each = min(max(4, math.ceil(_LEAST / (len(ends) - 1))),
                   max(1, _MOST // (len(ends) - 1)))
        self.at = np.concatenate([np.linspace(a, b, each + 1)[:-1] for a, b
                                  in zip(ends, ends[1:])] + [[self.last]])
        both = [self.along(t) for t in self.at]
        self.points, self.ways = (np.array(x) for x in zip(*both))

    def along(self, t, order=1):
        found = self.curve.getD1(t) if order == 1 else self.curve.getD2(t)
        return (self.plane.flat(found[0]),
                *(self.plane.way(d) for d in found[1:]))

    def offset(self, distance):
        """Places and slopes of the curve this far to its left, where it is
        looked at."""
        size = np.linalg.norm(self.ways, axis=1)
        size[size < 1e-12] = np.inf
        return self.points + distance * turned(self.ways) / size[:, None]

    def centre(self, t, distance):
        """(where the centre is, how it moves with t)."""
        point, way, bend = self.along(t, 2)
        size = math.hypot(*way)
        left = turned(way) / size
        # the normal turns by the curvature
        k = float(turned(way) @ bend) / size ** 3
        return point + distance * left, way * (1.0 - distance * k)

    def holds(self, t, near=1e-9):
        loose = near * (self.last - self.first)
        return self.first - loose <= t <= self.last + loose


def _crossings(a, b):
    """(i, share, j, share) of the segments of two polylines that cross."""
    p, r = a[:-1], np.diff(a, axis=0)
    q, s = b[:-1], np.diff(b, axis=0)
    cross = r[:, None, 0] * s[None, :, 1] - r[:, None, 1] * s[None, :, 0]
    gap = q[None] - p[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (gap[..., 0] * s[None, :, 1] - gap[..., 1] * s[None, :, 0]) / cross
        u = (gap[..., 0] * r[:, None, 1] - gap[..., 1] * r[:, None, 0]) / cross
    # a little past the ends: what is there ends up on one of them
    loose = 0.05
    hit = (t > -loose) & (t < 1 + loose) & (u > -loose) & (u < 1 + loose)
    return [(i, t[i, j], j, u[i, j]) for i, j in np.argwhere(hit)]


class Touch:
    """A circle that touches two curves: centre in the plane, the
    parameters where it touches, and on which side of each curve it is."""

    def __init__(self, centre, radius, at, sides):
        self.centre, self.radius = centre, radius
        self.at, self.sides = at, sides


def with_radius(one, two, radius):
    """All circles of a radius that touch two curves, in an order that only
    depends on the sides and on where along the first curve they are."""
    out = []
    size = max(np.ptp(one.points, axis=0).max(),
               np.ptp(two.points, axis=0).max(), radius)
    for sides in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        far = [side * radius for side in sides]
        found = []
        for i, x, j, y in _crossings(one.offset(far[0]), two.offset(far[1])):
            s = one.at[i] + x * (one.at[i + 1] - one.at[i])
            t = two.at[j] + y * (two.at[j + 1] - two.at[j])
            hit = _solved(one, two, s, t, far, size)
            if hit is None:
                continue
            s, t, centre = hit
            if not (one.holds(s) and two.holds(t)):
                continue
            if all(np.linalg.norm(centre - c.centre) > 1e-7 * size or
                   abs(c.at[0] - s) > 1e-6 * (one.last - one.first)
                   for c in found):
                found.append(Touch(centre, radius, (s, t), sides))
        out += sorted(found, key=lambda c: c.at[0])
    return out


def _solved(one, two, s, t, far, size):
    for _ in range(40):
        try:
            p, dp = one.centre(s, far[0])
            q, dq = two.centre(t, far[1])
            step = np.linalg.solve(np.stack((dp, -dq), axis=1), q - p)
        except (np.linalg.LinAlgError, ZeroDivisionError, Part.OCCError):
            return None
        if not np.isfinite(step).all():
            return None
        most = max(abs(step[0]) / (one.last - one.first),
                   abs(step[1]) / (two.last - two.first))
        step /= max(1.0, most / 0.1)
        s, t = s + step[0], t + step[1]
        if most < 1e-14:
            break
    for curve, x in ((one, s), (two, t)):
        if not curve.holds(x, 0.2):
            return None
    s = float(np.clip(s, one.first, one.last)) if one.holds(s) else s
    t = float(np.clip(t, two.first, two.last)) if two.holds(t) else t
    p, q = one.centre(s, far[0])[0], two.centre(t, far[1])[0]
    return (s, t, p) if np.linalg.norm(p - q) < 1e-9 * size else None
