"""Collect every text GenSurf shows, for translators.

    freecadcmd tools/texts.py

writes ``resources/translations/GenSurf.ts`` and brings each
``GenSurf_<language>.ts`` beside it up to date: what is translated stays,
new texts are added, and texts that are gone are dropped. Qt's own lupdate
cannot do this, because most texts stand in the tables that the panels are
made from.
"""

import FreeCAD  # noqa: F401 - first: it clears what the script has so far

import ast
import re
import sys
from pathlib import Path
from xml.etree import ElementTree  # nosec B405 - only files of this folder
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CODE = ROOT / "freecad" / "GenSurf"
FOLDER = CODE / "resources" / "translations"

_SAYS = {"tr", "mark", "Words"}                 # the first argument is a text
_QT = {"translate", "QT_TRANSLATE_NOOP"}        # its context, and a text
_NO_TEXT = {"namedtuple", "addProperty", "getattr", "setattr", "hasattr",
            "PrintMessage", "PrintWarning", "PrintError", "PrintLog"}
_UNITS = {"mm", "deg", "R", "x"}


def _name(call):
    return getattr(call.func, "id", getattr(call.func, "attr", ""))


def _is_text(text):
    """Is there a word to translate, besides units and places for values?"""
    words = re.findall(r"[^\W\d_]+", re.sub(r"\{[^}]*\}", " ", text))
    return any(word not in _UNITS for word in words)


def _sentence(text):
    """Two words with a space between them."""
    return " " in text.strip() and _is_text(text) and \
        not re.fullmatch(r"[-\d.]+ \w+", text)


def _constants(node):
    """The texts a node can be: a constant, or either side of an "if"."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _constants(node.body)
        yield from _constants(node.orelse)


class _Code(ast.NodeVisitor):
    """The texts in one file. In the features, every sentence inside a
    function counts: it is a message, or a part of one."""

    def __init__(self, found, where, sentences):
        self.found, self.where, self.sentences = found, where, sentences
        self.inside = self.calls = False

    def add(self, text, context="GenSurf"):
        if _is_text(text):
            self.found.setdefault((context, text), self.where)

    def visit_FunctionDef(self, node):
        before, self.inside = self.inside, True
        self.calls = node.name == "called"  # what an input is called
        body = node.body[1:] if ast.get_docstring(node) else node.body
        for each in body:
            self.visit(each)
        self.inside, self.calls = before, False

    def visit_Call(self, node):
        name = _name(node)
        if name in _SAYS and node.args:
            for text in _constants(node.args[0]):
                self.add(text)
        elif name in _QT and len(node.args) > 1:
            context = next(_constants(node.args[0]), None)
            for text in _constants(node.args[1]):
                if context:
                    self.add(text, context)
            return
        if name not in _NO_TEXT:
            self.generic_visit(node)

    def visit_Assert(self, node):
        pass

    def visit_JoinedStr(self, node):
        pass

    def visit_Compare(self, node):
        pass

    def visit_Constant(self, node):
        if self.sentences and self.inside and \
                isinstance(node.value, str) and _sentence(node.value):
            for part in _input(node.value) if self.calls else (node.value,):
                self.add(part)


def _input(label):
    """The title of an input, and what its empty field says."""
    from freecad.GenSurf.ui import look
    title, rest = look.english_input(label)
    return str(title), *getattr(rest, "values", ())


def _tables(found):
    """The texts in the tables of the features, as the panels say them.
    Returns what only the files hold: values that are said otherwise."""
    from freecad.GenSurf.features import FEATURES  # all of them
    from freecad.GenSurf.ui import look

    hidden = {"Along the Rail"}   # a group of the property editor

    def add(text, where):
        for each in (text, *getattr(text, "values", ())):
            pattern = getattr(each, "pattern", each)
            if isinstance(pattern, str) and _is_text(pattern):
                found.setdefault(("GenSurf", pattern), where)

    for entry in FEATURES.values():
        cls = entry["proxy"]
        where = "features/" + cls.__module__.rsplit(".", 1)[1] + ".py"
        inputs = {slot[0]: slot[1] for slot in cls.INPUT_SLOTS}
        labels = dict(getattr(cls, "LABELS", {}))
        for label in inputs.values():
            title, rest = look.english_input(label)
            add(title, where)
            add(rest, where)
            add(title.split(" (")[0].split(":")[0], where)
        toggles = {}
        for label, hover, options in getattr(cls, "TOGGLES", ()):
            toggles.update(options)
            add(label, where)
            add(hover, where)
        for text in (*toggles.values(), *labels.values(), *(
                text for pair in getattr(cls, "SIGNS", {}).values()
                for text in pair)):
            add(text, where)
        for kind, name, _group, hover, _usual in cls.PROPERTIES:
            if name in getattr(cls, "RESULTS", ()):
                continue
            values = cls.ENUMS.get(name, ())
            add(look.english_tip(hover, values), where)
            for value in values:
                add(look.english_value(value), where)
                if look.english_value(value) != value:
                    hidden.add(value)
            if name not in labels and name not in inputs and \
                    name not in toggles and not kind.startswith(
                        "App::PropertyLink") and \
                    not kind.endswith("List"):
                add(look.english_label(name), where)
    return hidden


def texts():
    """{(context, English text): the file it is in}"""
    found = {}
    hidden = _tables(found)
    for path in sorted(CODE.rglob("*.py")):
        where = path.relative_to(CODE).as_posix()
        _Code(found, where, path.parent.name in ("features", "containers")
              ).visit(ast.parse(path.read_text(encoding="utf-8")))
    return {key: where for key, where in found.items()
            if key[1] not in hidden}


def known(path):
    """{(context, English text): translation} of a file."""
    out = {}
    if path.exists():
        for group in ElementTree.parse(path).getroot():  # nosec B314
            for entry in group.iter("message"):
                said = entry.find("translation")
                if said is not None and said.text:
                    out[group.findtext("name"), entry.findtext("source")] = \
                        said.text, said.get("type")
    return out


def as_ts(found, language="", said=None):
    """The content of a .ts file, which Qt Linguist opens."""
    said = said or {}
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<!DOCTYPE TS>",
             '<TS version="2.1" sourcelanguage="en"'
             + (f' language="{language}">' if language else ">")]
    for context in sorted({context for context, _text in found}):
        lines += ["<context>", f"    <name>{escape(context)}</name>"]
        for (own, text), where in sorted(
                found.items(), key=lambda item: (item[1], item[0][1])):
            if own != context:
                continue
            words, state = said.get((own, text), ("", "unfinished"))
            state = f' type="{state}"' if state else ""
            lines += [
                "    <message>",
                f'        <location filename="../../{where}"/>',
                f"        <source>{escape(text)}</source>",
                f"        <translation{state}>{escape(words)}</translation>",
                "    </message>"]
        lines.append("</context>")
    return "\n".join(lines + ["</TS>", ""])


def main():
    found = texts()
    FOLDER.joinpath("GenSurf.ts").write_text(as_ts(found), encoding="utf-8")
    print(f"{len(found)} texts")
    for path in sorted(FOLDER.glob("GenSurf_*.ts")):
        said = {key: value for key, value in known(path).items()
                if key in found}
        path.write_text(as_ts(found, path.stem.split("_", 1)[1], said),
                        encoding="utf-8")
        print(f"{path.name}: {len(said)} translated")


# freecadcmd imports the script, as a check of the panels does
if __name__ == "__main__" or sys.argv[-1].endswith("texts.py"):
    main()
