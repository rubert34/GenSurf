"""Declarative task panels — one generic panel for every operator.

Two sections are generated from the feature class:
  * input slots (INPUT_SLOTS): label + read-only field + armable "Select"
    button; while armed, clicking geometry in the 3D view fills the slot.
    5-tuples (prop, label, expect, optional, multiple) support ordered
    multi-pick slots backed by App::PropertyLinkSubList.
  * parameters (PROPERTIES): spin boxes / checkboxes / combos for every
    non-link property, editing the object live with instant recompute.

``build_params_box`` / ``make_param_widget`` are shared with custom
panels (e.g. the Loft table panel).

OK keeps the feature, Apply recomputes, Cancel removes it if it was just
created.
"""

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from freecad.GenSurf.features import deleted
from freecad.GenSurf.features.base import GSFeature
from freecad.GenSurf.features.picks import meant, split_path
from freecad.GenSurf.features.pieces import pieces
from freecad.GenSurf.ui import look
from freecad.GenSurf.ui.also_here import AlsoHere
from freecad.GenSurf.ui.numbers import count_field, property_field, show
from freecad.GenSurf.ui.picking import (
    from_observer, kind_of, label_of, on_one_object)
from freecad.GenSurf.ui.qt_compat import is_apply, standard_buttons  # noqa: F401
from freecad.GenSurf.words import joined, mark, tr

#: what a kind of shape is called
KINDS = {"Vertex": mark("a point"), "Edge": mark("an edge"),
         "Wire": mark("a curve"),
         "Face": mark("a face"), "Shell": mark("a surface of several faces"),
         "Solid": mark("a solid"),
         "Compound": mark("an object of several parts"),
         "": mark("an object without a shape")}
#: what the panel says when nothing is left to pick
_DONE = mark("Everything needed is picked. Press OK to finish.")
_NOT_YET = mark(
    "Everything needed is picked, but there is no result yet: see above.")
_LENGTH_TYPES = ("App::PropertyDistance", "App::PropertyLength")


def error_text(err):
    """Message for the panel's hint line."""
    return look.sentence(getattr(err, "message", None) or str(err))


def issues_text(obj):
    """Errors and warnings of the feature's last recompute, one per
    line ("" when there are none, information notes left out)."""
    from freecad.GenSurf.features.base import ERROR, WARNING
    proxy = getattr(obj, "Proxy", None)
    issues = proxy.issues() if hasattr(proxy, "issues") else []
    return "\n".join(_told(proxy, i) for i in issues
                     if i.severity in (ERROR, WARNING))


def _told(proxy, issue):
    """An issue in words: the message, and the inputs at fault that it does
    not name itself, as the panel calls them."""
    text, titles = look.sentence(issue.message), _titles(proxy)
    names = dict.fromkeys(tr(titles.get(name)) or look.plain_label(name)
                          for name in issue.faulty_properties)
    missing = [name for name in names if name.lower() not in text.lower()]
    return tr("{} See: {}.", text, ", ".join(missing)) if missing else text


def _titles(proxy):
    """{property: what the panel calls it}, in short."""
    titles = {slot[0]: look.input_words(slot[1])[0].split(":")[0]
              for slot in _norm_slots(proxy)}
    titles.update(getattr(proxy, "LABELS", {}))
    return titles


def _norm_slots(proxy):
    """Yield (prop, label, expect, optional, multiple) from 3/4/5-tuples."""
    for spec in getattr(proxy, "INPUT_SLOTS", ()):
        prop, label, expect = spec[0], spec[1], spec[2]
        optional = spec[3] if len(spec) > 3 else False
        multiple = spec[4] if len(spec) > 4 else False
        yield prop, label, expect, optional, multiple


def choose(obj, name, value):
    """Set an option; a feature with a ``mode_chosen`` hook then adapts
    the values that depend on its mode, and one with an ``option_chosen``
    hook those that depend on any other option."""
    before = getattr(obj, name)
    setattr(obj, name, value)
    chosen = getattr(obj.Proxy, "option_chosen", None)
    if chosen is not None:
        chosen(obj, name, before)
    hook = getattr(obj.Proxy, "mode_chosen", None)
    if name == "Mode" and hook is not None:
        hook(obj)


