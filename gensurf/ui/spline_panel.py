"""Spline table panel.

One table, a row per point: Point | Tangent | Tension.

Points: every vertex or point picked in the 3D view is added after the
selected row, before it, or in its place (the three buttons under the
table); with no row selected it goes at the end.

Tangents: select a row and press "Pick" (or double-click its Tangent
cell), then pick a line, a curve or a face. A line gives its direction,
a curve its own tangent where it passes the point. At a face the spline
leaves at a right angle, or runs along it with "Along face" (shown for
such a tangent only). X, Y, Z and three typed numbers need no geometry.
Tension scales the tangent (1 is natural, larger holds the direction
longer); "Reverse" flips it.

The projection face and Closed sit below the table. Everything recomputes live.
"""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui, QtWidgets

from gensurf.features import spline as model
from gensurf.ui.task_panels import (error_text, is_apply, issues_text,
                                    standard_buttons)

AFTER, BEFORE, REPLACE = "after", "before", "replace"
AXES = (("X", (1, 0, 0)), ("Y", (0, 1, 0)), ("Z", (0, 0, 1)))
# FreeCAD's themes make every button at least 50 to 90 wide, which makes
# the panel wider than a narrow task pane: here a button fits its text
_COMPACT = "QPushButton { min-width: 0px; padding: 3px 8px; }"
# a chosen option must read at a glance: accent fill
_CHOICE = ("QPushButton:checked { background: palette(highlight); "
           "color: palette(highlighted-text); }")
# "none" in the Tangent column is muted (PySide2 and PySide6 spellings)
_MUTED_ROLE = getattr(QtGui.QPalette, "ColorRole", QtGui.QPalette).PlaceholderText

_PROMPTS = {
    "point": "Pick points in order: vertices or points.",
    "support": "Pick the face to project the points onto.",
}


def _pick_label(linked, sub):
    return f"{linked.Label}.{sub}" if sub else linked.Label


