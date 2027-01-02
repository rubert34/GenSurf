"""Polyline: straight lines from point to point, open or closed, with an arc
at each corner if wanted.

One radius serves all corners; a corner can have its own instead (also 0,
which keeps it sharp). OwnCorners holds the 1-based numbers of the points
that have one, OwnRadii their radii in the same order; the task panel edits
them as a table (ui/polyline_panel.py, helpers at the end of this module).

A radius for which there is no room is refused, with the largest one that
fits. Points at the same place, one after the other, count once; with the
first point at the end again, the polyline is closed.
"""

import math
from collections import namedtuple

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import GSFeature, GenSurfError, INFO, WARNING, make_feature
from .moves import length_text
from .point import _vertex_point
from .registry import register
from .skin import array
from .spline import point_entries

_SAME = 1e-7    # mm: points, and ends of arcs, at the same place


class _Corner(namedtuple("_Corner", "number place radius")):
    """A point of the polyline, with its number in the list."""
    __slots__ = ()


class _Turn:
    """How the line turns at a corner."""

    def __init__(self, before, corner, after):
        self.corner = corner
        u, v = (w / np.linalg.norm(w) for w in (
            before.place - corner.place, after.place - corner.place))
        self.u, self.v = u, v
        across, along = np.linalg.norm(u + v), np.linalg.norm(u - v)
        self.angle = 2.0 * math.atan2(across, along)    # that it turns by
        # how far from the corner an arc starts, for a radius of 1
        self.takes = across / along if along > 1e-9 else math.inf
        self.off = 2.0 / along if along > 1e-9 else math.inf
        if across < 1e-9:
            self.takes = 0.0

    @property
    def length(self):
        """How far from the corner the arc starts."""
        return self.corner.radius * self.takes if self.corner.radius else 0.0

    def arc(self):
        """(where it starts, where it ends, the edge)"""
        place, r = self.corner.place, self.corner.radius
        start, end = (place + w * self.length for w in (self.u, self.v))
        middle = place + (self.u + self.v) / np.linalg.norm(
            self.u + self.v) * r * self.off
        circle = Part.Circle(App.Vector(*middle), App.Vector(
            *np.cross(self.v, self.u)), r)
        circle.XAxis = App.Vector(*(start - middle))
        return start, end, circle.toShape(0.0, self.angle)


