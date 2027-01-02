"""Which one of several results is wanted.

What touches curves often comes in several versions. The first one offered
is the nearest to where the curves were clicked, and Solution counts on from
there. The one that is chosen is then known by where it meets each curve, as
a share of the curve's length, and by its side of it. So it stays the same
one when the curves change a little, also where there are then more or fewer
results, or where they are found in another order.
"""

import json

import numpy as np

import FreeCAD as App

from .base import GenSurfError, WARNING
from .picks import datum, frame, shape_of
from .skin import array

_SAMPLES = 200      # of an edge, to find what was clicked
_WISH, _CHOSEN = "wish", "chosen"


def choice_properties(group):
    return (
        ("App::PropertyInteger", "Solution", group,
         "Which one, where several fit. 0 is the nearest to where the "
         "curves were clicked", 0),
        ("App::PropertyMap", "Choice", group,
         "What the chosen one is known by", None),
    )


def clicked_share(source, sub, place):
    """Where a curve was clicked, as a share of its length; None for what
    is not a curve."""
    if datum(source) or getattr(source, "Shape", None) is None:
        return None
    edges = [e for e in shape_of(source, sub).Edges if not e.Degenerated]
    if not edges:
        return None
    place = array(frame(source).inverse().multVec(App.Vector(*place)))
    nearest, gone, before = None, 0.0, 0.0
    for edge in edges:
        at = np.linspace(*edge.ParameterRange, _SAMPLES + 1)
        far = np.linalg.norm(np.array([array(edge.valueAt(float(t)))
                                       for t in at]) - place, axis=1)
        k = int(far.argmin())
        if nearest is None or far[k] < nearest:
            nearest = far[k]
            gone = before + (edge.Curve.length(float(at[0]), float(at[k]))
                             if k else 0.0)
        before += edge.Length
    return gone / before


class Choosing:
    """For a feature that has to choose. CLICKED: its slots in which the
    place of a click counts."""

    CLICKED = ()
    #: the panel has a button for the next one instead of a number
    RESULTS = ("Solution", "Choice")
    #: of the last build: how many there were, and which one it took
    fitting, taken = 0, 0

    def ensure_properties(self, obj, restored=False):
        super().ensure_properties(obj, restored)
        obj.setEditorMode("Choice", 2)

    # -- what the user does ------------------------------------------------

    def clicked(self, obj, prop, source, sub, place):
        """A curve was clicked at this place: what touches it there is
        wanted."""
        if prop not in self.CLICKED:
            return
        share = clicked_share(source, sub, place)
        known = {k: v for k, v in obj.Choice.items()
                 if k not in (prop, _WISH, _CHOSEN)}
        if share is not None:
            known[prop] = repr(round(share, 6))
        obj.Choice = known
        obj.Solution = 0

    def picked_at(self, obj, prop, picked, sub, place):
        """A click in the 3D view. True where it only says another place on
        what is there already."""
        if prop not in self.CLICKED:
            return False
        link = getattr(obj, prop)
        again = bool(link) and link[0] is picked and \
            [s for s in link[1] if s] == ([sub] if sub else [])
        self.clicked(obj, prop, picked, sub, place)
        return again and prop in obj.Choice

    def another(self, obj):
        """Take the next one."""
        obj.Choice = {k: v for k, v in obj.Choice.items()
                      if k not in (_WISH, _CHOSEN)}
        obj.Solution = (self.taken + 1) % max(self.fitting, 1)

    # -- what a build does -------------------------------------------------

    @staticmethod
    def _wish(obj, names):
        """Everything that the user can choose by, in one text."""
        links = [(n, getattr(obj, n)) for n in names if n]
        return json.dumps([obj.Solution, [
            (name, obj.Choice.get(name), link and (
                link[0].Name, list(link[1]))) for name, link in links]])

    def remembered(self, obj, names):
        """What was chosen, unless the user has wished for something else
        since."""
        return json.loads(obj.Choice[_CHOSEN]) \
            if obj.Choice.get(_WISH) == self._wish(obj, names) else None

    def remember(self, obj, names, what):
        obj.Choice = {**obj.Choice, _WISH: self._wish(obj, names),
                      _CHOSEN: json.dumps(what)}

    def choose(self, obj, found, names, elements):
        """The wanted one of the results, each with a place on every
        element; names: the slots that the elements are in, None for one
        that is in no slot."""
        clicks = [(k, elements[k].at_share(float(obj.Choice[name])))
                  for k, name in enumerate(names)
                  if name in obj.Choice and elements[k].contacts]
        order = sorted(found, key=lambda met: sum(
            np.linalg.norm(met.spots[k] - spot) for k, spot in clicks)) \
            if clicks else found
        self.fitting = len(order)
        kept = self.remembered(obj, names)
        if kept is None or len(kept["shares"]) != len(elements):
            self.taken = obj.Solution % len(order)
            best = order[self.taken]
            self.remember(obj, names, {"sides": list(best.sides),
                                       "shares": best.shares})
            return best
        unlike = [_unlike(met, kept, elements) for met in order]
        self.taken = int(np.argmin(unlike))
        best = order[self.taken]
        if list(best.sides) != kept["sides"]:
            self.report(obj, GenSurfError(
                "solution-gone", "the one that was chosen is no longer "
                "possible, so this is the one most like it. Press Another "
                "Solution if a different one is meant", ("Solution",),
                severity=WARNING))
        return best


def _unlike(met, kept, elements):
    """How much a result differs from the one that was chosen."""
    apart = 0.0
    for a, b, element in zip(met.shares, kept["shares"], elements):
        far = abs(a - b)
        apart += min(far, 1.0 - far) if getattr(element, "closed", False) \
            else far
    return apart + 10.0 * sum(a != b for a, b in zip(
        met.sides, kept["sides"]))
