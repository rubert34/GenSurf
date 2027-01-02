"""Smooth cubic interpolation, as matrices.

  * Through: a smooth curve through values, with gentle ends. Every value
    of the curve is a weighted mean of the given ones, so the same
    weights serve points, directions and numbers alike.
  * Cyclic: the same for values that repeat with period 1.
  * Rising: a smooth map through pairs of increasing numbers that never
    turns back.
  * Cubic: a cubic B-spline through values, with the first, or the first
    and second, derivative given at each end.
  * Pieces: several of those, one after the other.
  * Line: a cubic through rows of numbers, open or closed, to ask for one
    place at a time.
  * one_sided: derivatives at the end of a range, from nearby values.
"""

import numpy as np


def basis(knots, x, order=0, degree=3):
    """The B-spline functions on the knots, or a derivative of theirs, at
    x: one row per x, one column per control point."""
    knots = np.asarray(knots, float)
    x = np.atleast_1d(np.asarray(x, float))
    if order > 0:
        lower = basis(knots, x, order - 1, degree - 1)
        step = knots[degree:] - knots[:-degree]
        rate = np.divide(degree, step, out=np.zeros_like(step),
                         where=step > 0)
        return lower[:, :-1] * rate[:-1] - lower[:, 1:] * rate[1:]
    filled = np.nonzero(np.diff(knots) > 0)[0]
    span = np.clip(np.searchsorted(knots, x, side="right") - 1,
                   filled[0], filled[-1])
    out = np.zeros((len(x), len(knots) - 1))
    out[np.arange(len(x)), span] = 1.0
    for p in range(1, degree + 1):
        step = knots[p:] - knots[:-p]
        inverse = np.divide(1.0, step, out=np.zeros_like(step),
                            where=step > 0)
        up = (x[:, None] - knots[:-p]) * inverse * out
        down = (knots[p:] - x[:, None]) * inverse * out
        out = up[:, :-1] + down[:, 1:]
    return out


class Cubic:
    """Cubic B-spline through values at params. low and high: how many
    derivatives (1 or 2) are given at the first and the last."""

    def __init__(self, params, low=1, high=1):
        params = np.asarray(params, float)
        self.low, self.high = low, high
        inner = list(params[1:-1])
        first, last = params[1] - params[0], params[-1] - params[-2]
        part = 3.0 if len(params) == 2 else 2.0
        if low == 2:
            inner.append(params[0] + first / part)
        if high == 2:
            inner.append(params[-1] - last / part)
        self.knots = np.concatenate((
            [params[0]] * 4, sorted(inner), [params[-1]] * 4))
        rows = [basis(self.knots, params)]
        for end, count in ((params[0], low), (params[-1], high)):
            rows += [basis(self.knots, [end], order)
                     for order in range(1, count + 1)]
        self.inverse = np.linalg.inv(np.vstack(rows))


class Pieces:
    """Cubics that follow each other, with a sharp joint between them: one
    B-spline."""

    def __init__(self, strips, low=1, high=1):
        """strips: the params of each, the last of one being the first of
        the next."""
        last = len(strips) - 1
        self.cubics = [Cubic(s, low if i == 0 else 1,
                             high if i == last else 1)
                       for i, s in enumerate(strips)]
        self.knots = follow([c.knots for c in self.cubics])

    def poles(self, data):
        """Control points through the data of each strip."""
        return np.concatenate([
            (c.inverse @ d)[1 if i else 0:]
            for i, (c, d) in enumerate(zip(self.cubics, data))])


def follow(knots):
    """Knots of cubics joined end to end, the joints sharp."""
    out = [np.asarray(knots[0])]
    for row in knots[1:]:
        out[-1] = out[-1][:-1]
        out.append(np.asarray(row)[4:])
    return np.concatenate(out)


