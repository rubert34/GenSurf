"""Where picked geometry is, seen from the feature that uses it.

An object keeps its shape in the space of the container it is in (a Part,
a Body…). A feature in another container, or in none, has to see it where
the container shows it. Everything a feature picks is therefore read
here:

* ``shape_of(source, "Edge1")``, the pick itself;
* ``whole_of(source)``, the whole shape the pick belongs to (sub-elements of
  the two can be compared with isSame within one build);
* ``place_of(source)``, for datums, which are a Placement and no shape.

A pick inside a linked container is a path from the link down
(``link, "Part.Box.Edge1"``): the same object shows in several places, and
the path says which one is meant.

These functions look from the feature named by ``reading(obj)``, which
``GSFeature.execute`` sets; outside of it they return what the source
itself says.

Files saved before this existed: features in them carry no
``GenSurfPlaces``, get 1 and keep the shape they had, with a warning if a
container has moved (``overlooked``); ``upgrade_algorithm`` moves them on.
"""

from contextlib import contextmanager

import FreeCAD as App
import Part

PLACES_PROPERTY = "GenSurfPlaces"
#: 1: containers are not looked at; 2: they are followed
PLACES = 2

_readers = []  # [(feature being built, {(source, path): moved shape})]


@contextmanager
def reading(obj):
    """Look from this feature, until the block ends."""
    _readers.append((obj, {}))
    try:
        yield
    finally:
        _readers.pop()


# -- containers ---------------------------------------------------------------


def containers(obj):
    """The containers with a placement that hold obj, innermost first."""
    out, seen = [], {obj.Name}
    while obj is not None:
        parent = obj.getParentGeoFeatureGroup() or obj.getParentGroup()
        if parent is None or parent.Name in seen:
            break
        seen.add(parent.Name)
        if hasattr(parent, "Placement"):
            out.append(parent)
        obj = parent
    return out


def _product(held_by):
    place = App.Placement()
    for container in held_by:
        place = container.Placement.multiply(place)
    return place


def frame(obj):
    """From the space obj keeps its shape in to the document's."""
    return _product(containers(obj))


def between(source, reader):
    """From the space of source to that of reader, None where they are
    the same."""
    down, up = containers(source), containers(reader)
    while down and up and down[-1].Name == up[-1].Name:
        down.pop()
        up.pop()
    if not down and not up:
        return None
    place = _product(up).inverse().multiply(_product(down))
    return None if place.isIdentity() else place


# -- picks --------------------------------------------------------------------


def split_path(sub):
    """("Part.Box.", "Edge1") of a pick "Part.Box.Edge1"."""
    head = sub.split(";")[0] if ";" in sub else sub
    return head[:head.rfind(".") + 1], sub[sub.rfind(".") + 1:]


def _move_to_reader(source):
    if not _readers:
        return None
    reader = _readers[-1][0]
    if getattr(reader, PLACES_PROPERTY, 1) < 2:
        return None
    return between(source, reader)


def whole_of(source, sub=""):
    """The whole shape that the pick ``sub`` of source belongs to."""
    path, _element = split_path(sub)
    known = _readers[-1][1] if _readers else {}
    key = source.Name, path
    if key not in known:  # once per build: isSame compares positions too
        move = _move_to_reader(source)
        if move is None and not path:
            known[key] = source.Shape
        else:
            shape = Part.getShape(source, path)  # source.Shape is read-only
            if move is not None and not shape.isNull():
                shape.Placement = move.multiply(shape.Placement)
            known[key] = shape
    return known[key]


def shape_of(source, sub=""):
    """The picked sub-element, or the whole shape."""
    element = split_path(sub)[1]
    shape = whole_of(source, sub)
    return shape.getElement(element) if element else shape


def place_of(source):
    """The Placement of a datum."""
    move = _move_to_reader(source)
    return source.Placement if move is None else \
        move.multiply(source.Placement)


# -- what a feature depends on ------------------------------------------------


def sources(obj):
    """The objects that the link properties of a feature point at."""
    found = {}
    for spec in getattr(obj.Proxy, "PROPERTIES", ()):
        if not spec[0].startswith("App::PropertyLink"):
            continue
        value = getattr(obj, spec[1], None)
        for entry in value if isinstance(value, list) else [value]:
            source = entry[0] if isinstance(entry, tuple) else entry
            if source is not None:
                found[source.Name] = source
    return [found[name] for name in sorted(found)]


def arrangement(obj):
    """Where the sources of a feature are, to compare with later."""
    out = []
    for source in sources(obj):
        place = between(source, obj)
        out.append((source.Name, None if place is None else tuple(
            round(x, 9) for x in place.toMatrix().A)))
    return out


def overlooked(obj):
    """Labels of the moved containers that a feature of an old file does
    not take into account."""
    if getattr(obj, PLACES_PROPERTY, 1) >= 2:
        return []
    labels = []
    for source in sources(obj):
        if between(source, obj) is not None:
            labels += [c.Label for c in containers(source) + containers(obj)
                       if not c.Placement.isIdentity()]
    return sorted(set(labels))
