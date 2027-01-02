"""A fillet, or a chamfer, on a part of its edges only.

The limits are points on the edges, and planes or surfaces that cross them.
Every other stretch between them has the fillet: up to a single one, or
between two of them. With several edges the first one decides, and the
others follow: a plane has the fillet on one side only. The fillet can also
stop at a length from both ends of each edge.
"""

import Part

from .base import (GenSurfError, WARNING, is_datum_plane, plane_from_link,
                   resolve_linksub)
from .partly import Partly
from .picks import datum

_END = 1e-7         # of the length: at the end of it


class Limit:
    """What a fillet ends at: a shape that goes right across it, or a
    place on one chain, at a share of its length."""

    def __init__(self, shape=None, chain=None, share=None):
        self.shape, self.chain, self.share = shape, chain, share

    def crossings(self, chain):
        """Where it divides a chain."""
        if self.shape is None:
            return [self.share] if chain is self.chain else []
        out = []
        for edge, _along in chain.edges:
            for vertex in edge.section(self.shape).Vertexes:
                share = chain.near(vertex.Point)[1]
                out.append(share % 1.0 if chain.closed else share)
        return out

    def side(self, place):
        """1 or -1: on which side of it a place is."""
        if self.shape is None:
            return 1
        _far_, pairs, infos = self.shape.distToShape(Part.Vertex(place))
        for (near, _place), (kind, number, at, *_rest) in zip(pairs, infos):
            if kind != "Face":      # on its border: that of a face there
                near_ = Part.Vertex(near)
                number = min(range(len(self.shape.Faces)), key=lambda k:
                             self.shape.Faces[k].distToShape(near_)[0])
                at = self.shape.Faces[number].Surface.parameter(near)
            normal = self.shape.Faces[number].normalAt(*at)
            return 1 if normal.dot(place - near) >= 0 else -1
        return 1


def square_to(chain, share, room):
    """A flat face across the edge at a share of its length."""
    edge, at = chain.parameter(share)
    place, normal = edge.valueAt(at), edge.tangentAt(at)
    plane = Part.Plane(place, normal)
    return Part.Face(Part.Wire(Part.Circle(
        place, plane.Axis, room).toShape()))


class Stretches:
    """Which parts of the chains have the fillet.

    chains: the smooth runs of edges; limits: ``Limit`` objects; ends: the
    lengths left out at the start and at the end; others: take the
    stretches that would be left out; edges: the only ones that get the
    fillet, if not all of a chain do."""

    def __init__(self, chains, limits=(), ends=(0.0, 0.0), others=False,
                 edges=None):
        self.chains, self.spans, self.at = chains, [], []
        reached = set()
        for chain in chains:
            spans = [(0.0, 1.0)] if edges is None else chain.spans(edges)
            whole = chain.closed and spans == [(0.0, 1.0)]
            at = []     # the shares of its length where a limit is
            for limit in limits:
                here = limit.crossings(chain)
                if here:
                    reached.add(limit)
                at += [x for x in here if all(
                    abs(x - y) * chain.length > 1e-5 for y in at)]
            if whole and len(at) % 2:
                raise GenSurfError(
                    "limits-closed-edge", "the edge is closed: it takes two "
                    "limits to say where the fillet starts and where it "
                    "ends", ("Limits",))
            # one at the very end of an edge says nothing
            self.at.append(sorted(at) if chain.closed else sorted(
                x for x in at if _END < x < 1.0 - _END))
            self.spans.append(self._shorter(chain, spans, ends))
        self.unused = [x for x in limits if x not in reached]
        self.limits = [x for x in limits if x in reached]
        self.starts = [self._start(chain, at)
                       for chain, at in zip(chains, self.at)]
        self.wanted = next(
            (start if len(at) % 2 else -start
             for start, at in zip(self.starts, self.at) if at), 1)
        if others:
            self.wanted = -self.wanted
        self.crossing = any(x.shape is not None for x in self.limits)

    @staticmethod
    def _shorter(chain, spans, ends):
        low, high = (length / chain.length for length in ends)
        out = [(a + low, b - high) for a, b in spans
               if b - a > low + high + _END]
        if len(out) < len(spans):
            shortest = min(b - a for a, b in spans) * chain.length
            raise GenSurfError(
                "fillet-too-short", "nothing is left of the fillet: the "
                f"edge is {shortest:.4g} mm long",
                ("ShortAtStart", "ShortAtEnd"))
        return out

    def _start(self, chain, at):
        """On which side of all limits a chain starts."""
        if not at:
            share = 0.5
        else:
            share = (at[-1] - 1.0 + at[0]) / 2 % 1.0 if chain.closed \
                else at[0] / 2
        place, out = chain.place(share), 1
        for limit in self.limits:
            out *= limit.side(place)
        return out

    @property
    def whole(self):
        """Nothing to leave out?"""
        return not any(self.at) and not self.crossing and all(
            spans == [(0.0, 1.0)] for spans in self.spans)

    def has(self, number, share):
        """Is the fillet on this chain at a share of its length?"""
        if not any(a <= share <= b for a, b in self.spans[number]):
            return False
        at = self.at[number]
        if not at and not self.crossing:
            return True
        passed = sum(x < share for x in at)
        return self.starts[number] * (-1) ** passed == self.wanted

    def at_place(self, point):
        """Is the fillet near a point?"""
        (_far_, share), number = min(
            (chain.near(point), i) for i, chain in enumerate(self.chains))
        return self.has(number, share)

    def cutters(self, room):
        """The faces that end the fillet: those of the limits, and flat
        ones square to the edge."""
        places = [(x.chain, x.share) for x in self.limits if x.shape is None]
        for chain, spans in zip(self.chains, self.spans):
            ends = [share for span in spans for share in span]
            if not chain.closed or 0.0 in ends and 1.0 in ends:
                ends = [share for share in ends if 0.0 < share < 1.0]
            places += [(chain, share) for share in ends]
        return [x.shape for x in self.limits if x.shape is not None] + [
            square_to(chain, share, room) for chain, share in places]


