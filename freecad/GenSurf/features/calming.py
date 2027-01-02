"""A calm inside for surfaces that leave a border square to it.

Where such a surface meets its support, its direction, and its bend, are
given all along the border. Carried straight inwards they spoil the inside: the
direction turns with the border, so where the border bends towards the
surface, at a radius R, the lines of the surface are drawn together to
1 - d / R of their distance when they are d further on. The bend in there
grows as its inverse, and every small change of the border's bend with it.
A spline through points bends most at its points, so the surface had a
crease from each of them to the other side.

So further inside, a place follows the mean of what is given around it,
over a stretch of the border that is nothing at the border itself, grows
with the distance, and ends before the next rail, section or corner. The
border is met exactly as before: it grows with the square of the distance,
so the surface moves by no more than the third power of it, which changes
neither its direction nor its bend there.
"""

import numpy as np

from .smooth import Through

_GRID = 128       # places the values are looked up at, from stop to stop
_LEAST = 1e-3     # the narrowest stretch that can be averaged exactly
_REACH = 2.5      # of the distance to the other side, where there is room
_ROOM = 0.25      # of a closed border


def opening(s):
    """How much of the full stretch is used at s, from 0 at the border to
    1 at the other side."""
    s = np.clip(s, 0.0, 1.0)
    return 1 - (1 - s) ** 4 * (1 + 4 * s)


class Means:
    """Weighted means of rows of numbers that change with a place x. The
    weights leave every cubic as it is, and with it all that is smooth
    already, such as the directions around a ring: only what is sudden for
    the stretch is evened out."""

    def __init__(self, at, rows):
        self._at, step = at, np.diff(at)[:, None]
        half = Through(at).weights(at, 2) @ rows / 2
        self._cells = a, b, c, d = (
            rows[:-1], np.diff(rows, axis=0) / step
            - step * (2 * half[:-1] + half[1:]) / 3,
            half[:-1], np.diff(half, axis=0) / (3 * step))
        once = step * (a + step * (b / 2 + step * (c / 3 + step * d / 4)))
        self._once = np.vstack((0 * once[:1], np.cumsum(once, axis=0)))
        twice = step * self._once[:-1] + step ** 2 * (
            a / 2 + step * (b / 6 + step * (c / 12 + step * d / 20)))
        self._twice = np.vstack((0 * twice[:1], np.cumsum(twice, axis=0)))

    def _cell(self, x):
        i = np.clip(np.searchsorted(self._at, x, side="right") - 1,
                    0, len(self._at) - 2)
        return i, (x - self._at[i])[..., None]

    def values(self, x):
        i, x = self._cell(x)
        a, b, c, d = (row[i] for row in self._cells)
        return a + x * (b + x * (c + x * d))

    def _sums(self, x):
        """The integral of the integral up to x."""
        i, x = self._cell(x)
        a, b, c, d = (row[i] for row in self._cells)
        return self._twice[i] + x * self._once[i] + x ** 2 * (
            a / 2 + x * (b / 6 + x * (c / 12 + x * d / 20)))

    def around(self, x, reach):
        """The means from x - reach to x + reach."""
        wide = np.maximum(reach, _LEAST)
        value = self.values(x)
        mean = (4 * self._roof(x, wide / 2) - self._roof(x, wide)) / 3
        return value + (mean - value) * (reach / wide)[..., None]

    def _roof(self, x, reach):
        """Means with most weight in the middle, evenly less to both ends."""
        return (self._sums(x + reach) - 2 * self._sums(x)
                + self._sums(x - reach)) / reach[..., None] ** 2


class Calm:
    """What is given along a border, as the surface behind it follows it."""

    def __init__(self, stops, ask, distance, around=False):
        """stops: places that keep what is given, from 0 to 1; ask: gives
        it at places between two stops, in rows; distance: to the other
        side, where the border is 1 long; around: the border closes
        smoothly, and has no stops."""
        self._stops, self._around = stops, around
        self._reach = _REACH * distance
        self._means = []
        if around:
            at = np.linspace(0.0, 1.0, 2 * _GRID + 1)
            rows = ask(at)
            self._means = [Means(np.concatenate((at[:-1] - 1, at, at[1:] + 1)),
                                 np.vstack((rows[:-1], rows, rows[1:])))]
            return
        for a, b in zip(stops, stops[1:]):
            at = np.linspace(a, b, _GRID + 1)
            self._means.append(Means(at, ask(at)))

    def changes(self, x, s, exact):
        """(s, x, row): the means for the places x at s, from 0 at the
        border to 1 at the other side, less what is given at x: exact."""
        x = np.asarray(x, float)
        out = np.empty((len(s), *exact.shape))
        full = self._reach * opening(np.asarray(s, float))[:, None]
        stops = self._stops
        which = np.clip(np.searchsorted(stops, x, side="right") - 1,
                        0, len(stops) - 2)
        for k in set(which.tolist()):
            here = np.nonzero(which == k)[0]
            a, b = stops[k], stops[k + 1]
            at = np.clip(x[here], a, b)
            room = _ROOM if self._around else (at - a) * (b - at) / (b - a)
            reach = full * np.broadcast_to(
                room / (self._reach + room), len(here))
            means = self._means[k]
            fine = 4 * (b - a) / _GRID
            # where the stretch is as narrow as the grid, by what was asked
            # for at the place itself
            share = np.clip(1 - reach / fine, 0, 1)[..., None] ** 2
            out[:, here] = means.around(
                np.broadcast_to(at, reach.shape), reach) - exact[here] \
                + share * (exact[here] - means.values(at))
        return out
