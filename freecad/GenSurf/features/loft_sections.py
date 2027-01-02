"""Loft sections: seam points, directions, the twist check and the exact
skin (Loft algorithm version 2).

A Section is a section curve walked in travel order, as a list of pieces
(curve, a, b): the curve from parameter a to parameter b (b < a when the
piece is walked backwards). Its seam is where the walk starts; a closed
section can start anywhere, an open one at one of its two ends.

prepare() gives every section its seam and direction:
  * a picked seam point is used as it is (nearest point on the section);
  * otherwise, with automatic alignment, each section takes the seam and
    direction that best match the section before it (the least sum of
    squared distances between matching points, centroids aligned): a
    vertex for a section with corners, any point for a smooth one;
  * a reversed row flips its section's direction and nothing else.

skin() builds the surface exactly through the prepared sections, as they
are: one B-spline surface, cut into one face per edge column (sections
with the same number of edges are matched edge to edge, others by
length) and sewn into a shell. This is Loft algorithm version 2.

Algorithm version 3 lets the user choose the Matching (how points on
consecutive sections pair up), honoured in every build path. match()
turns the prepared sections into a Matched set: for each section, the
common parameter t (0 to 1) of every piece joint. Points with the same t
pair up.
  * By length: t is the length fraction along the section.
  * By parameter: t is the fraction of curve parameter.
  * At vertices / At tangent breaks / At tangent & curvature breaks:
    every section is split at its breaks (vertices; joints and B-spline
    knots where the tangent turns; those plus where the curvature
    jumps) and the segments pair up one to one, so every section needs
    the same number of segments. Within a segment, joints pair up too
    when every section has the same number of them; otherwise they
    follow the length.
skin_matched() builds the exact surface from a Matched set;
sample_matched() gives the sampled build paths (rails, end supports)
their points. Within one piece of a section the exact surface follows
the curve parameter.
"""

import math

import FreeCAD as App
import numpy as np
import Part

from ..words import Words, joined
from .base import GenSurfError, WARNING
from .turns import at_length, on_stretch

_TOL = 1e-7          # coincident points and lengths
_ALIGN_SAMPLES = 48  # points compared per section when aligning
_SLIVER = 1e-3       # mm: a face is wider than this
_LOOP_SAMPLES = 96   # coarse seam positions tried on a smooth section


