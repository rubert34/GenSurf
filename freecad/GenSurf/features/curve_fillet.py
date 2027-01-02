"""Curve Fillet — an arc of given radius tangent to two curves,
optionally trimming the inputs to the tangency points.

The circle is found by touching.py (algorithm 1: Part.ChFi2d.FilletAPI, a
solver of the kernel's that can miss the curves). The
fillet lies in the support plane (FilletPlane = Support plane, planar
supports only) or in the common plane of the two curves (Curves' plane,
also the fallback when no support is picked); truly non-coplanar curves
are rejected. Two curves usually admit several fillets of the same
radius (one per side pairing); Solution selects one of them, in a
stable order.
"""

import math

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   make_feature, plane_from_link, resolve_linksub)
from .registry import register
from .touching import Plane, Seen, turned, with_radius


_TOUCH = 1e-4   # mm: how closely the arc meets both curves


def _single_edge(shape, other, what):
    """One edge from a curve pick; for multi-edge wires, the edge nearest
    to the other element."""
    edges = shape.Edges
    if not edges:
        raise GSFeatureError(Words("{} contains no curve", what))
    if len(edges) == 1:
        return edges[0]
    return min(edges, key=lambda e: e.distToShape(other)[0])


def _rest(shape, used, trimmed, arc):
    """The other edges of a curve, on the side of the fillet that is
    kept."""
    others = [e for e in shape.Edges if not e.isSame(used)]
    if not others:
        return []
    ends = [v.Point for v in trimmed.Vertexes]
    met = [v.Point for v in arc.Vertexes]
    free = [p for p in ends if all(p.distanceToPoint(q) > _TOUCH
                                   for q in met)]
    out, grew = [], True
    while grew:     # edge by edge, away from the fillet
        grew = False
        for edge in others:
            tips = [v.Point for v in edge.Vertexes]
            if any(p.distanceToPoint(q) < _TOUCH
                   for p in free for q in tips):
                out.append(edge)
                others.remove(edge)
                free += tips
                grew = True
                break
    return out


