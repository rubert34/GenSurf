"""Fillets whose sides continue the curvature of the faces, or whose
section is a conic.

The kernel only makes round fillets, but makes them well: it finds the
contact lines, trims the faces and deals with the corners. So it is asked
for the round fillet of the same contact lines, whose faces are then
replaced. What each new section looks like is in ``fillet_section``.

A strip is one face of the round fillet, between two faces of the shape.
Its sections are circles, in planes across the edge, all of the same radius
or not. The contact points in
each plane are computed again from the two faces, to the last digit. Where
a plane cuts a face at a slant, what counts is how the cut bends.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .continuation import Slopes
from .fillet_corner import Corner, _Seen, resting
from .fillet_section import DEGREE, Outcome, Quintics, Sections
from .kernel_fillets import inner_point, new_faces, rounded
from .sewing import border
from .smooth import Cyclic, Cubic, Through, basis

_EVEN = 1.1     # a conic with this middle weight or less is near a parabola
_TAME = 0.25, 0.75      # conic parameters for which a corner is smooth
_STEEP = math.radians(170)   # the largest turn of a conic
_CLOSE = 1e-5        # of the ball: fit between the sections
_MOST = 129          # sections of a strip
_SAME = 1e-7
_TIGHT = 1e-4       # of the ball: edges that fit, no need to look further
_NEAR = 0.2          # of the ball: as far as a corner may be put right
_STILL = 1e-6       # of the ball: a corner this close stays as it is


def _v(vector):
    return np.array((vector.x, vector.y, vector.z))


def _unit(vector):
    return vector / np.linalg.norm(vector)


def _unit_rows(vectors):
    return vectors / np.linalg.norm(vectors, axis=1)[:, None]


def _between(a, b):
    """The angle (degrees) between two directions, whichever way round."""
    return math.degrees(math.asin(min(1.0, np.linalg.norm(np.cross(
        _unit(a), _unit(b))))))


class _Side:
    """A face the ball rolls on."""

    def __init__(self, face, near, centre):
        """near: a point of the face; centre: of the ball there."""
        self.face = face
        self.surface = face.Surface
        self.slopes = Slopes(self.surface)
        start = self.surface.parameter(App.Vector(*near))
        self.sign = 1.0
        normal = self._normal(*start)[1]
        if normal @ (centre - near) < 0:
            self.sign = -1.0

    def _normal(self, u, v):
        du, dv = (_v(d) for d in self.slopes.first(u, v))
        across = np.cross(du, dv)
        return (du, dv), self.sign * across / np.linalg.norm(across)

    def normal(self, u, v):
        return self._normal(u, v)[1]

    def centre(self, u, v, ball, plane):
        """The centre of the circle that touches at u, v, in the plane
        with this normal, and its derivatives."""
        (du, dv), normal = self._normal(u, v)
        uu, uv, vv = (_v(d) for d in self.slopes.second(u, v))
        size = self.sign * np.linalg.norm(np.cross(du, dv))
        inside = normal - plane * (normal @ plane)
        length = np.linalg.norm(inside)
        inside = inside / length
        columns = []
        for move, turn in ((du, np.cross(uu, dv) + np.cross(du, uv)),
                           (dv, np.cross(uv, dv) + np.cross(du, vv))):
            turn = (turn - normal * (turn @ normal)) / size
            turn = turn - plane * (turn @ plane)
            columns.append(move + ball * (
                turn - inside * (turn @ inside)) / length)
        return _v(self.surface.value(u, v)) + ball * inside, \
            np.column_stack(columns)

    def contact(self, u, v, plane):
        """(point, normal within the plane, direction of the cut of plane
        and face)"""
        normal = self._normal(u, v)[1]
        return _v(self.surface.value(u, v)), _unit(
            normal - plane * (normal @ plane)), _unit(np.cross(normal, plane))

    def bend(self, u, v, along, inside):
        """Curvature of the cut, which goes along; positive towards
        inside, the normal within its plane."""
        (du, dv), normal = self._normal(u, v)
        a, b = np.linalg.lstsq(np.column_stack((du, dv)), along,
                               rcond=None)[0]
        uu, uv, vv = (_v(d) for d in self.slopes.second(u, v))
        return (a * a * uu + 2 * a * b * uv + b * b * vv) @ normal / (
            normal @ inside)


class Strip:
    """One face of the round fillet, and the face that replaces it."""

    def __init__(self, face, ball, radius_at, neighbours, mitred):
        """ball: the radius of the round fillet, the largest one if it
        varies; radius_at: None if it is the same everywhere, else about
        the radius where the centre is, and its ``wanted`` the exact size;
        neighbours: of an edge of face, the other face, or None; mitred:
        whether that is a strip, too."""
        self.face, self.ball, self.radius_at = face, ball, radius_at
        self.surface = face.Surface
        self.ranges = np.array(face.ParameterRange).reshape(2, 2)
        self.across = self._section_direction()
        self.ranges = self._true_ranges()
        low, high = self.ranges[1 - self.across]
        name = "VU"[self.across]
        self.closed = getattr(self.surface, f"is{name}Periodic")() and abs(
            high - low - getattr(self.surface, f"{name}Period")()) < _SAME
        self._sides(neighbours)
        self.reach = self._reach(mitred)
        self.shifts = []

    # -- the round fillet ------------------------------------------------

    def _true_ranges(self):
        """The ranges of the face, across the strip only as far as the lines
        in which it touches: the kernel's may go a little further."""
        ranges = self.ranges.copy()
        low, high = ranges[self.across]
        levels = []
        for edge in self.face.Edges:
            if not edge.Degenerated and not edge.isSeam(self.face):
                at = [self.place(edge.valueAt(t))[self.across]
                      for t in np.linspace(*edge.ParameterRange, 9)[1:-1]]
                if np.ptp(at) < 1e-5 * (high - low):
                    levels.append(np.mean(at))
        for side, limit in enumerate((low, high)):
            off = [abs(level - limit) for level in levels]
            if off and 1e-4 < min(off) / (high - low) < 0.3:
                ranges[self.across, side] = levels[int(np.argmin(off))]
        return ranges

    def _at(self, across, along):
        pair = (across, along) if self.across == 0 else (along, across)
        return _v(self.surface.value(*pair))

    def place(self, point):
        """The params of a point, within the ranges of the face."""
        out = list(self.surface.parameter(point))
        for i, name in enumerate("UV"):
            if getattr(self.surface, f"is{name}Periodic")():
                period = getattr(self.surface, f"{name}Period")()
                out[i] += period * round(
                    (self.ranges[i].mean() - out[i]) / period)
        return out

    def _circle(self, along):
        """(first point, last point, centre, normal) of its section."""
        low, high = self.ranges[self.across]
        a, m, b = (self._at(x, along) for x in (low, (low + high) / 2, high))
        normal = np.cross(m - a, b - a)
        size = normal @ normal
        centre = a + (np.cross(normal, m - a) * ((b - a) @ (b - a)) + np.cross(
            b - a, normal) * ((m - a) @ (m - a))) / (2.0 * size)
        return a, b, centre, normal / math.sqrt(size)

    def rest(self, at_end, centre, normal):
        """Let the strip end in the circle with this centre and normal. The
        kernel keeps its circles at a right angle to the edge, which beside
        a curved face is not quite where a ball that rests on three faces
        touches two of them. Returns whether this changes anything."""
        low, high = self.reach
        _a, _b, before, across = self._circle(high if at_end else low)
        if normal @ across < 0:
            normal = -normal
        shift, turn = centre - before, normal - across
        if np.linalg.norm(shift) < _STILL * self.ball and \
                np.linalg.norm(turn) < _STILL:
            return False
        self.shifts.append((at_end, shift, turn))
        return True

    def _plane(self, along):
        """(first point, last point, centre, normal) of the section at
        along, which is that of the kernel but for the ends in corners."""
        a, b, centre, normal = self._circle(along)
        low, high = self.reach
        for at_end, shift, turn in self.shifts:
            x = (along - low) / (high - low)
            x = min(max(1.0 - x if at_end else x, 0.0), 1.0)
            share = (1.0 - x) ** 3 * (1.0 + 3.0 * x + 6.0 * x * x)
            centre, normal = centre + share * shift, normal + share * turn
        return a, b, centre, _unit(normal) if self.shifts else normal

    def _ball(self, centre):
        return self.ball if self.radius_at is None else self.radius_at(centre)

    def _section_direction(self):
        """0 if the sections run along u, 1 if along v."""
        misses = []
        for across in (0, 1):
            self.across = across
            worst = 0.0
            for share in (0.21, 0.5, 0.83):
                along = self.ranges[1 - across] @ (1.0 - share, share)
                with np.errstate(all="ignore"):
                    a, _b, centre, _n = self._circle(along)
                    size = np.linalg.norm(a - centre)
                    points = [self._at(self.ranges[across] @ (1 - x, x),
                                       along) for x in (0.3, 0.7)]
                    if not np.isfinite(size):
                        worst = 1e9
                        break
                    ball = self._ball(centre)
                    worst = max([worst, abs(size - ball) / ball] + [
                        abs(np.linalg.norm(p - centre) - ball) / ball
                        for p in points])
            misses.append(worst)
        if min(misses) > (0.01 if self.radius_at is None else 0.1):
            raise GenSurfError("fillet-odd-face", "a part of this fillet is "
                               "not a strip between two faces", ("Edges",))
        return int(np.argmin(misses))

    def _sides(self, neighbours):
        """The faces at both ends of the sections, and the edges that
        are neither: where the strip ends."""
        low, high = self.ranges[self.across]
        self.sides, self.ends, self.contacts = [None, None], [], ([], [])
        middle = self.ranges[1 - self.across].mean()
        a, b, centre, _n = self._circle(middle)
        for edge in self.face.Edges:
            if edge.Degenerated or edge.isSeam(self.face):
                continue
            first, last = edge.ParameterRange
            at = [self.place(edge.valueAt(
                first + (last - first) * x))[self.across]
                for x in (0.3, 0.7)]
            for side, limit in enumerate((low, high)):
                if all(abs(x - limit) < 1e-4 * (high - low) for x in at):
                    other = neighbours(edge, self.face)
                    self.contacts[side].append(edge)
                    if other is not None and self.sides[side] is None:
                        self.sides[side] = _Side(other, (a, b)[side], centre)
                    break
            else:
                self.ends.append(edge)
        if None in self.sides:
            raise GenSurfError("fillet-odd-face", "a part of this fillet is "
                               "not a strip between two faces", ("Edges",))

    def _reach(self, mitred):
        """Where the new strip starts and ends: a little further out than
        the old one, where an end runs at a slant and is cut later."""
        low, high = self.ranges[1 - self.across]
        reach = [low, high]
        self.slanted = []
        middle = (low + high) / 2
        speed = np.linalg.norm(self._circle(middle + 1e-4 * (high - low))[2]
                               - self._circle(middle)[2]) / (
                                   1e-4 * (high - low))
        for edge in self.ends:
            first, last = edge.ParameterRange
            at = [self.place(edge.valueAt(
                first + (last - first) * x))[1 - self.across]
                for x in (0.02, 0.25, 0.5, 0.75, 0.98)]
            end = int(sum(at) / 5 > middle)
            slanted = max(at) - min(at) > 1e-6 * (high - low)
            self.slanted.append(slanted)
            # a strip that ends on another one meets it on the contact lines
            if slanted and speed > 0 and not mitred(edge, self.face):
                reach[end] = (low, high)[end] + (-1, 1)[end] * min(
                    0.1 * self.ball / speed, 0.1 * (high - low))
        return reach

    # -- the new sections --------------------------------------------------

    def contact(self, along):
        """(radius of the ball, both its contacts) in the section at
        along."""
        a, b, near, normal = self._plane(along)
        x = np.array([*self.sides[0].surface.parameter(App.Vector(*a)),
                      *self.sides[1].surface.parameter(App.Vector(*b))])
        way = _unit(b - a - normal * ((b - a) @ normal))
        within = np.stack((way, np.cross(normal, way)))
        if self.radius_at is None:
            ball = self.ball
        else:
            size, width = self.radius_at.wanted(near)
            ball = np.linalg.norm(a - near) if width else size
        for _attempt in range(12):
            x = self._touching(x, ball, near, normal, within)
            if self.radius_at is None or not width:
                break
            ends = [side.surface.value(*at) for side, at in zip(
                self.sides, (x[:2], x[2:]))]
            short = size / ends[0].distanceToPoint(ends[1])
            ball *= short
            if abs(short - 1.0) < 1e-10:
                break
        out = []
        for params, side, old, other in ((x[:2], self.sides[0], a, b),
                                         (x[2:], self.sides[1], b, a)):
            point, inside, leaves = side.contact(*params, normal)
            if np.linalg.norm(point - old) > (
                    _NEAR if self.shifts else 0.02) * ball:
                raise GenSurfError(
                    "fillet-no-contact", "the fillet cannot be followed "
                    "along this edge", ("Edges",))
            if leaves @ (other - point) < 0:
                leaves = -leaves
            out.append((point, inside, leaves,
                        side.bend(*params, leaves, inside)))
        return ball, out

    def _touching(self, x, ball, near, normal, within):
        """Where a ball in the plane through near touches both faces, from
        a guess; within: two directions of the plane."""
        for _round in range(20):
            first, da = self.sides[0].centre(x[0], x[1], ball, normal)
            second, db = self.sides[1].centre(x[2], x[3], ball, normal)
            miss = np.concatenate((within @ (first - second), (
                (first - near) @ normal, (second - near) @ normal)))
            if np.abs(miss).max() < 1e-11 * (1.0 + ball):
                break
            slopes = np.zeros((4, 4))
            slopes[:2, :2], slopes[:2, 2:] = within @ da, -within @ db
            slopes[2, :2], slopes[3, 2:] = normal @ da, normal @ db
            try:
                x = x - np.linalg.solve(slopes, miss)
            except np.linalg.LinAlgError:
                break
        return x

    def chords(self, alongs):
        """For each section (radius, width, centre) as the kernel made it."""
        out = []
        for along in alongs:
            a, b, centre, _normal = self._circle(along)
            out.append((np.linalg.norm(a - centre), np.linalg.norm(b - a),
                        centre))
        return out

    def sections(self, alongs, wider):
        """(Sections, origins, x axes, y axes) with an arc in the middle
        whose radius is that of the ball divided by wider."""
        balls, both = zip(*(self.contact(w) for w in alongs))
        a, n, x, before = (np.array(c) for c in zip(*(c[0] for c in both)))
        _b, m, _y, after = (np.array(c) for c in zip(*(c[1] for c in both)))
        turn = np.arctan2(np.linalg.norm(np.cross(n, m), axis=1),
                          np.einsum("ij,ij->i", n, m))
        balls = np.array(balls)
        found = Sections(turn, balls, balls / wider, before, after)
        if not found.solved.all():
            raise GenSurfError(
                "fillet-no-room", "the faces are bent too tightly for these "
                "sides: use less lead-in, or another radius",
                ("LeadIn", "Radius"))
        return found, a, x, n


