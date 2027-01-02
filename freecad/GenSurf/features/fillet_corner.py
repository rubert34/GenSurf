"""The corner where three curvature-continuous fillets meet.

With round fillets it is a piece of the ball. Here it is a surface seen
from the centre of that ball: a distance for every direction. In these
terms, continuing the curvature of a neighbour means that the distance and
its first two derivatives agree, which makes a linear problem of it. The
three fillets give these on the three sides, the faces at the three tips.
Inside, the distance varies as evenly as it can: the sum of its squared
third differences over a triangular grid is the least possible.

Between fillets whose sections are conics only the first derivatives agree:
where two of them meet on a face, each bends in its own way.
"""

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError
from .smooth import Cubic, basis

_NODES = 17     # each way
_GRID = 54      # steps along a side of the triangle; finer than the nodes
_LITTLE = 0.05  # weight of what only keeps the tip in order
_CENTRAL = np.array([[0, 0, 1, 0, 0], [1 / 12, -2 / 3, 0, 2 / 3, -1 / 12],
                     [-1 / 12, 4 / 3, -5 / 2, 4 / 3, -1 / 12]])
_STEP = 2e-3


def _unit(vectors):
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def _between(a, b, share):
    """Directions on the way from a to b, evenly in angle."""
    angle = np.arctan2(np.linalg.norm(np.cross(a, b), axis=-1),
                       np.sum(a * b, axis=-1))[..., None]
    share = np.asarray(share)[..., None]
    return (np.sin((1.0 - share) * angle) * a
            + np.sin(share * angle) * b) / np.sin(angle)


def resting(sides, ball, tips):
    """(centre, where it touches) of a ball that touches three faces, from
    a guess of these places; None if there is none nearby."""
    x = np.array([side.surface.parameter(App.Vector(*tip))
                  for side, tip in zip(sides, tips)])
    for _round in range(20):
        (a, da), (b, db), (c, dc) = (
            side.centre(*at, ball, np.zeros(3)) for side, at in zip(sides, x))
        miss = np.concatenate((a - b, a - c))
        if np.abs(miss).max() < 1e-12 * (1.0 + ball):
            break
        none = np.zeros((3, 2))
        try:
            x = x - np.linalg.solve(np.block(
                [[da, -db, none], [da, none, -dc]]), miss).reshape(3, 2)
        except np.linalg.LinAlgError:
            return None
    else:
        return None
    found = np.array([side.surface.value(*at) for side, at in zip(sides, x)])
    return a, found


class _Seen:
    """A strip, seen from the centre of the ball at its end."""

    def __init__(self, skin, centre, at_start):
        self.skin, self.centre = skin, centre
        self.end = skin.low if at_start else skin.high

    def distance(self, directions):
        """How far it is in each direction."""
        skin = self.skin
        flat = directions.reshape(-1, 3)
        us = np.linspace(0.0, 1.0, 41)
        rim = _unit(self._at(us, np.full(41, self.end)) - self.centre)
        u = us[np.argmax(flat @ rim.T, axis=1)]
        w = np.full(len(flat), self.end)
        far = np.linalg.norm(self._at(u, w) - self.centre, axis=1)
        size = skin.high - skin.low
        for _round in range(40):
            miss = self._at(u, w) - self.centre - far[:, None] * flat
            slopes = np.stack((self._at(u, w, 1, 0), self._at(u, w, 0, 1),
                               -flat), axis=2)
            change = np.linalg.solve(slopes, miss[:, :, None])[..., 0]
            u = u - np.clip(change[:, 0], -0.2, 0.2)
            w = w - np.clip(change[:, 1], -0.2 * size, 0.2 * size)
            far = far - change[:, 2]
            if np.abs(change).max() < 1e-12 * (1.0 + np.abs(far).max()):
                return far.reshape(directions.shape[:-1])
        raise GenSurfError(
            "fillet-corner", "no corner fits between these three fillets",
            ("Radius", "LeadIn"))

    def _at(self, u, w, du=0, dw=0):
        return self.skin.points(u, w, du, dw)