class Section:
    """A section curve walked from its seam in its direction."""

    def __init__(self, pieces, closed, wire_edges):
        self.pieces = [p for p in pieces
                       if abs(p[2] - p[1]) > _TOL]
        self.closed = closed
        self.wire_edges = wire_edges  # edges of the picked curve
        self.lengths = [c.length(min(a, b), max(a, b))
                        for c, a, b in self.pieces]
        self.length = sum(self.lengths) or 1.0

    # -- construction --------------------------------------------------

    @classmethod
    def from_wire(cls, wire):
        edges = list(wire.OrderedEdges)
        pieces = []
        if len(edges) == 1:
            e = edges[0]
            a, b = e.FirstParameter, e.LastParameter
            if e.Orientation == "Reversed":
                a, b = b, a
            pieces.append((e.Curve, a, b))
        else:
            # walk: each edge starts where the previous one ended
            first = edges[0]
            nxt = edges[1]
            a, b = first.FirstParameter, first.LastParameter
            end_b = first.valueAt(b)
            if min((end_b - v.Point).Length for v in nxt.Vertexes) > \
                    min((first.valueAt(a) - v.Point).Length
                        for v in nxt.Vertexes):
                a, b = b, a
            pieces.append((first.Curve, a, b))
            here = first.valueAt(b)
            for e in edges[1:]:
                a, b = e.FirstParameter, e.LastParameter
                if (e.valueAt(b) - here).Length < \
                        (e.valueAt(a) - here).Length:
                    a, b = b, a
                pieces.append((e.Curve, a, b))
                here = e.valueAt(b)
        return cls(pieces, wire.isClosed(), len(edges))

    def reversed(self):
        return Section([(c, b, a) for c, a, b in reversed(self.pieces)],
                       self.closed, self.wire_edges)

    def rotated(self, frac):
        """The same closed section, starting at length fraction frac."""
        frac %= 1.0
        if not self.closed or frac < _TOL or frac > 1.0 - _TOL:
            return self
        k, u = self._locate(frac)
        c, a, b = self.pieces[k]
        if len(self.pieces) == 1 and _period(c) is not None:
            # a periodic curve simply starts at the new seam (a B-spline
            # is cut there: it is only evaluated within its own range)
            end = u + (b - a)
            if isinstance(c, Part.BSplineCurve):
                c = c.copy()
                c.segment(min(u, end), max(u, end))
            return Section([(c, u, end)], True, self.wire_edges)
        before = (c, a, u)
        after = (c, u, b)
        pieces = [after] + self.pieces[k + 1:] + self.pieces[:k] + [before]
        return Section(pieces, True, self.wire_edges)

    def part(self, low, high):
        """The open section between two length fractions."""
        (k0, u0), (k1, u1) = self.locate(low), self.locate(high)
        pieces = []
        for k in range(k0, k1 + 1):
            c, a, b = self.pieces[k]
            pieces.append((c, u0 if k == k0 else a, u1 if k == k1 else b))
        return Section(pieces, False, self.wire_edges)

    # -- evaluation ----------------------------------------------------

    def _locate(self, frac):
        """(piece index, curve parameter) at length fraction frac."""
        target = min(max(frac, 0.0), 1.0) * self.length
        acc = 0.0
        for k, ((c, a, b), length) in enumerate(zip(self.pieces,
                                                    self.lengths)):
            if target <= acc + length or k == len(self.pieces) - 1:
                local = min(max(target - acc, 0.0), length)
                sign = 1.0 if b >= a else -1.0
                return k, c.parameterAtDistance(sign * local, a)
            acc += length
        c, a, b = self.pieces[-1]
        return len(self.pieces) - 1, b

    def locate(self, frac):
        """Like _locate, but the end of every piece is the end itself:
        walking the measured length can miss it by a few microns."""
        target = frac * self.length
        acc = 0.0
        for k, length in enumerate(self.lengths):
            acc += length
            if abs(target - acc) < 1e-9 * self.length:
                return k, self.pieces[k][2]
        if frac >= 1.0:
            return len(self.pieces) - 1, self.pieces[-1][2]
        target = min(max(target, 0.0), self.length)
        for k, length in enumerate(self.lengths):
            if target <= length or k == len(self.pieces) - 1:
                break
            target -= length
        c, a, b = self.pieces[k]
        u = at_length(c, a, math.copysign(min(target, length), b - a))
        return k, min(max(u, min(a, b)), max(a, b))

    def point_at(self, frac):
        k, u = self.locate(frac)
        return self.pieces[k][0].value(u)

    def _walked_to(self, frac):
        """point_at as saved Lofts (algorithms 1 and 2) computed it."""
        k, u = self._locate(frac)
        return self.pieces[k][0].value(u)

    def tangent_at(self, frac, after=False):
        """Unit tangent in walking direction at length fraction frac; at
        a corner the one before it, or after it."""
        k, u = self.locate(frac)
        if after and u == self.pieces[k][2] and k + 1 < len(self.pieces):
            k += 1
            u = self.pieces[k][1]
        c, a, b = self.pieces[k]
        d = c.tangent(u)[0]
        return d if b >= a else d.negative()

    def samples(self, n, by_parameter=False):
        """n points from the seam to the end (a closed section repeats
        its seam at the end). by_parameter: equal steps of curve
        parameter instead of length (a single picked edge only)."""
        n = max(n, 2)
        if by_parameter and self.wire_edges == 1:
            spans = [abs(b - a) for _c, a, b in self.pieces]
            total = sum(spans) or 1.0
            out = []
            last = len(self.pieces) - 1
            for i in range(n):
                t = total * i / (n - 1)
                for k, ((c, a, b), span) in enumerate(zip(self.pieces,
                                                          spans)):
                    if t <= span + _TOL or k == last:
                        sign = 1.0 if b >= a else -1.0
                        out.append(c.value(a + sign * min(t, span)))
                        break
                    t -= span
            return out
        return [self._walked_to(i / (n - 1)) for i in range(n)]

    def loop_samples(self, n):
        """n points without repeating the seam (for comparisons)."""
        if self.closed:
            return [self._walked_to(i / n) for i in range(n)]
        return self.samples(n)

    def start(self):
        c, a, _b = self.pieces[0]
        return c.value(a)

    def end(self):
        c, _a, b = self.pieces[-1]
        return c.value(b)

    def breaks(self):
        """Length fractions of the vertices between pieces."""
        out, acc = [], 0.0
        for length in self.lengths[:-1]:
            acc += length
            out.append(acc / self.length)
        return out

    def nearest_fraction(self, point):
        """Length fraction of the section point nearest to point."""
        best = None
        acc = 0.0
        for (c, a, b), length in zip(self.pieces, self.lengths):
            lo, hi = min(a, b), max(a, b)
            edge = Part.Edge(c, lo, hi)
            dist, pairs, _info = edge.distToShape(Part.Vertex(point))
            near = pairs[0][0]
            u = on_stretch(c, near, lo, hi)
            along = c.length(min(a, u), max(a, u))
            if best is None or dist < best[0] - _TOL:
                best = (dist, (acc + along) / self.length)
            acc += length
        return best[1]

    def wire(self):
        edges = []
        for c, a, b in self.pieces:
            e = Part.Edge(c, min(a, b), max(a, b))
            edges.append(e.reversed() if b < a else e)
        return Part.Wire(edges)

    def centroid(self, n=_ALIGN_SAMPLES):
        pts = self.loop_samples(n)
        c = App.Vector()
        for p in pts:
            c += p
        return c * (1.0 / len(pts))

    def winding(self, n=_ALIGN_SAMPLES):
        """Normal of a closed section, oriented by its direction."""
        pts = self.loop_samples(n)
        c = self.centroid(n)
        w = App.Vector()
        for p, q in zip(pts, pts[1:] + pts[:1]):
            w += (p - c).cross(q - c)
        return w

    # -- exact geometry ------------------------------------------------

    def bspline(self, bounds):
        """One B-spline curve through the pieces, piece k mapped onto
        parameters [bounds[k], bounds[k + 1]] (joints stay sharp)."""
        parts = []
        for (c, a, b), lo, hi in zip(self.pieces, bounds, bounds[1:]):
            parts.append(_piece_bspline(c, a, b, lo, hi))
        return _concat(parts)


