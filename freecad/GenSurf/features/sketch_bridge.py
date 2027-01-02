"""A bridge between two curve ends inside a sketch, tangent or with the same
curvature at both ends.

The sketcher has no constraint for curvature. It does not need one: the
bridge is a Bézier curve of degree 5, and how much it is curved at an end is
a matter of its first three poles only,

    curvature = (4/5) * height / handle²

where the handle goes from the end to the second pole, along the tangent, and
the height is how far the third pole is above that tangent. A few helper
lines, with constraints that every sketch has, keep the third pole at the
height that the neighbour asks for. The bridge therefore follows while the
sketch is dragged, and in a FreeCAD without GenSurf too. Each end keeps one
freedom, the length of its handle.

* A straight neighbour: the second pole is midway between the other two.
* An arc (centre C, radius R; the end is E, the second pole H): the line from
  C through E meets the one that is square to CH at H in a point Q, and
  |EQ| = handle²/R (the altitude theorem). Q, H and the third pole lie on one
  line, with the third pole 5/4 as far from H as Q is.
* A spline inside the sketch (its second pole at the distance `own` from the end, its third one
  at the height `up`): |EQ| has to be up * (handle/own)². Two pairs of
  parallels do that; they work for a spline that is straight at its end too,
  where there is no centre. How far the third pole is from H depends on the
  knots of the neighbour.

The helpers carry a tag, so that `tidy` finds those that hold nothing any
more, after something they need was deleted.
"""

import math

import FreeCAD as App
import numpy as np
import Part
import Sketcher

from ..words import mark
from .base import KERNEL_ERRORS, GenSurfError

TANGENT, CURVATURE = 1, 2
#: degree of the bridge for each
_DEGREE = {TANGENT: 3, CURVATURE: 5}
_START, _END, _MIDDLE = 1, 2, 3     # point positions of the sketcher
_TAG = "GenSurf.Bridge"
_HIDDEN = 2     # the sketch's layer for what is not drawn
_FLAT = 1e-9


class End:
    """One end of a curve in a sketch: where it is, and where it leads."""

    def __init__(self, sketch, geo, pos):
        self.geo, self.pos = geo, pos
        self.curve = curve = geometry(sketch, geo)
        at = curve.FirstParameter if pos == _START else curve.LastParameter
        self.point = curve.value(at)
        out = App.Vector(*curve.tangent(at)[0])
        self.out = (out * (-1 if pos == _START else 1)).normalize()
        self.bend = App.Vector()    # towards the centre, as long as 1/R
        try:
            amount = curve.curvature(at)
            if amount > _FLAT:
                self.bend = (curve.centerOfCurvature(at)
                             - self.point).normalize() * amount
        except KERNEL_ERRORS:
            pass    # straight
        if isinstance(curve, Part.LineSegment):
            self.kind = "line"
        elif isinstance(curve, Part.ArcOfCircle):
            self.kind = "arc"
        elif isinstance(curve, Part.BSplineCurve) and geo >= 0:
            self.kind = "spline"
        else:
            self.kind = "other"     # its curvature cannot be followed


def geometry(sketch, geo):
    """A curve of the sketch; negative numbers are references from outside,
    as in constraints."""
    if geo >= 0:
        return sketch.Geometry[geo]
    return sketch.ExternalGeo[-geo - 1]


def has_ends(curve):
    return isinstance(curve, (
        Part.LineSegment, Part.ArcOfConic, Part.BSplineCurve)) and \
        not curve.isClosed() and not (
            hasattr(curve, "isPeriodic") and curve.isPeriodic())


def nearest_end(sketch, geo, place):
    """The end of a curve that is nearest to a place in the sketch."""
    curve = geometry(sketch, geo)
    if not has_ends(curve):
        raise GenSurfError("no-ends", mark(
            "That curve has no ends. Click a line, an arc or an open spline "
            "near the end to start from."))
    ends = [End(sketch, geo, pos) for pos in (_START, _END)]
    return min(ends, key=lambda end: end.point.distanceToPoint(place))


# -- the shape it starts with ----------------------------------------------


