"""Panel of Fill: the edges of the ring in one list, each with its own
continuity and with what the finished surface does there, measured. The same
is written next to each edge in the 3D view: green where it is as asked, red
where it is not.

A click on an edge adds it with the continuity chosen above the list; an edge
that belongs to no surface is only passed through. A second click gives it
the one chosen now, or takes it out if it has that one.
"""

from PySide import QtCore, QtWidgets

from freecad.GenSurf.features.continuity import TANGENT
from freecad.GenSurf.features.fill import SLOTS, WORDS
from freecad.GenSurf.features.picks import shape_of, whole_of
from freecad.GenSurf.ui.overlay import RED, Overlay, Recomputed
from freecad.GenSurf.ui.picking import (from_observer, kind_of, label_of,
                                        place_of)
from freecad.GenSurf.ui.task_panels import FeatureTaskPanel

GREEN = (0.16, 0.55, 0.27)
_LABELS = 12        # with more edges only those that miss are named
_SHORT = ("G0", "G1", "G2")
_TIPS = ("Position: only passes through the edge",
         "Tangent: no crease to the neighbouring surface",
         "Curvature: also bends as the neighbouring surface does, so "
         "reflections flow on")
_MOST = 9           # edges shown without scrolling


def result_text(edge):
    """What was measured at an edge, as short as it can be said."""
    parts = []
    if edge.order == 0 or not edge.good and edge.angle <= TANGENT and \
            edge.order == 1:
        parts.append(f"{edge.gap:.1g} mm" if edge.gap >= 1e-6 else "0 mm")
    if edge.order:
        parts.append(f"{edge.angle:.2g}°" if edge.angle >= 0.001 else "0°")
    if edge.order == 2:
        share = 100 * edge.curve
        parts.append(f"{share:.2g} %" if share >= 0.01 else "0 %")
    return ", ".join(parts)


