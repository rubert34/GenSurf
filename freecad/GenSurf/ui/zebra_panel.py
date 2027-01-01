"""The panel of the zebra stripes. OK closes it and the stripes stay, also
while other tools are used; the Zebra button takes them away."""

import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from freecad.GenSurf.ui import zebra
from freecad.GenSurf.ui.task_panels import _button_row

_HOW = ("Where two surfaces meet, stripes that are offset mean an angle "
        "between them; stripes that meet but have a kink mean tangent; "
        "stripes that flow on smoothly mean curvature continuous.")
_TIPS = {
    "Reflection": "Like a mirror between long lights: the stripes run "
                  "over the surface as you turn the model",
    "Fixed": "The stripes stay where they are on the model: each is where "
             "the surface leans by the same angle to the direction",
}


class ZebraPanel:
    def __init__(self, view):
        self.view, self.settings = view, view.settings
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Zebra")
        layout = QtWidgets.QVBoxLayout(self.form)
        box = QtWidgets.QGroupBox(self._scope())
        self.rows = QtWidgets.QFormLayout(box)
        self.rows.setFieldGrowthPolicy(
            QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.rows.addRow("Stripes", self._choice(
            zebra.KINDS, self.settings.kind, self._set_kind, _TIPS))
        self.ways = {
            kind: self._choice(ways, self.settings.ways[kind],
                               lambda way, k=kind: self._set_way(k, way))
            for kind, ways in zebra.WAYS.items()}
        for row in self.ways.values():
            self.rows.addRow("Direction", row)
        self.rows.addRow("Number", self._slider(
            4, 100, "stripes", "How many stripes: few show the large "
            "shape, many show small faults"))
        self.rows.addRow("Black", self._slider(
            10, 90, "dark", "How much of it is black"))
        edges = QtWidgets.QCheckBox()
        edges.setChecked(self.settings.edges)
        edges.setToolTip("Without them it is easier to see whether the "
                         "stripes flow on from one surface to the next")
        edges.toggled.connect(self._set_edges)
        self.rows.addRow("Show edges", edges)
        layout.addWidget(box)
        how = QtWidgets.QLabel(_HOW)
        how.setWordWrap(True)
        layout.addWidget(how)
        layout.addStretch()
        self._show_ways()

    def _scope(self):
        count = len(self.view.chosen)
        if not count:
            return "On everything visible"
        return f"On {count} selected"

    @staticmethod
    def _choice(values, now, chosen, tips=None):
        holder, row = _button_row()
        group = QtWidgets.QButtonGroup(holder)
        for value in values:
            button = QtWidgets.QPushButton(value)
            button.setCheckable(True)
            button.setChecked(value == now)
            button.setToolTip((tips or {}).get(value, ""))
            button.clicked.connect(lambda _=False, v=value: chosen(v))
            group.addButton(button)
            row.addWidget(button)
        return holder

    def _slider(self, least, most, name, tip):
        slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        slider.setObjectName(name)
        slider.setRange(least, most)
        slider.setValue(getattr(self.settings, name))
        slider.setToolTip(tip)
        slider.valueChanged.connect(lambda v: self._set(name, v))
        return slider

    def _set(self, name, value):
        setattr(self.settings, name, value)
        self.view.paint()

    def _set_kind(self, kind):
        self._set("kind", kind)
        self._show_ways()

    def _set_way(self, kind, way):
        self.settings.ways[kind] = way
        self.view.paint()

    def _set_edges(self, on):
        self._set("edges", on)

    def _show_ways(self):
        for kind, row in self.ways.items():
            self.rows.setRowVisible(row, kind == self.settings.kind)

    # -- called by FreeCAD ------------------------------------------------

    def getStandardButtons(self):
        return QtWidgets.QDialogButtonBox.Ok | \
            QtWidgets.QDialogButtonBox.Cancel

    def accept(self):
        self.settings.keep()
        Gui.Control.closeDialog()
        return True

    def reject(self):
        zebra.switch_off(self.view.document)
        Gui.Control.closeDialog()
        return True
