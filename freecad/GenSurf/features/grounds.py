"""What an offset curve is drawn on: a plane, or faces of any shape.

Both answer the same questions, so that the curve itself (parallel.py) need
not know which it is: where a place of the source curve is, which way its
side points, and where one gets by going straight ahead for a length. On
faces the way goes on over the border to the next one (sheets.py walks on
each). Where the faces end, the surface is followed as far as it goes, then
the way leads straight on, and the place is marked as beside them.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from .rolling import cross, unit
from .sheets import Border, Sheet
from .skin import array

_TOUCH = 1e-5       # mm: faces that meet
_CAUGHT = 2         # times over one fold: a way that runs along it, and
                    # crosses it again and again, leads nowhere
_ROUNDS = 20        # times on one face
_FOLD = 0.998       # cosine of the angle at a fold


class Spot:
    """A place on the ground. state: how the ground finds it again; on:
    whether it is on the faces and not beside them; path: the faces that the
    way to it went over; past: even the surface has ended before."""
    __slots__ = ("state", "point", "way", "on", "path", "past")

    def __init__(self, state, point, way=None, on=True, path=(), past=False):
        self.state, self.point, self.way, self.on = state, point, way, on
        self.path, self.past = path, past


class Flat:
    """A plane, seen along its normal: places are pairs of numbers."""
    exact = True

    def __init__(self, plane, face=None):
        self.plane, self.face = plane, face

    def spot(self, point):
        flat = self.plane.flat(point)
        return Spot(flat, flat)

    def seen(self, point):
        """A place of the curve, as distances are measured to it."""
        return self.plane.flat(point)

    def seen_way(self, vector):
        return self.plane.way(vector)

    def along(self, piece, x):
        """(spot, direction) of a piece of the source at one of its
        places."""
        spot = self.spot(piece.at(x)[1])
        return spot, self.tangent(spot, piece.tangent(x))

    @staticmethod
    def angle(spot, before, _next_spot, after):
        """How far a direction turns towards its side at a corner."""
        side = Flat.side(spot, before)
        return math.atan2(after @ side, after @ before)

    def tangent(self, _spot, vector):
        way = self.plane.way(vector)
        size = math.hypot(*way)
        return way / size if size > 1e-12 else None

    @staticmethod
    def side(_spot, way):
        """To the right, seen against the normal."""
        return np.array((way[1], -way[0]))

    @staticmethod
    def forward(_spot, side):
        """The direction that has this side."""
        return np.array((-side[1], side[0]))

    @staticmethod
    def turned(_spot, way, angle):
        """A direction turned towards its side."""
        c, s = math.cos(angle), math.sin(angle)
        return np.array((c * way[0] + s * way[1], c * way[1] - s * way[0]))

    def go(self, spot, way, length):
        place = spot.point + way * length
        return Spot(place, place, way)

    walk = around = go

    def holds(self, spot):
        """Whether a place is on the face that the plane is taken from."""
        return self.face.distToShape(Part.Vertex(
            self.plane.place(spot.point)))[0] < 1e-6

    def kind(self, curve):
        """What a curve parallel to this one is."""
        if isinstance(curve, Part.Line):
            return "line"
        if isinstance(curve, Part.Circle) and \
                curve.Axis.cross(self.plane.normal).Length < 1e-9:
            return "circle"
        return "free"

    def put(self, place, height):
        return self.plane.place(place) + self.plane.normal * height

    def reach(self, spot, place):
        """(distance to a place, direction to start in)"""
        arm = place - spot.point
        far = math.hypot(*arm)
        return far, arm / far if far > 0 else None


class Curved:
    """Faces, one or several that meet. straight: lengths are measured
    through space, not along the surface."""
    exact = False
    face = None

    def __init__(self, faces, straight=False):
        self.faces, self.straight = faces, straight
        self.size = Part.Compound(faces).BoundBox.DiagonalLength
        self.sheets = [Sheet(face, self.size) for face in faces]
        self._last, self._boxes, self._sharing = 0, [], None
        for face in faces:
            box = face.BoundBox
            box.enlarge(_TOUCH)
            self._boxes.append(box)

    # -- places ------------------------------------------------------------

    @staticmethod
    def seen(point):
        return np.array((point.x, point.y, point.z))

    seen_way = seen

    def _beside(self, point, but=None):
        """[(face, parameters)] of the faces that a place lies on."""
        vertex = Part.Vertex(App.Vector(*point))
        order = [self._last] + [k for k in range(len(self.faces))
                                if k != self._last]
        return [(k, self.sheets[k].parameter(point)) for k in order
                if k != but and (len(self.faces) == 1 or
                                 self._boxes[k].isInside(vertex.Point) and
                                 self.faces[k].distToShape(vertex)[0]
                                 < _TOUCH)]

    def spot(self, point):
        place = array(point)
        found = self._beside(place)
        if not found:   # not quite on it: the nearest face
            k = min(range(len(self.faces)), key=lambda i:
                    self.faces[i].distToShape(Part.Vertex(point))[0])
            found = [(k, self.sheets[k].parameter(place))]
        self._last = found[0][0]
        return Spot(found, self.sheets[found[0][0]].skin.place(*found[0][1]))

    def along(self, piece, x):
        """(spot, direction) of a piece of the source at one of its places.
        At its ends, where it may pass on to another face, the face that the
        piece itself lies on counts."""
        spot = self.spot(piece.at(x)[1])
        if len(spot.state) > 1:
            inner = min(max(x, 1e-4), 1.0 - 1e-4)
            if inner != x:
                known = {k for k, _at in self.spot(piece.at(inner)[1]).state}
                spot.state.sort(key=lambda found: found[0] not in known)
                self._last = spot.state[0][0]
        return spot, self.tangent(spot, piece.tangent(x))

    def angle(self, spot, before, next_spot, after):
        """How far a direction turns towards its side at a corner, taken
        along over the fold if there is one."""
        old = self.normal(*spot.state[0])
        new = self.normal(*next_spot.state[0])
        before = self._carried(before, old, new)
        return math.atan2(after @ cross(before, new), after @ before)

    def normal(self, k, at):
        return self.sheets[k].normal(at)

    def tangent(self, spot, vector):
        normal = self.normal(*spot.state[0])
        way = vector if isinstance(vector, np.ndarray) else array(vector)
        way = way - normal * (way @ normal)
        size = np.linalg.norm(way)
        return way / size if size > 1e-12 else None

    def side(self, spot, way):
        return cross(way, self.normal(*spot.state[0]))

    def forward(self, spot, side):
        return cross(self.normal(*spot.state[0]), side)

    def turned(self, spot, way, angle):
        return way * math.cos(angle) + self.side(spot, way) * math.sin(angle)

    @staticmethod
    def holds(spot):
        return spot.on

    @staticmethod
    def put(place, _height):
        return App.Vector(*place)

    # -- ways --------------------------------------------------------------

    def go(self, spot, way, length):
        """Straight ahead for a length, which may be negative; None where
        even the surface ends before."""
        if not self.straight:
            return self._go(spot, way, length)
        return self._go_straight(spot, way, length)

    def walk(self, spot, way, length):
        """Straight ahead for a length along the surface."""
        return self._go(spot, way, length)

    def around(self, spot, way, length):
        """Straight ahead to the place at this distance from a corner."""
        if not self.straight:
            return self._go(spot, way, length)
        return self._go_straight(spot, way, length, False)

    def _go_straight(self, spot, way, length, square=True):
        """To the place at this distance through space; square: in the plane
        that the direction stands up in."""
        along = cross(self.normal(*spot.state[0]), way)
        goal, sign = abs(length), math.copysign(1.0, length)
        angle, size, before, turn = 0.0, goal, None, None
        for _ in range(25):
            to = way * math.cos(angle) + along * math.sin(angle)
            new = self._go(spot, to, sign * size)
            if new is None:
                return None
            arm = new.point - spot.point
            far = np.linalg.norm(arm)
            off, miss = arm @ along if square else 0.0, goal - far
            if abs(off) + abs(miss) < 1e-7 * goal + 1e-10:
                return new
            # how much of a longer way gets further away, and how much a
            # turn moves the end
            gain = max(sign * (new.way @ arm) / max(far, 1e-300), 0.2)
            if before is not None and abs(angle - before[0]) > 1e-12:
                turn = (off - before[1]) / (angle - before[0])
            if turn is None or abs(turn) < 0.1 * size:
                turn = sign * size
            before = angle, off
            size += min(max(miss / gain, -0.5 * size), 0.5 * size)
            angle -= min(max(off / turn, -0.5), 0.5)
            if size > 4.0 * goal:
                return None
        return None

    def _go(self, spot, way, length, close=None):
        """close: how closely the way is followed, as a share of it."""
        if length < 0:
            new = self._go(spot, -way, -length, close)
            if new is not None:
                new.way = -new.way
            return new
        k, at = spot.state[0]
        if spot.past:
            return Spot(spot.state, spot.point + way * length, way, False,
                        (k,), True)
        if length <= 1e-12 * self.size:
            return Spot(spot.state, spot.point, way,
                        self.sheets[k].holds(at), (k,))
        if len(spot.state) > 1:     # between faces: the one that lies ahead
            k, at, way = self._ahead(spot, way)
        path, folds = [k], {}
        far = 0.02 * self.size      # a step may lead out and in again
        place, left, step = spot.point, length, length
        # no face to change to, and no seam
        free = len(self.faces) == 1 and not self.sheets[0].closed
        for _ in range(4000):
            sheet = self.sheets[k]
            new, bent = sheet.step(at, place, way, step, length, close)
            if new is None:     # at a pole
                new = sheet.hop(at, place, way, min(left, 2e-3 * self.size))
                if new is None:
                    return None
                bent = new[3] * 2
            size = new[3]
            inside = free or sheet.inside(new[0])
            if not free and (size > far or not inside):
                crossed = self._crossed(k, at, place, way, new)
                if crossed and inside and crossed[0] > size * (1.0 - 1e-9):
                    crossed = None      # not as far as that
                if crossed:
                    gone, other, there, place, turned = crossed
                    if sheet.normal(sheet.parameter(place)) @ \
                            self.normal(other, there) < _FOLD:
                        fold = frozenset((k, other))
                        folds[fold] = folds.get(fold, 0) + 1
                        if folds[fold] > _CAUGHT:
                            return None
                    k, at, way = other, there, turned
                    left -= gone
                    if left <= 1e-12 * self.size:
                        return Spot([(k, at)], place, way, True, tuple(path))
                    path.append(k)
                    if path.count(k) > _ROUNDS:
                        return None
                    step = min(left, max(bent, size))
                    continue
                free = not sheet.holds(new[0])      # the faces end here
            if sheet.past(new[0]) and not sheet.holds(new[0]):
                at, place, way, size = sheet.last(at, place, way, size)
                return Spot([(k, at)], place + way * (left - size), way,
                            False, tuple(path), True)
            at, place, way = new[:3]
            left -= size
            if left <= 1e-13 * self.size:
                return self._arrived(k, at, place, way, tuple(path))
            step = min(left, bent)
        return None

    def _arrived(self, k, at, place, way, path):
        on = self.sheets[k].holds(at)
        if not on and len(self.faces) > 1:
            vertex = Part.Vertex(App.Vector(*place))
            on = any(box.isInside(vertex.Point) and
                     face.distToShape(vertex)[0] < 1e-6
                     for box, face in zip(self._boxes, self.faces))
        return Spot([(k, at)], place, way, on, path)

    def _ahead(self, spot, way):
        """The face, of those that meet at a place, that a way goes into."""
        first, at = spot.state[0]
        normal = self.normal(first, at)
        found = self._into(spot.state, spot.point, way, normal)
        return found or (first, at, way)

    def _into(self, state, place, way, normal, steps=(1e-4,)):
        """(face, parameters, direction) of the face, of some that hold a
        place, that a way goes into after a surface with this normal."""
        for small in steps:
            for k, there in state:
                sheet = self.sheets[k]
                to = self._carried(way, normal, sheet.normal(there))
                new = sheet.moved(there, place, to, small * self.size)
                if new is not None and sheet.holds(new[0]):
                    return k, there, to
        return None

    @staticmethod
    def _carried(way, old, new):
        """A direction taken along over a fold: turned as the surface is."""
        if old @ new < 0:
            new = -new
        axis = cross(old, new)
        s, c = np.linalg.norm(axis), old @ new
        if s < 1e-14:
            return way
        axis = axis / s
        return unit(way * c + cross(axis, way) * s
                    + axis * (axis @ way) * (1.0 - c))

    # -- from face to face ---------------------------------------------------

    def _crossed(self, k, at, place, way, new):
        """(length gone, face, parameters, place, direction) on the next
        face, for a step that leads out of this one; None or False where
        there is none."""
        found = self.sheets[k].border.met(np.asarray(at, float), new[0])
        for edge, t, share in found:
            out = self._on_edge(k, at, place, way, new[3], edge, t, share)
            if out is not None:
                return out
        if self.sheets[k].holds(new[0]):
            return None
        return self._searched(k, at, place, way, new[3])

    def _on_edge(self, k, at, place, way, step, edge, t, share):
        """The same, solved on an edge that it may go over: False if nothing
        is on the other side, None if it is not as simple as that."""
        sheet = self.sheets[k]
        low, high = edge.ParameterRange
        gone = share * step
        for _ in range(12):
            t = min(max(t, low), high)
            if not 1e-9 * self.size < gone <= 1.05 * step:
                return None
            here = sheet.moved(at, place, way, gone)
            if here is None or here[3] < gone * (1.0 - 1e-9):
                return None
            gap = array(edge.valueAt(t)) - here[1]
            slope = array(edge.derivative1At(t))
            speed = np.linalg.norm(slope)
            slope = slope / max(speed, 1e-300)
            # where the two straight lines are closest
            b, p, q = here[2] @ slope, gap @ here[2], gap @ slope
            det = 1.0 - b * b
            if det < 1e-8:
                return None
            ds = (p - b * q) / det
            if abs(ds) < 1e-10 * self.size:
                break
            gone += ds
            t += (b * p - q) / det / max(speed, 1e-300)
        else:
            return None
        if np.linalg.norm(gap) > _TOUCH:
            return None
        return self._passed(k, gone, *here[:3], [
            (other, np.array((flat.x, flat.y)))
            for other, curve in self._neighbours(k, edge)
            for flat in (curve.value(t),)])

    def _passed(self, k, gone, at, place, way, others):
        """Onto the next face, at a place on the border."""
        others = [(n, there) for n, there in others if np.linalg.norm(
            self.sheets[n].skin.place(*there) - place) < _TOUCH]
        if not others:
            others = self._beside(place, but=k) + \
                self._other_side(k, at, place)
            if not others:
                return False
        normal = self.normal(k, at)
        found = self._into(others, place, way, normal) or self._into(
            others + self._beside(place, but=k), place, way, normal,
            (1e-5, 1e-6, 1e-8))     # past a corner of it
        if found is None:
            return None
        other, there, turned = found
        return gone, other, there, self.sheets[other].skin.place(*there), \
            turned

    def _searched(self, k, at, place, way, step):
        """The same, by halving the step again and again."""
        sheet = self.sheets[k]
        low, high, last = 0.0, step, (at, place, way)
        while high - low > 1e-9 * self.size:
            middle = (low + high) / 2
            new = sheet.moved(at, place, way, middle)
            if new is None or new[3] < middle * (1.0 - 1e-9):
                return None
            if sheet.holds(new[0]):
                low, last = middle, new[:3]
            else:
                high = middle
        return self._passed(k, low, *last, [])

    def _neighbours(self, k, edge):
        """[(face, the edge in its parameters)] on the other side."""
        if self._sharing is None:
            self._sharing = {}
            for n, face in enumerate(self.faces):
                for e in face.Edges:
                    self._sharing.setdefault(e.hashCode(), []).append((n, e))
        out = []
        for n, e in self._sharing.get(edge.hashCode(), ()):
            if n != k and e.isSame(edge):
                flat = Border.drawn_on(self.faces[n], e)
                if flat is not None:
                    out.append((n, flat[0]))
        return out

    def _other_side(self, k, at, place):
        """The same place across the seam of a surface that is closed
        without repeating its parameters."""
        sheet, out = self.sheets[k], []
        for i in sheet.closed:
            for way in (1.0, -1.0):
                there = np.array(at, float)
                there[i] += way * np.ptp(sheet.skin.range[i])
                if np.linalg.norm(sheet.skin.place(*there) - place) < _TOUCH:
                    out.append((k, there))
        return out

    def reach(self, spot, place):
        """(distance to a place, direction to start in), by the shortest way
        between them, closely enough to compare it; None if it is not
        found."""
        arm = place - spot.point
        far = np.linalg.norm(arm)
        if self.straight:
            return far, arm / max(far, 1e-300)
        return self.way(spot, place, 1e-8)

    def way(self, spot, place, close=None):
        """The same, always along the surface. close: how closely is enough,
        as a share of it."""
        arm = place - spot.point
        far = np.linalg.norm(arm)
        if far < 1e-9 * self.size:
            return far, arm / max(far, 1e-300)
        normal = self.normal(*spot.state[0])
        first = arm - normal * (arm @ normal)
        first = first / max(np.linalg.norm(first), 1e-300)
        for turn in (0.0, 0.6, -0.6, 1.2, -1.2):
            found = self._aimed(
                spot, place, normal, first * math.cos(turn)
                + cross(normal, first) * math.sin(turn), far, close)
            if found:
                return found
        return None

    def _aimed(self, spot, place, normal, way, far, close):
        """The way to a place, corrected from a first direction."""
        size = far
        for _ in range(25):
            new = self._go(spot, way, size, close)
            if new is None:
                return None
            miss = place - new.point
            if np.linalg.norm(miss) < 1e-8 * self.size:
                return size, way
            if close and np.linalg.norm(miss) < 1e-3 * far:
                return size + miss @ new.way, way   # the rest is its square
            angle = (miss @ cross(self.normal(*new.state[0]), new.way)) / size
            angle = min(max(angle, -0.5), 0.5)
            size += min(max(miss @ new.way, -0.5 * size), size)
            if size > 10.0 * far:
                return None
            way = unit(way * math.cos(angle)
                       + cross(normal, way) * math.sin(angle))
        return None
