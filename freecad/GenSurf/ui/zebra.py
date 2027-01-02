"""Zebra: black and white stripes that show how surfaces flow into each
other. A way of looking, on or off; nothing is added to the document.

Two kinds of stripes:

  * Reflection: what a mirror would show between long lights, side by side,
    that stay with the viewer. They run over the surface as the model turns.
    Horizontal lights run from left to right all around; vertical ones are
    rings around that same line, so that a surface seen from above, as in
    most views, is never near the point where they all come together.
  * Fixed: lines on which the surface leans by the same angle to a
    direction. They stay where they are on the model.

Each surface gets a fine mesh of its own (features/fine_mesh.py), drawn in
place of its faces; the stripes are then worked out for each pixel by the
graphics card. It lives inside the object's own scene graph, so it is
placed, hidden and shown with the object, wherever that is shown.
"""

import FreeCAD as App
from PySide import QtCore
from pivy import coin   # first: FreeCAD hands out its nodes with it

from freecad.GenSurf.features.base import KERNEL_ERRORS
from freecad.GenSurf.features.fine_mesh import fine_mesh

KINDS = ("Reflection", "Fixed")
WAYS = {"Reflection": ("Horizontal", "Vertical"), "Fixed": ("X", "Y", "Z")}
_TOWARDS = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
_LIGHTS = {"Horizontal": 1.0, "Vertical": 2.0}
_MARK = "GenSurfZebra"
_WAIT = 120   # ms of quiet before a changed surface gets new stripes

_VERTEX = """#version 120
varying vec3 normal;
varying vec3 place;
void main() {
    normal = gl_NormalMatrix * gl_Normal;
    place = vec3(gl_ModelViewMatrix * gl_Vertex);
    gl_Position = ftransform();
}
"""

# Half a turn is divided into stripes (a whole one around the line of the
# horizontal lights). They are symmetrical about 90 degrees
# from a fixed direction, and a reflection is the same for a normal and its
# opposite: faces that lie the other way round match.
_FRAGMENT = """#version 120
varying vec3 normal;
varying vec3 place;
uniform vec3 towards;
uniform float lights;
uniform float stripes;
uniform float dark;
void main() {
    vec3 n = normalize(normal);
    vec3 look = gl_ProjectionMatrix[3][3] == 0.0 ? normalize(place)
                                                 : vec3(0.0, 0.0, -1.0);
    vec3 ray = reflect(look, n);
    float angle;
    if (lights < 0.5)
        angle = acos(clamp(dot(n, normalize(gl_NormalMatrix * towards)),
                           -1.0, 1.0));
    else if (lights < 1.5)
        angle = atan(ray.y, ray.z) * 0.5;
    else
        angle = acos(clamp(ray.x, -1.0, 1.0));
    float across = angle / 3.14159265 * stripes;
    float round = angle < 0.0 ? across + stripes : across;
    float step = min(fwidth(across), fwidth(round));   // per pixel
    float away = abs(fract(across) - 0.5) * 2.0;
    float blur = max(1.5 * step, 1e-5);
    float white = smoothstep(dark - blur, dark + blur, away);
    white = mix(white, 1.0 - dark, smoothstep(0.35, 0.7, step));
    float light = 0.72 + 0.28 * abs(dot(n, look));
    gl_FragColor = vec4(vec3(mix(0.05, 0.97, white) * light), 1.0);
}
"""


class Settings:
    """What was chosen last, kept with FreeCAD's settings."""
    _STORE = "User parameter:BaseApp/Preferences/Mod/GenSurf/Zebra"

    def __init__(self):
        store = App.ParamGet(self._STORE)
        self.kind = store.GetString("Kind", KINDS[0])
        if self.kind not in KINDS:
            self.kind = KINDS[0]
        self.ways = {k: store.GetString(k, w[0]) for k, w in WAYS.items()}
        for kind, way in self.ways.items():
            if way not in WAYS[kind]:
                self.ways[kind] = WAYS[kind][0]
        self.stripes = min(max(store.GetInt("Stripes", 24), 4), 100)
        self.dark = min(max(store.GetInt("Dark", 50), 10), 90)
        self.edges = store.GetBool("Edges", True)

    def keep(self):
        store = App.ParamGet(self._STORE)
        store.SetString("Kind", self.kind)
        for kind, way in self.ways.items():
            store.SetString(kind, way)
        store.SetInt("Stripes", self.stripes)
        store.SetInt("Dark", self.dark)
        store.SetBool("Edges", self.edges)

    @property
    def way(self):
        return self.ways[self.kind]


