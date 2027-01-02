"""GUI smoke test (run as a macro inside the FreeCAD GUI).

    GENSURF_SMOKE_LOG=/tmp/gensurf-smoke.txt \\
        /path/to/FreeCAD --user-cfg /tmp/gensurf-smoke.cfg \\
        tools/gui_smoke.py

Exercises what the headless tests cannot reach: every toolbar command
(create, open its task panel, Apply, Cancel), the task panel of every
operator in edit mode on the 0.28 legacy document, Set Active, and the
toolbar layout. Writes one line per check ("PASS ..." / "FAIL ...") to
$GENSURF_SMOKE_LOG, then quits without saving anything. Python errors
raised inside FreeCAD callbacks are only printed to the console, so also
check the console output for "Traceback".
"""

import os
import re
import shutil
import sys
import tempfile
import traceback

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui, QtWidgets

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.environ.get("GENSURF_SMOKE_LOG",
                     os.path.join(tempfile.gettempdir(), "gensurf-smoke.txt"))
RESULTS = []


class _ControlSpy:
    """Forwards to FreeCADGui.Control and remembers the last panel shown
    (FreeCAD only hands back its own wrapper, not the Python panel)."""

    def __init__(self, real):
        self._real = real
        self.last = None

    def showDialog(self, panel):
        self.last = panel
        return self._real.showDialog(panel)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _GuiSpy:
    def __init__(self, real):
        self._real = real
        self.Control = _ControlSpy(real.Control)

    def __getattr__(self, name):
        return getattr(self._real, name)


SPY = _GuiSpy(Gui)


def _close_leftover_dialog():
    if not Gui.Control.activeDialog():
        return
    panel = SPY.Control.last
    try:
        panel.reject()
    except Exception:  # noqa: BLE001
        Gui.Control.closeDialog()
        if App.ActiveDocument:
            App.ActiveDocument.abortTransaction()


def check(name, fn):
    SPY.Control.last = None
    try:
        detail = fn()
        RESULTS.append(f"PASS {name}" + (f" — {detail}" if detail else ""))
    except Exception as err:  # noqa: BLE001 — report everything
        tb = traceback.format_exc().strip().splitlines()[-3:]
        RESULTS.append(f"FAIL {name}: {err!r} | " + " / ".join(tb))
        _close_leftover_dialog()
    QtWidgets.QApplication.processEvents()


def _pump():
    """Let the window catch up, timers included."""
    for _ in range(3):
        QtWidgets.QApplication.processEvents()


def _active_panel():
    panel = SPY.Control.last
    if panel is None or not Gui.Control.activeDialog():
        raise RuntimeError("no task panel was shown")
    return panel


def _apply_and_cancel(panel):
    from freecad.GenSurf.ui.qt_compat import standard_buttons
    if not standard_buttons() & QtWidgets.QDialogButtonBox.Apply.value:
        raise RuntimeError("Apply button missing")
    panel.getStandardButtons()
    panel.clicked(QtWidgets.QDialogButtonBox.Apply.value)
    panel.reject()
    QtWidgets.QApplication.processEvents()
    if Gui.Control.activeDialog():
        raise RuntimeError("dialog still open after Cancel")


def toolbars():
    """Each GenSurf toolbar is visible and holds exactly its commands, and
    no other toolbar holds a GenSurf command (FreeCAD merges toolbars of
    the same title, so a title check alone passed while the commands sat
    in FreeCAD's own, possibly hidden, toolbar)."""
    from freecad.GenSurf.ui import commands
    mw = Gui.getMainWindow()
    found = {}
    for tb in mw.findChildren(QtWidgets.QToolBar):
        names = [a.objectName() for a in tb.actions() if not a.isSeparator()]
        found[tb.objectName()] = (tb.isVisible(), names)
    problems = []
    for title, items in commands.TOOLBARS:
        visible, names = found.pop(title, (False, None))
        if names != items:
            problems.append(f"{title}: {names} != {items}")
        elif not visible:
            problems.append(f"{title}: hidden")
    for title, (_visible, names) in found.items():
        stray = [n for n in names if n.startswith("GenSurf_")]
        if stray:
            problems.append(f"GenSurf commands in {title!r}: {stray}")
    if problems:
        raise RuntimeError("; ".join(problems))
    return ", ".join(title for title, _items in commands.TOOLBARS)


def create_with_command(name):
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    before = len(doc.Objects)
    commands._COMMANDS[name].Activated()
    QtWidgets.QApplication.processEvents()
    created = len(doc.Objects) - before
    if created < 1:
        raise RuntimeError("no object created")
    _apply_and_cancel(_active_panel())
    if len(doc.Objects) != before:
        raise RuntimeError(
            f"Cancel left {len(doc.Objects) - before} object(s) behind")


def names_unlike_freecad():
    """No GenSurf tool is named like a tool of FreeCAD's own workbenches,
    and one that carries the suffix shows it in the tree too."""
    from freecad.GenSurf.ui import commands

    def plain(text):
        return text.replace("&", "").rstrip(".\u2026 ").lower()
    App.TestEnvironment = True  # no welcome dialog from the BIM workbench
    for name in Gui.listWorkbenches():
        if name not in ("NoneWorkbench", "StartWorkbench", "TestWorkbench"):
            Gui.activateWorkbench(name)
    Gui.activateWorkbench("GenerativeSurfacesWorkbench")
    theirs = {}
    for name in Gui.listCommands():
        if not name.startswith("GenSurf_"):
            info = Gui.Command.get(name).getInfo()
            theirs.setdefault(plain(info["menuText"]), name)
    shared = {text: theirs[plain(text)]
              for _n, _type_id, text, _tip in commands._FEATURES
              if plain(text) in theirs}
    if len(theirs) < 300 or shared:
        raise RuntimeError(f"{len(theirs)} FreeCAD names, shared: {shared}")
    commands._COMMANDS["GenSurf_Loft"].Activated()
    label = App.ActiveDocument.Objects[-1].Label
    _active_panel().reject()
    if not label.startswith("Loft GS"):
        raise RuntimeError(f"tree label {label!r}")
    return f"compared with {len(theirs)} names"


def _numbers(panel):
    """The panel's number fields, top to bottom."""
    return [w for w in panel.form.findChildren(QtWidgets.QAbstractSpinBox)
            if w.property("rawValue") is not None]


def _number(panel, label):
    """The number field with this label."""
    for field in _numbers(panel):
        form = field.parentWidget().layout()
        if isinstance(form, QtWidgets.QFormLayout) and \
                form.labelForField(field) is not None and \
                form.labelForField(field).text() == label:
            return field
    raise RuntimeError(f"no field {label!r}")


def number_fields():
    """Units, more than two decimals, formulas, no rebuild at every key,
    and a number that was typed but not entered when OK is clicked."""
    from PySide6.QtTest import QTest
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    commands._COMMANDS["GenSurf_Sphere"].Activated()
    panel = _active_panel()
    obj = panel.obj
    name = next(n for t, n, *_r in obj.Proxy.PROPERTIES
                if t in ("App::PropertyLength", "App::PropertyDistance"))
    field = _numbers(panel)[0]
    typed = field.findChild(QtWidgets.QLineEdit)
    before = getattr(obj, name).Value

    def enter(text, leave=True):
        field.setFocus()
        typed.selectAll()
        QTest.keyClicks(typed, text)
        if leave:
            panel._finish_typing()  # Tab needs the window in front
    enter("12.3456", leave=False)
    if getattr(obj, name).Value != before:
        raise RuntimeError("the feature changes while a number is typed")
    panel._finish_typing()
    if abs(getattr(obj, name).Value - 12.3456) > 1e-9 or \
            not field.property("text").startswith("12.3456"):
        raise RuntimeError(f"{getattr(obj, name)}, {field.property('text')}")
    enter("1 in")
    if abs(getattr(obj, name).Value - 25.4) > 1e-9:
        raise RuntimeError(f"1 in gives {getattr(obj, name)}")
    obj.setExpression(name, "10 mm + 5 mm")
    doc.recompute()
    if abs(field.property("rawValue") - 15.0) > 1e-9:
        raise RuntimeError("the field does not show the formula's value")
    obj.setExpression(name, None)
    enter("33", leave=False)
    panel.accept()
    if abs(getattr(obj, name).Value - 33.0) > 1e-9:
        raise RuntimeError("OK lost a number that was still being typed")
    doc.undo()
    return "units, decimals, formula, one rebuild per number, OK"


def sketches_stay():
    """Only a sketch that is drawn now joins the active set: not those of
    a file that is opened, nor pasted, imported or redone ones."""
    from freecad.GenSurf.containers import get_active_set, make_construction_set
    doc = App.newDocument("SmokeSketches")
    folder = tempfile.mkdtemp(prefix="gensurf-sketches-")
    try:
        doc.UndoMode = 1
        outside = doc.addObject("Sketcher::SketchObject", "Outside")
        QtWidgets.QApplication.processEvents()
        make_construction_set(doc, "Set")
        doc.openTransaction("sketch")
        drawn = doc.addObject("Sketcher::SketchObject", "Drawn")
        doc.commitTransaction()
        QtWidgets.QApplication.processEvents()
        if drawn not in get_active_set(doc).Group:
            raise RuntimeError("a new sketch does not join the active set")
        doc.copyObject(outside)
        path = os.path.join(folder, "sketches.FCStd")
        doc.saveAs(path)
        doc.mergeProject(path)
        QtWidgets.QApplication.processEvents()
        inside = [o.Name for o in get_active_set(doc).Group]
        if inside != ["Drawn"]:
            raise RuntimeError(f"copied or imported into the set: {inside}")
        App.closeDocument(doc.Name)
        doc = App.openDocument(path)
        QtWidgets.QApplication.processEvents()
        inside = [o.Name for o in get_active_set(doc).Group]
        if inside != ["Drawn"]:
            raise RuntimeError(f"moved on opening the file: {inside}")
    finally:
        App.closeDocument(doc.Name)
        shutil.rmtree(folder, ignore_errors=True)
        App.setActiveDocument("Smoke")
    return "drawn, copied, imported, opened"


def picks_keep_their_place():
    """A pick in a moved container, and one through a link to it."""
    from freecad.GenSurf.ui import commands
    from freecad.GenSurf.ui.picking import resolve
    doc = App.ActiveDocument
    part = doc.addObject("App::Part", "SmokePart")
    line = doc.addObject("Part::Feature", "SmokeLine")
    line.Shape = Part.makeLine((0, 0, 0), (10, 0, 0))
    part.addObject(line)
    part.Placement.Base = App.Vector(0, 50, 0)
    link = doc.addObject("App::Link", "SmokeLink")
    link.LinkedObject = part
    link.Placement.Base = App.Vector(0, 0, 70)
    doc.recompute()
    found = {}
    for root, want in ((part, (line, "Edge1")),
                       (link, (link, "SmokeLine.Edge1"))):
        got = resolve(root, "SmokeLine.Edge1")
        if (got[0].Name, got[1]) != (want[0].Name, want[1]):
            raise RuntimeError(f"{root.Name}: {got[0].Name}, {got[1]}")
        for first in (True, False):  # picked before, or in the panel
            Gui.Selection.clearSelection()
            if first:
                Gui.Selection.addSelection(
                    doc.Name, root.Name, "SmokeLine.Edge1")
            commands._COMMANDS["GenSurf_Extrude"].Activated()
            panel = _active_panel()
            if not first:
                Gui.Selection.addSelection(
                    doc.Name, root.Name, "SmokeLine.Edge1")
            doc.recompute()
            box = panel.obj.Shape.BoundBox
            found[root.Name, first] = (round(box.YMin), round(box.ZMin))
            panel.reject()
    Gui.Selection.clearSelection()
    want = {("SmokePart", True): (50, 0), ("SmokePart", False): (50, 0),
            ("SmokeLink", True): (0, 70), ("SmokeLink", False): (0, 70)}
    for key, (y, z) in want.items():
        if found[key] != (y, z):
            raise RuntimeError(f"{key}: {found[key]} instead of {(y, z)}")
    return "before and in the panel, moved container, link"


def extend_several_edges():
    """Extend: edges picked before and in the panel, and what it hides."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    plate = doc.addObject("Part::Feature", "SmokePlate")
    plate.Shape = Part.makePlane(20, 20)
    wall = doc.addObject("Part::Feature", "SmokeWall")
    wall.Shape = Part.makePlane(5, 5, App.Vector(30, 0, 0),
                                App.Vector(1, 0, 0))
    doc.recompute()
    Gui.Selection.clearSelection()
    for name in ("Edge1", "Edge2"):
        Gui.Selection.addSelection(doc.Name, plate.Name, name)
    commands._COMMANDS["GenSurf_Extend"].Activated()
    panel = _active_panel()
    ex = panel.obj
    try:
        doc.recompute()
        areas = [round(ex.Shape.Area, 3)]
        if ex.Boundary[1] != ["Edge1", "Edge2"]:
            raise RuntimeError(f"picked before: {ex.Boundary[1]}")
        panel._arm("Boundary")
        for name in ("Edge3", "Edge4"):
            Gui.Selection.addSelection(doc.Name, plate.Name, name)
        areas.append(round(ex.Shape.Area, 3))
        if areas != [900.0, 1600.0]:
            raise RuntimeError(f"areas {areas}")
        panel._clear("Boundary")
        edge = next(f"Edge{i}" for i, e in enumerate(plate.Shape.Edges, 1)
                    if e.CenterOfMass.x > 19)
        Gui.Selection.addSelection(doc.Name, plate.Name, edge)
        hidden = [panel._boxes["UpTo"].isHidden()]
        press = {b.text(): b for b in
                 panel.form.findChildren(QtWidgets.QPushButton)}
        press["Shorten"].click()
        areas = [round(ex.Shape.Area, 3)]
        press["Extend"].click()
        areas.append(round(ex.Shape.Area, 3))
        if areas != [200.0, 600.0]:
            raise RuntimeError(f"shorter and longer: {areas}")
        press["Up to"].click()
        hidden.append(panel._boxes["UpTo"].isHidden())
        if hidden != [True, False] or panel.armed != "UpTo":
            raise RuntimeError(f"hidden {hidden}, armed {panel.armed}")
        Gui.Selection.addSelection(doc.Name, wall.Name, "Face1")
        if abs(ex.Shape.BoundBox.XMax - 30.0) > 1e-6:
            raise RuntimeError(f"stops at {ex.Shape.BoundBox.XMax}")
    finally:
        panel.reject()
        Gui.Selection.clearSelection()
    return "two edges, four edges, shorter, up to a plane"


def untrim_face_and_edges():
    """Untrim: a face, its holes, then one edge; only what matters shows."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    plate = doc.addObject("Part::Feature", "SmokeTrimmed")
    corners = [App.Vector(x, y) for x, y in (
        (0, 0), (20, 0), (20, 14), (14, 20), (0, 20), (0, 0))]
    plate.Shape = Part.Face(Part.makePolygon(corners)).cut(
        Part.makeCylinder(2, 4, App.Vector(7, 7, -2))).Faces[0]
    doc.recompute()
    full, hole = 400.0, round(12.5663706, 3)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, plate.Name, "Face1")
    commands._COMMANDS["GenSurf_Untrim"].Activated()
    panel = _active_panel()
    untrim = panel.obj
    try:
        doc.recompute()
        press = {b.text(): b for b in
                 panel.form.findChildren(QtWidgets.QPushButton)}
        areas = []
        for name in ("Everything", "Holes", "Outline"):
            press[name].click()
            areas.append(round(untrim.Shape.Area, 3))
        if areas != [full, full - 18.0, round(full - hole, 3)]:
            raise RuntimeError(f"areas {areas}")
        hidden = [press["Extend edges"].isVisibleTo(panel.form)]
        panel._clear("Elements")
        edge = min(range(len(plate.Shape.Edges)), key=lambda i: plate.Shape
                   .Edges[i].CenterOfMass.distanceToPoint(
                       App.Vector(17, 17)))
        Gui.Selection.addSelection(doc.Name, plate.Name, f"Edge{edge + 1}")
        hidden += [press["Extend edges"].isVisibleTo(panel.form),
                   press["Holes"].isVisibleTo(panel.form)]
        if hidden != [False, True, False]:
            raise RuntimeError(f"shown {hidden}")
        if abs(untrim.Shape.Area - (full - hole)) > 1e-2:
            raise RuntimeError(f"corner {untrim.Shape.Area}")
    finally:
        panel.reject()
        Gui.Selection.clearSelection()
    return "everything, holes, outline, one corner"


