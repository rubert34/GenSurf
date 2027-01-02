"""A surface changed so that one of its edges meets another surface.

The result is a changed copy: the surface that was picked and the target stay
as they are. The edge goes to the target, and with a support the surface
leaves it tangent, or with the same curvature. The change is spread over as
much of the surface as Reach says; what lies beyond, and with it the opposite
edge, does not move. The opposite edge can be given a target of its own.

Only surfaces bounded by their own four lines can be changed so far
(meet_edge_sheet). How it is done: meet_edge_engine.

Small surfaces are looked at enlarged, so that they are as precise for their
size as large ones.
"""

from collections import namedtuple

import FreeCAD as App
import Part

from ..words import Words, joined
from .base import (CONTINUITY, GenSurfError, GSFeature, INFO, WARNING,
                   make_feature, resolve_linksub, resolve_linksublist)
from .meet_edge_engine import (GAP, LIMITS, SQUARE, STEEP, Meet, Meeting,
                               rim_pair)
from .meet_edge_sheet import sheet_of
from .meet_edge_target import Target
from .picks import shape_of, whole_of
from .registry import register

NEAREST, END_TO_END = ENDS = ("Nearest", "End to end")
_SIZE = 100.0        # mm: smaller surfaces are looked at in this size
_FAR = 0.1           # of its size: a surface that moves more is asked about
_SPLIT = 1e-6        # mm: a side edge moves by more than this

#: the properties of an edge: of the picked one, and of the opposite one
Side = namedtuple("Side", "target support continuity tension other name")
SIDES = (
    Side("Target", "Support", "Continuity", "Tension", "OtherSide", "edge"),
    Side("OppositeTarget", "OppositeSupport", "OppositeContinuity",
         "OppositeTension", "OppositeOtherSide", "opposite edge"))

#: what the panel draws: arrows (lines each), the surface as it was, where
#: the reach ends, stretches that miss, and (place, text) of what moved most
Marks = namedtuple("Marks", "arrows before limits missed moved")


def _spot(share):
    """A place on an edge, in words."""
    if share is None:
        return "all along"
    return "near the start" if share < 0.05 else "near the end" \
        if share > 0.95 else Words("at {:.0f} % of its length", 100 * share)


def length_text(mm):
    if mm < 5e-7:
        return "0 mm"
    if mm < 0.01:       # one digit, and no power of ten
        return f"{float(f'{mm:.1g}'):.7f}".rstrip("0") + " mm"
    return Words("{:.3g} mm", mm) if mm < 100 else Words("{:.0f} mm", mm)


def _angle_text(degrees):
    return f"{degrees:.1f}°" if degrees >= 1 else f"{degrees:.2g}°" \
        if degrees >= 5e-4 else "0°"


def _part_text(part):
    return f"{100 * part:.0f} %" if part >= 0.1 else \
        f"{100 * part:.1g} %" if part >= 5e-5 else "0 %"


def _bordering(whole, edge):
    """The faces of a shape that an edge of it belongs to."""
    return [f for f in whole.Faces if any(edge.isSame(e) for e in f.Edges)]


