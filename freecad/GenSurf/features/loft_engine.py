"""The surface of a Loft that follows rails or meets supports.

It is described first and fitted after.

Described: every point of the surface is found on its own, from its place
(u, v) in the net of sections and rails (see loft_frame).

  1. The sections are joined smoothly along the loft.
  2. At every v the result is moved onto the rails: along with one rail;
     moved, turned and scaled onto two; and with more, what is then left
     at the others is spread smoothly between them.
  3. Along a border with a support, the direction in which the surface
     leaves it is turned into the plane that touches the support there
     (Tangent), and its bend made that of the support (Curvature). What is
     added fades to nothing, with its slope and bend, by the next rail or
     section (see _slope_freely for two sections of which only one has a
     support), so the supports of all four sides add up without disturbing
     each other, the sections, or the rails.
     In that plane the surface still has a choice of direction. Where no
     rail decides it, a side edge of the surface can go on where the
     border of the support ends (see Flow). A surface that leaves the
     border square to it turns with the border; on the way in it follows
     more and more of the border around a place, so the inside is calm
     (see calming).

Where a section is not itself tangent to the support of a rail, or a rail
to the support of a section, no surface can have both. The section and the
rail are kept, the support is met a little further on, and a warning says
so.

Fitted: one cubic surface goes through a net of such points, with the
directions at its borders, and, for Curvature, the bends, given. It is then
compared with the description half-way between the points of the net, and
the net made finer where they differ. The surface that is returned is the
one that was measured.
"""

import math
from collections import namedtuple

import FreeCAD as App
import numpy as np
import Part

from ..words import Words, joined
from . import skinning
from .base import GenSurfError, WARNING
from .calming import Calm
from .continuation import Slopes
from .loft_frame import (Frame, Pairing, Walk, array, section_normals,
                         unit)
from .smooth import Cyclic, Pieces, Through, basis, follow, one_sided

CLOSE = 1e-3          # mm: to the rails and sections
_LOOSE = 5e-3         # mm: to the description elsewhere
_TURN = math.radians(0.02)   # to a support
_BEND = 0.01          # of the curvature of a support
_MOST_STATIONS = 64   # per span
_MOST_SAMPLES = 640   # per section
_HALVED = 12          # a stretch with this many is refined in halves
_LIGHT = 1e-4         # mm: what taking out control points may change
_STEP = 1e-3          # for derivatives along the loft
_FADE = 0.15          # of a span: where a support cannot be met
_CONFLICT = math.radians(0.5)
_OFF = 0.01           # mm: a curve this far from its support is reported


# -- supports -------------------------------------------------------------


def _slope(s):
    """Rises with slope 1 at 0, flat there otherwise; nothing at 1."""
    return s * (1 - s) ** 3 * (1 + 3 * s)


def _bow(s):
    """Bends by 1 at 0, flat there otherwise; nothing at 1."""
    return 0.5 * s * s * (1 - s) ** 3


_SLOPE_MOST, _BOW_MOST = 0.15, 0.0173   # the largest of both


# The same where nothing holds the opposite side: at 1 only the place is
# given, and the bend is nothing there, as at the free end of a thin strip.
# So the direction there is free, and a curve that starts unbent, or only
# tangent, bends one way all along.


def _slope_freely(s, order):
    if order == 1:      # the strip that bends least
        return s * (1 - s) * (2 - s) / 2
    return s * (1 - s) * (1 + s - s * s)


def _bow_freely(s):
    return s * s * (1 - s) * (3 - 2 * s) / 6


_FREELY_MOST = {1: (0.1925, 0.0), 2: (0.3125, 0.0433)}


def _ease(s):
    s = np.clip(s, 0.0, 1.0)
    return s ** 3 * (10 - 15 * s + 6 * s * s)


class Foot:
    """The nearest points of a surface to points that lie close to it, one
    after the other. Each search starts from the nearest one before, which
    is many times faster than asking the surface afresh."""
    _ENOUGH = 1e-10

    def __init__(self, surface, slopes):
        self._surface, self._slopes = surface, slopes
        self._bounds = surface.bounds()
        self._points, self._places = [], []

    def find(self, point):
        """(u, v)"""
        point = np.asarray(point, float)
        place = None
        if self._points:
            away = np.abs(np.array(self._points) - point).sum(axis=1)
            i = int(away.argmin())
            if away[i] == 0.0:
                return self._places[i]
            place = self._walk(point, *self._places[i])
        if place is None:
            place = self._surface.parameter(App.Vector(*point))
        self._points.append(point)
        self._places.append(place)
        return place

    def _walk(self, point, u, v):
        u1, u2, v1, v2 = self._bounds
        for _step in range(8):
            rest = point - array(self._surface.value(u, v))
            du, dv = map(array, self._slopes.first(u, v))
            e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
            whole = e * g - f * f
            if whole < 1e-12 * e * g or whole == 0.0:
                return None
            a, b = rest.dot(du), rest.dot(dv)
            a, b = (a * g - b * f) / whole, (b * e - a * f) / whole
            u, v = u + a, v + b
            if not (u1 - 1e-9 <= u <= u2 + 1e-9
                    and v1 - 1e-9 <= v <= v2 + 1e-9):
                return None
            if np.linalg.norm(a * du + b * dv) < self._ENOUGH:
                # a far turn of the surface can be nearest to the walk
                return (min(max(u, u1), u2), min(max(v, v1), v2)) \
                    if np.linalg.norm(rest) < 1.0 else None
        return None


class Flow:
    """How the surface turns aside along a section, so that its side edges
    continue the borders of the support. What each corner asks for lessens
    evenly towards the other one: where both ask for the same, as on a
    skewed strip, all of the surface does it, and nothing swings back in
    between. A rail knows its own way, so it ends there."""

    def __init__(self):
        self._corners = []

    def add(self, side, reach, rail, turn, curl):
        """side: the corner, u = 0 or 1; reach: how far from there, and
        whether a rail is what ends it; turn: the angle in the plane that
        touches the support; curl: the curvature in that plane."""
        self._corners.append((side, reach, 3 if rail else 1, turn, curl))

    def at(self, us):
        """(how much of it is asked for, turn, curl) at each u"""
        out = np.zeros((3, len(us)))
        for side, reach, power, turn, curl in self._corners:
            share = np.clip(1 - np.abs(us - side) / reach, 0, 1) ** power
            out += share * np.array([[1.0], [turn], [curl]])
        return out


