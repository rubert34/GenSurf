"""Split and Trim panel: the usual one, and the part to keep.

The parts are named in the 3D view while the panel is open. A click on one
keeps it: on the element itself, which is shown for that, whatever input
is being picked. The arrows step through the parts, or for Trim through
their combinations.
"""

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtWidgets

from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.overlay import BLUE, GREY, Overlay, Recomputed
from freecad.GenSurf.ui.picking import from_observer, place_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel
from freecad.GenSurf.words import tr


def _spot(shape):
    """A point on a part, near its middle."""
    return shape.distToShape(Part.Vertex(shape.CenterOfMass))[1][0][0]


class CutTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    # -- the row ------------------------------------------------------------

    def _add_rows(self, layout):
        box = QtWidgets.QGroupBox(tr("Part to keep"))
        row = look.narrow(QtWidgets.QHBoxLayout(box))
        self.count = QtWidgets.QLabel("")
        row.addWidget(self.count, 1)
        self.steps = []
        for text, step in ((tr("Previous"), -1), (tr("Next"), 1)):
            button = look.button(
                text, tr("You can also click the part in the 3D view"),
                lambda s=step: self._step(s))
            row.addWidget(button)
            self.steps.append(button)
        look.same_width(self.steps)
        layout.addWidget(box)

    def _step(self, step):
        self.obj.Proxy.pick_next(self.obj, step)
        self.obj.Document.recompute()

    def _arm(self, prop):
        super()._arm(prop)
        if self._is_multi(prop) and len(self.obj.Proxy.portions) > 1:
            self.hint.setText(tr(
                "Click the part to keep in the 3D view, or another element "
                "to cut with."))

    def refresh(self):
        """Say which part is kept, here and in the 3D view."""
        found, now = self.obj.Proxy.choices(self.obj)
        several = len(found) > 1
        self.count.setText(
            "" if not found else tr("{} of {}", now + 1, len(found))
            if now >= 0
            else tr("none of {}", len(found)))
        for button in self.steps:
            button.setEnabled(several or (now < 0 and bool(found)))
        self.overlay.clear()
        if not several:
            return
        if self.armed and self._is_multi(self.armed):
            self._arm(self.armed)
        place = place_of(self.obj)
        for portion in self.obj.Proxy.portions:
            self.overlay.label(place.multVec(_spot(portion.shape)),
                               "keep" if portion.kept else "remove",
                               BLUE if portion.kept else GREY)

    # -- open and close -------------------------------------------------------

    def start(self):
        super().start()
        obj = self.obj
        self._seen = {}     # name -> visible before
        self._show_elements()
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self._recomputed)
        if not obj.Proxy.portions and not obj.Shape.isNull():
            obj.touch()     # opened from a file: the parts are not known yet
            obj.Document.recompute()
        self.refresh()

    def _recomputed(self):
        self._show_elements()
        self.refresh()

    def _elements(self):
        """The picks that are cut: [(object, sub-element, number)]"""
        link = getattr(self.obj, self.obj.Proxy.HIDE_INPUTS[0]) or []
        links = link if isinstance(link, list) else [link]
        found = [(o, s) for o, subs in links for s in (subs or ("",))]
        return [(o, s, n) for n, (o, s) in enumerate(found)]

    def _show_elements(self):
        for element, _sub, _number in self._elements():
            view = getattr(element, "ViewObject", None)
            if view is not None and element.Name not in self._seen:
                self._seen[element.Name] = view.Visibility
                view.Visibility = True

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()
        for name, visible in getattr(self, "_seen", {}).items():
            element = self.obj.Document.getObject(name)
            if element is not None:
                element.ViewObject.Visibility = visible

    # -- picks ----------------------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        # so that a second click on the same face counts too
        QtCore.QTimer.singleShot(0, Gui.Selection.clearSelection)
        picked, name = from_observer(doc_name, obj_name, sub)
        number = self._number_of(picked, name)
        if number is None or self.armed == "Element" or pos is None:
            super().addSelection(doc_name, obj_name, sub, pos)
            return
        point = Part.Vertex(place_of(self.obj).inverse().multVec(
            App.Vector(*pos)))
        portions = [p for p in self.obj.Proxy.portions
                    if number < 0 or p.element == number]
        if portions:
            self.obj.Proxy.pick(self.obj, min(
                portions, key=lambda p: p.shape.distToShape(point)[0]))
            self.obj.Document.recompute()

    def _number_of(self, picked, name):
        """The number of the cut element that was clicked, -1 for the
        result, None for anything else."""
        if picked is None or not self.obj.Proxy.portions:
            return None
        if picked is self.obj:
            return -1
        for element, sub, number in self._elements():
            if element is picked and sub in ("", name):
                return number
        return None
