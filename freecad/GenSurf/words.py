"""What GenSurf says, and how it gets into the user's language.

English is written in the code. A text with values in it is a ``Words``:
it is the English sentence, and it remembers how it was put together.
``tr`` says a text in the language FreeCAD is set to; only the user
interface calls it, so messages in files, scripts and the report view stay
English. ``tools/texts.py`` collects all texts for the translators.
"""

import FreeCAD as App

CONTEXT = "GenSurf"   # of all texts but those of the commands


class Words(str):
    """``Words("{} is {:.1f} mm away", name, far)``: an English text with
    values in it, which may be texts themselves. Adding to it keeps both
    parts."""

    def __new__(cls, pattern, *values):
        out = super().__new__(cls, pattern.format(*values)
                              if values else pattern)
        out.pattern, out.values = pattern, values
        return out

    def __add__(self, other):
        return Words("{}{}", self, other)

    def __radd__(self, other):
        return Words("{}{}", other, self)

    def __reduce__(self):
        return Words, (self.pattern, *self.values)


def joined(between, parts):
    """``between.join(parts)``, as Words."""
    parts = list(parts)
    return Words(between.replace("{", "{{").replace("}", "}}").join(
        ["{}"] * len(parts)), *parts) if parts else ""


def mark(text):
    """A text that is only kept here, and said elsewhere."""
    return text


def tr(text, *values):
    """This text in the user's language, with the values filled in."""
    if values:
        text = Words(text, *values)
    if not text:
        return ""
    if not isinstance(text, Words):
        return App.Qt.translate(CONTEXT, text)
    pattern = text.pattern
    if any(letter.isalpha() for letter in pattern):
        pattern = App.Qt.translate(CONTEXT, pattern)
    if not text.values:
        return pattern
    return pattern.format(*(tr(value) if isinstance(value, str) else value
                            for value in text.values))