class Support:
    """The surface a border has to meet, and what that takes."""
    #: what a curve that crosses the border may differ from it by, in angle
    #: and in curvature (1/mm), before it counts as in the way
    turn, bend = _TURN, 1e-6

    def __init__(self, face, order, at_end, width, name, slot,
                 square=False, pull=1.0, back=False, freely=False):
        """order: 1 tangent, 2 curvature; at_end: the border is the last
        one, so the surface arrives there; width: how far into the loft
        it has effect; slot: the property it was picked in; square: leave
        it square to the border instead of straight for the next section;
        pull: how far it is followed (1 = as usual); back: leave it on
        the side where it lies itself; freely: its effect ends at a side
        that nothing holds."""
        self.face, self.order = face, order
        self.at_end, self.width, self.name = at_end, width, name
        self.slot, self.square, self._pull = slot, square, pull
        self._back = back
        self._freely = freely
        #: the largest of what shape() gives, for a width of 1
        self.most = _FREELY_MOST[order] if freely else (
            _SLOPE_MOST, _BOW_MOST)
        self.flow = None
        self.slopes = Slopes(face.Surface)
        self.foot = Foot(face.Surface, self.slopes)
        self.side = None
        self.off = 0.0
        # where it cannot be met, (place, reach): at all, and as to bend
        self.fades = [], []
        self._spread = None

    def _plane(self, point):
        """(normal, du, dv, second derivatives) at the nearest point."""
        surface, at = self.face.Surface, App.Vector(*point)
        u, v = self.foot.find(point)
        self.off = max(self.off, (surface.value(u, v) - at).Length)
        du, dv = map(array, self.slopes.first(u, v))
        normal = unit(np.cross(du, dv))
        return normal, du, dv, [array(d) for d in self.slopes.second(u, v)]

    def _outside(self, point, across):
        """Whether across leads away from the support."""
        step = min(0.01 * self.face.BoundBox.DiagonalLength, 0.5)
        probe = App.Vector(*(point + across * step))
        return self.face.distToShape(Part.Vertex(probe))[0] > 0.5 * step

    def choose_side(self, points, aheads, leaving):
        """Which way off the border leads away from the support, for a
        surface that meets it at a steep angle."""
        votes = 0.0
        for point, ahead, leave in zip(points, aheads, leaving):
            normal = self._plane(point)[0]
            across = unit(np.cross(normal, ahead))
            lean = unit(leave).dot(across)
            votes += lean * 4 if abs(lean) > 0.2 else \
                1 if self._outside(point, across) else -1
        self.side = 1.0 if (votes >= 0) != self._back else -1.0

    def _aim(self, normal, ahead, leave):
        """(where to go in the plane that touches the support instead of
        leave, how far leave points out of it)"""
        steep = leave.dot(normal)
        across = self.side * unit(np.cross(normal, ahead))
        if self.square:
            return across, steep
        return unit(leave - normal * steep + across * steep ** 2), steep

    def corner(self, point, ahead, leave):
        """What the border of the support that ends at this end of the
        section asks for: (its direction, turn, curl), see Flow."""
        normal = self._plane(point)[0]
        found = self._border(point, ahead)
        speed = np.linalg.norm(leave)
        if found is None or speed < 1e-12:
            return None
        way, bend = found
        if self._back:
            way = -way
        aim = self._aim(normal, ahead, leave / speed
                        * (-1.0 if self.at_end else 1.0))[0]
        if way.dot(self.side * np.cross(normal, ahead)) < 0.05:
            return None     # it would go back into the support
        return way, math.atan2(np.cross(normal, aim).dot(way),
                               aim.dot(way)), bend.dot(np.cross(normal, way))

    def _border(self, point, ahead):
        """Where the border of the support that ends at the point would go
        on, and its curvature there."""
        for edge in self.face.Edges:
            if edge.Degenerated:
                continue
            for u, way in zip(edge.ParameterRange, (-1.0, 1.0)):
                if np.linalg.norm(array(edge.valueAt(u)) - point) > CLOSE:
                    continue
                rate = array(edge.derivative1At(u))
                speed = np.linalg.norm(rate)
                if speed < 1e-12:
                    continue
                rate /= speed
                if abs(rate.dot(ahead)) > 0.95:
                    continue    # the section itself, or what extends it
                bend = array(edge.derivative2At(u)) / speed ** 2
                return rate * way, bend - rate * bend.dot(rate)
        return None

    def wanted(self, points, aheads, leaving, bends, us=None):
        """What to add to the first and to the second derivative across
        the border, and the angle now missing. us: where on the section,
        if the border is one."""
        way = -1.0 if self.at_end else 1.0
        first, second = np.zeros((2, len(points), 3))
        angles, gaps, self.bends = np.zeros((3, len(points)))
        shares, turns, curls = np.zeros((3, len(points))) if \
            us is None or self.flow is None else self.flow.at(us)
        for i, (point, ahead) in enumerate(zip(points, aheads)):
            normal, du, dv, (uu, uv, vv) = self._plane(point)
            leave = leaving[i] * way
            speed = np.linalg.norm(leave)
            if speed < 1e-12:
                continue
            aim, steep = self._aim(normal, ahead, leave / speed)
            if turns[i]:
                aim = aim * math.cos(turns[i]) + np.cross(
                    normal, aim) * math.sin(turns[i])
            beside = np.cross(normal, aim)
            speed *= self._pull
            aim = aim * speed
            first[i] = (aim - leave) * way
            angles[i] = math.asin(min(abs(steep), 1.0))
            if self.order == 2:
                a, b = np.linalg.lstsq(
                    np.column_stack((du, dv)), aim, rcond=None)[0]
                bend = normal.dot(uu * a * a + 2 * uv * a * b + vv * b * b)
                miss = bend - bends[i].dot(normal)
                second[i] = normal * miss + beside * (
                    curls[i] * speed ** 2 - shares[i] * bends[i].dot(beside))
                gaps[i] = miss / speed ** 2
                self.bends[i] = bend / speed ** 2
        return first, second, angles, gaps

    def settle(self, places, reaches, curve, values):
        """What crosses the border at the places keeps its direction. A
        small difference with the support is spread between them; for a
        larger one the support is met further on. Returns the places with
        a larger one.

        reaches: how far that is; curve: a Through or Cyclic over the
        places; values: of wanted() there."""
        first, second, angles, gaps = values
        bends = np.abs(gaps) > _BEND * np.abs(
            self.bends).max() + self.bend if self.order == 2 else gaps > 1
        angles = np.abs(angles) > self.turn
        for i, place in enumerate(places):
            if angles[i]:
                self.fades[0].append((place, reaches[i]))
            if angles[i] or bends[i]:
                self.fades[1].append((place, reaches[i]))
        first = np.where(angles[:, None], 0.0, first)
        second = np.where((angles | bends)[:, None], 0.0, second)
        self._spread = curve, first, second
        return np.nonzero(angles | bends)[0]

    def additions(self, places, values):
        """values of wanted() at the places, without what settle() holds
        back."""
        first, second = values[:2]
        if self._spread:
            curve, at_first, at_second = self._spread
            weights = curve.weights(places)
            first = first - weights @ at_first
            second = second - weights @ at_second
        return first * self.faded(places, 0)[:, None], \
            second * self.faded(places, 1)[:, None]

    def faded(self, places, which=1):
        """0 where the support cannot be met, 1 away from there."""
        places = np.asarray(places, float)
        out = np.ones(len(places))
        for place, reach in self.fades[which]:
            out *= _ease(np.abs(places - place) / reach)
        return out

    def shape(self, s):
        """How much of the first and second additions reach s, from 0 at
        the border of the loft to 1 at the opposite one."""
        way = -1.0 if self.at_end else 1.0
        s = self.depth(s)
        slope, bow = (_slope_freely(s, self.order), _bow_freely(s)) \
            if self._freely else (_slope(s), _bow(s))
        return way * self.width * slope, self.width ** 2 * bow

    def depth(self, s):
        """From 0 at the border to 1 where its effect ends."""
        return np.clip((1 - s if self.at_end else s) / self.width, 0.0, 1.0)


