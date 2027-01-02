"""The curve in space that looks like one curve along one direction, and like
another one along another.

Both pictures show how high a place lies along the axis square to the two
directions. So a place of the one curve and a place of the other belong
together when their heights are the same, and the two of them say where the
place in space is. Each leg of the one picture (see seen_curve.py) is paired
with each leg of the other: where their heights overlap there is a branch of
the result. Branches that end at the same pair of places are joined to
chains; where four of them meet, two chains cross and both go straight on.

Where one picture runs level and the other crosses that height, the result
is a straight line along the other direction. Where both do, nothing says
how the curve goes: a straight line joins what comes before and after.

A branch is drawn exactly where one of the two legs is straight (then it is
the other curve, sheared: a line, a circle, an ellipse or the spline with
other poles), and where two circles or two splines rise alike. All others
are drawn as a spline, with more places until it is within FIT of both
pictures everywhere between them.
"""

import math
from collections import defaultdict, namedtuple

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError
from .seen_curve import Conic, Straight, View, level_out

FIT = 1e-5          # mm: how closely a curve is drawn
_ROUND = 1e-6       # of its size, where that is less
_NEAR = 1e-6        # mm: heights this close are the same one
_LEAST = math.sin(math.radians(0.1))    # directions closer than this
_STEEP = 1e4        # a line steeper than this is no way to shear a curve
_MOST = 1500        # places that carry one edge
_CHECKED = np.array((0.2, 0.5, 0.8))    # of the way from one to the next
_ALIKE = 1e-9       # of its size: two curves that rise alike


Branch = namedtuple("Branch", "i j low high")
#: a place where a branch ends. a, b: a node or a leg of each view; after:
#: whether the branch lies after that place, for each
Site = namedtuple("Site", "a b after height")


class Space:
    """Places in space from a height and two distances across."""

    def __init__(self, along1, along2, up):
        self.up = up
        self.one = along2 / (along2 @ np.cross(along1, up))
        self.two = along1 / (along1 @ np.cross(along2, up))

    def place(self, seen1, seen2):
        """Rows (height, across) of the first picture and of the second,
        whose own height is the same but for a rounding error."""
        return np.outer(seen1[:, 0], self.up) + np.outer(
            seen1[:, 1], self.one) + np.outer(seen2[:, 1], self.two)


def common_axis(along1, along2):
    """The axis that both pictures show in its true length."""
    up = np.cross(along1, along2)
    size = np.linalg.norm(up)
    if size < _LEAST:
        raise GenSurfError(
            "views-parallel", "both curves are seen from the same side: the "
            "two directions are parallel"
            + ("" if size < 1e-9 else Words(
                " but for {:.2g}°",
                math.degrees(math.asin(size))))
            + ". Pick another direction for one of them, or a curve in "
            "another plane", ("Direction1", "Direction2"))
    return up / size * (1.0 if up[np.abs(up).argmax()] > 0 else -1.0)


