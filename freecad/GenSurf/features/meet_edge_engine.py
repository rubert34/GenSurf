"""An edge of a surface made to meet another surface.

At every place of the edge three things are added to the surface: a shift
onto the target; a turn about the target's own direction until the surface
leaves it in its tangent plane; and the bend that the target has in that
direction. The common edge settles the bend along it and the common tangent
plane the twist, so this one number makes the curvature equal in all
directions. meet_edge_sheet makes the three fade into the surface.

Across the edge this is exact. Along it the three are fitted by splines on
the surface's own knots, with more knots where the finished surface would
still miss the target by more than a fraction of what counts as a miss.
Two opposite edges are changed at once: what is done at one has faded, with
its slope and its bend, before it gets to the other.
"""

from collections import namedtuple

import numpy as np

from . import loft_engine
from .base import GenSurfError
from .continuation import Slopes
from .loft_frame import array
from .meet_edge_sheet import Jet, Rim, greville, split_spans
from .meet_edge_target import Pairing, bends, dot
from .smooth import basis

#: what counts as a miss: mm at the size of 100 mm, degrees, and a part of
#: the largest curvature of the target
GAP, ANGLE, BEND = LIMITS = (1e-3, 0.05, 0.02)
_GOALS = (2e-4, 0.01, 0.005)    # of the fit
_FLAT = 0.1          # curvature times size that counts as flat
STEEP, SQUARE = 60.0, 85.0    # degrees to the target
_MOST = 250          # knots along the edge
_CLOSEST = 2e-4      # of the edge: knots do not get closer
#: where the target's curvature jumps no surface can follow: how far to each
#: side of it a difference is left, and how close knots get for it
_LEFT, _CLOSE = 0.04, 0.011
_PLACES = (0.06, 0.28, 0.5, 0.72, 0.94)     # of a span: where the fit looks
_BETWEEN = (0.17, 0.39, 0.83)   # where the result is measured: elsewhere

#: what was measured at places of an edge: shares of its length, points,
#: and distances, degrees and differences of the curvature
Measured = namedtuple("Measured", "shares points gaps angles bends")


def _between(stops, parts):
    return (stops[:-1, None] + np.diff(stops)[:, None]
            * np.array(parts)).ravel()


