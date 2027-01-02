"""Document migrations: old names → current names, applied on restore.

Documents saved by earlier GenSurf versions must keep opening and
recomputing identically. Whenever a type, property or enumeration value
is renamed, or a property is added whose default would change the
geometry of an older document, the change is recorded here — never by
editing the old document format elsewhere.

Tables (all keyed by the *current* type identifier unless noted):

* ``LEGACY_PROXIES`` — proxy classes as stored in old documents:
  ``{old_module: {old_class: "new.module:NewClass"}}``. FreeCAD restores
  a Python proxy by importing ``module`` and reading ``class``; the
  ``gensurf`` package, GenSurf's former name, makes those imports
  resolve to the current classes (see ``alias_module``).
* ``TYPE_RENAMES`` — ``{old GSType: new GSType}`` (chains are followed).
* ``PROPERTY_RENAMES`` — ``{type: {old property: new property}}``.
* ``ENUM_RENAMES`` — ``{type: {property: {old value: new value}}}``.
* ``LEGACY_DEFAULTS`` — ``{type: {property: value}}``: the value a
  *restored* object receives when the property did not exist yet, so the
  old document keeps its old behaviour (new objects use the declared
  default).
* ``CUSTOM_STEPS`` — ``{type: [fn(obj, old_type)]}`` for migrations that
  are more than a rename (e.g. merging two operators).

``migrate(obj)`` runs the renames and custom steps; ``GSFeature`` and
the set container call it from ``onDocumentRestored`` before adding any
missing properties.
"""

import types

# -- 0.29: GenSurf's own vocabulary --------------------------------------

LEGACY_PROXIES = {
    "gensurf.containers.geometrical_set": {
        "GeometricalSet": "freecad.GenSurf.containers.construction_set:"
                          "ConstructionSet"},
    "gensurf.features.multisection": {
        "MultiSection": "freecad.GenSurf.features.loft:Loft"},
    "gensurf.features.connect_curve": {
        "ConnectCurve": "freecad.GenSurf.features.bridge_curve:BridgeCurve"},
    "gensurf.features.corner": {
        "Corner": "freecad.GenSurf.features.curve_fillet:CurveFillet"},
    "gensurf.features.parallel_curve": {
        "ParallelCurve": "freecad.GenSurf.features.offset_curve_on_surface:"
                         "OffsetCurveOnSurface"},
    "gensurf.features.curve_offset_3d": {
        "CurveOffset3D": "freecad.GenSurf.features.offset_curve_3d:"
                         "OffsetCurve3D"},
    "gensurf.features.shape_fillet": {
        "ShapeFillet": "freecad.GenSurf.features.surface_fillet:SurfaceFillet"},
    "gensurf.features.multi_extract": {
        "MultiExtract": "freecad.GenSurf.features.extract:Extract"},
    "gensurf.features.boundary": {
        "Boundary": "freecad.GenSurf.features.boundary_curves:BoundaryCurves"},
    "gensurf.features.healing": {
        "Healing": "freecad.GenSurf.features.heal:Heal"},
    "gensurf.features.close_surface": {
        "CloseSurface": "freecad.GenSurf.features.make_solid:MakeSolid"},
}

TYPE_RENAMES = {
    "GenSurf::GeometricalSet": "GenSurf::ConstructionSet",
    "GenSurf::MultiSection": "GenSurf::Loft",
    "GenSurf::ConnectCurve": "GenSurf::BridgeCurve",
    "GenSurf::Corner": "GenSurf::CurveFillet",
    "GenSurf::ParallelCurve": "GenSurf::OffsetCurveOnSurface",
    "GenSurf::CurveOffset3D": "GenSurf::OffsetCurve3D",
    "GenSurf::ShapeFillet": "GenSurf::SurfaceFillet",
    "GenSurf::MultiExtract": "GenSurf::Extract",
    "GenSurf::Boundary": "GenSurf::BoundaryCurves",
    "GenSurf::Healing": "GenSurf::Heal",
    "GenSurf::CloseSurface": "GenSurf::MakeSolid",
}

_RAILS = {f"Guide{i}": f"Rail{i}" for i in range(1, 6)}

