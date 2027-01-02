"""Join — assemble surfaces or curves into one element, with checks.

* Surfaces: sewn into a shell; borders up to MergingDistance apart become
  one.
* Curves: welded into wires with MergingDistance as the 3D tolerance.

Checks and options:
  * CheckConnectivity — error when the elements do not form one
    connected set (within MergingDistance);
  * CheckManifold    — error when more than two faces share an edge;
  * CheckTangency    — error when joined faces meet sharper than
    AngularThreshold;
  * Simplify         — remove redundant internal edges (removeSplitter);
  * IgnoreErroneous  — skip inputs that fail to resolve, with a warning.
"""

import math

import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   WARNING, make_feature)
from .extract import joint_angle
from .known import once
from .picks import shape_of
from .pieces import pieces
from .registry import register
from .sewing import crowded, sew


def _joints(shape):
    """(edge, its two faces) for every edge between two faces."""
    for edge in shape.Edges:
        if not edge.Degenerated:
            faces = shape.ancestorsOfType(edge, Part.Face)
            if len(faces) == 2:
                yield edge, faces


def _near(tolerance):
    """Whether two shapes are within tolerance of each other."""
    boxes = {}

    def box(shape):
        key = id(shape)
        if key not in boxes:
            boxes[key] = shape.BoundBox
            boxes[key].enlarge(tolerance)
        return boxes[key]
    return lambda a, b: box(a).intersect(box(b)) and \
        a.distToShape(b)[0] <= tolerance + 1e-9


def _one_over_another(edges, tolerance):
    """Whether two curves run along each other all the way."""
    def same(a, b):
        return all(b.distToShape(Part.Vertex(a.valueAt(
            a.FirstParameter + f * (a.LastParameter - a.FirstParameter))))[0]
            <= tolerance for f in (0.0, 0.31, 0.5, 0.77, 1.0))
    near = _near(tolerance)
    return any(near(a, b) and same(a, b) and same(b, a)
               for i, a in enumerate(edges) for b in edges[i + 1:])


