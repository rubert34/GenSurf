"""Flat Shape — a developable panel unrolled into one plane, ready to cut.

It belongs to a Developable Surface (Source) and follows it. The panel is
laid down ruling after ruling, starting from its longest one: the next
ruling keeps its distances to the one before, and, on a developable
panel, neighbouring rulings lie in one plane, so nothing stretches. On a
panel that twists the rulings and the rails keep their lengths and the
sheet between them would have to give; ``Unrolled.stretch`` says by how
much.

The shape is one plane face, plus the bending lines (BendLines of the
source): straight lines along which the sheet bends, left out where it
stays flat, and every fold. BendLines = 0 leaves the bare outline. The
sheet has no thickness here.

Not implemented: allowance for the thickness of the sheet, marks carried
over from the model, a panel that is wider than the sheet.
"""

import math

import FreeCAD as App
import Part
import numpy as np

from ..words import Words
from .base import GSFeature, GenSurfError, WARNING, make_feature
from .developable_engine import WAITS_1, WAITS_2
from .picks import whole_of
from .registry import register


class Unrolled:
    """The flat positions of the rulings of a Panel."""

    def __init__(self, panel):
        self.panel = panel
        parts = [part.rulings() for part in panel.stretches]
        self.sizes = [len(p[0]) for p in parts]
        self.p = np.vstack([p[0] for p in parts])
        self.q = np.vstack([p[1] for p in parts])
        self.f1 = np.concatenate([p[2] for p in parts])
        self.f2 = np.concatenate([p[3] for p in parts])
        self.a, self.b = self._lay_down()
        self.stretch = self._stretch()

    def _lay_down(self):
        count = len(self.p)
        length = np.linalg.norm(self.q - self.p, axis=1)
        a, b = np.zeros((count, 2)), np.zeros((count, 2))
        middle = int(length.argmax())
        b[middle] = length[middle], 0.0

        def distances(first, second):
            return np.linalg.norm(first - second, axis=1).tolist()
        # from each ruling to the next, and to the one before
        ahead = [distances(x[1:], y[:-1]) for x in (self.p, self.q)
                 for y in (self.p, self.q)]
        behind = [distances(x[:-1], y[1:]) for x in (self.p, self.q)
                  for y in (self.p, self.q)]
        for step, last, gaps, side in ((1, count - 1, ahead, 1.0),
                                       (-1, 0, behind, -1.0)):
            k = middle
            while k != last:
                gap = k if step > 0 else k - 1
                pp, pq, qp, qq = (g[gap] for g in gaps)
                a[k + step] = _third(a[k], b[k], pp, pq, side)
                b[k + step] = _third(a[k], b[k], qp, qq, side)
                k += step
        return self._straightened(a, b)

    @staticmethod
    def _straightened(a, b):
        """Turned so that the longer edge runs along X, with the corner of
        its box at the origin."""
        line = max((a[-1] - a[0], b[-1] - b[0]),
                   key=lambda d: float(np.hypot(*d)))
        size = float(np.hypot(*line))
        if size > 1e-9:
            c, s = line / size
            turn = np.array([[c, -s], [s, c]])
            a, b = a @ turn, b @ turn
        low = np.minimum(a.min(0), b.min(0))
        return a - low, b - low

    def size(self):
        top = np.maximum(self.a.max(0), self.b.max(0))
        return float(top[0]), float(top[1])

    def _stretch(self):
        """The largest change of length, as a fraction, of the lines that
        run between the rails, over at least a fiftieth of their length."""
        worst = 0.0
        for u in (0.25, 0.5, 0.75):
            solid = self.p + (self.q - self.p) * u
            flat = self.a + (self.b - self.a) * u
            real = np.linalg.norm(np.diff(solid, axis=0), axis=1)
            laid = np.linalg.norm(np.diff(flat, axis=0), axis=1)
            along = np.concatenate([[0.0], np.cumsum(real)])
            if along[-1] < 1e-9:
                continue
            marks = np.unique(np.searchsorted(
                along, np.linspace(0.0, along[-1], 51)))
            marks = np.minimum(marks, len(real))
            flat_along = np.concatenate([[0.0], np.cumsum(laid)])
            real, laid = np.diff(along[marks]), np.diff(flat_along[marks])
            ok = real > 1e-6 * along[-1]
            if ok.any():
                worst = max(worst, float(
                    np.abs(laid[ok] / real[ok] - 1.0).max()))
        return worst

    # -- shapes ---------------------------------------------------------------

    def outline(self):
        """The edges of the panel, corner by corner."""
        tolerance = 2.0 * self.panel.tolerance
        first = _edges(self.a, self._cuts(0), tolerance)
        second = _edges(self.b, self._cuts(1), tolerance)
        second = [e.reversed() for e in reversed(second)]
        sides = []
        for start, end in ((self.a[-1], self.b[-1]), (self.b[0], self.a[0])):
            if np.hypot(*(end - start)) > 1e-6:
                sides.append([Part.LineSegment(_flat(start),
                                               _flat(end)).toShape()])
            else:
                sides.append([])
        return first + sides[0] + second + sides[1]

    def _cuts(self, number):
        """Rulings at which the flat edge of a rail has a corner: where
        the rail has one, and where it waits, as the point of a cone does
        not lie flat with the direction of the rail."""
        rail = self.panel.rails[number]
        waits = (WAITS_1, WAITS_2)[number]
        fractions = (self.f1, self.f2)[number]
        out, start = {0, len(fractions) - 1}, 0
        for part, size in zip(self.panel.stretches, self.sizes):
            if part.kind == waits or any(
                    abs(fractions[start] - c) < 1e-9 for c in rail.corners):
                out.add(start)
            start += size
        return sorted(out)

    def face(self):
        """The plane face, or None where the panel would overlap itself."""
        wires = Part.sortEdges(self.outline())
        if len(wires) != 1:
            return None
        wire = Part.Wire(wires[0])
        if not wire.isClosed():
            wire.fixTolerance(20.0 * self.panel.tolerance)
        try:
            face = Part.Face(wire)
        except Part.OCCError:
            return None
        return face if face.isValid() and not face.isNull() else None

    def bend_lines(self, count):
        """[(position of the ruling, is it a fold?)]: count rulings, evenly
        spread, without those where the sheet stays flat; every fold."""
        if count < 1:
            return []
        middle = (self.a + self.b) / 2.0
        steps = np.linalg.norm(np.diff(middle, axis=0), axis=1)
        along = np.concatenate([[0.0], np.cumsum(steps)])
        normals = self._normals()
        out = []
        for k in range(count):
            target = along[-1] * (k + 0.5) / count
            i = int(np.searchsorted(along, target))
            window = along[-1] / count / 2.0
            low = int(np.searchsorted(along, target - window))
            high = min(int(np.searchsorted(along, target + window)),
                       len(along) - 1)
            if normals[low] @ normals[high] < math.cos(math.radians(0.02)):
                out.append((i, False))
        start = 0
        joints = []
        for size in self.sizes:
            start += size
            joints.append(start - 1)
        for _angle, on1, on2 in self.panel.folds:
            for i in joints:
                if np.linalg.norm(self.p[i] - np.array(on1)) < 1e-4 and \
                        np.linalg.norm(self.q[i] - np.array(on2)) < 1e-4:
                    out.append((i, True))
                    break
        return out

    def _normals(self):
        chord = self.q - self.p
        out = np.zeros_like(chord)
        for rows in (self.p, self.q):
            out += np.cross(chord, np.gradient(rows, axis=0))
        size = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.maximum(size, 1e-12)


