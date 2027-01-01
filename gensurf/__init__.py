"""The old name of GenSurf's code, which moved to ``freecad.GenSurf`` in
0.35.

A FreeCAD file stores where the code of each of its features is. Files
saved by earlier versions name this package, or modules that have been
renamed since, so importing it makes every old name lead to the current
code. Macros that import ``gensurf`` keep working too. Nothing else uses
this package; FreeCAD loads it only when such a file or macro does.
"""

import sys

import FreeCAD as App

from freecad import GenSurf
from freecad.GenSurf import containers, features, migrations  # noqa: F401

if App.GuiUp:
    from freecad.GenSurf import ui  # noqa: F401
    from freecad.GenSurf.ui import view_provider  # noqa: F401

__version__ = GenSurf.__version__

for _name, _module in list(sys.modules.items()):
    if _name.startswith(GenSurf.__name__ + "."):
        sys.modules[__name__ + _name[len(GenSurf.__name__):]] = _module
migrations.install_legacy_modules()
