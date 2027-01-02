"""The texts GenSurf shows: put together, and collected for translators."""

import ast
import copy
import string
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freecad.GenSurf import words
from freecad.GenSurf.words import Words, joined, tr

ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "freecad" / "GenSurf"


@pytest.fixture
def dutch(monkeypatch):
    """A few words of another language."""
    said = {
        "{} is {:.1f} mm away": "op {1:.1f} mm van {0}", "rail {}": "lijn {}",
        "the point": "het punt",
        ", and it ends there": ", en het eindigt daar",
        "first": "eerste"}
    monkeypatch.setattr(words, "App", SimpleNamespace(Qt=SimpleNamespace(
        translate=lambda context, text: said.get(text, text))))


def test_words_are_the_english_text():
    text = Words("{} is {:.1f} mm away", "the point", 2.34)
    assert text == "the point is 2.3 mm away" and isinstance(text, str)
    assert text + "." == "the point is 2.3 mm away."
    assert "Here " + text == "Here the point is 2.3 mm away"
    assert copy.deepcopy(text) == text
    assert joined(", ", [text, "x"]) == "the point is 2.3 mm away, x"
    assert joined(", ", []) == ""
    assert Words("100 {{}}", ) == "100 {{}}"


def test_said_in_another_language(dutch):
    text = Words("{} is {:.1f} mm away", Words("rail {}", 2), 2.34)
    assert tr(text) == "op 2.3 mm van lijn 2"
    assert tr(text + ", and it ends there") == \
        "op 2.3 mm van lijn 2, en het eindigt daar"
    assert tr(joined("\n", [text, "first"])) == "op 2.3 mm van lijn 2\neerste"
    assert tr("rail {}", 7) == "lijn 7"
    assert tr("not known") == "not known"
    assert tr(Words("{} {{x}}", "the point")) == "het punt {x}"
    assert tr(None) == tr("") == ""


def test_messages_remember_how_they_were_put_together(dutch):
    from freecad.GenSurf.features.base import GenSurfError
    from freecad.GenSurf.ui import look
    err = GenSurfError("far", Words("{} is {:.1f} mm away", "the point", 1))
    assert str(err) == "the point is 1.0 mm away"
    assert look.sentence(err.message) == "Op 1.0 mm van het punt."


def _calls(name):
    for path in sorted(CODE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and node.args and \
                    getattr(node.func, "id", "") == name:
                yield f"{path.name}:{node.lineno}", node


def _patterns(node):
    if isinstance(node, ast.IfExp):
        return _patterns(node.body) + _patterns(node.orelse)
    return [node.value] if isinstance(node, ast.Constant) else []


@pytest.mark.parametrize("name", ["Words", "tr"])
def test_every_place_in_a_text_has_its_value(name):
    """A value too few is only noticed when the message is needed."""
    wrong = []
    for where, node in _calls(name):
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            continue
        for pattern in _patterns(node.args[0]):
            places = sum(1 + (spec or "").count("{}") for _t, place, spec, _c
                         in string.Formatter().parse(pattern)
                         if place is not None)
            if places != len(node.args) - 1:
                wrong.append(f"{where} {pattern!r}")
    assert not wrong


def test_no_name_hides_another():
    """Two things of one name in a module: the later one is called."""
    twice = []
    for path in sorted(CODE.rglob("*.py")):
        seen = set()
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            names = [a.asname or a.name for a in node.names] if isinstance(
                node, (ast.Import, ast.ImportFrom)) else [
                    getattr(node, "name", None)]
            twice += [f"{path.name}:{node.lineno} {name}" for name in names
                      if name in seen]
            seen.update(filter(None, names))
    assert not twice


def test_the_list_for_translators_is_up_to_date():
    """If this fails: freecadcmd tools/texts.py"""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import texts
    finally:
        sys.path.pop(0)
    found = texts.texts()
    listed = set()
    path = texts.FOLDER / "GenSurf.ts"
    for group in texts.ElementTree.parse(path).getroot():
        listed |= {(group.findtext("name"), entry.findtext("source"))
                   for entry in group.iter("message")}
    assert listed == set(found)


def test_what_is_translated_stays(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import texts
    finally:
        sys.path.pop(0)
    path = tmp_path / "GenSurf_nl.ts"
    found = {("GenSurf", "a < b & {}"): "x.py", ("GenSurf", "new"): "x.py"}
    path.write_text(texts.as_ts(found, "nl", {
        ("GenSurf", "a < b & {}"): ("{} & b > a", None)}), encoding="utf-8")
    assert texts.known(path) == {
        ("GenSurf", "a < b & {}"): ("{} & b > a", None)}
