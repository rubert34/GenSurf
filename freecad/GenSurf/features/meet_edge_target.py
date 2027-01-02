"""What an edge is to meet: a curve, with the surface that it lies on.

``Target`` follows a chain of edges and knows at every place of it the
point, the direction, and how the surface there is turned and bends.
``Pairing`` says which place of it belongs to which place of the edge.
"""

import math
from collections import namedtuple

import FreeCAD as App
import numpy as np
import Part

from ..words import Words
from . import loft_engine, loft_sections
from .base import GenSurfError, curve_wires
from .loft_frame import Walk, unit
from .skin import Skin
from .smooth import Rising

KINK = 0.5           # degrees: less is as good as smooth
_TABLE = 129         # places that a search starts from
_OFF = 0.01          # mm: a curve this far from its support is off it
_EVEN = 0.01         # of the length: as good as the nearest place
_NODES = (2, 3, 5, 9)
_BESIDE = 1e-6       # of the target: just before or after a joint
_LEAST = 0.02        # of the edge: what it has to cover of the target

#: Places of a target, an array each: points, unit directions; and of the
#: surface there, or None without one: unit normals, derivatives along its
#: own parameters, and how it leaves its tangent plane (n, 3)
Spots = namedtuple("Spots", "points ahead normal du dv second")


def dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def bends(du, dv, second, t, b):
    """How surfaces leave their tangent plane along two directions square
    to each other, and between them: (n, 2, 2)."""
    metric = np.stack([dot(du, du), dot(du, dv), dot(du, dv), dot(dv, dv)],
                      axis=1).reshape(-1, 2, 2)
    sides = np.stack([dot(du, t), dot(du, b), dot(dv, t), dot(dv, b)],
                     axis=1).reshape(-1, 2, 2)
    parts = np.linalg.solve(metric, sides)
    form = second[:, [0, 1, 1, 2]].reshape(-1, 2, 2)
    return np.einsum("nki,nkl,nlj->nij", parts, form, parts)


class _Foot(loft_engine.Foot):
    def near(self, point, u, v):
        """(u, v) of the place nearest to a point, close to (u, v)."""
        return self._walk(point, u, v) or self._surface.parameter(
            App.Vector(*point))


