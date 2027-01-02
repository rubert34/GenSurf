"""From the surface of a rolling ball to a fillet: how it ends, the walls
cut back to it, and all of it joined.

Each wall ends where its own border is, so the two contact lines are
seldom equally long. The end of the fillet goes from one border to the
other, smoothly or straight, or the fillet stops where the first contact
line ends, or goes on for as long as the other one.
"""

import itertools

import numpy as np

import FreeCAD as App
import Part

from .base import GenSurfError, KERNEL_ERRORS
from .cutting import _connected
from .known import Known
from .rolling_section import Arc
from .rolling_strip import Strip
from .skin import array

SMOOTH, STRAIGHT, SHORT, LONG = ENDS = (
    "Smooth", "Straight", "Shortest", "Longest")
_JOIN = 2e-5      # of the radius: gaps that are closed


class _InTheWay(Exception):
    """Two fillets, one of which needs what the other takes off."""


class _End:
    """Where a strip ends: s as a cubic function of u (0 to 1 across)."""

    def __init__(self, first, last, slopes=None):
        a, b = first, last
        m, n = slopes or (b - a, b - a)
        self.poles = np.array((a, a + m / 3.0, b - n / 3.0, b))
        self.straight = slopes is None

    def __call__(self, u):
        u = np.asarray(u, float)
        p = self.poles
        return p[0] * (1 - u) ** 3 + 3 * p[1] * u * (1 - u) ** 2 + \
            3 * p[2] * u * u * (1 - u) + p[3] * u ** 3

    def crossings(self, level, least):
        """u where it is at that level, inside 0 to 1, and not within
        least of them."""
        p = self.poles - level
        found = np.roots((p[3] - 3 * p[2] + 3 * p[1] - p[0],
                          3 * p[2] - 6 * p[1] + 3 * p[0],
                          3 * (p[1] - p[0]), p[0]))
        return [x.real for x in found
                if abs(x.imag) < 1e-12 and least < x.real < 1 - least]

    def edge(self, surface, a, b):
        """It, on the surface, from u = a to b."""
        if np.ptp(self.poles) < 1e-12 * (1 + np.abs(self.poles).max()) or \
                self.straight:
            return Part.Geom2d.Line2dSegment(
                App.Base.Vector2d(a, float(self(a))),
                App.Base.Vector2d(b, float(self(b)))).toShape(surface)
        curve = Part.Geom2d.BezierCurve2d()
        curve.setPoles([App.Base.Vector2d(x, y) for x, y in zip(
            (0.0, 1 / 3, 2 / 3, 1.0), self.poles)])
        return curve.toShape(surface, a, b)