class CurveFillet(GSFeature):
    TYPE_ID = "GenSurf::CurveFillet"
    ALGO_VERSION = 2    # 2: own solver
    REQUIRED_LINKS = ("Element1", "Element2")
    INPUT_SLOTS = (
        ("Element1", "First curve", ("Edge", "Wire"), False),
        ("Element2", "Second curve", ("Edge", "Wire"), False),
        ("Support", "Plane of the fillet (else the curves' own)",
         ("Face",), True),
    )
    ENUMS = {
        "FilletPlane": ("Support plane", "Curves' plane"),
    }
    LABELS = {"FilletPlane": "Lies in", "TrimElement1": "Trim first curve",
              "TrimElement2": "Trim second curve"}
    PROPERTIES = (
        ("App::PropertyEnumeration", "FilletPlane", "Curve Fillet",
         "The plane that is picked, or the one that both curves lie in", None),
        ("App::PropertyLinkSub", "Element1", "Curve Fillet",
         "First curve", None),
        ("App::PropertyLinkSub", "Element2", "Curve Fillet",
         "Second curve", None),
        ("App::PropertyLinkSub", "Support", "Curve Fillet",
         "Planar support (Support plane mode)", None),
        ("App::PropertyDistance", "Radius", "Curve Fillet",
         "Fillet radius", "1 mm"),
        ("App::PropertyBool", "TrimElement1", "Curve Fillet",
         "Cut the first curve off at the fillet, and join it", False),
        ("App::PropertyBool", "TrimElement2", "Curve Fillet",
         "Cut the second curve off at the fillet, and join it", False),
        ("App::PropertyInteger", "Solution", "Curve Fillet",
         "Which of the fillets that fit to keep, counted from 0", 0),
    )

    def _plane(self, obj, e1, e2):
        if obj.FilletPlane == "Support plane" and obj.Support:
            planar = plane_from_link(obj.Support)
            if planar is None:
                raise GSFeatureError(
                    "the fillet can only lie in a plane: pick a plane or a "
                    "flat face")
            return Part.Plane(planar[0], planar[1])
        plane = Part.makeCompound([e1, e2]).findPlane()
        if plane is None:
            raise GSFeatureError(
                "the two curves do not lie in one plane: pick a plane for "
                "the fillet")
        return Part.Plane(plane.Position, plane.Axis)

    @staticmethod
    def _solutions(e1, e2, plane, radius):
        """Distinct (arc, trim1, trim2) solutions, stably ordered."""
        flat = Plane(plane.Position, plane.Axis)
        seen = [Seen(edge, flat) for edge in (e1, e2)]
        out = []
        for circle in with_radius(*seen, radius):
            spokes = [curve.along(t)[0] - circle.centre
                      for curve, t in zip(seen, circle.at)]
            angles = [math.atan2(y, x) for x, y in spokes]
            turn = (angles[1] - angles[0] + math.pi) % (2 * math.pi) \
                - math.pi
            if abs(turn) < 1e-9 or abs(turn) > math.pi - 1e-9:
                continue    # the curves touch, or run side by side
            whole = Part.Circle(flat.place(circle.centre), flat.normal,
                                radius)
            whole.XAxis = flat.place(circle.centre + np.array((1.0, 0.0))) \
                - flat.place(circle.centre)
            a, b = (angles[0], angles[0] + turn) if turn > 0 else \
                (angles[1], angles[1] - turn)
            arc = whole.toShape(a, b)
            trims = []
            for k, (edge, curve, t) in enumerate(zip((e1, e2), seen,
                                                     circle.at)):
                # the part that runs into the arc, or out of it
                into = turned(spokes[k]) * (turn if k == 0 else -turn)
                before = curve.along(t)[1] @ into > 0
                a, b = (curve.first, t) if before else (t, curve.last)
                trims.append(edge.Curve.toShape(a, b) if b - a > 1e-9 * (
                    curve.last - curve.first) else None)
            out.append((arc, *trims))
        return out

    @staticmethod
    def _solutions_v1(e1, e2, plane, radius):
        """The same with the kernel's solver (algorithm 1), which can miss
        the curves."""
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

    def unused(self, obj):
        return set() if obj.FilletPlane == "Support plane" else {"Support"}

    def build(self, obj):
        s1 = resolve_linksub(obj.Element1)
        s2 = resolve_linksub(obj.Element2)
        e1 = _single_edge(s1, s2, "element 1")
        e2 = _single_edge(s2, s1, "element 2")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")

        plane = self._plane(obj, e1, e2)
        for name, edge in (("first", e1), ("second", e2)):
            far = max(abs((edge.valueAt(edge.FirstParameter + f * (
                edge.LastParameter - edge.FirstParameter)) - plane.Position)
                .dot(plane.Axis)) for f in (0.0, 0.3, 0.7, 1.0))
            if far > _TOUCH and self.algo_version(obj) >= 2:
                raise GenSurfError(
                    "curve-off-plane", Words(
                        "the {} curve leaves the plane of the fillet, by up "
                        "to {:.4g} mm: an arc cannot touch it there",
                        name, far), ("Element1" if name == "first" else
                                       "Element2", "Support"))
        solve, rest = self._solutions, _rest
        if self.algo_version(obj) < 2:
            solve, rest = self._solutions_v1, lambda *_any: []
        solutions = solve(e1, e2, plane, radius)
        if not solutions:
            raise GenSurfError(
                "fillet-no-room", Words(
                    "no fillet of radius {:g} mm touches both curves",
                    radius), ("Radius",))
        arc, trim1, trim2 = solutions[obj.Solution % len(solutions)]

        parts = [arc]
        if obj.TrimElement1 and trim1 is not None and not trim1.isNull():
            parts.insert(0, trim1)
            parts += rest(s1, e1, trim1, arc)
        if obj.TrimElement2 and trim2 is not None and not trim2.isNull():
            parts.append(trim2)
            parts += rest(s2, e2, trim2, arc)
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