class Meeting:
    """One edge of the sheet and its target."""

    def __init__(self, rim, target, order, end_to_end, tension, other_side,
                 size):
        """order: 0 position, 1 tangent, 2 curvature; size: of the whole
        surface."""
        self.rim, self.target, self.order = rim, target, order
        self._pull, self._flat = tension, _FLAT / size
        self.border = rim.border()     # before the change
        self.pairing = Pairing(self.border, target, end_to_end)
        #: [(change of the curvature, place)] where the target's jumps
        self.jumps = target.jumps(*self.pairing.ends)
        #: the largest curvature of the target along the edge
        self.most = 0.0
        self.steep = (0.0, None)    # degrees, and where if not everywhere
        self.over = False           # runs back over the target
        self.reach = None
        self.parts = None
        self._side = 1.0
        knots = rim.knots
        us = _between(np.linspace(knots[0], knots[-1], 34), (0.5,))
        us = np.concatenate((knots[:1], us, knots[-1:]))
        if target.supported:
            self._choose_side(us[1:-1:3], other_side)
        self.before = self._as_it_is(us, end_to_end)

    def _as_it_is(self, us, end_to_end):
        """How the surface meets the target before it is changed: from the
        nearest places of it, except that ends may have to go to ends."""
        jet = self.border.jet(us)
        xs = self.target.nearest(jet.p)
        if end_to_end and not self.target.closed:
            xs[0], xs[-1] = 0.0, 1.0
        spots = self.target.at(xs)
        past = np.abs(dot(jet.p - spots.points, spots.ahead))
        #: how far each end is past the end of the target, where it is
        self.past = [float(past[k]) if over else 0.0 for k, over in zip(
            (0, -1), self.pairing.overhangs)]
        return self._compared(us, jet, spots)

    # -- what the surface has to do there -------------------------------------

    def _across(self, jet, spots):
        """(how much of its direction runs along the target, the rest)"""
        along = dot(jet.v, spots.ahead)
        return along, jet.v - spots.ahead * along[:, None]

    def _choose_side(self, us, other_side):
        """Which way is on from the target. A surface that leaves the edge
        clearly to one side goes on to that side, else to the one where the
        target has ended."""
        jet = self.border.jet(us)
        xs = self.pairing.at(us)
        spots = self.target.at(xs)
        rest = self._across(jet, spots)[1]
        size = np.linalg.norm(rest, axis=1)
        good = size > 1e-9 * size.max()
        on = np.cross(spots.normal, spots.ahead)
        lean = dot(rest, on) / np.maximum(size, 1e-300)
        free, back = (self.target.outside(xs, way * on) for way in (1, -1))
        votes = np.where(np.abs(lean) > 0.2, 4 * lean,
                         free.astype(float) - back)
        self._side = 1.0 if votes[good].sum() >= 0 else -1.0
        if other_side:
            self._side = -self._side
        ahead, behind = (free, back) if self._side > 0 else (back, free)
        self.over = bool((~ahead & behind)[good].mean() > 0.5)
        steep = np.degrees(np.arcsin(np.clip(np.abs(dot(
            rest, spots.normal)) / np.maximum(size, 1e-300), 0, 1)))
        steep = np.where(good, steep, 0.0)
        worst = int(steep.argmax())
        alike = np.ptp(steep[good]) < 1.0
        self.steep = float(steep[worst]), None if alike else float(
            self.border.shares(us[worst:worst + 1])[0])

    def _wanted(self, us):
        """What to add to the rows of the rim at the places us."""
        jet = self.border.jet(us)
        spots = self.target.at(self.pairing.at(us))
        shift = spots.points - jet.p
        turn = bow = np.zeros_like(shift)
        if self.order:
            along, rest = self._across(jet, spots)
            size = np.linalg.norm(rest, axis=1)
            on = self._side * np.cross(spots.normal, spots.ahead)
            way = self._pull * (spots.ahead * along[:, None]
                                + on * size[:, None])
            turn = way - jet.v
        if self.order == 2:
            b = np.cross(spots.normal, spots.ahead)
            form = bends(spots.du, spots.dv, spots.second, spots.ahead, b)
            parts = np.stack((dot(way, spots.ahead), dot(way, b)), axis=1)
            bend = np.einsum("ni,nij,nj->n", parts, form, parts)
            bow = spots.normal * (bend - dot(jet.vv, spots.normal))[:, None]
        w, w1, w2 = jet.w
        return np.stack((w * shift, w1 * shift + w * turn,
                         w2 * shift + 2 * w1 * turn + w * bow))

    # -- the fit ------------------------------------------------------------

    def fit(self):
        """Control values along the edge; returns where they are not good
        enough yet: [(from, to, how many parts)]."""
        rim = self.rim
        knots, degree = rim.knots, rim.degree
        places = greville(knots, degree)
        wanted = self._wanted(places)
        self.parts = np.linalg.solve(
            basis(knots, places, 0, degree),
            wanted.swapaxes(0, 1).reshape(len(places), -1)).reshape(
                len(places), 3, 3).swapaxes(0, 1)
        stops = np.unique(knots)
        us = _between(stops, _PLACES)
        found = self._compared(us, rim.border().plus(self.parts).jet(us),
                               self.target.at(self.pairing.at(us)))
        found.bends[self._at_jumps(stops, us)] = 0.0
        past = self._past(found, _GOALS).reshape(len(stops) - 1, -1)
        out = []
        for a, b, worst in zip(stops, stops[1:], past.max(axis=1)):
            if worst > 1.0:
                out.append((a, b, 2 if worst < 20 else 4))
        return out

    def _at_jumps(self, stops, us):
        """Which places are so near to a jump of the target's curvature that
        more knots would not help."""
        near = np.zeros(len(us), bool)
        if self.order < 2:
            return near
        xs = self.pairing.at(us)
        for change, x in self.jumps:
            if self.part_of(change) > _GOALS[2]:
                near |= self.target.apart(xs, x) < _LEFT
        shares = self.border.shares(stops)
        return near & (np.diff(shares) < _CLOSE).repeat(len(_PLACES))

    def _past(self, found, limits):
        """How much is missed at every place, in units of the limits."""
        rows = [found.gaps / limits[0]]
        if self.order:
            rows.append(found.angles / limits[1])
        if self.order == 2:
            rows.append(self.part_of(found.bends) / limits[2])
        return np.max(rows, axis=0)

    def part_of(self, bend):
        """A difference in curvature as a part of the largest curvature that
        the target has along the edge."""
        return bend / max(self.most, self._flat)

    # -- how close it is ----------------------------------------------------

    def _compared(self, us, jet, spots):
        rest = jet.p - spots.points
        rest = rest - spots.ahead * dot(rest, spots.ahead)[:, None]
        gaps = np.linalg.norm(rest, axis=1)
        if not self.target.closed:     # past an end it is not square
            whole = np.linalg.norm(jet.p - spots.points, axis=1)
            gaps[[0, -1]] = whole[[0, -1]]
        angles = differences = np.zeros(len(us))
        if self.target.supported:
            angles, differences = self._turned(jet, spots)
        return Measured(self.border.shares(us), jet.p / self.rim.scale,
                        gaps, angles, differences)

    def _turned(self, jet, spots):
        """(degrees, largest difference of the curvature in any direction)
        at every place; 0 where the surface has no tangent plane."""
        normal = np.cross(jet.u, jet.v)
        size = np.linalg.norm(normal, axis=1)
        sides = np.linalg.norm(jet.u, axis=1) * np.linalg.norm(jet.v, axis=1)
        good = size > 1e-7 * np.maximum(sides, sides.max() * 1e-3)
        angles, differences = np.zeros((2, len(size)))
        if not good.any():
            return angles, differences
        normal = normal[good] / size[good, None]
        ahead, other = spots.ahead[good], spots.normal[good]
        cosine = dot(normal, other)
        sine = np.linalg.norm(np.cross(normal, other), axis=1)
        angles[good] = np.degrees(np.arctan2(sine, np.abs(cosine)))
        across = np.cross(other, ahead)
        target = bends(spots.du[good], spots.dv[good], spots.second[good],
                       ahead, across)
        second = np.stack([dot(d[good], normal)
                           for d in (jet.uu, jet.uv, jet.vv)], axis=1)
        second *= np.sign(cosine)[:, None]
        have = bends(jet.u[good], jet.v[good], second, ahead, across)
        differences[good] = np.abs(np.linalg.eigvalsh(
            have - target)).max(axis=1)
        self.most = max(self.most, float(np.abs(
            np.linalg.eigvalsh(target)).max()))
        return angles, differences

    def measure(self, surface):
        """The finished surface itself, asked at places between those that
        were fitted, and compared with the nearest places of the target."""
        rim = self.rim
        stops = np.unique(rim.knots)
        if len(stops) < 34:
            stops = np.unique(np.append(stops, np.linspace(
                stops[0], stops[-1], 34)))
        us = np.concatenate((stops[:1], _between(stops, _BETWEEN), stops[-1:]))
        slopes, rows = Slopes(surface), {}
        ways = [(i, k) for i in range(3) for k in range(3 - i)]
        for u in us:
            at = rim.both(u, 0.0)
            s, t = slopes.first(*at)
            ss, st, tt = slopes.second(*at)
            if not rim.across:
                s, t, ss, tt = t, s, tt, ss
            for key, d in zip(ways, (surface.value(*at), t, tt, s, st, ss)):
                flip = -1.0 if rim.end and key[1] == 1 else 1.0
                rows.setdefault(key, []).append((*(array(d) * (
                    rim.scale * flip)), float(key == (0, 0))))
        jet = Jet({key: np.array(row) for key, row in rows.items()})
        xs = self.target.nearest(jet.p)
        self.after = self._compared(us, jet, self.target.at(xs))
        return self.after

    def fits(self, found):
        return bool(self._past(found, LIMITS).max() <= 1.0)

    def misses(self):
        """Of every measured place of the finished surface: is the aim
        missed there?"""
        return self._past(self.after, LIMITS) > 1.0


