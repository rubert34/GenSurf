"""The calmest spline surface that meets given conditions.

A surface over a rectangle of two parameters is a sum of smooth bumps, each
times a control point. Its energy, the amount of bending and of change of
bending inside the patch, is a quadratic form in the control points; each
condition (pass here, lean like this, bend like that) is a linear equation
in them. ``Calm`` finds the control points with the least energy that meet
the equations: by weights that are sharpened until the equations hold, so
that equations that contradict each other end in a compromise instead of a
failure.

The bumps are of degree 5, so the surface has no jump up to the fourth
derivative. Only bumps close to each other meet, so the system is solved in
strips.
"""

import numpy as np

from .smooth import basis

DEGREE = 5
_LOCAL = DEGREE + 1
_ROUNDS = 30       # at most, of sharpening
_STILL = 1e-10     # of the size: nothing moves any more
_SHARP = 1e5       # weight of the conditions against the energy

#: how the energy counts each derivative: (order in u, order in v, factor)
_BEND = ((2, 0, 1.0), (1, 1, 2.0), (0, 2, 1.0))
_CHANGE = ((3, 0, 1.0), (2, 1, 3.0), (1, 2, 3.0), (0, 3, 1.0))
_GAUSS = np.polynomial.legendre.leggauss(4)


class Grid:
    """The bumps over a rectangle, in cells of about equal size."""

    def __init__(self, low, high, spans):
        """spans: cells along the longer side."""
        low, high = np.asarray(low, float), np.asarray(high, float)
        size = high - low
        counts = np.maximum(np.round(spans * size / size.max()), 4)
        self.low, self.high = low, high
        self.cells = counts.astype(int)
        self.lines = [np.linspace(a, b, n + 1)
                      for a, b, n in zip(low, high, self.cells)]
        self.knots = [np.concatenate(([x[0]] * DEGREE, x, [x[-1]] * DEGREE))
                      for x in self.lines]
        self.count = self.cells + DEGREE    # control points, each way
        self.step = float((size / self.cells).max())

    def _one_way(self, axis, at, order):
        """(the bumps that are not zero, the first of them)"""
        lines = self.lines[axis]
        cell = np.clip(np.searchsorted(lines, at, side="right") - 1, 0,
                       self.cells[axis] - 1)
        full = basis(self.knots[axis], at, order, DEGREE)
        return np.take_along_axis(
            full, cell[:, None] + np.arange(_LOCAL), axis=1), cell

    def local(self, at, order):
        """For each place the 36 bumps around it, or a derivative of them;
        and the first of them each way."""
        (p, i), (q, j) = (self._one_way(axis, at[:, axis], order[axis])
                          for axis in (0, 1))
        return (q[:, :, None] * p[:, None, :]).reshape(len(at), -1), i, j

    def value(self, poles, at, order=(0, 0)):
        """The surface, or a derivative, at places (n, 2); poles: (v, u,
        coordinates)."""
        values, i, j = self.local(np.atleast_2d(at), order)
        near = poles[(j[:, None] + np.arange(_LOCAL))[:, :, None],
                     (i[:, None] + np.arange(_LOCAL))[:, None, :]]
        return np.einsum("kl,kld->kd", values,
                         near.reshape(len(values), _LOCAL ** 2, -1))

    def gauss(self):
        """Places to sum up an integral: (cells v, cells u, 4, 4, 2), and
        the share of the area each stands for."""
        at, share = [], []
        for lines in self.lines:
            half = np.diff(lines)[:, None] / 2
            at.append(lines[:-1, None] + half * (1 + _GAUSS[0]))
            share.append(half * _GAUSS[1])
        places = np.empty((*self.cells[::-1], 4, 4, 2))
        places[..., 0] = at[0][None, :, None, :]
        places[..., 1] = at[1][:, None, :, None]
        return places, share[1][:, None, :, None] * share[0][None, :, None]