def _poles(ends, handles, degree, steps):
    """The poles for handles of these lengths: arrays (..., pole, 2)."""
    sides = []
    for end, handle, step in zip(ends, handles, steps):
        place, out, bend = (np.array((v.x, v.y))
                            for v in (end.point, end.out, end.bend))
        handle = np.asarray(handle, float)[..., None]
        side = [place + 0 * handle, place + handle * out]
        if degree == 5:
            side.append(place + (1 + step) * handle * out
                        + 1.25 * handle ** 2 * bend)
        sides.append(side)
    return np.stack(sides[0] + sides[1][::-1], axis=-2)


def _unfairness(poles):
    """How unevenly these Bézier curves bend, whatever their size: the change
    of curvature along the curve, squared and added up, times length³."""
    degree = poles.shape[-2] - 1
    t = np.linspace(0, 1, 41)[:, None]

    def curve(points):
        n = points.shape[-2] - 1
        basis = np.stack([math.comb(n, k) * t[:, 0] ** k
                          * (1 - t[:, 0]) ** (n - k)
                          for k in range(n + 1)], axis=-1)
        return np.einsum("sk,...kd->...sd", basis, points)
    first = degree * np.diff(poles, axis=-2)
    second = (degree - 1) * np.diff(first, axis=-2)
    d1, d2 = curve(first), curve(second)
    speed = np.maximum(np.linalg.norm(d1, axis=-1), 1e-12)
    bend = (d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]) / speed ** 3
    step = (speed[..., 1:] + speed[..., :-1]) / 2 / (len(t) - 1)
    return (np.diff(bend, axis=-1) ** 2 / step).sum(-1) * step.sum(-1) ** 3


def _most(ends, degree, steps):
    """How long the handles may be at first: where the two tangents meet in
    a corner ahead, the bridge stays inside of it."""
    one, two = ends
    chord = two.point - one.point
    cross = one.out.cross(two.out).z
    if abs(cross) < 1e-9:
        return math.inf, math.inf
    ways = (chord.cross(two.out).z / cross, chord.cross(one.out).z / cross)
    if min(ways) <= 0:
        return math.inf, math.inf
    return tuple(max(_crossing(end, other, degree, step),
                     0.08 * chord.Length) for end, other, step in
                 ((one, two, steps[0]), (two, one, steps[1])))


def _crossing(end, other, degree, step):
    """The handle with which the last pole of this end comes to lie on the
    tangent of the other end."""
    across = App.Vector(-other.out.y, other.out.x)
    far = (end.point - other.point).dot(across)
    if degree == 3:
        return abs(far / end.out.dot(across))
    found = np.roots((1.25 * end.bend.dot(across),
                      (1 + step) * end.out.dot(across), far))
    return min((root.real for root in found
                if abs(root.imag) < 1e-12 and root.real > 0),
               default=math.inf)


def fairest_handles(ends, degree, steps):
    """The lengths of the two handles that make the most even bridge."""
    chord = ends[0].point.distanceToPoint(ends[1].point)
    most = _most(ends, degree, steps)

    def lengths(logs):
        return [np.minimum(chord * np.exp(each), limit)
                for each, limit in zip(logs, most)]
    middle, span = np.log(np.array((0.25, 0.25))), math.log(5)
    for _round in range(4):
        sizes = np.linspace(-span, span, 17)
        one, two = np.meshgrid(middle[0] + sizes, middle[1] + sizes,
                               indexing="ij")
        cost = _unfairness(_poles(ends, lengths((one, two)), degree, steps))
        best = np.unravel_index(np.argmin(cost), cost.shape)
        middle = np.array((one[best], two[best]))
        span /= 5
    return [float(each) for each in lengths(middle)]


# -- the constraints that hold it --------------------------------------------


class _Helpers:
    """What is added for the ends of a bridge: lines and points, out of sight
    and tagged, and constraints. All of it goes into the sketch at once, at
    the end: every step takes time in a large sketch."""

    def __init__(self, sketch):
        self.sketch, self.tag = sketch, ""
        self.count = sketch.GeometryCount
        self.shapes, self.rules, self.shown = [], [], 0

    def _add(self, shape):
        shape.setExtension(Part.GeometryStringExtension(self.tag, _TAG))
        layer = _layer()
        if layer is not None:
            shape.setExtension(layer)
        self.shapes.append(shape)
        return self.count + len(self.shapes) - 1

    def line(self, a, b):
        return self._add(Part.LineSegment(a, b))

    def point(self, a):
        return self._add(Part.Point(a))

    def rule(self, *what):
        self.rules.append(Sketcher.Constraint(*what))

    def meet(self, geo, pos, other, at):
        self.rule("Coincident", geo, pos, other, at)

    def show(self, *what):
        """A constraint that the user sees, before the others."""
        self.rules.insert(self.shown, Sketcher.Constraint(*what))
        self.shown += 1

    def finish(self):
        if self.shapes:
            self.sketch.addGeometry(self.shapes, True)
        first = self.sketch.ConstraintCount
        self.sketch.addConstraint(self.rules)
        hidden = list(range(first + self.shown, first + len(self.rules)))
        if hidden:
            self.sketch.setVirtualSpace(hidden, True)


