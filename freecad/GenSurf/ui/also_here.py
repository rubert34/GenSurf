"""What else lies where something was clicked.

Where two surfaces meet, their edges lie on each other, and so do their
corners: a click takes one of them, and nothing says which. A panel then
offers the others of the same kind that are there, below the input that was
filled: a click on that button takes the next one instead, and so do the Up
and Down keys while the mouse is still at the place.

It works for every panel, as a pick that was never made: what the click
changed in the feature is put back, and the panel is told about the other
element as if that one had been clicked.
"""

import FreeCAD as App
import FreeCADGui as Gui
from pivy import coin
from PySide import QtCore, QtGui, QtWidgets

from freecad.GenSurf.features.picks import shape_of, split_path
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.picking import from_observer, label_of, watch
from freecad.GenSurf.words import tr

_KINDS = ("Edge", "Vertex", "Face")
_STILL = 12     # pixels the mouse may have moved since the click
#: what a panel remembers about the pick it waits for
_STATE = ("armed", "mode", "tangent_row", "adding", "latest")
#: properties that are results, or none of a panel's business
_LEAVE = {"Label", "Label2", "ExpressionEngine", "Shape", "Visibility",
          "Proxy", "Placement", "ColoredElements"}


def _kind(sub):
    """"Edge" for "Box.Edge1"; "" if it is no part of a shape."""
    name = split_path(sub)[1].rstrip("0123456789")
    return name if name in _KINDS else ""


def _reach(view, place):
    """How far apart two things may be there to be in one place: what the
    mouse can hit from one point, seen from any side."""
    radius = App.ParamGet(
        "User parameter:BaseApp/Preferences/View").GetFloat("PickRadius", 5.0)
    share = 2.0 * (radius + 1) / max(min(view.getSize()), 1)
    return view.getCameraNode().getViewVolume().getWorldToScreenScale(
        coin.SbVec3f(*place), share)


def here(doc_name, obj_name, sub, pos):
    """What is of the same kind and in the same place as a click in the 3D
    view: [(document, object name, path, place)], what was clicked first and
    then the nearest. Empty for a pick in the model tree."""
    kind = _kind(sub)
    gui = Gui.getDocument(doc_name)
    view = gui.activeView() if gui is not None else None
    if not kind or not hasattr(view, "getObjectsInfo"):
        return []
    clicked = from_observer(doc_name, obj_name, sub)
    place = App.Vector(*pos)
    reach, found, seen = _reach(view, place), [], []
    for hit in view.getObjectsInfo(
            view.getPointOnViewport(place)) or ():
        if "Object" not in hit:
            continue
        root = hit.get("ParentObject")
        root = (hit["Document"], hit["Object"]) if root is None else \
            (root.Document.Name, root.Name)
        path = hit.get("SubName", hit.get("Component", ""))
        if _kind(path) != kind:
            continue
        pick = from_observer(*root, path)
        at = App.Vector(hit["x"], hit["y"], hit["z"])
        if pick in seen or at.distanceToPoint(place) > reach:
            continue
        seen.append(pick)
        found.append((pick != clicked, at.distanceToPoint(place),
                      (*root, path, tuple(at))))
    found.sort(key=lambda each: each[:2])
    if not found or found[0][0]:
        return []       # it was not clicked in this view
    return [each[2] for each in found]


def shown_by(picked, sub):
    """The part of an object to light up so that one sees whose edge or
    corner is meant: a face it belongs to."""
    path, name = split_path(sub)
    if _kind(sub) in ("Edge", "Vertex"):
        whole, part = shape_of(picked, path), shape_of(picked, sub)
        for number, face in enumerate(whole.Faces, 1):
            own = face.Edges if name.startswith("Edge") else face.Vertexes
            if any(part.isSame(each) for each in own):
                return f"{path}Face{number}"
    return sub


