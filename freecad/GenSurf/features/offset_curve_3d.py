"""Offset Curve 3D: a curve moved sideways, as seen along a direction.

Seen along the direction, the two curves are parallel at the given distance
(the classic flange or rebate construction); every place keeps its height
along the direction. parallel.py draws the curve as it is seen: corners on
the outside are Sharp or Round, on the inside both sides are cut where they
cross, and what would come closer to the curve than the distance is left
out. Where two cut ends have different heights, both are led to the middle.

Where the curve runs parallel to the direction, it folds back on itself as
seen, and there is no such picture. There the curve is moved place by place,
on the same side throughout, as version 2 did everywhere; a warning says so,
and also when the direction lies in the plane of a flat curve (the curve then
leaves its plane: to stay in it, use the plane's normal as the direction, or
Offset Curve on Surface). Version 1 changed sides at a fold.
"""

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (GSFeature, GSFeatureError, GenSurfError, WARNING,
                   resolve_linksub, direction_from_link, curve_wires,
                   oriented_edge_walk, make_feature, KERNEL_ERRORS)
from .loft_sections import Section
from .parallel import Parallel, smooth_pieces, wires as made_wires
from .registry import register
from .grounds import Flat
from .touching import Plane

_SAMPLES = 48
_PARALLEL = 1e-9  # |direction x tangent| below this: no side defined


