"""The curves that Loft is made of (features/smooth.py)."""

import numpy as np
import pytest

from freecad.GenSurf.features.smooth import (
    Cubic, Cyclic, Pieces, Rising, Through, basis, one_sided)

X = np.linspace(0, 1, 41)


def cubic(x, order=0):
    x = np.asarray(x, float)
    return (2 - x + 3 * x ** 2 - 4 * x ** 3, -1 + 6 * x - 12 * x ** 2,
            6 - 24 * x)[order]


@pytest.mark.parametrize("low, high", [(1, 1), (2, 1), (1, 2), (2, 2)])
def test_a_cubic_is_met_exactly(low, high):
    params = np.array([0, .2, .5, .6, 1.0])
    curve = Cubic(params, low, high)
    poles = curve.inverse @ np.concatenate((
        cubic(params), [cubic(0, k + 1) for k in range(low)],
        [cubic(1, k + 1) for k in range(high)]))
    for order in (0, 1, 2):
        assert basis(curve.knots, X, order) @ poles == pytest.approx(
            cubic(X, order), abs=1e-9)


def test_through_sections():
    two = Through([0, 1]).weights([-1, .25, 2]) @ [3, 7]
    assert two == pytest.approx([-1, 4, 11])      # a straight line
    three = np.array([0, .3, 1])                  # a parabola
    assert Through(three).weights(X) @ (three ** 2) == pytest.approx(X ** 2)
    more = np.array([0, .2, .5, .7, 1.0])         # a cubic
    assert Through(more).weights(X) @ cubic(more) == pytest.approx(cubic(X))
    beyond = Through(more).weights([1.5]) @ cubic(more)
    assert beyond == pytest.approx(cubic(1) + .5 * cubic(1, 1))


def test_sections_close_together_do_not_throw_the_surface_about(
        monkeypatch):
    """How much a change of one section can grow on the way to the next:
    the one cubic at the ends adds nothing to it beyond 3 times."""
    def most(params):
        return np.abs(Through(params).weights(X)).sum(axis=1).max()

    rows = ([0, .03, .4, .45, 1], [0, .02, .9, 1], [0, .1, .3, .9, 1],
            [0, .3, .6, 1])
    found = [most(p) for p in rows]
    monkeypatch.setattr(Through, "_one_cubic", lambda self, t, cubic: [
        self._parabola(t, (0, 1, 2)), self._parabola(t, (-1, -2, -3))])
    for params, now in zip(rows, found):
        assert now < 1.05 * max(3.0, most(params)), params


def test_around_a_closed_section():
    params = np.array([.1, .3, .62, .9])
    curve = Cyclic(params)
    values = np.cos(2 * np.pi * params)
    assert curve.weights(params) @ values == pytest.approx(values)
    for order in (0, 1, 2):
        start, end = curve.weights([0.0, 1.0], order) @ values
        assert start == pytest.approx(end, abs=1e-4)


def test_rising_never_turns_back():
    rows = ([0, .1, .9, 1], [0, .5, .52, 1], [0, .01, .02, 1])
    for values in rows:
        curve = Rising([0, .3, .6, 1], values, False)
        there = curve.at(X)
        assert (np.diff(there) > 0).all()
        assert curve.at([0, .3, .6, 1]) == pytest.approx(values)
        assert curve.at([curve.back(.4)])[0] == pytest.approx(.4)


def test_derivatives_from_one_side():
    for step in (1e-3, -1e-3):
        at, weights = one_sided(step)
        for order in (1, 2):
            assert weights[order - 1] @ cubic(.5 + np.asarray(at)) == \
                pytest.approx(cubic(.5, order), abs=1e-5)


def test_pieces_keep_their_corner():
    pieces = Pieces([np.array([0, .25, .5]), np.array([.5, .75, 1])])
    data = [np.array([0, .25, .5, 1, 1]), np.array([.5, .25, 0, -1, -1])]
    poles = pieces.poles(data)
    roof = basis(pieces.knots, X) @ poles
    assert roof == pytest.approx(.5 - np.abs(X - .5))
