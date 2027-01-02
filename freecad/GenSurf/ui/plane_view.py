"""How a datum plane is drawn: always as large on the screen, and seen
through, like the planes of an origin. FreeCAD's setting for those counts
here too (Preferences > Display > 3D View)."""

import numpy as np

import FreeCAD as App
import FreeCADGui as Gui

from freecad.GenSurf.ui.view_provider import GSViewProvider

_SEEN_THROUGH = 75            # percent
_FILL = (0.35, 0.60, 0.92)
_BORDER = (0.16, 0.38, 0.70)


def _half():
    """From the middle of a plane to a side, in pixels."""
    view = App.ParamGet("User parameter:BaseApp/Preferences/View")
    return max(view.GetFloat("DatumPlaneSize", 40.0) *
               view.GetFloat("DatumScale", 100.0) / 100.0, 5.0)


def _corners(obj):
    """Of each plane, where the object is at home: planes x 4 x 3."""
    back = obj.Placement.inverse()
    return np.array([[tuple(back.multVec(v.Point)) for v in face.Vertexes]
                     for face in obj.Shape.Faces], dtype=float)


class PlaneViewProvider(GSViewProvider):
    _points = None    # the corners, as FreeCAD draws them
    _written = None   # what they were when set here last
    _middles = _ways = _sizes = _of = None
    _spots = None     # the middles, for Fit All

    def __init__(self, vobj):
        super().__init__(vobj)   # also when a plane was saved without it
        vobj.Transparency = _SEEN_THROUGH
        vobj.ShapeColor = _FILL
        vobj.LineColor = _BORDER
        vobj.PointColor = _BORDER
        vobj.LineWidth = 1.0
        vobj.PointSize = 1.0
        self._watch()

    def attach(self, vobj):
        super().attach(vobj)
        self._watch()

    def updateData(self, obj, prop):
        if prop == "Shape":   # in a file that is opened, the first time
            self._watch()     # that there is something to draw
            self._mark(obj)

    def _watch(self):
        """Be told each time before the plane is drawn. Fit All counts its
        middle alone: it has no size of its own."""
        if self._points is not None or self.vobj is None:
            return
        from pivy import coin
        root = self.vobj.RootNode
        kind = coin.SoCoordinate3.getClassTypeId()
        for at, node in enumerate(root.getChildren()):
            if node.isOfType(kind):
                self._points = node
                told = coin.SoCallback()
                told.setCallback(self._drawing)
                root.insertChild(told, at)
                break
        modes, skip = self.vobj.SwitchNode, \
            coin.SoType.fromName("SoSkipBoundingGroup")
        if self._points is None or skip.isBad():
            return
        self._spots, dots = coin.SoCoordinate3(), coin.SoSeparator()
        unseen = coin.SoDrawStyle()
        unseen.style = coin.SoDrawStyle.INVISIBLE
        for node in (unseen, self._spots, coin.SoPointSet()):
            dots.addChild(node)
        for at in range(modes.getNumChildren()):
            left_out, both = skip.createInstance(), coin.SoGroup()
            left_out.addChild(modes.getChild(at))
            both.addChild(left_out)
            both.addChild(dots)
            modes.replaceChild(at, both)
        self._mark(self.vobj.Object)

    def _mark(self, obj):
        corners = _corners(obj)
        if self._spots is not None and len(corners):
            middles = corners.mean(axis=1)
            self._spots.point.setNum(len(middles))
            self._spots.point.setValues(0, len(middles), middles.tolist())

    def _drawing(self, _nothing, action):
        from pivy import coin
        if not action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
            return
        try:
            self._resize(coin, action.getState())
        except Exception as err:  # noqa: BLE001 - it is drawn all the same
            App.Console.PrintLog(f"[GenSurf] size of a plane: {err}\n")

    def _resize(self, coin, state):
        """As many millimetres as the plane needs at this zoom."""
        if self._points.getNodeId() != self._written:
            self._read()   # FreeCAD has made the corners anew
        if self._middles is None:
            return
        width = coin.SoViewportRegionElement.get(
            state).getViewportSizePixels()[0]
        view = coin.SoViewVolumeElement.get(state)
        place = coin.SoModelMatrixElement.get(state)
        share = _half() * Gui.getMainWindow().devicePixelRatioF() / width
        sizes = np.array([view.getWorldToScreenScale(place.multVecMatrix(
            coin.SbVec3f(*middle)), share) for middle in self._middles])
        if self._sizes is not None and \
                np.abs(sizes / self._sizes - 1.0).max() < 1e-4:
            return
        self._sizes = sizes
        corners = self._middles[self._of] + \
            self._ways * sizes[self._of][:, None]
        self._points.point.setValues(0, len(corners), corners.tolist())
        self._written = self._points.getNodeId()

    def _read(self):
        """Which corner belongs to which of the planes."""
        self._middles = self._sizes = None
        corners = _corners(self.vobj.Object)
        if not len(corners):
            return
        shown = np.array([p.getValue() for p in
                          self._points.point.getValues()], dtype=float)
        far = np.linalg.norm(corners[None] - shown[:, None, None], axis=3)
        self._of = far.min(axis=2).argmin(axis=1)
        self._middles = corners.mean(axis=1)
        size = np.linalg.norm(corners[:, 1] - corners[:, 0], axis=1) / 2.0
        self._ways = (shown - self._middles[self._of]) / \
            size[self._of][:, None]
        self._written = self._points.getNodeId()
