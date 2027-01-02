"""How well a finished Fill continues its neighbours, measured.

Nothing here comes from the way the surface was made: each edge is followed
on the finished face and on its neighbour, and what the two do there is
compared. The gap is from the edge to the face, where a gap in the ring was
closed from the edge as it was moved for that. Tangency is the angle between
the two. Curvature is compared square to the edge, as the difference in
percent of the larger one; what is too flat to see for the size of the patch
counts as equally flat. At a corner where two neighbours contradict each
other, what cannot be had there is measured apart.
"""

import math
from collections import namedtuple

import numpy as np

import FreeCAD as App

from .continuity import CURVATURE, TANGENT
from .skin import Skin, array

GAP = 1e-3          # mm; for a small patch this share of its size:
_GAP_SHARE = 1e-5
_FLAT = 0.1         # bend times size that counts as flat
_SAMPLES = 45       # along an edge, closer together near its ends
_BESIDE = 0.01      # of an edge: measured from here on, next to a corner

#: side: of the ring; gap in mm, angle in degrees, curve: a share; past: how
#: far beyond the limits, 1 at the limit; point: where that is worst;
#: at_corners: (angle, curve) where a corner forbids what was asked for
Found = namedtuple("Found", "side gap angle curve past point at_corners")


def _across(skin, point, tangent):
    """Unit normal, and the bend square to the edge."""
    du, dv, normal, second = skin.forms(*skin.parameter(point))
    return normal, skin.along(du, dv, second, np.cross(normal, tangent))


def follow(side, face, size, lost=None):
    """What a side of the ring and the finished face have in common. lost:
    at its start and its end, (from this order on, over this share of it)
    nothing could be asked for, because the corner forbids it."""
    patch = Skin(face)
    near = Skin(side.skin.face) if side.order and side.skin else None
    flat = _FLAT / size
    shares = np.clip(0.5 - 0.5 * np.cos(np.linspace(0, np.pi, _SAMPLES)),
                     0.002, 0.998)
    lost = [(order, share + _BESIDE if order <= side.order else 0.0)
            for order, share in lost or ((3, 0), (3, 0))]
    shares = np.sort(np.concatenate((shares, (lost[0][1], 1 - lost[1][1]))))
    rows = []
    for t, moved in zip(side.parameters(shares), side.points(shares)):
        point = side.edge.valueAt(t)
        tangent = array(side.edge.tangentAt(t))
        gap = np.linalg.norm(
            patch.place(*patch.parameter(App.Vector(*moved))) - moved)
        angle = curve = 0.0
        if near is not None:
            (n1, k1), (n2, k2) = (_across(s, point, tangent)
                                  for s in (near, patch))
            cosine = float(n1 @ n2)
            if cosine < 0:
                cosine, k2 = -cosine, -k2
            # from the sine: the cosine says nothing near zero
            sine = min(1.0, float(np.linalg.norm(np.cross(n1, n2))))
            angle = math.degrees(math.atan2(sine, cosine))
            curve = abs(k1 - k2) / max(abs(k1), abs(k2), flat)
        rows.append((gap, angle, curve))
    rows = np.array(rows)
    asked = np.ones((len(shares), 3), bool)
    for (order, share), from_it in zip(lost, (shares, 1 - shares)):
        asked[from_it < share - 1e-9, order:] = False
    limit = gap_limit(size)
    past = np.column_stack((
        rows[:, 0] / limit,
        rows[:, 1] / TANGENT * (side.order >= 1),
        rows[:, 2] / CURVATURE * (side.order >= 2)))
    past[~asked] = 0.0
    worst = np.unravel_index(np.argmax(past), past.shape)
    there = side.edge.valueAt(float(side.parameters(shares[worst[0]])))
    gap, angle, curve = np.where(asked, rows, 0.0).max(axis=0)
    beside = np.where(asked, 0.0, rows).max(axis=0)
    return Found(side, float(gap), float(angle), float(curve),
                 float(past[worst]), App.Vector(there),
                 (float(beside[1]), float(beside[2])))


def gap_limit(size):
    return min(GAP, _GAP_SHARE * size)
