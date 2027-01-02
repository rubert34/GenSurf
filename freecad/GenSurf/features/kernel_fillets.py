"""The kernel's own fillets and chamfers, and what is new in them.

Whether the kernel manages one depends on the size of the model, with
everything else in proportion: an edge of 8 to 15 mm takes no radius that
changes, one of 20 mm does; and below a few tenths of a millimetre its fixed
tolerances get in the way. So what it refuses is tried again larger.

Where edges meet in a way it does not know, it may give back a valid solid
with a face that runs far out of the model. That is not taken for a result.

It also works on the very shape it is given: it may leave a corner of that
with a tolerance as large as the model, and whatever is built on it later
comes out wrong, without a word. ``unharmed`` puts that right.

Where three edges of curved faces meet, it fills the corner with a patch
that touches its border and sags inside, by some percent of the radius. The
ball that rolls there leaves a piece of itself: that is put in instead.
"""

import math

import FreeCAD as App
import Part
import numpy as np
from Part import ShapeFix

from .base import KERNEL_ERRORS

_LARGER = 3.0
_USUAL = 100.0      # mm: edges of this length are no problem
_ON_BALL = 3e-4     # of the radius: as far as a border may be from the ball


def inner_point(face):
    """A point inside the borders of face, near the middle."""
    u1, u2, v1, v2 = face.ParameterRange
    shares = (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9, 0.04, 0.96)
    for reach in range(1, len(shares) + 1):
        for i in range(reach):
            for a, b in ((shares[i], shares[reach - 1]),
                         (shares[reach - 1], shares[i])):
                u, v = u1 + (u2 - u1) * a, v1 + (v2 - v1) * b
                if face.isPartOfDomain(u, v):
                    return face.valueAt(u, v)
    return face.CenterOfMass


def new_faces(shape, filleted, ball):
    """Indices of the faces of filleted that are not part of shape."""
    skin = Part.makeCompound(shape.Faces)
    return [i for i, face in enumerate(filleted.Faces)
            if skin.distToShape(Part.Vertex(inner_point(face)))[0]
            > 1e-5 * ball]


def unharmed(shape, make):
    """What make(shape) gives, with the corners of shape as exact as they
    were; those that the result has in common with it as exact as their
    edges need."""
    before = [(vertex, vertex.Tolerance) for vertex in shape.Vertexes]
    try:
        out = make(shape)
    except KERNEL_ERRORS:
        for vertex, tolerance in before:
            vertex.fixTolerance(tolerance)
        raise
    loose = [(vertex, tolerance) for vertex, tolerance in before
             if vertex.Tolerance > 1.001 * tolerance]
    if not loose:
        return out
    good = out is not None and not out.isNull() and out.isValid()
    edges = shape.Edges + (out.Edges if good else [])
    as_left = [(vertex, vertex.Tolerance) for vertex, _tolerance in loose]
    for vertex, tolerance in loose:
        vertex.fixTolerance(max(tolerance, 1.01 * _farthest(vertex, edges)))
    if good and not out.isValid():
        for vertex, tolerance in as_left:
            vertex.fixTolerance(tolerance)
        out = out.copy()    # it keeps them, the given shape does not
        for vertex, tolerance in before:
            vertex.fixTolerance(tolerance)
    return out


def _farthest(vertex, edges):
    """How far the ends of the edges that meet in a vertex are from it."""
    far = 0.0
    for edge in edges:
        ends = edge.Vertexes
        if edge.Degenerated or not any(end.isSame(vertex) for end in ends):
            continue
        places = [edge.valueAt(t) for t in edge.ParameterRange]
        # a closed edge has the same corner at both ends
        pick = min if len(ends) > 1 else max
        far = max(far, pick((p - vertex.Point).Length for p in places))
    return far


def strays(shape, made, size):
    """Does a new face go further away from shape than a fillet or chamfer
    of this size can?"""
    skin = Part.makeCompound(shape.Faces)
    for i in new_faces(shape, made, size):
        face = made.Faces[i]
        u1, u2, v1, v2 = face.ParameterRange
        places = [vertex.Point for vertex in face.Vertexes]
        for a in (0.02, 0.25, 0.5, 0.75, 0.98):
            for b in (0.02, 0.25, 0.5, 0.75, 0.98):
                u, v = u1 + a * (u2 - u1), v1 + b * (v2 - v1)
                if face.isPartOfDomain(u, v):
                    places.append(face.valueAt(u, v))
        if any(skin.distToShape(Part.Vertex(p))[0] > 1.05 * size
               for p in places):
            return True
    return False