class Crossing:
    """All curves that fit one wire seen along one direction and another
    along another: chains, lists of (branch, upwards?)."""

    def __init__(self, wire1, wire2, along1, along2):
        up = common_axis(along1, along2)
        self.space = Space(along1, along2, up)
        size = max(w.BoundBox.DiagonalLength for w in (wire1, wire2))
        self.near = min(_NEAR, max(1e-7 * size, 1e-10))
        self.fit = min(FIT, max(_ROUND * size, 1e-9))
        self.views = []
        for wire, along, name in ((wire1, along1, "Curve1"),
                                  (wire2, along2, "Curve2")):
            try:
                self.views.append(View(wire, along, up, self.near))
            except GenSurfError as err:
                which = "first" if name == "Curve1" else "second"
                raise GenSurfError(err.key, Words(
                    "the {} curve: {}",
                    which, err.message), (name,))
        level_out(self.views, self.near)
        self.chains = self._chains()

    # -- which legs belong together ---------------------------------------

    def _chains(self):
        one, two = self.views
        branches, sites = [], defaultdict(list)
        for i, p in enumerate(one.legs):
            for j, q in enumerate(two.legs):
                low, high = max(p.low, q.low), min(p.high, q.high)
                if high <= low:
                    continue
                branches.append(Branch(i, j, low, high))
                for top in (False, True):
                    site = self.site(branches[-1], top)
                    sites[site.a, site.b, site.height].append(
                        ((len(branches) - 1, top), site.after))
        links = {}
        for ends in sites.values():
            for end, after in ends:
                others = [e for e, x in ends if e != end and (
                    len(ends) == 2 or x[0] != after[0] and x[1] != after[1])]
                if others:
                    links[end] = others[0]
        ends = [(k, top) for k in range(len(branches))
                for top in (False, True)]
        out, used = [], set()
        for start in [e for e in ends if e not in links] + ends:
            chain, end = [], start
            while end is not None and end[0] not in used:
                used.add(end[0])
                chain.append((branches[end[0]], not end[1]))
                end = links.get((end[0], not end[1]))
            if chain:
                out.append((chain, end is not None))
        return out

    def site(self, branch, top):
        """Where a branch ends, at its top or at its bottom."""
        height = branch.high if top else branch.low
        refs, after = [], []
        for view, k in zip(self.views, branch[:2]):
            leg = view.legs[k]
            if height in (leg.h0, leg.h1):
                start = height == leg.h0
                refs.append(("node", k if start else
                             (k + 1) % len(view.nodes)))
                after.append(start)
            else:
                refs.append(("leg", k))
                # the branch lies below its top
                after.append((leg.h1 > leg.h0) != top)
        return Site(*refs, tuple(after), height)

    # -- where a site is ---------------------------------------------------

    def _seen(self, k, ref, after, height):
        view, (kind, number) = self.views[k], ref
        return view.nodes[number].side(after) if kind == "node" else \
            view.legs[number].place([height])[0]

    def corner(self, site, after=None):
        """The place in space, before or after what runs level there."""
        seen = [self._seen(k, ref, a, site.height)[None] for k, (ref, a)
                in enumerate(zip(site[:2], after or site.after))]
        return self.space.place(*seen)[0]

    def _beyond(self, site):
        """Where the curve goes on to from its end: to the end of what
        runs level there."""
        after = []
        for view, ref, a in zip(self.views, site[:2], site.after):
            last = len(view.nodes) - 1
            at_end = ref[0] == "node" and not view.closed and \
                ref[1] == (0 if a else last)
            after.append(a != at_end)
        return self.corner(site, tuple(after))

    def drawn(self, chain, closed):
        """(the wire, how far it is from the pictures at most)."""
        edges, off = [], 0.0
        for part in self._parts(chain, closed):
            if isinstance(part, Run):
                edge, miss = part.edge()
                off = max(off, miss)
            else:
                edge = Part.makeLine(*(App.Vector(*p) for p in part))
            edges.append(edge)
        return linked(edges, closed), off

    def _parts(self, chain, closed):
        """Runs, and the ends of straight lines between them, in order."""
        joints = [self._joint(step, after) for step, after in zip(
            chain, chain[1:] + chain[:1])]
        if closed and not any(broken for broken, _line in joints):
            return [Run(self, chain, True)]
        if closed:      # it starts after a break
            k = [broken for broken, _line in joints].index(True) + 1
            chain, joints = chain[k:] + chain[:k], joints[k:] + joints[:k]
        else:
            (first, up), last = chain[0], self.site(*chain[-1])
            start = self.site(first, not up)
            joints[-1] = True, (self.corner(last), self._beyond(last))
        parts, run = [], []
        if not closed:
            parts.append((self._beyond(start), self.corner(start)))
        for step, (broken, line) in zip(chain, joints):
            run.append(step)
            if broken:
                parts += [Run(self, run, False), line]
                run = []
        return [p for p in parts if isinstance(p, Run) or
                np.linalg.norm(p[1] - p[0]) > self.near]

    def _joint(self, step, after):
        """(is there a break between two steps?, the line to draw there)"""
        leaves, enters = self.site(*step), self.site(after[0], not after[1])
        line = self.corner(leaves), self.corner(enters)
        smooth = all(ref[0] == "leg" or a == b or view.nodes[ref[1]].through
                     for view, ref, a, b in zip(
                         self.views, leaves[:2], leaves.after, enters.after))
        return not smooth or np.linalg.norm(line[1] - line[0]) > self.near, \
            line

    # -- what there is without any branch ----------------------------------

    def straight_across(self):
        """Lines, where one picture is level as a whole and the other
        crosses its height."""
        out = []
        for k, view in enumerate(self.views):
            other = self.views[1 - k]
            if view.legs or not other.legs:
                continue
            node = view.nodes[0]
            found = [n.before for n in other.nodes
                     if n.height == node.height]
            found += [leg.place([node.height])[0] for leg in other.legs
                      if leg.low < node.height < leg.high]
            for seen in found:
                ends = [self.space.place(*((side[None], seen[None])
                                           if k == 0 else
                                           (seen[None], side[None])))[0]
                        for side in (node.before, node.after)]
                out.append(linked([Part.makeLine(*(App.Vector(*p)
                                                   for p in ends))]))
        return out

    def beyond(self, chain):
        """How far each picture runs level and straight back where a chain
        passes, which the chain does not show."""
        sites = [self.site(branch, top) for branch, _up in chain
                 for top in (False, True)]
        return [max([view.nodes[site[k][1]].beyond for site in sites
                     if site[k][0] == "node"], default=0.0)
                for k, view in enumerate(self.views)]

    def shares(self, chain):
        """How much of each picture a chain shows, from 0 to 1."""
        out = []
        for k, view in enumerate(self.views):
            shown = 0.0
            for number, leg in enumerate(view.legs):
                parts = sorted((b.low, b.high) for b, _up in chain
                               if b[k] == number)
                top = -math.inf
                for low, high in parts:
                    if high > top:
                        shown += leg.length(max(low, top), high)
                        top = high
            out.append(shown / sum(leg.length() for leg in view.legs))
        return out