PROPERTY_RENAMES = {
    # as in the version that was shared on the forum before 0.34
    "GenSurf::Developable": {"Curve1": "Rail1", "Curve2": "Rail2"},
    "GenSurf::Loft": {
        "Guides": "Rails",
        "GuideSupports": "RailSupports",
        "GuideSupportRows": "RailSupportRows",
        "GuideContinuities": "RailContinuities",
        "Coupling": "Matching",
    },
    "GenSurf::BlendSurface": {"Coupling": "Matching"},
    "GenSurf::SweepExplicit": dict(_RAILS, Subtype="Mode"),
    "GenSurf::SweepLine": dict(_RAILS, Subtype="Mode"),
    "GenSurf::SweepCircle": dict(_RAILS, Subtype="Mode"),
    "GenSurf::SweepConic": dict(_RAILS, Subtype="Mode",
                                Tangency1="TangentSurface1",
                                Tangency2="TangentSurface2"),
    "GenSurf::CurveFillet": {"CornerType": "FilletPlane"},
    "GenSurf::OffsetCurveOnSurface": {"Constant": "Distance",
                                      "ParallelMode": "DistanceMode"},
    "GenSurf::OffsetCurve3D": {"PullingDirection": "DirectionRef"},
    # 0.35: a line goes from and to points or curves
    "GenSurf::Line": {"Point1": "From", "Point2": "To",
                      "MirroredExtent": "BothSides"},
}

_G = {"Position": "G0 Position", "Tangency": "G1 Tangent",
      "Tangent": "G1 Tangent", "Curvature": "G2 Curvature"}

ENUM_RENAMES = {
    "GenSurf::Loft": {"Matching": {"ArcLength": "By length",
                                   "Ratio": "By parameter"}},
    "GenSurf::BlendSurface": {"Continuity1": _G, "Continuity2": _G,
                              "Matching": {"ArcLength": "By length",
                                           "Parameter": "By parameter"}},
    "GenSurf::BridgeCurve": {"Continuity1": _G, "Continuity2": _G},
    "GenSurf::CurveFillet": {"FilletPlane": {
        "Corner On Support": "Support plane",
        "3D Corner": "Curves' plane"}},
    "GenSurf::BoundaryCurves": {"Propagation": {
        "Point continuity": "Connected",
        "Complete boundary": "Whole boundary",
        "Tangent continuity": "Tangent",
        "No propagation": "None"}},
    "GenSurf::SweepExplicit": {"Mode": {
        "With reference surface": "1 rail",
        "With two guide curves": "2 rails",
        "With pulling direction": "Rail + direction"}},
    "GenSurf::SweepLine": {"Mode": {
        "Two limits": "Between rails",
        "Limit and middle": "Rail 2 as middle",
        "With reference surface": "Angle to surface",
        "With draft direction": "Draft from direction"}},
    "GenSurf::SweepCircle": {"Mode": {
        "Three guides": "Through 3 rails",
        "Two guides and radius": "2 rails + radius",
        "Center and radius": "Center rail + radius",
        "Center and two angles": "Center rail + angles"}},
    "GenSurf::SweepConic": {"Mode": {
        "Two guide curves": "Tangent to 2 surfaces",
        "Five guide curves": "Through 5 rails"}},
}

LEGACY_DEFAULTS = {
    # 0.25 began to align the side edges of a blend with its supports;
    # blends saved before then were built with free ones.
    "GenSurf::BlendSurface": {"AlignStart1": False, "AlignEnd1": False,
                              "AlignStart2": False, "AlignEnd2": False},
    # 0.35 began to follow smooth borders; older ones extend what was picked
    "GenSurf::Extend": {"Propagation": "None"},
    # 0.35 began to carry on cuts that stop short; before, such a cut was
    # an error, or left a slit
    "GenSurf::Split": {"ExtendCuts": False},
    "GenSurf::Trim": {"ExtendCuts": False},
}


def _set_algo(obj, version):
    from freecad.GenSurf.features.base import ALGO_PROPERTY
    if not hasattr(obj, ALGO_PROPERTY):
        obj.addProperty("App::PropertyInteger", ALGO_PROPERTY,
                        "GenerativeSurfaces",
                        "Version of the geometry algorithm this feature "
                        "uses")
        obj.setEditorMode(ALGO_PROPERTY, 2)
    setattr(obj, ALGO_PROPERTY, version)


def _extract_rows(obj, saved_type):
    """Single-pick extract (Element / Propagation / SmoothAngle) and the
    multi-pick extract became one operator with per-row lists."""
    if saved_type == "GenSurf::MultiExtract":
        _set_algo(obj, 2)  # edges as wires, as it always built them
        return
    if not hasattr(obj, "Element") or hasattr(obj, "Elements"):
        return
    link = obj.Element
    mode = {"No propagation": 0, "Point continuity": 1,
            "Tangent continuity": 2}.get(obj.Propagation, 0)
    threshold = obj.SmoothAngle.getValueAs("deg").Value
    obj.addProperty("App::PropertyLinkSubList", "Elements", "Extract", "")
    obj.addProperty("App::PropertyIntegerList", "Propagations", "Extract",
                    "")
    obj.addProperty("App::PropertyFloatList", "Thresholds", "Extract", "")
    if link:
        linked, subs = link
        obj.Elements = [(linked, list(subs) if subs else [""])]
    obj.Propagations = [mode]
    obj.Thresholds = [threshold]
    for name in ("Element", "Propagation", "SmoothAngle"):
        obj.removeProperty(name)


