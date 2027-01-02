"""A shape with a fillet, or a chamfer, on some stretches of its edges.

The whole of them have it first. Each face is then put together again: as
the fillet left it where that stays, as it was elsewhere. Between the two
there is a step, which a face closes.
"""

import Part

from .base import GenSurfError, KERNEL_ERRORS
from .kernel_fillets import inner_point, new_faces
from .make_solid import solids_of
from .sewing import border, sew
from .skin import array

_FIT = 1e-5         # of the size of the fillet: the same line
_NEAR = 5e-4     # of it: how far a joint the fillet already has may be from
                 # where it is to end
_CORNERS = 2e-5, 1e-4, 5e-4, 2e-3   # of it: how exact corners may be


def points_along(edge, *shares):
    first, last = edge.ParameterRange
    return [edge.valueAt(first + x * (last - first)) for x in shares]


def middle_of(edge):
    return points_along(edge, 0.5)[0]


def area_of(faces):
    return sum(face.Area for face in faces)


def gap_to(shape, point):
    return shape.distToShape(Part.Vertex(point))[0]


def point_inside(face):
    """A point of a face that is not near its border."""
    points, corners = face.tessellate(min(
        0.02 * face.BoundBox.DiagonalLength,
        0.1 * face.Area / max(face.Length, 1e-9)) or 1e-3)
    if not corners:
        return inner_point(face)
    best = 0.0, points[0]
    for triangle in corners:    # the middle of the one with most room
        a, b, c = (points[i] for i in triangle)
        room = (b - a).cross(c - a).Length / max(
            1e-12, (b - a).Length + (c - b).Length + (a - c).Length)
        if room > best[0]:
            best = room, (a + b + c) / 3.0
    surface = face.Surface
    return surface.value(*surface.parameter(best[1]))


class Rejoining:
    """Faces put together to what shape was: a solid, or a shell."""

    shape, size, room, close = None, 0.0, 0.0, True

    @staticmethod
    def failed():
        """What to say if that does not work."""
        raise NotImplementedError

    def _joined(self, faces):
        scale = 1.0 / self.size
        whole = sew([f.scaled(scale) for f in faces], 1e-3)
        open_before = len(border(self.shape))
        if self.close and not open_before and border(whole):
            raise self.failed()
        whole = whole.scaled(self.size)
        whole = self._healed(whole)
        if not whole.isValid() or len(whole.Faces) != len(faces):
            raise self.failed()
        if self.shape.Solids:
            if len(whole.Shells) != len(self.shape.Shells):
                raise self.failed()
            solids = solids_of(whole.Shells)
            whole = solids[0] if len(solids) == 1 else \
                Part.makeCompound(solids)
            if not whole.isValid():
                raise self.failed()
            return whole
        return self._facing(whole)

    def _healed(self, whole):
        """Where an arc leaves a line, they may seem to cross each other."""
        if whole.isValid():
            return whole
        fixed = whole.copy()
        fixed.fix(1e-6, 1e-6, 1e-3)
        if fixed.isValid():
            return fixed
        for share in _CORNERS:
            for face in whole.Faces:
                if not face.isValid():
                    face.fixTolerance(share * self.size, Part.Vertex)
            if whole.isValid():
                break
        return whole

    def _facing(self, whole):
        """The same way round as before."""
        for face in whole.Faces:
            point = point_inside(face)
            for old in self.shape.Faces:
                if gap_to(old, point) > self.room:
                    continue
                now = face.normalAt(*face.Surface.parameter(point))
                before = old.normalAt(*old.Surface.parameter(point))
                if array(now) @ array(before) < 0:
                    whole.reverse()
                return whole
        return whole