def _layer():
    """What puts a helper on the layer that is not drawn; None without a
    window."""
    if not App.GuiUp:
        return None
    import SketcherGui
    layer = SketcherGui.ViewProviderSketchGeometryExtension()
    layer.VisualLayerId = _HIDDEN
    return layer


def poles_of(sketch, geo):
    """The circles that stand for the poles of a spline, in their order;
    they are made if they are not there."""
    for _try in range(2):
        found = {}
        for rule in sketch.Constraints:
            if rule.Type == "InternalAlignment" and rule.Second == geo and \
                    isinstance(sketch.Geometry[rule.First], Part.Circle):
                number = rule.Content.split(
                    'InternalAlignmentIndex="')[1].split('"')[0]
                found[int(number)] = rule.First
        count = len(sketch.Geometry[geo].getPoles())
        if sorted(found) == list(range(count)):
            return [found[n] for n in range(count)]
        sketch.exposeInternalGeometry(geo)
    raise GenSurfError("no-poles", mark(
        "the poles of the spline are not in the sketch"))


def _spline_step(curve, pos):
    """(how far the third pole of the bridge is from the second, as a share
    of |QH|, and the neighbour's second and third pole), None if its
    curvature is not a matter of these."""
    poles, weights = curve.getPoles(), curve.getWeights()
    knots = [k for k, many in zip(curve.getKnots(),
                                  curve.getMultiplicities())
             for _ in range(many)]
    if pos == _END:
        poles, weights = poles[::-1], weights[::-1]
        knots = [-k for k in knots[::-1]]
    degree = curve.Degree
    if degree < 2 or len(poles) < 3 or \
            knots[degree] - knots[0] > 1e-12 * (knots[-1] - knots[0]):
        return None
    one, two = (knots[degree + k] - knots[0] for k in (1, 2))
    share = degree / (degree - 1) * two / one * weights[1] ** 2 / (
        weights[0] * weights[2])
    return 1.25 / share, poles[1], poles[2]


def _hold_line(helpers, bridge, at, second, third):
    helpers.rule("Symmetric", bridge, at, third, _MIDDLE, second, _MIDDLE)


def _hold_arc(helpers, end, second, third, handle):
    """See the top: C, E, Q and the right angle at H."""
    centre, place = end.curve.Location, end.point
    far = place - end.bend * handle ** 2
    here = place + end.out * handle
    spoke = helpers.line(centre, far)
    helpers.meet(spoke, _START, end.geo, _MIDDLE)
    helpers.rule("PointOnObject", end.geo, end.pos, spoke)
    side = helpers.line(centre, here)
    helpers.meet(side, _START, end.geo, _MIDDLE)
    helpers.meet(side, _END, second, _MIDDLE)
    across = helpers.line(far, here + (here - far) * 1.25)
    helpers.meet(across, _START, spoke, _END)
    helpers.meet(across, _END, third, _MIDDLE)
    helpers.rule("Perpendicular", side, across)
    # 5/4, by halves: of QH, of that half, and that quarter beyond Q
    half = helpers.point((far + here) / 2)
    quarter = helpers.point(far * 0.75 + here * 0.25)
    beyond = helpers.point(far * 1.25 - here * 0.25)
    helpers.rule("Symmetric", spoke, _END, second, _MIDDLE, half, _START)
    helpers.rule("Symmetric", spoke, _END, half, _START, quarter, _START)
    helpers.rule("Symmetric", quarter, _START, beyond, _START, spoke, _END)
    helpers.rule("Symmetric", beyond, _START, third, _MIDDLE,
                 second, _MIDDLE)


