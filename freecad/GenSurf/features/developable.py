"""Developable Surface — the panel between two rails that can be cut from
a flat sheet (plywood, metal, card) and bent into place without
stretching.

Pick two rails: their directions, the pairing of their points and the
fans are found automatically (see developable_engine). Where one rail has
nothing left to pair with, Start and End offer:
  * Fan — the rest is covered from one point, so both rails are used from
    end to end;
  * Stop — the surface ends at the last ruling of its own, which leaves
    part of a rail unused;
  * Spread — no extra face: the surface runs on to the line between the
    ends of the rails, and twists a little for it.
Where a rail ends on the other one the panel is closed: it stops there,
and the rest of the other rail is left alone.

Twist and Stretch tell how well the result flattens: 0 when it does so
exactly. Where no such panel fits the two rails the nearest one is built,
with a warning saying where and how much it twists.

``flat_shape.make_flat_shape`` adds the unrolled panel.

Not implemented: rulings imposed by the user, more than two rails, a
change of the rails that would make them developable.
"""

import math

from ..words import Words, joined
from .base import GSFeature, GenSurfError, INFO, WARNING, make_feature
from .developable_engine import FAN, SPREAD, STOP, panel
from .flat_shape import Unrolled
from .picks import reading
from .registry import register
from .sweep_common import rail_wire

#: degrees of twist: below the first the panel is exact, above the second
#: a warning says that it does not flatten
EXACT, WARN = 0.02, 0.5


class Developable(GSFeature):
    TYPE_ID = "GenSurf::Developable"
    ALGO_VERSION = 2  # 2: the panel ends where the rails meet
    CUSTOM_PANEL = "developable"
    REQUIRED_LINKS = ("Rail1", "Rail2")
    INPUT_SLOTS = (
        ("Rail1", "Rail 1", ("Edge", "Wire"), False),
        ("Rail2", "Rail 2", ("Edge", "Wire"), False),
    )
    ENUMS = {"Start": (FAN, STOP, SPREAD), "End": (FAN, STOP, SPREAD)}
    #: options shown as buttons side by side
    SEGMENTED = ("Start", "End")
    #: results, read-only and not offered in the panel
    RESULTS = ("Twist", "Stretch")
    PROPERTIES = (
        ("App::PropertyLinkSub", "Rail1", "Developable",
         "First edge of the panel", None),
        ("App::PropertyLinkSub", "Rail2", "Developable",
         "Second edge of the panel", None),
        ("App::PropertyEnumeration", "Start", "Developable",
         "Where one rail starts before the other: Fan covers it from one "
         "point, Stop leaves it uncovered, Spread covers it without an "
         "extra face, for a little twist", None),
        ("App::PropertyEnumeration", "End", "Developable",
         "Where one rail ends after the other: Fan covers it from one "
         "point, Stop leaves it uncovered, Spread covers it without an "
         "extra face, for a little twist", None),
        ("App::PropertyInteger", "BendLines", "Developable",
         "How many bending lines are drawn on the flat shape; 0: only its "
         "outline",
         20),
        ("App::PropertyAngle", "Twist", "Result",
         "Largest twist of a ruling: 0 when the panel flattens exactly",
         "0 deg"),
        ("App::PropertyFloat", "Stretch", "Result",
         "How much the sheet would have to stretch, in percent", 0.0),
    )

    _panel = _flat = None

    def ensure_properties(self, obj, restored=False):
        super().ensure_properties(obj, restored)
        for name in self.RESULTS:
            obj.setEditorMode(name, 1)

    def solve(self, obj):
        self._panel = self._flat = None
        with reading(obj):  # the flat shape asks for the panel as well
            rails = (rail_wire(obj.Rail1, "rail 1"),
                     rail_wire(obj.Rail2, "rail 2"))
        self._panel = panel(*rails, obj.Start, obj.End,
                            meet=self.algo_version(obj) >= 2)
        self._flat = Unrolled(self._panel)
        return self._panel

    def panel(self, obj):
        """The solved panel (worked out again after a file is opened)."""
        return self._panel or self.solve(obj)

    def unrolled(self, obj):
        self.panel(obj)
        return self._flat

    def build(self, obj):
        found = self.solve(obj)
        twist = math.degrees(found.twist)
        obj.Twist = Words("{:.6f} deg", twist)
        obj.Stretch = 100.0 * self._flat.stretch if twist > EXACT else 0.0
        if twist > WARN:
            p = found.twist_at
            self.report(obj, GenSurfError(
                "not-developable",
                Words(
                    "no exact panel fits these rails: this one twists by up "
                    "to {:.1f}° near ({:.4g}, {:.4g}, {:.4g}), so the sheet "
                    "would stretch by {}",
                    twist, p.x, p.y, p.z, _percent(obj.Stretch)),
                ["Rail1", "Rail2"], severity=WARNING))
        if found.folds:
            self.report(obj, GenSurfError(
                "panel-folds",
                Words(
                    "the panel folds along {} line(s), by up to {:.0f}°",
                    len(found.folds),
                    math.degrees(max(f[0] for f in found.folds))),
                severity=INFO))
        return found.shape(found.tolerance)

    def verdict(self, obj):
        """(does it flatten?, details) for the panel."""
        found, flat = self._panel, self._flat
        if found is None or obj.Shape.isNull():
            return "", ""
        twist = obj.Twist.Value
        if twist <= EXACT:
            head = "Flattens exactly"
        elif twist <= WARN:
            head = "Flattens almost exactly"
        else:
            head = "Does not flatten exactly"
        lines = [Words("Twist {:.2f}°, stretch {}", twist,
                       _percent(obj.Stretch))
                 if twist > EXACT else "Twist 0°"]
        if found.folds:
            count = len(found.folds)
            lines.append("1 fold" if count == 1 else
                         Words("{} folds", count))
        lines.append(Words("Flat size {:.0f} × {:.0f} mm", *flat.size())
                     if max(flat.size()) >= 100.0 else
                     Words("Flat size {:.1f} × {:.1f} mm", *flat.size()))
        for name, length, beyond in zip(("Rail 1", "Rail 2"),
                                        found.unused(), found.beyond):
            if length > 1e-3:
                lines.append(Words("{}: {:.4g} mm not used", name, length) + (
                    ", past the point where the rails meet"
                    if beyond > 0.5 * length else ""))
        return head, joined("\n", lines)


def _percent(stretch):
    return Words("about {:.2g} %", stretch) if stretch >= 0.01 \
        else "under 0.01 %"


def make_developable(doc, name="DevelopableSurface"):
    return make_feature(doc, Developable, name)


register(Developable, make_developable)