def comb_on_a_surface(folder):
    """Comb: drawn with its object, hidden with it, there after opening."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeComb")
    path = os.path.join(folder, "comb.FCStd")

    def drawn(comb):
        return comb.ViewObject.Proxy.drawing.content.getNumChildren()
    try:
        ball = doc.addObject("Part::Feature", "Ball")
        ball.Shape = Part.makeSphere(10)
        doc.recompute()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, ball.Name, "Face1")
        commands._COMMANDS["GenSurf_CurvatureComb"].Activated()
        panel = _active_panel()
        comb = panel.obj
        doc.recompute()
        press = {b.text(): b for b in
                 panel.form.findChildren(QtWidgets.QPushButton)}
        shown = [press[t].isVisibleTo(panel.form) for t in ("U", "Distance")]
        comb.Sections = "Planes"
        doc.recompute()
        if shown != [True, False] or not comb.Labels or drawn(comb) < 3:
            raise RuntimeError(f"{shown} {comb.Labels} {drawn(comb)}")
        panel.accept()
        name = comb.Name
        doc.saveAs(path)
        App.closeDocument(doc.Name)
        doc = App.openDocument(path)
        QtWidgets.QApplication.processEvents()
        again = doc.getObject(name)
        if drawn(again) < 3:
            raise RuntimeError("nothing drawn after opening the file")
    finally:
        Gui.Selection.clearSelection()
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        App.closeDocument(doc.Name)
    return "teeth, labels, reopened"


def zebra_stripes():
    """Zebra: on for everything, follows changes, leaves nothing behind."""
    from freecad.GenSurf.ui import zebra
    doc = App.newDocument("SmokeZebra")
    wait = QtCore.QEventLoop()

    def pause(ms):
        QtCore.QTimer.singleShot(ms, wait.quit)
        wait.exec()
    try:
        ball = doc.addObject("Part::Feature", "Ball")
        ball.Shape = Part.makeSphere(10)
        doc.recompute()
        button = Gui.Command.get("GenSurf_Zebra").getAction()[0]
        Gui.runCommand("GenSurf_Zebra")
        view = zebra.running(doc)
        if not (view and button.isChecked() and Gui.Control.activeDialog()):
            raise RuntimeError("not on")
        before = view.coats["Ball"].points.point.getNum()
        ball.Shape = Part.makeBox(5, 5, 5)
        doc.addObject("Part::Feature", "Later").Shape = Part.makeBox(1, 1, 1)
        pause(400)
        after = view.coats["Ball"].points.point.getNum()
        if after >= before or "Later" not in view.coats:
            raise RuntimeError(f"changes: {before}, {after}, "
                               f"{sorted(view.coats)}")
        Gui.Control.closeDialog()
        Gui.runCommand("GenSurf_Zebra")
        left = [o.Name for o in doc.Objects
                if zebra._parts(o.ViewObject.RootNode, zebra._MARK)]
        if left or zebra.running(doc) or button.isChecked():
            raise RuntimeError(f"left behind: {left}")
        return f"{before} points, then {after}"
    finally:
        zebra.switch_off(doc)
        App.closeDocument(doc.Name)


def zebra_on_what_is_deleted():
    """Zebra: a deleted object takes its stripes along and brings back one
    set; without the only chosen one it is off."""
    from freecad.GenSurf.ui import zebra
    doc = App.newDocument("SmokeZebraDeleted")
    doc.UndoMode = 1
    wait = QtCore.QEventLoop()

    def pause():
        QtCore.QTimer.singleShot(400, wait.quit)
        wait.exec()

    def stripes():
        return {o.Name: len(zebra._parts(o.ViewObject.RootNode, zebra._MARK))
                for o in doc.Objects}
    try:
        for name in ("One", "Two"):
            doc.addObject("Part::Feature", name).Shape = Part.makeSphere(5)
        doc.recompute()
        zebra.switch_on(doc)
        usual = stripes()
        doc.openTransaction("delete")
        doc.removeObject("One")
        doc.commitTransaction()
        pause()
        doc.undo()
        pause()
        if stripes() != usual or not usual["One"]:
            raise RuntimeError(f"{usual}, after undo {stripes()}")
        zebra.switch_on(doc, [doc.One])
        doc.removeObject("One")
        pause()
        if zebra.running(doc) or stripes() != {"Two": 0}:
            raise RuntimeError(f"still on: {stripes()}")
        return "off with the last one"
    finally:
        zebra.switch_off(doc)
        App.closeDocument(doc.Name)


def selected_before_the_tool():
    """What is selected goes where it fits; a second click adds nothing;
    the Extract panel says what is wrong."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    box = doc.addObject("Part::Feature", "SmokeBefore")
    box.Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    told = []
    for command, picks, filled in (
            ("GenSurf_Blend", ("Edge1", "Edge5"), ("Curve1", "Curve2")),
            ("GenSurf_BridgeCurve", ("Vertex1", "Vertex5"),
             ("Point1", "Point2")),
            ("GenSurf_Projection", ("Face6", "Edge9"), ("Support", "Base"))):
        Gui.Selection.clearSelection()
        for sub in picks:
            Gui.Selection.addSelection(doc.Name, box.Name, sub)
        commands._COMMANDS[command].Activated()
        panel = _active_panel()
        now = [getattr(panel.obj, name) for name in filled]
        panel.reject()
        if now != [(box, [sub]) for sub in picks]:
            told.append(f"{command}: {now}")
    Gui.Selection.clearSelection()
    commands._COMMANDS["GenSurf_Heal"].Activated()
    panel = _active_panel()
    for _n in range(2):
        panel.addSelection(doc.Name, box.Name, "Face1", (0, 0, 0))
    if panel.obj.Elements != [(box, ("Face1",))]:
        told.append(f"picked twice: {panel.obj.Elements}")
    panel.reject()
    commands._COMMANDS["GenSurf_Extract"].Activated()
    panel = _active_panel()
    panel.addSelection(doc.Name, box.Name, "Edge1", (0, 0, 0))
    fine = panel.notes.text()
    panel.obj.Elements = [(box, ["Edge99"])]
    panel._recompute()
    if fine or "Edge99" not in panel.notes.text():
        told.append(f"Extract says {fine!r}, {panel.notes.text()!r}")
    panel.reject()
    doc.removeObject(box.Name)
    if told:
        raise RuntimeError("; ".join(told))
    return "two edges, two corners, a face and an edge"


def also_here():
    """Edges and corners that lie on each other: the panel offers the others
    that are there, and takes them in place of what was clicked."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeAlsoHere")

    def sheet(name, *corners):
        out = doc.addObject("Part::Feature", name)
        corners = [App.Vector(*each) for each in corners]
        out.Shape = Part.Face(Part.makePolygon(corners + corners[:1]))
        return out

    def name(obj, kind, *place):
        """The edge or corner of an object that is there."""
        return next(f"{kind}{n}" for n, part in enumerate(
            getattr(obj.Shape, {"Edge": "Edges", "Vertex": "Vertexes"}[kind]),
            1) if part.BoundBox.Center.isEqual(App.Vector(*place), 1e-6))

    def picks(obj, prop):
        found = getattr(obj, prop) or []
        return [(o.Name, *subs) for o, subs in (
            found if isinstance(found, list) else [found])]

    def expect(what, found, wanted):
        if found != wanted:
            raise RuntimeError(f"{what}: {found}, not {wanted}")

    def opened(tool):
        Gui.Selection.clearSelection()
        commands._COMMANDS[tool].Activated()
        _pump()
        return _active_panel()

    def click(obj, sub, *place):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, obj.Name, sub, *place)
        _pump()

    try:
        left = sheet("Left", (0, 0, 0), (40, 0, 0), (40, 30, 0), (0, 30, 0))
        right = sheet("Right", (40, 0, 0), (80, 0, 15), (80, 30, 15),
                      (40, 30, 0))
        holder = doc.addObject("App::Part", "Holder")
        inner = sheet("Inner", (40, 0, 0), (40, 0, -30), (40, 30, -30),
                      (40, 30, 0))
        holder.addObject(inner)
        sheet("Below", (40, 0, -80), (60, 0, -80), (60, 30, -80),
              (40, 30, -80))       # seen in the same place, but far behind
        doc.recompute()
        view = Gui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        _pump()
        seam = {obj.Name: name(obj, "Edge", 40, 15, 0)
                for obj in (left, right, inner)}

        panel = opened("GenSurf_Extrude")
        click(left, seam["Left"], 40, 15, 0)
        button = panel.also.button
        if button.isHidden() or "Right" not in button.text():
            raise RuntimeError(f"offers {button.text()!r}")
        for wanted in ("Right", "Inner", "Left"):
            button.click()
            _pump()
            expect("taken instead", picks(panel.obj, "Profile"),
                   [(wanted, seam[wanted])])
            expect("waits for", panel.armed, "DirectionRef")
        panel.also._light(True)
        lit = Gui.Selection.getPreselection()
        expect("lit up", (lit.ObjectName, *lit.SubElementNames),
               ("Right", "Face1"))
        panel.also._light(False)
        panel.obj.Profile = (left, ["Edge1"])   # chosen in another way
        if not button.isHidden():
            raise RuntimeError("offers to take back what came later")
        panel.reject()

        # a list: the same place clicked again offers only what is missing
        panel = opened("GenSurf_Translate")
        for _ in range(2):
            click(left, seam["Left"], 40, 15, 0)
        panel.also.button.click()
        _pump()
        expect("both", picks(panel.obj, "Elements"),
               [("Left", seam["Left"]), ("Right", seam["Right"])])
        panel.reject()

        # corners, and the keys in the 3D view
        panel = opened("GenSurf_Spline")
        corner = {obj.Name: name(obj, "Vertex", 40, 0, 0)
                  for obj in (left, right, inner)}
        click(right, corner["Right"], 40, 0, 0)
        for key, wanted in ((QtCore.Qt.Key_Down, "Left"),
                            (QtCore.Qt.Key_Down, "Inner"),
                            (QtCore.Qt.Key_Up, "Left")):
            panel.also.keys.place = QtGui.QCursor.pos()
            for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                QtWidgets.QApplication.sendEvent(
                    view.graphicsView(), QtGui.QKeyEvent(
                        kind, key, QtCore.Qt.NoModifier))
            _pump()
            expect("by key", picks(panel.obj, "Points"),
                   [(wanted, corner[wanted])])
        panel.reject()
        if panel.also is not None:
            raise RuntimeError("it still listens after the panel has closed")
    finally:
        if Gui.Control.activeDialog():
            _active_panel().reject()
        App.closeDocument(doc.Name)
        if App.listDocuments().get("Smoke"):
            App.setActiveDocument("Smoke")


def cut_by_clicking():
    """Cut: two cutters, and a click on the part to keep."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    plate = doc.addObject("Part::Feature", "SmokeCutPlate")
    plate.Shape = Part.makePlane(100, 100)
    walls = []
    for a, b in (((40, -5), (40, 80)), ((45, 30), (90, 30))):
        wall = doc.addObject("Part::Feature", "SmokeCutter")
        wall.Shape = Part.makeLine(
            App.Vector(*a, -10), App.Vector(*b, -10)).extrude(
                App.Vector(0, 0, 20))
        walls.append(wall)
    doc.recompute()
    Gui.Selection.clearSelection()
    commands._COMMANDS["GenSurf_Split"].Activated()
    panel = _active_panel()
    cut = panel.obj
    try:
        for picked in (plate, *walls):
            Gui.Selection.addSelection(doc.Name, picked.Name, "Face1")
            QtWidgets.QApplication.processEvents()
        areas = []
        for x, y in ((10, 10), (80, 10), (80, 90)):
            Gui.Selection.addSelection(
                doc.Name, plate.Name, "Face1", x, y, 0)
            areas.append(round(cut.Shape.Area))
            for _n in range(3):
                QtWidgets.QApplication.processEvents()
        if areas != [4000, 1800, 4200] or len(cut.Cutters) != 2:
            raise RuntimeError(f"{areas}, {len(cut.Cutters)} cutters")
        if panel.count.text() != "3 of 3":
            raise RuntimeError(f"count: {panel.count.text()}")
        panel.steps[1].click()
        if round(cut.Shape.Area) != 4000:
            raise RuntimeError(f"next: {cut.Shape.Area}")
    finally:
        panel.reject()
        Gui.Selection.clearSelection()
    if not plate.ViewObject.Visibility:
        raise RuntimeError("the element stayed hidden")
    return "three parts, by click and with Next"


