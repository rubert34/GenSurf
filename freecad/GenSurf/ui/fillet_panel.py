"""Panel of Edge Fillet and Surface Fillet: the usual one, with a list of
the places between start and end where the size is given. These, start and
end are named in the 3D view. A click on the edge, or on the fillet itself,
adds a place there."""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from freecad.GenSurf.features.picks import frame, shape_of
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.overlay import BLUE, Overlay, Recomputed
from freecad.GenSurf.ui.picking import from_observer, kind_of, place_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel

_ON = 1e-5   # of its length: an edge this close is part of the run


class MarkedTaskPanel(FeatureTaskPanel):
    """The usual panel, for a feature that names places in the 3D view."""
    overlay = watch = None

    def start(self):
        super().start()
        obj = self.obj
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if self._marks_missing():
            obj.touch()     # opened from a file
            obj.Document.recompute()
        self.refresh()

    def _marks_missing(self):
        """Are there places to name that are not known yet?"""
        obj = self.obj
        return not obj.Proxy.marks and any(
            getattr(obj, name, 0.0) for name in ("ShortAtStart",
                                                 "ShortAtEnd"))

    def refresh(self):
        self.overlay.clear()
        place = place_of(self.obj)
        for point, words in self.obj.Proxy.marks:
            self.overlay.label(place.multVec(point), words, BLUE)

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()


class FilletTaskPanel(MarkedTaskPanel):
    def __init__(self, obj, created=False):
        super().__init__(obj, created)
        layout = self.form.layout()
        layout.insertWidget(layout.indexOf(self.notes), self.stops)
        self._list()

    def _add_rows(self, _layout):
        self.stops = QtWidgets.QGroupBox("In between")
        column = QtWidgets.QVBoxLayout(self.stops)
        self.table = QtWidgets.QTableWidget(0, 2)
        header = self.table.horizontalHeader()
        header.setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); padding: 2px; }")
        header.setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        self.table.setMaximumHeight(160)
        column.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        for text, action, tip in (
                ("Add", self._add, "Add a place in the widest gap. Or click "
                 "on the edge, or on the fillet, where it goes"),
                ("Remove", self._remove, "Remove the chosen place")):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, a=action: a())
            row.addWidget(button)
        column.addLayout(row)

    # -- the list --------------------------------------------------------

    def _rows(self):
        return sorted(zip(self.obj.StopAt, self.obj.StopSizes))

    def _store(self, rows, list_again=True):
        rows = sorted(rows)
        self.obj.StopAt = [at for at, _size in rows]
        self.obj.StopSizes = [size for _at, size in rows]
        self.obj.Document.recompute()
        self._tell()
        if list_again:   # once the field that was typed in is done
            QtCore.QTimer.singleShot(0, self._list)

    def _list(self):
        rows = self._rows()
        self.table.setHorizontalHeaderLabels(
            ["Place (%)", self.obj.Size])
        self.table.setRowCount(len(rows))
        for number, (at, size) in enumerate(rows):
            length = App.Units.Quantity(size, App.Units.Length)
            for column, value in enumerate((at, length)):
                self.table.setCellWidget(number, column, number_field(
                    value, lambda new, r=number, c=column:
                    self._enter(r, c, new), lowest=0.001,
                    highest=1e9 if column else 99.99))

    def _enter(self, number, column, value):
        rows = [list(row) for row in self._rows()]
        rows[number][column] = value
        self._store(rows, sorted(rows) != rows)

    def _add(self, at=None):
        rows = self._rows()
        if at is None:
            known = [0.0, *(place for place, _size in rows), 100.0]
            gap, start = max((b - a, a) for a, b in zip(known, known[1:]))
            at = start + gap / 2
        at = min(max(round(at, 2), 0.01), 99.99)
        size = self.obj.Proxy.size_at(self.obj, at / 100.0)
        self._store(rows + [(at, round(size, 3))])

    def _remove(self):
        rows = self._rows()
        number = self.table.currentRow()
        if rows:
            del rows[number if 0 <= number < len(rows) else -1]
            self._store(rows)

    # -- clicks ----------------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        if self._changing():
            picked, name = from_observer(doc_name, obj_name, sub)
            at = None if picked is None else self._place(picked, name, pos)
            if at is not None:
                Gui.Selection.clearSelection()
                self._add(100.0 * at)
                return
        super().addSelection(doc_name, obj_name, sub, pos)

    def _place(self, picked, sub, pos):
        """The share of the length where the fillet, or its edge, was
        clicked; None if something else was."""
        runs = self.obj.Proxy.runs
        if not runs:
            return None
        inwards = place_of(self.obj).inverse()
        if picked is not self.obj:
            if not sub or kind_of(picked, sub) != "Edge":
                return None
            edge = shape_of(picked, sub)
            middle = inwards.multVec(frame(picked).multVec(
                edge.valueAt(sum(edge.ParameterRange) / 2)))
            if all(run.near(middle)[0] > _ON * run.length for run in runs):
                return None
        place = inwards.multVec(App.Vector(*pos))
        return min(run.near(place) for run in runs)[1]

    # -- what shows ------------------------------------------------------

    def _marks_missing(self):
        return self._changing() and not self.obj.Proxy.runs or \
            super()._marks_missing()

    def _changing(self):
        return self.obj.Along == "Changing" and \
            "Along" not in self.obj.Proxy.unused(self.obj)

    def _hide_unused(self):
        super()._hide_unused()
        changing = self._changing()
        self.stops.setVisible(changing)
        for label in self._params.findChildren(QtWidgets.QLabel):
            size = label.text().removeprefix("Start ")
            if size in ("Radius", "Width"):   # not at the end, then
                label.setText(f"Start {size}" if changing else size)

    def _changed(self, name):
        super()._changed(name)
        if name == "Size":
            self._list()
