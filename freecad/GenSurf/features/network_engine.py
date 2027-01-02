"""The surface of a Network: through a grid of curves.

Described first, as one formula for every point (Gordon, 1969): a smooth
surface through the curves of one family, plus one through those of the
other, minus the one through the crossings, which would count twice. Two
things make the formula exact.

  1. All curves of a family have to pass the other ones at the same
     parameter. Each is walked at a speed of its own for that, which
     changes smoothly (Rising), or the surface would be creased along the
     curves that cross it.
  2. Where two curves miss each other, both are moved to one meeting point
     there, and smoothly less in between.

Supports along the borders, the fit of one light B-spline surface, and the
measuring are those of the Loft (loft_engine): a family takes the place of
its sections, the other one that of its rails.
"""

import math

import FreeCAD as App
import numpy as np

from ..words import Words, joined
from . import loft_engine
from .base import GenSurfError, WARNING
from .continuation import Slopes
from .loft_engine import CLOSE, Fit, Run, Support
from .loft_frame import Walk, array, unit
from .network_curves import ALONG, SLOT
from .smooth import Cyclic, Rising, Through

HALFWAY, ON_ALONG, ON_ACROSS = MEETING = (
    "Halfway", "Stay on along", "Stay on across")
_RUNS = dict(zip(MEETING, ("runs half-way between them",
                           "stays on the curves along",
                           "stays on the curves across")))
SMALL_GAP = 1e-3     # mm: less is not worth a question
_STEEP = 45.0        # degrees: curves that cross at less are uncertain
_UNEVEN = 0.15       # of the length
_SAMPLES, _STATIONS = 12, 3    # to begin with


def _degrees(angle):
    angle = math.degrees(angle)
    return f"{angle:.1f}°" if angle >= 0.15 else f"{angle:.2f}°"


class Curves:
    """A family over a common parameter x, from 0 to 1, at which all of
    them pass the curves of the other one."""

    def __init__(self, family, meeting):
        """meeting: the points where they have to pass, [i][j]"""
        self.family = family
        rows = [row for row in family.shares if row is not None]
        self.nodes = np.mean(rows, axis=0)
        self.spread = float(np.ptp(rows, axis=0).max())
        cyclic = family.closed
        self.blend = (Cyclic if cyclic else Through)(self.nodes)
        self.maps = [None if row is None else Rising(self.nodes, row, cyclic)
                     for row in family.shares]
        self.walks = [None if section is None else Walk(section)
                      for section in family.walks]
        self.shifts = meeting - np.array(family.spots)
        self._meeting = meeting
        self._known = {}

    def drawn(self, xs):
        """The curves as they were picked: (order, curve, x, xyz)."""
        todo = np.array([x for x in dict.fromkeys(xs.tolist())
                         if x not in self._known])
        if len(todo):
            out = np.zeros((3, len(self.walks), len(todo), 3))
            for i, (walk, rising) in enumerate(zip(self.walks, self.maps)):
                if walk is None:
                    out[0, i] = self._meeting[i, 0]
                    continue
                at, d1, d2 = (rising.at(todo, n)[:, None] for n in range(3))
                p, c1, c2 = walk.at(at[:, 0])
                out[:, i] = p, c1 * d1, c2 * d1 ** 2 + c1 * d2
            for k, x in enumerate(todo.tolist()):
                self._known[x] = out[:, :, k]
        return np.stack([self._known[x] for x in xs.tolist()], axis=2)

    def points(self, xs):
        """The same, moved to the meeting points."""
        out = self.drawn(xs)
        for n in range(3):
            out[n] += np.einsum("xj,ijc->ixc", self.blend.weights(xs, n),
                                self.shifts)
        return out

    def less_smooth(self):
        """[(curve, crossing)] where the speed had to change abruptly."""
        out = []
        for i, rising in enumerate(self.maps):
            if rising is None or rising.slopes is None:
                continue
            inner = self.nodes if self.family.closed else self.nodes[1:-1]
            jumps = np.abs(rising.at((inner + 1e-9) % 1.0, 2)
                           - rising.at((inner - 1e-9) % 1.0, 2))
            out.append((i, int(jumps.argmax())
                        + (0 if self.family.closed else 1)))
        return out


