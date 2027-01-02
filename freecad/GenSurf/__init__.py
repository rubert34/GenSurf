"""GenSurf, a generative surfacing workbench.

FreeCAD imports this at every start, so it does no work here: the tools
load when the workbench is first used, or when a file contains a GenSurf
feature. Everything except ``ui`` and ``init_gui`` works without FreeCAD's
window (freecadcmd, pytest).
"""

import os

__version__ = "0.36.1"

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
