# Translations

`GenSurf.ts` holds every text that GenSurf shows: the names and hints of the
tools, and the titles, options, hover texts and messages in the panels. What
it writes into files and into the report view stays English.

To add a language, for example German:

1. Copy `GenSurf.ts` to `GenSurf_de.ts` and translate it with Qt Linguist.
   `{}` and `{:.3g}` stand for values: keep them, in the same order. To
   change the order, number all of them: `{1} ... {0:.3g}`.
2. Turn it into the file that FreeCAD reads, with Qt's `lrelease`:
   `lrelease GenSurf_de.ts`
3. Add both files. FreeCAD loads `GenSurf_de.qm` from here by itself.

After a change in the texts, `freecadcmd tools/texts.py` writes `GenSurf.ts`
again and brings every language up to date. A test fails until that is done.
