"""Loft rails: where a rail meets each section, and points along it.

A rail is walked by length fraction, 0 at its start and 1 at its end:
point(f) and direction(f) are the point and the unit tangent there.

  * CurveRail works on the rail curve itself. Sections may be picked in
    either direction along the rail: it is turned to run with them.
  * PolylineRail works on 400 points sampled along the rail. It finds a
    section only where a sample happens to land on it, so it is kept for
    one purpose: Lofts made before algorithm version 4 that already
    build with it keep their exact geometry.

place() returns each rail with its hits, the (fraction, point) where it
meets every section, or says which rail misses which section.
"""

import math

import Part

from ..words import Words
from .base import GenSurfError
from .loft_sections import Section

TOUCH_TOL = 1e-4     # a rail nearer to a section meets it there
CLOSED = 1e-3        # the largest gap that is closed, as Join does
_COARSE = 200        # samples of the fallback contact search
_FAULTY = ["Rails", "Sections"]


class CurveRail:

    def __init__(self, wire):
        self.wire = wire
        self.path = Section.from_wire(wire)

    def point(self, f):
        return self.path.point_at(f)

    def direction(self, f):
        return self.path.tangent_at(f)

    def contact(self, section_wire):
        """(gap, fraction) where the rail is nearest to a section."""
        gap, pairs, _info = section_wire.distToShape(self.wire)
        if gap <= TOUCH_TOL:
            return gap, min(self.path.nearest_fraction(on_rail)
                            for _on_section, on_rail in pairs)
        return min((gap, self.path.nearest_fraction(pairs[0][1])),
                   self.search_contact(section_wire))

    def search_contact(self, section_wire):
        """contact() without the curve-to-curve distance, which can miss
        the nearest point of two free-form curves: the nearest of evenly
        spaced rail points, then a golden-section search around it."""
        def gap(f):
            return section_wire.distToShape(
                Part.Vertex(self.path.point_at(f)))[0]

        best = min(range(_COARSE + 1), key=lambda i: gap(i / _COARSE))
        lo, hi = max(best - 1, 0) / _COARSE, min(best + 1, _COARSE) / _COARSE
        ratio = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = hi - ratio * (hi - lo), lo + ratio * (hi - lo)
        gap_a, gap_b = gap(a), gap(b)
        while (hi - lo) * self.path.length > TOUCH_TOL * 0.01:
            if gap_a <= gap_b:
                hi, b, gap_b = b, a, gap_a
                a = hi - ratio * (hi - lo)
                gap_a = gap(a)
            else:
                lo, a, gap_a = a, b, gap_b
                b = lo + ratio * (hi - lo)
                gap_b = gap(b)
        return min((gap(f), f) for f in (lo, a, b, hi))

    def hits(self, section_wires, row):
        """[(fraction, point)] for every section, turning the rail to run
        with them; row is the rail's number in messages."""
        fracs = []
        for i, wire in enumerate(section_wires):
            gap, f = self.contact(wire)
            if gap > CLOSED:
                raise GenSurfError(
                    "rail-gap",
                    Words(
                        "rail {} does not touch section {} (gap {:.4f} mm)",
                        row, i + 1, gap), _FAULTY)
            fracs.append(f)
        if fracs[-1] < fracs[0]:
            self.path = self.path.reversed()
            fracs = [1.0 - f for f in fracs]
        for i, (a, b) in enumerate(zip(fracs, fracs[1:])):
            if b <= a:
                raise GenSurfError(
                    "rail-order",
                    Words(
                        "rail {} does not meet sections {} and {} in the "
                        "order they were picked; put the sections in order "
                        "along the rail",
                        row, i + 1, i + 2), _FAULTY)
        return [(f, self.point(f)) for f in fracs]


class PolylineRail:

    def __init__(self, wire, n=400):
        self.pts = wire.discretize(Number=n)
        acc = [0.0]
        for a, b in zip(self.pts, self.pts[1:]):
            acc.append(acc[-1] + (b - a).Length)
        total = acc[-1] or 1.0
        self.fracs = [a / total for a in acc]

    def point(self, f):
        pts, fracs = self.pts, self.fracs
        if f <= fracs[0]:
            return pts[0]
        for i in range(1, len(fracs)):
            if fracs[i] >= f:
                span = fracs[i] - fracs[i - 1] or 1.0
                w = (f - fracs[i - 1]) / span
                return pts[i - 1] * (1 - w) + pts[i] * w
        return pts[-1]

    def direction(self, f):
        pts, fracs = self.pts, self.fracs
        for i in range(1, len(fracs)):
            if fracs[i] >= f:
                d = pts[i] - pts[i - 1]
                if d.Length > 1e-12:
                    d.normalize()
                    return d
        d = pts[-1] - pts[-2]
        d.normalize()
        return d

    def hits(self, section_wires):
        """[(fraction, point)] for every section, or None when a section
        falls between two samples or the order is not increasing."""
        found = []
        for wire in section_wires:
            best_i, best_d = 0, 1e18
            for i, p in enumerate(self.pts):
                d = wire.distToShape(Part.Vertex(p))[0]
                if d < best_d:
                    best_i, best_d = i, d
            if best_d > TOUCH_TOL:
                return None
            found.append((self.fracs[best_i], self.pts[best_i]))
        if any(b[0] <= a[0] for a, b in zip(found, found[1:])):
            return None
        return found


def place(rail_wires, section_wires, sampled_first=False):
    """[(rail, hits)] for every rail. sampled_first: keep the sampled
    rails when they reach every section (Lofts before version 4)."""
    if sampled_first:
        rails = [PolylineRail(w) for w in rail_wires]
        placed = []
        for rail in rails:
            hits = rail.hits(section_wires)
            if hits is None:
                break
            placed.append((rail, hits))
        else:
            return placed
    rails = [CurveRail(w) for w in rail_wires]
    return [(rail, rail.hits(section_wires, k + 1))
            for k, rail in enumerate(rails)]
