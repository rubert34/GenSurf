"""Surface Fillet with GenSurf's own rolling ball (``rolling``): for what the
kernel has no answer to.

  * Three supports: the fillet touches all of them and takes the place of
    the one in the middle; its radius follows.
  * A contact line: a curve on one support, where the fillet touches it.
  * A spine: circles square to a curve instead of a ball.
  * Supports that do not meet, conic sections, and a choice of how the
    fillet ends and which supports are cut back to it.
"""

import numpy as np

from .base import (GenSurfError, WARNING, curve_wires, resolve_linksub)
from .fillet_options import (CHANGING, CURVATURE, RADIUS, RADIUS_OF,
                             STRAIGHT, TANGENT, WIDTH, _mm, _range)
from .fillet_radii import Course
from .rolling import Rolling, Wall
from .rolling_faces import ENDS, RolledFillet, SMOOTH, Strand
from .rolling_guides import Run, held_tracks, tracks
from .rolling_section import Arc, Conic, Eased

TWO, THREE = TOUCHING = ("Two supports", "Three supports")
LINE = "Contact line"
ROUND, CONIC = SECTIONS = ("Round", "Conic")
SUPPORTS = ("Support1", "Support2")
OPTIONS = (
    ("App::PropertyEnumeration", "Touching", "Fillet",
     "Two supports, or three: then the fillet takes the place of the one in "
     "the middle, and its radius follows from them", None),
    ("App::PropertyLinkSub", "Support3", "Fillet",
     "The support in the middle, which the fillet takes the place of", None),
    ("App::PropertyInteger", "Solution", "Fillet",
     "Another place where a ball touches all three: 0 is the smallest", 0),
    ("App::PropertyLinkSub", "ContactLine", "Fillet",
     "A curve on one of the supports, where the fillet is to touch it", None),
    ("App::PropertyLinkSub", "Spine", "Fillet",
     "A curve that the sections of the fillet are square to. Without one, "
     "they are those of a rolling ball", None),
    ("App::PropertyEnumeration", "Section", "Fillet",
     "Round: an arc. Conic: fuller or flatter, touching the supports along "
     "the same lines", None),
    ("App::PropertyFloat", "ConicParameter", "Fillet",
     "How full the conic is: 0.5 is a parabola, less an ellipse, more a "
     "hyperbola, closer to where the supports would meet", 0.5),
    ("App::PropertyEnumeration", "Ends", "Fillet",
     "Where one support ends before the other. Smooth or Straight: from one "
     "border to the other. Shortest, Longest: square, where the first or "
     "the last support ends", None),
    ("App::PropertyBool", "JoinSupport1", "Fillet",
     "Cut support 1 back to the fillet, and join what is left of it", True),
    ("App::PropertyBool", "JoinSupport2", "Fillet",
     "The same for support 2", True),
)
ENUMS = {"Touching": TOUCHING, "Section": SECTIONS, "Ends": ENDS}
BUTTONS = ("Touching", "Section")
LABELS = {"Touching": "It touches", "JoinSupport1": "Cut and join support 1",
          "JoinSupport2": "Cut and join support 2"}


def wants_rolling(obj):
    """Is anything asked for that only the rolling ball can do?"""
    return (obj.Touching == THREE or obj.Size == LINE or bool(obj.Spine)
            or obj.Section == CONIC and obj.Continuity == TANGENT
            or obj.Ends != SMOOTH
            or not (obj.JoinSupport1 and obj.JoinSupport2))


def unused(obj):
    """Of these options and those of the size, what has no effect."""
    out = set()
    if obj.Touching == THREE:
        out |= {"Size", "ReverseSide1", "ReverseSide2"}
    else:
        out |= {"Support3", "Solution"}
    if obj.Touching == THREE or obj.Size == LINE:
        out |= {"Radius", "EndRadius", "Width", "EndWidth", "Along",
                "Between", "FromOtherEnd", "RadiusOf"}
    if obj.Touching == THREE or obj.Size != LINE:
        out.add("ContactLine")
    if obj.Continuity == CURVATURE:
        out |= {"Section", "ConicParameter"}
    elif obj.Section != CONIC:
        out.add("ConicParameter")
    return out


def _wire(link, name):
    wires = curve_wires(resolve_linksub(link))
    if len(wires) != 1:
        raise GenSurfError("curve-pieces", "this has to be one curve, or "
                           f"several joined ones, not {len(wires)} apart",
                           (name,))
    return wires[0]