class _Keys(QtCore.QObject):
    """Up and Down in the 3D view, as long as there is a choice."""

    def __init__(self, turn):
        super().__init__()
        self.turn = turn
        self.view = self.place = None

    def on(self, view):
        self.off()
        self.view, self.place = view.graphicsView(), QtGui.QCursor.pos()
        for part in (self.view, self.view.viewport()):
            part.installEventFilter(self)

    def off(self):
        view, self.view = self.view, None
        try:
            for part in (view, view.viewport()) if view is not None else ():
                part.removeEventFilter(self)
        except RuntimeError:
            pass    # the view was closed

    def eventFilter(self, _part, event):
        if event.type() not in (QtCore.QEvent.KeyPress,
                                QtCore.QEvent.KeyRelease) or \
                event.key() not in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down) or \
                event.modifiers() & ~QtCore.Qt.KeypadModifier:
            return False
        away = QtGui.QCursor.pos() - self.place
        if away.manhattanLength() > _STILL:
            return False    # the keys turn the view, as they always do
        if event.type() == QtCore.QEvent.KeyPress:
            step = 1 if event.key() == QtCore.Qt.Key_Down else -1
            # not from within the view's own work
            QtCore.QTimer.singleShot(0, lambda: self.turn(step))
        return True


class AlsoHere:
    """Hears the picks for a panel, hands them on, and offers the others."""

    def __init__(self, panel):
        self.panel = panel
        self.ring, self.now = [], 0     # what is there, and which is taken
        self.changed = {}               # property: (before, after) the click
        self.state = None               # what the panel waited for
        self.below = None               # the part of it that was filled
        self.heard = self.busy = False
        self.button = look.button("", tr(
            "Something else lies where you clicked. Take this one instead. "
            "The Up and Down keys do the same while the mouse is still "
            "there."), self.turn)
        self.button.setVisible(False)
        self.button.enterEvent = lambda _event: self._light(True)
        self.button.leaveEvent = lambda _event: self._light(False)
        panel.form.layout().addWidget(self.button)
        self.keys = _Keys(self.turn)
        watch(self)
        App.addDocumentObserver(self)

    def remove(self):
        self._drop()
        Gui.Selection.removeObserver(self)
        App.removeDocumentObserver(self)

    # -- what FreeCAD tells ------------------------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        if self.busy:
            self.heard = True
            self.panel.addSelection(doc_name, obj_name, sub, pos)
            return
        self._drop()
        try:    # before the panel builds anything there
            ring = self._others(doc_name, obj_name, sub, pos)
        except Exception as err:    # the click counts all the same
            App.Console.PrintLog(f"GenSurf: also here: {err!r}\n")
            ring = []
        if len(ring) < 2:
            self.panel.addSelection(doc_name, obj_name, sub, pos)
            return
        held = self._held(ring[0])
        self.state, before = self._state(), self._values()
        self.below = self.panel.waiting()
        self.busy = True
        try:
            self.panel.addSelection(doc_name, obj_name, sub, pos)
        finally:
            self.busy = False
        self._took(before)
        if self.changed or held:
            self.ring, self.now = ring, 0
            self._place_below(self.below)
            self._offer()

    def slotChangedObject(self, obj, name):
        """Something else changed what the click did: too late to take the
        other one."""
        if obj is self.panel.obj and not self.busy and name in self.changed \
                and getattr(obj, name) != self.changed[name][1]:
            self._drop()

    # -- the choice --------------------------------------------------------

    def _others(self, *click):
        """The ring to choose from: without the feature itself, what is made
        from it, and what the input has already."""
        picked, _sub = from_observer(*click[:3])
        if picked is None or picked is self.panel.obj:
            return []
        out = []
        for each in here(*click):
            obj = from_observer(*each[:3])[0]
            if out and (obj is self.panel.obj or self._held(each)
                        or self.panel.obj in obj.OutListRecursive):
                continue
            out.append(each)
        return out

    def _held(self, each):
        """Does the input have it already?"""
        return self.panel.holds(*from_observer(*each[:3]))

    def _place_below(self, part):
        """Put the button below the part of the panel that was filled."""
        form = self.panel.form
        while part.parentWidget() is not form:
            part = part.parentWidget()
        layout = form.layout()
        layout.removeWidget(self.button)
        layout.insertWidget(layout.indexOf(part) + 1, self.button)

    def _offer(self):
        """Show what comes next in the ring."""
        number, count = (self.now + 1) % len(self.ring), len(self.ring)
        name = label_of(*from_observer(*self.ring[number][:3]))
        text = tr("Also here: {}", name) if count == 2 else \
            tr("Also here: {} ({} of {})", name, number + 1, count)
        room = max(self.panel.form.width() - 40, 150)
        self.button.setText(self.button.fontMetrics().elidedText(
            text, QtCore.Qt.ElideMiddle, room))
        self.button.setVisible(True)
        view = Gui.getDocument(self.panel.obj.Document.Name).activeView()
        if self.keys.view is None and hasattr(view, "graphicsView"):
            self.keys.on(view)

    def _drop(self):
        """Nothing to choose any more."""
        self.ring, self.changed = [], {}
        self.keys.off()
        if self.button.isVisible():
            self._light(False)
        self.button.setVisible(False)

    def turn(self, step=1):
        """Take the next one in place of the one that was taken."""
        if len(self.ring) < 2:
            return
        ring, tried = self.ring, self.now
        self.busy = True
        try:
            for _each in ring:
                tried = (tried + step) % len(ring)
                self._put_back()
                before = self._values()
                self._pick(ring[tried])
                self._took(before)
                if self.changed:
                    break   # else it was refused: on to the next
        finally:
            self.busy = False
        self.now = tried
        self._offer()
        if self.button.underMouse():
            self._light(True)

    def _pick(self, each):
        """As if it had been clicked, lit up in the 3D view too."""
        doc, name, path, place = each
        self.heard = False
        Gui.Selection.clearPreselection()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc, name, path, *place)
        if not self.heard:
            self.panel.addSelection(doc, name, path, place)

    def _light(self, on):
        """Light up whose edge it is that the button offers."""
        Gui.Selection.clearPreselection()
        if on and self.ring:
            doc, name, path, place = self.ring[(self.now + 1)
                                               % len(self.ring)]
            picked, sub = from_observer(doc, name, path)
            element = split_path(shown_by(picked, sub))[1]
            Gui.Selection.setPreselection(
                App.getDocument(doc).getObject(name),
                split_path(path)[0] + element, *place)

    # -- as if it had not been clicked ---------------------------------------

    def _values(self):
        obj = self.panel.obj
        return {name: getattr(obj, name) for name in obj.PropertiesList
                if name not in _LEAVE
                and "ReadOnly" not in obj.getEditorMode(name)}

    def _took(self, before):
        """Note what the click has changed."""
        now = self._values()
        self.changed = {name: (value, now[name])
                        for name, value in before.items()
                        if name in now and now[name] != value}

    def _put_back(self):
        for name, (before, _after) in self.changed.items():
            setattr(self.panel.obj, name, before)
        self.changed = {}
        panel, (values, rows) = self.panel, self.state
        for name, value in values.items():
            setattr(panel, name, value)
        if values.get("armed"):
            panel._arm(values["armed"])     # what it asks for, as before
        if hasattr(panel, "refresh"):
            panel.refresh()
        for table, row in rows:
            if row < table.rowCount():
                table.setCurrentCell(row, 0)
                if row < 0:
                    table.clearSelection()

    def _state(self):
        panel = self.panel
        return ({name: getattr(panel, name) for name in _STATE
                 if hasattr(panel, name)},
                [(table, table.currentRow()) for table in
                 panel.form.findChildren(QtWidgets.QTableWidget)])
