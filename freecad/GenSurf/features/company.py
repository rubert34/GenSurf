"""What of an object a fillet or a chamfer is for.

The kernel gives back the solid or the shell that has the edges, and drops
what else the object is made of: other solids, loose faces, curves. So only
the piece with the edges is given to it, and the others are put back.
"""

import Part

from .known import Known


def leaves(shape):
    """The shapes that a compound, or compounds in it, are made of; the
    faces of a shell that hang together as a shell each."""
    if shape.ShapeType == "Compound":
        return [leaf for child in shape.childShapes()
                for leaf in leaves(child)]
    if shape.ShapeType == "Shell" and len(shape.Faces) > 1:
        groups = _hanging(shape.Faces)
        if len(groups) > 1:
            return [Part.Shell(group) for group in groups]
    return [shape]


def _hanging(shapes):
    """Shapes in groups that share edges."""
    groups = []
    for shape in shapes:
        edges, mine = Known(shape.Edges), [shape]
        rest = []
        for known, group in groups:
            if any(edge in known for edge in edges):
                mine = group + mine
                for edge in known:
                    edges.add(edge)
            else:
                rest.append((known, group))
        groups = rest + [(edges, mine)]
    return [group for _known, group in groups]


def divided(shape, edges):
    """(the part of a shape that has these edges, [the other pieces])"""
    every = leaves(shape)
    if len(every) == 1:
        return shape, []
    wanted, mine, others = Known(edges), [], []
    for group in _hanging(every):
        here = any(edge in wanted for leaf in group for edge in leaf.Edges)
        (mine if here else others).extend(group)
    if not others or not mine:
        return shape, []
    return mine[0] if len(mine) == 1 else Part.makeCompound(mine), others


def with_others(shape, others):
    """A new shape of a part, and the pieces beside it."""
    if not others:
        return shape
    return Part.makeCompound(leaves(shape) + others)