def nothing_left_half_done():
    """An error while a tool starts takes everything back."""
    from freecad.GenSurf.ui import commands, task_panels
    doc = App.ActiveDocument
    before = [o.Name for o in doc.Objects]
    kept = task_panels.FeatureTaskPanel._arm_first_empty

    def broken(self):
        raise RuntimeError("made to fail")
    task_panels.FeatureTaskPanel._arm_first_empty = broken
    try:
        commands._COMMANDS["GenSurf_Extrude"].Activated()
    except RuntimeError as err:
        if "made to fail" not in str(err):
            raise
    else:
        raise RuntimeError("the error was hidden")
    finally:
        task_panels.FeatureTaskPanel._arm_first_empty = kept
    if Gui.Control.activeDialog() or doc.HasPendingTransaction or \
            [o.Name for o in doc.Objects] != before:
        raise RuntimeError("something is left: " + ", ".join(
            o.Name for o in doc.Objects if o.Name not in before))
    return "no object, no open undo step, no panel"


def sweep_ruled_mode_and_length():
    """Sweep Ruled panel: the length field follows the chosen mode."""
    from freecad.GenSurf.ui import commands
    commands._COMMANDS["GenSurf_SweepRuled"].Activated()
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    combo = panel.form.findChild(QtWidgets.QComboBox)
    spin = _number(panel, "Length 1")
    seen = []
    for mode in ("Between rails", "Angle to surface", "Between rails"):
        combo.setCurrentText(mode)
        seen.append((panel.obj.Length1.Value, spin.property("rawValue")))
    panel.reject()
    if seen != [(0.0, 0.0), (20.0, 20.0), (0.0, 0.0)]:
        raise RuntimeError(f"(property, field): {seen}")


def sweep_that_touches():
    """Sweep Ruled touching a tube: only its own slots and values show,
    and the panel says which solution it is."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    for name, shape in (
            ("SmokePost", Part.makeLine(App.Vector(30, 0, 0),
                                        App.Vector(30, 0, 40))),
            ("SmokeTube", Part.makeCylinder(10, 40).Faces[0])):
        doc.addObject("Part::Feature", name).Shape = shape
    doc.recompute()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.SmokePost, "Edge1")
    commands._COMMANDS["GenSurf_SweepRuled"].Activated()
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    obj = panel.obj
    panel.form.findChild(QtWidgets.QComboBox).setCurrentText(
        "Tangent to surface")
    QtWidgets.QApplication.processEvents()
    Gui.Selection.addSelection(doc.SmokeTube, "Face1")
    QtWidgets.QApplication.processEvents()
    panel._recompute()
    panel._tell()
    slots = {name for name, box in panel._boxes.items()
             if not box.isHidden()}
    area, finding = obj.Shape.Area, obj.Proxy.finding
    told = panel.notes.text()
    panel.reject()
    for name in ("SmokePost", "SmokeTube"):
        doc.removeObject(name)
    if abs(area - 40 * 800 ** 0.5) > 1e-3 or finding != "2 solutions: 0 to 1":
        raise RuntimeError(f"area {area}, {finding!r}")
    if slots != {"Rail1", "TangentSurface1"} or finding not in told:
        raise RuntimeError(f"{slots}, {told!r}")


def line_where_clicked():
    """Isoparametric Curve: a click places the line, a second click on the
    same face moves it, and the fields follow."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    flat = doc.addObject("Part::Feature", "SmokeFlat")
    flat.Shape = Part.makePlane(60, 40)
    doc.recompute()
    Gui.Selection.clearSelection()
    commands._COMMANDS["GenSurf_IsoparametricCurve"].Activated()
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    obj, seen = panel.obj, []
    for place in ((15, 30, 0), (30, 10, 0)):
        Gui.Selection.addSelection(doc.Name, flat.Name, "Face1", *place)
        QtWidgets.QApplication.processEvents()
        seen.append((obj.PositionV, _numbers(panel)[1].property("rawValue"),
                     obj.Shape.BoundBox.YMin, len(obj.Surfaces)))
    panel.reject()
    doc.removeObject("SmokeFlat")
    if [tuple(round(x, 6) for x in s) for s in seen] != [
            (75, 75, 30, 1), (25, 25, 10, 1)]:
        raise RuntimeError(f"{seen}")


def network_by_clicking():
    """Network: curves are clicked one after the other in any order, named
    in the 3D view, and a support that is picked is met tangent."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    ends = [((0, 0), (60, 0)), ((20, 0), (20, 40)), ((0, 40), (60, 40)),
            ((60, 0), (60, 40)), ((0, 0), (0, 40))]
    lines = []
    for a, b in ends:
        obj = doc.addObject("Part::Feature", "SmokeGrid")
        obj.Shape = Part.makeLine((*a, 0), (*b, 0))
        lines.append(obj)
    flat = doc.addObject("Part::Feature", "SmokeFlat")
    flat.Shape = Part.makePlane(60, 20, App.Vector(0, -20, 0))
    doc.recompute()
    Gui.Selection.clearSelection()
    commands._COMMANDS["GenSurf_Network"].Activated()
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    obj = panel.obj
    for made in lines:
        Gui.Selection.addSelection(made, "Edge1")
        QtWidgets.QApplication.processEvents()
    area, told = obj.Shape.Area, panel.notes.text()
    named = sorted(text for _point, text in obj.Proxy.marks().names)
    drawn = panel.overlay.content.getNumChildren()
    panel._arm("FirstAlongSupport")
    Gui.Selection.addSelection(flat, "Face1")
    QtWidgets.QApplication.processEvents()
    chosen = obj.FirstAlongContinuity, "First along: 0.00°" in \
        obj.Proxy.finding
    panel.reject()
    for made in (*lines, flat):
        doc.removeObject(made.Name)
    if abs(area - 2400) > 1e-3 or "2 along, 3 across" not in told:
        raise RuntimeError(f"area {area}, {told!r}")
    if named != ["Across 1", "Across 2", "Across 3", "Along 1", "Along 2"] \
            or drawn < 6:
        raise RuntimeError(f"{named}, {drawn} drawn")
    if chosen != ("G1 Tangent", True):
        raise RuntimeError(f"{chosen}")


def keep_one_piece():
    """A result in two pieces offers Nearest Piece, which then opens with
    it filled in."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    made = [doc.addObject("Part::Feature", name)
            for name in ("SmokeWave", "SmokeLevel")]
    made[0].Shape = Part.makePolygon(
        [App.Vector(x, 0, (-1) ** x * 3) for x in range(3)])
    made[1].Shape = Part.makePlane(20, 20, App.Vector(-5, -10, 0))
    doc.recompute()
    Gui.Selection.clearSelection()
    for obj, sub in zip(made, ("", "Face1")):
        Gui.Selection.addSelection(obj, sub)
    commands._COMMANDS["GenSurf_Intersection"].Activated()
    QtWidgets.QApplication.processEvents()
    first = _active_panel()
    cross = first.obj
    first._recompute()
    first._tell()
    if first.one_piece.isHidden():
        raise RuntimeError("no offer: " + first.notes.text())
    first.one_piece.click()
    for _ in range(5):
        QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    piece = panel.obj
    filled = piece.Proxy.TYPE_ID, piece.Source and piece.Source[0].Name
    offer = panel.one_piece.isHidden()
    Gui.Selection.addSelection(made[1], "Vertex1")
    QtWidgets.QApplication.processEvents()
    kind = piece.Shape.ShapeType
    panel.reject()
    source = cross.Name
    for name in [source] + [o.Name for o in made]:
        doc.removeObject(name)
    if filled != ("GenSurf::NearestPiece", source) or not offer or \
            kind != "Vertex":
        raise RuntimeError(f"{filled}, {offer}, {kind}")


def developable_panel():
    """Developable Surface: end buttons, flat shape on and off, lines on
    the surface, Cancel; the flat shape opens the same panel."""
    from pivy import coin  # noqa: F401 — the 3D view needs it loaded
    from freecad.GenSurf.features.flat_shape import flat_shape_of
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    rails = []
    for name, points in (
            ("SmokeSheer", [(0, 0, 90), (200, 85, 67), (480, 74, 70)]),
            ("SmokeChine", [(25, 0, 25), (200, 56, 11), (475, 53, 14)])):
        curve = Part.BSplineCurve()
        curve.interpolate([App.Vector(*p) for p in points])
        rail = doc.addObject("Part::Feature", name)
        rail.Shape = curve.toShape()
        rails.append(rail)
    doc.recompute()
    before = len(doc.Objects)
    Gui.Selection.clearSelection()
    for rail in rails:
        Gui.Selection.addSelection(rail, "Edge1")
    scene = Gui.ActiveDocument.ActiveView.getSceneGraph()
    nodes = scene.getNumChildren()
    commands._COMMANDS["GenSurf_Developable"].Activated()
    panel = _active_panel()
    obj = panel.obj
    QtWidgets.QApplication.processEvents()
    if panel.verdict.text() != "Flattens exactly" or \
            scene.getNumChildren() != nodes + 1 or \
            not panel.lines.content.getNumChildren():
        raise RuntimeError(f"{panel.verdict.text()!r}, no lines drawn")
    whole = obj.Shape.Area
    for button in panel.form.findChildren(QtWidgets.QPushButton):
        if button.text() == "Stop":
            button.click()
    if (obj.Start, obj.End) != ("Stop", "Stop") or \
            not obj.Shape.Area < whole or \
            "not used" not in panel.details.text():
        raise RuntimeError(f"Stop: {panel.details.text()!r}")
    panel.flat.setChecked(False)
    if flat_shape_of(obj) is not None:
        raise RuntimeError("the flat shape is still there")
    panel.flat.setChecked(True)
    flat = flat_shape_of(obj)
    if flat is None or flat.Shape.isNull():
        raise RuntimeError("no flat shape")
    panel.accept()
    if scene.getNumChildren() != nodes:
        raise RuntimeError("the lines stay after OK")
    flat.ViewObject.Proxy.doubleClicked(flat.ViewObject)
    if _active_panel().obj is not obj:
        raise RuntimeError("the flat shape opens another panel")
    _active_panel().reject()
    doc.undo()
    if len(doc.Objects) != before:
        raise RuntimeError("undo left something behind")
    return "exact, stop, flat shape on and off, lines, double-click, undo"


def blend_corners():
    """Blend: a button for each of the four corners, and their names in
    the 3D view; Cancel puts everything back."""
    from pivy import coin  # noqa: F401 — the 3D view needs it loaded
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    path = os.path.join(tempfile.mkdtemp(prefix="gensurf-blend-"),
                        "demo.FCStd")
    shutil.copyfile(os.path.join(REPO, "tests", "data",
                                 "GenSurf_Demo.FCStd"), path)
    doc = App.openDocument(path)
    try:
        QtWidgets.QApplication.processEvents()  # deferred repairs run here
        blend = doc.getObject("Blend")
        scene = Gui.getDocument(doc.Name).ActiveView.getSceneGraph()
        nodes = scene.getNumChildren()
        open_feature_dialog(blend)
        panel = _active_panel()
        names = ("AlignStart1", "AlignEnd1", "AlignStart2", "AlignEnd2")
        buttons = [panel.form.findChild(QtWidgets.QPushButton, n)
                   for n in names]
        if None in buttons or any(b.isChecked() for b in buttons):
            raise RuntimeError(f"buttons {buttons}")
        if scene.getNumChildren() != nodes + 1 or \
                panel.overlay.content.getNumChildren() != 4:
            raise RuntimeError("the corners are not named in the 3D view")
        for k, button in enumerate(buttons):
            before = blend.Shape.Area
            button.click()
            if [getattr(blend, n) for n in names] != \
                    [i <= k for i in range(4)] or blend.Shape.Area == before:
                raise RuntimeError(f"{names[k]} did nothing")
        panel.reject()
        if any(getattr(blend, n) for n in names) or \
                scene.getNumChildren() != nodes:
            raise RuntimeError("Cancel left something behind")
    finally:
        App.closeDocument(doc.Name)
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    return "four buttons, four names, cancel"


def smooth_curve():
    """Smooth Curve: the options follow the way it works, the panel says
    what was measured, the 3D view shows where, and Cancel leaves
    nothing."""
    from pivy import coin  # noqa: F401 — the 3D view needs it loaded
    from freecad.GenSurf.features import make_smooth_curve
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("SmokeSmooth")
    try:
        line = doc.addObject("Part::Feature", "Bent")
        line.Shape = Part.makePolygon([
            App.Vector(0, 0, 0), App.Vector(50, 0, 0), App.Vector(100, 2, 0),
            App.Vector(100, 60, 0)])
        doc.recompute()
        scene = Gui.getDocument(doc.Name).ActiveView.getSceneGraph()
        nodes = scene.getNumChildren()
        curve = make_smooth_curve(doc)
        open_feature_dialog(curve)
        panel = _active_panel()
        for n in (1, 2, 3):
            panel.addSelection(doc.Name, line.Name, f"Edge{n}", (0, 0, 0))
        doc.recompute()
        if len(curve.Shape.Edges) != 4 or \
                "Largest deviation" not in panel.notes.text() or \
                "1 corner" not in panel.notes.text():
            raise RuntimeError(f"{len(curve.Shape.Edges)} edges, notes "
                               f"{panel.notes.text()!r}")
        # where it deviates, where a break was, and the corner that stays
        drawn = panel.overlay.content.getNumChildren()
        if scene.getNumChildren() != nodes + 1 or drawn != 3:
            raise RuntimeError(f"{drawn} marks in the 3D view")
        curve.Change = "Whole curve"
        panel._changed("Change")
        doc.recompute()
        if not {"Continuity", "JumpsUpTo"} <= curve.Proxy.unused(curve) or \
                len(curve.Shape.Edges) != 2:
            raise RuntimeError(f"whole: {len(curve.Shape.Edges)} edges")
        panel.reject()
        if scene.getNumChildren() != nodes:
            raise RuntimeError("marks stay in the 3D view")
    finally:
        App.closeDocument(doc.Name)
    return "options, notes, three marks, cancel"