def _toggles(obj, options, error_cb):
    """Several on/off options as buttons side by side."""
    holder, row = look.button_row()

    def switch(name, on):
        try:
            setattr(obj, name, on)
            obj.Document.recompute()
        except Exception as err:
            error_cb(error_text(err))
    for name, text in options:
        button = look.button(text, _doc(obj.Proxy, name), choice=True)
        button.setObjectName(name)
        button.setChecked(bool(getattr(obj, name)))
        button.toggled.connect(lambda on, n=name: switch(n, on))
        row.addWidget(button, 1)
    return holder


def _doc(proxy, name):
    """The hover text of an input or option."""
    return next((spec[3] for spec in proxy.PROPERTIES if spec[1] == name),
                "")


def _buttons(obj, name, chosen):
    """A choice between few values, as buttons side by side."""
    holder, row = look.button_row()
    group = QtWidgets.QButtonGroup(holder)
    group.setExclusive(True)
    for value in obj.getEnumerationsOfProperty(name) or []:
        button = look.button(look.said(value), "",
                             lambda v=value: chosen(v), choice=True)
        button.setChecked(value == getattr(obj, name))
        group.addButton(button)
        row.addWidget(button, 1)
    return holder


def _with_sign(field, texts, signed):
    """A number field with a button for what each sign does, such as
    Extend and Shorten. signed() is the value now; the buttons follow it,
    and turn it round."""
    holder, row = look.button_row()
    row.addWidget(field)
    group = QtWidgets.QButtonGroup(holder)
    buttons = [look.button(text, "", choice=True) for text in texts]

    def follow(*_):
        buttons[signed() < 0.0].setChecked(True)

    def turn(negative):
        value = signed()
        if (value < 0.0) != negative:
            field.setProperty("rawValue", -value)
        follow()   # a formula keeps its own sign
    for negative, button in enumerate(buttons):
        button.clicked.connect(lambda _=False, n=bool(negative): turn(n))
        group.addButton(button)
        row.addWidget(button)
    row.addStretch()
    follow()
    field.valueChanged.connect(follow)
    return holder


def make_param_widget(obj, ptype, name, error_cb, changed=None):
    """One live-editing widget for a feature property, or None."""

    def commit(setter):
        def _apply(*args):
            try:
                setter(*args)
                obj.Document.recompute()
            except Exception as err:
                error_cb(error_text(err))
            if changed is not None:
                changed(name)
        return _apply

    def number(path, value, setter, **limits):
        def entered(number):
            if number is not None:  # else a formula sets it
                setter(number)
        field = property_field(obj, path, value, commit(entered), **limits)
        field.setMaximumWidth(120)
        return field

    if ptype in _LENGTH_TYPES:
        field = number(name, getattr(obj, name),
                       lambda v: setattr(obj, name, f"{v} mm"),
                       lowest=0.0 if ptype == "App::PropertyLength" else -1e9)
        signs = getattr(obj.Proxy, "SIGNS", {}).get(name)
        return _with_sign(field, signs, lambda: getattr(obj, name).Value) \
            if signs else field

    if ptype == "App::PropertyAngle":
        return number(name, getattr(obj, name),
                      lambda v: setattr(obj, name, f"{v} deg"),
                      lowest=-3600.0, highest=3600.0, step=5.0)

    if ptype == "App::PropertyFloat":
        return number(name, float(getattr(obj, name)),
                      lambda v: setattr(obj, name, v), step=0.1)

    if ptype in ("App::PropertyInteger", "App::PropertyPercent"):
        def count(number):
            if number is not None:
                setattr(obj, name, number)
        field = count_field(obj, name, commit(count))
        if ptype == "App::PropertyPercent":
            field.setRange(0, 100)
            field.setSingleStep(5)
            field.setSuffix(" %")
        field.setMaximumWidth(120)
        return field

    if ptype == "App::PropertyBool":
        cb = QtWidgets.QCheckBox()
        cb.setChecked(bool(getattr(obj, name)))
        cb.toggled.connect(commit(lambda v: setattr(obj, name, v)))
        return cb

    if ptype == "App::PropertyEnumeration":
        values = obj.getEnumerationsOfProperty(name) or []
        if name in getattr(obj.Proxy, "SEGMENTED", ()) or \
                look.as_buttons(values):
            return _buttons(obj, name, commit(
                lambda v: choose(obj, name, v)))
        combo = QtWidgets.QComboBox()
        combo.addItems([look.said(value) for value in values])
        combo.setCurrentIndex(values.index(getattr(obj, name)))
        combo.currentIndexChanged.connect(
            commit(lambda number: choose(obj, name, values[number])))
        return combo

    if ptype == "App::PropertyVector":
        holder = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)

        def setter(axis, value):
            vector = App.Vector(getattr(obj, name))
            setattr(vector, axis, value)
            setattr(obj, name, vector)
        row.setSpacing(4)
        for axis in "xyz":
            row.addWidget(QtWidgets.QLabel(axis.upper()))
            field = number(f"{name}.{axis}",
                           float(getattr(getattr(obj, name), axis)),
                           lambda v, a=axis: setter(a, v))
            field.setMaximumWidth(74)
            row.addWidget(field, 1)
        row.addStretch()
        return holder

    return None  # unsupported types stay in the Property View only


