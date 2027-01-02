"""Smooth Curve: takes the breaks out of a curve, within a largest deviation.

A break is a small gap, a slight angle or a jump of the curvature. There are
two ways to get rid of them:

  * Around breaks (curve_mending.py): only a short stretch on both sides of
    a break is replaced; everything else stays exactly what it was, lines
    lines and arcs arcs.
  * Whole curve (curve_fairing.py): one smooth curve from corner to corner,
    for curves of very many pieces, or uneven ones.

Breaks above the thresholds are meant, and stay: a corner of 90 degrees is a
corner. Points and pieces can be kept as they are, and the result can stay
on a surface. The largest deviation is measured from both curves, and every
joint of the result is measured again before anything is claimed.
"""

import math

import numpy as np

import Part

from .base import (CONTINUITY, KERNEL_ERRORS, WARNING, GenSurfError,
                   GSFeature, make_feature, plane_from_link, resolve_linksub,
                   resolve_linksublist)
from .curve_chain import ANGLE, GAP, JUMP, Chain, chains, rounded_up, vector
from .curve_fairing import TooClose, enough, fair
from .curve_laying import Ground
from .curve_mending import Limits, mend
from .parallel import wires as made_wires
from .registry import register
from .skin import array

AROUND, WHOLE = "Around breaks", "Whole curve"
_OFF = 1e-4         # mm: what still lies on the support
_THERE = 1e-3       # mm: what is picked on the curve
_MANY = 3           # breaks named in a message
_LOTS = 12          # angles: more look like a curve made of short lines


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _break_text(breach):
    if breach.kind == GAP:
        return f"a gap of {breach.gap:.3g} mm"
    if breach.kind == ANGLE:
        return f"an angle of {breach.angle:.3g}°"
    return f"a curvature jump of {100.0 * breach.jump:.3g} %"


def _mark_text(breach):
    """The same for the 3D view."""
    return f"gap {breach.gap:.3g} mm" if breach.kind == GAP else \
        f"{breach.angle:.3g}°" if breach.kind == ANGLE else \
        f"curvature jump {100.0 * breach.jump:.3g} %"


def _kept_at(piece, shape, gap):
    """The stretches of a piece that a picked point or edge lies on, as
    lengths from its start. gap: the ends of two pieces may overlap by as
    much; to pick the one does not keep the end of the other."""
    near = min(_THERE, 1e-3 * piece.length)
    if shape.ShapeType == "Vertex":
        points = [shape.Point]
    else:
        points = [v.Point for v in shape.Vertexes]
    found = set()
    for point in points:
        for share in (0.0, 0.25, 0.5, 0.75, 1.0):
            far, t = piece.foot(point, piece.at(share * piece.length))
            if far < near:
                s = piece.before(t)
                found.add(0.0 if s < near else piece.length
                          if s > piece.length - near else s)
    if shape.ShapeType == "Vertex":
        return [(s, s) for s in found]
    spots = sorted(found | {piece.length * n / 16 for n in range(17)})
    out = []
    for low, high in zip(spots, spots[1:]):
        middle = piece.curve.value(piece.at((low + high) / 2.0))
        if high - low > near and shape.distToShape(
                Part.Vertex(middle))[0] < near:
            if out and out[-1][1] == low:
                low = out.pop()[0]
            out.append((low, high))
    return [(low, high) for low, high in out
            if high - low > min(gap, 0.5 * shape.Length)
            or (low > 0.0) == (high < piece.length)]


def _at_end(piece, low, high, near):
    """Whether a kept point is this near to an end of the piece."""
    return low == high and min(low, piece.length - low) <= near


