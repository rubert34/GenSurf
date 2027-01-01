"""The separate pieces of a shape."""

import numpy as np

import Part

from .base import KERNEL_ERRORS
from .skin import array

_TOUCH = 1e-5   # mm: closer ends are the same place


def _items(shape):
    """What a shape is made of, compounds opened."""
    if shape.ShapeType in ("Compound", "CompSolid"):
        return [item for child in shape.SubShapes for item in _items(child)]
    return [shape]


def _links(item):
    """Places where something else may be connected: for a surface the
    middles of its edges, for a curve its ends."""
    if item.Faces:
        return [e.valueAt((e.FirstParameter + e.LastParameter) / 2)
                for e in item.Edges if not e.Degenerated]
    return [v.Point for v in item.Vertexes]


def _put_together(items):
    if len(items) == 1:
        return items[0]
    try:
        if all(i.ShapeType in ("Edge", "Wire") for i in items):
            edges = [e for i in items for e in i.Edges]
            chains = Part.__sortEdges__(edges)
            if len(chains) == len(edges):   # one chain, as its edges
                return Part.Wire(chains)
        if all(i.ShapeType in ("Face", "Shell") for i in items):
            whole = Part.makeCompound([f for i in items for f in i.Faces])
            whole.sewShape(_TOUCH)
            if len(whole.Shells) == 1 and \
                    len(whole.Shells[0].Faces) == len(whole.Faces):
                return whole.Shells[0]
    except KERNEL_ERRORS:
        pass
    return Part.makeCompound(items)


def pieces(shape):
    """The pieces of a shape that do not hang together, in their order."""
    items = _items(shape)
    if len(items) < 2:
        return items
    group = list(range(len(items)))

    def root(i):
        while group[i] != i:
            i = group[i]
        return i
    owner, places = [], []
    for i, item in enumerate(items):
        found = _links(item)
        owner += [i] * len(found)
        places += [array(p) for p in found]
    if places:
        places, owner = np.array(places), np.array(owner)
        order = np.argsort(places[:, 0])
        places, owner = places[order], owner[order]
        for k in range(len(places)):
            # only what follows within reach along x
            stop = np.searchsorted(places[:, 0], places[k, 0] + _TOUCH,
                                   "right")
            near = np.linalg.norm(places[k + 1:stop] - places[k],
                                  axis=1) < _TOUCH
            for other in owner[k + 1:stop][near]:
                a, b = root(owner[k]), root(other)
                group[max(a, b)] = min(a, b)
    found = {}
    for i, item in enumerate(items):
        found.setdefault(root(i), []).append(item)
    return [_put_together(own) for own in found.values()]
