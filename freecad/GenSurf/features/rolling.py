"""A ball that rolls between surfaces, whether they meet or not.

The kernel rounds edges; it has nothing for two surfaces that stay apart,
for a third one to be replaced, or for a contact line that is given. This
does those.

A ball touches a surface where its centre is one radius away from it. How
far a point is from a surface changes fastest along the normal at the foot
of the point, by as much as the point moves: so Newton's method for the
centre only needs the feet and the normals there.

  * Wall: one side, a face or several that run on smoothly.
  * Ball: a centre, a radius, and where it touches the walls.
  * Rolling: finds such balls. What is given is the radius, or the width,
    or a third wall, or a line on one wall. Across a spine the circle
    itself touches the walls, in the plane square to the spine, instead
    of the ball.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import KERNEL_ERRORS
from .continuation import Slopes
from .skin import array
from .smooth import Line

_EXACT = 1e-12       # of the size: where Newton's method stops
_NEAR = 1e-6         # of the radius: the same place
TURN = math.radians(9.0)   # from one ball to the next
OVER = 0.8          # of the radius: how far on after the walls have ended
MOST = 3000         # balls on a track


def unit(vector):
    return vector / np.linalg.norm(vector)


def cross(a, b):
    """That of numpy takes many times as long for two single vectors."""
    (a, b, c), (x, y, z) = a.tolist(), b.tolist()
    return np.array((b * z - c * y, c * x - a * z, a * y - b * x))


class _Side:
    """A face of a wall; its surface also where the face has ended."""

    def __init__(self, face):
        self.face, self.surface = face, face.Surface
        self.slopes = Slopes(self.surface)
        self.range = np.array(face.ParameterRange).reshape(2, 2)
        bounds = np.array(self.surface.bounds()).reshape(2, 2)
        self.round = np.array([
            getattr(self.surface, f"is{name}Periodic")() or
            getattr(self.surface, f"is{name}Closed")() for name in "UV"])
        self.low = np.where(self.round, self.range[:, 0], 0.0)
        self.period = np.where(self.round, np.ptp(bounds, axis=1), 1.0)
        for i, name in enumerate("UV"):
            if getattr(self.surface, f"is{name}Periodic")():
                self.period[i] = getattr(self.surface, f"{name}Period")()
        self.bounds = bounds

    def inside(self, at):
        """Parameters within one turn."""
        return np.where(self.round,
                        self.low + (at - self.low) % self.period, at)

    def has(self, at):
        """Is that on the face?"""
        return self.face.isPartOfDomain(*self.inside(at))

    def near(self, spot):
        """The parameters of a point of it."""
        return np.array(self.surface.parameter(spot))

    def frame(self, at):
        u, v = self.inside(at)
        du, dv = self.slopes.first(u, v)
        return array(self.surface.value(u, v)), array(du), array(dv)

    def seconds(self, at):
        return [array(d) for d in self.slopes.second(*self.inside(at))]

    def normal(self, at):
        """Unit normal, by the front of the face."""
        _p, du, dv = self.frame(at)
        out = unit(cross(du, dv))
        return -out if self.face.Orientation == "Reversed" else out

    def foot(self, at, goal):
        """Parameters of the point nearest to goal, looking around at."""
        size = np.ptp(self.range, axis=1)
        for _ in range(30):
            p, du, dv = self.frame(at)
            uu, uv, vv = self.seconds(at)
            off = p - goal
            miss = np.array((off @ du, off @ dv))
            slopes = np.array(((du @ du + off @ uu, du @ dv + off @ uv),
                               (du @ dv + off @ uv, dv @ dv + off @ vv)))
            plain = np.array(((du @ du, du @ dv), (du @ dv, dv @ dv)))
            try:
                step = np.linalg.solve(slopes, miss)
                if step @ plain @ step > 4 * (off @ off) or \
                        np.linalg.det(slopes) <= 0:
                    step = np.linalg.solve(plain, miss)
            except np.linalg.LinAlgError:
                return None
            at = at - step
            if (np.abs(step) <= 1e-13 * size).all():
                break
        return at if np.isfinite(at).all() else None

    def foot_within(self, at, goal, plane):
        """The same for the line in which a plane (its normal) through goal
        cuts the surface."""
        size = np.ptp(self.range, axis=1)
        for _ in range(30):
            p, du, dv = self.frame(at)
            uu, uv, vv = self.seconds(at)
            along = cross(cross(du, dv), plane)
            off = p - goal
            turns = (cross(cross(uu, dv) + cross(du, uv), plane),
                     cross(cross(uv, dv) + cross(du, vv), plane))
            miss = np.array((off @ plane, off @ along))
            slopes = np.array((
                (du @ plane, dv @ plane),
                (du @ along + off @ turns[0], dv @ along + off @ turns[1])))
            try:
                step = np.linalg.solve(slopes, miss)
            except np.linalg.LinAlgError:
                return None
            most = np.max(np.abs(step) / size)
            at = at - step * min(1.0, 0.3 / max(most, 1e-300))
            if most <= 1e-13:
                break
        return at if np.isfinite(at).all() else None


class Wall:
    """Faces that the ball touches one after the other."""

    def __init__(self, shape):
        self.sides = [_Side(face) for face in shape.Faces]
        faces = [side.face for side in self.sides]
        self.count = len(faces)
        self.whole = faces[0] if len(faces) == 1 else \
            Part.makeCompound(faces)
        self.edges = self.whole.Edges

    def nearest(self, goal):
        """(distance, number of the face, parameters) of the nearest place
        on the faces."""
        vertex = Part.Vertex(App.Vector(*goal))
        far, places, notes = self.whole.distToShape(vertex)
        number = None
        for (place, _goal), note in zip(places, notes):
            if note[0] == "Face":
                return far, note[1], np.array(note[2])
            if number is None:
                number = min(range(self.count), key=lambda i: self.sides[
                    i].face.distToShape(Part.Vertex(place))[0])
                spot = place
        return far, number, np.array(
            self.sides[number].surface.parameter(spot))

    def spots(self, count):
        """Places spread over the faces: [(number, [[(u, v) or None]])]"""
        out = []
        for number, side in enumerate(self.sides):
            rows = []
            for a in (np.arange(count) + 0.5) / count:
                row = []
                for b in (np.arange(count) + 0.5) / count:
                    at = side.range[:, 0] + np.ptp(
                        side.range, axis=1) * (a, b)
                    row.append(at if side.has(at) else None)
                rows.append(row)
            out.append((number, rows))
        return out


class Touch:
    """Where a ball touches a wall: the face, the parameters, the place,
    and the direction to the centre."""
    __slots__ = ("number", "at", "place", "way", "far")

    def __init__(self, number, at, place, way, far):
        self.number, self.at = number, at
        self.place, self.way, self.far = place, way, far


class Ball:
    """A centre, a radius and the touches: first wall, second wall, and the
    third one if there is one."""
    __slots__ = ("centre", "radius", "touches", "plane", "share")

    def __init__(self, centre, radius, touches, plane, share=None):
        self.centre, self.radius = centre, radius
        self.touches, self.plane, self.share = touches, plane, share

    @property
    def width(self):
        a, b = self.touches[:2]
        return np.linalg.norm(a.place - b.place)


class Rolling:
    """Balls between two walls, or three. ``across``: circles in planes
    square to a spine, instead of balls."""

    def __init__(self, walls, across=False):
        self.walls, self.across = walls, across
        # how far on after the walls have ended; and whether the ball stops
        # where each of them does, and that distance counts from there
        self.over, self.past = OVER, False

    # -- one ball ---------------------------------------------------------

    def _touch(self, i, number, at, centre, plane):
        side = self.walls[i].sides[number]
        at = side.foot_within(at, centre, plane) if self.across else \
            side.foot(at, centre)
        if at is None:
            return None
        place = side.frame(at)[0]
        way = centre - place
        far = np.linalg.norm(way)
        if far < 1e-300:
            return None
        return Touch(number, at, place, way / far, far)

    def settle(self, guess, origin, plane, radius=None, width=None):
        """The ball with its centre in a plane (a point of it, its unit
        normal), starting from a guess. Given is the radius, or the width,
        or neither: then it touches three walls. None if there is none."""
        if width is None:
            return self._settle(guess, origin, plane, radius)
        ball, tried = guess, []
        size = guess.radius * width / max(guess.width, 1e-3 * width)
        for _ in range(20):
            ball = self._settle(ball, origin, plane, size)
            if ball is None:
                return None
            off = ball.width / width - 1.0
            if abs(off) < 1e-11:
                return ball
            tried.append((size, off))
            size /= 1.0 + off
            if len(tried) > 1:
                (a, x), (b, y) = tried[-2:]
                if x != y:
                    better = b - y * (b - a) / (y - x)
                    if 0.5 * b < better < 2.0 * b:
                        size = better
        return None

    def _settle(self, guess, origin, plane, radius):
        centre = guess.centre.copy()
        size = guess.radius if radius is None else radius
        spots = [(t.number, t.at) for t in guess.touches]
        with np.errstate(all="ignore"):
            for _ in range(40):
                touches = [self._touch(i, n, at, centre, plane)
                           for i, (n, at) in enumerate(spots)]
                if None in touches:
                    return None
                spots = [(t.number, t.at) for t in touches]
                if radius is None:
                    rows = [[*t.way, -1.0] for t in touches] + [[*plane, 0.0]]
                else:
                    rows = [t.way for t in touches] + [plane]
                miss = [size - t.far for t in touches] + [
                    (origin - centre) @ plane]
                try:
                    step = np.linalg.solve(np.array(rows), np.array(miss))
                except np.linalg.LinAlgError:
                    return None
                much = np.abs(step).max()
                if not np.isfinite(much):
                    return None
                step *= min(1.0, 0.5 * size / max(much, 1e-300))
                centre = centre + step[:3]
                if radius is None:
                    size = size + step[3]
                    if size <= 0:
                        return None
                if much < _EXACT * (1.0 + size):
                    return Ball(centre, size, touches, plane)
        return None

    def heading(self, ball):
        """Which way the centre goes from here."""
        ways = [t.way for t in ball.touches]
        if len(ways) == 3:
            out = cross(ways[0] - ways[2], ways[1] - ways[2])
        else:
            out = cross(ways[0], ways[1])
        size = np.linalg.norm(out)
        return None if size < 1e-9 else out / size

    # -- the first one ----------------------------------------------------

    def seeds(self, radius=None, width=None, count=12):
        """Balls to start from, on every side of the walls where there are
        any. Their feet are on the faces, and nothing is in their way."""
        if len(self.walls) == 3:
            found = self._between_three(count)
        else:
            found = self._between_two(radius or 0.75 * width, count)
        out = []
        for guess in found:
            plane = self.heading(guess)
            if plane is None:
                continue
            ball = self.settle(guess, guess.centre, plane, radius, width)
            if ball is not None and all(self.carried_on(ball)) and \
                    self.fits(ball):
                out.append(ball)
        return out

    def _guess(self, centre, radius, firsts):
        """firsts: {wall: (number, parameters)} as far as known"""
        touches = []
        for i, wall in enumerate(self.walls):
            number, at = firsts.get(i) or wall.nearest(centre)[1:]
            place = wall.sides[number].frame(at)[0]
            way = centre - place
            far = np.linalg.norm(way)
            if far < 1e-12:
                return None
            touches.append(Touch(number, at, place, way / far, far))
        return Ball(centre, radius, touches, None)

    def _likely(self, wall, count, value):
        """Places of a wall, (number, parameters, side), near which value()
        of these may be zero: where it changes its sign, and then where it
        is smaller than what it can change within a few steps."""
        near = []
        for number, rows in self.walls[wall].spots(count):
            side = self.walls[wall].sides[number]
            for sign in (1.0, -1.0):
                table = [[None if at is None else value(number, at, sign)
                          for at in row] for row in rows]
                for i in range(count):
                    for j in range(count):
                        a = table[i][j]
                        if a is None or not np.isfinite(a):
                            continue
                        at, step, crossed = rows[i][j], 0.0, False
                        for k, m in ((i + 1, j), (i, j + 1)):
                            b = table[k][m] if k < count and m < count \
                                else None
                            if b is None or not np.isfinite(b):
                                continue
                            other = rows[k][m]
                            step = max(step, np.linalg.norm(
                                side.frame(at)[0] - side.frame(other)[0]))
                            if a * b <= 0:
                                crossed = True
                                share = a / (a - b) if a != b else 0.5
                                yield number, at * (1 - share) + \
                                    other * share, sign
                        if not crossed and abs(a) < 2.0 * step:
                            near.append((abs(a) / step, number, at, sign))
        for _much, number, at, sign in sorted(near, key=lambda n: n[0])[:80]:
            yield number, at, sign

    def _between_two(self, radius, count):
        first, second = self.walls

        def off(number, at, sign):
            side = first.sides[number]
            try:
                return second.nearest(side.frame(at)[0] + sign * radius *
                                      side.normal(at))[0] - radius
            except KERNEL_ERRORS:
                return None
        for number, at, sign in self._likely(0, count, off):
            side = first.sides[number]
            guess = self._guess(side.frame(at)[0] + sign * radius *
                                side.normal(at), radius, {0: (number, at)})
            if guess is not None:
                yield guess

    def reach(self, wall, place, way):
        """The radius of the ball that touches something at a place, with
        its centre in the direction way from there, and the wall."""
        target = self.walls[wall]
        size = target.nearest(place)[0]
        if size < 1e-12:
            return None
        far = 1e4 * size
        for _ in range(60):
            distance, number, at = target.nearest(place + size * way)
            side = target.sides[number]
            there = side.frame(at)[0]
            # the ball through that point
            off = there - place
            ahead = off @ way
            if ahead <= 1e-12 * size:
                return None
            new = (off @ off) / (2.0 * ahead)
            if new > far:
                return None
            if abs(new - size) < 1e-9 * size:
                return new, number, at
            size = new
        return (size, number, at) if abs(distance - size) < 1e-3 * size \
            else None

    def _between_three(self, count):
        third = self.walls[2]

        def both(number, at, sign):
            side = third.sides[number]
            place, way = side.frame(at)[0], sign * side.normal(at)
            return [self.reach(i, place, way) for i in (0, 1)]

        def off(number, at, sign):
            try:
                a, b = both(number, at, sign)
            except KERNEL_ERRORS:
                return None
            return None if a is None or b is None else a[0] - b[0]
        for number, at, sign in self._likely(2, count, off):
            found = both(number, at, sign)
            if None in found:
                continue
            side = third.sides[number]
            radius = (found[0][0] + found[1][0]) / 2
            guess = self._guess(
                side.frame(at)[0] + sign * radius * side.normal(at), radius,
                {0: found[0][1:], 1: found[1][1:], 2: (number, at)})
            if guess is not None:
                yield guess

    # -- is it right? -----------------------------------------------------

    def on(self, ball):
        """For each wall, whether the ball touches it within its borders."""
        return [self.walls[i].sides[t.number].has(t.at)
                for i, t in enumerate(ball.touches)]

    def carried_on(self, ball):
        """Which walls the ball touches within their borders. Where it has
        gone from one face to the next, that is where it touches now."""
        on = self.on(ball)
        for i, still in enumerate(on):
            if still:
                continue
            wall, touch = self.walls[i], ball.touches[i]
            number, at = self._next_face(wall, touch, ball)
            if number is None:
                continue
            place = wall.sides[number].frame(at)[0]
            way = ball.centre - place
            size = np.linalg.norm(way)
            ball.touches[i] = Touch(number, at, place, way / size, size)
            on[i] = True
        return on

    def _next_face(self, wall, touch, ball):
        """(number, parameters) of another face that the ball touches at
        the same place."""
        spot = App.Vector(*touch.place)
        vertex = Part.Vertex(spot)
        near = sorted((side.face.distToShape(vertex)[0], number)
                      for number, side in enumerate(wall.sides)
                      if number != touch.number)
        for far, number in near:
            if far > 1e-3 * ball.radius:
                break
            side = wall.sides[number]
            at = side.near(spot)
            at = side.foot_within(at, ball.centre, ball.plane) \
                if self.across else side.foot(at, ball.centre)
            if at is None:
                continue
            place = side.frame(at)[0]
            if abs(np.linalg.norm(ball.centre - place) - ball.radius) \
                    < 1e-4 * ball.radius and (side.has(at) or (
                        side.face.distToShape(Part.Vertex(App.Vector(
                            *place)))[0] < 1e-6 * ball.radius)):
                return number, at
        return None, None

    def fits(self, ball, walls=None):
        """Is nothing of the walls inside the ball?"""
        if self.across:   # a circle: the walls may bulge beside it
            return True
        return all(self.walls[i].nearest(ball.centre)[0]
                   > ball.radius * (1.0 - 1e-5)
                   for i in (walls or range(len(self.walls))))

    def clear(self, a, b, turn):
        """Is nothing in the way between two balls that follow each other?
        turn: the angle by which the way turns from one to the other."""
        step = np.linalg.norm(b.centre - a.centre)
        size = min(a.radius, b.radius)
        if self.across or step < 0.3 * size:
            return True
        way = Part.makeLine(App.Vector(*a.centre), App.Vector(*b.centre))
        room = size * 0.98 - step * turn / 6.0
        return all(wall.whole.distToShape(way)[0] > room
                   for wall in self.walls)

    def possible(self, sides, width=False, count=14):
        """(least, most) radius, or width, of balls that touch both walls
        on these sides of them; None if there are none."""
        first = self.walls[0]
        found = []
        for number, rows in first.spots(count):
            step = np.ptp(first.sides[number].range, axis=1) / count
            for at in (at for row in rows for at in row if at is not None):
                size = self._size_there(number, at, sides, width)
                if size is not None:
                    found.append((size, number, at, step))
        if not found:
            return None
        out = []
        for sign in (1.0, -1.0):
            size, number, at, step = min(found, key=lambda f: sign * f[0])
            while (step > 1e-3 * np.ptp(
                    first.sides[number].range, axis=1)).any():
                near = [(size, at)]
                for way in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    there = at + step * way
                    if first.sides[number].has(there):
                        new = self._size_there(number, there, sides, width)
                        if new is not None:
                            near.append((new, there))
                best = min(near, key=lambda n: sign * n[0])
                if best[0] == size:
                    step = step / 2.0
                size, at = best
            out.append(size)
        if first.whole.distToShape(self.walls[1].whole)[0] < 1e-6:
            out[0] = 0.0
        return tuple(out)

    def _size_there(self, number, at, sides, width):
        first, second = self.walls[:2]
        side = first.sides[number]
        place = side.frame(at)[0]
        way = sides[0] * side.normal(at)
        there = self.reach(1, place, way)
        if there is None:
            return None
        radius, other, where = there
        face = second.sides[other]
        foot = face.frame(where)[0]
        centre = place + radius * way
        if sides[1] * ((centre - foot) @ face.normal(where)) < \
                0.9999 * radius or first.nearest(centre)[0] < \
                0.9999 * radius:
            return None
        return np.linalg.norm(foot - place) if width else radius

    def sides(self, ball):
        """1 or -1 for each wall: whether the centre is at its front."""
        return tuple(
            1 if self.walls[i].sides[t.number].normal(t.at) @ t.way > 0
            else -1 for i, t in enumerate(ball.touches))


def _settled(balls):
    """Without the last few before there is no ball any more: they change
    too fast to build on."""
    last, enough = balls[-1].centre, 0.05 * balls[-1].radius
    count = len(balls)
    while count > 2 and np.linalg.norm(
            balls[count - 2].centre - last) < enough:
        count -= 1
    return balls[:count - 1] if 2 < count < len(balls) else balls


class Track:
    """The balls from a first one on, both ways, until they have left the
    walls or are back at the start."""

    joints = ()     # places where nothing is smooth anyway
    sizes = None    # the radius, or width, at a place, if it changes

    def __init__(self, rolling, seed, radius=None, width=None):
        self.rolling, self.given = rolling, {"radius": radius,
                                             "width": width}
        self.seed, self.closed, self.why = seed, False, [None, None]
        self.line = None    # of the centre, by places
        ahead = self._march(seed, 1.0, 1)
        behind = [] if self.closed else self._march(seed, -1.0, 0)
        self.balls = behind[:0:-1] + ahead

    def places(self):
        """A number for each ball: how far it is along the track."""
        centres = np.array([b.centre for b in self.balls])
        at = np.concatenate(([0.0], np.cumsum(np.linalg.norm(
            np.diff(centres, axis=0), axis=1))))
        self.line = Line(at[:-1], centres[:-1], at[-1]) if self.closed \
            else Line(at, centres)
        return at

    def size_at(self, s):
        """What is given at a place: the radius, the width or neither."""
        return self.given if self.sizes is None else {
            name: None if value is None else self.sizes(s)
            for name, value in self.given.items()}

    def solve(self, s, guess):
        """The ball at a place, in a plane that goes along smoothly."""
        return self.rolling.settle(guess, self.line(s), unit(
            self.line(s, 1)), **self.size_at(s))

    def on(self, ball):
        return self.rolling.on(ball)

    def _march(self, seed, sign, end):
        rolling = self.rolling
        out, ball = [seed], seed
        way = sign * rolling.heading(seed)
        step, walked = 0.3 * seed.radius, 0.0
        turned = np.zeros(3)   # how fast the way turns, per length
        before = [True] * len(seed.touches)
        alone, over = 0.0, 0.0   # how far without the third wall, and off
        while len(out) < MOST:
            new, hits = None, False
            for _ in range(24):
                ahead = ball.centre + step * way + 0.5 * step ** 2 * turned
                plane = unit(way + step * turned)
                found = rolling.settle(ball, ahead, plane, **self.given)
                if found is not None:
                    heading = rolling.heading(found)
                    moved = np.linalg.norm(found.centre - ball.centre)
                    if heading is not None:
                        heading = heading * math.copysign(
                            1.0, heading @ plane)
                        angle = math.acos(min(1.0, heading @ way))
                        turn = max(math.acos(min(1.0, max(
                            -1.0, a.way @ b.way))) for a, b in zip(
                                ball.touches, found.touches))
                        if max(angle, turn) < TURN and \
                                0.5 * step < moved < 2.0 * step and \
                                rolling.clear(ball, found, angle):
                            hits = not rolling.fits(found)
                            if not hits:
                                new = found
                                break
                step *= 0.5
                if step < 1e-4 * ball.radius:
                    break
            if new is None:
                self.why[end] = "blocked" if hits else \
                    "border" if over else "lost"
                return _settled(out) if self.why[end] == "lost" else out
            if walked > 2.0 * step and self._passes(ball, new, seed, way):
                self.closed = True  # a wall may have gone for a while
                return out + [seed]
            on = rolling.carried_on(new)
            if any(was and not still for was, still in zip(before, on)):
                edge = self._edge(ball, new, before)
                if edge is not None:   # there the next face begins
                    new, heading = edge
                    moved = np.linalg.norm(new.centre - ball.centre)
                    on = rolling.carried_on(new) if rolling.past \
                        else list(before)
                    step = max(0.3 * moved, 0.1 * step)
            if not any(on[:2]):
                if not rolling.past or not any(before[:2]):
                    over += moved
            elif len(on) > 2 and not on[2]:
                alone += moved
            if over > self.rolling.over * new.radius or \
                    alone > 2.0 * new.radius:
                self.why[end] = "border"
                return out + [new]
            if moved > 1e-6 * new.radius:
                turned = (heading - way) / moved
                out.append(new)
                walked += moved
            else:
                out[-1] = new
            ball, way, before = new, heading, on
            if max(angle, turn) < 0.4 * TURN:
                step *= 1.6
        self.why[end] = "endless"
        return out

    def between(self, a, b, share, touches=None):
        """A ball between two that follow each other."""
        step = b.centre - a.centre
        origin = a.centre + share * step
        plane = unit(step)
        guess = Ball(origin, a.radius + share * (b.radius - a.radius),
                     list(touches or a.touches), plane)
        return self.rolling.settle(guess, origin, plane, **self.given)

    def _edge(self, ball, new, before):
        """Where, on the way to new, a wall's face ends and the next one
        begins: (the ball there, its heading), or None."""
        low, high, found = 0.0, 1.0, None
        for _ in range(50):
            middle = (low + high) / 2
            there = self.between(ball, new, middle)
            if there is None:
                return None
            on = self.rolling.on(there)
            if all(still or not was for was, still in zip(before, on)):
                low = middle
            else:
                high, found = middle, there
            if high - low < 1e-9:
                break
        if found is None:
            return None
        on = self.rolling.carried_on(found)
        if not self.rolling.past and any(
                was and not still for was, still in zip(before, on)):
            return None
        heading = self.rolling.heading(found)
        if heading is None:
            return None
        return found, heading * math.copysign(
            1.0, heading @ (new.centre - ball.centre))

    def passes_by(self, seed):
        """Is that one of these balls, or one between two of them?"""
        sides = self.rolling.sides(seed)
        for a, b in zip(self.balls, self.balls[1:]):
            step = b.centre - a.centre
            length = np.linalg.norm(step)
            along = (seed.centre - a.centre) @ step / length
            if -0.1 * length < along < 1.1 * length and np.linalg.norm(
                    seed.centre - a.centre - step * (along / length)) < \
                    0.1 * length + _NEAR * seed.radius and \
                    self.rolling.sides(a) == sides:
                return True
        return False

    @staticmethod
    def _passes(ball, new, seed, way):
        """Does the way from ball to new go through seed?"""
        step = new.centre - ball.centre
        off = seed.centre - ball.centre
        length = np.linalg.norm(step)
        along = off @ step / length
        return 0.0 <= along <= length and np.linalg.norm(
            off - step * (along / length)) < 0.2 * length and \
            all(a.way @ b.way > 0.8 for a, b in zip(
                new.touches, seed.touches))
