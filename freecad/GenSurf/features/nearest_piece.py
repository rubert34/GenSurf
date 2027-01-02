"""Nearest Piece — one piece of an element that has several.

An intersection, a projection or a cut may give pieces that do not hang
together. This keeps the one that is nearest to a reference, or farthest
from it. The choice is made again at every recompute, so it still holds
when the pieces change their number or their order.
"""

import FreeCAD as App
import Part

from ..words import Words
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   is_datum_plane, make_feature, plane_from_link,
                   resolve_linksub)
from .picks import datum, place_of
from .pieces import pieces
from .registry import register

_ENDLESS = 1e5   # mm: half the size that stands for a datum's own


def _plane_place(link):
    position, normal = plane_from_link(link)
    return position, App.Rotation(App.Vector(0, 0, 1), normal)


def reference_shape(link):
    """A picked reference, datum planes, axes and points included."""
    linked = link[0]
    kind = "Plane" if is_datum_plane(link) else datum(linked)
    if not kind:
        return resolve_linksub(link)
    place = place_of(linked) if datum(linked) else \
        App.Placement(*_plane_place(link))
    if kind == "Plane":
        shape = Part.makePlane(2 * _ENDLESS, 2 * _ENDLESS,
                               type(place.Base)(-_ENDLESS, -_ENDLESS, 0))
    elif kind == "Line":
        shape = Part.makeLine((-_ENDLESS, 0, 0), (_ENDLESS, 0, 0))
    else:
        shape = Part.Vertex(0, 0, 0)
    shape.Placement = place
    return shape


class NearestPiece(GSFeature):
    TYPE_ID = "GenSurf::NearestPiece"
    REQUIRED_LINKS = ("Source", "Reference")
    HIDE_INPUTS = ("Source",)
    WHOLE = ("Source",)
    INPUT_SLOTS = (
        ("Source", "Element with several pieces", (), False),
        ("Reference", "Near what", (), False),
    )
    ENUMS = {"Keep": ("Nearest", "Farthest")}
    SEGMENTED = ("Keep",)
    PROPERTIES = (
        ("App::PropertyLinkSub", "Source", "Piece",
         "The element to take a piece of", None),
        ("App::PropertyLinkSub", "Reference", "Piece",
         "Point, curve, surface, plane, axis or whole element to measure "
         "from", None),
        ("App::PropertyEnumeration", "Keep", "Piece",
         "The piece nearest to the reference, or farthest from it", None),
        ("App::PropertyInteger", "Rank", "Piece",
         "1 is the nearest (or farthest) piece, 2 the next one, and so on",
         1),
    )

    #: what the last build found out, for the panel
    finding = ""

    def build(self, obj):
        self.finding = ""
        found = pieces(resolve_linksub(obj.Source))
        reference = reference_shape(obj.Reference)
        far = [piece.distToShape(reference)[0] for piece in found]
        order = sorted(range(len(found)), key=lambda i: (
            round(far[i], 6) * (1 if obj.Keep == "Nearest" else -1), i))
        if not 1 <= obj.Rank <= len(found):
            raise GSFeatureError(Words(
                "there are {} pieces: the rank goes from 1 to {}",
                len(found), len(found)))
        k = order[obj.Rank - 1]
        if len(found) == 1:
            self.finding = "The element is in one piece"
        else:
            self.finding = (Words(
                "{} pieces; this one is {:.3f} mm away",
                len(found), far[k]))
            ties = [i for i in order if i != k and abs(far[i] - far[k])
                    < 1e-6]
            if ties:
                self.report(obj, GenSurfError(
                    "piece-tie", Words(
                        "{} pieces are equally far from the reference; pick "
                        "another one to be sure which is kept",
                        len(ties) + 1), ("Reference",), severity=WARNING))
        return found[k].copy()


def make_nearest_piece(doc, name="NearestPiece"):
    return make_feature(doc, NearestPiece, name)


register(NearestPiece, make_nearest_piece)
