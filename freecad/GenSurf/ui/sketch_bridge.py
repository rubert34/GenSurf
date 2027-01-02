"""The bridge tool in an open sketch: waits for two curve ends, and joins
them. What is selected when it starts counts."""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

from freecad.GenSurf.features import sketch_bridge as bridges
from freecad.GenSurf.features.base import KERNEL_ERRORS, GenSurfError
from freecad.GenSurf.ui import in_sketch
from freecad.GenSurf.ui.in_sketch import open_sketch
from freecad.GenSurf.ui.undo import undo_step
from freecad.GenSurf.words import mark, tr

_STOP = "Sketcher_StopOperation"    # ends a drawing tool of FreeCAD
_ASK = (mark("click a curve near the end to start from"),
        mark("click the other curve near the end to join"))


def tell(text):
    """A message that FreeCAD also shows beside the window."""
    App.Console.PrintUserWarning("GenSurf", f"{text}\n")


def sketch_actions():
    """The buttons and menu entries of FreeCAD's sketch commands."""
    for name in Gui.Command.listAll():
        if name.startswith("Sketcher_"):
            yield from Gui.Command.get(name).getAction()


def place_in(place):
    """Where a click is, in the coordinates of the open sketch."""
    there = App.Placement(Gui.activeDocument().EditingTransform)
    return there.inverse().multVec(App.Vector(*place))


def place_under(view, part, at):
    """Where the mouse is in the plane of the open sketch, None beside it;
    `at` is the place in the widget."""
    scale = part.devicePixelRatioF()
    here = App.Placement(Gui.activeDocument().EditingTransform).inverse()
    near, far = (here.multVec(App.Vector(*each)) for each in
                 view.projectPointToLine((int(at.x() * scale), int(
                     (part.height() - at.y()) * scale))))
    if abs(near.z - far.z) < 1e-9:
        return None
    return near + (far - near) * (near.z / (near.z - far.z))


def end_at(sketch, name, place):
    """The end that a click means: of an edge, or an end point itself."""
    name = name.split(".")[-1].lower()
    kind = name.rstrip("0123456789")
    number = int(name[len(kind):] or 0)
    if kind == "vertex" and number:
        geo, pos = sketch.getGeoVertexIndex(number - 1)
        if pos in (1, 2) and bridges.has_ends(bridges.geometry(sketch, geo)):
            return bridges.End(sketch, geo, pos)
    elif kind == "edge" and number:
        return bridges.nearest_end(sketch, number - 1, place)
    elif kind == "externaledge" and number:
        return bridges.nearest_end(sketch, -number - 2, place)
    raise GenSurfError("not-an-end", mark(
        "Click a line, an arc or an open spline near the end to join, or "
        "its end point."))


def tidy(sketch):
    """Helpers that hold nothing any more go, as an undo step of their
    own."""
    with undo_step(sketch.Document, tr("Sketch Bridge: tidy up")):
        _gone, lost = bridges.tidy(sketch)
    if lost:
        tell(tr("{}: a bridge does not have the curvature of the curve that "
                "it meets any more, because that curve was changed or "
                "deleted. Make the bridge again there.", sketch.Label))


def tidy_after(doc, name):
    """The sketch was left."""
    doc = App.listDocuments().get(doc)
    sketch = doc.getObject(name) if doc is not None else None
    if sketch is not None and open_sketch() is not sketch:
        tidy(sketch)
        if sketch.MustExecute or "Touched" in sketch.State:
            doc.recompute()


def begin(order):
    """What the buttons do."""
    if in_sketch.running is not None:
        in_sketch.running.stop()
    sketch = open_sketch()
    if sketch is None:
        return
    BridgeTool(sketch, order).start()


