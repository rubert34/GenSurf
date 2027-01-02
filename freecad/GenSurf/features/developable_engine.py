"""Developable panels: the surface that rests on two rails and unrolls flat.

A surface made of straight lines (rulings) unrolls without stretching
when its tangent plane stays the same all along each ruling. For the
ruling from point P of rail 1 to point Q of rail 2 that means: the
directions of the rails at P and at Q and the line PQ lie in one plane.
The angle between the two tangent planes is the twist of that ruling; a
panel unrolls exactly when no ruling twists.

panel() pairs the points of two rails that way:

1. search(): the twist of a grid of pairs is tabulated, and the cheapest
   path through it, from both starts to both ends and never going back on
   either rail, is found. A path is made of stretches where both rails
   run, and of fans: one rail waits while the other runs, so all the
   rulings leave from one point. A fan is a cone, which unrolls too. It
   joins its neighbour without a crease where their common ruling does
   not twist, which is what the cost of a joint measures.
2. The joints, then the pairs of every stretch, are solved: a stretch is
   the smoothest path of least twist (_relax).
3. Every stretch and fan becomes one face, whose edges follow the rails
   within a tolerance.

A corner of a rail counts twice in the grid, with the direction before
and after it. Passing from one to the other is free for a fan that leaves
from the corner, and costs the crease it makes for anything else: that is
how a corner gets its cone. Between two corners a fold is natural.

Two closed rails are cut where a ruling does not twist, then treated as
open ones.
"""

import bisect
import math

import FreeCAD as App
import Part
import numpy as np

from ..words import Words
from .base import GenSurfError
from .loft_sections import AT_TANGENT, Section, split_at_breaks
from .sweep_engine import sewn

FAN, STOP, SPREAD = "Fan", "Stop", "Spread"
#: what a stretch of the panel is: both rails run, or one waits
RUN, WAITS_1, WAITS_2 = 0, 1, 2

_GRID = 150              # intervals per rail in the search
_JOINT = 10.0            # a joint or crease, per square of its angle
_CORNERS = 1e-4          # the same from corner to corner: a natural fold
_SWITCH = 2e-6           # any joint: no needless ones
_FAN_LENGTH = 1e-5       # a fan, per length: only where it is needed
_FAN_AHEAD = 1e-3        # the same, per square of one rail's lead
_NEAR = 0.01             # twist within a cell that holds an exact ruling
_EVEN = 1e-4             # nearly any pairing will do: equal fractions
_FOLDED = math.pi / 2.0  # beyond, the panel would fold back on itself
_EXACT = 1e-4            # radians: twist that counts as none
_TRIFLE = 4e-3           # radians: twist that no sheet would notice
_MOST = 400              # stations along one face
_BORDER = 0.01           # Spread: one rail waiting at its own end, per length
_MEET = 1e-3             # rails this close, per width, have met
_WEIGHTS = (1e-3, 1e-5, 1e-7, 1e-9, 1e-12)  # of smoothness against twist
_TINY = 1e-12


# -- rails ------------------------------------------------------------------


class Rail:
    """A rail walked by length: the fraction f runs from 0 to 1."""

    def __init__(self, section):
        self.section, joints = split_at_breaks(section, AT_TANGENT)
        self.pieces = [_Piece(*p) for p in self.section.pieces]
        lengths = [p.length for p in self.pieces]
        self.length = sum(lengths)
        self.starts = [sum(lengths[:k]) / self.length
                       for k in range(len(lengths))] + [1.0]
        self.corners = [self.starts[k] for k in joints]

    def _find(self, f, after):
        """(piece, length along it); at a corner, the piece that ends
        there, or the one that starts there."""
        k = bisect.bisect(self.starts, f + (1e-9 if after else -1e-9)) - 1
        k = min(max(k, 0), len(self.pieces) - 1)
        piece = self.pieces[k]
        along = (f - self.starts[k]) * self.length
        return piece, min(max(along, 0.0), piece.length)

    def sample(self, fractions, after=()):
        """(points, unit directions) as arrays; after: the indices whose
        direction is the one that follows a corner."""
        rows = []
        for k, f in enumerate(fractions):
            piece, along = self._find(f, k in after)
            rows.append(piece.at(along))
        rows = np.array(rows)
        return rows[:, :3], rows[:, 3:]

    def between(self, fractions):
        """sample() on one smooth stretch, given from its start to its
        end: the ends look inwards."""
        first = fractions[0] + 1e-9
        return self.sample(fractions,
                           {k for k, f in enumerate(fractions) if f <= first})

    def nodes(self):
        """[(fraction, after a corner?, smooth stretch)] for the grid; a
        corner is there twice."""
        inner = [i / _GRID for i in range(1, _GRID)]
        inner = [f for f in inner
                 if all(abs(f - c) > 0.3 / _GRID for c in self.corners)]
        marks = sorted([(0.0, 0), (1.0, 0)] + [(f, 0) for f in inner]
                       + [(c, 1) for c in self.corners])
        out, stretch = [], 0
        for f, corner in marks:
            out.append((f, f == 0.0, stretch))
            if corner:
                stretch += 1
                out.append((f, True, stretch))
        return out

    def smooth_range(self, stretch):
        marks = [0.0] + self.corners + [1.0]
        return marks[stretch], marks[stretch + 1]


