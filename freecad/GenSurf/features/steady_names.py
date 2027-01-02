"""Names of edges and faces that stay the same from recompute to recompute.

FreeCAD remembers a pick by the name of the element in the result it was
picked on. Where several elements of a result would have the same name (the
halves of a mirrored surface, a border that two sewn faces share), FreeCAD
marks all but one with a random number. The next recompute draws other
numbers, and the pick is lost although the edge is still there. Here such
numbers give way to a count: how many there are, and which of them it is.
When there are more or fewer than before, all their names change. The tool
then asks for the pick again, rather than taking another edge for it.
"""

import re
from collections import Counter

# ";D4ce;": a count starts with 0, which a random number never does
_RANDOM = re.compile(r";D[1-9a-f][0-9a-f]*(?=;:H)")
_COUNTED = re.compile(r";D0[0-9a-f]+(?=;:H)")
# ";:H956:6,E": made by object 956, from the 6 signs before
_LENGTH = re.compile(r";:H[0-9a-f]*:([0-9a-f]+)(?=[,:;]|$)")
# what a name ends in once its shape has been given to an object
_STORED = re.compile(r";:H(:[0-9a-f]+)?,[A-Z]$")
_ELEMENT = re.compile(r"([A-Za-z]+)(\d+)$")


def steady(shape, before=None):
    """Give what has a random name a steady one. before: the last result;
    names that it had for the same elements are kept, so that picks made on
    it hold."""
    names = shape.ElementMap
    loose = sorted((name for name in names if _RANDOM.search(name)),
                   key=lambda name: _place(names[name]))
    if not loose:
        return shape
    last, often = _names_of(before)
    many = Counter(_plain(name) for name in loose)
    used, count, renamed = set(names), Counter(), {}
    for name in loose:
        element, plain = names[name], _plain(name)
        count[plain] += 1
        new = last.get((element, plain))
        if new is None or new in used or often[plain] != many[plain]:
            new = _numbered(name, many[plain], count[plain])
        used.add(new)
        renamed[name] = new
        shape.ElementMapSize        # without a look at it, the next name fails
        shape.setElementName(element, new, overwrite=True)
    left = shape.ElementMap
    if any(name in left for name in renamed):
        # FreeCAD does not take every name singly. It does take all at once,
        # but then writes the other names a little differently, too.
        shape.ElementMap = {renamed.get(name, name): element
                            for name, element in left.items()}
    return shape


def _place(element):
    kind, number = _ELEMENT.match(element).groups()
    return kind, int(number)


def _names_of(shape):
    """{(element, its name without numbers): its name} of those that have a
    number, and how many share each name."""
    found, often = {}, Counter()
    if shape is not None and not shape.isNull():
        for name, element in shape.ElementMap.items():
            if not (_RANDOM.search(name) or _COUNTED.search(name)):
                continue
            for form in {name, _STORED.sub("", name)}:
                plain = _plain(form)
                found[element, plain] = form
                often[plain] += 1
    return found, often


def _plain(name):
    """The name without its numbers, and without the lengths that depend on
    how many digits they have."""
    return _LENGTH.sub(";:H", _COUNTED.sub(";D", _RANDOM.sub(";D", name)))


def _numbered(name, many, which):
    """The name with the count for each random number in it."""
    new = f";D0{many:x}0{which:x}"
    for found in reversed(list(_RANDOM.finditer(name))):
        first, end = found.span()
        name = name[:first] + new + _corrected(
            name[end:], end - first, len(new))
    return name


def _corrected(rest, was, now):
    """What follows a number, with the lengths that take it in corrected."""
    out, at = [], 0
    for found in _LENGTH.finditer(rest):
        length = int(found.group(1), 16)
        first, end = found.span(1)
        if length >= found.start() + was:
            out += [rest[at:first], f"{length - was + now:x}"]
            at = end
    return "".join(out) + rest[at:]
