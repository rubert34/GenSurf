"""One smooth curve in place of many pieces.

Of all splines of degree 5 that stay within a distance of the old curve and
keep what has to stay at the two ends, the one is taken whose curvature
changes least along its length (a smoothing spline: the integral of the
squared third derivative is weighed against the distance, and the weight
raised as far as the distance allows). Its curvature, and the change of its
curvature, have no jumps anywhere.

The spline gets more knots only where the old curve cannot be followed with
fewer. Two are made, one with as few as will do and one that could follow
twice as closely, and the simpler one is taken unless the other is much
smoother.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .curve_chain import Break, Frame, Piece, apart, rounded_up, vector
from .curve_mending import Limits, Outcome
from .smooth import basis

_DEGREE = 5
_FIRST = 6          # spans to begin with
_MOST = 320         # spans
_PLACES = 420       # of the old curve, at least
_CLOSE = (1.0, 0.4)  # of the largest deviation: how closely a spline has to
                    # be able to follow before it is made smooth
_SMOOTHER = 0.5     # of the unevenness: what more knots have to be worth
_NEARLY = 1.7       # times the limit: the fit is then balanced, to even out
_BALANCED = 16      # the largest distances, up to so many times
_GAUSS = ((-math.sqrt(0.6), 5.0 / 9.0), (0.0, 8.0 / 9.0),
          (math.sqrt(0.6), 5.0 / 9.0))
_BEGIN = (0.95, 0.5)  # of it: how far off a closed curve may be begun
_THINNEST = 1e-5    # of the curve: a span shorter than this helps nobody
_HARDLY = 0.05      # of the unevenness: a gain not worth more distance
_LOOSE, _STIFF = -14.0, 14.0    # powers of ten of the weight
_LOOKS = 300        # places looked at for the deviation that is told


class TooClose(Exception):
    """No smooth curve stays that close."""


class _Old:
    """The curve to follow, as rows of numbers; lengths are shares of the
    whole, places are measured from the start in the same unit."""

    def __init__(self, run):
        self.run = run
        self.starts, done = [], 0.0
        for k, piece in enumerate(run):
            if k:
                done += Break(run[k - 1].frame(run[k - 1].last),
                              piece.frame(piece.first), 0.0).gap
            self.starts.append(done)
            done += piece.length
        self.size = done
        self.origin = run[0].frame(run[0].first).place
        each = _PLACES / self.size
        self.looks = [       # lengths from the start of each piece
            {piece.length * n / count for n in range(count + 1)}
            for piece in run
            for count in [max(4, math.ceil(each * piece.length))]]
        self.frames = [{} for _piece in run]

    def look_closer(self, cuts):
        """Enough places between any two cuts."""
        for start, piece, looks in zip(self.starts, self.run, self.looks):
            low, high = (np.array((start, start + piece.length))
                         / self.size)
            near = (cuts[1:] > low) & (cuts[:-1] < high)
            for a, b in zip(cuts[:-1][near], cuts[1:][near]):
                a, b = max(a, low), min(b, high)
                looks.update(
                    min(max(((a + (b - a) * f) * self.size - start), 0.0),
                        piece.length) for f in (0.1, 0.35, 0.65, 0.9))

    def places(self):
        at, rows, ways, weights, ahead = [], [], [], [], []
        for start, piece, looks, frames in zip(
                self.starts, self.run, self.looks, self.frames):
            here = np.array(sorted(looks))
            for s in here:
                if s not in frames:
                    frames[s] = piece.frame(piece.at(s))
            at.append(start + here)
            rows += [frames[s].place for s in here]
            ways += [frames[s].way for s in here]
            steps = np.diff(here)
            weights.append((np.append(steps, 0.0) + np.append(0.0, steps))
                           / 2.0)
            # how far the piece goes on, back and ahead
            ahead.append(np.column_stack((here, piece.length - here)))
        return _Places(
            np.minimum(np.concatenate(at) / self.size, 1.0),
            (np.array(rows) - self.origin) / self.size, np.array(ways),
            np.sqrt(np.concatenate(weights) / self.size)[:, None],
            np.concatenate(ahead) / self.size)


class _Places:
    """Places of the old curve: the length up to each, the place itself, the
    direction there, its weight, and how far the piece goes on both ways."""

    def __init__(self, at, rows, ways, weights, ahead):
        self.at, self.rows, self.ways = at, rows, ways
        self.weights, self.ahead = weights, ahead

    def off(self, rows):
        """How far rows are from the curve next to their own places."""
        arm = rows - self.rows
        along = np.einsum("ij,ij->i", arm, self.ways)
        square = np.einsum("ij,ij->i", arm, arm)
        # the foot moves along the piece, but not past its end
        low, high = -self.ahead[:, 0], self.ahead[:, 1]
        slid = np.clip(along, low, high)
        return np.sqrt(np.maximum(square - 2 * along * slid + slid ** 2, 0.0))


def _bounds(knots, start, end, size):
    """({number: pole} that the ends ask for). start, end: (Frame, how many
    derivatives of it count), in the unit of _Old."""
    poles, count = {}, len(knots) - _DEGREE - 1
    for frame, order, way, number in (
            (start, start[1], 1, lambda n: n),
            (end, end[1], -1, lambda n: count - 1 - n)):
        place, direction, bend = frame[0]
        spans = (knots[6] - knots[0], knots[7] - knots[0]) if way > 0 else \
            (knots[-1] - knots[-7], knots[-1] - knots[-8])
        poles[number(0)] = place
        first = direction * way
        if order >= 1:
            poles[number(1)] = place + first * spans[0] / 5.0
        if order >= 2:
            second = first + bend * size * spans[0] / 4.0
            poles[number(2)] = poles[number(1)] + second * spans[1] / 5.0
    return poles


class _Spline:
    """Splines on given spans, from close to smooth."""

    def __init__(self, old, places, cuts, start, end):
        self.old, self.places = old, places
        self.knots = np.concatenate(([0.0] * _DEGREE, cuts, [1.0] * _DEGREE))
        self.rows = basis(self.knots, places.at, 0, _DEGREE)
        fixed = _bounds(self.knots, start, end, old.size)
        count = self.rows.shape[1]
        self.free = np.array([n for n in range(count) if n not in fixed])
        self.poles = np.zeros((count, 3))
        for n, pole in fixed.items():
            self.poles[n] = pole
        self.weights = places.weights

    def _equations(self):
        return self.rows[:, self.free] * self.weights, \
            (self.places.rows - self.rows @ self.poles) * self.weights

    def _closest(self):
        poles = self.poles.copy()
        poles[self.free] = np.linalg.lstsq(
            *self._equations(), rcond=None)[0]
        return self.places.off(self.rows @ poles)

    def follow(self, limit):
        """How far the spline that follows best is from each place."""
        off = self._closest()
        if limit < off.max() <= _NEARLY * limit:
            usual, first = self.weights, off
            for _ in range(_BALANCED):  # more weight to what is further off
                self.weights = self.weights * np.sqrt(
                    off / off.max() + 1e-3)[:, None]
                self.weights /= np.linalg.norm(self.weights)
                off = self._closest()
                if off.max() <= limit:
                    return off
            self.weights, off = usual, first
        return off

    def weigh(self):
        """Get ready to weigh smoothness against distance: both are made
        diagonal at once, so that each weight is quick to try."""
        cuts = self.knots[_DEGREE:-_DEGREE]
        middle, half = (cuts[1:] + cuts[:-1]) / 2, np.diff(cuts) / 2
        at = np.concatenate([middle + g * half for g, _w in _GAUSS])
        weight = np.sqrt(np.concatenate([w * half for _g, w in _GAUSS]))
        self.turns = basis(self.knots, at, 3, _DEGREE) * weight[:, None]
        one, goal = self._equations()
        two = self.turns[:, self.free]
        scale = np.linalg.norm(one) / np.linalg.norm(two)
        mixed, back = np.linalg.qr(np.vstack((one, two * scale)))
        one, two = mixed[:len(one)], mixed[len(one):]
        _u, rough, turn = np.linalg.svd(two, full_matrices=True)
        self.rough = np.append(rough, np.zeros(len(turn) - len(rough)))
        self.close = np.linalg.norm(one @ turn.T, axis=0)
        self.near = turn @ (one.T @ goal)
        self.calm = turn @ (two.T @ (-self.turns @ self.poles * scale))
        self.back = np.linalg.solve(back, turn.T)

    def solved(self, power):
        """(poles, largest distance from the places, unevenness) for a
        weight of smoothness, as a power of ten."""
        weight = 10.0 ** power
        share = self.close ** 2 + weight * self.rough ** 2
        poles = self.poles.copy()
        poles[self.free] = self.back @ (
            (self.near + weight * self.calm) / share[:, None])
        return (poles, self.places.off(self.rows @ poles).max(),
                np.linalg.norm(self.turns @ poles) ** 2)

    def smoothest(self, limit):
        """(poles, unevenness) of the smoothest one within the limit. Where
        being further off would hardly make it smoother, it is closer."""
        def highest(good, low, high):
            """Up to which weight something is so, above low."""
            for _ in range(20):
                middle = (low + high) / 2
                low, high = (middle, high) if good(self.solved(middle)) \
                    else (low, middle)
            return low
        top = _STIFF
        if self.solved(top)[1] > limit:
            top = highest(lambda found: found[1] <= limit, _LOOSE, _STIFF)
        enough = (1.0 + _HARDLY) * self.solved(top)[2]
        top = min(top, highest(lambda found: found[2] > enough,
                               _LOOSE, top) + 0.01)
        poles, off, uneven = self.solved(top)
        if off > limit:
            poles, _off, uneven = self.solved(_LOOSE)
        return poles, uneven

    def piece(self, poles):
        size = self.old.size
        cuts = self.knots[_DEGREE:-_DEGREE]
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots(
            [vector(p * size + self.old.origin) for p in poles],
            [_DEGREE + 1] + [1] * (len(cuts) - 2) + [_DEGREE + 1],
            [float(t * size) for t in cuts], False, _DEGREE)
        return Piece(curve, 0.0, curve.LastParameter, even=True)


def _able(old, start, end, limit):
    """Splines with enough spans to follow the old curve: one that just
    does, and one that could follow more closely."""
    cuts, places = np.linspace(0.0, 1.0, _FIRST + 1), old.places()
    # an end may have to lie beside the old curve
    beside = max(np.linalg.norm(side[0].place - row) for side, row in (
        (start, places.rows[0]), (end, places.rows[-1])))
    goals = [max(share * limit, 1.1 * beside) for share in _CLOSE]
    while True:
        spline = _Spline(old, places, cuts, start, end)
        off = spline.follow(goals[0])
        if off.max() <= goals[0]:
            yield spline
            while goals and off.max() <= goals[0]:
                goals.pop(0)
            if not goals:
                return
        spans = np.unique(np.clip(np.searchsorted(
            cuts, places.at[off > goals[0]], side="right") - 1,
            0, len(cuts) - 2))
        cuts = np.sort(np.concatenate(
            (cuts, (cuts[spans] + cuts[spans + 1]) / 2)))
        if len(cuts) > _MOST or np.diff(cuts).min() < _THINNEST:
            return
        old.look_closer(cuts)
        places = old.places()


def faired(run, start, end, deviation, ground=None):
    """(new pieces, largest deviation, its place) for a run of pieces.
    start, end: (Frame, number of derivatives to keep there)."""
    old = _Old(run)

    def own(side):
        frame, order = side
        return (Frame((frame.place - old.origin) / old.size, *frame[1:]),
                order)
    limit = 0.98 * deviation / old.size
    best, least = None, math.inf
    for spline in _able(old, own(start), own(end), limit):
        spline.weigh()
        poles, uneven = spline.smoothest(limit)
        if uneven < _SMOOTHER * least:
            best, least = (spline, poles), uneven
    if best is None:
        raise TooClose()
    spline, poles = best
    for _ in range(8):
        new = [spline.piece(poles)]
        if ground is not None:
            a, b = new[0].frame(new[0].first), new[0].frame(new[0].last)
            new = ground.laid(new[0], a, b)
            if new is None:
                raise TooClose()
        off, where = apart(new, run, _LOOKS)
        if off <= deviation + 1e-9:
            return new, off, where
        limit *= 0.97 * deviation / off
        poles, _uneven = spline.smoothest(limit)
    raise TooClose()


def around(run, deviation):
    """Where a closed curve that is to be smooth all around is best begun:
    the Frame, at the start of the run, of a smooth curve that goes on over
    the joint."""
    whole = sum(p.length for p in run)
    before, after = [], []
    for pieces, out, turn in ((run[::-1], before, True), (run, after, False)):
        left = 0.3 * whole
        for p in pieces:
            if left <= 0.0:
                break
            part = p if p.length <= left else p.part(
                p.at(p.length - left), p.last) if turn else p.part(
                    p.first, p.at(left))
            out.append(part)
            left -= p.length
    long = before[::-1] + after
    sides = [(p.frame(t), 0) for p, t in ((long[0], long[0].first),
                                          (long[-1], long[-1].last))]
    new, _off, _where = faired(long, *sides, deviation)
    piece = new[0]
    return piece.frame(piece.foot(
        App.Vector(*run[0].frame(run[0].first).place),
        0.5 * (piece.first + piece.last))[1])


# -- a whole chain ---------------------------------------------------------


class _Stretch:
    """Pieces between two places that hold the curve: what is kept as it is,
    or a run that becomes one smooth curve. start, end: (Frame, how many
    derivatives stay), or None all around a closed curve."""

    def __init__(self, piece, kept):
        self.run, self.kept = [piece], kept
        self.start = self.end = None


def _parts(piece, kept):
    """[(part of a piece, whether it is kept)]; a single kept point only
    divides it."""
    out, here = [], 0.0
    least = 1e-9 * piece.length
    for low, high in sorted(kept):
        if low - here > least:
            out.append((piece.part(piece.at(here), piece.at(low)), False))
        if high - max(low, here) > least:
            out.append((piece.part(piece.at(max(low, here)),
                                   piece.at(high)), True))
        here = max(here, high)
    if piece.length - here > least or not out:
        out.append((piece.part(piece.at(here), piece.last), False))
    return out


def _stretches(chain, limits, kept, ends, out):
    """The chain as stretches, with what holds each of them."""
    items = []          # (part, kept, piece number, first of its piece?)
    for i, piece in enumerate(chain.pieces):
        for n, (part, held) in enumerate(_parts(piece, kept[i])):
            items.append((part, held, i, n == 0))
    count = len(items)

    def own(part, at_end):
        return part.frame(part.last if at_end else part.first)

    def joint(n):
        """How item n and the next one hold each other: (end of the one,
        start of the other), or None where the curve runs through."""
        (a, a_held, i, _f), (b, b_held, k, first) = \
            items[n], items[(n + 1) % count]
        one, two = own(a, True), own(b, False)
        if not first:
            return (one, 2), (two, 2)
        breach = chain.breach(i, k)
        place = a.curve.value(a.last)
        a_held = a_held or any(high > chain.pieces[i].length - 1e-9
                               for _low, high in kept[i])
        b_held = b_held or any(low < 1e-9 for low, _high in kept[k])
        held = a_held and b_held
        share = 0.0 if held else 1.0 if a_held or b_held else 0.5
        if breach.gap * share > limits.deviation or held and breach.kind:
            kind = out.left if held else out.failed
            kind.append((place, breach, None if held else breach.gap * share))
            return (one, 1), (two, 1)
        if breach.gap:
            middle = one.place if a_held else two.place if b_held else \
                (one.place + two.place) / 2.0
            one, two = (frame._replace(place=middle) for frame in (one, two))
        if limits.leaves(breach):
            out.left.append((place, breach, None))
            return (one, 1), (two, 1)
        if breach.kind:
            out.removed[breach.kind] += 1
            out.spots.append(place)
        if a_held:
            return (one, 2), (one, 2)
        if b_held:
            return (two, 2), (two, 2)
        return None
    stretches = []
    for n, (part, held, _i, _first) in enumerate(items):
        before = joint(n - 1) if n else None
        if n and before is None:
            stretches[-1].run.append(part)
            continue
        if before:
            stretches[-1].end = before[0]
        stretches.append(_Stretch(part, held))
        if before:
            stretches[-1].start = before[1]
    if not chain.closed:
        stretches[0].start = own(items[0][0], False), ends[0]
        stretches[-1].end = own(items[-1][0], True), ends[1]
        return stretches
    last = joint(count - 1)
    if last:
        stretches[-1].end, stretches[0].start = last
    elif len(stretches) > 1:    # it runs on over the start
        over = stretches.pop()
        stretches[0].run = over.run + stretches[0].run
        stretches[0].start = over.start
    return stretches


def _exact(stretch):
    """Whether there is nothing to gain: lines and arcs without a break."""
    run = stretch.run
    if any(isinstance(p.curve, (Part.BSplineCurve, Part.BezierCurve,
                                Part.OffsetCurve)) for p in run):
        return False
    joints = zip(run, run[1:] + run[:1] if stretch.start is None else run[1:])
    if any(Break(a.frame(a.last), b.frame(b.first),
                 min(a.length, b.length)).kind for a, b in joints):
        return False
    return stretch.start is None or not any(Break(
        side[0], own, run[0].length).kind for side, own in (
            (stretch.start, run[0].frame(run[0].first)),
            (stretch.end, run[-1].frame(run[-1].last))))


def _from_the_middle(run):
    """A closed run that begins in the middle of its longest piece."""
    n = max(range(len(run)), key=lambda i: run[i].length)
    piece = run[n]
    middle = piece.at(piece.length / 2.0)
    return [piece.part(middle, piece.last), *run[n + 1:], *run[:n],
            piece.part(piece.first, middle)]


def _all_around(run, deviation, ground):
    """What faired() gives, for a closed curve that is smooth everywhere."""
    for share in _BEGIN:
        try:
            begin = around(run, share * deviation), 2
            return faired(run, begin, begin, deviation, ground)
        except TooClose:
            continue
    raise TooClose()


def fair(chain, limits, kept, ends, ground=None):
    """The chain with every stretch between two corners made one smooth
    curve. ends: how many derivatives stay at the start and at the end.
    Raises TooClose."""
    out = Outcome(chain.closed)
    for stretch in _stretches(chain, limits, kept, ends, out):
        if stretch.kept or _exact(stretch):
            out.pieces += stretch.run
            continue
        run, start, end = stretch.run, stretch.start, stretch.end
        if start is None:
            run = _from_the_middle(run)
            new, off, where = _all_around(run, limits.deviation, ground)
        else:
            new, off, where = faired(run, start, end, limits.deviation,
                                     ground)
        out.pieces += new
        out.deviates(off, where)
        out.fresh += 1
        out.bends(new, max(
            np.linalg.norm(p.frame(p.at(s * p.length)).bend)
            for p in run for s in (0.0, 0.25, 0.5, 0.75, 1.0)))
    return out


def enough(chain, limits, kept, ends, ground=None):
    """A deviation that does allow it, or None if none is found."""
    def does(deviation):
        more = Limits(limits.level, deviation, limits.gap, limits.angle,
                      limits.jump)
        try:
            return not fair(chain, more, kept, ends, ground).failed
        except TooClose:
            return False
    low = limits.deviation
    for factor in (1.5, 2.5, 5.0, 12.0, 40.0, 150.0):
        high = rounded_up(factor * limits.deviation)
        if does(high):
            break
        low = high
    else:
        return None
    for _ in range(2):      # not more than it takes
        middle = rounded_up(math.sqrt(low * high))
        if not low < middle < high:
            break
        low, high = (low, middle) if does(middle) else (middle, high)
    return high
