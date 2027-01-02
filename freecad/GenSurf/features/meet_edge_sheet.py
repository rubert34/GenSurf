"""A whole B-spline surface, and a change that starts at one border of it.

What is added to the surface at the border (a shift, a turn, a bend) fades
on the way in, and is gone, with its slope and its bend, at the line where
its reach ends. Everything beyond stays as it was, to the last digit.

The change is made in the control points: the surface keeps its weights and
its degree, if that is three or more, and gets a few more rows.
"""

import FreeCAD as App
import numpy as np
import Part

from .base import GenSurfError
from .smooth import basis

_TOUCH = 1e-6       # of the range: on a border of the surface
_FREE = 6           # rows that shape the fading, at the least
_SNAP = 0.02        # of the reach: a row of knots this close is taken
_WIDER = 2.5        # what a span between knots may have of the next one


def inserted(rows, knots, degree, x):
    """(rows, knots) of the same spline with one more knot, at x. Where
    rows are zero on both sides they stay exactly zero."""
    k = int(np.searchsorted(knots, x, side="right")) - 1
    out = np.empty((len(rows) + 1, *rows.shape[1:]))
    out[:k - degree + 1] = rows[:k - degree + 1]
    out[k + 1:] = rows[k:]
    for i in range(k - degree + 1, k + 1):
        share = (x - knots[i]) / (knots[i + degree] - knots[i])
        out[i] = share * rows[i] + (1.0 - share) * rows[i - 1]
    return out, np.insert(knots, k + 1, x)


def _shapes(knots, degree, reach):
    """Control values of three functions of the distance from the border,
    (n, 3): at the border one has the value 1, one the slope 1 and one the
    second derivative 1, and nothing else; at the reach all have ended.
    Of all such functions on these knots the ones that change the least.

    knots: of the surface, from 0; those inside the reach may be double,
    but the functions are as smooth there as anywhere."""
    inner, times = np.unique(knots[degree + 1:-degree - 1],
                             return_counts=True)
    last = knots[-1]
    whole = np.concatenate(([0.0] * (degree + 1), inner,
                            [last] * (degree + 1)))
    within = inner[inner < reach * (1 - 1e-12)]
    at_end = reach >= last * (1 - 1e-12)
    # functions that have ended at the reach: those of the knots up to it
    local = np.concatenate(([0.0] * (degree + 1), within,
                            [reach] * (degree - 2 if at_end else 1))) / reach
    spots, sizes = np.polynomial.legendre.leggauss(degree)
    steps = np.unique(local)
    half = np.diff(steps) / 2
    spots = (steps[:-1, None] + half[:, None] * (spots + 1)).ravel()
    sizes = np.sqrt((half[:, None] * sizes).ravel())
    third = basis(local, spots, 3, degree) * sizes[:, None]
    n = third.shape[1]
    start = np.vstack([basis(local, [0.0], k, degree) for k in range(3)])
    weight = np.abs(third).max() ** 2
    system = np.block([[third.T @ third / weight, start.T],
                       [start, np.zeros((3, 3))]])
    goal = np.vstack((np.zeros((n, 3)), np.diag([1.0, reach, reach ** 2])))
    found = np.linalg.solve(system, goal)[:n]
    rows = np.zeros((len(whole) - degree - 1, 3))
    rows[:n] = found
    for knot, count in zip(inner.tolist(), times.tolist()):
        for _more in range(count - 1):
            rows, whole = inserted(rows, whole, degree, knot)
    return rows


def _splined(surface):
    """A Bezier surface as a B-spline of one piece; what FreeCAD makes of it
    is only near it where there are weights."""
    out = Part.BSplineSurface()
    u, v = surface.UDegree, surface.VDegree
    out.buildFromPolesMultsKnots(
        surface.getPoles(), [u + 1] * 2, [v + 1] * 2, [0.0, 1.0], [0.0, 1.0],
        False, False, u, v, surface.getWeights())
    return out


