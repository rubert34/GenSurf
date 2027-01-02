"""Untrim — takes trims off again.

What is picked says what goes:
* a face: every trim of it, or only its holes, or only its outline;
* an edge of a hole: that hole;
* an edge of the outline: that edge. The ones next to it go on until they
  meet, or until the surface ends; the other faces stay as they are;
* a curve: what was cut off at its ends.

What a Cut or a Trim of this document took off comes back from the element
it started with. Without one, in imported files for example, free-form
surfaces and splines know their own limits; for the others they are the
furthest points of what is left.
"""

import Part

from ..words import Words, joined
from .base import (WARNING, GenSurfError, GSFeature, curve_wires,
                   make_feature)
from .extend_surface import joined as one_surface
from .picks import shape_of, whole_of
from .registry import register
from .untrim_engine import GAPS, Sheet, whole_curve, within

EVERYTHING, HOLES, OUTLINE = REMOVE = ("Everything", "Holes", "Outline")
_SAME = 1e-9
#: what cuts, and where it has its elements
_CUTTING = {"GenSurf::Split": "Element", "GenSurf::Trim": "Elements"}


class Untrim(GSFeature):
    TYPE_ID = "GenSurf::Untrim"
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Faces, edges or curves to untrim", ("Face", "Edge"),
         False, True),
    )
    ENUMS = {"Remove": REMOVE, "Gap": GAPS}
    SEGMENTED = ("Remove", "Gap")
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Untrim",
         "A face: all its trims. An edge of a hole: that hole. An edge of "
         "the outline: that edge. A curve: what was cut off its ends", None),
        ("App::PropertyEnumeration", "Remove", "Untrim",
         "From picked faces: every trim, the holes only, or the outline "
         "only", None),
        ("App::PropertyEnumeration", "Gap", "Untrim",
         "Where an edge of the outline is taken out: the edges next to it go "
         "on until they meet, or a straight line closes the gap", None),
        ("App::PropertyBool", "FullTurn", "Untrim",
         "Cylinders, cones and other round surfaces, and arcs, go all the "
         "way round", False),
    )

    #: what the last build found out, for the panel
    finding = ""

    def unused(self, obj):
        subs = [sub for _o, names in obj.Elements or () for sub in names]
        if not subs:
            return set()
        edges = [s for s in subs if s.rpartition(".")[2].startswith("Edge")]
        names = set()
        if len(edges) == len(subs):
            names.add("Remove")
        if not edges:
            names.add("Gap")
        return names

    def hides(self, obj):
        """The result takes the place of a surface or a curve, not of a
        solid."""
        solid = any(getattr(o, "Shape", None) and o.Shape.Solids
                    for o, _names in obj.Elements)
        return () if solid else ("Elements",)

    def build(self, obj):
        self.finding = ""
        notes, results, unchanged = [], [], []
        # edges of one element are taken off together
        groups = {}
        for source, names in obj.Elements:
            for sub in names or ("",):
                groups.setdefault(source.Name, (source, []))[1].append(sub)
        for source, subs in groups.values():
            edges = []
            for sub in subs:
                shape = shape_of(source, sub)
                if shape.ShapeType == "Edge" and whole_of(source, sub).Faces:
                    edges.append((shape, whole_of(source, sub)))
                elif shape.Faces:
                    for face in shape.Faces:
                        new = self._face(obj, source, face, notes)
                        results.append(new)
                        if _alike(face.Area, new.Area):
                            unchanged.append(source.Label)
                else:
                    for wire in curve_wires(shape):
                        new = self._curve(obj, source, wire, notes)
                        results.append(new)
                        if _alike(wire.Length, new.Length):
                            unchanged.append(source.Label)
            if edges:
                results.append(self._edges(obj, edges))
        if unchanged:
            self.report(obj, GenSurfError(
                "nothing-to-restore", Words(
                    "{} stays as it is: it is not trimmed, or nothing in it "
                    "tells what was cut off",
                    unchanged[0]),
                ("Elements",), severity=WARNING))
        self.finding = joined("\n", dict.fromkeys(notes))
        return results[0] if len(results) == 1 else \
            Part.makeCompound(results)

    # -- each kind of pick -------------------------------------------------

    def _face(self, obj, source, face, notes):
        sheet = Sheet(face)
        holes = [e for loop in sheet.loops if sheet.is_hole(loop)
                 for e in loop]
        if obj.Remove == HOLES:
            return sheet.without(holes) if holes else face
        kept = holes if obj.Remove == OUTLINE else []
        old = None if obj.FullTurn else _before(source, face, sheet.inside)
        if old is not None:
            notes.append(Words("Limits from {}", old[0]))
            return within(old[1], kept, sheet.inside) if kept else old[1]
        if None in sheet.own:
            notes.append("No limits of its own: up to the furthest points "
                         "of what is left")
        if kept:
            return sheet.without([e for e in sheet.edges if not any(
                e.isSame(k) for k in kept)], turn=obj.FullTurn)
        return sheet.all_of_it(obj.FullTurn)

    def _curve(self, obj, source, wire, notes):
        edge = wire.Edges[0]
        old = None if obj.FullTurn else _before(source, wire, edge.valueAt(
            (edge.FirstParameter + edge.LastParameter) / 2))
        if old is not None:
            notes.append(Words("Limits from {}", old[0]))
            return old[1]
        return whole_curve(wire, obj.FullTurn)

    def _edges(self, obj, picks):
        """Edges of a surface: each goes with its hole, or alone."""
        whole, jobs = picks[0][1], []   # (face, its sheet, edges to remove)
        for edge, owner in picks:
            faces = owner.ancestorsOfType(edge, Part.Face)
            found = []
            for face in faces:
                job = next((j for j in jobs if j[0].isSame(face)), None)
                sheet = job[1] if job else Sheet(face)
                loop = next(x for x in sheet.loops
                            if any(e.isSame(edge) for e in x))
                hole = sheet.is_hole(loop)
                found.append((hole, job or (face, sheet, []),
                              loop if hole else [edge]))
            inner = [f for f in found if f[0]]
            if len(found) > 1 and len(inner) != 1:
                raise GenSurfError(
                    "edge-shared", "two faces meet at one of the picked "
                    "edges, so it is open which one to untrim: pick the "
                    "face, or an edge that only one face has", ("Elements",))
            _hole, job, edges = (inner or found)[0]
            if not any(j is job for j in jobs):
                jobs.append(job)
            job[2].extend(edges)
        new = [sheet.without(edges, obj.Gap, obj.FullTurn)
               for _face, sheet, edges in jobs]
        # a hole that something else fills: the face alone
        others = [f for f in whole.Faces
                  if not any(f.isSame(j[0]) for j in jobs)]
        shared = any(len(whole.ancestorsOfType(e, Part.Face)) > 1
                     for _f, _s, edges in jobs for e in edges)
        if whole.Solids or shared or not others:
            return new[0] if len(new) == 1 else Part.makeCompound(new)
        return one_surface(new + others)


def _alike(a, b):
    return abs(a - b) <= _SAME * max(abs(a), abs(b))


def _before(source, shape, inside):
    """(label, face or wire) that a Cut or a Trim of this document began
    with, as it was before the first of them; None if there is none."""
    near, found = Part.Vertex(inside), None
    while getattr(source, "GSType", "") in _CUTTING:
        links = getattr(source, _CUTTING[source.GSType])
        for link in links if isinstance(links, list) else [links]:
            source, names = link
            whole = Part.makeCompound([
                shape_of(source, sub) for sub in names or ("",)])
            pool = whole.Faces if shape.Faces else curve_wires(whole)
            fits = [s for s in pool if s.distToShape(near)[0] < 1e-6]
            if fits:
                found = source.Label, fits[0]
                break
        else:
            break
    return found


def make_untrim(doc, name="Untrim"):
    return make_feature(doc, Untrim, name)


register(Untrim, make_untrim)