class Energy:
    """Bending and change of bending over the part of the rectangle that
    counts, and the area under each bump."""

    def __init__(self, grid, counts, bend, change):
        """counts: how much each place of grid.gauss() matters."""
        places, share = grid.gauss()
        share = share * counts
        ncv, ncu = share.shape[:2]
        ways = []
        for axis, at in enumerate((places[0, :, 0, :, 0],
                                   places[:, 0, :, 0, 1])):
            ways.append([grid._one_way(axis, at.ravel(), order)[0].reshape(
                *at.shape, _LOCAL) for order in range(4)])
        self.cells = np.zeros((ncv, ncu, _LOCAL ** 2, _LOCAL ** 2))
        for a, b, factor in [(a, b, f * bend) for a, b, f in _BEND] + \
                [(a, b, f * change) for a, b, f in _CHANGE]:
            if not factor:
                continue
            bumps = self._bumps(ways, a, b)
            self.cells += factor * np.matmul(
                bumps.transpose(0, 1, 3, 2) *
                share.reshape(ncv, ncu, 1, 16), bumps)
        self.area = np.einsum("vugl,vug->vul", self._bumps(ways, 0, 0),
                              share.reshape(ncv, ncu, 16))

    @staticmethod
    def _bumps(ways, a, b):
        u, v = ways[0][a], ways[1][b]
        out = np.einsum("vpj,uqi->vupqji", v, u)
        return out.reshape(len(v), len(u), 16, _LOCAL ** 2)


class Conditions:
    """Equations between control points, gathered."""

    def __init__(self, grid, numbers):
        """numbers: how many make up a control point (1 or 3)."""
        self.grid, self.numbers = grid, numbers
        self.rows, self.first, self.goals = [], [], []

    def add(self, at, terms, goals, weights):
        """terms: [(order, factors)]: the derivative of that order, times
        factors (one per place and number), add up to goals."""
        if not len(at):
            return
        values = 0.0
        for order, factors in terms:
            bumps, i, j = self.grid.local(at, order)
            values = values + bumps[:, :, None] * \
                np.asarray(factors).reshape(len(at), 1, self.numbers)
        weights = np.broadcast_to(weights, len(at))
        self.rows.append(values * weights[:, None, None])
        self.first.append(np.column_stack((i, j)))
        self.goals.append(np.asarray(goals, float) * weights)

    def gathered(self):
        return (np.concatenate(self.rows), np.concatenate(self.first),
                np.concatenate(self.goals))