class Skin:
    """The surface through the sections of a strip: a quintic for each
    lead-in and one for the arc (or more, if that is not close enough),
    and cubics along the edge."""
    degree = DEGREE

    def __init__(self, strip, wider):
        self.strip, self.wider = strip, wider
        self.low, self.high = strip.reach
        found = strip.sections(np.linspace(self.low, self.high, 9),
                               wider)[0]
        self.found = found
        self.across = Quintics(found)
        self.knots = self.across.knots
        self._along()

    def rows(self, alongs):
        """Control points of the sections: (section, pole, xyz)"""
        found, origin, x, y = self.strip.sections(alongs, self.wider)
        flat = self.across.poles(found)
        return origin[:, None, :] + flat[:, :, :1] * x[:, None, :] \
            + flat[:, :, 1:] * y[:, None, :]

    # -- along ---------------------------------------------------------------

    def _along(self):
        """Sections, and more of them until those in between fit."""
        low, high = self.low, self.high
        count = 9 if self.strip.closed else 5
        at = np.linspace(low, high, count)
        rows = self.rows(at)
        self.straight = not self.strip.closed and self._is_straight(at, rows)
        if self.straight:
            self.along = np.array([low, low, high, high])
            self.poles = rows[[0, -1]]
            return
        while True:
            self._fit(at, rows)
            between = (at[1:] + at[:-1]) / 2
            new = self.rows(between)
            fits = np.einsum("wq,qpx->wpx", basis(self.along, between),
                             self.poles)
            off = np.abs(fits - new).max(axis=(1, 2))
            self.off = off.max()
            more = np.full(len(off), True)
            if 2 * len(at) - 1 > _MOST:     # from here on only where needed
                more = off >= _CLOSE * self.strip.ball
                more[1:] |= more[:-1]
                more[:-1] |= more[1:]
            if self.off < _CLOSE * self.strip.ball or \
                    len(at) + more.sum() > 2 * _MOST:
                break
            between, new = between[more], new[more]
            order = np.argsort(np.concatenate((at, between)))
            at = np.concatenate((at, between))[order]
            rows = np.concatenate((rows, new))[order]
        self.at = at

    def _is_straight(self, at, rows):
        share = ((at - at[0]) / (at[-1] - at[0]))[:, None, None]
        return np.abs(rows[0] + share * (rows[-1] - rows[0])
                      - rows).max() < 1e-9 * (1.0 + np.abs(rows).max())

    def _fit(self, at, rows):
        flat = rows.reshape(len(rows), -1)
        if self.strip.closed:
            turn = at[-1] - at[0]
            ring = Cyclic((at[:-1] - at[0]) / turn)
            ends = [ring.weights(0.0, order) @ flat[:-1] / turn ** order
                    for order in (1, 2)]
            cubic = Cubic(at, 2, 2)
            flat[-1] = flat[0]
            data, knots = np.concatenate([flat] + ends + ends), cubic.knots
            poles = cubic.inverse @ data
        else:
            smooth = Through(at)
            poles, knots = smooth.matrix @ flat, smooth.knots
        self.along, self.poles = knots, poles.reshape((-1,) + rows.shape[1:])

    def points(self, u, w, du=0, dw=0):
        """Points of the surface, or a derivative there."""
        return np.einsum("np,nw,wpx->nx", basis(
            self.knots, u, du, self.degree), basis(
            self.along, w, dw, 1 if self.straight else 3), self.poles)

    def middle(self):
        """A point of the strip, half-way in both directions."""
        return self.points([0.5], [(self.low + self.high) / 2])[0]

    def face(self):
        """The whole strip, its front where that of the old one is."""
        face = self._turned() or self._form(self.surface()).toShape()
        old = self.strip.face
        middle = App.Vector(*self.middle())
        there = face.normalAt(*face.Surface.parameter(middle))
        before = old.normalAt(*old.Surface.parameter(middle))
        if there.dot(before) < 0:
            face.reverse()
        return face

    def _turned(self):
        """The strip as an exact surface of revolution, if it is one."""
        torus = self.strip.surface
        if not isinstance(torus, Part.Toroid):
            return None
        centre, axis = _v(torus.Center), _v(torus.Axis)
        low, high = self.along[0], self.along[-1]
        start, middle = (self._moved(self.rows([w])[0], -centre)
                         for w in (low, (low + high) / 2))
        weights = self._weights(start)
        start, middle = start[:, :3], middle[:, :3]
        angle = (high - low) / 2
        turned = [start * math.cos(a) + np.cross(axis, start) * math.sin(a)
                  + np.outer(start @ axis, axis) * (1.0 - math.cos(a))
                  for a in (angle, -angle)]
        way = [np.abs(t - middle).max() < 1e-9 * (1.0 + np.abs(start).max())
               for t in turned]
        if not any(way):
            return None
        u, mu = np.unique(self.knots, return_counts=True)
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots(
            [App.Vector(*(p + centre)) for p in start], mu.tolist(),
            u.tolist(), False, self.degree, weights)
        return self._section(curve).toShape().revolve(
            torus.Center, torus.Axis if way[0] else -torus.Axis,
            math.degrees(high - low)).Faces[0]

    def _form(self, surface):
        """The same surface as the kernel measures its volume right: with
        the section in the second direction."""
        surface.exchangeUV()
        return surface

    def _section(self, curve):
        return curve

    @staticmethod
    def _weights(row):
        """Of the control points of a section; None if they are all 1."""
        return None

    @staticmethod
    def _moved(row, by):
        return row + by

    def surface(self):
        """The B-spline surface; u across, v along."""
        out = Part.BSplineSurface()
        u, mu = np.unique(self.knots, return_counts=True)
        v, mv = np.unique(self.along, return_counts=True)
        rows = self.poles.swapaxes(0, 1)
        weights = [self._weights(row) for row in rows]
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p[:3]) for p in self._moved(row, np.zeros(3))]
             for row in rows],
            mu.tolist(), mv.tolist(), u.tolist(), v.tolist(), False, False,
            self.degree, 1 if self.straight else 3,
            *([] if weights[0] is None else [weights]))
        return out


