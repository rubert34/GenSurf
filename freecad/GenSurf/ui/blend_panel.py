"""Blend panel: the usual one, with the four corners of the blend named in
the 3D view, so that Start and End can be told apart. Blue: the side edge
continues the border of the support there; grey: it leaves freely."""

from freecad.GenSurf.ui.overlay import BLUE, GREY, Overlay, Recomputed
from freecad.GenSurf.ui.picking import place_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel
from freecad.GenSurf.words import Words


class BlendTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    def start(self):
        super().start()
        obj = self.obj
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if not obj.Proxy.corners and not obj.Shape.isNull():
            obj.touch()  # opened from a file: the corners are not known yet
            obj.Document.recompute()
        self.refresh()

    def refresh(self):
        self.overlay.clear()
        if self.obj.Shape.isNull():
            return
        place = place_of(self.obj)
        for corner in self.obj.Proxy.corners:
            if corner.border is not None:  # else nothing to align with
                self.overlay.label(
                    place.multVec(corner.point),
                    Words("{} start" if corner.end == "Start" else "{} end",
                          corner.side),
                    BLUE if getattr(self.obj, corner.option) else GREY)

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()
