# Translations

The names and hints of the tools, toolbars and menus can be translated;
the texts inside the panels are not marked yet.

To add a language, for example German, with Qt's `lupdate` and `lrelease`,
from the top folder of the repository:

```
lupdate freecad/GenSurf/ui/commands.py freecad/GenSurf/init_gui.py -ts freecad/GenSurf/resources/translations/GenSurf_de.ts
lrelease freecad/GenSurf/resources/translations/GenSurf_de.ts
```

Translate the `.ts` file with Qt Linguist between the two steps, and add
both files. FreeCAD loads `GenSurf_<language>.qm` from here by itself.