class ConicSkin(Skin):
    """The surface through conics that touch the faces where the ball does.
    Control points are rows (x, y, z, 1) times weight."""
    degree = 2
    knots = np.repeat((0.0, 1.0), 3)
    found = None

    def __init__(self, strip, parameter):
        """parameter: 0.5 is a parabola, more is fuller"""
        self.strip, self.weight = strip, parameter / (1.0 - parameter)
        self.low, self.high = strip.reach
        self._along()

    def rows(self, alongs):
        out = []
        for along in alongs:
            ball, ((a, n, x, _k), (b, m, _y, _l)) = self.strip.contact(along)
            turn = math.atan2(np.linalg.norm(np.cross(n, m)), n @ m)
            if turn > _STEEP:
                raise GenSurfError(
                    "fillet-conic", "the faces meet at such a sharp angle "
                    "that a conic would reach too far: choose Round",
                    ("Section",))
            top = a + x * (ball * math.tan(turn / 2.0))
            w = self.weight
            out.append(((*a, 1.0), (*(w * top), w), (*b, 1.0)))
        return np.array(out)

    def points(self, u, w, du=0, dw=0):
        whole = super().points(u, w)
        place, weight = whole[:, :3] / whole[:, 3:], whole[:, 3:]
        if not du + dw:
            return place
        rate = super().points(u, w, du, dw)     # no more than the first ones
        return (rate[:, :3] - rate[:, 3:] * place) / weight

    def _form(self, surface):
        more = _evenly(self.weight)
        if more:
            surface.insertUKnots(more, [1] * len(more), 1e-9, True)
        return super()._form(surface)

    def _section(self, curve):
        more = _evenly(self.weight)
        if more:
            curve.insertKnots(more, [1] * len(more), 1e-9, True)
        return curve

    @staticmethod
    def _weights(row):
        return row[:, 3].tolist()

    @staticmethod
    def _moved(row, by):
        return np.column_stack((row[:, :3] / row[:, 3:] + by, row[:, 3]))