# -- between two or more sections -------------------------------------------


def _turn(a, b):
    """The smallest turns that take the directions a to b (n, 3, 3)."""
    a, b = unit(a), unit(b)
    axis = np.cross(a, b)
    cos = np.einsum("ij,ij->i", a, b)
    cross = np.zeros((len(a), 3, 3))
    cross[:, 0, 1], cross[:, 0, 2] = -axis[:, 2], axis[:, 1]
    cross[:, 1, 0], cross[:, 1, 2] = axis[:, 2], -axis[:, 0]
    cross[:, 2, 0], cross[:, 2, 1] = -axis[:, 1], axis[:, 0]
    scale = 1.0 / np.maximum(1.0 + cos, 1e-9)
    return np.eye(3) + cross + cross @ cross * scale[:, None, None]


class Run:
    """The description of the surface between some of the sections; v is 0
    at the first and 1 at the last of them."""

    def __init__(self, frame, low, high, rails, positions, spine):
        """rails: a Walk each; positions: theirs on all sections."""
        self.frame, self.low, self.high = frame, low, high
        self.rails = rails
        self._cache = {}
        probe = np.linspace(0.0, 1.0, 33)
        points = frame.sections(probe)[0][low:high + 1]
        steps = np.linalg.norm(np.diff(points, axis=0), axis=2).mean(axis=1)
        vs = np.concatenate(([0.0], np.cumsum(np.maximum(steps, 1e-9))))
        self.vs = vs / vs[-1]
        self.vs[-1] = 1.0
        self.blend = Through(self.vs)
        self.side_rails = {}  # 0, 1: the rails along u = 0, 1
        self.sides = {}       # and their supports
        self.ends = {}        # 0, 1: supports of the sections at v = 0, 1
        self.borders = {}     # of these supports, where the sections end
        self._end_values = {}
        self._calm = {}       # a Calm for each of these that is left square
        self.corners = []     # v where a rail has one
        self.stops = self.vs  # the sections and these
        if not rails:
            return
        hits = [row[low:high + 1] for row in positions]
        aheads = np.array([[unit(rail.point(t)[1]) for t in row]
                           for rail, row in zip(rails, hits)]).mean(axis=0)
        self.pairing = Pairing(
            self.vs, rails, hits, section_normals(points, aheads), spine)
        for v in self.pairing.corners():
            if min(abs(v - w) for w in (*self.vs, *self.corners)) > 1e-6:
                self.corners.append(v)
        self.stops = np.sort(np.append(self.vs, self.corners))
        self._loose_us = [None if np.isscalar(u) else
                          np.array(u[low:high + 1]) for u in frame.rail_u]
        self._choose_pair()

    def _choose_pair(self):
        """The two rails the sections are turned and scaled onto: the
        outermost, or on closed sections the two furthest apart."""
        us = [float(np.mean(u)) for u in self.frame.rail_u]
        n = len(us)
        self.pair = (0,)
        if n > 1:
            def apart(pair):
                d = abs(us[pair[0]] - us[pair[1]])
                return min(d, 1 - d) if self.frame.closed else d
            self.pair = max(((i, j) for i in range(n)
                             for j in range(i + 1, n)), key=apart)
        self.spread = None
        if n > 2:
            order = sorted(range(n), key=lambda k: us[k])
            nodes = [us[k] for k in order]
            self.spread = order, (Cyclic if self.frame.closed else Through)(
                nodes)

    # -- steps 1 and 2 --------------------------------------------------

    def _sections(self, us):
        key = us.tobytes()
        if key not in self._cache:
            self._cache[key] = self.frame.sections(
                us)[:, self.low:self.high + 1]
        return self._cache[key]

    def _on_sections(self, k, vs, weights):
        """Where rail k would be on the sections joined smoothly."""
        loose = self._loose_us[k]
        if loose is None:
            us = np.array([self.frame.rail_u[k]])
            points = self.frame.sections(us, strip=False)[0]
            return weights @ points[self.low:self.high + 1, 0]
        us = self.blend.weights(vs) @ loose
        points = self.frame.sections(us, strip=False)[0]
        return np.einsum("vi,ivx->vx", weights,
                         points[self.low:self.high + 1])

    def guided(self, us, vs):
        """Points and derivatives along u: (order, v, u, xyz)."""
        weights = self.blend.weights(vs)
        out = np.einsum("vi,oiux->ovux", weights, self._sections(us))
        if not self.rails:
            return out
        goals = self.pairing.points(vs)[0]
        first = self.pair[0]
        start = self._on_sections(first, vs, weights)
        if len(self.pair) == 1:
            out[0] += (goals[first] - start)[:, None]
            return out
        last = self.pair[1]
        before = self._on_sections(last, vs, weights) - start
        after = goals[last] - goals[first]
        size = np.linalg.norm(before, axis=1)
        scale = np.linalg.norm(after, axis=1) / np.where(
            size > 1e-9, size, 1.0)
        turn = _turn(before, after) * scale[:, None, None]
        turn[size <= 1e-9] = np.eye(3)
        out[0] -= start[:, None]
        out = np.einsum("vxy,ovuy->ovux", turn, out)
        out[0] += goals[first][:, None]
        if self.spread:
            order, curve = self.spread
            left = np.zeros((len(order), len(vs), 3))
            for i, k in enumerate(order):
                if k not in self.pair:
                    there = self._on_sections(k, vs, weights) - start
                    left[i] = goals[k] - goals[first] - np.einsum(
                        "vxy,vy->vx", turn, there)
            for n in range(3):
                out[n] += np.einsum("uk,kvx->vux", curve.weights(us, n),
                                    left)
        return out

    # -- step 3 -----------------------------------------------------------

    def _border(self, side, vs):
        """Points, rail directions and derivatives across the border at
        u = 0 or 1."""
        k = self.side_rails[side]
        both = np.array([0.0, 1.0])
        points, leaving, bends = self.guided(both, vs)[:, :, side]
        return points, self.pairing.points(vs)[1][k], leaving, bends

    def set_side(self, side, k, support):
        """Rail k runs along the border u = 0 or 1 and has a support."""
        self.side_rails[side] = k
        probe = np.linspace(0.05, 0.95, 9)
        points, aheads, leaving, _bends = self._border(side, probe)
        support.choose_side(points, aheads,
                            -leaving if support.at_end else leaving)
        values = support.wanted(*self._border(side, self.vs))
        gaps = np.diff(self.vs)
        reaches = _FADE * np.minimum(np.append(gaps, 9.0),
                                     np.insert(gaps, 0, 9.0))
        self.sides[side] = support
        return [(self.low + i, values[2][i], values[3][i])
                for i in support.settle(self.vs, reaches, self.blend,
                                        values)]

    def _with_sides(self, us, vs):
        out = self.guided(us, vs)[0]
        for side, support in self.sides.items():
            first, second = self._side_values(side, vs)
            a, b = support.shape(us)
            out += a[None, :, None] * first[:, None] + \
                b[None, :, None] * second[:, None]
        return out

    def _side_values(self, side, vs):
        support = self.sides[side]
        return support.additions(vs, support.wanted(
            *self._border(side, vs)))

    def set_end(self, end, support, aligned=()):
        """The first or last section has a support; aligned: the sides, 0
        and 1, where the surface continues its borders."""
        frame = self.frame
        probe = np.linspace(0.05, 0.95, 9)
        points, aheads, leaving, _bends = self._edge(end, probe)
        support.choose_side(points, aheads,
                            -leaving if support.at_end else leaving)
        self.ends[end] = support
        self._align(end, support, aligned)
        us = np.array(sorted({float(u if np.isscalar(u) else u[-end])
                              for u in frame.rail_u}))
        if not len(us):
            return []
        nodes = np.unique(np.concatenate((us, [0.0, 1.0])))
        reaches = np.array([_FADE * np.abs(u - nodes)[
            np.abs(u - nodes) > 1e-9].min() for u in us])
        values = support.wanted(*self._edge(end, us), us)
        found = support.settle(
            us, reaches, (Cyclic if frame.closed else Through)(us), values)
        for side in self.sides:   # a rail with a support of its own
            if self._twists(end, side, support):
                for fades in support.fades:
                    fades.append((float(side), reaches[-side]))
        rails = [float(u if np.isscalar(u) else u[-end])
                 for u in frame.rail_u]
        return [(rails.index(us[i]), values[2][i], values[3][i])
                for i in found]

    def _align(self, end, support, aligned):
        self.borders[end] = {}
        if self.frame.closed:
            return
        flow = Flow()
        rails = [float(u if np.isscalar(u) else u[-end])
                 for u in self.frame.rail_u]
        for side in (0, 1):
            reach = min((abs(u - side) for u in rails), default=1.0)
            if reach < 1e-9:
                continue    # a rail is the side edge
            points, aheads, leaving, _bends = self._edge(
                end, np.array([float(side)]))
            found = support.corner(points[0], aheads[0], leaving[0])
            if found is None:
                continue
            self.borders[end][side] = points[0], found[0]
            if side in aligned:
                flow.add(side, reach, bool(rails), *found[1:])
        support.flow = flow

    def _twists(self, end, side, support):
        """Whether two supports that meet at a corner ask for different
        twists of the surface there."""
        offsets, rates = one_sided(-_STEP if side else _STEP)
        us = side + offsets
        points, aheads, leaving, bends = self._edge(end, us)
        first, second = support.additions(us, support.wanted(
            points, aheads, leaving, bends, us))
        normal = self.sides[side]._plane(points[0])[0]
        across = np.linalg.norm(self.guided(
            np.array([0.0, 1.0]), np.array([float(end)]))[1, 0, side])
        slope, bow = support.most
        turn = (support.width * slope * abs(rates[0] @ first @ normal)
                + support.width ** 2 * bow * abs(
                    rates[0] @ second @ normal)) / max(across, 1e-9)
        if turn > _TURN:
            return True
        if self.sides[side].order < 2:
            return False
        bend = support.width * slope * abs(
            rates[1] @ first @ normal) / max(across, 1e-9) ** 2
        return bend > 1e-5 + 0.02 * self._most_bend(side)

    def _most_bend(self, side):
        vs = np.linspace(0.1, 0.9, 5)
        points, _aheads, leaving, _bends = self._border(side, vs)
        out = 0.0
        for p, d in zip(points, leaving):
            normal, du, dv, (uu, uv, vv) = self.sides[side]._plane(p)
            a, b = np.linalg.lstsq(np.column_stack((du, dv)), d,
                                   rcond=None)[0]
            out = max(out, abs(normal.dot(
                uu * a * a + 2 * uv * a * b + vv * b * b)) / max(
                    d.dot(d), 1e-18))
        return out

    def _edge(self, end, us):
        """Points, section directions and derivatives along the loft at
        v = 0 or 1, before its support is met."""
        offsets, rates = one_sided(-_STEP if end else _STEP)
        rows = self._with_sides(us, end + offsets)
        aheads = self._sections(us)[1][-end]
        return rows[0], unit(aheads), np.einsum(
            "n,nux->ux", rates[0], rows), np.einsum(
                "n,nux->ux", rates[1], rows)

    def _end_values_at(self, end, us):
        """(what the support of the first or last section adds to the first
        and the second derivative along the loft at us, both as they come
        out then, in one row)"""
        key = end, us.tobytes()
        if key not in self._end_values:
            support, border = self.ends[end], self._edge(end, us)
            first, second = support.additions(
                us, support.wanted(*border, us))
            _points, _aheads, leaving, bends = border
            self._end_values[key] = first, second, np.hstack((
                first + leaving,
                second + bends if support.order == 2 else second))
        return self._end_values[key]

    def _calm_of(self, end):
        if end not in self._calm:
            frame, probe = self.frame, np.linspace(0.02, 0.98, 25)
            stops = {float(u if np.isscalar(u) else u[-end])
                     for u in frame.rail_u} | set(frame.cuts)
            far, along = (np.linalg.norm(d, axis=1).mean() for d in (
                self._edge(end, probe)[2],
                self._sections(probe)[1][-end]))
            self._calm[end] = Calm(
                np.array(sorted(stops | {0.0, 1.0})),
                lambda at: self._end_values_at(end, at)[2],
                self.ends[end].width * far / along,
                frame.smooth_seam and not stops)
        return self._calm[end]

    def _end_part(self, end, us, vs):
        """What the support of the first or last section adds: (v, u,
        xyz)"""
        support = self.ends[end]
        first, second, both = self._end_values_at(end, us)
        if support.square:
            change = self._calm_of(end).changes(us, support.depth(vs), both)
            first = first + change[..., :3]
            second = second + change[..., 3:]
        a, b = support.shape(vs)
        return a[:, None, None] * first + b[:, None, None] * second

    # -- the description --------------------------------------------------

    def points(self, us, vs):
        """The surface at us and vs: (v, u, xyz)."""
        out = self._with_sides(us, vs)
        for end in self.ends:
            out += self._end_part(end, us, vs)
        return out

    def across(self, u, way, vs):
        """First and second derivatives along u at a cut or border, on
        the side that way (-1 or 1) points to: (order, v, xyz)."""
        offsets, rates = one_sided(way * _STEP)
        pair = np.array([u, u + way * _STEP])
        out = self.guided(pair if way > 0 else pair[::-1],
                          vs)[1:, :, 0 if way > 0 else 1].copy()
        for side, support in self.sides.items():
            a, b = support.shape(u + offsets)
            first, second = self._side_values(side, vs)
            at_border = u == side
            for n in (0, 1):
                out[n] += (rates[n] @ a) * first + (rates[n] @ b) * second \
                    if not at_border else (first, second)[n]
        for end in self.ends:
            if u in (0.0, 1.0) and int(u) in self.sides:
                continue    # a support there fixes both: see _twists
            out += np.einsum("nu,vux->nvx", rates, self._end_part(
                end, (u + offsets)[::way].copy(), vs)[:, ::way])
        return out


