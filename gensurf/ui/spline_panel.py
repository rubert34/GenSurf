"""Spline table panel.

One table, a row per point: Point | Tangent | Tension.

Points: every vertex or point picked in the 3D view is added after the
selected row, before it, or in its place (the three buttons under the
table); with no row selected it goes at the end.

Tangents: select a row and press "Set tangent" (or double-click its
Tangent cell), then pick a line, a curve or a planar face. A line gives
its direction, a curve its own tangent where it passes the point, a
plane its normal. Tension scales the tangent (1 is natural, larger holds
the direction longer); "Reverse" flips it.

Support and Closed sit below the table. Everything recomputes live.
"""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui, QtWidgets

from gensurf.features import spline as model
from gensurf.ui.task_panels import (error_text, is_apply, issues_text,
                                    standard_buttons)

AFTER, BEFORE, REPLACE = "after", "before", "replace"
# "none" in the Tangent column is muted (PySide2 and PySide6 spellings)
_MUTED_ROLE = getattr(QtGui.QPalette, "ColorRole", QtGui.QPalette).PlaceholderText

_PROMPTS = {
    "point": "Pick points in order: vertices or points.",
    "support": "Pick the support face.",
}


def _pick_label(linked, sub):
    return f"{linked.Label}.{sub}" if sub else linked.Label


