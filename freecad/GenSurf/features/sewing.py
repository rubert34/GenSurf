"""Surfaces that meet, joined into shells, and curves into wires.

The kernel sews borders that are closer than a millionth of a millimetre,
whatever tolerance it is given. Wider gaps are closed by a union that takes
close borders for the same one; each face has to come out of it in one piece.
"""

import Part

from .base import KERNEL_ERRORS
from .known import Known

#: what the kernel sews by itself
CLOSE = 1e-6
#: mm: gaps that are closed unless the user says otherwise
USUAL = 1e-3
_PLACES = tuple((i + 0.5) / 9 for i in range(9))


def border(shape):
    """The edges that only one face has, and that face only once: not the
    seam of a tube, not the point at the pole of a ball."""
    seen, often = Known(), Known()
    for face in shape.Faces:
        for edge in face.Edges:
            if edge.Degenerated or edge.isSeam(face) or edge in seen:
                often.add(edge)
            seen.add(edge)
    return [edge for edge in seen if edge not in often]


def crowded(shape):
    """The largest number of faces on one edge."""
    count = {}
    for face in shape.Faces:
        for edge in face.Edges:
            same = count.setdefault(edge.hashCode(), [])
            for entry in same:
                if entry[0].isSame(edge):
                    entry[1] += 1
                    break
            else:
                same.append([edge, 1])
    return max((n for same in count.values() for _e, n in same), default=1)


def _gaps(edges, tolerance):
    """(the widest gap up to tolerance, the edges beside gaps) between the
    borders."""
    boxes = []
    for edge in edges:
        box = edge.BoundBox
        box.enlarge(tolerance)
        boxes.append(box)
    widest, beside = 0.0, Known()
    for i, edge in enumerate(edges):
        near = [other for j, other in enumerate(edges)
                if j != i and boxes[i].intersect(boxes[j])]
        if not near:
            continue
        first, last = edge.ParameterRange
        for share in _PLACES:
            place = Part.Vertex(edge.valueAt(first + share * (last - first)))
            for other in near:
                gap = other.distToShape(place)[0]
                if gap <= tolerance:
                    widest = max(widest, gap)
                    beside.add(edge)
                    beside.add(other)
    return widest, beside


def _whole(faces):
    sewn = Part.makeCompound(faces)
    sewn.sewShape()
    if len(sewn.Shells) == 1 and len(sewn.Shells[0].Faces) == len(faces):
        return sewn.Shells[0]
    return sewn


def _united(faces, width):
    """The faces with borders up to width apart counted as the same, or
    None where a face does not stay in one piece."""
    try:
        _all, parts = faces[0].generalFuse(faces[1:], width)
    except KERNEL_ERRORS:
        return None
    parts = [face for part in parts for p in part for face in p.Faces]
    if len(parts) != len(faces) or not all(p.isValid() for p in parts) or \
            any(abs(p.Area - f.Area) > 0.1 * f.Area
                for p, f in zip(parts, faces)):
        return None
    return parts


def facing_out(solid):
    """The solid with its skin facing outwards. The skin is turned and not
    the solid: fillets on a solid that is turned itself come out wrong."""
    shells = solid.Shells
    if solid.Volume < 0:
        shells = [shell.reversed() for shell in shells]
    elif solid.Orientation == "Forward":
        return solid
    return Part.makeSolid(Part.makeCompound(shells))


def chained(edges, tolerance):
    """The wires that curves form whose ends are up to tolerance apart."""
    wires = []
    for chain in Part.sortEdges(edges, tolerance):
        try:
            wire = Part.Wire(chain)
        except KERNEL_ERRORS:
            wire = None
        # the kernel leaves out what it cannot connect, and does not say so
        if wire is None or len(wire.Edges) < len(chain) or \
                _almost_closed(wire, tolerance):
            # one point for both sides of each gap
            chain = [edge.copy() for edge in chain]
            for edge in chain:
                edge.fixTolerance(tolerance, Part.Vertex)
            wire = Part.Wire(chain)
        wires.append(wire)
    return wires


def _almost_closed(wire, tolerance):
    if wire.isClosed() or wire.Length < 10.0 * tolerance:
        return False
    ends = wire.OrderedVertexes
    return (ends[0].Point - ends[-1].Point).Length <= tolerance


def sew(faces, tolerance=USUAL):
    """One shell where the faces all hang together, otherwise a compound of
    the shells and faces. Borders up to tolerance apart become one."""
    faces = list(faces)
    sewn = _whole(faces)
    if len(faces) < 2 or tolerance <= CLOSE:
        return sewn
    gap, beside = _gaps(border(sewn), tolerance)
    if not beside:
        return sewn
    faces = sewn.Faces
    at = [i for i, face in enumerate(faces)
          if any(edge in beside for edge in face.Edges)]
    if len(at) < 2:
        return sewn
    for width in (min(1.5 * gap + CLOSE, tolerance), tolerance):
        parts = _united([faces[i] for i in at], width)
        if parts is None:
            continue
        joined = list(faces)
        for i, part in zip(at, parts):
            joined[i] = part
        joined = _whole(joined)
        if len(border(joined)) < len(border(sewn)):
            return joined
    return sewn
