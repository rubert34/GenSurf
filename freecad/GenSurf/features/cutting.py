"""Cutting an element into connected pieces, and telling their sides.

OCC entry point: BOPAlgo_Builder via ``shape.generalFuse``. It divides
faces, edges and solids, but hands a shell, a wire or a compound back in
one container, cut or not. The pieces are therefore put together here:
faces that still share an edge the cutter does not run along belong to
the same piece, and so do edges that still share a vertex away from the
cutter.

A piece's side is read at the cut itself, not from the centre of the
piece: the centre of a U-shaped piece can lie on the other side. The cut
edges are shared by both shapes, so the surfaces that meet there are known
and nothing has to be searched, which counts on dense surfaces.
"""

import Part

from ..words import Words
from .base import (GSFeatureError, GenSurfError, KERNEL_ERRORS)
from .boundary_curves import free_boundary_edges
from .known import Known
from .sewing import facing_out

#: how far from the cut a side is read, as a share of the cut's length
_STEP = 1e-2

#: a solid cut up has the volume it had, as exactly as the kernel measures
_SAME = 0.01
#: how much wider than the loosest border of a solid a cut is tried again,
#: and mm: never wider than that
_WIDER = 1.5, 3.0, 6.0
_WIDEST = 0.05

#: below this the two shapes are taken as tangent where they meet
_GRAZING = 1e-3


def _connected(items, links_of, cuts):
    """Group items that share a link (an edge or a vertex) outside cuts."""
    groups = []   # [items, Known links]
    for item in items:
        links = [k for k in links_of(item) if k not in cuts]
        merged, known = [item], Known(links)
        others = []
        for members, seen in groups:
            if any(k in seen for k in links):
                merged = members + merged
                for member in members:
                    for k in links_of(member):
                        if k not in cuts and k not in known:
                            known.add(k)
            else:
                others.append([members, seen])
        groups = others + [[merged, known]]
    return [members for members, _seen in groups]


def _as_shape(members):
    if len(members) == 1:
        return members[0]
    if members[0].ShapeType == "Face":
        return Part.Shell(members)
    try:
        sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
        wires = [Part.Wire(group) for group in sorter(members)]
        if len(wires) == 1:
            return wires[0]
    except KERNEL_ERRORS:
        pass
    return Part.makeCompound(members)


def _links(piece):
    """What two pieces share where a cut divides them."""
    if piece.Solids:
        return piece.Faces
    return piece.Edges if piece.Faces else piece.Vertexes


def _pieces(shape, cuts):
    if shape.Solids:
        return [facing_out(solid) for solid in shape.Solids]
    if shape.Faces:
        groups = _connected(shape.Faces, lambda f: f.Edges, cuts)
    else:
        groups = _connected(shape.Edges, lambda e: e.Vertexes, cuts)
    return [_as_shape(members) for members in groups]


def _cut_up(shapes, fuzzy):
    """What a cut of the shapes by each other makes of each of them."""
    images = _images(shapes, fuzzy)
    if not any(shape.Solids for shape in shapes):
        return images
    whole = not _lost(shapes, images)
    if whole and _solids(images) > _solids(shapes):
        return images
    # A border of a solid runs beside the cutter, within its own tolerance:
    # the seam of a round fillet in the middle plane of a housing, say. The
    # kernel then loses the solid or half of it, or does not divide it. It
    # does when it is told to take the two for one.
    loosest = max(s.getTolerance(1) for s in shapes if s.Solids)
    for times in _WIDER:
        if fuzzy < times * loosest <= _WIDEST:
            wider = _images(shapes, times * loosest)
            if _lost(shapes, wider):
                continue
            if _solids(wider) > _solids(shapes):
                return wider
            if not whole:
                images, whole = wider, True
    return images


def _solids(shapes):
    return sum(len(shape.Solids) for shape in shapes)


def _images(shapes, fuzzy):
    result, _map = shapes[0].generalFuse(shapes[1:], fuzzy)
    images = result.childShapes()
    if len(images) != len(shapes):
        raise GSFeatureError("the cut failed")
    return images


