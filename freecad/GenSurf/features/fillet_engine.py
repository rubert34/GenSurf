"""Fillets whose sides continue the curvature of the faces.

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

from .base import GenSurfError, KERNEL_ERRORS
from .continuation import Slopes
from .fillet_corner import Corner, _Seen
from .fillet_section import Sections
from .smooth import Cyclic, Cubic, Through, basis

DEGREE = 5           # across the strip
_CLOSE = 1e-5        # of the ball: fit between the sections
_MOST = 129          # sections of a strip
_SAME = 1e-7
_APART = 1e-3        # of the ball: edges that are joined, at the most


def _v(vector):
    return np.array((vector.x, vector.y, vector.z))


def _unit(vector):
    return vector / np.linalg.norm(vector)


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
        low, high = self.ranges[1 - self.across]
        name = "VU"[self.across]
        self.closed = getattr(self.surface, f"is{name}Periodic")() and abs(
            high - low - getattr(self.surface, f"{name}Period")()) < _SAME
        self._sides(neighbours)
        self.reach = self._reach(mitred)

    # -- the round fillet ------------------------------------------------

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
        a, b, near, normal = self._circle(along)
        x = np.array([*self.sides[0].surface.parameter(App.Vector(*a)),
                      *self.sides[1].surface.parameter(App.Vector(*b))])
        within = np.stack((_unit(b - a), np.cross(normal, _unit(b - a))))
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
            if np.linalg.norm(point - old) > 0.02 * ball:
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

    _WITHIN = 5e-5      # of the radius: from the exact section
    _BEND = 0.005       # of the curvature of the arc: same

    def __init__(self, strip, wider):
        self.strip, self.wider = strip, wider
        self.low, self.high = strip.reach
        found = strip.sections(np.linspace(self.low, self.high, 9),
                               wider)[0]
        self.found = found
        for count in (1, 2, 3, 4):
            self._split(found, count)
            if self._close_enough(found):
                break
        self._along()

    # -- across ------------------------------------------------------------

    def _split(self, found, count):
        """Where one quintic ends and the next begins, in shares of the
        length; the same for all sections."""
        share = found.lengths / found.lengths.sum(axis=1)[:, None]
        self.breaks = np.concatenate(([0.0], np.cumsum(
            np.repeat(share.mean(axis=0) / count, count))))
        self.breaks[-1] = 1.0
        self.knots = np.repeat(self.breaks, [DEGREE + 1] + [3] * (
            len(self.breaks) - 2) + [DEGREE + 1])
        self.inverse = np.linalg.inv(np.concatenate([
            basis(self.knots, self.breaks, order, DEGREE)
            for order in range(3)]))

    def _flat(self, found):
        """Control points within the planes: the point, direction and
        curvature of each section at the breaks."""
        point, heading, bend = found.at(self.breaks)
        size = found.lengths.sum(axis=1)[:, None, None]
        along = np.stack((np.cos(heading), np.sin(heading)), axis=2)
        aside = np.stack((-np.sin(heading), np.cos(heading)), axis=2)
        return np.einsum("pd,sdx->spx", self.inverse, np.concatenate((
            point, size * along, size ** 2 * bend[:, :, None] * aside),
            axis=1))

    def rows(self, alongs):
        """Control points of the sections: (section, pole, xyz)"""
        found, origin, x, y = self.strip.sections(alongs, self.wider)
        flat = self._flat(found)
        return origin[:, None, :] + flat[:, :, :1] * x[:, None, :] \
            + flat[:, :, 1:] * y[:, None, :]

    def _close_enough(self, found):
        """Do the quintics follow the sections?"""
        shares = np.linspace(0.0, 1.0, 101)
        point, _heading, bend = found.at(shares)
        at, d1, d2 = (np.einsum("up,spx->sux", basis(
            self.knots, shares, order, DEGREE), self._flat(found))
            for order in range(3))
        mine = (d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]) \
            / np.linalg.norm(d1, axis=2) ** 3
        radius = found.radius[:, None]
        self.misses = (np.linalg.norm(at - point, axis=2) / radius).max(), \
            (np.abs(mine - bend) * radius).max()
        return self.misses[0] < self._WITHIN and self.misses[1] < self._BEND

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
            self.off = np.abs(fits - new).max()
            if self.off < _CLOSE * self.strip.ball or 2 * len(at) - 1 > _MOST:
                break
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
        self.along, self.poles = knots, poles.reshape(-1, rows.shape[1], 3)

    def middle(self):
        """A point of the strip, half-way in both directions."""
        return basis(self.along, [(self.low + self.high) / 2], 0,
                     1 if self.straight else 3)[0] @ np.einsum(
                         "p,wpx->wx", basis(self.knots, [0.5], 0, DEGREE)[0],
                         self.poles)

    def face(self):
        """The whole strip, its front where that of the old one is."""
        face = self._turned() or self.surface().toShape()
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
        start, middle = (self.rows([w])[0] - centre
                         for w in (low, (low + high) / 2))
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
            u.tolist(), False, DEGREE)
        return curve.toShape().revolve(
            torus.Center, torus.Axis if way[0] else -torus.Axis,
            math.degrees(high - low)).Faces[0]

    def surface(self):
        """The B-spline surface; u across, v along."""
        out = Part.BSplineSurface()
        u, mu = np.unique(self.knots, return_counts=True)
        v, mv = np.unique(self.along, return_counts=True)
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row]
             for row in self.poles.swapaxes(0, 1)],
            mu.tolist(), mv.tolist(), u.tolist(), v.tolist(), False, False,
            DEGREE, 1 if self.straight else 3)
        return out


def _inner_point(face):
    """A point inside the borders of face, near the middle."""
    u1, u2, v1, v2 = face.ParameterRange
    shares = (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9, 0.04, 0.96)
    for reach in range(1, len(shares) + 1):
        for i in range(reach):
            for a, b in ((shares[i], shares[reach - 1]),
                         (shares[reach - 1], shares[i])):
                u, v = u1 + (u2 - u1) * a, v1 + (v2 - v1) * b
                if face.isPartOfDomain(u, v):
                    return face.valueAt(u, v)
    return face.CenterOfMass


def new_faces(shape, filleted, ball):
    """Indices of the faces of filleted that are not part of shape."""
    skin = Part.makeCompound(shape.Faces)
    return [i for i, face in enumerate(filleted.Faces)
            if skin.distToShape(Part.Vertex(_inner_point(face)))[0]
            > 1e-5 * ball]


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


class SmoothFillet(RoundFillet):
    """A fillet of shape along edges: the contact lines are those of a
    ball of radius ball, the arc in the middle has this radius.

    Instead, filleted can be a round fillet whose radius varies, and is
    radius_at(centre); ball and radius are then the largest ones."""

    def __init__(self, shape, edges, ball, radius, filleted=None,
                 radius_at=None):
        if filleted is None:
            try:
                filleted = shape.makeFillet(ball, edges)
            except KERNEL_ERRORS:
                filleted = None
            if filleted is None or filleted.isNull() or \
                    not filleted.Faces or not filleted.isValid():
                raise GenSurfError(
                    "fillet-failed", "these faces have no room for a fillet "
                    f"that reaches as far as a round one of {ball:g} mm: "
                    "use a smaller radius or less lead-in",
                    ("Radius", "LeadIn"))
        super().__init__(shape, filleted, ball, radius_at)
        self.radius, self.wider = radius, ball / radius
        self.skins = {i: Skin(strip, self.wider)
                      for i, strip in self.strips.items()}
        self.mitres = []

    @property
    def radii(self):
        """(least, most) radius of the arcs"""
        every = np.concatenate([s.found.radius for s in self.skins.values()])
        return every.min(), every.max()

    @property
    def exceeded(self):
        """(asked, made) where the arc is larger than asked, if it is"""
        found = [s.found for s in self.skins.values()]
        asked = np.concatenate([f.ball for f in found]) / self.wider
        made = np.concatenate([f.radius for f in found])
        worst = int(np.argmax(made / asked))
        return (asked[worst], made[worst]) \
            if made[worst] > asked[worst] * 1.001 else None

    @property
    def arcs(self):
        """(least, most) share of the turn that the arc takes"""
        every = np.concatenate([
            s.found.lengths[:, 1] * s.found.middle / s.found.turn
            for s in self.skins.values()])
        return every.min(), every.max()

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
        pieces, swaps = {}, {}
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
        for index, pairs in swaps.items():
            pieces[index] = self._swapped(self.faces[index], pairs)
        for i in self.corners:
            pieces[i] = self._corner(i)
        faces = [pieces.get(i, f) for i, f in enumerate(self.faces)]
        self._measure(faces)
        return self._joined(faces)

    def _joined(self, faces):
        """All faces in one shell (or several), the way they were.

        Sewing leaves some of them apart. The kernel tells that two edges
        are the same one by their distance in millimetres, whatever the
        size of the faces: so they are joined at the size where the ball
        has a radius of 1. Should a patch still be joined to the wrong
        edge, which shows, another order does it."""
        small = [face.scaled(1.0 / self.ball) for face in faces]
        patches = [small[i] for i in self.corners]
        others = [f for i, f in enumerate(small) if i not in self.corners]
        for first in (small, patches + others, others + patches):
            try:
                whole = first[0].fuse(first[1:], 1e-4) if first[1:] \
                    else first[0]
                shell = Part.Shell(whole.Faces)
                if len(whole.Faces) == len(faces) and max(
                        e.Tolerance for e in shell.Edges) < _APART and \
                        self._is_whole(shell):
                    shell = shell.scaled(self.ball)
                    return Part.Solid(shell) if self.shape.Solids else shell
            except KERNEL_ERRORS:
                continue
        raise GenSurfError("fillet-failed", "the new faces do not fit "
                           "together", ("Radius", "LeadIn"))

    def _is_whole(self, shell):
        """Nothing is open that was not open before."""
        if not shell.isValid():
            return False
        return shell.isClosed() or not self.shape.Solids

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

        Both touch the same face where it starts and where it ends, so a
        plain intersection of the two is vague there; but these points are
        known."""
        for known, mitre in self.mitres:
            if known.isSame(edge):
                return mitre
        other = next(f for f in self.round.ancestorsOfType(edge, Part.Face)
                     if not f.isSame(self.faces[index]))
        skins = self.skins[self._index(other)], self.skins[index]
        surfaces = [skin.surface() for skin in skins]
        first, last = edge.ParameterRange
        ends = [_v(edge.valueAt(t)) for t in (first, last)]
        points = [ends[0]]
        for share in (1.0 - np.cos(np.linspace(0, math.pi, 33)[1:-1])) / 2:
            near = edge.valueAt(first + (last - first) * share)
            x = [v for surface in surfaces for v in surface.parameter(near)]
            fixed = x[0]
            for _round in range(30):
                miss = _v(surfaces[0].value(fixed, x[1])) - _v(
                    surfaces[1].value(x[2], x[3]))
                if np.abs(miss).max() < 1e-10 * (1.0 + self.ball):
                    break
                slopes = np.column_stack((
                    _v(surfaces[0].getDN(fixed, x[1], 0, 1)),
                    -_v(surfaces[1].getDN(x[2], x[3], 1, 0)),
                    -_v(surfaces[1].getDN(x[2], x[3], 0, 1))))
                x[1:] = x[1:] - np.linalg.lstsq(slopes, miss, rcond=None)[0]
                x[2] = min(max(x[2], 0.0), 1.0)
            else:
                raise GenSurfError(
                    "fillet-failed", "two of these fillets do not meet: "
                    "use a smaller radius or less lead-in",
                    ("Radius", "LeadIn"))
            points.append(_v(surfaces[0].value(fixed, x[1])))
        points.append(ends[1])
        curve = Part.BSplineCurve()
        curve.interpolate([App.Vector(*p) for p in points])
        self.mitres.append((edge, curve.toShape()))
        return self.mitres[-1][1]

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
        for at, pole in ((curve.StartPoint, 1),
                         (curve.EndPoint, curve.NbPoles)):
            corner = min((v.Point for v in edge.Vertexes),
                         key=at.distanceToPoint)
            curve.setPole(pole, corner)
        return curve.toShape()

    def _swapped(self, face, pairs):
        """face with some of its edges replaced."""
        wires = []
        outer = face.OuterWire
        for wire in face.Wires:
            edges, changed = [], False
            for edge in wire.Edges:
                new = next((n for old, n in pairs if old.isSame(edge)), None)
                changed = changed or new is not None
                edges.append(new or edge)
            wire_ = Part.Wire(Part.__sortEdges__(edges)) if changed else wire
            wires.insert(0 if wire.isSame(outer) else len(wires), wire_)
        if isinstance(face.Surface, Part.Plane):
            new = Part.Face(wires)
        else:
            new = Part.Face(face.Surface, wires[0])
            new.validate()
            if len(wires) > 1:
                new = new.cutHoles(wires[1:])
        point = _inner_point(new)
        if new.normalAt(*new.Surface.parameter(point)).dot(
                face.normalAt(*face.Surface.parameter(point))) < 0:
            new.reverse()
        return new

    def _corner(self, index):
        """The patch between three strips."""
        face = self.faces[index]
        edges = [e for e in face.Edges
                 if not e.Degenerated and not e.isSeam(face)]
        around = [self._index(self._neighbour(e, face)) for e in edges]
        if not isinstance(face.Surface, Part.Sphere) or len(edges) != 3 or \
                any(i not in self.strips for i in around):
            raise GenSurfError(
                "fillet-corner", "curvature-continuous sides are possible "
                "where up to three of these edges meet, all of them outer "
                "or all of them inner, with the same size there",
                ("Edges",))
        centre = _v(face.Surface.Center)
        tips, seen, bends = [], [], []
        for number, edge in enumerate(edges):
            strip, skin = self.strips[around[number]], self.skins[
                around[number]]
            tip = next(v.Point for v in face.Vertexes if min(
                v.Point.distanceToPoint(w.Point) for w in edge.Vertexes)
                > 1e-3 * self.ball)
            tips.append(_unit(_v(tip) - centre))
            middle = edge.valueAt(sum(edge.ParameterRange) / 2)
            along = strip.place(middle)[1 - strip.across]
            seen.append(_Seen(skin, centre, abs(along - skin.low)
                              < abs(along - skin.high)))
            touching = self.strips[around[(number + 1) % 3]]
            side = min(touching.sides, key=lambda x: x.face.distToShape(
                Part.Vertex(tip))[0])
            u, v = side.surface.parameter(tip)
            bends.append(lambda way, side=side, u=u, v=v, n=-tips[-1]:
                         side.bend(u, v, way, n))
        if np.linalg.det(np.array(tips)) < 0:
            tips[1:], seen[1:], bends[1:] = (
                x[:0:-1] for x in (tips, seen, bends))
        new = Corner(centre, face.Surface.Radius, np.array(tips), seen,
                     bends).surface().toShape()
        middle = new.valueAt(0.5, 0.6)
        if new.normalAt(0.5, 0.6).dot(face.normalAt(
                *face.Surface.parameter(middle))) < 0:
            new.reverse()
        return new
