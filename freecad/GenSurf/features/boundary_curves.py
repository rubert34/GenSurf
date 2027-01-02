"""Boundary Curves — the free boundary of a surface as a parametric
curve, with propagation and optional limits.

Propagation from the picked surface edge:
  * Whole boundary — the complete free-boundary loop containing the
    picked edge (limits are ignored);
  * Connected      — the connected boundary chain, which the limits can
    cut;
  * Tangent        — the chain, stopping at sharp corners (CornerAngle);
  * None           — just the picked edge, which the limits can cut.

Limits (optional vertex picks) cut the chain; the kept portion is the
one containing the picked edge.
"""


import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, make_feature, KERNEL_ERRORS)
from .picks import shape_of, whole_of
from .registry import register
from .sewing import border, chained
from .turns import on_edge

_PROP = ("Connected", "Whole boundary", "Tangent", "None")
_TOL = 1e-7


def free_boundary_edges(shape):
    """The edges of a surface that only one of its faces has."""
    if not shape.Faces:
        raise GSFeatureError("the picked object has no surface")
    free = border(shape)
    if not free:
        raise GSFeatureError("the surface has no free boundary (closed)")
    return free


def free_boundary_chains(shape):
    """Free boundary as wires (convenience for tests/inspection)."""
    return chained(free_boundary_edges(shape), _TOL)


def _ends(edge):
    """Where an edge starts and ends. Edges that were joined over a gap
    share a vertex, which neither of them quite reaches."""
    return edge.firstVertex().Point, edge.lastVertex().Point


def _forward(entry):
    """Is the edge of a chain entry walked from its first parameter on?"""
    edge, start, _end = entry
    return (edge.valueAt(edge.FirstParameter) - start).Length <= \
        (edge.valueAt(edge.LastParameter) - start).Length


def _wires(edges, chain):
    """Edges of a chain, or parts of them, as wires."""
    short = max((edge.valueAt(at) - end).Length for edge, _a, _b in chain
                for at, end in zip(edge.ParameterRange, _ends(edge)))
    # two that end as far from their common vertex, and a bit for rounding
    return chained(edges, max(_TOL, 2.1 * short))


def _order_group(edges):
    """Order one connected set of edges into a travel chain:
    [(edge, start_point, end_point), ...]."""
    remaining = list(edges)
    e0 = remaining.pop(0)
    chain = [(e0, *_ends(e0))]
    grew = True
    while remaining and grew:
        grew = False
        for i, e in enumerate(remaining):
            a, b = _ends(e)
            if (chain[-1][2] - a).Length < _TOL:
                chain.append((e, a, b))
            elif (chain[-1][2] - b).Length < _TOL:
                chain.append((e, b, a))
            elif (chain[0][1] - b).Length < _TOL:
                chain.insert(0, (e, a, b))
            elif (chain[0][1] - a).Length < _TOL:
                chain.insert(0, (e, b, a))
            else:
                continue
            remaining.pop(i)
            grew = True
            break
    return chain, remaining


def _group_containing(edges, picked):
    """Ordered chain of the connected group containing the picked edge."""
    pool = list(edges)
    while pool:
        chain, pool_rest = _order_group(pool)
        if any(picked.isSame(e) for e, _a, _b in chain):
            return chain
        if len(pool_rest) == len(pool):
            break
        pool = pool_rest
    raise GSFeatureError("the picked edge is not a free boundary edge")


def _is_closed(chain):
    return (chain[0][1] - chain[-1][2]).Length < _TOL


def _junction_smooth(entry1, entry2, tol_rad):
    """Tangent continuity across the junction between two chain entries
    (entry1 ends where entry2 starts)."""
    def travel_tangent(entry, at_end):
        edge, forward = entry[0], _forward(entry)
        t = App.Vector(edge.tangentAt(
            edge.LastParameter if at_end == forward
            else edge.FirstParameter))
        t.normalize()
        return t if forward else t.negative()
    t1 = travel_tangent(entry1, True)
    t2 = travel_tangent(entry2, False)
    return t1.getAngle(t2) < tol_rad


