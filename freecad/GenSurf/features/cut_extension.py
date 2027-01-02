"""Cuts that stop short, carried on until they divide.

A cutter that ends inside a surface leaves a slit, not a cut. The line of
the cut then goes on across the surface from where it stops:

* as the cutter itself would go on (see continuation.py), so that a plane
  or a cylinder cuts as if it were larger, and a trimmed cutter as it did
  before it was trimmed;
* where that leads nowhere, straight ahead: in the plane of the cut's
  direction and the surface's normal.

It stops at the border of the surface, or at another cut. The added line
only cuts: nothing of it is in the result. A cutter that stops before it
even touches the element is made longer itself, by no more than its own
size.
"""

import Part

from .base import GSFeatureError, KERNEL_ERRORS
from .boundary_curves import free_boundary_edges
from .crossing import smooth
from .cutting import Cut, Trace, on_face
from .extend_curve import extension
from .extend_reach import Reach
from .extend_surface import Extension
from .turns import on_edge

#: closer than this is the same point, in mm
_NEAR = 1e-4

#: lengths to try, as multiples of the way to go
_TRIES = (1.3, 4.0)

#: an exact continuation is taken only when nothing speaks against it
_FAILED = (GSFeatureError, *KERNEL_ERRORS)


def _border(shape):
    """The border of a surface, or None where it has none."""
    try:
        return Part.makeCompound(free_boundary_edges(shape))
    except GSFeatureError:
        return None


def _gap(shape, point):
    return shape.distToShape(Part.Vertex(point))[0]


def _middle(edge):
    first, last = edge.ParameterRange
    return edge.valueAt((first + last) / 2.0)


def _longer(build, length):
    """An exact continuation, or None when there is something wrong with
    it: it curls up, folds, or cannot be made."""
    doubts = []
    try:
        found = build(Reach("Natural", length=length, report=doubts.append))
    except _FAILED:
        return None
    return None if doubts or found.isNull() else found


def _smoothed(edge, element, sheet):
    """The same line as one smooth curve: it becomes a border of the parts,
    and as a polygon of a thousand pieces it would be a slow one that
    nothing smooth can be built on."""
    better = smooth(edge, element, sheet)
    if better is not edge:
        better.fixTolerance(max(edge.Tolerance, 1e-5))
    return better


class LooseEnd:
    """Where the line of a cut stops inside a surface."""

    def __init__(self, cut, index, other, line, vertex):
        self.point = vertex.Point
        self.line = line
        face = next(f for f in cut.images[index].Faces
                    if any(line.isSame(e) for e in f.Edges))
        first, last = line.ParameterRange
        at_end = (line.valueAt(last) - self.point).Length \
            < (line.valueAt(first) - self.point).Length
        self.ahead = line.tangentAt(last if at_end else first) \
            * (1.0 if at_end else -1.0)
        self.normal = face.normalAt(*face.Surface.parameter(self.point))
        across = self.normal.cross(self.ahead)
        blade = next((f for f in cut.images[other].Faces
                      if any(line.isSame(e) for e in f.Edges)), None)
        if blade is not None:
            u, v = on_face(blade, line)
            self.side = across.dot(blade.normalAt(u, v))
        else:  # cut by a curve: its own direction counts
            cutter = min(cut.shapes[other].Edges, key=lambda e: e.distToShape(
                Part.Vertex(_middle(line)))[0])
            self.side = cutter.tangentAt(
                cutter.Curve.parameter(self.point)).dot(self.ahead)
        self.side = 1.0 if self.side >= 0.0 else -1.0

    def sheet(self, size):
        """A flat piece that starts here and goes straight ahead, upright
        on the surface."""
        up, far = self.normal * size, self.ahead * size
        p = self.point
        return Part.Face(Part.makePolygon(
            [p - up, p - up + far, p + up + far, p + up, p - up]))