class FillTaskPanel(FeatureTaskPanel):
    overlay = watch = None

    def __init__(self, obj, created=False):
        self._rows = {}
        super().__init__(obj, created)
        for name in SLOTS:
            self._boxes[name].setVisible(False)
        if not self._picks():
            self._arm(SLOTS[1])
        self._list()

    def _add_rows(self, layout):
        """One list for the three kinds of edge."""
        self.ring = QtWidgets.QGroupBox("Edges of the ring")
        column = QtWidgets.QVBoxLayout(self.ring)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        for slot, word, tip in zip(SLOTS, WORDS, _TIPS):
            button = QtWidgets.QPushButton(word)
            button.setCheckable(True)
            button.setToolTip(f"The edges clicked next. {tip}")
            button.clicked.connect(lambda _=False, s=slot: self._arm(s))
            row.addWidget(button)
            field = self._widgets[slot][0]
            self._widgets[slot] = field, button
        column.addLayout(row)
        self.holder = QtWidgets.QWidget()
        self.lines = QtWidgets.QGridLayout(self.holder)
        self.lines.setContentsMargins(0, 0, 0, 0)
        self.lines.setHorizontalSpacing(6)
        self.lines.setVerticalSpacing(2)
        self.lines.setColumnStretch(2, 1)
        area = self.area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setStyleSheet("QScrollArea { border: none; }")
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        area.setWidget(self.holder)
        column.addWidget(area)
        self.clear = QtWidgets.QPushButton("Remove All")
        self.clear.setToolTip("Take all edges out of the ring")
        self.clear.clicked.connect(lambda: self._set({s: [] for s in SLOTS}))
        column.addWidget(self.clear)
        self.ring.setStyleSheet(
            "QPushButton:checked { background: palette(highlight); "
            "color: palette(highlighted-text); }")
        layout.insertWidget(0, self.ring)

    def start(self):
        super().start()
        obj = self.obj
        self.overlay = Overlay(obj.Document)
        self.watch = Recomputed(obj.Document, self.refresh)
        if not obj.Proxy.measured and not obj.Shape.isNull():
            obj.touch()     # opened from a file: not measured yet
            obj.Document.recompute()
        self.refresh()

    def _cleanup(self):
        super()._cleanup()
        for helper in (self.watch, self.overlay):
            if helper is not None:
                helper.remove()

    # -- the picks -------------------------------------------------------

    def _picks(self):
        """[(object, sub-element, order)]; picked twice, the higher order
        counts."""
        found = {(linked, sub): order for order, slot in enumerate(SLOTS)
                 for linked, subs in getattr(self.obj, slot) or []
                 for sub in subs or ("",)}
        return [(*pick, order) for pick, order in found.items()]

    def _set(self, links):
        for slot, value in links.items():
            setattr(self.obj, slot, value)
        self.obj.Document.recompute()
        self._tell()
        self._hide_unused()

    def _put(self, picked, sub, order):
        """Give an edge a continuity; None takes it out."""
        picks = [p for p in self._picks() if p[:2] != (picked, sub)]
        if order is not None:
            picks.append((picked, sub, order))
        self._set({slot: [(o, [s]) for o, s, k in picks if k == n]
                   for n, slot in enumerate(SLOTS)})

    def addSelection(self, doc_name, obj_name, sub, pos):
        if self.armed not in SLOTS:
            super().addSelection(doc_name, obj_name, sub, pos)
            return
        picked, sub = from_observer(doc_name, obj_name, sub)
        if picked is None or picked is self.obj:
            return
        if sub and kind_of(picked, sub) not in ("Edge", "Wire") or \
                not sub and not getattr(picked, "Shape", None):
            self.hint.setText("Click on an edge, or a curve in the model "
                              "tree")
            return
        order = SLOTS.index(self.armed)
        if order and not self._has_neighbour(picked, sub):
            order = 0
        now = next((k for o, s, k in self._picks()
                    if (o, s) == (picked, sub)), None)
        self._put(picked, sub, None if now == order else order)
        # so that the same can be clicked again
        QtCore.QTimer.singleShot(0, _clear_selection)

    @staticmethod
    def _has_neighbour(picked, sub):
        """Does a picked edge belong to a surface?"""
        edges = shape_of(picked, sub).Edges
        faces = whole_of(picked, sub).Faces
        return bool(edges) and bool(faces) and any(
            edges[0].isSame(e) for f in faces for e in f.Edges)

    # -- what shows ------------------------------------------------------

    def _arm(self, prop):
        super()._arm(prop)
        if prop in SLOTS:
            self.hint.setText(
                "Click the edges, in any order. Edges of holes too. A second "
                "click takes an edge out again.")

    def _arm_first_empty(self):
        if self._picks():
            super()._arm_first_empty()
            self.hint.setText("Press OK to finish, or click one of the "
                              "buttons above to pick more.")
        else:
            self._arm(SLOTS[1])

    def _hide_unused(self):
        super()._hide_unused()
        for name in SLOTS:
            self._boxes[name].setVisible(False)
        if all(not order for _o, _s, order in self._picks()):
            self._boxes["Supports"].setVisible(False)

    def _tell(self):
        super()._tell()
        self._list()

    def _list(self):
        """The edges, in the order in which they came; the rows are only
        made again when there are others."""
        known = {name: k for k, name in enumerate(self._rows)}
        picks = sorted(self._picks(), key=lambda p: known.get(
            (p[0].Name, p[1]), len(known)))
        found = {(e.pick, e.order): e for e in self.obj.Proxy.measured}
        names = [(o.Name, s) for o, s, _k in picks]
        if names != list(self._rows):
            while self.lines.count():
                gone = self.lines.takeAt(0).widget()
                gone.hide()   # it is only deleted later
                gone.deleteLater()
            self._rows = {}
            for number, (picked, sub, _order) in enumerate(picks):
                self._rows[picked.Name, sub] = self._row(number, picked, sub)
            self._fit(len(picks))
        for picked, sub, order in picks:
            buttons, result = self._rows[picked.Name, sub]
            buttons[order].setChecked(True)
            edge = found.get(((picked.Name, sub), order))
            result.setText("" if edge is None else result_text(edge))
            color = "" if edge is None or edge.good else \
                "color: rgb({}, {}, {})".format(*(int(255 * c) for c in RED))
            result.setStyleSheet(color)
        self.clear.setVisible(bool(picks))

    def _fit(self, count):
        """As high as the list is, up to a limit."""
        self.area.setVisible(count > 0)
        if count:
            row = self.lines.itemAtPosition(0, 1).widget().sizeHint(
                ).height() + self.lines.verticalSpacing()
            self.area.setFixedHeight(row * min(count, _MOST) + 2)

    def _row(self, number, picked, sub):
        """One line of the list: its buttons and the place of the result."""
        name = QtWidgets.QLabel(label_of(picked, sub))
        self.lines.addWidget(name, number, 0)
        holder = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(1)
        holder.setStyleSheet(
            "QPushButton { min-width: 0px; padding: 2px 5px; }")
        group = QtWidgets.QButtonGroup(holder)
        buttons = []
        for order, (text, tip) in enumerate(zip(_SHORT, _TIPS)):
            button = QtWidgets.QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _=False, k=order: self._put(picked, sub, k))
            group.addButton(button)
            row.addWidget(button)
            buttons.append(button)
        self.lines.addWidget(holder, number, 1)
        result = QtWidgets.QLabel("")
        result.setToolTip("Measured on the finished surface: the gap, the "
                          "angle to the neighbour, the difference in "
                          "curvature; the worst place along the edge")
        self.lines.addWidget(result, number, 2)
        out = QtWidgets.QToolButton()
        out.setText("×")
        out.setAutoRaise(True)
        out.setStyleSheet("QToolButton { border: none; }")
        out.setToolTip("Take this edge out")
        out.clicked.connect(
            lambda _=False: self._put(picked, sub, None))
        self.lines.addWidget(out, number, 3)
        return buttons, result

    def refresh(self):
        """The results next to the edges in the 3D view."""
        self.overlay.clear()
        if self.obj.Shape.isNull() or not self.obj.isValid():
            return
        place = place_of(self.obj)
        edges = self.obj.Proxy.measured
        for edge in edges:
            if edge.good and len(edges) > _LABELS:
                continue
            self.overlay.label(
                place.multVec(edge.middle),
                f"{_SHORT[edge.order]}  {result_text(edge)}",
                GREEN if edge.good else RED)


def _clear_selection():
    import FreeCADGui as Gui
    Gui.Selection.clearSelection()