def _lost(shapes, images):
    """Whether a part of a solid is missing after the cut."""
    return any(
        abs(sum(abs(s.Volume) for s in image.Solids)
            - sum(abs(s.Volume) for s in shape.Solids))
        > _SAME * sum(abs(s.Volume) for s in shape.Solids)
        for shape, image in zip(shapes, images) if shape.Solids)


class Trace:
    """A line that carries a cut on, across the element, where the cutter
    stops short of its border. ``edge`` lies on the element; ``way`` is +1
    when it leads away from the cut, ``side`` +1 when (normal of the
    element x direction away from the cut) points to the positive side of
    the cutter."""

    def __init__(self, cutter, edge, way, side):
        self.cutter = cutter    # its index
        self.edge, self.way, self.side = edge, way, side
        self.known = None

    def to(self, cutter):
        """The same for a cutter with another number."""
        return Trace(cutter, self.edge, self.way, self.side)


class Cut:
    """Shapes cut by each other, all in one operation.

    ``shapes`` are the inputs, ``images`` what the cut made of them,
    ``shared[i]`` the faces, edges and vertices that the image of shape i
    has in common with any other.
    """

    def __init__(self, *shapes, fuzzy=0.0, traces=()):
        self.shapes, self.traces = shapes, list(traces)
        images = _cut_up([Part.makeCompound([s]) for s in shapes]
                         + [Part.makeCompound([t.edge]) for t in self.traces],
                         max(fuzzy, 1e-6))
        self.images = images[:len(shapes)]
        parts = [Known(i.Faces + i.Edges + i.Vertexes) for i in self.images]
        for trace, image in zip(self.traces, images[len(shapes):]):
            trace.known = Known(image.Edges + image.Vertexes)
        self._by = {}
        for i, mine in enumerate(parts):
            for j, other in enumerate(parts):
                if i != j:
                    self._by[i, j] = Known(
                        s for s in mine if s in other or any(
                            s in t.known for t in self.traces
                            if t.cutter == j))
        self.shared = [
            Known(s for j in range(len(shapes)) if j != i
                  for s in self._by[i, j]) for i in range(len(shapes))]
        self._cut_up = {}

    def by(self, index, other):
        """What one shape has in common with one other."""
        return self._by[index, other]

    def parts(self, index=0):
        """The connected pieces of one of the shapes, cut or not."""
        if index not in self._cut_up:
            self._cut_up[index] = _pieces(self.images[index],
                                          self.shared[index])
        return self._cut_up[index]

    def pieces(self, index=0):
        """The same; an error when nothing was cut."""
        element, pieces = self.shapes[index], self.parts(index)
        if len(pieces) <= len(_pieces(element, Known())):
            raise NotCutThrough(_shortfall(
                self.images[index], element, self.shared[index]))
        return pieces

    def divides(self, index, other):
        """Does one shape part another: is there a different piece on
        either side of a line where it cuts?"""
        cuts, owner = self.by(index, other), {}
        for k, piece in enumerate(self.parts(index)):
            for link in _links(piece):
                if link in cuts:
                    seen = owner.setdefault(link.hashCode(), [])
                    if any(n != k and link.isSame(s) for n, s in seen):
                        return True
                    seen.append((k, link))
        return False

    def side(self, piece, index=0, start=None, other=None):
        """Which side of another shape a piece lies on, as a sign.

        * cut by faces: positive along their normal (outside a solid);
        * a surface cut by a curve: positive along (surface normal x
          curve);
        * a curve cut by a curve: positive for the piece holding
          ``start``.

        0.0 when the piece does not touch the other shape.
        """
        if other is None:
            other = 1 - index
        cutter, cuts = self.shapes[other], self.by(index, other)
        if piece.Faces:
            blades = self.images[other]
            sign = _side_of_faces(
                piece, cutter, blades, cuts, self.shared[index],
                [t for t in self.traces if t.cutter == other])
            inside_out = sum(s.Volume for s in blades.Solids) < 0
            return -sign if inside_out else sign
        if cutter.Faces:
            return _side_of_edges(piece, cutter, cuts)
        if start is None:
            raise GSFeatureError(
                "cannot determine sides for this cutter type")
        near = piece.distToShape(Part.Vertex(start))[0] < 1e-6
        return 1.0 if near else -1.0

    def signs(self, index, start=None, otherwise=None):
        """For every piece of one shape, its side of every other shape:
        [{other: -1, 0 or +1}].

        A piece that a cutter does not touch is on the side of the pieces
        it hangs together with once the other cuts are undone. Where these
        are on both sides, the cutter ends at another cut and says nothing
        about the piece: 0. ``otherwise(piece, other)`` tells the side of
        pieces that were never connected to one that is touched."""
        parts = self.parts(index)
        out = [{} for _ in parts]
        for other in range(len(self.shapes)):
            if other == index:
                continue
            if not parts[0].Faces and not self.shapes[other].Faces:
                own = [0.0] * len(parts)
            else:
                own = [self.side(p, index, start, other) for p in parts]
            own = [(s > 0) - (s < 0) for s in own]
            cuts = self.by(index, other)
            for group in _linked(parts, cuts):
                found = {own[k] for k in group} - {0}
                if not parts[0].Faces and not self.shapes[other].Faces:
                    holds = any(parts[k].distToShape(Part.Vertex(start))[0]
                                < 1e-6 for k in group)
                    found = {1 if holds else -1}
                elif not found and otherwise:
                    lean = sum(otherwise(parts[k], other) for k in group)
                    found = {1 if lean >= 0 else -1}
                for k in group:
                    out[k][other] = found.copy().pop() \
                        if len(found) == 1 else own[k]
        return out


