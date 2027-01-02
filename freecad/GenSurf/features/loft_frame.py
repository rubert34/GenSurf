"""How the points of a Loft's sections and rails belong together.

Frame: across the loft. u runs from 0 to 1 along every section, so that a
rail is met at the same u by all of them (each rail is a line of the
surface). What lies between is spread smoothly.

Pairing: along the loft. v runs from 0 to 1 from section to section. At
every v a plane crosses the spine at a right angle, and the points where
it meets the rails belong together. The spine is a picked curve, or a line
through the middle of the sections that leaves each of them at a right
angle.
"""

import math

import FreeCAD as App
import numpy as np
import Part

from ..words import Words
from . import loft_sections, matching_points
from .base import GenSurfError
from .smooth import Rising, Through
from .turns import at_length, on_stretch

_END = 1e-3         # mm: a rail this close to the end of a section is on it
_SAME = 1e-5        # cuts closer than this are one
_NUDGE = 1e-9
_LEAST_STEP = 0.1   # how much a section may be squeezed between two rails
_KINK = math.radians(0.5)
_CLEAR = 0.2        # sine of the least angle between a rail and a plane


def array(vector):
    return np.array((vector.x, vector.y, vector.z))


def unit(vectors):
    length = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.where(length > 1e-12, length, 1.0)


class Walk:
    """A curve of one or more pieces; x runs from 0 to 1 along it, by
    length, or by the parameter of its pieces."""

    def __init__(self, section, by_parameter=False):
        self.section = section
        self.pieces = section.pieces
        self.by_parameter = by_parameter
        sizes = [abs(b - a) for _c, a, b in self.pieces] \
            if by_parameter else section.lengths
        self.bounds = np.concatenate(([0.0], np.cumsum(sizes)))
        self.bounds /= self.bounds[-1]
        self.bounds[-1] = 1.0

    def at(self, xs, nudge=None):
        """Points, first and second derivatives at xs. nudge: -1 or 1 at
        a joint means the piece before or after it."""
        out = np.empty((3, len(xs), 3))
        for i, x in enumerate(xs):
            way = nudge[i] * _NUDGE if nudge is not None else 0.0
            k = int(np.clip(np.searchsorted(
                self.bounds, x + way, side="right") - 1,
                0, len(self.pieces) - 1))
            curve, a, b = self.pieces[k]
            span = self.bounds[k + 1] - self.bounds[k]
            part = min(max((x - self.bounds[k]) / span, 0.0), 1.0)
            if self.by_parameter or part in (0.0, 1.0):
                t = a + (b - a) * part
            else:
                size = self.section.lengths[k]
                t = at_length(curve, a, math.copysign(part * size, b - a))
            point, d1, d2 = map(array, curve.getD2(t))
            if self.by_parameter:
                rate = (b - a) / span
                d1, d2 = d1 * rate, d2 * rate ** 2
            else:
                speed = max(np.linalg.norm(d1), 1e-12)
                ahead = d1 / speed
                rate = self.section.lengths[k] / span
                d2 = (d2 - ahead * d2.dot(ahead)) * (rate / speed) ** 2
                d1 = ahead * math.copysign(rate, b - a)
            out[:, i] = point, d1, d2
        return out

    def place(self, point):
        """x of the nearest point."""
        k, t = self.nearest(point)
        curve, a, b = self.pieces[k]
        part = (t - a) / (b - a) if self.by_parameter else \
            curve.length(min(a, t), max(a, t)) / self.section.lengths[k]
        return self.bounds[k] + part * (self.bounds[k + 1] - self.bounds[k])

    def nearest(self, point):
        """(piece, its parameter) of the nearest point."""
        best = None
        for k, (curve, a, b) in enumerate(self.pieces):
            low, high = min(a, b), max(a, b)
            gap, pairs, _info = Part.Edge(curve, low, high).distToShape(
                Part.Vertex(point))
            if best is None or gap < best[0] - 1e-9:
                best = gap, k, on_stretch(curve, pairs[0][0], low, high)
        return best[1:]

    def position(self, k, t):
        """A piece and its parameter as one number: 2.5 is half-way the
        third piece."""
        _curve, a, b = self.pieces[k]
        return k + (t - a) / (b - a)

    def point(self, position):
        """(point, direction) at a position."""
        k = int(min(max(position, 0.0), len(self.pieces) - 1e-12))
        curve, a, b = self.pieces[k]
        point, d1 = curve.getD1(a + (b - a) * (position - k))[:2]
        return array(point), array(d1) * math.copysign(1.0, b - a)

    def on_joint(self, position):
        """position, or exactly that of the joint it lies on."""
        k = round(position)
        near = min(max(k, 1), len(self.pieces)) - 1
        size = max(self.section.lengths[near], self.section.lengths[
            min(near + 1, len(self.pieces) - 1)])
        return float(k) if abs(position - k) * size < _END else position

    def turns_at(self, position):
        """Whether the curve has a corner at a joint of its pieces."""
        k = round(position)
        if position != k or not 0 < k < len(self.pieces):
            return False
        before, after = self.point(k - 1e-9)[1], self.point(k + 1e-9)[1]
        return float(unit(before).dot(unit(after))) < math.cos(_KINK)


