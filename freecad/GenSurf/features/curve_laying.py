"""What a smoothed curve has to lie on: faces of any shape.

A new piece is computed in space first. Its feet on the surface are then
joined by a cubic spline that still starts and ends with the same place,
direction and curvature, with as many feet as it takes to stay on the
surface in between.
"""

import numpy as np

import FreeCAD as App
import Part

from .curve_chain import Piece, vector
from .skin import Skin, array
from .smooth import Cubic

_ON = 2e-6          # mm: how closely a new piece follows the surface
_MOST = 257         # places that carry one piece
_FEWEST = 9


class Ground:
    def __init__(self, shape):
        self.shape = shape if len(shape.Faces) > 1 else shape.Faces[0]
        self.skins = [Skin(face) for face in shape.Faces]
        self._last = self.skins[0]

    def far(self, point):
        """How far a point is from the surface."""
        return self.shape.distToShape(Part.Vertex(vector(point)))[0]

    def place(self, point):
        """The place on the surface nearest to a point next to it."""
        spot = vector(point)
        at = self._last.parameter(spot)
        place = self._last.place(*at)
        if self._last.face.isPartOfDomain(*self._last.in_range(at)):
            if len(self.skins) == 1 or \
                    np.linalg.norm(place - point) < 1e-9:
                return place
        _far, pairs, info = self.shape.distToShape(Part.Vertex(spot))
        if len(self.skins) > 1:
            self._last = self._owner(pairs[0][0])
        return array(pairs[0][0])

    def _owner(self, place):
        spot = Part.Vertex(place)
        return min(self.skins, key=lambda s: s.face.distToShape(spot)[0])

    def laid(self, piece, start, end):
        """A piece put onto the surface between two frames, or None where
        the surface itself has an edge in the way."""
        count = _FEWEST
        while count <= _MOST:
            rows = np.array([self.place(array(piece.curve.value(piece.at(
                piece.length * n / (count - 1))))) for n in range(count)])
            # the ends are where the curve is, a rounding beside the surface
            share = np.linspace(0.0, 1.0, count)
            share = (share ** 3 * (10 - 15 * share + 6 * share ** 2))[:, None]
            rows += (1 - share) * (start.place - rows[0]) + \
                share * (end.place - rows[-1])
            made = self._through(rows, start, end)
            if made is None:
                return None
            if self._follows(made):
                return [made]
            count = 2 * count - 1
        return None

    @staticmethod
    def _through(rows, start, end):
        steps = np.linalg.norm(np.diff(rows, axis=0), axis=1)
        if steps.min() <= 0.0:
            return None
        at = np.concatenate(([0.0], np.cumsum(steps)))
        for _ in range(2):      # along the curve, not from place to place
            cubic = Cubic(at, 2, 2)
            poles = cubic.inverse @ np.vstack((
                rows, start.way, start.bend, end.way, end.bend))
            knots, counts = np.unique(cubic.knots, return_counts=True)
            curve = Part.BSplineCurve()
            curve.buildFromPolesMultsKnots(
                [App.Vector(*p) for p in poles], counts.tolist(),
                knots.tolist(), False, 3)
            at = np.concatenate(([0.0], np.cumsum(
                [curve.length(a, b) for a, b in zip(at, at[1:])])))
        return Piece(curve, curve.FirstParameter, curve.LastParameter, True)

    def _follows(self, piece):
        knots = piece.curve.getKnots()
        places = [array(piece.curve.value(a + (b - a) * f))
                  for a, b in zip(knots, knots[1:]) for f in (0.3, 0.7)]
        return all(np.linalg.norm(self.place(p) - p) < _ON for p in places)
