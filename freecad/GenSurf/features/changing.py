"""Values that change along a rail: a length, an angle, a radius or a factor,
at any share (0 to 1) of the length of rail 1.

  * Constant: one value.
  * Linear, Smooth: from a value at the start to one at the end, through any
    number of values in between. Smooth is level at both ends and at every
    highest and lowest value, never leaves the range of the values around
    it, and has no jump in curvature. Linear has a corner at each value in
    between, where the surface gets an edge.
  * Curve: the height of a drawn curve above a straight line. The whole
    curve is stretched over the whole rail.

A closed rail comes back to where it started, so its values have to as
well; only an angle may come back whole turns further.

A feature that has such values lists them in an Options, which makes their
properties, and derives from Changeable, which reads them (see Values).
"""

import math

import numpy as np

import FreeCAD as App

from ..words import Words, joined
from .base import (GenSurfError, axis_from_link, curve_wires,
                   resolve_linksub)
from .fillet_radii import SMOOTH as EASED, STRAIGHT, Course
from .loft_sections import AT_TANGENT, Section, split_at_breaks
from .picks import place_of

CONSTANT, LINEAR, SMOOTH, CURVE = CHANGES = (
    "Constant", "Linear", "Smooth", "Curve")
LISTED = (LINEAR, SMOOTH)
_SAME = 1e-9
_SHORT = 1e-6       # of the rail, to see how a value changes at its end
_TURN = 360.0
_FINE = 257         # places on each piece of a drawn curve, to look it up
_MANY = 1024        # shares at which a drawn curve is searched for extremes
_CREASE = math.radians(0.5)


def parts(name):
    """The properties that go with a value."""
    return {"change": f"{name}Change", "end": f"End{name}",
            "at": f"{name}StopAt", "values": f"{name}StopValues",
            "curve": f"{name}Curve", "line": f"{name}Line",
            "per": f"{name}PerMm", "turns": f"{name}Turns"}


class Options:
    """What the class of a feature declares for its changing values."""

    def __init__(self, titles, twists=()):
        """titles: {property: what it is called in the panel}; twists: the
        angles that may go round more than once."""
        self.titles, self.twists = titles, twists
        named = [(parts(name), title) for name, title in titles.items()]
        self.enums = {p["change"]: CHANGES for p, _t in named}
        self.buttons = tuple(self.enums)
        self.labels = {"FromOtherEnd": "Start at the other end"}
        for p, title in named:
            self.labels.update({
                p["change"]: Words("{} along the rail", title),
                p["end"]: Words("{} at the end", title),
                p["per"]: Words("{} per mm of height", title),
                p["turns"]: "Turns added at the end"})
        self.slots = tuple(slot for p, title in named for slot in (
            (p["curve"], Words(
                "{}: drawn curve",
                title), ("Edge", "Wire"), False),
            (p["line"], Words(
                "{}: line under the curve (else the axis of its sketch)",
                title), ("Edge",), True)))

    def into(self, properties):
        """properties, each value followed by what makes it change."""
        out = []
        for spec in properties:
            out.append(spec)
            kind, name = spec[:2]
            if name not in self.titles:
                continue
            p, what = parts(name), self.titles[name].lower()
            plain = kind == "App::PropertyFloat"
            group = "Along the Rail"
            out += [
                ("App::PropertyEnumeration", p["change"], group,
                 Words(
                     "How the {} changes along rail 1: not at all, evenly, "
                     "with a level start and end, or as the height of a "
                     "drawn curve",
                     what), None),
                (kind, p["end"], group, Words(
                    "The {} at the end of rail 1",
                    what),
                 None)]
            if name in self.twists:
                out.append((
                    "App::PropertyFloat", p["turns"], group,
                    Words(
                        "Turns of 360° that are added to the {} at the end; "
                        "negative ones go the other way",
                        what), 0.0))
            out += [
                ("App::PropertyFloatList", p["at"], group,
                 Words(
                     "Places in between where the {} is given, in percent of "
                     "the length of rail 1",
                     what), []),
                ("App::PropertyFloatList", p["values"], group,
                 Words("The {} at each of these places", what), []),
                ("App::PropertyLinkSub", p["curve"], group,
                 Words(
                     "Drawn curve whose height is the {}; all of it goes "
                     "along all of rail 1",
                     what), None),
                ("App::PropertyLinkSub", p["line"], group,
                 "Straight line that the height is measured from, square to "
                 "it; the curve starts where the line does", None),
                ("App::PropertyFloat", p["per"], group,
                 Words(
                     "The {} for each mm of height; a negative one turns the "
                     "curve over",
                     what), 0.01 if plain else 1.0)]
        out.append((
            "App::PropertyBool", "FromOtherEnd", "Along the Rail",
            "Count from the other end of rail 1", False))
        return tuple(out)


