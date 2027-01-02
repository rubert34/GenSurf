"""Surface Fillet — a rolling-ball fillet between two supports, or three.

The supports are mutually trimmed at their intersection (each keeps one
side; ReverseSide1/2 flips which), joined into a shell, and the edges they
share are filleted at the given radius. Supports that already share a
boundary are joined and filleted directly.

A support may be one face or several joined ones: the fillet then runs
across all of them (algorithm 2). Algorithm 1 used the first face only.

The size, constant or changing along the seam, and the way the fillet meets
the supports are options it shares with Edge Fillet (``fillet_options``).

What the kernel cannot do is left to GenSurf's own rolling ball
(``fillet_rolled``): three supports, a contact line, a spine, conic
sections, supports that do not meet, and supports that stay as they are.
"""

import Part

from ..words import Words
from .base import (WARNING, GSFeature, GSFeatureError, GenSurfError,
                   make_feature, resolve_linksub)
from .cutting import Cut, NotCutThrough
from .known import Known
from . import fillet_rolled
from .fillet_options import BUTTONS, ENUMS, LABELS, OPTIONS, Rounding, SIZES
from .fillet_rolled import LINE, THREE, rolled, wants_rolling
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


class SurfaceFillet(Rounding, GSFeature):
    TYPE_ID = "GenSurf::SurfaceFillet"
    ALGO_VERSION = 2  # 2: supports of several joined faces
    REQUIRED_LINKS = ("Support1", "Support2")
    INPUT_SLOTS = (
        ("Support1", "First surface", ("Face", "Shell"), False),
        ("Support2", "Second surface", ("Face", "Shell"), False),
        ("Support3", "Surface in the middle", ("Face", "Shell"), False),
        ("ContactLine", "Contact line, on one of the surfaces",
         ("Edge", "Wire"),
         False),
        ("Spine", "Spine (else a rolling ball)", ("Edge", "Wire"), True),
    )
    PROPERTIES = (
        ("App::PropertyLinkSub", "Support1", "Fillet",
         "First support surface", None),
        ("App::PropertyLinkSub", "Support2", "Fillet",
         "Second support surface", None),
    ) + fillet_rolled.OPTIONS[:5] + OPTIONS + fillet_rolled.OPTIONS[5:] + (
        ("App::PropertyBool", "ReverseSide1", "Fillet",
         "Keep the other side of support 1", False),
        ("App::PropertyBool", "ReverseSide2", "Fillet",
         "Keep the other side of support 2", False),
    )
    ENUMS = {**ENUMS, **fillet_rolled.ENUMS, "Size": SIZES + (LINE,)}
    SEGMENTED = BUTTONS + fillet_rolled.BUTTONS
    FIRST = ("Touching",)
    LABELS = {**LABELS, **fillet_rolled.LABELS}

    def required(self, obj):
        return self.REQUIRED_LINKS + (
            ("Support3",) if obj.Touching == THREE else
            ("ContactLine",) if obj.Size == LINE else ())

    #: how many places for a ball between three supports the last build found
    solutions = 0

    def unused(self, obj):
        out = super().unused(obj) | fillet_rolled.unused(obj)
        return out | {"Solution"} if self.solutions == 1 else out

    def hides(self, obj):
        """The result takes the place of the supports that are cut."""
        out = [f"Support{k}" for k in (1, 2)
               if getattr(obj, f"JoinSupport{k}")]
        return out + ["Support3"] if obj.Touching == THREE else out

    def build(self, obj):
        s1 = resolve_linksub(obj.Support1)
        s2 = resolve_linksub(obj.Support2)
        if not s1.Faces or not s2.Faces:
            raise GSFeatureError("both supports must carry a surface")
        self.finding, self.marks, self.runs = "", (), ()
        if wants_rolling(obj):
            shapes = [_surface(s1), _surface(s2)]
            if obj.Touching == THREE:
                shapes.append(_surface(resolve_linksub(obj.Support3)))
            return rolled(self, obj, shapes)
        if self.algo_version(obj) >= 2:
            try:
                return self._across(obj, _surface(s1), _surface(s2))
            except GenSurfError as err:
                if err.key not in ("supports-apart", "fillet-failed",
                                   "fillet-no-room"):
                    raise
                return self._instead(obj, err, s1, s2)

        f1, f2 = s1.Faces[0], s2.Faces[0]
        for name, support in (("Support1", s1), ("Support2", s2)):
            if len(support.Faces) > 1:
                self.report(obj, GenSurfError(
                    "first-face-only",
                    Words(
                        "only the first of the {} faces is filleted; "
                        "right-click the Surface Fillet and choose Upgrade "
                        "to current algorithm to fillet them all",
                        len(support.Faces)),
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
        return self.rounded(obj, shell, shared,
                            self.chains_of(obj, shared, shared))

    def _instead(self, obj, err, first, second):
        """The rolling ball where the kernel has given up."""
        try:
            return rolled(self, obj, [_surface(first), _surface(second)])
        except GenSurfError as other:
            # only the ball knows what to say about supports that are apart
            raise (other if err.key == "supports-apart" else err) from None

    def _across(self, obj, first, second):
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
                text = Words(
                    "the {} support ends inside the {} one",
                    other, name)
                if short[index]:
                    text += (Words(
                        " ({}): extend the {} support",
                        NotCutThrough.describe_gap(short[index]), other))
                else:
                    text += ", so there is no border to fillet along"
                raise GenSurfError("not-cut-through", text,
                                   (f"Support{2 - index}",))

        shell = Part.Shell(sides[0] + sides[1])
        seam = list(seam)
        result = self.rounded(obj, shell, seam,
                              self.chains_of(obj, seam, seam))
        shells = result.Shells
        return shells[0] if len(shells) == 1 and \
            len(shells[0].Faces) == len(result.Faces) else result


def make_surface_fillet(doc, name="SurfaceFillet"):
    return make_feature(doc, SurfaceFillet, name)


register(SurfaceFillet, make_surface_fillet)