class MeetEdge(GSFeature):
    TYPE_ID = "GenSurf::MeetEdge"
    CUSTOM_PANEL = "meet"
    REQUIRED_LINKS = ("Edge", "Target")
    INPUT_SLOTS = (
        ("Edge", "Edge: of the surface to change", ("Edge",), False),
        ("Target", "Target: edges or a curve to meet", ("Edge", "Wire"),
         False, True),
        ("Support", "Support: the surface to go on from (optional)",
         ("Face",), True, True),
        ("OppositeTarget", "Opposite edge: what it meets (optional)",
         ("Edge", "Wire"), True, True),
        ("OppositeSupport", "Opposite support: the surface to go on from "
         "(optional)", ("Face",), True, True))
    ENUMS = {"Continuity": CONTINUITY, "OppositeContinuity": CONTINUITY,
             "Ends": ENDS}
    ADVANCED = ("Tension", "OppositeTension")
    LABELS = {"OppositeContinuity": "Opposite: continuity",
              "OppositeTension": "Opposite: tension",
              "OppositeOtherSide": "Opposite: other side"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Edge", "Meet Edge",
         "Edge of the surface to change. The surface itself stays as it is: "
         "the result is a changed copy", None),
        ("App::PropertyLinkSubList", "Target", "Meet Edge",
         "What the edge has to meet: an edge, several that follow each "
         "other, or a curve", None),
        ("App::PropertyLinkSubList", "Support", "Meet Edge",
         "The surface to go on from, where the target does not show it: a "
         "curve, or an edge between two faces", None),
        ("App::PropertyEnumeration", "Continuity", "Meet Edge",
         "How the surface meets its target", None),
        ("App::PropertyEnumeration", "Ends", "Meet Edge",
         "Where the ends of the edge go: to the nearest place on the "
         "target, or to the ends of the target", None),
        ("App::PropertyPercent", "Reach", "Meet Edge",
         "How much of the surface may change, from the edge inwards (10 - "
         "100 %). Beyond that it stays as it is", 100),
        ("App::PropertyFloat", "Tension", "Meet Edge",
         "How far the surface follows the direction of the target (0.1 - "
         "5)", 1.0),
        ("App::PropertyBool", "OtherSide", "Meet Edge",
         "Leave the target towards its other side", False),
        ("App::PropertyLinkSubList", "OppositeTarget", "Opposite Edge",
         "What the opposite edge of the surface has to meet. Without it "
         "that edge stays where it is", None),
        ("App::PropertyLinkSubList", "OppositeSupport", "Opposite Edge",
         "The surface to go on from at the opposite edge, where its target "
         "does not show it", None),
        ("App::PropertyEnumeration", "OppositeContinuity", "Opposite Edge",
         "How the opposite edge meets its target", None),
        ("App::PropertyFloat", "OppositeTension", "Opposite Edge",
         "How far the surface follows the direction of the opposite target "
         "(0.1 - 5)", 1.0),
        ("App::PropertyBool", "OppositeOtherSide", "Opposite Edge",
         "Leave the opposite target towards its other side", False),
    )

    #: what the last build found out, for the panel: in words, and measured,
    #: as [(name of the edge, [(what, before, after)])]
    finding = ""
    table = ()
    _found = None

    def __init__(self, obj):
        super().__init__(obj)
        obj.Continuity = obj.OppositeContinuity = CONTINUITY[1]

    def unused(self, obj):
        names = set()
        for side in SIDES:
            target = getattr(obj, side.target)
            order = CONTINUITY.index(getattr(obj, side.continuity))
            if side is SIDES[1] and not target:
                names |= set(side[1:5])
                continue
            counts = self._faces_beside(obj, side)
            plain = target and not max(counts, default=0)
            if not order or plain:
                names |= {side.tension, side.other}
            if not order and plain:
                names.add(side.continuity)
            if not getattr(obj, side.support) and all(
                    count == 1 for count in counts):
                names.add(side.support)     # the target shows its own
        if self._found and all(m.target.closed for m in
                               self._found.meetings):
            names.add("Ends")
        return names

    @staticmethod
    def _faces_beside(obj, side):
        """How many surfaces each edge of a target could go on from."""
        picked = getattr(obj, side.support)
        try:
            return [1 if picked else
                    len(_bordering(whole_of(linked, sub), edge))
                    for linked, subs in getattr(obj, side.target)
                    for sub in subs or ("",)
                    for edge in shape_of(linked, sub).Edges]
        except GenSurfError:    # gone: the build says so
            return []

    def filled(self, obj, prop):
        """A curve alone gives a position; a support is there to be met."""
        for side in SIDES:
            if prop == side.target and not any(
                    self._faces_beside(obj, side)):
                setattr(obj, side.continuity, CONTINUITY[0])
            elif prop == side.support and getattr(
                    obj, side.continuity) == CONTINUITY[0]:
                setattr(obj, side.continuity, CONTINUITY[1])

    def hides(self, obj):
        """The result takes the place of a surface, not of one face of
        several."""
        return ("Edge",) if len(whole_of(
            obj.Edge[0], self._sub(obj.Edge)).Faces) == 1 else ()

    @staticmethod
    def _sub(link):
        return link[1][0] if link[1] else ""

    # -- inputs -------------------------------------------------------------

    def _face(self, obj):
        """(face, edge, other faces of the same object)"""
        edge = resolve_linksub(obj.Edge)
        if edge.ShapeType != "Edge":
            raise GenSurfError("meet-edge-expected", "pick one edge of the "
                               "surface that is to change", ["Edge"])
        whole = whole_of(obj.Edge[0], self._sub(obj.Edge))
        mine = _bordering(whole, edge)
        if not mine:
            raise GenSurfError(
                "meet-edge-alone", "this is a curve that belongs to no "
                "surface. Pick an edge of the surface that is to change",
                ["Edge"])
        if len(mine) > 1:
            raise GenSurfError(
                "meet-edge-inside", "two faces share this edge. Moving it "
                "would tear them apart: pick a free edge, or take the face "
                "out with Extract first", ["Edge"])
        return mine[0], edge, [f for f in whole.Faces
                               if not f.isSame(mine[0])]

    def _target(self, obj, side, scale):
        """The Target of one of the two edges."""
        resolve_linksublist(getattr(obj, side.target))  # says what is gone
        order = CONTINUITY.index(getattr(obj, side.continuity))
        named = [face for shape in resolve_linksublist(
            getattr(obj, side.support)) for face in shape.Faces]
        own, picked, plain = resolve_linksub(obj.Edge), [], False
        for linked, subs in getattr(obj, side.target):
            for sub in subs or ("",):
                shape = shape_of(linked, sub)
                if not shape.Edges or shape.Faces:
                    raise GenSurfError(
                        "meet-target-expected", "the target has to be an "
                        "edge, or a curve", [side.target])
                for edge in shape.Edges:
                    if edge.Degenerated:
                        continue
                    if edge.isSame(own):
                        raise GenSurfError(
                            "meet-itself", "the target is the edge that is "
                            "to change. Pick an edge of another surface",
                            [side.target])
                    face = self._support(linked, sub, edge, named, order,
                                         side)
                    plain = plain or face is None
                    picked.append((_enlarged(edge, scale),
                                   face and _enlarged(face, scale)))
        if plain and order:
            raise GenSurfError(
                "meet-plain-curve", "the target is a plain curve. It can "
                "only give a position. Pick a support for Tangent",
                [side.target, side.support])
        if plain:
            picked = [(edge, None) for edge, _face in picked]
        return Target(picked, side.target, side.support)

    @staticmethod
    def _support(linked, sub, edge, named, order, side):
        """The face that an edge of the target lies on."""
        if named:
            first, last = edge.ParameterRange
            middle = Part.Vertex(edge.valueAt((first + last) / 2))
            return min(named, key=lambda f: f.distToShape(middle)[0])
        faces = _bordering(whole_of(linked, sub), edge)
        if len(faces) > 1 and order:
            raise GenSurfError(
                "meet-two-supports", "two faces share the edge of the "
                "target. Pick the one to go on from as Support",
                [side.target, side.support])
        return faces[0] if len(faces) == 1 else None

    # -- making it ------------------------------------------------------------

    def build(self, obj):
        self.finding, self.table, self._found = "", (), None
        face, edge, others = self._face(obj)
        size = face.BoundBox.DiagonalLength
        scale = _SIZE / size if 0 < size < _SIZE else 1.0
        sheet, across, end = sheet_of(face, edge)
        meetings = []
        for side, rim in zip(SIDES, rim_pair(sheet, across, end, scale)):
            if getattr(obj, side.target):
                meetings.append(self._meeting(obj, side, rim, size * scale,
                                              scale))
        share = min(max(obj.Reach, 10), 100) / 100
        found = Meet(sheet, meetings, share)
        found.before = sheet.before
        self._found = found
        if found.surface is None:
            self._tell_unchanged(obj, meetings, scale)
            return face.copy()
        self._tell(obj, found, scale, size, others)
        shape = found.surface.toShape()
        if face.Orientation == "Reversed":
            shape.reverse()
        return shape

    def _meeting(self, obj, side, rim, size, scale):
        target = self._target(obj, side, scale)
        order = CONTINUITY.index(getattr(obj, side.continuity))
        closed = self._is_closed(rim, size)
        if closed != target.closed:
            raise GenSurfError(
                "meet-closed", "a closed edge needs a closed target"
                if closed else "an open edge needs an open target",
                ["Edge", side.target])
        meeting = Meeting(
            rim, target, order, obj.Ends == END_TO_END,
            min(max(getattr(obj, side.tension), 0.1), 5.0) if order else 1.0,
            bool(getattr(obj, side.other)), size)
        meeting.side = side
        self._check(obj, meeting, scale)
        return meeting

    @staticmethod
    def _is_closed(rim, size):
        ends = rim.border().jet(rim.knots[[0, -1]]).p
        return float(abs(ends[1] - ends[0]).max()) < 1e-6 * size

    def _check(self, obj, meeting, scale):
        """What makes it impossible, or doubtful, to meet the target."""
        side, target = meeting.side, meeting.target
        ends = meeting.pairing.ends
        for angle, x in target.kinks(*ends, meeting.order > 0):
            raise GenSurfError(
                "meet-kink", Words(
                    "the target has a kink of {:.1f}° {}. Nothing smooth can "
                    "follow it there",
                    angle, _spot(x)),
                [side.target])
        if target.off > 1e-2:
            self.report(obj, GenSurfError(
                "meet-off-support", Words(
                    "the target does not lie on its support (up to {} away)",
                    length_text(target.off / scale)),
                [side.target, side.support], severity=WARNING))
        if not meeting.order:
            return
        steep, share = meeting.steep
        if steep > SQUARE:
            raise GenSurfError(
                "meet-square", Words(
                    "the surface stands almost square to the target ({:.0f}° "
                    "{}). Tangent is not possible. Turn it first, or use "
                    "Blend",
                    steep, _spot(share)),
                ["Edge", side.target])
        if steep > STEEP:
            self.report(obj, GenSurfError(
                "meet-steep", Words(
                    "the surface has to turn by {:.0f}° {}. Check the shape "
                    "next to the edge",
                    steep, _spot(share)),
                ["Edge"], severity=WARNING))
        if meeting.over:
            self.report(obj, GenSurfError(
                "meet-over-target", "the surface runs back over its target. "
                "Other side makes it go on from there",
                [side.other], severity=WARNING))
        if meeting.order == 2:
            self._check_bends(obj, meeting)

    def _check_bends(self, obj, meeting):
        jumps = [(meeting.part_of(change), x) for change, x in meeting.jumps
                 if meeting.part_of(change) > LIMITS[2]]
        if jumps:
            change, x = max(jumps)
            places = Words(" in {} places, the most", len(jumps)) \
                if len(jumps) > 1 else ""
            self.report(obj, GenSurfError(
                "meet-bend-jumps", Words(
                    "the target's curvature jumps{} by {} {}. Curvature is "
                    "not possible there",
                    places,
                    _part_text(change),
                    _spot(x)), [meeting.side.target], severity=WARNING))

    # -- what there is to say -------------------------------------------------

    def _rows(self, meeting, scale):
        """[(what, before, after)] of an edge."""
        states = meeting.before, meeting.after
        rows = [("Distance", *(length_text(float(s.gaps.max()) / scale)
                               for s in states))]
        if meeting.target.supported:
            rows.append(("Angle", *(_angle_text(float(s.angles.max()))
                                    for s in states)))
            rows.append(("Curvature", *(_part_text(meeting.part_of(
                float(s.bends.max()))) for s in states)))
        return rows

    def _tell_unchanged(self, obj, meetings, scale):
        parts = []
        for m in meetings:
            found, name = m.before, m.side.name.capitalize()
            word = ("within " + length_text(float(found.gaps.max()) / scale),
                    Words(
                        "tangent within {}",
                        _angle_text(float(found.angles.max()))),
                    "curvature continuous within "
                    + _part_text(m.part_of(float(found.bends.max()))))
            parts.append(Words("{}: already {}.", name, word[m.order]))
        self.finding = joined("\n", parts + ["Nothing was changed."])
        self.report(obj, GenSurfError(
            "meet-already", "the surface meets its target as asked. Nothing "
            "was changed", severity=INFO))

    def _tell(self, obj, found, scale, size, others):
        self.table = [(m.side.name, self._rows(m, scale))
                      for m in found.meetings]
        moved = found.moved
        where = "near the edge" if moved.deep < 0.2 else "near the opposite " \
            "edge" if moved.deep > 0.8 else "inside"
        lines = [Words(
            "Surface moved by at most {}, {}.",
            length_text(moved.most), where)]
        sides = moved.sides if moved.sides > _SPLIT else 0.0
        if not found.meetings[0].target.closed:
            lines.append(Words(
                "Side edges moved aside by up to {}.",
                length_text(sides)))
        if len(found.meetings) == 1:
            lines.append("Opposite edge: unchanged.")
        if any(m.cut_short for m in found.todo):
            lines.append("The change ends at a joint inside the surface.")
        lines.append(self._pole_text(found))
        self.finding = joined("\n", lines)
        for m in found.meetings:
            self._tell_ends(obj, m, scale)
            self._tell_missed(obj, m, scale)
        for m in found.todo:
            if m.cut_short:
                self.report(obj, GenSurfError(
                    "meet-joint", "the surface is written in several pieces. "
                    "The change ends where the first one does", ["Reach"],
                    severity=INFO))
        if moved.most > _FAR * size:
            self.report(obj, GenSurfError(
                "meet-far", Words(
                    "the surface moved by {}, more than a tenth of its size. "
                    "Was this the right edge?",
                    length_text(moved.most)), ["Edge"],
                severity=WARNING))
        if sides * scale > GAP and self._has_neighbours(found, others):
            self.report(obj, GenSurfError(
                "meet-sides", Words(
                    "side edges moved by {}. Surfaces joined to them no "
                    "longer fit",
                    length_text(sides)), ["Edge"],
                severity=WARNING))

    @staticmethod
    def _pole_text(found):
        before, after = found.before, found.surface
        count = [f"{s.NbUPoles} × {s.NbVPoles}" for s in (after, before)]
        return Words("Control points {}, before {}.", count[0], count[1])

    def _tell_ends(self, obj, meeting, scale):
        """Ends that had to go along the edge to get to the target."""
        moved = max(meeting.past)
        if meeting in self._found.todo and moved > 10 * GAP:
            self.report(obj, GenSurfError(
                "meet-short", Words(
                    "the target is shorter: the ends moved along it by up to "
                    "{}",
                    length_text(moved / scale)),
                [meeting.side.target], severity=WARNING))

    def _tell_missed(self, obj, meeting, scale):
        """The aim that is missed by the finished surface, and where."""
        found = meeting.after
        rows = [("Position", found.gaps, GAP,
                 lambda x: length_text(x / scale)),
                ("Tangent", found.angles, LIMITS[1], _angle_text),
                ("Curvature", meeting.part_of(found.bends), LIMITS[2],
                 _part_text)]
        for what, values, limit, text in rows[:meeting.order + 1]:
            worst = int(values.argmax())
            if values[worst] > limit:
                self.report(obj, GenSurfError(
                    "meet-missed", Words(
                        "{} is missed by {} {}",
                        what, text(float(values[worst])),
                        _spot(float(found.shares[worst]))),
                    [meeting.side.target], severity=WARNING))

    def _has_neighbours(self, found, others):
        """Does another face of the same object touch a side edge?"""
        if not others:
            return False
        rim, surface = found.meetings[0].rim, found.before
        knots = rim.knots
        deep = rim.deep(0.5)
        whole = Part.Compound(others)
        return any(whole.distToShape(Part.Vertex(surface.value(
            *rim.both(u, deep))))[0] < 1e-3 for u in (knots[0], knots[-1]))

    def marks(self):
        """What the last build found, for the 3D view."""
        found = self._found
        if found is None or found.surface is None:
            return None
        arrows, missed, limits = [], [], []
        for m in found.todo:
            arrows.append(self._arrow(found, m))
            limits.append(self._line(found.surface, m.rim, m.reach))
        for m in found.meetings:
            missed += _stretches(m.misses(), m.after.points)
        low_u, high_u, low_v, high_v = found.before.bounds()
        before = [_along(lambda f, c=curve: c.value(
            c.FirstParameter + f * (c.LastParameter - c.FirstParameter)))
            for f in (0.0, 0.25, 0.5, 0.75, 1.0) for curve in (
                found.before.uIso(low_u + f * (high_u - low_u)),
                found.before.vIso(low_v + f * (high_v - low_v)))]
        return Marks(arrows, before, limits, missed,
                     (tuple(found.moved.place),
                      length_text(found.moved.most)))

    @staticmethod
    def _arrow(found, meeting):
        """From the target into the surface that follows it."""
        rim, surface = meeting.rim, found.surface
        low, high = rim.knots[[0, -1]]
        middle, tip = (low + high) / 2, rim.deep(0.15)

        def at(aside, share):
            return tuple(surface.value(*rim.both(
                middle + aside * (high - low), share * tip)))
        return [[at(0, k / 8) for k in range(9)],
                [at(-0.02, 0.7), at(0, 1), at(0.02, 0.7)]]

    @staticmethod
    def _line(surface, rim, deep):
        low, high = rim.knots[[0, -1]]
        return _along(lambda f: surface.value(
            *rim.both(low + f * (high - low), deep)))


def _stretches(wrong, points):
    """Lines along the places that are wrong."""
    out = []
    for i, bad in enumerate(wrong):
        if bad and i + 1 < len(points):
            out.append([tuple(points[i]), tuple(points[i + 1])])
        elif bad:
            out.append([tuple(points[i - 1]), tuple(points[i])])
    return out


def _along(place, count=33):
    return [tuple(App.Vector(place(i / (count - 1)))) for i in range(count)]


def _enlarged(shape, scale):
    if scale != 1.0:
        shape = shape.copy()
        shape.scale(scale)
    return shape


def make_meet_edge(doc, name="MeetEdge"):
    return make_feature(doc, MeetEdge, name)


register(MeetEdge, make_meet_edge)
