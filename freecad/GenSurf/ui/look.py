"""How every GenSurf panel looks and speaks: the frame of a panel, rows of
buttons, tables, the part that is folded away, and the words for labels,
values and hover texts."""

import re
import textwrap

from PySide import QtCore, QtWidgets

from freecad.GenSurf.words import Words, mark, tr

#: FreeCAD's themes make every button at least 50 to 90 wide, which makes a
#: panel wider than a narrow task pane: here a button fits its text. What is
#: on, or is being picked, stands out in every theme.
STYLE = (
    "QPushButton { min-width: 0px; padding: 3px 8px; }"
    "QPushButton:checked { background: palette(highlight); "
    "color: palette(highlighted-text); }")
_HEADER = ("QHeaderView::section { background: palette(button); "
           "color: palette(button-text); padding: 2px; }")
_TIP_WIDTH = 62      # characters; plain hover texts do not wrap by themselves
_PADDING = 18        # pixels: both edges of a button beside its text
_MOST_BUTTONS = 4    # values of a choice shown as buttons
_MOST_LETTERS = 36   # in all of them together

#: what the panel says for a value that keeps an older name in the file
_SAID = {
    "Auto": "Square to profile", "Reference": "Picked", "Vector": "X Y Z",
    "Normal": "Square to surface",
    "Euclidean": "Straight", "Geodesic": "Along the surface",
    "Pitch and Revolution": "Pitch and turns",
    "Height and Revolution": "Height and turns",
    "Length1/Angle": "Length and angle", "Length1/Length2": "Two lengths",
    "Tangency": "Tangent", "Minimal": "None",
}

ORDERS = ("G0", "G1", "G2")
ORDER_TIPS = (
    mark("Position: only meets it"),
    mark("Tangent: no crease to the neighbouring surface"),
    mark("Curvature: also bends as the neighbouring surface does, so "
         "reflections flow on"))


# -- words -------------------------------------------------------------------
#
# english_... is the text as it is written here, which tools/texts.py collects;
# the others say it in the user's language.


def english_value(value):
    """A value as the panel writes it: "At an Angle" -> "At an angle"."""
    return _SAID.get(value) or re.sub(
        r"(?<=[a-z] )[A-Z](?=[a-z])", lambda m: m.group().lower(), value)


def said(value):
    return tr(english_value(value))


def english_label(name):
    """A property name as a label: LengthFwd1 -> "Length fwd 1"."""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)
    return " ".join([words[0]] + [w.lower() if len(w) > 1 else w
                                  for w in words[1:]])


def plain_label(name):
    return tr(english_label(name))


def english_tip(text, values=()):
    """A hover text, with the values called as the panel calls them."""
    pattern = getattr(text, "pattern", text)
    for value in values:
        if value in _SAID:
            pattern = re.sub(rf"\b{re.escape(value)}\b", english_value(value),
                             pattern)
    return Words(pattern, *getattr(text, "values", ()))


def tip(text, values=()):
    """A hover text in lines that can be read."""
    return "\n".join(textwrap.fill(line, _TIP_WIDTH)
                     for line in tr(english_tip(text, values)).split("\n"))


def english_input(label):
    """(title, what its empty field says) of an input. "Spine (else rail 1)"
    and "Spine (optional)" may stay empty; other words in brackets belong to
    the title."""
    pattern, values = getattr(label, "pattern", label), \
        getattr(label, "values", ())
    match = re.fullmatch(r"(.*) \((optional|else .*)\)", pattern)
    if match is None:
        return label, ""
    title, rest = match.groups()
    return Words(title, *values), rest if rest == "optional" else \
        Words("optional ({})", rest)


def input_words(label):
    title, rest = english_input(label)
    return tr(title), tr(rest)


def sentence(text):
    """A message as a sentence."""
    text = tr(text)
    first = text.split(" ", 1)[0]
    if first.isalpha() and first.islower():
        text = text[0].upper() + text[1:]
    return text if not text or text[-1] in ".!?:" else text + "."


# -- parts of a panel --------------------------------------------------------


def panel_form(obj):
    """The widget that a panel puts its parts into."""
    form = QtWidgets.QWidget()
    form.setWindowTitle(obj.Label or obj.Name)
    form.setStyleSheet(STYLE)
    layout = QtWidgets.QVBoxLayout(form)
    layout.setContentsMargins(6, 5, 6, 2)
    layout.setSpacing(6)
    return form, layout


def narrow(layout):
    """The margins inside a group that is one or two lines high."""
    layout.setContentsMargins(8, 6, 8, 6)
    return layout


