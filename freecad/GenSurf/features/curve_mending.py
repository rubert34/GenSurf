"""Breaks of a curve taken out one by one, the rest left exactly as it is.

Around a break, a short stretch of both pieces makes way for one polynomial
of degree 5 that starts and ends with the place, the direction and the
curvature of what stays. Of all curves that do so, it is the one whose
curvature changes least. The stretch is as long as the largest deviation
allows, because a longer one bends more gently, but at most a third of a
piece: every piece keeps its middle.

A gap at a corner that stays is closed by making both pieces longer or
shorter until they meet, which changes nothing else. Where they would not
meet, both ends are led to the middle of the gap. Pieces shorter than the
largest gap count as part of the break they lie in.
"""

import math

import numpy as np

import Part

from .base import KERNEL_ERRORS, GenSurfError
from .continuation import grown_curve
from .curve_chain import (ANGLE, GAP, JUMP, Break, Frame, Piece, apart,
                          roughly_apart, vector)

_SHARE = 1.0 / 3.0  # of a piece, that may change at either end
_LOPSIDED = 1.5     # times as far to one side of a break as to the other:
                    # beyond, the curve would bend both ways
_SHORT = 0.01       # mm: no stretch is made shorter than this on each side
_SMALL = 1e-3       # of the whole curve: the same for a small one
_MEET = 1e-9        # mm
_ROUNDING = 1e-9    # mm: what a deviation may be over the largest
_LOOKS = 48         # places looked at for the deviation that is told


def quintic(start, end, length):
    """The curve of degree 5 between two frames."""
    a, b = length / 5.0, length ** 2 / 20.0
    one, last = start.place + a * start.way, end.place - a * end.way
    poles = [start.place, one, 2 * one - start.place + b * start.bend,
             2 * last - end.place + b * end.bend, last, end.place]
    line = end.place - start.place
    far = np.linalg.norm(line)
    if far > 0.0:
        off = np.array(poles) - start.place
        if np.linalg.norm(off - np.outer(off @ line, line) / far ** 2,
                          axis=1).max() < 1e-10:
            return Piece(Part.Line(vector(start.place), vector(end.place)),
                         0.0, far)
    curve = Part.BezierCurve()
    curve.setPoles([vector(p) for p in poles])
    return Piece(curve.toBSpline(), 0.0, 1.0, even=True)


class Limits:
    """What the user asks for. level: 0 position, 1 tangent, 2 curvature."""

    def __init__(self, level, deviation, gap, angle, jump):
        self.level, self.deviation = level, deviation
        self.gap, self.angle, self.jump = gap, angle, jump

    def wants(self, breach):
        """Whether the joint is to become smooth."""
        if self.level >= 1 and breach.angle <= self.angle and \
                breach.kind in (GAP, ANGLE):
            return True
        return self.level >= 2 and breach.kind == JUMP and \
            breach.jump <= self.jump

    def leaves(self, breach):
        """What a joint keeps on purpose: an angle or a jump too large."""
        if self.level >= 1 and breach.angle > max(self.angle, 1e-3):
            return ANGLE
        if self.level >= 2 and breach.kind == JUMP and \
                breach.jump > self.jump:
            return JUMP
        return None


class Mended:
    """One joint put right: the curves that now lie between piece i, which
    ends at `last`, and piece k, which starts at `first`."""

    def __init__(self, i, k, last, first, between, off, where):
        self.i, self.k, self.last, self.first = i, k, last, first
        self.between = between      # pieces
        self.off, self.where = off, where