def _tangent_prune(chain, picked_idx, tol_rad):
    """Sub-chain around picked_idx bounded by sharp corners."""
    n = len(chain)
    closed = _is_closed(chain)

    lo = picked_idx
    for _ in range(n - 1):
        prev = (lo - 1) % n
        if (lo == 0 and not closed) or \
                not _junction_smooth(chain[prev], chain[lo], tol_rad):
            break
        if prev == picked_idx:
            break
        lo = prev
    hi = picked_idx
    for _ in range(n - 1):
        nxt = (hi + 1) % n
        if (hi == n - 1 and not closed) or \
                not _junction_smooth(chain[hi], chain[nxt], tol_rad):
            break
        if nxt == lo:
            break
        hi = nxt

    idxs = []
    i = lo
    while True:
        idxs.append(i)
        if i == hi:
            break
        i = (i + 1) % n
        if len(idxs) > n:
            break
    return [chain[i] for i in idxs]


class BoundaryCurves(GSFeature):
    TYPE_ID = "GenSurf::BoundaryCurves"
    REQUIRED_LINKS = ("Edge",)
    INPUT_SLOTS = (
        ("Edge", "Edge of a surface", ("Edge",), False),
        ("Limit1", "First limit: a point (optional)", ("Vertex",), True),
        ("Limit2", "Second limit: a point (optional)", ("Vertex",), True),
    )
    ENUMS = {
        "Propagation": _PROP,
    }
    PROPERTIES = (
        ("App::PropertyLinkSub", "Edge", "Boundary",
         "A free boundary edge of the surface", None),
        ("App::PropertyLinkSub", "Limit1", "Boundary",
         "First limiting point", None),
        ("App::PropertyLinkSub", "Limit2", "Boundary",
         "Second limiting point", None),
        ("App::PropertyEnumeration", "Propagation", "Boundary",
         "How far it goes on from the picked edge. Tangent: as long as it is "
         "smooth. Connected: along all edges connected to it. Whole "
         "boundary: all the way round. None: only the picked edge", None),
        ("App::PropertyAngle", "CornerAngle", "Boundary",
         "An angle above this is a corner, where it stops", "0.5 deg"),
    )

    def unused(self, obj):
        names = set() if obj.Propagation == "Tangent" else {"CornerAngle"}
        return names | {"Limit1", "Limit2"} \
            if obj.Propagation == "Whole boundary" else names

    @staticmethod
    def _limit_point(link):
        if not link:
            return None
        linked, subs = link
        if not subs or not subs[0]:
            raise GSFeatureError("a limit has to be a point")
        v = shape_of(linked, subs[0])
        if v.ShapeType != "Vertex":
            raise GSFeatureError("a limit has to be a point")
        return App.Vector(v.Point)

    @staticmethod
    def _sub_edge(entry, f0, f1):
        """Portion of a chain entry between travel-fractions f0 < f1."""
        e, forward = entry[0], _forward(entry)
        # travel fraction -> parameter by ARC LENGTH (uniform-parameter
        # interpolation cuts curved edges at the wrong spot)
        try:
            if forward:
                q0 = e.getParameterByLength(f0 * e.Length)
                q1 = e.getParameterByLength(f1 * e.Length)
            else:
                q0 = e.getParameterByLength((1.0 - f1) * e.Length)
                q1 = e.getParameterByLength((1.0 - f0) * e.Length)
        except KERNEL_ERRORS:
            p_lo, p_hi = e.FirstParameter, e.LastParameter
            if forward:
                q0 = p_lo + (p_hi - p_lo) * f0
                q1 = p_lo + (p_hi - p_lo) * f1
            else:
                q0 = p_hi - (p_hi - p_lo) * f1
                q1 = p_hi - (p_hi - p_lo) * f0
        try:
            return e.Curve.toShape(q0, q1)
        except KERNEL_ERRORS:
            return e

    @classmethod
    def _cut_at_limits(cls, chain, picked_idx, limits):
        lengths = [c[0].Length for c in chain]
        starts = [0.0]
        for ln in lengths[:-1]:
            starts.append(starts[-1] + ln)
        total = starts[-1] + lengths[-1]
        closed = _is_closed(chain)

        def position(pt):
            best = (1e18, 0.0)
            for i, entry in enumerate(chain):
                e = entry[0]
                d, pairs, _ = e.distToShape(Part.Vertex(pt))
                if d < best[0]:
                    on_e = pairs[0][0]
                    # arc-length station, not straight-line chord
                    try:
                        t = on_edge(e, on_e)
                        arc = abs(e.Curve.length(e.FirstParameter, t))
                    except KERNEL_ERRORS:
                        arc = (on_e - e.valueAt(e.FirstParameter)).Length
                    frac = arc / max(lengths[i], 1e-12)
                    if not _forward(entry):
                        frac = 1.0 - frac
                    best = (d, starts[i] + min(max(frac, 0), 1) * lengths[i])
            return best[1]

        mid = starts[picked_idx] + lengths[picked_idx] * 0.5
        if len(limits) == 1:    # the end that is further on, or before
            s1 = position(limits[0])
            s2 = total if s1 <= mid else 0.0
            s1, s2 = min(s1, s2), max(s1, s2)
        else:
            s1, s2 = sorted(position(p) for p in limits)
        if s1 <= mid <= s2:
            intervals = [(s1, s2)]
        elif closed:
            intervals = [(s2, total), (0.0, s1)]
        else:
            intervals = [(0.0, s1)] if mid < s1 else [(s2, total)]

        segments = []
        for i, entry in enumerate(chain):
            e0, e1 = starts[i], starts[i] + lengths[i]
            for lo, hi in intervals:
                a = max(e0, lo)
                b = min(e1, hi)
                if b - a < 1e-9:
                    continue
                segments.append(cls._sub_edge(
                    entry, (a - e0) / lengths[i], (b - e0) / lengths[i]))
        if not segments:
            raise GSFeatureError("limits removed the whole boundary")
        wires = _wires(segments, chain)
        return wires[0] if len(wires) == 1 else Part.makeCompound(wires)

    #: what the last build found out, for the panel
    finding = ""

    def build(self, obj):
        self.finding = ""
        linked, subs = obj.Edge
        if not subs or not subs[0]:
            raise GSFeatureError("pick an EDGE of the surface")
        picked = shape_of(linked, subs[0])
        if picked.ShapeType != "Edge":
            raise GSFeatureError(Words(
                "pick an edge, not a {}",
                picked.ShapeType))

        mode = obj.Propagation
        if mode == "None":
            chain = [(picked, picked.valueAt(picked.FirstParameter),
                      picked.valueAt(picked.LastParameter))]
            picked_idx = 0
        else:
            free = free_boundary_edges(whole_of(linked, subs[0]))
            chain = _group_containing(free, picked)
            picked_idx = next(i for i, (e, _a, _b) in enumerate(chain)
                              if picked.isSame(e))
            if mode == "Tangent":
                chain = _tangent_prune(
                    chain, picked_idx,
                    obj.CornerAngle.getValueAs("rad").Value + 1e-9)
                picked_idx = next(
                    i for i, (e, _a, _b) in enumerate(chain)
                    if picked.isSame(e))

        l1 = self._limit_point(obj.Limit1)
        l2 = self._limit_point(obj.Limit2)
        limits = [p for p in (l1, l2) if p is not None]
        if mode != "Whole boundary" and limits:
            if len(limits) == 2 or not _is_closed(chain):
                return self._cut_at_limits(chain, picked_idx, limits)
            self.finding = "One limit does not shorten a boundary that " \
                "closes: give a second one."

        wires = _wires([c[0] for c in chain], chain)
        return wires[0] if len(wires) == 1 else Part.makeCompound(wires)


def make_boundary_curves(doc, name="BoundaryCurves"):
    return make_feature(doc, BoundaryCurves, name)


register(BoundaryCurves, make_boundary_curves)