# -- the fit ----------------------------------------------------------------


class Net:
    """The points of a run that the surface goes through, and the surface
    (its control points) through them."""

    def __init__(self, run, strips, stations, orders):
        """strips: us from cut to cut; stations: vs from corner to corner
        of the rails; orders: how many derivatives are given at u = 0 and
        1."""
        self.run, self.strips, self.stations = run, strips, stations
        self.vs = np.unique(np.concatenate(stations))
        ends = [run.ends[e].order if e in run.ends else 1 for e in (0, 1)]
        self.around = Pieces(strips, *orders)
        self.along = Pieces(stations, *ends)
        columns = []   # per strip of us: what its poles along u are, at
        last = len(stations) - 1           # every row of data along v
        for i, vs in enumerate(stations):
            every, rows = self._rows(vs, ends[0] if i == 0 else 1,
                                     ends[1] if i == last else 1)
            net = self.around.poles([
                np.concatenate((
                    run.points(us, every).swapaxes(0, 1),
                    run.across(us[0], 1, every)[:cubic.low],
                    run.across(us[-1], -1, every)[:cubic.high]
                )).reshape(len(cubic.inverse), -1)
                for us, cubic in zip(strips, self.around.cubics)])
            columns.append(np.einsum("rv,pvx->rpx", rows, net.reshape(
                len(net), len(every), 3)))
        self.poles = self.along.poles([
            c.reshape(len(c), -1) for c in columns]).reshape(
                -1, columns[0].shape[1], 3).swapaxes(0, 1)

    @staticmethod
    def _rows(vs, low, high):
        """The vs to look up, and how the values, and low and high
        derivatives at the ends, follow from them."""
        early, first = one_sided(_STEP)
        late, last = one_sided(-_STEP)
        every = np.concatenate((vs, vs[0] + early[1:], vs[-1] + late[1:]))
        n, m = len(vs), len(early) - 1
        rows = [np.eye(n, len(every))]
        for weights, at, where, order in (
                (first, 0, n, low), (last, n - 1, n + m, high)):
            row = np.zeros((2, len(every)))
            row[:, at] = weights[:, 0]
            row[:, where:where + m] = weights[:, 1:]
            rows.append(row[:order])
        return every, np.vstack(rows)

    def values(self, us, vs, du=0, dv=0):
        """(v, u, xyz)"""
        return np.einsum("up,vq,pqx->vux", basis(self.around.knots, us, du),
                         basis(self.along.knots, vs, dv), self.poles,
                         optimize=True)

    def turns_over(self):
        """A v where the surface doubles back on itself, or None."""
        grid = np.linspace(0.003, 0.997, 32)
        for strip in self.strips:
            us = strip[0] + (strip[-1] - strip[0]) * grid
            for row in self.stations:
                vs = row[0] + (row[-1] - row[0]) * grid
                for k, i, along in self._flips(us, vs):
                    # a sharp turn comes apart when seen from closer by, a
                    # fold does not
                    close = np.linspace(0.0, 1.0, 40)
                    if along:
                        near = us[i:i + 1], vs[k] + close * (
                            vs[k + 1] - vs[k])
                    else:
                        near = us[i] + close * (us[i + 1] - us[i]), \
                            vs[k:k + 1]
                    if self._flips(*near):
                        return vs[k]
        return None

    def _flips(self, us, vs, most=12):
        """[(number of v, number of u, whether along v)] where the normal
        turns over from one place to the next."""
        normals = unit(np.cross(self.values(us, vs, 1, 0),
                                self.values(us, vs, 0, 1)))
        out = []
        for along, same in (
                (True, np.einsum("vux,vux->vu", normals[1:], normals[:-1])),
                (False, np.einsum("vux,vux->vu", normals[:, 1:],
                                  normals[:, :-1]))):
            found = np.argwhere(same < -0.5)
            worst = np.argsort(same[tuple(found.T)])[:most]
            out += [(int(k), int(i), along) for k, i in found[worst]]
        return out