class Through:
    """Smooth curve through values at increasing params; straight beyond
    them, and everywhere if there are only two.

    How it leaves the first and last value: as one cubic over the first
    (last) two spans, which is several times closer to smooth shapes than
    a parabola through three values. Where a short span lies next to a
    long one, that would turn a small change of a value into a large one
    half-way along, so there it goes over to the parabola.
    """
    _MOST = 3.0    # times the change of a value, in between

    def __init__(self, params):
        self.params = t = np.asarray(params, float)
        n = len(t)
        if n == 1:
            return
        cubic = Cubic(t)
        self.knots = cubic.knots
        slopes = np.array([self._parabola(t, (0, 1, 2)),
                           self._parabola(t, (-1, -2, -3))])
        self.matrix = cubic.inverse @ np.vstack((np.eye(n), slopes))
        if n < 4:
            return
        wiser = self._one_cubic(t, cubic)
        for row, span in enumerate((t[:2], t[-2:])):
            inside = np.linspace(*span, 21)
            change = np.zeros((2, n))
            change[row] = wiser[row] - slopes[row]
            change = cubic.inverse @ np.vstack((np.zeros((n, n)), change))
            at = basis(self.knots, inside)
            now, then = (np.abs(at @ m).sum(axis=1).max()
                         for m in (self.matrix, self.matrix + change))
            if then > max(now, self._MOST):
                change *= np.clip((self._MOST - now) / (then - now), 0, 1)
            self.matrix = self.matrix + change

    @staticmethod
    def _parabola(t, at):
        """The slope at an end, from the values, of a parabola through
        three of them (or of the line through two)."""
        slope = np.zeros(len(t))
        a, b = at[:2]
        h = t[b] - t[a]
        slope[[a, b]] = -1.0 / h, 1.0 / h
        if len(t) > 2:
            c = at[2]
            k = t[c] - t[b]
            bend = np.zeros(len(t))
            bend[[a, b, c]] = (1.0 / h, -1.0 / h - 1.0 / k, 1.0 / k)
            slope -= bend * h / (h + k)
        return slope

    def _one_cubic(self, t, cubic):
        """The slopes at both ends for which the first two spans, and the
        last two, are one cubic each."""
        jumps = np.array([
            np.subtract(*basis(self.knots, [(a + b) / 2, (b + c) / 2], 3))
            for a, b, c in (t[:3], t[-3:])]) @ cubic.inverse
        n = len(t)
        return -np.linalg.solve(jumps[:, n:], jumps[:, :n])

    def weights(self, x, order=0):
        """One row per x: the share of each given value in the curve, or
        in its derivative."""
        x = np.atleast_1d(np.asarray(x, float))
        if len(self.params) == 1:
            return np.full((len(x), 1), 0.0 if order else 1.0)
        inside = np.clip(x, self.params[0], self.params[-1])
        out = basis(self.knots, inside, order) @ self.matrix
        beyond = np.nonzero(x != inside)[0]
        if len(beyond):
            if order == 0:
                out[beyond] += (x - inside)[beyond, None] * (
                    basis(self.knots, inside[beyond], 1) @ self.matrix)
            elif order == 2:
                out[beyond] = 0.0
        return out


class Cyclic:
    """Through, for values that repeat with period 1."""
    _TURNS = 6    # the influence of a value fades much sooner

    def __init__(self, params):
        self.params = np.asarray(params, float)
        turns = np.arange(-self._TURNS, self._TURNS + 1)
        self._long = Through(
            (self.params[None, :] + turns[:, None]).ravel())

    def weights(self, x, order=0):
        x = np.atleast_1d(np.asarray(x, float)) % 1.0
        out = self._long.weights(x, order)
        return out.reshape(len(x), -1, len(self.params)).sum(axis=1)


class Line:
    """A smooth curve through rows of numbers: cubics, with no jump in the
    second derivative. period: if it goes round."""

    def __init__(self, at, rows, period=None):
        self.at, self.rows, self.period = at, rows, period
        if period:
            self.at = np.append(at, at[0] + period)
            self.rows = np.concatenate((rows, rows[:1]))
        h = np.diff(self.at)
        d = np.diff(self.rows, axis=0) / h[:, None]
        n = len(self.at)
        if n == 2:
            self.slopes = np.concatenate((d, d))
            return
        m, goal = np.zeros((n, n)), np.zeros_like(self.rows)
        i = np.arange(1, n - 1)
        m[i, i - 1], m[i, i + 1] = h[1:], h[:-1]
        m[i, i] = 2.0 * (h[1:] + h[:-1])
        goal[1:-1] = 3.0 * (h[1:, None] * d[:-1] + h[:-1, None] * d[1:])
        if period:
            m[0, 0], m[0, n - 1] = 1.0, -1.0
            m[-1, 0], m[-1, 1] = 2.0 * h[-1], h[-1]
            m[-1, n - 1], m[-1, n - 2] = 2.0 * h[0], h[0]
            goal[-1] = 3.0 * (h[0] * d[-1] + h[-1] * d[0])
        elif n == 3:    # a parabola
            m[0, :2], goal[0] = 1.0, 2.0 * d[0]
            m[2, 1:], goal[2] = 1.0, 2.0 * d[1]
        else:           # the first two are one cubic, and the last two
            for row, a, b, s in ((0, 0, 1, 1), (n - 1, -1, -2, -1)):
                both = h[a] + h[b]
                m[row, row], m[row, row + s] = h[b], both
                goal[row] = ((h[a] + 2.0 * both) * h[b] * d[a]
                             + h[a] ** 2 * d[b]) / both
        self.slopes = np.linalg.solve(m, goal)

    def __call__(self, s, order=0):
        if self.period:
            s = self.at[0] + (s - self.at[0]) % self.period
        i = int(np.clip(np.searchsorted(self.at, s, "right") - 1, 0,
                        len(self.at) - 2))
        h = self.at[i + 1] - self.at[i]
        t = (s - self.at[i]) / h
        p, q = self.rows[i], self.rows[i + 1]
        m, n = self.slopes[i] * h, self.slopes[i + 1] * h
        a, b = 2.0 * (p - q) + m + n, 3.0 * (q - p) - 2.0 * m - n
        if order == 0:
            return p + t * (m + t * (b + t * a))
        if order == 1:
            return (m + t * (2.0 * b + 3.0 * t * a)) / h
        return (2.0 * b + 6.0 * t * a) / h ** 2


