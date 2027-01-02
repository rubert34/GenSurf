"""Starting a sketch: on the plane or flat face that is selected, on the one
in the panel that is open, or else on the one that is clicked next."""

from types import SimpleNamespace

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from freecad.GenSurf.containers import get_active_set
from freecad.GenSurf.features.base import plane_from_link
from freecad.GenSurf.features.picks import datum
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.picking import from_observer, selected, watch
from freecad.GenSurf.ui.qt_compat import cancel_button
from freecad.GenSurf.ui.task_panels import Panel
from freecad.GenSurf.ui.undo import undo_step
from freecad.GenSurf.words import mark, tr

_SKETCH = "Sketcher::SketchObject"
_ASK = mark("Click a plane or a flat face to sketch on, or a sketch to open "
            "it.")
#: the planes of the document: what they are called, and the turn to them
_PLANES = (
    (mark("XY"), App.Rotation()),
    (mark("XZ"), App.Rotation(App.Vector(1, 0, 0), 90)),
    (mark("YZ"), App.Rotation(App.Vector(1, 1, 1), 120)),
)


def support(obj, sub=""):
    """What a sketch can lie on, as (object, sub-element name); None for
    what is not flat. Of a datum plane its border will do."""
    if datum(obj) == "Plane":
        return obj, ""
    if getattr(obj, "GSType", "") == "GenSurf::DatumPlane":
        faces = obj.Shape.Faces if obj.isValid() else []
        if len(faces) == 1:
            return obj, ""
        kind = sub.rstrip("0123456789")
        if kind == "Face" or not faces:
            return (obj, sub) if faces else None
        part = obj.Shape.getElement(sub) if sub else None
        return next((
            (obj, f"Face{n}") for n, face in enumerate(faces, 1)
            if part is not None and any(
                part.isSame(own) for own in face.Edges + face.Vertexes)),
            None)
    if getattr(obj, "Shape", None) is None or \
            plane_from_link((obj, [sub] if sub else [])) is None:
        return None
    return obj, sub or "Face1"


def draw(doc, on=None, turn=None):
    """Make a sketch and open it; Undo takes it away again."""
    with undo_step(doc, tr("Sketch GS")):
        sketch = doc.addObject(_SKETCH, "Sketch")
        if on is not None:
            sketch.AttachmentSupport = [(on[0], (on[1],))]
            sketch.MapMode = "FlatFace"
        elif turn is not None:
            sketch.Placement = App.Placement(App.Vector(), turn)
        active = get_active_set(doc)
        if active is not None:
            active.addObject(sketch)
        doc.recompute()
    Gui.Selection.clearSelection()
    Gui.getDocument(doc.Name).setEdit(sketch.Name)
    return sketch


def begin():
    """What the button does."""
    doc = App.ActiveDocument
    if Gui.Control.activeDialog():
        panel = Panel.shown
        made = getattr(panel, "obj", None)
        on = support(made) if made is not None and made.isValid() else None
        if on is None:
            App.Console.PrintWarning(
                "[GenSurf] close the active task dialog first\n")
            return
        panel.accept()
        draw(made.Document, on)
        return
    picks = selected()
    if len(picks) == 1:
        obj, sub = picks[0]
        if obj.TypeId == _SKETCH and not sub:
            Gui.getDocument(obj.Document.Name).setEdit(obj.Name)
            return
        on = support(obj, sub)
        if on is not None:
            draw(doc, on)
            return
    panel = SketchPanel(doc)
    Gui.Control.showDialog(panel)
    panel.start()


class SketchPanel:
    """Waits for the click that says where."""

    def __init__(self, doc):
        self.doc = doc
        self.form, layout = look.panel_form(
            SimpleNamespace(Label=tr("Sketch GS"), Name=""))
        box = QtWidgets.QGroupBox(tr("Planes of the document"))
        row = look.narrow(QtWidgets.QHBoxLayout(box))
        for text, turn in _PLANES:
            row.addWidget(look.button(
                text, mark("Sketch on this plane, through the origin"),
                lambda t=turn: self._close(turn=t)), 1)
        self.hint = QtWidgets.QLabel(tr(_ASK))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        layout.addWidget(box)
        layout.addStretch()

    def start(self):
        Gui.Selection.clearSelection()
        watch(self)

    def getStandardButtons(self):
        return cancel_button()

    def addSelection(self, doc, name, sub, _place):
        obj, sub = from_observer(doc, name, sub)
        if obj is None:
            return
        if obj.TypeId == _SKETCH:
            self._close(again=obj)
            return
        on = support(obj, sub)
        if on is None:
            self.hint.setText("{}\n{}".format(
                tr("{} is not flat.", f"{obj.Label}.{sub}" if sub
                   else obj.Label), tr(_ASK)))
            return
        self._close(on=on)

    def _close(self, again=None, **where):
        """Go on once FreeCAD is done with the click."""
        self.reject()

        def go_on():
            if again is not None:
                Gui.getDocument(again.Document.Name).setEdit(again.Name)
            else:
                draw(self.doc, **where)
        QtCore.QTimer.singleShot(0, go_on)

    def reject(self):
        Gui.Selection.removeObserver(self)
        Gui.Control.closeDialog()
        return True