def _between(values, places=(0.5,)):
    return np.ravel(values[:-1, None]
                    + np.diff(values)[:, None] * np.array(places))


class Fit:
    """Nets for all runs of a loft, as fine as needed."""

    def __init__(self, runs, frame, samples, stations):
        self.runs, self.frame = runs, frame
        marks = {0.0, 1.0} | set(frame.cuts) | {
            u for u in frame.rail_u if np.isscalar(u)}
        marks = sorted(marks)
        self.marks = [u for i, u in enumerate(marks)
                      if i == 0 or u - marks[i - 1] > 1e-9]
        self.samples = [max(3, math.ceil(samples * (b - a)))
                        for a, b in zip(self.marks, self.marks[1:])]
        self.stations = [[max(stations, 1) + 1] * (len(run.stops) - 1)
                         for run in runs]
        self.orders = [1, 1]
        for run in runs:
            for side, support in run.sides.items():
                self.orders[side] = max(self.orders[side], support.order)
        if frame.smooth_seam:
            self.orders = [2, 2]
        self._refine()

    def _strips(self):
        out, strip = [], [np.array([0.0])]
        for a, b, n in zip(self.marks, self.marks[1:], self.samples):
            strip.append(np.linspace(a, b, n + 1)[1:])
            if b in self.frame.cuts or b == self.marks[-1]:
                out.append(np.concatenate(strip))
                strip = [np.array([b])]
        return out

    def _refine(self):
        while True:
            strips = self._strips()
            self.nets = [Net(run, strips, self._vs(run, counts),
                             self.orders)
                         for run, counts in zip(self.runs, self.stations)]
            finer = False
            total, marks, samples = sum(self.samples), [0.0], []
            for a, b, count, error in zip(
                    self.marks, self.marks[1:], self.samples,
                    self._errors_along()):
                parts = 1
                if error > 1 and total < _MOST_SAMPLES:
                    total += count
                    finer = True
                    if count < _HALVED:
                        count *= 2
                    else:   # from now on each half by itself
                        parts = 2
                        marks.append((a + b) / 2)
                marks.append(b)
                samples += [count] * parts
            self.marks, self.samples = marks, samples
            for net, counts in zip(self.nets, self.stations):
                for i, error in enumerate(self._errors_across(net)):
                    if error > 1 and counts[i] < _MOST_STATIONS:
                        counts[i] *= 2
                        finer = True
            if not finer:
                return

    @staticmethod
    def _vs(run, counts):
        out, row = [], [np.array([0.0])]
        for a, b, n in zip(run.stops, run.stops[1:], counts):
            row.append(np.linspace(a, b, n + 1)[1:])
            if b in run.corners or b == run.stops[-1]:
                out.append(np.concatenate(row))
                row = [np.array([b])]
        return out

    def _errors_across(self, net):
        """Between every two stops, half-way between the stations: the
        error in units of what is allowed."""
        vs = _between(net.vs)
        errors = np.zeros(len(vs))
        rails = [u for u in self.frame.rail_u if np.isscalar(u)]
        for us in net.strips:
            gap = np.linalg.norm(net.values(us, vs)
                                 - net.run.points(us, vs), axis=2)
            limit = np.where(np.isclose(us[:, None], rails or [-1.0],
                                        atol=1e-9).any(axis=1),
                             CLOSE, _LOOSE)
            errors = np.maximum(errors, (gap / limit).max(axis=1))
        for side, support in net.run.sides.items():
            errors = np.maximum(errors, self._miss(
                [net.values([float(side)], vs, n)[:, 0] for n in (1, 2)],
                net.run.across(float(side), -1 if side else 1, vs),
                support.order))
        stops = net.run.stops
        span = np.searchsorted(stops, vs) - 1
        return [errors[span == s].max() for s in range(len(stops) - 1)]

    @staticmethod
    def _miss(got, want, order):
        """How far a direction, and a bend, are from what they should be,
        in units of what is allowed."""
        speed = np.linalg.norm(want[0], axis=1)
        out = np.linalg.norm(got[0] - want[0], axis=1) / speed / _TURN
        if order == 2:
            bend = np.linalg.norm(want[1], axis=1) / speed ** 2
            miss = np.linalg.norm(got[1] - want[1], axis=1) / speed ** 2
            out = np.maximum(out, miss / (_BEND * bend.max() + 1e-5))
        return out

    def _errors_along(self):
        """Of every stretch of the sections between two marks."""
        out = np.zeros(len(self.samples))
        for net in self.nets:
            for us in net.strips:
                mids = _between(us)
                vs = net.vs
                want = net.run.points(mids, vs)
                gap = np.linalg.norm(net.values(mids, vs) - want, axis=2)
                limit = np.where(np.isclose(
                    vs[:, None], net.run.vs, atol=1e-12).any(axis=1),
                    CLOSE, _LOOSE)
                errors = (gap / limit[:, None]).max(axis=0)
                for end, support in net.run.ends.items():
                    offsets, rates = one_sided(-_STEP if end else _STEP)
                    rows = net.run.points(mids, end + offsets)
                    errors = np.maximum(errors, self._miss(
                        [net.values(mids, [float(end)], 0, n)[0]
                         for n in (1, 2)],
                        np.einsum("on,nux->oux", rates, rows),
                        support.order))
                where = np.searchsorted(self.marks, mids) - 1
                for s in set(where):
                    out[s] = max(out[s], errors[where == s].max())
        return out

    # -- result -------------------------------------------------------------

    def surface(self):
        """One B-spline surface: U along the sections, V along the loft,
        sharp where it is cut. Run r covers V from r to r + 1."""
        poles = np.concatenate([net.poles if i == 0 else net.poles[:, 1:]
                                for i, net in enumerate(self.nets)], axis=1)
        us, u_times = np.unique(self.nets[0].around.knots,
                                return_counts=True)
        vs, v_times = np.unique(follow([
            net.along.knots + i for i, net in enumerate(self.nets)]),
            return_counts=True)
        surface = Part.BSplineSurface()
        surface.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in poles.tolist()],
            u_times.tolist(), v_times.tolist(), us.tolist(), vs.tolist(),
            False, False, 3, 3)
        return surface

    def faces(self, surface):
        """The surface, cut where it is sharp."""
        us = [0.0, *self.frame.cuts, 1.0]
        vs = [0.0] + [r + v for r, run in enumerate(self.runs)
                      for v in (*run.corners, 1.0)]
        faces = []
        for a, b in zip(us, us[1:]):
            for c, d in zip(vs, vs[1:]):
                piece = surface.copy()
                if len(us) + len(vs) > 4:
                    piece.segment(a, b, float(c), float(d))
                faces.append(piece.toShape())
        if len(faces) == 1:
            return faces[0]
        shape = Part.Compound(faces)
        shape.sewShape()
        return shape.Shells[0] if len(shape.Shells) == 1 else shape