class _Piece:
    """A curve from parameter a to b (b < a: walked backwards), by
    length."""

    def __init__(self, curve, a, b):
        self.curve = curve
        self.sign = 1.0 if b >= a else -1.0
        # a curve joined from several may change pace at any knot
        marks = [a, b]
        if isinstance(curve, Part.BSplineCurve):
            eps = 1e-9 * abs(b - a)
            marks[1:1] = sorted((k for k in curve.getKnots()
                                 if min(a, b) + eps < k < max(a, b) - eps),
                                reverse=b < a)
        self.u = [a]
        for low, high in zip(marks, marks[1:]):
            count = max(2, math.ceil(48 * (high - low) / (b - a)))
            self.u += [low + (high - low) * i / count
                       for i in range(1, count + 1)]
        self.along, self.slope = [0.0], []
        for low, high in zip(self.u, self.u[1:]):
            half = (high - low) / 2.0
            speed = [curve.getD1(low + half * (1.0 + x))[1].Length
                     for x in (-0.999999, -0.7745966692414834, 0.0,
                               0.7745966692414834, 0.999999)]
            step = abs(half) * (5 * speed[1] + 8 * speed[2]
                                + 5 * speed[3]) / 9.0  # Gauss
            self.along.append(self.along[-1] + step)
            chord = (high - low) / max(step, _TINY)
            self.slope.append([
                chord * min(1.0 / max(abs(chord) * s, 1.0 / 3.0), 3.0)
                for s in (speed[0], speed[-1])])
        self.length = self.along[-1]

    def at(self, along):
        """(x, y, z, direction x, y, z)."""
        k = min(max(bisect.bisect(self.along, along) - 1, 0),
                len(self.slope) - 1)
        h = self.along[k + 1] - self.along[k]
        t = (along - self.along[k]) / h if h > _TINY else 0.0
        m0, m1 = self.slope[k]
        u = _hermite(self.u[k], self.u[k + 1], m0 * h, m1 * h, t)
        u = min(max(u, min(self.u[k], self.u[k + 1])),
                max(self.u[k], self.u[k + 1]))
        p, d = self.curve.getD1(u)
        size = d.Length
        if size < 1e-9:
            d, size = self.curve.tangent(u)[0], 1.0
        size = self.sign / size
        return p.x, p.y, p.z, d.x * size, d.y * size, d.z * size


def _hermite(y0, y1, m0, m1, t):
    r = 1.0 - t
    return (y0 * r * r * (1.0 + 2.0 * t) + y1 * t * t * (3.0 - 2.0 * t)
            + t * r * (m0 * r - m1 * t))


# -- twist --------------------------------------------------------------------


def _angle(n1, n2):
    """Angles between rows of vectors, 0 where one of them vanishes."""
    cross = np.linalg.norm(np.cross(n1, n2), axis=-1)
    angle = np.arctan2(cross, (n1 * n2).sum(-1))
    gone = np.minimum(np.linalg.norm(n1, axis=-1),
                      np.linalg.norm(n2, axis=-1)) < 1e-7
    return np.where(gone, 0.0, angle)


def twist(p, tp, q, tq):
    """Signed twist of the rulings p-q, in radians."""
    chord = q - p
    size = np.linalg.norm(chord, axis=-1, keepdims=True)
    chord = np.where(size > 1e-7, chord / np.maximum(size, _TINY), 0.0)
    n1, n2 = np.cross(chord, tp), np.cross(chord, tq)
    turn = (np.cross(n1, n2) * chord).sum(-1)
    return np.where(turn < 0.0, -1.0, 1.0) * _angle(n1, n2)


# -- search -------------------------------------------------------------------


