"""One curvature-continuous curve through points, with given tangents.

FreeCAD's interpolation is curvature continuous at a free point only: at
a point with a tangent, and where a closed curve joins, the direction is
continuous but the curvature jumps. through() starts from the same cubic
curve (chord-length parameters, so a tangent of length 1 is the natural
one) and removes those jumps:

* Closed: the tangent at the joint is the one that makes the second
  derivatives on its two sides equal. They depend linearly on it, so two
  trial curves give it exactly.
* At a point with a tangent, both sides get the mean of their curvatures;
  each keeps its own acceleration along the curve. Only the two spans
  next to the point change, position and tangent stay exact, and a strong
  tangent does not sharpen the bends beside it. This needs degree 5.

The curve is a single B-spline, of degree 3 when no point needs more.
"""

import FreeCAD as App
import Part


def through(points, tangents=None, closed=False, params=None):
    """The curve through the points (neighbours distinct); `tangents`
    maps point indices to derivative vectors. `params`: where the points are
    on it, and for a closed one where it is back at the first."""
    tangents = dict(tangents or {})
    points = [App.Vector(p) for p in points]
    if closed:
        points.append(App.Vector(points[0]))
    if params is None:
        params = [0.0]
        for a, b in zip(points, points[1:]):
            params.append(params[-1] + (b - a).Length)
    last = len(points) - 1

    joints = [i for i in tangents if closed or 0 < i < last]
    if closed:
        if 0 not in tangents:
            tangents[0] = _closing_tangent(points, params, tangents)
        tangents[last] = tangents[0]
    spans = _spans(points, params, tangents)
    if joints:
        spans = [_raised(s) for s in spans]
        for i in joints:
            _share_curvature(spans, params, i)
    return _assemble(spans, params, joints, closed)


def slopes(points, tangents=None, closed=False):
    """The derivative at each point: where the curve heads there."""
    curve = through(points, tangents, closed)
    return [curve.getD1(t)[1] for t in curve.getKnots()[:len(points)]]


def _spans(points, params, tangents):
    """The cubic interpolation as one Bezier polygon per span."""
    curve = Part.BSplineCurve()
    options = {}
    if tangents:
        options = {
            "Tangents": [tangents.get(i, App.Vector())
                         for i in range(len(points))],
            "TangentFlags": [i in tangents for i in range(len(points))],
            "Scale": False}
    curve.interpolate(Points=points, Parameters=params, **options)
    slopes = [curve.getD1(t)[1] for t in params]
    return [[a, a + da * (h / 3.0), b - db * (h / 3.0), b]
            for a, b, da, db, h in zip(
                points, points[1:], slopes, slopes[1:], _lengths(params))]


def _lengths(params):
    return [b - a for a, b in zip(params, params[1:])]


def _bend(span, h, at_end):
    """Second derivative of a Bezier span at its start or end."""
    p = span[::-1] if at_end else span
    n = len(span) - 1
    return (p[0] - p[1] * 2.0 + p[2]) * (n * (n - 1) / (h * h))


def _closing_tangent(points, params, tangents):
    h = _lengths(params)

    def jump(d):
        spans = _spans(points, params,
                       {**tangents, 0: d, len(points) - 1: d})
        return _bend(spans[0], h[0], False) - _bend(spans[-1], h[-1], True)

    guess = App.Vector(1, 0, 0)
    first = jump(guess)
    # the same slope for x, y and z: the coordinates are independent
    slope = (jump(guess * 2.0) - first).x
    return guess - first * (1.0 / slope)


def _raised(span):
    """A cubic Bezier polygon written with degree 5."""
    for n in (3, 4):
        span = ([span[0]]
                + [span[i - 1] * (i / (n + 1.0))
                   + span[i] * (1.0 - i / (n + 1.0))
                   for i in range(1, n + 1)]
                + [span[-1]])
    return span


def _share_curvature(spans, params, i):
    """Give the spans before and after point i the same curvature there."""
    h = _lengths(params)
    before, after = spans[i - 1], spans[i]  # i = 0: the closing span
    along = after[1] - after[0]
    along.normalize()

    def across(v):
        return v - along * v.dot(along)

    left = across(_bend(before, h[i - 1], True))
    right = across(_bend(after, h[i], False))
    mean = (left + right) * 0.5
    before[3] = before[3] + (mean - left) * (h[i - 1] ** 2 / 20.0)
    after[2] = after[2] + (mean - right) * (h[i] ** 2 / 20.0)


def _blossom(span, a, b, args):
    """A Bezier polygon's polar value: de Casteljau with one parameter
    per step. The control points of a B-spline are such values."""
    for t in args:
        f = (t - a) / (b - a)
        span = [p * (1.0 - f) + q * f for p, q in zip(span, span[1:])]
    return span[0]


def _assemble(spans, params, joints, closed):
    """The spans as one B-spline with the fewest knots: at a joint the
    second derivatives differ along the curve, elsewhere they agree."""
    degree = len(spans[0]) - 1
    count = len(spans)
    period = params[-1] - params[0]
    smooth, joint = degree - 2, degree - 1
    mults = [joint if i in joints else smooth for i in range(count)]
    if closed:
        mults.append(mults[0])
        turns = (-3, -2, -1, 0, 1, 2, 3)  # two points need several
    else:
        mults[0] = degree + 1
        mults.append(degree + 1)
        turns = (0,)
    # every knot as often as it counts, with the span that starts there
    flat = []
    for turn in turns:
        for i in range(count if closed else count + 1):
            flat += [(params[i] + turn * period, turn, i)] * mults[i]
    if closed:
        before = 3 * sum(mults[:-1])  # knots of the turns before the start
        start = before - (degree + 1 - mults[0])
        total = sum(mults) - mults[0]
    else:
        start, total = 0, sum(mults) - degree - 1
    poles = []
    for k in range(start, start + total):
        support = flat[k:k + degree + 2]
        # any span inside the support gives the same value; a middle one
        # keeps the rounding small
        inner = [a for a, b in zip(support, support[1:]) if b[0] > a[0]]
        a, turn, i = inner[len(inner) // 2]
        poles.append(_blossom(spans[i], a, params[i + 1] + turn * period,
                              [t for t, _turn, _i in support[1:-1]]))
    curve = Part.BSplineCurve()
    curve.buildFromPolesMultsKnots(poles, mults, params, closed, degree)
    return curve
