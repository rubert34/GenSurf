"""Curve Fillet — an arc of given radius tangent to two curves,
optionally trimming the inputs to the tangency points.

OCC entry point: Part.ChFi2d.FilletAPI (planar fillet solver). The
fillet lies in the support plane (FilletPlane = Support plane, planar
supports only) or in the common plane of the two curves (Curves' plane,
also the fallback when no support is picked); truly non-coplanar curves
are rejected. Two curves usually admit several fillets of the same
radius (one per side pairing); Solution selects one of them, in a
stable order.
"""

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, resolve_linksub,
                   plane_from_link, make_feature, KERNEL_ERRORS)
from .registry import register


def _single_edge(shape, other, what):
    """One edge from a curve pick; for multi-edge wires, the edge nearest
    to the other element."""
    edges = shape.Edges
    if not edges:
        raise GSFeatureError(f"{what} contains no curve")
    if len(edges) == 1:
        return edges[0]
    return min(edges, key=lambda e: e.distToShape(other)[0])


class CurveFillet(GSFeature):
    TYPE_ID = "GenSurf::CurveFillet"
    REQUIRED_LINKS = ("Element1", "Element2")
    INPUT_SLOTS = (
        ("Element1", "First curve", ("Edge", "Wire"), False),
        ("Element2", "Second curve", ("Edge", "Wire"), False),
        ("Support", "Support plane (blank: curves' common plane)",
         ("Face",), True),
    )
    ENUMS = {
        "FilletPlane": ("Support plane", "Curves' plane"),
    }
    PROPERTIES = (
        ("App::PropertyEnumeration", "FilletPlane", "Curve Fillet",
         "Plane of the fillet: the support plane, or the plane the two "
         "curves share", None),
        ("App::PropertyLinkSub", "Element1", "Curve Fillet",
         "First curve", None),
        ("App::PropertyLinkSub", "Element2", "Curve Fillet",
         "Second curve", None),
        ("App::PropertyLinkSub", "Support", "Curve Fillet",
         "Planar support (Support plane mode)", None),
        ("App::PropertyDistance", "Radius", "Curve Fillet",
         "Fillet radius", "1 mm"),
        ("App::PropertyBool", "TrimElement1", "Curve Fillet",
         "Trim the first curve to the fillet", False),
        ("App::PropertyBool", "TrimElement2", "Curve Fillet",
         "Trim the second curve to the fillet", False),
        ("App::PropertyInteger", "Solution", "Curve Fillet",
         "Which of the possible fillets to keep (cycles)", 0),
    )

    def _plane(self, obj, e1, e2):
        if obj.FilletPlane == "Support plane" and obj.Support:
            planar = plane_from_link(obj.Support)
            if planar is None:
                raise GSFeatureError(
                    "fillets on curved supports are not supported yet — "
                    "the support must be planar")
            return Part.Plane(planar[0], planar[1])
        plane = Part.makeCompound([e1, e2]).findPlane()
        if plane is None:
            raise GSFeatureError(
                "the two curves are not coplanar — give a planar support "
                "or use coplanar curves")
        return Part.Plane(plane.Position, plane.Axis)

    @staticmethod
    def _solutions(e1, e2, plane, radius):
        """Distinct (arc, trim1, trim2) solutions, stably ordered."""
        dist, pairs, _info = e1.distToShape(e2)
        near = (pairs[0][0] + pairs[0][1]) * 0.5
        n = plane.Axis
        u = n.cross(App.Vector(0, 0, 1))
        if u.Length < 1e-9:
            u = n.cross(App.Vector(0, 1, 0))
        u.normalize()
        v = n.cross(u)
        r = max(radius * 2.0, dist + radius, 1e-3)

        found = []
        for du, dv in ((1, 1), (1, -1), (-1, 1), (-1, -1), (0, 0)):
            api = Part.ChFi2d.FilletAPI()
            api.init(e1.copy(), e2.copy(), plane)
            try:
                if not api.perform(radius):
                    continue
                res = api.result(near + u * (r * du) + v * (r * dv))
            except (*KERNEL_ERRORS, TypeError):
                continue
            if not (isinstance(res, (tuple, list)) and len(res) == 3):
                continue
            arc = res[0]
            if arc is None or arc.isNull() or not arc.Edges:
                continue
            curve = arc.Edges[0].Curve
            center = curve.Location \
                if isinstance(curve, (Part.Circle, Part.Ellipse)) else \
                arc.Edges[0].CenterOfMass
            if all((center - c).Length > 1e-6 for _res, c in found):
                found.append((res, center))
        return [res for res, _c in found]

    def build(self, obj):
        s1 = resolve_linksub(obj.Element1)
        s2 = resolve_linksub(obj.Element2)
        e1 = _single_edge(s1, s2, "element 1")
        e2 = _single_edge(s2, s1, "element 2")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")

        plane = self._plane(obj, e1, e2)
        solutions = self._solutions(e1, e2, plane, radius)
        if not solutions:
            raise GSFeatureError(
                f"no fillet of radius {radius} mm fits between the "
                "two curves")
        arc, trim1, trim2 = solutions[obj.Solution % len(solutions)]

        parts = [arc]
        if obj.TrimElement1 and trim1 is not None and not trim1.isNull():
            parts.insert(0, trim1)
        if obj.TrimElement2 and trim2 is not None and not trim2.isNull():
            parts.append(trim2)
        if len(parts) == 1:
            return arc
        edges = [e for p in parts for e in p.Edges]
        try:
            sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
            wires = [Part.Wire(g) for g in sorter(edges)]
            return wires[0] if len(wires) == 1 else \
                Part.makeCompound(wires)
        except KERNEL_ERRORS:
            return Part.makeCompound(edges)


def make_curve_fillet(doc, name="CurveFillet"):
    return make_feature(doc, CurveFillet, name)


register(CurveFillet, make_curve_fillet)
