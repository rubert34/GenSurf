"""The line in the middle between two curves.

Halfway by parameter or by length is not the middle: where one curve runs
further round a bend than the other, it drifts to one side. Here a line goes
across from rail to rail, square to the mean direction of the two, and the
middle is the place on it that is as far from one rail as from the other.

A place on each rail, s1 and s2, runs along with it. Together they only go
forward: for each sum s1 + s2 their difference is looked for where the line
across is square. At a corner on the inside of a bend, one place waits while
the other goes on. Where corners of both rails face each other, the two sides
of the middle line go on straight until they meet in a corner too.

Where only one rail has a corner, or bends towards the other more tightly than
half the distance between them, the middle has a kink or none exists. It is led
across that stretch smoothly, and ``bridged`` says where.
"""

import math
from bisect import bisect_right

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError
from .loft_sections import Section
from .skin import array
from .smooth import Cubic, Line, Through

_FIT = 1e-7         # of the size: of the curve to the middle, in between
_TINY = 1e-5        # mm: no piece is shorter
_MOST = 2000        # places that the curve goes through
_STEPS = 192        # along both rails together
_CORNER = math.cos(math.radians(0.5))
_KINK = math.cos(math.radians(8.0))     # from one step to the next
_EASY = math.radians(15.0)              # more than half of a bend
_LOOK = (0.05, 0.15, 0.4, 0.7, 1.0, 1.4)


def _zero(f, a, b, fa, fb, tiny):
    """Where f changes sign between a and b, also in a jump."""
    for turn in range(200):
        if fb == 0.0 or abs(b - a) <= tiny:
            break
        x = b - fb * (b - a) / (fb - fa)
        halved = turn % 4 == 3 or not min(a, b) < x < max(a, b)
        if halved:
            x = (a + b) / 2
        value = f(x)
        if (value < 0) == (fb < 0):     # the far end counts for less
            fa /= 2
        else:
            a, fa = b, fb
        still = not halved and abs(x - b) <= tiny / 2
        b, fb = x, value
        if still:
            break
    return b


class Rail:
    """Places on a curve by a number that goes up evenly along each of its
    edges, from 0 to its length. An open one goes on straight."""

    def __init__(self, section):
        self.pieces = section.pieces
        self.closed = section.closed
        self.stops = [0.0]
        for length in section.lengths:
            self.stops.append(self.stops[-1] + length)
        self.length = self.stops[-1]
        self.corners = []
        count = len(self.pieces)
        for i in range(count if self.closed else count - 1):
            here, there = self._on(i, 1.0)[1], self._on(
                (i + 1) % count, 0.0)[1]
            if here.dot(there) < _CORNER:
                self.corners.append(self.stops[i + 1])

    def _on(self, i, share):
        curve, a, b = self.pieces[i]
        point, way = curve.getD1(a + (b - a) * share)
        size = way.Length
        if size < 1e-12:    # it starts or ends standing still
            nudge = share + (1e-6 if share < 0.5 else -1e-6)
            way = curve.getD1(a + (b - a) * nudge)[1]
            size = way.Length or 1.0
        return point, way * (math.copysign(1.0, b - a) / size)

    def at(self, s):
        """(point, unit direction)"""
        past = 0.0
        if self.closed:
            s %= self.length
        elif not 0.0 <= s <= self.length:
            past = s - min(max(s, 0.0), self.length)
            s -= past
        i = min(max(bisect_right(self.stops, s) - 1, 0), len(self.pieces) - 1)
        low, high = self.stops[i], self.stops[i + 1]
        point, way = self._on(i, min(max((s - low) / (high - low), 0.0), 1.0))
        return (point + way * past, way) if past else (point, way)

    def foot(self, place, s):
        """(the distance from a place to the rail, where), near s."""
        def over(x):
            point, way = self.at(x)
            return (place - point).dot(way)
        value = over(s)
        step = value or 1e-9 * self.length
        a, fa = s, value
        for _ in range(40):
            b = a + step
            fb = over(b)
            if fa * fb <= 0:
                s = _zero(over, a, b, fa, fb, 1e-11 * self.length)
                break
            a, fa, step = b, fb, 1.6 * step
        return place.distanceToPoint(self.at(s)[0]), s

    def past(self, s):
        """How far s is outside; negative: inside."""
        return -math.inf if self.closed else max(-s, s - self.length)