class Frame:
    """The sections over a common u, matched to each other and to the
    rails."""

    def __init__(self, matched, hits, marks=()):
        """hits: for each rail, its point on every section; marks: for
        each set of matching points the same, None where it has none."""
        by_parameter = matched.within == "parameter"
        self.closed = matched.sections[0].closed
        self.walks, kinks = [], []
        for sec in matched.sections:
            split, joints = loft_sections.split_at_breaks(
                sec, loft_sections.AT_TANGENT)
            walk = Walk(split, by_parameter)
            self.walks.append(walk)
            kinks.append([walk.bounds[j] for j in joints])
        anchors = self._breaks(matched)
        self._place_marks(marks, anchors)
        self.rail_u = self._place_rails(hits, anchors)
        us = [u for u, _xs in anchors]
        if not self.closed or not us or 0.0 not in us:
            anchors = [(0.0, [0.0] * len(self.walks))] + anchors
        if not self.closed or any(kinks):
            anchors.append((1.0, [1.0] * len(self.walks)))
        us = [u for u, _xs in anchors]
        cyclic = self.closed and not any(kinks)
        self.maps = [Rising(us, [xs[i] for _u, xs in anchors], cyclic)
                     for i in range(len(self.walks))]
        for k, places in enumerate(self._loose):
            if places is not None:   # u differs from section to section
                self.rail_u[k] = [m.back(x)
                                  for m, x in zip(self.maps, places)]
        self.cuts = self._cuts(kinks, us)
        self.smooth_seam = self.closed and not self._seam_turns()

    def _breaks(self, matched):
        """Joints that every section has, as anchors (u, [x])."""
        if not matched.common:
            return []
        out = []
        for cut in matched.cuts:
            xs = []
            for sec, bounds in zip(matched.sections, matched.bounds):
                k = min(range(len(bounds)),
                        key=lambda j: abs(bounds[j] - cut))
                xs.append(sum(sec.lengths[:k]) / sec.length)
            out.append((cut, xs))
        return out

    def _places(self, points):
        """x of a point on every section; None where there is none."""
        xs, first = [], None
        for walk, point in zip(self.walks, points):
            if point is None:
                xs.append(None)
                continue
            x = walk.place(point)
            size = walk.section.length
            if x * size < _END or self.closed and (1 - x) * size < _END:
                x = 0.0
            elif (1 - x) * size < _END:
                x = 1.0
            if self.closed and first is not None:
                x -= round(x - first)
            first = x if first is None else first
            xs.append(x)
        return xs

    def _place_marks(self, marks, anchors):
        """Adds sets of matching points to the anchors."""
        if not marks:
            return
        along = matching_points.positions([w.section for w in self.walks])
        for points in marks:
            xs = self._places(points)
            known = [k for k, x in enumerate(xs) if x is not None]
            xs = list(np.interp(along, [along[k] for k in known],
                                [xs[k] for k in known]))
            if any(np.allclose(a[1], xs, atol=_SAME) for a in anchors) or \
                    all(x == 0.0 for x in xs) or all(x == 1.0 for x in xs):
                continue
            trial = sorted(anchors + [(sum(xs) / len(xs), xs)],
                           key=lambda a: a[0])
            if not self._fits(trial):
                raise GenSurfError(
                    "matching-points-tangled",
                    "the matching points do not follow each other in the "
                    "same order on every section, or squeeze a part of one "
                    "to less than a tenth of the others. Check their number "
                    "on each section, and the direction of the sections",
                    ["MatchingPoints", "SectionDirections"])
            anchors[:] = trial

    def _place_rails(self, hits, anchors):
        """u of every rail; adds a rail's points to the anchors."""
        out, self._loose = [], []
        for k, points in enumerate(hits):
            xs = self._places(points)
            u = sum(xs) / len(xs)
            self._loose.append(None)
            out.append(u)
            known = next((a for a in anchors if np.allclose(
                a[1], xs, atol=_SAME)), None)
            if known:       # along a break, or another rail
                out[-1] = known[0]
                continue
            if all(x == 0.0 for x in xs) or all(x == 1.0 for x in xs):
                continue    # along the border
            trial = sorted(anchors + [(u, xs)], key=lambda a: a[0])
            if self._fits(trial):
                anchors[:] = trial
            elif len(hits) > 2:
                raise GenSurfError(
                    "rail-crossing",
                    Words(
                        "rail {} crosses another rail, or a break of the "
                        "sections, or runs onto the end of a section",
                        k + 1),
                    ["Rails", "Sections"])
            else:
                self._loose[-1] = xs
        return out

    def _fits(self, anchors):
        """Whether every section passes the anchors in order."""
        us = np.array([0.0] + [u for u, _xs in anchors] + [1.0])
        steps = np.diff(us)
        for i in range(len(self.walks)):
            xs = np.array([0.0] + [a[1][i] for a in anchors] + [1.0])
            if (np.diff(xs) < _LEAST_STEP * steps - 1e-12).any():
                return False
        return bool((steps > _SAME).all())

    def _cuts(self, kinks, us):
        """u where a section has a corner."""
        found = sorted(
            min(us, key=lambda u: abs(u - w)) if min(
                abs(u - w) for u in us) < _SAME else w
            for w in (m.back(x) for m, xs in zip(self.maps, kinks)
                      for x in xs))
        out = []
        for u in found:
            if _SAME < u < 1 - _SAME and (not out or u - out[-1] > _SAME):
                out.append(u)
        return out

    def _seam_turns(self):
        for walk in self.walks:
            (_p, a, _a2), (_q, b, _b2) = np.moveaxis(
                walk.at([0.0, 1.0]), 1, 0)
            if unit(a).dot(unit(b)) < math.cos(_KINK):
                return True
        return False

    def sections(self, us, strip=True):
        """Points and derivatives of the sections at us, as (order,
        section, u, xyz). strip: us run from one cut to the next."""
        us = np.asarray(us, float)
        nudge = None
        if strip:
            nudge = np.zeros(len(us))
            nudge[0], nudge[-1] = 1.0, -1.0
        out = np.empty((3, len(self.walks), len(us), 3))
        for i, (walk, rising) in enumerate(zip(self.walks, self.maps)):
            x, d1, d2 = (rising.at(us, n)[:, None] for n in (0, 1, 2))
            p, c1, c2 = walk.at(x[:, 0], nudge)
            out[:, i] = p, c1 * d1, c2 * d1 ** 2 + c1 * d2
        return out