def unused(obj):
    """Names of the inputs and options that have no effect at the moment:
    a feature may say so with an ``unused`` hook, and the panel then hides
    them."""
    hook = getattr(obj.Proxy, "unused", None)
    return hook(obj) if hook is not None else set()


def build_params_box(obj, skip_names, error_cb, changed=None,
                     title=None):
    """Parameter group box for every non-link property of a feature.
    Shared by the declarative panel and custom (table) panels.
    changed(name) is called after an option was changed here."""
    rows, lengths = [], {}
    toggles = {option[0]: row for row in getattr(obj.Proxy, "TOGGLES", ())
               for option in row[2]}
    labels = dict(getattr(obj.Proxy, "LABELS", {}))
    for ptype, name, _group, doc, _default in \
            getattr(obj.Proxy, "PROPERTIES", ()):
        if name in skip_names or not hasattr(obj, name) or \
                name in getattr(obj.Proxy, "RESULTS", ()):
            continue
        if ptype.startswith("App::PropertyLink") or ptype.endswith("List"):
            continue
        if name in toggles:
            label, doc, options = toggles[name]
            if name == options[0][0]:  # the row stands for all of them
                labels[name] = label
                rows.append((name, doc, _toggles(obj, options, error_cb)))
            continue
        w = make_param_widget(obj, ptype, name, error_cb, changed)
        if w is not None:
            rows.append((name, doc, w))
            if ptype in _LENGTH_TYPES:
                lengths[name] = w
    if not rows:
        return None

    def show_lengths(*_):
        for name, spin in lengths.items():
            show(spin, getattr(obj, name))
    box = QtWidgets.QGroupBox(tr("Parameters") if title is None else title)
    form = look.narrow(QtWidgets.QFormLayout(box))
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
    for name, doc, w in rows:
        form.addRow(tr(labels.get(name)) or look.plain_label(name), w)
        doc = look.tip(doc, obj.getEnumerationsOfProperty(name) or ()
                       if name in obj.Proxy.ENUMS else ())
        for part in (w, form.labelForField(w)):
            part.setToolTip(doc)

    def hide_unused():
        names = unused(obj)
        for name, _doc, w in rows:
            form.setRowVisible(w, name not in names)
        box.in_use = any(name not in names for name, _doc, _w in rows)

    def show_values():
        for name, _doc, w in rows:
            if w.property("rawValue") is not None or isinstance(
                    w, QtWidgets.QAbstractSpinBox):
                show(w, getattr(obj, name))

    box.hide_unused, box.show_lengths = hide_unused, show_lengths
    box.show_values = show_values
    def rename(name, text):
        """Call an option something else, as another one is now."""
        for known, _doc, w in rows:
            if known == name:
                form.labelForField(w).setText(text)

    box.rename = rename
    hide_unused()
    return box


