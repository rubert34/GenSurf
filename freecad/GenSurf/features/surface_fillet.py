"""Surface Fillet — a rolling-ball fillet surface between two supports.

The supports are mutually trimmed at their intersection (each keeps one
side; ReverseSide1/2 flips which), joined into a shell, and the edges they
share are filleted at the given radius. Supports that already share a
boundary are joined and filleted directly.

A support may be one face or several joined ones: the fillet then runs
across all of them (algorithm 2). Algorithm 1 used the first face only.

Continuity Curvature gives sides without a jump in curvature, and still a
true arc in the middle: the options of Edge Fillet.

Not implemented: the three-surface fillet (no OCC entry point), chordal
and conic sections, a radius law, and keeping the supports untrimmed —
the supports are always trimmed.
"""

import Part

from .base import (KERNEL_ERRORS, WARNING, GSFeature, GSFeatureError,
                   GenSurfError, make_feature, resolve_linksub)
from .cutting import Cut, Known, NotCutThrough
from .edge_fillet import (SIDE_BUTTONS, SIDE_ENUMS, SIDE_OPTIONS,
                          smooth_fillet, unused_side_options)
from .registry import register
from .split import kept_pieces, side_value


def _kept_piece(face, other, reverse):
    """Trim `face` by `other`, keeping one side of the intersection
    (algorithm 1)."""
    _compound, mapping = face.generalFuse([other], 1e-6)
    pieces = [p for p in (mapping[0] if mapping else []) if p.Faces]
    if len(pieces) < 2:
        return None  # no traversal — the faces may share an edge already
    scored = [(side_value(p, other), p) for p in pieces]
    wanted = [p for s, p in scored if (s < 0) == bool(reverse) and s != 0]
    if not wanted:
        wanted = [max(scored, key=lambda sp: abs(sp[0]))[1]]
    return wanted[0]


def _inside(faces, seam):
    """True when a seam edge runs inside the faces, not on their border:
    it is then used twice, or is a slit in one of them."""
    used = Known()
    for face in faces:
        for wire in face.childShapes():
            for edge in wire.childShapes():
                if edge not in seam:
                    continue
                if edge in used or edge.Orientation in ("Internal",
                                                        "External"):
                    return True
                used.add(edge)
    return False


def _surface(shape):
    """The faces of a support as one shape; a solid gives its skin."""
    return Part.makeCompound(shape.Shells) if shape.Solids else shape


