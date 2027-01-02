"""The surface of a Fill: the calmest one that continues its neighbours.

The ring lies in the plane of the parameters (``fill_layout``); a spline
surface over it is solved for (``fill_solve``) so that at many places of each
edge it passes through the edge, lies in the tangent plane of the neighbour
and bends as that one does. Tangency along an edge plus the same bend in one
direction across it is the same curvature in every direction.

Where the ring is seen flat and every neighbour leans by less than 60
degrees, only the height is unknown and all of that is linear: one solution.
Otherwise all three coordinates are, and the direction in which the surface
leaves an edge is only known once there is a surface: a few rounds then.
"""

import numpy as np

import FreeCAD as App
import Part

from .fill_layout import newell
from .fill_ring import unit
from .fill_solve import DEGREE, Calm, Conditions, Energy, Grid, load_of

_PER_CELL = 4       # conditions along an edge, for each cell it crosses
_LEAST = 16         # conditions of an edge
_LEANS = 0.5        # cosine: a neighbour steeper than this is not a height
_OUTSIDE = 1e-4     # what the surface beyond the ring matters
_ROUNDS = 7, 4      # at most: from nothing, from a coarser surface
_SETTLED = 1e-7     # of the size
#: for the highest order asked for: weight of bending, and of its change
_ENERGY = {0: (1.0, 1e-4), 1: (1.0, 3e-3), 2: (1e-2, 1.0)}
#: how much the equations of each order count where they contradict
_COUNTS = 1.0, 0.3, 0.1
_FIRM = 20.0        # times that for the edges, where the corners contradict:
#                     a gap is worse than an angle
_ALONG = 100.0      # what the speed matters with which an edge is left
_MOST_ROUND = 2.6   # radians: a neighbour that turns back further than this


def between_borders(grid, poles):
    """The surface that leads from each border of a rectangle straight to
    the opposite one (after Coons), with the borders of the given one."""
    u, v = (np.array([k[i + 1:i + 1 + DEGREE].mean() for i in range(n)])
            for k, n in zip(grid.knots, grid.count))
    u, v = (((x - x[0]) / (x[-1] - x[0])) for x in (u, v))
    u, v = u[None, :, None], v[:, None, None]
    across = (1 - u) * poles[:, :1] + u * poles[:, -1:]
    up = (1 - v) * poles[:1] + v * poles[-1:]
    both = (1 - v) * ((1 - u) * poles[:1, :1] + u * poles[:1, -1:]) + \
        v * ((1 - u) * poles[-1:, :1] + u * poles[-1:, -1:])
    return across + up - both


class Sampled:
    """What one side asks for, at the places where it is asked."""

    def __init__(self, side, layout, count, lost):
        shares = 0.5 - 0.5 * np.cos(np.pi * (np.arange(count) + 0.5) / count)
        shares = np.concatenate(([0.0], shares, [1.0]))
        self.order = side.order if side.skin is not None else 0
        self.places = side.places(shares)
        self.at, self.way = layout.at(side, shares)
        # the corner itself counts once, for both sides
        inner = np.zeros(len(shares), bool)
        inner[1:-1] = True
        self.keep = []
        for order in (1, 2):
            keep = inner & (self.order >= order)
            if lost[0][0] <= order:
                keep &= shares > lost[0][1]
            if lost[1][0] <= order:
                keep &= shares < 1 - lost[1][1]
            self.keep.append(keep)
        self.share = np.gradient(shares) * side.length