class Sheet:
    """A surface bounded by its own lines, as one B-spline."""

    def __init__(self, face):
        low_u, high_u, low_v, high_v = limits = face.ParameterRange
        surface = face.Surface
        if isinstance(surface, Part.BezierSurface):
            surface = _splined(surface)
        elif not isinstance(surface, Part.BSplineSurface):
            surface = face.toNurbs().Faces[0].Surface
        surface = surface.copy()
        if not np.allclose(surface.bounds(), limits, rtol=0, atol=1e-9 * max(
                high_u - low_u, high_v - low_v)) or \
                surface.isUPeriodic() or surface.isVPeriodic():
            surface.segment(*limits)
        #: as it was, at the same parameters as the changed one
        self.before = surface.copy()
        if min(surface.UDegree, surface.VDegree) < 3:
            surface.increaseDegree(max(surface.UDegree, 3),
                                   max(surface.VDegree, 3))
        self.surface = surface
        self._read()

    def _read(self):
        surface = self.surface
        self.points = np.array([[(p.x, p.y, p.z) for p in row]
                                for row in surface.getPoles()])
        self.weights = np.array(surface.getWeights())
        self.knots = [np.array(surface.UKnotSequence),
                      np.array(surface.VKnotSequence)]
        self.degrees = surface.UDegree, surface.VDegree

    def add_knots(self, axis, knots):
        if len(knots):
            insert = (self.surface.insertUKnots,
                      self.surface.insertVKnots)[axis]
            insert([float(k) for k in knots], [1] * len(knots), 0.0, False)
            self._read()

    def values(self, us, vs, du=0, dv=0):
        """(v, u, xyz), or a first derivative, of the surface with its
        control points as they are now."""
        def sums(net, i, j):
            return np.einsum(
                "up,vq,pqx->vux", basis(self.knots[0], us, i,
                                        self.degrees[0]),
                basis(self.knots[1], vs, j, self.degrees[1]), net,
                optimize=True)
        weights = self.weights[..., None]
        net = np.concatenate((self.points * weights, weights), axis=2)
        at = sums(net, 0, 0)
        out = at[..., :3] / at[..., 3:]
        if du or dv:
            rate = sums(net, du, dv)
            out = (rate[..., :3] - out * rate[..., 3:]) / at[..., 3:]
        return out

    def changed(self, points):
        """The surface with other control points."""
        out = Part.BSplineSurface()
        surface = self.surface
        rational = np.ptp(self.weights) > 1e-12 * self.weights.max()
        out.buildFromPolesMultsKnots(
            [[App.Vector(*p) for p in row] for row in points.tolist()],
            surface.getUMultiplicities(), surface.getVMultiplicities(),
            surface.getUKnots(), surface.getVKnots(), False, False,
            *self.degrees, *([self.weights.tolist()] if rational else []))
        return out


class Jet:
    """Places on a surface with their derivatives, along a border (u) and
    across it (v)."""

    def __init__(self, rows):
        """rows: {(order along, order across): (n, 4), with the weight}"""
        w = {key: row[:, 3:] for key, row in rows.items()}
        n = {key: row[:, :3] for key, row in rows.items()}
        size = w[0, 0]
        self.p = n[0, 0] / size
        self.u = (n[1, 0] - self.p * w[1, 0]) / size
        self.v = (n[0, 1] - self.p * w[0, 1]) / size
        self.uu = (n[2, 0] - 2 * self.u * w[1, 0] - self.p * w[2, 0]) / size
        self.uv = (n[1, 1] - self.u * w[0, 1] - self.v * w[1, 0]
                   - self.p * w[1, 1]) / size
        self.vv = (n[0, 2] - 2 * self.v * w[0, 1] - self.p * w[0, 2]) / size
        #: the weight and its first two derivatives across
        self.w = [w[0, k] for k in range(3)]


