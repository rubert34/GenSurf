"""Trim — mutual cut of two elements, keeping one side of each, joined
into a single result.

The two elements are cut by each other in one operation (see cutting.py);
the kept pieces are then sewn via Part.makeShell for surface results (or
assembled into wires for curve results), falling back to a compound when
they do not join cleanly.
"""

import Part

from .base import (KERNEL_ERRORS, WARNING, GSFeature, GSFeatureError,
                   GenSurfError, make_feature, resolve_linksub)
from .cutting import Cut, NotCutThrough
from .registry import register
from .split import cutter_shape_for, kept_pieces, split_keep


class Trim(GSFeature):
    TYPE_ID = "GenSurf::Trim"
    ALGO_VERSION = 2  # 2: sides read beside the cut, not from the centre
    HIDE_INPUTS = ("Element1", "Element2")
    REQUIRED_LINKS = ("Element1", "Element2")
    INPUT_SLOTS = (
        ("Element1", "First element",
         ("Face", "Shell", "Edge", "Wire"), False),
        ("Element2", "Second element",
         ("Face", "Shell", "Edge", "Wire"), False),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element1", "Trim",
         "First element to trim", None),
        ("App::PropertyLinkSub", "Element2", "Trim",
         "Second element to trim", None),
        ("App::PropertyBool", "KeepOtherSide1", "Trim",
         "Keep the other side of the first element", False),
        ("App::PropertyBool", "KeepOtherSide2", "Trim",
         "Keep the other side of the second element", False),
        ("App::PropertyDistance", "Tolerance", "Trim",
         "Extra boolean tolerance for near-touching geometry (fuzzy)",
         "0 mm"),
    )

    @staticmethod
    def _join(pieces):
        face_pieces = [p for p in pieces if p.Faces]
        edge_pieces = [p for p in pieces if not p.Faces and p.Edges]
        faces = [f for p in face_pieces for f in p.Faces]
        if faces:
            surface = None
            try:
                shell = Part.makeShell(faces)
                if not shell.isNull() and shell.Faces:
                    surface = shell
            except KERNEL_ERRORS:
                pass
            if surface is None:
                surface = Part.makeCompound(face_pieces)
            if edge_pieces:  # mixed surface x curve trim: keep both
                return Part.makeCompound([surface] + edge_pieces)
            return surface
        edges = [e for p in pieces for e in p.Edges]
        if edges:
            try:
                sorter = getattr(Part, "sortEdges", None) or \
                    Part.__sortEdges__
                wires = [Part.Wire(group) for group in sorter(edges)]
                return wires[0] if len(wires) == 1 \
                    else Part.makeCompound(wires)
            except KERNEL_ERRORS:
                pass
            return Part.makeCompound(pieces)
        raise GSFeatureError("trim result is empty")

    def build(self, obj):
        e1 = resolve_linksub(obj.Element1)
        e2 = resolve_linksub(obj.Element2)

        cutter_for_1 = cutter_shape_for(obj.Element2, e1)
        cutter_for_2 = cutter_shape_for(obj.Element1, e2)

        fuzzy = getattr(obj, "Tolerance", None)
        fuzzy = fuzzy.getValueAs("mm").Value if fuzzy else 0.0
        algo = self.algo_version(obj)

        sides = (obj.KeepOtherSide1, obj.KeepOtherSide2)
        if algo >= 2 and cutter_for_1.isSame(e2) and cutter_for_2.isSame(e1):
            both = Cut(e1, e2, fuzzy)   # one cut serves both elements

            def keep(index):
                return kept_pieces(both, index, sides[index])
        else:   # a datum plane cuts as if it had no end
            inputs = ((e1, cutter_for_1), (e2, cutter_for_2))

            def keep(index):
                return split_keep(*inputs[index], sides[index], fuzzy, algo)

        for index, (name, element) in enumerate(
                (("Element1", e1), ("Element2", e2))):
            if element.Solids:
                self.report(obj, GenSurfError(
                    "solid-trimmed",
                    f"the {('first', 'second')[index]} element is a "
                    "solid, and Trim gives surfaces: use Split GS to cut it "
                    "and keep a solid", (name,), severity=WARNING))

        kept, uncut = [], {}
        for index, name in enumerate(("Element1", "Element2")):
            try:
                kept += keep(index)
            except NotCutThrough as err:
                uncut[name] = err.short
        if uncut:
            raise self._not_through(uncut)
        return self._join(kept)

    @staticmethod
    def _not_through(uncut):
        gap = max((g for g in uncut.values() if g), default=None)
        gap = f" ({NotCutThrough.describe_gap(gap)})" if gap else ""
        if len(uncut) == 2:
            text = ("neither element goes all the way through the other"
                    f"{gap}, so there is nothing to trim: extend one of "
                    "them")
        else:
            whole, short = ("first", "second") if "Element1" in uncut \
                else ("second", "first")
            text = (f"the {short} element does not go all the way through "
                    f"the {whole} one{gap}, and Trim cuts both. Use Split "
                    f"to cut only the {short} element, or extend the "
                    f"{short} element")
        return GenSurfError("not-cut-through", text, tuple(uncut))


def make_trim(doc, name="Trim"):
    return make_feature(doc, Trim, name)


register(Trim, make_trim)