def button(text, hover, clicked=None, choice=False):
    """A push button; `choice`: one that stays lit while it is on."""
    text = tr(text)
    out = QtWidgets.QPushButton(text)
    out.setToolTip(tip(hover))
    out.setCheckable(choice)
    # the style lets a button get narrower than its text
    out.setMinimumWidth(
        out.fontMetrics().horizontalAdvance(text) + _PADDING)
    if clicked is not None:
        out.clicked.connect(lambda _=False: clicked())
    return out


def button_row(spacing=2):
    """(widget, layout) for buttons side by side."""
    holder = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    holder.setStyleSheet(STYLE)
    return holder, row


def same_width(buttons):
    """Buttons of one row that do not fill it."""
    width = max(b.sizeHint().width() for b in buttons)
    for each in buttons:
        each.setMinimumWidth(width)


def order_buttons(order, chosen):
    """(widget, buttons) to say how an edge meets its neighbour: G0, G1 or
    G2, small enough for a row of a list."""
    holder, row = button_row(1)
    holder.setStyleSheet(
        STYLE + "QPushButton { padding: 2px 5px; }")
    group = QtWidgets.QButtonGroup(holder)
    buttons = []
    for number, (text, hover) in enumerate(zip(ORDERS, ORDER_TIPS)):
        each = button(text, hover, lambda n=number: chosen(n), choice=True)
        each.setMinimumWidth(0)   # the padding is smaller here
        each.setChecked(number == order)
        group.addButton(each)
        row.addWidget(each)
        buttons.append(each)
    return holder, buttons


def as_buttons(values):
    """Are these few and short enough to be buttons, instead of a list to
    open?"""
    return 1 < len(values) <= _MOST_BUTTONS and \
        sum(len(said(v)) for v in values) <= _MOST_LETTERS


def table(headers, stretched=None, numbered=True):
    """An empty table whose rows are chosen as a whole. The columns
    `stretched` (all, if not said) share the width."""
    out = QtWidgets.QTableWidget(0, len(headers))
    out.setHorizontalHeaderLabels(list(headers))
    out.horizontalHeader().setStyleSheet(_HEADER)
    out.verticalHeader().setStyleSheet(_HEADER)
    out.verticalHeader().setVisible(numbered)
    for column in range(len(headers)):
        out.horizontalHeader().setSectionResizeMode(
            column, QtWidgets.QHeaderView.Stretch
            if stretched is None or column in stretched
            else QtWidgets.QHeaderView.ResizeToContents)
    out.setSelectionBehavior(QtWidgets.QTableWidget.SelectRows)
    out.setSelectionMode(QtWidgets.QTableWidget.SingleSelection)
    out.setEditTriggers(QtWidgets.QTableWidget.NoEditTriggers)
    out.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    return out


def as_wide_as(out, column, letters):
    """Make a column of a table wide enough for this text and the edges of
    what stands in it. (A theme makes buttons and lists ask for more.)"""
    out.horizontalHeader().setSectionResizeMode(
        column, QtWidgets.QHeaderView.Fixed)
    out.setColumnWidth(column, out.fontMetrics().horizontalAdvance(
        letters + 7 * "x"))


def fit(out, least=1, most=6):
    """Make a table as high as its rows, from `least` to `most` of them."""
    count = out.rowCount()
    usual = out.verticalHeader().defaultSectionSize()
    rows = sum(out.rowHeight(k) for k in range(min(count, most))) \
        + usual * max(least - count, 0)
    out.setFixedHeight(out.horizontalHeader().sizeHint().height() + rows
                       + 2 * out.frameWidth() + 2)


def cell(text, hover=None):
    """One cell of text; a name that is cut off shows when hovered."""
    item = QtWidgets.QTableWidgetItem(text)
    item.setToolTip(text if hover is None else hover)
    return item


class Folded(QtWidgets.QWidget):
    """A part of a panel that is folded away under its name."""

    def __init__(self, title, content, hover, is_open=False):
        super().__init__()
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.content = content
        self.name = QtWidgets.QToolButton()
        self.name.setText(title)
        self.name.setToolTip(tip(hover))
        self.name.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.name.setAutoRaise(True)
        self.name.setCheckable(True)
        self.name.setStyleSheet(
            "QToolButton { border: none; background: transparent; }")
        self.name.toggled.connect(self._turn)
        column.addWidget(self.name)
        column.addWidget(content)
        self.name.setChecked(is_open)
        self._turn(is_open)

    def _turn(self, is_open):
        self.name.setArrowType(
            QtCore.Qt.DownArrow if is_open else QtCore.Qt.RightArrow)
        self.content.setVisible(is_open)
