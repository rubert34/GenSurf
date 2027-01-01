"""A mesh for looking at how light runs over a surface.

The mesh that FreeCAD draws is as fine as its silhouette needs. Stripes show
the direction of the surface instead, and that is where a coarse mesh gives
kinks that the surface does not have. Here the triangles are small enough
for the direction to change little from corner to corner, and the direction
in each corner is the surface's own.
"""

import math

import FreeCAD as App
import MeshPart
import numpy as np

from .base import KERNEL_ERRORS

ANGLE = math.radians(6.0)   # between neighbouring corners
_SAG = 1e-4                 # of the size, which is between that of the
                            # face and that of the whole shape
_MANY = 100                 # faces; above that the mesh may be coarser
_FEW = 6000                 # triangles; a gentle free-form face gets more
_LINES = 40, 200            # of a grid, least and most
_TURN = math.radians(1.0)   # from line to line of it
_SIMPLE = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")
_ROUGHLY = 0.1              # their sag: the angle is what matters for them


def fine_mesh(shape, faces=0, angle=ANGLE):
    """(points, normals, triangles) of all faces, as arrays. The shape
    itself keeps the mesh it has. faces: how many there are in all that is
    shown, if that is more than this shape."""
    none = np.zeros((0, 3))
    points, normals, triangles, count = [none], [none], [none.astype(int)], 0
    if not shape.Faces:
        return none, none, none.astype(int)
    shape = shape.copy()
    size = shape.BoundBox.DiagonalLength
    coarser = max(max(len(shape.Faces), faces) / _MANY, 1.0)
    for face in shape.Faces:
        simple = face.Surface.TypeId.endswith(_SIMPLE)
        sag = math.sqrt(face.BoundBox.DiagonalLength * size) * (
            _ROUGHLY if simple else min(_SAG * coarser, _ROUGHLY))
        try:
            whole = None if simple else _grid(face, coarser)
            if whole:
                for rows, new in zip((points, normals), whole):
                    rows.append(new)
                triangles.append(whole[2] + count)
                count += len(whole[0])
                continue
            p, t = _mesh(face, sag, min(angle * math.sqrt(coarser), 0.5))
            few = _FEW / coarser
            if not simple and 0 < len(t) < few / 2:
                # as many as there is sag, about
                face = face.copy()
                p, t = _mesh(face, sag * max(len(t) / few, 0.05), angle)
        except KERNEL_ERRORS:
            continue
        if not t:
            continue
        p = np.array([tuple(q) for q in p])
        t = np.array(t, int)
        points.append(p)
        normals.append(_normals(face, p, t, size))
        triangles.append(t + count)
        count += len(p)
    return np.vstack(points), np.vstack(normals), np.vstack(triangles)


def _grid(face, coarser):
    """The same for a free-form face that is not trimmed: lines along u and
    v, which shows less than triangles of any shape. Or None."""
    surface = face.Surface
    if len(face.Wires) != 1:
        return None
    u0, u1, v0, v1 = limits = face.ParameterRange
    if abs(surface.toShape(*limits).Area - face.Area) > 1e-4 * face.Area:
        return None
    least, most = (max(int(n / math.sqrt(coarser)), 8) for n in _LINES)

    middle = (u0 + u1) / 2, (v0 + v1) / 2

    def normal(u, v):
        """A little further in where a side is but a point."""
        for share in (0.0, 1e-3, 1e-2):
            try:
                found = tuple(surface.normal(u + (middle[0] - u) * share,
                                             v + (middle[1] - v) * share))
            except KERNEL_ERRORS:
                continue
            if np.isfinite(found).all() and any(found):
                return found
        return (np.nan,) * 3

    def look(us, vs):
        normals = np.array([[normal(u, v) for v in vs] for u in us])
        return normals if np.isfinite(normals).all() else None
    rough = look(np.linspace(u0, u1, least), np.linspace(v0, v1, least))
    if rough is None:
        return None
    counts = []
    for axis in (0, 1):
        turns = np.linalg.norm(np.diff(rough, axis=axis), axis=2)
        counts.append(int(np.clip(turns.sum(axis=axis).max() / _TURN, least,
                                  most)))
    us = np.linspace(u0, u1, counts[0] + 1)
    vs = np.linspace(v0, v1, counts[1] + 1)
    normals = look(us, vs)
    if normals is None:
        return None
    points = np.array([[tuple(surface.value(u, v)) for v in vs] for u in us])
    corner = np.arange(len(us) * len(vs)).reshape(len(us), len(vs))
    a, b, c, d = (x.ravel() for x in (
        corner[:-1, :-1], corner[1:, :-1], corner[1:, 1:], corner[:-1, 1:]))
    return points.reshape(-1, 3), normals.reshape(-1, 3), np.vstack((
        np.column_stack((a, b, c)), np.column_stack((a, c, d))))


def _mesh(face, sag, angle):
    MeshPart.meshFromShape(Shape=face, LinearDeflection=sag,
                           AngularDeflection=angle)
    return face.tessellate(sag)


def _normals(face, points, triangles, size):
    """Of the surface in each corner, from its own parameters there."""
    flat = np.cross(points[triangles[:, 1]] - points[triangles[:, 0]],
                    points[triangles[:, 2]] - points[triangles[:, 0]])
    around = np.zeros_like(points)   # the triangles' own, for what is left
    for corner in range(3):
        np.add.at(around, triangles[:, corner], flat)
    surface, known = face.Surface, {}
    grid = 1e-7 * size
    for u, v in face.getUVNodes():   # not in the order of the points
        known.setdefault(_cell(surface.value(u, v), grid), (u, v))
    for i, point in enumerate(points):
        place = known.get(_cell(point, grid))
        if place is None:
            place = _near(known, point, grid)
        if place is None:   # on an edge that is not quite on the surface
            try:
                place = surface.parameter(App.Vector(*point))
            except KERNEL_ERRORS:
                continue
            if surface.value(*place).distanceToPoint(
                    App.Vector(*point)) > 1e-4 * size:
                continue
        try:
            normal = np.array(face.normalAt(*place))
        except KERNEL_ERRORS:   # the tip of a cone
            continue
        if np.isfinite(normal).all() and normal.any():
            around[i] = normal
    length = np.linalg.norm(around, axis=1)
    length[length == 0.0] = 1.0
    return around / length[:, None]


def _cell(point, grid):
    return tuple(int(round(x / grid)) for x in point)


def _near(known, point, grid):
    """The same, for a point that lies on the limit between two cells."""
    a, b, c = _cell(point, grid)
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            for k in (-1, 0, 1):
                if (a + i, b + j, c + k) in known:
                    return known[a + i, b + j, c + k]
    return None
