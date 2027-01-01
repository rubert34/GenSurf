"""Number fields: FreeCAD's own, so they take units ("1 in"), sums and
formulas (the f(x) button), and show the user's units.

A value counts once it is entered (Enter, Tab, arrows or a click
elsewhere), not at every key, because each change rebuilds the feature.
"""

import FreeCAD as App
import FreeCADGui as Gui

_FINEST = 6  # decimals


def _decimals(value):
    """Enough decimals to show the value as it was typed."""
    usual = App.ParamGet(
        "User parameter:BaseApp/Preferences/Units").GetInt("Decimals", 2)
    for count in range(usual, _FINEST + 1):
        if abs(round(value, count) - value) <= 1e-7 * max(1.0, abs(value)):
            return count
    return max(usual, 4)


def show(field, value):
    """Show a value (number or quantity) without telling anyone."""
    blocked = field.blockSignals(True)
    field.setProperty("decimals", _decimals(getattr(value, "Value", value)))
    field.setProperty("value" if hasattr(value, "Value") else "rawValue",
                      value)
    field.blockSignals(blocked)


def _nothing(*_):
    pass


def _field(kind):
    """One of FreeCAD's own number fields. Once anything has listed the
    widgets of a panel, as other add-ons do, a field made after it was
    closed can come to lie in the same place in memory and take over its
    dead signals. Then another one is made, in another place."""
    dead = []
    while True:
        field = Gui.UiLoader().createWidget(kind)
        try:
            field.valueChanged.connect(_nothing)
        except RuntimeError:
            dead.append(field)
            if len(dead) > 50:
                raise
        else:
            field.valueChanged.disconnect(_nothing)
            return field


def number_field(value, changed, lowest=-1e9, highest=1e9, step=1.0):
    """A field showing `value`, a number or a quantity; `changed(number)`
    is called with each new value, in mm or degrees if it has a unit."""
    field = _field("Gui::QuantitySpinBox")
    field.setProperty("keyboardTracking", False)
    if hasattr(value, "Value"):
        field.setProperty("unit", "deg" if value.Unit.Type == "Angle"
                          else "mm")
    field.setProperty("minimum", lowest)
    field.setProperty("maximum", highest)
    field.setProperty("singleStep", step)
    show(field, value)

    def entered(quantity):
        field.setProperty("decimals", _decimals(quantity.Value))
        changed(quantity.Value)
    field.valueChanged.connect(entered)
    return field


def property_field(obj, path, value, changed, **limits):
    """number_field of a property ("Length", "Direction.x") that can also
    hold a formula. While it does, the formula sets the property and
    `changed(None)` only asks for a rebuild."""
    def entered(number):
        changed(None if binding.hasExpression() else number)
    field = number_field(value, entered, **limits)
    binding = Gui.ExpressionBinding(field)
    binding.bind(obj, path)
    return field


def count_field(obj, name, changed, highest=100000):
    """The same for a whole number."""
    def entered(number):
        changed(None if binding.hasExpression() else number)
    field = _field("Gui::IntSpinBox")
    field.setKeyboardTracking(False)
    field.setRange(0, highest)
    field.setValue(int(getattr(obj, name)))
    binding = Gui.ExpressionBinding(field)
    binding.bind(obj, name)
    field.valueChanged.connect(entered)
    return field