class OffsetCurve3D(GSFeature):
    TYPE_ID = "GenSurf::OffsetCurve3D"
    SEVERAL = True   # the panel offers to keep one piece
    #: 1: side = direction x tangent at each sample (switches sides where
    #: the curve folds back seen along the direction); 2: one side kept
    #: throughout; 3: drawn as it is seen, corners and folds put right
    ALGO_VERSION = 3
    REQUIRED_LINKS = ("Curve",)
    INPUT_SLOTS = (
        ("Curve", "Curve to offset", ("Edge", "Wire"), False),
        ("DirectionRef",
         "Direction: straight edge, axis or flat face (optional)",
         ("Edge", "Face"), True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Curve", "Offset Curve 3D",
         "Curve to offset", None),
        ("App::PropertyLinkSub", "DirectionRef", "Offset Curve 3D",
         "The offset is square to this straight edge or axis, or lies along "
         "this flat face", None),
        ("App::PropertyVector", "Direction", "Offset Curve 3D",
         "Direction that the offset is square to, as three numbers",
         App.Vector(0, 0, 1)),
        ("App::PropertyDistance", "Offset", "Offset Curve 3D",
         "Distance between the two curves, as seen along the direction",
         "1 mm"),
        ("App::PropertyBool", "ReverseDirection", "Offset Curve 3D",
         "Offset to the other side", False),
        ("App::PropertyEnumeration", "CornerType", "Offset Curve 3D",
         "Corners on the outside: both sides go on until they meet, or an "
         "arc", None),
    )
    ENUMS = {"CornerType": ("Sharp", "Round")}
    SEGMENTED = ("CornerType",)
    LABELS = {"Offset": "Distance", "CornerType": "Corners",
              "ReverseDirection": "Other side"}

    #: what the last build found out, for the panel
    finding = ""
    _seen = True        # whether the last build drew it as it is seen

    def unused(self, obj):
        names = {"Direction"} if obj.DirectionRef else set()
        return names if self.algo_version(obj) >= 3 and self._seen \
            else names | {"CornerType"}

    def _as_seen(self, obj, wire, d, dist):
        """Version 3, for a curve that is nowhere parallel to the
        direction."""
        section = Section.from_wire(wire)
        plane = Plane(wire.Vertexes[0].Point, d)
        made = Parallel(Flat(plane), smooth_pieces(section), section.closed,
                        lambda _share: -dist, obj.CornerType == "Round",
                        height=plane.height)
        edges = [e for run in made.stretches() for e in made.edges(run)]
        if not edges:
            raise GenSurfError(
                "offset-too-far", Words(
                    "no place on this side is {:g} mm away from the whole "
                    "curve, because it bends too tightly or comes back to "
                    "itself: use a smaller distance",
                    abs(dist)),
                ("Offset",))
        notes = []
        if made.loops:
            notes.append("Left out: what would come closer to the curve than "
                         "the distance.")
        if made.bevelled:
            notes.append("A corner too sharp to go on to its tip is round.")
        if made.steep:
            notes.append("In a tight bend two sides of very different "
                         "heights are led together.")
        self.finding = joined("\n", notes)
        found = made_wires(edges)
        if section.closed and not all(w.isClosed() for w in found):
            self.report(obj, GenSurfError(
                "offset-open", "the result is not closed: as seen along the "
                "direction, the curve is too steep or too tight somewhere "
                "for this distance; look at the gap, or use a smaller one",
                ("Offset",), severity=WARNING))
        return found[0] if len(found) == 1 else Part.makeCompound(found)

    def build(self, obj):
        self.finding, self._seen = "", True
        src = resolve_linksub(obj.Curve)
        wires = curve_wires(src)
        if len(wires) != 1:
            raise GSFeatureError("pick a single connected curve")
        wire = wires[0]

        if obj.DirectionRef:
            d = App.Vector(direction_from_link(obj.DirectionRef))
        else:
            d = App.Vector(obj.Direction)
        if d.Length < 1e-12:
            raise GSFeatureError("the direction is 0, 0, 0")
        d.normalize()

        dist = obj.Offset.getValueAs("mm").Value
        if abs(dist) < 1e-9:
            return wire.copy()
        if obj.ReverseDirection:
            dist = -dist

        walk = oriented_edge_walk(wire, _SAMPLES)
        source = "DirectionRef" if obj.DirectionRef else "Direction"
        if self.algo_version(obj) < 2:
            sides, folds = self._sides_v1(walk, d)
            if folds:
                self.report(obj, GenSurfError(
                    "offset-side-flips",
                    "the offset switches sides where the curve runs "
                    "parallel to the direction; right-click the feature "
                    "and choose Upgrade to current algorithm to keep one "
                    "side", [source], severity=WARNING))
        else:
            sides, folds = self._sides(walk, d)
            in_plane = self._direction_in_plane(wire, d)
            if self.algo_version(obj) >= 3 and not folds and not in_plane \
                    and min(d.cross(tan).Length for samples in walk
                            for _p, tan in samples) > 1e-3:
                return self._as_seen(obj, wire, d, dist)
            self._seen = False
            if in_plane:
                self.report(obj, GenSurfError(
                    "direction-in-curve-plane",
                    "the direction lies in the curve's plane, so the "
                    "offset moves the curve out of its plane; to offset "
                    "within the plane, use the plane's normal as the "
                    "direction, or Offset Curve on Surface",
                    [source], severity=WARNING))
            elif folds:
                self.report(obj, GenSurfError(
                    "tangent-parallel-to-direction",
                    Words(
                        "the curve runs parallel to the direction at {} "
                        "place(s), where it folds back seen along the "
                        "direction; the offset keeps the same side there",
                        folds),
                    [source], severity=WARNING))

        pieces = []
        for samples, edge_sides in zip(walk, sides):
            pts = []
            for (p, _tan), side in zip(samples, edge_sides):
                q = p + side * dist
                if pts and (q - pts[-1]).Length < 1e-9:
                    continue
                pts.append(q)
            if len(pts) < 2:
                continue
            bs = Part.BSplineCurve()
            try:
                bs.interpolate(pts)
            except KERNEL_ERRORS as err:
                raise GSFeatureError(
                    Words("could not fit the offset curve ({})", err))
            pieces.append(bs.toShape())
        if not pieces:
            raise GSFeatureError("offset produced no curve")

        # bridge corner gaps between consecutive edge offsets
        chain = [pieces[0]]
        for nxt in pieces[1:]:
            a = chain[-1].Vertexes[-1].Point
            b = nxt.Vertexes[0].Point
            if (b - a).Length > 1e-7:
                chain.append(Part.makeLine(a, b))
            chain.append(nxt)
        if self.algo_version(obj) >= 3 and wire.isClosed():
            a, b = chain[-1].Vertexes[-1].Point, chain[0].Vertexes[0].Point
            if (b - a).Length > 1e-7:
                chain.append(Part.makeLine(a, b))
        try:
            return Part.Wire(chain)
        except KERNEL_ERRORS:
            return Part.makeCompound(chain)

    @staticmethod
    def _sides_v1(walk, d):
        """Version 1: side = direction x tangent at every sample. Returns
        (sides per edge, number of side reversals inside edges)."""
        sides, folds = [], 0
        for samples in walk:
            edge_sides, prev = [], None
            for _p, tan in samples:
                side = d.cross(tan)
                if side.Length < _PARALLEL:
                    raise GSFeatureError(
                        "curve tangent is parallel to the offset "
                        "direction — the offset side is undefined there")
                side.normalize()
                if prev is not None and side.dot(prev) < 0:
                    folds += 1
                edge_sides.append(side)
                prev = side
            sides.append(edge_sides)
        return sides, folds

    @staticmethod
    def _sides(walk, d):
        """Version 2: direction x tangent, times a sign that toggles where
        the side reverses inside an edge (the tangent passed parallel to
        the direction: a fold), so the offset stays on one side. At a
        corner between edges a reversal is a real turn and is followed.
        Where the tangent is parallel to the direction the neighbouring
        side is used. Returns (sides per edge, number of folds)."""
        raw = [[d.cross(tan) for _p, tan in samples] for samples in walk]
        units = []
        for side in (s for edge in raw for s in edge):
            if side.Length < _PARALLEL:
                units.append(None)
            else:
                side = App.Vector(side)
                side.normalize()
                units.append(side)
        if all(u is None for u in units):
            raise GSFeatureError(
                "the curve runs along the offset direction everywhere — "
                "no offset side exists")
        # parallel samples take their neighbour's side (forward, then
        # backward for a leading run)
        last = None
        for i, u in enumerate(units):
            if u is None:
                units[i] = last
            else:
                last = u
        nxt = None
        for i in range(len(units) - 1, -1, -1):
            if units[i] is None:
                units[i] = nxt
            else:
                nxt = units[i]
        sign, folds, sides, k = 1.0, 0, [], 0
        for edge in raw:
            edge_sides, prev = [], None
            for u in units[k:k + len(edge)]:
                if prev is not None and u.dot(prev) < 0:
                    sign = -sign
                    folds += 1
                prev = u
                edge_sides.append(u * sign)
            sides.append(edge_sides)
            k += len(edge)
        return sides, folds

    @staticmethod
    def _direction_in_plane(wire, d):
        """True for a planar (not straight) curve whose plane contains
        the direction."""
        try:
            plane = wire.findPlane()
        except KERNEL_ERRORS:
            plane = None
        if plane is None:
            return False
        if all(isinstance(e.Curve, Part.Line) for e in wire.Edges) and \
                len(wire.Edges) == 1:
            return False  # a straight line lies in every plane
        normal = App.Vector(plane.Axis)
        return abs(normal.dot(d)) < 1e-6


def make_offset_curve_3d(doc, name="OffsetCurve3D"):
    return make_feature(doc, OffsetCurve3D, name)


register(OffsetCurve3D, make_offset_curve_3d)
