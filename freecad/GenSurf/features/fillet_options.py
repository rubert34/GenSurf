"""What Edge Fillet and Surface Fillet have in common: how large the
fillet is, whether that changes along the edge, and how it meets the faces.

Size: a radius, or a width from one contact line to the other. A width
gives contact lines that run side by side, whatever the angle between the
faces does; the radius then follows from it.

Along: the same size everywhere, or one at the start, one at the end and
any number in between (``StopAt`` and ``StopSizes``).

Continuity: a round fillet, or one whose sides continue the curvature of
the faces, with a true arc in the middle (``fillet_engine``).

Section, where the sides are tangent: an arc, or a conic that touches the
faces along the same lines.
"""

import math

import numpy as np

from ..words import Words
from .base import GenSurfError, KERNEL_ERRORS, WARNING
from .fillet_engine import ConicFillet, SmoothFillet
from .fillet_radii import (CHANGES, ROOM, STRAIGHT, Chain, Course, chains,
                           meeting)
from .fillet_fit import Fitted
from .kernel_fillets import rounded, unharmed

CONSTANT, CHANGING = ALONG = ("Constant", "Changing")
RADIUS, WIDTH = SIZES = ("Radius", "Width")
TANGENT, CURVATURE = CONTINUITY = ("Tangent", "Curvature")
RADIUS_OF = ("Arc in the middle", "Round fillet it replaces")
ROUND, CONIC = SECTIONS = ("Round", "Conic")
SECTION = (
    ("App::PropertyEnumeration", "Section", "Fillet",
     "Round: an arc. Conic: fuller or flatter, touching the faces along the "
     "same lines", None),
    ("App::PropertyFloat", "ConicParameter", "Fillet",
     "How full the conic is: 0.5 is a parabola, less an ellipse, more a "
     "hyperbola, closer to where the faces would meet", 0.5),
)
OPTIONS = (
    ("App::PropertyEnumeration", "Along", "Fillet",
     "The same size along the whole edge, or one that changes", None),
    ("App::PropertyEnumeration", "Size", "Fillet",
     "What is given: the radius, or the width of the fillet from one "
     "contact line straight across to the other", None),
    ("App::PropertyDistance", "Radius", "Fillet",
     "Radius of the fillet; where it starts, if the radius changes", "5 mm"),
    ("App::PropertyDistance", "EndRadius", "Fillet",
     "Radius where the fillet ends", "10 mm"),
    ("App::PropertyDistance", "Width", "Fillet",
     "Width of the fillet; where it starts, if the width changes", "5 mm"),
    ("App::PropertyDistance", "EndWidth", "Fillet",
     "Width where the fillet ends", "10 mm"),
    ("App::PropertyFloatList", "StopAt", "Fillet",
     "Places between start and end where the size is given, in percent of "
     "the length of the edge", []),
    ("App::PropertyFloatList", "StopSizes", "Fillet",
     "The radius or width at each of these places, in mm", []),
    ("App::PropertyEnumeration", "Between", "Fillet",
     "How the size gets from one place to the next: smoothly, or along a "
     "straight line", None),
    ("App::PropertyBool", "FromOtherEnd", "Fillet",
     "Start at the other end of the edge", False),
    ("App::PropertyEnumeration", "Continuity", "Fillet",
     "Tangent: a round fillet. Curvature: sides that continue the "
     "curvature of the faces, and a true arc in the middle", None),
    ("App::PropertyPercent", "LeadIn", "Fillet",
     "How much further out the fillet starts than a round one with the "
     "radius of its arc. More of it: softer sides, and less of an arc", 50),
    ("App::PropertyEnumeration", "RadiusOf", "Fillet",
     "What the radius is that of: the arc in the middle, or the round "
     "fillet that touches the faces along the same lines", None),
)
BUTTONS = ("Along", "Size", "Between", "Continuity", "RadiusOf")
ENUMS = {"Along": ALONG, "Size": SIZES, "Between": CHANGES,
         "Continuity": CONTINUITY, "RadiusOf": RADIUS_OF}