class Rising:
    """A map of params to values, both increasing. Smooth; where that
    would turn back, only its direction is continuous."""
    _LEAST = 0.05   # of the mean slope

    def __init__(self, params, values, cyclic=False):
        t = self.params = np.asarray(params, float)
        y = self.values = np.asarray(values, float)
        # what is left once a straight line is taken off repeats
        self.rate = 1.0 if cyclic or len(t) == 1 else \
            (y[-1] - y[0]) / (t[-1] - t[0])
        self.start = y[0] - self.rate * t[0]
        self.rest = y - self.start - self.rate * t
        self.curve = (Cyclic if cyclic else Through)(t)
        self.slopes = None
        if len(t) > 2 or cyclic:
            probe = np.linspace(t[0], t[0] + 1.0 if cyclic else t[-1], 241)
            if self.at(probe, 1).min() < self._LEAST * self.rate:
                self.slopes = self._limited(cyclic)

    def _limited(self, cyclic):
        """Slopes that keep every piece rising (Fritsch and Carlson)."""
        if cyclic:
            self.params = np.append(self.params, self.params[0] + 1.0)
            self.values = np.append(self.values, self.values[0] + 1.0)
        t, y = self.params, self.values
        chord = np.diff(y) / np.diff(t)
        mean = 2.0 * chord[1:] * chord[:-1] / (chord[1:] + chord[:-1])
        ends = (2.0 * chord[0] * chord[-1] / (chord[0] + chord[-1]),) * 2 \
            if cyclic else (chord[0], chord[-1])
        return np.concatenate(([ends[0]], mean, [ends[1]]))

    def at(self, x, order=0):
        x = np.atleast_1d(np.asarray(x, float))
        if self.slopes is None:
            out = self.curve.weights(x, order) @ self.rest
            return out + (self.start + self.rate * x if order == 0
                          else self.rate if order == 1 else 0.0)
        t, y, m = self.params, self.values, self.slopes
        k = np.clip(np.searchsorted(t, x, side="right") - 1, 0, len(t) - 2)
        h = t[k + 1] - t[k]
        s = (x - t[k]) / h
        rise = y[k + 1] - y[k]
        a, b = m[k] * h, m[k + 1] * h
        c2, c3 = 3 * rise - 2 * a - b, a + b - 2 * rise
        if order == 0:
            return y[k] + s * (a + s * (c2 + s * c3))
        if order == 1:
            return (a + s * (2 * c2 + 3 * c3 * s)) / h
        return (2 * c2 + 6 * c3 * s) / h ** 2

    def back(self, value):
        """The param of a value."""
        low, high = self.params[0], self.params[-1]
        if self.rate and len(self.params) == 1:
            high = low + 1.0
        for _step in range(60):
            mid = 0.5 * (low + high)
            if self.at(mid)[0] < value:
                low = mid
            else:
                high = mid
        return 0.5 * (low + high)


_NEAR = 6   # values used for a derivative at an end


def one_sided(step):
    """(offsets, weights): the first and second derivative at 0 are
    weights[0] and weights[1] times the values at the offsets, which run
    from 0 in the direction of step."""
    offsets = np.arange(_NEAR) * 1.0
    powers = np.vander(offsets, increasing=True).T
    weights = np.linalg.solve(powers, np.diag([1.0, 1.0, 2.0] + [0.0] * (
        _NEAR - 3))[:, 1:3])
    return offsets * step, np.array(
        [weights[:, 0] / step, weights[:, 1] / step ** 2])
