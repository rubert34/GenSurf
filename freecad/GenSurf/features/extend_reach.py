"""How far an extension goes, and whether it is any good there.

``Reach`` holds what the user asked for: the way to continue, and either a
length or an element to stop at. Stopping at an element is done by making
the extension a little too long, cutting it with the element, and keeping
the part next to where it starts; so the first crossing counts, and the
new end lies on the element itself. Where the element crosses what is to
be extended, nearer than it lies ahead, what is beyond the crossing is
taken off instead.
"""

import math

import FreeCAD as App
import Part

from ..words import Words
from .base import WARNING, GenSurfError, KERNEL_ERRORS
from .continuation import bend
from .cutting import Cut, NotCutThrough

#: an exact continuation that turns further than this, while bending more
#: than twice as much as where it started, is curling up
_TURN = math.radians(90.0)
_GROWTH = 2.0

#: how often a too short extension is made longer, and by how much
_TRIES = 6
_LONGER = 1.2

#: closer than this counts as touching, in mm
TOUCH = 1e-6


class Reach:
    """The wish: mode, length or target, and where to report."""

    def __init__(self, mode, length=None, target=None, plane=None,
                 even=False, report=None):
        self.mode = mode
        self.length = length      # None: up to the target
        self.target = target      # a shape
        self.plane = plane        # (point, normal) when it has no end
        self.even = even
        self._report = report
        self._told = set()
        self._trying = False

    def warn(self, key, message, properties=("Mode",)):
        if self._report and not self._trying and key not in self._told:
            self._told.add(key)
            self._report(GenSurfError(key, message, properties,
                                      severity=WARNING))

    def distance(self, point):
        if self.plane:
            base, normal = self.plane
            return abs((point - base).dot(normal)) / normal.Length
        return self.target.distToShape(Part.Vertex(point))[0]

    def cutter(self, around):
        """The target as a shape; a plane as large as what it cuts, so
        that it does not meet the rest of the element."""
        if not self.plane:
            return self.target
        base, normal = self.plane
        box = around.BoundBox
        normal = App.Vector(normal)
        normal.normalize()
        center = box.Center - normal * (box.Center - base).dot(normal)
        size = 1.05 * box.DiagonalLength + 1.0
        face = Part.Plane(center, normal).toShape(-size, size, -size, size)
        return face.Faces[0]

    def until_target(self, paths, build):
        """An extension stopped at the target. paths: for some points of
        the border, the function that gives the point after a length.
        build(length) returns (shape to cut, tips that must be gone, the
        extension alone). Returns what is next to the border, and the
        length that was cut."""
        starts = [path(0.0) for path in paths]
        if min(map(self.distance, starts)) < TOUCH:
            raise GenSurfError(
                "already-there", "the element already reaches what it "
                "should be extended to; use Cut GS to cut it there",
                ("UpTo",))
        length = 1.02 * max(map(self._first_hit, paths)) + 0.01
        self._trying = True  # a trial length is nothing to warn about
        try:
            for _try in range(_TRIES):
                whole, tips, strip = build(length)
                piece = self._cut(whole, strip, starts, tips)
                if piece is not None:
                    return piece, length
                length *= _LONGER
        finally:
            self._trying = False
        raise self._missed()

    def nearest(self, whole, points, ahead, separate):
        """To the target, ahead or back, whichever is nearer. points: some
        of the border; ahead() gives (the extended shape, the length) and
        refuses if the target is not there. None: back, and then the
        second value is what is left of the shape."""
        back = self._shortened(whole, points)
        if back is None:
            return ahead()
        rest, off = back
        try:
            found, length = ahead()
            if length < off:
                return found, length
        except GenSurfError as err:
            if err.key == "already-there":
                raise
        if separate:
            raise GenSurfError(
                "nothing-separate", "the chosen element crosses what should "
                "be extended, which is shortened to it, so there is no "
                "separate extension; choose Combined", ("UpTo", "Result"))
        return None, rest

    def _shortened(self, whole, points):
        """(the pieces of the shape on the near side of the target, how far
        back that is from the points), or None."""
        try:
            pieces = Cut(whole, self.cutter(whole)).pieces()
        except KERNEL_ERRORS + (GenSurfError,):
            return None
        spots = [Part.Vertex(p) for p in points]
        rest = [p for p in pieces
                if all(p.distToShape(s)[0] > 1e-4 for s in spots)]
        if not rest or len(rest) == len(pieces):
            return None
        return rest, max(min(p.distToShape(s)[0] for p in rest)
                         for s in spots)

    def _first_hit(self, path):
        """How far to go along a path to meet the target. It cannot be
        nearer than its distance, so that far is safe to go."""
        gone, near = 0.0, self.distance(path(0.0))
        far = 20.0 * near + 100.0 * self._size()
        for _step in range(200):
            gone += near
            near = self.distance(path(gone))
            if near < 1e-3:
                return gone
            if gone > far:
                break
        raise self._missed()

    def _size(self):
        return 0.0 if self.plane else self.target.BoundBox.DiagonalLength

    @staticmethod
    def _missed():
        return GenSurfError(
            "out-of-reach", "the extension does not meet the chosen element "
            "all along: it runs past it, leads away from it, or the element "
            "is too small", ("UpTo",))

    def _cut(self, whole, strip, starts, tips):
        cutter = self.cutter(strip)
        try:
            pieces = Cut(whole, cutter).pieces()
        except NotCutThrough:
            return None
        except KERNEL_ERRORS:
            return None
        spots = [Part.Vertex(p) for p in starts]
        kept = [p for p in pieces
                if any(p.distToShape(s)[0] < 1e-4 for s in spots)]
        if not kept or any(k.distToShape(Part.Vertex(t))[0] < 1e-5
                           for k in kept for t in tips):
            return None
        return kept[0] if len(kept) == 1 else Part.makeCompound(kept)

    def judge(self, derivatives, start, end, steps=24):
        """Look at an exact continuation: derivatives(t) gives the first
        two at a parameter."""
        first, second = derivatives(start)
        speed, bent = first.Length, bend(first, second)
        turned, before = 0.0, first
        for i in range(1, steps + 1):
            d1, d2 = derivatives(start + (end - start) * i / steps)
            if d1.Length < 1e-4 * speed or d1.dot(before) <= 0.0:
                raise folded()
            turned += before.getAngle(d1)
            before = d1
            if turned > _TURN and bend(d1, d2) > _GROWTH * bent:
                self.warn(
                    "continuation-curls",
                    Words(
                        "the exact continuation bends more and more, and has "
                        "turned by {:.0f}°: it starts to curl up. Use a "
                        "shorter length, or Curvature or Tangent",
                        math.degrees(turned)), ("Mode", "Length"))
                return


def folded():
    return GenSurfError(
        "continuation-folds",
        "the exact continuation stops or turns back on itself before it "
        "gets that far; use a shorter length, or Curvature or Tangent",
        ("Mode", "Length"))