def _evenly(weight, low=0.0, high=1.0):
    """Parameters that divide a conic of this middle weight into pieces
    that are each run through at about the same speed: with knots there the
    kernel measures it right."""
    def mixed(s, t):
        return (1 - s) * (1 - t) + s * t + weight * (s * (1 - t) + t * (1 - s))
    first, last = mixed(low, low) ** 0.5, mixed(high, high) ** 0.5
    here = mixed(low, high) / (first * last)
    if 1.0 / _EVEN < here < _EVEN:
        return []
    at = low + (high - low) * first / (first + last)
    return _evenly(weight, low, at) + [at] + _evenly(weight, at, high)


def _tool(surface, faces, room):
    """A face of surface that reaches further than faces, by room."""
    limits = np.array(surface.bounds()).reshape(2, 2)
    ranges = np.array([f.ParameterRange for f in faces]).reshape(-1, 2, 2)
    out = []
    u, v = ranges[0].mean(axis=1)
    for axis, rate in enumerate(Slopes(surface).first(u, v)):
        low, high = ranges[:, axis, 0].min(), ranges[:, axis, 1].max()
        more = room / max(rate.Length, 1e-9)
        name = "UV"[axis]
        if getattr(surface, f"is{name}Periodic")():
            period = getattr(surface, f"{name}Period")()
            more = min(more, max(0.0, (period - (high - low)) / 2))
            out += [low - more, high + more]
        else:
            out += [max(low - more, limits[axis, 0]),
                    min(high + more, limits[axis, 1])]
    return surface.toShape(*out)


def _piece_at(face, tools, point, tolerance):
    """The piece of face around point, once cut by tools."""
    pieces = face.generalFuse(tools, tolerance)[1][0]
    if not pieces:
        return face
    near = Part.Vertex(point)
    return min((f for p in pieces for f in p.Faces),
               key=lambda f: f.distToShape(near)[0])


def _crossing(near, about):
    """Where the sides at which two strips start to meet cross, near a
    point. The kernel's own may be a little beside them."""
    (one, a), (two, b) = ((m.surface, m.low) for m in near)
    v, w = (m.surface.parameter(about)[1] for m in near)
    for _round in range(20):
        miss = _v(one.value(a, v)) - _v(two.value(b, w))
        step = np.linalg.lstsq(np.column_stack((
            _v(one.getDN(a, v, 0, 1)), -_v(two.getDN(b, w, 0, 1)))), miss,
            rcond=None)[0]
        v, w = v - step[0], w - step[1]
        if np.abs(step).max() < 1e-12 * (1.0 + abs(v) + abs(w)):
            break
    place = (one.value(a, v) + two.value(b, w)) / 2
    return place if place.distanceToPoint(about) < 0.02 * (
        about - one.value(1.0 - a, v)).Length else about


