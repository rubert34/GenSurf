"""Sub-shapes that are the same one, found quickly."""


class Known:
    """A set of sub-shapes, compared by identity (orientation ignored)."""

    def __init__(self, shapes=()):
        self._table = {}
        for shape in shapes:
            self.add(shape)

    def add(self, shape):
        self._table.setdefault(shape.hashCode(), []).append(shape)

    def __iter__(self):
        return (shape for same in self._table.values() for shape in same)

    def __len__(self):
        return sum(len(same) for same in self._table.values())

    def __contains__(self, shape):
        return any(shape.isSame(s)
                   for s in self._table.get(shape.hashCode(), ()))


def once(shapes):
    """Without those that are there already, in their order."""
    known, out = Known(), []
    for shape in shapes:
        if shape not in known:
            known.add(shape)
            out.append(shape)
    return out
