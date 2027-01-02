"""Loft table panel.

Two tables:
  * Sections: Section | Support | Continuity | Seam | Direction (support
    and continuity act on the first and last rows only, so only these have
    the buttons for it; Seam and Direction show when a section is closed
    or reversed);
  * Rails:    Rail | Support | Continuity (every row; a support works on
    a rail along the border).

Below the rails, an optional spine: a curve along the loft. The planes
across it decide which points of the rails belong together.

Workflow: press "Add" under a table, then click curves in the 3D view —
each pick appends a row. Select a row and press "Set support", then pick
a face. Continuity is chosen inside the table. For a closed section,
"Set seam" takes a picked vertex or point as the seam point and
"Automatic seam" matches it to the previous section again; "Reverse"
flips the selected section's direction. Everything recomputes live; warnings
(sections turning or running in opposite directions) show below.
"""

import Part
from PySide import QtWidgets

from freecad.GenSurf.features.picks import shape_of
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.picking import from_observer, label_of
from freecad.GenSurf.ui.task_panels import (
    Panel, build_params_box, error_text, issues_text)
from freecad.GenSurf.words import mark, tr


_PROMPTS = {
    "section": mark("Click a section: a curve, an edge or a sketch."),
    "rail": mark("Click a rail: a curve, an edge or a sketch."),
    "sup_section": mark(
        "Click the surface that this section continues, or go on with the "
        "next section."),
    "sup_rail": mark(
        "Click the surface that this rail continues, or go on with the next "
        "rail."),
    "spine": mark("Click a curve that runs along the loft."),
    "seam": mark(
        "Click where the chosen closed section starts: a corner of it, or a "
        "point."),
    "match": mark(
        "Click corners or points on the sections that belong together, as "
        "many on each section."),
}
_NO_CURVE = mark("That is not a curve. Click a curve, an edge or a sketch.")


