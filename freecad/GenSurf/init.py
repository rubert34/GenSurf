"""FreeCAD imports this at every start, with or without its window.

It loads the former names only, not the tools behind them: a file may
only load code that an addon has made known at start-up, or that lies in
FreeCAD's own addon folder, which is not so when GenSurf is linked there
from elsewhere.
"""

import gensurf  # noqa: F401