class SmoothCurve(GSFeature):
    TYPE_ID = "GenSurf::SmoothCurve"
    CUSTOM_PANEL = "smooth"
    REQUIRED_LINKS = ("Curve",)
    INPUT_SLOTS = (
        ("Curve", "Curve: a sketch, or edges that follow each other",
         ("Edge", "Wire"), False, True),
        ("Keep", "Keep unchanged: points or edges on it (optional)",
         ("Vertex", "Edge"), True, True),
        ("Support", "Surface it stays on (optional)", ("Face", "Shell"),
         True),
    )
    ENUMS = {"Change": (AROUND, WHOLE), "Continuity": CONTINUITY,
             "StartKeeps": CONTINUITY, "EndKeeps": CONTINUITY}
    SEGMENTED = ("Change",)
    LABELS = {"LargestDeviation": "Largest deviation",
              "GapsUpTo": "Gaps up to", "AnglesUpTo": "Angles up to",
              "JumpsUpTo": "Curvature jumps up to",
              "StartKeeps": "Start keeps its", "EndKeeps": "End keeps its"}
    RESULTS = ("MeasuredDeviation",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Curve", "Smooth Curve",
         "The curve: a sketch, a wire, or edges that follow each other",
         None),
        ("App::PropertyLinkSubList", "Keep", "Smooth Curve",
         "Points and edges on the curve where it must not change", None),
        ("App::PropertyLinkSub", "Support", "Smooth Curve",
         "A surface the curve lies on, and stays on", None),
        ("App::PropertyEnumeration", "Change", "Smooth Curve",
         "Around breaks: only next to a break, everything else stays exactly "
         "as it is. Whole curve: one smooth curve from corner to corner, as "
         "smooth as the deviation allows", None),
        ("App::PropertyEnumeration", "Continuity", "Smooth Curve",
         "What the curve is to become where it breaks: closed, without an "
         "angle, or without a jump of the curvature", None),
        ("App::PropertyLength", "LargestDeviation", "Smooth Curve",
         "How far the result may be from the curve, anywhere", "0.01 mm"),
        ("App::PropertyLength", "GapsUpTo", "Smooth Curve",
         "Gaps up to this size are closed; what is further apart is taken "
         "as separate curves. To close a gap takes a deviation of half its "
         "size", "0.1 mm"),
        ("App::PropertyAngle", "AnglesUpTo", "Smooth Curve",
         "Angles up to this size are smoothed; sharper ones are corners, and "
         "stay", 5.0),
        ("App::PropertyPercent", "JumpsUpTo", "Smooth Curve",
         "Jumps of the curvature up to this share of the larger curvature "
         "are smoothed. 100 %: all, also from a line to an arc", 100),
        ("App::PropertyEnumeration", "StartKeeps", "Smooth Curve",
         "What stays at the start: only the point, or its direction or its "
         "curvature too", None),
        ("App::PropertyEnumeration", "EndKeeps", "Smooth Curve",
         "What stays at the end: only the point, or its direction or its "
         "curvature too", None),
        ("App::PropertyFloat", "MeasuredDeviation", "Smooth Curve",
         "How far the result is from the curve, at the most (mm)", 0.0),
    )

    #: what the last build found out, for the panel
    finding = ""
    marks = None        # [(place, text, "off", "gone", "left" or "failed")]
    _round = False      # closed curves only: no ends to keep

    def unused(self, obj):
        if obj.Change == WHOLE:
            out = {"Continuity", "JumpsUpTo"}
            if self._round:
                out |= {"StartKeeps", "EndKeeps"}
            return out
        out = {"StartKeeps", "EndKeeps"}
        level = CONTINUITY.index(obj.Continuity)
        if level < 2:
            out.add("JumpsUpTo")
        if level < 1:
            out.add("AnglesUpTo")
        return out

    # -- what is given ----------------------------------------------------

    def _limits(self, obj):
        deviation = obj.LargestDeviation.getValueAs("mm").Value
        if deviation < 1e-6:
            raise GenSurfError(
                "no-deviation", "without any deviation nothing can change: "
                "give a largest deviation above 0", ("LargestDeviation",))
        whole = obj.Change == WHOLE
        return Limits(2 if whole else CONTINUITY.index(obj.Continuity),
                      deviation, obj.GapsUpTo.getValueAs("mm").Value,
                      obj.AnglesUpTo.getValueAs("deg").Value,
                      1.0 if whole else obj.JumpsUpTo / 100.0)

    @staticmethod
    def _kept(obj, found, gap):
        """For each chain and piece, the stretches that must not change."""
        kept = [[[] for _piece in chain.pieces] for chain in found]
        for shape in resolve_linksublist(obj.Keep):
            there = False
            for shape in shape.Edges or [shape]:
                places = [(piece, stretches, _kept_at(piece, shape, gap))
                          for chain, lists in zip(found, kept)
                          for piece, stretches in zip(chain.pieces, lists)]
                there |= any(new for _piece, _stretches, new in places)
                if any(_at_end(piece, *pair, 0.0)
                       for piece, _stretches, new in places for pair in new):
                    # the end of one piece, not a place on one it overlaps
                    places = [(piece, stretches, [pair for pair in new if
                               pair[0] < pair[1] or _at_end(piece, *pair, 0.0)
                               or not _at_end(piece, *pair, gap)])
                              for piece, stretches, new in places]
                for _piece, stretches, new in places:
                    stretches += new
            if not there:
                raise GenSurfError(
                    "keep-not-on-curve", "something to keep unchanged does "
                    "not lie on the curve", ("Keep",))
        return kept

    @staticmethod
    def _ground(obj, found):
        """The surface to stay on, or None where that comes by itself."""
        if not obj.Support:
            return None
        planar = plane_from_link(obj.Support)
        if planar is not None:
            ground = None

            def far(point):
                return abs((vector(point) - planar[0]).dot(planar[1]))
        else:
            shape = resolve_linksub(obj.Support)
            if not shape.Faces:
                raise GenSurfError("no-surface", "the support has no "
                                   "surface", ("Support",))
            ground = Ground(shape)
            far = ground.far
        off = max(far(array(piece.curve.value(piece.at(
            piece.length * n / 8)))) for chain in found
            for piece in chain.pieces for n in range(9))
        if off > _OFF:
            raise GenSurfError(
                "curve-off-support", f"the curve is up to {off:.3g} mm away "
                "from the support: project it first, with Projection",
                ("Curve", "Support"))
        return ground

    # -- the work ---------------------------------------------------------

    def build(self, obj):
        self.finding, self.marks = "", []
        limits = self._limits(obj)
        edges = [e for shape in resolve_linksublist(obj.Curve)
                 for e in shape.Edges]
        found = chains(edges, limits.gap)
        self._round = all(chain.closed for chain in found)
        kept, ground = self._kept(obj, found, limits.gap), \
            self._ground(obj, found)
        ends = [CONTINUITY.index(obj.StartKeeps),
                CONTINUITY.index(obj.EndKeeps)]
        outcomes, needed = [], []
        for chain, pieces in zip(found, kept):
            out = None
            if obj.Change == WHOLE:
                try:
                    out = fair(chain, limits, pieces, ends, ground)
                except TooClose:
                    needed.append(enough(chain, limits, pieces, ends, ground))
            outcomes.append(out or mend(chain, limits, pieces, ground))
        if needed:
            self._tell_too_close(obj, limits, needed)
        self._tell_failed(obj, limits, outcomes, ground)
        self._verify(obj, limits, outcomes)
        self._tell(obj, limits, outcomes)
        out = [w for o in outcomes for w in self._wires(o)]
        return out[0] if len(out) == 1 else Part.makeCompound(out)

    @staticmethod
    def _wires(outcome):
        edges = [piece.edge() for piece in outcome.pieces]
        try:
            wire = Part.Wire(edges)
        except KERNEL_ERRORS:       # a gap that stayed
            return made_wires(edges)
        return [wire]

    # -- what is said about it --------------------------------------------

    def _tell_too_close(self, obj, limits, needed):
        text = f"no single smooth curve was found within " \
            f"{limits.deviation:g} mm: the breaks were smoothed one by " \
            "one instead"
        if None not in needed:
            text += f". {rounded_up(max(needed)):.4g} mm is enough for it"
        self.report(obj, GenSurfError(
            "whole-too-close", text, ("LargestDeviation",),
            severity=WARNING))

    def _tell_failed(self, obj, limits, outcomes, ground):
        failed = [f for o in outcomes for f in o.failed]
        beside = [f for f in failed if f[2] == math.inf]
        narrow = [f for f in failed if f[2] is None]
        close = [f for f in failed if f not in beside and f not in narrow]
        for place, breach, _needed in failed:
            self.marks.append((place, _mark_text(breach), "failed"))

        def named(some):
            texts = [_break_text(breach) for _p, breach, _n in some[:_MANY]]
            if len(some) > _MANY:
                texts.append(f"{len(some) - _MANY} more")
            return ", ".join(texts)
        if close:
            enough_for_all = rounded_up(max(n for _p, _b, n in close))
            self.report(obj, GenSurfError(
                "deviation-too-small", "too little room within "
                f"{limits.deviation:g} mm, so this is still there: "
                f"{named(close)}. A largest deviation of "
                f"{enough_for_all:.4g} mm is enough",
                ("LargestDeviation",), severity=WARNING))
        if beside:
            self.report(obj, GenSurfError(
                "support-not-smooth", "the surface has an edge or ends "
                f"there, so this is still there: {named(beside)}",
                ("Support",), severity=WARNING))
        if narrow:
            self.report(obj, GenSurfError(
                "no-room", "what is kept unchanged leaves no room, so this "
                f"is still there: {named(narrow)}", ("Keep",),
                severity=WARNING))

    def _verify(self, obj, limits, outcomes):
        """Measure every joint of the result again."""
        matters = (GAP, ANGLE, JUMP)[:limits.level + 1]
        worst = None
        for out in outcomes:
            told = np.array([array(p) for p, _b, _n in out.left + out.failed])
            chain = Chain(out.pieces, out.closed)
            for i, k in chain.joints():
                breach = chain.breach(i, k)
                if breach.kind not in matters:
                    continue
                piece = chain.pieces[i]
                place = piece.curve.value(piece.last)
                near = len(told) and np.linalg.norm(
                    told - array(place), axis=1).min() <= \
                    limits.deviation + 1e-6
                if not near:
                    worst = worst or breach
                    self.marks.append((place, _mark_text(breach), "failed"))
        if worst:
            self.report(obj, GenSurfError(
                "not-reached", "the result is not as smooth as asked: there "
                f"is {_break_text(worst)}", ("Continuity",),
                severity=WARNING))

    def _tell(self, obj, limits, outcomes):
        off, where = max(((o.off, o.where) for o in outcomes),
                         key=lambda f: f[0])
        obj.MeasuredDeviation = off
        removed = [(sum(o.removed[kind] for o in outcomes), word)
                   for kind, word in ((GAP, "gap"), (ANGLE, "angle"),
                                      (JUMP, "curvature jump"))]
        words = [_plural(count, word) for count, word in removed if count]
        lines = []
        if len(outcomes) > 1:
            lines.append(f"{len(outcomes)} separate curves.")
        fresh = sum(o.fresh for o in outcomes)
        if fresh:
            lines.append(f"Smooth from corner to corner: "
                         f"{_plural(fresh, 'new curve')}.")
        if words:
            lines.append(f"Taken out: {', '.join(words)}.")
        if sum(o.removed[ANGLE] for o in outcomes) > _LOTS and not fresh:
            lines.append("Each break was smoothed for itself. For one "
                         "smooth curve, choose Whole curve.")
        if not words and not fresh and not any(o.failed for o in outcomes):
            lines.append("Nothing to take out: the curve stays as it is.")
        if where is not None:
            lines.append(f"Largest deviation: {off:.3g} mm.")
            self.marks.append((where, f"furthest: {off:.3g} mm", "off"))
        tight = [o.radius for o in outcomes if o.radius]
        if tight:
            lines.append(f"Tightest new bend: radius {min(tight):.4g} mm.")
        corners = [b for o in outcomes for _p, b, _n in o.left]
        for o in outcomes:
            self.marks += [(place, _mark_text(breach), "left")
                           for place, breach, _needed in o.left]
            self.marks += [(place, "", "gone") for place in o.spots]
        angles = [b.angle for b in corners if b.angle > limits.angle]
        if angles:
            lines.append(
                f"Kept: {_plural(len(angles), 'corner')}, "
                f"{'the slightest of ' if len(angles) > 1 else ''}"
                f"{min(angles):.3g}°.")
        rest = len(corners) - len(angles)
        if rest:
            lines.append(f"Kept as asked: {_plural(rest, 'other break')}.")
        self.finding = "\n".join(lines)


def make_smooth_curve(doc, name="SmoothCurve"):
    obj = make_feature(doc, SmoothCurve, name)
    for prop in ("Continuity", "StartKeeps", "EndKeeps"):
        setattr(obj, prop, CONTINUITY[2])
    return obj


register(SmoothCurve, make_smooth_curve)
