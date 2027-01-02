"""The ring of edges around a Fill, and what its neighbours ask for.

* Side: one picked edge, by the share of its length, with the surface it
  continues: at every place the direction in which that surface goes on, its
  normal and its bend.
* rings: the sides put in order, small gaps closed.
* Corner: where two sides meet, and by how much they contradict each other
  there. One smooth surface has one tangent plane, one twist and one bend at
  a corner, so two neighbours that differ cannot both be continued there,
  whatever the method.
"""

import math
from collections import namedtuple

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError
from .continuity import CURVATURE, TANGENT
from .skin import Skin, array

#: a side at some places: points, unit tangents (in the order of the ring),
#: curvature vectors of the edge; of the support, where there is one: the way
#: on, past its border; the normal; its bend as a matrix
Places = namedtuple("Places", "point tangent curve onward normal bend")

_NODES = 64         # of the table of lengths
_SAME = 1e-7        # mm: closer ends are the same point
_OF_EDGE = 0.05     # a gap larger than this share of the edge is no gap
_SMOOTH = 10.0      # degrees: no corner
_KINK = 1.0         # degrees: a corner inside an edge
_LEAN = 0.05        # degrees: neighbours that differ less agree
_BEND = 0.01        # of the larger bend: the same
_FLAT = 0.1         # bend times size that counts as flat
#: the share of an edge near a corner where what the corner forbids is let
#: go: where the neighbours nearly agree, and where they are square
NEAR, _FAR = 0.04, 0.14


def unit(vectors):
    return vectors / np.maximum(
        np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-300)


