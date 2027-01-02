"""Feature framework: the canonical FeaturePython pattern for all GS features.

Every feature declares:
  * TYPE_ID    — "GenSurf::<Name>", persisted for headless reload dispatch
  * PROPERTIES — list of (ptype, name, group, doc, default) tuples
  * build(obj) — returns the Part.Shape for the current property values

The base class owns proxy wiring, property creation, execute() error
handling, and shape validity checking. Subclasses implement geometry only.

Algorithm versioning: every feature carries a hidden ``GenSurfAlgo``
integer. New objects get the class's ``ALGO_VERSION``; objects restored
from a document saved before the property existed get 1. When a
builder's mathematics changes, bump ``ALGO_VERSION`` and keep the old
code path for objects whose ``GenSurfAlgo`` is lower;
``upgrade_algorithm`` moves an object to the current version on request.
``GenSurfPlaces`` does the same for how picks are read (see ``picks``).

Restoring a document runs ``freecad.GenSurf.migrations.migrate`` first (renamed
types, properties and enumeration values), then adds any property the
saved object lacks.
"""

import FreeCAD as App
import Part

from freecad.GenSurf import migrations
from ..words import Words, joined
from . import deleted, picks
from .picks import PLACES, PLACES_PROPERTY
from .steady_names import renew, steady

ALGO_PROPERTY = "GenSurfAlgo"

#: what FreeCAD raises when its geometry kernel fails: some calls use the
#: one, some the other, and neither is a kind of the other
KERNEL_ERRORS = (Part.OCCError, App.Base.CADKernelError)

#: continuity orders offered wherever a curve or surface meets another
CONTINUITY = ("G0 Position", "G1 Tangent", "G2 Curvature")


#: issue severities: Error = no geometry; Warning = geometry produced but
#: out of tolerance or with a constraint dropped; Info = for the record
ERROR, WARNING, INFO = "Error", "Warning", "Info"


class GenSurfError(RuntimeError):
    """A problem with a feature that the user can act on.

    ``GenSurfError(key, message, faulty_properties, sub_elements,
    severity)``:

    * key — a stable identifier ("input-missing", "rails-do-not-touch"…)
      for the UI and for tests; messages may be reworded, keys may not;
    * faulty_properties — names of the inputs or fields at fault, which
      the task panel can highlight;
    * sub_elements — ``(object name, sub-element name)`` pairs at fault,
      which can be highlighted in 3D;
    * severity — ERROR, WARNING or INFO.

    The one-argument form ``GenSurfError(message)`` (key "generic") keeps
    every ``GSFeatureError("...")`` call working. Raised from build(), an
    issue always means no geometry; non-fatal issues are passed to
    ``GSFeature.report`` instead.
    """

    def __init__(self, key, message=None, faulty_properties=(),
                 sub_elements=(), severity=ERROR):
        if message is None:
            key, message = "generic", key
        super().__init__(message)
        self.key = key
        self.message = message
        self.faulty_properties = tuple(faulty_properties)
        self.sub_elements = tuple(tuple(s) for s in sub_elements)
        self.severity = severity

    def __str__(self):
        return self.message

    def describe(self):
        """One line for the console and the task panel."""
        text = self.message
        if self.faulty_properties:
            text += f" [{', '.join(self.faulty_properties)}]"
        return text


#: former name, kept so existing code and scripts keep working
GSFeatureError = GenSurfError