class LoftTaskPanel(Panel):
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        # "section" | "rail" | "sup_section" | "sup_rail" | "seam" |
        # "spine" | "match"
        self.mode = None

        self.form, layout = look.panel_form(obj)

        self.sec_table = self._make_table(
            tr("Sections"), tr("Section"), layout, self._sec_buttons(),
            extra=(tr("Seam"), tr("Direction")), more=self._seam_buttons())
        self.match_name = self._make_line(
            tr("Matching points"), tr("optional"), layout, (
                (tr("Add"), tr(
                    "Then click corners or points on the sections that "
                    "belong together: the surface runs from one to the next"),
                 lambda: self._set_mode("match")),
                (tr("Undo last"), tr("Take out the last one"),
                 self._drop_match),
                (tr("Clear"), tr("Take out all of them"), self._clear_match)))
        self.gui_table = self._make_table(
            tr("Rails"), tr("Rail"), layout, self._gui_buttons())
        self.spine_name = self._make_line(
            tr("Spine"), tr("optional (else from section to section)"), layout,
            ((tr("Select"), tr(
                "Then click a curve along the loft: the planes across it "
                "decide which points of the rails belong together"),
              lambda: self._set_mode("spine")),
             (tr("Clear"), tr("Go without a spine"), self._reset_spine)))

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)

        folded = set(obj.Proxy.ADVANCED)
        names = {spec[1] for spec in obj.Proxy.PROPERTIES}
        self.params, self.advanced = (
            build_params_box(obj, skipped, lambda m: self.hint.setText(m),
                             lambda _name: self._show_hint(), title)
            for skipped, title in ((folded, tr("Parameters")),
                                   (names - folded, "")))
        layout.addWidget(self.params)
        layout.addWidget(look.Folded(
            tr("Advanced"), self.advanced, tr(
                "Rarely needed: the usual values suit most shapes")))
        layout.addWidget(self.hint)
        layout.addStretch()

        self.refresh()
        if not (obj.Sections or []):
            self._set_mode("section")

    # -- UI scaffolding ----------------------------------------------------

    @staticmethod
    def _make_table(title, each, layout, buttons, extra=(), more=()):
        """A group with a table and its buttons; `each`: what one row of it
        is; `more`: a second row of buttons, for closed sections only."""
        box = QtWidgets.QGroupBox(title)
        column = look.narrow(QtWidgets.QVBoxLayout(box))
        table = look.table(
            (each, tr("Support"), tr("Continuity"), *extra), (0, 1))
        look.as_wide_as(table, 2, "".join(look.ORDERS))
        column.addWidget(table)
        for number, labels in enumerate((buttons, more)):
            if labels:
                holder, row = look.button_row(6)
                for label, hover, call in labels:
                    row.addWidget(look.button(label, hover, call), 1)
                column.addWidget(holder)
                if number:
                    table.more = holder
        layout.addWidget(box)
        return table

    @staticmethod
    def _make_line(title, empty, layout, buttons):
        """A group with one line of text and its buttons."""
        box = QtWidgets.QGroupBox(title)
        row = look.narrow(QtWidgets.QHBoxLayout(box))
        name = QtWidgets.QLineEdit()
        name.setReadOnly(True)
        name.setPlaceholderText(empty)
        name.setToolTip(look.tip(empty))
        row.addWidget(name, 1)
        for label, hover, call in buttons:
            row.addWidget(look.button(label, hover, call))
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
        return ((tr("Add"), tr("Then click the sections, in order"),
                 lambda: self._set_mode("section")),
                (tr("Remove"), tr("Take out the chosen section"),
                 self._remove_section),
                (tr("Set support"), tr(
                    "Then click the surface that the chosen section "
                    "continues. Only the first and the last section can"),
                 lambda: self._set_mode("sup_section")),
                (tr("Reverse"), tr(
                    "The chosen section runs the other way, when the surface "
                    "folds through itself"), self._reverse_section))

    def _seam_buttons(self):
        return ((tr("Set seam"), tr(
                    "Then click where the chosen closed section starts: seams "
                    "are joined, so they set how the surface turns"),
                 lambda: self._set_mode("seam")),
                (tr("Automatic seam"), tr(
                    "The chosen closed section starts nearest to the one "
                    "before again"), self._auto_seam))

    def _gui_buttons(self):
        return ((tr("Add"), tr(
                    "Then click curves that the surface follows from section "
                    "to section"),
                 lambda: self._set_mode("rail")),
                (tr("Remove"), tr("Take out the chosen rail"),
                 self._remove_rail),
                (tr("Set support"),
                 tr("Then click the surface that the chosen rail continues"),
                 lambda: self._set_mode("sup_rail")))

    def _set_mode(self, mode):
        self.mode = mode
        self._show_hint()

    def _show_hint(self):
        """The current prompt, then the feature's warnings; and only the
        options that matter now."""
        for box in (self.params, self.advanced):
            box.hide_unused()
        parts = (tr(_PROMPTS.get(self.mode, "")), issues_text(self.obj),
                 tr(self.obj.Proxy.measured))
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
        closed = [self._is_closed_row(entry) for entry in secs]
        self.sec_table.setRowCount(len(secs))
        for r, (linked, sub) in enumerate(secs):
            self.sec_table.setItem(r, 0, look.cell(label_of(linked, sub)))
            self.sec_table.setItem(r, 1, look.cell(
                label_of(*sec_sup_map[r]) if r in sec_sup_map else ""))
            if r in (0, len(secs) - 1):   # the others have no neighbour
                self._place(self.sec_table, r, look.order_buttons(
                    sec_conts[r] if r < len(sec_conts) else 0,
                    lambda v, row=r: self._set_row_cont(
                        "SectionContinuities", self.sec_table, row, v))[0])
            else:
                self._place(self.sec_table, r, None)
            self.sec_table.setItem(r, 3, look.cell(
                label_of(*seam_map[r]) if r in seam_map
                else tr("auto") if closed[r] else ""))
            self.sec_table.setItem(r, 4, look.cell(
                tr("reversed") if r < len(directions) and directions[r]
                else ""))
        self.sec_table.setColumnHidden(3, not any(closed))
        self.sec_table.setColumnHidden(4, not any(directions))
        self.sec_table.more.setVisible(any(closed))
        look.fit(self.sec_table, least=2)

        names = [label_of(*pick)
                 for pick in self._entries(obj.MatchingPoints)]
        self.match_name.setText(
            tr("{} picked", len(names)) if names else "")
        self.match_name.setToolTip("\n".join(names) or tr("optional"))
        spine = self._entries([obj.Spine] if obj.Spine else [])
        self.spine_name.setText(label_of(*spine[0]) if spine else "")

        gds = self._entries(obj.Rails)
        conts = list(obj.RailContinuities or [])
        self.gui_table.setRowCount(len(gds))
        sup_map = self._rail_support_map()
        for r, (linked, sub) in enumerate(gds):
            self.gui_table.setItem(r, 0, look.cell(label_of(linked, sub)))
            self.gui_table.setItem(r, 1, look.cell(
                label_of(*sup_map[r]) if r in sup_map else ""))
            self._place(self.gui_table, r, look.order_buttons(
                conts[r] if r < len(conts) else 0,
                lambda v, row=r: self._set_rail_cont(row, v))[0])
        look.fit(self.gui_table)

    @staticmethod
    def _place(table, row, buttons):
        before = table.cellWidget(row, 2)
        if before is not None:   # it stays on screen until it is deleted
            before.hide()
            table.removeCellWidget(row, 2)
        if buttons is not None:
            table.setCellWidget(row, 2, buttons)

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
            self.hint.setText(tr("Choose a section in the list first."))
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

    def waiting(self):
        return {"match": self.match_name, "spine": self.spine_name}.get(
            self.mode, self.gui_table if self.mode in ("rail", "sup_rail")
            else self.sec_table)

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
                self.hint.setText(tr(
                    "That is not a point. Click a corner of the section, or "
                    "a point."))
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
                    tr(
                        "That is not a point. Click a corner of a section, "
                        "or a point; Point GS makes one anywhere on a "
                        "section."))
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
                self.hint.setText(tr(_NO_CURVE))
                return
            self.obj.Spine = (picked, [sub] if sub else [""])
            self.mode = None
            self._recompute()
            self.refresh()
            return
        if self.mode in ("section", "rail"):
            prop = "Sections" if self.mode == "section" else "Rails"
            if not self._is_curveish(picked, sub):
                self.hint.setText(tr(_NO_CURVE))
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
                    tr(
                        "That is not a face. Click the surface to continue, "
                        "or the next curve."))
                return
            shape = self._shape_of(picked, sub)
            if shape.ShapeType != "Face" and len(shape.Faces) == 1:
                sub = sub or ""
            if self.mode == "sup_section":
                r = self.sec_table.currentRow()
                if r < 0:
                    self.hint.setText(tr(
                        "Choose a section in the list first."))
                    return
                sup_map = self._support_map("SectionSupports",
                                            "SectionSupportRows")
                sup_map[r] = (picked, sub)
                self._write_supports("SectionSupports",
                                     "SectionSupportRows", sup_map)
            else:
                r = self.gui_table.currentRow()
                if r < 0:
                    self.hint.setText(tr("Choose a rail in the list first."))
                    return
                sup_map = self._rail_support_map()
                sup_map[r] = (picked, sub)
                self._write_rail_supports(sup_map)
            self._recompute()
            self.refresh()
            self._set_mode(adding)  # ready for the next curve