class _Grid:
    """Twist of every pair of nodes of the two rails, and the creases at
    their corners."""

    def __init__(self, rail1, rail2):
        self.a, self.b = rail1.nodes(), rail2.nodes()
        p, tp = rail1.sample([n[0] for n in self.a],
                             {k for k, n in enumerate(self.a) if n[1]})
        q, tq = rail2.sample([n[0] for n in self.b],
                             {k for k, n in enumerate(self.b) if n[1]})
        turn = twist(p[:, None], tp[:, None], q[None], tq[None])
        self.twist = np.abs(turn)
        self.miss = np.where(self._holds_exact(turn), 0.0, self.twist)
        chord = q[None] - p[:, None]
        # weight of the crease along a ruling that ends on a corner
        self.crease1 = {
            i: _crease(_angle(np.cross(chord[i], tp[i]),
                              np.cross(chord[i], tp[i + 1]))).tolist()
            for i in self._corners(self.a)}
        self.crease2 = {
            j: _crease(_angle(np.cross(chord[:, j], tq[j]),
                              np.cross(chord[:, j], tq[j + 1]))).tolist()
            for j in self._corners(self.b)}

    @staticmethod
    def _corners(nodes):
        return [k for k in range(len(nodes) - 1)
                if nodes[k][2] != nodes[k + 1][2]]

    def between_corners(self):
        """Rulings from a corner to a corner, or to the end of a rail."""
        marks = []
        for nodes in (self.a, self.b):
            corner = np.zeros(len(nodes), bool)
            for k in self._corners(nodes):
                corner[k:k + 2] = True
            end = np.zeros(len(nodes), bool)
            end[[0, -1]] = True
            marks.append((corner, end))
        (c1, e1), (c2, e2) = marks
        return ((c1 | e1)[:, None] & (c2 | e2)[None]) & \
            ~(e1[:, None] & e2[None])

    def _holds_exact(self, turn):
        """Nodes of a cell in which the twist changes sign: an exact
        ruling passes there."""
        low = np.minimum.reduce([turn[:-1, :-1], turn[1:, :-1],
                                 turn[:-1, 1:], turn[1:, 1:]])
        high = np.maximum.reduce([turn[:-1, :-1], turn[1:, :-1],
                                  turn[:-1, 1:], turn[1:, 1:]])
        cell = (low <= 0.0) & (high >= 0.0) & (high - low < math.pi / 3.0)
        for k in self._corners(self.a):
            cell[k, :] = False
        for k in self._corners(self.b):
            cell[:, k] = False
        out = np.zeros(turn.shape, bool)
        for di in (0, 1):
            for dj in (0, 1):
                out[di:di + cell.shape[0], dj:dj + cell.shape[1]] |= cell
        return out


def _crease(angle):
    """What a crease weighs: its square, next to nothing for a trifle."""
    return np.maximum(angle - _TRIFLE, 0.0) ** 2 + 0.04 * angle ** 2


def search(rail1, rail2, spread=(False, False)):
    """The cheapest path: [(kind, [(i, j), ...])] in grid nodes, and the
    grid. spread: no fan from the first, or from the last, points of the
    rails; the path heads for the line between those points instead."""
    grid = _Grid(rail1, rail2)
    a = [n[0] for n in grid.a]
    b = [n[0] for n in grid.b]
    n, m = len(a) - 1, len(b) - 1
    miss2 = np.where(grid.miss > _FOLDED, 10.0, 1.0) * grid.miss ** 2
    weight = np.where(grid.between_corners(), _CORNERS, _JOINT)
    joint = (_SWITCH + weight * np.where(
        grid.miss > _FOLDED, miss2, _crease(grid.miss))).tolist()
    # cost of running through a node, per length
    fa, fb = np.array(a)[:, None], np.array(b)[None]
    node = (miss2 + _NEAR * grid.twist ** 2 + _EVEN * (fa - fb) ** 2).tolist()
    fan = (_FAN_LENGTH + _FAN_AHEAD * (fa - fb) ** 2).tolist()
    crease1, crease2 = grid.crease1, grid.crease2
    border = (0 if spread[0] else None, n if spread[1] else None,
              0 if spread[0] else None, m if spread[1] else None)
    inf = float("inf")
    cost = [[[inf] * 3 for _ in range(m + 1)] for _ in range(n + 1)]
    back = [[[None] * 3 for _ in range(m + 1)] for _ in range(n + 1)]
    cost[0][0] = [0.0] * 3

    def reach(i, j, kind, value, came):
        if value < cost[i][j][kind]:
            cost[i][j][kind] = value
            back[i][j][kind] = came

    for i in range(n + 1):
        for j in range(m + 1):
            here = cost[i][j]
            if i or j:  # change from run to fan or back
                least = min(here)
                if least == inf:
                    continue
                source = here.index(least)
                for kind in range(3):
                    if least + joint[i][j] < here[kind]:
                        here[kind] = least + joint[i][j]
                        back[i][j][kind] = (i, j, source)
            run, waits1, waits2 = here
            own = node[i][j]
            idle1 = idle2 = 0.0
            if i in border[:2]:  # rail 1 is at an end that has no fan
                waits1, idle1 = inf, _BORDER
            if j in border[2:]:
                waits2, idle2 = inf, _BORDER
            corner1, corner2 = i in crease1, j in crease2
            if j < m:
                if corner2:
                    fold = _JOINT * crease2[j][i] + _SWITCH
                    reach(i, j + 1, RUN, run + fold, (i, j, RUN))
                    reach(i, j + 1, WAITS_1, waits1 + fold, (i, j, WAITS_1))
                    reach(i, j + 1, WAITS_2, waits2, (i, j, WAITS_2))
                else:
                    step = b[j + 1] - b[j]
                    reach(i, j + 1, RUN,
                          run + step * (idle1 + (own + node[i][j + 1]) / 2.0),
                          (i, j, RUN))
                    reach(i, j + 1, WAITS_1, waits1 + step * fan[i][j + 1],
                          (i, j, WAITS_1))
            if i < n:
                if corner1:
                    fold = _JOINT * crease1[i][j] + _SWITCH
                    reach(i + 1, j, RUN, run + fold, (i, j, RUN))
                    reach(i + 1, j, WAITS_2, waits2 + fold, (i, j, WAITS_2))
                    reach(i + 1, j, WAITS_1, waits1, (i, j, WAITS_1))
                else:
                    step = a[i + 1] - a[i]
                    reach(i + 1, j, RUN,
                          run + step * (idle2 + (own + node[i + 1][j]) / 2.0),
                          (i, j, RUN))
                    reach(i + 1, j, WAITS_2, waits2 + step * fan[i + 1][j],
                          (i, j, WAITS_2))
            if i < n and j < m and corner1 == corner2:
                # two corners that meet: the panel folds there by nature
                step = a[i + 1] - a[i] + b[j + 1] - b[j]
                reach(i + 1, j + 1, RUN,
                      run + step * (own + node[i + 1][j + 1]) / 2.0,
                      (i, j, RUN))

    kind = cost[n][m].index(min(cost[n][m]))
    walk = [(n, m, kind)]
    while walk[-1][:2] != (0, 0):
        i, j, kind = walk[-1]
        walk.append(back[i][j][kind])
    walk.reverse()
    return _stretches(walk, grid), grid