class GSFeature:
    TYPE_ID = "GenSurf::Feature"
    #: version of this feature's geometry algorithm (see module docstring)
    ALGO_VERSION = 1
    PROPERTIES = ()
    #: link properties that must be filled before the feature can build.
    #: While any are empty the feature idles with an empty shape (a feature
    #: freshly inserted from the GUI is incomplete, not broken).
    REQUIRED_LINKS = ()
    #: declarative input slots driving the task panel:
    #: (property_name, user_label, allowed subelement ShapeTypes or None)
    INPUT_SLOTS = ()
    #: link properties whose objects the result takes the place of
    HIDE_INPUTS = ()

    #: enumeration property values: {property_name: (value0, value1, ...)};
    #: the first value is the default.
    ENUMS = {}

    #: what the last build found out, for the panel
    finding = ""

    def __init__(self, obj):
        obj.Proxy = self
        self.Type = self.TYPE_ID
        self.ensure_properties(obj)

    def ensure_properties(self, obj, restored=False):
        """Create any missing declared properties (idempotent). Also runs
        on document restore so old objects gain newly added properties;
        there, a property that did not exist yet takes its legacy value
        (``migrations.LEGACY_DEFAULTS``) and existing properties pick up
        the current group, tooltip and enumeration values."""
        if not hasattr(obj, "GSType"):
            obj.addProperty(
                "App::PropertyString", "GSType", "GenerativeSurfaces",
                "Internal type identifier")
            obj.GSType = self.TYPE_ID
            obj.setEditorMode("GSType", 2)
        if not hasattr(obj, ALGO_PROPERTY):
            obj.addProperty(
                "App::PropertyInteger", ALGO_PROPERTY, "GenerativeSurfaces",
                "Version of the geometry algorithm this feature uses")
            setattr(obj, ALGO_PROPERTY, 1 if restored else self.ALGO_VERSION)
            obj.setEditorMode(ALGO_PROPERTY, 2)
        if not hasattr(obj, PLACES_PROPERTY):
            obj.addProperty(
                "App::PropertyInteger", PLACES_PROPERTY, "GenerativeSurfaces",
                "How picks inside moved containers are read")
            setattr(obj, PLACES_PROPERTY, 1 if restored else PLACES)
            obj.setEditorMode(PLACES_PROPERTY, 2)
        if not hasattr(obj, deleted.PROPERTY):
            obj.addProperty(
                "App::PropertyStringList", deleted.PROPERTY,
                "GenerativeSurfaces", "Inputs that were deleted")
            obj.setEditorMode(deleted.PROPERTY, 2)
        legacy = migrations.legacy_defaults(self.TYPE_ID) if restored else {}
        for ptype, name, group, doc, default in self.PROPERTIES:
            if not hasattr(obj, name):
                obj.addProperty(ptype, name, group, doc)
                if name in self.ENUMS:
                    setattr(obj, name, list(self.ENUMS[name]))
                    setattr(obj, name, legacy.get(name, self.ENUMS[name][0]))
                elif name in legacy:
                    setattr(obj, name, legacy[name])
                elif default is not None:
                    setattr(obj, name, default)
            elif restored:
                self._sync_property(obj, name, group, doc)

    def _sync_property(self, obj, name, group, doc):
        """Refresh the presentation of a restored property (group,
        tooltip, enumeration list) without touching its value."""
        set_group = getattr(obj, "setGroupOfProperty", None)
        if set_group and obj.getGroupOfProperty(name) != group:
            set_group(name, group)
        set_doc = getattr(obj, "setDocumentationOfProperty", None)
        if set_doc and obj.getDocumentationOfProperty(name) != doc:
            set_doc(name, doc)
        values = self.ENUMS.get(name)
        if values and list(obj.getEnumerationsOfProperty(name) or []) \
                != list(values):
            current = getattr(obj, name)
            setattr(obj, name, list(values))
            setattr(obj, name, current if current in values else values[0])

    def onDocumentRestored(self, obj):
        migrations.migrate(obj, self)
        self.ensure_properties(obj, restored=True)
        self._arrangement = picks.arrangement(obj)

    def upgrade_algorithm(self, obj):
        """Switch an object to the current algorithm version. Its
        geometry may change; the caller recomputes."""
        if not self.can_upgrade(obj):
            return False
        setattr(obj, ALGO_PROPERTY, self.ALGO_VERSION)
        # 2, not PLACES: what was made with a direction that points into the
        # solid, and maybe turned round for that, goes on that way
        setattr(obj, PLACES_PROPERTY,
                max(getattr(obj, PLACES_PROPERTY, 1), 2))
        obj.touch()
        return True

    def can_upgrade(self, obj):
        """Would upgrade_algorithm change how obj is built?"""
        return getattr(obj, ALGO_PROPERTY, self.ALGO_VERSION) \
            < self.ALGO_VERSION or self._left_behind or \
            bool(picks.overlooked(obj))

    @staticmethod
    def algo_version(obj):
        """The algorithm version an object is built with."""
        return getattr(obj, ALGO_PROPERTY, 1)

    # -- subclass API -----------------------------------------------------

    def build(self, obj):
        raise NotImplementedError

    def required(self, obj):
        """The inputs that must be filled, with the options as they are."""
        return self.REQUIRED_LINKS

    def filled(self, obj, prop):
        """An input was just picked: a tool may set an option to suit it."""

    def hides(self, obj):
        """The inputs that disappear when the panel is left with OK."""
        return self.HIDE_INPUTS

    # -- FreeCAD lifecycle ------------------------------------------------

    #: lists with one value for each pick of an input: {input: (list, …)}
    ROWS = {}
    #: lists with numbers of picks of an input, what the first number is,
    #: and the lists beside them: {input: ((list, first, (list, …)), …)}
    NUMBERED = {}
    #: (input, its picks that are being deleted)
    _leaving = None

    def onBeforeChange(self, obj, prop):
        leaving = deleted.leaving(obj, prop)
        if leaving:
            self._leaving = prop, leaving

    def onChanged(self, obj, prop):
        if self._leaving and self._leaving[0] == prop:
            _prop, gone = self._leaving
            self._leaving = None
            for row, _name in reversed(gone):
                self.row_deleted(obj, prop, row)
            deleted.note(obj, prop, [name for _row, name in gone])
        elif prop in deleted.noted(obj) and getattr(obj, prop) and not (
                obj.Document.Transacting or obj.Document.Restoring):
            deleted.forget(obj, prop)   # something else was picked

    def row_deleted(self, obj, prop, row):
        """A pick of an input was deleted: the settings of the others stay
        with them."""
        deleted.drop_row(obj, self, prop, row)

    def _say_deleted(self, obj):
        """Inputs that were deleted and are not required."""
        labels = self._labels()
        skip = getattr(self, "unused", lambda _obj: ())(obj)
        for prop, names in deleted.noted(obj).items():
            if prop in skip or not hasattr(obj, prop):
                continue
            label = labels.get(prop, prop).split(":")[0]
            what = Words(
                "{}: {} was deleted" if len(names) == 1 else
                "{}: {} were deleted", label, joined(", ", names))
            if getattr(obj, prop):
                self.report(obj, GenSurfError(
                    "input-deleted", Words(
                        "{}; this is made from the others",
                        what),
                    [prop], severity=WARNING))
            else:
                raise GenSurfError(
                    "input-deleted", Words(
                        "{}. What is shown is the last result. Pick "
                        "something else, or open the panel and press OK to "
                        "go on without",
                        what), [prop])

    def _labels(self):
        labels = {slot[0]: slot[1].split(" (")[0]
                  for slot in self.INPUT_SLOTS}
        labels.update(getattr(self, "LABELS", {}))
        return labels

    def report(self, obj, issue):
        """Record a non-fatal issue (a GenSurfError with severity WARNING
        or INFO) while building; execute() reports it afterwards."""
        self._issue_list().append(issue)

    def issues(self):
        """Issues found by the last recompute, most serious first."""
        order = {ERROR: 0, WARNING: 1, INFO: 2}
        return sorted(self._issue_list(), key=lambda i: order[i.severity])

    def _issue_list(self):
        # proxies restored from a document skip __init__: create lazily
        if not hasattr(self, "_issues"):
            self._issues = []
        return self._issues

    @staticmethod
    def _print(obj, issue):
        line = f"[GenSurf] {obj.Name}: {issue.describe()}\n"
        if issue.severity == ERROR:
            App.Console.PrintError(line)
        elif issue.severity == WARNING:
            App.Console.PrintWarning(line)
        else:
            App.Console.PrintMessage(line)

    #: where the inputs were at the last build
    _arrangement = None
    #: the last build did not follow an input that had been moved
    _left_behind = False
    #: build() sets obj.Placement: that is where the result goes
    PLACED = False

    def _settled(self, obj, shape):
        """The result with its position in its geometry. FreeCAD gives a
        new shape the Placement of the object, which would undo the one
        that a face or an edge of a moved object carries."""
        place = shape.Placement
        if self.PLACED or place.isIdentity():
            return shape
        if getattr(obj, PLACES_PROPERTY, 1) < 2:
            self._left_behind = not place.isSame(obj.Placement, 1e-9)
            return shape
        if shape.ShapeType == "Vertex":
            return Part.Vertex(shape.Point)
        shape = shape.copy()
        shape.Placement = App.Placement()
        shape.transformShape(place.toMatrix(), True)
        return shape

    def mustExecute(self, obj):
        """Moving a container changes nothing in the objects it holds, so
        FreeCAD does not see that what is built from them is out of
        date."""
        return self._arrangement is not None and \
            getattr(obj, PLACES_PROPERTY, 1) >= 2 and \
            self._arrangement != picks.arrangement(obj)

    def execute(self, obj):
        self._issues, self.finding = [], ""
        self._arrangement = picks.arrangement(obj)
        self._left_behind = False
        missing = [n for n in self.required(obj) if not getattr(obj, n, None)]
        was_empty = obj.Shape.isNull() if getattr(obj, "Shape", None) else True
        if missing:
            labels = self._labels()
            names = joined(", ", (labels.get(n, n).split(":")[0]
                                  for n in missing))
            issue = GenSurfError(
                "input-missing", Words(
                    "still to be picked: {}",
                    names) if was_empty
                else Words(
                    "deleted or taken out: {}. What is shown is the last "
                    "result",
                    names), faulty_properties=missing,
                severity=INFO if was_empty else ERROR)
            self._issues.append(issue)
            self._print(obj, issue)
            if was_empty:
                return  # incomplete, not broken — keep an empty shape quietly
            raise issue     # its input was deleted or taken out

        try:
            self._say_deleted(obj)
            with picks.reading(obj):
                shape = self.build(obj)
            if shape is not None and not shape.isNull():
                shape = self._settled(obj, shape)
        except GenSurfError as err:
            err.severity = ERROR  # raised = no geometry
            self._issues.append(err)
            self._print(obj, err)
            raise
        except Exception as err:    # said in the panel, not only in the log
            self._issues.append(GenSurfError(
                "internal", Words(
                    "this did not work, for a reason GenSurf does not know "
                    "({}: {})",
                    type(err).__name__, str(err).strip() or 'no details')))
            raise
        moved = picks.overlooked(obj)
        if moved or self._left_behind:
            self.report(obj, GenSurfError(
                "move-ignored",
                Words(
                    "built as if {} had not been moved, like the version "
                    "that saved this file did; right-click the feature and "
                    "choose \"Upgrade to current algorithm\" to follow",
                    joined(' and ', moved) or 'the input'), severity=WARNING))
        for issue in list(self._issues):
            self._print(obj, issue)
        if shape is None:
            return  # feature idles (incomplete inputs signalled by build)
        if not shape.isValid():
            shape.fix(1e-7, 1e-7, 1e-7)
            if shape.isNull() or not shape.isValid():
                err = GenSurfError("invalid-shape",
                                   Words(
                                       "{}: invalid shape produced",
                                       obj.Name))
                self._issues.append(err)
                raise err
        renew(obj)
        obj.Shape = steady(obj, shape)
        # First successful build: make sure the result is actually shown,
        # even if the object was toggled invisible while it had no shape.
        if was_empty and App.GuiUp and obj.ViewObject:
            obj.ViewObject.Visibility = True

    def dumps(self):
        return {"Type": self.Type}

    def loads(self, state):
        if state:
            self.Type = state.get("Type", self.TYPE_ID)


