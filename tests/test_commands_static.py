"""Static checks of the GUI command layout (no GUI needed).

ui/commands.py imports FreeCADGui, so it is read as source here:
every operator has exactly one command, every command has its icon and
appears once in the toolbars, and the toolbars are the task groups.
"""

import ast
import os

from freecad.GenSurf.features import FEATURES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICONS = os.path.join(ROOT, "freecad", "GenSurf", "resources", "icons")


def _constants():
    """{name: value, as source} of what commands.py defines."""
    path = os.path.join(ROOT, "freecad", "GenSurf", "ui", "commands.py")
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and \
                isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = node.value
    return values


class _Unmarked(ast.NodeTransformer):
    """The texts without their translation mark, each checked to be marked
    for the context in which FreeCAD looks it up."""

    def __init__(self, context):
        self.context = context

    def visit_Call(self, node):
        assert node.func.id == "QT_TRANSLATE_NOOP"
        context, text = (ast.literal_eval(a) for a in node.args)
        assert context == self.context, text
        return ast.Constant(text)

    def visit_Tuple(self, node):
        name = node.elts[0] if node.elts else None
        if isinstance(name, ast.Constant) and \
                str(name.value).startswith("GenSurf_"):
            assert all(isinstance(e, ast.Call) for e in node.elts[2:])
            return _Unmarked(name.value).generic_visit(node)
        return self.generic_visit(node)


def _layout():
    values = _constants()
    features = ast.literal_eval(
        _Unmarked("").visit(values["_FEATURES"]))
    for title in values["TOOLBARS"].elts + values["_MENU_TITLES"].elts:
        title = title.elts[0] if isinstance(title, ast.Tuple) else title
        assert isinstance(title, ast.Call), ast.unparse(title)
    toolbars = ast.literal_eval(
        _Unmarked("Workbench").visit(values["TOOLBARS"]))
    titles = ast.literal_eval(
        _Unmarked("Workbench").visit(values["_MENU_TITLES"]))
    assert tuple(f"GenSurf {t}" for t in titles) == tuple(
        t for t, _items in toolbars)
    groups = {}
    for key, call in zip(values["_GROUPS"].keys, values["_GROUPS"].values):
        name = ast.literal_eval(key)
        for text in call.args[:2]:
            assert isinstance(text, ast.Call), ast.unparse(text)
            _Unmarked(name).visit(text)
        groups[name] = ast.literal_eval(call.args[2])
    return features, toolbars, groups


def test_every_operator_has_one_command_with_an_icon():
    features, _toolbars, _groups = _layout()
    companions = ast.literal_eval(_constants()["_COMPANIONS"])
    type_ids = [type_id for _n, type_id, _t, _tip in features]
    type_ids += [type_id for _n, type_id in companions]
    assert sorted(type_ids) == sorted(FEATURES), \
        set(type_ids) ^ set(FEATURES)
    for name, *_rest in features + companions:
        assert os.path.isfile(os.path.join(ICONS, f"{name}.svg")), name
    for name in ("GenSurf_ConstructionSet", "GenSurf_SetActive",
                 "GenSurf_Zebra", "GenSurf_Workbench"):
        assert os.path.isfile(os.path.join(ICONS, f"{name}.svg")), name


def test_toolbars_are_task_groups_and_place_each_command_once():
    features, toolbars, groups = _layout()
    assert [title for title, _items in toolbars] == [
        "GenSurf Sets", "GenSurf Curves", "GenSurf Surfaces",
        "GenSurf Edit", "GenSurf Inspect"]
    placed = []
    for _title, items in toolbars:
        for item in items:
            placed.extend(groups.get(item, [item]))
    expected = [name for name, *_r in features] + [
        "GenSurf_ConstructionSet", "GenSurf_SetActive", "GenSurf_Zebra",
        "GenSurf_Sketch"]
    assert sorted(placed) == sorted(expected)
    assert all(len(cmds) >= 2 for cmds in groups.values())


#: GenSurf tools that share their name with a FreeCAD 26.3 tool (any
#: workbench); tools/gui_smoke.py compares with the running FreeCAD
SHARED_NAMES = {
    "Point", "Line", "Plane", "Circle", "Helix", "Intersection", "Extrude",
    "Revolve", "Sphere", "Loft", "Cut", "Trim", "Join", "Chamfer",
    "Rotate", "Scale", "Heal", "Polyline", "Spiral"}


def test_names_shared_with_freecad_carry_the_gs_suffix():
    features, _toolbars, _groups = _layout()
    names = [text for _n, _type_id, text, _tip in features]
    assert {n[:-3] for n in names if n.endswith(" GS")} == SHARED_NAMES
    assert not SHARED_NAMES & set(names)


#: the toolbars every FreeCAD workbench starts from
FREECAD_TOOLBARS = {"File", "Edit", "Clipboard", "Workbench", "Macro",
                    "View", "Individual Views", "Structure", "Help"}


def test_toolbar_titles_cannot_merge_with_freecad_toolbars():
    """FreeCAD adds a workbench toolbar's commands to its own toolbar of
    the same title (GenSurf's "Edit" vanished with a hidden Undo / Redo
    toolbar), so every title carries the GenSurf prefix."""
    _features, toolbars, _groups = _layout()
    titles = [title for title, _items in toolbars]
    assert all(t.startswith("GenSurf ") for t in titles), titles
    assert not FREECAD_TOOLBARS & set(titles)
    assert len(set(titles)) == len(titles)


def test_no_unused_icons():
    features, _toolbars, _groups = _layout()
    companions = ast.literal_eval(_constants()["_COMPANIONS"])
    used = {f"{name}.svg" for name, *_r in features + companions} | {
        "GenSurf_ConstructionSet.svg", "GenSurf_SetActive.svg",
        "GenSurf_Zebra.svg", "GenSurf_Workbench.svg",
        # of ui/in_sketch.py
        "GenSurf_SketchBridge.svg", "GenSurf_SketchBridgeTangent.svg"}
    assert set(os.listdir(ICONS)) - used == set()