class Polyline(GSFeature):
    TYPE_ID = "GenSurf::Polyline"
    CUSTOM_PANEL = "polyline"
    REQUIRED_LINKS = ("Points",)
    INPUT_SLOTS = (
        ("Points", "Points, in order", ("Vertex",), False, True),)
    NUMBERED = {"Points": (("OwnCorners", 1, ("OwnRadii",)),)}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Points", "Polyline",
         "The points, in order", None),
        ("App::PropertyBool", "Closed", "Polyline",
         "A last line goes back to the first point", False),
        ("App::PropertyLength", "Radius", "Polyline",
         "Radius at all corners that have none of their own; 0: sharp",
         "0 mm"),
        ("App::PropertyIntegerList", "OwnCorners", "Polyline",
         "Numbers of the points that have a radius of their own, from 1",
         []),
        ("App::PropertyFloatList", "OwnRadii", "Polyline",
         "The radius of each of them, in mm", []),
    )

    #: what the last build found out, for the panel
    finding = ""

    def build(self, obj):
        self.finding = ""
        corners, closed = self._corners(obj)
        if len(corners) < 2:
            self.report(obj, GenSurfError(
                "input-missing", "waiting for a second point", ("Points",),
                severity=INFO))
            obj.Shape = Part.Shape()
            return None
        n = len(corners)
        if closed and n < 3:
            raise GenSurfError("polyline-too-short", "a closed polyline "
                               "needs three points", ("Points", "Closed"))
        turns = [_Turn(corners[i - 1], corners[i], corners[(i + 1) % n])
                 for i in (range(n) if closed else range(1, n - 1))]
        self._check(obj, turns, closed, corners)
        edges = []
        here = first = None if closed else corners[0].place
        for turn in turns:
            if turn.length > _SAME:
                start, end, arc = turn.arc()
            else:
                start = end = turn.corner.place
                arc = None
            if here is None:
                first, edges = start, [arc] if arc else []
            else:
                self._line(edges, here, start)
                edges += [arc] if arc else []
            here = end
        self._line(edges, here, first if closed else corners[-1].place)
        wire = Part.Wire(edges)
        self.finding = Words("{} long", length_text(wire.Length))
        return wire

    @staticmethod
    def _line(edges, a, b):
        if np.linalg.norm(b - a) > _SAME:
            edges.append(Part.makeLine(App.Vector(*a), App.Vector(*b)))

    def _corners(self, obj):
        """([_Corner], closed?), each place once."""
        own = radius_entries(obj)
        common = obj.Radius.getValueAs("mm").Value
        out, twice = [], []
        for number, (source, sub) in enumerate(point_entries(obj), 1):
            place = array(_vertex_point((source, [sub] if sub else []),
                                        Words("point {}", number)))
            radius = own.get(number, common)
            if radius < 0:
                raise GenSurfError("radius-negative", Words(
                    "point {}: the radius is less than 0",
                    number), ("OwnRadii",))
            if out and np.linalg.norm(place - out[-1].place) < _SAME:
                twice.append(Words("{} and {}", out[-1].number, number))
                if out[-1].number in own or number not in own:
                    continue
                out.pop()   # the one with a radius of its own stays
            out.append(_Corner(number, place, radius))
        closed = obj.Closed
        if len(out) > 2 and np.linalg.norm(
                out[-1].place - out[0].place) < _SAME:
            out.pop()
            closed = True
        if twice:
            self.report(obj, GenSurfError(
                "points-coincide", Words(
                    "points {} are at the same place, which counts once",
                    joined(', ', twice)), ("Points",),
                severity=WARNING))
        return out, closed

    # -- is there room for the radii? --------------------------------------

    def _check(self, obj, turns, closed, corners):
        back = [t for t in turns if math.isinf(t.takes)]
        for turn in back:
            number = turn.corner.number
            if turn.corner.radius:
                raise GenSurfError(
                    "radius-too-large", Words(
                        "point {}: the line goes straight back from here, so "
                        "no radius fits. Set it to 0 for this point",
                        number), self._source(obj, number))
            self.report(obj, GenSurfError(
                "polyline-back", Words(
                    "at point {} the line goes straight back over itself",
                    number), ("Points",), severity=WARNING))
        # (turn or None, turn or None, length) of each line
        ends = [*turns, turns[0]] if closed else [None, *turns, None]
        lines = [(a, b, np.linalg.norm(
            (b.corner if b else corners[-1]).place
            - (a.corner if a else corners[0]).place))
            for a, b in zip(ends, ends[1:])]
        short = [(sum(t.length for t in (a, b) if t) / size, a, b, size)
                 for a, b, size in lines]
        share, a, b, size = max(short, key=lambda x: x[0])
        if share <= 1.0 + 1e-9:
            return
        both = sorted((t for t in (a, b) if t and t.length),
                      key=lambda t: -t.length)
        for turn in both:
            # as large as it can be, with its neighbours as they are
            room = _room([turn], lines)
            if room > _SAME:
                text = Words(
                    "The largest one is {} mm",
                    _rounded_down(room)) + (
                    ", with the neighbours as they are" if len(both) > 1
                    else "")
                break
        else:
            turn = both[0]
            group, room, text = [turn], 0.0, ""
            for _ in turns:     # its neighbours leave it none
                group += {t for a, b, _size in lines for s, t in (
                    (a, b), (b, a)) if s in group and t and t.length and
                    t not in group}
                room = _room(group, lines)
                if room > _SAME:
                    others = sorted(t.corner.number for t in group[1:])
                    text = Words(
                        "There is none left next to point {}: the largest "
                        "one for all of them is {} mm",
                        joined(' and ', map(str, others)), _rounded_down(room))
                    break
        number, radius = turn.corner.number, turn.corner.radius
        text = Words(
            "point {}: there is no room for a radius of {:g} mm{}{}",
            number, radius, text and '. ', text)
        own = radius_entries(obj)
        if number not in own and len(turns) > 1:
            room = _room([t for t in turns if t.corner.number not in own],
                         lines)
            if room > _SAME:
                text += Words(
                    ". For all corners, it is {} mm",
                    _rounded_down(room))
        raise GenSurfError("radius-too-large", text,
                           self._source(obj, number))

    @staticmethod
    def _source(obj, number):
        return ("OwnRadii",) if number in radius_entries(obj) else \
            ("Radius",)


def _room(turns, lines):
    """The largest radius for some turns, with the others as they are."""
    found = []
    for a, b, size in lines:
        ends = [t for t in (a, b) if t]
        takes = sum(t.takes for t in ends if t in turns)
        if takes:
            found.append((size - sum(t.length for t in ends
                                     if t not in turns)) / takes)
    return min(found)


def _rounded_down(value):
    """With four digits, and never too large."""
    step = 10.0 ** (math.floor(math.log10(value)) - 3)
    down = math.floor(value / step * (1.0 + 1e-12)) * step
    return f"{down:.10g}"


def make_polyline(doc, name="Polyline"):
    return make_feature(doc, Polyline, name)


register(Polyline, make_polyline)


# -- row helpers for the task panel (no Qt, tested headless) ---------------


def radius_entries(obj):
    """{number of the point: its own radius}"""
    return dict(zip(obj.OwnCorners or [], obj.OwnRadii or []))


def write_rows(obj, points, radii):
    """Points as (object, sub-element), and radii by point number."""
    kept = sorted(n for n in radii if 1 <= n <= len(points))
    obj.Points = [(source, [sub] if sub else [""]) for source, sub in points]
    obj.OwnCorners = kept
    obj.OwnRadii = [float(radii[n]) for n in kept]


def insert_point(obj, index, pick):
    """Insert a point before position index (from 0); radii stay with their
    points."""
    points = point_entries(obj)
    points.insert(index, pick)
    write_rows(obj, points, {n if n <= index else n + 1: r
                             for n, r in radius_entries(obj).items()})


def remove_point(obj, index):
    points = point_entries(obj)
    del points[index]
    write_rows(obj, points, {n if n <= index else n - 1: r
                             for n, r in radius_entries(obj).items()
                             if n != index + 1})


def replace_point(obj, index, pick):
    points = point_entries(obj)
    points[index] = pick
    write_rows(obj, points, radius_entries(obj))


def set_radius(obj, index, radius):
    """Give a point its own radius; None: the one of all corners again."""
    radii = radius_entries(obj)
    radii.pop(index + 1, None)
    if radius is not None:
        radii[index + 1] = radius
    write_rows(obj, point_entries(obj), radii)