# -- helpers shared by features ------------------------------------------


def plane_from_link(link):
    """(position, normal) if the link resolves to something planar:
    an App::Plane datum, a GenSurf datum plane, or a single planar face.
    Returns None otherwise."""
    import FreeCAD as App
    import Part
    if not link:
        return None
    linked, subs = link
    if getattr(linked, "TypeId", "") == "App::Plane":
        pl = picks.place_of(linked)
        return pl.Base, pl.Rotation.multVec(App.Vector(0, 0, 1))
    try:
        shape = resolve_linksub(link)
    except GSFeatureError:
        return None
    if shape.ShapeType != "Face":
        if len(shape.Faces) != 1:
            return None
        shape = shape.Faces[0]
    if isinstance(shape.Surface, Part.Plane):
        axis = App.Vector(shape.Surface.Axis)
        if shape.Orientation == "Reversed":
            axis = axis.negative()  # true outward normal of the face
        return shape.Surface.Position, axis
    return None


def is_datum_plane(link):
    """Whether a plane is picked that has no end, whatever is drawn."""
    linked = link[0]
    return picks.datum(linked) == "Plane" or \
        getattr(linked, "GSType", "") == "GenSurf::DatumPlane"


def shape_beside(link, other):
    """What a pick gives, for use with another shape: a plane without end
    becomes a face that reaches past that one on all sides."""
    import FreeCAD as App
    import Part
    if not is_datum_plane(link):
        return resolve_linksub(link)
    position, normal = plane_from_link(link)
    box = other.BoundBox
    size = 2.0 * max(box.DiagonalLength, 1.0)
    center = App.Vector(box.Center)
    center = center - normal * (center - position).dot(normal)
    return Part.Plane(center, normal).toShape(-size, size, -size, size)


