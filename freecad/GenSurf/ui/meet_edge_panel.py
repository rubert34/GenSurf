"""Panel of Meet Edge: the usual one, with what was measured before and after
side by side, and the change shown in the 3D view.

While the panel is open the surface as it was is drawn in thin lines, and
made see-through if it is an object of its own. An arrow starts at the
target, which stays, and points into the surface that follows it. A blue
line shows how far the change reaches, a dot where the surface moved most,
and red where the edge misses what was asked for.
"""

import FreeCAD as App
from PySide import QtCore, QtWidgets

from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.overlay import BLUE, GREY, RED, Overlay, Recomputed
from freecad.GenSurf.ui.picking import place_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel
from freecad.GenSurf.words import mark, tr

GREEN = (0.16, 0.55, 0.27)
_FAINT = 75     # % see-through
_TIP = mark(
        "The largest difference along the edge. Curvature: in the direction "
        "where it differs most, as a part of the target's largest curvature")


class MeetEdgeTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    def _add_rows(self, layout):
        """The table of what was measured."""
        self.measured = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(self.measured)
        self.grid.setContentsMargins(0, 4, 0, 4)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(2)
        self.grid.setColumnStretch(0, 1)
        self.measured.setToolTip(look.tip(_TIP))
        layout.addWidget(self.measured)

    def start(self):
        super().start()
        obj = self.obj
        self._seen = None       # (name of the input, how it was drawn)
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if obj.Edge and obj.Target and not obj.Proxy.finding:
            obj.touch()     # opened from a file: not measured yet
            obj.Document.recompute()
            self._tell()
            self._hide_unused()
        self.refresh()

    def _cleanup(self):
        super()._cleanup()
        self._show_input()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()

    # -- the table ------------------------------------------------------------

    def _tell(self):
        super()._tell()
        while self.grid.count():
            gone = self.grid.takeAt(0).widget()
            gone.hide()     # it is only deleted later
            gone.deleteLater()
        table = self.obj.Proxy.table
        self.measured.setVisible(bool(table))
        line = 0
        for name, rows in table:
            for column, text in enumerate((name.capitalize(), tr("Before"),
                                           tr("After"))):
                self._cell(line, column, text, True)
            for what, before, after in rows:
                line += 1
                for column, text in enumerate((what, before, after)):
                    self._cell(line, column, text)
            line += 1

    def _cell(self, line, column, text, head=False):
        label = QtWidgets.QLabel(tr(text))
        if head:
            label.setStyleSheet("font-weight: bold;")
        if column:
            label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.grid.addWidget(label, line, column)

    # -- the 3D view ----------------------------------------------------------

    def refresh(self):
        self.overlay.clear()
        obj = self.obj
        marks = obj.Proxy.marks() if obj.isValid() else None
        if marks is None:
            self._show_input()
            return
        self._fade_input()
        place = place_of(obj)

        def placed(points):
            return [tuple(place.multVec(App.Vector(*p))) for p in points]
        self.overlay.lines([placed(row) for row in marks.before], GREY)
        self.overlay.lines([placed(row) for row in marks.limits], BLUE, 2.0)
        self.overlay.lines([placed(row) for arrow in marks.arrows
                            for row in arrow], GREEN, 3.0)
        self.overlay.lines([placed(row) for row in marks.missed], RED, 5.0)
        point, text = marks.moved
        self.overlay.label(placed([point])[0], text, BLUE)

    def _fade_input(self):
        """The surface as it was, faint, if it is an object of its own."""
        source = self.obj.Edge[0]
        view = getattr(source, "ViewObject", None)
        if view is None or not self.obj.Proxy.hides(self.obj) or \
                not hasattr(view, "Transparency"):
            return
        if self._seen and self._seen[0] != source.Name:
            self._show_input()
        if self._seen is None:
            self._seen = source.Name, view.Transparency
            view.Transparency = max(view.Transparency, _FAINT)

    def _show_input(self):
        if getattr(self, "_seen", None) is None:
            return
        name, before = self._seen
        self._seen = None
        source = self.obj.Document.getObject(name)
        if source is not None:
            source.ViewObject.Transparency = before
