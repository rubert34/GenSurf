"""The conic through points in a plane, with tangents at its ends.

Five conditions make a conic: each point is one, and so is each tangent.
All are linear in the six coefficients of its equation, which are found
together; the arc from the first point to the last is then written with its
apex (where the end tangents meet, which may be infinitely far) and a
weight.
"""

import numpy as np

from .base import GenSurfError
from .skin import array
from .sweep_engine import conic

_SHARPEST = -0.45   # weight of the longest arc: about 230 degrees of a circle


def _row(x, y):
    return [x * x, x * y, y * y, x, y, 1.0]


def _slope(x, y, dx, dy):
    """The gradient at a point, along a direction."""
    return [2 * x * dx, y * dx + x * dy, 2 * y * dy, dx, dy, 0.0]


def through(points, normal, first=None, last=None, where=""):
    """The arc as a curve from points[0] to points[-1], past the others in
    their order. first, last: directions of the tangents at the ends, if
    given; either way round."""
    def refused(why):
        return GenSurfError("conic-impossible", f"{why}{where}", ("Mode",))
    flat = [array(p) for p in points]
    origin, chord = flat[0], flat[-1] - flat[0]
    size = np.linalg.norm(chord)
    x_way = chord / size
    y_way = np.cross(array(normal), x_way)

    def plane(vector):
        return np.array((vector @ x_way, vector @ y_way))
    spots = [plane(p - origin) / size for p in flat]
    rows = [_row(*spot) for spot in spots]
    for way, at in ((first, spots[0]), (last, spots[-1])):
        if way is not None:
            way = plane(array(way))
            rows.append(_slope(*at, *(way / np.linalg.norm(way))))
    rows = np.array(rows)
    rows /= np.linalg.norm(rows, axis=1)[:, None]
    _u, sizes, v = np.linalg.svd(rows)
    if sizes[4] < 1e-7 * sizes[0]:
        raise refused("more than one conic fits, because too many of the "
                      "rails are in line")
    a, b, c, d, e, _f = v[5]
    # the end tangents as lines, and the apex where they cross
    at_first = np.array((d, e, 0.0))
    slope = np.array((2 * a + d, b + e))
    at_last = np.array((*slope, -slope[0]))
    apex = np.cross(at_first, at_last)
    if min(np.linalg.norm(at_first), np.linalg.norm(slope)) < 1e-9 or \
            np.linalg.norm(apex) < 1e-12:
        raise refused("the rails are in line with each other")
    apex /= np.linalg.norm(apex)
    corners = np.array(((0.0, 0.0, 1.0), apex, (1.0, 0.0, 1.0))).T
    if abs(np.linalg.det(corners)) < 1e-10:
        raise refused("the rails are in line with each other")
    weight, before = None, 0.0
    for spot in spots[1:-1]:
        p, m, q = np.linalg.solve(corners, (*spot, 1.0))
        if p * q <= 0:
            raise refused("no single conic passes the rails one after the "
                          "other")
        own = (m if p > 0 else -m) / (2 * np.sqrt(p * q))
        at = np.sqrt(q / p)
        if at <= before or weight is not None and own * weight < 0:
            raise refused("no single conic passes the rails in their order")
        before, weight = at, own if weight is None else weight
    middle = weight * apex
    if middle[2] < _SHARPEST:
        raise refused("the conic turns too far round")
    return conic(points[0], points[0] * float(middle[2]) + type(points[0])(
        *(size * (middle[0] * x_way + middle[1] * y_way))),
        float(middle[2]), points[-1])