def axis_from_link(link):
    """(point_on_axis, direction) from a straight edge or App::Line datum."""
    import FreeCAD as App
    import Part
    linked, _subs = link
    if getattr(linked, "TypeId", "") == "App::Line":
        pl = picks.place_of(linked)
        return pl.Base, pl.Rotation.multVec(App.Vector(1, 0, 0))
    shape = resolve_linksub(link)
    if shape.ShapeType == "Wire" and len(shape.Edges) == 1:
        shape = shape.Edges[0]
    if shape.ShapeType != "Edge" or not isinstance(shape.Curve, Part.Line):
        raise GSFeatureError(
            "the axis has to be a straight edge or a datum axis")
    start = shape.Vertexes[0].Point if shape.Vertexes \
        else shape.Curve.Location   # a datum line has no ends
    return start, App.Vector(shape.Curve.Direction)


def direction_from_link(link):
    """Direction from a picked straight edge, axis, flat face or plane."""
    linked = link[0]
    kind = picks.datum(linked)
    if kind in ("Line", "Plane"):
        return picks.place_of(linked).Rotation.multVec(
            App.Vector(1, 0, 0) if kind == "Line" else App.Vector(0, 0, 1))
    return direction_from_ref(resolve_linksub(link))


def direction_from_ref(shape):
    """Direction from a picked reference: a straight edge gives its
    direction, a planar face gives its normal, out of a solid."""
    import Part
    if shape.ShapeType == "Edge" and not shape.Degenerated and \
            isinstance(shape.Curve, Part.Line):
        return shape.Curve.Direction
    if shape.ShapeType == "Face" and isinstance(shape.Surface, Part.Plane):
        axis = App.Vector(shape.Surface.Axis)
        return axis.negative() if shape.Orientation == "Reversed" and \
            picks.outward() else axis
    raise GSFeatureError(
        "what is picked gives no direction: pick a straight edge, an axis or "
        "a flat face")