def _stretches(walk, grid):
    """The walk cut where its kind changes and at corners."""
    out = []
    for (i0, j0, k0), (i1, j1, k1) in zip(walk, walk[1:]):
        if (i0, j0) == (i1, j1) or k0 != k1:
            out.append(None)
            continue
        if grid.a[i0][2] != grid.a[i1][2] or grid.b[j0][2] != grid.b[j1][2]:
            out.append(None)  # across a corner: no length
            continue
        if not out or out[-1] is None:
            out.append((k0, [(i0, j0)]))
        out[-1][1].append((i1, j1))
    out = [s for s in out if s is not None]
    # a run on which one rail never moves is a fan
    for k, (kind, nodes) in enumerate(out):
        if kind == RUN and nodes[0][0] == nodes[-1][0]:
            out[k] = WAITS_1, nodes
        elif kind == RUN and nodes[0][1] == nodes[-1][1]:
            out[k] = WAITS_2, nodes
    # a fan that passes its corner stays one fan
    joined = out[:1]
    for kind, nodes in out[1:]:
        last_kind, last = joined[-1]
        same = 0 if kind == WAITS_1 else 1
        if kind != RUN and kind == last_kind and \
                last[-1][1 - same] == nodes[0][1 - same]:
            last.extend(nodes)
        else:
            joined.append((kind, nodes))
    return joined


# -- solving ------------------------------------------------------------------


