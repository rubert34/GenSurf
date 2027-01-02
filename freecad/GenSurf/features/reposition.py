"""Reposition — elements brought from one coordinate system to another, as
if they were fixed to the first one. Any number of them.

Either one can be a datum plane, which has axes of its own. Without a first
one, the axes of the document are meant.
"""

from .base import make_feature
from .moves import ORIGINAL, Moved, axes_of, result_property
from .registry import register


class Reposition(Moved):
    TYPE_ID = "GenSurf::Reposition"
    PLACED = True
    REQUIRED_LINKS = ("Elements", "Onto")
    INPUT_SLOTS = (
        ("Elements", "Elements to reposition", None, False, True),
        ("From", "From: coordinate system or plane (else the document's)",
         None,
         True),
        ("Onto", "To: coordinate system or plane", None, False),
    )
    ENUMS = {"Result": ("Moved", ORIGINAL)}
    SEGMENTED = ("Result",)
    PROPERTIES = (
        ("App::PropertyLinkSubList", "Elements", "Reposition",
         "Elements to reposition; they stay as they are. An edge of a surface "
         "or a corner can be clicked by itself; a face stands for the whole "
         "object", None),
        ("App::PropertyLinkSub", "From", "Reposition",
         "The coordinate system they belong to; the document's when none is "
         "picked", None),
        ("App::PropertyLinkSub", "Onto", "Reposition",
         "The coordinate system where they go", None),
        result_property("Reposition", "moved"),
    )

    def steps(self, obj, _shapes):
        return [axes_of(obj, "Onto").multiply(
            axes_of(obj, "From").inverse())]


def make_reposition(doc, name="Reposition"):
    return make_feature(doc, Reposition, name)


register(Reposition, make_reposition)
