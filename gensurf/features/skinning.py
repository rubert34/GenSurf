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
    along = _fractions(list(zip(*rows)))
    return skin_curves(through_points(rows), along)[0], along


def through_points(rows):
    """One cubic curve per row of points, all sharing their parameters."""
    across = _fractions(rows)
    reach = _reach(rows)
    curves = []
    for row in rows:
        poles, like = _interpolate(row, across, reach)
        curve = Part.BSplineCurve()
        curve.buildFromPolesMultsKnots(
            poles, like.getMultiplicities(), like.getKnots(), False,
            like.Degree)
        curves.append(curve)
    return curves


def skin_curves(curves, along=None):
    """The surface through B-spline curves that differ only in their
    control points and weights, and the V parameter of each curve
    (default: by distance). Rational curves (arcs, conics) stay exact."""
    grid = [c.getPoles() for c in curves]
    if along is None:
        along = _fractions(list(zip(*grid)))
    weights = [c.getWeights() for c in curves]
    rational = any(abs(w - 1.0) > 1e-12 for row in weights for w in row)
    if rational:
        grid = [[p * w for p, w in zip(*pair)]
                for pair in zip(grid, weights)]
    reach = _reach(grid)
    columns, column_weights = [], []
    for column, ws in zip(zip(*grid), zip(*weights)):
        poles, v_curve = _interpolate(column, along, reach)
        if rational:
            ws, _curve = _interpolate(
                [App.Vector(w, 0, 0) for w in ws], along, 10.0)
            ws = [w.x for w in ws]
            poles = [p * (1.0 / w) for p, w in zip(poles, ws)]
            column_weights.append(ws)
        columns.append(poles)
    like = curves[0]
    surface = Part.BSplineSurface()
    data = [columns, like.getMultiplicities(), v_curve.getMultiplicities(),
            like.getKnots(), v_curve.getKnots(), False, False,
            like.Degree, v_curve.Degree]
    if rational:
        data.append(column_weights)
    surface.buildFromPolesMultsKnots(*data)
    return surface, along
