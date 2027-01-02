"""The surface of a ball that rolled along an edge, put into the shape.

  * The two walls are cut along the contact lines; what lies between these
    and the edge goes. Where the ball rests on a rim, the wall goes up to
    there, and the rim stays as it is.
  * Where the edge ends at other faces, these cut the fillet off, and lose
    or gain the corner that it makes with the two walls.
  * Where it ends at the border of an open surface, the fillet goes from the
    border of one wall to that of the other.
"""

import FreeCAD as App
import Part

from .base import GenSurfError, KERNEL_ERRORS
from .cutting import _connected
from .known import Known
from .partly import Rejoining, gap_to, middle_of, points_along
from .rolling_edges import Rim
from .rolling_faces import SMOOTH, Strand, _End, divided_along
from .rolling_section import middle_of as middle_way
from .sewing import chained, united

_ROOM = 2e-5    # of the radius: places that count as one
_WIDE = 6.0     # of it: how far a face goes on past the end of an edge


class Ending:
    """What is at one end of the edge: the faces there, or none, and the
    borders of the walls that lead away from it."""

    def __init__(self, beside, place, room):
        self.place = place
        walls = {i for numbers in beside.numbers for i in numbers}
        self.faces = [i for i, face in enumerate(beside.faces)
                      if i not in walls and any(
                          v.Point.distanceToPoint(place) < room
                          for v in face.Vertexes)]
        self.borders = []
        for side in (0, 1):
            border = [e for e in beside.border(side) if e not in beside.own]
            found = [e for e in border if gap_to(e, place) < room]
            if self.faces:
                found += [e for e in border if e not in Known(found) and any(
                    k in self.faces for k in beside.owners(e))]
            else:
                found = [e for e in border if len(beside.owners(e)) == 1
                         and self._reached(e, found, border)]
            self.borders.append(found)

    @staticmethod
    def _reached(edge, start, border):
        """Is that one of these, or the next one on the border?"""
        ends = [v.Point for e in start for v in e.Vertexes]
        return any(edge.isSame(e) for e in start) or any(
            v.Point.distanceToPoint(p) < 1e-7
            for v in edge.Vertexes for p in ends)

    def leads_here(self, side, place, room):
        """Is a place on the border of a wall that starts here?"""
        return any(gap_to(edge, place) < room for edge in self.borders[side])


class _Strip(Strand):
    """The fillet; where faces cut it off, all of it that there is."""

    def __init__(self, path, section, cut_off):
        """cut_off: for start and end, whether faces do that"""
        self.cut_off = cut_off
        super().__init__(path, SMOOTH, section)

    def _limits(self):
        if self.path.closed:
            return None, None
        ends = list(super()._limits())
        for i, place in enumerate((self.path.start, self.path.end)):
            if self.cut_off[i]:
                ends[i] = _End(place, place)
        return tuple(ends)

    def lines(self, side):
        """The contact line, where there is a face to cut along it."""
        low, high = (self.path.start, self.path.end) if self.path.closed \
            else (ends[side] for ends in self.path.leaves)
        sides, out = self.rolling.walls[side].sides, []
        for patch in self.strip.parts:
            a, b = max(low, patch.low), min(high, patch.high)
            if b - a < 1e-9 * self.path.length or isinstance(
                    sides[patch.part.faces[side]], Rim):
                continue
            out.append(patch.surface().uIso(float(side)).toShape(a, b))
        return out


