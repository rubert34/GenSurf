"""Edge Fillet with GenSurf's own rolling ball (``rolling``): for what the
kernel has no answer to.

  * Untouched edges: where the fillet is wider than the face beside it, the
    ball rests on the edge where that face ends, and this edge stays.
  * A spine: circles square to a curve instead of a ball.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .fillet_options import CONIC, RADIUS, RADIUS_OF, _range
from .fillet_radii import Course, STRAIGHT, meeting
from .partly import gap_to, points_along
from .rolled_in import Ending, RolledIn, _Strip
from .rolling import Rolling, Track
from .rolling_edges import Beside, Rim, first_ball, grown
from .rolling_guides import Guide, Guided, _Way, one_wire
from .rolling_section import Arc, Conic, Eased
from .rolling_strip import Path
from .smooth import Line

_STARTS = 0.5, 0.41, 0.62, 0.27, 0.77, 0.13, 0.89, 0.04, 0.96
_NEAR = 1e-4        # of the radius: the same place
_TRIES, _ROUGH = 8, 0.04     # to find the largest size that fits

UNTOUCHED, SPINE = "Untouched", "Spine"
SLOTS = (
    (UNTOUCHED, "Untouched edges: the fillet stops there (optional)",
     ("Edge",), True, True),
    (SPINE, "Spine (blank: a rolling ball)", ("Edge", "Wire"), True),
)
OPTIONS = (
    ("App::PropertyLinkSubList", UNTOUCHED, "Fillet",
     "Edges that stay as they are. Where the fillet is wider than the face "
     "beside it, it ends on the edge: it is tangent to the other face only, "
     "and keeps its size", None),
    ("App::PropertyLinkSub", SPINE, "Fillet",
     "A curve that the sections of the fillet are square to. Without one, "
     "they are those of a rolling ball", None),
)


def wants_rolling(obj):
    """Is anything asked for that only the rolling ball can do?"""
    return bool(obj.Untouched or obj.Spine)


def _there(edge, shape):
    """The edges of a shape that lie on another one: it, or its parts."""
    line = edge.Curve.toShape(*edge.ParameterRange)
    near = 1e-6 * (1.0 + edge.Length)
    return [e for e in shape.Edges if not e.Degenerated and all(
        gap_to(line, p) < near
        for p in points_along(e, 0.0, 0.13, 0.5, 0.79, 1.0))]


class RolledEdges:
    """One recompute of an Edge Fillet with the rolling ball."""

    def __init__(self, feature, obj, untouched):
        self.feature, self.obj, self.untouched = feature, obj, untouched
        self.spine = one_wire(obj.Spine, SPINE) if obj.Spine else None
        self.wider = feature._wider(obj)

    def _section(self):
        if self.wider:
            return Eased(self.wider)
        return Conic(self.obj.ConicParameter) if self.obj.Section == CONIC \
            else Arc()

    def _course(self, closed):
        feature, obj = self.feature, self.obj
        stops = feature.stops(obj)
        if self.wider and obj.Size == RADIUS and \
                obj.RadiusOf == RADIUS_OF[0]:
            stops = [(at, size * self.wider) for at, size in stops]
        course = Course(stops, obj.Between, closed)
        if self.wider and obj.Between == STRAIGHT and len(course.at) > 2 \
                and np.ptp(course.size):
            raise GenSurfError(
                "fillet-kinks", "straight changes of size meet at an angle, "
                "which curvature-continuous sides cannot follow: choose "
                "Smooth", ("Between", "Continuity"))
        return course

    def build(self, shape, chains):
        """(shape with a fillet along all chains, about how large it is)"""
        if self.spine is not None and len(chains) > 1:
            raise GenSurfError(
                "spine-one-run", "with a spine, pick one edge, or edges that "
                "run on into each other smoothly", ("Edges", SPINE))
        if any(any(both) for both in meeting(chains)):
            raise GenSurfError(
                "fillet-corner", "with untouched edges, fillets that meet at "
                "a corner cannot be made: round these edges one after the "
                "other, each with an Edge Fillet of its own", ("Edges",))
        obj, feature, untouched = self.obj, self.feature, self.untouched
        made, radii = [], []
        for number, chain in enumerate(chains):
            if number:      # the shape is another one by now
                chain = chain.on(shape)
                untouched = [e for edge in untouched
                             for e in _there(edge, shape)]
            if chain is None:
                raise RolledIn.failed()
            one = RolledEdge(shape, chain, obj.Size.lower(),
                             self._course(chain.closed), self._section(),
                             untouched, self.spine)
            shape = one.build()
            made.append(one)
            radii += [b.radius for b in one.strip.track.balls]
        feature.runs = chains
        feature.mark(obj, chains, sorted(feature.stops(obj)))
        self._tell(made, min(radii), max(radii))
        return shape, max(radii)

    def _tell(self, made, least, most):
        feature, obj = self.feature, self.obj
        rests = sum(len(one.rests) for one in made)
        if self.wider:
            for one in made:
                one.section.measure([one.strip])
                feature.tell_eased(obj, one.section, least, most)
        else:
            touches = "" if obj.Section != CONIC else \
                ", of the ball that touches along the same lines"
            feature.finding = Words(
                "Radius {}{}.",
                _range(least, most), touches)
        if rests:
            feature.finding += "\nEnds on " + (
                "one untouched edge" if rests == 1 else
                Words(
                    "{} untouched edges",
                    rests)) + "; tangent to the other side."
        elif obj.Untouched:
            feature.finding += "\nThe fillet does not get as far as the " \
                "untouched edges."


class Obstacle(Exception):
    """Why there is no fillet: over which edge it would run, at what place;
    or the way it ends."""

    def __init__(self, place=None, edge=None, why=None, kept=False):
        super().__init__()
        self.place, self.edge, self.why = place, edge, why
        self.kept = kept    # the edge is an untouched one


class RolledEdge:
    """One run of edges of a shape, with a fillet."""

    def __init__(self, shape, chain, name, course, section, untouched=(),
                 spine=None):
        """name: what course gives along the chain, radius or width"""
        self.shape, self.chain = shape, chain
        self.name, self.course, self.section = name, course, section
        self.beside = Beside(shape, chain, untouched)
        self.guide = None if spine is None else Guide(
            spine, "Spine", shape.BoundBox.DiagonalLength
            + 4.0 * max(course.size))
        self.rolling = Rolling(self.beside.walls, spine is not None)
        self.endings = [] if chain.closed else [
            Ending(self.beside, place, 1e-6 * (1.0 + min(course.size)))
            for place in chain.ends()]
        self.rolling.past = True
        self.rolling.over = max([self._slant(ending, edge)
                                 for ending, (edge, _along) in zip(
                                     self.endings, (chain.edges[0],
                                                    chain.edges[-1]))]
                                or [self.rolling.over])

    def _slant(self, ending, edge):
        """How far the ball has to go on past an end, in radii: further, the
        more slanted the faces there are. What a face is like beyond its
        border is not for sure, so no further than it takes."""
        most, out = self.rolling.over, 0.1
        for i in ending.faces:
            surface = self.beside.faces[i].Surface
            if not isinstance(surface, Part.Plane) or self.guide:
                return most
            ends = edge.ParameterRange
            way = edge.tangentAt(min(ends, key=lambda t: edge.valueAt(
                t).distanceToPoint(ending.place)))
            level = abs(way.dot(surface.Axis))
            out = max(out, 0.1 + 0.5 * math.sqrt(max(
                1.0 - level ** 2, 0.0)) / max(level, 1e-3))
        return min(out, most)

    # -- the way of the ball ------------------------------------------------

    def path(self, scale=1.0):
        """The way of the ball from one end to the other. scale: of all
        sizes"""
        sizes = sorted({scale * float(size) for size in self.course.size})
        if len(sizes) == 1:
            return self._checked(self._even(sizes[0]))
        # the way of a ball of one size leads the one that changes
        mean, met = sum(sizes) / len(sizes), None
        for size in (mean, sizes[0], sizes[-1]):
            try:
                return self._checked(self._changing(self._even(size), scale))
            except Obstacle as obstacle:
                met = met or obstacle
        raise met

    def _even(self, size):
        """The track of a ball of one size."""
        ball, lost = None, None
        for share in _STARTS:
            try:
                ball, off = first_ball(self.rolling, self.beside, share,
                                       self.name, size, self.guide)
            except KERNEL_ERRORS:
                continue
            if ball is not None:
                break
            lost = off if lost is None else lost
        if ball is None:
            raise self._obstacle(lost)
        given = {self.name: size}
        track = Track(self.rolling, ball, **given) if self.guide is None \
            else Guided(self.rolling, ball, self.guide, **given)
        if len(track.balls) < 2:
            raise Obstacle(why="lost")
        return track

    def _changing(self, track, scale):
        """The same way with the size that is wanted at each place."""
        path = Path(track)
        guide = self.guide or _Way(track, 3.0 * scale * max(self.course.size))
        at = np.linspace(path.start, path.end, 129)
        shares = np.array([self._share(path.ball(s), s) for s in at])
        if track.closed:    # it may start anywhere
            shares = np.unwrap(shares, period=1.0)
        else:
            inner = (shares > 1e-6) & (shares < 1.0 - 1e-6)
            at, shares = at[inner], shares[inner]
        line = Line(at, shares[:, None])

        def size(s):
            if track.closed:
                s = path.start + (s - path.start) % path.length
                return scale * float(self.course(float(line(s)[0]) % 1.0))
            return scale * float(self.course(min(max(float(line(
                min(max(s, at[0]), at[-1]))[0]), 0.0), 1.0)))
        middle = track.balls[len(track.balls) // 2]
        s = track.places()[len(track.balls) // 2]
        origin, plane = guide(s)
        ball, lost = grown(self.rolling, middle, origin, plane, self.name,
                           np.linspace(track.given[self.name], size(s), 6))
        if ball is None:
            raise self._obstacle(lost)
        ball.share = s
        out = Guided(self.rolling, ball, guide, sizes=size,
                     joints=list(self._kinks(at, shares)), **track.given)
        if len(out.balls) < 2:
            raise Obstacle(why="lost")
        return out

    def _share(self, ball, s):
        """The share of the length of the edge that a section belongs to."""
        if self.guide is None:
            return self.chain.near(App.Vector(*ball.centre))[1]
        origin, plane = self.guide(s)
        lengths = np.concatenate([t[1] for t in self.chain.tables])
        places = np.concatenate([t[3] for t in self.chain.tables])
        off = (places - origin) @ plane
        k = np.flatnonzero(off[1:] * off[:-1] <= 0)
        if not len(k):
            return float(lengths[np.argmin(np.abs(off))])
        k = min(k, key=lambda k: np.linalg.norm(places[k] - ball.centre))
        size = off[k] - off[k + 1]
        return float(lengths[k] + (lengths[k + 1] - lengths[k]) * (
            off[k] / size if size else 0.0))

    def _kinks(self, at, shares):
        """Where straight changes of the size meet."""
        if self.course.change != STRAIGHT:
            return []
        order = np.argsort(shares)
        return np.interp(self.course.at[1:-1], shares[order], at[order])

    def _checked(self, track):
        if track.closed != self.chain.closed:
            raise Obstacle(track.balls[-1].touches[0].place, why=next(
                (w for w in track.why if w), "lost"))
        for why, ball in zip(track.why, (track.balls[0], track.balls[-1])):
            if why not in (None, "border", "curve"):
                raise Obstacle(ball.touches[0].place, why=why)
        path = Path(track)
        self._check(path, min(ball.radius for ball in track.balls))
        return path

    def _check(self, path, radius):
        """Does the ball leave the walls at the ends of the edge only?"""
        track = path.track
        on = [track.on(ball) for ball in track.balls]
        for side in (0, 1):
            there = [k for k, here in enumerate(on) if here[side]]
            if not there:
                raise self._obstacle(track.balls[0].touches[side].place)
            for k in range(there[0], there[-1]):
                if not on[k][side]:
                    raise self._obstacle(
                        track.balls[k].touches[side].place, True)
        if path.closed:
            return
        left = [[App.Vector(*path.ball(ends[side]).touches[side].place)
                 for side in (0, 1)] for ends in path.leaves]

        def here(ending, places):
            return all(ending.leads_here(side, places[side], _NEAR * radius)
                       for side in (0, 1))
        first, last = self.endings
        if here(last, left[0]) or here(first, left[1]):
            self.endings.reverse()
        if here(self.endings[0], left[1]) and not here(
                self.endings[1], left[1]):      # it has turned back
            raise Obstacle(why="lost")
        for places, ending in zip(left, self.endings):
            for side, place in enumerate(places):
                if not ending.leads_here(side, place, _NEAR * radius):
                    raise self._obstacle(place, True)

    def _obstacle(self, place, left=False):
        """What the fillet runs over at a place. left: that is where it has
        left the wall, so unless an edge is there, it has lost it."""
        if place is None:
            return Obstacle(why="lost")
        place = App.Vector(*place)
        rims = [e for rims in self.beside.rims for e in rims]
        ends = [v.Point for e in rims for v in e.Vertexes]
        kept = any(place.distanceToPoint(p) < 1e-3 * min(self.course.size)
                   for p in ends)
        border = [e for side in (0, 1) for e in self.beside.border(side)
                  if e not in self.beside.own
                  and not any(e.isSame(r) for r in rims)]
        if not border:
            return Obstacle(place, why="lost")
        point = Part.Vertex(place)
        edge = min(border, key=lambda e: e.distToShape(point)[0])
        far, points, _what = edge.distToShape(point)
        if left and far > 100.0 * _NEAR * min(self.course.size):
            return Obstacle(place, why="lost")
        place = points[0][0]
        return Obstacle(place, edge, kept=kept)

    # -- the result ---------------------------------------------------------

    def build(self):
        try:
            path = self.path()
        except Obstacle as met:
            raise self._words(met) from None
        self.rests = [rim for side in (0, 1) for rim in self._rested(
            path, side)]
        if self.rests and isinstance(self.section, Eased):
            raise GenSurfError(
                "fillet-rim-curvature", "the fillet rests on an untouched "
                "edge, where there is no face whose curvature its side "
                "could continue: choose Tangent", ("Continuity",))
        self.strip = _Strip(path, self.section, [
            bool(ending.faces) for ending in self.endings])
        return RolledIn(self.beside, self.strip, self.endings,
                        self.rests).build()

    def _rested(self, path, side):
        """The untouched edges that the ball rests on."""
        sides = self.rolling.walls[side].sides
        return [sides[k].face for k in {
            part.faces[side] for part in path.parts}
            if isinstance(sides[k], Rim)]

    def most(self):
        """The largest share of the sizes that fits, about; 0 if none is
        found."""
        low, high = 0.0, 1.0
        for _ in range(_TRIES):
            if high - low < _ROUGH * high:
                break
            middle = (low + high) / 2.0
            try:
                self.path(middle)
                low = middle
            except (Obstacle, GenSurfError, *KERNEL_ERRORS):
                high = middle
        return low

    def _words(self, met):
        most, fits = self.most(), ""
        names = ("Radius", "EndRadius", "StopSizes") if self.name == \
            "radius" else ("Width", "EndWidth", "StopSizes")
        if len(set(self.course.size)) > 1:
            if most:
                fits = Words(
                    " About {} % of these sizes would fit.",
                    _down(100.0 * most))
        else:
            names = names[:1]
            if most:
                fits = Words(
                    " A {} of up to about {} mm fits.",
                    self.name, _down(most * self.course.size[0]))
        if met.edge is not None:
            name = self.beside.number_of(met.edge)
            at = ", ".join(f"{x:.4g}" for x in met.place)
            if met.kept:
                text = Words(
                    "an untouched edge ends at ({}), and the fillet would "
                    "run on over {}. It cannot go round a corner there; if "
                    "there is none, add {} to the untouched edges.",
                    at, name, name)
            else:
                text = Words(
                    "the fillet is wider than the face beside it: it would "
                    "run over {} near ({}). Add that edge to the untouched "
                    "edges, and the fillet stops there.",
                    name, at)
            return GenSurfError("fillet-over-edge", text + fits,
                                ("Untouched", *names))
        spine = ("Spine",) if self.guide else ()
        if met.why == "crossed":
            return GenSurfError(
                "spine-tight", "the way bends so tightly that the sections "
                "of the fillet would cross each other." + fits,
                (*spine, *names))
        if met.why == "blocked":
            return GenSurfError(
                "fillet-blocked", "the ball runs into one of the faces "
                "before the edge ends." + fits, names)
        what = "no circle square to the spine" if spine else "no ball"
        return GenSurfError(
            "fillet-no-contact", Words(
                "{} of this size touches both sides all along the edge.",
                what) + fits, (*names, *spine))


def _down(value):
    """A number of two digits that is not larger."""
    digit = 10.0 ** math.floor(math.log10(value) - 1)
    return f"{math.floor(value / digit) * digit:.3g}"
