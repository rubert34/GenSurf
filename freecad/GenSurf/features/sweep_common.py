"""Shared helpers of the four sweep operators, and the sampled-station
engine of sweep algorithm 1 (newer sweeps use sweep_engine).

Algorithm 1: the driving rail(s) are discretized into 25 synchronized
stations (index-matched, arc-length spaced); each operator constructs
its section per station (line / circle arc / conic); the stations are
joined by flat strips. Kept for sweeps saved with it.
"""

import math

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeatureError, GenSurfError, WARNING, resolve_linksub,
                   curve_wires, KERNEL_ERRORS)

STATIONS = 25


def rail_wire(link, what):
    """Resolve a link to a single connected wire."""
    shape = resolve_linksub(link)
    wires = curve_wires(shape)
    if len(wires) != 1:
        raise GSFeatureError(Words(
            "{} must be a single connected curve",
            what))
    return wires[0]


def stations(wire, n=STATIONS):
    """n arc-length-spaced points along the wire."""
    try:
        pts = wire.discretize(n)
    except KERNEL_ERRORS as err:
        raise GSFeatureError(Words("degenerate rail curve ({})", err))
    return [App.Vector(p) for p in pts]


def paired_stations(feature, obj, p_pts, name, what):
    """Stations of the rail in property name, paired with p_pts (those
    of rail 1). Algorithm 1 does not turn a rail that was drawn the other
    way, so the sweep crosses itself; say so."""
    q_pts = stations(rail_wire(getattr(obj, name), what))
    ahead = sum((p - q).Length for p, q in zip(p_pts, q_pts))
    turned = q_pts[::-1]
    if sum((p - q).Length for p, q in zip(p_pts, turned)) \
            >= ahead * (1.0 - 1e-6):
        return q_pts
    feature.report(obj, GenSurfError(
        "rail-runs-backwards",
        Words(
            "{} runs against rail 1, so the sweep crosses itself; "
            "right-click the feature and choose Upgrade to current algorithm",
            what),
        [name], severity=WARNING))
    return q_pts


_INSIDE = 1e-3    # of a leg: what still belongs to it for certain


def tangents(pts):
    """Finite-difference unit tangents along a station point list."""
    out = []
    for i in range(len(pts)):
        a = pts[i - 1] if i > 0 else pts[i]
        b = pts[i + 1] if i + 1 < len(pts) else pts[i]
        t = b - a
        if t.Length < 1e-12:
            raise GSFeatureError("rail has coincident sample points")
        t.normalize()
        out.append(t)
    return out


def support_face(link, what):
    shape = resolve_linksub(link)
    faces = [shape] if shape.ShapeType == "Face" else shape.Faces
    if not faces:
        raise GSFeatureError(Words("{} carries no surface", what))
    return faces[0]


def support_faces(link, what):
    """All the faces of a support."""
    faces = resolve_linksub(link).Faces
    if not faces:
        raise GSFeatureError(Words("{} carries no surface", what))
    return faces


def beside(leg, f, k=0):
    """The point of rail k at f, or just inside the leg where that is its
    end: there the next leg may belong to another face."""
    step = _INSIDE * (leg.end - leg.start)
    return leg.points(min(max(f, leg.start + step), leg.end - step))[k]


def face_normal_at(face, p, near=None):
    """The unit normal at the foot of a point, on a face or on the one of
    several that is nearest (to the point near, if given)."""
    if isinstance(face, list):
        spot = Part.Vertex(near or p)
        face = face[0] if len(face) == 1 else \
            min(face, key=lambda f: f.distToShape(spot)[0])
    u, v = face.Surface.parameter(p)
    n = App.Vector(face.normalAt(u, v))
    if n.Length < 1e-12:
        raise GSFeatureError(
            "the surface comes to a point there, like the tip of a cone, so "
            "no angle to it can be measured")
    n.normalize()
    return n


def rail_curve(pts):
    """B-spline through station points (an edge curve of the sweep)."""
    bs = Part.BSplineCurve()
    try:
        bs.interpolate(pts)
    except KERNEL_ERRORS as err:
        raise GSFeatureError(Words("could not fit the swept rail ({})", err))
    return bs.toShape()


def ruled_between(a_pts, b_pts):
    """Ruled surface between two synchronized rails."""
    face = Part.makeRuledSurface(rail_curve(a_pts), rail_curve(b_pts))
    if face.isNull() or not face.Faces:
        raise GSFeatureError("sweep produced no surface")
    return face


def loft_sections(wires):
    """Loft through per-station section wires. Ruled: a smooth
    (C2 ThruSections) loft through many stations overshoots between
    them; with ~25 stations the ruled join is the accurate choice."""
    try:
        result = Part.makeLoft(wires, False, True)
    except KERNEL_ERRORS as err:
        raise GSFeatureError(Words("sweep loft failed ({})", err))
    if result.isNull() or not result.Faces:
        raise GSFeatureError("sweep produced no surface")
    return result


def rotation_between(a, b):
    """The minimal rotation turning direction a onto direction b.

    Parallel and opposite directions are handled explicitly: some
    FreeCAD builds return a NaN quaternion from App.Rotation(a, b) when
    a and b are parallel but not axis-aligned."""
    a = App.Vector(a)
    b = App.Vector(b)
    if a.Length < 1e-12 or b.Length < 1e-12:
        raise GSFeatureError(
            "a direction has no length, so the profile cannot follow it")
    a.normalize()
    b.normalize()
    axis = a.cross(b)
    s, c = axis.Length, a.dot(b)
    if s < 1e-12:
        if c > 0:
            return App.Rotation()
        # opposite: a half-turn about any axis perpendicular to a
        perp = a.cross(App.Vector(1, 0, 0))
        if perp.Length < 1e-6:
            perp = a.cross(App.Vector(0, 1, 0))
        return App.Rotation(perp, 180.0)
    return App.Rotation(axis, math.degrees(math.atan2(s, c)))


def project_to_plane(q, p, n):
    """q projected into the plane through p with normal n."""
    w = q - p
    return q - n * w.dot(n)


def conic_arc(p, apex, q, rho):
    """Rational quadratic Bezier: the conic from p to q with tangents
    through the apex; rho is the conic parameter (0.5 = parabola,
    below: ellipse, above: hyperbola)."""
    rho = min(max(rho, 0.01), 0.99)
    bez = Part.BezierCurve()
    bez.increase(2)
    bez.setPoles([p, apex, q])
    bez.setWeight(2, rho / (1.0 - rho))
    return bez.toShape()
