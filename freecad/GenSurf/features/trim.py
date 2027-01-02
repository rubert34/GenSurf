"""Trim — elements that cut each other, one part kept of each, joined into
a single result.

All elements are cut by each other in one operation (see cutting.py); the
kept pieces are then sewn via Part.makeShell for surface results (or
assembled into wires for curve results), falling back to a compound when
they do not join cleanly. Which part is kept is stored as its side of
every other element (see sides.py).

A cut that stops short of an element's border is carried on to it (see
cut_extension.py), unless ``ExtendCuts`` is off.
"""

import Part

from ..words import Words, joined
from .base import (INFO, KERNEL_ERRORS, WARNING, GSFeature, GSFeatureError,
                   GenSurfError, make_feature, resolve_linksub, shape_beside)
from .cut_extension import cut_through
from .cutting import Cut, NotCutThrough
from .registry import register
from .sides import Portion, SideChoice
from .split import (_SINGLE, _split_keep_v1, name_of, one_by_one,
                    side_value)


class Trim(SideChoice, GSFeature):
    TYPE_ID = "GenSurf::Trim"
    ALGO_VERSION = 2  # 2: sides read beside the cut, not from the centre
    CUSTOM_PANEL = "cut"
    HIDE_INPUTS = ("Elements",)
    REQUIRED_LINKS = ("Elements",)
    INPUT_SLOTS = (
        ("Elements", "Elements to trim with each other",
         ("Face", "Shell", "Edge", "Wire"), False, True),
    )
    ADVANCED = ("Tolerance",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Trim",
         "Elements that cut each other", None),
        ("App::PropertyIntegerList", "OtherSides", "Trim",
         "The part kept of each element, as its side of the others: for the "
         "first two, the side of the first and the side of the second; "
         "four more for a third one, and so on", None),
        ("App::PropertyBool", "ExtendCuts", "Trim",
         "Carry a cut that stops short on to the border of the element",
         True),
        ("App::PropertyDistance", "Tolerance", "Trim",
         "Elements this close to each other count as touching. Raise it only "
         "if a cut fails where they almost touch",
         "0 mm"),
    )

    def row_deleted(self, obj, prop, row):
        super().row_deleted(obj, prop, row)
        if prop != "Elements":
            return
        sides, count = list(obj.OtherSides), row + 1
        while count * (count - 1) < len(sides):
            count += 1
        stay, left = [k for k in range(count) if k != row], []
        for high in range(1, len(stay)):
            for low in range(high):
                for pair in ((low, high), (high, low)):
                    slot = self.side_slot(*(stay[k] for k in pair))
                    left.append(sides[slot] if slot < len(sides) else 0)
        obj.OtherSides = left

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
        self.portions = ()
        links = one_by_one(obj.Elements)
        if len(links) < 2:
            self.report(obj, GenSurfError(
                "input-missing", "waiting for a second element",
                ("Elements",), severity=INFO))
            return None
        shapes = [resolve_linksub(link) for link in links]
        fuzzy = obj.Tolerance.getValueAs("mm").Value
        for link, shape in zip(links, shapes):
            if shape.Solids:
                self.report(obj, GenSurfError(
                    "solid-trimmed",
                    Words(
                        "{} is a solid, and Trim gives surfaces: use Cut GS "
                        "to cut it and keep a solid",
                        name_of(link)),
                    ("Elements",), severity=WARNING))
        if self.algo_version(obj) < 2 and len(links) == 2 and \
                all(s.ShapeType in _SINGLE for s in shapes):
            return self._join([piece for k in (0, 1) for piece in
                               _split_keep_v1(
                                   shapes[k],
                                   shape_beside(links[1 - k], shapes[k]),
                                   self.flipped(obj, k, 1 - k), fuzzy)])
        self.portions, uncut = self._portions(obj, links, shapes, fuzzy)
        if uncut:
            raise self._not_through(links, uncut)
        for portion in self.portions:
            portion.kept = self.picked(obj, portion)
        kept = [p for p in self.portions if p.kept]
        if len({p.element for p in kept}) < len(links):
            raise self.nothing_kept()
        return self._join([p.shape for p in kept])

    def _portions(self, obj, links, shapes, fuzzy):
        """(the parts of all elements, {element not cut: how short})"""
        numbers = range(len(shapes))

        def cut_of(shapes, elements):
            return cut_through(shapes, fuzzy, elements) if obj.ExtendCuts \
                else Cut(*shapes, fuzzy=fuzzy)

        cutters = [[shapes[i] if j == i else
                    shape_beside(links[j], shapes[i]) for j in numbers]
                   for i in numbers]
        alike = all(cutters[i][j].isSame(shapes[j])
                    for i in numbers for j in numbers)
        if alike:       # one cut serves all elements
            both = cut_of(shapes, numbers)
            cuts = [both] * len(shapes)
        else:           # a datum plane cuts as if it had no end
            cuts = [cut_of(cutters[i], (i,)) for i in numbers]

        portions, uncut = [], {}
        for i, cut in enumerate(cuts):
            idle = [j for j in numbers if j != i and not cut.divides(i, j)]
            if len(idle) == len(shapes) - 1:
                try:
                    cut.pieces(i)
                    uncut[i] = None
                except NotCutThrough as err:
                    uncut[i] = err.short
                continue
            shape = shapes[i]
            start = shape.Vertexes[0].Point if shape.Vertexes else None
            found = cut.signs(i, start, lambda piece, other, cut=cut,
                              start=start: side_value(
                                  piece, cut.shapes[other], start))
            for piece, signs in zip(cut.parts(i), found):
                for j in idle:   # leaves the element in one piece
                    signs[j] = 0
                portions.append(Portion(piece, i, signs))
        return portions, uncut

    @staticmethod
    def _not_through(links, uncut):
        gap = max((g for g in uncut.values() if g), default=None)
        gap = f" ({NotCutThrough.describe_gap(gap)})" if gap else ""
        names = [name_of(link) for link in links]
        whole = joined(" and ", (names[i] for i in uncut))
        if len(links) > 2:
            text = (Words(
                "none of the others goes all the way through {}{}: extend "
                "one of them, or leave {} out",
                whole, gap, whole))
        elif len(uncut) == 2:
            text = (Words(
                "neither element goes all the way through the other{}, so "
                "there is nothing to trim: extend one of them",
                gap))
        else:
            short = next(n for i, n in enumerate(names) if i not in uncut)
            text = (Words(
                "{} does not go all the way through {}{}, and Trim cuts "
                "both. Use Cut GS to cut only {}, or extend {}",
                short, whole, gap, short, short))
        return GenSurfError("not-cut-through", text, ("Elements",))


def make_trim(doc, name="Trim"):
    return make_feature(doc, Trim, name)


register(Trim, make_trim)
