"""How a curvature comb is drawn: teeth, the line over their tips, and a few
labels. It lives in the object's own scene graph, so it is hidden, shown
and placed with it, and nothing of it can be picked: the curve or surface
under it is."""

from freecad.GenSurf.ui.overlay import BLUE, RED, Drawing
from freecad.GenSurf.ui.view_provider import GSViewProvider

_TEETH = (0.35, 0.60, 0.92)
_TIPS = (0.95, 0.55, 0.10)
_TURNS = (0.10, 0.65, 0.35)


class CombViewProvider(GSViewProvider):
    drawing = None

    def __init__(self, vobj):
        super().__init__(vobj)
        self.draw()   # in place of another one: nothing else asks for it

    def updateData(self, obj, prop):
        if prop == "Shape":   # set last, also when a file is opened
            self.draw(obj)

    def _place(self):
        """Put the drawing where the object's own display modes are; a new
        object has none yet."""
        from pivy import coin   # first: FreeCAD hands out its nodes with it
        modes = self.vobj.SwitchNode.getChildren()
        if not modes.getLength():
            return
        self.drawing = Drawing()
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE
        for mode in modes:
            mode.insertChild(unpickable, 0)
            mode.addChild(self.drawing.root)

    def draw(self, obj=None):
        obj = obj or getattr(self.vobj, "Object", None)
        if obj is None or not hasattr(obj, "Labels"):
            return
        if self.drawing is None:
            self._place()
        if self.drawing is None:
            return
        drawing, teeth = self.drawing, obj.Teeth
        drawing.clear()
        if obj.Shape.isNull() or not teeth:
            return
        short = set(obj.CutShort)
        pairs = list(zip(teeth[::2], teeth[1::2]))
        drawing.lines([p for i, p in enumerate(pairs) if i not in short],
                      _TEETH)
        drawing.lines([p for i, p in enumerate(pairs) if i in short], RED)
        tips, at = [], 0
        for count in obj.Counts:
            tips.append([tip for _start, tip in pairs[at:at + count]])
            at += count
        drawing.lines(tips, _TIPS, 2.0)
        drawing.dots(obj.Turns, _TURNS)
        for place, text in zip(obj.Places, obj.Labels):
            drawing.label(place, text, BLUE)

    def dumps(self):
        return None
