"""Loft table panel.

Two tables:
  * Sections: Section | Support | Continuity | Seam | Direction (support
    and continuity act on the first and last rows only: tangency applies
    to the end sections);
  * Rails:    Rail | Support | Continuity (every row; a support works on
    a rail along the border).

Below the rails, an optional spine: a curve along the loft. The planes
across it decide which points of the rails belong together.

Workflow: press "Add" under a table, then click curves in the 3D view —
each pick appends a row. Select a row and press "Set support", then pick
a face. Continuity combos live inside the table. For a closed section,
"Set seam" takes a picked vertex or point as the seam point and "Auto
seam" matches it to the previous section again; "Reverse" flips the
selected section's direction. Everything recomputes live; warnings
(sections turning or running in opposite directions) show below.
"""

import Part
from PySide import QtWidgets

from freecad.GenSurf.features.base import CONTINUITY
from freecad.GenSurf.features.picks import shape_of
from freecad.GenSurf.ui.picking import from_observer, label_of
from freecad.GenSurf.ui.task_panels import (
    Panel, build_params_box, error_text, issues_text)


_PROMPTS = {
    "section": "Click a section curve — then its support FACE "
               "(or the next curve to skip the support).",
    "rail": "Click a rail curve — then its support FACE (or "
             "the next curve to skip the support).",
    "sup_section": "Pick the support FACE for this section — or "
                   "click the next section curve to skip.",
    "sup_rail": "Pick the support FACE for this rail — or "
                 "click the next rail curve to skip.",
    "spine": "Pick a curve that runs along the loft.",
    "seam": "Pick the seam point of the selected closed section: "
            "one of its vertices, or a point.",
    "match": "Click vertices or points on the sections that belong "
             "together, as many on each section.",
}