class Engine:
    def __init__(self, loops, layout, size, middle, lost=None, through=()):
        """lost: {id(side): what is let go at its start and its end, as
        (from this order on, over this share of it)}; through: places inside
        to pass"""
        self.sides = [s for loop in loops for s in loop]
        self.layout, self.size, self.middle = layout, size, middle
        self.lost = lost or {}
        self.order = max((s.order for s in self.sides
                          if s.skin is not None), default=0)
        self.through = (np.asarray(through, float).reshape(-1, 3)
                        - middle) / size
        self.up = unit(newell(np.concatenate([
            s.points(np.arange(24) / 24) for s in loops[0]])))
        self.near = None     # weight, where these are only approached
        self.rounds = 0
        torn = any(order < 2 for ends in self.lost.values()
                   for order, _share in ends)
        self.firm = _COUNTS[0] * (_FIRM if torn else 1.0)

    def _sample(self, grid):
        out = []
        for side in self.sides:
            line = self.layout.at(side, np.linspace(0, 1, 33))[0]
            long = np.linalg.norm(np.diff(line, axis=0), axis=1).sum()
            count = max(_LEAST, int(_PER_CELL * long / grid.step))
            out.append(Sampled(side, self.layout, count,
                               self.lost.get(id(side), ((3, 0), (3, 0)))))
        for s in out:    # from here on in units of the size
            p = s.places
            s.places = p._replace(point=(p.point - self.middle) / self.size,
                                  bend=p.bend * self.size)
        return out

    def _heights(self, sampled):
        """Is only the height over the plane unknown?"""
        if not self.layout.flat:
            return False
        normal = self.layout.normal
        return all((s.places.normal @ normal).min() > _LEANS
                   for s in sampled if s.order)

    def _energy(self, grid, order):
        places = grid.gauss()[0]
        within = self.layout.inside(places.reshape(-1, 2)).reshape(
            places.shape[:-1])
        bend, change = _ENERGY[order]
        return Energy(grid, np.where(within, 1.0, _OUTSIDE), bend, change)

    def _base(self, grid, heights):
        """What is there without the unknowns: the plane itself."""
        nu, nv = grid.count
        poles = np.zeros((nv, nu, 3))
        if heights:
            means = [np.array([k[i + 1:i + 1 + DEGREE].mean()
                               for i in range(n)])
                     for k, n in zip(grid.knots, grid.count)]
            poles += means[0][None, :, None] * self.layout.axes[0]
            poles += means[1][:, None, None] * self.layout.axes[1]
        return poles

    def solve(self, spans, start=None):
        """(grid, control points in units of the size). start: the same of
        an earlier, coarser try."""
        layout = self.layout
        grid = Grid(layout.low, layout.high, spans)
        sampled = self._sample(grid)
        heights = self._heights(sampled)
        #: the directions in which the control points may move
        free = layout.normal[None] if heights else np.eye(3)
        base = self._base(grid, heights)
        energy = self._energy(grid, self.order)
        self.rounds = 0
        if heights:
            at = layout.project(self.through * self.size + self.middle)
            return grid, self._round(grid, sampled, free, base, energy,
                                     at=at)
        flat = energy if self.order == 0 else self._energy(grid, 0)
        poles = self._round(grid, sampled, free, base, flat, order=0)
        rest = None
        if not layout.trimmed:
            rest = poles = between_borders(grid, poles)
        self._aim(sampled, grid, poles)
        surface = start or (grid, poles)
        if not self.order and not len(self.through):
            return surface
        poles = None
        for k in range(_ROUNDS[start is not None]):
            ways = self._ways(sampled, *surface)
            new = self._round(
                grid, sampled, free, base, energy, ways,
                2 if k or start else 1, rest,
                self._feet(*surface), _ALONG)
            moved = np.inf if poles is None else np.abs(new - poles).max()
            poles, surface, self.rounds = new, (grid, new), k + 1
            if moved < _SETTLED:
                break
        return surface

    def _feet(self, grid, poles):
        """Where on the surface the places inside are nearest."""
        if not len(self.through):
            return None
        cells = grid.gauss()[0].reshape(-1, 2)
        cells = cells[self.layout.inside(cells)]
        there = grid.value(poles, cells)
        at = np.array([cells[np.argmin(((there - p) ** 2).sum(1))]
                       for p in self.through])
        for _step in range(8):
            miss = self.through - grid.value(poles, at)
            du, dv = (grid.value(poles, at, o) for o in ((1, 0), (0, 1)))
            e, f, g = ((x * y).sum(1) for x, y in (
                (du, du), (du, dv), (dv, dv)))
            p, q = (miss * du).sum(1), (miss * dv).sum(1)
            det = np.maximum(e * g - f * f, 1e-12 * e * g + 1e-300)
            step = np.column_stack((g * p - f * q, e * q - f * p)) \
                / det[:, None]
            most = 2 * grid.step
            at = np.clip(at + np.clip(step, -most, most), grid.low,
                         grid.high)
        return at

    def _aim(self, sampled, grid, poles):
        """How the surface should leave each edge, from the one that only
        passes through the edges: as fast, but where that one goes straight
        the wanted one goes round, and an arc is longer than its chord."""
        for s in sampled:
            way = self._along(grid, poles, s.at, s.way)
            tangent = s.places.tangent
            beside = (way * tangent).sum(1)[:, None] * tangent
            speed = np.linalg.norm(way - beside, axis=1)
            cosine = (way * s.places.onward).sum(1) / np.maximum(speed, 1e-12)
            angle = np.arccos(np.clip(cosine, np.cos(_MOST_ROUND), 1.0))
            s.aim = beside + (speed / np.sinc(angle / np.pi)
                              )[:, None] * s.places.onward

    def _ways(self, sampled, grid, poles):
        """How the surface leaves each edge now, in the tangent plane of the
        neighbour."""
        out = []
        for s in sampled:
            way, normal = self._along(grid, poles, s.at, s.way), \
                s.places.normal
            out.append(way - (way * normal).sum(1)[:, None] * normal)
        return out

    @staticmethod
    def _along(grid, poles, at, way):
        return grid.value(poles, at, (1, 0)) * way[:, :1] + \
            grid.value(poles, at, (0, 1)) * way[:, 1:]

    def _round(self, grid, sampled, free, base, energy, ways=None, order=2,
               rest=None, at=None, along=0.0):
        """Solve once. ways: how the surface leaves the edges (None: as the
        heights say); order: the highest that is asked for; rest: what has
        no energy; at: where the places inside are on the surface; along:
        how much it matters to keep the ways."""
        m, h = len(free), grid.step
        rules, wishes = Conditions(grid, m), Conditions(grid, m)
        for k, s in enumerate(sampled):
            p, d = s.places, s.way
            n = len(s.at)
            have = grid.value(base, s.at)
            for row in range(m):
                factors = np.zeros((n, m))
                factors[:, row] = 1.0
                rules.add(s.at, [((0, 0), factors)],
                          (p.point - have) @ free[row], self.firm)
            if not s.order or order < 1:
                continue
            first = self._along(grid, base, s.at, d)
            on = s.keep[0]
            lean = p.normal @ free.T
            terms = [((1, 0), lean * d[:, :1]), ((0, 1), lean * d[:, 1:])]
            rules.add(s.at[on], [(o, f[on]) for o, f in terms],
                      -(p.normal * first).sum(1)[on], _COUNTS[1] * h)
            if ways is not None:
                weight = np.sqrt(along * s.share / self.size)
                for row in range(m):
                    factors = np.zeros((n, m))
                    factors[:, row] = 1.0
                    wishes.add(s.at[on],
                               [((1, 0), (factors * d[:, :1])[on]),
                                ((0, 1), (factors * d[:, 1:])[on])],
                               s.aim[on, row], weight[on])
                way = ways[k]
            else:
                rise = -(p.normal * first).sum(1) / lean[:, 0]
                way = first + rise[:, None] * free[0]
            on = s.keep[1]
            if s.order < 2 or order < 2 or not on.any():
                continue
            bent = np.einsum("kij,kj->ki", p.bend, way)
            goal = (bent * way).sum(1)
            terms = [((2, 0), lean * d[:, :1] ** 2),
                     ((1, 1), lean * 2 * d[:, :1] * d[:, 1:]),
                     ((0, 2), lean * d[:, 1:] ** 2)]
            if ways is not None:    # the way itself may still change
                pull = -2 * bent @ free.T
                terms += [((1, 0), pull * d[:, :1]),
                          ((0, 1), pull * d[:, 1:])]
                goal = -goal
            rules.add(s.at[on], [(o, f[on]) for o, f in terms], goal[on],
                      _COUNTS[2] * h * h)
        if at is not None and len(at):
            self._add_through(grid, free, base, at, rules, wishes)
        system = Calm(grid, energy, rules, wishes)
        return base + system.solve(rest=rest) @ free

    def _add_through(self, grid, free, base, at, rules, wishes):
        n, m = len(at), len(free)
        have = grid.value(base, at)
        for row in range(m):
            factors = np.zeros((n, m))
            factors[:, row] = 1.0
            into, weight = (rules, 1.0) if self.near is None else \
                (wishes, self.near)
            into.add(at, [((0, 0), factors)],
                     (self.through - have) @ free[row], weight)

    def farthest(self, grid, poles):
        """How far the surface stays from the places inside, at most."""
        there = grid.value(poles, self._feet(grid, poles))
        return float(np.linalg.norm(there - self.through, axis=1).max())

    def swollen(self, grid, poles, height):
        """Blown up like a skin by this much at its highest place, with
        everything at its edges, and the places inside, kept."""
        sampled, energy = self._sample(grid), self._energy(grid, self.order)
        rules, h = Conditions(grid, 1), grid.step
        for s in sampled:
            d, one = s.way, np.ones(len(s.at))
            none = np.zeros(len(s.at))
            rules.add(s.at, [((0, 0), one)], none, _COUNTS[0])
            if s.order:
                rules.add(s.at, [((1, 0), d[:, 0]), ((0, 1), d[:, 1])],
                          none, _COUNTS[1] * h)
            if s.order > 1:
                rules.add(s.at, [((2, 0), d[:, 0] ** 2),
                                 ((1, 1), 2 * d[:, 0] * d[:, 1]),
                                 ((0, 2), d[:, 1] ** 2)], none,
                          _COUNTS[2] * h * h)
        at = self._feet(grid, poles)
        if at is not None:
            rules.add(at, [((0, 0), np.ones(len(at)))], np.zeros(len(at)),
                      _COUNTS[0])
        lift = Calm(grid, energy, rules).solve(load_of(grid, energy))
        places = grid.gauss()[0].reshape(-1, 2)
        places = places[self.layout.inside(places)]
        return grid, poles + height / grid.value(lift, places).max() \
            * lift * self.up

    def folds(self, grid, poles):
        """Does the surface turn over somewhere inside the ring?"""
        places = grid.gauss()[0]
        within = self.layout.inside(places.reshape(-1, 2)).reshape(
            places.shape[:-1])
        normals = np.cross(
            *(grid.value(poles, places.reshape(-1, 2), o)
              for o in ((1, 0), (0, 1)))).reshape(*places.shape[:-1], 3)
        size = np.linalg.norm(normals, axis=-1)
        if size[within].min() < 1e-4 * np.median(size[within]):
            return True
        normals = unit(normals)
        rows = normals.transpose(0, 2, 1, 3, 4).reshape(
            len(places) * 4, -1, 3)
        both = within.transpose(0, 2, 1, 3).reshape(len(places) * 4, -1)
        for axis in (0, 1):
            turn = (rows * np.roll(rows, -1, axis)).sum(-1)
            pair = both & np.roll(both, -1, axis)
            take = [slice(None)] * 2
            take[axis] = slice(0, -1)
            if (turn[tuple(take)][pair[tuple(take)]] < 0.2).any():
                return True
        return False

    def surface(self, grid, poles, turned):
        """As a spline surface of the kernel's. turned: with its normal to
        the other side."""
        places = (poles * self.size + self.middle).transpose(1, 0, 2)
        lines = [list(x) for x in grid.lines]
        if turned:
            places, lines = places.transpose(1, 0, 2), lines[::-1]
        out = Part.BSplineSurface()
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in places],
            *([DEGREE + 1] + [1] * (len(x) - 2) + [DEGREE + 1]
              for x in lines), *lines, False, False, DEGREE, DEGREE)
        return out