class _Solver:
    def __init__(self, rail1, rail2):
        self.rails = rail1, rail2

    def _one(self, rail, f, after):
        p, t = self.rails[rail].sample([f], (0,) if after else ())
        return p, t

    def root(self, moving, guess, fixed, after, low, high):
        """The fraction of rail number ``moving`` next to guess whose
        ruling to the fixed fraction of the other rail does not twist;
        guess itself if there is none near."""
        guess = min(max(guess, low), high)
        still = self._one(1 - moving, fixed, after[1 - moving])

        def turn(x):
            p, t = self._one(moving, x, after[moving])
            pair = (p, t) + still if moving == 0 else still + (p, t)
            return float(twist(*pair)[0])

        reach = [k * 0.25 / _GRID for k in range(-16, 17)]
        xs = sorted({min(max(guess + r, low), high) for r in reach})
        ys = [turn(x) for x in xs]
        exact = [x for x, y in zip(xs, ys) if abs(y) < 1e-9]
        if exact:
            return min(exact, key=lambda x: abs(x - guess))
        best = None
        for x0, x1, y0, y1 in zip(xs, xs[1:], ys, ys[1:]):
            if y0 * y1 <= 0.0 and abs(y0) + abs(y1) < math.pi / 3.0:
                away = abs((x0 + x1) / 2.0 - guess)
                if best is None or away < best[0]:
                    best = (away, x0, x1, y0)
        if best is None:
            return guess
        _away, x0, x1, y0 = best
        for _ in range(44):
            x = (x0 + x1) / 2.0
            y = turn(x)
            if y0 * y <= 0.0:
                x1 = x
            else:
                x0, y0 = x, y
        return (x0 + x1) / 2.0

    def twists(self, a, b):
        p, tp = self.rails[0].between(a)
        q, tq = self.rails[1].between(b)
        return twist(p, tp, q, tq)

    def relax(self, s, w, weights):
        """Move the pairs a = (s + w) / 2, b = (s - w) / 2 to the least
        twist, w staying as smooth as that allows."""
        count = len(s)
        if count < 3:
            return w
        span = s[-1] - s[0]
        h = np.diff(s)
        share = np.sqrt((h[:-1] + h[1:]) / 2.0 / span)
        bend = np.zeros((count - 2, count))
        for k in range(count - 2):
            scale = 2.0 * span / (h[k] + h[k + 1]) * share[k]
            bend[k, k] = scale / h[k] * span
            bend[k, k + 2] = scale / h[k + 1] * span
            bend[k, k + 1] = -bend[k, k] - bend[k, k + 2]
        inner = bend[:, 1:-1]
        stiff = inner.T @ inner
        delta = 1e-4 * min(span, 1.0)

        def turns(values):
            turn = self.twists((s + values) / 2.0, (s - values) / 2.0)
            return 2.0 * np.sin(turn / 2.0)[1:-1] * share

        def total(residual, values, weight):
            return residual @ residual + weight * ((bend @ values) ** 2).sum()

        for weight in weights:
            now = turns(w)
            value = total(now, w, weight)
            for _ in range(12):
                shift = np.zeros(count)
                shift[1:-1] = delta
                up, down = (turns(self._forward(s, w + d))
                            for d in (shift, -shift))
                slope = (up - down) / (2.0 * delta)
                curve = (up - 2.0 * now + down) / delta ** 2
                matrix = weight * stiff + np.diag(
                    slope ** 2 + np.maximum(now * curve, 0.0))
                push = slope * now + weight * (inner.T @ (bend @ w))
                try:
                    step = -np.linalg.solve(matrix, push)
                except np.linalg.LinAlgError:
                    break
                step *= min(1.0, 0.1 / max(np.abs(step).max(), _TINY))
                for _half in range(6):
                    trial = w.copy()
                    trial[1:-1] += step
                    trial = self._forward(s, trial)
                    after = turns(trial)
                    better = total(after, trial, weight)
                    if better < value:
                        break
                    step = step / 2.0
                else:
                    break
                gain = value - better
                w, now, value = trial, after, better
                if gain < 1e-6 * value or value < 1e-22:
                    break
        return w

    def run(self, points):
        """The pairs of a stretch where both rails run, solved. Where the
        solution makes one of them wait, that part is a cone of its own:
        [(kind, a values, b values)]."""
        a, b = np.array(points).T
        s = np.linspace(a[0] + b[0], a[-1] + b[-1], max(
            9, int(round(40 * (a[-1] + b[-1] - a[0] - b[0])))))
        w = self._forward(s, np.interp(s, a + b, a - b))
        tries = []
        for weight in _WEIGHTS:
            w = self.relax(s, w, (weight,))
            worst = np.abs(self.twists((s + w) / 2.0, (s - w) / 2.0)).max()
            tries.append((worst, w))
        least = min(worst for worst, _w in tries)
        if least > _EXACT:  # not developable: no wriggling for a trifle
            enough = max(1.25 * least, _TRIFLE)
            weight, w = next(
                (weight, w) for weight, (worst, w) in zip(_WEIGHTS, tries)
                if worst <= enough)
        self.weight = weight
        rate = np.diff(w) / np.diff(s)
        kinds = np.where(rate > 1.0 - 1e-9, WAITS_2,
                         np.where(rate < 1e-9 - 1.0, WAITS_1, RUN)).tolist()
        cuts = [0] + [k for k in range(1, len(kinds))
                      if kinds[k] != kinds[k - 1]] + [len(kinds)]
        out = []
        for low, high in zip(cuts, cuts[1:]):
            part = slice(low, high + 1)
            out.append((kinds[low], (s[part] + w[part]) / 2.0,
                        (s[part] - w[part]) / 2.0))
        return out

    @staticmethod
    def _forward(s, w):
        """w changed as little as needed so that neither rail goes back;
        the ends stay."""
        w = w.copy()
        for k in range(1, len(w) - 1):
            step = s[k] - s[k - 1]
            w[k] = min(max(w[k], w[k - 1] - step), w[k - 1] + step)
        for k in range(len(w) - 2, 0, -1):
            step = s[k + 1] - s[k]
            w[k] = min(max(w[k], w[k + 1] - step), w[k + 1] + step)
        return w


def _slopes(s, w):
    """Derivative of w at s (parabola through three points), limited so
    that neither rail goes back between the points."""
    if len(s) < 3:
        out = np.full(len(s), (w[-1] - w[0]) / (s[-1] - s[0]))
    else:
        h = np.diff(s)
        d = np.diff(w) / h
        out = np.empty(len(s))
        out[1:-1] = (d[:-1] * h[1:] + d[1:] * h[:-1]) / (h[:-1] + h[1:])
        out[0] = 2.0 * d[0] - out[1]
        out[-1] = 2.0 * d[-1] - out[-2]
        # a rail that runs at rate r on average may start or end the
        # interval at 3 r at most (Fritsch and Carlson)
        slow, fast = np.minimum(d[:-1], d[1:]), np.maximum(d[:-1], d[1:])
        slow = np.concatenate([d[:1], slow, d[-1:]])
        fast = np.concatenate([d[:1], fast, d[-1:]])
        out = np.clip(out, 3.0 * fast - 2.0, 3.0 * slow + 2.0)
    return np.clip(out, -1.0, 1.0)


# -- faces --------------------------------------------------------------------


