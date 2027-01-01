"""Isoparametric lines: where one of a surface's two parameters stays the
same. They are taken from the surface itself, so they are as simple as it
is: a line on a plane, a circle on a ball, a spline of the same degree."""

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS
from .skin import Skin, array

_TOUCH = 1e-4   # mm: a line that ends here goes on over the border


class Lines:
    """The lines of faces that may lie next to each other."""

    def __init__(self, faces, trimmed=True):
        self.skins = [Skin(face) for face in faces]
        self.trimmed = trimmed

    def on_face(self, k, axis, at):
        """The pieces, within the face, of the line along one parameter
        (0: u, 1: v) where the other one is at."""
        skin = self.skins[k]
        surface = skin.surface
        iso = surface.vIso(float(at)) if axis == 0 else \
            surface.uIso(float(at))
        try:
            whole = iso.toShape(*(float(x) for x in skin.range[axis]))
        except KERNEL_ERRORS:
            return []   # shrunk to a point
        if whole.Length < _TOUCH:
            return []
        if not self.trimmed or self._rectangle(skin.face):
            return [whole]
        return [e for e in whole.common(skin.face).Edges
                if e.Length > _TOUCH]

    @staticmethod
    def _rectangle(face):
        """Is nothing trimmed off within the face's own range?"""
        whole = face.Surface.toShape(*face.ParameterRange)
        return abs(whole.Area - face.Area) < 1e-9 * max(whole.Area, 1e-12)

    def through(self, k, place, axis):
        """The pieces through a place on face k (nearest first)."""
        at = np.array(self.skins[k].surface.parameter(App.Vector(*place)))
        spot = Part.Vertex(App.Vector(*place))
        return sorted(self.on_face(k, axis, at[1 - axis]),
                      key=lambda e: e.distToShape(spot)[0])

    def run_on(self, k, edge, axis):
        """The edge and its continuation over the borders of the faces, in
        order."""
        used = [edge]
        forward = self._onward(k, edge, True, used)
        back = self._onward(k, edge, False, used)
        return back[::-1] + [edge] + forward

    def _onward(self, k, edge, at_end, used):
        out = []
        for _ in range(4 * len(self.skins) + 4):
            t = edge.LastParameter if at_end else edge.FirstParameter
            place = edge.valueAt(t)
            way = array(edge.tangentAt(t)) * (1 if at_end else -1)
            found = self._next(k, place, way, used)
            if found is None:
                break
            k, edge, at_end = found
            used.append(edge)
            out.append(edge)
        return out

    def _next(self, k, place, way, used):
        """(face, piece, does it run from its start?) that goes on from a
        place. The line keeps its angle to the border, as if both faces
        were laid flat."""
        spot, best = Part.Vertex(place), None
        border = self._border(self.skins[k].face, place, spot)
        if border is None:
            return None
        for j, skin in enumerate(self.skins):
            if j == k or skin.face.distToShape(spot)[0] > _TOUCH:
                continue
            for axis in (0, 1):
                for piece in self.through(j, array(place), axis):
                    for start in (True, False):
                        t = piece.FirstParameter if start else \
                            piece.LastParameter
                        if (piece.valueAt(t) - place).Length > 10 * _TOUCH:
                            continue
                        ahead = array(piece.tangentAt(t)) * (
                            1 if start else -1)
                        bent = abs(float((ahead - way) @ border))
                        # then the one that turns less
                        score = round(bent, 3), -float(ahead @ way)
                        if bent < 0.5 and (best is None
                                           or score < best[0]) and \
                                not any(self.same(piece, u) for u in used):
                            best = score, j, piece, start
        return best and best[1:]

    @staticmethod
    def _border(face, place, spot):
        """Direction of the face's border at a place on it."""
        for edge in face.Edges:
            if edge.Degenerated or edge.distToShape(spot)[0] > _TOUCH:
                continue
            return array(edge.tangentAt(edge.Curve.parameter(place)))
        return None

    @staticmethod
    def same(a, b):
        middle = a.valueAt((a.FirstParameter + a.LastParameter) / 2)
        return abs(a.Length - b.Length) < _TOUCH and \
            b.distToShape(Part.Vertex(middle))[0] < _TOUCH


def joined(edges):
    """Edges in order as one wire, or the edge itself."""
    if len(edges) == 1:
        return edges[0]
    try:
        return Part.Wire(edges)
    except KERNEL_ERRORS:
        return Part.Wire(Part.__sortEdges__(edges))
