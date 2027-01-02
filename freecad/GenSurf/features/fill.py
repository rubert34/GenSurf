"""Fill — an n-sided patch bounded by a closed loop of curves, with
per-edge continuity.

Two solvers can build the patch:

* the kernel's constrained filling (BRepOffsetAPI_MakeFilling), which
  takes each edge's support surface. Very close for Position and Tangent.
  For Curvature it is not: in tests the patch left the edge bending the
  opposite way, and its own error figures did not show it;
* the kernel's plate solver (GeomPlate), led by rows of points that carry
  each support on past the edge: one row for Tangent, two for Curvature.

Since version 2 each patch is measured against its supports
(``continuity``), the better one is kept, and what it still misses is
reported. Version 1 takes the constrained filling whenever it works.
"""

import FreeCAD as App
import Part
from Part import GeomPlate

from .base import (GSFeature, GenSurfError, GSFeatureError, WARNING,
                   resolve_linksublist, make_feature, curve_wires,
                   KERNEL_ERRORS)
from .continuity import CURVATURE, TANGENT, breaks
from .picks import shape_of, whole_of
from .registry import register

#: version 2: spacing of the rows, in edge lengths; order of the plate's
#: energy (the kernel's manual advises two more than the constraints');
#: how closely the plate becomes a B-spline surface
_REACH = 0.01
_PLATE = {"Degree": 4}
_MISSED = 1e-4  # of the size: how close the surface is to its points
_FITTED = {"Tol3d": 1e-4, "MaxDistance": 1e-4, "MaxSegments": 40,
           "MaxDegree": 8, "Continuity": "C2"}


def _fit_plane(points):
    """Best-fit plane (Newell's method) as the plate's init surface."""
    centroid = App.Vector(0, 0, 0)
    for p in points:
        centroid += p
    centroid = centroid * (1.0 / len(points))
    normal = App.Vector(0, 0, 0)
    for a, b in zip(points, points[1:] + points[:1]):
        normal.x += (a.y - b.y) * (a.z + b.z)
        normal.y += (a.z - b.z) * (a.x + b.x)
        normal.z += (a.x - b.x) * (a.y + b.y)
    if normal.Length < 1e-12:
        normal = App.Vector(0, 0, 1)
    normal.normalize()
    return Part.Plane(centroid, normal)


def _owner_face(linked, sub, edge):
    for f in whole_of(linked, sub).Faces:
        if any(edge.isSame(e) for e in f.Edges):
            return f
    raise GSFeatureError(
        "a Tangent/Curvature boundary must be an edge of a surface "
        f"({linked.Label} pick has no owning face)")


def _support_rows(edge, face, order, n=15, reach=0.02, least=0.05):
    """Constraint rows continuing the support past the edge: one row for
    tangency (G1), two following the osculating cross-section for
    curvature (G2). Rows cover the central 90% of the edge to avoid
    fighting the corner constraints."""
    from .extend_first import _osculating_continue

    eps = max(edge.Length * reach, least)
    surf = face.Surface
    rows = {1: [], 2: []}
    f0, f1 = edge.FirstParameter, edge.LastParameter
    for i in range(n):
        f = 0.05 + 0.9 * i / (n - 1)
        p = edge.valueAt(f0 + f * (f1 - f0))
        t_edge = edge.tangentAt(f0 + f * (f1 - f0))
        u, v = surf.parameter(p)
        normal = face.normalAt(u, v)
        cross = normal.cross(t_edge)
        if cross.Length < 1e-9:
            continue
        cross.normalize()
        # point away from the support interior (toward the patch)
        probe = p + cross * eps
        if face.distToShape(Part.Vertex(probe))[0] < eps * 0.5:
            cross = cross.negative()

        if order == 1:
            rows[1].append(p + cross * eps)
        else:
            # follow the support's curved cross-section outward
            q1 = _surface_point(surf, p - cross * eps)
            q2 = _surface_point(surf, p - cross * (2 * eps))
            rows[1].append(_osculating_continue([q2, q1, p], eps))
            rows[2].append(_osculating_continue([q2, q1, p], 2 * eps))

    out = []
    for pts in (rows[1], rows[2]):
        if len(pts) >= 4:
            bs = Part.BSplineCurve()
            bs.interpolate(pts)
            out.append(bs)
    return out