def _button(text, tip, clicked, choice=False):
    """A push button; `choice`: one that stays lit while it is on."""
    b = QtWidgets.QPushButton(text)
    b.setToolTip(tip)
    if choice:
        b.setCheckable(True)
    b.setStyleSheet(_COMPACT + (_CHOICE if choice else ""))
    b.clicked.connect(clicked)
    return b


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
        layout.setContentsMargins(6, 5, 6, 2)
        layout.setSpacing(6)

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
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        layout.addWidget(self.table)

        # one click each, no drop-down; the labels share a column
        grid = QtWidgets.QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(5)
        for row, (text, line) in enumerate((
                ("New point", self._point_row()),
                ("Tangent", self._direction_row()),
                ("", self._tangent_row()))):
            grid.addWidget(QtWidgets.QLabel(text), row, 0)
            grid.addLayout(line, row, 1)
        layout.addLayout(grid)

        self.closed = QtWidgets.QCheckBox("Closed loop")
        self.closed.setToolTip(
            "Join the last point back to the first with a smooth "
            "(periodic) curve.")
        self.closed.setChecked(bool(obj.CloseSpline))
        self.closed.toggled.connect(self._set_closed)
        line = QtWidgets.QHBoxLayout()
        line.addWidget(self.closed)
        line.addSpacing(8)
        line.addWidget(QtWidgets.QLabel("Project points onto"))
        self.support_label = QtWidgets.QLabel("")
        self.support_label.setToolTip(
            "The points are moved onto this face (optional). Between "
            "them the curve may leave it.")
        self.support_label.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                         QtWidgets.QSizePolicy.Preferred)
        self.support_label.setMinimumWidth(34)  # "none"; a name may be cut
        line.addWidget(self.support_label, 1)
        for text, tip, cb in (
                ("Set face", "Then pick the face the points are "
                 "projected onto.", self._arm_support),
                ("Clear", "Keep the points where they are.",
                 self._clear_support)):
            line.addWidget(_button(text, tip, cb))
        layout.addLayout(line)

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        layout.addStretch()

        Gui.Selection.clearSelection()
        Gui.Selection.addObserver(self)
        self.table.itemSelectionChanged.connect(self._sync_row)
        self.refresh()
        self._set_mode("point")

    def _point_row(self):
        """Where a picked point goes, and Remove."""
        line = QtWidgets.QHBoxLayout()
        self.placement_buttons = {}
        group = QtWidgets.QButtonGroup(self.form)
        group.setExclusive(True)
        for key, text, tip in (
                (AFTER, "After", "A picked point is added after the "
                 "selected row (at the end if no row is selected)."),
                (BEFORE, "Before", "A picked point is added before the "
                 "selected row."),
                (REPLACE, "Replace", "A picked point takes the place of "
                 "the selected row's point; its tangent stays.")):
            b = _button(text, tip, lambda _=False, k=key:
                        self._set_placement(k), choice=True)
            b.setChecked(key == self.placement)
            group.addButton(b)
            line.addWidget(b)
            self.placement_buttons[key] = b
        line.addStretch()
        line.addWidget(_button(
            "Remove", "Remove the selected point and its tangent.",
            self._remove_point))
        return line

    def _direction_row(self):
        """The selected point's tangent: picked in the 3D view, X, Y, Z
        or three typed numbers."""
        line = QtWidgets.QHBoxLayout()
        line.setSpacing(5)
        line.addWidget(_button(
            "Pick", "Then pick a line, a curve or a face for the selected "
            "point's tangent (or double-click its Tangent cell).",
            self._arm_tangent))
        self.axis_buttons = {}
        for name, axis in AXES:
            b = _button(name, "The selected point's tangent runs along "
                        f"{name}.", lambda _=False, a=axis:
                        self._set_direction(App.Vector(*a)), choice=True)
            line.addWidget(b)
            self.axis_buttons[axis] = b
        self.direction = QtWidgets.QLineEdit()
        self.direction.setPlaceholderText("x, y, z")
        self.direction.setMinimumWidth(70)
        self.direction.setToolTip(
            "Type the selected point's tangent as three numbers, such as "
            "1, 0.5, 0, and press Return. Only the direction counts; its "
            "strength is the Tension.")
        self.direction.editingFinished.connect(self._direction_typed)
        line.addWidget(self.direction, 1)
        return line

    def _tangent_row(self):
        """Reverse, Clear and, for a tangent from a face, Along face. Its
        space is kept, so nothing moves when it appears."""
        line = QtWidgets.QHBoxLayout()
        line.setSpacing(5)
        line.addWidget(_button("Reverse", "Flip the selected point's "
                               "tangent.", self._reverse_tangent))
        line.addWidget(_button("Clear", "Remove the selected point's "
                               "tangent.", self._clear_tangent))
        self.along = _button(
            "Along face", "On: the spline runs along the face, in the "
            "direction closest to the one it takes by itself. Off: it "
            "leaves at a right angle to the face.",
            self._set_along, choice=True)
        policy = self.along.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.along.setSizePolicy(policy)
        line.addWidget(self.along)
        line.addStretch()
        return line

    def _sync_row(self):
        """The tangent rows show the selected point."""
        r = self._selected_row()
        tangent = None if r is None else \
            model.tangent_entries(self.obj).get(r)
        typed = tangent is not None and tangent.typed
        for axis, b in self.axis_buttons.items():
            b.setChecked(typed and
                         (tangent.source - App.Vector(*axis)).Length < 1e-9)
        self.direction.setText(
            model.direction_text(tangent.source) if typed else "")
        self.along.setVisible(model.on_face(tangent))
        self.along.setChecked(tangent is not None and tangent.along)

    # -- state and prompts -------------------------------------------------

    def _set_mode(self, mode, row=None):
        self.mode = mode
        self.tangent_row = row if mode == "tangent" else None
        self._show_hint()

    def _show_hint(self, message=""):
        if self.mode == "tangent" and self.tangent_row is not None:
            prompt = ("Pick a line, a curve or a face for the tangent at "
                      f"point {self.tangent_row + 1}.")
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
            tension = tangent.tension
            text = model.direction_text(tangent.source) if tangent.typed \
                else _pick_label(*tangent.source)
            if tangent.along:
                text += " (along)"
            if tension < 0:
                text += " (reversed)"
            self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(text))
            spin = QtWidgets.QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setSingleStep(0.1)
            spin.setRange(0.05, 20.0)
            spin.setValue(abs(tension))
            spin.setMaximumHeight(23)  # inside its row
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
        self._fit_table()
        self._sync_row()

    def _fit_table(self):
        """As high as its rows, from 4 to 8 of them: a task pane is
        short, and an empty table would push the buttons out of it."""
        rows = min(max(self.table.rowCount(), 4), 8)
        self.table.setFixedHeight(
            self.table.horizontalHeader().sizeHint().height()
            + rows * self.table.verticalHeader().defaultSectionSize()
            + 2 * self.table.frameWidth() + 2)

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

    def _set_direction(self, direction):
        r = self._need_row()
        if r is None:
            self._sync_row()  # the clicked button must not stay lit
            return
        model.set_direction(self.obj, r, direction)
        self._set_mode("point")
        self._changed(select=r)

    def _direction_typed(self):
        r = self._selected_row()
        text = self.direction.text().strip()
        tangent = None if r is None else \
            model.tangent_entries(self.obj).get(r)
        shown = model.direction_text(tangent.source) \
            if tangent is not None and tangent.typed else ""
        if text == shown:  # only passed through the field
            return
        if not text:
            self._clear_tangent()
            return
        try:
            direction = model.read_direction(text)
        except Exception as err:
            self._show_hint(error_text(err))
            return
        self._set_direction(direction)

    def _set_along(self, along):
        r = self._need_row()
        if r is not None:
            model.set_along(self.obj, r, along)
            self._changed(select=r)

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