class Panel:
    """What every GenSurf panel does when it opens and closes.

    The whole session is one undo step, so that Cancel takes back a new
    feature, or every change made to an existing one. The step is opened by
    whoever opens the panel (``view_provider.open_feature_dialog``)."""

    shown = None   # the one that is open
    also = None    # what else is where something was clicked

    def holds(self, _picked, _sub):
        """Has the input that waits for picks this one already?"""
        return False

    def waiting(self):
        """The part of the panel that the next pick fills."""
        return self.hint

    def start(self):
        """The panel is about to be shown: listen to picks."""
        Gui.Selection.clearSelection()
        self.also = AlsoHere(self)   # it hands the picks on to this panel
        Panel.shown = self

    def _cleanup(self):
        """Undo start(), even if it only ran in part."""
        if self.also is not None:
            self.also.remove()
        self.also = Panel.shown = None

    def _recompute(self):
        self.obj.Document.recompute()

    def _finish_typing(self):
        """A number typed but not entered yet counts too: a click on a
        button does not leave the field on every system."""
        field = self.form.focusWidget()
        if field is not None:
            QtWidgets.QApplication.sendEvent(
                field, QtGui.QFocusEvent(QtCore.QEvent.FocusOut))

    def getStandardButtons(self):
        return standard_buttons()

    def clicked(self, button):
        if is_apply(button):
            self._finish_typing()
            self._recompute()

    def accept(self):
        self._finish_typing()
        self._cleanup()
        deleted.forget(self.obj)   # OK: go on without what was deleted
        self._recompute()
        self._confirmed()
        self.obj.Document.commitTransaction()
        Gui.Control.closeDialog()
        return True

    def _confirmed(self):
        """What else OK does."""

    def reject(self):
        self._cleanup()
        doc = self.obj.Document
        doc.abortTransaction()
        doc.recompute()
        Gui.Control.closeDialog()
        return True