class Side:
    """One edge of the ring. order: 0 position, 1 tangent, 2 curvature."""

    def __init__(self, edge, order, faces=(), pick=None, label="an edge"):
        """faces: the surfaces that may be meant as its neighbour."""
        self.edge, self.order, self.pick = edge, order, pick
        self.label = label
        self.faces = list(faces)
        self.skin = self.turn = None
        self.forward = True
        self.shift = np.zeros((2, 3))   # of the start and the end
        self._measure_length()
        ends = self._raw(np.array([0.0, 1.0]))[0]
        self.ends = ends
        self.closed = np.linalg.norm(ends[0] - ends[1]) < max(
            _SAME, 1e-6 * self.length)

    def _measure_length(self):
        """A table from the share of the length to the parameter."""
        first, last = self.edge.ParameterRange
        lines = np.linspace(first, last, _NODES + 1)
        nodes, weights = np.polynomial.legendre.leggauss(5)
        half = (last - first) / _NODES / 2
        at = (lines[:-1, None] + half * (1 + nodes)).ravel()
        speed = np.array([self.edge.derivative1At(t).Length for t in at])
        each = half * speed.reshape(-1, 5) @ weights
        self.length = float(each.sum())
        if self.length < 1e-9:
            raise GenSurfError("edge-without-length",
                               Words("{} has no length", self.name()), (),
                               self.picks())
        self._lines = lines
        self._shares = np.concatenate(([0.0], np.cumsum(each))) / self.length
        self._shares[-1] = 1.0
        speed = np.array([self.edge.derivative1At(t).Length for t in lines])
        self._rates = self.length / np.maximum(speed, 1e-6 * speed.max())

    def name(self):
        return self.label

    def picks(self):
        return (self.pick,) if self.pick else ()

    def same_as(self, other):
        """Is it the same line, picked once more?"""
        near = max(_SAME, 1e-6 * self.length)
        if abs(self.length - other.length) > near:
            return False
        own, its = (s.points(np.array([0.0, 0.3, 0.5, 0.7, 1.0]))
                    for s in (self, other))
        return min(np.abs(own - its).max(),
                   np.abs(own - its[::-1]).max()) < near

    def reverse(self):
        self.forward = not self.forward
        self.shift = self.shift[::-1]
        self.ends = self.ends[::-1]

    def parameters(self, shares):
        """Of the edge, at shares of its length, in the ring's order."""
        x = np.asarray(shares, float)
        x = x if self.forward else 1.0 - x
        k = np.clip(np.searchsorted(self._shares, x, "right") - 1, 0,
                    _NODES - 1)
        low, high = self._shares[k], self._shares[k + 1]
        h = high - low
        t = (x - low) / h
        p, q = self._lines[k], self._lines[k + 1]
        m, n = self._rates[k] * h, self._rates[k + 1] * h
        # the table turned round, as a cubic: no kinks at its lines
        limit = 3.0 * (q - p)
        m, n = np.minimum(m, limit), np.minimum(n, limit)
        a, b = 2 * (p - q) + m + n, 3 * (q - p) - 2 * m - n
        return np.clip(p + t * (m + t * (b + t * a)), *self.edge
                       .ParameterRange)

    def _raw(self, shares):
        """Points, unit tangents and curvature vectors, as picked."""
        points, tangents, curves = [], [], []
        for t in self.parameters(shares):
            points.append(array(self.edge.valueAt(t)))
            one = array(self.edge.derivative1At(t))
            two = array(self.edge.derivative2At(t))
            speed = max(one @ one, 1e-300)
            way = one / math.sqrt(speed)
            tangents.append(way if self.forward else -way)
            curves.append((two - (two @ way) * way) / speed)
        return np.array(points), np.array(tangents), np.array(curves)

    def _moved(self, shares, points, tangents):
        """With the gaps at its ends closed."""
        if not self.shift.any():
            return points, tangents
        x = np.asarray(shares)[:, None]
        points = points + (1 - x) * self.shift[0] + x * self.shift[1]
        return points, unit(tangents + (self.shift[1] - self.shift[0])
                            / self.length)

    def points(self, shares):
        raw = self._raw(shares)
        return self._moved(shares, *raw[:2])[0]

    def line(self, shares):
        """Points and unit tangents."""
        raw = self._raw(shares)
        return self._moved(shares, *raw[:2])

    def places(self, shares):
        points, tangents, curves = self._raw(shares)
        if self.order and self.skin is not None:
            onward, normals, bends = self._support(
                self.skin, self.turn, points, tangents)
        else:
            onward = normals = np.zeros_like(points)
            bends = np.zeros((len(points), 3, 3))
        points, tangents = self._moved(shares, points, tangents)
        return Places(points, tangents, curves, onward, normals, bends)

    # -- the neighbour ---------------------------------------------------

    @staticmethod
    def _support(skin, turn, points, tangents):
        onward, normals, bends = [], [], []
        for point, tangent in zip(points, tangents):
            du, dv, normal, second = skin.forms(
                *skin.parameter(App.Vector(*point)))
            forms = np.array((du, dv))
            metric = forms @ forms.T
            back = np.linalg.pinv(metric) @ forms
            second = np.array(((second[0], second[1]),
                               (second[1], second[2])))
            way = np.cross(normal, tangent)
            size = np.linalg.norm(way)
            onward.append(turn * way / max(size, 1e-300))
            normals.append(turn * normal)
            bends.append(turn * back.T @ second @ back)
        return np.array(onward), np.array(normals), np.array(bends)

    def _turn_of(self, skin):
        """+1 or -1: the side of the edge on which the support is not; 0 if
        it is on both."""
        votes = 0
        shares = np.array([0.2, 0.35, 0.5, 0.65, 0.8])
        points, tangents, _curves = self._raw(shares)
        size = min(self.length, math.sqrt(max(skin.face.Area, 1e-300)))
        for point, tangent in zip(points, tangents):
            at = skin.parameter(App.Vector(*point))
            du, dv, normal, _second = skin.forms(*at)
            way = unit(np.cross(normal, tangent))
            forms = np.array((du, dv))
            step = np.linalg.pinv(forms @ forms.T) @ forms @ way
            for share in (1e-3, 1e-2, 1e-4):
                there, back = (skin.face.isPartOfDomain(*skin.in_range(
                    at + sign * share * size * step)) for sign in (1, -1))
                if there != back:
                    votes += 1 if back else -1
                    break
        return (votes > 0) - (votes < 0)

    def choose(self, inward):
        """Settle which surface is continued, and to which side. inward:
        unit vectors into the patch at shares 1/4, 1/2 and 3/4. Returns
        whether the patch takes the place of the support."""
        shares = np.array([0.25, 0.5, 0.75])
        best = None
        for face in self.faces:
            skin = Skin(face)
            points, tangents, _curves = self._raw(shares)
            turn = self._turn_of(skin)
            onward = self._support(skin, turn or 1, points, tangents)[0]
            agree = float(np.median((onward * inward).sum(axis=1)))
            replaces = False
            if not turn or agree < -0.9:
                # on both sides, or only where the patch will be
                turn = (turn or 1) * (1 if agree >= 0 else -1)
                agree, replaces = abs(agree), True
            if best is None or agree - replaces > best[0]:
                best = agree - replaces, skin, turn, replaces
        if best is None:
            return False
        _agree, self.skin, self.turn, replaces = best
        return replaces


