"""Corners of the rails, for sweeps whose section needs the rail's
direction (tubes, arcs of a radius, conics, angled rules).

On both sides of a corner such a sweep has a different section plane, so
its two legs overlap inside the bend and leave a gap outside. Two joints:

  * Mitred: both legs run on straight past the corner and are cut by the
    plane halfway between their section planes. The cuts are the same
    curve when both legs are straight there. Next to a curved leg a tube
    is cut by the surface equally far from both rails instead, and one
    whose radius changes by the surface equally near to both tubes; drafted
    strips where they meet; other sections by each other.
  * Rounded (tubes): the legs stop at the corner, are cut inside the
    bend, and a piece of a sphere closes the outside.

A corner where neither gives one connected surface is left open, and
sweep() reports it.
"""

import math

import Part

from .base import (GSFeatureError, KERNEL_ERRORS)
from .sweep_engine import _TOL, sewn

_LOOSE = 5.0 * _TOL  # edges further apart than this do not count as joined
_SHARPEST = math.radians(150.0)  # a mitre would reach 4 radii past this


class Corner:

    def __init__(self, a, b, legs, point, n1, n2, size):
        self.a, self.b = a, b  # the legs before and after it
        self.one, self.two = legs[a], legs[b]
        self.point = point
        self.n1, self.n2 = n1, n2  # normals of their section planes
        self.size = size  # largest distance from point to the section
        self.turn = n1.getAngle(n2)
        self.axis = n1.cross(n2)
        self.axis.normalize()
        self.middle = n1 + n2
        self.middle.normalize()
        self.before = self.after = 0.0  # how far the legs run on
        self.open = False


def find(rails, probes_at, normal):
    """The corners where the section planes of both legs differ."""
    corners = []
    if normal is None:
        return corners
    for a, b in rails.joints():
        one, two = rails.legs[a], rails.legs[b]
        n1, n2 = normal(one, one.end), normal(two, two.start)
        if n1 is None or n2 is None or n1.getAngle(n2) < 1e-6:
            continue  # both legs have the same section there
        if n1.getAngle(n2) > math.pi - 1e-6:
            raise GSFeatureError("the rail turns back on itself at a corner")
        point = one.points(one.end)[0]
        size = max((p - point).Length
                   for p in probes_at(one, one.end)
                   + probes_at(two, two.start))
        corner = Corner(a, b, rails.legs, point, n1, n2, size)
        corners.append(corner)
        speeds = one.speed(one.end, n1), two.speed(two.start, n2)
        if corner.turn > _SHARPEST or min(speeds) < 1e-3:
            corner.open = True
            continue
        reach = 1.15 * size * math.tan(corner.turn / 2.0)
        corner.after, corner.before = (reach / v for v in speeds)
        if not rails.steady and reach > 1e-9:
            # where the section grows, both are cut further on
            places = ((one, one.end + corner.after),
                      (two, two.start - corner.before))
            grown = [max((p - leg.points(f)[0]).Length
                         for p in probes_at(leg, f)) for leg, f in places]
            corner.size = max(size, *grown)
            reach *= corner.size / size
            reach += 1.2 * size * max(abs(x - size) for x in grown) / reach
            corner.after, corner.before = (reach / v for v in speeds)
    return corners


def join(rails, runs, corners, probes_at, tube, rounded):
    """The faces of all legs, cut at the corners. Corners that cannot be
    joined are marked open."""
    places = [(leg, _kept(rails, k)) for k, leg in enumerate(rails.legs)]
    if len(runs) == 1:  # a ring with one corner: join two halves of it
        leg = rails.legs[0]
        runs = runs[0].halves()
        places = [(leg, leg.start + (leg.end - leg.start) * f)
                  for f in (0.25, 0.75)]
        corners[0].a = 1
    middles = [probes_at(*place) for place in places]
    while True:
        faces = [run.face(any(c.open and c.b == k for c in corners),
                          any(c.open and c.a == k for c in corners))
                 for k, run in enumerate(runs)]
        extra = []
        for corner in corners:
            if corner.open:
                continue
            joined = _joined(corner, faces, middles, tube, rounded)
            if joined is None:
                corner.open = True
                break  # start again with this corner left open
            faces[corner.a], faces[corner.b] = joined[:2]
            extra += joined[2:]
        else:
            return faces + extra


def _kept(rails, k):
    """A position on a leg that no corner cuts away: halfway, or the end
    where only a value of the section turns."""
    leg = rails.legs[k]
    if leg.creased:
        return leg.start
    if rails.legs[(k + 1) % len(rails.legs)].creased:
        return leg.end
    return (leg.start + leg.end) / 2.0