# -- the kinds of change -----------------------------------------------------


class Fixed:
    """The same value everywhere."""
    changes, kinks, stations, places = False, (), (), ()

    def __init__(self, value):
        self.value = value

    def __call__(self, _share):
        return self.value


class Listed:
    """Through given values."""
    changes = True

    def __init__(self, stops, change, ring):
        """stops: [(share, value)] in order, from 0 to 1. On a ring the
        last may only differ from the first by whole turns."""
        self.ring, self.places = ring, stops
        self.stations = [at for at, _value in stops]
        self.rise = stops[-1][1] - stops[0][1] if ring else 0.0
        if ring:    # the laps before and after as well, to run on smoothly
            stops = [((at + lap) / 3.0, value + (lap - 1) * self.rise)
                     for lap in range(3) for at, value in stops[:-1]] + [
                         (1.0, stops[-1][1] + self.rise)]
        self.course = Course(stops, EASED if change == SMOOTH else STRAIGHT)
        self.kinks = self._kinks() if change == LINEAR else []
        sizes = [value for _at, value in self.places]
        self.least, self.most = min(sizes), max(sizes)

    def _kinks(self):
        rates = [(b - a) / (t - s) for (s, a), (t, b) in zip(
            self.places, self.places[1:])]
        pairs = list(zip(self.stations[1:], rates, rates[1:]))
        if self.ring:
            pairs.insert(0, (0.0, rates[-1], rates[0]))
        return [at for at, a, b in pairs
                if abs(a - b) > _SAME * max(abs(a), abs(b))]

    def __call__(self, share):
        if not self.ring:
            return float(self.course(min(max(share, 0.0), 1.0)))
        lap = math.floor(share)
        return float(self.course((share - lap + 1.0) / 3.0)) \
            + lap * self.rise


