"""The surface half of Extend: faces continued past picked edges.

Where the exact continuation is wanted (or is the same as what was asked:
a plane continued straight), the face itself is made larger and stays one
face on one surface. An untrimmed face gets new limits and stays
untrimmed; a trimmed one gets a new outline on the larger surface.
Otherwise a strip is built next to the edge and joined to it.
"""

import math

import FreeCAD as App
import Part

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS
from .continuation import grown_surface
from .known import Known
from .extend_border import Border
from .skinning import lighten, skin_curves
from .sweep_engine import sewn

_TOUCH = 1e-6

#: how far a new edge may be from where it should be, in mm
_TOL = 2e-6
#: how far strips that should meet may be apart before it is reported
_PART = 1e-3
_MOST = 128


def joined(faces, tolerance=1e-5):
    return faces[0] if len(faces) == 1 else sewn(faces, tolerance)


def _spots(first, last, count):
    return [first + (last - first) * i / count for i in range(count + 1)]


# -- the far edge of a strip ----------------------------------------------


class Tip:
    """The far edge of an extension on the (larger) surface itself."""

    def __init__(self, border, length):
        self.border = border
        self._uv = {}
        self.length = length
        count, self.curve = 8, None
        self.line = self._on_a_line(count)
        while not self.line:
            self.curve = self._through(count)
            if self._miss(count) < _TOL or count >= _MOST:
                break
            count *= 2
        self.points = [self.at(t) for t in
                       _spots(border.first, border.last, count)]

    def at(self, t):
        if t not in self._uv:
            self._uv[t] = self.border.path(t).uv(self.length)
        return self._uv[t]

    @property
    def ends(self):
        return self.at(self.border.first), self.at(self.border.last)

    def _on_a_line(self, count):
        b = self.border
        spots = [self.at(t) for t in _spots(b.first, b.last, count)]
        (u0, v0), (u1, v1) = spots[0], spots[-1]
        size = math.hypot(u1 - u0, v1 - v0)
        if size < 1e-12:
            return False
        return all(abs((u - u0) * (v1 - v0) - (v - v0) * (u1 - u0)) / size
                   < 1e-9 * max(size, 1.0) for u, v in spots)

    def _through(self, count):
        b = self.border
        ts = _spots(b.first, b.last, count)
        curve = Part.BSplineCurve()
        try:
            curve.interpolate(Points=[App.Vector(*self.at(t), 0.0)
                                      for t in ts], Parameters=ts)
        except KERNEL_ERRORS:
            raise GenSurfError(
                "edge-vanishes", "the new edge would shrink to a point; use "
                "a shorter length", ("Length",))
        flat = Part.Geom2d.BSplineCurve2d()
        flat.buildFromPolesMultsKnots(
            [App.Base.Vector2d(p.x, p.y) for p in curve.getPoles()],
            curve.getMultiplicities(), curve.getKnots(), False,
            curve.Degree)
        return flat

    def _miss(self, count):
        b, surface = self.border, self.border.surface
        ts = _spots(b.first, b.last, count)
        worst = 0.0
        for t0, t1 in zip(ts, ts[1:]):
            t = (t0 + t1) / 2.0
            p = self.curve.value(t)
            worst = max(worst, (surface.value(p.x, p.y)
                                - surface.value(*self.at(t))).Length)
        return worst

    def edge(self, surface):
        if self.line:
            return _line(surface, *self.ends)
        if isinstance(surface, Part.Plane):
            arc = self._arc(surface)
            if arc is not None:
                return arc
        return self.curve.toShape(surface, self.border.first,
                                  self.border.last)

    def _arc(self, plane):
        """The edge as a true circle or arc, where it is one."""
        points = [plane.value(*uv) for uv in self.points]
        n = len(points) - 1
        try:
            circle = Part.Arc(points[0], points[n // 3],
                              points[2 * n // 3]).toShape().Curve
        except KERNEL_ERRORS:
            return None
        if any(abs((p - circle.Location).Length - circle.Radius) > 1e-7
               for p in points):
            return None
        if self.border.closed:
            return circle.toShape()
        return Part.Arc(points[0], points[n // 2], points[-1]).toShape()


def _line(surface, a, b):
    return Part.Geom2d.Line2dSegment(
        App.Base.Vector2d(*a), App.Base.Vector2d(*b)).toShape(surface)


def _straight(curve, first, last):
    """Whether a curve in the parameters is a straight line."""
    if isinstance(curve, Part.Geom2d.Line2d):
        return True
    places = [curve.value(first + (last - first) * k / 16.0)
              for k in range(17)]
    a, b = places[0], places[-1]
    x, y = b.x - a.x, b.y - a.y
    return x * x + y * y > 0.0 and all(
        abs((p.x - a.x) * y - (p.y - a.y) * x) < 1e-9 * (x * x + y * y)
        for p in places)


def _loop(edges):
    """A wire of edges that follow each other. What a cut or a fillet left
    behind may meet less closely than the kernel asks for: it would leave
    such an edge out without a word."""
    if len(edges) > 1:
        ends = [[v.Point for v in edge.Vertexes] for edge in edges]
        loose = max(min(p.distanceToPoint(q) for p in ends[i - 1]
                        for q in ends[i]) for i in range(len(ends)))
        if 1e-7 < loose < 1e-3:
            edges = [edge.copy() for edge in edges]
            for edge in edges:
                edge.fixTolerance(1.5 * loose, Part.Vertex)
    wire = Part.Wire(edges)
    if len(wire.Edges) != len(edges):
        raise GenSurfError("overlaps", "the new outline does not close",
                           ("Length",))
    return wire


def _face(surface, wire):
    """The face inside a wire, put right where its edges do not all run the
    way the kernel expects."""
    face = Part.Face(surface, wire)
    if not face.isNull() and not face.isValid():
        face.validate()
    return face


def _with_holes(surface, outline, wires):
    """The face inside an outline, with holes. A hole has to run the other
    way round than the outline, and which way it runs is not known."""
    def face(holes=()):
        made = _face(surface, outline)
        if holes:
            made.cutHoles(list(holes))
        return made
    full, right = face().Area, []
    for wire in wires:
        want = full - _face(surface, wire).Area
        for way in (wire, wire.reversed()):
            trial = face([way])
            if trial.isValid() and abs(trial.Area - want) < 1e-4 * full:
                break
        right.append(way)
    return face(right)


def _in_order(border, points):
    """Does the new edge run the way the old one does? It turns round
    where an inside corner or a hole is smaller than the length."""
    n = len(points) - 1
    for i, (p, q) in enumerate(zip(points, points[1:])):
        t = border.first + (border.last - border.first) * (i + 0.5) / n
        if (q - p).dot(border.at(t).along) < 0.0:
            raise GenSurfError(
                "edge-vanishes", "the edge curves so much that its new "
                "position would cross itself; use a shorter length",
                ("Length",))


# -- one face --------------------------------------------------------------


class Job:
    """One face and its picked edges."""

    def __init__(self, face, edges, shared):
        self.face, self.surface = face, face.Surface
        self.borders = [Border(face, e) for e in edges]
        self.shared = shared   # edges the face shares with other faces
        self.meets = False     # a side runs along such an edge
        for border in self.borders:
            border.settle(lambda p, b=border: self._next_to(b, p))
        self.box = list(face.ParameterRange)
        self.seams = Known(e for e in face.Edges if e.isSeam(face))
        self.sides = self._sides()

    def border_of(self, edge):
        return next((b for b in self.borders if b.edge.isSame(edge)), None)

    def _next_to(self, border, point):
        for edge in self.face.Edges:
            if edge.isSame(border.edge) or edge.Length < _TOUCH:
                continue
            if any((v.Point - point).Length < _TOUCH
                   for v in edge.Vertexes):
                if edge in self.shared:
                    self.meets = True
                return edge, self.border_of(edge)
        return None

    def _sides(self):
        """{side: its picked borders} when the face fills a rectangle of
        its surface's parameters and whole sides are picked; side is
        (0 or 1, 0 or 1): which parameter, and its low or high end. Else
        None."""
        picked, missed = {}, set()
        for edge in self.face.OuterWire.Edges:
            found = self.face.curveOnSurface(edge)
            if found is None:
                return None
            curve, first, last = found
            spots = [curve.value(t) for t in _spots(first, last, 4)]
            for k in (0, 1):
                size = self.box[2 * k + 1] - self.box[2 * k]
                for end in (0, 1):
                    at = self.box[2 * k + end]
                    if all(abs((p.x, p.y)[k] - at) < 1e-7 * size
                           for p in spots):
                        side = k, end
                        break
                else:
                    continue
                break
            else:
                return None
            border = self.border_of(edge)
            if border is None:
                missed.add(side)
            else:
                picked.setdefault(side, []).append(border)
        if missed & set(picked) or \
                sum(map(len, picked.values())) != len(self.borders):
            return None
        return picked

    # -- exact ------------------------------------------------------------

    def exact(self, length, reach, separate):
        """(the face made larger, [strips], [points of the new edges])"""
        if length < 0.0:
            return self._shorter(length, reach)
        for border in self.borders:
            for t in _spots(border.first, border.last, 4):
                border.path(t).check(length, reach)
        found = self._by_limits(length, reach, separate) \
            if self.sides and not self.meets else None
        return found or self._by_outline(length)

    def _shorter(self, length, reach):
        """The face without a band along the picked edges."""
        if self.sides and not self.meets:
            found = self._by_limits(length, reach, False)
            if found:
                return found[0], [], []
        edges = [Tip(b, length).edge(self.surface) for b in self.borders]
        _all, images = self.face.generalFuse(edges)
        faces = [f for shape in images[0] for f in shape.Faces]
        gone = [Part.Vertex(b.edge.valueAt((b.first + b.last) / 2.0))
                for b in self.borders]
        kept = [f for f in faces
                if all(f.distToShape(v)[0] > _TOUCH for v in gone)]
        if len(kept) != 1:
            raise GenSurfError(
                "not-shortened", "the surface cannot be shortened by that "
                "length here; use Cut GS", ("Length",))
        return kept[0], [], []

    def _by_limits(self, length, reach, separate):
        if separate and len({k for k, _end in self.sides}) == 2:
            return None  # the strips share corners: split those fairly
        new, tips = list(self.box), []
        for (k, end), borders in self.sides.items():
            b = borders[len(borders) // 2]
            limit = b.path((b.first + b.last) / 2.0).uv(length)[k]
            others = [b.path(t).uv(length)[k] for b in borders
                      for t in _spots(b.first, b.last, 2)]
            uneven = max(abs(o - limit) for o in others) \
                > 1e-6 * abs(limit - self.box[2 * k + end])
            if uneven and (reach.even or reach.mode != "Natural"):
                return None
            new[2 * k + end] = limit
        if new[0] >= new[1] or new[2] >= new[3]:
            raise GenSurfError(
                "nothing-left", "the face is shorter than the length to "
                "take off" + (", and shortening stops at the edge to the "
                              "next face; Cut GS can go further"
                              if any(e in self.shared
                                     for e in self.face.Edges) else ""),
                ("Length",))
        self._keep_open(new, reach)
        grown = grown_surface(self.surface, *new)
        whole = grown.toShape(*new).Faces[0]
        holes = [w for w in self.face.Wires
                 if not w.isSame(self.face.OuterWire)]
        if holes:
            whole = _with_holes(grown, whole.OuterWire, [
                Part.Wire(self._on(grown, w.OrderedEdges)) for w in holes])
        strips = []
        for k, end in self.sides:
            part = list(self.box)
            part[2 * k + end] = new[2 * k + end]
            part[2 * k + 1 - end] = self.box[2 * k + end]
            part[2 * k:2 * k + 2] = sorted(part[2 * k:2 * k + 2])
            strips.append(_cut_out(grown, part))
            span = [_spots(*part[0:2], 8), _spots(*part[2:4], 8)]
            span[k] = [new[2 * k + end]] * 9
            tips += [grown.value(u, v) for u, v in zip(*span)]
        return whole, strips, tips

    def _keep_open(self, new, reach):
        for k, name in enumerate("UV"):
            if not getattr(self.surface, f"is{name}Periodic")():
                continue
            period = getattr(self.surface, f"{name}Period")()
            over = new[2 * k + 1] - new[2 * k] - period
            if over <= 1e-9:
                continue
            reach.warn(
                "closes", "the surface closes on itself before it gets "
                "that far, and is extended only until it does", ("Length",))
            if (k, 1) in self.sides:
                new[2 * k + 1] = new[2 * k] + period
            else:
                new[2 * k] = new[2 * k + 1] - period

    def _by_outline(self, length):
        tips = [Tip(b, length) for b in self.borders]
        box = list(self.box)
        for tip in tips:
            for u, v in tip.points:
                box = [min(box[0], u), max(box[1], u),
                       min(box[2], v), max(box[3], v)]
        for k in (0, 1):  # a curved edge bulges a little past its points
            pad = 1e-3 * (box[2 * k + 1] - box[2 * k])
            for end, way in ((0, -1.0), (1, 1.0)):
                if not self.seams and box[2 * k + end] \
                        != self.box[2 * k + end]:
                    box[2 * k + end] += way * pad
        grown = grown_surface(self.surface, *box)
        for tip in tips:
            _in_order(tip.border, [grown.value(*uv) for uv in tip.points])
        new = [(tip.edge(grown), tip.ends) for tip in tips]
        strips = [self._strip(grown, box, tip, *made)
                  for tip, made in zip(tips, new)]
        area = self.face.Area + sum(s.Area for s in strips)

        def right(shape):
            return shape.isValid() and abs(shape.Area - area) < 1e-3 * area
        try:
            whole = self._patch(grown, box, [
                self._outline(wire, grown, new) for wire in self.face.Wires],
                self._inside())
        except (GenSurfError, *KERNEL_ERRORS):
            whole = None
        if whole is None or not right(whole):
            whole = self._fused(grown, strips)
        if whole is None or not right(whole):
            raise GenSurfError(
                "overlaps", "the extension runs into the surface itself or "
                "into another extended edge; use a shorter length",
                ("Length",))
        points = [grown.value(*uv) for tip in tips for uv in tip.points]
        return whole, strips, points

    def _fused(self, surface, strips):
        """The face and the strips made one where they also touch along
        another edge, next to an inside corner; None if that fails."""
        if self.seams:
            return None
        try:
            wires = [_loop(self._on(surface, wire.OrderedEdges))
                     for wire in self.face.Wires]
            faces = sorted((_face(surface, wire) for wire in wires),
                           key=lambda f: f.Area)
            outer = faces.pop()
            face = _with_holes(surface, outer.OuterWire,
                               [f.OuterWire for f in faces])
            one = face.fuse(strips).removeSplitter()
        except (GenSurfError, *KERNEL_ERRORS):
            return None
        return one.Faces[0] if len(one.Faces) == 1 else None

    def _on(self, surface, edges):
        """The face's own edges, on the larger surface."""
        if isinstance(surface, Part.Plane):
            return list(edges)
        out = []
        for edge in edges:
            curve, first, last = self.face.curveOnSurface(edge)
            out.append(curve.toShape(surface, first, last))
        return out

    def _outline(self, wire, surface, new):
        """The edges of a wire, with those that are extended replaced, and
        without the seam of a closed surface."""
        edges = wire.OrderedEdges
        out = []
        for i, edge in enumerate(edges):
            if edge in self.seams:
                continue
            border = self.border_of(edge)
            if border is not None:
                out.append(new[self.borders.index(border)][0])
                continue
            starts, ends = edge.firstVertex(True), edge.lastVertex(True)
            a = self._side_from(edges[i - 1], starts.Point, new)
            b = self._side_from(edges[(i + 1) % len(edges)], ends.Point, new)
            line = self._one_line(surface, edge, a, b)
            if line is not None:
                out.append(line)
                continue
            sides = [_line(surface, *end) if end else None for end in (a, b)]
            out += [e for e in (sides[0], *self._on(surface, [edge]),
                                sides[1]) if e is not None]
        return out

    def _side_from(self, edge, point, new):
        """(uv, uv) of the side that starts at the end of a picked edge;
        None when the edge is not picked."""
        border = self.border_of(edge)
        if border is None or border.closed:
            return None
        t = border.parameter_at(point)
        return border.uv(t), \
            new[self.borders.index(border)][1][0 if t == border.first else 1]

    def _one_line(self, surface, edge, a, b):
        """An edge and the sides that go on from it as one straight line
        in the parameters, where they are in line; None otherwise."""
        if edge in self.shared or (a is None and b is None):
            return None  # a neighbour needs its edge as it is
        curve, first, last = self.face.curveOnSurface(edge)
        ends = [(p.x, p.y) for p in (curve.value(first), curve.value(last))]
        if not _straight(curve, first, last):
            return None
        if edge.Orientation == "Reversed":
            ends.reverse()
        way = ends[1][0] - ends[0][0], ends[1][1] - ends[0][1]
        size = math.hypot(*way)
        for side, k in ((a, 0), (b, 1)):
            if side is None:
                continue
            (u0, v0), (u1, v1) = side
            if abs(way[0] * (v1 - v0) - way[1] * (u1 - u0)) > 1e-9 * size \
                    * math.hypot(u1 - u0, v1 - v0):
                return None
            ends[k] = u1, v1
        return _line(surface, *ends)

    def _strip(self, surface, box, tip, far, ends):
        b = tip.border
        near = self._on(surface, [b.edge])[0]
        if b.closed and not self.seams:
            faces = sorted((_face(surface, Part.Wire([e]))
                            for e in (near, far)), key=lambda f: f.Area)
            return _with_holes(surface, faces[1].OuterWire,
                               [faces[0].OuterWire])
        if b.closed:  # around a closed surface
            spot = b.path((b.first + b.last) / 2.0).uv(tip.length / 2.0)
            return self._patch(surface, box, [[near], [far]], spot)
        sides = [_line(surface, b.uv(t), uv)
                 for t, uv in zip((b.first, b.last), ends)]
        return _face(surface, Part.Wire([near, sides[1], far,
                                             sides[0]]))

    def _inside(self):
        """Parameters of a point in the face, near a picked edge."""
        b = self.borders[0]
        path = b.path((b.first + b.last) / 2.0)
        size = min(b.edge.Length, math.sqrt(self.face.Area))
        for share in (1e-2, 1e-3, 1e-4):
            uv = path.uv(-size * share)
            if self.face.isPartOfDomain(*uv):
                return uv
        raise GenSurfError("no-side", "cannot tell on which side of the "
                           "picked edge the surface lies", ("Boundary",))

    def _patch(self, surface, box, loops, spot):
        """The face on a surface inside some closed loops of edges."""
        if not self.seams:
            faces = sorted((_face(surface, _loop(loop))
                            for loop in loops), key=lambda f: f.Area)
            outer = faces.pop()
            return _with_holes(surface, outer.OuterWire,
                               [f.OuterWire for f in faces])
        # a closed surface: let the kernel deal with the seam
        _all, images = surface.toShape(*box).generalFuse(
            [e for loop in loops for e in loop])
        for shape in images[0]:
            for face in shape.Faces:
                if face.isPartOfDomain(*spot):
                    return face
        raise GenSurfError("overlaps", "the new outline does not close",
                           ("Length",))

    # -- straight and curved strips ----------------------------------------

    def added(self, mode, length):
        """(the face, [strips], [points of the new edges])"""
        strips, tips = [], []
        for border in self.borders:
            strip, points = _skinned(border, mode, length)
            strips.append(strip)
            tips += points
        return self.face, strips, tips


def _cut_out(surface, box):
    """A face with no more surface than it shows."""
    if isinstance(surface, Part.BSplineSurface) and \
            not surface.isUPeriodic() and not surface.isVPeriodic():
        surface = surface.copy()
        surface.segment(*box)
        return surface.toShape().Faces[0]
    return surface.toShape(*box).Faces[0]


def _skinned(border, mode, length):
    """A strip through straight lines or arcs that leave the edge."""
    arcs = 1
    if mode == "Curvature":
        turn = max(border.path(t, mode).turn(length)
                   for t in _spots(border.first, border.last, 16))
        if turn >= 2.0 * math.pi - 1e-6:
            raise GenSurfError(
                "closes", "the surface bends so much at this edge that the "
                "extension closes on itself; use a shorter length",
                ("Length",))
        arcs = max(1, math.ceil(turn / (math.pi / 2.0) - 1e-9))

    def row(t):
        poles, weights = border.path(t, mode).row(length, arcs)
        curve = Part.BSplineCurve()
        if mode == "Tangent":
            curve.buildFromPolesMultsKnots(poles, [2, 2], [0.0, 1.0],
                                           False, 1)
        else:
            curve.buildFromPolesMultsKnots(
                poles, [3] + [2] * (arcs - 1) + [3],
                [i / arcs for i in range(arcs + 1)], False, 2, weights)
        return curve

    _in_order(border, [border.path(t, mode).point(length)
                       for t in _spots(border.first, border.last, 16)])
    rows, count = {}, 4
    while True:
        ts = _spots(border.first, border.last, count)
        for t in ts:
            if t not in rows:
                rows[t] = row(t)
        surface, _along = skin_curves([rows[t] for t in ts])
        face = surface.toShape().Faces[0]
        if count >= _MOST or _gap(border, mode, length, face, ts) < _TOL:
            break
        count *= 2
    surface = lighten(surface, _TOL / 2.0)
    face = surface.toShape().Faces[0]
    return face, [rows[t].value(1.0) for t in ts]


def _gap(border, mode, length, face, ts):
    worst = 0.0
    for t0, t1 in zip(ts, ts[1:]):
        path = border.path((t0 + t1) / 2.0, mode)
        for s in (0.0, length):
            worst = max(worst, face.distToShape(
                Part.Vertex(path.point(s)))[0])
            if worst > _TOL:
                return worst
    return worst


# -- the whole element -----------------------------------------------------


class Extension:
    def __init__(self, shape, edges, reach, separate):
        self.shape, self.reach, self.separate = shape, reach, separate
        self.faces = shape.Faces
        picked = [[] for _f in self.faces]
        shared = self._shared()
        for edge in edges:
            index, own = self._owner(edge)
            picked[index].append(own)
        self.jobs = {i: Job(self.faces[i], own, shared)
                     for i, own in enumerate(picked) if own}
        for a, b, point in self._meetings():
            a.agree(b, point)

    def _shared(self):
        seen, shared = Known(), Known()
        for face in self.faces:
            mine = Known()
            for edge in face.Edges:
                if edge in mine:
                    continue
                mine.add(edge)
                if edge in seen:
                    shared.add(edge)
                seen.add(edge)
        return shared

    def _owner(self, edge):
        """(index of the face, its own edge)."""
        found = []
        for i, face in enumerate(self.faces):
            same = [e for e in face.Edges if e.isSame(edge)]
            if same and same[0].isSeam(face):
                raise GenSurfError(
                    "closed-here", "the surface is closed there: the picked "
                    "edge is its seam, and there is nothing to extend past",
                    ("Boundary",))
            found += [(i, e) for e in same]
        if not found:  # the same line, picked on another object
            found = [(i, e) for i, face in enumerate(self.faces)
                     for e in face.Edges if _alike(e, edge)]
        if not found:
            raise GenSurfError(
                "not-a-border", "the picked edge is not an edge of the "
                "surface to extend", ("Boundary", "Element"))
        if len(found) > 1:
            raise GenSurfError(
                "between-faces", "the picked edge lies between two faces, "
                "so there is no free side to extend to. Pick a free edge, "
                "or choose the one face to extend", ("Boundary", "Element"))
        return found[0]

    def make(self, length):
        """(the faces of the whole, the strips, points of the new edges)"""
        whole, strips, tips = list(self.faces), [], []
        for i, job in self.jobs.items():
            mode = self.reach.mode
            if mode == "Natural" or length < 0.0 or \
                    all(b.runs_as(mode, length) for b in job.borders):
                face, parts, points = job.exact(length, self.reach,
                                                self.separate)
                parts = [_facing(p, job) for p in parts]
                whole[i] = _facing(face, job)
            else:
                _face, parts, points = job.added(mode, length)
                parts = [_facing(p, job) for p in parts]
                whole += parts
            strips += parts
            tips += points
        return whole, strips, tips

    def build(self):
        reach = self.reach
        if reach.length is not None:
            whole, strips, _tips = self.make(reach.length)
            return self._joined(strips if self.separate else whole,
                                reach.length)
        spots = [b.edge.valueAt(t) for job in self.jobs.values()
                 for b in job.borders for t in _spots(b.first, b.last, 6)]
        found, rest = reach.nearest(self.shape, spots, self._ahead,
                                    self.separate)
        return joined([f for p in rest for f in p.Faces]) \
            if found is None else found

    def _ahead(self):
        """Extended to the target, and by how much."""
        reach = self.reach
        paths = [b.path(t, reach.mode).point for job in self.jobs.values()
                 for b in job.borders for t in _spots(b.first, b.last, 6)]

        def build(length):
            whole, strips, tips = self.make(length)
            return (self._joined(strips if self.separate else whole, length),
                    tips, Part.makeCompound(strips))
        piece, length = reach.until_target(paths, build)
        self._apart(length)
        if not self.separate and piece.Area < self.shape.Area * (1 - 1e-6):
            raise GenSurfError(
                "crosses", "the chosen element also cuts through the "
                "surface itself; use Cut GS for that", ("UpTo",))
        return piece, length

    def _meetings(self):
        """(border, border of another face, point where they meet)"""
        ends = [(i, b, b.edge.valueAt(t)) for i, job in self.jobs.items()
                if job.meets for b in job.borders for t in (b.first, b.last)]
        for n, (i, a, p) in enumerate(ends):
            for j, b, q in ends[:n]:
                if i != j and (p - q).Length < 1e-5:
                    yield a, b, p

    def _apart(self, length):
        """How far apart neighbouring strips end; said when it shows."""
        mode, worst = self.reach.mode, 0.0
        for a, b, point in self._meetings():
            tips = [x.path(x.parameter_at(point), mode).point(length)
                    for x in (a, b)]
            worst = max(worst, (tips[0] - tips[1]).Length)
        if worst > _PART:
            self.reach.warn(
                "strips-part", Words(
                    "the exact continuations of neighbouring faces run up to "
                    "{:.3g} mm apart, which leaves a gap or an overlap "
                    "between them; Tangent keeps them together",
                    worst),
                ("Mode",))
        return worst

    def _joined(self, faces, length):
        gap = self._apart(length)
        return joined(faces, max(1e-5, 1.5 * gap) if gap < _PART else 1e-5)


def _alike(a, b):
    if abs(a.Length - b.Length) > 1e-4:
        return False
    return all(a.distToShape(Part.Vertex(b.valueAt(t)))[0] < 1e-5
               for t in _spots(*b.ParameterRange, 4))


def _facing(strip, job):
    """A new face with its outside where the old face has it."""
    b = job.borders[0]
    s = b.at((b.first + b.last) / 2.0)
    for border in job.borders:
        p = border.at((border.first + border.last) / 2.0)
        if strip.distToShape(Part.Vertex(p.point))[0] < 1e-4:
            s = p
            break
    u, v = strip.Surface.parameter(s.point)
    want = job.face.normalAt(s.u, s.v)
    return strip if strip.normalAt(u, v).dot(want) > 0.0 \
        else strip.reversed()