class Strand:
    """The fillet along one track: its faces, and its contact lines on the
    walls."""

    def __init__(self, path, ends=SMOOTH, section=None):
        track = path.track
        self.track, self.rolling, self.ends = track, track.rolling, ends
        self.path, self.section = path, section or Arc()
        self.size = min(b.radius for b in track.balls)
        self.low, self.high = self._limits()
        self.strip = Strip(path, *self._range(), self.section)
        self.faces = self._faces()

    # -- the ends ---------------------------------------------------------

    def _limits(self):
        if self.path.closed:
            return None, None
        out = []
        for end, (a, b) in enumerate(ab[:2] for ab in self.path.leaves):
            near, far = (max, min) if end == 0 else (min, max)
            if self.ends == SHORT:
                a = b = near(a, b)
            elif self.ends == LONG:
                a = b = far(a, b)
            slopes = self._slopes(a, b) if self.ends == SMOOTH else None
            out.append(_End(a, b, slopes))
        low, high = out
        # an end that swings out further than the ball went
        for limit in out:
            limit.poles = np.clip(limit.poles, self.path.start,
                                  self.path.end)
        return low, high

    def _slopes(self, a, b):
        """How the borders of the walls go on into the fillet: ds/du."""
        out = []
        step = 1e-4 * self.size
        for wall, s in enumerate((a, b)):
            ball = self.path.ball(s)
            way = self._border(wall, App.Vector(*ball.touches[wall].place))
            slope = b - a
            if way is not None:
                low, high = (max(min(s + d, self.path.end), self.path.start)
                             for d in (-step, step))
                dv = (self.path.ball(high).touches[wall].place
                      - self.path.ball(low).touches[wall].place) / (
                          high - low)
                du = self._rise(ball, wall)
                across, along = np.linalg.lstsq(
                    np.column_stack((du, dv)), way, rcond=None)[0]
                if abs(across) * np.linalg.norm(du) > \
                        0.2 * abs(along) * np.linalg.norm(dv):
                    slope = along / across
            out.append(slope)
        return out

    def _rise(self, ball, wall):
        """The derivative of a section by its parameter at a wall."""
        section = self.section.fitted(self.rolling, [ball])
        row = section.rows(self.rolling, [ball])[0]
        first, second = (row[0], row[1]) if wall == 0 else (row[-1], row[-2])
        knots = section.knots
        span = knots[section.degree + 1] if wall == 0 else \
            1.0 - knots[-section.degree - 2]
        out = (second - first)[:3] - first[:3] / first[3] * (
            second - first)[3]
        return out * section.degree / first[3] / span * (1 - 2 * wall)

    def _border(self, wall, place):
        """The direction of the border of a wall at a place on it."""
        vertex = Part.Vertex(place)
        whole = self.rolling.walls[wall].whole
        edges = [e for e in whole.Edges if not e.Degenerated and len(
            whole.ancestorsOfType(e, Part.Face)) == 1]
        near = sorted((e.distToShape(vertex)[0], i)
                      for i, e in enumerate(edges))
        if not near or near[0][0] > 1e-3 * self.size or len(near) > 1 and \
                near[1][0] < 1e-3 * self.size:
            return None   # nowhere near one, or at a corner
        edge = edges[near[0][1]]
        return array(edge.tangentAt(edge.Curve.parameter(place)))

    def _range(self):
        """From where to where there has to be a surface: as far as the
        fillet goes, and the contact lines."""
        if self.low is None:
            return None, None
        across = np.linspace(0.0, 1.0, 41)
        return (min(self.low(across).min(), *self.path.leaves[0][:2]),
                max(self.high(across).max(), *self.path.leaves[1][:2]))

    def _faces(self):
        low, high = self.low, self.high
        faces = []
        for patch in self.strip.parts:
            surface = patch.surface()
            if low is None:
                faces.append(surface.toShape())
                continue
            face = self._cut_to(surface, patch, low, high, self.size)
            if face is not None:
                faces.append(face)
        if not faces:
            raise GenSurfError("fillet-no-contact", "the walls end before "
                               "there is a fillet", ("Support1", "Support2"))
        return faces

    @staticmethod
    def _cut_to(surface, patch, low, high, size):
        a, b = patch.low, patch.high
        small = 1e-9 * max(1.0, abs(b))
        us = np.linspace(0, 1, 41)
        if (np.minimum(b, high(us)) - np.maximum(a, low(us))).max() \
                < 1e-5 * size:
            return None
        if (low(us) <= a + small).all() and (high(us) >= b - small).all():
            return surface.toShape()
        # an end that starts or stops at a level meets it there only up to
        # rounding: an edge shorter than the kernel's tolerance is no edge
        short = max(2e-6, 5e-7 / size)
        breaks = [0.0]
        for u in sorted(u for end in (low, high) for level in (a, b)
                        for u in end.crossings(level, short)):
            if u - breaks[-1] > short:
                breaks.append(u)
        breaks.append(1.0)
        bottom, top, used = [], [], []
        line = Part.Geom2d.Line2dSegment
        point = App.Base.Vector2d
        for u, w in zip(breaks, breaks[1:]):
            m = (u + w) / 2
            under, over = max(a, low(m)), min(b, high(m))
            if over - under < small:
                continue
            used += [u, w]
            bottom.append(low.edge(surface, u, w) if low(m) > a else line(
                point(u, a), point(w, a)).toShape(surface))
            top.append(high.edge(surface, u, w) if high(m) < b else line(
                point(u, b), point(w, b)).toShape(surface))
        if not used:
            return None
        for u in (min(used), max(used)):
            under, over = max(a, float(low(u))), min(b, float(high(u)))
            if over - under > small:
                bottom.append(line(point(u, under), point(u, over)).toShape(
                    surface))
        wire = Part.Wire(Part.__sortEdges__(bottom + top))
        face = Part.Face(surface, wire)
        face.validate()
        return face

    # -- the walls --------------------------------------------------------

    def line(self, wall):
        """The contact line on a wall, from border to border: [edges]"""
        low, high = (self.path.start, self.path.end)
        if not self.path.closed:
            low, high = (ends[wall] for ends in self.path.leaves)
        small = 1e-9 * self.path.length
        stops = [] if self.low is None else [
            float(end(float(wall))) for end in (self.low, self.high)]
        out = []
        for patch in self.strip.parts:
            a, b = max(low, patch.low), min(high, patch.high)
            if b - a < small:
                continue
            curve = patch.surface().uIso(float(wall))
            # also divided where the fillet ends, which then fits
            places = [a, *(s for s in sorted(stops)
                           if a + small < s < b - small), b]
            out += [curve.toShape(*pair) for pair in zip(places, places[1:])]
        return out

    def beside(self, wall, far, share=0.5):
        """Two places next to the contact line on a wall: on the side that
        stays, and under the fillet."""
        low, high = (self.path.start, self.path.end) if self.path.closed \
            else (ends[wall] for ends in self.path.leaves)
        touches = self.path.ball(low + share * (high - low)).touches
        here = touches[wall]
        across = touches[2 if len(touches) == 3 else 1 - wall].place \
            - here.place
        across = across - here.way * (across @ here.way)
        across = far * across / np.linalg.norm(across)
        return here.place - across, here.place + across


