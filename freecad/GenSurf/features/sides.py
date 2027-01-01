"""Which parts of a cut element are kept.

Every part lies on one side or the other of each cutter. The choice is
stored as sides, in ``OtherSides``: 0 for the side a cutter's normal
points to, 1 for the other one. Sides survive when the model changes;
the number of a part, or a point on it, would not.
"""

from itertools import product

from .base import GenSurfError


class Portion:
    """A part of a cut element, and its side (-1, +1, or 0 for no matter)
    of the other elements, by their number."""

    def __init__(self, shape, element, signs):
        self.shape, self.element, self.signs = shape, element, signs
        self.kept = False


class SideChoice:
    """For features with an ``OtherSides`` list."""

    #: the parts of the last build, for the panel
    portions = ()

    @staticmethod
    def side_slot(element, other):
        """Where in OtherSides the side of one shape (of two or more that
        cut each other) is kept. Adding one more changes no number."""
        low, high = sorted((element, other))
        return high * (high - 1) + 2 * low + (element > other)

    def flipped(self, obj, element, other):
        slot, sides = self.side_slot(element, other), obj.OtherSides
        return slot < len(sides) and bool(sides[slot])

    def picked(self, obj, portion):
        """Is it on the chosen side of everything?"""
        return all(sign == 0 or (sign < 0) == self.flipped(
            obj, portion.element, other)
            for other, sign in portion.signs.items())

    def pick(self, obj, portion):
        """Choose a part."""
        sides = list(obj.OtherSides)
        for other, sign in portion.signs.items():
            slot = self.side_slot(portion.element, other)
            sides += [0] * (slot + 1 - len(sides))
            if sign:
                sides[slot] = int(sign < 0)
        if sides != list(obj.OtherSides):
            obj.OtherSides = sides

    def choices(self, obj):
        """(all the parts that can be picked, or combinations of them, the
        number of the one that is picked now or -1)"""
        by_element = {}
        for portion in self.portions:
            choices = by_element.setdefault(portion.element, [])
            if all(portion.signs != c.signs for c in choices):
                choices.append(portion)
        found = list(product(*by_element.values())) if by_element else []
        now = next((n for n, c in enumerate(found)
                    if all(self.picked(obj, p) for p in c)), -1)
        return found, now

    def pick_next(self, obj, step=1):
        """Choose the next of these, or the one before."""
        found, now = self.choices(obj)
        if not found:
            return
        if now < 0 and step < 0:
            now = 0
        for portion in found[(now + step) % len(found)]:
            self.pick(obj, portion)

    @staticmethod
    def nothing_kept():
        return GenSurfError(
            "nothing-kept",
            "no part lies on the chosen side of every cutter: pick the "
            "part to keep", ("OtherSides",))