class Mender:
    """Mends the joints of a chain. kept: for each piece, the stretches
    that must not change, as lengths from its start. ground: what the curve
    lies on, or None."""

    def __init__(self, chain, limits, kept, ground=None):
        self.chain, self.limits = chain, limits
        self.kept, self.ground = kept, ground
        self.short = min(_SHORT, _SMALL * chain.length)

    # -- room -----------------------------------------------------------

    def _room(self, i, at_end):
        """How much of a piece may change at one of its ends."""
        piece = self.chain.pieces[i]
        room = _SHARE * piece.length
        for low, high in self.kept[i]:
            room = min(room, piece.length - high if at_end else low)
        return room if room > 1e-3 * self.short else 0.0

    def _run(self, i, last, k, first, between):
        """What lies between two places, as it was."""
        pieces = self.chain.pieces
        a, b = pieces[i], pieces[k]
        run = []
        if last != a.last:
            run.append(a.part(last, a.last))
        run += [pieces[n] for n in between]
        if first != b.first:
            run.append(b.part(b.first, first))
        return run

    # -- the ways to mend a joint -----------------------------------------

    def smoothed(self, i, k, between=()):
        """(Mended or None, the deviation it takes)"""
        pieces = self.chain.pieces
        a, b = pieces[i], pieces[k]
        left, right = self._room(i, True), self._room(k, False)
        most = max(left, right)
        if min(left, right) > 0.0:  # across a gap, both sides alike
            most = min(most, min(left, right) * (
                _LOPSIDED if self.chain.breach(i, k).gap < _MEET else 1.0))
        if most <= 0.0:
            return None, None
        inner = sum(pieces[n].length for n in between)
        spots = {}

        def bent(share):
            last = a.at(a.length - min(left, share * most))
            first = b.at(min(right, share * most))
            start, end = a.frame(last), b.frame(first)
            length = a.length - a.before(last) + inner + b.before(first)
            length = max(length, float(np.linalg.norm(
                end.place - start.place)))
            made = [quintic(start, end, length)]
            if self.ground is not None:
                made = self.ground.laid(made[0], start, end)
                if made is None:
                    return math.inf
            old = self._run(i, last, k, first, between)
            spots[share] = last, first, made, old
            return roughly_apart(made, old)

        def measured(share):
            """What a share gives, looked at closely; None if nothing."""
            if share not in spots and math.isinf(bent(share)):
                return None
            last, first, made, old = spots[share]
            return Mended(i, k, last, first, made, *apart(made, old, _LOOKS))

        least = min(1.0, self.short / most)
        allowed = limit = self.limits.deviation
        for _ in range(5):
            share, _off = _largest(bent, limit, least)
            if share is None:
                break
            found = measured(share)
            if found.off <= allowed + _ROUNDING:
                return found, found.off
            floor = bent(least)     # no stretch takes less than this
            if floor >= min(allowed, found.off):
                break
            limit = floor + 0.95 * (limit - floor) * (
                allowed - floor) / (found.off - floor)
        found = measured(least)
        if found is None:
            return None, math.inf
        return (found if found.off <= allowed + _ROUNDING else None), \
            found.off

    def closed(self, i, k):
        """A gap closed where the angle stays."""
        return self._meeting(i, k) or self._led_together(i, k)

    def continued(self, i, k):
        """A gap between two parts of one line or arc: one goes on up to
        the other."""
        if self.ground is not None:
            return None
        pieces = self.chain.pieces
        for from_i in (True, False):
            piece, other = (pieces[i], pieces[k]) if from_i else \
                (pieces[k], pieces[i])
            if not self._room(i if from_i else k, from_i):
                continue
            goal = other.first if from_i else other.last
            point = other.curve.value(goal)
            end = piece.last if from_i else piece.first
            long = self._longer(piece, end, 2.0 * self.limits.deviation)
            if long is None:
                continue
            far, t = long.foot(point, end)
            if far > _MEET or (t - end) * piece.sign * (
                    1 if from_i else -1) <= 0:
                continue
            end_frame, goal_frame = long.frame(t), other.frame(goal)
            if Break(end_frame, goal_frame, min(
                    piece.length, other.length)).kind:
                continue
            where = long.curve.value((end + t) / 2.0)
            off = min((where - p).Length for p in (
                point, piece.curve.value(end)))
            if off > self.limits.deviation + _ROUNDING:
                continue
            return Mended(i, k, t if from_i else pieces[i].last,
                          pieces[k].first if from_i else t, [], off, where)
        return None

    def _longer(self, piece, end, amount):
        """The piece, with its curve going on past one of its ends."""
        speed = piece.curve.getD1(end)[1].Length
        if speed < 1e-12:
            return None
        ahead = piece.sign if end == piece.last else -piece.sign
        beyond = end + ahead * amount / speed
        low, high = min(piece.low, beyond), max(piece.high, beyond)
        try:
            curve = grown_curve(piece.curve, low, high)
            return Piece(curve, *((low, high) if piece.sign > 0 else
                                  (high, low)))
        except (GenSurfError, *KERNEL_ERRORS):
            return None

    def _meeting(self, i, k):
        """Both pieces made longer or shorter until they meet."""
        if self.ground is not None or not (
                self._room(i, True) and self._room(k, False)):
            return None
        a, b = self.chain.pieces[i], self.chain.pieces[k]
        most = self.limits.deviation
        ends = a.last, b.first
        longer = [self._longer(p, t, 2.0 * most)
                  for p, t in zip((a, b), ends)]
        if None in longer:
            return None
        one, two = longer
        s, t = ends
        for _ in range(30):
            p, dp, _ddp = one.curve.getD2(s)
            q, dq, _ddq = two.curve.getD2(t)
            miss = p - q
            e, f, g = dp.dot(dp), dp.dot(dq), dq.dot(dq)
            det = e * g - f * f
            if det < 1e-6 * e * g:
                return None     # side by side: they meet nowhere near
            x, y = miss.dot(dp), miss.dot(dq)
            s, t = s - (g * x - f * y) / det, t - (f * x - e * y) / det
            if not (one.low <= s <= one.high and two.low <= t <= two.high):
                return None
        point = one.curve.value(s)
        if (point - two.curve.value(t)).Length > _MEET:
            return None
        offs = [(point - p.curve.value(u)).Length
                for p, u in zip((a, b), ends)]
        if max(offs) > most or max(offs) > _SHARE * min(a.length, b.length):
            return None
        return Mended(i, k, s, t, [], max(offs), point)

    def _led_together(self, i, k):
        """Both ends bent to the middle of the gap, each keeping its
        direction there."""
        a, b = self.chain.pieces[i], self.chain.pieces[k]
        left, right = self._room(i, True), self._room(k, False)
        ends = a.frame(a.last), b.frame(b.first)
        share = 0.5 if left and right else 0.0 if right else 1.0
        if not left and not right:
            return None
        middle = ends[0].place * share + ends[1].place * (1 - share) if \
            left and right else ends[1 if left else 0].place
        if self.ground is not None:
            middle = self.ground.place(middle)
        last, first, made, old = a.last, b.first, [], []
        if left:
            last = a.at(a.length - left)
            made.append((a.frame(last), Frame(middle, *ends[0][1:]), left))
            old.append([a.part(last, a.last)])
        if right:
            first = b.at(right)
            made.append((Frame(middle, *ends[1][1:]), b.frame(first), right))
            old.append([b.part(b.first, first)])
        between, worst = [], (0.0, None)
        for (start, end, length), before in zip(made, old):
            new = [quintic(start, end, length)]
            if self.ground is not None:
                new = self.ground.laid(new[0], start, end)
                if new is None:
                    return None
            between += new
            worst = max(worst, apart(new, before), key=lambda f: f[0])
        if worst[0] > self.limits.deviation + _ROUNDING:
            return None
        return Mended(i, k, last, first, between, *worst)