def _blend_corners(obj, _saved_type):
    """0.25 to 0.34 had one option for all four corners of a Blend."""
    if not hasattr(obj, "Borders"):
        return
    aligned = obj.Borders == "Align to supports"
    for name in ("AlignStart1", "AlignEnd1", "AlignStart2", "AlignEnd2"):
        if not hasattr(obj, name):
            obj.addProperty("App::PropertyBool", name, "Blend", "")
        setattr(obj, name, aligned)
    obj.removeProperty("Borders")


def _in_lists(obj, group, links, sides, target):
    """Several links, and a switch for each, became two lists."""
    if not any(hasattr(obj, name) for name in links):
        return
    found = [getattr(obj, name, None) for name in links]
    if not hasattr(obj, target):
        obj.addProperty("App::PropertyLinkSubList", target, group, "")
    setattr(obj, target, [(link[0], list(link[1]) or [""])
                          for link in found if link])
    if not hasattr(obj, "OtherSides"):
        obj.addProperty("App::PropertyIntegerList", "OtherSides", group, "")
    obj.OtherSides = [int(getattr(obj, name, False)) for name in sides]
    for name in links + sides:
        if hasattr(obj, name):
            obj.removeProperty(name)


def _several_cutters(obj, _saved_type):
    """Before 0.35 there was one cutter."""
    _in_lists(obj, "Cut", ("Cutter",), ("KeepOtherSide",), "Cutters")


def _several_trimmed(obj, _saved_type):
    """Before 0.35 two elements were trimmed."""
    _in_lists(obj, "Trim", ("Element1", "Element2"),
              ("KeepOtherSide1", "KeepOtherSide2"), "Elements")


def _several_moved(obj, _saved_type):
    """Before 0.35 one element was moved."""
    if not hasattr(obj, "Source"):
        return
    link, group = obj.Source, obj.getGroupOfProperty("Source")
    if not hasattr(obj, "Elements"):
        obj.addProperty("App::PropertyLinkSubList", "Elements", group, "")
        obj.Elements = [(link[0], list(link[1]) or [""])] if link else []
    obj.removeProperty("Source")


def _several_combed(obj, _saved_type):
    """Before 0.35 a comb was of one curve."""
    if not hasattr(obj, "Curve"):
        return
    link = obj.Curve
    obj.addProperty("App::PropertyLinkSubList", "Elements", "Comb", "")
    obj.Elements = [(link[0], list(link[1]) or [""])] if link else []
    obj.addProperty("App::PropertyBool", "KeepScale", "Comb", "")
    obj.KeepScale = obj.Scale > 0
    obj.removeProperty("Curve")


def _old_line(obj, _saved_type):
    """Before 0.35 a line had four other types. What it was stays known, so
    that it is built as it was."""
    from freecad.GenSurf.features.line_before import NOW
    before = getattr(obj, "LineType", None)
    if before not in NOW:
        return
    obj.addProperty("App::PropertyString", "OldRule", "GenerativeSurfaces",
                    "Former type, from before version 3 of the algorithm")
    obj.setEditorMode("OldRule", 2)
    obj.OldRule = before
    obj.LineType = [NOW[before]]


#: types of a circle before 0.35: (type, size, where its points are now)
_CIRCLES = {
    "Center and radius": ("Around a center", "Radius", {}),
    "Center and point": ("Around a center", "Up to", {"Point1": "UpTo"}),
    "Two points and radius": ("Through or touching", "Radius", {
        "Point1": "First", "Point2": "Second"}),
    "Three points": ("Through or touching", "Up to", {
        "Point1": "First", "Point2": "UpTo", "Point3": "Second"}),
    "Center and axis": ("Around an axis", "Up to", {"Point1": "UpTo"}),
}
_EXTENTS = {"Whole circle": "Whole", "Start/End angles": "Angles",
            "Trimmed ends": "Arc", "Complementary": "Other arc"}


