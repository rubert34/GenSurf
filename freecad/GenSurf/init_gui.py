"""The workbench, as FreeCAD shows it. Imported at every start of the
window, never by freecadcmd; the tools load in Initialize()."""

import os

import FreeCAD as App
import FreeCADGui

from freecad import GenSurf

translate = App.Qt.translate

FreeCADGui.addLanguagePath(
    os.path.join(GenSurf.PACKAGE_DIR, "resources", "translations"))
FreeCADGui.updateLocale()


class GenerativeSurfacesWorkbench(FreeCADGui.Workbench):
    """Generative surfacing workbench."""

    MenuText = "GenSurf"
    ToolTip = translate("Workbench",
                        "Generative wireframe and surface modeling")

    def __init__(self):
        self.Icon = os.path.join(
            GenSurf.PACKAGE_DIR, "resources", "icons", "GenSurf_Workbench.svg"
        )

    def Initialize(self):
        # Import here (not module top level) per FreeCAD workbench rules.
        import SketcherGui  # noqa: F401, Sketch GS makes its sketches
        from freecad.GenSurf.ui import commands, observers
        self.__class__._commands = commands.register_all()
        observers.install()  # new sketches land in the active set

        # fly-out groups + single buttons, by task
        for title, items in commands.TOOLBARS:
            self.appendToolbar(title, items)
        for title, items in commands.MENUS:
            self.appendMenu(["&GenSurf", title], items)

    def Activated(self):
        # Give GenSurf features in already open documents their view
        # providers (files saved without GUI data restore without them).
        from freecad.GenSurf.ui.view_provider import ensure_view_providers
        for name in App.listDocuments():
            ensure_view_providers(App.getDocument(name))

    def GetClassName(self):
        return "Gui::PythonWorkbench"


FreeCADGui.addWorkbench(GenerativeSurfacesWorkbench())

# documents opened later, whichever workbench is active, get GenSurf's
# view providers for their GenSurf features (lightweight observer)
from freecad.GenSurf.ui import observers as _observers  # noqa: E402
_observers.install_restore_repair()

# the tools for an open sketch are buttons in FreeCAD's sketch toolbars
from freecad.GenSurf.ui import in_sketch as _in_sketch  # noqa: E402
_in_sketch.install()
