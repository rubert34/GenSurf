"""A face as arrays: places, normals and bends at many parameters."""

import numpy as np

import FreeCAD as App
import Part

from .continuation import Slopes


def array(vector):
    return np.array((vector.x, vector.y, vector.z))


class Skin:
    """A face, to ask many times for its derivatives at places that follow
    each other."""

    def __init__(self, face):
        self.face, self.surface = face, face.Surface
        self.slopes = Slopes(self.surface)
        self.range = np.array(face.ParameterRange).reshape(2, 2)
        self.limits = self.range.tolist()
        self._periods = [
            getattr(self.surface, f"{name}Period")() if
            getattr(self.surface, f"is{name}Periodic")() else None
            for name in "UV"]
        self._near = 1e-4 * face.BoundBox.DiagonalLength
        self._last = None

    def parameter(self, place):
        """(u, v) of a place. Places come one after the other, so the
        search starts where the last one was."""
        if self._last is not None:
            at, goal = self._last, array(place)
            for _ in range(5):
                miss = goal - array(self.surface.value(*at))
                du, dv = (array(d) for d in self.slopes.first(*at))
                e, f, g = du @ du, du @ dv, dv @ dv
                det, p, q = e * g - f * f, miss @ du, miss @ dv
                if det < 1e-12 * e * g or det < 1e-300:
                    break
                step = np.array(((g * p - f * q) / det,
                                 (e * q - f * p) / det))
                at = at + step
                if (np.abs(step) > 0.1 * np.ptp(self.range, axis=1)).any():
                    break
                if (np.abs(step) < 1e-9 * np.ptp(self.range, axis=1)).all():
                    low, high = self.range.T
                    if ((at < low) | (at > high)).any() or \
                            np.linalg.norm(miss) > self._near:
                        break   # near a border, or lost: the slow way
                    self._last = at
                    return at
        self._last = np.array(self.surface.parameter(place))
        return self._last

    def _frame(self, u, v):
        """(place asked about, first derivatives, unit normal)"""
        middle = self.range.mean(axis=1)
        for step in (0.0, 1e-4, 1e-3, 1e-2):   # off a pole, if on one
            at = np.array((u, v)) * (1 - step) + middle * step
            du, dv = (array(d) for d in self.slopes.first(*at))
            normal = np.cross(du, dv)
            size = np.linalg.norm(normal)
            if size > 1e-6 * max(du @ du, dv @ dv) and size > 1e-18:
                break
        return at, du, dv, normal / max(size, 1e-300)

    def forms(self, u, v):
        """First derivatives, unit normal, and how the surface leaves its
        tangent plane (the second fundamental form)."""
        at, du, dv, normal = self._frame(u, v)
        second = [array(d) @ normal for d in self.slopes.second(*at)]
        return du, dv, normal, second

    @staticmethod
    def along(du, dv, second, way):
        """How much the surface bends along a direction in it."""
        e, f, g = du @ du, du @ dv, dv @ dv
        p, q = way @ du, way @ dv
        det = e * g - f * f
        if det < 1e-300:
            return 0.0
        a, b = (g * p - f * q) / det, (e * q - f * p) / det
        return second[0] * a * a + 2 * second[1] * a * b + \
            second[2] * b * b

    def place(self, u, v):
        return array(self.surface.value(u, v))

    def normal(self, u, v):
        """Unit normal by the order of the parameters, whichever way the
        face is turned."""
        return self._frame(u, v)[3]

    def brought_back(self, at, place):
        """Parameters in their range for a place that was reached over a
        pole, where the normal would have turned: (parameters, changed?)"""
        low, high = self.range.T
        if ((at >= low) & (at <= high)).all():
            return at, False
        other = np.array(self.surface.parameter(App.Vector(*place)))
        same = np.linalg.norm(self.place(*other) - place) < self._near
        return (other, True) if same else (at, False)

    def in_range(self, at):
        """Parameters, moved into the range where they repeat."""
        out = [float(at[0]), float(at[1])]
        for axis, period in enumerate(self._periods):
            if period:
                low = self.limits[axis][0]
                out[axis] = low + (out[axis] - low) % period
        return out

    def inside(self, u, v, near=1e-3):
        """Are parameters on the face, within its borders or near them?"""
        at = np.asarray(self.in_range((u, v)))
        # the kernel lets pass what is 1e-7 outside, in parameters: where
        # these run from 0 to 1 that is 0.1 mm for each km of the surface
        within = (at >= self.range[:, 0]).all() and \
            (at <= self.range[:, 1]).all()
        return within and self.face.isPartOfDomain(*at) or \
            self.face.distToShape(
                Part.Vertex(self.surface.value(u, v)))[0] < near

    def cut(self, normal, point, count):
        """Where a plane cuts the face: for each line (parameters, places,
        unit normals) at so many places."""
        out = []
        for wire in self.face.slice(App.Vector(*normal),
                                    float(point @ normal)):
            for edge in wire.Edges:
                if edge.Degenerated or edge.Length < self._near * 1e-3:
                    continue
                ats = np.array([self.parameter(edge.valueAt(t)) for t in
                                np.linspace(edge.FirstParameter,
                                            edge.LastParameter, count)])
                out.append((ats, np.array([self.place(*a) for a in ats]),
                            np.array([self.normal(*a) for a in ats])))
        return out
