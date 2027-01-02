"""Network — a surface through a grid of crossing curves.

The curves are picked in any order. The tool finds where they cross, sorts
them into two directions, Along and Across, and makes one surface that goes
exactly through all of them (network_engine). Both directions count the
same; the name Along goes to the one that was picked first. A point can be
the first or last curve of a direction, for a surface with three sides, and
the curves of one direction can be closed, for a tube.

On each border the surface can go on from a support, tangent or with its
curvature. The surface goes through the curves before anything else: where
a curve does not leave its border in the direction of the support, the
support is met everywhere but there, and a warning says so.

Small networks are built enlarged, so that they are as precise for their
size as large ones.
"""

from collections import namedtuple

import Part

from ..words import Words
from .base import (CONTINUITY, GenSurfError, GSFeature, curve_wires,
                   make_feature, resolve_linksub)
from .loft_sections import Section
from .network_curves import ACROSS, ALONG, SLOT, Crossings, Grid, Strand
from .network_engine import HALFWAY, MEETING, SMALL_GAP, Border, Network
from .picks import shape_of
from .registry import register

_SIZE = 100.0    # mm: smaller networks are built at this size

#: (direction, which end of it, name of its properties)
BORDERS = tuple((kind, end, f"{'Last' if end else 'First'}{kind}")
                for kind in (ALONG, ACROSS) for end in (0, 1))


#: what the panel draws: names and misses as (point, text)
Marks = namedtuple("Marks", "names crossings misses unused")


def _said(name):
    """FirstAlong -> First along"""
    return name.replace(ALONG, " along").replace(ACROSS, " across")