class Target:
    def __init__(self, picked, slot, support_slot):
        """picked: [(edge, its face or None)], in any order."""
        self.slot, self.support_slot = slot, support_slot
        edges = [edge for edge, _face in picked]
        wires = curve_wires(edges[0] if len(edges) == 1
                            else Part.makeCompound(edges))
        if len(wires) != 1:
            raise GenSurfError(
                "meet-target-pieces", Words(
                    "the target is {} separate curves. Pick edges that "
                    "follow each other",
                    len(wires)), [slot])
        section = loft_sections.Section.from_wire(wires[0])
        self.closed, self.length = section.closed, section.length
        self._faces = self._of_pieces(section, picked)
        self.supported = all(face is not None for face in self._faces)
        self._skins = [Skin(face) for face in self._faces] \
            if self.supported else []
        self._feet = [_Foot(s.surface, s.slopes) for s in self._skins]
        self._signs = np.ones(len(section.pieces))
        self.off = 0.0
        self._starts = {}
        self._follow(section)
        if self.supported:
            self._agree()

    @staticmethod
    def _of_pieces(section, picked):
        out = []
        for curve, a, b in section.pieces:
            middle = Part.Vertex(curve.value((a + b) / 2))
            out.append(min(picked, key=lambda pick: pick[0].distToShape(
                middle)[0])[1])
        return out

    def _follow(self, section):
        self.section = section
        self.walk = Walk(section)
        self._table = np.linspace(0.0, 1.0, _TABLE)
        self._points = self.walk.at(self._table)[0]

    def turn_round(self):
        """Go along it the other way."""
        self._faces, self._skins, self._feet = (
            row[::-1] for row in (self._faces, self._skins, self._feet))
        self._starts = {}
        self._signs = self._signs[::-1]
        self._follow(self.section.reversed())

    # -- places -------------------------------------------------------------

    def _piece(self, x):
        bounds = self.walk.bounds
        return int(np.clip(np.searchsorted(bounds, x, side="right") - 1, 0,
                           len(self.section.pieces) - 1))

    def _foot(self, k, x, point):
        """(u, v) on the support of piece k of the target's point at x. The
        search starts where the nearest of some points has its foot."""
        row = int(np.clip(round(x * (_TABLE - 1)), 0, _TABLE - 1))
        foot = self._feet[k]
        if (k, row) not in self._starts:
            self._starts[k, row] = foot.find(self._points[row])
        return foot.near(point, *self._starts[k, row])

    def _looked_up(self, x, point):
        """(nearest point, du, dv, normal, second) of the support at x."""
        k = self._piece(x)
        skin = self._skins[k]
        u, v = self._foot(k, x, point)
        du, dv, normal, second = skin.forms(u, v)
        sign = self._signs[k]
        return skin.place(u, v), du, dv, normal * sign, \
            [x * sign for x in second]

    def at(self, xs):
        """Spots at the places xs, from 0 to 1."""
        xs = np.asarray(xs, float)
        if self.closed:
            xs = np.where(xs == 1.0, xs, xs % 1.0)
        points, ahead = self.walk.at(xs)[:2]
        if not self.supported:
            return Spots(points, unit(ahead), None, None, None, None)
        found = [self._looked_up(x, point) for x, point in zip(xs, points)]
        feet, du, dv, normal, second = (
            np.array([row[n] for row in found]) for n in range(5))
        off = np.linalg.norm(feet - points, axis=1)
        self.off = max(self.off, float(off.max()))
        points = np.where(off[:, None] < _OFF, feet, points)
        ahead = unit(ahead - normal * dot(ahead, normal)[:, None])
        return Spots(points, ahead, normal, du, dv, second)

    def nearest(self, points):
        """The places nearest to some points."""
        out = []
        for point in points:
            away = np.linalg.norm(self._points - point, axis=1)
            out.append(self._table[int(away.argmin())])
        xs = np.array(out)
        for _step in range(6):
            p, d1, d2 = self.walk.at(xs % 1.0 if self.closed else xs)
            rest = points - p
            bend = dot(d1, d1) - dot(rest, d2)
            bend = np.where(bend > 0.1 * dot(d1, d1), bend, dot(d1, d1))
            step = np.clip(dot(rest, d1) / bend, -1.5 / _TABLE, 1.5 / _TABLE)
            new = xs + step
            if not self.closed:
                new = np.clip(new, 0.0, 1.0)
            done = np.abs(new - xs).max() < 1e-12
            xs = new
            if done:
                break
        return xs % 1.0 if self.closed else xs

    # -- what is wrong with it ------------------------------------------------

    def _joints(self):
        """Places where two pieces meet, or where a curve has a jump."""
        split, joints = loft_sections.split_at_breaks(
            self.section, loft_sections.AT_CURVATURE)
        bounds = Walk(split).bounds
        return np.unique(np.concatenate((
            self.walk.bounds[1:-1], [bounds[j] for j in joints],
            [0.0] * self.closed)))

    def _agree(self):
        """Count the normals of all supports to the same side."""
        for k, x in enumerate(self.walk.bounds[1:-1]):
            before, after = self._sides(x)
            if before.normal[0] @ after.normal[0] < 0:
                self._signs[k + 1:] *= -1

    def kinks(self, low, high, turned=True):
        """[(degrees, place)] of corners between two places of it; turned:
        also where the surfaces that it lies on meet at an angle."""
        split, joints = loft_sections.split_at_breaks(
            self.section, loft_sections.AT_TANGENT)
        walk, out = Walk(split), []
        places = [float(walk.bounds[j]) for j in joints]
        for x in places + [0.0] * self.closed:
            if self._used(x, low, high):
                before, after = (
                    unit(walk.at([at], [way])[1])[0]
                    for at, way in ((x or 1.0, -1), (x, 1)))
                out.append((_angle(before, after), x))
        if turned and self.supported:
            for x in self._joints():
                if self._used(x, low, high):
                    a, b = self._sides(x)
                    out.append((_angle(a.normal[0], b.normal[0]), float(x)))
        return [kink for kink in out if kink[0] > KINK]

    def _used(self, x, low, high):
        """Is a place inside the part that is met?"""
        return self.closed or low + 1e-6 < x < high - 1e-6

    def _sides(self, x):
        """Just before a place and just after it."""
        return self.at([x - _BESIDE]), self.at([x + _BESIDE])

    def jumps(self, low, high):
        """[(change, place)] of the bend at the joints, in curvature."""
        out = []
        for x in self._joints() if self.supported else ():
            if self._used(x, low, high):
                forms = []
                for s in self._sides(x):
                    forms.append(bends(s.du, s.dv, s.second, s.ahead,
                                       np.cross(s.normal, s.ahead))[0])
                out.append((float(np.abs(np.linalg.eigvalsh(
                    forms[0] - forms[1])).max()), float(x)))
        return out

    def apart(self, xs, x):
        """How far places are from one place, as parts of the length."""
        away = np.abs(xs - x)
        return np.abs((away + 0.5) % 1.0 - 0.5) if self.closed else away

    def outside(self, xs, across):
        """Of each place: does a small step that way leave the surface it
        lies on?"""
        spots, out = self.at(xs), []
        for x, point, way in zip(xs, spots.points, across):
            face = self._faces[self._piece(x)]
            step = 0.01 * face.BoundBox.DiagonalLength
            probe = Part.Vertex(App.Vector(*(point + way * step)))
            out.append(face.distToShape(probe)[0] > 0.5 * step)
        return np.array(out)


