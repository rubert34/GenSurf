"""A ball that rolls along an edge of a shape, and on other edges where
it has to (``rolling``).

Beside the edge are two walls. A wall that is narrower than the fillet ends
before the ball touches it. Then the ball can rest on the edge where it ends
instead: it still touches the other wall, and passes through that edge.

  * _Ground: a face beside it, and how its surface goes on past its end.
  * Rim: such an edge, as one more side of its wall.
  * Beside: the two walls of a run of edges, with the rims they have.
  * first_ball: one between them, to start from.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError
from .cutting import inward
from .fillet_radii import smooth_run
from .known import Known
from .rolling import Ball, Touch, Wall, _Side, cross, unit
from .skin import array

_SMOOTH = math.cos(math.radians(0.5))   # faces that run on into each other
_FLAT = math.sin(math.radians(1.0))
_BEYOND = 1e-7
_FADE = 0.6     # of the radius of a curve: how long it still bends


class _Ground(_Side):
    """A face of which the surface goes straight on where it has ended. As
    a polynomial, it might turn round there."""

    def _past(self, at):
        at = self.inside(at)
        end = np.where(self.round, at, np.clip(at, *self.bounds.T))
        return end, at - end

    def frame(self, at):
        end, (u, v) = self._past(at)
        place, du, dv = super().frame(end)
        if u or v:
            uv = super().seconds(end)[1]
            place = place + u * du + v * dv + u * v * uv
            du, dv = du + v * uv, dv + u * uv
        return place, du, dv

    def seconds(self, at):
        end, (u, v) = self._past(at)
        uu, uv, vv = super().seconds(end)
        return [uu * (u == 0), uv, vv * (v == 0)]


class Rim:
    """An edge of a wall, as a side of it. The ball touches the curve, for
    as long as its centre is beyond the face that ends there.

    Where it touches is (parameter on the curve, how far the centre is
    beyond: the cosine between that direction and the one to the centre)."""

    def __init__(self, edge, face):
        self.face = edge    # what distances are measured to
        self.ground, self.curve = face, edge.Curve
        self.low, self.high = edge.ParameterRange
        self.range = np.array(((self.low, self.high), (-1.0, 1.0)))
        self.closed = edge.isClosed() and len(edge.Vertexes) == 1
        self._on_ground = face.curveOnSurface(edge)
        normal, into = inward(face, edge)
        middle = (self.low + self.high) / 2.0
        self.sign = -1.0 if normal.cross(App.Vector(
            *self._rates(middle)[1])).dot(into) > 0 else 1.0

    def _within(self, t):
        return self.low + (t - self.low) % (self.high - self.low) \
            if self.closed else t

    def _rates(self, t):
        """(place, first, second derivative). Past an end the bend fades
        out, and then it goes straight on."""
        t = float(self._within(t))
        end = min(max(t, self.low), self.high)
        place, way, bend = (array(d) for d in self.curve.getD2(end))
        if t == end:
            return place, way, bend
        far, size = t - end, np.linalg.norm(bend)
        fade = math.copysign(min(0.5 * (self.high - self.low), _FADE
                                 * np.linalg.norm(way) / size
                                 if size else np.inf), far)
        on = far if abs(far) < abs(fade) else fade
        there = way + bend * (on - on * on / (2.0 * fade))
        return place + way * on + bend * (
            on * on / 2.0 - on ** 3 / (6.0 * fade)) + there * (far - on), \
            there, bend * (1.0 - on / fade)

    def normal(self, at):
        """That of the face that ends here."""
        t = min(max(float(self._within(at[0])), self.low), self.high)
        if self._on_ground is None:
            spot = self.ground.Surface.parameter(self.curve.value(t))
        else:
            spot = self._on_ground[0].value(t)
            spot = spot.x, spot.y
        return array(self.ground.normalAt(*spot))

    def _found(self, t, goal, plane=None):
        """plane: the normal of the one that the circle lies in"""
        place, way, _bend = self._rates(t)
        off = goal - place
        size = np.linalg.norm(off)
        if size < 1e-300:
            return None
        normal = self.normal((t,))
        beyond = self.sign * unit(cross(normal, way))
        if plane is not None:   # the way the face goes on in there
            there = unit(cross(normal, plane))
            beyond = there * math.copysign(1.0, there @ beyond)
        return np.array((t, off @ beyond / size))

    def foot(self, at, goal):
        t = float(at[0])
        for _ in range(30):
            place, way, bend = self._rates(t)
            off = place - goal
            rate, plain = way @ way + off @ bend, way @ way
            step = off @ way / (rate if rate > 0.1 * plain else plain)
            t -= step
            if abs(step) <= 1e-13 * (self.high - self.low):
                break
        return self._found(t, goal) if np.isfinite(t) else None

    def foot_within(self, at, goal, plane):
        t = float(at[0])
        for _ in range(30):
            place, way, _bend = self._rates(t)
            rate = way @ plane
            if abs(rate) < 1e-9 * np.linalg.norm(way):
                return None
            step = np.clip((place - goal) @ plane / rate,
                           *(0.3 * (self.high - self.low) * x
                             for x in (-1.0, 1.0)))
            t -= step
            if abs(step) <= 1e-13 * (self.high - self.low):
                break
        return self._found(t, goal, plane) if np.isfinite(t) else None

    def near(self, spot):
        """The parameters of a point of it, about."""
        at = np.linspace(self.low, self.high, 65)
        places = np.array([array(self.curve.value(t)) for t in at])
        return np.array((at[np.argmin(np.linalg.norm(
            places - array(spot), axis=1))], 0.0))

    def frame(self, at):
        place, way, _bend = self._rates(at[0])
        return place, way, way

    def has(self, at):
        small = 1e-9 * (self.high - self.low)
        return at[1] > -_BEYOND and (
            self.closed or self.low - small <= at[0] <= self.high + small)


def smooth_edge(edge, one, other):
    """Do two faces run on into each other across an edge?"""
    first, last = edge.ParameterRange
    for share in (0.1, 0.5, 0.9):
        t = first + share * (last - first)
        normals = []
        for face in (one, other):
            found = face.curveOnSurface(edge)
            if found is None:
                spot = face.Surface.parameter(edge.valueAt(t))
            else:
                spot = found[0].value(t)
                spot = spot.x, spot.y
            normals.append(face.normalAt(*spot))
        if normals[0].dot(normals[1]) < _SMOOTH:
            return False
    return True


class Beside:
    """The faces on both sides of a run of edges, as walls. A wall goes on
    over smooth edges, up to the rims: untouched edges, and those that run
    on smoothly from them."""

    def __init__(self, shape, chain, untouched=()):
        self.shape, self.chain = shape, chain
        self.faces = shape.Faces
        self._owners = {}
        for number, face in enumerate(self.faces):
            for edge in face.Edges:
                if not edge.Degenerated:
                    self._owners.setdefault(edge.hashCode(), []).append(
                        (edge, number))
        self.own = Known(edge for edge, _along in chain.edges)
        self.convex = None
        first = [[], []]
        for edge, along in chain.edges:
            for side, number in enumerate(self._sides(edge, along)):
                if number not in first[side]:
                    first[side].append(number)
        untouched = Known(untouched)
        self.numbers = self._spread(first, untouched)
        self.rims, self.walls = [], []
        for side, numbers in enumerate(self.numbers):
            border = [e for e in self.border(side) if e not in self.own]
            picked = [e for e in border if e in untouched]
            rims = [e for e in smooth_run(picked, border)
                    if e not in self.own] if picked else []
            self.rims.append(rims)
            wall = Wall(Part.makeCompound([self.faces[i] for i in numbers]))
            wall.sides = [_Ground(side.face) for side in wall.sides] + [
                Rim(edge, next(self.faces[i] for i in self.owners(edge)
                               if i in numbers)) for edge in rims]
            self.walls.append(wall)

    def owners(self, edge):
        """Numbers of the faces that have an edge."""
        out = []
        for other, number in self._owners.get(edge.hashCode(), ()):
            if number not in out and other.isSame(edge):
                out.append(number)
        return out

    def number_of(self, edge):
        """How an edge is called in the shape."""
        return next((f"Edge{i + 1}" for i, e in enumerate(self.shape.Edges)
                     if e.isSame(edge)), "an edge")

    def _sides(self, edge, along):
        """The numbers of the faces left and right of an edge."""
        numbers = self.owners(edge)
        found = [inward(self.faces[i], edge) for i in numbers]
        if len(numbers) != 2 or None in found:
            raise GenSurfError(
                "fillet-two-faces", "a fillet needs an edge between two "
                "faces", ("Edges",))
        middle = sum(edge.ParameterRange) / 2.0
        way = edge.tangentAt(middle) * (1 if along else -1)
        left = [normal.cross(way).dot(into) > 0 for normal, into in found]
        if left[0] == left[1]:
            raise GenSurfError(
                "fillet-facing", "the two faces at the edge do not face "
                "the same way: join them first", ("Edges",))
        (one, into), (other, _into) = found
        across = into.dot(other)
        if abs(across) < _FLAT and one.dot(other) > 0:
            raise GenSurfError(
                "fillet-smooth-edge", "the faces run on smoothly across "
                "this edge: there is nothing to round", ("Edges",))
        convex = across < 0
        if self.convex not in (None, convex):
            raise GenSurfError(
                "fillet-in-and-out", "the edge is an outer one in some "
                "places and an inner one in others: round these one after "
                "the other", ("Edges",))
        self.convex = convex
        return numbers if left[0] else numbers[::-1]

    def border(self, side):
        """The edges where a wall ends."""
        numbers, known, out = self.numbers[side], Known(), []
        for i in numbers:
            for edge in self.faces[i].Edges:
                if edge.Degenerated or edge in known or \
                        edge.isSeam(self.faces[i]):
                    continue
                known.add(edge)
                if sum(k in numbers for k in self.owners(edge)) == 1:
                    out.append(edge)
        return out

    def _spread(self, first, stops):
        """The faces that run on smoothly from these."""
        out = []
        for side in (0, 1):
            numbers, other = list(first[side]), first[1 - side]
            for i in numbers:   # grows
                for edge in self.faces[i].Edges:
                    if edge.Degenerated or edge in stops or \
                            edge in self.own:
                        continue
                    for k in self.owners(edge):
                        if k not in numbers and k not in other and \
                                smooth_edge(edge, self.faces[i],
                                            self.faces[k]):
                            numbers.append(k)
            out.append(numbers)
        both = set(out[0]) & set(out[1])    # all the way round
        return [[i for i in numbers if i in first[side] or i not in both]
                for side, numbers in enumerate(out)]


def _touch(wall, number, at, centre):
    """Where a ball with this centre touches, near some parameters."""
    foot = wall.sides[number].foot(at, centre)
    at = at if foot is None else foot
    place = wall.sides[number].frame(at)[0]
    way = centre - place
    size = np.linalg.norm(way)
    return Touch(number, at, place, way / size, size)


def _between(beside, share):
    """(place, direction of the edge, unit normals of the two faces there,
    their numbers in the walls) at a share of its length"""
    edge, t = beside.chain.parameter(share)
    place, way = edge.valueAt(t), array(edge.tangentAt(t))
    normals, numbers = [], []
    for side, wall in enumerate(beside.walls):
        number = next(k for k, i in enumerate(beside.numbers[side])
                      if i in beside.owners(edge))
        face = wall.sides[number].face
        found = face.curveOnSurface(edge)
        spot = found[0].value(t) if found else None
        spot = np.array((spot.x, spot.y)) if found else np.array(
            face.Surface.parameter(place))
        normals.append(array(face.normalAt(*spot)))
        numbers.append((number, spot))
    return array(place), way, normals, numbers


def first_ball(rolling, beside, share, name, size, guide=None):
    """The ball (or circle across a guide) between the walls next to the
    edge at a share of its length. name: of the size, radius or width.
    (ball, None), or (None, where it leaves a wall, or None where there is
    no ball)."""
    place, way, normals, spots = _between(beside, share)
    inner = -1.0 if beside.convex else 1.0
    level = normals[0] @ normals[1]
    middle = inner * (normals[0] + normals[1]) / (1.0 + level)
    turn = 1.0 if name == "radius" else math.sqrt(2.0 * (1.0 - level))
    origin, plane, where = place, unit(way), None
    if guide is not None:
        where = guide.nearest(place)[1]
        origin, plane = guide(where)
    lost = None
    for part in (1.0, 0.3, 0.05):   # a small one always fits; let it grow
        radius = part * size / turn
        centre = place + radius * middle
        ball = Ball(centre, radius, [
            _touch(wall, *spot, centre)
            for wall, spot in zip(beside.walls, spots)], plane)
        ball, lost = grown(rolling, ball, origin, plane, name, size *
                           np.geomspace(part, 1.0, 1 if part == 1.0 else 8))
        if ball is not None:
            ball.share = where
            return ball, None
    return None, lost


def grown(rolling, ball, origin, plane, name, sizes):
    """A ball in the same plane of one size after the other, resting on a
    rim where a wall ends: (ball, None) or (None, where it is off)."""
    for size in sizes:
        given = {name: size}
        ball = rolling.settle(ball, origin, plane, **given)
        if ball is None:
            return None, None
        ball, lost = _rested(rolling, ball, origin, plane, given)
        if ball is None:
            return None, lost
    return ball, None


def _rested(rolling, ball, origin, plane, given):
    """The same ball if its feet are on the walls, or else one that rests on
    their rims. (ball, None) or (None, where it is off)."""
    options = []
    for wall, touch in zip(rolling.walls, ball.touches):
        if wall.sides[touch.number].has(touch.at):
            options.append([touch])
            continue
        near = Part.Vertex(App.Vector(*touch.place))
        here = []
        for number, side in enumerate(wall.sides):
            far, places, _notes = side.face.distToShape(near)
            here.append((far, number, _touch(
                wall, number, side.near(places[0][0]), ball.centre)))
        options.append([touch for _far, _n, touch in sorted(
            here, key=lambda found: found[:2])])
    best = None
    for one in options[0]:
        for other in options[1]:
            new = rolling.settle(
                Ball(ball.centre, ball.radius, [one, other], plane),
                origin, plane, **given)
            if new is None or not all(rolling.on(new)):
                continue
            far = np.linalg.norm(new.centre - ball.centre)
            if best is None or far < best[0]:
                best = far, new
    if best is not None:
        return best[1], None
    return None, next(t.place for wall, t in zip(rolling.walls, ball.touches)
                      if not wall.sides[t.number].has(t.at))
