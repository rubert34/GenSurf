"""Isoparametric Curve — a surface's own lines.

Every surface is drawn with two families of lines, along U and along V.
This gives one as a curve: through a place that is clicked, through points,
or several spread evenly. The curve is as simple as the surface: a straight
line, a circle, or a spline of the same degree, exactly on it. It keeps its
place in percent when the surface changes, stops at trims and holes, and
runs on over the faces next to it.
"""

import numpy as np

import Part

from ..words import Words, joined
from .base import (GenSurfError, GSFeature, make_feature, resolve_linksublist)
from .isolines import Lines, joined as one_curve
from .moves import length_text
from .picks import frame, shape_of, whole_of
from .registry import register
from .turns import on_face

PLACE, POINTS, SPREAD = WHERE = ("Position", "Points", "Evenly spread")
_ON = 1e-3   # mm: a point this close is on the surface


class IsoparametricCurve(GSFeature):
    TYPE_ID = "GenSurf::IsoparametricCurve"
    SEVERAL = True   # the panel offers to keep one piece
    REQUIRED_LINKS = ("Surfaces",)
    INPUT_SLOTS = (
        ("Surfaces", "Surface: click where the line goes", ("Face",),
         False, True),
        ("Points", "Points", ("Vertex",), True, True),
    )
    ENUMS = {"Where": WHERE, "Lines": ("U", "V", "Both")}
    SEGMENTED = ("Where", "Lines")
    FIRST = ("Where", "Lines")
    LABELS = {"PositionU": "Position U (%)", "PositionV": "Position V (%)",
              "Whole": "Whole element", "RunOn": "Run on over other faces",
              "IgnoreTrims": "Ignore trims"}
    RESULTS = ("OnPick",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Surfaces", "Isoparametric",
         "Faces whose lines to take", None),
        ("App::PropertyEnumeration", "Where", "Isoparametric",
         "At a position, through points, or spread evenly over the surface",
         None),
        ("App::PropertyEnumeration", "Lines", "Isoparametric",
         "Along U, along V, or both", None),
        ("App::PropertyLinkSubList", "Points", "Isoparametric",
         "Points that the lines go through; points off the surface count "
         "where they are nearest to it", None),
        ("App::PropertyFloat", "PositionU", "Isoparametric",
         "Where the line along V is, in percent of the surface's range. A "
         "click on the surface sets it", 50.0),
        ("App::PropertyFloat", "PositionV", "Isoparametric",
         "Where the line along U is, in percent of the surface's range. A "
         "click on the surface sets it", 50.0),
        ("App::PropertyInteger", "OnPick", "Isoparametric",
         "Which of the picked faces the position is on", 0),
        ("App::PropertyInteger", "Number", "Isoparametric",
         "How many lines each way, the borders not counted", 5),
        ("App::PropertyBool", "RunOn", "Isoparametric",
         "Go on over the faces next to the first one, as far as they are "
         "picked too", True),
        ("App::PropertyBool", "Whole", "Isoparametric",
         "Use all faces of the picked elements", False),
        ("App::PropertyBool", "IgnoreTrims", "Isoparametric",
         "Go through holes and trimmed parts, as if the surface were whole",
         False),
    )

    #: what the last build found out, for the panel
    finding = ""

    def required(self, obj):
        return ("Surfaces", "Points") if obj.Where == POINTS \
            else ("Surfaces",)

    def unused(self, obj):
        names = {"Points", "PositionU", "PositionV", "Number"} - {
            PLACE: {"PositionU", "PositionV"}, POINTS: {"Points"},
            SPREAD: {"Number"}}[obj.Where]
        if obj.Lines != "Both":   # a line along U only needs its V
            names.add(f"Position{obj.Lines}")
        return names

    def picked_at(self, obj, prop, picked, sub, place):
        """A click in the 3D view: put the line there. True if the face
        was picked before, so that only the position changes."""
        if prop != "Surfaces" or not sub:
            return False
        known = [(o, s) for o, subs in obj.Surfaces or () for s in subs]
        again = (picked, sub) in known
        face = shape_of(picked, sub)
        place = frame(picked).inverse().multVec(type(
            picked.Placement.Base)(*place))
        if face.ShapeType == "Face" and face.distToShape(
                Part.Vertex(place))[0] < 0.02 * face.BoundBox.DiagonalLength:
            at = np.array(on_face(face, place))
            low, high = np.array(face.ParameterRange).reshape(2, 2).T
            obj.PositionU, obj.PositionV = (float(x) for x in np.round(
                np.clip((at - low) / (high - low), 0, 1) * 100, 2))
            obj.OnPick = known.index((picked, sub)) if again else len(known)
        return again

    def _faces(self, obj):
        faces = [f for s in resolve_linksublist(obj.Surfaces)
                 for f in s.Faces]
        if obj.Whole:
            for linked, subs in obj.Surfaces:
                faces += [f for f in whole_of(linked, *subs[:1]).Faces
                          if not any(f.isSame(g) for g in faces)]
        if not faces:
            raise GenSurfError("no-surface", "pick a surface", ("Surfaces",))
        return faces

    def _starts(self, obj, lines, axes):
        """(face, axis, where) of every line wanted."""
        if obj.Where == PLACE:
            k = min(max(obj.OnPick, 0), len(lines.skins) - 1)
            low, high = lines.skins[k].range.T
            at = low + (high - low) * np.clip(
                (obj.PositionU, obj.PositionV), 0, 100) / 100
            return [(k, axis, at[1 - axis]) for axis in axes]
        out = []
        if obj.Where == SPREAD:
            if obj.Number < 1:
                raise GenSurfError("line-count", "at least one line",
                                   ("Number",))
            # one that runs on starts on the first face only
            for k in range(1 if obj.RunOn else len(lines.skins)):
                for axis in axes:
                    out += [(k, axis, at) for at in np.linspace(
                        *lines.skins[k].range[1 - axis],
                        obj.Number + 2)[1:-1]]
            return out
        far = 0.0
        for shape in resolve_linksublist(obj.Points):
            for spot in shape.Vertexes:
                gaps = [s.face.distToShape(spot) for s in lines.skins]
                k = int(np.argmin([gap[0] for gap in gaps]))
                far = max(far, gaps[k][0])
                skin = lines.skins[k]
                at = skin.surface.parameter(spot.Point)
                near = skin.surface.parameter(gaps[k][1][0][0])
                for axis in axes:
                    low, high = skin.range[1 - axis]
                    beside = not low <= at[1 - axis] <= high
                    out.append((k, axis, (near if beside else at)[1 - axis]))
        if far > _ON:
            self.finding = (Words(
                "Points are up to {} away from the surface",
                length_text(far)))
        return out

    def build(self, obj):
        self.finding = ""
        lines = Lines(self._faces(obj), not obj.IgnoreTrims)
        axes = {"U": (0,), "V": (1,), "Both": (0, 1)}[obj.Lines]
        out, used = [], []
        for k, axis, at in self._starts(obj, lines, axes):
            for edge in lines.on_face(k, axis, at):
                if any(lines.same(edge, other) for other in used):
                    continue   # a line before it came back here
                chain = lines.run_on(k, edge, axis) if obj.RunOn and \
                    len(lines.skins) > 1 else [edge]
                used += chain
                out.append(one_curve(chain))
        if not out:
            raise GenSurfError(
                "line-outside", "there is no surface along this line: it is "
                "all trimmed off, or only a point",
                ("PositionU", "PositionV") if obj.Where == PLACE
                else ("Surfaces",))
        if len(out) > 1:
            self.finding = joined("\n", filter(None, (
                self.finding, Words("{} separate curves", len(out)))))
        return out[0] if len(out) == 1 else Part.makeCompound(out)


def make_isoparametric_curve(doc, name="IsoparametricCurve"):
    return make_feature(doc, IsoparametricCurve, name)


register(IsoparametricCurve, make_isoparametric_curve)
