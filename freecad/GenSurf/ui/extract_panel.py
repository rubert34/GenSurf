"""Extract table panel.

One table: Element | Propagation | Up to angle. "Add" arms picking:
every 3D click appends a row — and because FreeCAD's native box element
selection (Edit > Box element selection) emits one selection event per
captured element, sweeping a box while Add is armed bulk-fills the
table. Polygon / freehand capture needs a dedicated viewport event layer
and is not implemented yet.
"""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from freecad.GenSurf.features.extract import PROPAGATION
from freecad.GenSurf.features.picks import shape_of
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.numbers import number_field
from freecad.GenSurf.ui.picking import from_observer, label_of
from freecad.GenSurf.ui.task_panels import (
    Panel, build_params_box, issues_text)
from freecad.GenSurf.words import tr


class ExtractTaskPanel(Panel):
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        self.adding = False

        self.form, layout = look.panel_form(obj)
        box = QtWidgets.QGroupBox(tr("Elements to extract"))
        v = look.narrow(QtWidgets.QVBoxLayout(box))
        self.table = look.table(
            (tr("Element"), tr("Propagation"), tr("Up to angle")), (0,))
        look.as_wide_as(self.table, 1, max(map(tr, PROPAGATION), key=len))
        look.as_wide_as(self.table, 2, "90.00°")
        v.addWidget(self.table)

        row = QtWidgets.QHBoxLayout()
        for label, cb, hover in (
                (tr("Add"), self._arm, tr("Then click faces or edges")),
                (tr("Box select"), self._box_select, tr(
                    "Then drag a box around faces or edges to take all of "
                    "them at once")),
                (tr("Remove"), self._remove, tr("Take out the chosen row"))):
            row.addWidget(look.button(label, hover, cb), 1)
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
            tr("Click faces or edges. Box select takes many at once: drag a "
               "box around them."))

    def _box_select(self):
        self._arm()
        try:
            Gui.runCommand("Std_BoxElementSelection")
        except Exception:
            self.hint.setText(
                tr("Choose Edit > Box element selection in the menu instead."))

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
            self.table.setItem(r, 0, look.cell(label_of(linked, sub)))
            combo = QtWidgets.QComboBox()
            combo.addItems([tr(each) for each in PROPAGATION])
            combo.setCurrentIndex(props[r] if r < len(props) else 0)
            combo.setToolTip(look.tip(
                tr("What is taken besides: nothing, all that is connected "
                   "to it, or what continues it smoothly")))
            combo.currentIndexChanged.connect(
                lambda v, row=r: self._set_propagation(row, int(v)))
            self.table.setCellWidget(r, 1, combo)
            self.table.setItem(r, 2, look.cell(""))
            self.table.removeCellWidget(r, 2)
            if PROPAGATION[combo.currentIndex()] != "Tangent":
                continue   # no angle matters
            spin = number_field(
                App.Units.Quantity(
                    thrs[r] if r < len(thrs) and thrs[r] > 0 else 0.5,
                    App.Units.Angle),
                lambda v, row=r: self._set_row_float(row, v),
                lowest=0.01, highest=90.0, step=0.5)
            spin.setToolTip(look.tip(tr(
                "Faces or edges that meet at up to this angle continue each "
                "other")))
            self.table.setCellWidget(r, 2, spin)
        look.fit(self.table, least=2)

    def _set_propagation(self, row, value):
        self._set_row_int("Propagations", row, value, 0)
        # once the list that was opened is done
        QtCore.QTimer.singleShot(0, self.refresh)

    def _set_row_float(self, row, value):
        vals = list(self.obj.Thresholds or [])
        n = self.table.rowCount()
        vals = (vals + [0.5] * n)[:n]
        vals[row] = value
        self.obj.Thresholds = vals
        self._recompute()

    # -- selection observer ------------------------------------------------

    def waiting(self):
        return self.table

    def holds(self, picked, sub):
        return (picked, sub) in self._rows()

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
            self.hint.setText(tr("That is not a face or an edge."))
            return
        rows = self._rows()
        if any(o is picked and s == sub for o, s in rows):
            return  # already listed
        rows.append((picked, sub))
        self._write_rows(rows)
        self._recompute()
        self.refresh()
