"""Sweep Ruled — a ruled surface whose straight section is built at every
station along the rail(s) and skinned smoothly (see sweep_engine).

Modes:
  * Between rails — the line spans rail 1 to rail 2; Length 1/2 extend
    it beyond each rail (outward), and start at zero;
  * Rail 2 as middle — the line runs from rail 1 through rail 2 to the
    point symmetric about it;
  * Angle to surface — the line leaves rail 1 at Angle from the
    reference surface's tangent plane, over Length 1 (Length 2 extends
    backwards);
  * Draft from direction — the line makes Angle with the draft
    direction, measured in the plane normal to the rail;
  * Angle to curve — the line leaves rail 1 at Angle from the way to
    rail 2, in the plane normal to rail 1;
  * Tangent to surface — the line runs from rail 1 to where it touches
    the surface; Length 1/2 extend it beyond the rail and beyond there;
  * Tangent to 2 surfaces — the line touches both surfaces, in the plane
    normal to rail 1, which only guides it.

The angle and both lengths can change along rail 1 (see changing).

Not implemented: a conical draft and end limits.
"""


import math

import numpy as np

import FreeCAD as App

from ..words import Words
from .base import (GSFeature, GSFeatureError,
                   direction_from_link, make_feature)
from .changing import Changeable, Options, checked
from .registry import register
from .skin import array
from .sweep_contacts import (Between, Contact, FromRail, joined, solutions,
                             surfaces)
from .sweep_engine import Rails, crossing, line, sweep
from .sweep_common import (paired_stations, rail_wire, stations, tangents,
                           support_face, support_faces, beside,
                           face_normal_at, ruled_between)


BETWEEN, MIDDLE, SURFACE, DRAFT, CURVE, TOUCH, TOUCH_TWO = MODES = (
    "Between rails", "Rail 2 as middle", "Angle to surface",
    "Draft from direction", "Angle to curve", "Tangent to surface",
    "Tangent to 2 surfaces")
_ANGLED = (SURFACE, DRAFT, CURVE)
_LENGTHS = ("Length1", "Length2")


CHANGE = Options({"Angle": "Angle", "Length1": "Length 1",
                  "Length2": "Length 2"}, twists=("Angle",))