def fill_panel():
    """Fill: edges by clicking, one list with a continuity for each, what
    was measured at them in the list and in the 3D view; Cancel."""
    from pivy import coin  # noqa: F401 — the 3D view needs it loaded
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeFill")
    try:
        ball = doc.addObject("Part::Feature", "Ball")
        ball.Shape = Part.makeSphere(30).cut(
            Part.makeBox(30, 30, 80, App.Vector(-10, -10, 0)))
        face = next(k for k, f in enumerate(ball.Shape.Faces, 1)
                    if isinstance(f.Surface, Part.Sphere))
        own = ball.Shape.Faces[face - 1]
        names = [f"Edge{k}" for k, e in enumerate(ball.Shape.Edges, 1)
                 if any(e.isSame(x) for x in own.Edges)
                 and e.BoundBox.ZMin > 5 and not e.Degenerated]
        loose = doc.addObject("Part::Feature", "Loose")
        loose.Shape = Part.makeLine(App.Vector(0, 0, 90),
                                    App.Vector(9, 0, 90))
        scene = Gui.getDocument(doc.Name).ActiveView.getSceneGraph()
        nodes = scene.getNumChildren()
        commands._COMMANDS["GenSurf_Fill"].Activated()
        panel = _active_panel()
        fill = panel.obj
        for name in names:
            Gui.Selection.addSelection(ball, name)
            _pump()
        if len(panel._rows) != len(names) or not fill.Shape.isValid():
            raise RuntimeError(f"{len(panel._rows)} rows for {names}: "
                               f"{panel.notes.text()!r}")
        buttons, result = panel._rows["Ball", names[0]]
        if not buttons[1].isChecked() or "°" not in result.text():
            raise RuntimeError(f"no result: {result.text()!r}")
        buttons[2].click()
        if fill.BoundaryCurvature != [(ball, (names[0],))] or \
                "%" not in panel._rows["Ball", names[0]][1].text():
            raise RuntimeError("Curvature was not taken")
        if list(panel._rows)[0] != ("Ball", names[0]):
            raise RuntimeError("the list changed its order")
        if panel.overlay.content.getNumChildren() != len(names):
            raise RuntimeError("the edges are not marked in the 3D view")
        shown = {slot for slot, box in panel._boxes.items()
                 if box.isVisibleTo(panel.form)}
        if shown != {"Supports", "PassingPoints", "PassingCurves"}:
            raise RuntimeError(f"inputs shown: {shown}")
        Gui.Selection.addSelection(loose, "Edge1")
        _pump()
        if fill.Boundary != [(loose, ("Edge1",))]:
            raise RuntimeError("a curve was not taken as Position")
        Gui.Selection.addSelection(loose, "Edge1")
        _pump()
        if fill.Boundary or len(panel._rows) != len(names):
            raise RuntimeError("a second click did not take it out")
        said = panel._rows["Ball", names[0]][1].text()
        panel.reject()
        if scene.getNumChildren() != nodes or len(doc.Objects) != 2:
            raise RuntimeError("Cancel left something behind")
        return f"{len(names)} edges, {said}"
    finally:
        App.closeDocument(doc.Name)


def smooth_fillet():
    """Edge Fillet: Curvature shows two more options, and says what came
    out."""
    from freecad.GenSurf.features import make_edge_fillet
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("SmokeFillet")
    try:
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(40, 30, 20)
        fillet = make_edge_fillet(doc)
        fillet.Edges = [(box, ["Edge1", "Edge2"])]
        fillet.Radius = 2
        doc.recompute()
        open_feature_dialog(fillet)
        panel = _active_panel()
        labels = {w.text(): w for w in panel.form.findChildren(
            QtWidgets.QLabel)}
        extra = [labels[n] for n in ("Lead-in", "Radius of")]
        press = {b.text(): b for b in panel.form.findChildren(
            QtWidgets.QPushButton)}
        if any(w.isVisibleTo(panel.form) for w in extra):
            raise RuntimeError("options of no use are shown")
        press["Curvature"].click()
        if not all(w.isVisibleTo(panel.form) for w in extra) or \
                "Arc in the middle" not in panel.notes.text():
            raise RuntimeError(f"Curvature: {panel.notes.text()!r}")
        before = fillet.Shape.Volume
        press["Round fillet it replaces"].click()
        if fillet.Shape.Volume <= before or not fillet.Shape.isValid():
            raise RuntimeError("the radius did not change its meaning")
        panel.accept()
        return fillet.Proxy.finding.splitlines()[0]
    finally:
        App.closeDocument(doc.Name)


def rolled_fillet():
    """Surface Fillet: across three supports, then up to a contact line and
    along a spine, all by clicks; OK hides what the fillet takes the place
    of."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeRolled")
    try:
        box = Part.makeBox(100, 12, 30)
        sides = []
        for way in ((0, -1, 0), (0, 1, 0), (0, 0, 1)):
            sides.append(doc.addObject("Part::Feature", "Side"))
            sides[-1].Shape = next(
                f for f in box.Faces
                if (f.normalAt(0, 0) - App.Vector(*way)).Length < 1e-6)
        line = doc.addObject("Part::Feature", "Line")
        line.Shape = Part.makeLine(App.Vector(0, 0, 21),
                                   App.Vector(100, 0, 24))
        spine = doc.addObject("Part::Feature", "Spine")
        spine.Shape = Part.makeLine(App.Vector(0, 6, 30),
                                    App.Vector(100, 6, 30))
        doc.recompute()
        Gui.Selection.clearSelection()
        for side in sides[:2]:
            Gui.Selection.addSelection(side, "Face1")
        commands._COMMANDS["GenSurf_SurfaceFillet"].Activated()
        _pump()
        panel = _active_panel()
        fillet = panel.obj
        press = {b.text(): b for b in panel.form.findChildren(
            QtWidgets.QPushButton)}

        def shown():
            return {p for p, box in panel._boxes.items()
                    if box.isVisibleTo(panel.form)}
        if shown() != {"Support1", "Support2", "Spine"}:
            raise RuntimeError(f"two supports: {shown()}")
        press["Three supports"].click()
        _pump()
        if shown() != {"Support1", "Support2", "Support3", "Spine"} or \
                panel.armed != "Support3":
            raise RuntimeError(f"three supports: {shown()} {panel.armed}")
        Gui.Selection.addSelection(doc.Name, sides[2].Name, "Face1")
        _pump()
        if "Radius 6 mm" not in panel.notes.text():
            raise RuntimeError(f"three supports: {panel.notes.text()!r}")
        press["Two supports"].click()
        fillet.Support2 = (sides[2], ["Face1"])
        fillet.ReverseSide1 = fillet.ReverseSide2 = True
        press["Contact line"].click()
        _pump()
        if panel.armed != "ContactLine" or "Radius" in {
                w.text() for w in panel._params.findChildren(
                    QtWidgets.QLabel) if w.isVisibleTo(panel.form)}:
            raise RuntimeError(f"contact line: {panel.armed}")
        Gui.Selection.addSelection(doc.Name, line.Name, "Edge1")
        _pump()
        if "Radius 6 mm to 9 mm" not in panel.notes.text():
            raise RuntimeError(f"contact line: {panel.notes.text()!r}")
        Gui.Selection.addSelection(doc.Name, spine.Name, "Edge1")
        _pump()
        if not fillet.Spine or not fillet.isValid():
            raise RuntimeError(f"spine: {panel.notes.text()!r}")
        press["Three supports"].click()
        fillet.Support2 = (sides[1], ["Face1"])
        doc.recompute()
        panel.accept()
        _pump()
        if any(side.ViewObject.Visibility for side in sides):
            raise RuntimeError("a replaced support is still shown")
    finally:
        App.closeDocument(doc.Name)
    return "three supports, a contact line, a spine"


def untouched_edge():
    """Edge Fillet: a click picks an untouched edge; once the fillet is wide
    enough, it ends there."""
    from freecad.GenSurf.features import make_edge_fillet
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("SmokeUntouched")
    try:
        step = doc.addObject("Part::Feature", "Step")
        step.Shape = Part.makeBox(40, 20, 10).fuse(Part.makeBox(
            40, 17, 10, App.Vector(0, 3, 10))).removeSplitter()

        def name(y):
            return next(f"Edge{i + 1}" for i, e in enumerate(
                step.Shape.Edges) if e.BoundBox.YLength < 1e-6 and all(
                    abs(v.Y - y) + abs(v.Z - 10) < 1e-6 for v in e.Vertexes))
        fillet = make_edge_fillet(doc)
        fillet.Edges = [(step, [name(0)])]
        fillet.Radius = 2
        doc.recompute()
        open_feature_dialog(fillet)
        panel = _active_panel()
        panel._arm("Untouched")
        Gui.Selection.addSelection(doc.Name, step.Name, name(3))
        _pump()
        if "does not get as far" not in panel.notes.text():
            raise RuntimeError(f"untouched: {panel.notes.text()!r}")
        fillet.Radius = 5
        doc.recompute()
        if not fillet.isValid() or \
                "Ends on one untouched edge" not in fillet.Proxy.finding:
            raise RuntimeError(f"wider: {fillet.Proxy.finding!r}")
        panel.accept()
        return fillet.Proxy.finding.replace("\n", " ")
    finally:
        App.closeDocument(doc.Name)


def changing_sweep():
    """Sweep Ruled: a length that changes shows its end and its places in
    between, with marks; a click on the rail or on the sweep adds a place;
    Curve asks for the drawn curve; Cancel leaves nothing."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeChangingSweep")
    try:
        rail = doc.addObject("Part::Feature", "Rail")
        rail.Shape = Part.makeLine(App.Vector(), App.Vector(100, 0, 0))
        doc.recompute()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(rail, "Edge1")
        commands._COMMANDS["GenSurf_SweepRuled"].Activated()
        _pump()
        panel = _active_panel()
        sweep, places = panel.obj, panel.places["Length1"]
        panel.form.findChild(QtWidgets.QComboBox).setCurrentText(
            "Draft from direction")
        _pump()

        def choose(text):
            field = _number(panel, "Length 2")
            form = field.parentWidget().layout()
            row = next(form.itemAt(i, form.ItemRole.FieldRole).widget()
                       for i in range(form.rowCount())
                       if form.itemAt(i, form.ItemRole.LabelRole) is not None
                       and form.itemAt(i, form.ItemRole.LabelRole).widget()
                       .text() == "Length 1 along the rail")
            next(b for b in row.findChildren(QtWidgets.QPushButton)
                 if b.text() == text).click()
            _pump()
        if places.isVisibleTo(panel.form):
            raise RuntimeError("places shown for a constant length")
        choose("Smooth")
        if not places.isVisibleTo(panel.form) or \
                panel.overlay.content.getNumChildren() != 2 or \
                _number(panel, "Length 1 at the end").property(
                    "rawValue") != 20:
            raise RuntimeError("Smooth does not show start and end")
        Gui.Selection.addSelection(doc.Name, rail.Name, "Edge1", 30, 0, 0)
        _pump()
        Gui.Selection.addSelection(doc.Name, sweep.Name, "Face1", 80, 0, 9)
        _pump()
        if list(sweep.Length1StopAt) != [30.0, 80.0]:
            raise RuntimeError(f"clicks: {sweep.Length1StopAt}")
        places.table.cellWidget(0, 1).setProperty("rawValue", 45)
        _pump()
        if sweep.Length1StopValues[0] != 45 or "20 mm to 45 mm" not in \
                panel.notes.text():
            raise RuntimeError(f"typed length: {panel.notes.text()!r}")
        choose("Curve")
        if panel.armed != "Length1Curve" or \
                places.isVisibleTo(panel.form):
            raise RuntimeError(f"Curve asks for {panel.armed}")
        name = sweep.Name
        panel.reject()
        _pump()
        if doc.getObject(name):
            raise RuntimeError("Cancel left the sweep behind")
    finally:
        App.closeDocument(doc.Name)


