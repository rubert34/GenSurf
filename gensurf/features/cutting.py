"""Cutting an element into connected pieces, and telling their sides.

OCC entry point: BOPAlgo_Builder via ``shape.generalFuse``. It divides
faces, edges and solids, but hands a shell, a wire or a compound back in
one container, cut or not. The pieces are therefore put together here:
faces that still share an edge the cutter does not run along belong to
the same piece, and so do edges that still share a vertex away from the
cutter.

A piece's side is read right next to the cut, not from the centre of the
piece: the centre of a U-shaped piece can lie on the other side.
"""

import Part

from .base import (GSFeatureError, GenSurfError, KERNEL_ERRORS)
from .boundary_curves import free_boundary_edges

#: how far from the cut a side is read, as a share of the cut's length
_STEP = 1e-2


class _Known:
    """A set of sub-shapes, compared by identity (orientation ignored)."""

    def __init__(self, shapes=()):
        self._table = {}
        for shape in shapes:
            self.add(shape)

    def add(self, shape):
        self._table.setdefault(shape.hashCode(), []).append(shape)

    def __contains__(self, shape):
        return any(shape.isSame(s)
                   for s in self._table.get(shape.hashCode(), ()))


def _connected(items, links_of, cuts):
    """Group items that share a link (an edge or a vertex) outside cuts."""
    groups = []   # [items, _Known links]
    for item in items:
        links = [k for k in links_of(item) if k not in cuts]
        merged, known = [item], _Known(links)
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


def _pieces(shape, cuts):
    if shape.Solids:
        return [s.reversed() if s.Volume < 0 else s for s in shape.Solids]
    if shape.Faces:
        groups = _connected(shape.Faces, lambda f: f.Edges, cuts)
    else:
        groups = _connected(shape.Edges, lambda e: e.Vertexes, cuts)
    return [_as_shape(members) for members in groups]


def cut(element, cutter, fuzzy=0.0):
    """``(pieces, cuts)``: the connected pieces of the element, and the
    edges and vertices they have in common with the cutter."""
    result, _map = Part.makeCompound([element]).generalFuse(
        [Part.makeCompound([cutter])], max(fuzzy, 1e-6))
    images = result.childShapes()
    if len(images) != 2:
        raise GSFeatureError("the cut failed")
    mine, other = images
    cuts = _Known(other.Edges + other.Vertexes)
    pieces = _pieces(mine, cuts)
    if len(pieces) <= len(_pieces(element, _Known())):
        raise NotCutThrough(_shortfall(mine, element, cuts))
    return pieces, cuts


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
        return f"the cut stops {short:.3g} mm before the border"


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


def _normal(cutter, point):
    """(foot, normal) of the cutter's face closest to a point."""
    vertex = Part.Vertex(point)
    faces = cutter.Faces
    face = faces[0] if len(faces) == 1 else min(
        faces, key=lambda f: f.distToShape(vertex)[0])
    u, v = face.Surface.parameter(point)
    return face.Surface.value(u, v), face.normalAt(u, v)


def _inside(face, edge):
    """(point on the edge, face normal there, a point of the face right
    beside it), or None when the face is too narrow to tell."""
    first, last = edge.ParameterRange
    middle = (first + last) / 2.0
    foot = edge.valueAt(middle)
    normal = face.normalAt(*face.Surface.parameter(foot))
    across = normal.cross(edge.tangentAt(middle))
    if across.Length < 1e-9:
        return None
    across.normalize()
    step = edge.Length * _STEP
    for _try in range(4):
        for way in (step, -step):
            u, v = face.Surface.parameter(foot + across * way)
            if face.isPartOfDomain(u, v):
                return foot, normal, face.Surface.value(u, v)
        step /= 10.0
    return None


def _side_of_faces(piece, cutter, cuts):
    walls = [f for f in piece.Faces
             if not (piece.Solids and all(e in cuts for e in f.Edges))]
    total = 0.0
    for face in walls:
        for edge in face.Edges:
            if edge not in cuts or edge.Length < 1e-7:
                continue
            found = _inside(face, edge)
            if found is None:
                continue
            foot, normal, beside = found
            away = beside - foot
            if away.Length < 1e-12:
                continue
            if cutter.Faces:
                base, direction = _normal(cutter, beside)
                away = beside - base if (beside - base).Length > 1e-12 \
                    else away
            else:
                line = min(cutter.Edges, key=lambda e: e.distToShape(
                    Part.Vertex(foot))[0])
                direction = normal.cross(
                    line.tangentAt(line.Curve.parameter(foot)))
            total += edge.Length * away.dot(direction) / away.Length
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
            base, direction = _normal(cutter, beside)
            away = beside - base
            if away.Length > 1e-12:
                total += away.dot(direction) / away.Length
    return total


def side(piece, cutter, cuts, start=None):
    """Which side of the cutter a piece lies on, as a sign.

    * cutter with faces: positive along the cutter's normal;
    * curve cutting a surface: positive along (surface normal x curve);
    * curve cutting a curve: positive for the piece that holds ``start``.

    0.0 when the piece does not touch the cutter.
    """
    if piece.Faces:
        return _side_of_faces(piece, cutter, cuts)
    if cutter.Faces:
        return _side_of_edges(piece, cutter, cuts)
    if start is None:
        raise GSFeatureError("cannot determine sides for this cutter type")
    return 1.0 if piece.distToShape(Part.Vertex(start))[0] < 1e-6 else -1.0
