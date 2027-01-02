"""Panel of the sweeps: the usual one, with a list of places between start
and end for each value that changes along the rail. What the values are at
these places, at the start and at the end is written there in the 3D view.
A click on the rail, or on the sweep itself, adds a place."""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from freecad.GenSurf.features.changing import parts
from freecad.GenSurf.features.picks import frame, shape_of
from freecad.GenSurf.ui.fillet_panel import MarkedTaskPanel
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.picking import from_observer, kind_of, place_of

_SEEN = 6    # places that are shown before the list scrolls
_ON = 1e-5   # of its size: an edge this close is part of the rail


class Places(QtWidgets.QGroupBox):
    """The places between start and end where one value is given."""

    def __init__(self, panel, name, title):
        super().__init__(f"{title} in between")
        self.panel, self.obj = panel, panel.obj
        self.name, self.title, self.parts = name, title, parts(name)
        self.unit = getattr(getattr(self.obj, name), "Unit", None)
        column = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTableWidget(0, 2)
        header = self.table.horizontalHeader()
        header.setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); padding: 2px; }")
        header.setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setHorizontalHeaderLabels(["Place (%)", title])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        column.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        for text, action, tip in (
                ("Add", self.add, "Add a place in the widest gap. Or click "
                 "on the rail, or on the sweep, where it goes"),
                ("Remove", self.remove, "Remove the chosen place")):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, a=action: a())
            row.addWidget(button)
        column.addLayout(row)
        self.list()

    def rows(self):
        return sorted(zip(getattr(self.obj, self.parts["at"]),
                          getattr(self.obj, self.parts["values"])))

    def _store(self, rows, list_again=True):
        rows = sorted(rows)
        setattr(self.obj, self.parts["at"], [at for at, _value in rows])
        setattr(self.obj, self.parts["values"], [v for _at, v in rows])
        self.panel.places_changed(self)
        if list_again:   # once the field that was typed in is done
            QtCore.QTimer.singleShot(0, self.list)

    def list(self):
        rows, header = self.rows(), self.table.horizontalHeader()
        self.table.setRowCount(len(rows))
        for number, (at, value) in enumerate(rows):
            if self.unit is not None:
                value = App.Units.Quantity(value, self.unit)
            for column, shown in enumerate((at, value)):
                limits = {} if column else {"lowest": 0.01,
                                            "highest": 99.99}
                self.table.setCellWidget(number, column, number_field(
                    shown, lambda new, r=number, c=column:
                    self._enter(r, c, new), **limits))
        # as high as it has to be
        self.table.setVisible(bool(rows))
        self.table.setFixedHeight(4 + header.sizeHint().height() + sum(
            self.table.rowHeight(i) for i in range(min(len(rows), _SEEN))))

    def _enter(self, number, column, value):
        rows = [list(row) for row in self.rows()]
        rows[number][column] = value
        self._store(rows, sorted(rows) != rows)

    def add(self, share=None):
        rows = self.rows()
        if share is None:
            known = [0.0, *(place for place, _value in rows), 100.0]
            gap, start = max((b - a, a) for a, b in zip(known, known[1:]))
            share = (start + gap / 2) / 100.0
        at = min(max(round(100.0 * share, 2), 0.01), 99.99)
        value = self.obj.Proxy.value_at(self.obj, self.name, at / 100.0)
        self._store(rows + [(at, round(value, 3))])

    def remove(self):
        rows = self.rows()
        number = self.table.currentRow()
        if rows:
            del rows[number if 0 <= number < len(rows) else -1]
            self._store(rows)


class ChangingTaskPanel(MarkedTaskPanel):
    def __init__(self, obj, created=False):
        super().__init__(obj, created)
        layout = self.form.layout()
        for places in self.places.values():
            layout.insertWidget(layout.indexOf(self.notes), places)

    def _add_rows(self, _layout):
        self.places = {name: Places(self, name, title) for name, title
                       in self.obj.Proxy.CHANGE.titles.items()}
        self.latest = None    # where a click adds a place

    def places_changed(self, places):
        """The list of a value was changed."""
        self.latest = places.name
        self.obj.Document.recompute()
        self._tell()

    # -- clicks ----------------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        listed = self.obj.Proxy.listed(self.obj)
        if listed and self.obj.Proxy.values is not None:
            picked, name = from_observer(doc_name, obj_name, sub)
            share = None if picked is None else \
                self._share(picked, name, pos)
            if share is not None:
                Gui.Selection.clearSelection()
                self.places[self.latest if self.latest in listed
                            else listed[0]].add(share)
                return
        super().addSelection(doc_name, obj_name, sub, pos)

    def _share(self, picked, sub, pos):
        """The share of the length of the rail where it, or the sweep, was
        clicked; None if something else was."""
        near = self.obj.Proxy.values.near
        inwards = place_of(self.obj).inverse()
        if picked is not self.obj:
            if not sub or kind_of(picked, sub) != "Edge":
                return None
            edge = shape_of(picked, sub)
            middle = inwards.multVec(frame(picked).multVec(
                edge.valueAt(sum(edge.ParameterRange) / 2)))
            if near(middle)[0] > _ON * edge.Length:
                return None
        return near(inwards.multVec(App.Vector(*pos)))[1]

    # -- what shows ------------------------------------------------------

    def _marks_missing(self):
        proxy = self.obj.Proxy
        return proxy.values is None and proxy.changes(
            self.obj, *proxy.CHANGE.titles)

    def _hide_unused(self):
        super()._hide_unused()
        listed = self.obj.Proxy.listed(self.obj)
        labels = self.obj.Proxy.CHANGE.titles
        for name, places in self.places.items():
            places.setVisible(name in listed)
        if self._params is None:
            return
        for label in self._params.findChildren(QtWidgets.QLabel):
            for name, title in labels.items():
                if label.text().removesuffix(" at the start") == title:
                    label.setText(f"{title} at the start"
                                  if name in listed else title)

    def _changed(self, name):
        super()._changed(name)
        for value, places in self.places.items():
            if name == places.parts["change"]:
                self.latest = value
                self._params.show_values()   # it may bring its end value
