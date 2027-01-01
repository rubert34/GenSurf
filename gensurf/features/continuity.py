"""How well a surface continues its neighbour across a shared edge.

Measured on the finished surfaces, not read from the solver: the filling
solver reports its error at its own constraint points only, which came out
ten times too small in tests.

Tangency is the angle between the two surfaces. Curvature is compared
across the edge, as |k1 - k2| / (|k1| + |k2|): 0 when equal, 1 when one
side is flat or bends the other way. Where both sides are nearly flat for
the size of the patch that ratio means nothing, so it is taken against a
curvature too small to see instead.
"""

import math

TANGENT = 0.5  # degrees; a smaller break counts as tangent
CURVATURE = 0.1  # ratio; a smaller break counts as curvature-continuous

_SAMPLES = 25
_NEAR_CORNER = 0.04  # of the edge; two edges may ask for opposite things
_FLAT = 0.1  # curvature times patch size that counts as flat


def _normal_and_curvature(surface, point, along):
    """Unit normal, and the curvature across the edge direction `along`."""
    u, v = surface.parameter(point)
    du, dv = surface.getDN(u, v, 1, 0), surface.getDN(u, v, 0, 1)
    normal = du.cross(dv)
    if normal.Length < 1e-12 * max(du.Length * dv.Length, 1e-12):
        return None
    normal.normalize()
    across = normal.cross(along)
    if across.Length < 1e-9:
        return None
    across.normalize()
    e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
    a, b = across.dot(du), across.dot(dv)
    det = e * g - f * f
    s, t = (a * g - b * f) / det, (b * e - a * f) / det
    bend = (surface.getDN(u, v, 2, 0) * (s * s)
            + surface.getDN(u, v, 1, 1) * (2 * s * t)
            + surface.getDN(u, v, 0, 2) * (t * t))
    return normal, bend.dot(normal)


def breaks(edge, face, patch):
    """(largest angle in degrees, largest curvature ratio) between the
    surfaces of two faces along an edge they share."""
    flat = _FLAT / max(patch.BoundBox.DiagonalLength, 1e-9)
    first, last = edge.ParameterRange
    angle = ratio = 0.0
    for k in range(_SAMPLES):
        f = _NEAR_CORNER + (1 - 2 * _NEAR_CORNER) * k / (_SAMPLES - 1)
        at = first + f * (last - first)
        sides = [_normal_and_curvature(s.Surface, edge.valueAt(at),
                                       edge.tangentAt(at))
                 for s in (face, patch)]
        if None in sides:
            continue
        (n1, k1), (n2, k2) = sides
        turn = math.degrees(n1.getAngle(n2))
        if turn > 90.0:  # the two normals point to opposite sides
            turn, k2 = 180.0 - turn, -k2
        angle = max(angle, turn)
        ratio = max(ratio, abs(k1 - k2) / max(abs(k1) + abs(k2), flat))
    return angle, ratio