class Extender:
    """Finds the lines that carry on the cuts of one surface."""

    def __init__(self, cut, index):
        self.cut, self.index = cut, index
        self.element = cut.shapes[index]
        self.border = _border(self.element)
        self.size = self.element.BoundBox.DiagonalLength
        shared = cut.shared[index]
        self.lines = [e for e in cut.images[index].Edges
                      if e in shared and not self._on_border(_middle(e))]

    def _on_border(self, point):
        return self.border is not None and _gap(self.border, point) < _NEAR

    def traces(self):
        found = []
        for other in range(len(self.cut.shapes)):
            if other == self.index or self.cut.divides(self.index, other):
                continue
            for end in self._loose_ends(other):
                if any(_gap(t.edge, end.point) < _NEAR for t in found):
                    continue  # another one arrived here
                self.found = found
                found += [Trace(other, edge, way, end.side)
                          for edge, way in self._onward(end, other)]
        return found

    def _loose_ends(self, other):
        uses = []   # [vertex, lines]
        for line in self.lines:
            for vertex in line.Vertexes:
                entry = next((e for e in uses if e[0].isSame(vertex)), None)
                if entry is None:
                    uses.append([vertex, [line]])
                else:
                    entry[1].append(line)
        own = self.cut.by(self.index, other)
        self.ends = [v.Point for v, lines in uses if len(lines) == 1]
        return [LooseEnd(self.cut, self.index, other, lines[0], vertex)
                for vertex, lines in uses
                if len(lines) == 1 and lines[0] in own
                and not lines[0].isClosed()
                and not self._on_border(vertex.Point)]

    def _onward(self, end, other):
        """[(edge, +1 or -1: does it run away from the end?)], empty when
        there is no way to the border."""
        straight = self._path(end, end.sheet(self.size))
        way = sum(e.Length for e, _way in straight) or self.size
        for sheet in self._continued(self.cut.shapes[other], end, way):
            exact = self._path(end, sheet)
            if exact:
                return exact
        return straight

    def _continued(self, cutter, end, way):
        """The cutter's own continuation, in several sizes."""
        if cutter.Solids:
            return
        if cutter.Faces:
            try:
                rim = free_boundary_edges(cutter)
            except GSFeatureError:
                return
            near = [e for e in rim if _gap(e, end.point) < _NEAR]
            for edges in (near, rim) if len(near) < len(rim) else (rim,):
                for times in _TRIES if edges else ():
                    sheet = _longer(lambda reach: Extension(
                        cutter, edges, reach, True).build(), times * way)
                    if sheet is not None:
                        yield sheet
        else:
            for times in _TRIES:
                line = _longer(lambda reach: extension(
                    cutter, [end.point], reach, True), times * way)
                if line is not None:
                    yield line

    def _path(self, end, sheet):
        """Where a sheet cuts the element, from a loose end to the border
        or to the first line on the way. The element as it is cut already
        serves for that: what crosses a line comes in two pieces."""
        element = self.cut.images[self.index]
        try:
            edges = [_smoothed(e, element, sheet)
                     for e in element.section(sheet).Edges] if sheet.Faces \
                else element.common(sheet).Edges
        except KERNEL_ERRORS:
            return []
        edges = [e for e in edges if e.Length > 1e-7]
        here, out = end.point, []
        while len(out) < 1000:
            step = next(filter(None, (self._step(e, here, end, not out)
                                      for e in edges)), None)
            if step is None:
                return []
            edge, way, used = step
            edges.remove(used)
            out.append((edge, way))
            first, last = edge.ParameterRange
            here = edge.valueAt(last if way > 0 else first)
            if self._arrived(here, end):
                return out
        return []

    def _step(self, edge, here, end, leaving):
        """(edge up to the first stop, which way it runs, the whole edge)
        when it starts here."""
        first, last = edge.ParameterRange
        for way, start, far in ((1, first, last), (-1, last, first)):
            if (edge.valueAt(start) - here).Length > _NEAR or \
                    leaving and edge.tangentAt(start).dot(
                        end.ahead) * way < 0.5:  # back along the cut
                continue
            stops = [p for p in self.ends if (p - here).Length > _NEAR
                     and _gap(edge, p) < _NEAR]
            for trace in self.found:
                if trace.edge.BoundBox.intersect(edge.BoundBox):
                    gap, pairs, _info = edge.distToShape(trace.edge)
                    stops += [p for p, _q in pairs if gap < _NEAR
                              and (p - here).Length > _NEAR]
            if stops:
                stops = [on_edge(edge, p) for p in stops]
                stop = min(stops) if way > 0 else max(stops)
                if abs(stop - far) > 1e-9:
                    piece = edge.Curve.toShape(*sorted((start, stop)))
                    piece.fixTolerance(max(edge.Tolerance, 1e-5))
                    return piece, way, edge
            return edge, way, edge
        return None

    def _arrived(self, here, end):
        return self._on_border(here) or \
            any((p - here).Length < _NEAR for p in self.ends
                if (p - end.point).Length > _NEAR) or \
            any(_gap(line, here) < _NEAR for line in self.lines) or \
            any(_gap(t.edge, here) < _NEAR for t in self.found)


def _reaching(element, cutter):
    """A cutter that stops before the element, made longer until it cuts;
    None when it does not point there."""
    if cutter.Solids or not cutter.Faces:
        return None
    try:
        rim = free_boundary_edges(cutter)
    except GSFeatureError:
        return None
    gap, pairs, _info = element.distToShape(cutter)
    if gap > _NEAR:
        near = [e for e in rim if any(_gap(e, q) < _NEAR for _p, q in pairs)]
        if not near:    # it lies beside the element
            return None
    else:               # a slit in a solid
        near, gap = rim, element.BoundBox.DiagonalLength / 20.0
    most, best = cutter.BoundBox.DiagonalLength, None
    for times in (1.3, 3.0, 8.0, 20.0):
        length = min(times * gap, most)
        longer = _longer(lambda reach: Extension(
            cutter, near, reach, False).build(), length)
        if longer is not None:
            cut = Cut(element, longer)
            if cut.divides(0, 1):
                return longer
            if len(cut.shared[0]) and best is None and \
                    not element.Solids and element.Faces:
                best = longer
        if length == most:
            break
    return best


def cut_through(shapes, fuzzy=0.0, elements=(0,), reach=False):
    """A Cut of several shapes, in which the cuts of ``elements`` (their
    indices) go on to the border. ``reach``: make a cutter longer that
    does not even touch the first element."""
    shapes = list(shapes)
    cut = Cut(*shapes, fuzzy=fuzzy)
    if reach:
        longer = {}
        for other in range(1, len(shapes)):
            whole = shapes[0].Solids or not shapes[0].Faces
            if not cut.divides(0, other) and (
                    whole or not len(cut.by(0, other))):
                found = _reaching(shapes[0], shapes[other])
                if found is not None:
                    longer[other] = found
        if longer:
            for other, found in longer.items():
                shapes[other] = found
            cut = Cut(*shapes, fuzzy=fuzzy)
    traces = []
    for index in elements:
        if shapes[index].Faces and not shapes[index].Solids:
            traces += Extender(cut, index).traces()
    return Cut(*shapes, fuzzy=fuzzy, traces=traces) if traces else cut