class LoftTaskPanel(Panel):
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        # "section" | "rail" | "sup_section" | "sup_rail" | "seam" |
        # "spine" | "match"
        self.mode = None

        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(obj.Label or obj.Name)
        layout = QtWidgets.QVBoxLayout(self.form)

        self.sec_table = self._make_table(
            "Sections", layout, self._sec_buttons,
            extra=("Seam", "Direction"), more=self._seam_buttons)
        self.match_name = self._make_line(
            "Matching points (optional)", "none", layout,
            (("Add", lambda: self._set_mode("match")),
             ("Undo last", self._drop_match), ("Clear", self._clear_match)))
        self.gui_table = self._make_table("Rails", layout,
                                          self._gui_buttons)
        self.spine_name = self._make_line(
            "Spine (optional)", "automatic, from section to section", layout,
            (("Select", lambda: self._set_mode("spine")),
             ("Reset", self._reset_spine)))

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)

        self.params = build_params_box(
            obj, set(), lambda m: self.hint.setText(m))
        layout.addWidget(self.params)
        layout.addWidget(self.hint)
        layout.addStretch()

        self.refresh()
        if not (obj.Sections or []):
            self._set_mode("section")

    # -- UI scaffolding ----------------------------------------------------

    def _make_table(self, title, layout, buttons_fn, extra=(),
                    more=None):
        box = QtWidgets.QGroupBox(title)
        v = QtWidgets.QVBoxLayout(box)
        table = QtWidgets.QTableWidget(0, 3 + len(extra))
        table.setHorizontalHeaderLabels(
            [title[:-1], "Support", "Continuity", *extra])
        table.horizontalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); padding: 2px; }")
        table.verticalHeader().setStyleSheet(
            "QHeaderView::section { background: palette(button); "
            "color: palette(button-text); }")
        table.horizontalHeader().setSectionResizeMode(
            0, QtWidgets.QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(
            1, QtWidgets.QHeaderView.Stretch)
        for column in range(2, table.columnCount()):
            table.horizontalHeader().setSectionResizeMode(
                column, QtWidgets.QHeaderView.ResizeToContents)
        table.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
        table.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
        table.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
        table.setMinimumHeight(96)
        table.setMaximumHeight(150)
        v.addWidget(table)
        for fn in (buttons_fn, more):
            if fn is None:
                continue
            row = QtWidgets.QHBoxLayout()
            for label, cb in fn():
                b = QtWidgets.QPushButton(label)
                b.clicked.connect(cb)
                row.addWidget(b)
            v.addLayout(row)
        layout.addWidget(box)
        return table

    @staticmethod
    def _make_line(title, empty, layout, buttons):
        """A group with one line of text and its buttons."""
        box = QtWidgets.QGroupBox(title)
        row = QtWidgets.QHBoxLayout(box)
        name = QtWidgets.QLineEdit()
        name.setReadOnly(True)
        name.setPlaceholderText(empty)
        row.addWidget(name, 1)
        for label, call in buttons:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(call)
            row.addWidget(button)
        layout.addWidget(box)
        return name

    def _write_match(self, entries):
        self.obj.MatchingPoints = [(o, [s]) for o, s in entries]
        self._recompute()
        self.refresh()

    def _drop_match(self):
        self._write_match(self._entries(self.obj.MatchingPoints)[:-1])

    def _clear_match(self):
        self.mode = None
        self._write_match([])

    def _reset_spine(self):
        self.obj.Spine = None
        self.mode = None
        self._recompute()
        self.refresh()

    def _sec_buttons(self):
        return (("Add", lambda: self._set_mode("section")),
                ("Remove", self._remove_section),
                ("Set support", lambda: self._set_mode("sup_section")))

    def _seam_buttons(self):
        return (("Set seam", lambda: self._set_mode("seam")),
                ("Auto seam", self._auto_seam),
                ("Reverse", self._reverse_section))

    def _gui_buttons(self):
        return (("Add", lambda: self._set_mode("rail")),
                ("Remove", self._remove_rail),
                ("Set support", lambda: self._set_mode("sup_rail")))

    def _set_mode(self, mode):
        self.mode = mode
        self._show_hint()

    def _show_hint(self):
        """The current prompt, then the feature's warnings; and only the
        options that matter now."""
        self.params.hide_unused()
        parts = (_PROMPTS.get(self.mode, ""), issues_text(self.obj),
                 self.obj.Proxy.measured)
        self.hint.setText("\n".join(p for p in parts if p))

    # -- model access ------------------------------------------------------

    @staticmethod
    def _entries(links):
        out = []
        for linked, subs in (links or []):
            subs = list(subs) if subs else [""]
            for sub in subs:
                out.append((linked, sub))
        return out

    def refresh(self):
        obj = self.obj
        secs = self._entries(obj.Sections)
        sec_conts = list(obj.SectionContinuities or [])
        sec_sup_map = self._support_map("SectionSupports",
                                        "SectionSupportRows")
        seam_map = self._support_map("SeamPoints", "SeamPointRows")
        directions = list(obj.SectionDirections or [])
        self.sec_table.setRowCount(len(secs))
        for r, (linked, sub) in enumerate(secs):
            self.sec_table.setItem(r, 0, QtWidgets.QTableWidgetItem(
                label_of(linked, sub)))
            text = ""
            if r in sec_sup_map:
                s_linked, s_sub = sec_sup_map[r]
                text = label_of(s_linked, s_sub)
            self.sec_table.setItem(r, 1, QtWidgets.QTableWidgetItem(text))
            combo = QtWidgets.QComboBox()
            combo.addItems(list(CONTINUITY))
            combo.setCurrentIndex(sec_conts[r] if r < len(sec_conts)
                                  else 0)
            combo.currentIndexChanged.connect(
                lambda v, row=r: self._set_row_cont(
                    "SectionContinuities", self.sec_table, row, v))
            self._place(self.sec_table, r, combo)
            seam = ""
            if r in seam_map:
                s_linked, s_sub = seam_map[r]
                seam = label_of(s_linked, s_sub)
            elif self._is_closed_row(secs[r]):
                seam = "auto"
            self.sec_table.setItem(r, 3, QtWidgets.QTableWidgetItem(seam))
            reverse = r < len(directions) and directions[r]
            self.sec_table.setItem(r, 4, QtWidgets.QTableWidgetItem(
                "reversed" if reverse else ""))

        names = [label_of(*pick)
                 for pick in self._entries(obj.MatchingPoints)]
        self.match_name.setText(f"{len(names)} picked" if names else "")
        self.match_name.setToolTip("\n".join(names))
        spine = self._entries([obj.Spine] if obj.Spine else [])
        self.spine_name.setText(label_of(*spine[0]) if spine else "")

        gds = self._entries(obj.Rails)
        conts = list(obj.RailContinuities or [])
        self.gui_table.setRowCount(len(gds))
        sup_map = self._rail_support_map()
        for r, (linked, sub) in enumerate(gds):
            self.gui_table.setItem(r, 0, QtWidgets.QTableWidgetItem(
                label_of(linked, sub)))
            text = ""
            if r in sup_map:
                s_linked, s_sub = sup_map[r]
                text = label_of(s_linked, s_sub)
            self.gui_table.setItem(r, 1, QtWidgets.QTableWidgetItem(text))
            combo = QtWidgets.QComboBox()
            combo.addItems(list(CONTINUITY))
            combo.setCurrentIndex(conts[r] if r < len(conts) else 0)
            combo.currentIndexChanged.connect(
                lambda v, row=r: self._set_rail_cont(row, v))
            self._place(self.gui_table, r, combo)

    @staticmethod
    def _place(table, row, combo):
        before = table.cellWidget(row, 2)
        if before is not None:   # it stays on screen until it is deleted
            before.hide()
        table.setCellWidget(row, 2, combo)

    def _support_map(self, entries_prop, rows_prop):
        rows = list(getattr(self.obj, rows_prop) or [])
        flat = self._entries(getattr(self.obj, entries_prop))
        return {row: pick for pick, row in zip(flat, rows)}

    def _rail_support_map(self):
        return self._support_map("RailSupports", "RailSupportRows")

    def _write_supports(self, entries_prop, rows_prop, sup_map):
        entries, rows = [], []
        for row, (linked, sub) in sorted(sup_map.items()):
            entries.append((linked, [sub] if sub else [""]))
            rows.append(row)
        setattr(self.obj, entries_prop, entries)
        setattr(self.obj, rows_prop, rows)

    def _write_rail_supports(self, sup_map):
        self._write_supports("RailSupports", "RailSupportRows", sup_map)

    def _recompute(self):
        try:
            self.obj.Document.recompute()
        except Exception as err:
            self.hint.setText(error_text(err))
            return
        self._show_hint()

    @staticmethod
    def _is_closed_row(entry):
        linked, sub = entry
        try:
            shape = shape_of(linked, sub)
            return bool(shape.Edges) and \
                Part.Wire(Part.__sortEdges__(shape.Edges)).isClosed()
        except Exception:  # noqa: BLE001 — a broken pick shows no seam
            return False

    def _selected_section(self):
        r = self.sec_table.currentRow()
        if r < 0 or r >= self.sec_table.rowCount():
            self.hint.setText("select a section row first")
            return None
        return r

    def _auto_seam(self):
        r = self._selected_section()
        if r is None:
            return
        seam_map = self._support_map("SeamPoints", "SeamPointRows")
        seam_map.pop(r, None)
        self._write_supports("SeamPoints", "SeamPointRows", seam_map)
        self._recompute()
        self.refresh()
        self.sec_table.selectRow(r)

    def _reverse_section(self):
        r = self._selected_section()
        if r is None:
            return
        n = self.sec_table.rowCount()
        directions = (list(self.obj.SectionDirections or []) + [0] * n)[:n]
        directions[r] = 0 if directions[r] else 1
        self.obj.SectionDirections = directions
        self._recompute()
        self.refresh()
        self.sec_table.selectRow(r)

    def _set_row_cont(self, prop, table, row, value):
        conts = list(getattr(self.obj, prop) or [])
        n = table.rowCount()
        conts = (conts + [0] * n)[:n]
        conts[row] = int(value)
        setattr(self.obj, prop, conts)
        self._recompute()

    def _set_rail_cont(self, row, value):
        self._set_row_cont("RailContinuities", self.gui_table, row, value)

    # -- row operations ----------------------------------------------------

    def _remove_section(self):
        r = self.sec_table.currentRow()
        entries = self._entries(self.obj.Sections)
        if 0 <= r < len(entries):
            del entries[r]
            self.obj.Sections = [
                (o, [s] if s else [""]) for o, s in entries]
            sup_map = {row if row < r else row - 1: pick
                       for row, pick in self._support_map(
                           "SectionSupports",
                           "SectionSupportRows").items()
                       if row != r}
            self._write_supports("SectionSupports", "SectionSupportRows",
                                 sup_map)
            conts = list(self.obj.SectionContinuities or [])
            if r < len(conts):
                del conts[r]
            self.obj.SectionContinuities = conts
            seam_map = {row if row < r else row - 1: pick
                        for row, pick in self._support_map(
                            "SeamPoints", "SeamPointRows").items()
                        if row != r}
            self._write_supports("SeamPoints", "SeamPointRows", seam_map)
            directions = list(self.obj.SectionDirections or [])
            if r < len(directions):
                del directions[r]
            self.obj.SectionDirections = directions
            self._recompute()
            self.refresh()

    def _remove_rail(self):
        r = self.gui_table.currentRow()
        entries = self._entries(self.obj.Rails)
        if 0 <= r < len(entries):
            del entries[r]
            self.obj.Rails = [
                (o, [s] if s else [""]) for o, s in entries]
            sup_map = {row if row < r else row - 1: pick
                       for row, pick in self._rail_support_map().items()
                       if row != r}
            self._write_rail_supports(sup_map)
            conts = list(self.obj.RailContinuities or [])
            if r < len(conts):
                del conts[r]
            self.obj.RailContinuities = conts
            self._recompute()
            self.refresh()

    # -- selection observer ------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, _pos):
        if self.mode is None:
            return
        picked, sub = from_observer(doc_name, obj_name, sub)
        if picked is None or picked is self.obj:
            return
        try:
            self._handle_pick(picked, sub)
        except Exception as err:
            self.hint.setText(error_text(err))

    @staticmethod
    def _shape_of(picked, sub):
        return shape_of(picked, sub)

    def _is_curveish(self, picked, sub):
        shape = self._shape_of(picked, sub)
        return shape.ShapeType in ("Edge", "Wire") or \
            (not shape.Faces and bool(shape.Edges))

    def _is_faceish(self, picked, sub):
        shape = self._shape_of(picked, sub)
        return shape.ShapeType == "Face" or len(shape.Faces) == 1

    def _is_point(self, picked, sub):
        shape = self._shape_of(picked, sub)   # a circle has a vertex too
        return len(shape.Vertexes) == 1 and not shape.Edges

    def _append_row(self, prop, picked, sub):
        current = [(o, list(ss))
                   for o, ss in (getattr(self.obj, prop) or [])]
        current.append((picked, [sub] if sub else [""]))
        setattr(self.obj, prop, current)

    def _handle_pick(self, picked, sub):
        # Alternating flow: curve -> its support face -> next curve...
        # Clicking a curve while a support is expected skips the support.
        if self.mode == "seam":
            r = self._selected_section()
            if r is None:
                return
            if not self._is_point(picked, sub):
                self.hint.setText("pick a VERTEX or a point")
                return
            seam_map = self._support_map("SeamPoints", "SeamPointRows")
            seam_map[r] = (picked, sub)
            self._write_supports("SeamPoints", "SeamPointRows", seam_map)
            self.mode = None
            self.hint.setText("")
            self._recompute()
            self.refresh()
            self.sec_table.selectRow(r)
            return
        if self.mode == "match":
            if not self._is_point(picked, sub):
                self.hint.setText(
                    "pick a VERTEX or a point (Point makes one anywhere on "
                    "a section)")
                return
            picks = self._entries(self.obj.MatchingPoints)
            pick = picked, sub or ""
            if pick in picks:    # clicked again: taken out
                picks.remove(pick)
            else:
                picks.append(pick)
            self._write_match(picks)
            return
        if self.mode == "spine":
            if not self._is_curveish(picked, sub):
                self.hint.setText("pick a CURVE (edge, wire or sketch)")
                return
            self.obj.Spine = (picked, [sub] if sub else [""])
            self.mode = None
            self._recompute()
            self.refresh()
            return
        if self.mode in ("section", "rail"):
            prop = "Sections" if self.mode == "section" else "Rails"
            if not self._is_curveish(picked, sub):
                self.hint.setText("pick a CURVE (edge, wire or sketch)")
                return
            self._append_row(prop, picked, sub)
            self._recompute()
            self.refresh()
            table = self.sec_table if self.mode == "section" \
                else self.gui_table
            table.selectRow(table.rowCount() - 1)
            self._set_mode("sup_section" if self.mode == "section"
                           else "sup_rail")
            return

        if self.mode in ("sup_section", "sup_rail"):
            adding = "section" if self.mode == "sup_section" else "rail"
            if self._is_curveish(picked, sub) and \
                    not self._is_faceish(picked, sub):
                # support skipped: this pick is the next curve
                self._set_mode(adding)
                self._handle_pick(picked, sub)
                return
            if not self._is_faceish(picked, sub):
                self.hint.setText(
                    "pick a support FACE, or the next curve to skip")
                return
            shape = self._shape_of(picked, sub)
            if shape.ShapeType != "Face" and len(shape.Faces) == 1:
                sub = sub or ""
            if self.mode == "sup_section":
                r = self.sec_table.currentRow()
                if r < 0:
                    self.hint.setText("select a section row first")
                    return
                sup_map = self._support_map("SectionSupports",
                                            "SectionSupportRows")
                sup_map[r] = (picked, sub)
                self._write_supports("SectionSupports",
                                     "SectionSupportRows", sup_map)
            else:
                r = self.gui_table.currentRow()
                if r < 0:
                    self.hint.setText("select a rail row first")
                    return
                sup_map = self._rail_support_map()
                sup_map[r] = (picked, sub)
                self._write_rail_supports(sup_map)
            self._recompute()
            self.refresh()
            self._set_mode(adding)  # ready for the next curve