class _Places:
    """What Fit and Check want to know of a Loft's frame."""
    cuts = ()

    def __init__(self, curves):
        self.closed = self.smooth_seam = curves.family.closed
        self.rail_u = [float(x) for x in curves.nodes]
        self.sections = curves.points


class _Rails:
    """What they want to know of its rails."""

    def __init__(self, curves):
        self._curves = curves

    def points(self, vs):
        points, ahead = self._curves.points(np.asarray(vs, float))[:2]
        return points, unit(ahead)


class Patch(Run):
    """The formula: u runs along the first family, v along the second."""

    def __init__(self, first, second, meeting):
        self.first, self.second = first, second
        self.frame = _Places(first)
        self.low, self.high = 0, len(first.walks) - 1
        self.rails = second.walks
        self.pairing = _Rails(second)
        self.vs = self.stops = second.nodes
        self.blend = second.blend
        self.corners = []
        self.side_rails, self.sides, self.ends = {}, {}, {}
        self.borders, self._end_values, self._cache = {}, {}, {}
        self._meeting = meeting

    def guided(self, us, vs):
        us, vs = np.asarray(us, float), np.asarray(vs, float)
        weights = self.blend.weights(vs)
        out = np.einsum("vi,oiux->ovux", weights, self._sections(us))
        left = self.pairing.points(vs)[0] - np.einsum(
            "vi,ijx->jvx", weights, self._meeting)
        for n in range(3):
            out[n] += np.einsum("uj,jvx->vux",
                                self.first.blend.weights(us, n), left)
        return out


class Neighbour(Support):
    """A support that curves may miss by what nobody sees. Less than that
    is spread along the border; more is said, and the support is met a
    little further on."""
    turn = math.radians(0.05)

    def __init__(self, border, width, size):
        """width: to the next curve; size: of the whole network"""
        super().__init__(border.face, border.order, bool(border.end), width,
                         border.name, border.slot)
        self.bend = 1e-3 / size


class Border:
    """A border with a support. end: 0 for the first, 1 for the last curve
    of its family; order: 1 tangent, 2 curvature; slot: the property it
    was picked in."""

    def __init__(self, kind, end, face, order, slot):
        self.kind, self.end, self.slot = kind, end, slot
        self.face, self.order = face, order
        self.name = f"{'Last' if end else 'First'} {kind.lower()}"


