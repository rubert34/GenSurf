"""Cut — cut an element by one or more cutters and keep what is wanted.

The element (a face, an edge, a solid, or several joined ones) is cut by
all cutters at once into connected pieces (see cutting.py), so their order
does not matter and one may end at another. ``Keep`` then says what is in
the result: the picked part, everything else, or all parts.

The picked part is stored as its side of each cutter (see sides.py):
  * cutter has faces          — along the cutter's normal, read right
                                beside the cut (works for surface and
                                curve elements alike).
  * curve cutting a surface   — along (element normal x cutter tangent),
                                read right beside the cut.
  * curve cutting a curve     — the piece containing the element's start
                                vertex is the default side.

A cut that stops short of the element's border is carried on to it (see
cut_extension.py), unless ``ExtendCuts`` is off.

Datum planes (App::Plane or a GenSurf datum plane) used as cutters are
expanded to a face large enough to cover the whole element — the plane
is infinite conceptually; its display patch size must not matter.
"""

import FreeCAD as App
import Part

from .base import (WARNING, GSFeature, GSFeatureError, GenSurfError,
                   resolve_linksub, make_feature, plane_from_link)
from .cut_extension import cut_through
from .cutting import Cut, NotCutThrough
from .registry import register
from .sides import Portion, SideChoice

#: what algorithm 1 could cut; joined faces and edges always failed there
_SINGLE = ("Face", "Edge", "Solid")


def cutter_shape_for(link, element):
    """Resolve a cutter link; planar datums become faces sized to the
    element's bounding box."""
    plane = plane_from_link(link)
    linked = link[0]
    is_datum = getattr(linked, "TypeId", "") == "App::Plane" or \
        getattr(linked, "GSType", "") == "GenSurf::DatumPlane"
    if plane is not None and is_datum:
        position, normal = plane
        bb = element.BoundBox
        size = max(bb.DiagonalLength, 1.0) * 2.0
        center = App.Vector(bb.Center)
        center = center - normal * (center - position).dot(normal)
        return Part.Plane(center, normal).toShape(-size, size, -size, size)
    return resolve_linksub(link)


def side_value(piece, cutter, element_start=None):
    """Signed side measure of a piece relative to the cutter, from the
    piece's centre (algorithm 1; it misjudges strongly curved pieces)."""
    p = piece.CenterOfMass
    dist, pairs, _ = piece.distToShape(cutter)  # noqa: F841
    c = pairs[0][1] if pairs else cutter.CenterOfMass

    if cutter.Faces:
        face = min(cutter.Faces, key=lambda f: f.distToShape(
            Part.Vertex(c))[0])
        u, v = face.Surface.parameter(c)
        normal = face.normalAt(u, v)
        return (p - c).dot(normal)

    if cutter.Edges and piece.Faces:
        edge = min(cutter.Edges, key=lambda e: e.distToShape(
            Part.Vertex(c))[0])
        t = edge.tangentAt(edge.Curve.parameter(c)) \
            if hasattr(edge.Curve, "parameter") else edge.tangentAt(
                (edge.FirstParameter + edge.LastParameter) / 2)
        face = piece.Faces[0]
        u, v = face.Surface.parameter(c)
        n = face.normalAt(u, v)
        return (p - c).dot(n.cross(t))

    if element_start is not None:
        # curve cut by curve: sign by whether the piece holds the start
        d = piece.distToShape(Part.Vertex(element_start))[0]
        return 1.0 if d < 1e-6 else -1.0

    raise GSFeatureError("cannot determine sides for this cutter type")


def _split_keep_v1(element, cutter, keep_other, fuzzy):
    """Algorithm 1: a single face, edge or solid, sides by centre."""
    _compound, mapping = element.generalFuse([cutter], max(fuzzy, 1e-6))
    pieces = list(mapping[0]) if mapping and mapping[0] else []
    if len(pieces) < 2:
        Cut(element, cutter, fuzzy=fuzzy).pieces()   # refuses it, says why
        raise NotCutThrough()

    start = element.Vertexes[0].Point if element.Vertexes else None
    scored = [(side_value(p, cutter, start), p) for p in pieces]
    wanted = [p for s, p in scored if (s < 0) == bool(keep_other) and s != 0]
    if not wanted:
        wanted = [max(scored, key=lambda sp: abs(sp[0]))[1]]
    return wanted


def kept_pieces(cut, index, keep_other):
    """The pieces of one shape of a Cut that lie on the side to keep."""
    element, cutter = cut.shapes[index], cut.shapes[1 - index]
    start = element.Vertexes[0].Point if element.Vertexes else None
    wanted = []
    for piece in cut.pieces(index):
        sign = cut.side(piece, index, start)
        if sign == 0.0:  # a separate part the cutter does not touch
            sign = side_value(piece, cutter, start)
        if (sign < 0) == bool(keep_other):
            wanted.append(piece)
    if not wanted:
        raise GenSurfError(
            "nothing-kept",
            "every piece lies on the other side of the cutter: switch "
            "the side to keep")
    return wanted