def _fused(faces):
    return faces[0].fuse(faces[1:], 1e-4) if faces[1:] else faces[0]


def _sewn(faces):
    whole = Part.makeCompound([face.scaled(0.01) for face in faces])
    whole.sewShape()
    return whole.scaled(100.0)


class _Meeting:
    """A strip at the line in which it meets another one: low and high are
    its sides where this line starts and ends."""

    def __init__(self, surface, start):
        self.surface = surface
        self.low = float(surface.parameter(start)[0] > 0.5)
        self.high = 1.0 - self.low

    def holds(self, u, tolerance):
        return -tolerance <= u <= 1.0 + tolerance


def _meet(surfaces, x, fixed, size):
    """x = u and v on both of two surfaces, where these meet and the one
    with the number fixed is what it is; None if nothing is found."""
    x = np.array(x, float)
    free = [k for k in range(4) if k != fixed]
    for _round in range(40):
        miss = _v(surfaces[0].value(*x[:2])) - _v(surfaces[1].value(*x[2:]))
        if np.abs(miss).max() < 1e-10 * (1.0 + size):
            return x
        slopes = np.column_stack([
            sign * _v(surface.getDN(*at, 1 - k, k))
            for sign, surface, at in ((1, surfaces[0], x[:2]),
                                      (-1, surfaces[1], x[2:]))
            for k in (0, 1)])[:, free]
        x[free] -= np.linalg.lstsq(slopes, miss, rcond=None)[0]
        for k in (0, 2):
            if k != fixed:
                x[k] = min(max(x[k], -0.05), 1.05)
    return None


class RoundFillet:
    """What the kernel made of a shape: its faces, and which of them are
    strips of the fillet or corners between them."""

    def __init__(self, shape, filleted, ball, radius_at=None):
        self.shape, self.round, self.ball = shape, filleted, ball
        self.faces = list(filleted.Faces)
        self.new = new_faces(shape, filleted, ball)
        self.strips, self.corners = {}, []
        for i in self.new:
            try:
                self.strips[i] = Strip(self.faces[i], ball, radius_at,
                                       self._neighbour, self._mitred)
            except GenSurfError as err:
                if err.key != "fillet-odd-face":
                    raise
                self.corners.append(i)
        self._tell_corners()

    def _tell_corners(self):
        """A piece of a ball may pass for a strip, but beside it are strips,
        and not two faces of the shape."""
        for i, strip in list(self.strips.items()):
            if any(self._index(side.face) in self.new for side in strip.sides):
                del self.strips[i]
                if self._around(i) is None:
                    self.strips[i] = strip
                else:
                    self.corners.append(i)

    def _around(self, index):
        """The three edges of a corner, and the numbers of the strips there;
        then any short edges between them, where two strips end a little
        beside each other. None if there are not three strips."""
        face = self.faces[index]
        edges, around, short = [], [], []
        for edge in face.Edges:
            if edge.Degenerated or edge.isSeam(face):
                continue
            number = self._index(self._neighbour(edge, face))
            if number in self.strips:
                edges.append(edge)
                around.append(number)
            elif number in self.new or edge.Length > _NEAR * self.ball:
                return None
            else:
                short.append(edge)
        return (edges, around, short) if len(edges) == 3 else None

    def _index(self, face):
        return next((i for i, f in enumerate(self.faces)
                     if f.isSame(face)), None)

    def _neighbour(self, edge, face):
        for other in self.round.ancestorsOfType(edge, Part.Face):
            if not other.isSame(face):
                return other
        return None

    def _mitred(self, edge, face):
        other = self._neighbour(edge, face)
        return other is not None and self._index(other) in self.new


