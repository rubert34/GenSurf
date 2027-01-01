"""The package as FreeCAD sees it: nothing heavy at start-up, and the
former name, ``gensurf``, still leads to the code from a fresh session."""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET

from conftest import ADDON_ROOT, FREECAD_LIB
from freecad import GenSurf
from freecad.GenSurf.features import FEATURES
from freecad.GenSurf.migrations import LEGACY_PROXIES

XML = "{https://wiki.freecad.org/Package_Metadata}"


def _fresh(code):
    """Run code in a Python of its own; what it prints."""
    path = os.pathsep.join([ADDON_ROOT, FREECAD_LIB])
    done = subprocess.run(
        [sys.executable, "-B", "-c", code], capture_output=True, text=True,
        env=dict(os.environ, PYTHONPATH=path), timeout=60)
    assert done.returncode == 0, done.stderr[-800:]
    return done.stdout.strip().splitlines()[-1]


def test_starting_freecad_loads_no_tools():
    assert _fresh(
        "import sys, FreeCAD, freecad.GenSurf, freecad.GenSurf.init\n"
        "print(sorted(n for n in sys.modules if n in ('Part', 'numpy') or "
        "n.startswith(('freecad.GenSurf.', 'gensurf'))))") == str(
            ["freecad.GenSurf.init", "freecad.GenSurf.migrations",
             "gensurf"])


def test_former_names_resolve_in_a_fresh_session():
    old = [(module, name) for module, classes in LEGACY_PROXIES.items()
           for name in classes]
    for feature_class in (entry["proxy"] for entry in FEATURES.values()):
        module = feature_class.__module__.replace(GenSurf.__name__,
                                                  "gensurf", 1)
        old.append((module, feature_class.__name__))
    assert len(old) > 45
    for first in (old[0], old[1], old[-1]):  # whichever comes first
        names = [first] + old
        assert _fresh(
            "import FreeCAD, freecad.GenSurf.init, importlib, sys\n"
            f"for m, c in {names!r}:\n"
            "    cls = getattr(importlib.import_module(m), c)\n"
            "    assert cls.__module__.startswith('freecad.GenSurf.'), m\n"
            "    now = sys.modules[cls.__module__]\n"
            "    assert now.__spec__.name == cls.__module__, m\n"
            "print('fine')") == "fine"


def test_macros_with_the_former_name():
    assert _fresh(
        "import FreeCAD, gensurf\n"
        "from freecad import GenSurf\n"
        "import freecad.GenSurf.features.loft as loft\n"
        "from gensurf.features import make_loft\n"
        "import gensurf.features.loft\n"
        "assert gensurf.features.loft is loft\n"
        "assert gensurf.__version__ == GenSurf.__version__\n"
        "print(make_loft.__module__)").startswith("freecad.GenSurf.")


def test_package_xml():
    root = ET.parse(os.path.join(ADDON_ROOT, "package.xml")).getroot()

    def text(tag):
        return root.findtext(XML + tag)
    assert text("version") == GenSurf.__version__
    assert text("freecadmin") == "26.3.0"  # three numbers, or it is invalid
    icons = [e.text for e in root.iter(XML + "icon")]
    assert len(icons) == 2 and root.find(XML + "icon") is not None
    for icon in icons:
        assert os.path.isfile(os.path.join(ADDON_ROOT, icon))
    (repository,) = [e for e in root.findall(XML + "url")
                     if e.get("type") == "repository"]
    assert repository.get("branch") == "main"
    assert [(e.get("type"), e.text) for e in root.findall(XML + "depend")] \
        == [("python", "numpy")]
