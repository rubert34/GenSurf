"""GenSurf's tools for a sketch that is open. FreeCAD shows the toolbars of
its own sketch workbench then, so the buttons are added to those. Imported at
every start of the window: the tools themselves load at the first click."""

import os

import FreeCAD as App
import FreeCADGui as Gui

from freecad import GenSurf

QT_TRANSLATE_NOOP = App.Qt.QT_TRANSLATE_NOOP

_SKETCH = "Sketcher::SketchObject"
_HELPER = "GenSurf.Bridge"      # the tag of features/sketch_bridge.py

#: the tool that waits for clicks in the open sketch
running = None


def open_sketch():
    """The sketch that is being edited in the document in front, or None."""
    doc = Gui.activeDocument()
    edited = doc.getInEdit() if doc is not None else None
    sketch = getattr(edited, "Object", None)
    return sketch if sketch is not None and \
        sketch.isDerivedFrom(_SKETCH) else None


class _Bridge:
    """One of the two bridges."""

    def __init__(self, name, order, text, tip):
        self.name, self.order, self.text, self.tip = name, order, text, tip

    def GetResources(self):
        return {"MenuText": self.text, "ToolTip": self.tip,
                "CmdType": "ForEdit",   # or it is grey while a sketch is open
                "Pixmap": os.path.join(GenSurf.PACKAGE_DIR, "resources",
                                       "icons", f"{self.name}.svg")}

    def IsActive(self):
        return open_sketch() is not None

    def Activated(self):
        from freecad.GenSurf.ui import sketch_bridge
        sketch_bridge.begin(self.order)


_BRIDGES = (
    _Bridge("GenSurf_SketchBridge", 2,
            QT_TRANSLATE_NOOP("GenSurf_SketchBridge",
                              "Sketch Bridge, Curvature"),
            QT_TRANSLATE_NOOP("GenSurf_SketchBridge",
                              "Join two curve ends of the sketch with a "
                              "curve that is as curved as they are where it "
                              "meets them. Click the two curves, near the "
                              "ends to join; drag the poles to shape the "
                              "bridge")),
    _Bridge("GenSurf_SketchBridgeTangent", 1,
            QT_TRANSLATE_NOOP("GenSurf_SketchBridgeTangent",
                              "Sketch Bridge, Tangent"),
            QT_TRANSLATE_NOOP("GenSurf_SketchBridgeTangent",
                              "Join two curve ends of the sketch with a "
                              "curve that is tangent to both. Click the two "
                              "curves, near the ends to join; drag the poles "
                              "to shape the bridge")),
)


class _BridgeGroup:
    """The fly-out button."""
    NAME = "GenSurf_Group_SketchBridge"

    def GetCommands(self):
        return tuple(each.name for each in _BRIDGES)

    def GetDefaultCommand(self):
        return 0

    def GetResources(self):
        return {"MenuText": QT_TRANSLATE_NOOP("GenSurf_Group_SketchBridge",
                                              "Sketch Bridge"),
                "CmdType": "ForEdit",
                "ToolTip": QT_TRANSLATE_NOOP(
                    "GenSurf_Group_SketchBridge",
                    "Join two curve ends of the sketch: with the same "
                    "curvature, or tangent")}

    def IsActive(self):
        return open_sketch() is not None


class _Places:
    """Where the buttons are: beside the fillets of the sketch in the
    toolbar, and at the end of the Sketch menu. (FreeCAD cannot add to a menu
    inside of that.)"""

    def modifyToolBars(self):
        return [{"insert": _BridgeGroup.NAME,
                 "toolItem": "Sketcher_CompCreateFillets"}]

    def modifyMenuBar(self):
        return [{"append": each.name, "menuItem": "Geometries"}
                for each in _BRIDGES]


class _Leaving:
    """When a sketch is left: the tool stops, and helpers that hold nothing
    any more go."""

    def slotResetEdit(self, edited):
        if running is not None:
            running.stop()
        sketch = getattr(edited, "Object", None)
        if sketch is None or not sketch.isDerivedFrom(_SKETCH) or not any(
                curve.hasExtensionOfName(_HELPER)
                for curve in sketch.Geometry):
            return
        from PySide import QtCore
        from freecad.GenSurf.ui import sketch_bridge
        doc, name = sketch.Document.Name, sketch.Name
        QtCore.QTimer.singleShot(
            0, lambda: sketch_bridge.tidy_after(doc, name))


_places = _leaving = None


def install():
    global _places, _leaving
    if _places is not None:
        return
    for each in _BRIDGES:
        Gui.addCommand(each.name, each)
    Gui.addCommand(_BridgeGroup.NAME, _BridgeGroup())
    _places, _leaving = _Places(), _Leaving()
    Gui.addWorkbenchManipulator(_places)
    Gui.addDocumentObserver(_leaving)