class RolledIn(Rejoining):
    """shape with the fillet of one strip in it."""

    def __init__(self, beside, strip, endings, rests=()):
        """endings: an ``Ending`` for the start and for the end of the
        strip, none if it is closed; rests: the edges the ball rests on"""
        self.rests = rests
        self.beside, self.strip, self.endings = beside, strip, endings
        self.shape, self.size = beside.shape, strip.size
        self.room = _ROOM * strip.size

    @staticmethod
    def failed():
        return GenSurfError(
            "fillet-failed", "the fillet does not fit together with the "
            "faces around it", ("Radius",))

    def build(self):
        try:
            return self._built()
        except KERNEL_ERRORS:
            raise self.failed() from None

    def _built(self):
        self.pieces, arcs = self._cut_off()
        stay, gone = [], []
        for side in (0, 1):
            left, lost = self._wall(side)
            stay += left
            gone += lost
        ours = {i for numbers in self.beside.numbers for i in numbers}
        ends = {}
        for ending in self.endings:
            for i in ending.faces:
                ends[i] = self._end(i, ending, arcs, gone)
        for i, face in enumerate(self.beside.faces):
            if i not in ours:
                stay += ends.get(i) or [face]
        return self._joined(self._on_rims(stay))

    def _on_rims(self, stay):
        """All faces, those of the fillet with the very edges it rests on,
        not with what comes near them."""
        rims = Known(self.rests)
        at = [i for i, face in enumerate(stay)
              if any(edge in rims for edge in face.Edges)]
        faces = stay + self.pieces
        if at:  # of two edges that are the same the first one stays
            at += range(len(stay), len(faces))
            for i, face in zip(at, united([faces[i] for i in at], self.room)
                               or ()):
                faces[i] = face
        return faces

    # -- the ends -----------------------------------------------------------

    def _cut_off(self):
        """(the faces of the fillet, the edges where faces cut it off)"""
        faces = self.strip.faces
        tools = [self._beyond(i, ending) for ending in self.endings
                 for i in ending.faces]
        if not tools:
            return faces, []
        _all, images = faces[0].generalFuse(faces[1:] + tools, self.room)
        pieces = [f for group in images[:len(faces)] for p in group
                  for f in p.Faces]
        cuts = Known(e for group in images[len(faces):] for p in group
                     for e in p.Edges)
        groups = _connected(pieces, lambda face: face.Edges, cuts)
        path = self.strip.path
        a, b = (sum(ends[:2]) / 2.0 for ends in path.leaves)
        ball = path.ball((a + b) / 2.0)
        middle = App.Vector(*(ball.centre
                              + ball.radius * middle_way(ball)[1]))
        kept = min(groups, key=lambda group: min(
            gap_to(face, middle) for face in group))
        arcs = [e for face in kept for e in face.Edges
                if e in cuts and not e.Degenerated]
        return kept, arcs

    def _beyond(self, number, ending):
        """A face at an end, and what its surface is next to it."""
        face = self.beside.faces[number]
        surface = face.Surface
        if isinstance(surface, Part.Plane):
            u, v = surface.parameter(ending.place)
            wide = _WIDE * max(self.strip.size, max(
                b.radius for b in self.strip.track.balls))
            wide = max(wide, 2.0 * max(
                e.BoundBox.DiagonalLength for border in ending.borders
                for e in border) if any(ending.borders) else wide)
            return surface.toShape(u - wide, u + wide, v - wide, v + wide)
        if self.beside.convex:
            return face
        ranges, bounds = face.ParameterRange, surface.bounds()
        wider = []
        for a, b, low, high in zip(ranges[::2], ranges[1::2], bounds[::2],
                                   bounds[1::2]):
            more = 0.5 * (b - a)
            wider += [max(a - more, low), min(b + more, high)]
        return surface.toShape(*wider)

    def _end(self, number, ending, arcs, gone):
        """A face at an end, without the corner that the fillet takes off,
        or with the one it adds."""
        face = self.beside.faces[number]
        tool = self._beyond(number, ending)
        arcs = [e for e in arcs if all(
            gap_to(tool, p) < 2.0 * self.room
            for p in points_along(e, 0.1, 0.5, 0.9))]
        rim = Part.makeCompound(face.Edges)
        sides = [e for piece in gone for e in piece.Edges
                 if not e.Degenerated and all(
                     gap_to(rim, p) < self.room
                     for p in points_along(e, 0.1, 0.5, 0.9))]
        if not arcs:
            return [face]
        if self.beside.convex:
            found, images = divided_along(face, arcs, self.size)
            pieces = [f for p in images[0] for f in p.Faces]
            corner = Part.makeCompound(sides)
            return [piece for piece in pieces if not any(
                gap_to(corner, middle_of(e)) < self.room
                for e in piece.Edges)]
        wire = self._ring(arcs + sides)
        corner = Part.Face(face.Surface, wire)
        if not corner.isValid():
            corner.validate()
        return face.fuse([corner], self.room).removeSplitter().Faces

    def _ring(self, edges):
        wires = chained(edges, self.room)
        if len(wires) != 1 or not wires[0].isClosed() or \
                len(wires[0].Edges) != len(edges):
            raise self.failed()
        return wires[0]

    # -- the walls ----------------------------------------------------------

    def _wall(self, side):
        """(what stays of a wall, what goes), as faces"""
        whole = self.strip.rolling.walls[side].whole
        lines = self.strip.lines(side)
        cuts, pieces = Known(), whole.Faces
        if lines:
            _all, images = divided_along(whole, lines, self.size)
            pieces = [f for p in images[0] for f in p.Faces] or pieces
            cuts = Known(e for group in images[1:] for p in group
                         for e in p.Edges)
        own = Part.makeCompound(list(self.beside.own))
        stay, gone = [], []
        for group in _connected(pieces, lambda face: face.Edges, cuts):
            here = any(all(gap_to(own, p) < self.room
                           for p in points_along(e, 0.2, 0.5, 0.8))
                       for face in group for e in face.Edges
                       if not e.Degenerated and e not in cuts)
            (gone if here else stay).extend(group)
        if not gone:
            raise self.failed()
        return stay, gone
