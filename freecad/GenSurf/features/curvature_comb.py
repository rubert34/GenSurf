"""Curvature Comb — how much curves and surfaces bend, as a comb of teeth.

Each tooth is as long as the line is bent there and points away from the
centre of the bend. On curves and edges it is their own curvature; on
surfaces that along lines over them: the surface's own lines, sections by
planes, or the border.

The comb follows the model. Its shape is the lines alone; the teeth are
kept as numbers that the 3D view draws, so they are never in the way of a
pick and never exported.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (WARNING, GenSurfError, GSFeature, curve_wires,
                   direction_from_link, make_feature, resolve_linksub)
from .comb_engine import comb_of, of_edge, own_lines, sections
from .moves import length_text
from .picks import shape_of
from .registry import register

OWN, PLANES, SPINE, BORDER = SECTIONS = (
    "Surface lines", "Planes", "Across spine", "Border")
NUMBER, DISTANCE = PLACES = ("Number", "Distance")
PICKED = "Picked"
_AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
_MOST = 200        # lines in one direction
_LONGEST = 3.0     # times the usual tooth: longer ones are cut short


def _vectors(rows):
    return [App.Vector(*row) for row in rows]


class CurvatureComb(GSFeature):
    TYPE_ID = "GenSurf::CurvatureComb"
    VIEW = "comb"
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Curves, edges or surfaces", ("Edge", "Wire", "Face"),
         False, True),
        ("DirectionRef", "Across: straight edge, axis, flat face or plane",
         ("Edge", "Face"), False),
        ("Spine", "Spine: the planes are square to it", ("Edge", "Wire"),
         False),
    )
    ENUMS = {"Sections": SECTIONS, "Lines": ("Both", "U", "V"),
             "Across": ("X", "Y", "Z", PICKED), "Spread": PLACES}
    SEGMENTED = ("Lines", "Across", "Spread")
    FIRST = ("Sections", "Lines", "Across")
    ADVANCED = ("Samples", "KeepScale", "Scale")
    LABELS = {"Sections": "Teeth along", "Across": "Planes across",
              "Samples": "Teeth", "Size": "Tooth length",
              "KeepScale": "Keep this scale", "Marks": "Show marks"}
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Comb",
         "Curves and edges with their own curvature; surfaces along lines "
         "over them", None),
        ("App::PropertyEnumeration", "Sections", "Comb",
         "The lines on surfaces. Surface lines: those it is made of. "
         "Planes: side by side. Across spine: planes square to a curve. "
         "Border: the edges", None),
        ("App::PropertyEnumeration", "Lines", "Comb",
         "Which of the surface's own lines", None),
        ("App::PropertyEnumeration", "Across", "Comb",
         "The planes are square to this direction", None),
        ("App::PropertyLinkSub", "DirectionRef", "Comb",
         "Straight edge, axis, flat face or plane that gives the direction",
         None),
        ("App::PropertyLinkSub", "Spine", "Comb",
         "The planes are square to this curve", None),
        ("App::PropertyEnumeration", "Spread", "Comb",
         "Number: that many, evenly. Distance: at whole multiples of a "
         "distance, counted from the origin, or from the start of the spine",
         None),
        ("App::PropertyInteger", "Number", "Comb",
         "How many lines; in each direction for surface lines", 10),
        ("App::PropertyLength", "Distance", "Comb",
         "From one plane to the next", "10 mm"),
        ("App::PropertyInteger", "Samples", "Comb",
         "Teeth on the longest line; the others have them as close", 50),
        ("App::PropertyFloat", "Size", "Comb",
         "Length of the teeth; 100 suits most shapes", 100.0),
        ("App::PropertyBool", "KeepScale", "Comb",
         "The same curvature keeps the same length when the shape changes. "
         "Otherwise the teeth are fitted to the shape again", False),
        ("App::PropertyFloat", "Scale", "Comb",
         "Length of a tooth in mm where the radius is 1 mm", 0.0),
        ("App::PropertyBool", "Marks", "Comb",
         "Show the smallest radius, the largest step between two pieces, "
         "and where lines start to bend the other way", True),
    )
    #: what the 3D view draws
    DRAWN = (("App::PropertyVectorList", "Teeth"),     # start, tip, start …
             ("App::PropertyIntegerList", "Counts"),   # teeth of each line
             ("App::PropertyIntegerList", "CutShort"),  # which teeth
             ("App::PropertyVectorList", "Turns"),
             ("App::PropertyVectorList", "Places"),    # of the labels
             ("App::PropertyStringList", "Labels"))

    #: what the last build found out, for the panel
    finding = ""

    def ensure_properties(self, obj, restored=False):
        super().ensure_properties(obj, restored)
        for kind, name in self.DRAWN:
            if not hasattr(obj, name):
                obj.addProperty(kind, name, "Comb", "", 8)
                obj.setEditorMode(name, 2)   # worked out, and hidden

    # -- the panel ----------------------------------------------------------

    def required(self, obj):
        names = ["Elements"]
        if self._has_faces(obj):
            if obj.Sections == PLANES and obj.Across == PICKED:
                names.append("DirectionRef")
            if obj.Sections == SPINE:
                names.append("Spine")
        return tuple(names)

    @staticmethod
    def _has_faces(obj):
        for source, subs in obj.Elements or ():
            for sub in subs or ("",):
                name = sub.rpartition(".")[2]
                if name.startswith("Face") or not name and getattr(
                        getattr(source, "Shape", None), "Faces", ()):
                    return True
        return False

    def unused(self, obj):
        every = {"Sections", "Lines", "Across", "DirectionRef", "Spine",
                 "Spread", "Number", "Distance"}
        used = set() if obj.Elements and not self._has_faces(obj) else {
            OWN: {"Sections", "Lines", "Number"},
            PLANES: {"Sections", "Across", "DirectionRef", "Spread",
                     "Number", "Distance"},
            SPINE: {"Sections", "Spine", "Spread", "Number", "Distance"},
            BORDER: {"Sections"}}[obj.Sections]
        names = every - used
        if obj.Across != PICKED:
            names.add("DirectionRef")
        if obj.Sections != OWN:
            names.add("Distance" if obj.Spread == NUMBER else "Number")
        names.add("Size" if obj.KeepScale else "Scale")
        return names

    # -- the comb -----------------------------------------------------------

    def build(self, obj):
        faces, edges = [], []
        for source, subs in obj.Elements:
            for sub in subs or ("",):
                shape = shape_of(source, sub)
                if shape.Faces:
                    faces += shape.Faces
                else:
                    edges += [e for wire in curve_wires(shape)
                              for e in wire.OrderedEdges]
        edges = [e for e in edges if e.Length > 1e-7]
        groups, turn = [[of_edge(e) for e in edges]] if edges else [], 180.0
        if faces:
            whole = Part.makeCompound(faces)
            least = 1e-5 * whole.BoundBox.DiagonalLength
            if obj.Sections == BORDER:
                groups.append([of_edge(e) for e in self._borders(whole)])
            elif obj.Sections == OWN:
                turn = 45.0
                axes = {"U": (0,), "V": (1,)}.get(obj.Lines, (0, 1))
                groups.append(own_lines(faces, axes, self._count(obj, 2),
                                        least))
            else:
                groups += sections(faces, self._planes(obj, whole), least)
        comb = comb_of([g for g in groups if g],
                       min(max(obj.Samples, 5), 1000), turn)
        if comb is None:
            raise GenSurfError("comb-no-lines", "no plane meets the surface: "
                               "choose another direction, or a smaller "
                               "distance", ("Across", "Distance"))
        self._draw(obj, comb)
        return Part.makeCompound([
            s.curve.toShape(s.first, s.last)
            for line in comb.lines for s in line])

    @staticmethod
    def _borders(whole):
        """The edges of faces, each once, without the seams of tubes."""
        edges = []
        for face in whole.Faces:
            for edge in face.Edges:
                if not (edge.Degenerated or edge.isSeam(face) or
                        any(edge.isSame(e) for e in edges)):
                    edges.append(edge)
        return edges

    @staticmethod
    def _count(obj, least=1):
        return min(max(obj.Number, least), _MOST)

    def _planes(self, obj, whole):
        """(normal, point) of each plane."""
        if obj.Sections == SPINE:
            return self._square_to(obj, curve_wires(
                resolve_linksub(obj.Spine)))
        way = App.Vector(*_AXES[obj.Across]) if obj.Across in _AXES \
            else direction_from_link(obj.DirectionRef).normalize()
        turned = whole.copy()
        turned.Placement = App.Placement(App.Vector(), App.Rotation(
            way, App.Vector(0, 0, 1))).multiply(turned.Placement)
        box = turned.optimalBoundingBox(True, False)
        return [(way, way * at) for at in self._steps(
            obj, box.ZMin, box.ZMax)]

    def _steps(self, obj, low, high):
        if obj.Spread == NUMBER:
            n = self._count(obj)
            return [low + (high - low) * (i + 0.5) / n for i in range(n)]
        step = obj.Distance.getValueAs("mm").Value
        if step < 1e-6:
            raise GenSurfError("comb-distance", "the distance has to be "
                               "more than zero", ("Distance",))
        first, last = np.ceil(low / step - 1e-9), np.floor(
            high / step + 1e-9)
        if last - first >= _MOST:
            self.report(obj, GenSurfError(
                "comb-many", Words(
                    "that would be {} planes: only the first {} are shown",
                    int(last - first) + 1, _MOST), ("Distance",),
                severity=WARNING))
            last = first + _MOST - 1
        return [step * k for k in np.arange(first, last + 1)]

    def _square_to(self, obj, wires):
        edges = [e for wire in wires for e in wire.OrderedEdges]
        ends = np.cumsum([0.0] + [e.Length for e in edges])
        planes = []
        for at in self._steps(obj, 0.0, ends[-1]):
            i = min(int(np.searchsorted(ends, at, "right")) - 1,
                    len(edges) - 1)
            edge, rest = edges[i], min(at - ends[i], edges[i].Length)
            if edge.Orientation == "Reversed":
                rest = edge.Length - rest
            t = edge.getParameterByLength(rest)
            planes.append((edge.tangentAt(t), edge.valueAt(t)))
        return planes

    def _draw(self, obj, comb):
        share = max(obj.Size, 1.0) / 100.0
        if not (obj.KeepScale and obj.Scale > 0):
            obj.Scale = comb.scale() * share
        longest = _LONGEST * 0.15 * comb.size * (
            1.0 if obj.KeepScale else share)
        teeth, counts, short = [], [], []
        for starts, tips, cut in comb.teeth(obj.Scale, longest):
            short += [len(teeth) // 2 + int(i) for i in np.flatnonzero(cut)]
            counts.append(len(starts))
            for pair in zip(starts, tips):
                teeth += _vectors(pair)
        obj.Teeth, obj.Counts, obj.CutShort = teeth, counts, short
        turns = [] if comb.flat else comb.turning_points()
        places, labels, notes = [], [], []
        if comb.flat:
            notes.append("No curvature: straight or flat everywhere")
        else:
            radius = length_text(1.0 / comb.peak[0])
            places.append(comb.peak[1])
            labels.append(f"R {radius}")
            notes.append(Words("Smallest radius {}", radius))
        joints = comb.smooth_joints()
        if joints:
            angle = max(j.angle for j in joints)
            worst = max(joints, key=lambda j: j.step)
            where = "1 place" if len(joints) == 1 else \
                Words("{} places", len(joints))
            notes.append(Words(
                "Pieces meet at {}: at most {:.2f}° and {:.1f}% of curvature "
                "apart",
                where, angle, 100 * worst.step))
            if worst.step > 0.01:
                places.append(worst.point)
                labels.append(f"{100 * worst.step:.0f}%")
        if turns:
            notes.append(Words(
                "Starts to bend the other way {} times",
                len(turns))
                         if len(turns) > 1 else
                         "Starts to bend the other way once")
        if short:
            notes.append("Red teeth are cut short")
        obj.Turns = _vectors(turns) if obj.Marks else []
        obj.Places = _vectors(places) if obj.Marks else []
        obj.Labels = labels if obj.Marks else []
        self.finding = joined("\n", notes)


def make_curvature_comb(doc, name="CurvatureComb"):
    return make_feature(doc, CurvatureComb, name)


register(CurvatureComb, make_curvature_comb)
