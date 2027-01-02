"""Round fillets whose radius changes along the edge.

The kernel lets the radius change from one end of an edge to the other, in
a way of its own. So the edges get extra corner points, close together,
each with the radius that is wanted there; between them it hardly matters
what the kernel does. It joins the small steps into one smooth face again.

Its Python call takes two radii for all edges. The Fillet object of FreeCAD
takes two for each, and is used for that in a document of its own, which
nobody sees and which is closed again.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from . import steady_names
from .base import GenSurfError, KERNEL_ERRORS
from .extract import (PROPAGATION, _edges_shared_vertex, _edges_smooth,
                      _propagate)
from .kernel_fillets import at_any_size, with_balls
from .skin import array
from .turns import on_edge

SMOOTH_TURN = math.radians(2.0)   # edges that meet like this run on

SMOOTH, STRAIGHT = CHANGES = ("Smooth", "Straight")
_EVEN = 12                                # steps between two stops
_CLOSE = (0.007, 0.018, 0.04)             # and these next to a stop
_LEAST = 0.03                             # of the radius: shortest step
_SAME = 1e-6
ROOM = 1.5     # times the radius: what a corner between fillets takes


class Course:
    """The size along a chain: at 0 to 1 of its length."""

    dense = False    # does it change in other places than between stops?

    def __init__(self, stops, change=SMOOTH, closed=False):
        """stops: (share, size), in any order."""
        at, size = (np.array(x, float) for x in zip(*sorted(
            dict(stops).items())))
        if closed:   # the end is the start
            keep = at < 1.0 - 1e-9
            at, size = at[keep], size[keep]
            at = np.concatenate((at[-1:] - 1.0, at, at[:1] + 1.0))
            size = np.concatenate((size[-1:], size, size[:1]))
        else:
            if at[0] > 0.0:
                at, size = np.insert(at, 0, 0.0), np.insert(size, 0, size[0])
            if at[-1] < 1.0:
                at, size = np.append(at, 1.0), np.append(size, size[-1])
        self.at, self.size, self.change = at, size, change
        self.closed, self.slopes = closed, self._slopes(closed)

    def _slopes(self, closed):
        """Level at the ends and at every highest and lowest stop, and
        never so steep that the size leaves the range of the two stops
        around it."""
        steps = np.diff(self.at)
        rates = np.diff(self.size) / steps
        out = np.zeros(len(self.at))
        for i in range(1, len(self.at) - 1):
            a, b = rates[i - 1], rates[i]
            if a * b > 0:
                p, q = 2 * steps[i] + steps[i - 1], \
                    steps[i] + 2 * steps[i - 1]
                most = 1.25 * min(abs(a), abs(b))
                out[i] = np.clip((p + q) / (p / a + q / b), -most, most)
        if closed and len(out) > 3:
            out[0], out[-1] = out[-2], out[1]
        return out

    def __call__(self, shares):
        shares = np.asarray(shares, float)
        if self.change == STRAIGHT:
            return np.interp(shares, self.at, self.size)
        i = np.clip(np.searchsorted(self.at, shares, "right") - 1, 0,
                    len(self.at) - 2)
        step = self.at[i + 1] - self.at[i]
        t = (shares - self.at[i]) / step
        a, b = self.size[i], self.size[i + 1]
        p, q = self.slopes[i] * step / 5, self.slopes[i + 1] * step / 5
        # a quintic without bend at the stops: no jump in curvature there
        return (1 - t) ** 3 * (a * (1 + 3 * t + 6 * t * t)
                               + p * 5 * t * (1 - t) + p * 20 * t * t) \
            + t ** 3 * (b * (1 + 3 * (1 - t) + 6 * (1 - t) ** 2)
                        - q * 5 * (1 - t) * t - q * 20 * (1 - t) ** 2)

    def turns(self, share):
        """Is this next to a stop where a straight change meets another?
        The kernel rounds that off a little, which is not to be undone."""
        if self.change == SMOOTH:
            return False
        room = 0.06 * np.diff(self.at).min()
        return bool((np.abs(self.at[1:-1] - share) < room).any())

    def stations(self):
        """Shares where the radius has to be told."""
        out = [0.0, 1.0]
        for i, (a, b) in enumerate(zip(self.at, self.at[1:])):
            even = self.size[i] == self.size[i + 1] and not (
                self.slopes[i] or self.slopes[i + 1])
            shares = [0.0, 1.0] if even else [
                *_CLOSE, *(1.0 - x for x in _CLOSE),
                *np.linspace(0, 1, _EVEN + 1)]
            out += [a + (b - a) * x for x in shares]
        return np.unique(np.round([x for x in out if 0.0 <= x <= 1.0], 9))


class Chain:
    """Edges one after the other, along the direction of the first one
    picked."""

    def __init__(self, seed, others):
        """others: the edges that may belong to it."""
        edges = [(seed, True)]
        left = [e for e in others if not e.isSame(seed)]
        self.closed = self._ends(seed, True)[0].distanceToPoint(
            self._ends(seed, True)[1]) < _SAME
        if not self.closed:
            for forward in (True, False):
                while True:
                    edge, along = edges[-1 if forward else 0]
                    tip = self._ends(edge, along)[1 if forward else 0]
                    found = self._next(tip, left, forward)
                    if found is None:
                        break
                    left = [e for e in left if not e.isSame(found[0])]
                    edges.insert(len(edges) if forward else 0, found)
            self.closed = len(edges) > 1 and self._ends(*edges[0])[
                0].distanceToPoint(self._ends(*edges[-1])[1]) < _SAME
        self.edges = edges
        self._measure()

    @classmethod
    def of(cls, edges):
        """Of (edge, along) pairs that are in order."""
        out = cls.__new__(cls)
        out.edges = edges
        out.closed = cls._ends(*edges[0])[0].distanceToPoint(
            cls._ends(*edges[-1])[1]) < _SAME
        out._measure()
        return out

    def on(self, shape):
        """The same chain, on the edges of another shape that are where
        its own are; None if one of them is not there any more."""
        def places(edge):
            return [edge.valueAt(edge.getParameterByLength(x * edge.Length))
                    for x in (0.0, 0.3, 0.7, 1.0)]

        def same(ours, theirs):
            return all(p.distanceToPoint(q) < near
                       for p, q in zip(ours, theirs))
        out = []
        for edge, along in self.edges:
            ours, near = places(edge), 1e-6 + 1e-6 * edge.Length
            for other in shape.Edges:
                if other.Degenerated or \
                        abs(other.Length - edge.Length) > near:
                    continue
                theirs = places(other)
                if same(ours, theirs) or same(ours, theirs[::-1]):
                    out.append((other, along == same(ours, theirs)))
                    break
            else:
                return None
        return self.of(out)

    def start_with(self, edges):
        """A closed chain that only some edges are wanted of: start where
        the first of them does, after one that is not wanted."""
        wanted = [any(e.isSame(x) for x in edges) for e, _a in self.edges]
        for i, here in enumerate(wanted):
            if here and not wanted[i - 1]:
                self.edges = self.edges[i:] + self.edges[:i]
                self._measure()
                return

    def spans(self, edges):
        """[(start, end)] in shares of the length, where edges are"""
        out = []
        for edge, lengths, _params, _places in self.tables:
            if not any(edge.isSame(e) for e in edges):
                continue
            low, high = float(lengths[0]), float(lengths[-1])
            if out and low - out[-1][1] < 1e-9:
                low = out.pop()[0]
            out.append((low, high))
        return out

    def turn(self):
        """Go the other way."""
        self.edges = [(e, not along) for e, along in self.edges[::-1]]
        self._measure()

    @staticmethod
    def _ends(edge, along):
        ends = [edge.valueAt(t) for t in edge.ParameterRange]
        return ends if along else ends[::-1]

    def _next(self, tip, left, forward):
        for edge in left:
            for along in (True, False):
                if self._ends(edge, along)[0 if forward else 1] \
                        .distanceToPoint(tip) < _SAME:
                    return edge, along
        return None

    def _measure(self):
        """Parameters against shares of the length, edge by edge."""
        self.tables, start = [], 0.0
        whole = sum(e.Length for e, _a in self.edges)
        for edge, along in self.edges:
            first, last = edge.ParameterRange
            params = np.linspace(first, last, 257)[::1 if along else -1]
            places = np.array([array(edge.valueAt(t)) for t in params])
            steps = np.linalg.norm(np.diff(places, axis=0), axis=1)
            share = edge.Length / whole
            lengths = np.concatenate(([0.0], np.cumsum(steps)))
            lengths = start + lengths / lengths[-1] * share
            self.tables.append((edge, lengths, params, places))
            start += share
        self.tables[-1][1][-1] = 1.0
        self.length = whole

    def ends(self):
        return [self._ends(*self.edges[0])[0], self._ends(*self.edges[-1])[1]]

    def holds(self, edge):
        return any(edge.isSame(e) for e, _along in self.edges)

    def place(self, share):
        """The point at a share of the length."""
        edge, at = self.parameter(share)
        return edge.valueAt(at)

    def parameter(self, share):
        """(edge, parameter on it) at a share of the length"""
        for edge, lengths, params, _places in self.tables:
            if share <= lengths[-1] + 1e-12:
                return edge, float(np.interp(share, lengths, params))
        raise ValueError(share)

    def near(self, point):
        """(distance, share of the length) of the place on the chain that
        is nearest to a point."""
        best = None
        for edge, lengths, params, places in self.tables:
            far = edge.distToShape(Part.Vertex(point))[0]
            if best is not None and far >= best[0]:
                continue
            i = int(np.argmin(np.linalg.norm(places - array(point), axis=1)))
            low, high = sorted((params[max(i - 1, 0)],
                                params[min(i + 1, 256)]))
            try:
                at = on_edge(edge, point)
            except KERNEL_ERRORS:   # nothing of it is square to the point
                at = low - 1.0
            if not low <= at <= high:
                some = np.linspace(low, high, 65)
                at = some[np.argmin([edge.valueAt(t).distanceToPoint(point)
                                     for t in some])]
            order = slice(None, None, 1 if params[-1] > params[0] else -1)
            best = far, float(np.interp(at, params[order], lengths[order]))
        return best

    def steps(self, course, meets=(False, False)):
        """(places to add, [(middle, start, radius, radius at the end)])

        meets: whether other fillets run into the first and last end; the
        kernel needs room there."""
        new, out = [], []
        wanted = course.stations()
        room = [ROOM * float(course(x)) / self.length if meet else 0.0
                for x, meet in zip((0.0, 1.0), meets)]
        wanted = wanted[(wanted >= room[0]) & (wanted <= 1.0 - room[1])]
        apart = _LEAST * course(wanted) / self.length
        keep = [0.0]
        for share, least in zip(wanted, apart):
            if share - keep[-1] > least:
                keep.append(share)
        wanted = np.array(keep)
        for edge, lengths, params, _places in self.tables:
            least = _LEAST * float(course(lengths[:1])[0]) / self.length
            if course.dense:
                more = np.linspace(lengths[0], lengths[-1], 9)
                wanted = np.union1d(wanted, more[np.abs(
                    more[:, None] - wanted).min(axis=1) > least])
            inner = wanted[(wanted > lengths[0] + least)
                           & (wanted < lengths[-1] - least)]
            shares = np.concatenate((lengths[:1], inner, lengths[-1:]))
            sizes = course(shares)
            level = np.abs(np.diff(sizes)) < 1e-9 * sizes[1:]
            keep = np.ones(len(shares), bool)   # none where nothing changes
            keep[1:-1] = ~(level[1:] & level[:-1])
            shares, sizes = shares[keep], sizes[keep]
            at = np.interp(shares, lengths, params)
            new += [edge.valueAt(t) for t in at[1:-1]]
            out += [(edge.valueAt((a + b) / 2), edge.valueAt(a), float(r),
                     float(s)) for a, b, r, s in zip(at, at[1:], sizes,
                                                     sizes[1:])]
        return new, out


def smooth_run(edges, pool, mode="Tangent"):
    """edges, and those of pool that run on from them smoothly."""
    return _propagate(edges, pool, _edges_shared_vertex, _edges_smooth,
                      PROPAGATION.index(mode), SMOOTH_TURN)


def chains(edges, pool, other_end=False):
    """The smooth runs that the picked edges are part of.

    The first one starts where its picked edge does, or at its other end.
    Another one starts at the corner it shares with an earlier one, if that
    starts there, too; else it goes the same way."""
    out = []
    for edge in edges:
        if any(chain.holds(edge) for chain in out):
            continue
        chain = Chain(edge, smooth_run([edge], pool))
        if out and not chain.closed:
            if _against(chain, out):
                chain.turn()
        elif not out and other_end:
            chain.turn()
        out.append(chain)
    return out


def _against(chain, others):
    """Does the chain start where the others end?"""
    mine = chain.ends()
    for other in others:
        if other.closed:
            continue
        for i, end in enumerate(other.ends()):
            for j, own in enumerate(mine):
                if own.distanceToPoint(end) < _SAME:
                    return i != j
    first = others[0].ends() if not others[0].closed else mine
    return (mine[1] - mine[0]).dot(first[1] - first[0]) < 0


class Places:
    """Which chain a place is at, and the radius there."""

    def __init__(self, courses, sizes=None, width=False):
        """courses, sizes: the radii and the wanted sizes, as (Chain,
        Course) pairs; width: whether these are widths."""
        self.courses, self.width = courses, width
        self.sizes = sizes or courses

    def at(self, place):
        """(number of the chain, share of its length)"""
        point = App.Vector(*place)
        (_far, share), number = min(
            (chain.near(point), i)
            for i, (chain, _course) in enumerate(self.courses))
        return number, share

    def wanted(self, place):
        """(the wanted size there, whether it is a width)"""
        number, share = self.at(place)
        return float(self.sizes[number][1](share)), self.width

    def __call__(self, place):
        number, share = self.at(place)
        return float(self.courses[number][1](share))


def _with_points(shape, points):
    """The same shape with corner points added on its edges."""
    if not points:
        return shape
    made = shape.generalFuse([Part.Vertex(p) for p in points], 0.0)[0]
    found = [s for s in made.SubShapes if s.ShapeType != "Vertex"]
    return found[0] if len(found) == 1 else Part.makeCompound(found)


def meeting(chains):
    """For each chain whether others start or end at its start, and at its
    end."""
    ends = [[] if chain.closed else chain.ends() for chain in chains]
    out = []
    for i, mine in enumerate(ends):
        others = [p for j, both in enumerate(ends) if j != i for p in both]
        out.append([any(p.distanceToPoint(q) < _SAME for q in others)
                    for p in mine] or [False, False])
    return out


def round_fillet(shape, courses):
    """The shape with round fillets. courses: (Chain, Course) pairs."""
    places, steps = [], []
    meets = meeting([chain for chain, _course in courses])
    for i, (chain, course) in enumerate(courses):
        new, own = chain.steps(course, meets[i])
        places += new
        steps += [(i, *step) for step in own]
    base = _with_points(shape, places)
    return _filleted(base, _rows(base, steps))


def _rows(base, steps):
    """For every step the number of its edge in base, and its two radii."""
    middles = np.array([array(s[1]) for s in steps])
    near = max(1e-7, 1e-4 * min(1.0, min(
        s[2].distanceToPoint(s[1]) for s in steps)))
    found = {}
    for number, edge in enumerate(base.Edges, 1):
        box = edge.BoundBox
        half = np.array((box.XLength, box.YLength, box.ZLength)) / 2 + near
        for i in np.flatnonzero(
                (np.abs(middles - array(box.Center)) <= half).all(axis=1)):
            if i not in found and not edge.Degenerated and \
                    edge.distToShape(Part.Vertex(steps[i][1]))[0] <= near:
                start, end = (edge.valueAt(t).distanceToPoint(steps[i][2])
                              for t in edge.ParameterRange)
                found[i] = number, start < end
                break
    if len(found) != len(steps):
        raise GenSurfError("fillet-failed", "the edge could not be divided "
                           "for a radius that changes", ("Edges",))
    # the kernel goes along a chain the way the curve of the first edge it
    # is given does, and takes the two radii of each edge in that order
    rows, along = [], {}
    for i, (chain, _middle, _start, first, last) in enumerate(steps):
        number, same = found[i]
        ahead = along.setdefault(chain, same)
        rows.append((number, first, last) if ahead else (number, last, first))
    return rows


def _filleted(base, rows):
    """base with these radii along its edges"""
    length = sum(base.Edges[number - 1].Length for number, _a, _b in rows)
    most = max(max(a, b) for _number, a, b in rows)
    out = at_any_size(
        base, length, most,
        lambda there, factor: _by_object(there, [
            (number, factor * a, factor * b) for number, a, b in rows]))
    if out is None:
        raise GenSurfError(
            "fillet-failed", "there is no room for a fillet of this size "
            "everywhere: make it smaller, or let it change more slowly")
    return with_balls(out, most, True)


def _by_object(base, rows):
    """FreeCAD's Fillet object, in a document that is gone afterwards."""
    active = App.ActiveDocument
    doc = App.newDocument("GenSurfFillet", hidden=True, temp=True)
    try:
        doc.UndoMode = 0
        source = doc.addObject("Part::Feature", "Base")
        source.Shape = base
        fillet = doc.addObject("Part::Fillet", "Fillet")
        fillet.Base, fillet.Edges = source, rows
        doc.recompute()
        out, names = None, {}
        if fillet.isValid():
            out = fillet.Shape.copy()
            names = steady_names.without(fillet.Shape, (source, fillet))
    finally:
        App.closeDocument(doc.Name)
        if active is not None:
            App.setActiveDocument(active.Name)
    if out is None or out.isNull() or \
            base.isClosed() and not out.isClosed():
        return None
    while out.ShapeType == "Compound" and len(out.childShapes()) == 1:
        out = out.childShapes()[0]
    out.Tag = base.Tag
    out.ElementMap = names
    return out