def profile_plane_normal(wires):
    """Common plane normal of the profile wires, or None if not planar."""
    import Part
    all_edges = [e for w in wires for e in w.Edges]
    probe = all_edges[0] if len(all_edges) == 1 \
        else Part.makeCompound(all_edges)
    finder = getattr(probe, "findPlane", None)
    plane = finder() if finder else None
    return plane.Axis if plane is not None else None


_STRAY = 1e-5


def curve_wires(shape):
    """Normalize any curve-bearing input to a list of wires.

    Accepts an Edge, a Wire, or anything containing edges (a Sketch shape
    is often a Wire or a Compound of edges). Disconnected edges are sorted
    into as many wires as needed.
    """
    import Part
    edges = [edge for edge in shape.Edges if not edge.Degenerated]
    if not edges and shape.Edges:   # the pole of a sphere, the tip of a cone
        raise GenSurfError("no-curve", "what is picked is a single point of a "
                           "surface, not a curve: pick another edge")
    if shape.ShapeType == "Wire":
        return [shape]
    if shape.ShapeType == "Edge":
        return [Part.Wire([shape])]
    if not edges:
        raise GSFeatureError(
            Words("input of type {} contains no curves", shape.ShapeType))
    sorter = getattr(Part, "sortEdges", None) or Part.__sortEdges__
    groups = sorter(edges)
    # a sketch can hold a stray line too short to see: not a curve
    real = [g for g in groups if sum(e.Length for e in g) > _STRAY]
    return [Part.Wire(group) for group in real or groups]


