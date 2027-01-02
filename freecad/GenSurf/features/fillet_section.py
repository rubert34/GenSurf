"""The section of a curvature-continuous fillet: a true arc in the middle,
and on both sides a lead-in, along which the curvature goes from that of
the face to that of the arc.

Everything lies in the plane of the section. It starts at 0, 0 in the
direction x and turns left, by ``turn``; it touches the faces where a ball
of radius ``ball`` does. Curvatures are positive towards the ball.

The curvature along a lead-in is a smooth step (3t² - 2t³): flat where it
leaves the face and where it reaches the arc, so a curvature comb has no
corners. For a given angle, ball and middle radius there is one such
section: the lengths of its three parts follow.
"""

import numpy as np

from .smooth import basis

DEGREE = 5          # of the curves that stand for a section
LEAST_ARC = 0.1     # of the turn: what is left of the arc at the least

_X, _W = np.polynomial.legendre.leggauss(16)
_X, _W = (_X + 1.0) / 2.0, _W / 2.0


class Sections:
    """One section per row of turn, ball, radius, before and after (the
    curvatures of the two faces).

    lengths: of the three parts; radius: of the arc, larger than asked
    where the angle is too sharp to leave ``LEAST_ARC`` of it."""

    def __init__(self, turn, ball, radius, before, after):
        self.turn, self.ball, radius, self.before, self.after = (
            np.array(x, float) for x in np.broadcast_arrays(
                np.atleast_1d(turn), ball, radius, before, after))
        self.middle = 1.0 / radius
        lead = np.clip(self.ball * self.middle - 1.0, 0.02, 0.9)
        each = lead * self.turn / self.middle
        arc = (1.0 - lead) * self.turn / self.middle
        self.lengths = np.stack((each, arc, each), axis=1)
        self.solved = self._solve(False)
        short = ~self.solved | (
            self.lengths[:, 1] * self.middle < LEAST_ARC * self.turn)
        if short.any():
            self.middle[short] = 1.6 / self.ball[short]
            part = 0.9 * self.turn[short] / self.middle[short]
            self.lengths[short] = np.stack((
                part, LEAST_ARC * self.turn[short] / self.middle[short],
                part), axis=1)
            self.solved = self._solve(short) | (self.solved & ~short)
        self.solved &= (self.lengths > 0).all(axis=1)
        self.short = short
        self.radius = 1.0 / self.middle

    def _unknowns(self, x, short):
        """(lengths, curvature of the arc) from the three unknowns."""
        middle = np.where(short, x[:, 1], self.middle)
        arc = np.where(short, LEAST_ARC * self.turn / middle, x[:, 1])
        return np.stack((x[:, 0], arc, x[:, 2]), axis=1), middle

    def _misses(self, x, short):
        lengths, middle = self._unknowns(x, short)
        ends, heading = self._walk(lengths, middle)
        goal = self.ball[:, None] * np.stack(
            (np.sin(self.turn), 1.0 - np.cos(self.turn)), axis=1)
        return np.column_stack((
            (ends - goal) / self.ball[:, None], heading - self.turn))

    def _solve(self, short):
        """Newton's method, all sections at once."""
        short = np.broadcast_to(short, self.turn.shape)
        x = self.lengths.copy()
        x[short, 1] = self.middle[short]
        with np.errstate(all="ignore"):
            for _round in range(40):
                miss = self._misses(x, short)
                slopes = np.empty(x.shape + (3,))
                for i in range(3):
                    step = 1e-6 * np.abs(x[:, i]) + 1e-12
                    moved = x.copy()
                    moved[:, i] += step
                    slopes[:, :, i] = (self._misses(moved, short)
                                       - miss) / step[:, None]
                bad = ~np.isfinite(slopes).all(axis=(1, 2)) | ~np.isfinite(
                    miss).all(axis=1)
                slopes[bad], miss[bad] = np.eye(3), 0.0
                try:
                    change = np.linalg.solve(slopes, miss[:, :, None])[..., 0]
                except np.linalg.LinAlgError:
                    break
                most = np.max(np.abs(change) / np.abs(x), axis=1)
                x -= change * np.minimum(1.0, 0.5 / np.maximum(
                    most, 1e-30))[:, None]
                if most.max() < 1e-13:
                    break
            left = np.abs(self._misses(x, short)).max(axis=1)
        self.lengths, self.middle = self._unknowns(x, short)
        return np.isfinite(left) & (left < 1e-9)

    def _walk(self, lengths, middle):
        """(end point, heading there) of sections with these lengths."""
        at = np.zeros((len(middle), 2))
        heading = np.zeros(len(middle))
        for part in range(3):
            angles = self._heading(part, _X[None, :], lengths, middle)
            turned = heading[:, None] + angles
            at = at + lengths[:, part, None] * np.stack(
                (np.cos(turned) @ _W, np.sin(turned) @ _W), axis=1)
            heading = heading + self._heading(
                part, np.ones((1, 1)), lengths, middle)[:, 0]
        return at, heading

    def _heading(self, part, t, lengths, middle):
        """How far part has turned at t (0 to 1)."""
        length, middle = lengths[:, part, None], middle[:, None]
        if part == 1:
            return length * middle * t
        face = (self.before if part == 0 else self.after)[:, None]
        rise = t ** 3 - t ** 4 / 2.0
        if part == 0:
            return length * (face * t + (middle - face) * rise)
        return length * (middle * t + (face - middle) * rise)

    def at(self, shares):
        """(points, headings, curvatures) at shares of the length of each
        section: (section, share, 2) and twice (section, share)."""
        count = (len(self.turn), len(shares))
        point, heading = np.zeros(count + (2,)), np.zeros(count)
        bend = np.zeros(count)
        left = self.lengths.sum(axis=1)[:, None] * np.asarray(shares, float)
        for part in range(3):
            length = self.lengths[:, part, None]
            t = np.clip(left / length, 0.0, 1.0)
            here = (left >= 0.0) if part == 0 else (left > 0.0)
            left = left - length
            angles = heading[:, :, None] + self._heading(
                part, (t[:, :, None] * _X).reshape(count[0], -1),
                self.lengths, self.middle).reshape(count + (-1,))
            point = point + (t * length)[:, :, None] * np.stack(
                (np.cos(angles) @ _W, np.sin(angles) @ _W), axis=2)
            heading = heading + self._heading(
                part, t, self.lengths, self.middle)
            step = t * t * (3.0 - 2.0 * t)
            start = self.before if part == 0 else self.middle
            end = self.after if part == 2 else self.middle
            bend = np.where(here, start[:, None] + (
                end - start)[:, None] * step, bend)
        return point, heading, bend


