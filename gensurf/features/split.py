"""Split — cut an element by a cutter and keep one side.

The element (a face, an edge, a solid, or several joined ones) is cut
into connected pieces (see cutting.py); a deterministic side rule then
selects which pieces survive, and KeepOtherSide flips it.

Side rules:
  * cutter has faces          — along the cutter's normal, read right
                                beside the cut (works for surface and
                                curve elements alike).
  * curve cutting a surface   — along (element normal x cutter tangent),
                                read right beside the cut.
  * curve cutting a curve     — the piece containing the element's start
                                vertex is the default side.

Datum planes (App::Plane or a GenSurf datum plane) used as cutters are
expanded to a face large enough to cover the whole element — the plane
is infinite conceptually; its display patch size must not matter.
"""

import FreeCAD as App
import Part

from .base import (GSFeature, GSFeatureError, GenSurfError,
                   resolve_linksub, make_feature, plane_from_link)
from .cutting import Cut, NotCutThrough
from .registry import register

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
        Cut(element, cutter, fuzzy).pieces()   # refuses it, says why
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
    return kept_pieces(Cut(element, cutter, fuzzy), 0, keep_other)


class Split(GSFeature):
    TYPE_ID = "GenSurf::Split"
    ALGO_VERSION = 2  # 2: sides read beside the cut, not from the centre
    HIDE_INPUTS = ("Element",)  # the cutter stays visible
    REQUIRED_LINKS = ("Element", "Cutter")
    INPUT_SLOTS = (
        ("Element", "Element to split (surface or curve)",
         ("Face", "Shell", "Edge", "Wire"), False),
        ("Cutter", "Cutting element (surface, plane or curve)",
         ("Face", "Shell", "Edge", "Wire"), False),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Element", "Split",
         "Element to be split", None),
        ("App::PropertyLinkSub", "Cutter", "Split",
         "Element that does the cutting", None),
        ("App::PropertyBool", "KeepOtherSide", "Split",
         "Keep the other side of the cut", False),
        ("App::PropertyDistance", "Tolerance", "Split",
         "Extra boolean tolerance for near-touching geometry (fuzzy)",
         "0 mm"),
    )

    def build(self, obj):
        element = resolve_linksub(obj.Element)
        cutter = cutter_shape_for(obj.Cutter, element)
        fuzzy = getattr(obj, "Tolerance", None)
        fuzzy = fuzzy.getValueAs("mm").Value if fuzzy else 0.0
        kept = split_keep(element, cutter, obj.KeepOtherSide, fuzzy,
                          self.algo_version(obj))
        return kept[0] if len(kept) == 1 else Part.makeCompound(kept)


def make_split(doc, name="Split"):
    return make_feature(doc, Split, name)


register(Split, make_split)
