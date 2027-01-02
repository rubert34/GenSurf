"""Generic view provider for all GS features.

Owns the tree icon and the double-click behavior (open the feature's task
panel instead of FreeCAD's default Transform dragger).
"""

import os
from contextlib import nullcontext
from importlib import import_module

import FreeCAD as App
import FreeCADGui as Gui

from freecad import GenSurf
from freecad.GenSurf.ui.undo import undo_step
from freecad.GenSurf.words import tr

ICON_DIR = os.path.join(GenSurf.PACKAGE_DIR, "resources", "icons")

#: degrees from facet to facet; FreeCAD's 28.5 leaves ragged highlights
DISPLAY_ANGLE = 6.0


def _icon_by_type():
    """Tree icon per feature type: the icon of the command that creates
    it (resources/icons/<command name>.svg)."""
    from freecad.GenSurf.ui.commands import _COMPANIONS, _FEATURES
    icons = {type_id: f"{name}.svg" for name, type_id, _t, _tip in _FEATURES}
    icons.update((type_id, f"{name}.svg") for name, type_id in _COMPANIONS)
    return icons


_ICON_BY_TYPE = {}


class GSViewProvider:
    # FreeCAD calls attach() once per opened view object, and not at all
    # when the proxy is replaced later. Until vobj is known the icon is
    # FreeCAD's own; ensure_view_providers() fills it in.
    vobj = None

    def __init__(self, vobj):
        # attach() is not called when the proxy is set on an existing view
        # object (repair of files saved without GUI data): keep it here too
        self.vobj = vobj
        vobj.Proxy = self

    def attach(self, vobj):
        self.vobj = vobj

    def getIcon(self):
        if not _ICON_BY_TYPE:
            _ICON_BY_TYPE.update(_icon_by_type())
        obj = getattr(self.vobj, "Object", None)
        icon = _ICON_BY_TYPE.get(getattr(obj, "GSType", ""))
        return os.path.join(ICON_DIR, icon) if icon else None

    def doubleClicked(self, vobj):
        open_feature_dialog(vobj.Object, created=False)
        return True  # swallow the default Transform action

    def setupContextMenu(self, vobj, menu):
        obj = vobj.Object
        proxy = getattr(obj, "Proxy", None)
        if proxy is not None and proxy.can_upgrade(obj):
            action = menu.addAction(tr("Upgrade to current algorithm"))
            action.triggered.connect(lambda: upgrade_algorithm(obj))

    def claimChildren(self):
        return []

    def dumps(self):
        return None

    def loads(self, state):
        return None


class SetViewProvider:
    """View provider of a construction set: its tree icon shows whether it
    is the active set (where new features go), and its context menu
    offers Set Active. Children are shown by FreeCAD's group handling."""

    vobj = None  # see GSViewProvider

    def __init__(self, vobj):
        self.vobj = vobj  # see GSViewProvider.__init__
        vobj.Proxy = self

    def attach(self, vobj):
        self.vobj = vobj

    def getIcon(self):
        obj = getattr(self.vobj, "Object", None)
        active = getattr(obj, "ActiveSet", False)
        name = "GenSurf_SetActive.svg" if active else \
            "GenSurf_ConstructionSet.svg"
        return os.path.join(ICON_DIR, name)

    def updateData(self, obj, prop):
        if prop == "ActiveSet":
            if self.vobj is None:
                self.vobj = obj.ViewObject
            refresh = getattr(self.vobj, "signalChangeIcon", None)
            if refresh:
                refresh()

    def setupContextMenu(self, vobj, menu):
        obj = vobj.Object
        if getattr(obj, "ActiveSet", False):
            action = menu.addAction(tr("Set Inactive"))
            action.setToolTip(tr(
                "New features will go to the top level of the document"))
        else:
            action = menu.addAction(tr("Set Active"))
            action.setToolTip(tr(
                "New features will be inserted into this set"))
        action.triggered.connect(lambda: toggle_active_set(obj))

    def dumps(self):
        return None

    def loads(self, state):
        return None


def toggle_active_set(obj):
    """Set Active / Set Inactive: make a construction set the active one,
    or switch it off if it already is (one undoable step)."""
    from freecad.GenSurf.containers import set_active_set, set_inactive
    with undo_step(obj.Document, tr("Set active construction set")):
        if obj.ActiveSet:
            set_inactive(obj)
            message = tr(
                "{} is inactive: new features go to the top level of the "
                "document", obj.Label)
        else:
            set_active_set(obj)
            message = tr(
                "{} is now the active set: new features go into it", obj.Label)
    App.Console.PrintMessage(f"[GenSurf] {message}\n")


