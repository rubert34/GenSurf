"""Sections that touch surfaces: where, all along the rails.

A section in the plane square to rail 1 touches a surface where a few
equations hold: the place is in the plane, and the line or circle is square
to the normal there. In the middle of the rails all the solutions are
looked for, along the lines where the plane cuts the surfaces. One is
chosen, and followed from there to both ends, always starting from the
nearest place where it is known already, so that it cannot turn into
another one on the way.
"""

import numpy as np

import FreeCAD as App
import Part

from ..words import Words
from .base import KERNEL_ERRORS, WARNING, GenSurfError, resolve_linksub
from .skin import Skin, array

_COUNT = 120       # places on each line, to look for solutions
_STEP = 0.04       # of the rails, at most, from one solution to the next
_LEAST = 1e-5
_OFF = 1e-2        # mm: a rail further from its surface is reported
_JOIN = 5e-3       # mm: as far as a sweep may be from the surface it touches


def surfaces(link, name):
    """The faces of a picked surface."""
    faces = resolve_linksub(link).Faces
    if not faces:
        raise GenSurfError("no-surface", "pick a surface here", (name,))
    return [Skin(face) for face in faces]


class OnSurface:
    """The normals of a surface along rail 1, which lies on it."""

    def __init__(self, feature, obj, rails, link, name):
        self.skins = surfaces(link, name)
        far = 0.0
        for leg in rails.legs:
            for f in np.linspace(leg.start, leg.end, 9):
                p = leg.points(f)[0]
                far = max(far, min(skin.face.distToShape(
                    Part.Vertex(p))[0] for skin in self.skins))
        if far > _OFF:
            feature.report(obj, GenSurfError(
                "rail-off-surface", Words(
                    "rail 1 is up to {:.3f} mm away from the surface, so the "
                    "sweep does not touch it there",
                    far),
                ("Rail1", name), severity=WARNING))

    def normal(self, p):
        best = None
        for skin in self.skins:
            at = skin.surface.parameter(p)
            far = np.linalg.norm(skin.place(*at) - array(p))
            if best is None or far < best[0] - 1e-9:
                best = far, skin, at
        return App.Vector(*best[1].normal(*best[2]))


def solutions(count):
    """What the panel says about the choice."""
    return "Only one solution" if count == 1 else \
        Words("{} solutions: 0 to {}", count, count - 1)


def _sign(value):
    return 1 if value > 0 else -1


def _changes(values):
    """Where neighbours have opposite signs: (index, share of the way)."""
    a, b = values[:-1], values[1:]
    at = np.flatnonzero((a * b < 0) | (a == 0))
    return [(i, a[i] / (a[i] - b[i]) if a[i] != b[i] else 0.0) for i in at]


class Section:
    """What a section has to be like, to touch."""

    def at(self, _leg, _f):
        """The same for one position, where its size can change."""
        return self


class FromRail(Section):
    """A line from rail 1 that touches a surface."""
    count = 1

    def gaps(self, p, t, places, normals):
        arm = places[0] - p
        return arm @ t, arm @ normals[0]

    def key(self, p, t, places, normals):
        return (_sign(normals[0] @ np.cross(t, places[0] - p)),)

    def seeds(self, p, _t, lines):
        for skin, ats, places, normals in lines[0]:
            for i, x in _changes(((places - p) * normals).sum(axis=1)):
                yield [(skin, ats[i] + x * (ats[i + 1] - ats[i]))]


class Between(Section):
    """A line that touches two surfaces."""
    count = 2

    def gaps(self, p, t, places, normals):
        arm = places[1] - places[0]
        return ((places[0] - p) @ t, (places[1] - p) @ t,
                arm @ normals[0], arm @ normals[1])

    def key(self, _p, t, places, normals):
        side = np.cross(t, places[1] - places[0])
        return _sign(normals[0] @ side), _sign(normals[1] @ side)

    def seeds(self, _p, _t, lines):
        for one, ats1, places1, normals1 in lines[0]:
            for other, ats2, places2, normals2 in lines[1]:
                arms = places2[None] - places1[:, None]
                both = True
                for g in ((arms * normals1[:, None]).sum(axis=2),
                          (arms * normals2[None]).sum(axis=2)):
                    cells = np.array((g[:-1, :-1], g[1:, :-1],
                                      g[:-1, 1:], g[1:, 1:]))
                    both = both & (cells.min(axis=0) <= 0) & (
                        cells.max(axis=0) >= 0)
                for i, j in np.argwhere(both):
                    yield [(one, (ats1[i] + ats1[i + 1]) / 2),
                           (other, (ats2[j] + ats2[j + 1]) / 2)]