# -- the ring -----------------------------------------------------------------


def smooth_parts(edge):
    """An edge cut where it has a corner, as a line of several pieces stored
    as one curve has; and where it closes, if it does so with a corner."""
    curve = edge.Curve
    first, last = edge.ParameterRange
    cuts = []
    if isinstance(curve, Part.BSplineCurve):
        tiny = 1e-7 * (last - first)
        for knot, count in zip(curve.getKnots(), curve.getMultiplicities()):
            if count >= curve.Degree and first + tiny < knot < last - tiny:
                ways = [curve.tangent(knot + t)[0] for t in (-tiny, tiny)]
                if math.degrees(ways[0].getAngle(ways[1])) > _KINK:
                    cuts.append(knot)
    if not cuts and edge.isClosed() and math.degrees(
            edge.tangentAt(first).getAngle(edge.tangentAt(last))) > _SMOOTH:
        cuts = [(first + last) / 2]
    if not cuts:
        return [edge]
    at = [first, *cuts, last]
    return [curve.toShape(a, b) for a, b in zip(at, at[1:])]


def once(sides):
    """(the sides without those picked twice, the names of these). The one
    with the higher continuity counts."""
    kept, twice = [], []
    for side in sorted(sides, key=lambda s: -s.order):
        if any(side.same_as(other) for other in kept):
            twice.append(side.name())
        else:
            kept.append(side)
    return kept, twice


def place_text(point):
    return "({:.4g}, {:.4g}, {:.4g})".format(*point)


def _inputs(sides):
    names = ("Boundary", "BoundaryTangent", "BoundaryCurvature")
    return sorted({names[s.order] for s in sides})


def rings(sides, widest):
    """The sides in order: ([[side, …] for each ring], [(gap, place)]).
    Gaps up to widest are closed, both ends moving half the way."""
    ends = [(k, e) for k, s in enumerate(sides) if not s.closed
            for e in (0, 1)]
    places = np.array([sides[k].ends[e] for k, e in ends]).reshape(-1, 3)
    far = np.linalg.norm(places[:, None] - places[None], axis=2)
    far[np.tril_indices(len(ends))] = np.inf
    for a in range(0, len(ends), 2):   # not with itself
        far[a, a + 1] = np.inf
    partner = {}
    for flat in np.argsort(far, axis=None, kind="stable"):
        a, b = divmod(int(flat), max(len(ends), 1))
        if len(partner) == len(ends) or far[a, b] == np.inf:
            break
        if a not in partner and b not in partner:
            partner[a], partner[b] = b, a
    gaps = []
    for a, (k, e) in enumerate(ends):
        b = partner.get(a)
        if b is None:
            raise GenSurfError(
                "ring-open", Words(
                    "the ring of edges is open at {}, an end of {}: no other "
                    "edge starts there",
                    place_text(places[a]),
                    sides[k].name()), _inputs([sides[k]]),
                sides[k].picks())
        if b < a:
            continue
        gap = float(np.linalg.norm(places[a] - places[b]))
        other = sides[ends[b][0]]
        least = _OF_EDGE * min(sides[k].length, other.length)
        if gap > max(widest, least):
            raise GenSurfError(
                "ring-open", Words(
                    "the ring of edges is open between {}, an end of {}, and "
                    "{}, an end of {}",
                    place_text(places[a]), sides[k].name(),
                    place_text(places[b]), other.name()),
                _inputs([sides[k], other]), sides[k].picks() + other.picks())
        if gap > max(min(widest, least), _SAME):
            raise GenSurfError(
                "ring-gap", Words(
                    "the ring of edges has a gap of {:.3g} mm at {}, between "
                    "{} and {}",
                    gap, place_text((places[a] + places[b]) / 2),
                    sides[k].name(), other.name())
                + (Words("; gaps of up to {:g} mm are closed", widest)
                   if gap > widest else ", a large part of the edge itself"),
                _inputs([sides[k], other]),
                sides[k].picks() + other.picks())
        if gap > _SAME:
            gaps.append((gap, (places[a] + places[b]) / 2))
        if gap > 1e-9:
            middle = (places[a] + places[b]) / 2
            sides[k].shift[e] = middle - places[a]
            other.shift[ends[b][1]] = middle - places[b]
    out, used = [[s] for s in sides if s.closed], set()
    for a, (k, e) in enumerate(ends):
        if k in used or e:
            continue
        ring, at = [], a
        while ends[at][0] not in used:
            k, e = ends[at]
            used.add(k)
            if e:        # entered at its end
                sides[k].reverse()
            ring.append(sides[k])
            at = partner[at ^ 1]
        out.append(ring)
    return out, sorted(gaps, key=lambda g: -g[0])


