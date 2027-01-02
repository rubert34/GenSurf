"""From the picked edges of a Fill to its face.

``Filling`` puts the ring in order, finds which surface each edge continues,
looks at the corners, and then tries the layouts that suit the ring, each
with more and more cells until the measured face is good enough. The best
measured one is kept.
"""

from collections import namedtuple

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import GenSurfError, KERNEL_ERRORS
from .fill_engine import Engine
from .fill_layout import (Flat, Round, Square, four_sides, inside,
                          newell, split_at_corners)
from .fill_measure import follow
from .fill_ring import corners, rings, unit
from .skin import Skin

_SPANS = 10, 16, 26, 40, 56
_ROUGH = 3           # of these, where no surface can be smooth everywhere
_GAIN = 0.7          # refining that gains less is given up
#: of the limits: no need for more cells, where these are still few
_ENOUGH, _FEW = 0.3, 20
_LEVEL = 1e-7        # of the size: this flat is a plane
_DENSE = 40

#: found: what fill_measure says of each side; kind: what it is, in words;
#: four: has it four sides of its own; folds: does it turn over; misses: how
#: far it stays from each place inside
Made = namedtuple("Made", "face found kind four folds misses")


class Filling:
    def __init__(self, sides, widest, layout="Automatic"):
        self.sides, self.layout = sides, layout
        self.loops, self.gaps = rings(sides, widest)
        self.notes = []
        self._place()
        self._neighbours()
        self.corners = [c for loop in self.loops
                        for c in corners(loop, self.size)]
        self.lost = self._lost(self.corners)
        self.excused = self._lost(c for c in self.corners if c.disagrees())

    @staticmethod
    def _lost(found):
        """{id(side): what is let go at its start and at its end, as (from
        this order on, over this share of it)}"""
        lost = {}
        for corner in found:
            for end, side in ((1, corner.sides[0]), (0, corner.sides[1])):
                lost.setdefault(id(side), [(3, 0), (3, 0)])[end] = \
                    corner.lost[1 - end], corner.reach
        return lost

    # -- where the ring is -------------------------------------------------

    def _points(self, loop):
        shares = np.arange(_DENSE) / _DENSE
        return np.concatenate([s.points(shares) for s in loop])

    def _place(self):
        outlines = [self._points(loop) for loop in self.loops]
        every = np.concatenate(outlines)
        self.size = float(np.linalg.norm(np.ptp(every, axis=0)))
        areas = [newell(p) for p in outlines]
        spread = [np.linalg.norm(np.ptp(p, axis=0)) for p in outlines]
        first = int(np.argmax(spread))
        self.loops.insert(0, self.loops.pop(first))
        areas.insert(0, areas.pop(first))
        outlines.insert(0, outlines.pop(first))
        self.middle = outlines[0].mean(axis=0)
        area = np.linalg.norm(areas[0])
        self.normal = areas[0] / area if area > 1e-9 * self.size ** 2 \
            else np.array((0.0, 0.0, 1.0))
        for loop, own in list(zip(self.loops, areas))[1:]:
            if own @ self.normal > 0:    # holes go round the other way
                loop.reverse()
                for side in loop:
                    side.reverse()
        flat = Flat(self.loops, self.size, self.middle, self.normal)
        self.flat = flat if flat.usable() else None
        if len(self.loops) > 1:
            self._check_holes(flat)
        off = (every - self.middle) @ self.normal
        self.level = np.abs(off).max() < _LEVEL * self.size

    def _check_holes(self, flat):
        if self.flat is None:
            raise GenSurfError(
                "ring-holes", "there is more than one ring of edges, and "
                "seen from the side they cross each other or stand too "
                "steep: holes inside the ring only work where all of it can "
                "be laid flat")
        for loop, line in zip(self.loops[1:], flat.lines[1:]):
            within = [inside([other], line[:1])[0] for other in flat.lines
                      if other is not line]
            if not within[0] or any(within[1:]):
                raise GenSurfError(
                    "ring-apart", Words(
                        "the edges form separate rings, and the one with {} "
                        "is not inside the largest: make a fill for each",
                        loop[0].name()), sub_elements=loop[0].picks())

    # -- what it continues ---------------------------------------------------

    def _neighbours(self):
        if not any(s.order for s in self.sides):
            return
        shares = np.array([0.25, 0.5, 0.75])
        layout, surface = self.flat, None
        if layout is None:
            layout = self._round()
            engine = Engine(self.loops, layout, self.size, self.middle)
            surface = engine.solve(_SPANS[0])
        replaced = []
        for loop in self.loops:
            for side in loop:
                if not side.order:
                    continue
                at, way = layout.at(side, shares)
                inward = way @ layout.axes if surface is None else \
                    Engine._along(*surface, at, way)
                if side.choose(unit(inward)):
                    replaced.append(side.name())
        if replaced:
            self.notes.append(
                Words(
                    "At {} it continues a surface that lies on the same side "
                    "as the fill, as if in its place.",
                    joined(', ', replaced)))

    def _round(self):
        loop = self.loops[0]
        found = corners(loop, self.size)
        return Round(loop, split_at_corners(loop, found), self.size)

    def _square(self):
        if len(self.loops) > 1:
            return None
        loop = self.loops[0]
        groups = four_sides(loop, self.corners, self.normal)
        return groups and Square(loop, groups, self.size)

    # -- making it ---------------------------------------------------------

    def is_plane(self, through, bulge):
        """Is a flat face all there is to it?"""
        if not self.level or bulge or self.flat is None:
            return False
        if len(through) and np.abs((through - self.middle) @ self.normal
                                   ).max() > _LEVEL * self.size:
            return False
        for side in self.sides:
            if side.skin is None:
                continue
            p = side.places(np.linspace(0, 1, 9))
            if np.abs(p.normal @ self.normal).min() < 1 - 1e-12 or \
                    np.abs(p.bend).max() * self.size > 1e-7:
                return False
        return True

    def plane(self, turned):
        normal = App.Vector(*(-self.normal if turned else self.normal))
        return self._face(Part.Plane(App.Vector(*self.middle), normal))

    def edges(self, loop):
        """The edges of a ring, as picked, or moved to close its gaps. New
        ones: an edge that remembers the surface it came from would bring
        that surface into the face."""
        out = []
        for side in loop:
            if not side.shift.any():
                out.append(side.edge.Curve.toShape(
                    *side.edge.ParameterRange))
                continue
            curve = side.edge.Curve.toBSpline(*side.edge.ParameterRange)
            start, stop = side.shift if side.forward else side.shift[::-1]
            knots, degree = curve.KnotSequence, curve.Degree
            first, last = knots[degree], knots[-degree - 1]
            for k in range(curve.NbPoles):
                at = sum(knots[k + 1:k + 1 + degree]) / degree
                share = (at - first) / (last - first)
                move = (1 - share) * start + share * stop
                curve.setPole(k + 1, curve.getPole(k + 1)
                              + App.Vector(*move))
            out.append(curve.toShape())
        return out

    def _face(self, surface):
        wires = [Part.Wire(Part.__sortEdges__(self.edges(loop)))
                 for loop in self.loops]
        face = Part.Face(surface, wires[0])
        if len(wires) > 1:
            face.validate()
            face.cutHoles(wires[1:])
        face.validate()
        return face

    def candidates(self):
        """The layouts worth trying, the likely best first."""
        out = []
        if self.layout != "Trimmed":
            square = self._square()
            if square is not None:
                out.append(square)
        if not out or self.layout == "Automatic":
            out.append(self.flat or self._round())
        return out

    def _turned(self):
        """Should the normal of the face point the other way from the ring's?
        It agrees with the first neighbour's, or points up."""
        for side in self.sides:
            if side.skin is not None:
                back = side.skin.face.Orientation == "Reversed"
                return (side.turn < 0) != back
        return self.normal[np.argmax(np.abs(self.normal) > 0.1)
                           if abs(self.normal[2]) <= 0.1 else 2] < 0

    def make(self, through=(), within=0.0, bulge=0.0):
        """The best face: see Made."""
        through = np.asarray(through, float).reshape(-1, 3)
        known = self._reached(through)
        turned = self._turned()
        if self.is_plane(through, bulge):
            face = self.plane(turned)
            return Made(face, self._measured(face), "A plane.", False, False,
                        self._misses(face, known, through))
        height = (-bulge if turned else bulge) / self.size
        best = None
        for layout in self.candidates():
            engine = Engine(self.loops, layout, self.size, self.middle,
                            self.lost, through[known])
            before = start = None
            for spans in _SPANS[:_ROUGH if self.excused else None]:
                surface = start = engine.solve(spans, start)
                if bulge:
                    surface = engine.swollen(*start, height)
                made = self._finished(engine, surface, turned)
                if made is None:
                    continue
                past = max(f.past for f in made.found) + 1e3 * made.folds
                if best is None or past < best[0]:
                    best = past, made, engine, start
                if past <= (_ENOUGH if spans < _FEW else 1.0) or \
                        before and past > _GAIN * before and \
                        (past <= 1.0 or spans > _FEW):
                    break
                before = past
            if best is not None and best[0] <= 1.0:
                break
        if best is None:
            raise GenSurfError(
                "fill-failed", "no surface could be put into this ring: try "
                "Position at some edges, or divide the ring in two")
        _past, made, engine, surface = best
        if within and len(engine.through):
            surface = self._nearer(engine, surface, within / self.size)
            if bulge:
                surface = engine.swollen(*surface, height)
            made = self._finished(engine, surface, turned) or made
        return made._replace(misses=self._misses(made.face, known, through))

    def _reached(self, through):
        """Which of the places can the fill reach: those over the inside of
        the ring. With steep neighbours it may also swell out past it."""
        steep = self.flat is None or any(
            np.abs(side.places(np.array([0.5])).normal @ self.normal)[0] < 0.5
            for side in self.sides if side.skin is not None)
        return np.ones(len(through), bool) if steep else \
            self.flat.inside(self.flat.project(through))

    @staticmethod
    def _nearer(engine, surface, within):
        """The calmest surface that stays this near to what is inside."""
        grid, _poles = surface
        spans = max(grid.cells)
        good, low, high = surface, None, None
        weight = 1.0
        for _step in range(14):
            engine.near = weight
            tried = engine.solve(spans, surface)
            if engine.farthest(*tried) <= within:
                good, high = tried, weight
            else:
                low = weight
            if low is not None and high is not None:
                if high / low < 1.3:
                    break
                weight = (low * high) ** 0.5
            else:
                weight *= 8.0 if high is None else 1 / 8.0
        return good

    def _measured(self, face):
        return [follow(s, face, self.size, self.excused.get(id(s)))
                for s in self.sides]

    def _finished(self, engine, surface, turned):
        shape = engine.surface(*surface, turned)
        four = not engine.layout.trimmed
        try:
            face = shape.toShape().Faces[0] if four else self._face(shape)
            if face.isNull() or not face.isValid() or face.Area < 1e-14:
                return None
            kind = ("A surface with four sides of its own"
                    if four else "A trimmed surface") + \
                Words(
                    ", {} x {} control points.",
                    shape.NbUPoles, shape.NbVPoles)
            return Made(face, self._measured(face), kind, four,
                        engine.folds(*surface), ())
        except KERNEL_ERRORS:
            return None

    @staticmethod
    def _misses(face, known, through):
        """How far each place inside is from the face; without end if it is
        not inside the ring."""
        skin = Skin(face)
        return [float(np.linalg.norm(
            skin.place(*skin.parameter(App.Vector(*place))) - place))
            if there else np.inf for place, there in zip(through, known)]