def _third(a, b, from_a, from_b, side):
    """The point at given distances from a and b, on one side of a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    base = math.hypot(dx, dy)
    if base < 1e-9:  # the ruling is a point: any direction will do
        return a[0], a[1] + side * from_a
    x = (from_a ** 2 - from_b ** 2 + base ** 2) / (2.0 * base)
    y = side * math.sqrt(max(from_a ** 2 - x * x, 0.0))
    dx, dy = dx / base, dy / base
    return a[0] + x * dx - y * dy, a[1] + x * dy + y * dx


def _flat(point):
    return App.Vector(float(point[0]), float(point[1]), 0.0)


def _edges(points, cuts, tolerance):
    """One edge per smooth stretch of a rail, through its flat points."""
    out = []
    for low, high in zip(cuts, cuts[1:]):
        edge = _edge(points[low:high + 1], tolerance)
        if edge is not None:
            out.append(edge)
    return out


def _edge(points, tolerance):
    """The curve through points in a plane; None if they are one point."""
    # a rail that waits, or all but, piles them up: a spline would swing
    keep = [0]
    for k in range(1, len(points)):
        if np.hypot(*(points[k] - points[keep[-1]])) > 5.0 * tolerance:
            keep.append(k)
    last = len(points) - 1
    if keep[-1] != last:
        if len(keep) > 1:
            keep[-1] = last
        elif np.hypot(*(points[last] - points[0])) > 1e-7:
            keep.append(last)
    if len(keep) < 2:
        return None
    points = points[keep]
    along = np.concatenate(
        [[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])
    line = points[-1] - points[0]
    size = np.hypot(*line)
    if size > 1e-7:
        x, y = (points - points[0]).T
        off = np.abs(x * line[1] - y * line[0]) / size
        if off.max() < tolerance / 10.0:
            return Part.LineSegment(_flat(points[0]),
                                    _flat(points[-1])).toShape()
    def through(chosen):
        curve = Part.BSplineCurve()
        curve.interpolate(Points=[_flat(points[i]) for i in chosen],
                          Parameters=[float(along[i]) for i in chosen])
        return curve

    everything = range(len(points))
    chosen = sorted({int(round(i)) for i in
                     np.linspace(0, len(points) - 1, 13)})
    while True:
        try:
            curve = through(chosen)
        except Part.OCCError:  # an edge with a cusp (a badly twisted panel)
            return through(everything).toShape()
        more = set()
        for low, high in zip(chosen, chosen[1:]):
            if high - low < 2:
                continue
            probe = range(low + 1, high, max(1, (high - low) // 4))
            if any((curve.value(float(along[i])) - _flat(points[i])).Length
                   > tolerance for i in probe):
                more.add((low + high) // 2)
        if not more:
            return curve.toShape()
        chosen = sorted(more.union(chosen))


class FlatShape(GSFeature):
    TYPE_ID = "GenSurf::FlatShape"
    PLACED = True
    REQUIRED_LINKS = ("Source",)
    PROPERTIES = (
        ("App::PropertyLink", "Source", "Flat",
         "Developable Surface this is the flat shape of", None),
        ("App::PropertyBool", "Positioned", "Flat",
         "It has been put next to the model", False),
    )

    def ensure_properties(self, obj, restored=False):
        super().ensure_properties(obj, restored)
        obj.setEditorMode("Positioned", 2)

    def build(self, obj):
        source = obj.Source
        if source.Shape.isNull():
            return None
        flat = source.Proxy.unrolled(source)
        face = flat.face()
        if face is None:
            self.report(obj, GenSurfError(
                "flat-overlaps",
                "the flat shape overlaps itself: only its outline is shown; "
                "cut the panel into shorter ones", ["Source"],
                severity=WARNING))
            shapes = flat.outline()
        else:
            shapes = [face]
        for i, _fold in flat.bend_lines(int(source.BendLines)):
            start, end = _flat(flat.a[i]), _flat(flat.b[i])
            if (end - start).Length > 1e-6:
                shapes.append(Part.LineSegment(start, end).toShape())
        shape = shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)
        if not obj.Positioned:
            obj.Placement = self._beside(whole_of(source), flat.size())
            obj.Positioned = True
        shape.Placement = obj.Placement  # wherever the user moved it
        return shape

    @staticmethod
    def _beside(shape, size):
        """In front of the model, seen from above."""
        box = shape.BoundBox
        return App.Placement(
            App.Vector(box.XMin, box.YMin - size[1] - 0.1 * max(size),
                       box.ZMin), App.Rotation())


def make_flat_shape(doc, source, name="FlatShape"):
    obj = make_feature(doc, FlatShape, name)
    obj.Source = source
    obj.Label = Words("{} flat", source.Label)
    return obj


def flat_shape_of(source):
    """The Flat Shape of a Developable Surface, or None."""
    for obj in source.InList:
        if getattr(obj, "GSType", "") == FlatShape.TYPE_ID and \
                obj.Source is source:
            return obj
    return None


register(FlatShape, make_flat_shape)