class Stretch:
    """One face of the panel, from ruling (a0, b0) to ruling (a1, b1)."""

    def __init__(self, solver, kind, a, b, tolerance):
        self.kind = kind
        self.solver = solver
        s, w = a + b, a - b
        if kind != RUN or len(s) < 5:
            even = np.linspace(s[0], s[-1], 9)
            s, w = even, np.interp(even, s, w)
        for _pass in range(9):
            self._set(s, w)
            middle, w_middle, poor = self._check(tolerance)
            if not poor.any() or len(s) >= _MOST:
                break
            order = np.argsort(np.concatenate([s, middle[poor]]))
            s = np.concatenate([s, middle[poor]])[order]
            w = np.concatenate([w, w_middle[poor]])[order]
            if kind == RUN:
                w = solver.relax(s, solver._forward(s, w), (solver.weight,))

    def _set(self, s, w):
        rail1, rail2 = self.solver.rails
        self.s, self.w = s, w
        self.a, self.b = (s + w) / 2.0, (s - w) / 2.0
        self.rate = _slopes(s, w)
        self.p, self.tp = rail1.between(self.a)
        self.q, self.tq = rail2.between(self.b)
        self.dp = self.tp * ((1.0 + self.rate) / 2.0 * rail1.length)[:, None]
        self.dq = self.tq * ((1.0 - self.rate) / 2.0 * rail2.length)[:, None]
        self.turn = np.abs(twist(self.p, self.tp, self.q, self.tq))
        # where one rail waits the surface is a cone, which never twists
        self.twist = np.where(np.abs(self.rate) > 1.0 - 1e-6, 0.0, self.turn)

    def _check(self, tolerance):
        """Middles between the stations, and which of them are needed."""
        s, h = self.s, np.diff(self.s)
        middle = s[:-1] + h / 2.0
        w = _hermite(self.w[:-1], self.w[1:], self.rate[:-1] * h,
                     self.rate[1:] * h, 0.5)
        rail1, rail2 = self.solver.rails
        a = np.clip((middle + w) / 2.0, self.a[:-1], self.a[1:])
        b = np.clip((middle - w) / 2.0, self.b[:-1], self.b[1:])
        after = [0] if len(a) else []
        p, tp = rail1.sample(a, after)
        q, tq = rail2.sample(b, after)
        poor = np.zeros(len(h), bool)
        for points, speeds, exact, along in (
                (self.p, self.dp, p, tp), (self.q, self.dq, q, tq)):
            built = _hermite(points[:-1], points[1:],
                             speeds[:-1] * h[:, None],
                             speeds[1:] * h[:, None], 0.5)
            off = built - exact
            off -= along * (off * along).sum(1)[:, None]
            poor |= np.linalg.norm(off, axis=1) > tolerance
        self.peak = int(self.twist.argmax())
        self.peak = (float(self.twist[self.peak]),
                     (self.p[self.peak] + self.q[self.peak]) / 2.0)
        if self.kind == RUN:
            turn = np.abs(twist(p, tp, q, tq))
            k = int(turn.argmax())
            if turn[k] > self.peak[0] and self.twist.any():
                self.peak = float(turn[k]), (p[k] + q[k]) / 2.0
            ends = np.maximum(self.turn[:-1], self.turn[1:])
            poor |= turn > 2.0 * np.maximum(ends, _EXACT)
        return middle, w, poor

    # -- results ------------------------------------------------------------

    def edges(self):
        """The two edges as rows of poles, and their common knots."""
        rows = []
        for points, speeds in ((self.p, self.dp), (self.q, self.dq)):
            row = [points[0]]
            for k, h in enumerate(np.diff(self.s)):
                row.append(points[k] + speeds[k] * (h / 3.0))
                row.append(points[k + 1] - speeds[k + 1] * (h / 3.0))
            row.append(points[-1])
            rows.append([App.Vector(*r) for r in row])
        return rows, self.s.tolist()

    def face(self):
        flat = self._polygon()
        if flat is not None:
            return flat
        rows, knots = self.edges()
        surface = Part.BSplineSurface()
        surface.buildFromPolesMultsKnots(
            rows, [2, 2], [4] + [2] * (len(knots) - 2) + [4], [0.0, 1.0],
            knots, False, False, 1, 3)
        return surface.toShape()

    def _polygon(self):
        """A plane face where the rails are straight and in one plane."""
        ends = [self.p[0], self.p[-1], self.q[-1], self.q[0]]
        size = max(np.linalg.norm(e - ends[0]) for e in ends)
        for points in (self.p, self.q):
            line = points[-1] - points[0]
            length = np.linalg.norm(line)
            off = points - points[0]
            if length > 1e-7:
                off = np.cross(off, line / length)
            if np.linalg.norm(off, axis=1).max() > 1e-7 * size:
                return None
        corners = [App.Vector(*e) for e in ends]
        corners = [c for k, c in enumerate(corners)
                   if (c - corners[k - 1]).Length > 1e-7]
        if len(corners) < 3:
            return None
        normal = (corners[1] - corners[0]).cross(corners[2] - corners[0])
        if normal.Length < 1e-9 * size * size:
            return None
        normal.normalize()
        if abs((corners[-1] - corners[0]).dot(normal)) > 1e-7 * size:
            return None
        return Part.Face(Part.makePolygon(corners + corners[:1]))

    def rulings(self, per_station=8):
        """(points on rail 1, points on rail 2, fractions a, fractions b)
        along the face itself."""
        h = np.diff(self.s)
        t = np.arange(per_station) / per_station
        out = []
        for values, speeds in ((self.p, self.dp), (self.q, self.dq)):
            rows = [_hermite(values[:-1], values[1:], speeds[:-1] * h[:, None],
                             speeds[1:] * h[:, None], x) for x in t]
            rows = np.stack(rows, 1).reshape(-1, 3)
            out.append(np.vstack([rows, values[-1:]]))
        s = np.concatenate([(self.s[:-1, None] + h[:, None] * t).ravel(),
                            self.s[-1:]])
        w = np.interp(s, self.s, self.w)
        return out[0], out[1], (s + w) / 2.0, (s - w) / 2.0

    def normal(self, last):
        """Unit normal at its first or last ruling, None if undefined."""
        k = -1 if last else 0
        chord = self.q[k] - self.p[k]
        total = np.zeros(3)
        if self.kind != WAITS_1:
            total = total + np.cross(chord, self.tp[k])
        if self.kind != WAITS_2:
            total = total + np.cross(chord, self.tq[k])
        size = np.linalg.norm(total)
        return total / size if size > 1e-9 else None