def split_keep(element, cutter, keep_other=False, fuzzy=0.0, algo=2):
    """Split element by cutter, return the kept pieces (list).

    ``fuzzy`` raises the boolean tolerance — the cure for near-touching
    surfaces that fail or leave slivers at the default precision.
    """
    if algo < 2 and element.ShapeType in _SINGLE:
        return _split_keep_v1(element, cutter, keep_other, fuzzy)
    return kept_pieces(Cut(element, cutter, fuzzy=fuzzy), 0, keep_other)


def one_by_one(links):
    """The picks of a list property: [(object, [sub-element])]."""
    return [(obj, [sub] if sub else []) for obj, subs in links or ()
            for sub in (subs or ("",))]


def name_of(link):
    """How a message names a pick."""
    obj, subs = link
    return f"{obj.Label}.{subs[0]}" if subs else obj.Label


class Split(SideChoice, GSFeature):
    """"Cut GS" for the user; it was called Split before 0.35."""

    TYPE_ID = "GenSurf::Split"
    SEVERAL = True   # the panel offers to keep one piece
    ALGO_VERSION = 2  # 2: sides read beside the cut, not from the centre
    CUSTOM_PANEL = "cut"
    HIDE_INPUTS = ("Element",)  # the cutters stay visible
    REQUIRED_LINKS = ("Element", "Cutters")
    INPUT_SLOTS = (
        ("Element", "Element to cut (surface or curve)",
         ("Face", "Shell", "Edge", "Wire"), False),
        ("Cutters", "Cutting elements (surfaces, planes or curves)",
         ("Face", "Shell", "Edge", "Wire"), False, True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element", "Cut",
         "Element to be cut", None),
        ("App::PropertyLinkSubList", "Cutters", "Cut",
         "Elements that do the cutting; their order does not matter", None),
        ("App::PropertyEnumeration", "Keep", "Cut",
         "What is in the result: the picked part, everything except it, or "
         "all the parts", None),
        ("App::PropertyIntegerList", "OtherSides", "Cut",
         "The picked part, as its side of each cutter: 0 where the cutter's "
         "normal points to, 1 on the other side", None),
        ("App::PropertyBool", "ExtendCuts", "Cut",
         "Carry a cut that stops short on to the border of the element",
         True),
        ("App::PropertyDistance", "Tolerance", "Cut",
         "Extra boolean tolerance for near-touching geometry (fuzzy)",
         "0 mm"),
    )
    ENUMS = {"Keep": ("Picked part", "The rest", "All parts")}
    SEGMENTED = ("Keep",)

    @staticmethod
    def side_slot(_element, other):
        return other - 1   # only the element is split: one side per cutter

    def build(self, obj):
        self.portions = ()
        element = resolve_linksub(obj.Element)
        links = one_by_one(obj.Cutters)
        cutters = [cutter_shape_for(link, element) for link in links]
        fuzzy = obj.Tolerance.getValueAs("mm").Value
        if self.algo_version(obj) < 2 and element.ShapeType in _SINGLE \
                and len(cutters) == 1 and obj.Keep == "Picked part":
            kept = _split_keep_v1(element, cutters[0],
                                  self.flipped(obj, 0, 1), fuzzy)
        else:
            kept = self._kept(obj, element, cutters, links, fuzzy)
        return kept[0] if len(kept) == 1 else Part.makeCompound(kept)

    def _kept(self, obj, element, cutters, links, fuzzy):
        cut, used = self._cut(obj, element, cutters, links, fuzzy)
        start = element.Vertexes[0].Point if element.Vertexes else None
        found = cut.signs(0, start, lambda piece, other: side_value(
            piece, cut.shapes[other], start))
        self.portions = [
            Portion(piece, 0, {used[k - 1]: sign
                               for k, sign in signs.items()})
            for piece, signs in zip(cut.parts(0), found)]
        for portion in self.portions:
            picked = self.picked(obj, portion)
            portion.kept = {"Picked part": picked, "The rest": not picked,
                            "All parts": True}[obj.Keep]
        kept = [p.shape for p in self.portions if p.kept]
        if not kept:
            raise self.nothing_kept()
        return kept

    def _cut(self, obj, element, cutters, links, fuzzy):
        """The cut, and the numbers (from 1) of the cutters in it."""
        used = list(range(1, len(cutters) + 1))
        if obj.ExtendCuts:
            cut = cut_through([element, *cutters], fuzzy, reach=True)
        else:
            cut = Cut(element, *cutters, fuzzy=fuzzy)
        idle = [k for k in used if not cut.divides(0, k)]
        if not idle:
            return cut, used
        if len(idle) == len(used):
            cut.pieces(0)   # says how far it is off
            raise NotCutThrough()
        self.report(obj, GenSurfError(
            "cutter-unused", " and ".join(name_of(links[k - 1]) for k in idle)
            + " does not cut the element in two and was left out",
            ("Cutters",), severity=WARNING))
        # without the slit that it leaves
        used = [k for k in used if k not in idle]
        cut = Cut(element, *(cut.shapes[k] for k in used), fuzzy=fuzzy,
                  traces=[t.to(used.index(t.cutter) + 1) for t in cut.traces
                          if t.cutter in used])
        return cut, used


def make_split(doc, name="Cut"):
    return make_feature(doc, Split, name)


register(Split, make_split)
