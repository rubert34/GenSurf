"""The old name of GenSurf's code, which moved to ``freecad.GenSurf`` in
0.35.

A FreeCAD file stores where the code of each of its features is. Files
saved by earlier versions name this package, or modules that have been
renamed since; here every old name leads to the current code. Macros that
import ``gensurf`` keep working too. Loading this package loads none of
the tools; they follow when one of the names is used.
"""

import importlib
import importlib.util
import sys
from importlib.machinery import ModuleSpec

from freecad.GenSurf import __version__, migrations  # noqa: F401

_CURRENT = "freecad.GenSurf"


class _FormerNames:
    """Finds the modules of ``gensurf`` where they are now."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        if not name.startswith(__name__ + "."):
            return None
        if name in migrations.LEGACY_PROXIES:
            return ModuleSpec(name, _FormerNames, origin=migrations.__file__)
        now = importlib.util.find_spec(_CURRENT + name[len(__name__):])
        if now is None:
            return None
        return ModuleSpec(name, _FormerNames, origin=now.origin)

    @staticmethod
    def create_module(spec):
        if spec.name in migrations.LEGACY_PROXIES:
            return migrations.alias_module(spec.name)
        module = importlib.import_module(
            _CURRENT + spec.name[len(__name__):])
        spec.loader_state = module.__spec__
        return module

    @staticmethod
    def exec_module(module):
        # the module has run under its current name, and keeps it
        if module.__spec__.loader_state is not None:
            module.__spec__ = module.__spec__.loader_state


def __getattr__(name):
    if name in ("containers", "features", "ui"):
        return importlib.import_module(f"{__name__}.{name}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


sys.meta_path.insert(0, _FormerNames)
