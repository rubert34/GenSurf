"""The buttons of a task panel. Imports PySide only, so the headless tests
can check it."""

from PySide import QtWidgets


def standard_buttons():
    """OK / Apply / Cancel, as the integer FreeCAD's task dialog expects."""
    box = QtWidgets.QDialogButtonBox
    return (box.Ok | box.Apply | box.Cancel).value


def cancel_button():
    """Cancel alone."""
    return QtWidgets.QDialogButtonBox.Cancel.value


def is_apply(button):
    """True when the task dialog's clicked() reports the Apply button; it
    may come as a plain integer."""
    return getattr(button, "value", button) == \
        QtWidgets.QDialogButtonBox.Apply.value