class Run:
    """A smooth piece of a chain: an edge."""

    def __init__(self, crossing, steps, closed):
        self.steps, self.closed = steps, closed
        self.space, self.fit = crossing.space, crossing.fit
        self.views = crossing.views
        self.legs = [[view.legs[b[k]] for b, _up in steps]
                     for k, view in enumerate(self.views)]
        self.pieces = [legs[0].piece for legs in self.legs]

    def _ends(self, branch, upwards):
        return (branch.low, branch.high) if upwards else \
            (branch.high, branch.low)

    def _range(self, k):
        """(first, last) parameter on one of the curves, when it goes only
        one way; a round that starts again goes on counting."""
        first = gone = None
        for (branch, up), leg in zip(self.steps, self.legs[k]):
            a, b = leg.param(self._ends(branch, up))
            first, gone = (a, b - a) if first is None else (first,
                                                            gone + b - a)
        return first, first + gone

    def edge(self):
        """(the edge, how far it is from the pictures at most)"""
        straight = [isinstance(p, Straight) for p in self.pieces]
        if all(straight):
            ends = self.at(np.array((0.0, len(self.steps))))[2]
            return Part.makeLine(*(App.Vector(*p) for p in ends)), 0.0
        made = None
        if any(straight):
            made = self._sheared(1 - straight.index(True))
        elif type(self.pieces[0]) is type(self.pieces[1]):
            made = self._alike()
        return (made, 0.0) if made is not None else self._fitted()

    # -- exact ones --------------------------------------------------------

    def _sheared(self, k):
        """The curve of view k, where the other one is a line."""
        line = self.pieces[1 - k]
        if abs(line.way[1]) > _STEEP * abs(line.way[0]):
            return None
        slope = line.way[1] / line.way[0]
        start = line.start[1] - slope * line.start[0]

        def other(seen, way=False):
            return seen[:, :1] * (1.0, slope) + (0.0, 0.0 if way else start)
        return self._made(k, other)

    def _made(self, k, other):
        """The curve of view k with another one that goes along with it.
        other(rows, way=False): what the second view shows for places, or
        for differences of them (way)."""
        piece, (first, last) = self.pieces[k], self._range(k)

        def space(rows, way=False):
            both = (rows, other(rows, way))
            return self.space.place(*(both if k == 0 else both[::-1]))
        if isinstance(piece, Conic):
            middle = space(piece.middle[None])[0]
            x, y = space(np.stack((piece.x, piece.y)), True)
            return ellipse(middle, x, y, first, last, self.closed)
        curve = piece.whole.copy()
        low, high = sorted((first, last))
        knots = curve.getKnots()
        if piece.period and low < knots[0]:
            low, high = low + piece.period, high + piece.period
        if not self.closed and (low > knots[0] or high < knots[-1]):
            curve.segment(low, high)
        poles = space(self.views[k].flat(curve.getPoles()))
        return rebuilt(curve, poles)

    def _alike(self):
        """Two circles, or two splines, that rise alike: the heights of the
        one are those of the other, place by place."""
        one, two = self.pieces
        size = max(abs(p.at([p.first, p.last])).max() for p in self.pieces)
        close = max(_ALIKE * size, 1e-12)
        if isinstance(one, Conic):
            if abs(one.middle[0] - two.middle[0]) > close or \
                    abs(one.rise - two.rise) > close:
                return None
            for sign in (1.0, -1.0):
                shift = two.top - sign * one.top
                if self._together(lambda s, sign=sign, shift=shift:
                                  sign * s + shift, 2.0 * math.pi):
                    break
            else:
                return None
            x, y = two.x, two.y
            c, s = math.cos(shift), math.sin(shift)
            # the second one, by the angle of the first
            x, y = x * c + y * s, sign * (y * c - x * s)
            first, last = self._range(0)
            middle = self.space.place(one.middle[None], two.middle[None])[0]
            return ellipse(middle, *self.space.place(
                np.stack((one.x, one.y)), np.stack((x, y))), first, last,
                self.closed)
        if one.period or two.period or one.degree != two.degree or \
                len(one.knots) != len(two.knots):
            return None
        for sign in (1.0, -1.0):
            rate = sign * (two.last - two.first) / (one.last - one.first)
            start = two.first if sign > 0 else two.last
            knots, poles, weights = two.knots, two.poles, two.weights
            if sign < 0:
                knots, poles, weights = (x[::-1] for x in (knots, poles,
                                                           weights))
            same = np.abs(start + rate * (one.knots - one.first) - knots) \
                .max() < 1e-9 * (two.last - two.first) and np.abs(
                    weights / weights[0] - one.weights / one.weights[0]) \
                .max() < 1e-9 and np.abs(poles[:, 0] - one.poles[:, 0]) \
                .max() < close
            if same and self._together(lambda s: start + rate * (
                    s - one.first)):
                curve = rebuilt(one.curve, self.space.place(one.poles, poles),
                                edge=False)
                low, high = sorted(self._range(0))
                if low > one.first or high < one.last:
                    curve.segment(low, high)
                return curve.toShape()
        return None

    def _together(self, other, period=None):
        """Does the second curve go along with the first like this?"""
        for (branch, _up), p, q in zip(self.steps, *self.legs):
            heights = branch.low + (branch.high - branch.low) * np.array(
                (0.3, 0.5, 0.7))
            off = other(p.param(heights)) - q.param(heights)
            if period:
                off = (off + period / 2) % period - period / 2
            if np.abs(off).max() > 1e-5 * abs(q.s1 - q.s0):
                return False
        return True

    # -- the others ---------------------------------------------------------

    def at(self, x):
        """(parameters on both curves, slope of the heights, places) for
        places from 0 to the number of steps."""
        x = np.atleast_1d(x)
        params, seen = np.zeros((len(x), 2)), np.zeros((2, len(x), 2))
        number = np.clip(np.floor(x).astype(int), 0, len(self.steps) - 1)
        for n in np.unique(number):
            here = number == n
            branch, upwards = self.steps[n]
            a, b = self._ends(branch, upwards)
            share = x[here] - n
            # gentle at both ends, where a leg may end in a level top
            heights = np.where(share >= 1.0, b, np.where(
                share <= 0.0, a, a + (b - a) * np.sin(
                    0.5 * math.pi * share) ** 2))
            for k in (0, 1):
                leg = self.legs[k][n]
                params[here, k] = s = leg.param(heights)
                seen[k][here] = leg.piece.at(s)
        return params, seen, self.space.place(*seen)

    def _way(self, x):
        """The direction at an end of the run."""
        n = min(int(x), len(self.steps) - 1)
        slopes, bends = ([p.at([s], order)[0] for p, s in zip(
            self.pieces, self.at(x)[0][0])] for order in (1, 2))
        legs, upwards = [legs[n] for legs in self.legs], self.steps[n][1]
        goes = [np.sign(leg.s1 - leg.s0) * (
            1 if (leg.h1 > leg.h0) == upwards else -1) for leg in legs]
        steep = [abs(d[0]) / max(np.linalg.norm(d), 1e-300) for d in slopes]
        if max(steep) > 1e-6:
            # the two parameters change so that both heights do alike
            speed = np.array((slopes[1][0], slopes[0][0]))
            k = int(steep[0] > steep[1])
            speed *= np.sign(speed[k]) * goes[k]
        else:
            speed = [g * math.sqrt(abs(b[0])) for g, b in zip(
                goes, bends[::-1])]
        way = self.space.place(*((d * v)[None] for d, v in zip(
            slopes, speed)))[0]
        if np.linalg.norm(way) == 0:    # the two curves say nothing there
            a, b = self.at([x, x + (1e-3 if x == n else -1e-3)])[2]
            way = (b - a) if x == n else (a - b)
        return way / np.linalg.norm(way)

    def _fitted(self):
        """A spline, with more places until it is close enough."""
        count = len(self.steps)
        x = np.linspace(0.0, count, 8 * count + 1)
        params, _seen, places = self.at(x)
        size = np.ptp(places, axis=0).max()
        x, params, places = self._thinned(x, params, places, size)
        ends = None if self.closed else (self._way(0), self._way(count))
        while True:
            curve = _Through(places, ends)
            steps = np.diff(params, axis=0)
            for k, piece in enumerate(self.pieces):
                if piece.period:    # a round that starts again
                    steps[:, k] -= piece.period * np.round(
                        steps[:, k] / piece.period)
            guess = params[:-1, None] + steps[:, None] * _CHECKED[:, None]
            miss = self._miss(curve.between(_CHECKED).reshape(-1, 3),
                              guess.reshape(-1, 2)).reshape(
                                  len(steps), -1).max(axis=1)
            more = np.nonzero((miss > self.fit) & (np.diff(x) > 1e-9))[0]
            # half as far apart, they are 16 times closer
            parts = np.clip(np.ceil((miss[more] / self.fit * 1.5) ** 0.25),
                            2, 8).astype(int)
            if not len(more) or len(x) + (parts - 1).sum() > _MOST:
                return curve.edge(), float(miss.max())
            new = np.concatenate([np.linspace(x[i], x[i + 1], n + 1)[1:-1]
                                  for i, n in zip(more, parts)])
            p, _seen, q = self.at(new)
            x = np.concatenate((x, new))
            order = np.argsort(x)
            x = x[order]
            params = np.concatenate((params, p))[order]
            places = np.concatenate((places, q))[order]

    @staticmethod
    def _thinned(x, params, places, size):
        """Without places that are all but one with the one before."""
        keep = [0]
        for i in range(1, len(x)):
            if np.linalg.norm(places[i] - places[keep[-1]]) > 1e-6 * size:
                keep.append(i)
        keep[-1] = len(x) - 1
        if len(keep) == 1:
            keep = [0, len(x) - 1]
        return x[keep], params[keep], places[keep]

    def _miss(self, places, params):
        """How far places are from the two pictures. params: about where
        on the curves they are."""
        out = np.zeros(len(places))
        for k, (view, piece) in enumerate(zip(self.views, self.pieces)):
            seen, s = places @ view.frame, params[:, k]
            span = (piece.last - piece.first) / 8
            for _ in range(8):
                arm, slope = seen - piece.at(s), piece.at(s, 1)
                size = np.maximum((slope * slope).sum(axis=1), 1e-300)
                step = np.clip((arm * slope).sum(axis=1) / size, -span, span)
                s = s + step
                if np.abs(step).max() < 1e-9 * span:
                    break
            out = np.maximum(out, np.linalg.norm(seen - piece.at(s), axis=1))
        return out