class Drawn:
    """The height of a curve above a line."""
    changes = True

    def __init__(self, wire, line, turn, per, ring, angle, names):
        """line: (point, direction); turn: Rotation of the sketch the curve
        is in; per: value for each mm; names: properties to blame."""
        self.origin, self.axis = line
        self.per, self.ring, self.names = per, ring, names
        path = split_at_breaks(Section.from_wire(wire), AT_TANGENT)[0]
        if path.closed:
            raise self._refused("is closed: it goes back over the line")
        if (path.end() - path.start()).dot(self.axis) < 0:
            path = path.reversed()
        self.size = path.length
        self._look_up(path)
        self.up = self._upwards(turn)
        self.rise = self._rise(angle) if ring else 0.0
        self._measure()

    def _refused(self, text):
        return GenSurfError("drawn-value", "the drawn curve " + text,
                            self.names)

    def _along(self, point):
        return (point - self.origin).dot(self.axis)

    def _share(self, x):
        return (x - self.low) / self.span

    def _look_up(self, path):
        """How far along the line the curve is, at many parameters."""
        self.pieces = []
        for curve, a, b in path.pieces:
            ts = np.linspace(a, b, _FINE)
            self.pieces.append((curve, ts, np.array(
                [self._along(curve.value(t)) for t in ts])))
        self.low, high = self.pieces[0][2][0], self.pieces[-1][2][-1]
        self.span = high - self.low
        if self.span < 1e-6 * self.size:
            raise self._refused("runs square to the line: it has to go along "
                                "it")
        for _curve, _ts, xs in self.pieces:
            back = np.flatnonzero(np.diff(xs) < -_SAME * self.span)
            if len(back) or xs[-1] - xs[0] < _SAME * self.span:
                place = self._share(xs[back[0]] if len(back) else xs[0])
                raise self._refused(
                    Words(
                        "goes back or stands upright at {:.4g} % of the "
                        "line, where there would be more than one value",
                        100 * place))
        self.ends = [xs[-1] for _curve, _ts, xs in self.pieces]

    def _upwards(self, turn):
        """The direction in which heights count, for a curve in a plane with
        the line: upwards, or along the positive axis that is nearest (of
        the sketch it is in); None for other curves."""
        points = [curve.value(t) for curve, ts, _xs in self.pieces
                  for t in ts[::8]]
        arms = [p - self.origin for p in points]
        arms = [arm - self.axis * arm.dot(self.axis) for arm in arms]
        way = max(arms, key=lambda arm: arm.Length)
        if way.Length < 1e-7 * self.size:
            return App.Vector()
        way = way / way.Length
        if any((arm - way * arm.dot(way)).Length > 1e-6 * self.size
               for arm in arms):
            return None
        own = turn.inverted().multVec(way)
        most = max(own, key=abs)
        return way.negative() if most < 0 else way

    def _height(self, point):
        arm = point - self.origin
        if self.up is None:
            return (arm - self.axis * arm.dot(self.axis)).Length
        return arm.dot(self.up)

    def _corners(self, size):
        """The shares where the curve has a corner, seen as large along the
        line as across it; size: how far the values are apart."""
        pairs = [(float(self._share(self.ends[k])), k, k + 1)
                 for k in range(len(self.pieces) - 1)]
        if self.ring:
            pairs.insert(0, (0.0, -1, 0))
        if size < _SAME * self.size * abs(self.per):
            return []
        wide = abs(self.per) * self.span / size

        def way(piece, end):
            move = self._tangent(piece, end)
            return App.Vector(move.x, move.y * wide, 0)
        return [share for share, a, b in pairs
                if way(a, 1).getAngle(way(b, 0)) > _CREASE]

    def _tangent(self, piece, end):
        """In the plane of place along the line and height."""
        curve, ts, _xs = self.pieces[piece]
        a, b = ts[-end], ts[-end] + (ts[1] - ts[0]) * (-1e-3 if end else 1e-3)
        p, q = curve.value(a), curve.value(b)
        way = App.Vector(self._along(q) - self._along(p),
                         self._height(q) - self._height(p), 0)
        return way.negative() if end else way

    def _rise(self, angle):
        """What a ring gains on a lap."""
        first, last = (self.per * self._height(curve.value(ts[i]))
                       for i, (curve, ts, _xs) in (
                           (0, self.pieces[0]), (-1, self.pieces[-1])))
        rise = last - first
        whole = _TURN * round(rise / _TURN) if angle else 0.0
        if abs(rise - whole) > 1e-6 * max(1.0, abs(first), abs(last)):
            raise self._refused(
                "ends higher or lower than it starts, but rail 1 is closed "
                "and comes back to its start")
        return whole

    def _measure(self):
        """The highest and lowest value, and where they turn back."""
        shares = np.linspace(0.0, 1.0, _MANY + 1)
        sizes = np.array([self(s) for s in shares])
        self.kinks = self._corners(max(sizes) - min(sizes))
        turns, noise = [0.0, 1.0], 1e-11 * self.size * abs(self.per)
        for i in range(1, _MANY):
            a, b, c = sizes[i - 1:i + 2]
            if (b - a) * (c - b) < 0 and min(abs(b - a),
                                             abs(c - b)) > noise:
                turns.append(shares[i] + (a - c) / (a - 2 * b + c)
                             / (2 * _MANY))
        turns += self.kinks
        self.stations = sorted(set(turns))
        known = [(self(s), s) for s in self.stations]
        (self.least, low), (self.most, high) = min(known), max(known)
        self.places = sorted({(s, self(s)) for s in (0.0, low, high, 1.0)})

    def __call__(self, share):
        lap = math.floor(share) if self.ring else 0
        share = min(max(share - lap, 0.0), 1.0)
        x = self.low + share * self.span
        k = min(int(np.searchsorted(self.ends, x)), len(self.pieces) - 1)
        curve, ts, xs = self.pieces[k]
        i = int(np.clip(np.searchsorted(xs, x, "right") - 1, 0, len(ts) - 2))
        return self.per * self._height(curve.value(
            self._parameter(curve, ts[i], ts[i + 1], xs[i], xs[i + 1], x))) \
            + lap * self.rise

    def _parameter(self, curve, a, b, xa, xb, x):
        """Where the curve is at x along the line, between two parameters:
        Newton's method, halving the range where that leaves it."""
        t = a + (b - a) * (x - xa) / (xb - xa) if xb > xa else a
        for _ in range(60):
            point, slope = curve.getD1(t)
            gap = self._along(point) - x
            if abs(gap) < 1e-13 * self.size:
                break
            a, b = (t, b) if gap < 0 else (a, t)
            slope = slope.dot(self.axis)
            t = t - gap / slope if slope else math.inf
            if not min(a, b) < t < max(a, b):
                t = (a + b) / 2
        return t