class Partly(Rejoining):
    """shape, with the fillet of filleted on some stretches only.

    size: about that of the fillet; close: with a face at each step."""

    def __init__(self, shape, filleted, stretches, size, close=True):
        self.shape, self.filleted = shape, filleted
        self.stretches, self.size, self.close = stretches, size, close
        self.room, self.near = _FIT * size, _NEAR * size
        self.faces = filleted.Faces
        self.new = set(new_faces(shape, filleted, size))
        self._divide()

    # -- what stays ---------------------------------------------------------

    def _divide(self):
        """Divide the fillet, and what it takes from the faces around or
        adds to them, and decide which pieces stay."""
        chains = self.stretches.chains
        reach = max((min(gap_to(edge, vertex.Point) for chain in chains
                         for edge, _along in chain.edges)
                     for i in self.new for vertex in self.faces[i].Vertexes),
                    default=self.size)
        self.cutters = self.stretches.cutters(1.5 * reach)
        fillet = [p for i in self.new for p in self._cut(self.faces[i])]
        self.around = []
        for old, now in zip(self.shape.Faces, self._before()):
            if len(now) == 1 and now[0].isPartner(old):
                self.around.append((old, now, [], []))
                continue
            self.around.append((old, now, *self._change(old, now)))
        every = fillet + [p for _old, _now, lost, gained in self.around
                          for p in lost + gained]
        here = self._decided(every)
        self.stays = [p for p, stays in zip(every[:len(fillet)], here)
                      if stays]
        rest = iter(here[len(fillet):])
        self.around = [
            (old, now, [(p, next(rest)) for p in lost],
             [(p, next(rest)) for p in gained])
            for old, now, lost, gained in self.around]
        if not self.stays:
            raise GenSurfError("fillet-too-short", "nothing is left of the "
                               "fillet between these limits", ("Limits",))
        if not self._as_wanted():
            raise self.failed()

    def _as_wanted(self):
        """Is the fillet in the middle of each stretch where it has to be,
        and of none of the others?"""
        whole = Part.makeCompound([self.faces[i] for i in self.new])
        left = Part.makeCompound(self.stays)
        for place, here in self.stretches.middles(2.0 * self.size):
            far = gap_to(whole, place) + self.room
            if (gap_to(left, place) < far) != here:
                return False
        return True

    def _decided(self, pieces):
        """For each piece whether it stays. Pieces that meet other than at
        a step do the same: next to a slanted limit one that is small may
        seem to be on the wrong side of it."""
        groups = list(range(len(pieces)))

        def first(i):
            while groups[i] != i:
                i = groups[i]
            return i
        boxes = []
        for piece in pieces:
            box = piece.BoundBox
            box.enlarge(self.room)
            boxes.append(box)
        for i, piece in enumerate(pieces):
            for edge in piece.Edges:
                if edge.Degenerated or self._at_step(edge):
                    continue
                middle = middle_of(edge)
                for k, other in enumerate(pieces):
                    if first(k) != first(i) and boxes[k].isInside(middle) \
                            and gap_to(other, middle) < self.room:
                        groups[first(k)] = first(i)
        votes = {}
        for i, piece in enumerate(pieces):
            side = 1 if self.stretches.at_place(point_inside(piece)) else -1
            votes[first(i)] = votes.get(first(i), 0.0) + side * piece.Area
        return [votes[first(i)] > 0 for i in range(len(pieces))]

    def _cut(self, face):
        """The pieces of a face between the cutters."""
        near = [c for c in self.cutters
                if face.distToShape(c)[0] < self.room]
        if not near:
            return [face]
        pieces = face.generalFuse(near, 0.1 * self.room)[1][0]
        return [f for p in pieces for f in p.Faces] or [face]

    def _at_step(self, edge):
        """Is an edge where the fillet was cut?"""
        places = points_along(edge, 0.2, 0.5, 0.8)
        return any(all(gap_to(c, p) < self.near for p in places)
                   for c in self.cutters)

    # -- the faces around ---------------------------------------------------

    def _before(self):
        """For each face of shape, those of filleted that lie on it."""
        out = [[] for _face in self.shape.Faces]
        for i, face in enumerate(self.faces):
            if i in self.new:
                continue
            point = point_inside(face)
            k = min(range(len(out)), key=lambda k: gap_to(
                self.shape.Faces[k], point))
            out[k].append(face)
        return out

    def build(self):
        faces, self.steps = list(self.stays), []
        for piece in self.stays:
            self._note(piece)
        for old, now, lost, gained in self.around:
            faces += self._face(old, now, lost, gained)
        if self.close or self.shape.Solids:
            faces += self._closing()
        return self._joined(faces)

    def _note(self, piece):
        """The edges of a piece where a step is."""
        every = [e for wire in piece.Wires for e in wire.childShapes()]
        self.steps += [e for e in every if not e.Degenerated and sum(
            e.isSame(x) for x in every) == 1 and self._at_step(e)]

    def alone(self):
        """The fillet without the faces around it."""
        return sew(self.stays) if len(self.stays) > 1 else self.stays[0]

    def _face(self, old, now, lost, gained):
        """A face of the shape, as it has to be: old without the fillet,
        now the faces that are left of it with the whole fillet."""
        for piece, here in lost + gained:
            if here:
                self._note(piece)
        here = [here for _piece, here in lost + gained]
        if not any(here):
            return [old]
        if all(here):
            return now
        off = [piece for piece, here in lost if here]
        out = self._without(old, off) if off else [old]
        more = [piece for piece, here in gained if here]
        if more:
            whole = out[0].fuse(out[1:] + more, self.room).removeSplitter()
            out = whole.Faces
        return out

    def _new_edges(self, face, old):
        """Those of face that are not on the border of old all along."""
        rim = Part.makeCompound(old.Edges)
        return [e for e in face.Edges if not e.Degenerated
                and not e.isSeam(face) and any(
                    gap_to(rim, p) > self.room
                    for p in points_along(e, 0.02, 0.2, 0.5, 0.8, 0.98))]

    def _tries(self, attempt):
        """What attempt(careful, fuzzy) gives, as (pieces, area missing,
        largest tolerance), with the pieces that are most exact. What the
        kernel gives for a fillet is not always exact to room."""
        best = None
        for careful, fuzzy in ((False, self.room), (True, self.room),
                               (False, self.near), (True, self.near)):
            try:
                found, missing, off = attempt(careful, fuzzy)
            except KERNEL_ERRORS:
                continue
            score = missing / self.size ** 2 + off / self.size
            if best is None or score < best[0]:
                best = score, found
            if missing < 1e-3 * self.size ** 2 and off < 3.0 * fuzzy:
                break
        if best is None:
            raise self.failed()
        return best[1]

    def _change(self, old, now):
        """What the fillet takes from a face, and what it adds to it."""
        def attempt(careful, fuzzy):
            lost, far = self._apart(old, now, careful, fuzzy)
            gained = []
            for face in now:
                more, off = self._apart(face, [old], careful, fuzzy)
                gained, far = gained + more, max(far, off)
            return (lost, gained), abs(
                area_of(lost) - area_of(gained) - old.Area + area_of(now)), far
        return self._tries(attempt)

    def _apart(self, face, others, careful, fuzzy):
        """The pieces of a face, between the cutters, that none of the
        others covers; and the largest tolerance."""
        if not others:      # all of it is gone
            return self._cut(face), 0.0
        lines = [e for other in others for e in self._new_edges(other, face)]
        pieces, off = self._divided(face, lines, careful, fuzzy)
        whole = Part.makeCompound(others)
        return [piece for p in pieces
                if gap_to(whole, point_inside(p)) > self.near
                for piece in self._cut(p)], off

    @staticmethod
    def _divided(face, lines, careful, fuzzy):
        """The pieces of a face that lines make, and the largest
        tolerance."""
        if not lines:
            return [face], 0.0
        if careful:
            lines = [e.Curve.toShape(*e.ParameterRange) for e in lines]
            fix = Part.ShapeFix.Edge()
            for line in lines:
                fix.fixAddPCurve(line, face, False, 1e-7)
                fix.fixSameParameter(line)
        found = face.generalFuse(lines, fuzzy)[1]
        return [f for p in found[0] for f in p.Faces] or [face], max(
            (e.Tolerance for group in found[1:] for piece in group
             for e in piece.Edges), default=0.0)

    def _without(self, old, off):
        """A face without some of its pieces."""
        rim = Part.makeCompound(old.Edges)
        inner = [e for piece in off for e in piece.Edges
                 if gap_to(rim, middle_of(e)) > self.room]
        gone = Part.makeCompound(off)

        def attempt(careful, fuzzy):
            pieces, far = self._divided(old, inner, careful, fuzzy)
            left = [p for p in pieces
                    if gap_to(gone, point_inside(p)) > self.near]
            return left, abs(area_of(left) + area_of(off) - old.Area), far
        return self._tries(attempt)

    # -- the steps ----------------------------------------------------------

    def _closing(self):
        """A face for each step."""
        out = []
        for cutter in self.cutters:
            edges = []
            for edge in self.steps:
                if gap_to(cutter, middle_of(edge)) < self.near and not any(
                        middle_of(edge).distanceToPoint(middle_of(e))
                        < self.near for e in edges):
                    edges.append(edge)
            for group in Part.getSortedClusters(edges) if edges else []:
                out.append(self._closed(cutter, group))
        return out

    def _closed(self, cutter, edges):
        small = [e.copy() for e in edges]
        try:
            wire = Part.Wire(small) if len(small) == 1 else \
                self._wire(small)
            if not wire.isClosed():
                raise self.failed()
            for face in cutter.Faces:
                off = max(gap_to(face, middle_of(e)) for e in edges)
                if off > self.near:
                    continue
                if off > self.room:     # a joint of the fillet, almost there
                    made = Part.makeFilledFace(wire.Edges)
                elif isinstance(face.Surface, Part.Plane):
                    made = Part.Face(wire)
                else:
                    made = self._piece(face, wire)
                if not made.isValid():
                    made.validate()
                if made.isValid() and made.Area > 0:
                    return made
        except KERNEL_ERRORS:
            pass
        raise self.failed()

    def _piece(self, face, wire):
        """What a wire cuts out of a curved face."""
        try:
            made = Part.Face(face.Surface, wire)
            if made.Area > 0:
                return made
        except KERNEL_ERRORS:
            pass
        rim = Part.makeCompound(wire.Edges)
        pieces, _off = self._divided(face, wire.Edges, True, self.near)
        return min((p for p in pieces if all(
            gap_to(rim, middle_of(e)) < self.near for e in p.Edges
            if not e.Degenerated)), key=lambda p: p.Area, default=face)

    def _wire(self, edges):
        """A closed wire, although the ends are not exactly the same."""
        try:
            wire = Part.Wire(Part.__sortEdges__(edges))
            if wire.isClosed() and len(wire.Edges) == len(edges):
                return wire
        except KERNEL_ERRORS:
            pass
        made = edges[0].generalFuse(edges[1:], self.near)[0]
        return Part.Wire(Part.__sortEdges__(made.Edges))

    # -- all together -------------------------------------------------------

    @staticmethod
    def failed():
        return GenSurfError(
            "limits-failed", "the fillet cannot end here: move the limit "
            "away from corners and from other fillets, or take one that "
            "goes right across the fillet", ("Limits", "ShortAtStart",
                                             "ShortAtEnd"))

# -- the options ------------------------------------------------------------