class Join(GSFeature):
    TYPE_ID = "GenSurf::Join"
    HIDE_INPUTS = ("Elements",)
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Surfaces or curves to join",
         ("Face", "Shell", "Edge", "Wire"), False, True),
    )
    ADVANCED = ("CheckManifold", "IgnoreErroneous")
    LABELS = {"MergingDistance": "Close gaps up to",
              "CheckConnectivity": "Has to be in one piece",
              "CheckTangency": "Has to be smooth",
              "AngularThreshold": "Smooth up to",
              "Simplify": "Merge faces that are one",
              "CheckManifold": "At most two faces at an edge",
              "IgnoreErroneous": "Leave out what is broken"}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Join",
         "Elements to assemble", None),
        ("App::PropertyDistance", "MergingDistance", "Join",
         "Borders or ends this close to each other are joined", "0.001 mm"),
        ("App::PropertyBool", "CheckConnectivity", "Join",
         "Say so, and join nothing, when the elements do not all hang "
         "together", True),
        ("App::PropertyBool", "CheckManifold", "Join",
         "Say so, and join nothing, when more than two faces meet at one edge",
         True),
        ("App::PropertyBool", "CheckTangency", "Join",
         "Say so, and join nothing, when faces meet at a larger angle than "
         "the one below", False),
        ("App::PropertyAngle", "AngularThreshold", "Join",
         "Faces that meet at up to this angle are smooth", "0.5 deg"),
        ("App::PropertyBool", "Simplify", "Join",
         "Take out edges between faces that lie on the same surface", False),
        ("App::PropertyBool", "IgnoreErroneous", "Join",
         "Go on without elements that cannot be read", False),
    )

    def unused(self, obj):
        names = set() if obj.CheckTangency else {"AngularThreshold"}
        for linked, subs in obj.Elements or ():
            try:
                surfaces = shape_of(linked, subs[0] if subs else "").Faces
            except Exception:  # noqa: BLE001 - gone: the next one tells
                surfaces = None
            if surfaces is not None:
                return names if surfaces else {
                    "CheckManifold", "CheckTangency", "AngularThreshold",
                    "Simplify"}
        return names

    @staticmethod
    def _components(items, touch):
        """Connected components under the `touch` predicate."""
        comps = []
        for it in items:
            hits = [c for c in comps if any(touch(it, o) for o in c)]
            merged = [it]
            for c in hits:
                merged.extend(c)
                comps.remove(c)
            comps.append(merged)
        return comps

    def _tell_loose(self, obj, result):
        if not obj.CheckConnectivity:
            return
        count = len(pieces(result))
        if count > 1:
            self.report(obj, GenSurfError(
                "not-joined", Words(
                    "{} parts touch or cross, but not border to border, so "
                    "they stay separate in the result",
                    count),
                ("Elements",), severity=WARNING))

    def build(self, obj):
        faces, edges = [], []
        for entry in (obj.Elements or []):
            linked, subs = entry
            for sub in (subs if subs else ("",)):
                try:
                    shape = shape_of(linked, sub)
                    if shape.Faces:
                        faces.extend(shape.Faces)
                    elif shape.Edges:
                        edges.extend(shape.Edges)
                    else:
                        raise GSFeatureError(
                            Words("{} has no geometry to join", linked.Label))
                except Exception:
                    if not obj.IgnoreErroneous:
                        raise
                    self.report(obj, GenSurfError(
                        "input-skipped", Words(
                            "left out: {} of {}, which is gone or is no "
                            "surface and no curve",
                            sub or 'the shape',
                            linked.Label), ("Elements",), severity=WARNING))
        if faces and edges:
            raise GSFeatureError(
                "pick only surfaces or only curves: they cannot be joined "
                "with each other")
        if not faces and not edges:
            raise GSFeatureError("nothing is picked to join")

        tol = obj.MergingDistance.getValueAs("mm").Value
        faces, edges = once(faces), once(edges)

        if edges:
            if _one_over_another(edges, max(tol, 1e-7)):
                raise GenSurfError(
                    "drawn-twice", "two of the curves lie on each other; "
                    "take one of them out", ("Elements",))
            # Weld across gaps up to MergingDistance: raise the vertex
            # tolerance on working copies so MakeWire accepts near-touching
            # ends (Part.Wire alone only bridges ~1e-7).
            work = [e.copy() for e in edges]
            if tol > 1e-7:
                for e in work:
                    e.fixTolerance(tol, Part.Vertex)
            sorter = getattr(Part, "sortEdges", None)
            groups = sorter(work, tol) if sorter else \
                Part.__sortEdges__(work)
            if obj.CheckConnectivity and len(groups) > 1:
                raise GSFeatureError(
                    Words(
                        "the curves form {} chains, not one: they branch, or "
                        "there are gaps of more than {} mm",
                        len(groups), tol))
            wires = [Part.Wire(g) for g in groups]
            return wires[0] if len(wires) == 1 else \
                Part.makeCompound(wires)

        # -- surfaces ------------------------------------------------------
        if obj.CheckConnectivity:
            comps = self._components(faces, _near(tol))
            if len(comps) > 1:
                raise GSFeatureError(
                    Words(
                        "the surfaces form {} separate groups: between them "
                        "are gaps of more than {} mm",
                        len(comps), tol))

        result = sew(faces, tol)
        sewn_faces = result.Faces

        if obj.CheckManifold and (worst := crowded(result)) > 2:
            raise GSFeatureError(
                Words(
                    "{} surfaces meet at one edge, where only two can be "
                    "joined",
                    worst))

        if obj.CheckTangency:
            limit = obj.AngularThreshold.getValueAs("rad").Value + 1e-9
            worst = max((joint_angle(*pair, edge)
                         for edge, pair in _joints(result)), default=0.0)
            if worst > limit:
                raise GSFeatureError(
                    Words(
                        "the result is not smooth: two faces meet at an "
                        "angle of {:.4g}°, and at most {:.4g}° is allowed",
                        math.degrees(worst), math.degrees(limit)))

        if result.ShapeType != "Shell" and len(sewn_faces) > 1:
            if crowded(result) > 2:
                try:
                    result = Part.Shell(sewn_faces)
                except KERNEL_ERRORS:
                    pass
            self._tell_loose(obj, result)

        if obj.Simplify:
            try:
                simplified = result.removeSplitter()
                if not simplified.isNull() and simplified.Faces:
                    result = simplified
            except KERNEL_ERRORS:
                pass
        return result


def make_join(doc, name="Join"):
    return make_feature(doc, Join, name)


register(Join, make_join)