def _old_circle(obj, _saved_type):
    """Before 0.35 a circle had five other types, and its points were
    numbered."""
    found = _CIRCLES.get(getattr(obj, "CircleType", None))
    if found is None:
        return
    kind, size, places = found
    for old, new in places.items():
        link = getattr(obj, old, None)
        obj.addProperty("App::PropertyLinkSub", new, "Circle", "")
        if link:
            source, subs = link
            shape = getattr(source, "Shape", None)
            # a whole curve with one corner stood for that corner
            if not any(subs) and shape is not None and shape.Edges and \
                    len(shape.Vertexes) == 1:
                subs = ["Vertex1"]
            setattr(obj, new, (source, list(subs)))
    if kind == "Around an axis":
        obj.Center = None       # it was not used
    for name, values in (("CircleType", [kind]), ("SizeBy", [size]),
                         ("Extent", [_EXTENTS[obj.Limitation]])):
        if not hasattr(obj, name):
            obj.addProperty("App::PropertyEnumeration", name, "Circle", "")
        setattr(obj, name, values)
    if kind == "Through or touching" and size == "Radius":
        obj.addProperty("App::PropertyInteger", "Solution", "Circle", "")
        obj.Solution = int(obj.SecondSolution)
    for name in ("Point1", "Point2", "Point3", "Limitation",
                 "SecondSolution"):
        obj.removeProperty(name)


CUSTOM_STEPS = {
    "GenSurf::Circle": [_old_circle],
    "GenSurf::Line": [_old_line],
    "GenSurf::CurvatureComb": [_several_combed],
    "GenSurf::BlendSurface": [_blend_corners],
    "GenSurf::Extract": [_extract_rows],
    "GenSurf::Split": [_several_cutters],
    "GenSurf::Trim": [_several_trimmed],
    "GenSurf::Translate": [_several_moved],
    "GenSurf::Rotate": [_several_moved],
    "GenSurf::Scale": [_several_moved],
    "GenSurf::Symmetry": [_several_moved],
}


# -- type identifiers ------------------------------------------------------


def current_type(type_id):
    """The current type identifier for a possibly old one."""
    seen = set()
    while type_id in TYPE_RENAMES and type_id not in seen:
        seen.add(type_id)
        type_id = TYPE_RENAMES[type_id]
    return type_id


def legacy_defaults(type_id):
    return LEGACY_DEFAULTS.get(type_id, {})


# -- legacy proxy modules --------------------------------------------------


def _resolve(target):
    module_name, class_name = target.split(":")
    module = __import__(module_name, fromlist=[class_name])
    return getattr(module, class_name)


def alias_module(old_module):
    """A stand-in for a module of ``LEGACY_PROXIES``, under its old name."""
    mod = types.ModuleType(old_module)
    mod.__doc__ = "Alias of a renamed GenSurf module, for old documents."

    def __getattr__(name):
        classes = LEGACY_PROXIES[old_module]
        if name in classes:
            return _resolve(classes[name])
        raise AttributeError(f"module {old_module!r} has no attribute "
                             f"{name!r}")

    mod.__getattr__ = __getattr__
    return mod


# -- object migration ------------------------------------------------------


def _rename_property(obj, old, new):
    """Move ``old`` to ``new`` (same type, group and documentation),
    carrying the value and any expression bound to it."""
    if not hasattr(obj, old) or hasattr(obj, new):
        return False
    ptype = obj.getTypeIdOfProperty(old)
    group = obj.getGroupOfProperty(old)
    doc = obj.getDocumentationOfProperty(old)
    expression = None
    for path, expr in list(getattr(obj, "ExpressionEngine", []) or []):
        if path == old:
            expression = expr
    obj.addProperty(ptype, new, group, doc)
    if ptype == "App::PropertyEnumeration":
        setattr(obj, new, list(obj.getEnumerationsOfProperty(old) or []))
    setattr(obj, new, getattr(obj, old))
    if expression is not None:
        obj.setExpression(old, None)
        obj.setExpression(new, expression)
    obj.setEditorMode(new, obj.getEditorMode(old))
    obj.removeProperty(old)
    return True


def _rename_enum_values(obj, prop, mapping):
    if not hasattr(obj, prop):
        return
    values = list(obj.getEnumerationsOfProperty(prop) or [])
    current = getattr(obj, prop)
    if not any(v in mapping for v in values):
        return
    setattr(obj, prop, [mapping.get(v, v) for v in values])
    setattr(obj, prop, mapping.get(current, current))


def migrate(obj, proxy=None):
    """Bring a restored object up to the current names. Returns the type
    identifier the object was saved with (useful to custom steps)."""
    saved_type = getattr(obj, "GSType", "") or \
        getattr(proxy, "Type", "") or ""
    new_type = current_type(saved_type)
    if hasattr(obj, "GSType") and obj.GSType != new_type:
        obj.GSType = new_type
    if proxy is not None:
        proxy.Type = new_type

    for old, new in PROPERTY_RENAMES.get(new_type, {}).items():
        _rename_property(obj, old, new)
    for prop, mapping in ENUM_RENAMES.get(new_type, {}).items():
        _rename_enum_values(obj, prop, mapping)
    for step in CUSTOM_STEPS.get(new_type, ()):
        step(obj, saved_type)
    return saved_type