def divided_along(shape, lines, size):
    """Divide faces along lines on them, for a fillet of this size. What
    the kernel takes for a line in the parameters of a face can be far from
    it when the line is long; then it is given a better one."""
    room = _JOIN * size
    best = None
    for careful in (False, True):
        if careful:
            lines = [line.Curve.toShape(*line.ParameterRange)
                     for line in lines]
            for line in lines:
                for face in shape.Faces:
                    _describe(line, face, room)
        out = shape.generalFuse(lines, room)
        off = max((edge.Tolerance for group in out[1][1:]
                   for piece in group for edge in piece.Edges),
                  default=0.0)
        if best is None or off < best[0]:
            best = off, out
        if off < 3.0 * room:
            break
    return best[1]


def _describe(line, face, room):
    """Give a line its parameters on a face, if it is on it."""
    ends = line.ParameterRange
    for share in (0.5, 0.21, 0.83):
        place = Part.Vertex(line.valueAt(
            ends[0] + share * (ends[1] - ends[0])))
        if face.distToShape(place)[0] > room:
            return
    fix = Part.ShapeFix.Edge()
    fix.fixAddPCurve(line, face, False, 1e-7)
    fix.fixSameParameter(line)


class RolledFillet:
    """One or several strands, the walls cut back to them, and all of it
    joined.

    join: whether each of the two walls is cut and joined to the fillet."""

    def __init__(self, strands, join=(True, True)):
        self.strands, self.join = list(strands[:1]), join
        self.rolling = strands[0].rolling
        self.size = min(strand.size for strand in strands)
        self.uncut = []     # walls that had to stay as they are
        self.left_out = []  # strands that another one is in the way of
        self.kept = [self._kept(wall) if wanted else None
                     for wall, wanted in enumerate(join)]
        for strand in strands[1:]:
            self._add(strand)
        self.uncut = [wall for wall, wanted in enumerate(join)
                      if wanted and self.kept[wall] is None]

    def _add(self, strand):
        """Take in one more, unless it needs what another one takes off."""
        before = self.strands, self.kept
        self.strands = self.strands + [strand]
        try:
            self.kept = [self._kept(wall) if wanted else None
                         for wall, wanted in enumerate(self.join)]
        except _InTheWay:
            self.strands, self.kept = before
            self.left_out.append(strand)

    def _kept(self, wall):
        """What is left of a wall, as faces; None if the contact lines do
        not divide it."""
        shape = self.rolling.walls[wall].whole
        lines = [edge for strand in self.strands
                 for edge in strand.line(wall)]
        found, images = divided_along(shape, lines, self.size)
        pieces = [f for p in images[0] for f in p.Faces] or found.Faces
        cuts = Known(e for group in images[1:] for p in group
                     for e in p.Edges)
        groups = _connected(pieces, lambda face: face.Edges, cuts)
        if len(groups) < 2:
            return None
        stay, go = set(), set()
        for strand in self.strands:
            sides = self._sides(strand, wall, groups)
            if sides is None:
                continue
            stay.add(sides[0])
            go.add(sides[1])
        if stay & go:
            raise _InTheWay
        return [face for i in sorted(stay) for face in groups[i]] or None

    @staticmethod
    def _sides(strand, wall, groups):
        """Numbers of the groups on both sides of a contact line; None if
        it is the same one."""
        # the line may pass beyond the wall somewhere
        for share, along in itertools.product(
                (0.05, 0.01, 0.002), (0.5, 0.37, 0.72, 0.21, 0.88, 0.06)):
            step = share * strand.size
            out = []
            for place in strand.beside(wall, step, along):
                off = Part.Vertex(App.Vector(*place))
                far = sorted((min(f.distToShape(off)[0] for f in group), i)
                             for i, group in enumerate(groups))
                if far[1][0] - far[0][0] < 0.3 * step:
                    break   # too near to the line to tell, or none there
                out.append(far[0][1])
            if len(out) == 2 and out[0] != out[1]:
                return out
        return None

    # -- all together -----------------------------------------------------

    def build(self):
        faces = [face for strand in self.strands for face in strand.faces]
        for kept in self.kept:
            faces += kept or []
        return self._joined(faces)

    def _joined(self, faces):
        if len(faces) == 1:
            return faces[0]
        # the kernel tells the same edge by millimetres, whatever the size
        small = [face.scaled(1.0 / self.size) for face in faces]
        for tolerance in (_JOIN, 1e-4, 1e-3):
            shape = Part.makeCompound(small)
            try:
                shape.sewShape(tolerance)
            except KERNEL_ERRORS:
                continue
            if len(shape.Faces) != len(faces):
                continue
            shells = [shell.scaled(self.size) for shell in shape.Shells]
            loose = len(faces) - sum(len(s.Faces) for s in shells)
            if not all(shell.isValid() for shell in shells):
                continue
            if len(shells) == 1 and not loose:
                return shells[0]
            # several fillets may be as many parts
            if len(shells) + loose <= len(self.strands):
                return Part.makeCompound(
                    shells + [face.scaled(self.size) for face in shape.Faces
                              if not any(face.isPartner(f) for s in
                                         shape.Shells for f in s.Faces)])
        raise GenSurfError("fillet-failed", "the fillet and what is left of "
                           "the supports do not fit together",
                           ("Support1", "Support2"))
