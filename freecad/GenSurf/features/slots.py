"""Which of the things selected before a tool is started goes into which of
its inputs.

Every input takes the first one left that fits it, whatever the order of the
selection; an input for several takes all that fit. Something selected as a
whole fits by what it is made of. Where nothing fits an input that is needed,
a whole object goes there, and the tool says what is wrong with it.
"""

from .base import is_datum_plane
from .picks import datum, shape_of, split_path

_SURFACES, _CURVES = {"Face", "Shell"}, {"Edge", "Wire"}
_DATUMS = {"Line": _CURVES, "Plane": _SURFACES, "Point": {"Vertex"}}


def _kinds(source, sub):
    """What a pick can stand for."""
    kind = datum(source)
    if kind in _DATUMS:
        return _DATUMS[kind]
    if is_datum_plane((source, [])):
        return _SURFACES
    if getattr(source, "Shape", None) is None:
        return set()
    shape = shape_of(source, sub)
    if shape.isNull():
        return set()
    if split_path(sub)[1]:
        return {shape.ShapeType}
    return _SURFACES if shape.Faces else _CURVES if shape.Edges \
        else {"Vertex"} if shape.Vertexes else set()


def share_out(slots, picks):
    """{input: its picks}. slots: (name, kinds that it takes or None,
    optional, several); picks: (object, sub-element name)."""
    left, out = list(picks), {}
    for name, expect, optional, several in slots:
        fit = [pick for pick in left
               if not expect or not _kinds(*pick).isdisjoint(expect)]
        if not fit and not optional:
            fit = [pick for pick in left if not split_path(pick[1])[1]]
        if fit:
            out[name] = fit if several else fit[:1]
            left = [pick for pick in left if pick not in out[name]]
    return out