class _Through:
    """A cubic spline through places, with the directions of its ends;
    round without them, with the first place at the end again."""

    def __init__(self, rows, ends):
        size = np.linalg.norm(np.diff(rows, axis=0), axis=1)
        self.at = np.concatenate(([0.0], np.cumsum(size)))
        self.rows, self.round = rows, ends is None
        h, n = size[:, None], len(rows)
        way = np.diff(rows, axis=0) / h
        # no jump in the second derivative at any place
        m, goal = np.zeros((n, n)), np.zeros_like(rows)
        i = np.arange(1, n - 1)
        m[i, i - 1], m[i, i + 1] = size[1:], size[:-1]
        m[i, i] = 2.0 * (size[1:] + size[:-1])
        goal[1:-1] = 3.0 * (h[1:] * way[:-1] + h[:-1] * way[1:])
        m[0, 0] = m[-1, -1] = 1.0
        if self.round:
            m[0, -1] = -1.0
            m[-1, [0, 1]] = 2.0 * size[-1], size[-1]
            m[-1, [-1, -2]] = 2.0 * size[0], size[0]
            goal[-1] = 3.0 * (h[0] * way[-1] + h[-1] * way[0])
        else:
            goal[0], goal[-1] = ends
        slopes = np.linalg.solve(m, goal)
        # the inner control points of each piece
        self.one = rows[:-1] + h * slopes[:-1] / 3.0
        self.two = rows[1:] - h * slopes[1:] / 3.0

    def between(self, shares):
        """Places on each piece, at shares of it."""
        s = shares[:, None]
        return (self.rows[:-1, None] * (1 - s) ** 3
                + 3.0 * self.one[:, None] * s * (1 - s) ** 2
                + 3.0 * self.two[:, None] * s ** 2 * (1 - s)
                + self.rows[1:, None] * s ** 3)

    def edge(self):
        """The kernel's own way to make a round one leaves a jump in
        curvature where it closes."""
        h = np.diff(self.at)[:, None]
        poles = self.one + (1.0 + np.roll(h, -1, axis=0) / h) * (
            self.two - self.one)
        times = [1] * len(self.at)
        if self.round:
            poles = np.roll(poles, 2, axis=0)
        else:
            poles = np.vstack((self.rows[0], self.one[0], poles[:-1],
                               self.two[-1], self.rows[-1]))
            times[0] = times[-1] = 4
        spline = Part.BSplineCurve()
        spline.buildFromPolesMultsKnots(
            [App.Vector(*p) for p in poles], times,
            [float(x) for x in self.at], self.round, 3)
        return spline.toShape()


