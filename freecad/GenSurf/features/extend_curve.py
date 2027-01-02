"""The curve half of Extend: one or both ends of curves run on.

Natural follows the curve's own mathematics (see ``continuation``), and
first gives back what was cut off it, if anything. Tangent adds a straight
line, Curvature an arc with the curve's curvature at the end. Where these
are the same thing (the tangent of a line, the curvature of a circle) the
curve itself is made longer, so that the result stays one curve.
"""

import math

import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .continuation import bend, grown_curve, parameter_after

_TOUCH = 1e-6
_SAME = 1e-7


def wires_of(shape):
    sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
    return [Part.Wire(group) for group in sorter(shape.Edges)]


class End:
    """One end of a wire: the edge there, and which way is out."""

    def __init__(self, edge, point):
        self.edge = edge
        first, last = edge.ParameterRange
        self.at_last = (edge.valueAt(last) - point).Length < _TOUCH
        self.parameter = last if self.at_last else first
        self.other = first if self.at_last else last
        self.way = 1.0 if self.at_last else -1.0
        self.curve = edge.Curve
        self.point = edge.valueAt(self.parameter)
        d1, d2 = self.derivatives(self.parameter)
        if d1.Length < 1e-9:
            raise GenSurfError(
                "end-not-smooth", "the curve has no direction at this end",
                ("Boundary",))
        self.out = d1 * (self.way / d1.Length)
        self.bend = bend(d1, d2)
        if self.bend > 1e-9:
            self.toward = d2 - self.out * d2.dot(self.out)
            self.toward.normalize()

    def derivatives(self, t):
        return self.curve.getDN(t, 1), self.curve.getDN(t, 2)

    def speed(self, t):
        return self.curve.getDN(t, 1).Length

    def after(self, length):
        return parameter_after(self.speed, self.parameter, length, self.way)

    # -- the three ways on ------------------------------------------------

    def beyond(self, mode, s):
        """The point after a length s, for Tangent and Curvature."""
        if mode == "Tangent" or self.bend < 1e-9 or \
                self.bend * s < 1e-9:
            return self.point + self.out * s
        angle = self.bend * s
        return self.point + self.out * (math.sin(angle) / self.bend) \
            + self.toward * ((1.0 - math.cos(angle)) / self.bend)

    def ahead(self, mode, s):
        if mode != "Natural":
            return self.beyond(mode, s)
        return self.curve.value(self.after(s)) if s else self.point

    def runs_as(self, mode, length):
        """Is the exact continuation the same as Tangent or Curvature?"""
        try:
            return all((self.curve.value(self.after(length * f))
                        - self.beyond(mode, length * f)).Length < _SAME
                       for f in (0.3, 0.7, 1.0))
        except (GenSurfError, *KERNEL_ERRORS):
            return False

    def longer(self, length, reach):
        """(the edge made longer, the added part alone)."""
        natural = reach.mode == "Natural" or self.runs_as(reach.mode, length)
        if not natural:
            return None, self._added(reach.mode, length)
        new = self.after(length)
        if self.curve.isPeriodic():
            period = self.curve.period()
            if abs(new - self.other) >= period - 1e-9:
                raise GenSurfError(
                    "closes", Words(
                        "the curve closes on itself before it gets that far: "
                        "it can be extended by less than {:.6g} mm",
                        self._room(period)), ("Length",))
        reach.judge(self.derivatives, self.parameter, new)
        lo, hi = sorted((self.other, new))
        curve = grown_curve(self.curve, lo, hi)
        return curve.toShape(lo, hi), _part(
            curve, *sorted((self.parameter, new)))

    def _room(self, period):
        full = self.curve.length(self.parameter, self.parameter + period)
        return full - self.edge.Length

    def _added(self, mode, length):
        tip = self.beyond(mode, length)
        if mode == "Tangent" or self.bend * length < 1e-7:
            return Part.makeLine(self.point, tip)
        if self.bend * length >= 2.0 * math.pi - 1e-6:
            raise GenSurfError(
                "closes", Words(
                    "the arc closes on itself before it gets that far: it "
                    "can be extended by less than {:.6g} mm",
                    2.0 * math.pi / self.bend), ("Length",))
        return Part.Arc(self.point, self.beyond(mode, length / 2.0),
                        tip).toShape()

    def up_to(self, reach):
        """The same as longer(), stopped at the target."""
        def build(length):
            _edge, added = self.longer(length, reach)
            lo, hi = added.ParameterRange
            far = max((added.valueAt(lo), added.valueAt(hi)),
                      key=lambda p: (p - self.point).Length)
            return added, [far], added
        piece, _length = reach.until_target(
            [lambda s: self.ahead(reach.mode, s)], build)
        return self.longer(piece.Length, reach)