class _Look(loft_engine.Net):
    """Any surface, for the search for folds."""

    def __init__(self, us, vs, values):
        self.strips, self.stations, self.values = us, vs, values


class Meet:
    """The whole sheet with one or two edges that meet something. issues
    holds what there is to say about it."""

    def __init__(self, sheet, meetings, share):
        """share: of the surface that the change may reach."""
        self.sheet, self.issues = sheet, []
        self.meetings = meetings
        self.todo = [m for m in meetings
                     if not (m.fits(m.before) and m._pull == 1.0)]
        self.surface = None
        if not self.todo:
            return
        folded = self._folds(sheet.points)
        for m in self.todo:
            joint = m.rim.first_joint()
            reach = m.rim.deep(share)
            m.cut_short = joint < reach * (1 - 1e-9)
            m.reach = min(reach, joint)
        for m in self.todo:
            m.reach = m.rim.prepare(m.reach)
        self._fit()
        points = sheet.points.copy()
        for m in self.todo:
            points += m.rim.added(m.parts, m.reach)
        self.surface = sheet.changed(points)
        self.moved = self._moved(points)
        if not folded and self._folds(points):
            raise GenSurfError(
                "meet-folds", "the changed surface folds over itself. Try a "
                "longer reach", ["Reach"])
        for m in meetings:
            m.measure(self.surface)

    def _fit(self):
        """Fit both edges on common knots, as many as they need."""
        along = self.todo[0].rim.along
        while True:
            knots = np.unique(self.sheet.knots[along])
            spans = {}
            for m in self.todo:
                for a, b, parts in m.fit():
                    spans[a, b] = max(parts, spans.get((a, b), 0))
            new = split_spans(spans, _CLOSEST * (
                knots[-1] - knots[0]))
            if not new or len(knots) + len(new) > _MOST:
                return
            self.sheet.add_knots(along, sorted(new))

    def _moved(self, points):
        """What the change did to the rest of the surface."""
        us, vs = (np.linspace(k[0], k[-1], 33) for k in self.sheet.knots)
        after = points - self.sheet.points
        weights = self.sheet.weights[..., None]
        sheet = self.sheet
        at = [basis(k, x, 0, d) for k, x, d in zip(
            sheet.knots, (us, vs), sheet.degrees)]
        shift = np.einsum("up,vq,pqx->uvx", *at, after * weights,
                          optimize=True) / np.einsum(
                              "up,vq,pqx->uvx", *at, weights, optimize=True)
        far = np.linalg.norm(shift, axis=2)
        i, j = np.unravel_index(far.argmax(), far.shape)
        rim = self.todo[0].rim
        deep = (j if rim.across else i) / 32
        deep = 1 - deep if rim.end else deep
        place = self.surface.value(float(us[i]), float(vs[j]))
        # the other two borders: only what leads off their line
        sides = shift[[0, -1]] if rim.across else shift[:, [0, -1]].swapaxes(
            0, 1)
        lines = [sheet.values(us[[0, -1]], vs, 0, 1).swapaxes(0, 1),
                 sheet.values(us, vs[[0, -1]], 1, 0)][0 if rim.across else 1]
        ways = lines / np.maximum(np.linalg.norm(
            lines, axis=2, keepdims=True), 1e-300)
        aside = sides - ways * np.einsum(
            "sux,sux->su", sides, ways)[..., None]
        return Moved(float(far.max()), place, float(deep),
                     float(np.linalg.norm(aside, axis=2).max()))

    def _folds(self, points):
        sheet = self.sheet
        own, sheet.points = sheet.points, points
        try:
            parts = []
            for axis, knots in enumerate(sheet.knots):
                stops = {float(knots[0]), float(knots[-1])}
                for m in self.todo:
                    if m.rim.across == axis and m.reach:
                        stops.add(m.rim.parameter(m.reach))
                parts.append([np.array(pair) for pair in zip(
                    sorted(stops), sorted(stops)[1:])])
            return _Look(*parts, sheet.values).turns_over() is not None
        finally:
            sheet.points = own


#: how far the surface moved at most, where, how deep inside that is (0 to
#: 1), and how far its other two borders moved aside
Moved = namedtuple("Moved", "most place deep sides")


def rim_pair(sheet, across, end, scale):
    """The rim of the picked edge, and the one opposite."""
    return [Rim(sheet, across, e, scale) for e in (end, not end)]
