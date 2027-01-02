"""Lines of files from before version 3 of Line, kept as they were.

Such a line knows its former type (``OldRule``, set by the migration). It is
built by the former rule as long as nothing is set that this rule did not
have, and until the user upgrades it.
"""

import FreeCAD as App
import Part

from .base import (GenSurfError, KERNEL_ERRORS, WARNING, direction_from_link,
                   resolve_linksub)
from .moves import unit, wrong
from .picks import shape_of

#: former types, and what each is now
NOW = {"Point-Point": "To a point or curve",
       "Point-Direction": "Along a direction",
       "Tangent to curve": "Along a direction",
       "Normal to surface": "Along a direction"}


def _corner(link):
    """The only point of a pick, or None."""
    if not link or getattr(link[0], "Shape", None) is None:
        return None
    vertexes = shape_of(link[0], *link[1][:1]).Vertexes
    return App.Vector(vertexes[0].Point) if len(vertexes) == 1 else None


def applies(proxy, obj):
    rule = getattr(obj, "OldRule", "")
    return bool(rule) and proxy.algo_version(obj) < 3 and \
        obj.LineType == NOW[rule] and not obj.Angle.Value and \
        not obj.Support and _corner(obj.From) is not None and \
        (rule != "Point-Point" or _corner(obj.To) is not None)


def span(proxy, obj):
    """(first point, direction, length or None)"""
    rule, start, link = obj.OldRule, _corner(obj.From), obj.DirectionRef
    if rule == "Point-Point":
        way = _corner(obj.To) - start
        if way.Length < 1e-12:
            raise GenSurfError("points-alike", "the two points coincide",
                               ("From", "To"))
        return start, unit(way), way.Length
    if rule == "Point-Direction":
        return start, unit(direction_from_link(link) if link
                           else obj.Direction), None
    if not link:
        raise wrong("DirectionRef", "pick the curve or the surface")
    if rule == "Normal to surface":
        face = resolve_linksub(link, expect="Face")
        u, v = face.Surface.parameter(start)
        return face.Surface.value(u, v), unit(face.normalAt(u, v)), None
    return start, _tangent(proxy, obj, resolve_linksub(link).Edges,
                           start), None


def _tangent(proxy, obj, edges, start):
    edge = min(edges, key=lambda e: e.distToShape(Part.Vertex(start))[0])
    if proxy.algo_version(obj) < 2 and not edge.isSame(edges[0]):
        edge = edges[0]
        proxy.report(obj, GenSurfError(
            "line-tangent-to-first-edge",
            "the line is tangent to the curve's first edge, not "
            "to the edge its point lies on; right-click the Line "
            "and choose Upgrade to current algorithm",
            ["DirectionRef"], severity=WARNING))
    try:
        return unit(edge.tangentAt(edge.Curve.parameter(start)))
    except KERNEL_ERRORS:
        raise wrong("From", "the point does not lie on the curve")