class Rolled:
    """One recompute of a Surface Fillet with the rolling ball."""

    def __init__(self, feature, obj, shapes):
        """shapes: of the two or three supports"""
        self.feature, self.obj = feature, obj
        self.walls = [Wall(shape) for shape in shapes]
        self.three = len(shapes) == 3
        self.wider = feature._wider(obj)
        if self.wider:
            self.section = Eased(self.wider)
        elif obj.Section == CONIC:
            self.section = Conic(obj.ConicParameter)
        else:
            self.section = Arc()
        self.spine = _wire(obj.Spine, "Spine") if obj.Spine else None
        # the fillet lies on the side of a support where the other one stays
        self.sides = tuple(-1 if flip else 1 for flip in (
            obj.ReverseSide2, obj.ReverseSide1))

    def build(self):
        runs = self._runs()
        strands = [Strand(run.path, self.obj.Ends, self.section)
                   for run in runs]
        fillet = RolledFillet(strands, (self.obj.JoinSupport1,
                                        self.obj.JoinSupport2))
        out = fillet.build()
        self._tell(fillet, runs)
        return out

    # -- which tracks -----------------------------------------------------

    def _runs(self):
        obj = self.obj
        if self.three:
            return [self._one_of_three()]
        if obj.Size == LINE:
            found = held_tracks(self.walls, _wire(
                obj.ContactLine, "ContactLine"), self.spine)
            return [Run(track) for track in self._on_my_side(found, None)]
        stops = self.feature.stops(obj)
        wider = self.wider if self.wider and obj.Size == RADIUS and \
            obj.RadiusOf == RADIUS_OF[0] else 1.0
        stops = [(at, size * wider) for at, size in stops]
        name = obj.Size.lower()
        sizes = sorted({size for _at, size in stops})
        if len(sizes) == 1:
            mine = self._tracks(name, sizes[0]) or self._on_my_side(
                self._tracks(name, sizes[0], True), sizes[0])
            return [Run(track, obj.Along == CHANGING and obj.FromOtherEnd)
                    .squared() for track in mine]
        if self.wider and obj.Between == STRAIGHT and len(stops) > 2:
            raise GenSurfError(
                "fillet-kinks", "straight changes of size meet at an angle, "
                "which curvature-continuous sides cannot follow: choose "
                "Smooth", ("Between", "Continuity"))
        # the way of a ball of one size leads the one that changes
        mean = sum(sizes) / len(sizes)
        best, tried = None, None
        for size in (mean, *sorted(sizes, key=lambda x: abs(x - mean))):
            mine = self._tracks(name, size)
            if not mine:
                continue
            tried = size
            runs = [self._changing(track, stops) for track in mine]
            good = [run for run in runs if run is not None]
            far = sum(run.length for run in good)
            if good and (best is None or far > best[0]):
                best = far, good
            if len(good) == len(runs) and not any(
                    why in ("lost", "crossed") for run in good
                    for why in run.track.why):
                return good
        if best is not None:
            return best[1]
        if tried is None:
            self._on_my_side(self._tracks(name, mean, True), mean)
        raise GenSurfError(
            "fillet-failed", "the fillet cannot be followed while its size "
            "changes like this", (obj.Size, "End" + obj.Size, "StopSizes"))

    def _changing(self, track, stops):
        run = Run(track, self.obj.FromOtherEnd)
        return run.resized(Course(stops, self.obj.Between, run.closed))

    def _tracks(self, name, size, everywhere=False):
        """name: what is given, the radius or the width"""
        return tracks(self.walls, **{name: size}, spine=self.spine,
                      sides=None if everywhere else self.sides)

    def _one_of_three(self):
        found = tracks(self.walls, spine=self.spine)
        if not found:
            raise GenSurfError(
                "fillet-no-contact", "there is no place for a ball that "
                "touches all three supports",
                (*SUPPORTS, "Support3"))
        found.sort(key=lambda track: np.mean([b.radius for b in track.balls]))
        self.feature.solutions = len(found)
        self.solution = self.obj.Solution % len(found)
        return Run(found[self.solution]).squared()

    @staticmethod
    def _side_of(track):
        return track.rolling.sides(track.seed)[:2]

    def _on_my_side(self, found, size):
        """The tracks on the sides of the supports that stay; if there are
        none, what would help."""
        mine = [t for t in found if self._side_of(t) == self.sides]
        if mine:
            return mine
        if found:
            flips = [[name for name, mine, here in zip(
                ("ReverseSide2", "ReverseSide1"), self.sides,
                self._side_of(track)) if mine != here] for track in found]
            flip = min(flips, key=len)
            words = " and ".join(f"support {name[-1]}" for name in
                                 sorted(flip))
            raise GenSurfError(
                "fillet-other-side", "there is no fillet on these sides of "
                f"the supports, but there is on others: turn {words} round "
                "(Keep the other side)", tuple(sorted(flip)))
        if size is None:
            raise GenSurfError(
                "fillet-no-contact", "no ball touches one support along this "
                "line and also reaches the other one", ("ContactLine",))
        wide = self.obj.Size == WIDTH
        fits = Rolling(self.walls).possible(self.sides, wide)
        text = "no ball touches both supports"
        if fits is not None:
            least, most = fits
            kind = "width" if wide else "radius"
            share = size / getattr(self.obj, self.obj.Size).getValueAs(
                "mm").Value      # of the ball, with curvature continuity
            text = f"no fillet with this {kind} touches both supports"
            if size < least:
                text += f": it takes about {_mm(least / share)} at the least"
            elif size > most:
                text += f": about {_mm(most / share)} is the most"
        raise GenSurfError("fillet-no-contact", text,
                           (self.obj.Size, *SUPPORTS))

    # -- what came out ----------------------------------------------------

    def _tell(self, fillet, runs):
        feature, obj = self.feature, self.obj
        balls = [b.radius for strand in fillet.strands
                 for b in self._inner(strand)]
        least, most = min(balls), max(balls)
        if self.wider:
            self.section.measure(fillet.strands)
            feature.tell_eased(obj, self.section, least, most)
        else:
            touches = "" if isinstance(self.section, Arc) else \
                ", of the ball that touches along the same lines"
            feature.finding = f"Radius {_range(least, most)}{touches}."
        if self.three and feature.solutions > 1:
            feature.finding += f"\nSolution {self.solution} of 0 to " \
                f"{feature.solutions - 1}."
        if obj.Along == CHANGING and not self.three and obj.Size != LINE:
            feature.runs = runs
            feature.mark(obj, runs, sorted(feature.stops(obj)))
        for wall in fillet.uncut:
            feature.report(obj, GenSurfError(
                "support-uncut", f"support {wall + 1} is not cut and joined: "
                "the fillet ends inside it",
                (SUPPORTS[wall],), severity=WARNING))
        why = {why for strand in fillet.strands for why in strand.track.why}
        if "blocked" in why:
            feature.report(obj, GenSurfError(
                "fillet-blocked", "the fillet ends where the ball runs into "
                "one of the supports", (obj.Size, *SUPPORTS),
                severity=WARNING))
        elif "crossed" in why:
            feature.report(obj, GenSurfError(
                "spine-tight", "the fillet ends where its way bends so "
                "tightly that its sections would cross each other" + (
                    ": take a gentler spine" if self.spine is not None
                    else ""), ("Spine",), severity=WARNING))
        elif "lost" in why:
            feature.report(obj, GenSurfError(
                "fillet-lost", "the fillet ends where " + (
                    "nothing square to the spine" if self.spine is not None
                    else "no ball") + " touches the supports any more",
                ("Spine",) if self.spine is not None else SUPPORTS,
                severity=WARNING))
        off = max((part.off for strand in fillet.strands
                   for part in strand.strip.parts), default=0.0)
        if off > 1e-3 * least:
            feature.report(obj, GenSurfError(
                "fillet-off", "the fillet changes so fast somewhere that it "
                f"is up to {_mm(off)} off", SUPPORTS, severity=WARNING))
        led = self.spine is not None or obj.Size == LINE and not self.three
        if led and (bend := max(strand.strip.bend()
                                for strand in fillet.strands)) > 0.2:
            feature.report(obj, GenSurfError(
                "fillet-bend", f"the fillet has a bend of {bend:.2g}° where "
                "its way goes from one curve to the next: a smoother one "
                "avoids that", ("Spine", "ContactLine"), severity=WARNING))
        if fillet.left_out:
            feature.report(obj, GenSurfError(
                "fillet-left-out", "another fillet would also fit here, but "
                "not together with this one", SUPPORTS, severity=WARNING))

    @staticmethod
    def _inner(strand):
        """The balls between the ends, and those at the ends."""
        path = strand.path
        if path.closed:
            return strand.track.balls
        low, high = strand.strip.low, strand.strip.high
        return [path.ball(low), path.ball(high)] + [
            ball for ball, s in zip(strand.track.balls, path.at)
            if low < s < high]


def rolled(feature, obj, shapes):
    return Rolled(feature, obj, shapes).build()