def changing_fillet():
    """Edge Fillet: Changing lists the places in between; a click on the
    edge or on the fillet adds one there; Cancel leaves nothing."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeChanging")
    try:
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 40, 30)
        doc.recompute()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(box, "Edge1")
        commands._COMMANDS["GenSurf_EdgeFillet"].Activated()
        _pump()
        panel = _active_panel()
        fillet = panel.obj
        names = {b.text(): b for b in panel.form.findChildren(
            QtWidgets.QPushButton)}
        if panel.stops.isVisibleTo(panel.form):
            raise RuntimeError("places shown for a constant radius")
        names["Changing"].click()
        _pump()
        if not panel.stops.isVisibleTo(panel.form) or \
                panel.overlay.content.getNumChildren() != 2:
            raise RuntimeError("Changing does not show start and end")
        run, = fillet.Proxy.runs
        place = run.place(0.3)
        Gui.Selection.addSelection(doc.Name, box.Name, "Edge1", *place)
        _pump()
        if list(fillet.StopAt) != [30.0] or len(fillet.Edges[0][1]) != 1:
            raise RuntimeError(f"click on the edge: {fillet.StopAt}")
        face = next(i for i, f in enumerate(fillet.Shape.Faces)
                    if not isinstance(f.Surface, Part.Plane))
        Gui.Selection.addSelection(doc.Name, fillet.Name,
                                   f"Face{face + 1}", *run.place(0.8))
        _pump()
        if list(fillet.StopAt) != [30.0, 80.0]:
            raise RuntimeError(f"click on the fillet: {fillet.StopAt}")
        panel.table.cellWidget(0, 1).setProperty("rawValue", 2.5)
        _pump()
        if fillet.StopSizes[0] != 2.5 or not fillet.isValid():
            raise RuntimeError(f"typed radius: {fillet.StopSizes}")
        names["Remove"].click()
        names["Width"].click()
        _pump()
        if len(fillet.StopAt) != 1 or "Width as given" not in \
                panel.notes.text():
            raise RuntimeError(f"width: {panel.notes.text()!r}")
        name = fillet.Name
        panel.reject()
        _pump()
        if doc.getObject(name) is not None:
            raise RuntimeError("Cancel left the fillet behind")
    finally:
        App.closeDocument(doc.Name)
    return "two clicks, a typed radius, a width, cancel"


def sketch_bridge():
    """The bridge in an open sketch: its buttons, two clicks, what is
    selected before, what it refuses, Esc, Undo, and what is tidied up when
    the sketch is left."""
    from PySide6.QtTest import QTest
    from freecad.GenSurf.features import sketch_bridge as bridges
    from freecad.GenSurf.ui import in_sketch, sketch_bridge as tool
    doc = App.newDocument("SmokeSketchBridge")
    told, tell = [], tool.tell
    tool.tell = told.append

    def expect(what, found, wanted):
        if found != wanted:
            raise RuntimeError(f"{what}: {found}, not {wanted}")

    def press(name="GenSurf_SketchBridge"):
        Gui.runCommand(name)
        _pump()
        return in_sketch.running

    def select(name, *place):
        where = sketch.getGlobalPlacement().multVec(App.Vector(*place))
        Gui.Selection.addSelection(doc.Name, sketch.Name, name, *where)
        _pump()

    def click(*place):
        """With the mouse, without moving the real one."""
        view = Gui.activeDocument().activeView()
        part = view.graphicsView().viewport()
        x, y = view.getPointOnViewport(
            sketch.getGlobalPlacement().multVec(App.Vector(*place)))
        scale = part.devicePixelRatioF()
        at = QtCore.QPointF(x / scale, part.height() - y / scale)
        none, left = QtCore.Qt.NoButton, QtCore.Qt.LeftButton
        for kind, button, held in (
                (QtCore.QEvent.MouseMove, none, none),
                (QtCore.QEvent.MouseButtonPress, left, left),
                (QtCore.QEvent.MouseButtonRelease, left, none)):
            QtWidgets.QApplication.sendEvent(part, QtGui.QMouseEvent(
                kind, at, part.mapToGlobal(at), button, held,
                QtCore.Qt.NoModifier))
            _pump()

    def made(what, before, *bends):
        """The bridge that is new, as curved at its ends as it should be."""
        new = [n for n, curve in enumerate(sketch.Geometry) if n >= before
               and isinstance(curve, Part.BSplineCurve)]
        expect(f"{what}: bridges", (len(new), told), (1, []))
        if in_sketch.running or Gui.Selection.hasSelection():
            raise RuntimeError(f"{what}: still at work")
        found = [round(bridges.End(sketch, new[0], pos).bend.Length, 6)
                 for pos in (1, 2)]
        if bends:
            expect(f"{what}: curvature", found, list(bends))
        return new[0]

    def escape():
        view = Gui.activeDocument().activeView().graphicsView()
        for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            QtWidgets.QApplication.sendEvent(view, QtGui.QKeyEvent(
                kind, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
            _pump()

    try:
        box = doc.addObject("Part::Box", "Box")
        box.Placement.Base = App.Vector(-10, 0, 30)
        doc.recompute()
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.Placement = App.Placement(
            App.Vector(5, 3, 2), App.Rotation(App.Vector(1, 0, 0), 90))
        bow = Part.ArcOfCircle(Part.Circle(
            App.Vector(50, 20), App.Vector(0, 0, 1), 20), 1.7, 3.5)
        near = bow.value(3.3)
        sketch.addGeometry(Part.LineSegment(App.Vector(-60, 0),
                                            App.Vector(-20, 0)))
        sketch.addGeometry(bow)
        sketch.addGeometry(Part.Circle(App.Vector(0, -30),
                                       App.Vector(0, 0, 1), 8))
        sketch.addExternal("Box", "Edge9")
        doc.recompute()
        if Gui.Command.get("GenSurf_SketchBridge").isActive():
            raise RuntimeError("offered without an open sketch")
        Gui.activeDocument().setEdit(sketch.Name)
        for _ in range(4):
            _pump()
        # among FreeCAD's own sketch tools, and not grey
        window = Gui.getMainWindow()
        shown = [part for part in window.findChildren(QtWidgets.QToolBar)
                 if any(a.text() == "Sketch Bridge" for a in part.actions())]
        expect("toolbars", [(part.objectName(), all(
            a.isEnabled() for a in part.actions()
            if a.text() == "Sketch Bridge")) for part in shown],
            [("Sketcher Tools", True)])
        # (of the menu bar: FreeCAD keeps the menus of earlier sketches)
        menus = [entry for entry in window.menuBar().actions()
                 if entry.menu() and [
                     a.text() for a in entry.menu().actions()][-2:] == [
                     "Sketch Bridge, Curvature", "Sketch Bridge, Tangent"]]
        expect("menus", len(menus), 1)

        Gui.activeDocument().activeView().viewFront()
        Gui.SendMsgToActiveView("ViewFit")
        for _ in range(4):
            _pump()
        count = sketch.GeometryCount
        running = press()
        click(-25, 0)
        expect("first click", [(end.geo, end.pos)
                               for _n, end in running.ends], [(0, 2)])
        click(8, -30)       # a circle has no ends
        expect("a circle", (len(running.ends), len(told)), (1, 1))
        told.clear()
        click(near.x, near.y)
        for _ in range(2):
            _pump()
        made("two clicks", count, 0, 0.05)
        doc.undo()
        _pump()
        expect("Undo", (sketch.GeometryCount, sketch.ConstraintCount,
                        Gui.activeDocument().getInEdit() is not None),
               (count, 0, True))

        # selected before; an end point; the other kind of bridge
        select("Vertex2")
        select("Edge2", near.x, near.y)
        press("GenSurf_SketchBridgeTangent")
        first = made("selected before", count)
        expect("degree", sketch.Geometry[first].Degree, 3)
        doc.undo()
        _pump()

        # the two ends of one curve, by clicking it twice
        far = bow.value(1.8)
        press()
        # it was clicked there just now: not a double click
        QTest.qWait(QtWidgets.QApplication.doubleClickInterval() + 50)
        click(near.x, near.y)
        click(far.x, far.y)
        for _ in range(2):
            _pump()
        made("both ends of one arc", count, 0.05, 0.05)
        doc.undo()
        _pump()

        # one selected before, the other clicked; an edge from outside
        select("ExternalEdge1", 0, 27)
        running = press()
        expect("one selected", len(running.ends), 1)
        select("Edge2", near.x, near.y)
        _pump()
        made("from outside", count, 0, 0.05)
        doc.undo()
        _pump()

        press()
        escape()
        expect("Esc", (in_sketch.running, Gui.activeDocument()
                       .getInEdit() is not None), (None, True))
        press()
        Gui.Command.get("Sketcher_CreatePoint").getAction()[0].trigger()
        _pump()
        expect("another tool", in_sketch.running, None)
        escape()
        expect("Esc in that", Gui.activeDocument().getInEdit() is not None,
               True)

        # what a deleted neighbour leaves behind goes with the sketch
        press()
        select("Edge1", -25, 0)
        select("Edge2", near.x, near.y)
        _pump()
        made("again", count, 0, 0.05)
        sketch.delGeometry(1)
        full = sketch.GeometryCount
        press()
        Gui.activeDocument().resetEdit()
        for _ in range(3):
            _pump()
        expect("left", (in_sketch.running, full - sketch.GeometryCount,
                        len(told)), (None, 6, 1))
        if not sketch.isValid() or "Touched" in sketch.State:
            raise RuntimeError(f"left: {sketch.State}")
    finally:
        tool.tell = tell
        if Gui.activeDocument().getInEdit() is not None:
            Gui.activeDocument().resetEdit()
        App.closeDocument(doc.Name)
    return "clicks, selected before, Esc, Undo, tidied when left"


def sketch_on_a_plane():
    """Sketch GS: on the plane that is selected, by its face or its border,
    on the one in the open panel, or on what is clicked next."""
    from freecad.GenSurf.features import make_datum_plane
    from freecad.GenSurf.ui import commands
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("SmokeSketch")
    press = commands._COMMANDS["GenSurf_Sketch"].Activated

    def drawn(where, on, sub=""):
        """The sketch that is open; closes it."""
        for _ in range(3):
            _pump()
        edited = Gui.activeDocument().getInEdit()
        if edited is None or edited.Object.TypeId != \
                "Sketcher::SketchObject":
            raise RuntimeError(f"{where}: no sketch is open")
        sketch = edited.Object
        found = [(o, tuple(subs)) for o, subs in sketch.AttachmentSupport]
        if found != ([(on, (sub,))] if on else []):
            raise RuntimeError(f"{where}: lies on {found}")
        if on and sketch.MapMode != "FlatFace":
            raise RuntimeError(f"{where}: {sketch.MapMode}")
        Gui.activeDocument().resetEdit()
        for _ in range(3):
            _pump()
        return sketch

    def select(*picks):
        Gui.Selection.clearSelection()
        for pick in picks:
            Gui.Selection.addSelection(*pick)

    def asked():
        press()
        _pump()
        if not Gui.Control.activeDialog():
            raise RuntimeError("it does not ask for a plane")
    try:
        box = doc.addObject("Part::Box", "Box")
        ball = doc.addObject("Part::Sphere", "Ball")
        plane = make_datum_plane(doc)
        plane.PlaneType, plane.Support = "Offset", (box, ["Face2"])
        plane.Offset = 15
        several = make_datum_plane(doc, "Several")
        several.PlaneType, several.Support = "Offset", (box, ["Face6"])
        several.Offset, several.Planes = 5, 3
        doc.recompute()

        select((plane,))
        press()
        sketch = drawn("selected in the tree", plane)
        before = sketch.Placement.Base.x
        plane.Offset = 40
        doc.recompute()
        if abs(sketch.Placement.Base.x - before - 25) > 1e-6:
            raise RuntimeError("the sketch does not follow the plane")
        name = Gui.activeWorkbench().name()
        if name != "GenerativeSurfacesWorkbench":
            raise RuntimeError(f"left in {name}")
        # leaving a sketch is a step of its own, FreeCAD's
        count, done = len(doc.Objects), doc.UndoNames
        while doc.UndoCount and len(doc.Objects) == count:
            doc.undo()
        if len(doc.Objects) != count - 1 or "Sketch GS" in doc.UndoNames:
            raise RuntimeError(f"Undo: {done} -> {doc.UndoNames}, "
                               f"{count} -> {len(doc.Objects)} objects")
        for sub in ("Face1", "Edge2"):
            select((plane, sub))
            press()
            drawn(f"{sub} selected", plane)
        select((several, "Edge10"))
        press()
        found = drawn("border of the third plane", several, "Face3")
        if abs(found.Placement.Base.z - 25) > 1e-6:
            raise RuntimeError(f"third plane: {found.Placement}")
        select((box, "Face6"))
        press()
        drawn("flat face", box, "Face6")

        open_feature_dialog(plane)   # its panel is still open
        press()
        last = drawn("from the panel", plane)
        select((last,))
        press()
        if drawn("a sketch again", plane) != last:
            raise RuntimeError("a selected sketch does not open again")

        select((box, "Face1"), (plane, "Face1"))   # which one?
        asked()
        Gui.Selection.addSelection(ball, "Face1")
        _pump()
        if not Gui.Control.activeDialog():
            raise RuntimeError("a sketch on a ball")
        Gui.Selection.addSelection(plane, "Face1")
        drawn("clicked after", plane)
        select()
        asked()
        side = [b for b in QtWidgets.QApplication.allWidgets()
                if isinstance(b, QtWidgets.QPushButton) and b.text() == "XZ"]
        if len(side) != 1:
            raise RuntimeError(f"{len(side)} buttons for XZ")
        side = side[0]
        side.click()
        flat = drawn("plane of the document", None)
        if flat.Placement.Rotation.multVec(App.Vector(0, 0, 1)).y > -0.999:
            raise RuntimeError(f"XZ: {flat.Placement}")
        asked()
        count = len(doc.Objects)
        Gui.Control.closeDialog()
        _pump()
        if len(doc.Objects) != count:
            raise RuntimeError("something is left after Cancel")
    finally:
        if Gui.activeDocument().getInEdit():
            Gui.activeDocument().resetEdit()
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        App.closeDocument(doc.Name)
    return "selected, in the panel, clicked after; follows it"


def planes_on_the_screen(folder):
    """A plane is as large at every zoom and seen through, Fit All looks
    at the rest, and it can be picked; all that in an opened file too."""
    from freecad.GenSurf.features import make_datum_plane
    doc = App.newDocument("SmokePlanes")

    def look_from(view):
        view.setAnimationEnabled(False)
        view.viewTop()
        view.fitAll()
        _drawn(view)

    def _drawn(view):
        view.redraw()
        for _ in range(4):
            QtCore.QThread.msleep(25)
            _pump()

    def side(view, plane, number=0):
        """How long the sides of a plane are on the screen."""
        made = plane.ViewObject.Proxy
        corners = [p.getValue() for p, of in zip(
            made._points.point.getValues(), made._of) if of == number][:4]
        spots = [view.getPointOnViewport(plane.Placement.multVec(
            App.Vector(*corner))) for corner in corners]
        return max(max(abs(a[k] - b[k]) for k in (0, 1))
                   for a in spots for b in spots)
    try:
        box = doc.addObject("Part::Box", "Box")
        plane = make_datum_plane(doc)
        plane.PlaneType, plane.Support = "Offset", (box, ["Face6"])
        plane.Offset, plane.Planes = 4, 2
        plane.Placement.Base = App.Vector(3, 0, 0)
        doc.recompute()
        view = Gui.activeDocument().activeView()
        for camera in ("Orthographic", "Perspective"):
            view.setCameraType(camera)
            look_from(view)
            first = side(view, plane)
            node = view.getCameraNode()
            for times in (4.0, 0.15):   # from the first: 4, then 0.6
                if camera == "Orthographic":
                    node.height = node.height.getValue() * times
                else:
                    x, y, z = node.position.getValue().getValue()
                    node.position = (x, y, 14 + (z - 14) * times)
                _drawn(view)
                for number in (0, 1):
                    if abs(side(view, plane, number) / first - 1) > 0.08:
                        raise RuntimeError(
                            f"{camera}, {times}: {first} -> "
                            f"{side(view, plane, number)} pixels")
        view.setCameraType("Orthographic")
        look_from(view)
        node = view.getCameraNode()
        fitted = node.height.getValue()
        node.height = fitted * 500
        _drawn(view)
        view.fitAll()
        _drawn(view)
        if node.height.getValue() > fitted * 1.2:
            raise RuntimeError("Fit All fits the planes, not the box")
        at = view.getPointOnViewport(App.Vector(8, 5, 18))
        away = int(first * 0.35)
        found = view.getObjectInfo((at[0] + away, at[1] + away))
        if not found or (found["Object"], found["Component"]) != (
                plane.Name, "Face2"):
            raise RuntimeError(f"picked {found}")
        if plane.ViewObject.Transparency < 50:
            raise RuntimeError("it is not seen through")
        # a file from before, in which a plane was drawn like a face
        from freecad.GenSurf.ui.view_provider import (GSViewProvider,
                                                      ensure_view_providers)
        plane.ViewObject.Proxy = GSViewProvider(plane.ViewObject)
        plane.ViewObject.Transparency = 0
        path = os.path.join(folder, "planes.FCStd")
        doc.saveAs(path)
        App.closeDocument(doc.Name)
        for again in range(2):
            doc = App.openDocument(path)
            _pump()
            ensure_view_providers(doc)
            view = Gui.activeDocument().activeView()
            plane = doc.getObject("Plane")
            look_from(view)
            if plane.ViewObject.Transparency < 50 or \
                    abs(side(view, plane) / first - 1) > 0.08:
                raise RuntimeError(f"opened {again}: {side(view, plane)}")
            doc.save()
            App.closeDocument(doc.Name)
        doc = App.newDocument("SmokePlanes")
        plane = make_datum_plane(doc)
        plane.PlaneType, plane.EquationD = "Equation", 5000
        doc.recompute()
        view = Gui.activeDocument().activeView()
        view.viewFront()
        view.fitAll()
        _drawn(view)
        at, size = view.getPointOnViewport(App.Vector(0, 0, 5000)), \
            view.getSize()
        if any(not 0.3 < at[k] / size[k] < 0.7 for k in (0, 1)):
            raise RuntimeError(f"a plane alone is not found: {at} {size}")
    finally:
        App.closeDocument(doc.Name)
    return f"{first} pixels at every zoom"


def points_by_clicking():
    """Point: shows what the definition needs; a click on the surface or
    the curve says where."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokePoints")
    try:
        tube = doc.addObject("Part::Feature", "Tube")
        tube.Shape = Part.makeCylinder(20, 40)
        line = doc.addObject("Part::Feature", "Line")
        line.Shape = Part.makeLine(App.Vector(0, 50, 0),
                                   App.Vector(100, 50, 0))
        doc.recompute()

        def start(item, sub):
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(item, sub)
            commands._COMMANDS["GenSurf_Point"].Activated()
            _pump()
            return _active_panel()

        def shown(panel):
            return {w.text() for w in panel.form.findChildren(
                QtWidgets.QLabel) if w.isVisibleTo(panel.form)}

        panel = start(tube, "Face1")
        if panel.obj.PointType != "On surface" or "X" in shown(panel):
            raise RuntimeError(f"{panel.obj.PointType}: {shown(panel)}")
        panel._arm("Support")
        Gui.Selection.addSelection(doc.Name, "Tube", "Face1", 0, 20, 11)
        _pump()
        at = panel.obj.Shape.Vertexes[0].Point
        if at.distanceToPoint(App.Vector(0, 20, 11)) > 0.01:
            raise RuntimeError(f"click on the surface: {at}")
        panel.reject()
        _pump()

        panel = start(line, "Edge1")
        names = {b.text(): b for b in panel.form.findChildren(
            QtWidgets.QPushButton)}
        names["Length"].click()
        _pump()
        if "Length" not in shown(panel) or "Ratio (0 to 1)" in shown(panel):
            raise RuntimeError(f"Length: {shown(panel)}")
        panel._arm("Curve")
        Gui.Selection.addSelection(doc.Name, "Line", "Edge1", 30, 50, 0)
        _pump()
        at = panel.obj.Shape.Vertexes[0].Point
        if abs(at.x - 30) > 0.01:
            raise RuntimeError(f"click on the curve: {at}")
        panel.reject()
        _pump()
        if len(doc.Objects) != 2:
            raise RuntimeError("Cancel left something behind")
    finally:
        App.closeDocument(doc.Name)
    return "on a surface, on a curve, cancel"