class Calm:
    """The system of one set of equations; solve() for the surface.
    wishes: equations that only weigh in with their weights, against the
    energy."""

    def __init__(self, grid, energy, conditions, wishes=None):
        self.grid, m = grid, conditions.numbers
        self.numbers = m
        nu, nv = grid.count
        self.strips = -(-nv // DEGREE)
        self.width = b = DEGREE * nu * m
        self.main = np.zeros((self.strips, b, b))
        self.side = np.zeros((self.strips, b, b))
        self._add_energy(energy)
        self.calm = self.main.copy(), self.side.copy()
        self.pull = np.zeros((self.strips + 1, b))
        if wishes is not None and wishes.rows:
            groups, goals = self._grouped(wishes)
            for s, dense, own in groups:
                self._add(s, dense.T @ dense)
                back = dense.T @ goals[own]
                self.pull[s] += back[:b]
                self.pull[s + 1] += back[b:]
        full = np.zeros(self.strips * b, bool)
        full[nu * nv * m:] = True    # the last strip may not be full
        self.main[-1][np.diag_indices(b)] += full[-b:]
        self._add_conditions(conditions)
        self._factorize()

    def _add_energy(self, energy):
        """Every cell's share, into the strips."""
        m, nu = self.numbers, self.grid.count[0]
        ncv, ncu = energy.cells.shape[:2]
        local = np.arange(_LOCAL)
        for v in range(ncv):
            strip = v // DEGREE
            rows = ((v - strip * DEGREE + local)[:, None] * nu
                    + local).ravel()
            both = np.zeros((2 * DEGREE * nu,) * 2)
            for u in range(ncu):
                at = rows + u
                both[np.ix_(at, at)] += energy.cells[v, u]
            half = DEGREE * nu
            for block, part in ((self.main[strip], both[:half, :half]),
                                (self.side[strip], both[:half, half:])):
                for c in range(m):
                    block[c::m, c::m] += part
            if strip + 1 < self.strips:
                for c in range(m):
                    self.main[strip + 1][c::m, c::m] += both[half:, half:]

    def _grouped(self, conditions):
        """([(strip, rows over this strip and the next, which ones)],
        goals)"""
        rows, first, goals = conditions.gathered()
        m, nu = self.numbers, self.grid.count[0]
        strip = first[:, 1] // DEGREE
        local = np.arange(_LOCAL)
        places = (((first[:, 1] - strip * DEGREE)[:, None] + local)
                  [:, :, None] * nu + (first[:, 0][:, None] + local)
                  [:, None, :]).reshape(len(rows), -1, 1) * m + np.arange(m)
        groups = []
        for s in np.unique(strip):
            own = np.nonzero(strip == s)[0]
            dense = np.zeros((len(own), 2 * self.width))
            np.put_along_axis(dense, places[own].reshape(len(own), -1),
                              rows[own].reshape(len(own), -1), 1)
            groups.append((s, dense, own))
        return groups, goals

    def _add(self, s, product):
        b = self.width
        self.main[s] += product[:b, :b]
        self.side[s] += product[:b, b:]
        if s + 1 < self.strips:
            self.main[s + 1] += product[b:, b:]

    def _add_conditions(self, conditions):
        b = self.width
        self.groups, self.goals = self._grouped(conditions)
        biggest = self.main[:, np.arange(b), np.arange(b)].max()
        strongest = max((d ** 2).sum(axis=0).max()
                        for _s, d, _own in self.groups)
        self.sharp = _SHARP * biggest / strongest
        for s, dense, _own in self.groups:
            self._add(s, self.sharp * (dense.T @ dense))

    def _factorize(self):
        """Strip by strip; each only meets the next."""
        self.inverse, self.passed = [], []
        main = self.main[0]
        for s in range(self.strips):
            self.inverse.append(np.linalg.inv(main))
            if s + 1 < self.strips:
                self.passed.append(self.inverse[s] @ self.side[s])
                main = self.main[s + 1] - self.side[s].T @ self.passed[s]

    def _once(self, right):
        y = [right[0]]
        for s in range(1, self.strips):
            y.append(right[s] - self.passed[s - 1].T @ y[s - 1])
        x = [None] * self.strips
        x[-1] = self.inverse[-1] @ y[-1]
        for s in range(self.strips - 2, -1, -1):
            x[s] = self.inverse[s] @ y[s] - self.passed[s] @ x[s + 1]
        return np.array(x)

    @staticmethod
    def _times(main, side, x):
        out = np.einsum("sij,sj->si", main, x)
        out[:-1] += np.einsum("sij,sj->si", side[:-1], x[1:])
        out[1:] += np.einsum("sij,si->sj", side[:-1], x[:-1])
        return out

    def _product(self, x):
        return self._times(self.main, self.side, x)

    def _strain(self, x):
        return self._times(*self.calm, x)

    def _solved(self, right):
        x = self._once(right)
        return x + self._once(right - self._product(x))

    def _down(self, values):
        """Values per equation, back onto the control points."""
        out = np.zeros((self.strips + 1, self.width))
        for s, dense, own in self.groups:
            back = dense.T @ values[own]
            out[s] += back[:self.width]
            out[s + 1] += back[self.width:]
        return out[:-1]

    def _up(self, x):
        out = np.empty(len(self.goals))
        both = np.vstack((x, np.zeros((1, self.width))))
        for s, dense, own in self.groups:
            out[own] = dense @ np.concatenate((both[s], both[s + 1]))
        return out

    def solve(self, load=None, rest=None):
        """Control points (v, u, numbers). load: a push on each bump; rest:
        control points of the surface that has no energy."""
        goals = self.goals
        push = self.pull[:-1].copy()
        nu, nv = self.grid.count
        if load is not None:
            push.reshape(-1)[:load.size] += load.ravel()
        if rest is not None:
            own = np.zeros(push.size)
            own[:rest.size] = rest.ravel()
            push += self._strain(own.reshape(push.shape))
        carried, before = np.zeros(len(goals)), None
        for _round in range(_ROUNDS):
            x = self._solved(self.sharp * self._down(goals - carried) + push)
            carried += self._up(x) - goals
            if before is not None and np.abs(x - before).max() < \
                    _STILL * max(np.abs(x).max(), 1e-12):
                break
            before = x
        return x.reshape(-1)[:nu * nv * self.numbers].reshape(
            nv, nu, self.numbers)


def load_of(grid, energy):
    """An even push, as a number for each bump: (v, u)."""
    out = np.zeros(grid.count[::-1])
    local = np.arange(_LOCAL)
    ncv, ncu = energy.area.shape[:2]
    for v in range(ncv):
        for u in range(ncu):
            out[v:v + _LOCAL, u:u + _LOCAL] += \
                energy.area[v, u].reshape(_LOCAL, _LOCAL)
    return out