# -- corners ------------------------------------------------------------------


class Corner:
    """Where one side ends and the next starts. lean: degrees between what
    the two say about the tangent plane; twist and bend: how much they
    differ in these, as a share of the larger one or of a bend too small to
    see."""

    def __init__(self, before, after, size):
        self.sides = before, after
        a = before.places(np.array([1.0]))
        b = after.places(np.array([0.0]))
        self.point = a.point[0]
        cosine = float(np.clip(a.tangent[0] @ b.tangent[0], -1, 1))
        self.turn = math.degrees(math.acos(cosine))
        #: square to both sides; which way tells the turn of the ring
        self.way = unit(np.cross(a.tangent[0], b.tangent[0]))
        self.lean = self.twist = self.bend = 0.0
        #: what cannot be kept near this corner, for each of the two: from
        #: this order on
        self.lost = [3, 3]
        smooth = self.turn < _SMOOTH or self.turn > 180 - _SMOOTH
        flat = _FLAT / size
        if before.order and after.order:
            self.lean = math.degrees(math.acos(float(np.clip(
                a.normal[0] @ b.normal[0], -1, 1))))
            if not smooth:
                ways = a.tangent[0], b.tangent[0]
                self.twist = self._differ(
                    *(ways[0] @ p.bend[0] @ ways[1] for p in (a, b)), flat)
        for k, (own, other, here, there) in enumerate(
                ((before, after, a, b), (after, before, b, a))):
            if not own.order:
                continue
            if not other.order:
                lean = math.degrees(math.asin(min(1.0, abs(float(
                    here.normal[0] @ there.tangent[0])))))
                self.lean = max(self.lean, lean)
            if own.order == 2:
                if smooth and other.order == 2:
                    way = here.onward[0]
                    bends = [way @ p.bend[0] @ way for p in (here, there)]
                else:
                    way = there.tangent[0]
                    bends = [way @ here.bend[0] @ way,
                             float(there.curve[0] @ here.normal[0])]
                bend = self._differ(*bends, flat)
                self.bend = max(self.bend, bend)
                if bend > _BEND:
                    self.lost[k] = 2
            if self.twist > _BEND:
                self.lost[k] = min(self.lost[k], 2)
            if self.lean > _LEAN:
                self.lost[k] = 1

    def disagrees(self):
        """Is it impossible, by more than what counts as smooth, to do at
        this corner what both sides ask for?"""
        both = max(s.order for s in self.sides) == 2
        return self.lean > TANGENT or \
            both and max(self.bend, self.twist) > CURVATURE

    @property
    def reach(self):
        """The share of an edge that is let go at this corner."""
        return NEAR + (_FAR - NEAR) * min(self.lean / 45.0, 1.0)

    @staticmethod
    def _differ(one, other, flat):
        return abs(one - other) / max(abs(one), abs(other), flat)


def corners(ring, size):
    if len(ring) == 1:
        return []
    return [Corner(a, b, size) for a, b in zip(ring, ring[1:] + ring[:1])]
