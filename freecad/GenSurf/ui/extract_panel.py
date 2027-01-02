"""Extract table panel.

One table: Element | Propagation | Threshold. "Add" arms picking:
every 3D click appends a row — and because FreeCAD's native box element
selection (Edit > Box element selection) emits one selection event per
captured element, sweeping a box while Add is armed bulk-fills the
table. Polygon / freehand capture needs a dedicated viewport event layer
and is not implemented yet.
"""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtWidgets

from freecad.GenSurf.features.extract import PROPAGATION
from freecad.GenSurf.features.picks import shape_of
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.picking import from_observer, label_of
from freecad.GenSurf.ui.task_panels import (
    Panel, build_params_box, issues_text)


class ExtractTaskPanel(Panel):
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        self.adding = False

        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(obj.Label or obj.Name)
        layout = QtWidgets.QVBoxLayout(self.form)

        box = QtWidgets.QGroupBox("Elements to extract")
        v = QtWidgets.QVBoxLayout(box)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            ["Element", "Propagation", "Threshold"])
        self.table.horizontalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); padding: 2px; }")
        self.table.verticalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); }")
        self.table.horizontalHeader().setSectionResizeMode(
            0, QtWidgets.QHeaderView.Stretch)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        self.table.setMinimumHeight(140)
        v.addWidget(self.table)

        row = QtWidgets.QHBoxLayout()
        for label, cb in (("Add", self._arm),
                          ("Remove", self._remove),
                          ("Box select", self._box_select)):
            b = QtWidgets.QPushButton(label)
            b.clicked.connect(cb)
            row.addWidget(b)
        v.addLayout(row)
        layout.addWidget(box)

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)

        params = build_params_box(obj, set(),
                                  lambda m: self.hint.setText(m),
                                  lambda _name: self._tell())
        if params is not None:
            layout.addWidget(params)
        self.notes = QtWidgets.QLabel("")
        self.notes.setWordWrap(True)
        layout.addWidget(self.notes)
        layout.addWidget(self.hint)
        layout.addStretch()

        self.refresh()
        self._tell()
        self._arm()

    # -- actions -----------------------------------------------------------

    def _arm(self):
        self.adding = True
        self.hint.setText(
            "Click faces/edges to add rows — or sweep a box with "
            "'Box select' to trap many at once.")

    def _box_select(self):
        self._arm()
        try:
            Gui.runCommand("Std_BoxElementSelection")
        except Exception:
            self.hint.setText(
                "Box element selection unavailable — use Edit menu > "
                "Box element selection.")

    def _remove(self):
        r = self.table.currentRow()
        rows = self._rows()
        if 0 <= r < len(rows):
            del rows[r]
            self._write_rows(rows)
            for prop in ("Propagations", "Thresholds"):
                vals = list(getattr(self.obj, prop) or [])
                if r < len(vals):
                    del vals[r]
                setattr(self.obj, prop, vals)
            self._recompute()
            self.refresh()

    # -- model -------------------------------------------------------------

    def _rows(self):
        out = []
        for linked, subs in (self.obj.Elements or []):
            for sub in (subs if subs else ("",)):
                out.append((linked, sub))
        return out

    def _write_rows(self, rows):
        self.obj.Elements = [(o, [s] if s else [""]) for o, s in rows]

    def _recompute(self):
        super()._recompute()
        self._tell()

    def _tell(self):
        """What was wrong at the last recompute."""
        text = issues_text(self.obj)
        self.notes.setText(text)
        self.notes.setVisible(bool(text))

    def _set_row_int(self, prop, row, value, default):
        vals = list(getattr(self.obj, prop) or [])
        n = self.table.rowCount()
        vals = (vals + [default] * n)[:n]
        vals[row] = value
        setattr(self.obj, prop, vals)
        self._recompute()

    def refresh(self):
        rows = self._rows()
        props = list(self.obj.Propagations or [])
        thrs = list(self.obj.Thresholds or [])
        self.table.setRowCount(len(rows))
        for r, (linked, sub) in enumerate(rows):
            self.table.setItem(r, 0, QtWidgets.QTableWidgetItem(
                label_of(linked, sub)))
            combo = QtWidgets.QComboBox()
            combo.addItems(list(PROPAGATION))
            combo.setCurrentIndex(props[r] if r < len(props) else 0)
            combo.currentIndexChanged.connect(
                lambda v, row=r: self._set_row_int(
                    "Propagations", row, int(v), 0))
            self.table.setCellWidget(r, 1, combo)
            spin = number_field(
                App.Units.Quantity(
                    thrs[r] if r < len(thrs) and thrs[r] > 0 else 0.5,
                    App.Units.Angle),
                lambda v, row=r: self._set_row_float(row, v),
                lowest=0.01, highest=90.0, step=0.5)
            self.table.setCellWidget(r, 2, spin)

    def _set_row_float(self, row, value):
        vals = list(self.obj.Thresholds or [])
        n = self.table.rowCount()
        vals = (vals + [0.5] * n)[:n]
        vals[row] = value
        self.obj.Thresholds = vals
        self._recompute()

    # -- selection observer ------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, _pos):
        if not self.adding or not sub:
            return
        picked, sub = from_observer(doc_name, obj_name, sub)
        if picked is None or picked is self.obj:
            return
        try:
            shape = shape_of(picked, sub)
        except Exception:
            return
        if shape.ShapeType not in ("Face", "Edge"):
            self.hint.setText("pick faces or edges")
            return
        rows = self._rows()
        if any(o is picked and s == sub for o, s in rows):
            return  # already listed
        rows.append((picked, sub))
        self._write_rows(rows)
        self._recompute()
        self.refresh()