def plane_definitions():
    """Plane: what was selected chooses the definition; the panel shows
    the inputs of that one only."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokePlane")
    try:
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(40, 30, 20)
        doc.recompute()
        Gui.Selection.clearSelection()
        for name in ("Vertex1", "Vertex3", "Vertex8"):
            Gui.Selection.addSelection(doc.Name, "Box", name)
        commands._COMMANDS["GenSurf_Plane"].Activated()
        panel = _active_panel()
        plane = panel.obj

        def shown():
            return [w.title() for w in panel.form.findChildren(
                QtWidgets.QGroupBox) if w.isVisibleTo(panel.form)]
        if plane.PlaneType != "Three Points" or len(plane.Shape.Faces) != 1:
            raise RuntimeError(f"from three points: {plane.PlaneType}")
        if shown() != ["Definition", "Point", "Second point", "Third point",
                       "Parameters"]:
            raise RuntimeError(f"shown: {shown()}")
        choice = panel._choice.findChild(QtWidgets.QComboBox)
        choice.setCurrentText("Offset")
        if panel.armed != "Support" or shown() != [
                "Definition", "Plane or flat face", "Parameters"]:
            raise RuntimeError(f"Offset: {panel.armed}, {shown()}")
        Gui.Selection.addSelection(doc.Name, "Box", "Face6")
        choice.setCurrentText("Equation")
        if panel.armed is not None or not plane.Shape.Faces:
            raise RuntimeError("Equation needs no pick")
        number = choice.count()
        panel.accept()
        return f"{number} definitions"
    finally:
        App.closeDocument(doc.Name)


def lines_by_clicking():
    """Line: touches two circles where they are clicked; a button goes
    on to another one; each end shows only what its rule needs."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeLines")
    try:
        for name, x, r in (("One", 0, 10), ("Other", 50, 20)):
            doc.addObject("Part::Feature", name).Shape = Part.makeCircle(
                r, App.Vector(x, 0, 0))
        doc.recompute()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "One", "Edge1", 0, 10, 0)
        Gui.Selection.addSelection(doc.Name, "Other", "Edge1", 50, -20, 0)
        commands._COMMANDS["GenSurf_Line"].Activated()
        _pump()
        panel = _active_panel()
        line = panel.obj

        def sides():
            return [v.Y > 0 for v in line.Shape.Vertexes]

        def shown():
            return [w.title() for w in panel.form.findChildren(
                QtWidgets.QGroupBox) if w.isVisibleTo(panel.form)]
        if line.LineType != "To a point or curve" or \
                sides() != [True, False]:
            raise RuntimeError(f"{line.LineType}: {sides()}")
        if panel.another.isHidden() or \
                panel.another.text() != "Another solution (1 of 4)":
            raise RuntimeError(panel.another.text())
        seen = {tuple(sides())}
        for _ in range(3):
            panel.another.click()
            seen.add(tuple(sides()))
        if len(seen) != 4:
            raise RuntimeError(f"solutions: {seen}")
        panel._arm("To")
        Gui.Selection.addSelection(doc.Name, "Other", "Edge1", 50, 20, 0)
        _pump()
        if sides() != [True, True]:
            raise RuntimeError(f"clicked above: {sides()}")
        before = shown()
        ends = [b for b in panel.form.findChildren(QtWidgets.QPushButton)
                if b.text() == "Up to" and b.isVisibleTo(panel.form)]
        ends[1].click()
        if [t for t in shown() if t not in before] != ["End: up to"] or \
                panel.armed != "EndUpTo":
            raise RuntimeError(f"Up to: {shown()}, {panel.armed}")
        panel.reject()
        _pump()
        if len(doc.Objects) != 2:
            raise RuntimeError("Cancel left something behind")
    finally:
        App.closeDocument(doc.Name)
    return "where clicked, four solutions, a rule for each end"


def circles_by_clicking():
    """Circle: touches two circles where they are clicked; its size turns
    from a radius into a diameter, and then needs one more pick."""
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeCircles")
    try:
        for name, x, r in (("One", 0, 10), ("Other", 30, 8), ("Far", 10, 4)):
            doc.addObject("Part::Feature", name).Shape = Part.makeCircle(
                r, App.Vector(x, 40 if name == "Far" else 0, 0))
        doc.recompute()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "One", "Edge1", 3, -9.5, 0)
        Gui.Selection.addSelection(doc.Name, "Other", "Edge1", 28, -7.7, 0)
        commands._COMMANDS["GenSurf_Circle"].Activated()
        _pump()
        panel = _active_panel()
        circle = panel.obj

        def press(text):
            next(b for b in panel.form.findChildren(QtWidgets.QPushButton)
                 if b.text() == text and b.isVisibleTo(panel.form)).click()
            _pump()
        curve = circle.Shape.Edges[0].Curve
        if circle.CircleType != "Through or touching" or \
                curve.Location.y >= 0:
            raise RuntimeError(f"{circle.CircleType}: {curve.Location}")
        press("Diameter")
        if abs(circle.Diameter.Value - 40) > 1e-6 or not circle.isValid():
            raise RuntimeError(f"Diameter: {circle.Diameter}")
        press("Up to")
        if panel.armed != "UpTo":
            raise RuntimeError(f"Up to: {panel.armed}")
        Gui.Selection.addSelection(doc.Name, "Far", "Edge1", 10, 36, 0)
        _pump()
        if not panel.another.text().endswith("of 8)"):
            raise RuntimeError(panel.another.text())
        press("Arc")
        if len(circle.Shape.Vertexes) != 2:
            raise RuntimeError("no arc")
        panel.reject()
        _pump()
        if len(doc.Objects) != 3:
            raise RuntimeError("Cancel left something behind")
    finally:
        App.closeDocument(doc.Name)
    return "where clicked, diameter, three circles, arc"


def position_without_support():
    """Blend and Loft: without a support there is only Position, and a
    support alone changes nothing; the options of a support come with
    Tangent and Curvature."""
    import Part
    from freecad.GenSurf.features import make_blend_surface, make_loft
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("Sides")
    try:
        plates = []
        for x, z in ((0, 0), (40, 15)):
            plate = doc.addObject("Part::Feature", "Plate")
            plate.Shape = Part.makePlane(20, 20, App.Vector(x, 0, z))
            plates.append(plate)
        blend = make_blend_surface(doc)
        open_feature_dialog(blend)
        panel = _active_panel()
        for name, sub in ((plates[0], "Edge3"), (plates[0], "Face1"),
                          (plates[1], "Edge1"), (plates[1], "Face1")):
            panel.addSelection(doc.Name, name.Name, sub, (0, 0, 0))
            if sub == "Edge3" and "Continuity1" not in \
                    blend.Proxy.unused(blend):
                raise RuntimeError("continuity without a support")
        straight = blend.Shape.Area
        if [blend.Continuity1, blend.Continuity2] != ["G0 Position"] * 2 or \
                abs(straight - 500.0) > 1e-3:
            raise RuntimeError(f"a support is not Position: {straight}")
        if panel.overlay.content.getNumChildren():
            raise RuntimeError("corners named without an effect")
        blend.Continuity1 = "G1 Tangent"
        doc.recompute()
        panel._changed("Continuity1")
        if blend.Shape.Area < straight + 1 or \
                panel.overlay.content.getNumChildren() != 2 or \
                "Measured" not in panel.notes.text():
            raise RuntimeError("Tangent did not take effect")
        panel.reject()

        loft = make_loft(doc)
        loft.Sections = [(plates[0], "Edge3"), (plates[1], "Edge1")]
        loft.SectionSupports = [(plates[0], "Face1")]
        loft.SectionSupportRows = [0]
        doc.recompute()
        open_feature_dialog(loft)
        panel = _active_panel()
        if "AlignSides" not in loft.Proxy.unused(loft):
            raise RuntimeError("side edges offered with Position")
        panel._set_row_cont("SectionContinuities", panel.sec_table, 0, 1)
        if loft.Proxy.unused(loft) or abs(loft.Shape.Area - 500) < 1:
            raise RuntimeError("Tangent did not take effect on the Loft")
        panel.reject()
    finally:
        App.closeDocument(doc.Name)
    return "position by default, options with Tangent"


def moving_tools():
    """Translate and Symmetry: a click on a face picks the whole object,
    once; the inputs follow the mode; the panel says what was measured;
    what was moved, or is part of the result, is hidden."""
    import Part
    from freecad.GenSurf import features as gs
    from freecad.GenSurf.ui import commands
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.newDocument("Moves")
    try:
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(10, 10, 10)
        doc.recompute()

        def opened(maker):
            obj = maker(doc)
            open_feature_dialog(obj, created=True)
            return obj, _active_panel()

        def pick(panel, *subs):
            for sub in subs:
                panel.addSelection(doc.Name, box.Name, sub, (0, 0, 0))

        move, panel = opened(gs.make_translate)
        pick(panel, "Face6", "Face1")
        if [(o.Name, tuple(s)) for o, s in move.Elements] not in (
                [(box.Name, ("",))], [(box.Name, ())]):
            raise RuntimeError(f"picked {move.Elements}")
        if not panel._boxes["From"].isHidden() or \
                panel._boxes["DirectionRef"].isHidden():
            raise RuntimeError("inputs of another mode")
        move.Mode = "Points"
        panel._changed("Mode")
        if panel._boxes["From"].isHidden() or panel.armed != "From":
            raise RuntimeError(f"Points waits for {panel.armed}")
        pick(panel, "Vertex1", "Vertex8")
        if "Distance" not in panel.notes.text():
            raise RuntimeError(f"notes: {panel.notes.text()!r}")
        panel.accept()
        if box.ViewObject.Visibility:
            raise RuntimeError("what was moved is still where it was")
        box.ViewObject.Visibility = True

        both, panel = opened(gs.make_symmetry)
        pick(panel, "Face1")
        both.Result = "Mirrored"
        panel._arm("Reference")
        pick(panel, "Face1")
        both.Result = "Joined"
        doc.recompute()
        if abs(both.Shape.Volume - 2000) > 1e-6:
            raise RuntimeError(f"joined: {both.Shape.Volume}")
        panel.accept()
        if box.ViewObject.Visibility:
            raise RuntimeError("the original lies inside the result")
        box.ViewObject.Visibility = True

        # an edge is moved as a curve, and the box stays where it is
        for before in (False, True):
            Gui.Selection.clearSelection()
            if before:
                Gui.Selection.addSelection(box, "Edge1")
                commands._COMMANDS["GenSurf_Translate"].Activated()
                panel = _active_panel()
                edge = panel.obj
            else:
                edge, panel = opened(gs.make_translate)
                pick(panel, "Edge1")
            edge.Distance = 4
            doc.recompute()
            if [(o.Name, tuple(s)) for o, s in edge.Elements] != [
                    (box.Name, ("Edge1",))] or len(edge.Shape.Edges) != 1:
                raise RuntimeError(f"edge: {edge.Elements}")
            panel.accept()
            if not box.ViewObject.Visibility:
                raise RuntimeError("the box went with its edge")
    finally:
        App.closeDocument(doc.Name)
    return "whole objects, edges, modes, notes, what stays visible"