def _linked(parts, cuts):
    """Groups of pieces (by index) that hang together outside cuts."""
    groups = []
    for k, piece in enumerate(parts):
        links = [s for s in _links(piece) if s not in cuts]
        mine, known, others = [k], Known(links), []
        for members, seen in groups:
            if any(s in seen for s in links):
                mine = members + mine
                for s in seen:
                    if s not in known:
                        known.add(s)
            else:
                others.append((members, seen))
        groups = others + [(mine, known)]
    return [members for members, _seen in groups]


class NotCutThrough(GenSurfError):
    """The cutter leaves the element in one piece.

    ``short`` is how far the cut stops from the element's border, in mm;
    0.0 when they do not meet at all; None when it cannot be told.
    """

    def __init__(self, short=None):
        super().__init__(
            "not-cut-through",
            "the cutter does not go all the way through the element: "
            + self.describe_gap(short))
        self.short = short

    @staticmethod
    def describe_gap(short):
        if short is None:
            return "a cut that stops inside a surface cannot divide it"
        if short == 0.0:
            return "they do not cross"
        return Words("the cut stops {:.3g} mm before the border", short)


def _shortfall(mine, element, cuts):
    """How far a cut that stops inside the element is from its border."""
    if not element.Faces or element.Solids:
        return None
    lines = [e for e in mine.Edges if e in cuts]
    if not lines:
        return 0.0
    ends = []   # [vertex, how many cut edges end there]
    for line in lines:
        for vertex in line.Vertexes:
            for entry in ends:
                if entry[0].isSame(vertex):
                    entry[1] += 1
                    break
            else:
                ends.append([vertex, 1])
    try:
        border = Part.makeCompound(free_boundary_edges(element))
    except GSFeatureError:   # closed surface: no border
        return None
    gaps = [vertex.distToShape(border)[0]
            for vertex, uses in ends if uses == 1]
    worst = max(gaps, default=0.0)
    return worst if worst > 1e-6 else None


# -- sides ----------------------------------------------------------------


def on_face(face, edge):
    """(u, v) of the middle of one of a face's own edges."""
    found = face.curveOnSurface(edge)
    if found is None:
        first, last = edge.ParameterRange
        return face.Surface.parameter(edge.valueAt((first + last) / 2.0))
    curve, first, last = found
    point = curve.value((first + last) / 2.0)
    return point.x, point.y