def _period(curve):
    try:
        return curve.period() if curve.isPeriodic() else None
    except Exception:  # noqa: BLE001
        return None


def _clamped(bs, curve, u0, u1):
    mults = bs.getMultiplicities()
    return (not bs.isPeriodic() and mults[0] == mults[-1] == bs.Degree + 1
            and (bs.value(bs.FirstParameter) - curve.value(u0)).Length
            < 1e-6
            and (bs.value(bs.LastParameter) - curve.value(u1)).Length
            < 1e-6)


def _piece_bspline(curve, a, b, lo, hi):
    """Clamped B-spline of curve between parameters a and b, walked
    from a to b, reparametrized onto [lo, hi]."""
    u0, u1 = min(a, b), max(a, b)
    if isinstance(curve, Part.BSplineCurve):
        bs = curve.copy()
        bs.segment(u0, u1)  # periodic curves: may cross the origin
    else:
        try:
            bs = curve.toBSpline(u0, u1)
        except Exception:  # noqa: BLE001 — no direct conversion
            bs = None
        if bs is None or not _clamped(bs, curve, u0, u1):
            whole = curve.toBSpline()
            whole.segment(u0, u1)
            bs = whole
    if not _clamped(bs, curve, u0, u1):
        raise GenSurfError(
            "section-conversion",
            "a section curve could not be converted exactly",
            ["Sections"])
    if b < a:
        bs.reverse()
    bs.scaleKnotsToBounds(lo, hi)
    return bs


def _concat(parts):
    degree = max(p.Degree for p in parts)
    poles, weights, knots, mults = [], [], [], []
    for p in parts:
        if p.Degree < degree:
            p.increaseDegree(degree)
        pp, ww = p.getPoles(), p.getWeights()
        kk, mm = p.getKnots(), p.getMultiplicities()
        if not poles:
            poles, weights, knots, mults = pp, ww, kk, mm
            continue
        scale = weights[-1] / ww[0]  # same weight at the shared pole
        poles += pp[1:]
        weights += [w * scale for w in ww[1:]]
        mults[-1] = degree  # sharp joint
        knots += kk[1:]
        mults += mm[1:]
    bs = Part.BSplineCurve()
    bs.buildFromPolesMultsKnots(poles, mults, knots, False, degree,
                                weights)
    return bs


# -- alignment ---------------------------------------------------------