class SmoothFillet(RoundFillet, Outcome):
    """A fillet of shape along edges: the contact lines are those of a
    ball of radius ball, the arc in the middle has this radius.

    Instead, filleted can be a round fillet whose radius varies, and is
    radius_at(centre); ball and radius are then the largest ones."""
    eased = True
    stations = 49   # on the line in which two of them meet
    apart = 1e-3    # of the ball: edges that are joined, at the most

    def __init__(self, shape, edges, ball, radius, filleted=None,
                 radius_at=None):
        if filleted is None:
            filleted = rounded(shape, edges, ball)
            if filleted is None:
                raise GenSurfError(
                    "fillet-failed", Words(
                        "these faces have no room for a fillet that reaches "
                        "as far as a round one of {:g} mm: use a smaller "
                        "radius or less lead-in",
                        ball),
                    ("Radius", "LeadIn"))
        super().__init__(shape, filleted, ball, radius_at)
        self.radius, self.wider = radius, ball / radius
        self.balls, self.tips = {}, []      # of corners; (round, new) tips
        self.gone = []      # edges that shrink to a point
        if radius_at is None:
            for index in self.corners:
                self._rest(index)
        self.skins = {i: self._skin(strip)
                      for i, strip in self.strips.items()}
        self.mitres, self.moved = [], []    # (round, new) ones; corners

    def _skin(self, strip):
        return Skin(strip, self.wider)

    @property
    def founds(self):
        return [skin.found for skin in self.skins.values()]

    def _measure(self, faces):
        """The largest angle (degrees) and jump in curvature (share of that
        of the arc) along the contact lines, between the new faces and
        their neighbours as they are."""
        self.angle = self.bend = 0.0
        for i, strip in self.strips.items():
            surface = faces[i].Surface
            slopes = Slopes(surface)
            for side, edges in zip(strip.sides, strip.contacts):
                for edge in edges:
                    for x in (0.13, 0.5, 0.87):
                        first, last = edge.ParameterRange
                        along = edge.tangentAt(first + (last - first) * x)
                        point = edge.valueAt(first + (last - first) * x)
                        normal = side.normal(*side.surface.parameter(point))
                        across = _unit(np.cross(normal, _v(along)))
                        u, v = surface.parameter(point)
                        du, dv = (_v(d) for d in slopes.first(u, v))
                        mine = _unit(np.cross(du, dv))
                        self.angle = max(self.angle, math.degrees(math.asin(
                            min(1.0, np.linalg.norm(np.cross(
                                mine, normal))))))
                        a, b = np.linalg.lstsq(np.column_stack((
                            du, dv)), across, rcond=None)[0]
                        uu, uv, vv = (_v(d) for d in slopes.second(u, v))
                        bend = (a * a * uu + 2 * a * b * uv
                                + b * b * vv) @ normal
                        other = side.bend(*side.surface.parameter(point),
                                          across, normal)
                        self.bend = max(self.bend, abs(
                            bend - other) * self.radius)

    def build(self):
        """The shape with its new faces."""
        pieces, swaps = {i: self._corner(i) for i in self.corners}, {}
        self._lengthen()
        for i, strip in self.strips.items():
            skin = self.skins[i]
            whole = skin.face()
            tools, ends = [], []
            for edge, slanted in zip(strip.ends, strip.slanted):
                other = self._neighbour(edge, strip.face)
                index = None if other is None else self._index(other)
                if slanted:
                    tools.append(self._cutter(edge, index))
                if index is not None and index not in self.new:
                    ends.append((edge, index))
            middle = App.Vector(*skin.middle())
            piece = _piece_at(whole, tools, middle, 3e-6 * self.ball) \
                if tools else whole
            pieces[i] = piece
            for edge, index in ends:
                swaps.setdefault(index, []).append(
                    (edge, self._new_end(edge, piece, strip)))
        for i, strip in self.strips.items():
            for edge, new in self._new_contacts(strip, pieces[i]):
                swaps.setdefault(self._index(self._neighbour(
                    edge, strip.face)), []).append((edge, new))
        for index, pairs in swaps.items():
            pieces[index] = self._swapped(self.faces[index], pairs)
        faces = [pieces.get(i, f) for i, f in enumerate(self.faces)]
        self._measure(faces)
        return self._joined(faces)

    def _lengthen(self):
        """Make the strips long enough for the lines in which they meet.
        The round ones may meet a little earlier."""
        for _round in range(5):
            self.mitres, self.moved, short = [], list(self.tips), False
            self.used = {i: [skin.low, skin.high]
                         for i, skin in self.skins.items()}
            for i, strip in self.strips.items():
                for edge, slanted in zip(strip.ends, strip.slanted):
                    other = self._neighbour(edge, strip.face)
                    index = None if other is None else self._index(other)
                    if slanted and index in self.skins:
                        self._mitre(edge, index)
            for i, (low, high) in self.used.items():
                skin, strip = self.skins[i], self.strips[i]
                if low < skin.low or high > skin.high:
                    short = True
                    strip.reach = [low - 0.1 * (skin.low - low),
                                   high + 0.1 * (high - skin.high)]
                    self.skins[i] = self._skin(strip)
            if not short:
                return

    def _joined(self, faces):
        """All faces in one shell (or several), the way they were.

        Sewing leaves some of them apart. The kernel tells that two edges
        are the same one by their distance in millimetres, whatever the
        size of the faces: so they are joined at the size where the ball
        has a radius of 1. Should a patch still be joined to the wrong
        edge, or with a wide tolerance, another order may do it: the closest
        one counts. Where two strips are so flat that this cuts them once
        more, sewing does it after all, at a size where its own tolerance
        is as large."""
        small = [face.scaled(1.0 / self.ball) for face in faces]
        patches = [small[i] for i in self.corners]
        others = [f for i, f in enumerate(small) if i not in self.corners]
        best, loosest = None, self.apart
        for join, first in ((_fused, small), (_fused, patches + others),
                            (_fused, others + patches), (_sewn, small)):
            try:
                whole = join(first)
                shell = Part.Shell(whole.Faces)
                loose = max(e.Tolerance for e in shell.Edges)
                if len(whole.Faces) == len(faces) and loose < loosest and \
                        self._is_whole(shell):
                    best, loosest = shell, loose
            except KERNEL_ERRORS:
                continue
            if loosest < _TIGHT:
                break
        if best is None:
            raise self._unfit()
        shell = best.scaled(self.ball)
        return Part.Solid(shell) if self.shape.Solids else shell

    def _unfit(self):
        return GenSurfError("fillet-failed", "the new faces do not fit "
                            "together: try a smaller radius or less lead-in",
                            ("Radius", "LeadIn"))

    def _is_whole(self, shell):
        """Nothing is open that was not open before."""
        if not shell.isValid():
            return False
        if self.shape.Solids:
            return shell.isClosed()
        contacts = [edge.Length for strip in self.strips.values()
                    for edges in strip.contacts for edge in edges]
        opened = sum(edge.Length for edge in border(shell)) * self.ball \
            - sum(edge.Length for edge in border(self.round))
        return opened < 0.5 * min(contacts, default=self.ball)

    def _cutter(self, edge, index):
        """What ends a strip that does not end straight across."""
        room = 3.0 * self.ball + edge.BoundBox.DiagonalLength
        if index is None:   # nothing to meet there: flat will do
            first, last = edge.ParameterRange
            points = [edge.valueAt(t) for t in (
                first, (first + last) / 2, last)]
            plane = Part.Plane(*points)
            u, v = plane.parameter(points[1])
            return plane.toShape(u - room, u + room, v - room, v + room)
        if index in self.skins:
            return self._mitre(edge, index)
        face = self.faces[index]
        return _tool(face.Surface, [face], room)

    def _mitre(self, edge, index):
        """The edge along which the strips on both sides of edge meet.

        Both touch the face that they share where it starts, so a plain
        intersection of the two is vague there; but this point is known.
        From there it goes to where the first of them ends. With faces
        that are not equally steep this is not where the round ones end."""
        for known, mitre in self.mitres:
            if known.isSame(edge):
                return mitre
        other = next(f for f in self.round.ancestorsOfType(edge, Part.Face)
                     if not f.isSame(self.faces[index]))
        pair = self._index(other), index
        start, end = self._shared(edge, pair)
        surfaces = [self.skins[i].surface() for i in pair]
        near = [_Meeting(surface, start) for surface in surfaces]
        exact = _crossing(near, start)
        if exact.distanceToPoint(start) > 1e-7 * self.ball:
            self.moved.append((start, exact))
            start = exact
        stop, which = self._stop(near, end)
        place = surfaces[which].value(*stop[2 * which:2 * which + 2])
        if place.distanceToPoint(end) < 1e-7 * self.ball:
            place = end
        else:
            self.moved.append((end, place))
        points = [place]
        for found in self._walk(near, stop):
            self._use(pair, found)
            points.append(surfaces[0].value(*found[:2]))
        del points[1]       # that is place again
        curve = Part.BSplineCurve()
        curve.interpolate([start] + points[::-1])
        self.mitres.append((edge, curve.toShape()))
        return self.mitres[-1][1]

    def _walk(self, near, stop):
        """Places on both strips from stop to near where they start to meet.

        There they meet in two lines, as both touch the same face: the
        right one comes from stop, where they cross at an angle."""
        surfaces = [meeting.surface for meeting in near]
        shares = (1.0 + np.cos(np.linspace(0, math.pi, self.stations))) / 2
        us = near[0].low + (stop[0] - near[0].low) * shares[:-1]
        found = [stop]
        for k, u in enumerate(us[1:], 1):
            guesses = [found[-1]]
            if k > 1:
                ahead = (u - us[k - 1]) / (us[k - 1] - us[k - 2])
                guesses.insert(0, found[-1] + ahead * (found[-1] - found[-2]))
            for guess in guesses:
                new = _meet(surfaces, [u, *guess[1:]], 0, self.ball)
                if new is not None and near[1].holds(new[2], 1e-7):
                    found.append(new)
                    break
            else:
                raise self._apart()
        return found

    def _use(self, pair, at):
        """Note how long two strips have to be to reach a place on both."""
        for i, along in zip(pair, (at[1], at[3])):
            skin, used = self.skins[i], self.used[i]
            if min(along - skin.low, skin.high - along) < \
                    -1e-9 * (skin.high - skin.low):
                used[0], used[1] = min(used[0], along), max(used[1], along)

    @staticmethod
    def _apart():
        return GenSurfError(
            "fillet-failed", "two of these fillets do not meet: use a "
            "smaller radius or less lead-in", ("Radius", "LeadIn"))

    def _shared(self, edge, pair):
        """The ends of edge, first the one on the face that both strips
        touch."""
        ends = [edge.valueAt(t) for t in edge.ParameterRange]
        faces = [[side.face for side in self.strips[i].sides] for i in pair]
        common = [a for a in faces[0] if any(a.isSame(b) for b in faces[1])]
        if len(common) == 1:
            ends.sort(key=lambda p: common[0].distToShape(Part.Vertex(p))[0])
        return ends

    def _stop(self, near, end):
        """Where the first of two strips that meet ends, as parameters on
        both; and which one that is."""
        surfaces = [meeting.surface for meeting in near]
        for which, tolerance in ((0, 1e-7), (1, 1e-7), (0, 1e-3), (1, 1e-3)):
            guess = [x for surface in surfaces
                     for x in surface.parameter(end)]
            guess[2 * which] = near[which].high
            found = _meet(surfaces, guess, 2 * which, self.ball)
            if found is not None and \
                    near[1 - which].holds(found[2 - 2 * which], tolerance):
                return found, which
        raise self._apart()

    def _place(self, point):
        """Where a corner of the round fillet is now."""
        return min(((old.distanceToPoint(point), new) for old, new in
                    self.moved + [(point, point)] if old.distanceToPoint(point)
                    < 1e-3 * self.ball), key=lambda x: (x[1] == point, x[0])
                   )[1]

    def _new_contacts(self, strip, piece):
        """(edge, the one that takes its place) for the contact lines that
        end at a corner that has moved."""
        out = []
        for edges in strip.contacts:
            for edge in edges:
                ends = [edge.valueAt(t) for t in edge.ParameterRange]
                new = [self._place(p) for p in ends]
                if new == ends:
                    continue
                middle = (ends[0] + ends[1]) / 2 if isinstance(
                    edge.Curve, Part.Line) else edge.valueAt(
                        sum(edge.ParameterRange) / 2)
                border = min(piece.Edges, key=lambda e: e.distToShape(
                    Part.Vertex(middle))[0]).Curve
                shares = sorted(border.parameter(p) for p in new)
                out.append((edge, border.toShape(*shares)))
        return out

    def _new_end(self, edge, piece, strip):
        """The edge of piece that takes the place of edge, with the same
        end points."""
        first, last = edge.ParameterRange
        goal = Part.Vertex(edge.valueAt((first + last) / 2))
        sides = [strip.contacts[0], strip.contacts[1]]
        best = None
        for candidate in piece.Edges:
            a, b = candidate.ParameterRange
            middle = Part.Vertex(candidate.valueAt((a + b) / 2))
            if min(c.distToShape(middle)[0] for side in sides
                   for c in side) < 1e-3 * self.ball:
                continue
            away = middle.distToShape(goal)[0]
            if best is None or away < best[0]:
                best = away, candidate
        curve = best[1].Curve.toBSpline(*best[1].ParameterRange)
        start, end = curve.StartPoint, curve.EndPoint
        ends = [self._place(v.Point) for v in edge.Vertexes]
        ends = min((ends, ends[::-1]), key=lambda x: start.distanceToPoint(
            x[0]) + end.distanceToPoint(x[-1]))
        curve.setPole(1, ends[0])
        curve.setPole(curve.NbPoles, ends[-1])
        return curve.toShape()

    def _swapped(self, face, pairs):
        """face with some of its edges replaced."""
        wires = []
        outer = face.OuterWire
        for wire in face.Wires:
            edges, changed = [], False
            for edge in wire.OrderedEdges:
                if any(edge.isSame(old) for old in self.gone):
                    continue
                new = next((n for old, n in pairs if old.isSame(edge)), None)
                changed = changed or new is not None
                edges.append(new or edge)
            wire_ = self._wire(edges, wire) if changed else wire
            wires.insert(0 if wire.isSame(outer) else len(wires), wire_)
        new = None
        if isinstance(face.Surface, Part.Plane):
            try:
                new = Part.Face(wires)
                if not new.isValid():   # a wire that runs the other way
                    new.fix(1e-7, 1e-7, 1e-5)
            except KERNEL_ERRORS:       # a little off the plane
                pass
        if new is None:
            new = Part.Face(face.Surface, wires[0])
            new.validate()
            if len(wires) > 1:
                new.cutHoles(wires[1:])     # in place
                new.validate()
        point = inner_point(new)
        if new.normalAt(*new.Surface.parameter(point)).dot(
                face.normalAt(*face.Surface.parameter(point))) < 0:
            new.reverse()
        return new

    def _wire(self, edges, before):
        """One wire of edges. With a changing radius, or beside a curved
        face, the kernel's own ones may end a little beside their corners."""
        try:
            out = Part.Wire(Part.__sortEdges__(edges))
        except KERNEL_ERRORS:
            out = None
        if out is None or len(out.Edges) < len(edges) or \
                before.isClosed() and not out.isClosed():
            gap = max(min(a.Point.distanceToPoint(b.Point)
                          for b in other.Vertexes for a in edge.Vertexes)
                      for edge, other in zip(edges, edges[1:] + edges[:1]))
            if gap > self.apart * self.ball:
                raise self._unfit()
            loose = max(1.01 * gap, *(v.Tolerance for v in before.Vertexes))
            edges = [edge.copy() for edge in edges]
            for edge in edges:
                edge.fixTolerance(loose, Part.Vertex)
            out = Part.Wire(edges)
        return out

    def _rest(self, index):
        """Put the ball of a corner where it really touches the three faces,
        and let the strips end there. What the kernel has in this corner
        need not be a piece of a ball, if only its three tips are near."""
        face, found = self.faces[index], self._around(index)
        if found is None:
            return
        edges, around, short = found
        tips, sides = [], []
        for number, edge in enumerate(edges):
            tips.append(self._opposite(face, edge))
            one, other = (self._touched(around[(number + k) % 3], tips[-1])
                          for k in (1, 2))
            if not one.face.isSame(other.face) or one.sign != other.sign:
                return      # inner and outer edges meet
            sides.append(one)
        round_ = isinstance(face.Surface, Part.Sphere)
        size = face.Surface.Radius if round_ else self.ball
        found = resting(sides, size, [_v(p) for p in tips])
        if found is None:
            return
        centre, places = found
        if np.linalg.norm(places - [_v(p) for p in tips], axis=1).max() > \
                _NEAR * self.ball:
            return
        normals, changed = _unit_rows(places - centre), not round_
        for number, (edge, i) in enumerate(zip(edges, around)):
            strip = self.strips[i]
            at_end = self._ends_at(strip, edge)
            a, b = normals[[k for k in range(3) if k != number]]
            changed |= strip.rest(at_end, centre, _unit(np.cross(a, b)))
            strip.slanted[next(k for k, e in enumerate(strip.ends)
                               if e.isSame(edge))] = False
        if changed:
            self.balls[index] = centre, size, places
            self.gone += short
            places = [App.Vector(*place) for place in places]
            self.tips += [(v.Point, min(places, key=v.Point.distanceToPoint))
                          for v in face.Vertexes]

    def _opposite(self, face, edge):
        """The corner of a three-sided face that is not on edge."""
        return max(face.Vertexes, key=lambda v: min(
            v.Point.distanceToPoint(w.Point) for w in edge.Vertexes)).Point

    def _touched(self, strip, tip):
        """The side of a strip on whose face a point is."""
        return min(self.strips[strip].sides, key=lambda x: x.face.distToShape(
            Part.Vertex(tip))[0])

    @staticmethod
    def _ends_at(strip, edge):
        """Whether edge is at the end of strip, not at its start."""
        along = strip.place(edge.valueAt(
            sum(edge.ParameterRange) / 2))[1 - strip.across]
        low, high = strip.reach
        return bool(abs(along - low) >= abs(along - high))

    def _corner(self, index):
        """The patch between three strips."""
        face, found = self.faces[index], self._around(index)
        if found is None or index not in self.balls and (
                found[2] or not isinstance(face.Surface, Part.Sphere)):
            raise GenSurfError(
                "fillet-corner", ("curvature-continuous sides are" if
                                  self.eased else "conics are") + " possible "
                "where up to three of these edges meet, all of them outer "
                "or all of them inner, with the same size there",
                ("Edges",))
        edges, around, _short = found
        centre, size, places = self.balls.get(index) or (
            _v(face.Surface.Center), face.Surface.Radius, None)
        tips, seen, bends = [], [], []
        for number, edge in enumerate(edges):
            tip = self._opposite(face, edge) if places is None \
                else App.Vector(*places[number])
            tips.append(_unit(_v(tip) - centre))
            seen.append(_Seen(
                self.skins[around[number]], centre,
                not self._ends_at(self.strips[around[number]], edge)))
            side = self._touched(around[(number + 1) % 3], tip)
            u, v = side.surface.parameter(tip)
            bends.append(lambda way, side=side, u=u, v=v, n=-tips[-1]:
                         side.bend(u, v, way, n))
        if np.linalg.det(np.array(tips)) < 0:
            tips[1:], seen[1:], bends[1:] = (
                x[:0:-1] for x in (tips, seen, bends))
        new = Corner(centre, size, np.array(tips), seen,
                     bends if self.eased else None).surface().toShape()
        middle = new.valueAt(0.5, 0.6)
        if new.normalAt(0.5, 0.6).dot(face.normalAt(
                *face.Surface.parameter(middle))) < 0:
            new.reverse()
        return new