def _joined(corner, faces, middles, tube, rounded):
    """[leg a, leg b (, sphere)] cut to fit at the corner, or None."""
    one, two = faces[corner.a], faces[corner.b]
    mid_one, mid_two = middles[corner.a], middles[corner.b]
    filler = [_ball(corner, tube(corner.one, corner.one.end)
                    if callable(tube) else tube)] if rounded else []
    balls = [(ball,) for ball in filler]
    tools = [(lambda: _plane(corner), False)]
    if callable(tube):
        if not rounded:
            tools = [(lambda: _equally_near(corner, tube), False)]
    elif tube:
        tools.append((lambda: _halfway(corner), False))
    elif one.Surface.UDegree == 1:  # strips
        tools.append((lambda: _plane(corner, _meeting_line(corner, one, two)),
                      True))
    for make, partly in tools:
        tool = make()
        if tool is None:
            continue
        parts = _fitted([_cut(one, tool, mid_one), _cut(two, tool, mid_two)]
                        + filler, None if partly else [(tool,)] + balls)
        if parts:
            return parts
    if rounded or callable(tube):
        return None     # two tubes only touch at some points of their cut
    return _fitted([_cut(one, two, mid_one), _cut(two, one, mid_two)],
                   [(one, two)])


def _fitted(parts, places):
    """The parts, sharing their edges, if they join without a gap; else
    None. A gap is an open edge that lies on every shape of one of the
    places. places None: joined along a part of the cut is enough (drafted
    strips can end at different heights)."""
    if None in parts:
        return None
    shape = sewn(parts, 2.0 * _TOL)
    if _closed(shape, places):
        # the sewn faces share their edges: keep them, in the same order
        return [min(shape.Faces, key=lambda f:
                    (f.CenterOfMass - part.CenterOfMass).Length)
                for part in parts]
    # sewing can mix up edges of nearly the same length: fuse instead
    try:
        pieces = parts[0].generalFuse(parts[1:], 2.0 * _TOL)[1]
    except KERNEL_ERRORS:
        return None
    parts = [[f for shape in found for f in shape.Faces]
             for found in pieces]
    if any(len(found) != 1 for found in parts):
        return None
    parts = [found[0] for found in parts]
    return parts if _closed(sewn(parts, 2.0 * _TOL), places) else None


def _cut(face, tool, middle):
    """The part of face on the leg's side of tool: the one that holds the
    section in the middle of the leg (see _kept)."""
    try:
        pieces = face.generalFuse([tool])[1][0]
    except KERNEL_ERRORS:
        return None
    for piece in (f for shape in pieces for f in shape.Faces):
        if all(piece.distToShape(Part.Vertex(p))[0] < 1e-2
               for p in middle):
            return piece
    return None


def _closed(shape, places):
    """See _fitted."""
    if shape.ShapeType != "Shell" or not shape.isValid():
        return False
    # a fuse may join edges far apart, and only note it as a tolerance
    if any(edge.Tolerance > _LOOSE for edge in shape.Edges):
        return False
    if places is None:
        return True
    uses = {}
    for face in shape.Faces:
        for wire in face.Wires:
            for edge in wire.OrderedEdges:
                key = edge.hashCode()
                uses[key] = (uses.get(key, (0,))[0] + 1, edge)
    for count, edge in uses.values():
        if count > 1 or edge.Length < 1e-6:  # shared, or a sphere's pole
            continue
        a, b = edge.FirstParameter, edge.LastParameter
        points = [Part.Vertex(edge.valueAt(a + (b - a) * i / 4.0))
                  for i in range(5)]
        if any(all(shape.distToShape(p)[0] < 1e-2
                   for shape in place for p in points)
               for place in places):
            return False
    return True


def _frame(corner):
    """(across the bend, along its axis) in the plane halfway."""
    return corner.middle.cross(corner.axis), corner.axis


def _plane(corner, along=None):
    """The plane halfway between both section planes, or the nearest one
    that holds the direction along."""
    x, y = _frame(corner)
    if along is not None:
        y = along
        x = corner.middle.cross(y)
        if x.Length < 1e-6:
            return None
        x.normalize()
    half = 1.25 * corner.size / math.cos(corner.turn / 2.0)
    return Part.Face(Part.makePolygon(
        [corner.point + x * (i * half) + y * (j * half)
         for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]))


def _meeting_line(corner, one, two):
    """Direction in which two strips cross at the corner."""
    normals = []
    for face in (one, two):
        u, v = face.Surface.parameter(corner.point)
        normals.append(face.Surface.normal(u, v))
    line = normals[0].cross(normals[1])
    if line.Length < 1e-6:  # in one plane: they meet halfway
        return corner.middle.cross(corner.axis)
    line.normalize()
    return line