def _hold_spline(helpers, end, second, third, handle, step, own):
    """See the top: two pairs of parallels between the handle of the
    neighbour and the one of the bridge."""
    place, out = end.point, end.out
    own_second, own_third = own
    share, near, high = step
    square = App.Vector(-out.y, out.x)
    length = near.distanceToPoint(place)
    height = (high - place).dot(square)
    here = place + out * handle

    along = helpers.line(place, near)       # the tangent
    helpers.meet(along, _START, end.geo, end.pos)
    helpers.meet(along, _END, own_second, _MIDDLE)
    normal = helpers.line(place, place + square * length)
    helpers.meet(normal, _START, end.geo, end.pos)
    helpers.rule("Perpendicular", normal, along)
    helpers.rule("Equal", normal, along)

    def on_normal(start, geo, pos, up):
        """A line from a pole to the normal."""
        line = helpers.line(start, place + square * up)
        helpers.meet(line, _START, geo, pos)
        helpers.rule("PointOnObject", line, _END, normal)
        return line
    # the height of its third pole, on the other side: of its mirror image,
    # so that no two points fall together where the height is nothing
    level = helpers.line(place * 2 - high, place - square * height)
    helpers.rule("Symmetric", own_third, _MIDDLE, level, _START,
                 end.geo, end.pos)
    helpers.rule("PointOnObject", level, _END, normal)
    helpers.rule("Parallel", level, along)
    first = helpers.line(near, place - square * height)
    helpers.meet(first, _START, own_second, _MIDDLE)
    helpers.meet(first, _END, level, _END)
    ratio = handle / length
    once = on_normal(here, second, _MIDDLE, height * ratio)
    helpers.rule("Parallel", once, first)
    again = helpers.line(near, place + square * height * ratio)
    helpers.meet(again, _START, own_second, _MIDDLE)
    helpers.meet(again, _END, once, _END)
    far = place - square * height * ratio ** 2
    twice = on_normal(here, second, _MIDDLE, -height * ratio ** 2)
    helpers.rule("Parallel", twice, again)
    if abs(share - 1) < 1e-9:
        helpers.rule("Symmetric", twice, _END, third, _MIDDLE,
                     second, _MIDDLE)
        return
    # the share: what is across the line at H is as long as the way from H
    # to the third pole, and is seen from Q under an angle that says so
    reach = (here - far) * share
    onward = helpers.line(here, here + reach)
    helpers.meet(onward, _START, second, _MIDDLE)
    helpers.meet(onward, _END, third, _MIDDLE)
    helpers.rule("Parallel", onward, twice)
    tip = here + App.Vector(-reach.y, reach.x)
    across = helpers.line(here, tip)
    helpers.meet(across, _START, second, _MIDDLE)
    helpers.rule("Perpendicular", across, twice)
    helpers.rule("Equal", across, onward)
    sight = helpers.line(far, tip)
    helpers.meet(sight, _START, twice, _END)
    helpers.meet(sight, _END, across, _END)
    helpers.rule("Angle", twice, _END, sight, _START, math.atan(share))


def bridge(sketch, one, two, order=CURVATURE):
    """Join two ends (`End`). Returns (the number of the new curve, and the
    ends whose curvature it has now but cannot follow). Raises GenSurfError
    when the sketch cannot take it; the caller undoes what was added."""
    ends = (one, two)
    if one.point.distanceToPoint(two.point) < 1e-7:
        raise GenSurfError("ends-together", mark(
            "These two ends are in the same place: there is nothing to "
            "bridge."))
    if sketch.solve() != 0:
        raise GenSurfError("sketch-unsolved", mark(
            "Some constraints of this sketch repeat or contradict each "
            "other: the top of its panel says which. Correct that first."))
    degree = _DEGREE[order]
    poles, steps, loose = {}, [], []
    for end in ends:
        step = None
        if order == CURVATURE and end.kind == "spline":
            step = _spline_step(end.curve, end.pos)
            if step is not None:
                poles[end.geo] = poles_of(sketch, end.geo)
        if order == CURVATURE and (end.kind == "other" or
                                   end.kind == "spline" and step is None):
            loose.append(end)
        steps.append(step)
    shares = [1.0 if end.kind == "line" else 1.25 if step is None
              else step[0] for end, step in zip(ends, steps)]
    handles = fairest_handles(ends, degree, shares)
    places = [App.Vector(x, y) for x, y in _poles(
        ends, handles, degree, shares)]
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(
        places, [degree + 1] * 2, [0.0, 1.0], False, degree)
    number = 1 + max((int(tag.split(":")[0]) for tag in _tags(sketch)),
                     default=0)
    curve.setExtension(Part.GeometryStringExtension(f"{number}:curve", _TAG))
    made = sketch.addGeometry(curve)
    own = poles_of(sketch, made)
    helpers = _Helpers(sketch)
    for at, end, handle, step in zip(
            (_START, _END), ends, handles, steps):
        helpers.show("Tangent", made, at, end.geo, end.pos)
        if order != CURVATURE or end in loose:
            continue
        helpers.tag = f"{number}:{at}"
        second, third = own[1:3] if at == _START else own[-2:-4:-1]
        if end.kind == "line":
            _hold_line(helpers, made, at, second, third)
        elif end.kind == "arc":
            _hold_arc(helpers, end, second, third, handle)
        else:
            row = poles[end.geo]
            _hold_spline(helpers, end, second, third, handle, step,
                         row[1:3] if end.pos == _START else row[-2:-4:-1])
    helpers.finish()
    if sketch.solve() != 0 or sketch.RedundantConstraints:
        raise GenSurfError("sketch-refuses", mark(
            "The sketch cannot take the bridge there: the constraints that "
            "are there already leave no room for it."))
    return made, loose