class Border:
    """A border with its first and second derivative across, as splines
    along it."""

    def __init__(self, knots, degree, rows):
        """rows: control points with their weights, (3, n, 4)"""
        self.knots, self.degree, self.rows = knots, degree, rows
        self._measured = None

    def _table(self):
        """(places, how far along each is)"""
        if self._measured is None:
            stops = np.unique(self.knots)
            stops = np.unique(np.concatenate([
                np.linspace(a, b, 9) for a, b in zip(stops, stops[1:])]))
            self._measured = stops, np.concatenate(([0.0], np.cumsum(
                self._lengths(stops[:-1], stops[1:]))))
        return self._measured

    def plus(self, parts):
        rows = self.rows.copy()
        rows[..., :3] += parts
        return Border(self.knots, self.degree, rows)

    def jet(self, us):
        at = [basis(self.knots, us, k, self.degree) for k in range(3)]
        return Jet({(i, k): at[i] @ self.rows[k]
                    for i in range(3) for k in range(3 - i)})

    def _lengths(self, a, b):
        """The lengths between pairs of places."""
        spots, sizes = np.polynomial.legendre.leggauss(6)
        half = (b - a) / 2
        at = a[:, None] + half[:, None] * (spots + 1)
        rate = [basis(self.knots, at.ravel(), k, self.degree) @ self.rows[0]
                for k in range(2)]
        points = rate[0][:, :3] / rate[0][:, 3:]
        speed = np.linalg.norm((rate[1][:, :3] - points * rate[1][:, 3:])
                               / rate[0][:, 3:], axis=1)
        return speed.reshape(at.shape) @ sizes * half

    @property
    def length(self):
        return float(self._table()[1][-1])

    def shares(self, us):
        """How far along the border places are, as parts of its length."""
        us = np.asarray(us, float)
        stops, gone = self._table()
        k = np.clip(np.searchsorted(stops, us, side="right") - 1, 0,
                    len(stops) - 2)
        return np.clip((gone[k] + self._lengths(stops[k], us))
                       / max(gone[-1], 1e-300), 0.0, 1.0)


class Rim:
    """One border of a sheet. u runs along it, v leads into the surface and
    starts at 0, whatever the surface calls them."""

    def __init__(self, sheet, across, end, scale=1.0):
        """across: 0 or 1, the parameter that leads across it; end: whether
        it is where that parameter is largest; scale: lengths are seen that
        many times larger."""
        self.sheet, self.across, self.end = sheet, across, end
        self.along, self.scale = 1 - across, scale

    # -- where things are ---------------------------------------------------

    @property
    def knots(self):
        """Those along the border."""
        return self.sheet.knots[self.along]

    @property
    def degree(self):
        return self.sheet.degrees[self.along]

    def _inward(self):
        """The knots across, from 0 at the border."""
        knots = self.sheet.knots[self.across]
        return (knots[-1] - knots)[::-1] if self.end else knots - knots[0]

    def parameter(self, v):
        """What the surface calls a distance v from the border."""
        knots = self.sheet.knots[self.across]
        return float(knots[-1] - v if self.end else knots[0] + v)

    def both(self, u, v):
        """(u, v) of the surface."""
        at = float(u), self.parameter(v)
        return at if self.across else at[::-1]

    def _turned(self, net):
        """Control points by (along, across from the border)."""
        net = net if self.across else net.swapaxes(0, 1)
        return net[:, ::-1] if self.end else net

    def deep(self, share):
        """The v at which the surface is crossed by that share, in the mean
        of its lines across."""
        last = self._inward()[-1]
        if share >= 1.0:
            return last
        us = np.linspace(self.knots[0], self.knots[-1], 9)
        vs = np.linspace(0.0, last, 129)
        at = [self.parameter(v) for v in vs]
        rows = self.sheet.values(us, at) if self.across else \
            self.sheet.values(at, us).swapaxes(0, 1)
        gone = np.linalg.norm(np.diff(rows, axis=0), axis=2).mean(axis=1)
        gone = np.concatenate(([0.0], np.cumsum(gone)))
        return float(np.interp(share * gone[-1], gone, vs))

    def first_joint(self):
        """The v where pieces of the surface are joined with no more than
        their position in common, as it is written; its far side if it is
        one piece."""
        knots, degree = self._inward(), self.sheet.degrees[self.across]
        inner, times = np.unique(knots[degree + 1:-degree - 1],
                                 return_counts=True)
        sharp = inner[times >= degree]
        return float(sharp[0]) if len(sharp) else float(knots[-1])

    # -- getting ready --------------------------------------------------------

    def prepare(self, reach):
        """Add the rows that a change up to the reach needs; returns the
        reach, which may move a little to knots that are there."""
        knots, degree = self._inward(), self.sheet.degrees[self.across]
        have = np.unique(knots)
        near = have[np.abs(have - reach).argmin()]
        if near > 0 and abs(near - reach) < _SNAP * reach:
            reach = float(near)
        stops = np.unique(np.append(have[have < reach], reach))
        new = [] if reach in have else [reach]
        ends = degree - 2 if reach == have[-1] else 1
        while len(stops) - 2 + ends < _FREE or \
                np.diff(stops).max() > 0.26 * reach:
            widest = int(np.diff(stops).argmax())
            new.append(float(stops[widest:widest + 2].mean()))
            stops = np.insert(stops, widest + 1, new[-1])
        self.sheet.add_knots(self.across,
                             sorted(self.parameter(v) for v in new))
        # as the surface has written it
        knots = self._inward()
        return float(knots[np.abs(knots - reach).argmin()])

    # -- at the border ----------------------------------------------------

    def border(self):
        """The border as it is now."""
        weights = self._turned(self.sheet.weights)[..., None]
        net = np.concatenate((
            self._turned(self.sheet.points) * weights * self.scale,
            weights), axis=2)
        knots, degree = self._inward(), self.sheet.degrees[self.across]
        return Border(self.knots, self.degree, np.stack([np.einsum(
            "q,pqx->px", basis(knots, [0.0], k, degree)[0], net)
            for k in range(3)]))

    def added(self, parts, reach):
        """What to add to the control points of the sheet so that parts,
        (3, n, 3), is added to the rows of the border, and fades up to the
        reach."""
        shapes = _shapes(self._inward(), self.sheet.degrees[self.across],
                         reach)
        net = np.einsum("kpx,qk->pqx", parts, shapes) / self.scale
        net = net[:, ::-1] if self.end else net
        net = net if self.across else net.swapaxes(0, 1)
        return net / self.sheet.weights[..., None]