class SurfaceFillet(GSFeature):
    TYPE_ID = "GenSurf::SurfaceFillet"
    ALGO_VERSION = 2  # 2: supports of several joined faces
    REQUIRED_LINKS = ("Support1", "Support2")
    INPUT_SLOTS = (
        ("Support1", "First support surface", ("Face", "Shell"), False),
        ("Support2", "Second support surface", ("Face", "Shell"), False),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Support1", "Fillet",
         "First support surface", None),
        ("App::PropertyLinkSub", "Support2", "Fillet",
         "Second support surface", None),
        ("App::PropertyDistance", "Radius", "Fillet",
         "Fillet radius", "5 mm"),
        ("App::PropertyBool", "ReverseSide1", "Fillet",
         "Keep the other side of support 1", False),
        ("App::PropertyBool", "ReverseSide2", "Fillet",
         "Keep the other side of support 2", False),
    ) + SIDE_OPTIONS
    ENUMS = SIDE_ENUMS
    SEGMENTED = SIDE_BUTTONS

    #: what the last recompute measured, for the panel
    finding = ""

    def unused(self, obj):
        return unused_side_options(obj)

    def build(self, obj):
        self.finding = ""
        s1 = resolve_linksub(obj.Support1)
        s2 = resolve_linksub(obj.Support2)
        if not s1.Faces or not s2.Faces:
            raise GSFeatureError("both supports must carry a surface")
        radius = obj.Radius.getValueAs("mm").Value
        if radius < 1e-9:
            raise GSFeatureError("radius is zero")
        if self.algo_version(obj) >= 2:
            return self._across(obj, _surface(s1), _surface(s2), radius)

        f1, f2 = s1.Faces[0], s2.Faces[0]
        for name, support in (("Support1", s1), ("Support2", s2)):
            if len(support.Faces) > 1:
                self.report(obj, GenSurfError(
                    "first-face-only",
                    f"only the first of the {len(support.Faces)} faces is "
                    "filleted; right-click the Surface Fillet and choose "
                    "Upgrade to current algorithm to fillet them all",
                    (name,), severity=WARNING))

        k1 = _kept_piece(f1, f2, obj.ReverseSide1)
        k2 = _kept_piece(f2, f1, obj.ReverseSide2)
        # keep a successful trim even when only one side was traversed
        # (T-configuration: one support's edge lies ON the other)
        k1 = k1 if k1 is not None else f1
        k2 = k2 if k2 is not None else f2

        comp = Part.makeCompound([k1.copy(), k2.copy()])
        comp.sewShape()
        if not comp.Shells:
            raise GSFeatureError(
                "the supports do not intersect (and share no boundary) — "
                "nothing to fillet")
        shell = comp.Shells[0]

        shared = [e for e in shell.Faces[0].Edges
                  if len(shell.Faces) > 1 and
                  any(e.isSame(e2) for e2 in shell.Faces[1].Edges)]
        if not shared:
            raise GSFeatureError(
                "no common edge between the trimmed supports")
        if obj.Continuity == "Curvature":
            return smooth_fillet(self, obj, shell, shared)
        try:
            result = shell.makeFillet(radius, shared)
        except KERNEL_ERRORS as err:
            raise GSFeatureError(
                f"fillet of radius {radius} mm failed — it may be too "
                f"large for these supports ({err})")
        if result.isNull() or not result.Faces:
            raise GSFeatureError("fillet produced no surface")
        return result

    def _across(self, obj, first, second, radius):
        """Algorithm 2: the fillet along every edge the trimmed supports
        share, whatever number of faces they have."""
        both = Cut(first, second)
        sides, short = [], [None, None]
        for index, reverse in enumerate((obj.ReverseSide1,
                                         obj.ReverseSide2)):
            try:
                kept = kept_pieces(both, index, reverse)
            except NotCutThrough as err:
                # right when they share a border, or one ends on the other
                kept = [both.images[index]]
                short[index] = err.short
            sides.append([face for piece in kept for face in piece.Faces])
        known = Known(e for face in sides[1] for e in face.Edges)
        seam = Known()
        for face in sides[0]:
            for edge in face.Edges:
                if edge in known and edge not in seam:
                    seam.add(edge)
        if not len(seam):
            raise GenSurfError(
                "supports-apart",
                "the supports do not meet (and share no border): there is "
                "nothing to fillet", ("Support1", "Support2"))
        for index, name in enumerate(("first", "second")):
            if _inside(sides[index], seam):
                other = ("second", "first")[index]
                text = f"the {other} support ends inside the {name} one"
                if short[index]:
                    text += (f" ({NotCutThrough.describe_gap(short[index])}"
                             f"): extend the {other} support")
                else:
                    text += ", so there is no border to fillet along"
                raise GenSurfError("not-cut-through", text,
                                   (f"Support{2 - index}",))

        shell = Part.Shell(sides[0] + sides[1])
        if obj.Continuity == "Curvature":
            return smooth_fillet(self, obj, shell, list(seam))
        try:
            result = shell.makeFillet(radius, list(seam))
        except KERNEL_ERRORS:
            result = None
        if result is None or result.isNull() or not result.Faces or \
                not result.isValid():
            raise GenSurfError(
                "fillet-failed",
                f"no fillet of radius {radius:g} mm fits here: try a "
                "smaller radius", ("Radius",))
        shells = result.Shells
        return shells[0] if len(shells) == 1 and \
            len(shells[0].Faces) == len(result.Faces) else result


def make_surface_fillet(doc, name="SurfaceFillet"):
    return make_feature(doc, SurfaceFillet, name)


register(SurfaceFillet, make_surface_fillet)
