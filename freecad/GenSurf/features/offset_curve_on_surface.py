"""Offset Curve on Surface: a curve at a distance from another one, lying on
the same support (parallel.py draws it).

  * The distance is measured along the support (Geodesic) or straight
    through space (Euclidean); on a plane that is the same.
  * It can change from one end of the curve to the other, or be the one at
    which the curve goes through a point.
  * Corners on the outside are Sharp, both sides going on until they meet,
    or Round. Where the curve bends more tightly than the distance, or comes
    back to itself, the loops this makes are left out.
  * One side or both, and several curves at equal steps.
  * The open ends can go on up to the border of the support.

On a plane, lines and circles stay lines and circles. A curved support may
be several joined faces. Where it ends, so does the result.

Files from before algorithm 2 keep what they had: the kernel's offset on a
plane, and single points moved sideways on a curved face.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (GSFeature, GSFeatureError, GenSurfError, KERNEL_ERRORS,
                   WARNING, curve_wires, is_datum_plane, make_feature,
                   oriented_edge_walk, plane_from_link, resolve_linksub)
from .feet import laid
from .grounds import Curved, Flat
from .loft_sections import Section
from .parallel import Parallel, Source, smooth_pieces, wires as made_wires
from .registry import register
from .touching import Plane
from .turns import on_edge

_SAMPLES = 60
_OFF = 1e-4         # mm: what still lies on the support
_MANY = 100         # curves at once


class OffsetCurveOnSurface(GSFeature):
    TYPE_ID = "GenSurf::OffsetCurveOnSurface"
    ALGO_VERSION = 2    # 2: parallel.py
    SEVERAL = True   # the panel offers to keep one piece
    REQUIRED_LINKS = ("Curve",)
    INPUT_SLOTS = (
        ("Curve", "Curve to offset", ("Edge", "Wire"), False),
        ("Support", "Surface it lies on (else the curve's own plane)",
         ("Face", "Shell"), True),
        ("Point", "Point that it goes through (optional)",
         ("Vertex",), True),
    )
    ENUMS = {
        "DistanceMode": ("Euclidean", "Geodesic"),
        "DistanceChange": ("Constant", "Linear", "Smooth"),
        "CornerType": ("Sharp", "Round"),
    }
    SEGMENTED = ("DistanceMode", "DistanceChange", "CornerType")
    LABELS = {"DistanceMode": "Measured", "DistanceChange": "Along the curve",
              "CornerType": "Corners", "EndDistance": "Distance at the end",
              "ReverseDirection": "Other side", "BothSides": "Both sides",
              "Copies": "Curves per side", "ToBorder": "Up to the border"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Curve", "Offset Curve",
         "Curve to offset", None),
        ("App::PropertyLinkSub", "Support", "Offset Curve",
         "Support surface the offset lies on", None),
        ("App::PropertyDistance", "Distance", "Offset Curve",
         "Distance from the curve; where it changes, at the start", "1 mm"),
        ("App::PropertyLinkSub", "Point", "Offset Curve",
         "Overrides Distance: the offset passes through this point",
         None),
        ("App::PropertyEnumeration", "DistanceMode", "Offset Curve",
         "Euclidean: in a straight line. Geodesic: along the surface, as "
         "with a tape measure", None),
        ("App::PropertyEnumeration", "DistanceChange", "Offset Curve",
         "Constant, or changing evenly or with a smooth start and end from "
         "Distance to EndDistance", None),
        ("App::PropertyDistance", "EndDistance", "Offset Curve",
         "Distance at the end of the curve, where it changes", "2 mm"),
        ("App::PropertyEnumeration", "CornerType", "Offset Curve",
         "Outside a corner of the curve: both sides go on until they meet, "
         "or an arc", None),
        ("App::PropertyBool", "ReverseDirection", "Offset Curve",
         "Offset to the other side", False),
        ("App::PropertyBool", "BothSides", "Offset Curve",
         "Create the offset on both sides", False),
        ("App::PropertyInteger", "Copies", "Offset Curve",
         "How many curves on each side, at equal steps", 1),
        ("App::PropertyBool", "ToBorder", "Offset Curve",
         "Open ends go on up to the border of the support", False),
    )

    #: what the last build found out, for the panel
    finding = ""

    def unused(self, obj):
        """Options without effect at the moment."""
        out = set()
        if self.algo_version(obj) < 2:
            out |= {"DistanceChange", "EndDistance", "Copies", "ToBorder"}
        if obj.Point:
            out |= {"Distance", "ReverseDirection", "DistanceChange"}
        if obj.Point or obj.DistanceChange == "Constant":
            out.add("EndDistance")
        planar = plane_from_link(obj.Support) if obj.Support else None
        if not obj.Support or planar is not None:
            out.add("DistanceMode")
        if not obj.Support or is_datum_plane(obj.Support) or \
                getattr(obj.Support[0], "TypeId", "") == "App::Plane":
            out.add("ToBorder")
        return out

    def filled(self, obj, prop):
        """A border of the support has only one side with something on it:
        start with that one."""
        if prop not in ("Curve", "Support") or obj.Point or not (
                obj.Curve and obj.Support):
            return
        try:
            wires = curve_wires(resolve_linksub(obj.Curve))
            ground, wire, _off = self._ground(obj, wires[0])
            section = Section.from_wire(wire)
            if ground.face is None and ground.exact:
                return      # a plane without end
            pieces = smooth_pieces(section)
            source = Source(ground, pieces, section.closed)
            spot, way = ground.along(pieces[len(pieces) // 2], 0.5)
            side = ground.side(spot, way) * self._sign(obj, source)
            small = 1e-3 * section.length
            there = [new is not None and ground.holds(new) for new in (
                ground.walk(spot, side, small),
                ground.walk(spot, side, -small))]
        except (GSFeatureError, *KERNEL_ERRORS):
            return          # the preview says what is wrong
        if there == [False, True]:
            obj.ReverseDirection = not obj.ReverseDirection

    @staticmethod
    def _sign(obj, source):
        """Which way a positive distance goes."""
        sign = source.outward() if source.closed and source.ground.exact \
            else 1.0
        return -sign if obj.ReverseDirection else sign

    # -- algorithm 2 -------------------------------------------------------

    def _ground(self, obj, wire):
        """(the support, the curve on it, whether it was off it)"""
        planar = plane_from_link(obj.Support) if obj.Support else None
        if planar is None and obj.Support:
            shape = resolve_linksub(obj.Support)
            if not shape.Faces:
                raise GSFeatureError("the support has no surface")
            ground = Curved(shape.Faces, obj.DistanceMode == "Euclidean")
            off = max(shape.distToShape(Part.Vertex(p))[0]
                      for e in wire.Edges for p in e.discretize(24))
            if off > _OFF:
                edges, _feet = laid(wire.Edges, shape.Faces, 1e-5)
                found = made_wires(edges) if edges else []
                if len(found) != 1:
                    raise GenSurfError(
                        "curve-off-support", Words(
                            "the curve is {:.3g} mm off the support, and "
                            "cannot be put onto it in one piece",
                            off), ("Curve", "Support"))
                wire = found[0]
            return ground, wire, off if off > _OFF else 0.0
        face = None
        if planar is not None:
            place, normal = planar
            if not self._endless(obj.Support):
                face = resolve_linksub(obj.Support).Faces[0]
        else:
            found = Part.makeCompound(wire.Edges).findPlane()
            normal = App.Vector(0, 0, 1)
            if found is not None:
                normal = App.Vector(found.Axis)
                if min(normal, key=lambda c: (-abs(round(c, 9)), c)) < 0:
                    normal = normal.negative()
            elif len(wire.Edges) > 1 or not isinstance(
                    wire.Edges[0].Curve, Part.Line):
                raise GenSurfError(
                    "support-needed", "the curve is not flat: give the "
                    "surface it lies on", ("Support",))
            place = wire.Vertexes[0].Point
        plane = Plane(place, normal)
        rises = [plane.height(p) for e in wire.Edges for p in e.discretize(24)]
        off = max(rises) - min(rises)
        if off < _OFF:      # beside the plane, at its own level
            plane = Plane(plane.place((0.0, 0.0)) + plane.normal * rises[0],
                          normal)
        return Flat(plane, face), wire, off if off >= _OFF else 0.0

    @staticmethod
    def _endless(link):
        return is_datum_plane(link) or \
            getattr(link[0], "TypeId", "") == "App::Plane"

    def _through(self, obj, source, ground, sharp):
        """The signed distance at which the curve goes through Point."""
        from .point import _vertex_point
        point = _vertex_point(obj.Point, "Point")
        if ground.exact:
            place = ground.plane.flat(point)
            far = abs(ground.plane.height(point))
            if far > _OFF:
                self._aside = (Words(
                    "The point is {:.3g} mm off the plane; what counts is "
                    "its projection.",
                    far))
        else:
            far, pairs, _i = Part.Compound(ground.faces).distToShape(
                Part.Vertex(point))
            if far > _OFF:
                self.report(obj, GenSurfError(
                    "point-off-support", Words(
                        "the point is {:.3g} mm away from the support; the "
                        "curve goes through the nearest place on it",
                        far), ("Point",), severity=WARNING))
            place = np.array(tuple(pairs[0][0]))
        foot, short = source.nearest(place)
        if short < 1e-7:
            raise GenSurfError("point-on-curve", "the point lies on the "
                               "curve", ("Point",))
        i, x = foot
        spot = ground.spot(source.pieces[i].at(x)[1])
        found = ground.reach(spot, place)
        way = found[1] if found else (place - spot.point) / short
        sides = [ground.side(spot, ground.tangent(
            spot, source.pieces[n].tangent(y)))
            for n, y in source.around(foot)]
        most = [float(way @ side) for side in sides]
        if source.at_end(foot) and abs(most[0]) < 1.0 - 1e-5 and \
                not obj.ToBorder:
            raise GenSurfError(
                "point-past-the-end", "the point lies past the end of the "
                "curve, not beside it", ("Point",))
        sign = 1.0 if sum(most) >= 0 else -1.0
        share = max(sign * m for m in most) if (
            sharp and len(most) > 1 or source.at_end(foot)) else 1.0
        return sign * short * max(share, 1e-3), place

    def _drawn(self, obj, ground, pieces, closed, law, constant):
        made = Parallel(ground, pieces, closed, law,
                        obj.CornerType == "Round",
                        obj.ToBorder and "ToBorder" not in self.unused(obj),
                        constant=constant)
        runs = made.stretches()
        return made, [e for run in runs for e in made.edges(run)]

    def _build_v2(self, obj, wire):
        ground, wire, off = self._ground(obj, wire)
        notes, self._aside = [], ""
        if off:
            notes.append(Words(
                "The curve is {:.3g} mm off the support; what counts is its "
                "projection.",
                off))
        section = Section.from_wire(wire)
        pieces, closed = smooth_pieces(section), section.closed
        source = Source(ground, pieces, closed)
        sign = self._sign(obj, source)
        changes = obj.DistanceChange != "Constant" and not obj.Point
        first = obj.Distance.getValueAs("mm").Value * sign
        last = obj.EndDistance.getValueAs("mm").Value * sign
        place = None
        if obj.Point:
            first, place = self._through(obj, source, ground,
                                         obj.CornerType == "Sharp")
        elif abs(first) < 1e-9 and not changes:
            return wire.copy()
        if changes and closed and abs(first - last) > 1e-9:
            raise GenSurfError(
                "closed-curve-changes", "the curve is closed, so the "
                "distance has to end as it starts: choose Constant",
                ("DistanceChange",))

        def law(factor):
            if not changes:
                return lambda _share: factor * first
            smooth = obj.DistanceChange == "Smooth"

            def at(s):
                s = s * s * (3.0 - 2.0 * s) if smooth else s
                return factor * (first + (last - first) * s)
            return at
        if place is not None:
            first = self._led_through(obj, ground, pieces, closed, first,
                                      place)
        count = max(1, min(int(obj.Copies), _MANY))
        out, missing = [], []
        cut = loops = arcs = gaps = endless = False
        for side in (1.0, -1.0) if obj.BothSides else (1.0,):
            for k in range(1, count + 1):
                made, edges = self._drawn(obj, ground, pieces, closed,
                                          law(side * k), not changes)
                cut |= made.beside
                loops |= made.loops
                arcs |= made.bevelled
                gaps |= made.open
                endless |= made.unended
                if edges:
                    out.append(made_wires(edges))
                else:
                    missing.append((side * k, made))
        if not out:
            raise self._nothing(missing[0][1], first)
        if missing:
            self.report(obj, GenSurfError(
                "offsets-missing", Words(
                    "{} of {} curves are missing: nothing of them is left at "
                    "their distance",
                    len(missing),
                    len(missing) + len(out)), ("Copies", "BothSides"),
                severity=WARNING))
        if gaps:
            self.report(obj, GenSurfError(
                "corner-open", "a corner could not be closed on this "
                "support, so there is a gap", ("CornerType",),
                severity=WARNING))
        if loops:
            notes.append("Left out: what would come closer to the curve than "
                         "the distance.")
        if self._aside:
            notes.append(self._aside)
        if endless:
            notes.append("There is no border ahead of an end, so it stays.")
        if cut:
            notes.append("It ends where the support does.")
        if arcs:
            notes.append("A corner too sharp to go on to its tip is round.")
        self.finding = joined("\n", notes)
        found = [w for wires in out for w in wires]
        return found[0] if len(found) == 1 else Part.makeCompound(found)

    def _led_through(self, obj, ground, pieces, closed, first, place):
        """The distance, corrected until the curve goes through the point
        (next to a corner, and through space on a curved support, it is not
        the distance to the point)."""
        spot = Part.Vertex(ground.put(place, 0.0))
        best = None
        for _ in range(8):
            _made, edges = self._drawn(obj, ground, pieces, closed,
                                       lambda _s, d=first: d, True)
            miss = Part.makeCompound(edges).distToShape(spot)[0] if edges \
                else abs(first)
            if best is None or miss < best[0]:
                best, step = (miss, first), miss
            elif step > 0:
                step = -step    # it was the other way
            else:
                break
            if best[0] < 1e-6:
                break
            first = best[1] + (step if best[1] > 0 else -step)
        if best[0] > 1e-3:
            raise GenSurfError(
                "point-not-reached", Words(
                    "no offset of the curve goes through the point; the "
                    "nearest one passes it at {:.3g} mm",
                    best[0]),
                ("Point",))
        return best[1]

    @staticmethod
    def _nothing(made, distance):
        if made.beside or not made.lanes:
            return GenSurfError(
                "offset-beside-support", "at this distance the curve would "
                "lie beside the support: use the other side, or a smaller "
                "distance", ("Distance", "ReverseDirection"))
        return GenSurfError(
            "offset-too-far", Words(
                "no place on this side is {:g} mm away from the whole curve, "
                "because it bends too tightly or comes back to itself: use a "
                "smaller distance",
                abs(distance)), ("Distance",))

    # -- planar (exact) path ----------------------------------------------

    @staticmethod
    def _planar_offset(wire, dist, corner, normal):
        # single straight segment: no intrinsic plane — plain translation
        if len(wire.Edges) == 1 and isinstance(wire.Edges[0].Curve,
                                               Part.Line):
            t = App.Vector(wire.Edges[0].tangentAt(
                wire.Edges[0].FirstParameter))
            s = t.cross(normal)
            if s.Length < 1e-9:
                raise GSFeatureError(
                    "the line stands square to the plane: pick a surface "
                    "that it lies on")
            s.normalize()
            a = wire.Edges[0].Vertexes[0].Point + s * dist
            b = wire.Edges[0].Vertexes[-1].Point + s * dist
            return Part.Wire([Part.makeLine(a, b)])
        join = 2 if corner == "Sharp" else 0
        try:
            off = wire.makeOffset2D(dist, join, False, True)  # open result
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words(
                "offset failed at {} mm ({})",
                dist, err))
        if not off.Edges:
            raise GSFeatureError(Words("offset at {} mm is empty", dist))
        return off

    # -- curved-support (sampled) path ------------------------------------

    @staticmethod
    def _side_dir(face, p, tangent):
        u, v = face.Surface.parameter(p)
        n = face.normalAt(u, v)
        s = tangent.cross(n)
        if s.Length < 1e-9:
            raise GSFeatureError(
                "the curve stands square to the surface somewhere, so it has "
                "no side there: pick the surface that it lies on")
        s.normalize()
        return s

    @staticmethod
    def _project(face, p):
        u, v = face.Surface.parameter(p)
        return App.Vector(face.Surface.value(u, v))

    def _sampled_offset(self, wire, face, dist, mode):
        pts = []
        n_samples = max(8, _SAMPLES // max(1, len(wire.Edges)))
        # walk in travel order so reversed edges don't flip the side
        for samples in oriented_edge_walk(wire, n_samples):
            for p, tan in samples:
                if pts and (p - pts[-1][0]).Length < 1e-9:
                    continue
                pts.append((p, tan))

        out = []
        sign = 1.0 if dist >= 0 else -1.0
        d = abs(dist)
        for p, tan in pts:
            s = self._side_dir(face, p, tan) * sign
            if mode == "Geodesic":
                steps = max(8, int(d / max(d / 24.0, 1e-3)))
                step = d / steps
                cur, direc = App.Vector(p), App.Vector(s)
                for _ in range(steps):
                    nxt = self._project(face, cur + direc * step)
                    move = nxt - cur
                    if move.Length < 1e-12:
                        break
                    direc = move.normalize()
                    cur = nxt
                out.append(cur)
            else:  # Euclidean: converge |q - p| = d on the surface
                q = self._project(face, p + s * d)
                for _ in range(4):
                    w = q - p
                    if w.Length < 1e-9:
                        break
                    q = self._project(face, p + w.normalize() * d)
                out.append(q)

        if len(out) < 2:
            raise GSFeatureError("offset collapsed to a point")
        bs = Part.BSplineCurve()
        try:
            bs.interpolate(out)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(Words(
                "could not fit the offset curve ({})",
                err))
        return Part.Wire([bs.toShape()])

    # -- distances / sides -------------------------------------------------

    def _point_distance(self, obj, wire, face):
        """Signed offset so the result passes through obj.Point."""
        from .point import _vertex_point
        pt = _vertex_point(obj.Point, "Point")
        dist, pairs, _info = Part.Vertex(pt).distToShape(wire)
        if dist < 1e-9:
            raise GSFeatureError("the point lies on the curve")
        on_curve = pairs[0][1]
        # tangent at the closest point
        best, tan = None, None
        for e in wire.Edges:
            try:
                t = on_edge(e, on_curve)
            except KERNEL_ERRORS:
                continue
            q = e.valueAt(t)
            dd = (q - on_curve).Length
            if best is None or dd < best:
                best, tan = dd, App.Vector(e.tangentAt(t))
        if tan is None:
            tan = App.Vector(1, 0, 0)
        if face is not None:
            s = self._side_dir(face, on_curve, tan)
        else:
            plane = Part.makeCompound(wire.Edges).findPlane()
            n = plane.Axis if plane else App.Vector(0, 0, 1)
            s = tan.cross(n)
            if s.Length < 1e-9:
                raise GSFeatureError(
                    "the curve stands square to the plane there: pick a "
                    "surface that it lies on")
            s.normalize()
        side = 1.0 if (pt - on_curve).dot(s) >= 0 else -1.0
        return dist * side

    def build(self, obj):
        self.finding = ""
        src = resolve_linksub(obj.Curve)
        wires = curve_wires(src)
        if len(wires) != 1:
            raise GSFeatureError("pick a single connected curve")
        wire = wires[0]
        if self.algo_version(obj) >= 2:
            return self._build_v2(obj, wire)

        face, normal = None, None
        planar = plane_from_link(obj.Support) if obj.Support else None
        if planar is not None:
            normal = planar[1]
        elif obj.Support:
            sup = resolve_linksub(obj.Support)
            faces = [sup] if sup.ShapeType == "Face" else sup.Faces
            if not faces:
                raise GSFeatureError(
                    "what is picked as the surface has no face")
            face = faces[0]
        else:
            plane = Part.makeCompound(wire.Edges).findPlane()
            if plane is None:
                is_line = len(wire.Edges) == 1 and isinstance(
                    wire.Edges[0].Curve, Part.Line)
                if not is_line:
                    raise GSFeatureError(
                        "the curve is not flat: pick the surface that it "
                        "lies on")
                normal = App.Vector(0, 0, 1)  # default plane for a line
            else:
                normal = plane.Axis

        if obj.Point:
            dist = self._point_distance(obj, wire, face)
        else:
            dist = obj.Distance.getValueAs("mm").Value
            if abs(dist) < 1e-9:
                return wire.copy()
            if obj.ReverseDirection:
                dist = -dist

        def one_side(d):
            if face is not None:
                return self._sampled_offset(wire, face, d, obj.DistanceMode)
            return self._planar_offset(wire, d, obj.CornerType, normal)

        result = one_side(dist)
        if obj.BothSides and not obj.Point:
            other = one_side(-dist)
            result = Part.makeCompound([result, other])
        return result


def make_offset_curve_on_surface(doc, name="OffsetCurveOnSurface"):
    return make_feature(doc, OffsetCurveOnSurface, name)


register(OffsetCurveOnSurface, make_offset_curve_on_surface)
