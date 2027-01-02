"""Panel of Polyline GS: the usual one, with a list of its points and the
radius at each corner.

A point that is picked goes after the chosen row, or to the end. A radius
typed in the list holds for that corner only; "Same as all" gives it the
common one again."""

import FreeCAD as App
from PySide import QtCore, QtWidgets

from freecad.GenSurf.features import polyline as model
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.picking import from_observer, kind_of, label_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel


class PolylineTaskPanel(FeatureTaskPanel):
    def __init__(self, obj, created=False):
        super().__init__(obj, created)
        self._list()

    def _add_rows(self, layout):
        box = QtWidgets.QGroupBox("Corners")
        column = QtWidgets.QVBoxLayout(box)
        self.table = QtWidgets.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Point", "Radius"])
        for header in (self.table.horizontalHeader(),
                       self.table.verticalHeader()):
            header.setStyleSheet(
                "QHeaderView::section { background: palette(button); "
                "color: palette(button-text); padding: 2px; }")
        self.table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.Stretch)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        self.table.setMaximumHeight(220)
        column.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        for text, action, tip in (
                ("Remove", self._remove, "Remove the chosen point"),
                ("Same as all", self._as_all, "The chosen corner gets the "
                 "radius of all corners again")):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, a=action: a())
            row.addWidget(button)
        column.addLayout(row)
        layout.addWidget(box)

    # -- the list --------------------------------------------------------

    def _list(self, choose=None):
        points = model.point_entries(self.obj)
        own = model.radius_entries(self.obj)
        self.table.setRowCount(len(points))
        ends = () if self.obj.Closed else (0, len(points) - 1)
        for k, pick in enumerate(points):
            self.table.setItem(k, 0, QtWidgets.QTableWidgetItem(
                label_of(*pick)))
            self.table.setItem(k, 1, QtWidgets.QTableWidgetItem("end"))
            if k in ends:
                self.table.removeCellWidget(k, 1)
                continue
            radius = own.get(k + 1, self.obj.Radius.Value)
            field = number_field(
                App.Units.Quantity(radius, App.Units.Length),
                lambda value, row=k: self._enter(row, value), lowest=0.0)
            field.setToolTip("Radius of this corner only"
                             if k + 1 in own else "Radius of all corners. "
                             "A number typed here holds for this one only")
            self.table.setCellWidget(k, 1, field)
        if choose is not None:
            self.table.selectRow(choose)
        field, _button = self._widgets["Points"]
        field.setText(self._describe("Points"))

    def _rebuild(self, choose=None):
        self.obj.Document.recompute()
        self._tell()
        # once the field that was typed in is done
        QtCore.QTimer.singleShot(0, lambda: self._list(choose))

    def _enter(self, row, value):
        model.set_radius(self.obj, row, value)
        self._rebuild(row)

    def _chosen(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def _remove(self):
        row = self._chosen()
        if row is None:
            self.hint.setText("Choose a point in the list first.")
            return
        model.remove_point(self.obj, row)
        self._rebuild()

    def _as_all(self):
        row = self._chosen()
        if row is None:
            self.hint.setText("Choose a corner in the list first.")
            return
        model.set_radius(self.obj, row, None)
        self._rebuild(row)

    # -- what changes it --------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        row = self._chosen()
        if self.armed == "Points" and row is not None:
            picked, name = from_observer(doc_name, obj_name, sub)
            if picked is not None and picked is not self.obj and (
                    not name or kind_of(picked, name) == "Vertex"):
                model.insert_point(self.obj, row + 1, (picked, name))
                self._rebuild(row + 1)
                return
        super().addSelection(doc_name, obj_name, sub, pos)
        self._list()

    def _reset_multi(self, prop):
        model.write_rows(self.obj, [], {})
        super()._reset_multi(prop)
        self._list()

    def _changed(self, name):
        super()._changed(name)
        self._list()
