"""Smooth Curve panel: the usual one, with what was found shown on the curve.
Blue: where the result is furthest from the curve, and a dot wherever a break
was taken out. Red: a break that is still there. Grey: a corner that was
kept, as it is sharper than the angle given."""

from freecad.GenSurf.ui.overlay import BLUE, GREY, RED, Overlay, Recomputed
from freecad.GenSurf.ui.picking import place_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel

_COLOURS = {"off": BLUE, "failed": RED, "left": GREY, "gone": BLUE}
_NAMED = 8      # labels of one kind; the rest are dots


class SmoothTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    def start(self):
        super().start()
        obj = self.obj
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if obj.Proxy.marks is None and not obj.Shape.isNull():
            obj.touch()  # opened from a file: nothing was measured yet
            obj.Document.recompute()
        self.refresh()

    def refresh(self):
        self.overlay.clear()
        if self.obj.Shape.isNull():
            return
        place = place_of(self.obj)
        for kind, colour in _COLOURS.items():
            marks = [(place.multVec(point), text) for point, text, what
                     in self.obj.Proxy.marks or () if what == kind]
            named = [m for m in marks if m[1]][:_NAMED]
            for point, text in named:
                self.overlay.label(point, text, colour)
            self.overlay.dots([p for p, _t in marks[len(named):]], colour)

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()