class Corner:
    """The patch. tips: the three directions (from centre) in which the
    ball touches the faces; seen: the strip on the side opposite each tip;
    bends: of each tip, the curvature of its face in a direction; None to
    continue the directions of the neighbours, but not their curvature."""

    def __init__(self, centre, ball, tips, seen, bends):
        self.centre, self.ball = centre, ball
        self.tips, self.seen, self.bends = tips, seen, bends
        nodes = np.linspace(0.0, 1.0, _NODES)
        self.cubic = Cubic(nodes, 2, 2)
        self.nodes = nodes
        self._solve()

    # s goes round the first tip, from the second to the third; t from the
    # first tip to the side opposite

    def _direction(self, s, t):
        a, b, c = self.tips
        return _between(a, _between(b, c, s), t)

    def _place(self, directions):
        """(s, t) of directions"""
        a, b, c = self.tips
        across = np.cross(b, c)
        foot = _unit(directions - np.outer(
            directions @ across / (a @ across), a))

        def angle(x, y):
            return np.arctan2(np.linalg.norm(np.cross(x, y), axis=-1),
                              np.sum(x * y, axis=-1))
        return angle(b[None], foot) / angle(b, c), \
            angle(a[None], directions) / angle(a[None], foot)

    def _given(self):
        """Values and derivatives on the four sides, laid out like the
        data of two cubics: the values at the nodes, then the first and
        second derivatives at the start, then those at the end."""
        n = len(self.nodes)
        rows = {0.0: (0, n, n + 1), 1.0: (n - 1, n + 2, n + 3)}
        data = np.zeros((n + 4, n + 4))
        steps = np.arange(-2, 3) * _STEP
        rates = _CENTRAL / _STEP ** np.arange(3)[:, None]
        for strip, s, t in ((2, 0.0, None), (1, 1.0, None), (0, None, 1.0)):
            far = self.seen[strip].distance(self._direction(
                (self.nodes if s is None else s + steps)[:, None],
                (self.nodes if t is None else t + steps)[None]))
            if s is None:
                data[:n, rows[t]] = far @ rates.T
            else:
                data[rows[s], :n] = rates @ far
        # at the two far tips both strips have a say
        for strip, s in ((2, 0.0), (1, 1.0)):
            own, other = (rates @ self.seen[i].distance(self._direction(
                (s + steps)[:, None], (1.0 + steps)[None])) @ rates.T
                for i in (strip, 0))
            mean = (own + other) / 2
            if self.bends is None:  # how a side bends, only its strip knows
                mean[:2, 2], mean[2, :2] = own[:2, 2], other[2, :2]
            data[np.ix_(rows[s], rows[1.0])] = mean
        # at the first tip: what the face does
        data[:, 0] = data[:, n] = 0.0
        data[:n, 0] = self.ball
        if self.bends is None:      # on the two sides, what the strips do
            for strip, s in ((2, 0.0), (1, 1.0)):
                far = self.seen[strip].distance(self._direction(
                    (s + steps)[:, None], steps[None]))
                data[rows[s][:2], n + 1] = rates[:2] @ far @ rates[2]
            return data
        data[:n, n + 1] = self._rise(self.nodes)
        for s, where in rows.items():
            data[where[1:], n + 1] = rates[1:] @ self._rise(s + steps)
        return data

    def _rise(self, s):
        """Second derivative of the distance along t, at the first tip."""
        a, b, c = self.tips
        foot = _between(b, c, s)
        angle = np.arccos(np.clip(foot @ a, -1, 1))
        leaves = _unit(foot - np.outer(foot @ a, a))
        bend = np.array([self.bends[0](way) for way in leaves])
        return angle ** 2 * (self.ball - bend * self.ball ** 2)

    def _solve(self):
        data = self._given()
        known = np.ones(data.shape, bool)
        n = len(self.nodes)
        free = [*range(1, n - 1)] + (
            [n + 1, n + 3] if self.bends is None else [])
        known[np.ix_(free, free)] = False
        inverse = self.cubic.inverse
        inside, matrix, goal = self._differences()
        s, t = self._place(_unit(inside @ self.tips))
        left = basis(self.cubic.knots, s) @ inverse
        right = basis(self.cubic.knots, t) @ inverse
        spread = np.einsum("ni,nj->nij", left, right).reshape(len(s), -1)
        # between two nodes near the first tip the grid may have no point:
        # the same along lines through the tip, with little weight
        knots = np.unique(self.cubic.knots)
        bends = (basis(self.cubic.knots, (knots[1:] + knots[:-1]) / 2, 3)
                 @ inverse) * (_LITTLE * (np.pi / 2 / _GRID) ** 3)
        lines = np.einsum("ij,tk->itjk", np.eye(len(inverse))[
            1:len(self.nodes) - 1], bends).reshape(-1, inverse.size)
        whole = np.vstack((matrix @ spread, lines))
        goal = np.append(goal, np.zeros(len(lines)))
        flat = known.ravel()
        goal = goal - whole[:, flat] @ data.ravel()[flat]
        free = whole[:, ~flat]   # far from singular: no need for more
        data[~known] = np.linalg.solve(free.T @ free, free.T @ goal)
        self.far = data

    def _differences(self):
        """(grid points inside as shares of the tips, matrix, goal): third
        differences along the three directions of the grid; those of
        points on the sides and beyond are known."""
        n = _GRID
        inside = {}
        for i in range(1, n):
            for j in range(1, n - i):
                inside[i, j] = len(inside)
        stencils = []
        beyond = 0 if self.bends is None else -2
        for di, dj in ((1, 0), (0, 1), (1, -1)):
            for i in range(-2, n + 3):
                for j in range(-2, n + 3):
                    line = [(i + m * di, j + m * dj) for m in range(4)]
                    lowest = [min(a, b, n - a - b) for a, b in line]
                    if min(lowest) < beyond or max(lowest) <= 0:
                        continue
                    # not past a tip: no strip is there
                    if any(sorted((a, b, n - a - b))[1] < 0
                           for a, b in line):
                        continue
                    stencils.append(line)
        places = list({p: None for line in stencils for p in line
                       if p not in inside})
        shares = np.array([(a, b, n - a - b) for a, b in places], float) / n
        far = np.empty(len(places))
        side = shares.argmin(axis=1)
        for index in range(3):
            mine = side == index
            far[mine] = self.seen[index].distance(
                _unit(shares[mine] @ self.tips))
        known = dict(zip(places, far))
        matrix = np.zeros((len(stencils), len(inside)))
        goal = np.zeros(len(stencils))
        for row, line in enumerate(stencils):
            for weight, place in zip((-1.0, 3.0, -3.0, 1.0), line):
                if place in inside:
                    matrix[row, inside[place]] += weight
                else:
                    goal[row] -= weight * known[place]
        return np.array([(i, j, n - i - j) for i, j in inside]) / n, \
            matrix, goal

    def surface(self):
        """The patch as a B-spline surface."""
        n = len(self.nodes)
        nodes = np.concatenate((self.nodes, [0, 0, 1, 1]))
        orders = np.concatenate((np.zeros(n, int), [1, 2, 1, 2]))
        offsets = np.arange(-2, 3) * _STEP
        s = np.repeat((nodes[:, None] + offsets).ravel()[:, None],
                      5 * len(nodes), axis=1)
        way = self._direction(s, s.T)
        way = way.reshape(len(nodes), 5, len(nodes), 5, 3)
        turns = np.einsum("ap,ipjqx,bq->abijx", _CENTRAL
                          / _STEP ** np.arange(3)[:, None], way, _CENTRAL
                          / _STEP ** np.arange(3)[:, None])
        poles = self.cubic.inverse @ self.far @ self.cubic.inverse.T
        bases = np.stack([basis(self.cubic.knots, nodes, k)
                          for k in range(3)])
        fars = np.einsum("aip,pq,bjq->abij", bases, poles, bases)
        choose = ((1,), (1, 1), (1, 2, 1))
        data = np.zeros((len(nodes), len(nodes), 3))
        for i, a in enumerate(orders):
            for j, b in enumerate(orders):
                for k in range(a + 1):
                    for m in range(b + 1):
                        data[i, j] += choose[a][k] * choose[b][m] * fars[
                            k, m, i, j] * turns[a - k, b - m, i, j]
        net = np.einsum("pi,ijx,qj->pqx", self.cubic.inverse, data,
                        self.cubic.inverse) + self.centre
        net[:, 0] = self.centre + self.ball * self.tips[0]
        knots, counts = np.unique(self.cubic.knots, return_counts=True)
        out = Part.BSplineSurface()
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in net],
            counts.tolist(), counts.tolist(), knots.tolist(), knots.tolist(),
            False, False, 3, 3)
        return out