def oriented_edge_walk(wire, per_edge):
    """Sample a wire edge-by-edge in TRAVEL order: yields one list of
    (point, unit_tangent) per edge, with reversed-orientation edges
    walked (and their tangents flipped) so the sequence always advances
    along the wire. Guards the classic trap: Part.Wire keeps each
    edge's own curve direction, which may oppose the travel."""
    import Part  # noqa: F401
    edges = list(getattr(wire, "OrderedEdges", None) or wire.Edges)
    out = []
    cur = None
    for k, edge in enumerate(edges):
        a = edge.valueAt(edge.FirstParameter)
        b = edge.valueAt(edge.LastParameter)
        if cur is None:
            if len(edges) > 1:
                nxt = edges[1]
                na = nxt.valueAt(nxt.FirstParameter)
                nb = nxt.valueAt(nxt.LastParameter)
                forward = min((b - na).Length, (b - nb).Length) <= \
                    min((a - na).Length, (a - nb).Length)
            else:
                forward = True
        else:
            forward = (a - cur).Length <= (b - cur).Length
        u0, u1 = edge.FirstParameter, edge.LastParameter
        samples = []
        for i in range(per_edge + 1):
            f = i / per_edge
            t = u0 + (u1 - u0) * (f if forward else 1.0 - f)
            p = App.Vector(edge.valueAt(t))
            tan = App.Vector(edge.tangentAt(t))
            if not forward:
                tan = tan.negative()
            samples.append((p, tan))
        out.append(samples)
        cur = b if forward else a
    return out


def resolve_linksub(link, expect=None):
    """Resolve an App::PropertyLinkSub to a concrete subshape (or whole shape).

    ``link`` is (documentObject, [subnames]). With no subnames, the object's
    whole shape is returned. ``expect`` optionally names a ShapeType to
    enforce ("Face", "Edge", "Wire", ...).
    """
    if not link:
        raise GSFeatureError("an input is empty")
    obj, subs = link
    if getattr(obj, "Shape", None) is None:
        raise GSFeatureError(Words("{} carries no geometry", obj.Name))
    if not subs:
        shape = picks.shape_of(obj)
    elif len(subs) == 1:
        shape = picks.shape_of(obj, subs[0])
    else:
        shape = Part.makeCompound([picks.shape_of(obj, s) for s in subs])
    not_empty(obj, shape)
    if expect and shape.ShapeType != expect:
        raise GSFeatureError(
            Words(
                "expected a {}, got {} from {}",
                expect, shape.ShapeType, obj.Name))
    return shape


def not_empty(obj, shape):
    if shape.isNull():
        raise GenSurfError("input-empty", Words(
            "{} has no geometry at the moment",
            obj.Label))


def gone(obj, sub):
    """The error for a pick that obj does not have any more. FreeCAD puts a
    question mark before the name of one that it has missed."""
    name = sub.rsplit(".", 1)[-1].lstrip("?") or "the shape"
    return GenSurfError(
        "input-gone", Words(
            "{} of {} is no longer there, because the object has changed: "
            "pick it again",
            name, obj.Label))


def resolve_linksublist(links, expect=None):
    """Resolve an App::PropertyLinkSubList to a list of shapes, one per
    (object, subelement) pick, in pick order."""
    shapes = []
    for entry in links or []:
        obj, subs = entry
        subs = subs if subs else ("",)
        for sub in subs:
            shape = picks.shape_of(obj, sub)
            not_empty(obj, shape)
            if expect and shape.ShapeType not in expect:
                raise GSFeatureError(
                    Words(
                        "expected {}, got {} from {}",
                        joined(' or ', expect), shape.ShapeType, obj.Name))
            shapes.append(shape)
    return shapes


def make_feature(doc, proxy_cls, name, into_active=True):
    """Factory: create a FeaturePython object with the given proxy class,
    insert it into the active construction set, and return it (no
    recompute)."""
    from freecad.GenSurf.containers import insert_into_active_set

    obj = doc.addObject("Part::FeaturePython", name)
    proxy_cls(obj)
    if App.GuiUp:
        from freecad.GenSurf.ui.view_provider import draw_finely, provider_of
        provider_of(obj)(obj.ViewObject)
        draw_finely(obj.ViewObject)
    if into_active:
        insert_into_active_set(obj)
    return obj