class _Around:
    """The points of a section by their share of its length, from a table:
    aligning a smooth closed section asks for thousands of them, and the
    kernel measures the curve again for each."""

    _CELLS = 256

    def __init__(self, sec):
        nodes, shares = np.polynomial.legendre.leggauss(6)
        places, ways, steps = [], [], [0.0]
        for c, a, b in sec.pieces:
            low, high = min(a, b), max(a, b)
            marks = [low, *(k for k in getattr(c, "getKnots", list)()
                            if low + 1e-9 < k < high - 1e-9), high]
            each = max(4, math.ceil(self._CELLS / (len(marks) - 1)))
            ats = np.concatenate([np.linspace(u, v, each, endpoint=False)
                                  for u, v in zip(marks, marks[1:])]
                                 + [[high]])
            sign = 1.0
            if b < a:
                ats, sign = ats[::-1], -1.0
            for u, v in zip(ats, ats[1:]):
                middle, half = (u + v) / 2.0, (v - u) / 2.0
                steps.append(abs(half) * sum(
                    w * c.getD1(middle + half * x)[1].Length
                    for x, w in zip(nodes, shares)))
            both = [c.getD1(u) for u in ats]
            skip = bool(places)   # it starts where the one before ends
            places += [tuple(p) for p, _way in both][skip:]
            ways += [tuple(way * (sign / max(way.Length, 1e-300)))
                     for _p, way in both][skip:]
        self._at = np.cumsum(steps)
        self._places, self._ways = np.array(places), np.array(ways)

    def __call__(self, shares):
        at = np.asarray(shares) * self._at[-1]
        k = np.clip(np.searchsorted(self._at, at, "right") - 1, 0,
                    len(self._at) - 2)
        long = (self._at[k + 1] - self._at[k])
        t = ((at - self._at[k]) / np.maximum(long, 1e-300))[:, None]
        long = long[:, None]
        back = 1.0 - t
        return (self._places[k] * (1.0 + 2.0 * t) * back ** 2
                + self._places[k + 1] * (3.0 - 2.0 * t) * t ** 2
                + self._ways[k] * long * t * back ** 2
                - self._ways[k + 1] * long * back * t ** 2)


def _cost(ref_pts, ref_c, cand_pts, cand_c):
    total = 0.0
    for p, q in zip(ref_pts, cand_pts):
        d = (q - cand_c) - (p - ref_c)
        total += d.x * d.x + d.y * d.y + d.z * d.z
    return total


def _align(prev, sec, seam_frac):
    """sec with the seam and direction that best match prev."""
    n = _ALIGN_SAMPLES
    ref = prev.loop_samples(n)
    ref_c = prev.centroid(n)
    sec_c = sec.centroid(n)

    def score(cand):
        return _cost(ref, ref_c, cand.loop_samples(n), sec_c)

    # closed sections turn the same way round (the distance criterion
    # alone can prefer a mirror image when the seams are far apart)
    flip = None
    if sec.closed and prev.closed:
        wp, ws = prev.winding(), sec.winding()
        if abs(wp.dot(ws)) > 0.1 * wp.Length * ws.Length:
            flip = wp.dot(ws) < 0

    def oriented(cand):
        if flip is None:
            return (cand, cand.reversed())
        return (cand.reversed(),) if flip else (cand,)

    if not sec.closed or seam_frac is not None:
        base = sec.rotated(seam_frac) if seam_frac is not None else sec
        return min(oriented(base), key=score)
    if len(sec.pieces) > 1:  # corners: the seam is a vertex
        cands = [sec] + [sec.rotated(f) for f in sec.breaks()]
        return min((c for s in cands for c in oriented(s)), key=score)

    # smooth closed curve: coarse loop of seam positions, then refine
    m = _LOOP_SAMPLES
    loop = [sec.point_at(i / m) for i in range(m)]
    step = m // n
    best = None
    signs = (1, -1) if flip is None else ((-1,) if flip else (1,))
    for sign in signs:
        for j in range(m):
            pts = [loop[(j + sign * k * step) % m] for k in range(n)]
            cost = _cost(ref, ref_c, pts, sec_c)
            if best is None or cost < best[0]:
                best = (cost, j, sign)
    _cost0, j, sign = best

    def at(shift):
        cand = sec.rotated(shift)
        return cand.reversed() if sign < 0 else cand

    around = _Around(sec)
    steps = sign * np.arange(n) / n
    wanted = np.array([tuple(p - ref_c + sec_c) for p in ref])

    def off(shift):
        return float(((around((shift + steps) % 1.0) - wanted) ** 2).sum())

    lo, hi = (j - 1) / m, (j + 1) / m
    golden = (math.sqrt(5) - 1) / 2
    for _ in range(30):
        x1 = hi - golden * (hi - lo)
        x2 = lo + golden * (hi - lo)
        if off(x1) <= off(x2):
            hi = x2
        else:
            lo = x1
    return at((lo + hi) / 2)