class ConicFillet(SmoothFillet):
    """A fillet whose sections are conics. Its contact lines are those of a
    ball of radius ball; filleted and radius_at as above."""
    eased = False
    stations = 129      # it has a sharp bend where a conic is full
    apart = 2e-3

    def __init__(self, shape, edges, ball, parameter, filleted=None,
                 radius_at=None):
        if not 0.05 <= parameter <= 0.95:
            raise GenSurfError(
                "fillet-conic", "the conic parameter has to be between "
                "0.05 and 0.95", ("ConicParameter",))
        self.parameter = parameter
        super().__init__(shape, edges, ball, ball, filleted, radius_at)

    def _skin(self, strip):
        return ConicSkin(strip, self.parameter)

    def _unfit(self):
        if self.corners:
            return GenSurfError(
                "fillet-conic", "the new faces do not fit together where "
                "three of these edges meet: a conic parameter closer to 0.5 "
                "makes it easier", ("ConicParameter",))
        return GenSurfError("fillet-failed", "the new faces do not fit "
                            "together: try a smaller radius", ("Radius",))

    def _corner(self, index):
        if not _TAME[0] <= self.parameter <= _TAME[1]:
            raise GenSurfError(
                "fillet-conic", Words(
                    "where three of these edges meet, the conic parameter "
                    "has to be between {:g} and {:g}",
                    _TAME[0], _TAME[1]),
                ("ConicParameter",))
        return super()._corner(index)

    def _measure(self, faces):
        """The largest angle (degrees) along the sides of the new faces."""
        super()._measure(faces)
        for index in self.corners:
            surface = faces[index].Surface
            own = Slopes(surface)
            for edge, strip in zip(*self._around(index)[:2]):
                skin = self.skins[strip]
                end = skin.high if self._ends_at(
                    self.strips[strip], edge) else skin.low
                u, w = np.linspace(0.04, 0.96, 13), np.full(13, end)
                normals = np.cross(skin.points(u, w, 1, 0),
                                   skin.points(u, w, 0, 1))
                for place, normal in zip(skin.points(u, w), normals):
                    slopes = own.first(*surface.parameter(
                        App.Vector(*place)))
                    self.angle = max(self.angle, _between(normal, np.cross(
                        *(_v(d) for d in slopes))))