def _parts(root, name):
    """The separators with a name, in an object's own scene graph."""
    search = coin.SoSearchAction()
    search.setName(coin.SbName(name))
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(root)
    found = {}
    for i in range(search.getPaths().getLength()):
        node = search.getPaths()[i].getTail()
        found[node.getNodeId()] = node
    return list(found.values())


class Coat:
    """The stripes of one object."""

    def __init__(self, obj, settings, faces=0):
        self.obj, self.among = obj, faces   # how many in all that is shown
        root = obj.ViewObject.RootNode
        self.faces, self.edges = _parts(root, "FlatRoot"), _parts(
            root, "Edge")
        if not self.faces:
            raise ValueError("no faces to draw")
        self.root = coin.SoSeparator()
        self.root.setName(_MARK)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.values = {name: made() for name, made in (
            ("towards", coin.SoShaderParameter3f),
            ("lights", coin.SoShaderParameter1f),
            ("stripes", coin.SoShaderParameter1f),
            ("dark", coin.SoShaderParameter1f))}
        program = coin.SoShaderProgram()
        for kind, text in ((coin.SoVertexShader, _VERTEX),
                           (coin.SoFragmentShader, _FRAGMENT)):
            shader = kind()
            shader.sourceType = coin.SoShaderObject.GLSL_PROGRAM
            shader.sourceProgram = text
            program.shaderObject.set1Value(
                program.shaderObject.getNum(), shader)
        for name, value in self.values.items():
            value.name = name
            shader.parameter.set1Value(shader.parameter.getNum(), value)
        self.points = coin.SoCoordinate3()
        self.normals = coin.SoNormal()
        binding = coin.SoNormalBinding()
        binding.value = coin.SoNormalBinding.PER_VERTEX_INDEXED
        self.mesh = coin.SoIndexedFaceSet()
        for node in (pick, program, self.points, self.normals, binding,
                     self.mesh):
            self.root.addChild(node)
        self.hide = self._hidden()      # the faces as FreeCAD draws them
        self.no_edges = self._hidden()
        self.edges_shown = True
        for part in self.faces:
            part.insertChild(self.hide, 0)
            part.insertChild(self.root, 0)
        self.measure()
        self.paint(settings)

    def _hidden(self):
        style = coin.SoDrawStyle()
        style.style = coin.SoDrawStyle.INVISIBLE
        style.setOverride(True)
        return style

    def measure(self):
        """New stripes for the surface as it is now."""
        shape = self.obj.Shape.copy()
        shape.Placement = App.Placement()   # the scene graph has it
        try:
            points, normals, triangles = fine_mesh(
                shape, self.among)
        except KERNEL_ERRORS:
            points = normals = triangles = ()
        index = []
        for a, b, c in triangles:
            index += (int(a), int(b), int(c), -1)
        self.mesh.coordIndex.setNum(0)
        for field, rows in ((self.points.point, points),
                            (self.normals.vector, normals)):
            field.setNum(len(rows))
            if len(rows):
                field.setValues(0, len(rows), rows.tolist())
        if index:
            self.mesh.coordIndex.setValues(0, len(index), index)

    def paint(self, settings):
        way = App.Vector(*_TOWARDS.get(settings.way, (0, 0, 1)))
        # the shader sees the object's own axes
        way = self._placement().Rotation.inverted().multVec(way)
        self.values["towards"].value = tuple(way)
        self.values["lights"].value = _LIGHTS.get(settings.way, 0.0)
        self.values["stripes"].value = float(settings.stripes)
        self.values["dark"].value = settings.dark / 100.0
        if settings.edges != self.edges_shown:
            self.edges_shown = settings.edges
            for part in self.edges:
                if settings.edges:
                    part.removeChild(self.no_edges)
                else:
                    part.insertChild(self.no_edges, 0)

    def _placement(self):
        try:
            return self.obj.getGlobalPlacement()
        except (AttributeError, RuntimeError):
            return self.obj.Placement

    def remove(self):
        for parts, nodes in ((self.faces, (self.root, self.hide)),
                             (self.edges, (self.no_edges,))):
            for part in parts:
                for node in nodes:
                    if part.findChild(node) >= 0:
                        part.removeChild(node)