# -- after the sketch was changed --------------------------------------------

#: how many constraints tie the helpers of an end to the rest of the sketch,
#: by the number of helpers: of an arc, of a spline whose third pole mirrors
#: Q, and of any other spline
_TIES = {6: 7, 7: 9, 10: 11}


def _tag(curve):
    if not curve.hasExtensionOfName(_TAG):
        return ""
    return curve.getExtensionOfName(_TAG).Value


def _tags(sketch):
    return [tag for tag in map(_tag, sketch.Geometry) if tag]


def _groups(sketch):
    """The helpers, as sets of those that hang together. (Not by their tag
    alone: a copy of a bridge has the tags of the first one.)"""
    group = {geo: {geo} for geo, curve in enumerate(sketch.Geometry)
             if _tag(curve).partition(":")[2] not in ("", "curve")}
    for rule in sketch.Constraints:
        used = [geo for geo in (rule.First, rule.Second, rule.Third)
                if geo in group]
        for geo in used[1:]:
            if group[geo] is not group[used[0]]:
                both = group[geo] | group[used[0]]
                for each in both:
                    group[each] = both
    return list({id(each): each for each in group.values()}.values())


def _drifted(sketch):
    """How many held ends have another curvature than their neighbour. It
    takes a change of the neighbour's knots or weights."""
    held = {_tag(sketch.Geometry[min(group)]) for group in _groups(sketch)}
    count = 0
    for rule in sketch.Constraints:
        if rule.Type != "Tangent" or not rule.SecondPos:
            continue
        for geo, pos, other, at in (
                (rule.First, rule.FirstPos, rule.Second, rule.SecondPos),
                (rule.Second, rule.SecondPos, rule.First, rule.FirstPos)):
            number, _, kind = _tag(geometry(sketch, geo)).partition(":")
            if kind == "curve" and f"{number}:{pos}" in held:
                one, two = End(sketch, geo, pos), End(sketch, other, at)
                count += (one.bend - two.bend).Length > 1e-6 * max(
                    one.bend.Length, two.bend.Length, 1e-3)
    return count


def tidy(sketch):
    """Take out the helpers of a bridge, or of one end of it, after something
    they need was deleted. Returns (how many were taken out, how many ends of
    bridges do not have the curvature of their neighbour any more)."""
    gone, lost = [], set()
    bridges = {tag.partition(":")[0] for tag in _tags(sketch)
               if tag.endswith(":curve")}
    for group in _groups(sketch):
        ties = sum(1 for rule in sketch.Constraints if
                   {rule.First, rule.Second, rule.Third} & group and
                   {rule.First, rule.Second, rule.Third} - group - {-2000})
        # fewer than there were at first (the sketcher does not copy all of
        # them either); what hangs together with a copy of itself is let be
        tag = _tag(sketch.Geometry[min(group)])
        needed = tag.partition(":")[0] in bridges
        if not needed or ties < _TIES.get(
                len(group), 0 if len(group) > 10 else math.inf):
            gone += group
            if needed:
                lost.add(tag)
    if gone:
        sketch.delGeometries(sorted(gone))
        sketch.solve()
    return len(gone), len(lost) + _drifted(sketch)