# -- what came out ------------------------------------------------------------


def _bend_across(slopes, u, v, border):
    """(normal, normal curvature square to the border) of a surface."""
    du, dv = map(array, slopes.first(u, v))
    normal = unit(np.cross(du, dv))
    way = unit(np.cross(normal, border))
    a, b = np.linalg.lstsq(np.column_stack((du, dv)), way, rcond=None)[0]
    uu, uv, vv = map(array, slopes.second(u, v))
    return normal, normal.dot(uu * a * a + 2 * uv * a * b + vv * b * b)


class Check:
    """How far a surface is from what the loft asks of it. It is measured
    on the surface itself, between the points it was fitted to."""

    def __init__(self, surface, fit):
        self.surface, self.fit = surface, fit
        self.slopes = Slopes(surface)
        self.rails = self._rails()
        self.sections = self._sections()
        self.supports = self._supports()

    def _rails(self):
        """[(gap, rail, run, span, point)], the largest first."""
        out = []
        for r, net in enumerate(self.fit.nets):
            run = net.run
            if not run.rails:
                continue
            vs = _between(net.vs)
            span = np.searchsorted(run.vs, vs) - 1
            goals = run.pairing.points(vs)[0]
            for k, u in enumerate(self.fit.frame.rail_u):
                if not np.isscalar(u):
                    u = run.blend.weights(vs) @ run._loose_us[k]
                for w, v, s, goal in zip(np.broadcast_to(u, vs.shape), vs,
                                         span, goals[k]):
                    at = array(self.surface.value(float(w), float(v + r)))
                    out.append((float(np.linalg.norm(at - goal)), k, r,
                                int(s), goal.tolist()))
        return sorted(out, reverse=True)

    def furthest_rail(self):
        """(distance, rail, run, span) of the rail point furthest from the
        surface."""
        worst = 0.0, 0, 0, 0
        face = None
        for bound, k, r, span, goal in self.rails:
            if bound <= max(worst[0], CLOSE):
                break
            face = face or self.surface.toShape()
            gap = face.distToShape(Part.Vertex(App.Vector(*goal)))[0]
            worst = max(worst, (gap, k, r, span))
        return worst

    def _sections(self):
        """[(gap, section)], the largest first."""
        out = []
        for r, net in enumerate(self.fit.nets):
            for strip in net.strips:
                us = _between(strip)
                goals = net.run._sections(us)[0]
                for i, v in enumerate(net.run.vs):
                    out.append((max(
                        float(np.linalg.norm(array(self.surface.value(
                            float(u), float(v + r))) - goal))
                        for u, goal in zip(us, goals[i])), net.run.low + i))
        return sorted(out, reverse=True)

    def _supports(self, places=(0.5,)):
        """{name: (angle, difference in curvature, curvature of the
        support)}, each the largest, where nothing is in the way. places:
        where to look between two that were fitted."""
        out = {}
        for r, net in enumerate(self.fit.nets):
            for side, support in net.run.sides.items():
                self._along(out, support, [
                    (float(side), v + r, 0) for v in _between(net.vs, places)
                    if support.faded([v])[0] == 1.0])
            for end, support in net.run.ends.items():
                self._along(out, support, [
                    (u, float(end + r), 1) for strip in net.strips
                    for u in _between(strip, places)
                    if support.faded([u])[0] == 1.0])
        return out

    def closely(self):
        """The same as supports, looked at in many more places."""
        return self._supports((0.03, 0.15, 0.3, 0.5, 0.7, 0.85, 0.97))

    def _along(self, out, support, places):
        angle, gap, most = out.get(support.name, (0.0, 0.0, 0.0))
        for u, v, along_u in places:
            u, v = float(u), float(v)
            border = array(self.slopes.first(u, v)[0 if along_u else 1])
            normal, bend = _bend_across(self.slopes, u, v, border)
            at = support.foot.find(self.surface.value(u, v))
            other, wanted = _bend_across(support.slopes, *at, border)
            same = normal.dot(other)
            angle = max(angle, math.acos(min(abs(same), 1.0)))
            gap = max(gap, abs(bend * math.copysign(1.0, same) - wanted))
            most = max(most, abs(wanted))
        out[support.name] = angle, gap, most

    def good(self, orders):
        """Whether it is as close as the fit is meant to be."""
        return (not self.rails or self.rails[0][0] < 1.5 * CLOSE) and \
            self.sections[0][0] < 1.5 * CLOSE and all(
                angle < 2 * _TURN and (
                    orders[name] < 2 or gap < 2 * _BEND * most + 2e-5)
                for name, (angle, gap, most) in self.supports.items())


