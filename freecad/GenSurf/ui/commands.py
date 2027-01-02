"""GUI command registration.

Every operator gets a command (created from the feature registry by type
identifier): Activated() creates the object in the active construction
set, seeds its inputs from the current selection and opens its task
panel. Toolbars and fly-out groups are organised by task: Sets, Curves,
Surfaces, Edit and Inspect.
"""

import os

import FreeCAD as App
import FreeCADGui as Gui

from freecad import GenSurf
from freecad.GenSurf.containers import make_construction_set, is_set
from freecad.GenSurf.features.picks import meant
from freecad.GenSurf.ui.picking import clicks, on_one_object, selected
from freecad.GenSurf.ui.undo import undo_step

# marks a text for translation and returns it as it is: FreeCAD looks up a
# command's texts under the command's name, and titles under "Workbench"
QT_TRANSLATE_NOOP = App.Qt.QT_TRANSLATE_NOOP

ICON_DIR = os.path.join(GenSurf.PACKAGE_DIR, "resources", "icons")


def _icon(command_name):
    return os.path.join(ICON_DIR, f"{command_name}.svg")


class _InsertConstructionSet:
    def GetResources(self):
        return {
            "MenuText": QT_TRANSLATE_NOOP("GenSurf_ConstructionSet",
                                          "Construction Set"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "GenSurf_ConstructionSet",
                "Insert a construction set and make it active"),
            "Pixmap": _icon("GenSurf_ConstructionSet"),
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        doc = App.ActiveDocument
        with undo_step(doc, "Insert construction set"):
            make_construction_set(doc)


class _SetActive:
    def GetResources(self):
        return {
            "MenuText": QT_TRANSLATE_NOOP("GenSurf_SetActive",
                                          "Set Active / Inactive"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "GenSurf_SetActive",
                "Make the selected construction set active (new features go "
                "into it), or inactive if it already is (new features go to "
                "the top level)"),
            "Pixmap": _icon("GenSurf_SetActive"),
        }

    @staticmethod
    def _selected_set():
        sel = Gui.Selection.getSelection()
        return sel[0] if len(sel) == 1 and is_set(sel[0]) else None

    def IsActive(self):
        return self._selected_set() is not None

    def Activated(self):
        from freecad.GenSurf.ui.view_provider import toggle_active_set
        target = self._selected_set()
        if target is not None:
            toggle_active_set(target)


#: ends the name of every tool that FreeCAD has a namesake of
NAME_SUFFIX = " GS"


class _Zebra:
    """A way of looking: pressed in while the stripes are on."""
    NAME = "GenSurf_Zebra"
    _following = False   # FreeCAD takes a change of the button for a press

    def GetResources(self):
        return {
            "MenuText": QT_TRANSLATE_NOOP("GenSurf_Zebra", "Zebra"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "GenSurf_Zebra",
                "Show stripes on the selected surfaces, or on everything "
                "visible, to see how smoothly they flow into each other; "
                "press again to take them away"),
            "Pixmap": _icon("GenSurf_Zebra"),
            "Checkable": False,   # not pressed in to start with
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self, _index=0):
        if self._following:
            return
        from freecad.GenSurf.ui import zebra
        zebra.tell(self._show_state)
        doc = App.ActiveDocument
        if zebra.running(doc):
            zebra.switch_off(doc)
            return
        view = zebra.switch_on(doc, Gui.Selection.getSelection(doc.Name))
        if not Gui.Control.activeDialog():
            from freecad.GenSurf.ui.zebra_panel import ZebraPanel
            Gui.Selection.clearSelection()
            Gui.Control.showDialog(ZebraPanel(view))

    def _show_state(self):
        from freecad.GenSurf.ui import zebra
        command = Gui.Command.get(self.NAME)
        on = zebra.running(App.ActiveDocument) is not None
        self._following = True
        try:
            for action in command.getAction() if command else ():
                action.setChecked(on)
        finally:
            self._following = False


class _Sketch:
    """FreeCAD's sketches, on a plane that is clicked before or after."""
    NAME = "GenSurf_Sketch"

    def GetResources(self):
        return {
            "MenuText": QT_TRANSLATE_NOOP("GenSurf_Sketch", "Sketch GS"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "GenSurf_Sketch",
                "Sketch on a plane or a flat face: the one selected, the one "
                "in the open panel, or else the one clicked next"),
            "Pixmap": "Sketcher_NewSketch",   # FreeCAD's own
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        from freecad.GenSurf.ui.sketch_start import begin
        begin()


class _FeatureCommand:
    def __init__(self, type_id, menu_text, tooltip, icon):
        self.type_id = type_id
        self.menu_text = menu_text
        self.tooltip = tooltip
        self.icon = icon

    def GetResources(self):
        return {
            "MenuText": self.menu_text,
            "ToolTip": self.tooltip,
            "Pixmap": os.path.join(ICON_DIR, self.icon),
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        from freecad.GenSurf.features import factory
        from freecad.GenSurf.ui.view_provider import open_feature_dialog

        if Gui.Control.activeDialog():
            App.Console.PrintWarning(
                "[GenSurf] close the active task dialog first\n")
            return
        doc = App.ActiveDocument
        # the panel ends this step: OK keeps the feature, Cancel removes it
        with undo_step(doc, self.menu_text, stays_open=True):
            obj = factory(self.type_id)(doc)
            if self.menu_text.endswith(NAME_SUFFIX):
                obj.Label = self.menu_text  # also told apart in the tree
            self._prefill_from_selection(obj)
            doc.recompute()
            open_feature_dialog(obj, created=True)

    @staticmethod
    def _prefill_from_selection(obj):
        """Fill the inputs with what was selected before the command."""
        from freecad.GenSurf.features.slots import share_out
        proxy = obj.Proxy
        picks = [(o, sub) for o, sub in selected() if o is not obj]
        if hasattr(proxy, "adopt"):   # it knows what fits them
            if picks:
                proxy.adopt(obj, picks)
            for prop in getattr(proxy, "CLICKED", ()):
                link = getattr(obj, prop)
                for source, sub, place in clicks() if link else ():
                    if (source, [sub] if sub else []) == (
                            link[0], list(link[1])):
                        proxy.clicked(obj, prop, source, sub, place)
            return
        slots = [(s[0], s[2], len(s) > 3 and s[3], len(s) > 4 and s[4])
                 for s in getattr(proxy, "INPUT_SLOTS", ())]
        several = {s[0] for s in slots if s[3]}
        for prop, taken in share_out(slots, picks).items():
            taken = list(dict.fromkeys(
                (o, meant(proxy, prop, o, sub)) for o, sub in taken))
            if prop in several and not on_one_object(obj, prop):
                setattr(obj, prop, [(o, [sub]) for o, sub in taken])
            else:
                first = taken[0][0]
                setattr(obj, prop, (first, [sub for o, sub in taken
                                            if o is first and sub]))


#: (command name, type identifier, menu text, tooltip); the icon is
#: resources/icons/<command name>.svg. A tool named like one of FreeCAD's
#: own (its Part workbench has a Loft too) carries NAME_SUFFIX.
_FEATURES = (
    # -- curves
    ("GenSurf_Point", "GenSurf::Point",
     QT_TRANSLATE_NOOP("GenSurf_Point", "Point GS"),
     QT_TRANSLATE_NOOP("GenSurf_Point",
                       "Point: coordinates, on curve/plane/surface, center, "
                       "between")),
    ("GenSurf_Line", "GenSurf::Line",
     QT_TRANSLATE_NOOP("GenSurf_Line", "Line GS"),
     QT_TRANSLATE_NOOP("GenSurf_Line",
                       "Line: between points, touching curves, along a "
                       "direction, at an angle, square to a surface, axis, "
                       "where planes meet, midway")),
    ("GenSurf_Plane", "GenSurf::DatumPlane",
     QT_TRANSLATE_NOOP("GenSurf_Plane", "Plane GS"),
     QT_TRANSLATE_NOOP("GenSurf_Plane",
                       "Datum plane: offset, parallel, at an angle, midway, "
                       "through points, lines or a curve, across a curve, "
                       "tangent, equation, best fit")),
    ("GenSurf_Circle", "GenSurf::Circle",
     QT_TRANSLATE_NOOP("GenSurf_Circle", "Circle GS"),
     QT_TRANSLATE_NOOP("GenSurf_Circle",
                       "Circle or arc: around a center or an axis, through "
                       "points, touching one, two or three curves")),
    ("GenSurf_Polyline", "GenSurf::Polyline",
     QT_TRANSLATE_NOOP("GenSurf_Polyline", "Polyline GS"),
     QT_TRANSLATE_NOOP("GenSurf_Polyline",
                       "Straight lines from point to point, with a radius at "
                       "the corners if wanted")),
    ("GenSurf_Spline", "GenSurf::Spline",
     QT_TRANSLATE_NOOP("GenSurf_Spline", "Spline"),
     QT_TRANSLATE_NOOP("GenSurf_Spline",
                       "Spline through ordered points with optional "
                       "tangents")),
    ("GenSurf_Helix", "GenSurf::Helix",
     QT_TRANSLATE_NOOP("GenSurf_Helix", "Helix GS"),
     QT_TRANSLATE_NOOP("GenSurf_Helix",
                       "Helix around an axis from a starting point")),
    ("GenSurf_Spiral", "GenSurf::Spiral",
     QT_TRANSLATE_NOOP("GenSurf_Spiral", "Spiral GS"),
     QT_TRANSLATE_NOOP("GenSurf_Spiral",
                       "Flat curve that winds around a point while its radius "
                       "grows or shrinks")),
    ("GenSurf_Spine", "GenSurf::SpineCurve",
     QT_TRANSLATE_NOOP("GenSurf_Spine", "Spine"),
     QT_TRANSLATE_NOOP("GenSurf_Spine",
                       "Curve midway between two rails, or crossing ordered "
                       "section planes at right angles")),
    ("GenSurf_CurveFillet", "GenSurf::CurveFillet",
     QT_TRANSLATE_NOOP("GenSurf_CurveFillet", "Curve Fillet"),
     QT_TRANSLATE_NOOP("GenSurf_CurveFillet",
                       "Fillet arc between two curves, with optional "
                       "trimming")),
    ("GenSurf_BridgeCurve", "GenSurf::BridgeCurve",
     QT_TRANSLATE_NOOP("GenSurf_BridgeCurve", "Bridge Curve"),
     QT_TRANSLATE_NOOP("GenSurf_BridgeCurve",
                       "Curve joining two curve ends with G0/G1/G2 "
                       "continuity and tension")),
    ("GenSurf_SmoothCurve", "GenSurf::SmoothCurve",
     QT_TRANSLATE_NOOP("GenSurf_SmoothCurve", "Smooth Curve"),
     QT_TRANSLATE_NOOP("GenSurf_SmoothCurve",
                       "Take small gaps, slight angles and curvature jumps "
                       "out of a curve, within a largest deviation")),
    ("GenSurf_OffsetCurveOnSurface", "GenSurf::OffsetCurveOnSurface",
     QT_TRANSLATE_NOOP("GenSurf_OffsetCurveOnSurface",
                       "Offset Curve on Surface"),
     QT_TRANSLATE_NOOP("GenSurf_OffsetCurveOnSurface",
                       "Offset a curve on its support at a constant "
                       "distance")),
    ("GenSurf_OffsetCurve3D", "GenSurf::OffsetCurve3D",
     QT_TRANSLATE_NOOP("GenSurf_OffsetCurve3D", "Offset Curve 3D"),
     QT_TRANSLATE_NOOP("GenSurf_OffsetCurve3D",
                       "Offset a 3D curve perpendicular to a direction")),
    ("GenSurf_Extract", "GenSurf::Extract",
     QT_TRANSLATE_NOOP("GenSurf_Extract", "Extract"),
     QT_TRANSLATE_NOOP("GenSurf_Extract",
                       "Extract faces or edges, each with its own "
                       "propagation")),
    ("GenSurf_BoundaryCurves", "GenSurf::BoundaryCurves",
     QT_TRANSLATE_NOOP("GenSurf_BoundaryCurves", "Boundary Curves"),
     QT_TRANSLATE_NOOP("GenSurf_BoundaryCurves",
                       "Free boundary of a surface, with propagation and "
                       "limits")),
    ("GenSurf_Intersection", "GenSurf::Intersection",
     QT_TRANSLATE_NOOP("GenSurf_Intersection", "Intersection GS"),
     QT_TRANSLATE_NOOP("GenSurf_Intersection",
                       "Intersect two elements: points, curves or surface "
                       "pieces")),
    ("GenSurf_Projection", "GenSurf::ProjectedCurve",
     QT_TRANSLATE_NOOP("GenSurf_Projection", "Projection"),
     QT_TRANSLATE_NOOP("GenSurf_Projection",
                       "Project a curve onto a support surface")),
    ("GenSurf_TwoViewCurve", "GenSurf::TwoViewCurve",
     QT_TRANSLATE_NOOP("GenSurf_TwoViewCurve", "Two-View Curve"),
     QT_TRANSLATE_NOOP("GenSurf_TwoViewCurve",
                       "Curve in space from its two views: it looks like one "
                       "curve from one side, and like another from another")),
    # -- surfaces
    ("GenSurf_Extrude", "GenSurf::ExtrudedSurface",
     QT_TRANSLATE_NOOP("GenSurf_Extrude", "Extrude GS"),
     QT_TRANSLATE_NOOP("GenSurf_Extrude", "Extrude a profile into a surface")),
    ("GenSurf_Revolve", "GenSurf::RevolvedSurface",
     QT_TRANSLATE_NOOP("GenSurf_Revolve", "Revolve GS"),
     QT_TRANSLATE_NOOP("GenSurf_Revolve",
                       "Revolve a profile around an axis into a surface")),
    ("GenSurf_Sphere", "GenSurf::Sphere",
     QT_TRANSLATE_NOOP("GenSurf_Sphere", "Sphere GS"),
     QT_TRANSLATE_NOOP("GenSurf_Sphere",
                       "Spherical surface, whole or bounded by "
                       "latitude/longitude angles")),
    ("GenSurf_Offset", "GenSurf::OffsetSurface",
     QT_TRANSLATE_NOOP("GenSurf_Offset", "Offset Surface"),
     QT_TRANSLATE_NOOP("GenSurf_Offset",
                       "Offset a surface along its normals")),
    ("GenSurf_SweepCurve", "GenSurf::SweepExplicit",
     QT_TRANSLATE_NOOP("GenSurf_SweepCurve", "Sweep Curve"),
     QT_TRANSLATE_NOOP("GenSurf_SweepCurve",
                       "Sweep a profile curve along one or two rails, or a "
                       "rail and a direction")),
    ("GenSurf_SweepRuled", "GenSurf::SweepLine",
     QT_TRANSLATE_NOOP("GenSurf_SweepRuled", "Sweep Ruled"),
     QT_TRANSLATE_NOOP("GenSurf_SweepRuled",
                       "Ruled sweep: between rails, about a middle rail, at "
                       "an angle to a surface, or drafted from a direction")),
    ("GenSurf_SweepArc", "GenSurf::SweepCircle",
     QT_TRANSLATE_NOOP("GenSurf_SweepArc", "Sweep Arc"),
     QT_TRANSLATE_NOOP("GenSurf_SweepArc",
                       "Circular sweep: through three rails, two rails and "
                       "a radius, or around a center rail")),
    ("GenSurf_SweepConic", "GenSurf::SweepConic",
     QT_TRANSLATE_NOOP("GenSurf_SweepConic", "Sweep Conic"),
     QT_TRANSLATE_NOOP("GenSurf_SweepConic",
                       "Conic sweep: tangent to two surfaces, or through "
                       "five rails")),
    ("GenSurf_Loft", "GenSurf::Loft",
     QT_TRANSLATE_NOOP("GenSurf_Loft", "Loft GS"),
     QT_TRANSLATE_NOOP("GenSurf_Loft",
                       "Surface through ordered sections, optionally "
                       "following rails")),
    ("GenSurf_Network", "GenSurf::Network",
     QT_TRANSLATE_NOOP("GenSurf_Network", "Network"),
     QT_TRANSLATE_NOOP("GenSurf_Network",
                       "Surface through a grid of crossing curves, picked "
                       "in any order, with optional tangency or curvature "
                       "continuity to supports on its borders")),
    ("GenSurf_Fill", "GenSurf::Fill",
     QT_TRANSLATE_NOOP("GenSurf_Fill", "Fill"),
     QT_TRANSLATE_NOOP("GenSurf_Fill",
                       "N-sided patch bounded by a closed loop of curves")),
    ("GenSurf_Blend", "GenSurf::BlendSurface",
     QT_TRANSLATE_NOOP("GenSurf_Blend", "Blend"),
     QT_TRANSLATE_NOOP("GenSurf_Blend",
                       "Surface between two curves with G0/G1/G2 continuity")),
    ("GenSurf_Developable", "GenSurf::Developable",
     QT_TRANSLATE_NOOP("GenSurf_Developable", "Developable Surface"),
     QT_TRANSLATE_NOOP("GenSurf_Developable",
                       "Panel between two rails that can be cut from a flat "
                       "sheet, with its flat shape")),
    # -- edit
    ("GenSurf_Split", "GenSurf::Split",
     QT_TRANSLATE_NOOP("GenSurf_Split", "Cut GS"),
     QT_TRANSLATE_NOOP("GenSurf_Split",
                       "Cut a surface, curve or solid with one or more "
                       "others, and choose what to keep")),
    ("GenSurf_Trim", "GenSurf::Trim",
     QT_TRANSLATE_NOOP("GenSurf_Trim", "Trim GS"),
     QT_TRANSLATE_NOOP("GenSurf_Trim",
                       "Cut two or more elements with each other, and "
                       "join the parts to keep")),
    ("GenSurf_Untrim", "GenSurf::Untrim",
     QT_TRANSLATE_NOOP("GenSurf_Untrim", "Untrim"),
     QT_TRANSLATE_NOOP("GenSurf_Untrim",
                       "Take trims off again: all of a face, its holes, "
                       "single edges, or what was cut off a curve")),
    ("GenSurf_NearestPiece", "GenSurf::NearestPiece",
     QT_TRANSLATE_NOOP("GenSurf_NearestPiece", "Nearest Piece"),
     QT_TRANSLATE_NOOP("GenSurf_NearestPiece",
                       "Keep one piece of an element that has several: the "
                       "nearest to something, or the farthest")),
    ("GenSurf_Extremum", "GenSurf::Extremum",
     QT_TRANSLATE_NOOP("GenSurf_Extremum", "Extremum"),
     QT_TRANSLATE_NOOP("GenSurf_Extremum",
                       "Where an element is highest along a direction, "
                       "farthest from something, or turned the most")),
    ("GenSurf_IsoparametricCurve", "GenSurf::IsoparametricCurve",
     QT_TRANSLATE_NOOP("GenSurf_IsoparametricCurve", "Isoparametric Curve"),
     QT_TRANSLATE_NOOP("GenSurf_IsoparametricCurve",
                       "A surface's own lines as curves, through a click, "
                       "through points or evenly spread")),
    ("GenSurf_Join", "GenSurf::Join",
     QT_TRANSLATE_NOOP("GenSurf_Join", "Join GS"),
     QT_TRANSLATE_NOOP("GenSurf_Join",
                       "Assemble surfaces or curves into one element")),
    ("GenSurf_MakeSolid", "GenSurf::MakeSolid",
     QT_TRANSLATE_NOOP("GenSurf_MakeSolid", "Make Solid"),
     QT_TRANSLATE_NOOP("GenSurf_MakeSolid",
                       "Turn a closed set of surfaces into a solid")),
    ("GenSurf_SurfaceFillet", "GenSurf::SurfaceFillet",
     QT_TRANSLATE_NOOP("GenSurf_SurfaceFillet", "Surface Fillet"),
     QT_TRANSLATE_NOOP("GenSurf_SurfaceFillet",
                       "Fillet between two surfaces, or across three: of a "
                       "radius or a width that may change along it, or up "
                       "to a contact line; round, conic, or with sides that "
                       "continue their curvature")),
    ("GenSurf_EdgeFillet", "GenSurf::EdgeFillet",
     QT_TRANSLATE_NOOP("GenSurf_EdgeFillet", "Edge Fillet"),
     QT_TRANSLATE_NOOP("GenSurf_EdgeFillet",
                       "Round edges, by a radius or a width that may change "
                       "along the edge: a round fillet, or one whose sides "
                       "continue the curvature")),
    ("GenSurf_Chamfer", "GenSurf::Chamfer",
     QT_TRANSLATE_NOOP("GenSurf_Chamfer", "Chamfer GS"),
     QT_TRANSLATE_NOOP("GenSurf_Chamfer", "Bevel edges of a surface")),
    ("GenSurf_Extend", "GenSurf::Extend",
     QT_TRANSLATE_NOOP("GenSurf_Extend", "Extend"),
     QT_TRANSLATE_NOOP("GenSurf_Extend",
                       "Continue a curve past its ends or a surface past "
                       "its edges, or shorten it there, by a length or to "
                       "an element")),
    ("GenSurf_MeetEdge", "GenSurf::MeetEdge",
     QT_TRANSLATE_NOOP("GenSurf_MeetEdge", "Meet Edge"),
     QT_TRANSLATE_NOOP("GenSurf_MeetEdge",
                       "Change a surface so that one of its edges meets "
                       "another surface: in position, tangent, or with the "
                       "same curvature")),
    ("GenSurf_Translate", "GenSurf::Translate",
     QT_TRANSLATE_NOOP("GenSurf_Translate", "Translate"),
     QT_TRANSLATE_NOOP("GenSurf_Translate",
                       "Move elements along a direction, from point to "
                       "point, or along X, Y and Z; once or repeated")),
    ("GenSurf_Rotate", "GenSurf::Rotate",
     QT_TRANSLATE_NOOP("GenSurf_Rotate", "Rotate GS"),
     QT_TRANSLATE_NOOP("GenSurf_Rotate",
                       "Turn elements about an axis, by an angle or until "
                       "they lie on another element; once or repeated")),
    ("GenSurf_Scale", "GenSurf::Scale",
     QT_TRANSLATE_NOOP("GenSurf_Scale", "Scale GS"),
     QT_TRANSLATE_NOOP("GenSurf_Scale",
                       "Scale elements from a point, plane or line, by a "
                       "ratio or to a size, or along X, Y and Z")),
    ("GenSurf_Symmetry", "GenSurf::Symmetry",
     QT_TRANSLATE_NOOP("GenSurf_Symmetry", "Symmetry"),
     QT_TRANSLATE_NOOP("GenSurf_Symmetry",
                       "Mirror elements about a plane, line or point, and "
                       "join both halves into one")),
    ("GenSurf_Reposition", "GenSurf::Reposition",
     QT_TRANSLATE_NOOP("GenSurf_Reposition", "Reposition"),
     QT_TRANSLATE_NOOP("GenSurf_Reposition",
                       "Move elements from one coordinate system to "
                       "another")),
    ("GenSurf_Heal", "GenSurf::Heal",
     QT_TRANSLATE_NOOP("GenSurf_Heal", "Heal GS"),
     QT_TRANSLATE_NOOP("GenSurf_Heal",
                       "Repair surfaces: geometry fixes, small edges, "
                       "simplification")),
    # -- inspect
    ("GenSurf_CurvatureComb", "GenSurf::CurvatureComb",
     QT_TRANSLATE_NOOP("GenSurf_CurvatureComb", "Curvature Comb"),
     QT_TRANSLATE_NOOP("GenSurf_CurvatureComb",
                       "Curvature comb (porcupine) analysis of a curve")),
)

#: objects that a tool makes besides its own: (icon name, type identifier)
_COMPANIONS = (("GenSurf_FlatShape", "GenSurf::FlatShape"),)

_COMMANDS = {
    "GenSurf_ConstructionSet": _InsertConstructionSet(),
    "GenSurf_SetActive": _SetActive(),
    _Zebra.NAME: _Zebra(), _Sketch.NAME: _Sketch(),
}
_COMMANDS.update({
    name: _FeatureCommand(type_id, text, tip, f"{name}.svg")
    for name, type_id, text, tip in _FEATURES})


class _CommandGroup:
    """Fly-out button: one toolbar slot, a drop-down with the related
    commands (FreeCAD Python group-command protocol)."""

    def __init__(self, menu_text, tooltip, commands):
        self.menu_text = menu_text
        self.tooltip = tooltip
        self.commands = tuple(commands)

    def GetCommands(self):
        return self.commands

    def GetDefaultCommand(self):
        return 0

    def GetResources(self):
        return {"MenuText": self.menu_text, "ToolTip": self.tooltip}

    def IsActive(self):
        return App.ActiveDocument is not None


# fly-out groups, by what the user wants to do
_GROUPS = {
    "GenSurf_Group_CurveShapes": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_CurveShapes", "Curve shapes"),
        QT_TRANSLATE_NOOP("GenSurf_Group_CurveShapes",
                          "Circle GS, Polyline GS, Spline, Helix GS, Spiral "
                          "GS and Spine"),
        ["GenSurf_Circle", "GenSurf_Polyline", "GenSurf_Spline",
         "GenSurf_Helix", "GenSurf_Spiral", "GenSurf_Spine"]),
    "GenSurf_Group_CurveFilletBridge": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_CurveFilletBridge",
                          "Curve fillet, bridge & smooth"),
        QT_TRANSLATE_NOOP("GenSurf_Group_CurveFilletBridge",
                          "Curve Fillet, Bridge Curve and Smooth Curve"),
        ["GenSurf_CurveFillet", "GenSurf_BridgeCurve",
         "GenSurf_SmoothCurve"]),
    "GenSurf_Group_OffsetCurves": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_OffsetCurves", "Offset curves"),
        QT_TRANSLATE_NOOP("GenSurf_Group_OffsetCurves",
                          "Offset Curve on Surface and Offset Curve 3D"),
        ["GenSurf_OffsetCurveOnSurface", "GenSurf_OffsetCurve3D"]),
    "GenSurf_Group_DeriveCurves": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_DeriveCurves", "Derive curves"),
        QT_TRANSLATE_NOOP("GenSurf_Group_DeriveCurves",
                          "Extract, Boundary Curves, Isoparametric Curve, "
                          "Intersection GS, Projection, Two-View Curve, "
                          "Extremum and Nearest Piece"),
        ["GenSurf_Extract", "GenSurf_BoundaryCurves",
         "GenSurf_IsoparametricCurve", "GenSurf_Intersection",
         "GenSurf_Projection", "GenSurf_TwoViewCurve", "GenSurf_Extremum",
         "GenSurf_NearestPiece"]),
    "GenSurf_Group_BasicSurfaces": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_BasicSurfaces", "Basic surfaces"),
        QT_TRANSLATE_NOOP("GenSurf_Group_BasicSurfaces",
                          "Extrude GS, Revolve GS, Sphere GS and Offset "
                          "Surface"),
        ["GenSurf_Extrude", "GenSurf_Revolve", "GenSurf_Sphere",
         "GenSurf_Offset"]),
    "GenSurf_Group_SurfacesFromCurves": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_SurfacesFromCurves",
                          "Surfaces from curves"),
        QT_TRANSLATE_NOOP("GenSurf_Group_SurfacesFromCurves",
                          "Sweeps, Loft GS, Network, Fill, Blend and "
                          "Developable Surface"),
        ["GenSurf_SweepCurve", "GenSurf_SweepRuled", "GenSurf_SweepArc",
         "GenSurf_SweepConic", "GenSurf_Loft", "GenSurf_Network",
         "GenSurf_Fill", "GenSurf_Blend", "GenSurf_Developable"]),
    "GenSurf_Group_CutCombine": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_CutCombine", "Cut & combine"),
        QT_TRANSLATE_NOOP("GenSurf_Group_CutCombine",
                          "Cut GS, Trim GS, Untrim, Join GS and Make "
                          "Solid"),
        ["GenSurf_Split", "GenSurf_Trim", "GenSurf_Untrim", "GenSurf_Join",
         "GenSurf_MakeSolid"]),
    "GenSurf_Group_EdgesFillets": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_EdgesFillets", "Edges & fillets"),
        QT_TRANSLATE_NOOP("GenSurf_Group_EdgesFillets",
                          "Surface Fillet, Edge Fillet and Chamfer GS"),
        ["GenSurf_SurfaceFillet", "GenSurf_EdgeFillet",
         "GenSurf_Chamfer"]),
    "GenSurf_Group_Transform": _CommandGroup(
        QT_TRANSLATE_NOOP("GenSurf_Group_Transform", "Transform"),
        QT_TRANSLATE_NOOP("GenSurf_Group_Transform",
                          "Translate, Rotate GS, Scale GS, Symmetry and "
                          "Reposition"),
        ["GenSurf_Translate", "GenSurf_Rotate", "GenSurf_Scale",
         "GenSurf_Symmetry", "GenSurf_Reposition"]),
}