class FeatureTaskPanel(Panel):
    def __init__(self, obj, created=False):
        self.obj = obj
        self.created = created
        self.slots = list(_norm_slots(obj.Proxy))
        self.armed = None
        self._widgets = {}
        self._boxes = {}
        self._clears = {}

        self.form, layout = look.panel_form(obj)
        first = set(getattr(obj.Proxy, "FIRST", ()))
        folded = set(getattr(obj.Proxy, "ADVANCED", ()))
        # what comes first decides what comes below it
        self._choice = self._options(first, tr("Definition"))
        if self._choice is not None:
            layout.addWidget(self._choice)

        for prop, _label, _expect, _optional, _multiple in self.slots:
            box = QtWidgets.QGroupBox()
            box.setToolTip(look.tip(_doc(obj.Proxy, prop)))
            row = look.narrow(QtWidgets.QHBoxLayout(box))
            field = QtWidgets.QLineEdit()
            field.setReadOnly(True)
            row.addWidget(field)
            btn = look.button(
                tr("Select"),
                tr("Then click it in the 3D view or in the model tree"),
                lambda p=prop: self._arm(p),
                              choice=True)
            buttons = [btn]
            self._clears[prop] = look.button(
                tr("Clear"), tr("Take out what was picked"),
                lambda p=prop: self._clear(p))
            buttons.append(self._clears[prop])
            look.same_width(buttons)
            for each in buttons:
                row.addWidget(each)
            layout.addWidget(box)
            self._widgets[prop] = (field, btn)
            self._boxes[prop] = box
            self._show_pick(prop)

        self._add_rows(layout)

        self.hint = QtWidgets.QLabel("")
        self.hint.setWordWrap(True)

        self._params = self._options(
            {spec[1] for spec in obj.Proxy.PROPERTIES}
            - {s[0] for s in self.slots} - first - folded, tr("Parameters"))
        if self._params is not None:
            layout.addWidget(self._params)
        self._advanced = self._options(folded, "")
        self._fold = None
        if self._advanced is not None:
            self._fold = look.Folded(
                tr("Advanced"), self._advanced,
                tr("Rarely needed: the usual values suit most shapes"),
                self._differs(folded))
            layout.addWidget(self._fold)

        self.notes = QtWidgets.QLabel("")
        self.notes.setWordWrap(True)
        layout.addWidget(self.notes)
        self.one_piece = look.button(
            tr("Keep one piece"), tr(
                "Press OK here, and go on with Nearest Piece to choose which "
                "piece to keep"), self._keep_one)
        self.another = look.button(
            "", tr(
                "Several results fit. The first one is the nearest to where "
                "the curves were clicked"), self._take_another)
        for each in (self.one_piece, self.another):
            each.setVisible(False)   # until there is something to choose
            layout.addWidget(each)
        layout.addWidget(self.hint)
        layout.addStretch()

        self._hide_unused()
        self._tell()
        self._arm_first_empty()

    def _options(self, names, title):
        """The box with these options; None if there are none."""
        return build_params_box(
            self.obj, {spec[1] for spec in self.obj.Proxy.PROPERTIES}
            - set(names), lambda m: self.hint.setText(m), self._changed,
            title)

    def _differs(self, names):
        """Is one of these options not as it is at first?"""
        proxy = self.obj.Proxy
        for _type, name, _group, _doc_text, usual in proxy.PROPERTIES:
            if name in names and hasattr(self.obj, name):
                value = getattr(self.obj, name)
                if name in proxy.ENUMS:
                    usual = proxy.ENUMS[name][0]
                elif hasattr(value, "Value"):
                    value, usual = value.Value, App.Units.Quantity(
                        usual or 0).Value
                if usual is not None and value != usual:
                    return True
        return False

    def _add_rows(self, layout):
        """Rows of its own that a panel puts below the inputs."""

    def _hide_unused(self):
        names = unused(self.obj)
        for prop, box in self._boxes.items():
            box.setVisible(prop not in names)
            self._show_pick(prop)   # a mode may call it something else
        for box, shown in ((self._choice, self._choice),
                           (self._params, self._params),
                           (self._advanced, self._fold)):
            if box is not None:
                box.hide_unused()
                shown.setVisible(box.in_use)

    def _tell(self):
        """What the last recompute measured, and what was wrong."""
        parts = (tr(getattr(self.obj.Proxy, "finding", "")),
                 issues_text(self.obj))
        text = "\n".join(part for part in parts if part)
        self.notes.setText(text)
        self.notes.setVisible(bool(text))
        self.one_piece.setVisible(self._in_pieces())
        count = getattr(self.obj.Proxy, "fitting", 0)
        self.another.setVisible(count > 1 and self.obj.isValid())
        self.another.setText(tr(
            "Another solution ({} of {})",
            getattr(self.obj.Proxy, "taken", 0) + 1, count))
        if self.hint.text() in (tr(_DONE), tr(_NOT_YET)):
            self._say_done()

    def _say_done(self):
        """Nothing is left to pick: is the result there too?"""
        self.hint.setText(tr(_DONE if self.obj.isValid() else _NOT_YET))

    def _in_pieces(self):
        """Is the result in several pieces, where one may be meant?"""
        obj = self.obj
        return getattr(obj.Proxy, "SEVERAL", False) and obj.isValid() and \
            not obj.Shape.isNull() and len(pieces(obj.Shape)) > 1

    def _take_another(self):
        self.obj.Proxy.another(self.obj)
        self._recompute()
        self._tell()

    def _keep_one(self):
        """OK, and then Nearest Piece with this result."""
        obj = self.obj
        self.accept()
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(obj)
        # the panel has to be gone before the next one opens
        QtCore.QTimer.singleShot(
            0, lambda: Gui.runCommand("GenSurf_NearestPiece"))

    def _changed(self, name):
        """An option was changed: other inputs may matter now."""
        self._tell()
        if name == "Mode" and self._params is not None:
            self._params.show_lengths()   # a mode may bring its own
        elif hasattr(self.obj.Proxy, "option_chosen"):
            self._show_values()
        before = {p for p, box in self._boxes.items() if not box.isHidden()}
        self._hide_unused()
        after = {p for p, box in self._boxes.items() if not box.isHidden()}
        if before != after:
            self._arm_first_empty()

    # -- slot management --------------------------------------------------

    def _is_multi(self, prop):
        return next(m for p, _l, _e, _o, m in self.slots if p == prop)

    def _names(self, prop):
        """What was picked for an input, by name."""
        link = getattr(self.obj, prop, None)
        links = link if isinstance(link, list) else [link] if link else []
        return [label_of(linked, sub) for linked, subs in links
                for sub in subs or ("",)]

    def _words(self, prop):
        """(title, what the empty field says) of an input; a feature can
        call it after its mode with a ``called`` hook."""
        label = next(lbl for p, lbl, _e, _o, _m in self.slots if p == prop)
        called = getattr(self.obj.Proxy, "called", None)
        return look.input_words(called(self.obj, prop) or label
                                if called is not None else label)

    def _show_pick(self, prop):
        """The title of an input and what was picked for it."""
        field, _btn = self._widgets[prop]
        names, (title, empty) = self._names(prop), self._words(prop)
        self._boxes[prop].setTitle(title)
        field.setText(names[0] if len(names) == 1 else
                      tr("{} picked", len(names)) if names else "")
        field.setPlaceholderText(empty)
        field.setToolTip("\n".join(names) or look.tip(empty))
        optional, multiple = next(s[3:] for s in self.slots if s[0] == prop)
        self._clears[prop].setVisible(bool(empty or optional or multiple))

    def _clear(self, prop):
        """Take out what was picked for an input."""
        Gui.Selection.clearSelection()  # so that the same can be picked again
        setattr(self.obj, prop, [] if self._is_multi(prop)
                and not on_one_object(self.obj, prop) else None)
        self._show_pick(prop)
        self.obj.Document.recompute()
        self._tell()
        self._hide_unused()
        self._arm(prop)

    def _show_values(self):
        for box in (self._params, self._advanced):
            if box is not None:
                box.show_values()

    def _arm(self, prop):
        self.armed = prop
        for p, (field, btn) in self._widgets.items():
            btn.setChecked(p == prop)
        title, _empty = self._words(prop)
        said = next(label for p, label, *_rest in self.slots if p == prop)
        self.hint.setText(
            f"{title}." if "click" in said else
            tr("{}. Click them one after the other in the 3D view or in the "
               "model tree.", title) if self._is_multi(prop) else
            tr("{}. Click it in the 3D view or in the model tree.", title))

    def _arm_first_empty(self):
        hidden, proxy = unused(self.obj), self.obj.Proxy
        needed = {s[0] for s in self.slots if not s[3]}
        if type(proxy).required is not GSFeature.required:
            needed = set(proxy.required(self.obj))   # as the mode is
        for prop, _label, _expect, _optional, _m in self.slots:
            if prop not in hidden and prop in needed and \
                    not getattr(self.obj, prop, None):
                self._arm(prop)
                return
        self.armed = None
        for _field, btn in self._widgets.values():
            btn.setChecked(False)
        self._say_done()

    def _clicked_again(self):
        """Something picked before was clicked at another place."""
        Gui.Selection.clearSelection()   # so that it can be clicked again
        self._show_values()
        self.obj.Document.recompute()
        self._tell()

    def _arm_next_after(self, prop):
        """Sequential picking: after filling a slot, arm the
        NEXT empty slot in declaration order — optional ones included,
        so Curve 1 -> Support 1 -> Curve 2 -> Support 2 flows without
        touching the dialog."""
        names = [s[0] for s in self.slots]
        try:
            start = names.index(prop) + 1
        except ValueError:
            start = 0
        hidden = unused(self.obj)
        for p in names[start:]:
            if p not in hidden and not getattr(self.obj, p, None):
                self._arm(p)
                return
        self._arm_first_empty()  # nothing later: fall back to required

    def waiting(self):
        return self._boxes.get(self.armed, self.hint)

    def holds(self, picked, sub):
        if self.armed is None or not self._is_multi(self.armed):
            return False
        link = getattr(self.obj, self.armed) or []
        return any(linked is picked and sub in (subs or ("",))
                   for linked, subs in
                   (link if isinstance(link, list) else [link]))

    # -- FreeCAD selection observer callback -------------------------------

    def addSelection(self, doc_name, obj_name, sub, pos):
        if self.armed is None:
            return
        picked, sub = from_observer(doc_name, obj_name, sub)
        if picked is None or picked is self.obj:
            return
        expect = next(e for p, _l, e, _o, _m in self.slots
                      if p == self.armed)
        if sub and expect:
            kind = kind_of(picked, sub)
            if kind not in expect:
                self.hint.setText(
                    tr("That is {}. Needed here: {}.", KINDS.get(kind, kind),
                       joined(" or ", (KINDS[k] for k in expect))))
                return
        sub = meant(self.obj.Proxy, self.armed, picked, sub)
        try:
            clicked = getattr(self.obj.Proxy, "picked_at", None)
            if clicked is not None and clicked(self.obj, self.armed, picked,
                                               sub, pos):
                self._clicked_again()
                return
            if self._is_multi(self.armed) and \
                    on_one_object(self.obj, self.armed):
                before = getattr(self.obj, self.armed)
                subs = list(before[1]) if before and before[0] is picked \
                    else []  # a pick on another object starts again
                setattr(self.obj, self.armed,
                        (picked, subs + [sub] if sub not in subs else subs))
            elif self._is_multi(self.armed):
                current = [(o, list(ss))
                           for o, ss in (getattr(self.obj, self.armed)
                                         or [])]
                if any(o is picked and sub in (ss or [""])
                       for o, ss in current):
                    self.hint.setText(
                        tr("{} is picked already.", label_of(picked, sub)))
                    return
                current.append((picked, [sub] if sub else [""]))
                setattr(self.obj, self.armed, current)
            else:
                setattr(self.obj, self.armed,
                        (picked, [sub] if sub else []))
        except Exception as err:
            self.hint.setText(error_text(err))
            return
        self._show_pick(self.armed)
        self.obj.Proxy.filled(self.obj, self.armed)
        if clicked is not None:
            Gui.Selection.clearSelection()   # to be clicked again
        self._show_values()
        self.obj.Document.recompute()  # live preview
        self._tell()
        self._hide_unused()
        if not self._is_multi(self.armed):
            self._arm_next_after(self.armed)  # multi slots stay armed

    # -- dialog lifecycle --------------------------------------------------

    def clicked(self, button):
        super().clicked(button)
        if is_apply(button):
            self._tell()
            self._arm_first_empty()

    def _confirmed(self):
        """Inputs consumed by the operator disappear
        when the result is confirmed (declared per feature via
        HIDE_INPUTS; e.g. Split hides the split element, not the
        cutter)."""
        shape = getattr(self.obj, "Shape", None)
        if shape is None or shape.isNull():
            return  # nothing built: leave the scene untouched
        for prop in self.obj.Proxy.hides(self.obj):
            link = getattr(self.obj, prop, None)
            if not link:
                continue
            entries = link if isinstance(link, list) else [link]
            borders = prop in getattr(self.obj.Proxy, "BORDERS", ())
            for entry in entries:
                linked = entry[0] if isinstance(entry, tuple) else entry
                if borders and any(split_path(s)[1] for s in entry[1]):
                    continue   # the rest of it is still needed
                vo = getattr(linked, "ViewObject", None)
                if vo is not None:
                    vo.Visibility = False
