"""Extrude — a profile pushed along a direction into an open surface.

OCC entry point: BRepPrimAPI_MakePrism via ``shape.extrude(vector)`` on an
edge/wire profile, yielding a face/shell (never a solid: profiles are open
curves or unfilled wires by design).

Direction modes:
  * Auto      — normal of the profile's plane; where the profile has none
                (a straight line, a curve that is not flat), Direction,
                and the panel says so.
  * Reference — direction taken from DirectionRef: any straight edge gives
                its direction, any planar face gives its normal.
  * Vector    — the explicit Direction vector.
"""

import FreeCAD as App

from .base import (GSFeature, GSFeatureError, GenSurfError, resolve_linksub,
                   make_feature, curve_wires, direction_from_link,
                   profile_plane_normal)
from .registry import register

_FLAT = 1e-7    # of length times width: less is no surface


class ExtrudedSurface(GSFeature):
    TYPE_ID = "GenSurf::ExtrudedSurface"
    REQUIRED_LINKS = ("Profile",)
    INPUT_SLOTS = (
        ("Profile", "Profile curve or sketch", ("Edge", "Wire"), False),
        ("DirectionRef",
         "Direction: straight edge, axis or flat face (optional)",
         ("Edge", "Face"), True),
    )
    ENUMS = {
        "DirectionMode": ("Auto", "Reference", "Vector"),
    }
    LABELS = {"DirectionMode": "Direction", "Direction": "Along",
              "LengthFwd": "Length", "LengthRev": "Length, other way"}
    PROPERTIES = (
        ("App::PropertyLinkSub", "Profile", "Extrude",
         "Edge or wire profile to sweep linearly", None),
        ("App::PropertyEnumeration", "DirectionMode", "Extrude",
         "Auto: at a right angle to the plane of the profile. Reference: "
         "along what is picked. Vector: along three numbers", None),
        ("App::PropertyLinkSub", "DirectionRef", "Extrude",
         "Straight edge or axis to go along, or flat face to go away from at "
         "a right angle", None),
        ("App::PropertyVector", "Direction", "Extrude",
         "Direction as three numbers; only their proportion counts",
         App.Vector(0, 0, 1)),
        ("App::PropertyDistance", "LengthFwd", "Extrude",
         "How far it goes in the direction", "10 mm"),
        ("App::PropertyDistance", "LengthRev", "Extrude",
         "How far it goes the opposite way from the profile", "0 mm"),
    )

    def unused(self, obj):
        needed = obj.DirectionMode == "Vector" or \
            obj.DirectionMode == "Auto" and getattr(self, "finding", "")
        return set() if needed else {"Direction"}

    def onChanged(self, obj, prop):
        super().onChanged(obj, prop)
        if "Restore" in obj.State:
            return  # property loads during restore are not user picks
        # Picking a direction reference implies you want to use it.
        if prop == "DirectionRef" and getattr(obj, "DirectionRef", None) \
                and hasattr(obj, "DirectionMode"):
            obj.DirectionMode = "Reference"

    def _direction(self, obj, wires):
        mode = getattr(obj, "DirectionMode", "Vector")
        if mode == "Reference":
            if not obj.DirectionRef:
                raise GSFeatureError(
                    "pick what gives the direction: a straight edge, an axis "
                    "or a flat face")
            return App.Vector(direction_from_link(obj.DirectionRef))
        if mode == "Auto":
            normal = profile_plane_normal(wires)
            if normal is not None:
                return App.Vector(normal)
            self.finding = "The profile is straight or not flat, so it has " \
                "no normal: Along ({:g}, {:g}, {:g}) is used".format(
                    *obj.Direction)
        return App.Vector(obj.Direction)

    def build(self, obj):
        profile = resolve_linksub(obj.Profile)
        wires = curve_wires(profile)  # accepts edge, wire, sketch, compound

        d = self._direction(obj, wires)
        if d.Length < 1e-12:
            raise GSFeatureError("the direction is 0, 0, 0: at least one of "
                                 "the three numbers has to be something else")
        d.normalize()

        fwd = obj.LengthFwd.getValueAs("mm").Value
        rev = obj.LengthRev.getValueAs("mm").Value
        total = fwd + rev
        if total < 1e-9:
            raise GSFeatureError("the two lengths together must be larger "
                                 "than zero")

        import Part
        results = []
        for wire in wires:
            # shift for any non-zero LengthRev (negative = start above zero)
            base = wire.translated(d * (-rev)) if abs(rev) > 1e-12 else wire
            results.append(base.extrude(d * total))
        if sum(r.Area for r in results) <= _FLAT * total * sum(
                w.Length for w in wires):
            raise GenSurfError(
                "profile-along-direction", "the profile runs along the "
                "direction, so there is no surface: choose another direction",
                ("Profile", "DirectionMode", "Direction"))
        return results[0] if len(results) == 1 else Part.makeCompound(results)


def make_extruded_surface(doc, name="Extrude"):
    return make_feature(doc, ExtrudedSurface, name)


register(ExtrudedSurface, make_extruded_surface)