class Network(loft_engine.Loft):
    """Builds the surface; issues holds what there is to say about it."""

    def __init__(self, grid, borders=(), meet=HALFWAY):
        self.grid, self.meet, self.issues = grid, meet, []
        self.scale = grid.found.scale
        along, across = grid.along, grid.across
        meeting = self._meeting_points(meet)
        self.along = Curves(along, meeting)
        self.across = Curves(across, meeting.swapaxes(0, 1))
        # a closed family has to be the one that u runs along
        self.turned = across.closed
        pair = (self.across, self.along) if self.turned else \
            (self.along, self.across)
        self.patch = Patch(*pair, meeting.swapaxes(0, 1) if self.turned
                           else meeting)
        self.runs = [self.patch]
        self._about_curves()
        self._supports(borders)
        self._off_support()
        self.fit = Fit(self.runs, self.patch.frame, _SAMPLES, _STATIONS)
        self.surface = self._finish()
        self.furthest = self._measure()
        self._judge()

    def _meeting_points(self, meet):
        """Where the curves pass each other: [along][across]."""
        a = np.array(self.grid.along.spots)
        b = np.array(self.grid.across.spots).swapaxes(0, 1)
        out = {HALFWAY: (a + b) / 2, ON_ALONG: a, ON_ACROSS: b}[meet].copy()
        for i, walk in enumerate(self.grid.along.walks):
            if walk is None:
                out[i] = a[i]    # a point stays where it is
        for j, walk in enumerate(self.grid.across.walks):
            if walk is None:
                out[:, j] = b[:, j]
        return out

    # -- what there is to say ---------------------------------------------

    def _warn(self, key, message, slots=(SLOT,)):
        self.issues.append(GenSurfError(key, message, slots,
                                        severity=WARNING))

    def _names(self, curves):
        return curves.family.names()

    def _about_curves(self):
        grid = self.grid
        angle, one, two = grid.worst(-grid.angles)
        if -angle < _STEEP:
            self._warn("network-shallow", Words(
                "{} and {} cross at only {:.0f}°. The surface is uncertain "
                "there",
                one, two, -angle))
        spread = self.unevenness()
        if spread > _UNEVEN:
            self._warn("network-uneven", Words(
                "the curves are divided very differently (by up to {:.0f} % "
                "of their length). Check the shape between them",
                100 * spread))
        for curves, others in ((self.along, self.across),
                               (self.across, self.along)):
            for i, j in curves.less_smooth():
                self._warn("network-less-smooth",
                           Words(
                               "{} had to be joined less smoothly: "
                               "reflections may break along {}",
                               self._names(curves)[i], self._names(others)[j]))
        if any(walk is None for family in (grid.along, grid.across)
               for walk in family.walks):
            self._warn("network-point", "the surface ends in a point. "
                       "Offsets and thickening may fail there; Fill is "
                       "often better")

    def unevenness(self):
        """How differently the curves are divided, as a share of their
        length."""
        return max(self.along.spread, self.across.spread)

    # -- supports -----------------------------------------------------------

    def _supports(self, borders):
        """Those along u = 0 and 1 first: the others have to know them."""
        self.supports = {}
        for border in sorted(borders, key=self._at_end):
            family, others = (self.along, self.across) \
                if border.kind == ALONG else (self.across, self.along)
            if family.walks[-border.end] is None:
                raise GenSurfError(
                    "network-point-support", Words(
                        "{} is a point, and a surface cannot meet a support "
                        "in a point; take the support away",
                        border.name), [border.slot])
            steps = np.diff(others.nodes)
            support = self.supports[border] = Neighbour(
                border, float(steps[-border.end]), self.grid.found.size)
            told = self.patch.set_end(border.end, support) \
                if self._at_end(border) else self.patch.set_side(
                    border.end, border.end * (len(family.walks) - 1),
                    support)
            for k, angle, _gap in told:
                self._clash(self._names(others)[k], border.name, angle,
                            [SLOT, border.slot])
            self._twists(border, support, {k for k, _a, _g in told})
        self._corners()

    def _twists(self, border, support, told):
        """Two supports that are tangent where they meet can still turn
        differently on the way there."""
        if not self._at_end(border):
            return
        for other, beside in self.supports.items():
            if self.patch.sides.get(other.end) is not beside:
                continue
            corner = other.end * (len(self.patch.rails) - 1)
            if corner not in told and any(
                    place == float(other.end)
                    for place, _reach in support.fades[0]):
                self._warn("network-corner-supports",
                           Words(
                               "the supports of {} and {} turn differently "
                               "where they meet. The surface meets that of "
                               "{} a little away from the corner",
                               border.name,
                               other.name,
                               border.name), [border.slot, other.slot])

    def _at_end(self, border):
        """Whether it is a border at v = 0 or 1."""
        return (border.kind == ALONG) != self.turned

    def _clash(self, curve, border, angle, properties):
        if abs(angle) > Neighbour.turn:
            self._warn("support-clash",
                       Words(
                           "{} leaves {} at {} to its support. Tangent is "
                           "not possible there: the surface follows {}, and "
                           "meets the support a little further on",
                           curve, border, _degrees(abs(angle)),
                           curve), properties)
        else:
            self._warn("support-clash",
                       Words(
                           "{} bends differently from the support of {}. "
                           "Curvature is not possible there: the surface "
                           "follows {}, and meets the support a little "
                           "further on",
                           curve, border, curve), properties)

    def _corners(self):
        """Two supports have to agree where they meet."""
        for one, first in self.supports.items():
            for two, second in self.supports.items():
                if one.kind != ALONG or two.kind == ALONG:
                    continue
                spot = self.grid.along.spots[-one.end][-two.end]
                turn = math.degrees(math.acos(min(abs(float(
                    first._plane(spot)[0].dot(second._plane(spot)[0]))),
                    1.0)))
                if turn > math.degrees(loft_engine._CONFLICT):
                    self._warn(
                        "network-corner-supports",
                        Words(
                            "the supports of {} and {} differ by {:.1f}° "
                            "where they meet. The surface cannot be tangent "
                            "to both there",
                            one.name, two.name, turn),
                        [one.slot, two.slot])

    def _off_support(self):
        for border, support in self.supports.items():
            if support.off > loft_engine._OFF:
                self._warn("off-support", Words(
                    "{} does not lie on its support (up to {} away)",
                    border.name, self.grid.found.text(support.off)),
                           [border.slot])

    # -- the finished surface -----------------------------------------------

    def _measure(self):
        """(distance, name) of the picked curve furthest from the finished
        surface, looked at between the places it was fitted to."""
        slopes, worst = Slopes(self.surface), (0.0, "")
        net = self.fit.nets[0]
        us = np.concatenate([loft_engine._between(
            strip, (0.23, 0.5, 0.81)) for strip in net.strips])
        vs = loft_engine._between(net.vs, (0.23, 0.5, 0.81))
        first, second = self.patch.first, self.patch.second
        for curves, others, xs, flip in ((first, second, us, False),
                                         (second, first, vs, True)):
            for i, row in enumerate(curves.drawn(xs)[0]):
                at = float(others.nodes[i])
                for x, point in zip(xs.tolist(), row):
                    gap = self._away(slopes, point,
                                     *((at, x) if flip else (x, at)))
                    worst = max(worst, (gap, self._names(curves)[i]))
        return worst

    def _away(self, slopes, point, u, v):
        """How far a point is from the surface, near (u, v)."""
        best = math.inf
        for _step in range(4):
            rest = point - array(self.surface.value(u, v))
            gap = float(np.linalg.norm(rest))
            if gap > best - 1e-9:
                break
            best = gap
            sides = np.column_stack([array(d) for d in slopes.first(u, v)])
            step = np.linalg.lstsq(sides, rest, rcond=1e-9)[0]
            u, v = (float(min(max(x, 0.0), 1.0)) for x in (u, v) + step)
        return min(best, gap)

    def _judge(self):
        """Say where the finished surface misses what it should meet."""
        mm = self.scale
        allowed = 10 * CLOSE + float(self.grid.gaps.max())
        if self.furthest[0] > allowed:
            self._warn("network-deviation", Words(
                "the surface leaves {} by up to {}",
                self.furthest[1], self.grid.found.text(self.furthest[0])))
        gap, one, two = self.grid.worst(self.grid.gaps)
        if gap > SMALL_GAP * mm:
            self._warn("network-gaps", Words(
                "curves miss each other by up to {} ({} with {}); the "
                "surface {}",
                self.grid.found.text(gap), one, two, _RUNS[self.meet]))
        v = self.fit.nets[0].turns_over()
        if v is not None:
            near = int(np.abs(self.patch.vs - v).argmin())
            raise GenSurfError(
                "network-folds", Words(
                    "the surface folds over itself near {}",
                    self._names(self.patch.first)[near]), [SLOT])
        for border, support in self.supports.items():
            angle = self.check.supports[support.name][0]
            if angle > loft_engine._CONFLICT:
                self._warn("support-missed", Words(
                    "the surface meets the support of {} at up to {:.2f}°, "
                    "not tangent",
                    border.name, math.degrees(angle)),
                           [border.slot])

    def measured(self):
        """In words: what was found, and how close the surface is."""
        grid, text = self.grid, self.grid.found.text
        gap, one, two = grid.worst(grid.gaps)
        n, m = grid.gaps.shape
        out = [Words(
            "{} along, {} across, {} crossings. Largest gap {}",
            n, m, n * m, text(gap)) + (Words(
                   " ({} with {}).",
                   one, two) if gap > 1e-6
                                 else "."),
               Words(
                   "Surface to curves, at most: {}.",
                   text(self.furthest[0])),
               Words(
                   "Unevenness of the crossings: {:.0f} %.",
                   100 * self.unevenness())]
        closely = self.check.closely() if self.supports else {}
        for border in self.supports:
            angle, bend, most = closely[border.name]
            line = Words(
                "{}: {:.2f}° from tangent",
                border.name, math.degrees(angle))
            if border.order == 2:
                line += Words(
                    ", {:.0f} % from the curvature of the support",
                    100 * bend / max(most, 1e-4))
            out.append(line + ".")
        out.append(Words(
            "Control points {} × {}.",
            self.surface.NbUPoles, self.surface.NbVPoles))
        return joined("\n", out)

    def shape(self):
        surface = self.surface.copy()
        if self.scale != 1.0:
            surface.scale(App.Vector(), 1.0 / self.scale)
        return surface.toShape()