# -- putting it together ----------------------------------------------------


class End(namedtuple("End", "face order slot aligned square pull back freely",
                     defaults=((0, 1), False, 1.0, False, True))):
    """The support of the first or last section: aligned are the sides, 0
    and 1, where the surface continues its borders; freely: if there is
    only one other section, and it has no support, the surface arrives
    there in a direction of its own; for the others see Support."""


class Loft:
    """Builds the surface; issues holds what there is to say about it."""

    def __init__(self, matched, rails, rail_supports, ends,
                 spine=None, ruled=False, samples=24, stations=8,
                 names=None, marks=()):
        """rails: for each, the curve (a Section) and its points on the
        sections; rail_supports: {rail: (face, order)}; ends: an End for
        the first and the last section, {0 or 1: ...}; names: what the
        sections are called; marks: sets of matching points."""
        self.issues = []
        count = len(matched.sections)
        self.names = names or [Words(
            "section {}",
            i + 1) for i in range(count)]
        self.frame = Frame(matched, [points for _path, points in rails],
                           marks)
        walks, positions = [], []
        for path, points in rails:
            walk = Walk(path)
            walks.append(walk)
            positions.append([walk.on_joint(walk.position(
                *walk.nearest(p))) for p in points])
        stops = [i for i in range(1, count - 1) if ruled or any(
            walk.turns_at(row[i]) for walk, row in zip(walks, positions))]
        stops = [0, *stops, count - 1]
        self.runs = [
            Run(self.frame, a, b, walks, positions,
                Walk(spine) if spine else None)
            for a, b in zip(stops, stops[1:])]
        if spine and any(run.rails and run.pairing.by_length
                         for run in self.runs):
            self.issues.append(GenSurfError(
                "spine-unused",
                "the planes across the spine do not meet every rail once, at "
                "a clear angle; the points of the rails are paired by length "
                "instead", ["Spine"], severity=WARNING))
        self._support_rails(rail_supports)
        self._support_ends(ends)
        self._off_support()
        self.fit = Fit(self.runs, self.frame, samples, stations)
        self.surface = self._finish()
        self._judge()

    def _support_rails(self, supports):
        us = [float(np.mean(u)) for u in self.frame.rail_u] + [0.0, 1.0]
        told = {}
        for k, (face, order) in supports.items():
            u = self.frame.rail_u[k]
            if self.frame.closed or u not in (0.0, 1.0):
                raise GenSurfError(
                    "rail-support-inside",
                    Words(
                        "rail {} runs across the surface, and a support "
                        "works only on a rail along its border; take the "
                        "support away, or end the sections on that rail",
                        k + 1),
                    ["Rails", "RailSupports"])
            side = int(u)
            width = min(abs(u - w) for w in us if abs(u - w) > 1e-9)
            for run in self.runs:
                support = Support(face, order, bool(side), width,
                                  Words("rail {}", k + 1), "RailSupports")
                for section, angle, gap in run.set_side(side, k, support):
                    told[k, section] = angle, gap
        for (k, section), (angle, gap) in told.items():
            self._clash(self.names[section], Words("rail {}", k + 1), angle,
                        gap, ["Sections", "RailSupports"])

    def _support_ends(self, ends):
        for end, at in ends.items():
            run = self.runs[-end]
            width = run.vs[1] if not end else 1.0 - run.vs[-2]
            name = self.names[-end]
            support = Support(at.face, at.order, bool(end), width, name,
                              at.slot, at.square, at.pull, at.back,
                              at.freely and len(self.names) == 2
                              and 1 - end not in ends)
            for k, angle, gap in run.set_end(end, support, at.aligned):
                self._clash(Words("rail {}", k + 1), name, angle, gap,
                            ["Rails", at.slot])

    def _clash(self, curve, border, angle, gap, properties):
        """curve meets the support of border at an angle, or bends
        differently there."""
        if abs(angle) > _CONFLICT:
            what = Words(
                "meets the support of {} at {:.1f}°",
                border, math.degrees(abs(angle)))
            goal = "tangent"
        elif abs(gap) > 1e-4:
            what = Words("does not bend like the support of {}", border)
            goal = "curvature continuous"
        else:
            return
        self.issues.append(GenSurfError(
            "support-clash",
            Words(
                "{} {}, so the surface cannot be {} to it right there; it "
                "follows {}, and meets the support a little further on",
                curve, what, goal, curve), properties, severity=WARNING))

    def _off_support(self):
        said = set()
        for run in self.runs:
            for support in (*run.sides.values(), *run.ends.values()):
                if support.off > _OFF and support.name not in said:
                    said.add(support.name)
                    self.issues.append(GenSurfError(
                        "off-support",
                        Words(
                            "{} does not lie on its support (up to {:.3g} mm "
                            "away)",
                            support.name, support.off),
                        [support.slot], severity=WARNING))

    def _finish(self):
        """The fitted surface, with fewer control points if it stays as
        good."""
        dense = self.fit.surface()
        orders = self._orders()
        self.check = Check(dense, self.fit)
        limit = self.check.good(orders)
        for tol in (_LIGHT, _LIGHT / 10):
            light = skinning.lighten(dense, tol)
            check = Check(light, self.fit)
            if check.good(orders) or not limit and \
                    self._no_worse(check, self.check):
                self.check = check
                return light
        return dense

    @staticmethod
    def _no_worse(new, old):
        return (not old.rails or new.rails[0][0] < old.rails[0][0] + CLOSE
                ) and new.sections[0][0] < old.sections[0][0] + CLOSE and \
            all(a[0] < 1.2 * b[0] + _TURN and a[1] < 1.2 * b[1] + 1e-5
                for a, b in zip(new.supports.values(),
                                old.supports.values()))

    def _judge(self):
        """Say where the finished surface misses what it should meet."""
        check = self.check
        # the numbers of the check are upper bounds: a point of the rail may
        # lie on the surface a little before or after its own place
        gap, k, r, span = check.furthest_rail()
        if gap > 10 * CLOSE:
            first = self.runs[r].low + span + 1
            self.issues.append(GenSurfError(
                "rail-deviation",
                Words(
                    "the surface leaves rail {} by up to {:.3f} mm between "
                    "sections {} and {}; a section added there would hold it "
                    "closer",
                    k + 1, gap, first, first + 1), ["Rails", "Sections"],
                severity=WARNING))
        if check.sections[0][0] > 10 * CLOSE:
            gap, i = check.sections[0]
            self.issues.append(GenSurfError(
                "section-deviation",
                Words(
                    "the surface leaves {} by up to {:.3f} mm",
                    self.names[i], gap),
                ["Sections"], severity=WARNING))
        for run, net in zip(self.runs, self.fit.nets):
            v = net.turns_over()
            if v is not None:
                first = run.low + int(np.searchsorted(run.vs, v))
                self.issues.append(GenSurfError(
                    "loft-folds",
                    Words(
                        "the surface doubles back on itself between {} and "
                        "{}: a rail or a border runs sideways or backwards "
                        "there, or they are too close for how they turn",
                        self.names[first - 1], self.names[first]),
                    ["Rails", "Sections"], severity=WARNING))
                break
        slots = {s.name: s.slot for s in self._all_supports()}
        for name, (angle, _gap, _most) in check.supports.items():
            if angle > _CONFLICT:
                self.issues.append(GenSurfError(
                    "support-missed",
                    Words(
                        "the surface meets the support of {} at up to "
                        "{:.2f}°, not tangent",
                        name, math.degrees(angle)),
                    [slots[name]], severity=WARNING))

    def measured(self):
        """In words, how close the surface is."""
        check, orders = self.check, self._orders()
        gap = max(check.sections[0][0], check.furthest_rail()[0], 0.001)
        out = [Words(
            "{:.3f} mm from the sections{}",
            gap, ' and rails' if check.rails else '')]
        supports = check.closely() if orders else {}
        if orders:
            angle = math.degrees(max(a for a, _b, _m in supports.values()))
            out.append(Words(
                "{:.2f}° from tangent",
                max(math.ceil(100 * angle), 1) / 100))
        bends = [b / max(m, 1e-4) for name, (_a, b, m) in
                 supports.items() if orders[name] == 2]
        if bends:
            out.append(Words(
                "{} % from the curvature of the support",
                math.ceil(100 * max(bends))))
        return "Measured, at most: " + joined(", ", out) + "."

    def _all_supports(self):
        return [s for run in self.runs for s in (
            *run.sides.values(), *run.ends.values())]

    def _orders(self):
        return {s.name: s.order for s in self._all_supports()}

    def shape(self):
        return self.fit.faces(self.surface)
