"""Round fillets that have the wanted radius, or the wanted width, at every
place along the edge.

The kernel is told the radius at many places, but puts it up to half a
percent of the length away from them where an edge is curved. And how wide
a fillet of some radius is depends on the angle between the faces and on
how they bend. So a fillet is made, measured, and made again with radii
corrected by what was measured, until it is right.
"""

import math

import numpy as np

import Part

from .fillet_engine import RoundFillet
from .fillet_radii import Places, round_fillet

_RIGHT = 3e-5        # of the radius or width: near enough
_ROUNDS = 6
_ACROSS = 34         # places along each strip where it is measured: not those
                     # where the kernel is told
_AT_ENDS = np.array((0.007, 0.02))   # it needs to be told more often there


class _Told:
    """What the kernel is told: the wanted sizes, times some factors that
    are known at some places."""

    dense = True

    def __init__(self, wanted, tables=()):
        self.wanted, self.tables = wanted, tuple(tables)
        self.period = 1.0 if wanted.closed else None

    def corrected(self, shares, factors):
        order = np.argsort(shares)
        return _Told(self.wanted, (*self.tables, (
            np.asarray(shares)[order], np.asarray(factors)[order])))

    def __call__(self, shares):
        out = self.wanted(shares)
        for places, factors in self.tables:
            out = out * np.interp(shares, places, factors,
                                  period=self.period)
        return out

    def stations(self):
        return np.union1d(self.wanted.stations(), np.concatenate((
            np.linspace(0, 1, 25), _AT_ENDS, 1.0 - _AT_ENDS)))


def _as_if_flat(shape, chain, widths):
    """The radii for these widths, if the faces were flat at each place."""
    shares, ratios = [], []
    for edge, lengths, params, _places in chain.tables:
        faces = shape.ancestorsOfType(edge, Part.Face)
        for i in range(0, 257, 8):
            spot = edge.valueAt(params[i])
            a, b = (f.normalAt(*f.Surface.parameter(spot))
                    for f in (faces[0], faces[-1]))
            shares.append(lengths[i])
            ratios.append(0.5 / max(math.sin(a.getAngle(b) / 2), 0.02))
    return _Told(widths).corrected(shares, ratios)


class Fitted:
    """shape: with its fillets; off: the largest error, as a share of the
    size; least, most: radius; places: the radius at every place, about.

    courses: (Chain, Course) pairs, of widths if width is set."""

    def __init__(self, shape, courses, width=False):
        chains = [chain for chain, _course in courses]
        told = [_as_if_flat(shape, *pair) for pair in courses] if width \
            else [course for _chain, course in courses]
        self.off, best = math.inf, None
        for _round in range(_ROUNDS):
            made = round_fillet(shape, list(zip(chains, told)))
            places = Places(list(zip(chains, told)) if width else courses,
                            courses, width)
            radii, found, off = _measured(shape, made, courses, places, width)
            if best is None or off < self.off:
                self.shape, self.places = made, places
                self.least, self.most = radii
            if off > self.off / 2:   # no longer better
                self.off = min(self.off, off)
                break
            self.off, best = off, made
            if off < _RIGHT:
                break
            told = [
                (law if isinstance(law, _Told) else _Told(law)).corrected(
                    *zip(*rows)) if rows else law
                for law, rows in zip(told, found)]


def _measured(shape, filleted, courses, places, width):
    """((least, most) radius, for each chain the (share, wanted / made),
    the largest error)"""
    found, off, radii = [[] for _c in courses], 0.0, []
    told = [law(law.stations()) for _chain, law in places.courses]
    for strip in RoundFillet(shape, filleted, max(map(max, told)),
                             places).strips.values():
        low, high = strip.ranges[1 - strip.across]
        for radius, chord, centre in strip.chords(
                np.linspace(low, high, _ACROSS)):
            number, share = places.at(centre)
            factor = float(courses[number][1](share)) / (
                chord if width else radius)
            if not courses[number][1].turns(share):
                found[number].append((share, factor))
            radii.append(radius)
            off = max(off, abs(factor - 1.0))
    if not radii:   # nothing but corners: take it as it is
        radii = [min(map(min, told)), max(map(max, told))]
    return (min(radii), max(radii)), found, off
