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

from .base import (GSFeatureError, GenSurfError, KERNEL_ERRORS)
from .boundary_curves import free_boundary_edges

#: how far from the cut a side is read, as a share of the cut's length
_STEP = 1e-2

#: below this the two shapes are taken as tangent where they meet
_GRAZING = 1e-3


class Known:
    """A set of sub-shapes, compared by identity (orientation ignored)."""

    def __init__(self, shapes=()):
        self._table = {}
        for shape in shapes:
            self.add(shape)

    def add(self, shape):
        self._table.setdefault(shape.hashCode(), []).append(shape)

    def __iter__(self):
        return (shape for same in self._table.values() for shape in same)

    def __len__(self):
        return sum(len(same) for same in self._table.values())

    def __contains__(self, shape):
        return any(shape.isSame(s)
                   for s in self._table.get(shape.hashCode(), ()))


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


def _pieces(shape, cuts):
    if shape.Solids:
        return [s.reversed() if s.Volume < 0 else s for s in shape.Solids]
    if shape.Faces:
        groups = _connected(shape.Faces, lambda f: f.Edges, cuts)
    else:
        groups = _connected(shape.Edges, lambda e: e.Vertexes, cuts)
    return [_as_shape(members) for members in groups]


class Cut:
    """Two shapes cut by each other, in one operation.

    ``shapes`` are the two inputs, ``images`` what the cut made of them,
    ``shared[i]`` the edges and vertices of the other one's image.
    """

    def __init__(self, first, second, fuzzy=0.0):
        self.shapes = (first, second)
        result, _map = Part.makeCompound([first]).generalFuse(
            [Part.makeCompound([second])], max(fuzzy, 1e-6))
        self.images = result.childShapes()
        if len(self.images) != 2:
            raise GSFeatureError("the cut failed")
        a, b = self.images
        self.shared = (Known(b.Edges + b.Vertexes),
                       Known(a.Edges + a.Vertexes))

    def pieces(self, index=0):
        """The connected pieces of one of the two shapes."""
        element, cuts = self.shapes[index], self.shared[index]
        pieces = _pieces(self.images[index], cuts)
        if len(pieces) <= len(_pieces(element, Known())):
            raise NotCutThrough(
                _shortfall(self.images[index], element, cuts))
        return pieces

    def side(self, piece, index=0, start=None):
        """Which side of the other shape a piece lies on, as a sign.

        * cut by faces: positive along their normal (outside a solid);
        * a surface cut by a curve: positive along (surface normal x
          curve);
        * a curve cut by a curve: positive for the piece holding
          ``start``.

        0.0 when the piece does not touch the other shape.
        """
        cutter, cuts = self.shapes[1 - index], self.shared[index]
        if piece.Faces:
            blades = self.images[1 - index]
            sign = _side_of_faces(piece, cutter, blades, cuts)
            inside_out = sum(s.Volume for s in blades.Solids) < 0
            return -sign if inside_out else sign
        if cutter.Faces:
            return _side_of_edges(piece, cutter, cuts)
        if start is None:
            raise GSFeatureError(
                "cannot determine sides for this cutter type")
        near = piece.distToShape(Part.Vertex(start))[0] < 1e-6
        return 1.0 if near else -1.0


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


def _on_face(face, edge):
    """(u, v) of the middle of one of a face's own edges."""
    found = face.curveOnSurface(edge)
    if found is None:
        first, last = edge.ParameterRange
        return face.Surface.parameter(edge.valueAt((first + last) / 2.0))
    curve, first, last = found
    point = curve.value((first + last) / 2.0)
    return point.x, point.y


def _inward(face, edge):
    """(face normal, unit direction into the face) at the middle of one
    of its edges, or None when it cannot be told."""
    first, last = edge.ParameterRange
    u, v = _on_face(face, edge)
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


def _side_of_faces(piece, cutter, image, cuts):
    walls = [f for f in piece.Faces
             if not (piece.Solids and all(e in cuts for e in f.Edges))]
    blades = [(f, Known(f.Edges)) for f in image.Faces]
    total = 0.0
    for face in walls:
        for edge in face.Edges:
            if edge not in cuts or edge.Length < 1e-7:
                continue
            found = _inward(face, edge)
            if found is None:
                continue
            normal, inward = found
            first, last = edge.ParameterRange
            foot = edge.valueAt((first + last) / 2.0)
            if not blades:
                line = min(cutter.Edges, key=lambda e: e.distToShape(
                    Part.Vertex(foot))[0])
                lean = inward.dot(normal.cross(
                    line.tangentAt(line.Curve.parameter(foot))))
            else:
                # a solid also has lids there, which lie in this very face:
                # the face that crosses it most steeply tells the side
                lean = max((inward.dot(blade.normalAt(*_on_face(blade, edge)))
                            for blade, known in blades if edge in known),
                           key=abs, default=0.0)
                if abs(lean) < _GRAZING:  # tangent: look a step further
                    beside = foot + inward * (edge.Length * _STEP)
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
