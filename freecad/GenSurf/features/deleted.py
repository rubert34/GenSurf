"""What becomes of a feature when one of its inputs is deleted.

FreeCAD takes a deleted object out of the inputs of a feature and says
nothing. An input that is not required would then fall back to its default
(a move along a line becomes one along Z), and with several picks the
settings of the picks after it would belong to the wrong ones. So the
feature writes down what went, in a hidden property, and its lists are
put in order again. The names stay there until something else is picked,
or the panel is left with OK: that says to go on without.
"""

PROPERTY = "DeletedInputs"
_BETWEEN = "|"


def rows(value):
    """The picks of an input, one by one: [(object, sub-element)]."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        return [(value, "")]
    if isinstance(value, tuple):
        value = [value]
    out = []
    for entry in value:
        picked, subs = entry if isinstance(entry, tuple) else (entry, ())
        out += [(picked, sub) for sub in
                ([subs] if isinstance(subs, str) else subs) or ("",)]
    return out


def leaving(obj, prop):
    """[(number, name)] of the picks of an input that are being deleted
    right now."""
    if prop not in obj.PropertiesList or not obj.getTypeIdOfProperty(
            prop).startswith("App::PropertyLink"):
        return []
    return [(k, picked.Label) for k, (picked, _sub) in
            enumerate(rows(getattr(obj, prop)))
            if getattr(picked, "Removing", False)]


def noted(obj):
    """{input: [names of what was deleted]}"""
    found = {}
    for line in getattr(obj, PROPERTY, None) or ():
        prop, name = line.split(_BETWEEN, 1)
        found.setdefault(prop, []).append(name)
    return found


def note(obj, prop, names):
    setattr(obj, PROPERTY, list(getattr(obj, PROPERTY)) + [
        prop + _BETWEEN + name for name in names])


def forget(obj, prop=None):
    """Something else was picked for an input, or the feature goes on
    without (no input named: without any of them)."""
    before = list(getattr(obj, PROPERTY, None) or ())
    after = [] if prop is None else [
        line for line in before if line.split(_BETWEEN, 1)[0] != prop]
    if after != before:
        setattr(obj, PROPERTY, after)


def drop_row(obj, proxy, prop, row):
    """A pick of an input is gone: put the lists beside it in order."""
    for name in proxy.ROWS.get(prop, ()):
        _without(obj, name, [row])
    for name, first, beside in proxy.NUMBERED.get(prop, ()):
        numbers = list(getattr(obj, name) or ())
        mine = [k for k, number in enumerate(numbers)
                if number == row + first]
        for other in beside:
            _without(obj, other, mine)
        setattr(obj, name, [
            number - (number > row + first)
            for k, number in enumerate(numbers) if k not in mine])


def _without(obj, name, gone):
    values = getattr(obj, name) or []
    if obj.getTypeIdOfProperty(name).startswith("App::PropertyLink"):
        values = rows(values)
    left = [value for k, value in enumerate(values) if k not in gone]
    if len(left) != len(values):
        setattr(obj, name, left)
