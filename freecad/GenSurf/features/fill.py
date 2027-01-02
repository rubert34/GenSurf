"""Fill: a surface inside a closed ring of edges, that continues the
surfaces around it.

Each edge has its own continuity: the fill only passes through it
(Position), leaves the neighbouring surface without a crease (Tangent), or
also goes on bending as that one does (Curvature). Rings inside the ring are
holes. Points and curves inside it can be passed through or approached.

Since version 3 the surface is GenSurf's own (``fill_build``): the calmest
one that meets these conditions, as a spline of degree 5. What the finished
face does along each edge is measured against its neighbour, shown in the
panel, and where it is not what was asked for a warning says where and by
how much. Two neighbours that disagree at a corner cannot both be continued
there: that is found before the surface is made, and said.

Earlier versions used the kernel's two solvers (``fill_before``).
"""

from collections import namedtuple

import numpy as np

import FreeCAD as App

from ..words import Words, joined
from . import fill_before
from .base import (GSFeature, GenSurfError, WARNING, curve_wires,
                   make_feature, resolve_linksublist)
from .continuity import TANGENT
from .fill_build import Filling
from .fill_measure import gap_limit
from .fill_ring import Side, once, place_text, smooth_parts
from .picks import shape_of, whole_of
from .registry import register
from .skin import Skin, array

_ON = 1e-5          # of its length: an edge this close to a face is on it
_ON_LEAST = 1e-3    # mm
_PER_CURVE = 24     # places at which a curve inside is passed
_TINY = 1e-5        # mm: no edge, but a slip of a sketch

#: the links that hold the edges, by what is asked at them
SLOTS = ("Boundary", "BoundaryTangent", "BoundaryCurvature")
WORDS = ("Position", "Tangent", "Curvature")

#: one pick of the ring, measured: (object name, sub-element), the order
#: asked for, gap in mm, angle in degrees, difference of curvature as a
#: share of the larger one, whether all is as asked, and its middle
Edge = namedtuple("Edge", "pick order gap angle curve good middle")


