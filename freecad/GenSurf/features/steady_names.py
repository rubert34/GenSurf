"""Names for the faces, edges and corners of a result.

FreeCAD gives the elements of a shape names that outlive their numbers:
after a change upstream it finds the "Edge5" that was picked under its new
number, or marks the pick as lost. Three kinds of elements have no name
that is good for this:

* those of a shape that is built from bare curves and surfaces: no name;
* those of such a shape after another operation: "Edge5" is their name, and
  after a change that is another edge, without a word;
* those of a shape where several share a name: FreeCAD tells them apart by a
  random number, a new one at every recompute, so that picks get lost for no
  reason. It happens where faces that share an edge are put in a compound,
  and there the names have also moved on to other edges: none is right.

They are named here after their number, how many there are, and what the
input consists of. While those stay the same the number means the same
element, whatever the sizes are. When one of them changes the pick is lost,
and the feature that uses it says so; when the change is taken back, the
pick is found again.
"""

import hashlib
import re

from . import deleted, picks

_KINDS = (("Face", "Faces"), ("Edge", "Edges"), ("Vertex", "Vertexes"))
#: an element's number in a shape that belongs to no object
_NUMBER = re.compile(
    r"(?:^|[(,|;])(?:Face|Edge|Vertex)\d+(?:;:[A-GI-Z]\w*)*;:H[,:]")
_RANDOM = re.compile(r";D[0-9a-f]+;:H")
#: a part of a name that is kept in the document's table
_KEPT = re.compile(r"#([0-9a-f]+)")
#: what is not the same in a copy of the chain, or after a recompute: the
#: object that a name went through, and random numbers
_PASSING = re.compile(r";(?::H[^;,]*|D[0-9a-f]+)")


def steady(obj, shape):
    """The result of obj, with a lasting name for every element."""
    names = _lasting(shape) if shape.ElementMapSize else {}
    named = set(names.values())
    counts = [len(getattr(shape, many)) for _one, many in _KINDS]
    made_of = "-".join(map(str, counts)) + _inputs(obj)
    new = {f"GS{one[0]}{k}of{made_of}": f"{one}{k}"
           for (one, _many), count in zip(_KINDS, counts)
           for k in range(1, count + 1) if f"{one}{k}" not in named}
    if new:
        shape.ElementMap = {**names, **new}
    return shape


def without(shape, helpers):
    """{name: element} that no longer says through which objects, made for
    the moment and with a new number each time, the shape came to be. Those
    whose name is then not good for anything are left out."""
    passed = re.compile(r";:H-?(?:" + "|".join(
        f"{helper.ID:x}" for helper in helpers) + r")(?=[,:;]|$)")
    names = shape.ElementMap
    found = {}
    for name, full in _in_full(shape, names).items():
        full = passed.sub(";:H", full)
        if not _NUMBER.search(full) and not _RANDOM.search(full):
            found.setdefault(full, []).append(names[name])
    return {f"GS{elements[0][0]}{_short(full)[:16]}": elements[0]
            for full, elements in found.items() if len(elements) == 1}


def renew(obj):
    """Give the result of an older version lasting names before the next one
    takes its place, so that what was picked on it is carried over."""
    last = obj.Shape
    if not last.isNull() and last.ElementMapSize and \
            len(_lasting(last)) < last.ElementMapSize:
        obj.Shape = steady(obj, last.copy())


def _lasting(shape):
    """{name: element} of those with a name that lasts."""
    names = shape.ElementMap
    full = _in_full(shape, names)
    if any(_RANDOM.search(text) for text in full.values()):
        return {}
    return {name: element for name, element in names.items()
            if not _NUMBER.search(full[name])}


def _in_full(shape, names):
    """{name: the name with what the document's table holds of it}"""
    table, known = shape.Hasher, {}

    def read(match):
        number = match[1]
        if number not in known:
            known[number] = match[0]    # should it lead back to itself
            kept = table.getID(int(number, 16))
            # the table drops what no shape of the document uses any more
            if kept is not None:
                known[number] = f"({_KEPT.sub(read, kept.Data)})"
        return known[number]

    if table is None:
        return {name: name for name in names}
    return {name: _KEPT.sub(read, name) for name in names}


def _inputs(obj):
    """What the inputs with several pieces consist of. One piece cannot
    change places with another: such inputs may be exchanged, and more of
    them added."""
    found = set()
    for spec in obj.Proxy.PROPERTIES:
        if not spec[0].startswith("App::PropertyLink"):
            continue
        for source, sub in deleted.rows(getattr(obj, spec[1], None)):
            if source is None or picks.split_path(sub)[1] or not hasattr(
                    source, "Shape"):
                continue
            pieces = _pieces(picks.whole_of(source, sub))
            if len(pieces) > 1:
                found.add(",".join(pieces))
    if not found:
        return ""
    text = "|".join(sorted(found))
    return "-" + _short(text)[:10]


def _short(text):
    """A long text as a short one that is the same each time."""
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


def _pieces(shape):
    """The names of its faces, or of its edges in their order if it has
    none. The order of faces can change from one recompute to the next."""
    if shape.isNull() or not shape.ElementMapSize:
        return []
    kind = "Face" if shape.Faces else "Edge"
    names = {element: name for name, element in shape.ElementMap.items()
             if element.startswith(kind)}
    full = _in_full(shape, names.values())
    pieces = [_PASSING.sub("", full[names[element]]) for element in
              sorted(names, key=lambda e: int(e[4:]))]
    return sorted(pieces) if kind == "Face" else pieces