def _largest(measure, limit, least):
    """(the largest share, between least and 1, that stays within the
    limit, its deviation); (None, the deviation at the least) if none
    does."""
    off = measure(1.0)
    if off <= limit:
        return 1.0, off
    if least >= 1.0:
        return None, off
    low, high, good = None, (1.0, off), None
    power = 1.0
    for tried in range(16):
        share, off = high if low is None else low
        guess = share * (0.93 * limit / max(off, 1e-3 * limit)) ** (
            1.0 / power) if math.isfinite(off) else share / 4.0
        floor, ceiling = low[0] if low else least, high[0]
        if not floor * 1.0001 < guess < ceiling * 0.9999:
            guess = math.sqrt(floor * ceiling)
        if low is None and (guess <= least * 1.0001 or tried > 8):
            guess = least
        new = measure(guess)
        if new > 0.0 and math.isfinite(off) and guess != share and \
                new != off and math.isfinite(new):
            power = min(max(math.log(new / off) / math.log(guess / share),
                            0.5), 3.0)
        if new <= limit:
            low = good = guess, new
            if new > 0.85 * limit:
                break
        else:
            high = guess, new
            if guess == least:
                return None, new
        if low and high[0] / low[0] < 1.02:
            break
    return good if good else (None, measure(least))


class Outcome:
    """A chain after the work. left and failed: (place, Break, the deviation
    it would take) of the joints that stay as they were, on purpose or not.
    off, where: the largest deviation. radius: the tightest bend that is new,
    if it is tighter than what is next to it. fresh: how many whole curves
    are new."""

    def __init__(self, closed):
        self.closed = closed
        self.pieces, self.left, self.failed = [], [], []
        self.removed = {GAP: 0, ANGLE: 0, JUMP: 0}
        self.off, self.where, self.radius = 0.0, None, None
        self.fresh = 0
        self.spots = []             # where a break was taken out

    def deviates(self, off, where):
        if off > self.off:
            self.off, self.where = off, where

    def bends(self, between, beside):
        """Take note of new pieces, and of how they bend."""
        tightest = max((np.linalg.norm(p.frame(p.at(p.length * n / 32)).bend)
                        for p in between for n in range(33)), default=0.0)
        if tightest > 1.05 * beside + 1e-12 and (
                self.radius is None or 1.0 / tightest < self.radius):
            self.radius = 1.0 / tightest