def prepare(wires, seams, reverse_rows, auto):
    """Sections with their seams and directions.

    seams: {row: point} picked seam points; reverse_rows: per-row 0/1;
    auto: align seams and directions automatically (otherwise every
    section starts where it is drawn and runs as drawn)."""
    out = []
    reference = None  # previous section before its row reversal
    for i, wire in enumerate(wires):
        sec = Section.from_wire(wire)
        seam = seams.get(i)
        seam_frac = sec.nearest_fraction(seam) \
            if (seam is not None and sec.closed) else None
        if reference is None or not auto:
            if seam_frac is not None:
                sec = sec.rotated(seam_frac)
        else:
            sec = _align(reference, sec, seam_frac)
        reference = sec
        if i < len(reverse_rows) and reverse_rows[i]:
            sec = sec.reversed()
        out.append(sec)
    return out


# -- checks ------------------------------------------------------------


def _project(v, axis):
    return v - axis * v.dot(axis)


def check(sections, twist_limit):
    """Non-fatal issues: consecutive sections that run in opposite
    directions, or turn by more than twist_limit degrees."""
    issues = []
    for i, (a, b) in enumerate(zip(sections, sections[1:])):
        ca, cb = a.centroid(), b.centroid()
        axis = cb - ca
        if axis.Length < _TOL:
            axis = a.winding() if a.closed else App.Vector(0, 0, 1)
        if axis.Length < _TOL:
            continue
        axis.normalize()
        rows = Words("sections {} and {}", i + 1, i + 2)
        if a.closed and b.closed:
            opposite = a.winding().dot(b.winding()) < 0
            va, vb = a.start() - ca, b.start() - cb
        else:
            va, vb = a.end() - a.start(), b.end() - b.start()
            opposite = _project(va, axis).dot(_project(vb, axis)) < 0
        if opposite:
            issues.append(GenSurfError(
                "sections-opposite",
                Words(
                    "{} run in opposite directions, so the surface folds "
                    "through itself; reverse one of them",
                    rows),
                ["SectionDirections"], severity=WARNING))
            continue
        pa, pb = _project(va, axis), _project(vb, axis)
        if twist_limit <= 0 or pa.Length < _TOL or pb.Length < _TOL:
            continue
        angle = math.degrees(pa.getAngle(pb))
        if angle > twist_limit + 1e-6:
            hint = "check their seam points" if a.closed \
                else "check how the sections are placed"
            issues.append(GenSurfError(
                "sections-twist",
                Words(
                    "the surface turns by {:.0f}° between {}; {}",
                    angle, rows, hint),
                ["SeamPoints"] if a.closed else ["Sections"],
                severity=WARNING))
    return issues


# -- exact skin --------------------------------------------------------


def _merge(values):
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > 1e-9:
            out.append(v)
    return out


def _surface_faces(sections):
    """Faces of the B-spline surface through sections, one per column."""
    counts = {len(s.pieces) for s in sections}
    if len(counts) == 1:
        m = counts.pop()
        bounds = list(range(m + 1))
        curves = [s.bspline(bounds) for s in sections]
        cuts, span = list(range(1, m)), float(m)
    else:
        curves, cuts = [], []
        for s in sections:
            fr = s.breaks()
            cuts += fr
            curves.append(s.bspline([0.0] + fr + [1.0]))
        cuts, span = _merge(cuts), 1.0
    surf = Part.BSplineSurface()
    surf.buildFromNSections(curves, False)
    u0, u1, v0, v1 = surf.bounds()
    us = [u0] + [u0 + (u1 - u0) * c / span for c in cuts] + [u1]
    faces = []
    for ua, ub in zip(us, us[1:]):
        if ub - ua < 1e-9:
            continue
        piece = surf.copy()
        piece.segment(ua, ub, v0, v1)
        faces.append(piece.toShape())
    return faces


def skin(sections, ruled=False):
    """Shell through the prepared sections, exactly as they are."""
    if len({s.closed for s in sections}) > 1:
        raise GenSurfError(
            "sections-mixed",
            "some sections are closed and others open; a loft needs "
            "all closed or all open sections", ["Sections"])
    if ruled:
        faces = []
        for a, b in zip(sections, sections[1:]):
            faces += _surface_faces([a, b])
    else:
        faces = _surface_faces(sections)
    if len(faces) == 1:
        return Part.Shell(faces)
    comp = Part.Compound(faces)
    comp.sewShape()
    shells = comp.Shells
    return shells[0] if len(shells) == 1 else comp