def _part(curve, first, last):
    """An edge with no more curve than it shows."""
    if isinstance(curve, Part.BSplineCurve):
        curve = curve.copy()
        curve.segment(first, last)
        return curve.toShape()
    return curve.toShape(first, last)


def shorter(wire, point, amount):
    """The wire without a length at one end."""
    edges = list(wire.OrderedEdges)
    if (wire.OrderedVertexes[0].Point - point).Length < _TOUCH:
        edges.reverse()
    if amount >= wire.Length - 1e-9:
        raise GenSurfError(
            "nothing-left", "the curve is shorter than the length to take "
            "off", ("Length",))
    while amount >= edges[-1].Length - 1e-9:
        gone = edges.pop()
        amount -= gone.Length
        shared = [v.Point for v in edges[-1].Vertexes
                  if any((v.Point - w.Point).Length < _TOUCH
                         for w in gone.Vertexes)]
        point = shared[0]
    last = edges[-1]
    if amount > 1e-9:
        first, end = last.ParameterRange
        if (last.valueAt(end) - point).Length < _TOUCH:
            end = last.getParameterByLength(last.Length - amount)
        else:
            first = last.getParameterByLength(amount)
        edges[-1] = last.Curve.toShape(first, end)
    return _wire(edges)


def _wire(edges):
    sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
    return Part.Wire(sorter(edges)[0])


def extend_curves(shape, points, reach, separate=False):
    """(the whole element extended at the given end points, the added
    parts)."""
    wires = wires_of(shape)
    added = []
    for point in points:
        index = _at(wires, point)
        wire = wires[index]
        if reach.length is not None and reach.length < 0.0:
            wires[index] = shorter(wire, point, -reach.length)
            continue
        touching = [e for e in wire.Edges
                    if any((v.Point - point).Length < _TOUCH
                           for v in e.Vertexes)]
        end = End(touching[0], point)
        if reach.length is None:
            def ahead(end=end):
                both = end.up_to(reach)
                return both, both[1].Length
            both, rest = reach.nearest(wire, [point], ahead, separate)
            if both is None:
                wires[index] = _wire([e for p in rest for e in p.Edges])
                continue
            edge, extra = both
        else:
            edge, extra = end.longer(reach.length, reach)
        added.append(extra)
        rest = [e for e in wire.Edges if not e.isSame(touching[0])]
        wires[index] = _wire(rest + [edge]) if edge is not None \
            else _wire(list(wire.Edges) + [extra])
    return wires, added


def _at(wires, point):
    """Which wire ends at the point."""
    for i, wire in enumerate(wires):
        if wire.isClosed():
            continue
        ends = wire.OrderedVertexes
        if min((ends[0].Point - point).Length,
               (ends[-1].Point - point).Length) < _TOUCH:
            return i
    raise GenSurfError(
        "not-an-end", "the picked point is not an end of the curve, or the "
        "curve is closed and has no end", ("Boundary",))


def joined(shapes):
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def extension(shape, points, reach, separate):
    wires, added = extend_curves(shape, points, reach, separate)
    if separate:
        return joined([Part.Wire([e]) for e in added])
    return joined(wires)