class Panel:
    """The solved panel: its faces and what is worth knowing about it."""

    def __init__(self, stretches, rails, closed):
        self.stretches = stretches
        self.rails = rails
        self.closed = closed
        #: length of each rail beyond the point where the two meet
        self.beyond = (0.0, 0.0)
        self.twist, self.twist_at = 0.0, None
        for part in stretches:
            if part.peak[0] > self.twist:
                self.twist = part.peak[0]
                self.twist_at = App.Vector(*part.peak[1])
        #: [(angle, point on rail 1, point on rail 2)] of the creases
        self.folds = []
        pairs = list(zip(stretches, stretches[1:]))
        if closed:
            pairs.append((stretches[-1], stretches[0]))
        for before, after in pairs:
            n1, n2 = before.normal(True), after.normal(False)
            if n1 is None or n2 is None:
                continue
            angle = float(_angle(n1[None], n2[None])[0])
            if angle > math.radians(0.5):
                self.folds.append((angle, App.Vector(*after.p[0]),
                                   App.Vector(*after.q[0])))

    def shape(self, tolerance):
        faces = [part.face() for part in self.stretches]
        if len(faces) == 1 and not self.closed:
            return faces[0]
        return sewn(faces, 4.0 * tolerance)

    def unused(self):
        """Length of each rail left without surface."""
        first, last = self.stretches[0], self.stretches[-1]
        return tuple(
            float(rail[0][0] + 1.0 - rail[1][-1]) * length.length + beyond
            for rail, length, beyond in (
                ((first.a, last.a), self.rails[0], self.beyond[0]),
                ((first.b, last.b), self.rails[1], self.beyond[1])))


# -- the whole ----------------------------------------------------------------


def _facing(first, second):
    """second, turned round if it runs against first."""
    if first.closed:
        if first.winding().dot(second.winding()) < 0.0:
            return second.reversed()
        return second

    def apart(other):
        return sum((p - q).Length for p, q in
                   zip(first.samples(25), other.samples(25)))
    back = second.reversed()
    return back if apart(back) < apart(second) * (1.0 - 1e-6) else second


def _until_they_meet(first, second):
    """Two open rails, each cut where the other one ends on it: the panel
    has closed there, and nothing is left to span beyond."""
    pairs = zip(first.samples(25), second.samples(25))
    near = _MEET * max((p - q).Length for p, q in pairs)
    spans = []
    for rail, other in ((first, second), (second, first)):
        span = [0.0, 1.0]
        for side, point in enumerate((other.start(), other.end())):
            f = rail.nearest_fraction(point)
            inside = min(f, 1.0 - f) * rail.length > near
            if inside and (rail.point_at(f) - point).Length <= near:
                span[side] = f
        spans.append(span if span[0] < span[1] else [0.0, 1.0])
    return [rail if span == [0.0, 1.0] else rail.part(*span)
            for rail, span in zip((first, second), spans)]


def _cut_open(first, second):
    """Two closed rails, both starting at a ruling without twist."""
    rail = Rail(first)
    marks = [0.0] + rail.corners + [1.0]
    if rail.corners:  # in the middle of the longest side
        low, high = max(zip(marks, marks[1:]), key=lambda m: m[1] - m[0])
        first = first.rotated((low + high) / 2.0)
        rail = Rail(first)
    other = Rail(second)
    p, tp = rail.sample([0.0], (0,))
    fractions = [k / 720 for k in range(720)]
    q, tq = other.sample(fractions, set(range(720)))
    turn = twist(p, tp, q, tq)
    chord = np.linalg.norm(q - p, axis=1)
    best = None
    for k in range(720):
        ahead = (k + 1) % 720
        exact = turn[k] * turn[ahead] <= 0.0 and \
            abs(turn[k]) + abs(turn[ahead]) < math.pi / 3.0
        rank = (0.0 if exact else abs(turn[k]), chord[k])
        if best is None or rank < best[0]:
            best = (rank, k, exact)
    _rank, k, exact = best
    start = fractions[k]
    if exact:
        solver = _Solver(rail, other)
        start = solver.root(1, start + 0.5 / 720, 0.0, (True, True),
                            start, min(start + 1.0 / 720, 1.0))
    return first, second.rotated(start)