# -- matching (Loft algorithm version 3) -----------------------------------

BY_LENGTH, BY_PARAMETER = "By length", "By parameter"
AT_VERTICES, AT_TANGENT, AT_CURVATURE = (
    "At vertices", "At tangent breaks", "At tangent & curvature breaks")
MATCHING = (BY_LENGTH, BY_PARAMETER, AT_VERTICES, AT_TANGENT, AT_CURVATURE)
_BREAK_WORDS = {AT_VERTICES: "vertices", AT_TANGENT: "tangent breaks",
                AT_CURVATURE: "tangent or curvature breaks"}
_ANGLE_TOL = math.radians(0.5)  # a tangent turning less is smooth
_CURVATURE_TOL = 0.01           # relative curvature jump that counts


class Matched:
    """Sections with the common parameter t of each piece joint.

    bounds[i] holds len(pieces) + 1 increasing values from 0 to 1 for
    section i; cuts are the t values where the surface is cut into
    faces; within: "length" or "parameter", how points spread inside one
    piece when sampling; common: the cuts lie on joints of every
    section (break modes), not on one section's joints only."""

    def __init__(self, sections, bounds, cuts, within, common=False):
        self.sections = sections
        self.bounds = bounds
        self.cuts = cuts
        self.within = within
        self.common = common


def _walk_d1(curve, u, sign):
    return curve.getD1(u)[1] * sign


def _curvature_vector(curve, u):
    _p, d1, d2 = curve.getD2(u)
    speed = d1.Length
    if speed < 1e-12:
        return App.Vector()
    return d1.cross(d2).cross(d1) * (1.0 / speed ** 4)


def _turns(t1, t2):
    if t1.Length < 1e-12 or t2.Length < 1e-12:
        return False
    return t1.getAngle(t2) > _ANGLE_TOL


def _curvature_jumps(k1, k2):
    scale = max(k1.Length, k2.Length)
    return (k1 - k2).Length > 1e-9 + _CURVATURE_TOL * scale


def _is_break(mode, left, right):
    """Break between the end of piece `left` and the start of `right`,
    each (curve, a, b)."""
    if mode == AT_VERTICES:
        return True
    lc, la, lb = left
    rc, ra, rb = right
    ls = 1.0 if lb >= la else -1.0
    rs = 1.0 if rb >= ra else -1.0
    if _turns(_walk_d1(lc, lb, ls), _walk_d1(rc, ra, rs)):
        return True
    if mode == AT_CURVATURE:
        return _curvature_jumps(_curvature_vector(lc, lb),
                                _curvature_vector(rc, ra))
    return False


def _inner_breaks(mode, piece):
    """Curve parameters inside a B-spline piece where it breaks (knots
    of full multiplicity: the tangent may turn; one less: the curvature
    may jump)."""
    curve, a, b = piece
    if mode == AT_VERTICES or not isinstance(curve, Part.BSplineCurve):
        return []
    lo, hi = min(a, b), max(a, b)
    eps = 1e-7 * max(hi - lo, 1e-9)
    need = curve.Degree if mode == AT_TANGENT else curve.Degree - 1
    out = []
    for u, mult in zip(curve.getKnots(), curve.getMultiplicities()):
        if mult < max(need, 1) or not lo + 2 * eps < u < hi - 2 * eps:
            continue
        before, after = u - eps, u + eps
        if _turns(curve.getD1(before)[1], curve.getD1(after)[1]) or (
                mode == AT_CURVATURE and _curvature_jumps(
                    _curvature_vector(curve, before),
                    _curvature_vector(curve, after))):
            out.append(u)
    return sorted(out, reverse=b < a)  # in walking order


def split_at_breaks(sec, mode):
    """sec with its pieces cut at inner breaks, and the indices of the
    piece joints (1 .. len - 1) that are breaks."""
    pieces = []
    joints = []
    for piece in sec.pieces:
        if pieces and _is_break(mode, pieces[-1], piece):
            joints.append(len(pieces))
        curve, a, b = piece
        start = a
        for u in _inner_breaks(mode, piece):
            pieces.append((curve, start, u))
            joints.append(len(pieces))
            start = u
        pieces.append((curve, start, b))
    split = Section(pieces, sec.closed, sec.wire_edges)
    if len(split.pieces) != len(pieces):  # a zero-length piece dropped
        return split_at_breaks(split, mode)
    return split, joints