class BridgeTool(QtCore.QObject):
    """Waits for the two clicks."""

    def __init__(self, sketch, order):
        super().__init__()
        self.sketch, self.order = sketch, order
        self.ends = []      # [(how it is selected, End)]
        self.pressed = None     # where the mouse was, in the widget

    # -- starting and stopping

    def start(self):
        ends = []
        for item in Gui.Selection.getSelectionEx("", 0):
            for name, place in zip(item.SubElementNames, item.PickedPoints):
                pick = item.DocumentName, item.ObjectName, name
                if self._here(*pick):
                    try:
                        ends.append((pick, end_at(
                            self.sketch, name, place_in(place))))
                    except GenSurfError:
                        pass
        Gui.runCommand(_STOP)   # and nothing is selected then
        if len(ends) == 2:
            self.ends = ends
            self._make()
            return
        self.ends = ends[:1] if len(ends) == 1 else []
        self._select()
        in_sketch.running = self
        Gui.Selection.addObserver(self, 0)
        self.view = Gui.activeDocument().activeView().graphicsView()
        for part in (self.view, self.view.viewport()):
            part.installEventFilter(self)
        self.view.setFocus()    # for the Esc key
        self.actions = list(sketch_actions())
        for action in self.actions:
            action.triggered.connect(self.give_way)
        self._ask()

    def give_way(self):
        """Another tool was started: the hints and the cursor are its own."""
        self.stop(False)

    def stop(self, clean=True):
        if in_sketch.running is not self:
            return
        in_sketch.running = None
        Gui.Selection.removeObserver(self)
        for action in self.actions:
            action.triggered.disconnect(self.give_way)
        try:
            for part in (self.view, self.view.viewport()):
                part.removeEventFilter(self)
            if clean:
                self.view.viewport().unsetCursor()
        except RuntimeError:
            pass    # the view was closed
        if clean:
            Gui.HintManager.hide()

    def _ask(self):
        keys = Gui.UserInput
        Gui.HintManager.show(
            Gui.InputHint("%1 " + tr(_ASK[len(self.ends)]), keys.MouseLeft),
            Gui.InputHint("%1 " + tr(mark("stop")), keys.KeyEscape))
        self.view.viewport().setCursor(QtCore.Qt.CrossCursor)

    def eventFilter(self, part, event):
        if event.type() == QtCore.QEvent.MouseButtonPress and \
                part is not self.view:
            self.pressed = event.position()
        if event.type() != QtCore.QEvent.KeyPress or \
                event.key() != QtCore.Qt.Key_Escape:
            return False
        QtCore.QTimer.singleShot(0, self._give_up)
        return True

    def _give_up(self):
        self.stop()
        Gui.Selection.clearSelection()

    # -- what is clicked

    def _here(self, doc, obj, name):
        """Is it a part of the sketch that is open? It may be in a body or a
        container, and is selected by the path to it then."""
        path = (obj, *name.split("."))
        return doc == self.sketch.Document.Name and path[-1] != "" and \
            self.sketch.Name in path[:-1]

    def addSelection(self, doc, obj, name, place):
        if self._here(doc, obj, name):
            self._choose((doc, obj, name), place_in(place))

    def removeSelection(self, doc, obj, name):
        """A second click on the same curve: for its other end."""
        if not self._here(doc, obj, name):
            return
        place = None
        if self.ends and self.pressed is not None and \
                name == self.ends[0][0][2]:
            place = place_under(Gui.activeDocument().activeView(),
                                self.view.viewport(), self.pressed)
        if place is None:
            self.clearSelection(doc)
        else:
            self._choose((doc, obj, name), place)

    def clearSelection(self, _doc):
        if self.ends and len(self.ends) < 2:
            self.ends = []
            self._ask()

    def _choose(self, pick, place):
        """An end, by what was clicked and where in the sketch."""
        if len(self.ends) == 2:
            return
        try:
            end = end_at(self.sketch, pick[2], place)
        except GenSurfError as err:
            tell(tr(err.message))
            QtCore.QTimer.singleShot(0, self._show_taken)
            return
        if any((end.geo, end.pos) == (own.geo, own.pos)
               for _pick, own in self.ends):
            QtCore.QTimer.singleShot(0, self._show_taken)
            return
        self.ends.append((pick, end))
        if len(self.ends) == 2:
            # not from within the click: the sketch is at work
            QtCore.QTimer.singleShot(0, self._finish)
        else:
            self._ask()

    def _show_taken(self):
        """Only what was taken stays selected."""
        if in_sketch.running is self:
            Gui.Selection.removeObserver(self)
            self._select()
            Gui.Selection.addObserver(self, 0)

    def _select(self):
        Gui.Selection.clearSelection()
        for pick, _end in self.ends:
            Gui.Selection.addSelection(*pick)

    def _finish(self):
        if in_sketch.running is self:   # and the sketch is still open
            self.stop()
            self._make()

    def _make(self):
        sketch = self.sketch
        try:
            # as they are now: a click may be some time ago
            one, two = (bridges.End(sketch, end.geo, end.pos)
                        for _pick, end in self.ends)
            with undo_step(sketch.Document, tr("Sketch Bridge")):
                _made, loose = bridges.bridge(sketch, one, two, self.order)
        except (GenSurfError, IndexError, *KERNEL_ERRORS) as err:
            sketch.solve()
            tell(tr(getattr(err, "message", None) or str(err)))
            return
        finally:
            Gui.Selection.clearSelection()
        if loose:
            tell(tr("The bridge is as curved as its neighbour now. Where "
                    "that is neither a line nor an arc nor a spline of this "
                    "sketch, it only stays tangent when the neighbour "
                    "changes."))
