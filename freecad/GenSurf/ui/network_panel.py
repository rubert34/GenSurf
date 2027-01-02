"""Network panel: the usual one, and the curves named in the 3D view.

While the panel is open every curve carries its name (Along 1, Across 2),
which is how messages and borders speak of it, crossings show as dots, and
ends that are not used as thin lines. Curves that miss each other are
marked in red with the distance.
"""

from freecad.GenSurf.ui.overlay import BLUE, GREY, RED, Overlay, Recomputed
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel


class NetworkTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    def start(self):
        super().start()
        obj = self.obj
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if obj.Curves and obj.Proxy.found is None:
            obj.touch()     # opened from a file: nothing is known yet
            obj.Document.recompute()
            self._tell()
            self._hide_unused()
        self.refresh()

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()

    def refresh(self):
        self.overlay.clear()
        marks = self.obj.Proxy.marks()
        self.overlay.lines(marks.unused, GREY)
        self.overlay.dots(marks.crossings, BLUE)
        for point, text in marks.names:
            self.overlay.label(point, text, BLUE)
        for point, text in marks.misses:
            self.overlay.label(point, text, RED)