def _fractions(values):
    total = sum(values) or 1.0
    out, acc = [0.0], 0.0
    for v in values:
        acc += v
        out.append(acc / total)
    out[-1] = 1.0
    return out


def _pair_close_joints(bounds, close):
    """Joints of different sections that are nearly at the same t get the
    same one, in place: there would be a face too narrow to see between
    them."""
    groups = []     # [[(t, section, joint)]]
    for joint in sorted((t, i, k) for i, row in enumerate(bounds)
                        for k, t in enumerate(row[:-1]) if k):
        group = groups[-1] if groups else []
        if group and joint[0] - group[0][0] < close and \
                all(joint[1] != other[1] for other in group):
            group.append(joint)
        else:
            groups.append([joint])
    for group in groups:
        if group[-1][0] - group[0][0] > 1e-9:
            middle = sum(t for t, _i, _k in group) / len(group)
            for _t, i, k in group:
                bounds[i][k] = middle


def _lerp_map(xs, ys, x):
    """Piecewise-linear map through the increasing points (xs, ys)."""
    for k in range(len(xs) - 1):
        if x <= xs[k + 1] or k == len(xs) - 2:
            span = xs[k + 1] - xs[k]
            f = (x - xs[k]) / span if span > 1e-15 else 0.0
            return ys[k] + (ys[k + 1] - ys[k]) * f
    return ys[-1]


def _mismatch_error(mode, counts, sections):
    rows = joined(", ", (Words("section {} has {}", i + 1, m) for i, m in
                     enumerate(counts)))
    hint = ""
    for i, sec in enumerate(sections):
        if sec.closed and counts[i] == max(counts) and \
                counts.count(max(counts)) < len(counts) and \
                max(counts) - min(counts) == 1:
            hint = (Words(
                " Section {}'s seam point may lie between two breaks: place "
                "it on one.",
                i + 1))
            break
    return GenSurfError(
        "matching-count",
        Words(
            "{} pairs the sections segment by segment between their {}, so "
            "every section needs the same number of segments ({}).{} Choose "
            "another Matching, or add or remove vertices.",
            mode, _BREAK_WORDS[mode], rows, hint),
        ["Sections", "Matching"])


def match(sections, mode):
    """The Matched set of the prepared sections for a Matching mode."""
    if mode not in MATCHING:
        mode = BY_LENGTH
    if mode in (BY_LENGTH, BY_PARAMETER):
        if mode == BY_LENGTH:
            bounds = [_fractions(s.lengths) for s in sections]
        else:
            bounds = [_fractions([abs(b - a) for _c, a, b in s.pieces])
                      for s in sections]
        _pair_close_joints(bounds, _SLIVER / max(s.length for s in sections))
        cuts = _merge([t for b in bounds for t in b[1:-1]])
        within = "length" if mode == BY_LENGTH else "parameter"
        return Matched(list(sections), bounds, cuts, within)

    split = [split_at_breaks(s, mode) for s in sections]
    counts = [len(joints) + 1 for _s, joints in split]
    if len(set(counts)) > 1:
        raise _mismatch_error(mode, counts, [s for s, _j in split])
    segments = counts[0]
    # each section's segments: lists of piece indices
    groups = []
    for sec, joints in split:
        edges = [0] + joints + [len(sec.pieces)]
        groups.append([list(range(edges[j], edges[j + 1]))
                       for j in range(segments)])
    # length fraction of every piece joint
    length_fr = [_fractions(sec.lengths) for sec, _j in split]

    # common t of every break: the mean length fraction
    breaks_t = [0.0]
    for j in range(1, segments):
        breaks_t.append(sum(length_fr[i][groups[i][j][0]]
                            for i in range(len(split))) / len(split))
    breaks_t.append(1.0)

    bounds = [[0.0] * (len(sec.pieces) + 1) for sec, _j in split]
    cuts = list(breaks_t[1:-1])
    for j in range(segments):
        t0, t1 = breaks_t[j], breaks_t[j + 1]
        sizes = {len(g[j]) for g in groups}
        aligned = len(sizes) == 1
        if aligned:
            # same number of pieces in this segment everywhere: pair
            # the joints too, at their mean position
            n = sizes.pop()
            inner = []
            for q in range(1, n):
                within_seg = []
                for i in range(len(split)):
                    s0 = length_fr[i][groups[i][j][0]]
                    s1 = length_fr[i][groups[i][j][-1] + 1]
                    sq = length_fr[i][groups[i][j][q]]
                    within_seg.append((sq - s0) / (s1 - s0)
                                      if s1 - s0 > 1e-15 else 0.0)
                inner.append(t0 + (t1 - t0) * sum(within_seg)
                             / len(within_seg))
            cuts += inner
        for i in range(len(split)):
            first = groups[i][j][0]
            last = groups[i][j][-1] + 1
            s0, s1 = length_fr[i][first], length_fr[i][last]
            bounds[i][first] = t0
            bounds[i][last] = t1
            for q, k in enumerate(range(first + 1, last), start=1):
                if aligned:
                    bounds[i][k] = inner[q - 1]
                else:
                    bounds[i][k] = _lerp_map([s0, s1], [t0, t1],
                                             length_fr[i][k])
    return Matched([s for s, _j in split], bounds, _merge(cuts), "length",
                   common=True)