class Outcome:
    """What the sections of a fillet turned out to be. wider: how much
    larger the ball is than the arc; founds: its ``Sections``."""

    wider = 1.0
    founds = ()
    #: the largest angle (degrees) and jump in curvature (share of that of
    #: the arc) along the contact lines
    angle = bend = 0.0

    @property
    def radii(self):
        """(least, most) radius of the arcs"""
        every = np.concatenate([f.radius for f in self.founds])
        return every.min(), every.max()

    @property
    def exceeded(self):
        """(asked, made) where the arc is larger than asked, if it is"""
        asked = np.concatenate([f.ball for f in self.founds]) / self.wider
        made = np.concatenate([f.radius for f in self.founds])
        worst = int(np.argmax(made / asked))
        return (asked[worst], made[worst]) \
            if made[worst] > asked[worst] * 1.001 else None

    @property
    def arcs(self):
        """(least, most) share of the turn that the arc takes"""
        every = np.concatenate([f.lengths[:, 1] * f.middle / f.turn
                                for f in self.founds])
        return every.min(), every.max()


class Quintics:
    """Sections as B-splines that share their knots: a quintic for each
    lead-in and one for the arc, or more if that is not close enough."""

    _WITHIN = 5e-5      # of the radius: from the exact section
    _BEND = 0.005       # of the curvature of the arc: same

    def __init__(self, found):
        for count in (1, 2, 3, 4):
            self._split(found, count)
            if self._close_enough(found):
                break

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

    def poles(self, found):
        """Control points within the planes: the point, direction and
        curvature of each section at the breaks."""
        point, heading, bend = found.at(self.breaks)
        size = found.lengths.sum(axis=1)[:, None, None]
        along = np.stack((np.cos(heading), np.sin(heading)), axis=2)
        aside = np.stack((-np.sin(heading), np.cos(heading)), axis=2)
        return np.einsum("pd,sdx->spx", self.inverse, np.concatenate((
            point, size * along, size ** 2 * bend[:, :, None] * aside),
            axis=1))

    def _close_enough(self, found):
        """Do the quintics follow the sections?"""
        shares = np.linspace(0.0, 1.0, 101)
        point, _heading, bend = found.at(shares)
        at, d1, d2 = (np.einsum("up,spx->sux", basis(
            self.knots, shares, order, DEGREE), self.poles(found))
            for order in range(3))
        mine = (d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]) \
            / np.linalg.norm(d1, axis=2) ** 3
        radius = found.radius[:, None]
        self.misses = (np.linalg.norm(at - point, axis=2) / radius).max(), \
            (np.abs(mine - bend) * radius).max()
        return self.misses[0] < self._WITHIN and self.misses[1] < self._BEND