def at_any_size(shape, length, size, make, check=True):
    """What make(shape, factor) gives, for shape or, where that fails, for
    a larger copy; None if none is good. length: of the edges; size: of the
    fillet; check: whether it has to be valid and near the shape."""
    for factor in (1.0, _LARGER, max(_USUAL / length, _LARGER ** 2)):
        try:
            out = unharmed(
                shape if factor == 1.0 else shape.scaled(factor),
                lambda there, factor=factor: make(there, factor))
        except KERNEL_ERRORS:
            continue
        if out is None or out.isNull() or not out.Faces:
            continue
        if factor != 1.0:
            out = out.scaled(1.0 / factor)
        elif not check:
            return out
        if out.isValid() and not strays(shape, out, size):
            return out
    return None


def _numbers(shape, edges):
    every = shape.Edges
    return [next(i for i, e in enumerate(every) if e.isSame(edge))
            for edge in edges]


def rounded(shape, edges, radius, check=True, balls=True):
    """shape with a round fillet, or None. balls: with a piece of a ball in
    each corner that has one."""
    at = _numbers(shape, edges)
    out = at_any_size(
        shape, sum(e.Length for e in edges), radius,
        lambda there, factor: there.makeFillet(
            factor * radius, [there.Edges[i] for i in at]), check)
    return with_balls(out, radius) if balls and out is not None else out


def with_balls(filleted, radius, smaller=False):
    """The shape with a piece of a ball for each patch whose border lies on
    one of this radius, or smaller."""
    swaps = []
    for face in filleted.Faces:
        if not isinstance(face.Surface, Part.BSplineSurface) or \
                face.Area > 4 * math.pi * radius ** 2:
            continue
        try:
            new = _ball_piece(face, radius, smaller)
        except KERNEL_ERRORS:
            continue
        if new is not None:
            swaps.append((face, new))
    if not swaps:
        return filleted
    out = filleted.replaceShape(swaps)
    return out if out.isValid() else filleted


def _ball_piece(face, radius, smaller):
    """What the border of a face cuts out of a ball, if it lies on one."""
    edges = [edge for edge in face.OuterWire.OrderedEdges
             if not edge.Degenerated]
    if len(face.Wires) != 1 or len(edges) < 3:
        return None
    places = np.array([tuple(p) for e in edges for p in e.discretize(9)])
    start = places.mean(axis=0)
    places = (places - start) / radius
    found, _rest, rank, _sizes = np.linalg.lstsq(
        np.column_stack((2 * places, np.ones(len(places)))),
        (places ** 2).sum(axis=1), rcond=1e-9)
    off = np.linalg.norm(places - found[:3], axis=1)
    size = (off.min() + off.max()) / 2 if smaller else 1.0
    if rank < 4 or size > 1 + _ON_BALL or \
            np.abs(off - size).max() > _ON_BALL * size:
        return None
    radius, found = radius * size, found / size
    centre = App.Vector(*(start + radius * found[:3]))
    # the seam and the poles away from the piece
    middle = (face.CenterOfMass - centre).normalize()
    ball = Part.Sphere()
    ball.Radius = radius
    ball.transform(App.Placement(centre, App.Rotation(
        middle, App.Vector(), App.Vector(), "XYZ")).toMatrix())
    wire, top = Part.Wire(edges), centre + middle * radius
    for border in (wire, wire.reversed()):      # which way it has to run
        mend = ShapeFix.Face(Part.Face(ball, border))
        mend.perform()
        new = mend.face()
        at = new.Surface.parameter(top)
        if new.isValid() and new.Area > 0 and new.isPartOfDomain(*at):
            if new.normalAt(*at).dot(face.normalAt(
                    *face.Surface.parameter(top))) < 0:
                new.reverse()
            return new
    return None


def bevelled(shape, edges, first, second, check=True):
    """shape with a chamfer of these two lengths, or None.

    Where an inner edge and an outer one meet, what comes out may depend on
    which edge comes first; if no order does, one is made after the other."""
    def made(order):
        at = _numbers(shape, order)
        return at_any_size(
            shape, sum(e.Length for e in order), max(first, second),
            lambda there, factor: there.makeChamfer(
                factor * first, factor * second,
                [there.Edges[i] for i in at]), check)
    out = made(edges)
    if out is None and len(edges) > 1:
        out = made(edges[::-1])
        if out is None:
            out = _one_by_one(shape, edges, first, second)
    return out


def _one_by_one(shape, edges, first, second):
    made = shape
    for edge in edges:
        low, high = edge.ParameterRange
        line = edge.Curve.toShape(low, high)
        left = [e for e in made.Edges if not e.Degenerated and all(
            line.distToShape(Part.Vertex(e.valueAt(
                e.FirstParameter + x * (e.LastParameter - e.FirstParameter)
            )))[0] < 1e-6 for x in (0.1, 0.5, 0.9))]
        if not left:    # an earlier one ran on over it
            continue
        try:
            made = unharmed(made, lambda there, left=left: there.makeChamfer(
                first, second, left))
        except KERNEL_ERRORS:
            return None
        if made.isNull() or not made.Faces:
            return None
    good = made.isValid() and not strays(shape, made, max(first, second))
    return made if good else None