def sample_matched(matched, i, n):
    """n points of section i at t = 0 .. 1, paired across sections."""
    sec, bounds = matched.sections[i], matched.bounds[i]
    n = max(n, 2)
    out = []
    for step in range(n):
        t = step / (n - 1)
        k = len(sec.pieces) - 1
        for q in range(len(sec.pieces)):
            if t <= bounds[q + 1] + 1e-12:
                k = q
                break
        span = bounds[k + 1] - bounds[k]
        local = (t - bounds[k]) / span if span > 1e-15 else 0.0
        local = min(max(local, 0.0), 1.0)
        c, a, b = sec.pieces[k]
        if matched.within == "parameter":
            out.append(c.value(a + (b - a) * local))
        elif local >= 1.0:  # the end itself, see Section.locate
            out.append(c.value(b))
        else:
            out.append(c.value(at_length(c, a, math.copysign(
                local * sec.lengths[k], b - a))))
    return out


def enough_samples(matched, n, tol, most):
    """How many sample points per section, n or more, let a smooth curve
    through them follow every section within tol. Sections with corners
    keep n: a smooth curve rounds a corner however many points it has."""
    def error(count):
        worst = 0.0
        for i in range(len(matched.sections)):
            pts = sample_matched(matched, i, 2 * count - 1)
            curve = Part.BSplineCurve()
            curve.interpolate(pts[::2])
            edge = curve.toShape()
            worst = max([worst] + [edge.distToShape(Part.Vertex(p))[0]
                                   for p in pts[1::2]])
        return worst

    if any(split_at_breaks(sec, AT_TANGENT)[1]
           for sec in matched.sections):
        return n
    while n < most and error(n) > tol:
        n = min(2 * n - 1, most)
    return n


def _matched_faces(curves, cuts):
    surf = Part.BSplineSurface()
    surf.buildFromNSections(curves, False)
    u0, u1, v0, v1 = surf.bounds()
    us = [u0] + [u0 + (u1 - u0) * c for c in cuts] + [u1]
    faces = []
    for ua, ub in zip(us, us[1:]):
        if ub - ua < 1e-9:
            continue
        piece = surf.copy()
        piece.segment(ua, ub, v0, v1)
        faces.append(piece.toShape())
    return faces


def skin_matched(matched, ruled=False):
    """Shell through the sections, exactly, with the given matching."""
    sections = matched.sections
    if len({s.closed for s in sections}) > 1:
        raise GenSurfError(
            "sections-mixed",
            "some sections are closed and others open; a loft needs "
            "all closed or all open sections", ["Sections"])
    curves = [s.bspline(b) for s, b in zip(sections, matched.bounds)]
    if ruled:
        faces = []
        for i in range(len(curves) - 1):
            if matched.common:  # the same cuts on every section
                cuts = matched.cuts
            else:               # each pair cut at its own joints
                cuts = _merge([t for b in matched.bounds[i:i + 2]
                               for t in b[1:-1]])
            faces += _matched_faces(curves[i:i + 2], cuts)
    else:
        faces = _matched_faces(curves, matched.cuts)
    if len(faces) == 1:
        return Part.Shell(faces)
    comp = Part.Compound(faces)
    comp.sewShape()
    shells = comp.Shells
    return shells[0] if len(shells) == 1 else comp
