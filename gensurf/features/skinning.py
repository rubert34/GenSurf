"""One smooth B-spline surface through rows of points.

FreeCAD's makeLoft merges the knots of every section into all of them,
so sections interpolated one by one, each with its own parameters, give
a surface with thousands of control points that is slow to build and to
use. Its B-spline skin (buildFromNSections) is light, but wavers where
the spacing of the sections changes.

skin() interpolates the rows with one set of parameters across them and
one along them, both proportional to the distances between the points,
so rows may be unevenly spaced and the surface has about as many control
points as there are points given. It is bicubic and curvature
continuous.
"""

import FreeCAD as App
import Part


def _fractions(rows):
    """Shared parameters 0 .. 1 of the points in the rows: their mean
    chord-length fraction."""
    n = len(rows[0])
    params, used = [0.0] * n, 0
    for row in rows:
        acc = [0.0]
        for a, b in zip(row, row[1:]):
            acc.append(acc[-1] + (b - a).Length)
        if acc[-1] > 1e-9:  # a row may shrink to a point
            used += 1
            params = [p + a / acc[-1] for p, a in zip(params, acc)]
    if not used or any(b - a < 1e-9 * used
                       for a, b in zip(params, params[1:])):
        return [i / (n - 1) for i in range(n)]
    return [p / used for p in params]


def _interpolate(points, params, reach):
    """Cubic B-spline through the points at the parameters. Neighbouring
    points may coincide, which FreeCAD's interpolation refuses: it is
    given the points moved steadily along X, and the same movement is
    then taken off the control points (it is linear, so this is exact)."""
    slope = reach / min(b - a for a, b in zip(params, params[1:]))
    curve = Part.BSplineCurve()
    curve.interpolate(Points=[p + App.Vector(slope * t, 0, 0)
                              for p, t in zip(points, params)],
                      Parameters=params)
    knots, degree = curve.KnotSequence, curve.Degree
    poles = [pole - App.Vector(
                slope * sum(knots[i + 1:i + 1 + degree]) / degree, 0, 0)
             for i, pole in enumerate(curve.getPoles())]
    return poles, curve


def _reach(rows):
    """A distance larger than any step between the points."""
    box = App.BoundBox()
    for row in rows:
        for p in row:
            box.add(p)
    return 2.0 * box.DiagonalLength + 1.0


def skin(rows):
    """A smooth surface through rows of points (at least three rows, all
    with the same number of points), and the V parameter of each row."""
    across = _fractions(rows)
    along = _fractions(list(zip(*rows)))
    reach = _reach(rows)
    grid = []
    for row in rows:
        poles, curve = _interpolate(row, across, reach)
        grid.append(poles)
    return skin_poles(grid, curve, along), along


def skin_poles(grid, curve, along=None):
    """The surface through curves that share everything but their control
    points: grid holds the control points of each, curve is any of them.
    along: the V parameter of each curve (default: by distance)."""
    if along is None:
        along = _fractions(list(zip(*grid)))
    reach = _reach(grid)
    columns = []
    for column in zip(*grid):
        poles, v_curve = _interpolate(column, along, reach)
        columns.append(poles)
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(
        columns, curve.getMultiplicities(), v_curve.getMultiplicities(),
        curve.getKnots(), v_curve.getKnots(), False, False,
        curve.Degree, v_curve.Degree)
    return surface