class Pairing:
    """Points of the rails that belong together, between two or more
    sections; v is 0 at the first and 1 at the last."""
    _TRIES = 65   # points per span to find where a plane meets a rail

    def __init__(self, vs, rails, hits, normals, spine=None):
        """rails: a Walk each; hits: for each rail, its positions on the
        sections; normals: of the sections (see section_normals)."""
        self.vs = np.asarray(vs, float)
        self.rails, self.hits = rails, hits
        self._known = {}
        self.smooth = Through(self.vs)
        on_rails = np.array([[rail.point(t)[0] for t in row]
                             for rail, row in zip(rails, hits)])
        self.middles = on_rails.mean(axis=0)
        self.normals = normals
        self.spine = self.along = None
        if spine is not None:
            at = [spine.position(*spine.nearest(App.Vector(*m)))
                  for m in self.middles]
            if at[-1] < at[0]:
                spine = Walk(spine.section.reversed())
                at = [len(spine.pieces) - t for t in at]
            if any(b - a < 1e-6 for a, b in zip(at, at[1:])):
                raise GenSurfError(
                    "spine-order",
                    "the spine does not pass the sections one after the "
                    "other; pick a curve that runs along the loft",
                    ["Spine"])
            self.spine, self.along = spine, Rising(self.vs, at)
        middles, normals = self._planes(self.vs)
        self.offsets = np.einsum("ksx,sx->ks", on_rails - middles, normals)
        self._table()
        self.by_length = None
        if len(rails) > 1 and not self._meets_once():
            self.by_length = [
                Rising(self.vs, [self._length_to(rail, t) for t in row])
                for rail, row in zip(rails, hits)]

    def _planes(self, vs):
        """A point and the direction across each plane."""
        if self.spine is None:
            weights = self.smooth.weights(vs)
            return weights @ self.middles, unit(weights @ self.normals)
        pairs = [self.spine.point(t) for t in self.along.at(vs)]
        return np.array([p for p, _d in pairs]), \
            unit(np.array([d for _p, d in pairs]))

    def _table(self):
        """Points along each rail, per span."""
        self.tables = []
        for rail, row in zip(self.rails, self.hits):
            spans = []
            for a, b in zip(row, row[1:]):
                at = np.linspace(a, b, self._TRIES)
                joints = np.arange(math.floor(a) + 1, math.ceil(b))
                at = np.unique(np.concatenate((at, joints)))
                spans.append((at, np.array([rail.point(t)[0] for t in at])))
            self.tables.append(spans)

    def corners(self):
        """v where a rail has a corner between two sections."""
        out = []
        for k, (rail, row) in enumerate(zip(self.rails, self.hits)):
            inside = range(math.floor(row[0]) + 1, math.ceil(row[-1]))
            for t in inside:
                if t in row or not rail.turns_at(float(t)):
                    continue
                if self.by_length:
                    out.append(self.by_length[k].back(
                        self._length_to(rail, t)))
                    continue
                point = rail.point(float(t))[0]
                span = int(np.searchsorted(row, t)) - 1
                low, high = self.vs[span:span + 2]
                for _step in range(60):
                    mid = 0.5 * (low + high)
                    (middle,), (normal,) = self._planes([mid])
                    past = (point - middle).dot(normal) - (
                        self.smooth.weights(mid) @ self.offsets[k])[0]
                    low, high = (mid, high) if past > 0 else (low, mid)
                out.append(0.5 * (low + high))
        return sorted(out)

    def _heights(self, k, span, vs):
        """How far past the plane at each v the points of rail k lie."""
        middles, normals = self._planes(vs)
        offsets = self.smooth.weights(vs) @ self.offsets[k]
        points = self.tables[k][span][1]
        return points @ normals.T - (
            (middles * normals).sum(axis=1) + offsets)

    def _meets_once(self):
        """Whether the planes meet every rail once, and not nearly along
        it: the points would jump, or run ahead of the planes."""
        for span, (a, b) in enumerate(zip(self.vs, self.vs[1:])):
            vs = a + (b - a) * np.linspace(0.0, 1.0, 33)
            normals = self._planes(vs)[1]
            for k in range(len(self.rails)):
                heights = self._heights(k, span, vs[1:-1])
                past = heights > 0
                if past[0].any() or not past[-1].all() or \
                        (np.diff(past.astype(int), axis=0) != 0).sum() \
                        != len(vs) - 2:
                    return False
                points = self.tables[k][span][1]
                steps = unit(np.diff(points, axis=0))
                where = np.concatenate((
                    [0], np.argmax(past, axis=0) - 1, [len(steps) - 1]))
                if np.einsum("ij,ij->i", steps[where],
                             normals).min() < _CLEAR:
                    return False
        return True

    @staticmethod
    def _length_to(rail, position):
        k = int(min(position, len(rail.pieces) - 1))
        curve, a, b = rail.pieces[k]
        t = a + (b - a) * (position - k)
        return (sum(rail.section.lengths[:k]) + curve.length(
            min(a, t), max(a, t))) / rail.section.length

    def points(self, vs):
        """Points and directions of the rails at vs: (rail, v, xyz)."""
        todo = [v for v in dict.fromkeys(vs) if v not in self._known]
        if todo:
            found = [self._find(k, np.array(todo))
                     for k in range(len(self.rails))]
            for i, v in enumerate(todo):
                self._known[v] = [row[i] for row in found]
        out = np.array([self._known[v] for v in vs])   # v, rail, 2, xyz
        return out[:, :, 0].swapaxes(0, 1), \
            unit(out[:, :, 1].swapaxes(0, 1))

    def _find(self, k, vs):
        rail, row = self.rails[k], self.hits[k]
        if self.by_length:
            out = []
            for x in self.by_length[k].at(vs):
                point, ahead, _bend = rail.at([x])[:, 0]
                out.append((point, ahead))
            return out
        spans = np.clip(np.searchsorted(self.vs, vs, side="right") - 1,
                        0, len(self.vs) - 2)
        middles, normals = self._planes(vs)
        offsets = self.smooth.weights(vs) @ self.offsets[k]
        levels = (middles * normals).sum(axis=1) + offsets
        out = []
        for v, span, normal, level in zip(vs, spans, normals, levels):
            known = np.nonzero(np.abs(self.vs - v) < 1e-13)[0]
            if len(known):
                out.append(rail.point(row[known[0]]))
                continue
            at, points = self.tables[k][span]
            heights = points @ normal - level
            i = int(np.nonzero(heights > 0)[0][0]) if heights[-1] > 0 \
                else len(at) - 1
            i = max(i, 1)
            out.append(rail.point(self._root(
                rail, normal, level, at[i - 1], at[i],
                heights[i - 1], heights[i])))
        return out

    @staticmethod
    def _root(rail, normal, level, a, b, fa, fb):
        """Where the rail crosses a plane, between positions a and b."""
        for _step in range(60):
            if b - a < 1e-15 or fb - fa < 1e-300:
                break
            t = b - fb * (b - a) / (fb - fa)
            if not a < t < b:
                t = 0.5 * (a + b)
            f = float(rail.point(t)[0].dot(normal)) - level
            if abs(f) < 1e-12:
                return t
            if f > 0:
                b, fb, fa = t, f, fa * 0.5
            else:
                a, fa, fb = t, f, fb * 0.5
        return 0.5 * (a + b)


def section_normals(points, aheads):
    """The direction across each section: of its plane, or, for a straight
    or twisted one and for one whose plane runs along the loft, the way
    the rails go, squared to the section.

    points: (section, u, xyz); aheads: (section, xyz), the mean direction
    of the rails there."""
    out = []
    for row, ahead in zip(points, unit(np.asarray(aheads))):
        rest = row - row.mean(axis=0)
        _u, sizes, axes = np.linalg.svd(rest, full_matrices=False)
        flat = sizes[2] < 1e-5 * sizes[0] and sizes[1] > 1e-5 * sizes[0]
        normal = axes[2]
        if flat and abs(normal.dot(ahead)) > 0.3:
            out.append(normal * np.sign(normal.dot(ahead)))
            continue
        across = axes[0]
        normal = ahead - across * ahead.dot(across)
        out.append(normal if np.linalg.norm(normal) > 0.1 else ahead)
    return unit(np.array(out))
