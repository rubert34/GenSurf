"""What the user picked, as a link that keeps its place.

FreeCAD names a pick from the outermost container down
("Assembly", "Part.Box.Face1"). GenSurf stores the object itself
("Box", "Face1") and finds its containers by itself (features.picks),
except below a link: the linked object shows in several places, so the
pick then starts at the link ("Link", "Box.Face1").
"""

import FreeCAD as App
import FreeCADGui as Gui

from freecad.GenSurf.features.picks import frame, shape_of, split_path

_NO_RESOLVE = 0  # the whole path, not only the object at its end


def resolve(root, sub):
    """(object, sub-element name) to store for a pick."""
    path, element = split_path(sub or "")
    chain = root.getSubObjectList(path + element) if path else [root]
    steps = [s for s in path.split(".") if s]
    for k, obj in enumerate(chain[:-1]):
        if obj.hasExtension("App::LinkBaseExtension", True) \
                and len(chain) == len(steps) + 1:
            return obj, ".".join(steps[k:] + [element])
    return chain[-1], element


def from_observer(doc_name, obj_name, sub):
    """The same for what a selection observer is told."""
    root = App.getDocument(doc_name).getObject(obj_name)
    return (None, "") if root is None else resolve(root, sub)


def on_one_object(obj, prop):
    """Is a property for picks on a single object? A slot for several
    picks can be one: the edges of one surface, for example."""
    return obj.getTypeIdOfProperty(prop) == "App::PropertyLinkSub"


def selected():
    """The current selection: [(object, sub-element name)]."""
    out = []
    for item in Gui.Selection.getSelectionEx("", _NO_RESOLVE):
        for sub in item.SubElementNames or ("",):
            out.append(resolve(item.Object, sub))
    return out


def clicks():
    """Where the current selection was clicked: [(object, sub-element name,
    place)]. What was chosen in the tree has no place, and is not here."""
    out = []
    for item in Gui.Selection.getSelectionEx("", _NO_RESOLVE):
        places = item.PickedPoints
        if len(places) == len(item.SubElementNames):
            out += [(*resolve(item.Object, sub), place) for sub, place in zip(
                item.SubElementNames, places)]
    return out


def watch(observer):
    """Tell observer.addSelection about picks, with their whole path."""
    Gui.Selection.addObserver(observer, _NO_RESOLVE)


def kind_of(picked, sub):
    """ShapeType of a pick, "" where the object has no shape."""
    if getattr(picked, "Shape", None) is None:
        return ""
    return shape_of(picked, sub).ShapeType


def place_of(obj):
    """Where an object stands in the 3D view, its containers included."""
    return frame(obj).multiply(obj.Placement)


def label_of(picked, sub):
    """How a panel names a pick."""
    return f"{picked.Label}.{sub}" if sub else picked.Label