def _surface_point(surface, near):
    u, v = surface.parameter(near)
    return surface.value(u, v)


class Fill(GSFeature):
    TYPE_ID = "GenSurf::Fill"
    ALGO_VERSION = 2  # 2: the patch is measured, and the better one kept
    REQUIRED_LINKS = ()  # boundary may live in any of the three slots
    INPUT_SLOTS = (
        ("Boundary", "Boundary — Position (curves / sketch edges)",
         ("Edge", "Wire"), True, True),
        ("BoundaryTangent", "Boundary — Tangent (edges of a surface)",
         ("Edge",), True, True),
        ("BoundaryCurvature", "Boundary — Curvature (edges of a surface)",
         ("Edge",), True, True),
        ("PassingPoints", "Passing points (optional)",
         ("Vertex",), True, True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Boundary", "Fill",
         "Boundary curves joined with Position (G0) continuity", None),
        ("App::PropertyLinkSubList", "BoundaryTangent", "Fill",
         "Boundary edges joined tangent (G1) to their surface", None),
        ("App::PropertyLinkSubList", "BoundaryCurvature", "Fill",
         "Boundary edges joined curvature-continuous (G2)", None),
        ("App::PropertyLinkSubList", "PassingPoints", "Fill",
         "Optional points the patch must pass through", None),
    )

    @staticmethod
    def _constrained_picks(links, order):
        """Yield (edge, owner_face, order, (object name, sub-element))
        for support-bound slots."""
        for entry in links or []:
            linked, subs = entry
            for sub in (subs if subs else ("",)):
                shape = shape_of(linked, sub)
                # use the RAW edges: wrapping through Part.Wire heals
                # them and breaks the isSame ownership match below
                edges = [shape] if shape.ShapeType == "Edge" \
                    else shape.Edges
                for e in edges:
                    yield (e, _owner_face(linked, sub, e), order,
                           (linked.Name, sub))

    def _collect(self, obj):
        """(plain_edges, [(edge, support_face, order, pick)], points) or
        None while the boundary is empty."""
        plain, constrained = [], []
        for shape in resolve_linksublist(obj.Boundary or []):
            for w in curve_wires(shape):
                plain.extend(w.Edges)
        for links, order in ((obj.BoundaryTangent, 1),
                             (obj.BoundaryCurvature, 2)):
            constrained.extend(self._constrained_picks(links, order))
        if not plain and not constrained:
            App.Console.PrintWarning(
                "[GenSurf] Fill: waiting for boundary curves\n")
            return None
        points = []
        if obj.PassingPoints:
            for shape in resolve_linksublist(obj.PassingPoints):
                if shape.ShapeType != "Vertex":
                    raise GSFeatureError(
                        "passing points must be vertex picks")
                points.append(App.Vector(shape.Point))
        return plain, constrained, points

    @staticmethod
    def _check_loop(all_edges):
        sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
        groups = sorter(list(all_edges))
        if len(groups) != 1:
            raise GSFeatureError(
                f"boundary splits into {len(groups)} separate chains — "
                "it must form one connected loop")
        wire = Part.Wire(groups[0])
        if not wire.isClosed():
            raise GSFeatureError(
                "boundary is not closed — the curves must form a loop")
        return wire

    def _build_filling(self, plain, constrained, points):
        """True per-edge continuity via BRepOffsetAPI_MakeFilling."""
        mf = Part.BRepOffsetAPI.MakeFilling()
        for e in plain:
            mf.add(Constraint=e, Order=0, IsBound=True)
        for e, face, order, _pick in constrained:
            mf.add(Constraint=e, Support=face, Order=order, IsBound=True)
        for p in points:
            mf.add(p)
        mf.build()
        if not mf.isDone():
            raise GSFeatureError("filling solver did not converge")
        result = mf.shape()
        if result.isNull() or not result.Faces \
                or result.Faces[0].Area < 1e-12:
            raise GSFeatureError("fill produced no valid patch")
        return result

    @staticmethod
    def _build_plate(wire, constrained, points, version):
        """The plate solver, led by rows that continue the supports."""
        rows = []
        for e, face, order, _pick in constrained:
            rows.extend(_support_rows(e, face, order) if version < 2 else
                        _support_rows(e, face, order, reach=_REACH,
                                      least=1e-3))
        builder = GeomPlate.BuildPlateSurface(
            _fit_plane(wire.discretize(Number=100)),
            **(_PLATE if version >= 2 else {}))
        for curve in [e.Curve.trim(*e.ParameterRange) for e in wire.Edges] \
                + [r.trim(r.FirstParameter, r.LastParameter) for r in rows]:
            builder.add(GeomPlate.CurveConstraint(curve, 0))
        for p in points:
            builder.add(GeomPlate.PointConstraint(p, 0))
        try:
            builder.perform()
        except KERNEL_ERRORS as err:
            raise GSFeatureError(f"plate solver failed: {err}")
        if not builder.isDone():
            raise GSFeatureError("plate solver did not converge")
        approx = builder.surface().makeApprox(
            **(_FITTED if version >= 2 else {}))
        face = Part.Face(approx, wire)
        face.validate()  # computes the boundary pcurves
        if face.isNull() or not face.isValid() or face.Area < 1e-12:
            raise GSFeatureError("fill produced no valid patch")
        return face

    @staticmethod
    def _misses(patch, constrained):
        """[(how far past its limit, angle, curvature ratio, order, pick)]
        for the supported edges, the worst first."""
        out = []
        for e, face, order, pick in constrained:
            angle, ratio = breaks(e, face, patch.Faces[0])
            past = angle / TANGENT
            if order == 2:
                past = max(past, ratio / CURVATURE)
            out.append((past, angle, ratio, order, pick))
        return sorted(out, key=lambda miss: -miss[0])

    def _report_misses(self, obj, misses):
        """Say so where the patch is not what was asked for."""
        past = [m for m in misses if m[0] > 1.0]
        if not past:
            return
        _past, angle, ratio, order, pick = past[0]
        where = f"{obj.Document.getObject(pick[0]).Label}.{pick[1]}"
        many = f" ({len(past)} edges; the worst is {where})" \
            if len(past) > 1 else f" ({where})"
        if angle > TANGENT:
            key, text = "fill-not-tangent", \
                f"the patch meets its neighbour at {angle:.2g}° instead of " \
                "tangent"
        else:
            key, text = "fill-not-curvature", \
                "the patch is tangent, but its curvature differs from its " \
                f"neighbour's by up to {100 * ratio:.0f} %"
        self.report(obj, GenSurfError(
            key, text + many,
            sorted({"BoundaryTangent" if m[3] == 1 else "BoundaryCurvature"
                    for m in past}),
            [m[4] for m in past], WARNING))

    def build(self, obj):
        collected = self._collect(obj)
        if collected is None:
            return None  # idle: boundary not picked yet
        plain, constrained, points = collected
        wire = self._check_loop(plain + [c[0] for c in constrained])
        version = self.algo_version(obj)

        def filling():
            return self._build_filling(plain, constrained, points)

        def plate():
            return self._build_plate(wire, constrained, points, version)

        solvers = [filling, plate]
        if version >= 2 and any(c[2] == 2 for c in constrained):
            solvers.reverse()  # the likely better one first
        best, problem = None, None
        for solver in solvers:
            try:
                patch = solver()
                misses = self._misses(patch, constrained)
            except (*KERNEL_ERRORS, GSFeatureError) as err:
                problem = err
                continue
            if best is None or misses[0][0] < best[1][0][0]:
                best = patch, misses
            if version < 2 or not misses or misses[0][0] <= 1.0:
                break
        if best is None:
            raise problem if isinstance(problem, GSFeatureError) \
                else GSFeatureError(f"fill failed: {problem}")
        self._report_misses(obj, best[1])
        self._report_points(obj, best[0], points)
        return best[0]

    def _report_points(self, obj, patch, points):
        size = patch.BoundBox.DiagonalLength
        missed = [(patch.distToShape(Part.Vertex(p))[0], i)
                  for i, p in enumerate(points, 1)]
        missed = [(far, i) for far, i in missed if far > _MISSED * size]
        if missed:
            far = max(missed)[0]
            self.report(obj, GenSurfError(
                "points-missed", "the surface does not go through passing "
                f"point {', '.join(str(i) for _f, i in missed)}, by up to "
                f"{far:.3g} mm: it lies outside the boundary, or too close "
                "to it", ("PassingPoints",), severity=WARNING))


def make_fill(doc, name="Fill"):
    return make_feature(doc, Fill, name)


register(Fill, make_fill)