class SplineTaskPanel:
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        if not created:  # dialog session = one transaction (see task_panels)
            obj.Document.openTransaction(f"Edit {obj.Label}")
        self.mode = "point"      # "point" | "tangent" | "support"
        self.tangent_row = None  # the row a tangent pick goes to
        self.placement = AFTER

        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(obj.Label or obj.Name)
        layout = QtWidgets.QVBoxLayout(self.form)

        box = QtWidgets.QGroupBox("Points")
        v = QtWidgets.QVBoxLayout(box)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Point", "Tangent", "Tension"])
        self.table.horizontalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); padding: 2px; }")
        self.table.verticalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); }")
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        self.table.setMinimumHeight(150)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        v.addWidget(self.table)

        # where a picked point goes: one click, no drop-down
        line = QtWidgets.QHBoxLayout()
        line.addWidget(QtWidgets.QLabel("New point"))
        self.placement_buttons = {}
        group = QtWidgets.QButtonGroup(box)
        group.setExclusive(True)
        for key, text, tip in (
                (AFTER, "After", "A picked point is added after the "
                 "selected row (at the end if no row is selected)."),
                (BEFORE, "Before", "A picked point is added before the "
                 "selected row."),
                (REPLACE, "Replace", "A picked point takes the place of "
                 "the selected row's point; its tangent stays.")):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            # the chosen placement must read at a glance: accent fill
            b.setStyleSheet("QPushButton:checked { background: "
                            "palette(highlight); color: "
                            "palette(highlighted-text); }")
            b.setChecked(key == self.placement)
            b.clicked.connect(lambda _=False, k=key: self._set_placement(k))
            group.addButton(b)
            line.addWidget(b)
            self.placement_buttons[key] = b
        line.addStretch()
        v.addLayout(line)

        line = QtWidgets.QHBoxLayout()
        for text, tip, cb in (
                ("Remove point", "Remove the selected point and its "
                 "tangent.", self._remove_point),
                ("Set tangent", "Then pick a line, a curve or a planar "
                 "face for the selected point's tangent (or double-click "
                 "its Tangent cell).", self._arm_tangent),
                ("Reverse", "Flip the selected point's tangent.",
                 self._reverse_tangent),
                ("Clear tangent", "Remove the selected point's tangent.",
                 self._clear_tangent)):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(cb)
            line.addWidget(b)
        v.addLayout(line)
        layout.addWidget(box)

        line = QtWidgets.QHBoxLayout()
        line.addWidget(QtWidgets.QLabel("Support"))
        self.support_label = QtWidgets.QLabel("")
        self.support_label.setToolTip(
            "Points are projected onto this face (optional).")
        line.addWidget(self.support_label, 1)
        for text, tip, cb in (
                ("Set support", "Then pick the face the points are "
                 "projected onto.", self._arm_support),
                ("Clear", "No support.", self._clear_support)):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(cb)
            line.addWidget(b)
        layout.addLayout(line)

        self.closed = QtWidgets.QCheckBox("Closed loop")
        self.closed.setToolTip(
            "Join the last point back to the first with a smooth "
            "(periodic) curve.")
        self.closed.setChecked(bool(obj.CloseSpline))
        self.closed.toggled.connect(self._set_closed)
        layout.addWidget(self.closed)

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        layout.addStretch()

        Gui.Selection.clearSelection()
        Gui.Selection.addObserver(self)
        self.refresh()
        self._set_mode("point")

    # -- state and prompts -------------------------------------------------

    def _set_mode(self, mode, row=None):
        self.mode = mode
        self.tangent_row = row if mode == "tangent" else None
        self._show_hint()

    def _show_hint(self, message=""):
        if self.mode == "tangent" and self.tangent_row is not None:
            prompt = ("Pick a line, a curve or a planar face for the "
                      f"tangent at point {self.tangent_row + 1}.")
        else:
            prompt = _PROMPTS.get(self.mode, "")
        parts = (message, prompt, issues_text(self.obj))
        self.hint.setText("\n".join(p for p in parts if p))

    def _set_placement(self, key):
        self.placement = key
        if self.mode != "point":
            self._set_mode("point")

    def _selected_row(self):
        r = self.table.currentRow()
        return r if 0 <= r < self.table.rowCount() else None

    def _need_row(self):
        r = self._selected_row()
        if r is None:
            self._show_hint("Select a point row first.")
        return r

    def _recompute(self):
        try:
            self.obj.Document.recompute()
        except Exception as err:
            self.hint.setText(error_text(err))
            return
        self._show_hint()

    def _changed(self, select=None):
        self._recompute()
        self.refresh()
        if select is not None and 0 <= select < self.table.rowCount():
            self.table.selectRow(select)

    # -- table -------------------------------------------------------------

    def refresh(self):
        points = model.point_entries(self.obj)
        tangents = model.tangent_entries(self.obj)
        self.table.setRowCount(len(points))
        for r, (linked, sub) in enumerate(points):
            self.table.setItem(r, 0, QtWidgets.QTableWidgetItem(
                _pick_label(linked, sub)))
            tangent = tangents.get(r)
            if tangent is None:
                item = QtWidgets.QTableWidgetItem("none")
                item.setForeground(self.table.palette().brush(_MUTED_ROLE))
                self.table.setItem(r, 1, item)
                self.table.removeCellWidget(r, 2)
                continue
            (ref, ref_sub), tension = tangent
            text = _pick_label(ref, ref_sub)
            if tension < 0:
                text += " (reversed)"
            self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(text))
            spin = QtWidgets.QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setSingleStep(0.1)
            spin.setRange(0.05, 20.0)
            spin.setValue(abs(tension))
            spin.setToolTip("Tension: 1 is natural; larger holds the "
                            "tangent direction longer.")
            spin.valueChanged.connect(
                lambda value, row=r: self._set_tension(row, value))
            self.table.setCellWidget(r, 2, spin)
        sup = self.obj.Support
        if sup and sup[0] is not None:
            subs = [s for s in (sup[1] or []) if s]
            self.support_label.setText(
                _pick_label(sup[0], subs[0] if subs else ""))
        else:
            self.support_label.setText("none")

    def _cell_double_clicked(self, row, column):
        if column == 1:
            self.table.selectRow(row)
            self._set_mode("tangent", row)

    # -- actions -----------------------------------------------------------

    def _remove_point(self):
        r = self._need_row()
        if r is None:
            return
        model.remove_point(self.obj, r)
        self._set_mode("point")
        self._changed(select=min(r, self.table.rowCount() - 2))

    def _arm_tangent(self):
        r = self._need_row()
        if r is not None:
            self._set_mode("tangent", r)

    def _reverse_tangent(self):
        r = self._need_row()
        if r is None:
            return
        if r not in model.tangent_entries(self.obj):
            self._show_hint("This point has no tangent to reverse.")
            return
        model.reverse_tangent(self.obj, r)
        self._changed(select=r)

    def _clear_tangent(self):
        r = self._need_row()
        if r is None:
            return
        model.clear_tangent(self.obj, r)
        self._changed(select=r)

    def _set_tension(self, row, value):
        # no refresh here: rebuilding the row would take the spin box's focus
        model.set_tension(self.obj, row, value)
        self._recompute()

    def _arm_support(self):
        self._set_mode("support")

    def _clear_support(self):
        self.obj.Support = None
        self._set_mode("point")
        self._changed(select=self._selected_row())

    def _set_closed(self, value):
        self.obj.CloseSpline = bool(value)
        self._recompute()

    # -- selection observer ------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, _pos):
        picked = App.getDocument(doc_name).getObject(obj_name)
        if picked is None or picked is self.obj:
            return
        try:
            self._handle_pick(picked, sub)
        except Exception as err:
            self.hint.setText(error_text(err))

    @staticmethod
    def _shape_of(picked, sub):
        return picked.Shape.getElement(sub) if sub else picked.Shape

    def _handle_pick(self, picked, sub):
        shape = self._shape_of(picked, sub)
        if self.mode == "tangent":
            ok = shape.ShapeType in ("Edge", "Face") or \
                len(shape.Faces) == 1 or \
                (not shape.Faces and len(shape.Edges) == 1)
            if not ok:
                self._show_hint("That is not a line, a curve or a face.")
                return
            r = self.tangent_row
            model.set_tangent(self.obj, r, (picked, sub))
            self._set_mode("point")
            self._changed(select=r)
            return
        if self.mode == "support":
            if not (shape.ShapeType == "Face" or len(shape.Faces) == 1):
                self._show_hint("Pick a face.")
                return
            self.obj.Support = (picked, [sub] if sub else [""])
            self._set_mode("point")
            self._changed(select=self._selected_row())
            return

        # a point
        if shape.ShapeType != "Vertex" and len(shape.Vertexes) != 1:
            self._show_hint("Pick a vertex or a point.")
            return
        r = self._selected_row()
        count = self.table.rowCount()
        if self.placement == REPLACE:
            if r is None:
                self._show_hint("Select the row whose point to replace.")
                return
            model.replace_point(self.obj, r, (picked, sub))
            self._changed(select=r)
        elif self.placement == BEFORE and r is not None:
            model.insert_point(self.obj, r, (picked, sub))
            self._changed(select=r + 1)  # the next pick goes before it too
        else:
            index = count if r is None else r + 1
            model.insert_point(self.obj, index, (picked, sub))
            self._changed(select=index)

    # -- dialog lifecycle --------------------------------------------------

    def getStandardButtons(self):
        return standard_buttons()

    def clicked(self, button):
        if is_apply(button):
            self._recompute()

    def _cleanup(self):
        Gui.Selection.removeObserver(self)

    def accept(self):
        self._cleanup()
        self._recompute()
        self.obj.Document.commitTransaction()
        Gui.Control.closeDialog()
        return True

    def reject(self):
        self._cleanup()
        doc = self.obj.Document
        doc.abortTransaction()  # removes created / reverts edited
        doc.recompute()
        Gui.Control.closeDialog()
        return True
