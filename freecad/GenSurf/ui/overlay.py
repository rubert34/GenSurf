"""Guide lines and labels that a task panel draws in the 3D view while it
is open. They belong to no object, cannot be picked and are never saved.
"""

import FreeCAD as App
import FreeCADGui as Gui

from freecad.GenSurf.words import tr

BLUE = (0.04, 0.44, 0.84)
RED = (0.82, 0.27, 0.24)
GREY = (0.55, 0.55, 0.55)


class Drawing:
    """Lines and labels under one node, which cannot be picked."""

    def __init__(self):
        from pivy import coin
        self.coin = coin
        self.root = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        self.content = coin.SoSeparator()
        for node in (pick, light, self.content):
            self.root.addChild(node)

    def _group(self, color, points):
        coin = self.coin
        group = coin.SoSeparator()
        paint = coin.SoBaseColor()
        paint.rgb = color
        places = coin.SoCoordinate3()
        places.point.setValues(0, len(points), [tuple(p) for p in points])
        group.addChild(paint)
        group.addChild(places)
        self.content.addChild(group)
        return group

    def clear(self):
        self.content.removeAllChildren()

    def lines(self, segments, color, width=1.0):
        """segments: lists of points, each a line through them"""
        if not segments:
            return
        coin = self.coin
        group = self._group(color, [p for s in segments for p in s])
        style = coin.SoDrawStyle()
        style.lineWidth = width
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(segments),
                                    [len(s) for s in segments])
        group.addChild(style)
        group.addChild(lines)

    def dots(self, points, color, size=6.0):
        if not points:
            return
        group = self._group(color, points)
        style = self.coin.SoDrawStyle()
        style.pointSize = size
        group.addChild(style)
        group.addChild(self.coin.SoPointSet())

    def label(self, point, text, color):
        """A dot with a few words next to it, in front of everything."""
        text = tr(text)
        coin = self.coin
        group = self._group(color, [point])
        style = coin.SoDrawStyle()
        style.pointSize = 9.0
        depth = coin.SoDepthBuffer()
        depth.test = False
        dot = coin.SoPointSet()
        place = coin.SoTranslation()
        place.translation.setValue(tuple(point))
        for node in (depth, style, dot, place, self._words(text, color)):
            group.addChild(node)

    def _words(self, text, color):
        """FreeCAD's own label, drawn with the interface font; the plain
        text of the 3D library is tiny where it finds no font."""
        kind = self.coin.SoType.fromName("SoFrameLabel")
        if kind.isBad() or not kind.canCreateInstance():
            words = self.coin.SoText2()
            words.string = "  " + text
            return words
        words = kind.createInstance()
        ratio = Gui.getMainWindow().devicePixelRatioF()
        for field, value in (
                ("string", f'"{text}"'), ("size", str(int(13 * ratio))),
                ("textColor", "1 1 1"), ("frame", "TRUE"),
                ("backgroundColor", " ".join(map(str, color)))):
            found = words.getField(field)
            if found is not None:
                found.set(value)
        return words


class Overlay(Drawing):
    """A drawing in the 3D view of a document, until it is removed."""

    def __init__(self, document):
        super().__init__()
        view = getattr(Gui.getDocument(document.Name), "ActiveView", None)
        self.scene = view.getSceneGraph() \
            if hasattr(view, "getSceneGraph") else None
        if self.scene is not None:
            self.scene.addChild(self.root)

    def remove(self):
        if self.scene is not None:
            self.scene.removeChild(self.root)
            self.scene = None


class Recomputed:
    """Calls back after each recompute of one document."""

    def __init__(self, document, callback):
        self.name, self.callback = document.Name, callback
        App.addDocumentObserver(self)

    def slotRecomputedDocument(self, doc):
        if doc.Name == self.name:
            self.callback()

    def remove(self):
        App.removeDocumentObserver(self)