def _angle(a, b):
    return math.degrees(math.atan2(float(np.linalg.norm(np.cross(a, b))),
                                   float(a @ b)))


class Pairing:
    """Which place x of a target an edge meets at each of its own places.

    The ends go to the places nearest to them, or to the ends of the target.
    In between it is enough to be near the nearest place: a few pairs are
    joined smoothly, because the nearest places themselves bunch up where
    the curves bend."""

    def __init__(self, border, target, end_to_end):
        self._border, self.target = border, target
        us = np.linspace(border.knots[0], border.knots[-1], 33)
        shares, points = border.shares(us), border.jet(us).p
        xs = self._the_same_way(target, points)
        if target.closed:
            xs = np.unwrap(xs, period=1.0)
            self.curve = self._through(shares, xs, True)
        else:
            if end_to_end:
                xs = shares
            self.curve = self._through(shares, xs, False)
        self.ends = float(self.curve.at(0.0)[0]), float(
            self.curve.at(1.0)[0])
        if not target.closed and (self.ends[1] - self.ends[0]) \
                * target.length < _LEAST * border.length:
            raise GenSurfError(
                "meet-beside", "the target does not run beside the edge: all "
                "of the edge would go to one place of it. Pick another "
                "target, or set Ends to End to end", ["Edge", target.slot])
        #: whether its two ends had to go back to an end of the target
        self.overhangs = [bool(not target.closed and not end_to_end and
                               x in (0.0, 1.0)) for x in (xs[0], xs[-1])]

    @staticmethod
    def _the_same_way(target, points):
        xs = target.nearest(points)
        if target.closed:
            steps = (np.diff(xs) + 0.5) % 1.0 - 0.5
            back = steps.sum() < 0
        else:
            back = (np.diff(xs).sum() or (
                (points[-1] - points[0])
                @ (target._points[-1] - target._points[0]))) < 0
        if back:
            target.turn_round()
            xs = (1.0 - xs) % 1.0 if target.closed else 1.0 - xs
        return xs

    @staticmethod
    def _through(shares, xs, cyclic):
        last = len(xs) - 1
        whole = 1.0 if cyclic else xs[-1] - xs[0]
        if whole < 1e-9:
            return Rising([0.0, 1.0], [xs[0], xs[-1]])
        best = None
        for count in _NODES:
            at = np.unique([int(np.abs(shares - s).argmin())
                            for s in np.linspace(0.0, 1.0, count)])
            steps = np.diff(xs[at]) / np.diff(shares[at]) / whole
            if steps.min() < 0.25:
                break       # bunched up, or past an end: evenly then
            if cyclic:
                best = Rising(shares[at[:-1]], xs[at[:-1]], True)
            else:
                best = Rising(shares[at], xs[at])
            if np.abs(best.at(shares[:last]) - xs[:last]).max() < _EVEN:
                break
        if best is None:
            best = Rising([0.0], [xs[0]], True) if cyclic else \
                Rising([0.0, 1.0], [xs[0], xs[-1]])
        return best

    def at(self, us):
        """Places of the target for places of the border."""
        xs = self.curve.at(self._border.shares(us))
        return xs if self.target.closed else np.clip(xs, 0.0, 1.0)