def inward(face, edge):
    """(face normal, unit direction into the face) at the middle of one
    of its edges, or None when it cannot be told."""
    first, last = edge.ParameterRange
    u, v = on_face(face, edge)
    normal = face.normalAt(u, v)
    across = normal.cross(edge.tangentAt((first + last) / 2.0))
    if across.Length < 1e-9:
        return None
    across.normalize()
    # the same direction in the face's own parameters
    du, dv = face.derivative1At(u, v)
    uu, uv, vv = du.dot(du), du.dot(dv), dv.dot(dv)
    det = uu * vv - uv * uv
    if det < 1e-18:
        return None
    pu, pv = across.dot(du), across.dot(dv)
    su, sv = (pu * vv - pv * uv) / det, (pv * uu - pu * uv) / det
    step = edge.Length * _STEP
    for _try in range(4):
        ahead = face.isPartOfDomain(u + su * step, v + sv * step)
        behind = face.isPartOfDomain(u - su * step, v - sv * step)
        if ahead != behind:
            return normal, across if ahead else across.negative()
        step /= 10.0
    return None


def _closest_normal(cutter, point):
    """(foot, normal) of the cutter's face closest to a point: a search,
    slow on dense surfaces."""
    vertex = Part.Vertex(point)
    faces = cutter.Faces
    face = faces[0] if len(faces) == 1 else min(
        faces, key=lambda f: f.distToShape(vertex)[0])
    u, v = face.Surface.parameter(point)
    return face.Surface.value(u, v), face.normalAt(u, v)


def _side_of_faces(piece, cutter, image, cuts, every, traces=()):
    walls = [f for f in piece.Faces
             if not (piece.Solids and all(e in every for e in f.Edges))]
    blades = [(f, Known(f.Edges)) for f in image.Faces]
    total = 0.0
    for face in walls:
        for edge in face.Edges:
            if edge not in cuts or edge.Length < 1e-7:
                continue
            found = inward(face, edge)
            if found is None:
                continue
            normal, into = found
            first, last = edge.ParameterRange
            foot = edge.valueAt((first + last) / 2.0)
            trace = next((t for t in traces if edge in t.known), None)
            if trace is not None:
                line = trace.edge
                away = line.tangentAt(line.Curve.parameter(foot)) * trace.way
                lean = into.dot(normal.cross(away)) * trace.side
            elif not blades:
                line = min(cutter.Edges, key=lambda e: e.distToShape(
                    Part.Vertex(foot))[0])
                lean = into.dot(normal.cross(
                    line.tangentAt(line.Curve.parameter(foot))))
            else:
                # a solid also has lids there, which lie in this very face:
                # the face that crosses it most steeply tells the side
                lean = max((into.dot(blade.normalAt(*on_face(blade, edge)))
                            for blade, known in blades if edge in known),
                           key=abs, default=0.0)
                if abs(lean) < _GRAZING:  # tangent: look a step further
                    beside = foot + into * (edge.Length * _STEP)
                    beside = face.Surface.value(
                        *face.Surface.parameter(beside))
                    base, direction = _closest_normal(cutter, beside)
                    lean = (beside - base).dot(direction) / max(
                        (beside - foot).Length, 1e-12)
            total += edge.Length * lean
    return total


def _side_of_edges(piece, cutter, cuts):
    total = 0.0
    for edge in piece.Edges:
        first, last = edge.ParameterRange
        for end, back in ((first, 1.0), (last, -1.0)):
            foot = edge.valueAt(end)
            if not any(v in cuts and (v.Point - foot).Length < 1e-4
                       for v in edge.Vertexes):
                continue
            beside = edge.valueAt(end + back * _STEP * (last - first))
            base, direction = _closest_normal(cutter, beside)
            away = beside - base
            if away.Length > 1e-12:
                total += away.dot(direction) / away.Length
    return total