def draw_finely(vobj):
    """Draw a feature finely enough for its highlights to be judged. A
    finer setting stays."""
    if vobj.AngularDeflection.Value > DISPLAY_ANGLE:
        vobj.AngularDeflection = DISPLAY_ANGLE


def upgrade_algorithm(obj):
    """Move a feature built with an older algorithm to the current one
    (one undoable step; the geometry may change)."""
    with undo_step(obj.Document,
                   tr("Upgrade {} to current algorithm", obj.Label)):
        draw_finely(obj.ViewObject)
        if obj.Proxy.upgrade_algorithm(obj):
            obj.Document.recompute()


#: CUSTOM_PANEL of a feature class -> (module, class)
_PANELS = {
    None: ("task_panels", "FeatureTaskPanel"),
    "changing": ("changing_panel", "ChangingTaskPanel"),
    "cut": ("cut_panel", "CutTaskPanel"),
    "blend": ("blend_panel", "BlendTaskPanel"),
    "developable": ("developable_panel", "DevelopableTaskPanel"),
    "fill": ("fill_panel", "FillTaskPanel"),
    "fillet": ("fillet_panel", "FilletTaskPanel"),
    "loft": ("loft_panel", "LoftTaskPanel"),
    "network": ("network_panel", "NetworkTaskPanel"),
    "marked": ("fillet_panel", "MarkedTaskPanel"),
    "meet": ("meet_edge_panel", "MeetEdgeTaskPanel"),
    "polyline": ("polyline_panel", "PolylineTaskPanel"),
    "spline": ("spline_panel", "SplineTaskPanel"),
    "extract": ("extract_panel", "ExtractTaskPanel"),
    "smooth": ("smooth_panel", "SmoothTaskPanel"),
}


#: VIEW of a feature class -> (module, class)
_VIEWS = {
    None: ("view_provider", "GSViewProvider"),
    "comb": ("comb_view", "CombViewProvider"),
    "plane": ("plane_view", "PlaneViewProvider"),
}


def provider_of(obj):
    """The view provider class for a feature."""
    module, name = _VIEWS[getattr(obj.Proxy, "VIEW", None)]
    return getattr(import_module(f"freecad.GenSurf.ui.{module}"), name)


def open_feature_dialog(obj, created=False):
    """Show the task panel of a GenSurf feature. Its whole session is one
    undo step; for a new feature the caller has opened it."""
    if Gui.Control.activeDialog():
        App.Console.PrintWarning(
            "[GenSurf] close the active task dialog first\n")
        return
    if obj.GSType == "GenSurf::FlatShape":
        if obj.Source is None:
            return
        obj = obj.Source  # edited in the panel of its surface
    module, name = _PANELS[getattr(obj.Proxy, "CUSTOM_PANEL", None)]
    panel_class = getattr(import_module(
        f"freecad.GenSurf.ui.{module}"), name)
    step = nullcontext() if created else undo_step(
        obj.Document, tr("Edit {}", obj.Label), stays_open=True)
    with step:
        panel = panel_class(obj, created=created)
        try:
            panel.start()
            Gui.Control.showDialog(panel)
        except BaseException:
            panel._cleanup()
            raise


def ensure_view_providers(doc):
    """Attach GenSurf's view providers to features and construction sets
    that lack one: documents saved without GUI data (scripts, tests) or
    by earlier versions restore with an empty proxy (None or 0). Also
    give providers that were never attached their view object."""
    if not App.GuiUp or doc is None:
        return
    from freecad.GenSurf.containers import is_set
    from freecad.GenSurf.features import FEATURES
    for obj in doc.Objects:
        vo = getattr(obj, "ViewObject", None)
        if vo is None:
            continue
        proxy = getattr(vo, "Proxy", None)
        kind = provider_of(obj) if getattr(obj, "GSType", "") in FEATURES \
            else None
        if isinstance(proxy, GSViewProvider) and kind is not None \
                and not isinstance(proxy, kind):
            kind(vo)   # saved before its kind of feature had its own
            continue
        if isinstance(proxy, (GSViewProvider, SetViewProvider)) \
                and proxy.vobj is None:
            proxy.vobj = vo  # restored without attach()
            vo.signalChangeIcon()
        if hasattr(proxy, "getIcon"):
            continue
        if kind is not None:
            kind(vo)
        elif is_set(obj):
            SetViewProvider(vo)