class Fill(GSFeature):
    TYPE_ID = "GenSurf::Fill"
    #: 2: the patch is measured, and the better one of the kernel's two
    #: kept; 3: GenSurf's own surface
    ALGO_VERSION = 3
    REQUIRED_LINKS = ()  # the ring may be in any of the three slots
    CUSTOM_PANEL = "fill"
    INPUT_SLOTS = (
        ("Boundary", "Edges as Position", ("Edge", "Wire"), True, True),
        ("BoundaryTangent", "Edges as Tangent", ("Edge",), True, True),
        ("BoundaryCurvature", "Edges as Curvature", ("Edge",), True, True),
        ("Supports", "Neighbours (else each edge's own surface)",
         ("Face",), True, True),
        ("PassingPoints", "Points inside (optional)", ("Vertex",), True,
         True),
        ("PassingCurves", "Curves inside (optional)", ("Edge", "Wire"), True,
         True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Boundary", "Fill",
         "Edges the surface passes through (Position, G0)", None),
        ("App::PropertyLinkSubList", "BoundaryTangent", "Fill",
         "Edges where it is tangent to the neighbouring surface (G1)", None),
        ("App::PropertyLinkSubList", "BoundaryCurvature", "Fill",
         "Edges where it also has the curvature of the neighbouring surface "
         "(G2)", None),
        ("App::PropertyLinkSubList", "Supports", "Fill",
         "Neighbouring faces, for an edge that belongs to none (a curve) or "
         "to two", None),
        ("App::PropertyLinkSubList", "PassingPoints", "Fill",
         "Points inside the ring that the surface goes through", None),
        ("App::PropertyLinkSubList", "PassingCurves", "Fill",
         "Curves inside the ring that the surface goes through", None),
        ("App::PropertyLength", "PassWithin", "Fill",
         "How far the surface may stay away from the points and curves "
         "inside. 0: exactly through them. More: it comes as near as this, "
         "and is calmer", None),
        ("App::PropertyEnumeration", "Layout", "Fill",
         "Four Sides: a surface whose own borders are the four sides of the "
         "ring. Trimmed: a larger one, cut along the ring. Automatic: four "
         "sides if the ring has four corners, else trimmed", None),
        ("App::PropertyDistance", "Bulge", "Fill",
         "Swells the surface by this much at its highest place; all that is "
         "asked for at the edges stays. Negative: to the other side", None),
        ("App::PropertyLength", "CloseGaps", "Fill",
         "Gaps between the ends of two edges up to this size are closed, and "
         "said; a larger one is an error", "0.1 mm"),
    )
    ENUMS = {"Layout": ("Automatic", "Four Sides", "Trimmed")}
    SEGMENTED = ("Layout",)
    LABELS = {"Layout": "Surface", "CloseGaps": "Close gaps up to",
              "PassWithin": "Within"}

    #: what the last build found out, for the panel
    finding = ""
    measured = ()

    def unused(self, obj):
        if self.algo_version(obj) < 3:
            return {"Supports", "PassingCurves", "PassWithin", "Layout",
                    "Bulge", "CloseGaps"}
        return set() if obj.PassingPoints or obj.PassingCurves \
            else {"PassWithin"}

    # -- inputs ------------------------------------------------------------

    def _sides(self, obj):
        """The edges of the ring, with the faces each may continue."""
        sides, named = [], [
            (face, linked.Name) for linked, subs in obj.Supports or []
            for sub in subs or ("",) for face in shape_of(linked, sub).Faces]
        for order, slot in enumerate(SLOTS):
            links = getattr(obj, slot) or []
            resolve_linksublist(links)   # says what is gone
            for linked, subs in links:
                for sub in subs or ("",):
                    shape = shape_of(linked, sub)
                    edges = [shape] if shape.ShapeType == "Edge" \
                        else shape.Edges or curve_wires(shape)
                    for edge in edges:
                        if edge.Degenerated or edge.Length < _TINY:
                            continue
                        pick = linked.Name, sub
                        faces = self._faces(linked, sub, edge, named, pick) \
                            if order else ()
                        sides += [Side(part, order, faces, pick, label=(
                            f"{linked.Label}.{sub}" if sub
                            else linked.Label))
                                  for part in smooth_parts(edge)]
        return sides

    @staticmethod
    def _faces(linked, sub, edge, named, pick):
        """What an edge may continue: a face picked as its neighbour, or
        those it belongs to."""
        near = max(_ON * edge.Length, _ON_LEAST)
        first, last = edge.ParameterRange
        places = [edge.valueAt(first + (last - first) * f)
                  for f in (0.0, 0.3, 0.5, 0.8, 1.0)]
        faces = []
        for face, _name in named:
            skin = Skin(face)
            if all((face.Surface.value(*skin.parameter(p)) - p).Length < near
                   for p in places) and skin.inside(
                       *skin.parameter(places[2]), near):
                faces.append(face)
        if not faces:
            faces = [f for f in whole_of(linked, sub).Faces
                     if any(edge.isSame(e) for e in f.Edges)]
        if not faces:
            raise GenSurfError(
                "edge-alone", Words(
                    "{}{}{} belongs to no surface, so there is nothing to "
                    "continue: pick the surface next to it under Neighbours, "
                    "or ask for Position only",
                    linked.Label,
                    '.' if sub else '',
                    sub), ("BoundaryTangent", "BoundaryCurvature",
                                  "Supports"), [pick])
        return faces

    @staticmethod
    def _inside(obj):
        """(places to pass, [how each group of them is called])"""
        places, names = [], []
        for k, shape in enumerate(resolve_linksublist(obj.PassingPoints), 1):
            if not shape.Vertexes or shape.Edges:
                raise GenSurfError("point-expected", "the points inside must "
                                   "be points", ("PassingPoints",))
            for vertex in shape.Vertexes:
                places.append(array(vertex.Point))
                names.append(Words("point {}", k))
        for k, shape in enumerate(resolve_linksublist(obj.PassingCurves), 1):
            for edge in shape.Edges:
                if edge.Length < _TINY:
                    continue
                own = Side(edge, 0).points(np.linspace(0, 1, _PER_CURVE))
                places += list(own)
                names += [Words("curve {}", k)] * len(own)
        return np.array(places).reshape(-1, 3), names

    # -- making it ---------------------------------------------------------

    def build(self, obj):
        self.finding, self.measured = "", ()
        if self.algo_version(obj) < 3:
            return fill_before.build(self, obj)
        sides, twice = once(self._sides(obj))
        if not sides:
            App.Console.PrintMessage(
                "[GenSurf] Fill: waiting for the edges of the ring\n")
            return None
        through, names = self._inside(obj)
        filling = Filling(sides, obj.CloseGaps.Value, obj.Layout)
        made = filling.make(through, obj.PassWithin.Value, obj.Bulge.Value)
        self.measured = self._edges(made.found)
        if twice:
            filling.notes.append(
                Words(
                    "Picked twice, counted once: {}. The higher continuity "
                    "counts.",
                    joined(', ', twice)))
        self._tell(obj, filling, made, through, names)
        return made.face

    @staticmethod
    def _edges(found):
        """What was measured, for each pick."""
        picks = {}
        for f in found:
            picks.setdefault((f.side.pick, f.side.order), []).append(f)
        out = []
        for (pick, order), own in picks.items():
            longest = max(own, key=lambda f: f.side.length)
            out.append(Edge(
                pick, order, max(f.gap for f in own),
                max(f.angle for f in own), max(f.curve for f in own),
                max(f.past for f in own) <= 1.0,
                App.Vector(*longest.side.points(np.array([0.5]))[0])))
        return out

    # -- what to say -------------------------------------------------------

    def _tell(self, obj, filling, made, through, names):
        notes = [made.kind]
        if filling.gaps:
            gap, place = filling.gaps[0]
            count, where = len(filling.gaps), place_text(place)
            notes.append(
                Words("Closed 1 gap in the ring, of {:.2g} mm at {}.",
                      gap, where) if count == 1 else
                Words("Closed {} gaps in the ring, the largest of {:.2g} mm "
                      "at {}.", count, gap, where))
        self.finding = joined("\n", notes + filling.notes)
        if obj.Layout == "Four Sides" and not made.four:
            self.report(obj, GenSurfError(
                "layout-not-four", "this ring does not have four sides that "
                "suit a surface of its own: the surface is trimmed",
                ("Layout",), severity=WARNING))
        self._tell_corners(obj, filling)
        self._tell_misses(obj, made.found, filling.size)
        if made.folds:
            self.report(obj, GenSurfError(
                "fill-folds", "the surface turns over on itself somewhere "
                "inside: ask for less at some edges (Position), or divide "
                "the ring in two", severity=WARNING))
        self._tell_inside(obj, filling, made, through, names)

    def _tell_corners(self, obj, filling):
        """Where the neighbours contradict each other."""
        bad = [c for c in filling.corners if c.disagrees()]
        if not bad:
            return
        worst = max(bad, key=lambda c: (
            round(c.lean, 2) if c.lean > TANGENT else 0.0,
            min(s.order for s in c.sides), c.bend, c.twist))
        one, two = sorted(worst.sides, key=lambda s: -s.order)
        if worst.lean <= TANGENT:
            share = 100 * max(worst.bend, worst.twist)
            what = Words(
                "the curvatures asked for along {} and {} differ by {:.0f} %",
                one.name(), two.name(), share)
        elif two.order:
            what = Words(
                "{} and {} ask for surfaces that lean {:.3g}° differently",
                one.name(), two.name(), worst.lean)
        else:
            what = Words(
                "{} runs {:.3g}° out of the surface that is continued at {}",
                two.name(), worst.lean, one.name())
        others = len(bad) - 1
        more = "" if not others else " The same at 1 more corner." \
            if others == 1 else Words(" The same at {} more corners.", others)
        self.report(obj, GenSurfError(
            "corner-disagrees", Words(
                "at the corner {}, {}: no smooth surface can do both there. "
                "Nearest to the corner, over {:.0f} % of each edge, the fill "
                "is in between.{}",
                place_text(worst.point), what, 100 * worst.reach, more),
            self._slots(s.order for c in bad for s in c.sides if s.order),
            [s.pick for s in worst.sides], WARNING))

    @staticmethod
    def _slots(orders):
        return [SLOTS[k] for k in sorted(set(orders))]

    def _tell_misses(self, obj, found, size):
        past = sorted((f for f in found if f.past > 1.0),
                      key=lambda f: -f.past)
        if not past:
            return
        worst = past[0]
        where = Words(
            "{}, near {}",
            worst.side.name(), place_text(worst.point))
        if worst.gap > gap_limit(size) and \
                worst.gap / gap_limit(size) >= worst.past - 1e-9:
            key, text = "fill-off-edge", \
                Words("the surface misses {}, by {:.2g} mm", where, worst.gap)
        elif worst.angle > TANGENT:
            key, text = "fill-not-tangent", \
                Words(
                    "the surface meets its neighbour at {:.2g}° instead of "
                    "tangent along {}: try Position there",
                    worst.angle, where)
        else:
            key, text = "fill-not-curvature", \
                Words(
                    "the surface is tangent, but its curvature differs from "
                    "its neighbour's by up to {:.0f} % along {}: try Tangent "
                    "there",
                    100 * worst.curve, where)
        if len(past) > 1:
            text += Words(" ({} edges miss; this is the worst)", len(past))
        self.report(obj, GenSurfError(
            key, text, self._slots(f.side.order for f in past),
            [f.side.pick for f in past], WARNING))

    def _tell_inside(self, obj, filling, made, through, names):
        """Points and curves that are not passed as asked."""
        if not len(through):
            return
        limit = max(obj.PassWithin.Value, gap_limit(filling.size)) * 1.01
        bad = [(far, name) for far, name in zip(made.misses, names)
               if far > limit]
        if not bad:
            if obj.PassWithin.Value:
                self.finding += Words(
                    "\nIt comes within {:.2g} mm of all that is inside.",
                    max(made.misses))
            return
        far = max(bad)[0]
        which = joined(", ", dict.fromkeys(name for _far, name in bad))
        slots = [slot for slot, word in (("PassingPoints", "point"),
                                         ("PassingCurves", "curve"))
                 if word in which]
        self.report(obj, GenSurfError(
            "points-missed", Words("the surface does not go through {}", which)
            + (": not inside the ring" if np.isinf(far) else
               Words(
                   ", by up to {:.3g} mm: too close to an edge, or to "
                   "another point",
                   far)), slots, severity=WARNING))


def make_fill(doc, name="Fill"):
    return make_feature(doc, Fill, name)


register(Fill, make_fill)