def _halfway(corner, across=16, along=16):
    """The surface equally far from the rail on both sides of the corner.
    Outside the bend that is the plane halfway, since both legs run on
    straight there; inside it depends on how they curve."""
    def edges(leg, at_end):
        path, a, b = leg.spans[0]
        end = leg.end if at_end else leg.start
        way = leg.tangent(end) * (1.0 if at_end else -1.0)
        p = leg.points(end)[0]
        out = [Part.makeLine(p, p + way * (4.0 * corner.size
                                           / math.cos(corner.turn / 2.0)))]
        for k, (curve, u, v) in enumerate(path.pieces):
            lo = sum(path.lengths[:k]) / path.length
            hi = lo + path.lengths[k] / path.length
            lo, hi = max(lo, a), min(hi, b)
            if hi - lo > 1e-9:
                first, last = min(u, v), max(u, v)
                ends = []
                for f, limit in ((lo, u), (hi, v)):
                    piece, at = path.locate(f)
                    ends.append(min(max(at, first), last)
                                if piece == k else limit)
                out.append(curve.toShape(min(ends), max(ends)))
        return Part.Compound(out)

    one, two = edges(corner.one, True), edges(corner.two, False)
    x, y = _frame(corner)
    half = 1.25 * corner.size / math.cos(corner.turn / 2.0)
    grid = []
    for i in range(across + 1):
        row = []
        for j in range(along + 1):
            p = corner.point - x * (half * i / across) \
                + y * (half * (2.0 * j / along - 1.0))
            for _step in range(20):
                vertex = Part.Vertex(p)
                d1, feet1 = one.distToShape(vertex)[:2]
                d2, feet2 = two.distToShape(vertex)[:2]
                off = d1 * d1 - d2 * d2
                slope = 2.0 * (feet2[0][0] - feet1[0][0]).dot(corner.middle)
                if abs(off) < 1e-10 or abs(slope) < 1e-9:
                    break
                p = p - corner.middle * (off / slope)
            row.append(p)
        grid.append(row)
    surface = Part.BSplineSurface()
    try:
        surface.interpolate(grid)
    except KERNEL_ERRORS:
        return None
    outer = Part.Face(Part.makePolygon(
        [corner.point + x * (i * half) + y * (j * half)
         for i, j in ((0, -1), (1, -1), (1, 1), (0, 1), (0, -1))]))
    return Part.Compound([surface.toShape(), outer])


def _equally_near(corner, radius, across=8, along=16):
    """The surface equally near to the tubes of a changing radius on both
    sides of the corner: where d^2 - r^2 is the same for both, d being the
    distance to the rail and r the radius there. Both tubes cross it, and
    their common cut lies on it."""
    def nearness(leg, p, f):
        """(d^2 - r^2, the position on the leg nearest to p)"""
        for _step in range(30):
            arm = p - leg.points(f)[0]
            way = leg.tangent(f)
            move = arm.dot(way) / leg.speed(f, way)
            f += move
            if abs(move) < 1e-13 * (leg.end - leg.start):
                break
        arm = p - leg.points(f)[0]
        return arm.dot(arm) - radius(leg, f) ** 2, f

    one, two = corner.one, corner.two
    x, y = _frame(corner)
    half = 1.25 * corner.size / math.cos(corner.turn / 2.0)
    grid = []
    # not near the middle: both tubes touch there, wherever they are cut
    outer = [0.15 + 0.85 * i / (across - 1) for i in range(across)]
    for i in [-i for i in outer[::-1]] + outer:
        row = []
        for j in range(along + 1):
            start = corner.point + x * (half * i) \
                + y * (half * (2.0 * j / along - 1.0))
            f1, f2, t, last = one.end, two.start, 0.0, None
            for _step in range(20):
                p = start + corner.middle * t
                (n1, f1), (n2, f2) = (nearness(leg, p, f) for leg, f in
                                      ((one, f1), (two, f2)))
                off = n1 - n2
                if last is None:
                    step = 1e-3 * corner.size
                elif off == last[1]:
                    break
                else:
                    step = off * (t - last[0]) / (last[1] - off)
                if abs(step) < 1e-9 * corner.size:
                    break
                last = t, off
                t += max(-half, min(half, step))
            row.append(start + corner.middle * t)
        grid.append(row)
    surface = Part.BSplineSurface()
    try:
        surface.interpolate(grid)
    except KERNEL_ERRORS:
        return None
    return surface.toShape()


def _ball(corner, radius):
    """The piece of a sphere between the ends of two tubes."""
    outside = corner.axis.cross(corner.n1).negative()
    side = corner.axis * radius
    arc = Part.Arc(corner.point + side, corner.point + outside * radius,
                   corner.point - side).toShape()
    return arc.revolve(corner.point, corner.axis,
                       math.degrees(corner.turn)).Faces[0]