# -- reading the properties ---------------------------------------------------


def _unit(obj, name):
    kind = obj.getTypeIdOfProperty(name)
    return {"App::PropertyAngle": "deg", "App::PropertyFloat": ""}.get(
        kind, "mm")


def _number(obj, name):
    unit, value = _unit(obj, name), getattr(obj, name)
    return value.getValueAs(unit).Value if unit else float(value)


def _say(value, unit):
    return f"{value:.4g}" + {"deg": "°", "": ""}.get(unit, f" {unit}")


def _listed(obj, name, ring):
    p, unit = parts(name), _unit(obj, name)
    at, values = list(getattr(obj, p["at"])), list(getattr(obj, p["values"]))
    if len(at) != len(values):
        raise GenSurfError(
            "value-stops", Words(
                "{} places between start and end, but {} values",
                len(at), len(values)), (p["at"], p["values"]))
    first, last = _number(obj, name), _number(obj, p["end"])
    last += _TURN * getattr(obj, p["turns"], 0.0)
    if ring:
        turns = (last - first) / _TURN
        if unit != "deg":
            last = first
        elif abs(turns - round(turns)) > 1e-9:
            raise GenSurfError(
                "closed-rail-angle", Words(
                    "the rail is closed, so the angle has to end as it "
                    "starts ({}), or whole turns of 360° further",
                    _say(first, unit)), (p["end"], p["turns"]))
    stops = [(0.0, first), (1.0, last)]
    for place, value in zip(at, values):
        if not 0.0 < place < 100.0:
            raise GenSurfError(
                "value-stops", "the places in between have to lie between 0 "
                "and 100 %", (p["at"],))
        if any(abs(place / 100.0 - known) < 1e-4 for known, _v in stops):
            raise GenSurfError(
                "value-stops", Words("two values are given at {:g} %", place),
                (p["at"],))
        stops.append((place / 100.0, value))
    return Listed(sorted(stops), getattr(obj, p["change"]), ring)


def _drawn(obj, name, ring):
    p = parts(name)
    link, line = getattr(obj, p["curve"]), getattr(obj, p["line"])
    wires = curve_wires(resolve_linksub(link))
    if len(wires) != 1:
        raise GenSurfError(
            "drawn-value", "the drawn curve has to be one connected line; "
            "pick a single edge of it, or draw the line under it in a sketch "
            "of its own", (p["curve"],))
    turn = App.Rotation()
    sketched = link[0].isDerivedFrom("Sketcher::SketchObject")
    if sketched:
        place = place_of(link[0])
        turn = place.Rotation
        axis = place.Base, turn.multVec(App.Vector(1, 0, 0))
    if line:
        axis = axis_from_link(line)
    elif not sketched:
        raise GenSurfError(
            "line-needed", "pick the straight line under the drawn curve, "
            "from which its height is measured", (p["line"],))
    return Drawn(wires[0], axis, turn, getattr(obj, p["per"]), ring,
                 _unit(obj, name) == "deg", (p["curve"], p["line"]))