def _tiny_groups(chain, most, kept):
    """Neighbours that are too short to count, as (piece before, pieces,
    piece after)."""
    count = len(chain.pieces)
    tiny = [p.length <= most and not kept[i]
            for i, p in enumerate(chain.pieces)]
    if all(tiny) or not any(tiny):
        return []
    start = tiny.index(False)
    order = [(start + n) % count for n in range(count)] if chain.closed \
        else list(range(count))
    groups, now, before = [], [], None
    for i in order + ([start] if chain.closed else []):
        if tiny[i]:
            now.append(i)
            continue
        if now and before is not None and \
                sum(chain.pieces[n].length for n in now) <= most:
            groups.append((before, tuple(now), i))
        now, before = [], i
    return groups


def _grown(piece):
    """A piece whose ends went past the ends of its curve."""
    return Piece(grown_curve(piece.curve, piece.low, piece.high),
                 piece.first, piece.last)


def mend(chain, limits, kept, ground=None):
    """The chain with its breaks taken out."""
    mender = Mender(chain, limits, kept, ground)
    pieces, out = chain.pieces, Outcome(chain.closed)
    breaches = {i: (k, chain.breach(i, k)) for i, k in chain.joints()}
    made, gone = {}, set()
    for i, group, k in _tiny_groups(
            chain, min(limits.gap, _SMALL * chain.length), kept):
        bad = [breaches[n][1] for n in (i, *group) if breaches[n][1].kind]
        across = Break(pieces[i].frame(pieces[i].last),
                       pieces[k].frame(pieces[k].first), 1.0)
        if limits.level < 1 or i == k or across.angle > limits.angle or \
                not any(b.kind != JUMP or limits.wants(b) for b in bad):
            continue
        found, _off = mender.smoothed(i, k, group)
        if found:
            made[i] = found
            out.spots.append(found.where)
            gone.update(group)
            for breach in bad:
                out.removed[breach.kind] += 1
    for i, (k, breach) in breaches.items():
        if i in made or i in gone or k in gone or not breach.kind:
            continue
        place = pieces[i].curve.value(pieces[i].last)
        why = limits.leaves(breach)
        if _held(mender, i, k):
            out.left.append((place, breach, None))
            continue
        found, needed = None, None
        if breach.kind == GAP:
            found = mender.continued(i, k)
        if found is None and limits.wants(breach):
            found, needed = mender.smoothed(i, k)
        elif found is None and breach.kind == GAP:
            found = mender.closed(i, k)
            needed = breach.gap / 2.0
        if found:
            made[i] = found
            out.spots.append(place)
            out.removed[breach.kind] += 1
        elif why is None and (breach.kind == GAP or limits.wants(breach)) \
                or breach.kind == GAP:
            out.failed.append((place, breach, needed))
        if why and (found or breach.kind != GAP):
            out.left.append((place, breach, None))
    _assemble(chain, made, gone, out)
    return out


def _held(mender, i, k):
    """Whether both sides of a joint must not change."""
    return not (mender._room(i, True) or mender._room(k, False)) and bool(
        mender.kept[i] or mender.kept[k])


def _assemble(chain, made, gone, out):
    first = [p.first for p in chain.pieces]
    last = [p.last for p in chain.pieces]
    for found in made.values():
        last[found.i], first[found.k] = found.last, found.first
    for i, piece in enumerate(chain.pieces):
        if i in gone:
            continue
        whole = out.pieces[-1] if out.pieces else None
        if whole is not None and i - 1 not in made and i - 1 not in gone \
                and whole.curve is piece.curve and whole.last == first[i]:
            out.pieces.pop()    # one curve, as it was
            out.pieces.append(Piece(piece.curve, whole.first, last[i]))
        else:
            out.pieces.append(Piece(piece.curve, first[i], last[i]))
        if i in made:
            found = made[i]
            out.pieces += found.between
            out.deviates(found.off, found.where)
            a, b = chain.pieces[i], chain.pieces[found.k]
            out.bends(found.between, max(
                np.linalg.norm(p.frame(p.at(s * p.length)).bend)
                for p in (a, b) for s in (0.0, 0.5, 1.0)))
    out.pieces = [
        _grown(p) if isinstance(p.curve, Part.BSplineCurve) and (
            p.low < p.curve.FirstParameter or p.high > p.curve.LastParameter)
        and not p.curve.isPeriodic() else p for p in out.pieces]
