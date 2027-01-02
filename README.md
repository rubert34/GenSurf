# GenSurf — Generative Surfaces for FreeCAD

A generative surfacing workbench, built natively on FreeCAD's
parametric core.

GenSurf brings history-based surface modelling to FreeCAD: construction
curves first, surfaces on top, everything parametric, everything
organised in **construction sets** that keep helper geometry apart from
the surfaces that matter. GenSurf is an independent project with its
own operators, vocabulary and interface.

## What's inside

**40 parametric operators** on five task toolbars (GenSurf Sets,
GenSurf Curves, GenSurf Surfaces, GenSurf Edit and GenSurf Inspect under
View → Toolbars; the GenSurf menu has the same groups), with fly-out
groups that bring related operators together:

- **Sets** — Construction Set and Set Active / Inactive (also on the
  right-click menu of every set): new curves, sketches and surfaces land
  in the active set, marked with a check in the tree; with no active set
  they go to the top level of the document.
- **Picking** — every input takes edges, corners and faces by a click in the
  3D view or in the model tree. Where several lie on each other, the panel
  says what else is there, and one click takes that instead.
- **In an open sketch** — Sketch Bridge, beside the fillets in FreeCAD's
  Sketcher Tools toolbar: joins two curve ends with a curve that is as curved
  as they are, or tangent, and stays so when the sketch changes.
- **Curves** — Sketch GS (FreeCAD's sketches: click a plane or a flat face and
  draw), Point GS (eight definitions, by
  a click or by numbers, several points at once), Line GS (between points,
  touching curves, along a direction, axis, midway; a rule for each end) and
  Plane GS (twelve definitions, several planes at once), plus four groups:
  - *Curve shapes:* Circle GS (around a center or an axis, through points or
    touching up to three curves; arcs), Polyline GS (with a radius at the
    corners), Spline
    (point table, per-point tangents from a line, a curve, a face or
    typed numbers, and tensions), Helix GS (pitch / revolutions /
    height, taper, winding sense), Spiral GS, Spine (across planes, or exactly in the
    middle between two rails).
  - *Curve fillet & bridge:* Curve Fillet (trimming, choice among the
    possible fillets), Bridge Curve (G0 / G1 / G2 at each end, with
    tension), Smooth Curve (takes gaps, angles and curvature jumps out of a
    curve, within a largest deviation).
  - *Offset curves:* Offset Curve on Surface (straight or along the
    surface, through a point, changing distance, several at once, sharp or
    round corners, up to the border), Offset Curve 3D.
  - *Derive curves:* Extract (several faces or edges at once, each with
    its own propagation, or their complement), Boundary Curves
    (propagation and limits), Isoparametric Curve, Intersection GS,
    Projection, Two-View Curve (in space, from its two views), Extremum
    (height, distance or angle), Nearest Piece (one piece of a result
    that has several).
- **Surfaces**
  - *Basic surfaces:* Extrude GS, Revolve GS, Sphere GS, Offset Surface
    (or the solid between a surface and its offset).
  - *Surfaces from curves:* four sweeps, one per profile — Sweep Curve
    (1 rail, 2 rails, rail + direction), Sweep Ruled (between rails,
    rail 2 as middle, angle to a surface or curve, draft from a direction,
    tangent to 1 or 2 surfaces), Sweep Arc (through 3 rails, 2 rails +
    radius, around a center rail, tangent to a surface from 1 or 2 rails)
    and Sweep Conic (exact rational conics tangent to 2 surfaces, or
    through 3, 4 or 5 rails); lengths, angles, radii and scale can change
    along the rail; those that touch a surface can be joined with it; Loft GS (sections and any number of rails, with G0 / G1 / G2
    set for each end section and border rail by itself, measured on the
    finished surface; optional spine; seam point and direction per
    section, matched automatically, with a twist warning; sections
    matched by length, by parameter, at vertices, tangent breaks or
    curvature breaks, or at points picked by hand); Fill (one surface that
    continues every neighbour, G0 / G1 / G2 per edge, measured; holes,
    points and curves inside); Blend (G0 / G1 / G2 per side, with tension; each of
    its four corners in line with the support or free);
    Network (through a grid of crossing curves, with a continuity for each
    border);
    Developable Surface (the panel between two rails that can be cut from
    a flat sheet, with its flat shape and bending lines).
- **Edit**
  - *Cut & combine:* Cut GS (one or more cutters at once; keep a part, the
    rest, or all parts), Trim GS (two or more elements cut each other and
    are joined); both carry on a cut that stops short, and the part to keep
    is clicked in the 3D view. Untrim (all of a face, its holes, its outline
    or single edges, and what was cut off a curve), Join GS (connectivity, manifold and tangency
    checks), Make Solid (caps planar openings).
  - *Edges & fillets:* Surface Fillet (also across joined faces) and Edge
    Fillet, by a radius or a width, constant or changing along the edge,
    each round or curvature-continuous with a true arc in the middle, also
    where three edges meet. Surface Fillet also across three supports, up to
    a contact line, along a spine, and between supports that do not meet.
    Both with conic sections, too. Edge Fillet and Chamfer GS also on a part
    of an edge: between points, planes or surfaces, or a length short of its
    ends. Edge Fillet can also end on an edge that stays as it is, follow a
    spine, and close corners with one smooth surface.
  - Extend: curves past their ends and surfaces past their edges, by a
    length or up to another element; or shortens them there. Natural continues the underlying
    mathematics exactly; Tangent goes straight on, Curvature in an arc.
    The result is combined with the element, as one curve or surface where
    possible, or separate.
  - Meet Edge: one edge of a surface, or two opposite ones, made to meet
    another surface in position, tangent or with its curvature; the original
    stays as it is
  - *Transform:* Translate (along a direction, point to point, or X Y Z),
    Rotate GS (by an angle, onto an element, or through points), Scale GS
    (by a ratio, to a size, or per axis), Symmetry (also joined into one),
    Reposition (from one coordinate system to another).
  - Heal GS: geometry repair, small-edge clean-up, simplification.