class Values:
    """The values of a sweep at any position on its rails. Made before
    anything else looks at the rails: they are cut where a change has a
    corner."""

    def __init__(self, obj, rails, names, other_end):
        """names: those that can change and have an effect; the change of
        the others is not looked at."""
        self.obj, self.rails, self.turned = obj, rails, other_end
        self.kinds = {}
        for name in names:
            change = getattr(obj, parts(name)["change"])
            self.kinds[name] = \
                Fixed(_number(obj, name)) if change == CONSTANT else \
                _drawn(obj, name, rails.ring) if change == CURVE else \
                _listed(obj, name, rails.ring)
        kinks, stations = ([self._flipped(s) for kind in self.kinds.values()
                            for s in getattr(kind, what)]
                           for what in ("kinks", "stations"))
        rails.divide(sorted(kinks), stations)
        rails.steady = not self.changing(*names)

    def _flipped(self, share):
        return 1.0 - share if self.turned else share

    def share(self, leg, f):
        """The share of the length of rail 1, counted from its start."""
        return self._flipped(self.rails.share(leg, f)[0])

    def __call__(self, name, leg, f):
        kind = self.kinds[name]
        if not kind.changes:
            return kind.value
        own, past = self.rails.share(leg, f)
        if not past:
            return kind(self._flipped(own))
        # past a corner of the rail it goes on as it does up to there
        before = math.copysign(_SHORT, past)
        end, near = (kind(self._flipped(x)) for x in (own, own - before))
        return end + (end - near) / before * past

    def changing(self, *names):
        return any(self.kinds[name].changes for name in names
                   if name in self.kinds)

    def refuse(self, leg, f, text, names):
        """What to raise where the values leave no section."""
        share = self.share(leg, f)
        share = share if 0.0 <= share <= 1.0 else share % 1.0
        faulty = []
        for name in names:
            change = getattr(self.obj, parts(name)["change"])
            p = parts(name)
            faulty += {CONSTANT: [name], CURVE: [p["curve"]]}.get(
                change, [name, p["end"], p["values"]])
        return GenSurfError("value-impossible", Words(
            "{} at {:.3g} % of the rail",
            text, 100 * share), faulty)

    def everywhere(self, n=240):
        """(leg, position, is it an open end of the rails?), close together
        and where values are given."""
        legs = self.rails.legs
        for k, leg in enumerate(legs):
            steps = max(2, round(n * (leg.end - leg.start)))
            fs = sorted({leg.start, leg.end, *leg.stations, *(
                leg.start + (leg.end - leg.start) * i / steps
                for i in range(1, steps))})
            for f in fs:
                yield leg, f, not self.rails.ring and (
                    k == 0 and f == leg.start or
                    k == len(legs) - 1 and f == leg.end)

    # -- for the panel --------------------------------------------------------

    def _point(self, share):
        own = (self._flipped(share) - self.rails.shift)
        own = own if 0.0 <= own <= 1.0 else own % 1.0
        return self.rails.paths[0].point_at(own)

    def near(self, point):
        """(distance, share) of the place on rail 1 nearest to a point."""
        own = self.rails.nearest(point)
        share = self._flipped(own + self.rails.shift)
        place = self.rails.paths[0].point_at(own)
        return place.distanceToPoint(point), \
            share if 0.0 <= share <= 1.0 else share % 1.0

    def marks(self, titles):
        """[(place, what the values are there)]"""
        changing = [n for n, kind in self.kinds.items() if kind.changes]
        words = {}
        for name in changing:
            title = f"{titles[name]} " if len(changing) > 1 else ""
            for share, value in self.kinds[name].places:
                words.setdefault(round(share, 6), []).append(
                    title + _say(value, _unit(self.obj, name)))
        if self.rails.ring and 1.0 in words:    # the same place again
            last = words.pop(1.0)
            if last != words[0.0]:
                words[0.0].append("end " + joined(", ", last))
        starts = {0.0: "Start: ", 1.0: "End: "}
        return tuple((self._point(share), starts.get(
            share, f"{100 * share:.4g} %: ") + joined(", ", said))
            for share, said in sorted(words.items()))

    def finding(self, titles):
        """One line for each value that changes."""
        out = []
        for name, kind in self.kinds.items():
            if not kind.changes:
                continue
            unit = _unit(self.obj, name)
            low, high = (_say(x, unit) for x in (kind.least, kind.most))
            out.append(f"{titles[name]}: " + (
                low if low == high else Words("{} to {}", low, high)) + ".")
        return joined("\n", out)


