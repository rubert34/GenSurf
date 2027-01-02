"""Revolve — a profile turned about an axis into an open surface.

OCC entry point: BRepPrimAPI_MakeRevol via ``shape.revolve(base, axis,
angle)`` on an edge/wire profile.

The axis comes from a picked reference: any straight edge, or an
origin/datum axis object (App::Line). AngleFwd/AngleRev sweep either way
around the axis, like Extrude's two lengths.

A profile may touch the axis, and then gives a surface for each part between
two such places. It may not go on beyond the axis: both sides of it would be
turned over the same space.
"""

import Part

from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   resolve_linksub, make_feature, curve_wires, axis_from_link)
from .registry import register

_ON = 1e-7  # mm: this near to the axis is on it


class RevolvedSurface(GSFeature):
    TYPE_ID = "GenSurf::RevolvedSurface"
    REQUIRED_LINKS = ("Profile", "AxisRef")
    INPUT_SLOTS = (
        ("Profile", "Profile curve or sketch", ("Edge", "Wire"), False),
        ("AxisRef", "Axis: straight edge or datum axis", ("Edge",),
         False),
    )
    LABELS = {"AngleFwd": "Angle", "AngleRev": "Angle, other way"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Profile", "Revolve",
         "Edge or wire profile to revolve", None),
        ("App::PropertyLinkSub", "AxisRef", "Revolve",
         "Straight edge or datum axis to revolve around", None),
        ("App::PropertyAngle", "AngleFwd", "Revolve",
         "How far it turns around the axis; 360° is all the way", "360 deg"),
        ("App::PropertyAngle", "AngleRev", "Revolve",
         "How far it turns the opposite way from the profile", "0 deg"),
    )

    def build(self, obj):
        profile = resolve_linksub(obj.Profile)
        wires = curve_wires(profile)
        base, direction = axis_from_link(obj.AxisRef)
        if direction.Length < 1e-12:
            raise GSFeatureError("the axis has no length")
        direction.normalize()

        fwd = obj.AngleFwd.getValueAs("deg").Value
        rev = obj.AngleRev.getValueAs("deg").Value
        total = min(fwd + rev, 360.0)
        if total < 1e-9:
            raise GSFeatureError("the two angles together must be larger "
                                 "than zero")

        results = []
        for wire in wires:
            start = wire
            if abs(rev) > 1e-12:  # any non-zero AngleRev, either sign
                start = wire.copy()
                start.rotate(base, direction, -rev)
            results += _turned(start, base, direction, total)
        if not any(r.Faces for r in results):
            raise GenSurfError(
                "profile-on-axis", "the profile lies on the axis, so turning "
                "it gives no surface", ("Profile", "AxisRef"))
        return results[0] if len(results) == 1 else Part.makeCompound(results)


def _turned(wire, base, way, angle):
    """The surfaces that a wire gives."""
    try:
        surface = wire.revolve(base, way, angle)
    except KERNEL_ERRORS:
        surface = None
    if surface is not None and surface.isValid():
        return [surface]
    if wire.distToShape(_axis_beside(wire, base, way))[0] < _ON:
        off = [_off_axis(p, base, way) for p in wire.discretize(
            Number=max(200, 20 * len(wire.Edges)))]
        side = max(off, key=lambda o: o.Length)
        if min(o.dot(side) for o in off) < -_ON * side.Length:
            raise GenSurfError(
                "profile-crosses-axis", "the profile crosses the axis: keep "
                "the part on one side of it (Cut GS)", ("Profile", "AxisRef"))
        parts = _between_touches(wire, base, way)
        if len(parts) > 1:
            return [surface for part in parts
                    for surface in _turned(part, base, way, angle)
                    if surface.Faces]   # none from a part on the axis
    if surface is None:
        raise GenSurfError(
            "not-turned", "this profile cannot be turned about this axis",
            ("Profile", "AxisRef"))
    return [surface]


def _off_axis(point, base, way):
    """From the axis to a point, square to the axis."""
    out = point - base
    return out - way * out.dot(way)


def _axis_beside(wire, base, way):
    """The part of the axis beside a wire."""
    heights = [(v - base).dot(way) for v in (
        wire.BoundBox.getPoint(i) for i in range(8))]
    return Part.makeLine(base + way * (min(heights) - 1.0),
                         base + way * (max(heights) + 1.0))


def _between_touches(wire, base, way):
    """The wire in parts, cut at its vertices on the axis."""
    edges, corners = wire.OrderedEdges, wire.OrderedVertexes
    on = [_off_axis(v.Point, base, way).Length < _ON for v in corners]
    if wire.isClosed():     # begin at a place on the axis
        first = next((i for i, touches in enumerate(on) if touches), 0)
        edges, on = edges[first:] + edges[:first], on[first:] + on[:first]
    parts = [[]]
    for edge, touches in zip(edges, on):
        if touches and parts[-1]:
            parts.append([])
        parts[-1].append(edge)
    return [Part.Wire(part) for part in parts]


def make_revolved_surface(doc, name="Revolve"):
    return make_feature(doc, RevolvedSurface, name)


register(RevolvedSurface, make_revolved_surface)
