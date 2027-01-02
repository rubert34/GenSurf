"""Corners where three or more fillets meet, with more room than they take.

The fillets end a given length before the corner, each square to its edge.
On the faces between them the lines along which they touch run on into each
other in a curve, and the surface of a Fill closes what is open then,
tangent to the fillets and to the faces.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .continuation import Slopes
from .cutting import _connected
from .fill_build import Filling
from .fill_ring import Side
from .kernel_fillets import new_faces
from .known import Known
from .partly import Rejoining, gap_to, middle_of, points_along
from .rolling_faces import divided_along
from .sewing import chained
from .skin import array

_ROOM = 2e-5        # of the size of the fillet: places that count as one
_WIDE = 4.0         # of it: how far a section is looked for
_LEAST = 0.05       # of it: how far the lines have to be from meeting
_HANDLE = 0.35      # of the way to where the lines would meet
_SAME = 1e-7


class Arm:
    """A fillet at one of its ends, where it runs into a corner."""

    def __init__(self, chain, at_start):
        self.chain, self.at_start = chain, at_start

    def cut(self, reach):
        """(the place on the edge so far from the corner, the unit way of
        the edge there, to the corner)"""
        share = reach / self.chain.length
        edge, at = self.chain.parameter(
            share if self.at_start else 1.0 - share)
        place, way = edge.valueAt(at), edge.tangentAt(at)
        small = 1e-4
        ahead = self.chain.place(share - small if self.at_start
                                 else 1.0 - share + small)
        return place, way if way.dot(ahead - place) > 0 else -way


def corners(shape, chains):
    """[(place, [Arm])] where three or more chains meet, and no other edge
    does."""
    found = []
    for chain in chains:
        if chain.closed:
            continue
        for at_start, place in zip((True, False), chain.ends()):
            arms = next((arms for p, arms in found
                         if p.distanceToPoint(place) < _SAME), None)
            if arms is None:
                arms = []
                found.append((place, arms))
            arms.append(Arm(chain, at_start))
    return [(place, arms) for place, arms in found if len(arms) > 2
            and sum(any(v.Point.distanceToPoint(place) < _SAME
                        for v in edge.Vertexes) for edge in shape.Edges
                    if not edge.Degenerated) == len(arms)]


class _TooShort(Exception):
    """The fillets do not end before they run into each other."""


class Lead:
    """Where a fillet ends on a face: the place, the way to the corner of
    the line along which it touches, and how that line bends."""

    far = 0.0   # the way to where it would meet the one of the next fillet

    def __init__(self, face, place, cuts):
        edge = min((e for e in face.Edges if not e.Degenerated),
                   key=lambda e: gap_to(e, place))
        at = edge.Curve.parameter(place)
        _spot, to_corner = min(cuts, key=lambda cut: abs(
            (place - cut[0]).dot(cut[1]))
            + 1e-3 * place.distanceToPoint(cut[0]))
        way = edge.tangentAt(at)
        self.place = place
        self.way = array(way if way.dot(to_corner) > 0 else -way)
        bend = edge.curvatureAt(at)
        self.bend = bend * array(edge.normalAt(at)) if bend * \
            edge.Length > 1e-9 else np.zeros(3)


def _meet(one, other):
    """How far two lines go on until they are nearest to each other."""
    off = array(other.place) - array(one.place)
    far, along = np.linalg.norm(off), one.way @ other.way
    flat = 1.0 - along ** 2
    if flat < 1e-4:
        return far, far
    return tuple(min(x, 2.0 * far) for x in (
        (off @ one.way - along * (off @ other.way)) / flat,
        (along * (off @ one.way) - off @ other.way) / flat))


def _curve(face, one, other):
    """A curve on a face from one fillet to the next, which leaves both
    along the lines where they touch the face, and bends as these do."""
    surface = face.Surface
    spots = [np.array(surface.parameter(lead.place)) for lead in (one, other)]
    for i, period in enumerate((
            surface.isUPeriodic() and surface.UPeriod(),
            surface.isVPeriodic() and surface.VPeriod())):
        if period:
            spots[1][i] += period * round(
                (spots[0][i] - spots[1][i]) / period)
    halves, slopes = [], Slopes(surface)
    for spot, lead in zip(spots, (one, other)):
        step = _HANDLE * lead.far
        first = np.array([array(d) for d in slopes.first(*spot)]).T
        uu, uv, vv = (array(d) for d in slopes.second(*spot))
        u, v = way = np.linalg.lstsq(first, lead.way, rcond=None)[0]
        bend = np.linalg.lstsq(
            first, lead.bend - u * u * uu - 2.0 * u * v * uv - v * v * vv,
            rcond=None)[0]
        halves.append([spot, spot + step * way,
                       spot + 2.0 * step * way + 1.25 * step ** 2 * bend])
    line = Part.Geom2d.BezierCurve2d()
    line.setPoles([App.Base.Vector2d(*p)
                   for p in halves[0] + halves[1][::-1]])
    return line.toShape(surface)


class WiderCorners(Rejoining):
    """A shape with fillets, with its corners made again."""

    def __init__(self, shape, filleted, found, size, reach, order=1):
        """found: the ``corners``; size: of the fillets, about; reach: how
        far before a corner they end; order: what the surface there
        continues, 1 tangency, 2 curvature. After build, angle (degrees)
        and bend (a share) say how well it does."""
        self.shape, self.size, self.reach = shape, size, reach
        self.order = order
        self.room = _ROOM * size
        self.corners = found
        new = set(new_faces(shape, filleted, size))
        self.fillet = [f for i, f in enumerate(filleted.Faces) if i in new]
        self.rest = [f for i, f in enumerate(filleted.Faces)
                     if i not in new]
        self.patches, self.angle, self.bend = [], 0.0, 0.0

    @staticmethod
    def failed():
        return GenSurfError(
            "corner-failed", "no smooth surface closes the corner with this "
            "reach: try another one, or 0 for the corner as the fillets "
            "make it", ("CornerReach",))

    def build(self):
        self._check_lengths()
        try:
            for place, arms in self.corners:
                self._corner(place, arms)
            return self._joined(self.rest + self.fillet + self.patches)
        except KERNEL_ERRORS:
            raise self.failed() from None

    def _check_lengths(self):
        taken = {}
        for _place, arms in self.corners:
            for arm in arms:
                taken.setdefault(id(arm.chain), [arm.chain, 0])[1] += 1
        for chain, ends in taken.values():
            if ends * self.reach > 0.999 * chain.length:
                raise GenSurfError(
                    "corner-reach-long", Words(
                        "an edge is only {:.4g} mm long",
                        chain.length)
                    + (", with a corner at both ends" if ends > 1 else "")
                    + Words(
                        ": the corner reach has to be less than {:.4g} mm",
                        chain.length / ends), ("CornerReach",))

    def _corner(self, place, arms):
        cuts = [arm.cut(self.reach) for arm in arms]
        try:
            kept, gone, arcs = self._cut_off(place, cuts)
            found = self._on_faces(arcs, cuts)
        except _TooShort:
            raise self._too_short(place, arms) from None
        self.fillet = kept
        sides = [self._side(e, kept) for e in arcs]
        corner = Part.makeCompound([e for f in gone for e in f.Edges
                                    if not e.Degenerated])
        for number, leads in found:
            self.rest[number], edges = self._up_to(
                self.rest[number], leads, corner)
            sides += [self._side(e, [self.rest[number]]) for e in edges]
        made = Filling(sides, 10.0 * self.room).make()
        self.angle = max([self.angle] + [f.angle for f in made.found])
        self.bend = max([self.bend] + [f.curve for f in made.found])
        self.patches.append(made.face)

    # -- the fillets --------------------------------------------------------

    def _cut_off(self, place, cuts):
        """(what stays of the fillets, what goes, the edges between)"""
        every = Part.makeCompound(self.fillet)
        lines = [edge for cut in cuts for edge in self._section(every, *cut)]
        count = len(self.fillet)
        _all, images = self.fillet[0].generalFuse(
            self.fillet[1:] + lines, self.room)
        pieces = []     # a face that no line is on has no image
        for face, group in zip(self.fillet, images):
            pieces += [f for p in group for f in p.Faces] or [face]
        arcs = Known(e for group in images[count:] for p in group
                     for e in p.Edges)
        groups = _connected(pieces, lambda face: face.Edges, arcs)
        gone = min(groups, key=lambda group: min(
            gap_to(face, place) for face in group))
        border = Known(e for face in gone for e in face.Edges)
        return [f for group in groups if group is not gone for f in group], \
            gone, [e for e in arcs if e in border]

    def _section(self, every, place, way):
        """The line in which a plane square to the edge cuts its fillet."""
        wide = _WIDE * self.size
        plane = Part.Plane(place, way)
        cut = every.section(plane.toShape(-wide, wide, -wide, wide))
        wires = Part.sortEdges(cut.Edges, self.room)
        if not wires:
            raise self.failed()
        return min(wires, key=lambda edges: min(
            gap_to(e, place) for e in edges))

    def _side(self, edge, faces):
        """What the surface continues at one edge of the hole."""
        return Side(edge, self.order, [f for f in faces if any(
            e.isSame(edge) for e in f.Edges)])

    # -- on the faces -------------------------------------------------------

    def _on_faces(self, arcs, cuts):
        """[(number of a face, the two ``Lead`` on it)] around a corner"""
        ends = [v.Point for e in arcs for v in e.Vertexes]
        ends = [p for p in ends if sum(
            p.distanceToPoint(q) < self.room for q in ends) == 1]
        if len(ends) != 2 * len(cuts):
            raise _TooShort
        out = []
        for number, face in enumerate(self.rest):
            rim = Part.makeCompound(face.Edges)
            mine = [p for p in ends if gap_to(rim, p) < self.room]
            if not mine:
                continue
            if len(mine) != 2:
                raise self.failed()
            leads = [Lead(face, p, cuts) for p in mine]
            for lead, far in zip(leads, _meet(*leads)):
                lead.far = far
                if far < _LEAST * self.size:
                    raise _TooShort
            out.append((number, leads))
        if len(out) != len(cuts):
            raise self.failed()
        return out

    def _up_to(self, face, leads, corner):
        """(a face without what lies beyond the curve between two leads; its
        edges there)"""
        line = _curve(face, *leads)

        def beyond(edge):
            return gap_to(corner, middle_of(edge)) < self.room
        _all, images = divided_along(face, [line], self.size)
        edges = [e for p in images[1] for e in p.Edges]
        kept = [f for p in images[0] for f in p.Faces if not any(
            beyond(e) for e in f.Edges if not e.Degenerated)]
        if len(kept) == 1 and all(e in Known(kept[0].Edges) for e in edges):
            return kept[0], edges
        # it goes outside the face, which has to grow up to it then
        points = [Part.Vertex(lead.place) for lead in leads]
        around = [e for p in Part.makeCompound(face.Edges).generalFuse(
            points, self.room)[0].Edges for e in p.Edges]
        wires = chained([e for e in around if not beyond(e)] + [line],
                        self.room)
        wires.sort(key=lambda w: -w.BoundBox.DiagonalLength)
        made = Part.Face(face.Surface, wires[0])
        for hole in wires[1:]:
            made = made.cut(Part.Face(face.Surface, hole)).Faces[0]
        if not made.isValid():
            made.validate()
        edges = [e for e in made.Edges if all(
            gap_to(line, p) < self.room
            for p in points_along(e, 0.1, 0.5, 0.9))]
        if not edges or not made.isValid():
            raise self.failed()
        return made, edges

    def _too_short(self, place, arms):
        """Says from where on it would do."""
        least = None
        for reach in np.array((1.5, 2.0, 3.0, 5.0, 8.0)) * self.size:
            if reach < self.reach or any(
                    reach > 0.99 * arm.chain.length for arm in arms):
                continue
            cuts = [arm.cut(reach) for arm in arms]
            try:
                found = self._on_faces(self._cut_off(place, cuts)[2], cuts)
            except (_TooShort, *KERNEL_ERRORS):
                continue
            least = reach + 1.1 * _LEAST * self.size - min(
                lead.far for _number, leads in found for lead in leads)
            break
        return GenSurfError(
            "corner-reach-short", "the fillets take up more of the corner "
            "than that by themselves: " + (
                "the edges are too short for a corner reach"
                if least is None else Words(
                    "the corner reach has to be at least about {:.3g} mm",
                    least)), ("CornerReach",))
