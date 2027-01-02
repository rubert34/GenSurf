"""Ways for a ball to go that something else decides: across a spine, along
a contact line, or with a size that changes on the way.

Each place s of a guide has one ball. The guide of a spine or a contact line
is that curve; where only the size changes, it is the line along which the
centre of a ball of one size went.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from . import smooth_spline
from .base import GenSurfError, curve_wires, resolve_linksub
from .loft_sections import Section
from .rolling import (Ball, MOST, Rolling, TURN, Touch, Track,
                      _settled, unit)
from .rolling_section import middle_of
from .rolling_strip import Path
from .skin import array
from .turns import on_stretch


_BEND = math.radians(5.0)   # between straight pieces that follow a curve
_GAUSS = np.polynomial.legendre.leggauss(8)
_FEW = 3                    # so many of them are just straight pieces


def _divided(pieces):
    """Pieces of a wire, (curve, from, to), without corners inside them:
    [points] for a row of straight pieces, others as they are."""
    for curve, a, b in pieces:
        if isinstance(curve, (Part.Line, Part.LineSegment)):
            yield [array(curve.value(t)) for t in (a, b)]
        elif not isinstance(curve, Part.BSplineCurve):
            yield curve, a, b
        else:
            low, high = min(a, b), max(a, b)
            small = 1e-9 * (high - low)
            inside = [k for k, m in zip(
                curve.getKnots(), curve.getMultiplicities())
                if m >= curve.Degree and low + small < k < high - small]
            stops = sorted([low, *inside, high], reverse=a > b)
            if curve.Degree == 1:
                yield [array(curve.value(t)) for t in stops]
            else:
                yield from ((curve, *pair) for pair in zip(stops, stops[1:]))


def _smoothed(pieces, closed):
    """A curve through the ends of straight pieces that only follow one, as
    those of a section often do. Others stay as they are."""
    rows, out = [], []
    for piece in _divided(pieces):
        if isinstance(piece, tuple):
            rows.append(piece)
            continue
        points = [piece[0]] + [q for p, q in zip(piece, piece[1:])
                               if np.linalg.norm(q - p) > 1e-9]
        for p, q in zip(points, points[1:]):
            last = rows[-1] if rows and isinstance(rows[-1], list) else None
            if last and unit(last[-1] - last[-2]) @ unit(q - p) > \
                    math.cos(_BEND):
                last.append(q)
            else:
                rows.append([p, q])
    for row in rows:
        if isinstance(row, tuple):
            out.append(row)
            continue
        ways = [unit(q - p) for p, q in zip(row, row[1:])]
        if len(row) - 1 <= _FEW or min(
                a @ b for a, b in zip(ways, ways[1:])) > 1.0 - 1e-14:
            out += [(edge.Curve, *edge.ParameterRange) for edge in (
                Part.makeLine(App.Vector(*p), App.Vector(*q))
                for p, q in zip(row, row[1:]))]
            continue
        ring = bool(closed and len(rows) == 1
                    and ways[-1] @ ways[0] > math.cos(_BEND))
        places = [App.Vector(*p) for p in row]
        if ring:
            curve = smooth_spline.through(places[:-1], closed=True)
        else:
            curve = Part.BSplineCurve()
            curve.interpolate(places)
        out.append((curve, curve.FirstParameter, curve.LastParameter))
    return out


def one_wire(link, name):
    wires = curve_wires(resolve_linksub(link))
    if len(wires) != 1:
        raise GenSurfError("curve-pieces", Words(
            "this has to be one curve, or several joined ones, not {} apart",
            len(wires)),
                           (name,))
    return wires[0]


class Guide:
    """A curve, by a number that goes up evenly along each of its edges:
    from 0 to about its length. An open one goes on past its ends, by
    ``more``: its bend fades out, and then it is straight."""

    def __init__(self, wire, name, more=0.0):
        """name: of the property, for messages"""
        self.pieces, self.stops, self.joints = [], [0.0], []
        section = Section.from_wire(wire)
        self.closed = section.closed
        for curve, a, b in _smoothed(section.pieces, section.closed):
            self.pieces.append((curve, a, b))
            self.stops.append(self.stops[-1] + curve.length(
                min(a, b), max(a, b)))
        self.length = self.stops[-1]
        count = len(self.pieces)
        for i in range(count if self.closed else count - 1):
            before, after = self._ends(i)[1], self._ends((i + 1) % count)[0]
            if before @ after < math.cos(math.radians(1.0)):
                raise GenSurfError(
                    "curve-corner", "this curve has a corner; a fillet can "
                    "only follow a smooth one", (name,))
            if i + 1 < count:
                self.joints.append(self.stops[i + 1])
        self.begin, self.end = 0.0, self.length
        if not self.closed and more:
            self.begin, self.end = -more, self.length + more
        self._bends = [self._bend(0.0), self._bend(self.length)]

    def _bend(self, s):
        """(curvature, unit direction towards its centre, how far it takes
        to fade out) at an end."""
        curve, t = self.pieces[0][:2] if s == 0.0 else self.pieces[-1][::2]
        bend = curve.curvature(t) if not isinstance(
            curve, (Part.Line, Part.LineSegment)) else 0.0
        if bend * self.length < 1e-9:
            return None
        way, second = (array(d) for d in curve.getD2(t)[1:])
        way = unit(way)
        return bend, unit(second - way * (way @ second)), min(
            0.5 * self.length, 0.5 / bend)

    def _past(self, point, way, far, bend):
        """Past an end, by far; way points away from the curve."""
        if bend is None or far == 0.0:
            return point + far * way, way
        bend, aside, fade = bend
        on = min(far, fade)

        def turn(x):
            return bend * (x - x * x / (2.0 * fade))
        x = on * (_GAUSS[0] + 1.0) / 2.0
        size = on * _GAUSS[1] / 2.0
        point = point + way * (size @ np.cos(turn(x))) \
            + aside * (size @ np.sin(turn(x)))
        way = way * math.cos(turn(on)) + aside * math.sin(turn(on))
        return point + (far - on) * way, way

    def _ends(self, i):
        curve, a, b = self.pieces[i]
        return [unit(array(curve.getD1(t)[1])) * math.copysign(1.0, b - a)
                for t in (a, b)]

    def __call__(self, s):
        """(point, unit direction)"""
        if self.closed:
            s = s % self.length
        past = s - min(max(s, 0.0), self.length)
        s -= past
        i = int(np.clip(np.searchsorted(self.stops, s, "right") - 1, 0,
                        len(self.pieces) - 1))
        curve, a, b = self.pieces[i]
        low, high = self.stops[i], self.stops[i + 1]
        point, way = curve.getD1(a + (b - a) * (s - low) / (high - low))
        point, way = array(point), unit(array(way)) * math.copysign(
            1.0, b - a)
        if past:
            sign = math.copysign(1.0, past)
            point, way = self._past(point, sign * way, abs(past),
                                    self._bends[int(past > 0)])
            way = sign * way
        return point, way

    def nearest(self, place):
        """(distance, where) the curve is nearest to a place."""
        found = []
        for (curve, a, b), low, high in zip(self.pieces, self.stops,
                                            self.stops[1:]):
            edge = curve.toShape(min(a, b), max(a, b))
            far, spots, _notes = edge.distToShape(Part.Vertex(
                App.Vector(*place)))
            t = on_stretch(curve, spots[0][0], min(a, b), max(a, b))
            found.append((far, low + (high - low) * (t - a) / (b - a)))
        far, s = min(found)
        for end, stop in ((0.0, self.begin), (self.length, self.end)):
            if stop != end and abs(s - end) < 1e-9 * self.length:
                for _ in range(20):
                    point, way = self(s)
                    step = np.clip(s + (place - point) @ way, min(stop, end),
                                   max(stop, end)) - s
                    s += step
                    if abs(step) < 1e-9 * self.length:
                        break
                far = np.linalg.norm(self(s)[0] - place)
        return far, float(s)


class _Way:
    """The line of the centre of a track as a guide; straight on past its
    ends."""

    def __init__(self, track, more):
        at = track.places()
        self.line, self.closed = track.line, track.closed
        self.length, self.joints = at[-1], []
        self.begin, self.end = (0.0, self.length) if self.closed else (
            -more, self.length + more)

    def __call__(self, s):
        if self.closed:
            s = s % self.length
        past = s - min(max(s, 0.0), self.length)
        way = unit(self.line(s - past, 1))
        return self.line(s - past) + past * way, way


class Guided(Track):
    """Balls along a guide that says where each one is: one place s, one
    ball."""

    def __init__(self, rolling, seed, guide, radius=None, width=None,
                 sizes=None, joints=()):
        self.guide, self.sizes = guide, sizes
        self.joints = [*guide.joints, *joints]
        super().__init__(rolling, seed, radius, width)

    def places(self):
        return np.array([b.share for b in self.balls])

    def solve(self, s, guess):
        ball = self.rolling.settle(guess, *self.guide(s), **self.size_at(s))
        if ball is not None:
            ball.share = s
        return ball

    def _march(self, seed, sign, end):
        rolling, guide = self.rolling, self.guide
        out, ball = [seed], seed
        step, over = 0.3 * seed.radius, 0.0
        before = [True] * len(seed.touches)
        last = seed.share + sign * guide.length if guide.closed else (
            guide.end if sign > 0 else guide.begin)
        while len(out) < MOST:
            if abs(last - ball.share) < 1e-9 * guide.length:
                self.why[end] = "curve"
                break
            new, hits, crossed = None, False, False
            for _ in range(24):
                s = ball.share + sign * min(step, abs(last - ball.share))
                found = self.solve(s, ball)
                crossed = found is not None and rolling.across and \
                    self._crossed(ball, found, sign)
                if found is not None and not crossed:
                    turn = max(math.acos(min(1.0, max(
                        -1.0, a.way @ b.way))) for a, b in zip(
                            ball.touches, found.touches))
                    if turn < TURN and found.radius < 1.3 * ball.radius \
                            and ball.radius < 1.3 * found.radius and \
                            rolling.clear(ball, found, TURN):
                        hits = not rolling.fits(found)
                        if not hits:
                            new = found
                            break
                step *= 0.5
                if step < 1e-5 * guide.length:
                    break
            if new is None:
                self.why[end] = "blocked" if hits else \
                    "crossed" if crossed else "border" if over else "lost"
                if self.why[end] in ("lost", "crossed"):
                    out = _settled(out)
                break
            on = self.carried_on(new)
            if any(was and not still for was, still in zip(before, on)):
                edge = self._edge(ball, new, before)
                if edge is not None:
                    new, _way = edge
                    on = self.carried_on(new) if rolling.past \
                        else list(before)
                    step = 0.3 * step
            if not any(on[:2]):
                if not rolling.past or not any(before[:2]):
                    over += abs(new.share - ball.share)
                if over > rolling.over * new.radius:
                    self.why[end] = "border"
                    out.append(new)
                    break
            if abs(new.share - ball.share) > 1e-9 * guide.length:
                out.append(new)
            else:
                out[-1] = new
            ball, before = new, on
            if turn < 0.4 * TURN:
                step *= 1.6
        if guide.closed and self.why[end] == "curve":
            self.closed = True
        return out

    @staticmethod
    def _crossed(ball, found, sign):
        """Does a section come before the one it should come after, as it
        does where the spine bends too tightly? Near there, they crowd."""
        way = unit(ball.plane + found.plane)
        step = abs(found.share - ball.share)
        return min((b.place - a.place) @ way * sign for a, b in zip(
            ball.touches[:2], found.touches)) < 0.05 * step

    def carried_on(self, ball):
        return self.rolling.carried_on(ball)

    def _edge(self, ball, new, before):
        low, high, found = ball.share, new.share, None
        for _ in range(60):
            middle = (low + high) / 2
            there = self.solve(middle, ball)
            if there is None:
                return None
            if all(still or not was for was, still in zip(
                    before, self.on(there))):
                low = middle
            else:
                high, found = middle, there
            if abs(high - low) < 1e-10 * self.guide.length:
                break
        if found is None or not self.rolling.past and any(
                was and not still for was, still in zip(
                    before, self.carried_on(found))):
            return None
        return found, None


class Held(Guided):
    """Balls that touch one wall along a given line; their radius is what
    it takes to touch the other one. With a spine, circles square to it."""

    def __init__(self, rolling, line, wall, sign, spine=None):
        """wall: which one the line is on; sign: on which side of it the
        centre is."""
        self.guide, self.joints = line, line.joints
        self.wall, self.sign, self.spine = wall, sign, spine
        seed = self._first(rolling)
        if seed is None:
            self.balls = []
            return
        super().__init__(rolling, seed, line)

    def _first(self, rolling):
        """The ball nearest to the middle of the line that touches both."""
        self.rolling = rolling
        length = self.guide.length
        for share in sorted(np.linspace(0.02, 0.98, 41),
                            key=lambda x: abs(x - 0.5)):
            s = share * length
            touch = self._here(s, None)
            if touch is None:
                continue
            found = rolling.reach(1 - self.wall, touch.place, touch.way)
            if found is None:
                continue
            radius, number, at = found
            centre = touch.place + radius * touch.way
            touches = [touch, touch]
            touches[1 - self.wall] = Touch(number, at, *self._way(
                rolling.walls[1 - self.wall].sides[number], at, centre))
            ball = self.solve(s, Ball(centre, radius, touches, None))
            if ball is not None and all(self.carried_on(ball)) and \
                    rolling.fits(ball):
                return ball
        return None

    @staticmethod
    def _way(side, at, centre):
        place = side.frame(at)[0]
        way = centre - place
        size = np.linalg.norm(way)
        return place, way / size, size

    def _here(self, s, known):
        """The touch on the wall of the line."""
        wall, place = self.rolling.walls[self.wall], self.guide(s)[0]
        if known is None:
            _far, number, at = wall.nearest(place)
        else:
            number, at = known.number, known.at
        side = wall.sides[number]
        at = side.foot(at, place)
        if at is None:
            return None
        way = self.sign * side.normal(at)
        if self.spine is not None:
            plane = self._plane(place)
            way = way - plane * (way @ plane)
            size = np.linalg.norm(way)
            if size < 0.05:
                return None
            way = way / size
        return Touch(number, at, side.frame(at)[0], way, 0.0)

    def _plane(self, place):
        return self.spine(self.spine.nearest(place)[1])[1]

    def solve(self, s, guess):
        here = self._here(s, guess.touches[self.wall])
        if here is None:
            return None
        other = guess.touches[1 - self.wall]
        plane = None if self.spine is None else self._plane(here.place)
        radius, number, at = guess.radius, other.number, other.at
        with np.errstate(all="ignore"):
            for _ in range(60):
                there = self.rolling._touch(
                    1 - self.wall, number, at,
                    here.place + radius * here.way, plane)
                if there is None:
                    return None
                at = there.at
                rate = 1.0 - there.way @ here.way
                if rate < 1e-9:
                    return None
                step = (there.far - radius) / rate
                radius += max(step, -0.5 * radius)
                if not np.isfinite(radius) or radius > 1e7:
                    return None
                if abs(step) < 1e-12 * (1.0 + radius):
                    break
            else:
                return None
        touches = [here, here]
        touches[1 - self.wall] = there
        here.far = radius
        return Ball(here.place + radius * here.way, radius, touches, plane,
                    s)

    def on(self, ball):
        """A line on the border of its wall, or on that between two of its
        faces, is on it as well."""
        out = self.rolling.on(ball)
        if not out[self.wall]:
            out[self.wall] = self.rolling.walls[self.wall].whole.distToShape(
                Part.Vertex(App.Vector(*ball.touches[self.wall].place)))[0] \
                < 1e-7 * (1.0 + ball.radius)
        return out

    def carried_on(self, ball):
        wall, touch = self.rolling.walls[self.wall], ball.touches[self.wall]
        if not wall.sides[touch.number].has(touch.at):
            _far, number, _at = wall.nearest(touch.place)
            if number != touch.number:
                there = self._here(ball.share, None)
                there.far = ball.radius
                ball.touches[self.wall] = there
        out = self.rolling.carried_on(ball)
        out[self.wall] = self.on(ball)[self.wall]
        return out


def _wide(track):
    """Does the fillet turn by nearly half a circle somewhere?"""
    return any(middle_of(ball)[0] > math.radians(150.0)
               for ball in track.balls)


class Run:
    """A track from its start to its end, as shares from 0 to 1: of the way
    of the centre, as far as the walls go.

    Which end is the start depends on the spine, or else on where the track
    lies, not on how it was found."""

    def __init__(self, track, other_end=False):
        self.track, self.path = track, Path(track)
        self.closed = track.closed
        by_itself = type(track) is Track
        if self.closed:
            self.length = self.path.length
            self.zero = self._top() if by_itself else 0.0
            back = by_itself and self._clockwise()
        else:
            (a, b), (c, d) = (ends[:2] for ends in self.path.leaves)
            self.zero, self.length = min(a, b), max(c, d) - min(a, b)
            step = track.balls[-1].centre - track.balls[0].centre
            back = by_itself and step[np.argmax(np.abs(step))] < 0
        self.back = back != bool(other_end)

    def _top(self):
        """A closed track starts where it goes furthest along an axis."""
        at = np.linspace(self.path.start, self.path.end, 721)
        places = np.array([self.track.line(s) for s in at])
        size = np.ptp(places, axis=0)
        axis = int(np.argmax(size > 0.5 * size.max()))
        near = at[np.argmax(places[:, axis])]
        for _ in range(30):     # where it is level there
            down = self.track.line(near, 2)[axis]
            if down >= 0:
                break
            near -= np.clip(self.track.line(near, 1)[axis] / down,
                            -at[1], at[1])
        return near

    def _clockwise(self):
        centres = np.array([b.centre for b in self.track.balls])
        area = np.cross(centres[:-1], centres[1:]).sum(axis=0)
        return area[np.argmax(np.abs(area))] < 0

    def share(self, s):
        share = (s - self.zero) / self.length
        if self.closed:
            share %= 1.0
        return 1.0 - share if self.back else share

    def at(self, share):
        s = self.zero + (1.0 - share if self.back else share) * self.length
        if self.closed:
            s = self.path.start + (s - self.path.start) % self.length
        return s

    def place(self, share):
        """The middle of the arc there."""
        ball = self.path.ball(self.at(share))
        return App.Vector(*(ball.centre + ball.radius * middle_of(ball)[1]))

    def near(self, point):
        """(distance, share) of the place on the middle line nearest to a
        point."""
        shares = np.linspace(0.0, 1.0, 101)
        places = np.array([array(self.place(x)) for x in shares])
        steps = np.diff(places, axis=0)
        off = array(point) - places[:-1]
        along = np.clip(np.einsum("ij,ij->i", off, steps) / np.maximum(
            np.einsum("ij,ij->i", steps, steps), 1e-300), 0.0, 1.0)
        far = np.linalg.norm(off - along[:, None] * steps, axis=1)
        i = int(np.argmin(far))
        return far[i], float(shares[i] + along[i] * (shares[1] - shares[0]))

    def _across(self, rolling, guide, goal):
        """(rolling, seed) for balls, or circles, along a guide: one near
        the middle of the track. goal: what is given, by s. None if there
        is none."""
        track = self.track
        middle = len(track.balls) // 2
        seed, s = track.balls[middle], track.places()[middle]
        name = next((n for n, v in track.given.items() if v is not None),
                    None)
        for step in np.linspace(0.0, 1.0, 9)[1:]:
            size = {} if name is None else {
                name: track.given[name] * (1.0 - step) + step * goal(s)}
            seed = rolling.settle(seed, *guide(s), **size)
            if seed is None:
                return None
        seed.share = s
        return rolling, seed

    def squared(self):
        """The same with circles square to the way of the centre, if the
        radius changes and they turn by about half a circle: balls that grow
        touch the walls behind the centre, and an arc across two such places
        could lean over as far as it likes."""
        track = self.track
        radii = [ball.radius for ball in track.balls]
        if isinstance(track, Guided) or not _wide(track) or \
                max(radii) < min(radii) * (1 + 1e-7):
            return self
        guide = _Way(track, 3.0 * max(radii))
        circles = Rolling(track.rolling.walls, True)
        found = self._across(circles, guide, lambda _s: next(
            v for v in track.given.values() if v is not None))
        if found is None:
            return self
        new = Guided(*found, guide, **track.given)
        return self if len(new.balls) < 2 or "crossed" in new.why \
            else self._like(new)

    def _like(self, track):
        """Another track along the same way, from the same end."""
        out = Run(track)
        out.back = self.back
        if self.closed and out.closed:
            out.zero, out.length = self.zero, self.length
        return out

    def resized(self, course):
        """The same with a size that changes: course(share)."""
        track = self.track
        if isinstance(track, Guided):
            guide = track.guide
        else:
            guide = _Way(track, 3.0 * max(course.size))
        kinks = [self.at(x) for x in course.at[1:-1]] \
            if course.change == "Straight" else []

        def sizes(s):
            return float(course(min(max(self.share(s), 0.0), 1.0)))
        out = None
        for rolling in (track.rolling, Rolling(track.rolling.walls, True)):
            found = self._across(rolling, guide, sizes)
            if found is None:
                break
            new = Guided(*found, guide, joints=kinks, sizes=sizes,
                         **track.given)
            if len(new.balls) > 1 and not (out and "crossed" in new.why):
                out = new
            if not _wide(new):      # see squared
                break
        if out is None:
            return None
        new = Run(out)      # its guide goes the same way
        new.back = self.back
        return new


def _size_of(walls):
    return sum(wall.whole.BoundBox.DiagonalLength for wall in walls)


def tracks(walls, radius=None, width=None, spine=None, sides=None):
    """Every way a ball can roll between the walls, or a circle across a
    spine (a wire). sides: only on these sides of the walls."""
    rolling, out = Rolling(walls), []
    circles = None
    if spine is not None:
        spine = Guide(spine, "Spine", _size_of(walls))
        circles = Rolling(walls, True)
    for seed in rolling.seeds(radius, width):
        if spine is not None:
            s = spine.nearest(seed.centre)[1]
            seed = circles.settle(seed, *spine(s), radius, width)
            if seed is None or not all(circles.carried_on(seed)) or \
                    not circles.fits(seed):
                continue
            seed.share = s
        if sides is not None and rolling.sides(seed)[:2] != sides or \
                any(track.passes_by(seed) for track in out):
            continue
        out.append(Track(rolling, seed, radius, width) if spine is None
                   else Guided(circles, seed, spine, radius, width))
    return [track for track in out if len(track.balls) > 1]


_ON = 1e-3      # mm: how far a contact line may be from the wall


def held_tracks(walls, line, spine=None):
    """The same where the contact line on one of the walls is given (a
    wire)."""
    size = _size_of(walls)
    line = Guide(line, "ContactLine", size)
    places = [line(x * line.length)[0] for x in np.linspace(0.0, 1.0, 23)]
    off = []
    for wall in walls[:2]:
        far = [wall.whole.distToShape(Part.Vertex(App.Vector(*p)))
               for p in places]
        # past the border of the wall it may be anywhere
        above = [d for d, _places, notes in far
                 if d <= _ON or notes[0][0] == "Face"]
        off.append(max(above) if above else min(f[0] for f in far) + size)
    wall = int(np.argmin(off))
    if off[wall] > _ON:
        raise GenSurfError(
            "line-off", "the contact line has to be on one of the supports"
            + (Words(": it is up to {:.3g} mm away from it", off[wall])
               if off[wall] < size else ""), ("ContactLine",))
    if spine is not None:
        spine = Guide(spine, "Spine", size)
    out = []
    for sign in (1.0, -1.0):
        track = Held(Rolling(walls, spine is not None), line, wall, sign,
                     spine)
        if spine is None and _wide(track):      # see Run.squared
            track = Held(Rolling(walls, True), line, wall, sign, line)
        if len(track.balls) > 1:
            out.append(track)
    return out