def _paintable(obj):
    shape = getattr(obj, "Shape", None)
    view = obj.ViewObject
    return hasattr(shape, "Faces") and bool(shape.Faces) and \
        hasattr(view, "RootNode") and hasattr(view, "Deviation")


def _inside(obj):
    """The objects that are seen when this one is shown."""
    yield obj
    for child in getattr(obj, "Group", None) or ():
        yield from _inside(child)


class Zebra:
    """The stripes of one document. Of chosen objects, or of everything
    that is visible, including what is made later."""

    def __init__(self, document, objects=()):
        self.document, self.settings = document, Settings()
        self.chosen = [o for obj in objects for o in _inside(obj)]
        self.everything = not self.chosen
        self.coats, self.changed = {}, set()
        self._timer = QtCore.QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._catch_up)
        self._look()
        App.addDocumentObserver(self)

    def _look(self):
        """Put stripes on what should have them and has none."""
        bare = [obj for obj in (self.document.Objects if self.everything
                                else self.chosen)
                if obj.Name not in self.coats and obj.ViewObject is not None
                and obj.ViewObject.Visibility and _paintable(obj)]
        faces = sum(len(obj.Shape.Faces) for obj in bare)
        for obj in bare:
            try:
                self.coats[obj.Name] = Coat(obj, self.settings, faces)
            except ValueError:
                pass

    def paint(self):
        """The settings were changed."""
        for coat in self.coats.values():
            coat.paint(self.settings)

    def stop(self):
        self._timer.stop()
        App.removeDocumentObserver(self)
        for coat in self.coats.values():
            coat.remove()
        self.coats = {}

    # -- what happens in the document -------------------------------------

    def slotChangedObject(self, obj, name):
        # not with an observer of the views: one that is being made brings
        # FreeCAD down when it is asked for its object
        if name not in ("Shape", "Placement", "Visibility") or \
                obj.Document != self.document:
            return
        self.changed.add((obj.Name, name))
        self._timer.start(_WAIT)

    def slotCreatedObject(self, obj):   # also by undoing its deletion
        if obj.Document == self.document:
            self._timer.start(_WAIT)

    def slotActivateDocument(self, _document):
        _changed()   # the button is about the document in front

    def slotDeletedObject(self, obj):
        if obj.Document == self.document:
            coat = self.coats.pop(obj.Name, None)
            if coat is not None:    # undo brings the object back as it was
                coat.remove()
            self.chosen = [o for o in self.chosen if o != obj]
            self._timer.start(_WAIT)

    def slotDeletedDocument(self, document):
        if document == self.document:
            self.coats = {}
            switch_off(document)

    def _catch_up(self):
        changed, self.changed = self.changed, set()
        for name, what in changed:
            coat = self.coats.get(name)
            if coat is not None and what == "Shape":
                coat.measure()
            if coat is not None and what == "Placement":
                coat.paint(self.settings)
        if self.everything or self.chosen:
            self._look()
        else:       # the last one chosen was deleted
            switch_off(self.document)


_running = {}   # document name: Zebra
_listeners = []   # called with nothing when stripes come or go


def tell(listener):
    if listener not in _listeners:
        _listeners.append(listener)


def running(document):
    return _running.get(document.Name) if document else None


def switch_on(document, objects=()):
    switch_off(document)
    _running[document.Name] = Zebra(document, objects)
    _changed()
    return _running[document.Name]


def switch_off(document):
    zebra = _running.pop(document.Name, None)
    if zebra is not None:
        zebra.stop()
        _changed()


def _changed():
    for listener in _listeners:
        listener()
