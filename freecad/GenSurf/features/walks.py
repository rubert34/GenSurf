"""Going along a curve or a surface from a place on it.

Course — a curve of any number of pieces, from a place in a direction: the
places at a length along it, at a straight distance, or at a distance in
some direction, and those where it runs parallel to a direction.

across — a walk straight ahead over a face: the shortest way on it, as a
thread pulled tight lies (a geodesic).
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .loft_sections import Section
from .moves import length_text
from .skin import array

MOST = 1000       # points at once
_TOUCH = 1e-7     # mm: a curve that comes this close gets there
_LEAST = 1e-9     # of the curve's length: no distance
_EACH = 48        # samples of a smooth stretch of a curve
_STEPS = 32       # of a walk over a face, doubled until it stands still
_STILL = 1e-7     # mm


def _root(f, a, b, fa):
    """Where f changes sign between a and b."""
    for _ in range(80):
        middle = 0.5 * (a + b)
        if middle in (a, b):
            break
        value = f(middle)
        if value == 0.0:
            return middle
        if (value < 0) == (fa < 0):
            a, fa = middle, value
        else:
            b = middle
    return 0.5 * (a + b)


def few_enough(count):
    """count, unless that many points are surely a slip of the pen."""
    if count > MOST:
        raise GenSurfError(
            "points-many", Words(
                "that makes more than {} points: give a longer distance, or "
                "fewer points",
                MOST), ("Length", "Points"))
    return count


def _first(places, values, f):
    """The first place where f is zero, also where it only touches it;
    values: f at the places."""
    size = np.abs(values)
    for i in range(1, len(places)):
        if size[i] < _TOUCH:
            return places[i]
        if values[i - 1] * values[i] < 0:
            return _root(f, places[i - 1], places[i], values[i - 1])
        if i + 1 < len(places) and size[i] <= min(size[i - 1], size[i + 1]) \
                and values[i] * values[i + 1] > 0:
            at = _lowest(lambda x: abs(f(x)), places[i - 1], places[i + 1])
            if abs(f(at)) < _TOUCH:
                return at
    return None


class Course:
    """Places are numbers: 2.5 is halfway through the third piece."""

    def __init__(self, wire):
        self.section = Section.from_wire(wire)
        self.pieces = self.section.pieces
        self.closed = self.section.closed
        self.length = self.section.length
        self.ends = np.concatenate(([0.0], np.cumsum(self.section.lengths)))

    # -- places ----------------------------------------------------------

    def _on(self, at):
        count = len(self.pieces)
        if self.closed:
            at = at % count
        k = min(max(int(at), 0), count - 1)
        curve, a, b = self.pieces[k]
        return curve, a + (b - a) * min(max(at - k, 0.0), 1.0)

    def point(self, at):
        curve, u = self._on(at)
        return curve.value(u)

    def nearest(self, point):
        """(place, distance) of the nearest point of the curve."""
        found = []
        for k, (curve, a, b) in enumerate(self.pieces):
            low, high = min(a, b), max(a, b)
            far, pairs, _info = Part.Edge(curve, low, high).distToShape(
                Part.Vertex(point))
            for foot in [p[0] for p in pairs]:
                u = curve.parameter(foot)
                period = high - low if curve.isPeriodic() else 0.0
                if period:   # the seam is at both ends
                    period = curve.LastParameter - curve.FirstParameter
                    u = low + (u - low + 1e-9 * period) % period \
                        - 1e-9 * period
                found.append((far, k + min(max((u - a) / (b - a), 0.0), 1.0)))
        far = min(f for f, _at in found)
        return min(at for f, at in found if f <= far + 1e-9), far

    def walked(self, at):
        """Length of the curve up to a place."""
        k = min(int(at), len(self.pieces) - 1)
        curve, a, _b = self.pieces[k]
        _curve, u = self._on(at) if at < len(self.pieces) else (
            curve, self.pieces[k][2])
        return self.ends[k] + (curve.length(min(a, u), max(a, u))
                               if u != a else 0.0)

    def _at_length(self, length):
        k, u = self.section.locate(length / self.length)
        _curve, a, b = self.pieces[k]
        return k + (u - a) / (b - a)

    # -- at a distance from a place --------------------------------------

    def along(self, start, length, count):
        """Places a length apart from each other, the first one that far
        from start; count 0: as many as there is room for."""
        base = self.walked(start)
        slack = _LEAST * self.length
        if abs(length) <= slack:
            return [start]
        room = self.length if self.closed else (
            self.length - base if length > 0 else base)
        fits = int((room + slack) / abs(length))
        if self.closed and abs(fits * abs(length) - self.length) < slack:
            fits -= 1   # the last one would be back at the start
        out = []
        for k in range(1, self._wanted(
                count, fits, room, abs(length), self.closed) + 1):
            to = base + k * length
            to = to % self.length if self.closed else min(
                max(to, 0.0), self.length)
            out.append(self._at_length(to))
        return out

    def _wanted(self, count, fits, room, step, round_):
        if count == 1 and round_:
            return 1   # more than once around
        if count > fits or fits < 1:
            raise GenSurfError(
                "past-the-end",
                Words(
                    "the curve goes on for {} from there",
                    length_text(room)) +
                (Words(": room for {}", fits) if count > 1 and fits else
                 Words(", less than {}", length_text(step))), ("Length",))
        return few_enough(count or fits)

    def _samples(self, start, way):
        """Places from start to the end, or once around."""
        count = len(self.pieces)
        stops = [np.linspace(0, 1, max(_EACH, 6 * _spans(curve)))[:-1] + k
                 for k, (curve, _a, _b) in enumerate(self.pieces)]
        stops = np.concatenate(stops + [[count]])
        if way < 0:
            stops = stops[::-1]
        if not self.closed:
            stops = stops[(stops - start) * way > 0]
            return np.concatenate(([start], stops))
        round_ = np.sort(((stops[:-1] if way > 0 else stops[1:]) - start)
                         * way % count)
        round_ = round_[round_ > 1e-12]
        return start + way * np.concatenate(([0.0], round_, [count]))

    def straight(self, start, distance, count):
        """Places a straight distance apart, each the first one reached
        from the one before it."""
        way, distance = (-1 if distance < 0 else 1), abs(distance)
        if distance <= _LEAST * self.length:
            return [start]
        places = self._samples(start, way)
        points = np.array([array(self.point(at)) for at in places])
        out, here, done = [], array(self.point(start)), 0
        while not count or len(out) < count:
            def beyond(at, here=here):
                return float(np.linalg.norm(
                    array(self.point(at)) - here)) - distance
            far = np.linalg.norm(points[done:] - here, axis=1) - distance
            over = np.flatnonzero(far > 0)
            if not over.size:
                last = float(np.linalg.norm(points[-1] - here)) - distance
                if abs(last) <= 1e-7 and not self.closed:
                    out.append(places[-1])
                break
            k = done + int(over[0])
            low = places[k - 1] if not out or (
                places[k - 1] - out[-1]) * way > 0 else out[-1]
            at = _root(beyond, low, places[k], -1.0)
            out.append(at)
            few_enough(len(out))
            here, done = array(self.point(at)), k
        if len(out) < max(count, 1):
            most = float(np.linalg.norm(
                points - array(self.point(start)), axis=1).max())
            raise GenSurfError(
                "past-the-end",
                Words("room for only {}", len(out)) if out else
                Words(
                    "no point of the curve is that far away: the farthest "
                    "one is at {}",
                    length_text(most)), ("Length",))
        return [at % len(self.pieces) if self.closed else at for at in out]

    def towards(self, start, direction, distance, count):
        """Places at a distance in a direction, each the nearest one along
        the curve."""
        direction, base = array(direction), array(self.point(start))

        def height(at):
            return float((array(self.point(at)) - base) @ direction)
        ways = []
        for way in (1, -1):
            places = self._samples(start, way)
            if self.closed:   # the other half is nearer the other way
                places = places[:len(places) // 2 + 2]
            ways.append((places, np.array([height(at) for at in places])))
        out = []
        for k in range(1, (count or MOST + 1) + 1):
            found = []
            for places, heights in ways:
                # the samples are in the order in which they are reached
                at = _first(places, heights - k * distance, lambda x,
                            to=k * distance: height(x) - to)
                if at is None:
                    continue
                found.append((self._walk_to(start, at), at))
            if not found:
                break
            out.append(min(found)[1])
            few_enough(k)
        if len(out) < max(count, 1):
            sign = 1.0 if distance > 0 else -1.0
            reach = 0.0
            for places, heights in ways:
                i = int((sign * heights).argmax())
                at = _lowest(lambda x: -sign * height(x),
                             places[max(i - 1, 0)],
                             places[min(i + 1, len(places) - 1)])
                reach = max(reach, sign * height(at), sign * heights[i])
            raise GenSurfError(
                "past-the-end", Words(
                    "in that direction the curve reaches {} from there",
                    length_text(reach)) +
                (Words(": room for {}", len(out)) if out else ""), ("Length",))
        return [at % len(self.pieces) if self.closed else at for at in out]

    def _walk_to(self, start, at):
        """Length of the way, whichever it was."""
        way = self.walked(at % len(self.pieces) if self.closed else at) - \
            self.walked(start)
        return (way if at > start else -way) % self.length if self.closed \
            else abs(way)

    def between(self, start, end, share, other_way=False):
        """The place at a share of the way from one to another; around a
        closed curve the shorter way, or the other one."""
        a, b = self.walked(start), self.walked(end)
        if not self.closed:
            return self._at_length(min(max(a + (b - a) * share, 0.0),
                                       self.length))
        way = (b - a) % self.length
        if (way > self.length / 2) != bool(other_way):
            way -= self.length
        return self._at_length((a + way * share) % self.length)

    # -- where it runs along a direction ---------------------------------

    def parallel(self, direction, normal):
        """(places, straight pieces) where the curve, seen along normal,
        runs along the direction."""
        side = np.cross(array(normal), array(direction))
        places, straight = [], []
        for k, (curve, a, b) in enumerate(self.pieces):
            def slope(x, curve=curve, a=a, b=b):
                way = array(curve.getD1(a + (b - a) * x)[1])
                size = np.linalg.norm(way)
                return float(way @ side) / size if size > 1e-12 else np.nan
            at = np.linspace(0, 1, max(_EACH, 6 * _spans(curve)) + 1)
            off = np.array([slope(x) for x in at])
            if np.nanmax(np.abs(off)) < 1e-9:
                straight.append(k)
                continue
            for i in range(len(at) - 1):
                if off[i] * off[i + 1] < 0:
                    places.append(k + _root(slope, at[i], at[i + 1], off[i]))
            size = np.abs(off)
            for i in range(len(at)):   # where it touches zero, and the ends
                if size[i] < 1e-9:
                    places.append(k + at[i])
                elif 0 < i < len(at) - 1 and \
                        size[i] <= min(size[i - 1], size[i + 1]) and \
                        min(off[i - 1] * off[i], off[i] * off[i + 1]) > 0:
                    x = _lowest(lambda y: abs(slope(y)), at[i - 1],
                                at[i + 1])
                    if abs(slope(x)) < 1e-7:
                        places.append(k + x)
        return self._once(places), straight

    def _once(self, places):
        out, seen = [], []
        for at in sorted(places):
            point = self.point(at)
            if all((point - other).Length > 1e-6 for other in seen):
                out.append(at)
                seen.append(point)
        return out


def _spans(curve):
    return curve.NbKnots - 1 if isinstance(curve, Part.BSplineCurve) else 1


def _lowest(f, a, b):
    """The least value of f between a and b, where it has only one."""
    share = (5 ** 0.5 - 1) / 2
    c, d = b - share * (b - a), a + share * (b - a)
    fc, fd = f(c), f(d)
    for _ in range(70):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - share * (b - a)
            fc = f(c)
        else:
            a, c, fc = c, d, fd
            d = a + share * (b - a)
            fd = f(d)
    return 0.5 * (a + b)


# -- over a face --------------------------------------------------------


class _Skin:
    """A surface seen from a point on it, whatever its own u and v do:
    they may jump or run unevenly where the surface itself is smooth."""

    def __init__(self, surface):
        self.surface = surface
        low_u, high_u, low_v, high_v = surface.bounds()
        self.low = np.array((low_u, low_v))
        self.size = np.array((high_u, high_v)) - self.low
        self.round = np.array((
            surface.isUPeriodic() or surface.isUClosed(),
            surface.isVPeriodic() or surface.isVClosed()))

    def _inside(self, at):
        return np.where(self.round, self.low + (at - self.low) % self.size,
                        at)

    def foot(self, at, point):
        """The (u, v) of a point close to at, or None past the edge."""
        for _ in range(8):
            u, v = self._inside(at)
            sides = np.array([array(self.surface.getDN(u, v, 1, 0)),
                              array(self.surface.getDN(u, v, 0, 1))])
            off = point - array(self.surface.value(u, v))
            step = np.linalg.solve(sides @ sides.T, sides @ off)
            at = at + step
            if (np.abs(step) < 1e-13 * self.size).all():
                break
        past = ~self.round & ((at < self.low - 1e-9 * self.size) |
                              (at > self.low + self.size * (1 + 1e-9)))
        return None if past.any() else at

    def bend(self, at, way):
        """How the shortest way in this direction curves."""
        u, v = self._inside(at)
        d = self.surface.getDN
        sides = np.array([array(d(u, v, 1, 0)), array(d(u, v, 0, 1))])
        du, dv = np.linalg.solve(sides @ sides.T, sides @ way)
        normal = np.cross(*sides)
        normal /= np.linalg.norm(normal)
        return normal * ((array(d(u, v, 2, 0)) * du * du +
                          array(d(u, v, 1, 1)) * 2 * du * dv +
                          array(d(u, v, 0, 2)) * dv * dv) @ normal)


def _walk(skin, at, point, way, length, steps):
    """Points at every step, as far as the surface goes."""
    step, out = length / steps, [point]
    try:
        for _ in range(steps):
            rates, offs = [], [(0.0, None)] + [(0.5, 0), (0.5, 1), (1.0, 2)]
            for share, k in offs:
                p, w = point, way
                if k is not None:
                    p = point + step * share * rates[k][0]
                    w = way + step * share * rates[k][1]
                here = skin.foot(at, p)
                if here is None:
                    return out
                rates.append((w, skin.bend(here, w)))
            point, way = (x + step / 6 * (
                rates[0][i] + 2 * rates[1][i] + 2 * rates[2][i] + rates[3][i])
                for i, x in enumerate((point, way)))
            at = skin.foot(at, point)
            if at is None or not np.isfinite(at).all():
                return out
            out.append(point)
    except (np.linalg.LinAlgError, *KERNEL_ERRORS):
        pass
    return out


def across(face, point, direction, length):
    """The point at a length from a point of the face, straight ahead in a
    direction. Raises where the face ends before."""
    surface = face.Surface
    u, v = surface.parameter(point)
    try:
        normal = App.Vector(face.normalAt(u, v))
    except KERNEL_ERRORS:
        raise GenSurfError("surface-no-direction", "the surface has no "
                           "direction at this point", ("RefPoint",))
    way = direction - normal * direction.dot(normal)
    if way.Length < 1e-6 * direction.Length:
        raise GenSurfError("direction-square", "the direction is square to "
                           "the surface there", ("DirectionRef",))
    way.normalize()
    if length < 0:
        way, length = way.negative(), -length
    most = 1.0   # share of the length that the surface goes on for
    if isinstance(surface, Part.Plane):

        def at(share):
            return point + way * (length * share)
    elif isinstance(surface, Part.Sphere):
        middle = surface.Center
        out = (point - middle)

        def at(share):
            turn = length * share / surface.Radius
            return middle + out * np.cos(turn) + way * (
                surface.Radius * np.sin(turn))
    else:
        skin, steps, before = _Skin(surface), _STEPS, None
        while True:
            points = _walk(skin, np.array((u, v)), array(point), array(way),
                           length, steps)
            most = (len(points) - 1) / steps
            end = points[-1] if most == 1.0 else None
            if most < 1.0 and steps >= 4 * _STEPS or end is not None and \
                    before is not None and \
                    np.linalg.norm(end - before) < _STILL:
                break
            steps, before = steps * 2, end
            if steps > 2048:
                raise GenSurfError(
                    "walk-open", "the way over the surface cannot be "
                    "followed that far", ("Length",))

        def at(share):
            k = min(int(share * steps), len(points) - 2)
            rest = share * steps - k
            return App.Vector(*(points[k] * (1 - rest) +
                                points[k + 1] * rest))
    inside = [x < most and _on(face, at(x)) or x == most == 1.0 and
              _on(face, at(1.0)) for x in np.linspace(0, 1, 65)[1:]]
    if not all(inside):
        low = inside.index(False) / 64
        high = low + 1 / 64
        for _ in range(40):
            middle = (low + high) / 2
            low, high = (middle, high) \
                if middle <= most and _on(face, at(middle)) \
                else (low, middle)
        raise GenSurfError(
            "past-the-border", Words(
                "the surface ends after {} in that direction",
                length_text(low * length)), ("Length",))
    return face.distToShape(Part.Vertex(at(1.0)))[1][0][0]


def _on(face, point):
    return face.distToShape(Part.Vertex(point))[0] < 1e-3
