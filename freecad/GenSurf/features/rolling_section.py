"""What a fillet looks like in section, from where the ball touches one
wall to where it touches the other.

  * Arc: the ball itself. Exact as a rational curve of degree 4, however
    far it turns, with its points nearly evenly spaced.
  * Conic: an exact conic that touches the walls at the same places. Its
    parameter says how full it is: 0.5 is a parabola, less an ellipse,
    more a hyperbola that goes closer to where the walls would meet.
  * Eased: sides that continue the curvature of the walls, and a true arc
    in the middle (``fillet_section``).

All have the parameter 0 on the first wall and 1 on the second one, and
control points as rows (x, y, z, 1) times weight.
"""

import math

import numpy as np

from .base import GenSurfError
from .continuation import Slopes
from .fillet_section import DEGREE, Outcome, Quintics, Sections
from .rolling import cross, unit
from .skin import array

_STEEP = math.radians(172.0)    # a conic cannot turn by half a circle


def middle_of(ball):
    """(angle the arc turns by, direction from the centre to its middle).
    With three walls the arc goes through where it touches the third one."""
    a, b = (-t.way for t in ball.touches[:2])
    turn = math.acos(min(1.0, max(-1.0, a @ b)))
    middle = a + b
    if len(ball.touches) == 3:
        third = -ball.touches[2].way
        if np.linalg.norm(middle) < 1e-6:   # half a circle
            middle = third - a * (third @ a)
        elif middle @ third < 0:
            middle, turn = -middle, 2.0 * math.pi - turn
    return turn, unit(middle)


def _curvature(du, dv, seconds, way, towards):
    """That of the curve in which a plane cuts a surface: way is the
    direction of the curve, towards the one in the plane square to it."""
    a, b = np.linalg.lstsq(np.column_stack((du, dv)), way, rcond=None)[0]
    uu, uv, vv = seconds
    normal = unit(cross(du, dv))
    return (a * a * uu + 2.0 * a * b * uv + b * b * vv) @ normal \
        / (normal @ towards)


class Arc:
    degree = 4
    knots = np.repeat((0.0, 1.0), 5)

    def fitted(self, _rolling, _balls):
        """The section for a stretch of the track: one with fixed knots."""
        return self

    def rows(self, _rolling, balls):
        return np.array([self._row(ball) for ball in balls])

    @staticmethod
    def _row(ball):
        turn, middle = middle_of(ball)
        aside = ball.touches[0].way - ball.touches[1].way
        aside = unit(aside - middle * (aside @ middle))
        half = turn / 4.0
        # the square of a quadratic, over the square of its size
        c, s, k = math.cos(half), math.sin(half), 1.0 / math.cos(half)
        z = (complex(c, -s), complex(k), complex(c, s))
        pairs = ((0, 0), (0, 1), None, (1, 2), (2, 2))

        def product(x, y):
            return np.array([
                (4.0 * x[1] * y[1] + x[0] * y[2] + x[2] * y[0]) / 6.0
                if pair is None else
                (x[pair[0]] * y[pair[1]] + x[pair[1]] * y[pair[0]]) / 2.0
                for pair in pairs])
        square = product(z, z)
        weight = product(z, [x.conjugate() for x in z]).real
        places = weight[:, None] * ball.centre + ball.radius * (
            square.real[:, None] * middle + square.imag[:, None] * aside)
        return np.column_stack((places, weight))


class Conic:
    degree = 2
    knots = np.repeat((0.0, 1.0), 3)

    def __init__(self, parameter):
        if not 0.05 <= parameter <= 0.95:
            raise GenSurfError(
                "fillet-conic", "the conic parameter has to be between "
                "0.05 and 0.95", ("ConicParameter",))
        self.weight = parameter / (1.0 - parameter)

    def fitted(self, _rolling, _balls):
        return self

    def rows(self, _rolling, balls):
        return np.array([self._row(ball) for ball in balls])

    def _row(self, ball):
        turn, middle = middle_of(ball)
        if turn > _STEEP:
            raise GenSurfError(
                "fillet-conic", "the walls are parallel here, or open up: a "
                "conic cannot turn that far. Choose Round", ("Section",))
        top = ball.centre + middle * (ball.radius / math.cos(turn / 2.0))
        w = self.weight
        return np.array((
            (*ball.touches[0].place, 1.0), (*(w * top), w),
            (*ball.touches[1].place, 1.0)))


class Eased(Outcome):
    """wider: how much larger the ball is than the arc in the middle."""
    degree = DEGREE

    def __init__(self, wider):
        self.wider = wider
        self.founds = []    # all sections so far, for what the panel says

    def fitted(self, rolling, balls):
        out = Eased(self.wider)
        out.founds = self.founds
        out.across = Quintics(out._sections(rolling, balls)[0])
        out.knots = out.across.knots
        return out

    def _sections(self, rolling, balls):
        origins, x, y, turns, bends = [], [], [], [], []
        for ball in balls:
            turn, middle = middle_of(ball)
            first, last = ball.touches[:2]
            ahead = unit(middle + first.way * (middle @ -first.way))
            there = ahead * math.cos(turn) + first.way * math.sin(turn)
            turns.append(turn)
            bends.append([self._bend(rolling.walls[i].sides[t.number], t, d)
                          for i, t, d in ((0, first, ahead),
                                          (1, last, there))])
            origins.append(first.place)
            x.append(ahead)
            y.append(first.way)
        size = np.array([ball.radius for ball in balls])
        before, after = np.array(bends).T
        found = Sections(turns, size, size / self.wider, before, after)
        if not found.solved.all():
            raise GenSurfError(
                "fillet-no-room", "the faces are bent too tightly for these "
                "sides: use less lead-in, or another radius",
                ("LeadIn", "Radius"))
        self.founds.append(found)
        return found, np.array(origins), np.array(x), np.array(y)

    @staticmethod
    def _bend(side, touch, way):
        """The curvature of a wall where the plane of the section cuts it,
        in a direction, towards the centre."""
        _p, du, dv = side.frame(touch.at)
        return _curvature(du, dv, side.seconds(touch.at), way, touch.way)

    def measure(self, strands):
        """Compare the surfaces with the walls along the contact lines."""
        self.angle = self.bend = 0.0
        for strand in strands:
            for patch in strand.strip.parts:
                slopes = Slopes(patch.surface())
                for x in np.linspace(0.03, 0.97, 9):
                    s = patch.low + x * (patch.high - patch.low)
                    ball = strand.path.ball(s, patch.part)
                    for wall, touch in enumerate(ball.touches[:2]):
                        self._compare(slopes, wall, s, strand.rolling.walls[
                            wall].sides[touch.number], touch,
                                      ball.radius / self.wider)

    def _compare(self, slopes, wall, s, side, touch, radius):
        du, dv = (array(d) for d in slopes.first(float(wall), s))
        normal = unit(cross(du, dv))
        _p, a, b = side.frame(touch.at)
        self.angle = max(self.angle, math.degrees(math.asin(min(
            1.0, np.linalg.norm(cross(normal, unit(cross(a, b))))))))
        across = unit(du)
        bends = [array(d) for d in slopes.second(float(wall), s)]
        self.bend = max(self.bend, abs(
            _curvature(du, dv, bends, across, touch.way)
            - self._bend(side, touch, across)) * radius)

    def rows(self, rolling, balls):
        found, origin, x, y = self._sections(rolling, balls)
        flat = self.across.poles(found)
        places = origin[:, None] + flat[:, :, :1] * x[:, None] \
            + flat[:, :, 1:] * y[:, None]
        return np.concatenate((places, np.ones(places.shape[:2] + (1,))),
                              axis=2)