class Rolling(Section):
    """A circle through rail 1 that touches a surface from one side.
    size(leg, f): its radius."""
    count = 1

    def __init__(self, size, side, radius=None):
        self.size, self.side, self.radius = size, side, radius

    def at(self, leg, f):
        return Rolling(self.size, self.side, self.size(leg, f))

    def centre(self, t, place, normal):
        out = normal - t * (normal @ t)
        return place + out * (self.side * self.radius
                              / max(np.linalg.norm(out), 1e-12))

    def gaps(self, p, t, places, normals):
        return (places[0] - p) @ t, np.linalg.norm(
            self.centre(t, places[0], normals[0]) - p) - self.radius

    def key(self, p, t, places, normals):
        return self.side, _sign((places[0] - p) @ np.cross(t, normals[0]))

    def seeds(self, p, t, lines):
        for skin, ats, places, normals in lines[0]:
            gaps = np.array([self.gaps(p, t, [x], [n])[1]
                             for x, n in zip(places, normals)])
            for i, x in _changes(gaps):
                yield [(skin, ats[i] + x * (ats[i + 1] - ats[i]))]


class Solution:
    """Where the section touches, for one position on the rails."""

    def __init__(self, problem, state, places, normals, key):
        self.problem, self.state = problem, state
        self.places, self.normals, self.key = places, normals, key


class Contact:
    """One way to touch, followed along the rails. skins: for each surface
    its faces; number: which of the solutions, counted from 0."""

    def __init__(self, rails, skins, problems, number, names):
        self.skins, self.names = skins, names
        self.size = max(np.linalg.norm(skin.face.BoundBox.DiagonalLength)
                        for group in skins for skin in group)
        self.legs = rails.legs
        leg = min(self.legs, key=lambda x: abs((x.start + x.end) / 2 - 0.5))
        at = (leg.start + leg.end) / 2
        found = self._search(*self._station(leg, at),
                             [problem.at(leg, at) for problem in problems])
        if not found:
            raise GenSurfError(
                "sweep-no-contact", "no such section touches the surface "
                "halfway along the rail; the surface has to cross the "
                "planes square to rail 1", tuple(names))
        self.count, self.number = len(found), number % len(found)
        self.known = {id(leg): {at: found[self.number]}}
        self.middle = leg, at

    @staticmethod
    def _station(leg, f):
        return array(leg.points(f)[0]), array(leg.tangent(f))

    def _search(self, p, t, problems):
        lines = [[(skin, *line) for skin in group
                  for line in self._cut(skin, t, p)] for group in self.skins]
        out = []
        for problem in problems:
            for state in problem.seeds(p, t, lines):
                new = self._solved(problem, p, t, state)
                if new is None or not self._on_faces(new.state):
                    continue
                if not any(new.key == old.key and max(
                        np.linalg.norm(a - b) for a, b in zip(
                            new.places, old.places)) < 1e-5 * self.size
                        for old in out):
                    out.append(new)
        return sorted(out, key=lambda s: (
            [-k for k in s.key], np.linalg.norm(s.places[0] - p)))

    @staticmethod
    def _cut(skin, t, p):
        try:
            return skin.cut(t, p, _COUNT)
        except KERNEL_ERRORS:
            return []

    @staticmethod
    def _on_faces(state):
        return all(skin.inside(*at) for skin, at in state)

    def _solved(self, problem, p, t, state):
        """The solution next to a state, by Newton's method, or None."""
        skins = [skin for skin, _at in state]
        sizes = np.concatenate([np.ptp(skin.range, axis=1)
                                for skin in skins])
        x = np.concatenate([at for _skin, at in state]).astype(float)

        def look(x):
            ats = x.reshape(-1, 2)
            places = [s.place(*a) for s, a in zip(skins, ats)]
            normals = [s.normal(*a) for s, a in zip(skins, ats)]
            return places, normals, np.array(
                problem.gaps(p, t, places, normals))
        try:
            for _ in range(20):
                places, normals, gaps = look(x)
                if np.abs(gaps).max() < 1e-9 * max(self.size, 1.0):
                    break
                slope = np.empty((len(x), len(x)))
                for k, size in enumerate(sizes):
                    h = 1e-6 * size
                    ahead, behind = x.copy(), x.copy()
                    ahead[k] += h
                    behind[k] -= h
                    slope[:, k] = (look(ahead)[2] - look(behind)[2]) / (
                        2 * h)
                step = np.linalg.solve(slope, -gaps)
                x = x + step / max(1.0, (np.abs(step) / sizes).max() / 0.2)
            else:
                return None
        except (*KERNEL_ERRORS, np.linalg.LinAlgError):
            return None
        if np.linalg.norm(places[0] - p) < 1e-6 * self.size:
            return None   # the rail itself, where it is on the surface
        ats = list(x.reshape(-1, 2))
        for i, skin in enumerate(skins):
            ats[i], turned = skin.brought_back(ats[i], places[i])
            if turned:
                normals[i] = skin.normal(*ats[i])
        return Solution(problem, list(zip(skins, ats)), places,
                        normals, problem.key(p, t, places, normals))

    # -- along the rails ------------------------------------------------------

    def at(self, leg, f):
        """The solution at a position on the rails."""
        known = self.known.get(id(leg))
        if known is None:
            known = self._over_the_corner(leg)
        if f in known:
            return known[f]
        at = min(known, key=lambda x: abs(x - f))
        while at != f:
            step = f - at
            most = _STEP * max(leg.end - leg.start, 1e-9)
            step = max(-most, min(most, step))
            while True:
                to = f if abs(f - at) <= abs(step) else at + step
                new = self._next(known[at], leg, to)
                if new is not None:
                    break
                step /= 2
                if abs(step) < _LEAST:
                    self._lost(leg, at)
            known[to] = new
            at = to
        return known[f]

    def _next(self, old, leg, f):
        p, t = self._station(leg, f)
        problem = old.problem.at(leg, f)
        new = self._solved(problem, p, t, old.state)
        if new is None or new.key != old.key:
            return None
        if self._on_faces(new.state):
            return new
        for i, (skin, at) in enumerate(new.state):   # on to the next face
            if skin.inside(*at):
                continue
            for other in self.skins[i]:
                if other is skin:
                    continue
                state = list(new.state)
                state[i] = other, np.array(other.surface.parameter(
                    App.Vector(*new.places[i])))
                over = self._solved(problem, p, t, state)
                if over is not None and over.key == old.key and \
                        self._on_faces(over.state):
                    return over
        return None

    def _over_the_corner(self, leg):
        """Carry on from the leg next to it: the plane turns there."""
        k = self.legs.index(leg)
        start = self.legs.index(self.middle[0])
        near = self.legs[k - 1 if k > start else k + 1]
        here, there = (leg.start, near.end) if k > start else (
            leg.end, near.start)
        old = self.at(near, there)
        new = self._next(old, leg, here)
        if new is None:
            p, t = self._station(leg, here)
            same = [s for s in self._search(p, t, [old.problem.at(
                        leg, here)])
                    if s.key == old.key]
            if not same:
                self._lost(leg, here)
            new = min(same, key=lambda s: np.linalg.norm(
                s.places[0] - old.places[0]))
        self.known[id(leg)] = {here: new}
        return self.known[id(leg)]

    def _lost(self, _leg, f):
        raise GenSurfError(
            "sweep-contact-lost", Words(
                "the section stops touching the surface at {:.0f} % of the "
                "rail: the surface ends there, or bends away. Try another "
                "Solution, extend the surface, or shorten the rail",
                f * 100), ("Solution", *self.names))