def border_of(face, edge):
    """(0 or 1: the parameter that leads across an edge of the face, whether
    it is largest there), or None if the edge was cut out of the surface.

    The edge can be a part of that border only."""
    found = face.curveOnSurface(edge)
    if not found:
        return None
    line, first, last = found
    limits = np.array(face.ParameterRange).reshape(2, 2)
    spots = np.array([(p.x, p.y) for p in (
        line.value(first + (last - first) * f)
        for f in (0.0, 0.21, 0.5, 0.77, 1.0))])
    for axis, (low, high) in enumerate(limits.tolist()):
        for end, at in enumerate((low, high)):
            if np.abs(spots[:, axis] - at).max() < _TOUCH * (high - low):
                return axis, bool(end)
    return None


def is_whole(face):
    """Is the face all of its surface between four of its own lines?"""
    return len(face.Wires) == 1 and all(
        edge.Degenerated or border_of(face, edge) is not None
        for edge in face.Edges)


def sheet_of(face, edge):
    """(Sheet, across, end) of an edge that can be moved."""
    at = border_of(face, edge)
    if at is None:
        raise GenSurfError(
            "meet-cut-edge", "this edge was cut out of a larger surface, so "
            "it can't be moved as an edge. Use Untrim first, or pick an "
            "uncut edge", ["Edge"])
    if edge.isSeam(face):
        raise GenSurfError(
            "meet-seam", "this edge is where the surface closes on itself; "
            "it has no free side there. Pick another edge", ["Edge"])
    if not is_whole(face):
        raise GenSurfError(
            "meet-cut-surface", "this surface has other cut edges. This "
            "version only changes uncut surfaces: use Untrim first", ["Edge"])
    return (Sheet(face), *at)


def greville(knots, degree):
    """One place for each control point, in the middle of its influence."""
    places = np.array([knots[i + 1:i + 1 + degree].mean()
                       for i in range(len(knots) - degree - 1)])
    return np.clip(places, knots[0], knots[-1])


def split_spans(stops, spans, least):
    """New knots that divide some of the spans between stops, {(from, to):
    how many parts}. Spans next to them are divided too where they are much
    wider: what a wide one misses would shake the curvature of a narrow
    one."""
    new = [a + (b - a) * k / n for (a, b), n in spans.items()
           for k in range(1, n) if (b - a) / n > least]
    fresh = new
    while len(fresh):
        every = np.union1d(stops, new)
        width, is_new = np.diff(every), np.isin(every, new)
        # how wide the next one may be: only new ones limit it
        allowed = np.where(is_new[:-1] | is_new[1:], _WIDER * width, np.inf)
        allowed = np.minimum(np.append(allowed[1:], np.inf),
                             np.append(np.inf, allowed[:-1]))
        fresh = ((every[:-1] + every[1:]) / 2)[width > allowed]
        new = np.append(new, fresh)
    return sorted(new)