COMBINED, SEPARATE = RESULT = ("Combined", "Separate")
SLOT = ("Limits", "Limits: points, planes or surfaces (optional)",
        ("Vertex", "Face", "Shell"), True, True)
BUTTONS = ("Result",)
ENUMS = {"Result": RESULT}
LABELS = {"ShortAtStart": "Stop short at start",
          "ShortAtEnd": "Stop short at end",
          "OtherStretch": "On the other side of the limits",
          "CloseSteps": "Close the steps with a face"}


def options(group):
    """The properties that say on which part of its edges it is."""
    what = group.lower()
    return (
        ("App::PropertyLinkSubList", "Limits", group,
         f"Where the {what} ends: points on the edge, or planes and "
         "surfaces that cross it. One limit: it goes up to there. Two: it "
         "is between them", None),
        ("App::PropertyBool", "OtherStretch", group,
         f"Have the {what} on the other side of the limits", False),
        ("App::PropertyDistance", "ShortAtStart", group,
         "A length that stays sharp where the edge starts", "0 mm"),
        ("App::PropertyDistance", "ShortAtEnd", group,
         "A length that stays sharp where the edge ends", "0 mm"),
        ("App::PropertyBool", "CloseSteps", group,
         f"Where the {what} ends before its edge does, close the step with "
         "a face. In a solid it always is", True),
        ("App::PropertyEnumeration", "Result", group,
         f"Combined: the shape with the {what}. Separate: the {what} alone",
         None),
    )


class OnStretches:
    """A base for features with these options."""

    #: (point, words) to show in the 3D view while the panel is open
    marks = ()

    def unused_limits(self, obj):
        out = set()
        if not obj.Limits:
            out.add("OtherStretch")
        if obj.Result == SEPARATE or not (
                obj.Limits or obj.ShortAtStart or obj.ShortAtEnd) or \
                obj.Edges and obj.Edges[0][0].Shape.Solids:
            out.add("CloseSteps")   # a solid is always closed
        return out

    def partly(self, obj, shape, whole, chains, size, edges=None):
        """What the options leave of whole: shape with the fillet on all
        chains. edges: those that get it, if not all."""
        ends = [getattr(obj, name).getValueAs("mm").Value
                for name in ("ShortAtStart", "ShortAtEnd")]
        if min(ends) < 0.0:
            raise GenSurfError("fillet-too-short", "these lengths cannot be "
                               "less than zero",
                               ("ShortAtStart", "ShortAtEnd"))
        limits = [self._limit(link, chains) for link in (
            (source, sub) for source, subs in obj.Limits or []
            for sub in (subs or ("",)))]
        stretches = Stretches(chains, limits, ends, obj.OtherStretch, edges)
        if stretches.unused:
            self.report(obj, GenSurfError(
                "limits-miss", "a limit does not cross the edge, and "
                "changes nothing" if len(stretches.unused) == 1 else
                f"{len(stretches.unused)} limits do not cross the edge, "
                "and change nothing", ("Limits",), severity=WARNING))
        self._mark_ends(chains, ends)
        if stretches.whole and obj.Result == COMBINED:
            return whole
        out = Partly(shape, whole, stretches, size, obj.CloseSteps)
        return out.alone() if obj.Result == SEPARATE else out.build()

    def _mark_ends(self, chains, ends):
        """Which end is the start: the panel writes it in the 3D view."""
        if any(ends) and not self.marks:
            self.marks = tuple(
                (chain.place(share), words) for chain in chains
                if not chain.closed
                for share, words in ((0.0, "Start"), (1.0, "End")))

    @staticmethod
    def _limit(link, chains):
        place = link[0], (link[1],) if link[1] else ()
        plane = is_datum_plane(place)
        if datum(link[0]) != "Plane":
            shape = resolve_linksub(place)
            if shape.isNull():
                raise GenSurfError(
                    "limits-kind", f"{link[0].Label}, a limit, has no "
                    "geometry", ("Limits",))
        if plane:
            return Limit(_endless(
                Part.Plane(*plane_from_link(place)), chains))
        if shape.Faces:
            flat = len(shape.Faces) == 1 and shape.Faces[0].Surface
            return Limit(_endless(flat, chains)
                         if isinstance(flat, Part.Plane) else shape)
        if len(shape.Vertexes) != 1:
            raise GenSurfError("limits-kind", "a limit has to be a point, a "
                               "plane or a surface", ("Limits",))
        point = shape.Vertexes[0].Point
        (far, share), _i, chain = min(
            (c.near(point), i, c) for i, c in enumerate(chains))
        if far > 0.01 * chain.length:
            raise GenSurfError(
                "limits-off-edge", f"a point is {far:.4g} mm away from the "
                "edge: pick one that is on it", ("Limits",))
        return Limit(chain=chain, share=share)


def _endless(plane, chains):
    box = chains[0].edges[0][0].BoundBox
    for chain in chains:
        for edge, _along in chain.edges:
            box.add(edge.BoundBox)
    u, v = plane.parameter(box.Center)
    room = 2.0 * max(box.DiagonalLength, 1.0)
    return plane.toShape(u - room, u + room, v - room, v + room)