def _same_way(one, two):
    """Section two, turned round if it runs against section one."""
    first, second = Rail(one), Rail(two)
    if one.closed or two.closed:
        best = min(((a[0].distanceToPoint(b[0]), a[1].dot(b[1]))
                    for a in (first.at(s) for s in np.linspace(
                        0, first.length, 40))
                    for b in [second.at(s) for s in np.linspace(
                        0, second.length, 40)]))
        against = best[1] < 0
    else:
        (a, b), (c, d) = ([rail.at(s)[0] for s in (0.0, rail.length)]
                          for rail in (first, second))
        against = a.distanceToPoint(c) + b.distanceToPoint(d) > \
            a.distanceToPoint(d) + b.distanceToPoint(c)
    return two.reversed() if against else two


class MiddleLine:
    def __init__(self, one, two, share=0.5, back=False):
        """Wires; share: how far from the first one to the second. It runs
        along the first one, or back along it."""
        one = Section.from_wire(one)
        if back:
            one = one.reversed()
        two = _same_way(one, Section.from_wire(two))
        self.rails = self.one, self.two = Rail(one), Rail(two)
        self.share = share
        self.size = self.one.length + self.two.length
        self.closed = one.closed and two.closed
        self.fit = min(max(_FIT * self.size, 1e-7), 1e-4)
        self.bridged, self.corners = [], []
        self.tips = {}      # corners, by the sums before and after them
        self.sums, self.gaps, jumps = self._longest()
        self._prepare(jumps)

    # -- pairs of places -----------------------------------------------------

    def _pair(self, total, gap):
        return (self.one.at((total + gap) / 2), self.two.at(
            (total - gap) / 2))

    def _lean(self, total, gap):
        """How much the line across leans forward; 0: it is square."""
        (p, a), (q, b) = self._pair(total, gap)
        return (q - p).dot(a + b)

    def _nearest(self, total, guess, reach):
        """The square line nearest to a guess; None if there is none."""
        def lean(gap):
            return self._lean(total, gap)
        middle = lean(guess)
        if middle == 0.0:
            return guess
        ends = {1: (guess, middle), -1: (guess, middle)}
        for look in _LOOK:
            for sign, (a, fa) in list(ends.items()):
                b = guess + sign * look * reach
                fb = lean(b)
                if fa * fb <= 0:
                    return _zero(lean, a, b, fa, fb, 1e-12 * self.size)
                ends[sign] = b, fb
        return None

    def _seeds(self):
        """Square lines to start from: the shortest one at some places."""
        for part in (0.5, 0.25, 0.75, 0.1, 0.9, 0.02, 0.98):
            s = part * self.one.length
            point, way = self.one.at(s)
            places = np.linspace(0.0, self.two.length, 241)
            there = [self.two.at(t) for t in places]
            leans = [(q - point).dot(way + b) for q, b in there]
            found = [(there[i][0].distanceToPoint(point), i) for i in range(
                len(places) - 1) if leans[i] * leans[i + 1] <= 0
                and way.dot(there[i][1]) > 0]
            if found:
                i = min(found)[1]
                t = (places[i] + places[i + 1]) / 2
                gap = self._nearest(s + t, s - t, places[1] * 2)
                if gap is not None:
                    yield s + t, gap

    def _longest(self):
        best = None
        for total, gap in self._seeds():
            if self.closed:
                found = self._round(total, gap)
            else:
                back, jumps = self._walk(total, gap, -1)
                on, more = self._walk(total, gap, 1)
                found = back[::-1] + on[1:], jumps + more
            if found is None:
                continue
            reach = found[0][-1][0] - found[0][0][0]
            if best is None or reach > best[0] * 1.001:
                best = reach, found
            if best[0] > 0.7 * self.size:
                break
        if best is None or best[0] < 1e-6 * self.size:
            raise GenSurfError(
                "spine-apart", "these two curves do not run beside each "
                "other: no line from one to the other is square to both",
                ("Rail1", "Rail2"))
        pairs, jumps = best[1]
        return *np.array(pairs).T, sorted(jumps)

    def _out(self, total, gap):
        return max(self.one.past((total + gap) / 2),
                   self.two.past((total - gap) / 2))

    def _walk(self, total, gap, sign, end=math.inf):
        """Pairs as (sum, difference) from one of them to where a rail ends,
        and the sums at which the difference jumps."""
        step = self.size / max(_STEPS, 12 * sum(
            len(rail.pieces) for rail in self.rails))
        out, jumps, slope = [(total, gap)], [], 0.0
        if self._out(total, gap) > 0:
            return out, jumps
        for _ in range(4 * int(self.size / step) + 8):
            on = min(step, end - abs(out[-1][0] - total))
            if on < 1e-9 * step:
                break
            here = out[-1][0] + sign * on
            new = self._nearest(here, out[-1][1] + slope * on, on)
            if new is None:
                new = self._nearest(here, out[-1][1], 0.3 * self.size)
                if new is None or abs(new - out[-1][1]) > 0.3 * self.size:
                    break
                if abs(new - out[-1][1]) > 2.0 * on:
                    jumps.append(tuple(sorted((out[-1][0], here))))
                slope = 0.0
            else:
                slope = min(max((new - out[-1][1]) / on, -1.0), 1.0)
            if self._out(here, new) > 0:
                out.append(self._end(out[-1], (here, new)))
                break
            out.append((here, new))
        return out, jumps

    def _end(self, inside, outside):
        """Where the first rail ends, between two pairs."""
        for _ in range(60):
            total = (inside[0] + outside[0]) / 2
            guess = (inside[1] + outside[1]) / 2
            gap = self._nearest(total, guess, abs(
                outside[0] - inside[0]) + 1e-12 * self.size)
            if gap is None:
                break
            if self._out(total, gap) > 0:
                outside = total, gap
            else:
                inside = total, gap
            if abs(outside[0] - inside[0]) < 1e-12 * self.size:
                break
        return inside

    def _round(self, total, gap):
        """Once round two closed rails; None if it does not close."""
        out, jumps = self._walk(total, gap, 1, self.size)
        turn = self.one.length - self.two.length
        if abs(out[-1][0] - total - self.size) > 1e-6 * self.size or \
                abs(out[-1][1] - gap - turn) > 1e-6 * self.size:
            return None
        return out, jumps

    # -- the curve -------------------------------------------------------------

    def gap(self, total):
        """The difference at a sum between the first and the last one."""
        i = int(np.clip(np.searchsorted(self.sums, total), 1,
                        len(self.sums) - 1))
        a, b = self.sums[i - 1], self.sums[i]
        guess = np.interp(total, self.sums, self.gaps)
        found = self._nearest(total, guess, abs(
            self.gaps[i] - self.gaps[i - 1]) + 0.5 * (b - a))
        return guess if found is None else found

    def point(self, total):
        return array(self._place(total)[0])

    def _room(self, total):
        """Half the distance between the rails."""
        (p, _a), (q, _b) = self._pair(total, self.gap(total))
        return p.distanceToPoint(q) / 2

    def _place(self, total):
        """(place, mean direction of the rails) of the middle line."""
        gap = self.gap(total)
        (p, a), (q, b) = self._pair(total, gap)
        x = self.share
        if 0.0 < x < 1.0:
            x = self._between(p, q, (total + gap) / 2, (total - gap) / 2)
        return p + (q - p) * x, a + b

    def _between(self, p, q, s1, s2):
        """How far across the distances to the rails are as wanted."""
        size, feet = p.distanceToPoint(q), [s1, s2]
        if size < 1e-9 * self.size:
            return self.share

        def off(x):
            place = p + (q - p) * x
            (one, feet[0]), (two, feet[1]) = self.one.foot(
                place, feet[0]), self.two.foot(place, feet[1])
            return ((1.0 - self.share) * one - self.share * two) / size
        x = self.share
        value, slope = off(x), 1.0
        for _ in range(12):
            if abs(value) < 1e-10:
                break
            new = min(max(x - value / slope, 0.0), 1.0)
            if new == x:
                break
            then = off(new)
            slope = (then - value) / (new - x)
            if not 0.2 < slope < 5.0:
                slope = 1.0
            x, value = new, then
        return x

    def _prepare(self, jumps):
        """Stretches between corners, as pairs of sums."""
        breaks = self._breaks()
        self.fixed = self._folds(jumps, breaks)
        if self.closed and self.fixed and not breaks:
            # the start must not lie where it goes across
            sums = self.sums[:-1]
            far = np.min([np.minimum((sums - b) % self.size,
                                     (a - sums) % self.size)
                          for a, b in self.fixed], axis=0)
            i = int(np.argmax(far))
            if i:
                found = self._round(self.sums[i], self.gaps[i])
                if found is not None:
                    self.sums, self.gaps = np.array(found[0]).T
                    self.fixed = self._folds(found[1], ())
        self.bridged = [self._place((a + b) / 2)[0] for a, b in self.fixed]
        self.stretches, start = [], self.sums[0]
        for before, after in breaks:
            self.stretches.append((start, before))
            start = after
        self.stretches.append((start, self.sums[-1]))

    def _folds(self, jumps, breaks):
        """Where there is no middle, or it turns back or has a kink that is
        no corner: pairs of sums, wide enough to go across smoothly."""
        sums = self.sums
        spots = [self._place(s) for s in sums]
        places = np.array([array(p) for p, _w in spots])
        ways = np.array([array(w) for _p, w in spots])
        ways /= np.maximum(np.linalg.norm(ways, axis=1), 1e-12)[:, None]
        rooms = [self._room(s) for s in sums]
        last = len(sums) - 1

        def eases(i, k):
            """Whether the way from one to the other is an easy bend: not
            much to one side, and not too tight."""
            on = places[k] - places[i]
            size = np.linalg.norm(on)
            if size == 0.0:
                return False
            half = math.acos(min(max(ways[i] @ ways[k], -1.0), 1.0)) / 2
            most = math.cos(min(half + _EASY, math.pi))
            room = min(rooms[i], rooms[k])
            return min(on @ ways[i], on @ ways[k]) > most * size and \
                size > room * math.sin(half)
        steps = np.diff(places, axis=0)
        ahead = np.einsum("ij,ij->i", steps, ways[:-1] + ways[1:])
        bad = ahead < 0.1 * np.diff(sums)
        steps /= np.maximum(np.linalg.norm(steps, axis=1), 1e-12)[:, None]
        turns = np.einsum("ij,ij->i", steps[:-1], steps[1:]) < _KINK
        bad[:-1] |= turns
        bad[1:] |= turns
        for a, b in jumps:
            bad[np.searchsorted(sums, a)] = True
        for a, b in breaks:
            bad[max(np.searchsorted(sums, a) - 2, 0):
                np.searchsorted(sums, b) + 2] = False
        out, i = [], 0
        while i < last:
            if not bad[i]:
                i += 1
                continue
            low, high = i, i + 1
            while high < last and bad[high]:
                high += 1
            while not eases(low, high) and (low > 0 or high < last):
                low, high = max(low - 1, 0), min(high + 1, last)
            if out and low <= out[-1][1]:
                low = out.pop()[0]
            out.append((low, high))
            i = high
        return [(sums[a], sums[b]) for a, b in out]

    def _breaks(self):
        """The corners of the middle line, where corners of both rails face
        each other: pairs of sums before and after them."""
        waits = []
        for number, rail, sign in zip((1, 2), self.rails, (1, -1)):
            at = (self.sums + sign * self.gaps) / 2
            for corner in rail.corners:
                turns = range(-1, 3) if rail.closed else (0,)
                for goal in (corner + n * rail.length for n in turns):
                    found = self._reaches(at, goal, sign)
                    if len(found) == 2:
                        waits.append([*found, {number}])
        tiny, groups = 1e-6 * self.size, []
        for a, b, which in sorted(waits, key=lambda w: w[:2]):
            if groups and a < groups[-1][1] + tiny:
                groups[-1][1] = max(b, groups[-1][1])
                groups[-1][2] |= which
            else:
                groups.append([a, b, which])
        out = []
        for a, b, which in groups:
            if which != {1, 2} or a - self.sums[0] < 10 * tiny or \
                    self.sums[-1] - b < 10 * tiny:
                continue
            tip = self._tip(a, b)
            if tip is not None:
                self.tips[a] = self.tips[b] = tip
                self.corners.append(App.Vector(*tip))
                out.append((a, b))
        return out

    def _way(self, s, sign):
        """(place, direction) of the middle line beside a sum."""
        near = 1e-5 * self.size
        one, two = self.point(s), self.point(s + sign * near)
        way = (two - one) * sign
        return one, way / np.linalg.norm(way)

    def _tip(self, a, b):
        """Where both sides of a corner meet when they go on straight."""
        (p, v), (q, w) = self._way(a, -1), self._way(b, 1)
        gap, along = q - p, v @ w
        square = 1.0 - along * along
        if square < 1e-4:
            return None
        x = (gap @ v - (gap @ w) * along) / square
        y = ((gap @ v) * along - gap @ w) / square
        one, two = p + x * v, q + y * w
        if np.linalg.norm(one - two) > 1e-4 * self.size or x < 0 or y > 0 \
                or max(x, -y) > 4.0 * (b - a):
            return None
        return (one + two) / 2

    def _reaches(self, at, goal, sign):
        """The sums where a place comes to a corner, and leaves it."""
        out, tiny = [], 1e-8 * self.size
        for level in (goal - tiny, goal + tiny):
            i = int(np.searchsorted(at, level))
            if not 0 < i < len(at):
                continue
            a, b = self.sums[i - 1], self.sums[i]
            for _ in range(50):
                middle = (a + b) / 2
                if (middle + sign * self.gap(middle)) / 2 < level:
                    a = middle
                else:
                    b = middle
            out.append((a + b) / 2)
        return out

    def _fitted(self, start, stop, closed):
        """(sums, places) for a curve through them, across any kink that was
        too small to be seen before."""
        for _ in range(12):
            sums, rows, kink = self._sampled(start, stop, closed)
            if kink is None:
                break
            wide = min(self._room(kink), (stop - start) / 8)
            self.fixed.append((kink - wide, kink + wide))
            self.bridged.append(self._place(kink)[0])
        return sums, rows

    def _sampled(self, start, stop, closed):
        """(sums, places, where a kink is) close enough together."""
        sums = [s for s in np.linspace(start, stop, 9) if not any(
            a < s < b for a, b in self.fixed)]
        sums = [start] + [s for s in sums if start < s < stop] + [stop]
        rows = [self.point(s) for s in sums]
        sure = [False] * (len(sums) - 1)
        for _ in range(24):
            if closed:
                line = Line(np.array(sums[:-1]), np.array(rows[:-1]),
                            sums[-1] - sums[0])
            else:
                line = Line(np.array(sums), np.array(rows))
            new_sums, new_rows, good = [sums[0]], [rows[0]], []
            for i, (a, b) in enumerate(zip(sums, sums[1:])):
                middle, near = (a + b) / 2, True
                if not sure[i] and not any(
                        c < middle < d for c, d in self.fixed):
                    place = self.point(middle)
                    if np.linalg.norm(place - line(middle)) > self.fit:
                        if b - a < 1e-5 * self.size:
                            return None, None, middle
                        new_sums.append(middle)
                        new_rows.append(place)
                        near = False
                good += [True] if near else [False, False]
                new_sums.append(b)
                new_rows.append(rows[i + 1])
            if len(new_sums) == len(sums) or len(new_sums) > _MOST:
                break
            sure = [all(good[max(i - 2, 0):i + 3]) for i in range(len(good))]
            sums, rows = new_sums, new_rows
        return np.array(sums), np.array(rows), None

    def edges(self, whole=False):
        """The middle line, from corner to corner. whole: it goes on
        straight until planes across it have passed the ends of both
        rails."""
        stretches = list(self.stretches)
        ring = self.closed and len(stretches) == 1
        if self.closed and not ring:
            # the start is no corner: the last stretch goes on over it
            (a, b), (c, d) = stretches.pop(0), stretches[-1]
            self._go_on(b)
            stretches[-1] = c, b + self.size
            if b in self.tips:
                self.tips[b + self.size] = self.tips[b]
        out = []
        for start, stop in stretches:
            at, rows = self._fitted(start, stop, ring)
            edge = _simple(rows, ring) or _spline(at, rows, ring)
            first = self.tips.get(start, rows[0])
            last = self.tips.get(stop, rows[-1])
            if whole and not self.closed:
                if start == self.sums[0]:
                    first = self._reach(edge, True)
                if stop == self.sums[-1]:
                    last = self._reach(edge, False)
            out += _with_ends(edge, first, rows[0], rows[-1], last)
        return out

    def _reach(self, edge, start):
        """How far an end must go on."""
        at = edge.FirstParameter if start else edge.LastParameter
        place, way = array(edge.valueAt(at)), array(edge.tangentAt(at))
        if start:
            way = -way
        far = max(float((array(rail.at(0.0 if start else rail.length)[0])
                         - place) @ way)
                  for rail in self.rails if not rail.closed)
        return place + max(far, 0.0) * way

    def _go_on(self, stop):
        """The pairs of the first round once more, for the second one."""
        on = self.sums <= stop + 1e-9 * self.size
        turn = self.one.length - self.two.length
        more = self.sums[on][1:] + self.size
        past = self.sums[~on][:1] + self.size
        self.sums = np.concatenate((self.sums, more, past))
        self.gaps = np.concatenate((
            self.gaps, self.gaps[on][1:] + turn, self.gaps[~on][:1] + turn))
        self.fixed += [(a + self.size, b + self.size) for a, b in self.fixed]

    def longer(self):
        """(which rail, how much of it is left, at the start?) for the ends
        of the middle line where one rail goes on."""
        out = []
        for i, start in ((0, True), (-1, False)):
            for number, sign in ((1, 1), (2, -1)):
                rail = self.rails[number - 1]
                at = (self.sums[i] + sign * self.gaps[i]) / 2
                rest = at if start else rail.length - at
                if not rail.closed and rest > 1e-4 * rail.length:
                    out.append((number, rest, start))
        return out