class NetworkSurface(GSFeature):
    TYPE_ID = "GenSurf::Network"
    CUSTOM_PANEL = "network"
    REQUIRED_LINKS = (SLOT,)
    INPUT_SLOTS = (
        (SLOT, "Curves: both directions, in any order",
         ("Edge", "Wire", "Vertex"), False, True),
    ) + tuple((f"{name}Support", Words("{}: support (optional)", _said(name)),
               ("Face",), True) for _kind, _end, name in BORDERS)
    ENUMS = {"WhereMissed": MEETING}
    ENUMS.update({f"{name}Continuity": CONTINUITY
                  for _kind, _end, name in BORDERS})
    LABELS = {"LargestGap": "Accept gaps up to",
              "WhereMissed": "Where curves miss"}
    LABELS.update({f"{name}Continuity": _said(name)
                   for _kind, _end, name in BORDERS})
    SEGMENTED = ("WhereMissed",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", SLOT, "Network",
         "The curves of both directions, in any order. Each has to cross "
         "all those of the other direction. A point counts as a curve where "
         "the surface ends in a point", None),
    ) + tuple(
        ("App::PropertyLinkSub", f"{name}Support", "Borders",
         Words("Surface to go on from along the curve {}", _said(name)), None)
        for _kind, _end, name in BORDERS
    ) + tuple(
        ("App::PropertyEnumeration", f"{name}Continuity", "Borders",
         Words(
             "How the surface meets the support of the curve {}",
             _said(name)),
         None) for _kind, _end, name in BORDERS
    ) + (
        ("App::PropertyLength", "LargestGap", "Network",
         "Curves that miss each other by more than this are refused", 0.02),
        ("App::PropertyEnumeration", "WhereMissed", "Network",
         "Where two curves miss each other: run half-way between them, or "
         "stay on those of one direction", None),
    )

    #: what the last build found out, for the panel
    finding = ""
    #: its Crossings, and its Grid if the curves made one
    found = grid = None

    def unused(self, obj):
        names = {f"{name}Continuity" for _kind, _end, name in BORDERS
                 if not getattr(obj, f"{name}Support")}
        if self.grid is None:
            return names | {"WhereMissed"}
        if self.grid.gaps.max() <= SMALL_GAP * self.found.scale:
            names.add("WhereMissed")
        for _kind, _end, name in BORDERS:
            if name in self._no_border():
                names |= {f"{name}Support", f"{name}Continuity"}
        return names

    def _no_border(self):
        """A surface that goes round has no border across that way."""
        return {name for kind, _end, name in BORDERS
                if self.grid.round == (1 if kind == ALONG else 0)}

    def filled(self, obj, prop):
        """A support is there to be met."""
        name = prop.removesuffix("Support")
        if name != prop and getattr(obj, f"{name}Continuity") == \
                CONTINUITY[0]:
            setattr(obj, f"{name}Continuity", CONTINUITY[1])

    def _picked(self, obj):
        """[(label, shape)]: a wire or a vertex each"""
        out, seen = [], set()
        for linked, subs in obj.Curves:
            for sub in subs or ("",):
                if (linked, sub) in seen:
                    continue
                seen.add((linked, sub))
                shape = resolve_linksub((linked, [sub] if sub else []))
                label = ".".join(filter(None, (
                    linked.Label, sub.rsplit(".", 1)[-1])))
                if not shape.Edges and len(shape.Vertexes) == 1:
                    out.append((label, shape.Vertexes[0]))
                    continue
                wires = curve_wires(shape)
                out += [(label if len(wires) == 1 else f"{label} {n + 1}",
                         wire) for n, wire in enumerate(wires)]
        return out

    def _strands(self, picked):
        """([Strand], how many times larger than they are)"""
        size = Part.makeCompound([s for _l, s in picked]).BoundBox \
            .DiagonalLength
        scale = _SIZE / size if 0 < size < _SIZE else 1.0
        out = []
        for label, shape in picked:
            shape = _enlarged(shape, scale)
            out.append(Strand(label, point=shape.Point)
                       if shape.ShapeType == "Vertex" else
                       Strand(label, Section.from_wire(shape)))
        return out, scale

    def _borders(self, obj, scale):
        out = []
        for kind, end, name in BORDERS:
            link = getattr(obj, f"{name}Support")
            order = CONTINUITY.index(getattr(obj, f"{name}Continuity"))
            if not link or not order or name in self._no_border():
                continue
            face = shape_of(link[0], link[1][0] if link[1] else "")
            if len(face.Faces) != 1:
                raise GenSurfError(
                    "network-support", Words(
                        "the support of {} has to be one face",
                        _said(name)), [f"{name}Support"])
            out.append(Border(kind, end, _enlarged(face.Faces[0], scale),
                              order, f"{name}Support"))
        return out

    def build(self, obj):
        self.finding, self.found, self.grid = "", None, None
        picked = self._picked(obj)
        if sum(s.ShapeType != "Vertex" for _l, s in picked) < 3:
            raise GenSurfError(
                "network-few-curves", "pick at least two curves each way "
                "that cross each other", [SLOT])
        strands, scale = self._strands(picked)
        self.found = Crossings(strands, obj.LargestGap.Value * scale, scale)
        self.grid = Grid(self.found)
        network = Network(self.grid, self._borders(obj, scale),
                          obj.WhereMissed or HALFWAY)
        for issue in network.issues:
            self.report(obj, issue)
        self.finding = network.measured()
        return network.shape()


    def marks(self):
        """What the last build found, for the 3D view."""
        found, grid = self.found, self.grid
        out = Marks([], [], [], [])
        if found is None:
            return out

        def place(point):
            return tuple((point / found.scale).tolist())
        for miss in found.misses:
            out.misses.append((place((miss.a + miss.b) / 2),
                               found.text(miss.gap)))
        for strand in found.strands:
            if strand.name != strand.label:
                out.names.append((place(strand.middle()), strand.name))
        if grid is not None:
            for family in (grid.along, grid.across):
                out.unused.extend([place(p) for p in row]
                                  for row in family.unused)
            out.crossings.extend(place(p) for row in grid.along.spots
                                 for p in row)
        return out


def _enlarged(shape, scale):
    if scale != 1.0:
        shape = shape.copy()
        shape.scale(scale)
    return shape


def make_network(doc, name="Network"):
    return make_feature(doc, NetworkSurface, name)


register(NetworkSurface, make_network)