class SweepLine(Changeable, GSFeature):
    TYPE_ID = "GenSurf::SweepLine"
    ALGO_VERSION = 2  # 2: smooth, exact sections (see sweep_engine)
    REQUIRED_LINKS = ("Rail1",)
    INPUT_SLOTS = (
        ("Rail1", "Rail 1", ("Edge", "Wire"), False),
        ("Rail2", "Rail 2",
         ("Edge", "Wire"), True),
        ("ReferenceSurface", "Surface that the angle is measured from",
         ("Face",), True),
        ("Direction",
         "Direction: straight edge, axis or flat face (else X Y Z below)",
         ("Edge", "Face"), True),
        ("TangentSurface1", "Surface to touch", ("Face",), True),
        ("TangentSurface2", "Second surface to touch", ("Face",), True),
    ) + CHANGE.slots
    CHANGE = CHANGE
    FIRST = ("Mode",)
    ENUMS = {"Mode": MODES, **CHANGE.enums}
    SEGMENTED = CHANGE.buttons
    LABELS = {"Mode": "Type", "DirectionVector": "Direction",
              "Join1": "Join with surface", "Length1": "Length 1",
              "Join2": "Join with second surface", "Length2": "Length 2",
              **CHANGE.labels}
    PROPERTIES = CHANGE.into((
        ("App::PropertyEnumeration", "Mode", "Sweep",
         "How the rule line is constructed", None),
        ("App::PropertyLinkSub", "Rail1", "Sweep",
         "First rail curve", None),
        ("App::PropertyLinkSub", "Rail2", "Sweep",
         "Second rail / middle curve", None),
        ("App::PropertyLinkSub", "ReferenceSurface", "Sweep",
         "Surface the angle is measured from", None),
        ("App::PropertyLinkSub", "Direction", "Sweep",
         "Draft direction reference", None),
        ("App::PropertyVector", "DirectionVector", "Sweep",
         "Explicit draft direction (no reference picked)",
         App.Vector(0, 0, 1)),
        ("App::PropertyAngle", "Angle", "Sweep",
         "Angle from the reference surface / draft direction", "0 deg"),
        ("App::PropertyDistance", "Length1", "Sweep",
         "Rule length (forward / beyond rail 1)", "0 mm"),
        ("App::PropertyDistance", "Length2", "Sweep",
         "Rule length (backward / beyond rail 2)", "0 mm"),
        ("App::PropertyLinkSub", "TangentSurface1", "Sweep",
         "Surface that the rule touches", None),
        ("App::PropertyLinkSub", "TangentSurface2", "Sweep",
         "Second surface that the rule touches", None),
        ("App::PropertyInteger", "Solution", "Sweep",
         "Another way for the rule to touch: 0 is the first one", 0),
        ("App::PropertyBool", "Join1", "Sweep",
         "Cut the surface off where the rule touches it, and join the part "
         "that carries on smoothly", False),
        ("App::PropertyBool", "Join2", "Sweep",
         "The same for the second surface", False),
    ))


    def required(self, obj):
        names = {BETWEEN: ("Rail2",), MIDDLE: ("Rail2",), CURVE: ("Rail2",),
                 SURFACE: ("ReferenceSurface",),
                 TOUCH: ("TangentSurface1",),
                 TOUCH_TWO: ("TangentSurface1", "TangentSurface2")}
        return ("Rail1",) + names.get(obj.Mode, ()) + self.drawn(obj)

    def called(self, obj, prop):
        """What an input is called in this mode."""
        return {(MIDDLE, "Rail2"): "Middle rail", (CURVE, "Rail2"):
                "Curve that the angle is measured from"}.get((obj.Mode, prop))

    def unused(self, obj):
        used = {
            BETWEEN: {"Rail2", "Length1", "Length2"}, MIDDLE: {"Rail2"},
            SURFACE: {"ReferenceSurface", "Angle", "Length1", "Length2"},
            DRAFT: {"Direction", "DirectionVector", "Angle", "Length1",
                    "Length2"},
            CURVE: {"Rail2", "Angle", "Length1", "Length2"},
            TOUCH: {"TangentSurface1", "Solution", "Join1", "Length1",
                    "Length2"},
            TOUCH_TWO: {"TangentSurface1", "TangentSurface2", "Solution",
                        "Join1", "Join2", "Length1", "Length2"},
        }[obj.Mode]
        names = {"Rail2", "ReferenceSurface", "Direction", "DirectionVector",
                 "TangentSurface1", "TangentSurface2", "Angle", "Length1",
                 "Length2", "Solution", "Join1", "Join2"} - used
        if obj.Direction:
            names.add("DirectionVector")
        if obj.Mode == TOUCH and obj.Join1:
            names.add("Length2")
        if obj.Mode == TOUCH_TWO:
            names |= {f"Length{k}" for k in (1, 2)
                      if getattr(obj, f"Join{k}")}
        return self.idle(obj, names)

    #: Length 1 of a rule that leaves its rail at an angle, until the user
    #: sets it. Between two rails it would only make the surface overhang.
    START_LENGTH = App.Units.Quantity("20 mm")

    def mode_chosen(self, obj):
        """Another mode was picked in the panel: a rule that leaves the
        rail at an angle gets a length if it has none, and one between
        two rails loses that starting length again."""
        if obj.Length2.Value or self.changes(obj, "Length1", "Length2"):
            return
        if obj.Mode in _ANGLED:
            if not obj.Length1.Value:
                obj.Length1 = self.START_LENGTH
        elif obj.Length1.Value == self.START_LENGTH.Value:
            obj.Length1 = 0

    def _direction(self, obj):
        if obj.Direction:
            d = App.Vector(direction_from_link(obj.Direction))
        else:
            d = App.Vector(obj.DirectionVector)
        if d.Length < 1e-12:
            raise GSFeatureError("the direction is 0, 0, 0")
        d.normalize()
        return d

    def build(self, obj):
        """Version 2: the rule at any position along the rails."""
        if self.algo_version(obj) < 2:
            return self._build_v1(obj)
        self.forget()
        mode = obj.Mode
        wires = [rail_wire(obj.Rail1, "rail curve 1")]

        if mode in ("Between rails", "Rail 2 as middle"):
            if not obj.Rail2:
                raise GSFeatureError(
                    Words("'{}' needs a second rail", mode))
            rails = Rails(wires + [rail_wire(obj.Rail2, "rail curve 2")])
            at = self.along(obj, rails)
            self.finding = self.found()
            extend = mode == "Between rails" and (
                at.changing(*_LENGTHS) or obj.Length1.Value or
                obj.Length2.Value)

            def rule(leg, f):
                p, q = leg.points(f)
                u = q - p
                if mode == "Rail 2 as middle":
                    return line(p, q + u)  # mirror of p through the middle
                if not extend:
                    return line(p, q)
                if u.Length < 1e-9:
                    raise GSFeatureError(
                        "the rails meet, so the rule has no direction to "
                        "be extended in; set both lengths to zero")
                l1, l2 = (at(name, leg, f) for name in _LENGTHS)
                u.normalize()
                return line(p - u * l1, q + u * l2)
            if extend:
                def left(leg, f, at_end):
                    p, q = leg.points(f)
                    size = (q - p).Length + sum(
                        at(name, leg, f) for name in _LENGTHS)
                    return size > (-1e-9 if at_end else 1e-9)
                checked(at, _LENGTHS, left, "nothing is left of the rule")
            return sweep(self, obj, rails,
                         lambda leg, fs: [rule(leg, f) for f in fs])

        if mode in (TOUCH, TOUCH_TWO):
            return self._touching(obj, Rails(wires))

        # angle-driven modes need a length
        if not self.changes(obj, *_LENGTHS) and all(
                getattr(obj, name).getValueAs("mm").Value < 1e-9
                for name in _LENGTHS):
            raise GSFeatureError("both lengths are zero: enter Length 1, "
                                 "Length 2 or both")
        if mode == CURVE:
            if not obj.Rail2:
                raise GSFeatureError("pick the curve that the angle is "
                                     "measured from")
            wires.append(rail_wire(obj.Rail2, "reference curve"))
        rails = Rails(wires)
        at = self.along(obj, rails)
        self.finding = self.found()
        checked(at, _LENGTHS, lambda leg, f, at_end: at(
            "Length1", leg, f) + at("Length2", leg, f) > (
                -1e-9 if at_end else 1e-9), "the rule has no length")
        if mode == "Angle to surface":
            if not obj.ReferenceSurface:
                raise GSFeatureError(
                    "pick the surface that the angle is measured from")
            face = support_faces(obj.ReferenceSurface, "reference surface")
        elif mode == DRAFT:
            draft = self._direction(obj)

        def rule(leg, f):
            p, t = leg.points(f)[0], leg.tangent(f)
            if mode == "Angle to surface":
                up = face_normal_at(face, p, beside(leg, f))
                flat = t.cross(up)
                if flat.Length < 1e-9:
                    raise GSFeatureError(
                        "the rail stands square to the surface somewhere, so "
                        "no angle can be measured there")
                flat.normalize()
            elif mode == CURVE:  # from the way to the curve
                flat = crossing(leg, 1, f, p, t) - p
                if flat.Length < 1e-9:
                    raise GSFeatureError(
                        "the reference curve meets the rail: no angle can "
                        "be measured there")
                flat.normalize()
                up = t.cross(flat)
            else:  # Draft from direction: from draft towards the side
                flat = draft - t * draft.dot(t)
                if flat.Length < 1e-9:
                    raise GSFeatureError(
                        "the rail runs along the direction somewhere, so no "
                        "angle can be measured there")
                flat.normalize()
                up = t.cross(flat)
            ang = math.radians(at("Angle", leg, f))
            d = flat * math.cos(ang) + up * math.sin(ang)
            return line(p - d * at("Length2", leg, f),
                        p + d * at("Length1", leg, f))
        return sweep(self, obj, rails,
                     lambda leg, fs: [rule(leg, f) for f in fs],
                     normal=lambda leg, f: leg.tangent(f))

    def _touching(self, obj, rails):
        """The rule that touches one surface, or two."""
        two = obj.Mode == TOUCH_TWO
        names = ("TangentSurface1", "TangentSurface2")[:2 if two else 1]
        for name in names:
            if not getattr(obj, name):
                raise GSFeatureError("pick the surface that the rule is to "
                                     "touch")
        skins = [surfaces(getattr(obj, name), name) for name in names]
        at = self.along(obj, rails)
        contact = Contact(rails, skins, [Between() if two else FromRail()],
                          obj.Solution, names)
        self.finding = self.found(solutions(contact.count))
        cut = [getattr(obj, f"Join{k}") for k in (1, 2)[:len(names)]]
        joins = dict(zip(_LENGTHS if two else _LENGTHS[1:], cut))

        def longer(leg, f):
            """What the rule goes on for, at both ends."""
            return [0.0 if joins.get(name) else
                    at(name, leg, f) for name in _LENGTHS]

        def ends(leg, f):
            places = contact.at(leg, f).places
            a = App.Vector(*places[0]) if two else leg.points(f)[0]
            return a, App.Vector(*places[-1])

        def rule(leg, f):
            a, b = ends(leg, f)
            u = b - a
            u.normalize()
            l1, l2 = longer(leg, f)
            return line(a - u * l1, b + u * l2)

        def left(leg, f, at_end):
            a, b = ends(leg, f)
            return (b - a).Length + sum(longer(leg, f)) > (
                -1e-9 if at_end else 1e-9)
        checked(at, _LENGTHS, left, "nothing is left of the rule")
        shape = sweep(self, obj, rails,
                      lambda leg, fs: [rule(leg, f) for f in fs],
                      normal=lambda leg, f: leg.tangent(f))
        parts = []
        for k, wanted in enumerate(cut):
            if wanted:
                a, b = (array(x) for x in ends(*contact.middle))
                on = (b - a) / max(np.linalg.norm(b - a), 1e-12)
                parts.append((skins[k], a, -on, "Join1")
                             if two and k == 0 else
                             (skins[k], b, on, f"Join{k + 1}"))
        return joined(self, obj, shape, parts) if parts else shape

    def _build_v1(self, obj):
        mode = obj.Mode
        g1 = rail_wire(obj.Rail1, "rail curve 1")
        p_pts = stations(g1)
        l1 = obj.Length1.getValueAs("mm").Value
        l2 = obj.Length2.getValueAs("mm").Value

        if mode in ("Between rails", "Rail 2 as middle"):
            if not obj.Rail2:
                raise GSFeatureError(
                    Words("'{}' needs a second rail", mode))
            q_pts = paired_stations(self, obj, p_pts, "Rail2",
                                    "rail curve 2")
            a_pts, b_pts = [], []
            for p, q in zip(p_pts, q_pts):
                u = q - p
                if u.Length < 1e-9 and not (l1 or l2):
                    a_pts.append(p)  # the rails meet: the rule is a point
                    b_pts.append(q)
                    continue
                if u.Length < 1e-9:
                    raise GSFeatureError(
                        "the rails touch — the rule line vanishes")
                if mode == "Rail 2 as middle":
                    a_pts.append(p)
                    b_pts.append(q + u)  # mirror of p through the middle
                else:
                    un = App.Vector(u)
                    un.normalize()
                    a_pts.append(p - un * l1)
                    b_pts.append(q + un * l2)
            return ruled_between(a_pts, b_pts)

        # angle-driven modes need a length
        if l1 < 1e-9 and l2 < 1e-9:
            raise GSFeatureError("both lengths are zero: enter Length 1, "
                                 "Length 2 or both")
        ang = math.radians(obj.Angle.getValueAs("deg").Value)
        tg = tangents(p_pts)

        a_pts, b_pts = [], []
        if mode == "Angle to surface":
            if not obj.ReferenceSurface:
                raise GSFeatureError(
                    "pick the reference surface the angle is measured "
                 "from")
            face = support_face(obj.ReferenceSurface, "reference surface")
            for p, t in zip(p_pts, tg):
                n = face_normal_at(face, p)
                w = t.cross(n)
                if w.Length < 1e-9:
                    raise GSFeatureError(
                        "the rail stands square to the surface somewhere, so "
                        "no angle can be measured there")
                w.normalize()
                d = w * math.cos(ang) + n * math.sin(ang)
                a_pts.append(p - d * l2)
                b_pts.append(p + d * l1)
            return ruled_between(a_pts, b_pts)

        # Draft from direction (Square mode)
        dd = self._direction(obj)
        for p, t in zip(p_pts, tg):
            d_p = dd - t * dd.dot(t)
            if d_p.Length < 1e-9:
                raise GSFeatureError(
                    "the rail runs along the direction somewhere, so no "
                    "angle can be measured there")
            d_p.normalize()
            e = t.cross(d_p)
            d = d_p * math.cos(ang) + e * math.sin(ang)
            a_pts.append(p - d * l2)
            b_pts.append(p + d * l1)
        return ruled_between(a_pts, b_pts)


def make_sweep_line(doc, name="SweepLine"):
    return make_feature(doc, SweepLine, name)


register(SweepLine, make_sweep_line)