LABELS = {"Along": "Along the edge", "EndRadius": "Radius at the end",
          "EndWidth": "Width at the end", "Between": "Changes",
          "LeadIn": "Lead-in",
          "FromOtherEnd": "Start at the other end"}
LEAST_LEAD, MOST_LEAD = 5, 90
ROUGH = 0.5    # degrees: an angle that shows


def _mm(value):
    return Words("{:.4g} mm", value)


def _range(least, most):
    return _mm(least) + (Words(
        " to {}",
        _mm(most)) if most > least * 1.001 else "")


class Rounding:
    """A base for the two features: they say along which edges."""

    CUSTOM_PANEL = "fillet"

    #: what the last recompute measured, for the panel
    finding = ""
    #: (place, size in words) of each start, end and stop, for the panel
    marks = ()
    #: the chains the size was given along
    runs = ()
    #: about how large it is
    size = 0.0

    def unused(self, obj):
        """What has no effect at the moment."""
        out = {"Radius", "EndRadius"} if obj.Size == WIDTH \
            else {"Width", "EndWidth"}
        if obj.Along == CONSTANT:
            out |= {"EndRadius", "EndWidth", "Between", "FromOtherEnd"}
        elif self.runs and all(run.closed for run in self.runs):
            out |= {"EndRadius", "EndWidth"}   # it ends where it starts
        if obj.Continuity == TANGENT:
            out |= {"LeadIn", "RadiusOf"}
        elif obj.Size == WIDTH:   # the contact lines are given
            out.add("RadiusOf")
        if obj.Continuity == CURVATURE:
            out |= {"Section", "ConicParameter"}
        elif obj.Section != CONIC:
            out.add("ConicParameter")
        return out

    def stops(self, obj):
        """[(share, size)] as the options say, start and end included."""
        def size(name):
            value = getattr(obj, name).getValueAs("mm").Value
            if value < 1e-9:
                raise GenSurfError(
                    "fillet-size", Words(
                        "the {} has to be more than zero",
                        obj.Size.lower()), (name,))
            return value
        start = size(obj.Size)
        if obj.Along == CONSTANT:
            return [(0.0, start)]
        places, sizes = list(obj.StopAt), list(obj.StopSizes)
        if len(places) != len(sizes):
            raise GenSurfError(
                "fillet-stops", Words(
                    "{} places between start and end, but {} sizes",
                    len(places), len(sizes)), ("StopAt", "StopSizes"))
        out = [(0.0, start), (1.0, size("End" + obj.Size))]
        for place, value in zip(places, sizes):
            if not 0.0 < place < 100.0 or value < 1e-9:
                raise GenSurfError(
                    "fillet-stops", "the places in between have to lie "
                    "between 0 and 100 %, and their sizes to be more than "
                    "zero", ("StopAt", "StopSizes"))
            if any(abs(place / 100.0 - known) < 1e-4 for known, _s in out):
                raise GenSurfError(
                    "fillet-stops", Words(
                        "two sizes are given at {:g} %",
                        place),
                    ("StopAt",))
            out.append((place / 100.0, value))
        return out

    def size_at(self, obj, share):
        """What the size is now at a share of the length."""
        closed = bool(self.runs) and self.runs[0].closed
        return float(Course(self.stops(obj), obj.Between, closed)(share))

    def chains_of(self, obj, edges, pool):
        """The smooth runs that edges belong to, each in the direction the
        size changes along. pool: all edges that may be part of one."""
        return chains(edges, pool, obj.Along == CHANGING and obj.FromOtherEnd)

    def rounded(self, obj, shape, edges, runs, only=None):
        """shape with the fillet along edges. runs: the chains they make.
        only: those of them the size is given along, if the fillet is cut
        back to these."""
        self.finding, self.marks, self.runs = "", (), ()
        stops = self.stops(obj)
        wider = self._wider(obj)
        conic = not wider and obj.Section == CONIC
        if obj.Along == CONSTANT and obj.Size == RADIUS:
            size = stops[0][1]
            ball = size * wider if wider and obj.RadiusOf == RADIUS_OF[0] \
                else size
            self.size = ball
            return self._constant(obj, shape, edges, ball, wider, conic)
        self.runs, spans = runs, None
        if only is not None:
            self.runs, spans = self._parts(runs, only)
        if obj.Size == RADIUS and wider and obj.RadiusOf == RADIUS_OF[0]:
            sizes = [(at, size * wider) for at, size in stops]
        else:
            sizes = stops
        laws = [Course(self._held(mine, run, meets), obj.Between, run.closed)
                for mine, run, meets in zip(
                    [sizes] * len(runs) if spans is None else
                    [self._on_spans(sizes, span) for span in spans],
                    runs, meeting(runs))]
        if wider and obj.Between == STRAIGHT and any(
                len(law.at) > 2 and np.ptp(law.size) for law in laws):
            raise GenSurfError(
                "fillet-kinks", "straight changes of size meet at an angle, "
                "which curvature-continuous sides cannot follow: choose "
                "Smooth", ("Between", "Continuity"))
        self.mark(obj, self.runs, sorted(stops))
        try:
            fit = Fitted(shape, list(zip(runs, laws)), obj.Size == WIDTH)
        except GenSurfError as err:
            raise self._no_room(obj, err) from err
        out, self.size = fit.shape, fit.most
        if conic:
            out = self._conic(obj, ConicFillet(
                shape, edges, fit.most, obj.ConicParameter, out, fit.places),
                fit.least, fit.most)
        elif wider:
            out = self._smooth(obj, SmoothFillet(
                shape, edges, fit.most, fit.most / wider, out, fit.places),
                fit.least, fit.most)
        else:
            self.finding = Words("Radius {}.", _range(fit.least, fit.most))
        self.finding += Words(
            "\n{} as given, within {:.1g} %.",
            obj.Size, max(100.0 * fit.off, 0.001))
        return out

    @staticmethod
    def _parts(runs, only):
        """The pieces of the runs that only some edges make, each as a
        chain of its own; and for each run where they are on it."""
        parts, spans = [], []
        for run in runs:
            if run.closed:
                run.start_with(only)
            spans.append(run.spans(only))
            for low, high in spans[-1]:
                edges = [(e, along) for (e, lengths, _p, _q), (_e, along)
                         in zip(run.tables, run.edges)
                         if low - 1e-9 < lengths[0] and
                         lengths[-1] < high + 1e-9]
                parts.append(Chain.of(edges))
        return parts, spans

    @staticmethod
    def _on_spans(stops, spans):
        """The sizes along a run, given those along each of its spans."""
        out = {}
        for low, high in spans:
            out.update((low + (high - low) * at, size) for at, size in stops)
        ordered = sorted(out.items())
        out.setdefault(0.0, ordered[0][1])
        out.setdefault(1.0, ordered[-1][1])
        return sorted(out.items())

    @staticmethod
    def _held(stops, run, meets):
        """The same size for as long as a corner between fillets takes."""
        out = dict(stops)
        for end, meet in zip((0.0, 1.0), meets):
            if not meet or end not in out:
                continue
            at = abs(end - 1.01 * ROOM * out[end] / run.length)
            others = [x for x in out if x != end]
            if all(abs(x - end) > abs(at - end) * 1.2 for x in others):
                out[at] = out[end]
        return list(out.items())

    @staticmethod
    def _wider(obj):
        """How much larger the round fillet with the same contact lines is
        than the arc; 0 for a round fillet."""
        if obj.Continuity == TANGENT:
            return 0.0
        if not LEAST_LEAD <= obj.LeadIn <= MOST_LEAD:
            raise GenSurfError(
                "fillet-lead-in", Words(
                    "the lead-in has to be between {} and {} %",
                    LEAST_LEAD, MOST_LEAD), ("LeadIn",))
        return 1.0 + obj.LeadIn / 100.0

    def _constant(self, obj, shape, edges, ball, wider, conic):
        if wider:
            return self._smooth(obj, SmoothFillet(
                shape, edges, ball, ball / wider), ball, ball)
        if conic:
            return self._conic(obj, ConicFillet(
                shape, edges, ball, obj.ConicParameter), ball, ball)
        version = self.algo_version(obj)
        out = rounded(shape, edges, ball, version >= 2, version >= 3)
        if out is None:
            raise GenSurfError(
                "fillet-failed", Words(
                    "no fillet with a radius of {} fits here",
                    _mm(ball)) + _largest(shape, edges, ball), ("Radius",))
        return out

    def _conic(self, obj, fillet, least, most):
        """The fillet with conic sections; says in the panel what came
        out."""
        result = fillet.build()
        self.finding = Words(
            "Same contact lines as a round fillet of {}.\nTangent within "
            "{:.1g}°.",
            _range(least, most), max(fillet.angle, 0.001))
        if fillet.angle > ROUGH:
            self.report(obj, GenSurfError(
                "fillet-not-smooth", Words(
                    "where three of these edges meet, the fillet has an "
                    "angle of up to {:.1f}°: a conic parameter closer to 0.5 "
                    "makes it smoother",
                    fillet.angle),
                ("ConicParameter",), severity=WARNING))
        return result

    def _smooth(self, obj, fillet, least_ball, most_ball):
        """The fillet with curvature-continuous sides; says in the panel
        what came out."""
        result = fillet.build()
        self.tell_eased(obj, fillet, least_ball, most_ball)
        return result

    def tell_eased(self, obj, fillet, least_ball, most_ball):
        """fillet: an ``Outcome``"""
        least = least_ball / fillet.wider
        most = max(most_ball / fillet.wider, fillet.radii[1])
        arc = fillet.arcs
        self.finding = (
            Words(
                "Arc in the middle: radius {} over {:.0%}",
                _range(least, most), arc[0])
            + (Words(" to {:.0%}", arc[1]) if arc[1] - arc[0] > 0.01 else "")
            + Words(
                " of the turn. Same contact lines as a round fillet of "
                "{}.\nAlong the contact lines: tangent within {:.1g}°, "
                "curvature within {:.1%} of that of the arc.",
                _range(least_ball, most_ball), max(fillet.angle, 0.001),
                max(fillet.bend, 0.001)))
        wanted = fillet.exceeded
        if wanted is not None:
            self.report(obj, GenSurfError(
                "fillet-sharp-angle", Words(
                    "where the faces meet at a sharp angle or bend towards "
                    "each other, a radius of {} leaves no arc in the middle: "
                    "it goes up to {} there. Less lead-in keeps the radius",
                    _mm(wanted[0]), _mm(wanted[1])),
                ("LeadIn", obj.Size), severity=WARNING))

    def mark(self, obj, runs, stops):
        marks = []
        for run in runs:
            for at, size in stops:
                if run.closed and at == 1.0:
                    continue
                words = {0.0: "Start: ", 1.0: "End: "}.get(
                    at, f"{100 * at:.4g} %: ")
                marks.append((run.place(at), words + _mm(size)))
        self.marks = tuple(marks) if obj.Along == CHANGING else ()

    @staticmethod
    def _no_room(obj, err):
        if err.key != "fillet-failed":
            return err
        names = (obj.Size, "End" + obj.Size, "StopSizes") \
            if obj.Along == CHANGING else (obj.Size,)
        return GenSurfError(err.key, err.message, names)


def _largest(shape, edges, ball):
    """Words for the largest radius that fits, if one is found quickly."""
    low, high = 0.0, ball
    for _round in range(7):
        middle = (low + high) / 2
        try:
            fits = unharmed(shape, lambda there, radius=middle:
                            there.makeFillet(radius, edges))
            fits = bool(fits.Faces) and fits.isValid()
        except KERNEL_ERRORS:
            fits = False
        low, high = (middle, high) if fits else (low, middle)
    if not low:
        return ""
    digit = 10.0 ** math.floor(math.log10(low) - 1)
    return Words(
        ": about {:.2g} mm is the most",
        math.floor(low / digit) * digit)