class Changeable:
    """A base for features with values that change along rail 1."""

    CUSTOM_PANEL = "changing"
    CHANGE = None           # its Options
    CHANGES_SINCE = 2       # the algorithm version that can do it

    #: of the last build, for the panel: what it found out; (place, values
    #: in words) of each start, end and place in between; the Values; is
    #: rail 1 closed?
    finding, marks, values, ring = "", (), None, False

    def forget(self):
        """A new build starts."""
        self.finding, self.marks, self.values = "", (), None

    def idle(self, obj, out):
        """out, the options without effect, and those of the changes."""
        out, moving = set(out), False
        old = self.algo_version(obj) < self.CHANGES_SINCE
        for name in self.CHANGE.titles:
            p = parts(name)
            drawn = {p["curve"], p["line"], p["per"]}
            end = {p["end"]} | (
                {p["turns"]} if name in self.CHANGE.twists else set())
            if old or name in out:
                out |= {p["change"]} | end | drawn
                continue
            change = getattr(obj, p["change"])
            moving |= change != CONSTANT
            if change == CURVE:
                out |= {name} | end
                continue
            out |= drawn
            if change == CONSTANT:
                out |= end
            elif self.ring and _unit(obj, name) != "deg":
                out.add(p["end"])   # a closed rail ends where it starts
        return out if moving else out | {"FromOtherEnd"}

    def listed(self, obj):
        """The values that are given at places."""
        out = self.unused(obj)
        return [name for name in self.CHANGE.titles if name not in out
                and getattr(obj, parts(name)["change"]) in LISTED]

    def drawn(self, obj):
        """The curves that have to be picked."""
        out = self.unused(obj)
        return tuple(parts(name)["curve"] for name in self.CHANGE.titles
                     if parts(name)["curve"] not in out)

    def changes(self, obj, *names):
        """Does one of these values change, as the options are?"""
        out = self.unused(obj)
        return any(parts(name)["change"] not in out and getattr(
            obj, parts(name)["change"]) != CONSTANT for name in names)

    def value_at(self, obj, name, share):
        """A listed value, now, at a share of the length of rail 1."""
        return _listed(obj, name, self.ring)(share)

    def option_chosen(self, obj, name, before):
        """A value starts to change: it ends as it starts, until the user
        says how."""
        for value in self.CHANGE.titles:
            p = parts(value)
            if name == p["change"] and before not in LISTED and \
                    getattr(obj, name) in LISTED and \
                    not _number(obj, p["end"]):
                setattr(obj, p["end"], getattr(obj, value))

    def along(self, obj, rails):
        """The Values for a build with these rails."""
        self.ring = rails.ring
        out = self.unused(obj)
        names = [name for name in self.CHANGE.titles
                 if parts(name)["change"] not in out]
        self.values = Values(obj, rails, names, obj.FromOtherEnd)
        titles = {name: title.lower() for name, title in
                  self.CHANGE.titles.items()}
        self.marks = self.values.marks(titles)
        return self.values

    def found(self, text=""):
        """text for the panel, with the range of each changing value."""
        lines = self.values.finding(self.CHANGE.titles) \
            if self.values is not None else ""
        return joined("\n", (part for part in (lines, text) if part))


def checked(values, names, test, text):
    """Raise where test(leg, f, at an open end) is false; text says what is
    wrong there, and may be a function of leg and f. Nothing is looked at
    while the named values are constant: that is for the sweep to say."""
    if values.changing(*names):
        for leg, f, at_end in values.everywhere():
            if not test(leg, f, at_end):
                raise values.refuse(
                    leg, f, text(leg, f) if callable(text) else text, names)