#: Every toolbar title starts with this. FreeCAD identifies toolbars by
#: title: a workbench toolbar named like one of FreeCAD's own ("Edit" is
#: the Undo / Redo toolbar) is merged into it and hidden with it, and
#: shown / hidden state is shared with any other workbench's toolbar of
#: the same name. The layout: fly-out groups + single buttons, by task.
TOOLBARS = (
    (QT_TRANSLATE_NOOP("Workbench", "GenSurf Sets"), [
        "GenSurf_ConstructionSet", "GenSurf_SetActive"]),
    (QT_TRANSLATE_NOOP("Workbench", "GenSurf Curves"), [
        "GenSurf_Sketch", "GenSurf_Point", "GenSurf_Line", "GenSurf_Plane",
        "GenSurf_Group_CurveShapes", "GenSurf_Group_CurveFilletBridge",
        "GenSurf_Group_OffsetCurves", "GenSurf_Group_DeriveCurves"]),
    (QT_TRANSLATE_NOOP("Workbench", "GenSurf Surfaces"), [
        "GenSurf_Group_BasicSurfaces",
        "GenSurf_Group_SurfacesFromCurves"]),
    (QT_TRANSLATE_NOOP("Workbench", "GenSurf Edit"), [
        "GenSurf_Group_CutCombine", "GenSurf_Group_EdgesFillets",
        "GenSurf_Extend", "GenSurf_MeetEdge", "GenSurf_Group_Transform",
        "GenSurf_Heal"]),
    (QT_TRANSLATE_NOOP("Workbench", "GenSurf Inspect"), [
        "GenSurf_Zebra", "GenSurf_CurvatureComb"]),
)


def _expand(items):
    out = []
    for name in items:
        group = _GROUPS.get(name)
        out.extend(group.GetCommands() if group else [name])
    return out


#: submenu titles under the GenSurf menu, one per toolbar
_MENU_TITLES = (
    QT_TRANSLATE_NOOP("Workbench", "Sets"),
    QT_TRANSLATE_NOOP("Workbench", "Curves"),
    QT_TRANSLATE_NOOP("Workbench", "Surfaces"),
    QT_TRANSLATE_NOOP("Workbench", "Edit"),
    QT_TRANSLATE_NOOP("Workbench", "Inspect"),
)

#: menu layout: one submenu per toolbar, groups expanded
MENUS = tuple((title, _expand(items))
              for title, (_toolbar, items) in zip(_MENU_TITLES, TOOLBARS))


def register_all():
    for name, cmd in _COMMANDS.items():
        Gui.addCommand(name, cmd)
    for name, grp in _GROUPS.items():
        Gui.addCommand(name, grp)
    return list(_COMMANDS) + list(_GROUPS)