- **Inspect** — Zebra: stripes on the selected surfaces, or on everything
  visible, that show how smoothly they flow into each other. Switched on
  and off like a view; the stripes follow while you go on working. They
  are drawn on a fine mesh of their own, with the direction of the surface
  taken from its mathematics, so a kink in a stripe is a kink in the
  surface. Curvature Comb: on curves, on a surface's own lines, or on
  sections by planes; it says how large the step is where pieces meet.

A tool whose name FreeCAD already uses ends with "GS", for GenSurf: Loft
GS is not the Loft of FreeCAD's Part workbench.

Every operator has a pick-driven task panel (select inputs in the 3D
view, set parameters, OK / Apply / Cancel), idles quietly until its
inputs are complete, and recomputes parametrically when upstream
geometry changes. The terms GenSurf uses are defined in
[docs/glossary.md](docs/glossary.md).

### Panels cut from a flat sheet

For hulls in plywood or metal, ducts, transitions and card models: pick
two rails and Developable Surface finds the straight lines along which a
sheet can bend from one to the other without stretching. It adds fans
where one rail runs on alone, cones at corners, and says in plain words
whether the panel flattens exactly or by how much it twists. The flat
shape is an object of its own: it follows every change and is ready to
export and cut. It has no allowance for the thickness of the sheet.

![A hull side and its flat shape](docs/images/gensurf-developable.png)

## Screenshots

The demo model: construction sets in the tree, the task toolbars, and a
G2 Blend between two extruded surfaces.

![GenSurf workbench with the demo model](docs/images/gensurf-overview.png)

Editing the Blend: picked curves and supports, G2 continuity on both
sides, and side edges in line with the supports at all four corners.

![Blend task panel](docs/images/gensurf-blend-panel.png)

Curvature Comb on the two character curves the surfaces are built from.

![Curvature combs on the demo's character curves](docs/images/gensurf-curvature-comb.png)

The task panels shown are the current ones; a redesigned panel layout is
in progress. `tools/capture_screenshots.py` retakes these images.

## Installation

**Addon Manager (custom repository):** Edit → Preferences → Addon
Manager → Custom Repositories, add this repository's URL, then install
*GenSurf* from the Addon Manager and restart FreeCAD.

**Manual:** clone or download this repository into your FreeCAD `Mod`
directory (`~/.local/share/FreeCAD/Mod/` on Linux,
`~/Library/Application Support/FreeCAD/Mod/` on macOS,
`%APPDATA%\FreeCAD\Mod\` on Windows) and restart FreeCAD.

Then select the **GenSurf** workbench from the workbench selector.
GenSurf needs FreeCAD 26.3 or newer (0.32.0 was the last version tested
on 1.1).

## Status & quality

Active development. The geometry work is validated by a suite of
**more than 1,700 headless regression tests** that run against FreeCAD's
own core on every change — each operator's mathematics (continuity
conditions, extrapolation, conic exactness, propagation semantics) is
verified numerically, not just visually.

Documents saved with earlier GenSurf versions keep opening and
recomputing identically: renamed operators, options and values are
migrated when the document loads, and a geometry algorithm that changes
keeps its old behaviour for existing objects until you choose
"Upgrade to current algorithm". See [CHANGELOG.md](CHANGELOG.md).

Some advanced options are intentionally not implemented yet; each
operator's source docstring states precisely what is covered and what
is skipped, so nothing is silently approximated.

## Reporting issues

Please report problems as
[GitHub issues](https://github.com/rubert34/GenSurf/issues), and
include three things: **what you were trying to achieve**, **what
went wrong** (with a screenshot and, if possible, the .FCStd file),
and **what you expected to happen**. That format makes issues
reproducible — and reproducible issues get fixed fast.

## Project layout

```
GenSurf/
├── package.xml            addon metadata
├── freecad/GenSurf/
│   ├── init.py            loads the former names at every start
│   ├── init_gui.py        workbench + toolbars (GUI only)
│   ├── containers/        construction sets, active-set logic
│   ├── features/          feature framework + one file per operator
│   ├── migrations.py      old → new names for older documents
│   ├── resources/icons/   generated by tools/gen_icons.py
│   └── ui/                commands, picking, number fields, panels
├── gensurf/               the former name, for files saved before 0.35
├── docs/                  glossary, OCCT notes, third-party licences
└── tests/                 headless pytest suite (no GUI required)
```

Each feature is one file declaring `TYPE_ID`, a `PROPERTIES` table and
a `build(obj) -> Part.Shape` method, plus one `register(...)` line.
Run the tests headlessly with:

```
FREECAD_LIB=/path/to/freecad/lib python3 -m pytest tests/ -v
```

## Development

GenSurf is developed by rubert34, with implementation by Claude
(Anthropic). The workflow: each operator is designed around what the
user wants to achieve, drawing on the mathematics of surface modelling,
implemented as a self-contained parametric feature, covered by numeric
regression tests, and validated in an interactive FreeCAD session
before release.

Work in progress is on the `develop` branch; `main` holds finished
versions, and every one of them is a
[release](https://github.com/rubert34/GenSurf/releases). Pull requests
go to `develop`.

The texts in the tools and panels can be translated: see
[the translations folder](freecad/GenSurf/resources/translations).

License: LGPL-2.1-or-later (see LICENSE).