# -- joined with the surface ------------------------------------------------


def joined(feature, obj, shape, parts):
    """The sweep with the surfaces it touches, cut off where it does.
    parts: (skins, a place there, the way on into the part to keep,
    property)."""
    faces = list(shape.Faces)
    for skins, place, way, name in parts:
        whole = [skin.face for skin in skins]
        support = Part.makeCompound(whole)
        borders = [edge for edge in shape.Edges if all(
            support.distToShape(Part.Vertex(edge.valueAt(
                edge.FirstParameter + x * (edge.LastParameter
                                           - edge.FirstParameter))))[0]
            < _JOIN for x in (0.1, 0.35, 0.6, 0.9))]
        kept = _kept(whole, borders, place, way)
        if kept is None:
            feature.report(obj, GenSurfError(
                "sweep-not-joined", "the surface is left whole, because the "
                "sweep does not cut it in two: the surface goes on past the "
                "ends of the sweep, or all the way round",
                (name,), severity=WARNING))
            kept = whole
        faces += kept
    result = Part.makeCompound(faces)
    result.sewShape(2 * _JOIN)
    return result.Shells[0] if len(result.Shells) == 1 and len(
        result.Shells[0].Faces) == len(result.Faces) else result


def _kept(faces, borders, place, way):
    """The part of faces on one side of the borders, or None."""
    if not borders:
        return None
    whole = Part.makeCompound(faces)
    pieces = whole.generalFuse(borders, 2 * _JOIN)[0].Faces
    if len(pieces) <= len(faces):
        return None
    # the one just past the place that is touched, and what hangs on it
    reach = 1e-2 * whole.BoundBox.DiagonalLength
    lines = Part.makeCompound(borders)

    def score(face):
        ahead = Part.Vertex(App.Vector(*(place + way * reach)))
        return face.distToShape(ahead)[0]
    first = min(pieces, key=score)
    kept, left = [first], [f for f in pieces if f is not first]
    grown = True
    while grown:
        grown = False
        for face in list(left):
            for edge in face.Edges:
                if any(edge.isSame(e) for f in kept for e in f.Edges) and \
                        lines.distToShape(Part.Vertex(edge.valueAt(
                            (edge.FirstParameter + edge.LastParameter)
                            / 2)))[0] > _JOIN:
                    kept.append(face)
                    left.remove(face)
                    grown = True
                    break
    return kept if left else None
