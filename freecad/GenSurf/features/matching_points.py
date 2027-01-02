"""Points of a Loft's sections that belong together because they were
picked.

Every point belongs to the section it lies on, so there is nothing to
assign. On open sections the points pair up in the order in which they
follow each other along the curve; on closed ones the first point picked
on each section belongs together and is its seam, and the others follow.
A section without points takes the places in between from the sections
around it. While somebody is still picking, a point that has no partner
yet waits.
"""

from ..words import Words, joined
from .base import GenSurfError, WARNING
from .loft_sections import Section
from .moves import length_text

import Part

_ON = 0.01   # mm: a point this close to a section lies on it
_SAME = 1e-6  # mm: picked twice
_SEAM = 1e-7


class MatchingPoints:
    def __init__(self, picks, wires):
        """picks: [(name, point)]; wires: the sections as picked."""
        self.issues = []
        self.of = {}   # {section: [points, as picked]}
        for name, point in picks:
            gaps = [w.distToShape(Part.Vertex(point))[0] for w in wires]
            k = min(range(len(gaps)), key=gaps.__getitem__)
            if gaps[k] > _ON:
                raise GenSurfError(
                    "matching-point-off",
                    Words(
                        "the matching point {} is {} away from section {}, "
                        "the nearest one; it has to lie on a section",
                        name, length_text(gaps[k]), k + 1), ["MatchingPoints"])
            points = self.of.setdefault(k, [])
            if all((point - p).Length > _SAME for p in points):
                points.append(point)
        counts = {k: len(points) for k, points in sorted(self.of.items())}
        self.count = min(counts.values()) if len(counts) > 1 else 0
        if len(set(counts.values())) > 1 or len(counts) == 1:
            rows = joined(", ", (Words("section {} has {}", k + 1, n)
                             for k, n in counts.items()))
            self.issues.append(GenSurfError(
                "matching-points-wait",
                Words(
                    "matching points: {}. Those without a partner on another "
                    "section have no effect yet",
                    rows), ["MatchingPoints"],
                severity=WARNING))
        self.of = {k: points[:self.count] for k, points in self.of.items()
                   if self.count}

    def seams(self, wires, known):
        """The seam points of the closed sections, {section: point}."""
        out = dict(known)
        for k, points in self.of.items():
            if wires[k].isClosed():
                out.setdefault(k, points[0])
        return out

    def sets(self, sections):
        """For each set of points that belong together, the point of every
        section, or None where it has none."""
        rows = [[None] * len(sections) for _ in range(self.count)]
        for k, points in self.of.items():
            section = sections[k]

            def along(point, section=section):
                share = section.nearest_fraction(point)
                return 0.0 if section.closed and share > 1.0 - _SEAM \
                    else share
            order = sorted(points, key=along)
            if section.closed:   # from the first one that was picked
                first = order.index(points[0])
                order = order[first:] + order[:first]
            for row, point in zip(rows, order):
                row[k] = point
        return rows


def positions(sections):
    """How far along the loft each section is, from the first one."""
    centres = [Section.centroid(s) for s in sections]
    out = [0.0]
    for a, b in zip(centres, centres[1:]):
        out.append(out[-1] + max((b - a).Length, 1e-9))
    return out