def edit_existing(obj):
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    open_feature_dialog(obj, created=False)
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    _apply_and_cancel(panel)
    return type(panel).__name__


def loft_seams_and_directions():
    """Loft panel: Reverse, Set seam (a picked vertex), Auto seam, the
    Seam / Direction columns and the twist warning in the hint line;
    Cancel restores the Loft."""
    import Part
    from freecad.GenSurf.features import make_loft
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.ActiveDocument
    squares = []
    for z in (0, 10):
        sq = doc.addObject("Part::Feature", f"SmokeSquare{z}")
        sq.Shape = Part.makePolygon([
            App.Vector(-10, -10, z), App.Vector(10, -10, z),
            App.Vector(10, 10, z), App.Vector(-10, 10, z),
            App.Vector(-10, -10, z)])
        squares.append(sq)
    loft = make_loft(doc)
    loft.Sections = [(sq, "") for sq in squares]
    doc.recompute()
    open_feature_dialog(loft, created=False)
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    table = panel.sec_table
    if table.columnCount() != 5 or table.item(1, 3).text() != "auto":
        raise RuntimeError("Seam / Direction columns missing")

    table.selectRow(1)
    panel._reverse_section()
    if list(loft.SectionDirections) != [0, 1] or \
            table.item(1, 4).text() != "reversed":
        raise RuntimeError(f"Reverse: {list(loft.SectionDirections)}")
    panel._reverse_section()

    table.selectRow(1)
    panel._set_mode("seam")
    panel._handle_pick(squares[1], "Vertex2")
    if list(loft.SeamPointRows) != [1] or \
            "Vertex2" not in table.item(1, 3).text():
        raise RuntimeError("Set seam did not record the vertex")
    if "turns by 90" not in panel.hint.text():
        raise RuntimeError(f"no twist warning: {panel.hint.text()!r}")

    table.selectRow(1)
    panel._auto_seam()
    if loft.SeamPoints or table.item(1, 3).text() != "auto":
        raise RuntimeError("Auto seam did not clear the seam")

    panel.reject()
    QtWidgets.QApplication.processEvents()
    if Gui.Control.activeDialog() or loft.SeamPoints or \
            any(loft.SectionDirections):
        raise RuntimeError("Cancel did not restore the Loft")
    return "reverse, set seam, auto seam, twist warning, cancel"


def spline_points_and_tangents():
    """Spline panel: points added after / before the selected row, a
    tangent from a curve (double-click flow), Reverse, tension, Cancel
    restores the Spline."""
    import Part
    from freecad.GenSurf.features import make_spline
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.ActiveDocument
    pts = []
    for i, p in enumerate([(10, 0, 0), (15, 8, 0), (25, 5, 0)]):
        o = doc.addObject("Part::Feature", f"SmokeSplinePt{i}")
        o.Shape = Part.Vertex(App.Vector(*p))
        pts.append(o)
    arc = doc.addObject("Part::Feature", "SmokeSplineArc")
    arc.Shape = Part.makeCircle(10, App.Vector(0, 0, 0),
                                App.Vector(0, 0, 1), -60, 0)
    sp = make_spline(doc)
    doc.recompute()
    open_feature_dialog(sp, created=False)
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    if type(panel).__name__ != "SplineTaskPanel":
        raise RuntimeError(f"wrong panel: {type(panel).__name__}")
    table = panel.table
    panel._handle_pick(pts[0], "")
    panel._handle_pick(pts[2], "")            # after row 1
    panel._set_placement("before")
    panel._handle_pick(pts[1], "")            # before the selected row 2
    names = [table.item(r, 0).text() for r in range(table.rowCount())]
    if names != ["SmokeSplinePt0", "SmokeSplinePt1", "SmokeSplinePt2"]:
        raise RuntimeError(f"point order: {names}")

    panel._cell_double_clicked(0, 1)          # arms the tangent of row 1
    if "point 1" not in panel.hint.text():
        raise RuntimeError(f"no tangent prompt: {panel.hint.text()!r}")
    panel._handle_pick(arc, "Edge1")
    if list(sp.TangentRows) != [1] or table.cellWidget(0, 2) is None:
        raise RuntimeError("tangent not set on row 1")
    edge = sp.Shape.Edges[0]
    t = edge.tangentAt(edge.FirstParameter)
    if abs(t.x) > 1e-6 or t.y <= 0:
        raise RuntimeError(f"spline does not leave along the arc: {t}")
    table.selectRow(0)
    panel._reverse_tangent()
    if list(sp.Tensions) != [-1.0] or \
            "reversed" not in table.item(0, 1).text():
        raise RuntimeError(f"Reverse: {list(sp.Tensions)}")
    table.cellWidget(0, 2).setProperty("rawValue", 2.0)
    if list(sp.Tensions) != [-2.0]:
        raise RuntimeError(f"tension: {list(sp.Tensions)}")
    if "error" in panel.hint.text().lower():
        raise RuntimeError(f"error shown: {panel.hint.text()!r}")

    # typed direction: an axis button, then numbers, then nonsense
    table.selectRow(1)
    if not panel.along.isHidden():  # isVisible() needs the pane drawn
        raise RuntimeError("Along face shown without a face")
    size = panel.form.sizeHint()
    panel.axis_buttons[(0, 1, 0)].click()
    if list(sp.TypedRows) != [2] or panel.direction.text() != "0, 1, 0" \
            or not panel.axis_buttons[(0, 1, 0)].isChecked():
        raise RuntimeError(f"Y: {list(sp.TypedRows)}, "
                           f"{panel.direction.text()!r}")
    panel.direction.setText("1, 0.5, 0")
    panel._direction_typed()
    if table.item(1, 1).text() != "1, 0.5, 0" or \
            panel.axis_buttons[(0, 1, 0)].isChecked():
        raise RuntimeError(f"typed: {table.item(1, 1).text()!r}")
    panel.direction.setText("up")
    panel._direction_typed()
    if "three numbers" not in panel.hint.text() or \
            table.item(1, 1).text() != "1, 0.5, 0":
        raise RuntimeError(f"nonsense accepted: {panel.hint.text()!r}")

    # a face: at a right angle, or along it; the button has its own space
    box = doc.addObject("Part::Box", "SmokeSplineBox")
    doc.recompute()
    table.selectRow(2)
    panel._arm_tangent()
    panel._handle_pick(box, "Face6")
    if panel.along.isHidden() or panel.along.isChecked():
        raise RuntimeError("Along face is not offered, or on by itself")
    panel.along.click()
    if list(sp.TangentAlong) != [3] or \
            "along" not in table.item(2, 1).text():
        raise RuntimeError(f"Along: {list(sp.TangentAlong)}")
    edge = sp.Shape.Edges[0]
    if abs(edge.tangentAt(edge.LastParameter).z) > 1e-6:
        raise RuntimeError("the spline does not run along the face")
    if panel.form.sizeHint().height() != size.height():
        raise RuntimeError("the panel changed height")
    if panel.form.minimumSizeHint().width() > 440:  # fits a pane of 480
        raise RuntimeError("the panel is too wide for a narrow pane: "
                           f"{panel.form.minimumSizeHint().width()}")

    panel.reject()
    QtWidgets.QApplication.processEvents()
    if Gui.Control.activeDialog() or sp.Points or sp.TangentRows or \
            sp.TypedRows:
        raise RuntimeError("Cancel did not restore the Spline")
    return ("after, before, tangent from a curve, reverse, tension, typed "
            "direction, along a face, cancel")


def polyline_corners():
    """Points go in after the chosen row, a radius typed in the list holds
    for one corner, and it can be given back."""
    from freecad.GenSurf.features import make_polyline
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.ActiveDocument
    made = [doc.addObject("Part::Feature", f"SmokeCorner{k}")
            for k in range(4)]
    for obj, place in zip(made, ((0, 0, 0), (20, 0, 0), (20, 20, 0),
                                 (0, 20, 0))):
        obj.Shape = Part.Vertex(App.Vector(*place))
    line = make_polyline(doc)
    line.Radius = 2
    doc.recompute()
    open_feature_dialog(line, created=False)
    QtWidgets.QApplication.processEvents()
    panel, table = _active_panel(), _active_panel().table

    def pick(obj):
        Gui.Selection.addSelection(obj, "Vertex1")
        QtWidgets.QApplication.processEvents()
    for k in (0, 1, 3):
        pick(made[k])
    table.selectRow(1)
    pick(made[2])
    names = [table.item(r, 0).text().split(".")[0]
             for r in range(table.rowCount())]
    if names != [obj.Label for obj in made]:
        raise RuntimeError(f"order: {names}")
    table.cellWidget(1, 1).setProperty("rawValue", 5.0)
    QtWidgets.QApplication.processEvents()

    def radii():
        return [round(e.Curve.Radius, 6) for e in line.Shape.Edges
                if isinstance(e.Curve, Part.Circle)]
    own = radii()
    table.selectRow(1)
    panel._as_all()
    QtWidgets.QApplication.processEvents()
    same = radii()
    line.Closed = True
    panel._changed("Closed")
    panel._recompute()
    closed = radii()
    table.selectRow(0)
    panel._remove()
    QtWidgets.QApplication.processEvents()
    left = table.rowCount()
    width = panel.form.minimumSizeHint().width()
    panel.reject()
    if line.Points:
        raise RuntimeError("Cancel did not restore the Polyline")
    for obj in [line, *made]:
        doc.removeObject(obj.Name)
    if own != [5, 2] or same != [2, 2] or closed != [2] * 4 or left != 3 \
            or width > 440:
        raise RuntimeError(f"{own}, {same}, {closed}, {left}, {width}")


def spiral_modes():
    """Another mode shows its own options and keeps the spiral."""
    from freecad.GenSurf.features import make_spiral
    from freecad.GenSurf.ui import task_panels
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    doc = App.ActiveDocument
    center = doc.addObject("Part::Feature", "SmokeCenter")
    center.Shape = Part.Vertex(App.Vector(1, 2, 3))
    spiral = make_spiral(doc)
    doc.recompute()
    open_feature_dialog(spiral, created=False)
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    Gui.Selection.addSelection(center, "Vertex1")
    QtWidgets.QApplication.processEvents()
    before, told = spiral.Shape.Length, panel.notes.text()
    lengths = []
    for mode in ("Pitch and length", "End radius and length",
                 "Pitch and turns", "End radius and turns"):
        task_panels.choose(spiral, "Mode", mode)
        panel._recompute()
        panel._changed("Mode")
        lengths.append(spiral.Shape.Length)
    panel.reject()
    for obj in (spiral, center):
        doc.removeObject(obj.Name)
    if "turn to turn" not in told or any(
            abs(length - before) > 1e-3 for length in lengths):
        raise RuntimeError(f"{told!r}, {before}, {lengths}")
    return told


def two_view_curve():
    """Two circles picked first: the panel opens with them, tells of both
    solutions, and shows the options for them only then."""
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    made = [doc.addObject("Part::Feature", f"SmokeView{k}") for k in (1, 2)]
    for obj, radius, way in zip(made, (10, 6), ((0, 0, 1), (0, 1, 0))):
        obj.Shape = Part.makeCircle(radius, App.Vector(), App.Vector(*way))
    doc.recompute()
    Gui.Selection.clearSelection()
    for obj in made:
        Gui.Selection.addSelection(obj, "Edge1")
    commands._COMMANDS["GenSurf_TwoViewCurve"].Activated()
    QtWidgets.QApplication.processEvents()
    panel = _active_panel()
    curve = panel.obj
    panel._recompute()
    panel._tell()
    panel._hide_unused()
    told, filled = panel.notes.text(), curve.Curve1 and curve.Curve2
    offered = "Solution" not in curve.Proxy.unused(curve)
    curve.AllSolutions = True
    panel._recompute()
    panel._changed("AllSolutions")
    both, one_piece = len(curve.Shape.Wires), not panel.one_piece.isHidden()
    panel.reject()
    for obj in made:
        doc.removeObject(obj.Name)
    if not filled or "2 solutions" not in told or not offered or \
            both != 2 or not one_piece:
        raise RuntimeError(f"{filled}, {told!r}, {offered}, {both}, "
                           f"{one_piece}")
    return told.replace("\n", ", ")


def drawn_finely():
    """New features are drawn finely; old ones once they are upgraded; a
    finer setting of the user's own stays."""
    from freecad.GenSurf.features import make_line
    from freecad.GenSurf.ui import view_provider
    obj = make_line(App.ActiveDocument)
    view = obj.ViewObject

    def after(angle, version):
        view.AngularDeflection = angle
        obj.GenSurfAlgo = version
        view_provider.upgrade_algorithm(obj)
        return view.AngularDeflection.Value

    seen = [view.AngularDeflection.Value, after(28.5, 1), after(3.0, 1)]
    App.ActiveDocument.removeObject(obj.Name)
    if [round(angle, 6) for angle in seen] != [6.0, 6.0, 3.0]:
        raise RuntimeError(f"angles {seen}")


def construction_sets():
    from freecad.GenSurf.containers import get_active_set, make_construction_set
    from freecad.GenSurf.ui import commands
    doc = App.ActiveDocument
    commands._COMMANDS["GenSurf_ConstructionSet"].Activated()
    first = get_active_set(doc)
    second = make_construction_set(doc, "SmokeSet")  # becomes active
    on, off = "GenSurf_SetActive.svg", "GenSurf_ConstructionSet.svg"

    def icons():
        return tuple(os.path.basename(o.ViewObject.Proxy.getIcon())
                     for o in (first, second))

    def right_click(obj, label):
        menu = QtWidgets.QMenu()
        obj.ViewObject.Proxy.setupContextMenu(obj.ViewObject, menu)
        actions = {a.text(): a for a in menu.actions()}
        if label not in actions:
            raise RuntimeError(f"{obj.Label}: no {label!r} in {list(actions)}")
        actions[label].trigger()
        QtWidgets.QApplication.processEvents()

    if icons() != (off, on):
        raise RuntimeError(f"icons {icons()}")
    right_click(first, "Set Active")
    if get_active_set(doc) is not first or icons() != (on, off):
        raise RuntimeError(f"Set Active failed, icons {icons()}")
    right_click(first, "Set Inactive")
    if get_active_set(doc) is not None or icons() != (off, off):
        raise RuntimeError(f"Set Inactive failed, icons {icons()}")

    cmd = commands._COMMANDS["GenSurf_SetActive"]
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(second)
    if not cmd.IsActive():
        raise RuntimeError("Set Active / Inactive is disabled with a set "
                           "selected")
    cmd.Activated()  # toolbar: inactive -> active
    if get_active_set(doc) is not second:
        raise RuntimeError("toolbar did not make the set active")
    cmd.Activated()  # toolbar again: active -> inactive
    if get_active_set(doc) is not None:
        raise RuntimeError("toolbar did not make the set inactive")
    Gui.Selection.clearSelection()
    return "right-click Set Active / Inactive, toolbar toggle, icons"