def rebuilt(curve, poles, edge=True):
    """A spline with other poles."""
    out = Part.BSplineCurve()
    out.buildFromPolesMultsKnots(
        [App.Vector(*p) for p in poles], curve.getMultiplicities(),
        curve.getKnots(), curve.isPeriodic(), curve.Degree,
        curve.getWeights())
    return out.toShape() if edge else out


def ellipse(middle, x, y, first, last, whole):
    """middle + x cos + y sin, between two angles."""
    turn = 0.5 * math.atan2(2.0 * (x @ y), x @ x - y @ y)
    c, s = math.cos(turn), math.sin(turn)
    long, short = x * c + y * s, y * c - x * s
    sizes = np.linalg.norm(long), np.linalg.norm(short)
    center = App.Vector(*middle)
    if sizes[0] - sizes[1] < 1e-9 * sizes[0]:
        curve = Part.Circle(center, App.Vector(*np.cross(long, short)),
                            sizes[0])
        curve.XAxis = App.Vector(*long)
    else:
        curve = Part.Ellipse(center + App.Vector(*long),
                             center + App.Vector(*short), center)
    if whole:
        return curve.toShape()
    low, high = sorted((first - turn, last - turn))
    return curve.toShape(low, high)


def linked(edges, closed=False):
    """Edges that follow each other as one wire. Gaps as wide as the
    heights were rounded are closed."""
    ends = [[v.Point for v in edge.Vertexes] for edge in edges]
    pairs = zip(ends, ends[1:] + (ends[:1] if closed else []))
    gap = max((min(p.distanceToPoint(q) for p in a for q in b)
               for a, b in pairs), default=0.0)
    if gap > 1e-7:
        for edge in edges:
            edge.fixTolerance(1.1 * gap, Part.Vertex)
    return Part.Wire(edges)
