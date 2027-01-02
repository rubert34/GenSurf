"""Panel of Polyline GS: the usual one, with a list of its points and the
radius at each corner.

A point that is picked goes after the chosen row, or to the end. A radius
typed in the list holds for that corner only; "Same as all" gives it the
common one again."""

import FreeCAD as App
from PySide import QtCore, QtWidgets

from freecad.GenSurf.features import polyline as model
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.picking import from_observer, kind_of, label_of
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel
from freecad.GenSurf.words import tr


class PolylineTaskPanel(FeatureTaskPanel):
    def __init__(self, obj, created=False):
        super().__init__(obj, created)
        self._list()

    def _add_rows(self, layout):
        box = QtWidgets.QGroupBox(tr("Corners"))
        column = look.narrow(QtWidgets.QVBoxLayout(box))
        self.table = look.table((tr("Point"), tr("Radius")))
        column.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        for text, action, tip in (
                (tr("Remove"), self._remove, tr("Remove the chosen point")),
                (tr("Same as all"), self._as_all, tr(
                    "The chosen corner gets the radius of all corners "
                    "again"))):
            row.addWidget(look.button(text, tip, action), 1)
        column.addLayout(row)
        layout.addWidget(box)

    # -- the list --------------------------------------------------------

    def _list(self, choose=None):
        points = model.point_entries(self.obj)
        own = model.radius_entries(self.obj)
        self.table.setRowCount(len(points))
        ends = () if self.obj.Closed else (0, len(points) - 1)
        for k, pick in enumerate(points):
            self.table.setItem(k, 0, look.cell(label_of(*pick)))
            self.table.setItem(k, 1, QtWidgets.QTableWidgetItem(tr("end")))
            if k in ends:
                self.table.removeCellWidget(k, 1)
                continue
            radius = own.get(k + 1, self.obj.Radius.Value)
            field = number_field(
                App.Units.Quantity(radius, App.Units.Length),
                lambda value, row=k: self._enter(row, value), lowest=0.0)
            field.setToolTip(look.tip(
                tr("Radius of this corner only") if k + 1 in own else
                tr("Radius of all corners. A number typed here holds for "
                   "this one only")))
            self.table.setCellWidget(k, 1, field)
        if choose is not None:
            self.table.selectRow(choose)
        look.fit(self.table, least=2, most=8)
        self._show_pick("Points")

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
            self.hint.setText(tr("Choose a point in the list first."))
            return
        model.remove_point(self.obj, row)
        self._rebuild()

    def _as_all(self):
        row = self._chosen()
        if row is None:
            self.hint.setText(tr("Choose a corner in the list first."))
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

    def _clear(self, prop):
        model.write_rows(self.obj, [], {})
        super()._clear(prop)
        self._list()

    def _changed(self, name):
        super()._changed(name)
        self._list()