def tree_icons(doc):
    missing = [o.Name for o in doc.Objects
               if getattr(o, "GSType", "")
               and not hasattr(o.ViewObject.Proxy, "getIcon")]
    if missing:
        raise RuntimeError(f"no GenSurf view provider for {missing}")
    return f"{len(doc.Objects)} objects, sets included"


def reopen_without_attach(path):
    """A file whose view providers never get attach() (reported from a
    FreeCAD test build): every callback FreeCAD makes still works, and
    the providers are completed once the document is open."""
    from freecad.GenSurf.ui import view_provider as vp
    classes = (vp.GSViewProvider, vp.SetViewProvider)
    errors, kept = [], []

    def guarded(fn):
        def call(self, *args):
            try:
                return fn(self, *args)
            except Exception as err:  # noqa: BLE001 — FreeCAD hides it
                errors.append(f"{type(self).__name__}.{fn.__name__}: {err}")
                raise
        return call

    for cls in classes:
        for name in ("attach", "getIcon", "updateData"):
            fn = cls.__dict__.get(name)
            if fn is not None:
                kept.append((cls, name, fn))
                setattr(cls, name, guarded(fn))
        cls.attach = lambda self, vobj: None
    doc = App.openDocument(path)
    try:
        ours = [o for o in doc.Objects
                if isinstance(getattr(o.ViewObject, "Proxy", None), classes)]
        for obj in ours:
            obj.ViewObject.Proxy.getIcon()
            if hasattr(obj, "ActiveSet"):
                obj.ViewObject.Proxy.updateData(obj, "ActiveSet")
        QtWidgets.QApplication.processEvents()  # deferred repairs run here
        for obj in ours:
            obj.ViewObject.Visibility = not obj.ViewObject.Visibility
            Gui.Selection.addSelection(obj)
            Gui.Selection.clearSelection()
        QtWidgets.QApplication.processEvents()
        lost = [o.Name for o in ours if o.ViewObject.Proxy.vobj is None]
    finally:
        for cls, name, fn in kept:
            setattr(cls, name, fn)
        App.closeDocument(doc.Name)
    if errors or lost or not ours:
        raise RuntimeError(f"{len(ours)} objects, without view object "
                           f"{lost}, errors {sorted(set(errors))}")
    return f"{len(ours)} objects"


def meet_edge_panel():
    """Meet Edge: by clicking, before and after in the panel, the change in
    the 3D view, the opposite edge, and Cancel."""
    from pivy import coin  # noqa: F401 — the 3D view needs it loaded
    from freecad.GenSurf.ui import commands
    doc = App.newDocument("SmokeMeet")
    try:
        plate, floor, wall = (doc.addObject("Part::Feature", name)
                              for name in ("Plate", "Floor", "Wall"))
        plate.Shape = Part.makePlane(100, 60)
        plate.Placement = App.Placement(
            App.Vector(0, 1, 2), App.Rotation(App.Vector(1, 0, 0), 6))
        floor.Shape = Part.makePlane(100, 40, App.Vector(0, -40, 0))
        wall.Shape = Part.makePlane(100, 40, App.Vector(0, 66, 9))

        def edge(obj, y):
            return next(f"Edge{k}" for k, e in enumerate(obj.Shape.Edges, 1)
                        if e.BoundBox.YLength < 1e-6
                        and abs(e.BoundBox.YMin - y) < 1e-6)
        scene = Gui.getDocument(doc.Name).ActiveView.getSceneGraph()
        nodes = scene.getNumChildren()
        commands._COMMANDS["GenSurf_MeetEdge"].Activated()
        panel = _active_panel()
        made = panel.obj
        shown = {slot for slot, box in panel._boxes.items()
                 if box.isVisibleTo(panel.form)}
        if shown != {"Edge", "Target", "OppositeTarget"}:
            raise RuntimeError(f"inputs shown: {shown}")
        for obj, y in ((plate, 1), (floor, 0)):
            Gui.Selection.addSelection(obj, edge(obj, y))
            _pump()
        texts = [panel.grid.itemAt(k).widget().text()
                 for k in range(panel.grid.count())]
        if texts[:3] != ["Edge", "Before", "After"] or \
                texts[6:9] != ["Angle", "6.0°", "0°"]:
            raise RuntimeError(f"the table says {texts}, and "
                               f"{panel.notes.text()!r}")
        if not panel.overlay.content.getNumChildren() or \
                not plate.ViewObject.Transparency:
            raise RuntimeError("the change is not shown in the 3D view")
        one = panel.grid.count()
        panel._arm("OppositeTarget")
        Gui.Selection.addSelection(wall, edge(wall, 66))
        _pump()
        if panel.grid.count() != 2 * one or not made.Shape.isValid():
            raise RuntimeError("the opposite edge was not taken: "
                               f"{panel.notes.text()!r}")
        said = texts[8]
        panel.reject()
        if scene.getNumChildren() != nodes or len(doc.Objects) != 3 or \
                plate.ViewObject.Transparency:
            raise RuntimeError("Cancel left something behind")
        return f"6.0° to {said}, both edges"
    finally:
        App.closeDocument(doc.Name)


class InBrackets:
    """A language in which every text stands in brackets, so that what
    cannot be translated shows. In place of FreeCAD's translations in
    GenSurf alone: all of FreeCAD takes minutes to change its language."""

    def __init__(self, known):
        self.Qt = self      # as in FreeCAD.Qt.translate
        self.known = known
        self.missing = {}   # texts that no translator is given

    def translate(self, context, text):
        if "\u2039" in text:
            return text     # it is translated already
        if (context, text) not in self.known:
            self.missing[text] = context
            return text
        return f"\u2039{text}\u203a"


def _shown(panel):
    """Every text in a panel: {text: where it stands}."""
    out = {}
    for widget in [panel.form, *panel.form.findChildren(QtWidgets.QWidget)]:
        kind = type(widget).__name__
        for ask in ("text", "title", "toolTip", "placeholderText"):
            if ask == "text" and isinstance(
                    widget, (QtWidgets.QLineEdit,
                             QtWidgets.QAbstractSpinBox)):
                continue    # names of objects, and numbers
            out.setdefault(widget.property(ask) or "", f"{kind}.{ask}")
        if isinstance(widget, QtWidgets.QComboBox):
            for n in range(widget.count()):
                out.setdefault(widget.itemText(n), kind)
        if isinstance(widget, QtWidgets.QTableWidget):
            for n in range(widget.columnCount()):
                head = widget.horizontalHeaderItem(n)
                out.setdefault(head.text() if head else "", "column")
    return out


def _untranslated(panel, names):
    """What stays English in a panel, besides the names of objects."""
    return {text: where for text, where in _shown(panel).items()
            if "\u2039" not in text
            and any(len(word) > 2 for word in re.findall(r"[^\W\d_]+", text))
            and "xpression" not in text     # FreeCAD's own hover texts
            and not any(name in text for name in names)}


def every_text_in_every_mode(docs):
    """All panels, in every mode, in a language that is all brackets."""
    sys.path.insert(0, os.path.join(REPO, "tools"))
    import texts
    from freecad.GenSurf import words
    from freecad.GenSurf.ui import commands
    from freecad.GenSurf.ui.view_provider import open_feature_dialog
    brackets, real = InBrackets(set(texts.texts())), words.App
    left, count, before = {}, 0, set(App.listDocuments())

    def look_at(panel, name):
        nonlocal count
        names = {o.Label for o in panel.obj.Document.Objects} | {
            o.Name for o in panel.obj.Document.Objects}
        for text, where in _untranslated(panel, names).items():
            left.setdefault(text, f"{name}, {where}")
        count += 1

    def through(obj, name, modes=()):
        """Every value of every choice, each on its own."""
        panel = _active_panel()
        look_at(panel, name)
        for option in modes:
            if not hasattr(panel, "_changed") or not hasattr(obj, option):
                continue
            before = getattr(obj, option)
            for value in obj.getEnumerationsOfProperty(option):
                setattr(obj, option, value)
                obj.Document.recompute()
                try:
                    panel._changed(option)
                except TypeError:
                    break       # another kind of panel
                look_at(panel, f"{name} {option}={value}")
            setattr(obj, option, before)
        panel.reject()
        QtWidgets.QApplication.processEvents()

    words.App = brackets
    try:
        App.newDocument("Brackets")
        for name, type_id, _text, _tip in commands._FEATURES:
            commands._COMMANDS[name].Activated()
            QtWidgets.QApplication.processEvents()
            obj = _active_panel().obj
            through(obj, name, obj.Proxy.ENUMS)
        from freecad.GenSurf.ui.sketch_start import SketchPanel
        ask = SketchPanel(App.ActiveDocument)
        ask.obj = App.ActiveDocument.addObject("App::FeaturePython", "Any")
        look_at(ask, "GenSurf_Sketch")
        for path in docs:
            doc = App.openDocument(path)
            doc.recompute()
            for obj in [o for o in doc.Objects if getattr(
                    o, "GSType", "") and hasattr(o.Proxy, "ENUMS")]:
                open_feature_dialog(obj)
                QtWidgets.QApplication.processEvents()
                through(obj, obj.Name)
    finally:
        words.App = real
        _close_leftover_dialog()
        for name in set(App.listDocuments()) - before:
            App.closeDocument(name)
    problems = [f"{where}: {text!r}" for text, where in left.items()]
    if problems:
        raise RuntimeError(f"{len(problems)} texts: " + "; ".join(problems))
    return f"{count} looks at {len(brackets.known)} texts"


def run():
    from freecad.GenSurf.ui import commands, view_provider
    Gui.activateWorkbench("GenerativeSurfacesWorkbench")
    view_provider.Gui = SPY  # panels are shown through this module
    tmp = tempfile.mkdtemp(prefix="gensurf-smoke-")
    try:
        check("toolbars", toolbars)

        App.newDocument("Smoke")
        check("construction sets", construction_sets)
        check("loft seams and directions", loft_seams_and_directions)
        check("spline points and tangents", spline_points_and_tangents)
        check("polyline corners", polyline_corners)
        check("spiral sizes", spiral_modes)
        check("curve from two views", two_view_curve)
        check("sweep ruled mode and length", sweep_ruled_mode_and_length)
        check("sweep that touches a surface", sweep_that_touches)
        check("line where the surface is clicked", line_where_clicked)
        check("network by clicking", network_by_clicking)
        check("keep one piece", keep_one_piece)
        check("number fields", number_fields)
        check("sketches stay", sketches_stay)
        check("picks keep their place", picks_keep_their_place)
        check("extend several edges", extend_several_edges)
        check("what else is where one clicks", also_here)
        check("cut by clicking", cut_by_clicking)
        check("zebra stripes", zebra_stripes)
        check("zebra on what is deleted", zebra_on_what_is_deleted)
        check("selected before the tool", selected_before_the_tool)
        check("nothing left half done", nothing_left_half_done)
        check("developable surface", developable_panel)
        check("blend corners", blend_corners)
        check("smooth curve", smooth_curve)
        check("fill panel", fill_panel)
        check("meet edge", meet_edge_panel)
        check("smooth fillet", smooth_fillet)
        check("rolled fillet", rolled_fillet)
        check("untouched edge", untouched_edge)
        check("changing fillet", changing_fillet)
        check("changing sweep", changing_sweep)
        check("sketch on a plane", sketch_on_a_plane)
        check("bridge in a sketch", sketch_bridge)
        check("planes on the screen", lambda: planes_on_the_screen(tmp))
        check("points by clicking", points_by_clicking)
        check("plane definitions", plane_definitions)
        check("lines by clicking", lines_by_clicking)
        check("circles by clicking", circles_by_clicking)
        check("untrim", untrim_face_and_edges)
        check("comb on a surface", lambda: comb_on_a_surface(tmp))
        App.setActiveDocument("Smoke")
        check("position without a support", position_without_support)
        check("moving tools", moving_tools)
        App.setActiveDocument("Smoke")
        for name, _type_id, text, _tip in commands._FEATURES:
            check(f"command {text}",
                  lambda n=name: create_with_command(n))
        check("names unlike FreeCAD's", names_unlike_freecad)
        check("drawn finely", drawn_finely)
        App.closeDocument("Smoke")

        path = os.path.join(tmp, "legacy.FCStd")
        shutil.copyfile(os.path.join(REPO, "tests", "data",
                                     "gensurf_v028_legacy.FCStd"), path)
        legacy = App.openDocument(path)
        QtWidgets.QApplication.processEvents()  # deferred repairs run here
        legacy.recompute()
        Gui.SendMsgToActiveView("ViewFit")
        check("tree icons", lambda: tree_icons(legacy))
        seen = set()
        for obj in legacy.Objects:
            gstype = getattr(obj, "GSType", "")
            if obj.TypeId != "Part::FeaturePython" or gstype in seen:
                continue
            seen.add(gstype)
            check(f"edit {gstype} ({obj.Name})",
                  lambda o=obj: edit_existing(o))
        # saved with its view providers, then reopened without attach()
        again = os.path.join(tmp, "again.FCStd")
        legacy.saveAs(again)
        App.closeDocument(legacy.Name)
        check("reopen without attach", lambda: reopen_without_attach(again))
        copies = []
        for name in ("gensurf_v028_legacy", "GenSurf_Demo"):
            copies.append(os.path.join(tmp, f"{name}-copy.FCStd"))
            shutil.copyfile(os.path.join(REPO, "tests", "data",
                                         f"{name}.FCStd"), copies[-1])
        check("every text can be translated",
              lambda: every_text_in_every_mode(copies))
    except Exception:  # noqa: BLE001
        RESULTS.append("FAIL harness: " + traceback.format_exc())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        with open(LOG, "w", encoding="utf-8") as f:
            f.write("\n".join(RESULTS) + "\n")
        App.Console.PrintMessage(f"[smoke] {len(RESULTS)} checks -> {LOG}\n")
        QtCore.QTimer.singleShot(500, Gui.getMainWindow().close)


QtCore.QTimer.singleShot(2500, run)
