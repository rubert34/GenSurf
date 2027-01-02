"""Two-View Curve: the curve in space whose two views are given.

A designer draws what a line looks like from the side and from above; the
result looks like the one along the first direction and like the other along
the second. Without a picked direction, a curve is seen square to its plane
(a sketch: square to the sketch, also if it holds a straight line only).

Where one curve is longer than the other as both see it, the result ends
with the shorter one. Several curves can fit, such as the upper and the lower
half where a closed outline meets a closed profile: they are counted, those
that show more of both curves first, then those closer to the curves.

two_views.py finds and draws them.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from . import picks
from .base import (GSFeature, GenSurfError, WARNING, curve_wires,
                   direction_from_link, make_feature, resolve_linksub)
from .registry import register
from .skin import array
from .sweep_contacts import solutions
from .two_views import Crossing

_FLAT = 1e-5    # of its length: a curve this close to a plane lies in it


class TwoViewCurve(GSFeature):
    TYPE_ID = "GenSurf::TwoViewCurve"
    SEVERAL = True   # the panel offers to keep one piece
    REQUIRED_LINKS = ("Curve1", "Curve2")
    INPUT_SLOTS = (
        ("Curve1", "First view: curve or sketch", ("Edge", "Wire"), False),
        ("Curve2", "Second view: curve or sketch", ("Edge", "Wire"), False),
        ("Direction1", "First view, seen along (else square to its curve)",
         ("Edge", "Face"), True),
        ("Direction2", "Second view, seen along (else square to its curve)",
         ("Edge", "Face"), True),
    )
    LABELS = {"AllSolutions": "All solutions"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Curve1", "Two-View Curve",
         "What the result looks like along the first direction", None),
        ("App::PropertyLinkSub", "Curve2", "Two-View Curve",
         "What the result looks like along the second direction", None),
        ("App::PropertyLinkSub", "Direction1", "Two-View Curve",
         "Direction in which the first curve is seen: a line, or a plane "
         "for its normal. Nothing: square to the plane of the curve", None),
        ("App::PropertyLinkSub", "Direction2", "Two-View Curve",
         "Direction in which the second curve is seen: a line, or a plane "
         "for its normal. Nothing: square to the plane of the curve", None),
        ("App::PropertyBool", "AllSolutions", "Two-View Curve",
         "Every curve that fits, instead of one", False),
        ("App::PropertyInteger", "Solution", "Two-View Curve",
         "Which of the curves that fit, counted from 0", 0),
    )

    #: what the last build found out, for the panel
    finding = ""
    _count = 0      # how many curves fit

    def unused(self, obj):
        if self._count == 1:
            return {"AllSolutions", "Solution"}
        return {"Solution"} if obj.AllSolutions else set()

    def build(self, obj):
        self.finding, self._count = "", 0
        shapes = [resolve_linksub(link) for link in (obj.Curve1, obj.Curve2)]
        wires = [curve_wires(shape) for shape in shapes]
        along = [self._direction(obj, k, wires[k - 1]) for k in (1, 2)]
        found, apart = [], []
        for one in wires[0]:
            for two in wires[1]:
                crossing = Crossing(one, two, *along)
                for chain, closed in crossing.chains:
                    found.append(_Found(*crossing.drawn(chain, closed),
                                        crossing.shares(chain),
                                        crossing.beyond(chain)))
                found += [_Found(wire, 0.0, None)
                          for wire in crossing.straight_across()]
                apart.append(crossing)
        if not found:
            raise self._nothing(apart)
        self._count = len(found)
        if len(found) > 1:
            for one in found:
                one.measure(shapes)
            found.sort(key=_Found.rank)
        if not obj.AllSolutions:
            found = [found[obj.Solution % len(found)]]
        self._tell(obj, found)
        return found[0].wire if len(found) == 1 else \
            Part.makeCompound([one.wire for one in found])

    @staticmethod
    def _direction(obj, k, wires):
        """The direction in which curve k is seen."""
        name, link = f"Direction{k}", getattr(obj, f"Curve{k}")
        picked = getattr(obj, name)
        if picked:
            way = direction_from_link(picked)
        elif link[0].TypeId.startswith("Sketcher::"):
            sub = link[1][0] if link[1] else ""
            way = picks.whole_of(link[0], sub).Placement.Rotation.multVec(
                App.Vector(0, 0, 1))
        else:
            way = _square_to(wires, ("first", "second")[k - 1],
                             (f"Curve{k}", name))
        way = array(way)
        return way / np.linalg.norm(way)

    @staticmethod
    def _nothing(tried):
        """Why there is no curve."""
        names = ("Curve1", "Curve2")
        if any(not one.legs and not two.legs and
               one.heights() == two.heights() for c in tried
               for one, two in (c.views,)):
            return GenSurfError(
                "views-edge-on", "from these directions each curve is only a "
                "straight line across the other view, and any curve in the "
                "plane they span looks like that. Pick another direction",
                names)
        ranges = [[c.views[k].heights() for c in tried] for k in (0, 1)]
        (a, b), (c, d) = ((min(r[0] for r in own), max(r[1] for r in own))
                          for own in ranges)
        gap = max(c - b, a - d)
        up = tried[0].space.up
        return GenSurfError(
            "views-apart", Words(
                "the two views have no place in common. Along ({}), which "
                "both of them show, the first curve goes from {:.6g} to "
                "{:.6g} mm and the second from {:.6g} to {:.6g} mm",
                ', '.join(f'{x:.3g}' for x in up + 0.0), a, b, c, d) + (
                Words(
                    ": there are {:.4g} mm between them",
                    gap) if gap > 1e-6 else
                ": they only touch" if gap > -1e-6 else ""), names)

    def _tell(self, obj, found):
        notes = []
        if self._count > 1:
            notes.append(solutions(self._count))
        for k, name in enumerate(("first", "second")):
            shown = [one.shares[k] for one in found if one.shares]
            if len(found) == 1 and shown and shown[0] < 0.9995:
                notes.append(Words(
                    "It shows {:.3g} % of the {} curve",
                    100 * shown[0], name))
            beyond = max(one.beyond[k] for one in found)
            if beyond > 1e-3:
                self.report(obj, GenSurfError(
                    "view-doubles-back", Words(
                        "the {} curve runs out by {:.4g} mm and straight "
                        "back: this part is not in the result",
                        name, beyond), (f"Curve{k + 1}",), severity=WARNING))
        off = max(one.off for one in found)
        notes.append("Exact" if off == 0.0 else
                     Words("At most {:.1e} mm off the two views", off))
        self.finding = joined("\n", notes)
        if off > 1e-4:
            self.report(obj, GenSurfError(
                "views-rough", Words(
                    "the result is up to {:.3g} mm off the two views, "
                    "because it bends very tightly somewhere",
                    off),
                ("Curve1", "Curve2"), severity=WARNING))


class _Found:
    """A curve that fits. shares: how much of each view it shows;
    beyond: how long a part each view has that it cannot show."""

    def __init__(self, wire, off, shares, beyond=(0.0, 0.0)):
        self.wire, self.off, self.shares = wire, off, shares
        self.beyond = beyond
        self.far = 0.0

    def measure(self, shapes):
        """How far it is from both curves, all in all."""
        places = [Part.Vertex(p) for edge in self.wire.Edges
                  for p in edge.discretize(7)]
        self.far = sum(p.distToShape(shape)[0] for p in places
                       for shape in shapes) / len(places)

    def rank(self):
        shown = sum(self.shares) if self.shares else 0.0
        return -round(shown, 3), round(self.far, 6)


def _square_to(wires, which, names):
    """The normal of the plane of a curve."""
    edges = [edge for wire in wires for edge in wire.Edges]
    whole = Part.makeCompound(edges)
    plane = whole.findPlane(_FLAT * max(whole.BoundBox.DiagonalLength, 1e-3))
    rows = np.array([tuple(p) for e in edges for p in e.discretize(9)])
    sizes = np.linalg.svd(rows - rows.mean(axis=0), compute_uv=False)
    straight = len(sizes) < 2 or sizes[1] < _FLAT * sizes[0]
    if plane is not None and not straight:
        return plane.Axis
    raise GenSurfError(
        "direction-needed", Words("the {} curve is ", which)
        + ("straight, and so lies in many planes" if straight else "not flat")
        + ": pick the direction in which it is seen", names)


def make_two_view_curve(doc, name="TwoViewCurve"):
    return make_feature(doc, TwoViewCurve, name)


register(TwoViewCurve, make_two_view_curve)
