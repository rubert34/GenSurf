"""Developable Surface panel: the two rails, how each end finishes, the
flat shape, and in plain words whether the surface flattens.

While the panel is open the bending lines are drawn on the surface, the
ones that twist in red. The flat shape is an object of its own (Flat
Shape); the check box creates or removes it, inside the dialog's
transaction, so Cancel undoes that too.
"""

import math

import FreeCAD as App
import FreeCADGui as Gui
import numpy as np
from PySide import QtWidgets

from gensurf.features.developable import WARN
from gensurf.features.flat_shape import flat_shape_of, make_flat_shape
from gensurf.ui.task_panels import FeatureTaskPanel, issues_text

_LINE = (0.04, 0.44, 0.84)
_TWISTED = (0.82, 0.27, 0.24)
_LINES = 30  # drawn on the surface, about


class _RulingLines:
    """Straight lines in the 3D view that belong to no object."""

    def __init__(self, document):
        self.root = self.scene = None
        view = getattr(Gui.getDocument(document.Name), "ActiveView", None)
        if not hasattr(view, "getSceneGraph"):
            return
        from pivy import coin
        self.coin = coin
        self.root = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.root.addChild(pick)
        self.lines = coin.SoSeparator()
        self.root.addChild(self.lines)
        self.scene = view.getSceneGraph()
        self.scene.addChild(self.root)

    def show(self, rulings):
        """rulings: [(start, end, does it twist?)]"""
        if self.root is None:
            return
        coin = self.coin
        self.lines.removeAllChildren()
        for color, twisted in ((_LINE, False), (_TWISTED, True)):
            chosen = [r for r in rulings if bool(r[2]) == twisted]
            if not chosen:
                continue
            group = coin.SoSeparator()
            light = coin.SoLightModel()
            light.model = coin.SoLightModel.BASE_COLOR
            paint = coin.SoBaseColor()
            paint.rgb = color
            style = coin.SoDrawStyle()
            style.lineWidth = 2.0 if twisted else 1.0
            points = coin.SoCoordinate3()
            points.point.setValues(0, 2 * len(chosen), [
                tuple(p) for start, end, _t in chosen for p in (start, end)])
            lines = coin.SoLineSet()
            lines.numVertices.setValues(0, len(chosen), [2] * len(chosen))
            for node in (light, paint, style, points, lines):
                group.addChild(node)
            self.lines.addChild(group)

    def remove(self):
        if self.root is not None:
            self.scene.removeChild(self.root)
            self.root = None


class _Recomputed:
    """Calls back after each recompute of one document."""

    def __init__(self, document, callback):
        self.name, self.callback = document.Name, callback
        App.addDocumentObserver(self)

    def slotRecomputedDocument(self, doc):
        if doc.Name == self.name:
            self.callback()

    def remove(self):
        App.removeDocumentObserver(self)


class DevelopableTaskPanel(FeatureTaskPanel):
    def __init__(self, obj, created=False):
        super().__init__(obj, created)
        layout = self.form.layout()
        self.flat = QtWidgets.QCheckBox("Flat shape, ready to cut")
        self.flat.setToolTip("The panel unrolled, as an object of its own "
                             "that follows every change")
        self.verdict = QtWidgets.QLabel("")
        self.details = QtWidgets.QLabel("")
        bold = self.verdict.font()
        bold.setBold(True)
        self.verdict.setFont(bold)
        for label in (self.verdict, self.details):
            label.setWordWrap(True)
        at = layout.indexOf(self.hint)
        for k, widget in enumerate((self.flat, self.verdict, self.details)):
            layout.insertWidget(at + k, widget)

        if created and flat_shape_of(obj) is None:
            make_flat_shape(obj.Document, obj)
            obj.Document.recompute()
        self.flat.setChecked(flat_shape_of(obj) is not None)
        self.flat.toggled.connect(self._toggle_flat)

        self.lines = _RulingLines(obj.Document)
        self.watch = _Recomputed(obj.Document, self.refresh)
        if self.obj.Proxy._panel is None and not obj.Shape.isNull():
            obj.touch()  # opened from a file: work the panel out again
            obj.Document.recompute()
        self.refresh()

    def _toggle_flat(self, wanted):
        doc = self.obj.Document
        flat = flat_shape_of(self.obj)
        if wanted and flat is None:
            make_flat_shape(doc, self.obj)
        elif not wanted and flat is not None:
            doc.removeObject(flat.Name)
        doc.recompute()

    def refresh(self):
        """What the last recompute found."""
        proxy = self.obj.Proxy
        failed = self.obj.Shape.isNull() or "Invalid" in self.obj.State
        head, details = ("", "") if failed else proxy.verdict(self.obj)
        self.verdict.setText(head)
        self.details.setText(details)
        problems = issues_text(self.obj)
        if problems and not head:
            self.hint.setText(problems)
        elif head and not self.armed:
            self.hint.setText("")
        self.lines.show([] if failed else self._rulings(proxy._panel))

    def _rulings(self, panel):
        if panel is None:
            return []
        place = self.obj.getGlobalPlacement() if hasattr(
            self.obj, "getGlobalPlacement") else self.obj.Placement
        limit = math.radians(WARN)
        total = sum(float(part.s[-1] - part.s[0]) for part in panel.stretches)
        # the surface is shown as flat facets, which would hide a line that
        # lies in it: draw it just off either side
        box = self.obj.Shape.BoundBox
        lift = 0.0025 * (box.XLength + box.YLength + box.ZLength) / 3.0
        out = []
        for part in panel.stretches:
            span = float(part.s[-1] - part.s[0])
            count = max(1, int(round(_LINES * span / total)))
            even = np.linspace(part.s[0], part.s[-1], count + 1)
            nearest = np.abs(part.s[None] - even[:, None]).argmin(1)
            for k in sorted(set(nearest.tolist())):
                start, end = (App.Vector(*rail[k])
                              for rail in (part.p, part.q))
                if (end - start).Length < 1e-6:
                    continue
                off = (end - start).cross(
                    App.Vector(*(part.dp[k] + part.dq[k])))
                if off.Length > 1e-9:
                    off = off * (lift / off.Length)
                for side in (off, off * -1.0):
                    out.append((place.multVec(start + side),
                                place.multVec(end + side),
                                bool(part.twist[k] > limit)))
        return out

    def _cleanup(self):
        super()._cleanup()
        self.watch.remove()
        self.lines.remove()