def _with_ends(edge, first, start, stop, last):
    """An edge with straight pieces to the places before and after it."""
    before, after = np.linalg.norm(first - start), np.linalg.norm(last - stop)
    if isinstance(edge.Curve, Part.Line):
        return [Part.makeLine(App.Vector(*(first if before > _TINY else start)),
                              App.Vector(*(last if after > _TINY else stop)))]
    out = [edge]
    if before > _TINY:
        out.insert(0, Part.makeLine(App.Vector(*first), App.Vector(*start)))
    if after > _TINY:
        out.append(Part.makeLine(App.Vector(*stop), App.Vector(*last)))
    return out


def _simple(rows, closed):
    size = np.ptp(rows, axis=0).max()
    near = 1e-8 * max(size, 1.0)
    start, middle, end = rows[0], rows[len(rows) // 2], rows[-1]
    if not closed:
        way = (end - start) / np.linalg.norm(end - start)
        off = rows - start
        if np.linalg.norm(off - np.outer(off @ way, way), axis=1).max() \
                < near:
            return Part.makeLine(App.Vector(*start), App.Vector(*end))
    if closed:
        middle, end = rows[len(rows) // 3], rows[2 * len(rows) // 3]
    a, b = middle - start, end - start
    normal = np.cross(a, b)
    if normal @ normal < (1e-8 * size * size) ** 2:
        return None
    centre = start + (np.cross(normal, a) * (b @ b) + np.cross(
        b, normal) * (a @ a)) / (2.0 * normal @ normal)
    radius = np.linalg.norm(start - centre)
    normal /= np.linalg.norm(normal)
    off = rows - centre
    if np.hypot(off @ normal, np.linalg.norm(off, axis=1) - radius).max() \
            > near:
        return None
    if closed:
        circle = Part.Circle(App.Vector(*centre), App.Vector(*normal), radius)
        return circle.toShape()
    return Part.Arc(*(App.Vector(*p) for p in (start, middle, end))
                    ).toShape()


def _spline(at, rows, closed):
    if closed:
        line = Line(at[:-1], rows[:-1], at[-1] - at[0])
        ends = [line(at[0], order)[None] for order in (1, 2)]
        cubic = Cubic(at, 2, 2)
        data = np.concatenate([rows[:-1], rows[:1]] + ends + ends)
        knots, poles = cubic.knots, cubic.inverse @ data
    else:
        smooth = Through(at)
        knots, poles = smooth.knots, smooth.matrix @ rows
    knots, mults = np.unique(knots, return_counts=True)
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        [App.Vector(*p) for p in poles], mults.tolist(), knots.tolist(),
        False, 3)
    return curve.toShape()
