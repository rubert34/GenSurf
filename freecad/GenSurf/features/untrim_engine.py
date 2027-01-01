"""What a face or a curve was before it was cut, as far as that is known.

A free-form surface still has its own limits after a cut, and so has a
spline. A plane, a cylinder or an extruded surface goes on for ever and a
cut leaves nothing of its old border: there the limits are the furthest
points of what is left.

A border is taken off in the flat picture of the surface, the plane of its
two parameters, scaled to lengths. The edges next to a gap go on there,
straight or in their circle, until they meet.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError, KERNEL_ERRORS
from .continuation import Slopes
from .fillet_engine import _inner_point

_ENDLESS = 1e50      # a parameter beyond it is no limit
_TOO_FAR = 20.0      # times the size: edges that meet further out do not
_NEAR = 1e-6         # of the size: the same place
_SAMPLES = 24        # on an edge, to see where it runs
EXTEND, STRAIGHT = GAPS = ("Extend edges", "Straight across")
_TURNING = (Part.Cylinder, Part.Cone, Part.Sphere, Part.Toroid,
            Part.SurfaceOfRevolution)


def _xy(vector):
    return np.array((vector.x, vector.y))


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


class _Line:
    """An edge going on straight from its end."""

    def __init__(self, start, way):
        self.start, self.way = start, way / np.linalg.norm(way)

    def at(self, length):
        return self.start + self.way * length

    def length_to(self, point, near):
        """How far along it a point is, or None if it is not on it."""
        arm = point - self.start
        if abs(_cross(self.way, arm)) > near or arm @ self.way < -near:
            return None
        return max(arm @ self.way, 0.0)

    def curve(self):
        return Part.Geom2d.Line2d(App.Base.Vector2d(*self.start),
                                  App.Base.Vector2d(*(self.start + self.way)))

    def edge(self, length, sheet):
        return sheet.segment(self.start, self.at(length))


class _Arc:
    """An edge going on in its circle; on a plane only, where the picture
    has the true shape."""

    def __init__(self, circle, start, way):
        self.centre, self.radius = _xy(circle.Location), circle.Radius
        arm = start - self.centre
        self.start = start
        self.first = math.atan2(arm[1], arm[0])
        self.sense = 1.0 if _cross(arm, way) > 0 else -1.0

    def at(self, length):
        angle = self.first + self.sense * length / self.radius
        return self.centre + self.radius * np.array(
            (math.cos(angle), math.sin(angle)))

    def length_to(self, point, near):
        arm = point - self.centre
        if abs(np.linalg.norm(arm) - self.radius) > near:
            return None
        turn = self.sense * (math.atan2(arm[1], arm[0]) - self.first)
        turn %= 2 * math.pi
        if (2 * math.pi - turn) * self.radius < near:
            turn = 0.0
        return turn * self.radius

    def curve(self):
        circle = Part.Geom2d.Circle2d()
        circle.Location = App.Base.Vector2d(*self.centre)
        circle.Radius = self.radius
        return circle

    def edge(self, length, sheet):
        points = [App.Vector(*self.at(length * x), 0) for x in (0, 0.5, 1)]
        place = sheet.surface
        return Part.Arc(*(place.value(p.x, p.y) for p in points)).toShape()


class Sheet:
    """A face and its flat picture."""

    def __init__(self, face):
        self.face, self.surface = face, face.Surface
        self.inside = _inner_point(face)
        u0, u1, v0, v1 = face.ParameterRange
        self.range = np.array(((u0, u1), (v0, v1)))
        du, dv = Slopes(self.surface).first(
            *self.surface.parameter(self.inside))
        self.scale = np.array([max(d.Length, 1e-9) for d in (du, dv)])
        self.size = float(np.linalg.norm(
            (self.range[:, 1] - self.range[:, 0]) * self.scale))
        bounds = np.array(self.surface.bounds()).reshape(2, 2)
        # its own limits; for a round direction they say nothing
        self.own = [None if np.abs(b).max() > _ENDLESS or
                    self._turns(axis) else tuple(b)
                    for axis, b in enumerate(bounds)]
        self.edges = [e for e in face.Edges
                      if not e.Degenerated and not e.isSeam(face)]
        self.loops = self._loops()

    def _turns(self, axis):
        name = "UV"[axis]
        return isinstance(self.surface, _TURNING) and \
            getattr(self.surface, f"is{name}Periodic")()

    def _period(self, axis):
        name = "UV"[axis]
        return getattr(self.surface, f"{name}Period")() \
            if getattr(self.surface, f"is{name}Periodic")() else 0.0

    # -- its borders -------------------------------------------------------

    def _loops(self):
        """Every closed line of the border: a list of edges, in the order
        and the direction they are run through. A seam is none of it."""
        left, loops = list(self.edges), []
        while left:
            loop = [left.pop(0)]
            while True:
                end = loop[-1].lastVertex(True)
                if end.isSame(loop[0].firstVertex(True)):
                    break
                i = next((i for i, e in enumerate(left)
                          if e.firstVertex(True).isSame(end)), None)
                if i is None:
                    break
                loop.append(left.pop(i))
            loops.append(loop)
        return loops

    def flat(self, edge, count=_SAMPLES):
        """Points along an edge in the picture, in the direction it is run
        through."""
        curve, first, last = self.face.curveOnSurface(edge)
        if edge.Orientation == "Reversed":
            first, last = last, first
        return np.array([_xy(curve.value(first + (last - first) * x))
                         for x in np.linspace(0, 1, count)]) * self.scale

    def _periods(self):
        return np.array([self._period(k) for k in (0, 1)]) * self.scale

    def _unrolled(self, edges):
        """The points of edges that follow each other, without the jumps of
        a whole turn where a seam is crossed."""
        line, periods = np.zeros((0, 2)), self._periods()
        for edge in edges:
            new = self.flat(edge)
            if len(line):
                new += self._turn(line[-1] - new[0], periods)
            line = np.vstack((line, new))
        return line

    @staticmethod
    def _turn(jump, periods):
        """The whole turns in a jump."""
        return np.array([p and round(j / p) * p
                         for j, p in zip(jump, periods)])

    def is_hole(self, loop):
        """Is it a hole, and not the outline? A line once round a tube is
        an outline."""
        outline, periods = self._unrolled(loop), self._periods()
        if np.linalg.norm(outline[-1] - outline[0]) > 1e-3 * self.size:
            return False
        seen = np.array(self.surface.parameter(self.inside)) * self.scale
        shifts = [(-1, 0, 1) if periods[k] else (0,) for k in (0, 1)]
        return not any(_contains(outline, seen + periods * (i, j))
                       for i in shifts[0] for j in shifts[1])

    # -- the surface without some of them -----------------------------------

    def whole(self, turn=False):
        """Limits for all of it: its own where it has any, else those of
        what is left; once round if asked for."""
        out = []
        for axis, own in enumerate(self.own):
            low, high = self.range[axis]
            if own is not None:
                low, high = own
            elif turn and self._turns(axis):
                high = low + self._period(axis)
            out += [low, high]
        return out

    def all_of_it(self, turn=False):
        if isinstance(self.surface, Part.Plane):
            return self._facing_as_before(_rectangle(self))
        return self._facing_as_before(self.surface.toShape(
            *self.whole(turn)))

    def without(self, removed, gap=EXTEND, turn=False):
        """The face without some of the edges of its border."""
        def gone(edge):
            return any(edge.isSame(r) for r in removed)
        kept, new, open_ = [], [], False
        for loop in self.loops:
            left = [e for e in loop if not gone(e)]
            kept += left
            if left and len(left) < len(loop):
                new += self._closed(loop, gone, gap)
            elif not left and not self.is_hole(loop):
                open_ = True   # to the limits of the surface
        if not kept and not new:
            return self.all_of_it(turn)
        limits = self.whole(turn)
        if not open_:   # the borders tell it all: room for them
            ends = np.vstack([self.flat(e) for e in kept] + [
                x for _e, x in new]) / self.scale
            for axis, own in enumerate(self.own):
                if own is not None:
                    continue
                low = min(self.range[axis, 0], ends[:, axis].min())
                high = max(self.range[axis, 1], ends[:, axis].max())
                more = 0.05 * (high - low)
                period = self._period(axis)
                if period and high - low + 2 * more > period:
                    low, high = (self.range[axis, 0],
                                 self.range[axis, 0] + period)
                    more = 0.0
                limits[2 * axis:2 * axis + 2] = low - more, high + more
        return self._facing_as_before(within(
            self.surface.toShape(*limits), kept + [e for e, _x in new],
            self.inside))

    def _facing_as_before(self, face):
        at = self.surface.parameter(self.inside)
        old, new = self.face.normalAt(*at), face.normalAt(
            *face.Surface.parameter(self.inside))
        return face.reversed() if old.dot(new) < 0 else face

    def segment(self, a, b):
        a, b = (App.Base.Vector2d(*(x / self.scale)) for x in (a, b))
        return Part.Geom2d.Line2dSegment(a, b).toShape(self.surface)

    # -- gaps ----------------------------------------------------------------

    def _closed(self, loop, gone, gap):
        """New edges, each with its points in the picture, where edges of a
        loop are taken out."""
        n = len(loop)
        start = next(i for i in range(n) if not gone(loop[i]))
        ring = loop[start:] + loop[:start + 1]
        out, i = [], 0
        while i < n:
            j = i + 1
            while gone(ring[j]):
                j += 1
            if j > i + 1:
                out += self._bridge(ring[i], ring[i + 1:j], ring[j], gap)
            i = j
        return out

    def _going_on(self, edge, at_start):
        """An edge beyond its end, or backwards beyond its start."""
        curve, first, last = self.face.curveOnSurface(edge)
        at = first if at_start == (edge.Orientation != "Reversed") else last
        way = _xy(curve.tangent(at)) * self.scale
        if at == first:
            way = -way
        start = _xy(curve.value(at)) * self.scale
        if isinstance(self.surface, Part.Plane) and isinstance(
                curve, Part.Geom2d.Circle2d):
            return _Arc(curve, start, way)
        return _Line(start, way)

    def _inside_own(self, point):
        for axis, own in enumerate(self.own):
            if own is None:
                continue
            x, near = point[axis] / self.scale[axis], 1e-6 * (own[1] - own[0])
            if not own[0] - near <= x <= own[1] + near:
                return False
        return True

    def _runs_out(self, path):
        """Length to the limits of the surface, or None if it has none
        there."""
        if isinstance(path, _Arc):
            return None
        lengths = []
        for axis, own in enumerate(self.own):
            speed = path.way[axis] / self.scale[axis]
            if own is None or abs(speed) < 1e-12 / self.scale[axis]:
                continue
            x = path.start[axis] / self.scale[axis]
            lengths.append(((own[1] if speed > 0 else own[0]) - x) / speed)
        return max(min(lengths), 0.0) if lengths else None

    def _bridge(self, before, taken, after, gap):
        one, other = self._going_on(before, False), self._going_on(
            after, True)
        old = self._unrolled([before] + taken)[_SAMPLES - 1:]
        other.start = other.start + self._turn(
            old[-1] - other.start, self._periods())
        p, q = one.start, other.start
        near = _NEAR * self.size

        def drawn(path, length):
            if length < near:
                return []
            return [(path.edge(length, self), np.array([
                path.at(length * x) for x in np.linspace(0, 1, 9)]))]
        across = [(self.segment(p, q), np.array((p, q)))] \
            if np.linalg.norm(p - q) > near else []
        if gap == STRAIGHT:
            return across
        # one of them runs into the other: a notch in a line or a circle
        for path, end in ((one, q), (other, p)):
            length = path.length_to(end, near)
            if length is not None:
                return drawn(path, length)
        meeting = self._meeting(one, other, near)
        if meeting:
            return drawn(one, meeting[0]) + drawn(other, meeting[1])
        ends = [self._runs_out(path) for path in (one, other)]
        if None not in ends:
            return drawn(one, ends[0]) + drawn(other, ends[1])
        if isinstance(one, _Arc) or isinstance(other, _Arc):
            return across
        # side by side: as far as the old border went, then square across
        ahead = one.way + other.way
        if np.linalg.norm(ahead) < 1e-3:
            return across
        ahead /= np.linalg.norm(ahead)
        most = max((old @ ahead).max(), q @ ahead)
        lengths = [(most - path.start @ ahead) / (path.way @ ahead)
                   for path in (one, other)]
        a, b = (path.at(x) for path, x in zip((one, other), lengths))
        if not (self._inside_own(a) and self._inside_own(b)):
            return across
        return drawn(one, lengths[0]) + drawn(other, lengths[1]) + [
            (self.segment(a, b), np.array((a, b)))]

    def _meeting(self, one, other, near):
        """(length along one, along the other) to where they meet, or
        None."""
        try:
            places = one.curve().intersectCC(other.curve()) or []
        except KERNEL_ERRORS:
            return None
        best = None
        for place in places:
            point = _xy(place)
            lengths = [path.length_to(point, 10 * near)
                       for path in (one, other)]
            if None in lengths or max(lengths) > _TOO_FAR * self.size or \
                    not self._inside_own(point):
                continue
            if best is None or sum(lengths) < sum(best):
                best = lengths
        return best


def within(face, border, inside):
    """The part of a face around a point, up to the edges of a border."""
    tolerance = max([1e-6] + [e.Tolerance for e in border])
    pieces = face.generalFuse(border, 2 * tolerance)[1][0]
    faces = [f for p in pieces for f in p.Faces]
    if not faces:
        raise GenSurfError("untrim-failed", "the border cannot be taken off "
                           "this face", ("Elements",))
    near = Part.Vertex(inside)
    return min(faces, key=lambda f: f.distToShape(near)[0])


def _contains(outline, point):
    """Is a point inside a closed polygon?"""
    a, b = outline, np.roll(outline, -1, axis=0)
    over = (a[:, 1] > point[1]) != (b[:, 1] > point[1])
    with np.errstate(divide="ignore", invalid="ignore"):
        x = a[:, 0] + (point[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (
            b[:, 1] - a[:, 1])
    return bool((over & (point[0] < x)).sum() % 2)


def _rectangle(sheet):
    """The smallest rectangle around a flat face, along the axes of its
    plane if that is no larger."""
    points = np.vstack([sheet.flat(e) for e in sheet.edges])
    ways = [np.array((1.0, 0.0))]
    for edge in sheet.edges:
        a, *_rest, b = sheet.flat(edge, 3)
        if isinstance(edge.Curve, Part.Line):
            ways.append((b - a) / np.linalg.norm(b - a))
    best = None
    for x in ways:
        y = np.array((-x[1], x[0]))
        along, up = points @ x, points @ y
        area = np.ptp(along) * np.ptp(up)
        if best is None or area < best[0] * (1.0 - 1e-6):
            best = area, [x * a + y * b for a, b in (
                (along.min(), up.min()), (along.max(), up.min()),
                (along.max(), up.max()), (along.min(), up.max()))]
    corners = [sheet.surface.value(*(c / sheet.scale)) for c in best[1]]
    return Part.Face(Part.makePolygon(corners + corners[:1]))


# -- curves -----------------------------------------------------------------


def whole_curve(wire, turn=False):
    """A curve up to the limits of its first and last piece. turn: a circle
    or an ellipse goes all the way round."""
    edges = list(wire.OrderedEdges)
    if wire.isClosed():
        return wire
    for at in {0, len(edges) - 1}:
        edge = edges[at]
        curve, first, last = edge.Curve, edge.FirstParameter, \
            edge.LastParameter
        low, high = curve.FirstParameter, curve.LastParameter
        if isinstance(curve, (Part.Circle, Part.Ellipse)):
            if turn and len(edges) == 1:
                return Part.Wire([curve.toShape()])
            continue
        if max(abs(low), abs(high)) > _ENDLESS:
            continue
        backwards = edge.Orientation == "Reversed"
        if at == 0:
            first, last = (first, high) if backwards else (low, last)
        if at == len(edges) - 1:
            first, last = (low, last) if backwards else (first, high)
        edges[at] = curve.toShape(first, last)
    return Part.Wire(edges)