def panel(wire1, wire2, start=FAN, end=FAN, meet=True):
    """The Panel between two wires; start and end say what happens where
    one rail has nothing left to pair with: a fan, stop there, or spread
    what is left over the panel. meet: it ends where the rails meet."""
    first = Section.from_wire(wire1)
    second = Section.from_wire(wire2)
    if first.closed != second.closed:
        raise GenSurfError(
            "rails-open-and-closed",
            "one rail is closed and the other is open; use two open rails "
            "or two closed ones", ["Rail1", "Rail2"])
    closed = first.closed
    second = _facing(first, second)
    beyond = (0.0, 0.0)
    if closed:
        first, second = _cut_open(first, second)
    elif meet:
        whole = first.length, second.length
        first, second = _until_they_meet(first, second)
        beyond = whole[0] - first.length, whole[1] - second.length
    rails = Rail(first), Rail(second)
    size = max(r.length for r in rails)
    if size < 1e-6:
        raise GenSurfError("rails-too-short", "the rails have no length",
                           ["Rail1", "Rail2"])
    tolerance = min(max(2e-7 * size, 1e-5), 1e-3)
    path, grid = search(*rails, spread=(not closed and start == SPREAD,
                                        not closed and end == SPREAD))
    solver = _Solver(*rails)

    # where one stretch meets the next, to an exact ruling
    ends = []
    for (kind, nodes), (following, _nodes) in zip(path, path[1:]):
        i, j = nodes[-1]
        a, b = grid.a[i][0], grid.b[j][0]
        if ends:  # a joint may have moved past the next node
            a, b = max(a, ends[-1][0]), max(b, ends[-1][1])
            if kind == WAITS_1:
                a = ends[-1][0]
            elif kind == WAITS_2:
                b = ends[-1][1]
        after = (kind == WAITS_1, kind == WAITS_2)
        if kind == WAITS_1 or (kind == RUN and following == WAITS_1):
            low, high = rails[1].smooth_range(grid.b[j][2])
            if ends:
                low = max(low, ends[-1][1])
            b = solver.root(1, b, a, after, low, high)
        elif kind == WAITS_2 or following == WAITS_2:
            low, high = rails[0].smooth_range(grid.a[i][2])
            if ends:
                low = max(low, ends[-1][0])
            a = solver.root(0, a, b, after, low, high)
        ends.append((a, b))
    bounds = [(0.0, 0.0)] + ends + [(1.0, 1.0)]

    parts = []
    for (kind, nodes), low, high in zip(path, bounds, bounds[1:]):
        inner = [(grid.a[i][0], grid.b[j][0]) for i, j in nodes[1:-1]]
        inner = [n for n in inner
                 if low[0] <= n[0] <= high[0] and low[1] <= n[1] <= high[1]
                 and sum(low) < sum(n) < sum(high)]
        points = [low] + inner + [high]
        if (high[0] - low[0]) * rails[0].length < 1e-6 and \
                (high[1] - low[1]) * rails[1].length < 1e-6:
            continue
        if kind == RUN and (high[0] - low[0]) * rails[0].length < 1e-6:
            kind = WAITS_1
        elif kind == RUN and (high[1] - low[1]) * rails[1].length < 1e-6:
            kind = WAITS_2
        if kind == RUN:
            parts += solver.run(points)
        else:
            parts.append((kind, np.array([low[0], high[0]]),
                          np.array([low[1], high[1]])))
    stretches = [Stretch(solver, *part, tolerance)
                 for part in _merged(parts, rails)]
    if not closed:
        kept = list(stretches)
        if start == STOP and len(kept) > 1 and kept[0].kind != RUN:
            kept = kept[1:]
        if end == STOP and len(kept) > 1 and kept[-1].kind != RUN:
            kept = kept[:-1]
        stretches = kept
    if not stretches:
        raise GenSurfError("no-surface", "the two rails span no surface",
                           ["Rail1", "Rail2"])
    result = Panel(stretches, rails, closed)
    result.tolerance = tolerance
    result.beyond = beyond
    if result.twist > _FOLDED:
        raise GenSurfError(
            "panel-folds-back",
            Words(
                "no panel fits between these rails: it would fold back on "
                "itself near {}",
                _near(result.twist_at)), ["Rail1", "Rail2"])
    return result


def _merged(parts, rails):
    """The parts, with neighbouring cones over a smooth rail as one."""
    out = []
    for kind, a, b in parts:
        if out and kind != RUN and out[-1][0] == kind:
            _kind, a0, b0 = out[-1]
            moving = rails[0 if kind == WAITS_2 else 1]
            joint = a[0] if kind == WAITS_2 else b[0]
            still = b[0] - b0[-1] if kind == WAITS_2 else a[0] - a0[-1]
            if abs(still) < 1e-9 and all(abs(joint - c) > 1e-9
                                         for c in moving.corners):
                out[-1] = (kind, np.concatenate([a0, a[1:]]),
                           np.concatenate([b0, b[1:]]))
                continue
        out.append((kind, a, b))
    return out


def _near(point):
    return f"({point.x:.4g}, {point.y:.4g}, {point.z:.4g})"
