"""Symmetry — the mirror image of elements about a plane, a line or a point.

The image alone, both halves, or both joined into one: a surface, a curve
or a solid. Where joined halves meet, the angle between them is measured,
on the finished surfaces. About a plane that angle says it all: halves
that meet without one also have the same curvature there, as one is the
image of the other.

Algorithm versions: 2 keeps circles, planes, cylinders… what they are; 1
made them free-form.
"""

import math

import FreeCAD as App
import Part

from ..words import Words
from .base import (KERNEL_ERRORS, WARNING, GenSurfError, make_feature)
from .continuity import breaks
from .moves import (ORIGINAL, Moved, along, length_text, reference,
                    result_property, stretch)
from .pieces import pieces
from .registry import register
from .sewing import chained, sew

JOINED = "Joined"
_CLOSE = 1e-3   # mm; halves that are nearer touch
_SMOOTH = 0.05  # degrees


class Symmetry(Moved):
    TYPE_ID = "GenSurf::Symmetry"
    ALGO_VERSION = 2
    INPUT_SLOTS = (
        ("Elements", "Elements to mirror", None, False, True),
        ("Reference", "About: plane, line or point",
         ("Face", "Edge", "Vertex"), False),
    )
    ENUMS = {"Result": ("Mirrored", ORIGINAL, JOINED)}
    SEGMENTED = ("Result",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Symmetry",
         "Elements to mirror; they stay as they are. An edge of a surface "
         "or a corner can be clicked by itself; a face stands for the whole "
         "object", None),
        ("App::PropertyLinkSub", "Reference", "Symmetry",
         "Flat face or plane, straight edge or axis, or point", None),
        result_property("Symmetry", "mirrored")[:3] + (
            "Mirrored: the image alone. Both: with the original. Joined: "
            "both halves in one, where they touch", None),
    )
    REQUIRED_LINKS = ("Elements", "Reference")

    def hides(self, obj):
        return () if obj.Result == "Mirrored" else ("Elements",)

    def steps(self, obj, _shapes):
        kind, origin, way = self._about = reference(obj, "Reference")
        frame = App.Placement(origin, App.Rotation()) if way is None \
            else along(way, origin)
        return [stretch(frame, {"Plane": (1, 1, -1), "Line": (-1, -1, 1),
                                "Point": (-1, -1, -1)}[kind])]

    def _together(self, obj, shapes, moved):
        if obj.Result != JOINED:
            return super()._together(obj, shapes, moved)
        # A shape and its image name their edges and faces alike. In one
        # compound each gets names of its own; otherwise FreeCAD draws new
        # ones at random each time, and what was picked is lost.
        both = Part.makeCompound(shapes + moved).SubShapes
        shapes, moved = both[:len(shapes)], both[len(shapes):]
        halves = Part.makeCompound(shapes), Part.makeCompound(moved)
        self._check(obj, halves)
        gap = halves[0].distToShape(halves[1])[0]
        if gap > _CLOSE:
            self.report(obj, GenSurfError(
                "halves-apart", Words(
                    "the halves do not touch: {} are missing between them",
                    length_text(gap)),
                ("Elements", "Reference"), severity=WARNING))
            return Part.makeCompound(shapes + moved)
        if all(s.Solids for s in shapes):
            whole = _one_solid(shapes + moved)
            self._tell_loose(obj, whole.Solids, halves[0].Solids)
            return whole
        parts = []
        faces = [f for h in halves for f in h.Faces if h is halves[0]
                 or not self._lies_in(f)]
        if faces:
            whole = sew(faces, _CLOSE)
            parts.append(whole)
            self._tell_loose(obj, pieces(whole), pieces(
                sew(halves[0].Faces, _CLOSE)))
            self._tell(_surface_angle(whole, halves))
        loose = [[e for s in half for e in s.Edges if not s.Faces]
                 for half in (shapes, moved)]
        if loose[0]:
            parts += chained(loose[0] + [e for e in loose[1]
                                         if not self._lies_in(e)], _CLOSE)
            self._tell(_curve_angle(*loose))
        return parts[0] if len(parts) == 1 else Part.makeCompound(parts)

    def _tell_loose(self, obj, whole, half):
        """Say so when there are more pieces than one half has."""
        if len(whole) > len(half):
            self.report(obj, GenSurfError(
                "halves-apart", Words(
                    "the halves do not meet border to border everywhere, so "
                    "the result is in {} pieces",
                    len(whole)),
                ("Elements", "Reference"), severity=WARNING))

    def _tell(self, angle):
        if angle is not None:
            smooth = "smooth, " if angle < _SMOOTH else ""
            self.finding = Words(
                "The halves meet: {}angle {:.3f}°",
                smooth, angle)

    def _heights(self, shape):
        """Of points of the shape above the plane."""
        _kind, origin, way = self._about
        points = [p for f in shape.Faces for p in f.tessellate(
            max(shape.BoundBox.DiagonalLength, 1e-3) * 1e-3)[0]]
        points += [p for e in shape.Edges if not e.Degenerated
                   for p in e.discretize(20)]
        return [(App.Vector(p) - origin).dot(way) for p in points]

    def _lies_in(self, piece):
        """Is it its own mirror image, because it is in the plane?"""
        return self._about[0] == "Plane" and \
            max(map(abs, self._heights(piece))) < _CLOSE

    def _check(self, obj, halves):
        if self._about[0] != "Plane":
            return
        heights = self._heights(halves[0])
        if heights and min(-min(heights), max(heights)) > _CLOSE:
            self.report(obj, GenSurfError(
                "halves-cross", "the element reaches through the plane, so "
                "the halves overlap: cut it at the plane first (Cut GS)",
                ("Elements", "Reference"), severity=WARNING))


def _one_solid(solids):
    whole = solids[0].fuse(solids[1:])
    if len(whole.Solids) > 1:       # a gap too small to see
        closed = solids[0].fuse(solids[1:], _CLOSE)
        if closed.isValid() and len(closed.Solids) < len(whole.Solids):
            whole = closed
    try:
        clean = whole.removeSplitter()
        if clean.isValid():
            whole = clean
    except KERNEL_ERRORS:
        pass
    return whole.Solids[0] if len(whole.Solids) == 1 else whole


def _surface_angle(whole, halves):
    """The largest angle along the edges where the halves meet."""
    worst = None
    for edge in whole.Edges:
        faces = whole.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2:
            continue
        middle = Part.Vertex(edge.valueAt(sum(edge.ParameterRange) / 2))
        if all(h.distToShape(middle)[0] < _CLOSE for h in halves):
            worst = max(worst or 0.0, breaks(edge, *faces)[0])
    return worst


def _ends(edges):
    """[(end point, direction out of it)]"""
    for edge in edges:
        first, last = edge.ParameterRange
        yield edge.valueAt(first), edge.tangentAt(first).negative()
        yield edge.valueAt(last), edge.tangentAt(last)


def _curve_angle(one, other):
    """The largest kink where one end of each half meets."""
    worst = None
    sides = [list(_ends(edges)) for edges in (one, other)]
    for point, _out in sides[0]:
        meeting = [[out for p, out in side if p.distanceToPoint(point)
                    < _CLOSE] for side in sides]
        if [len(m) for m in meeting] == [1, 1]:
            kink = math.pi - meeting[0][0].getAngle(meeting[1][0])
            worst = max(worst or 0.0, math.degrees(kink))
    return worst


def make_symmetry(doc, name="Symmetry"):
    return make_feature(doc, Symmetry, name)


register(Symmetry, make_symmetry)
