# Changelog

All notable changes to GenSurf. Versions follow the addon version in
`package.xml`; the format follows [Keep a Changelog](https://keepachangelog.com/).
Entries before 0.29 are back-filled from the git history and use the
current names of the operators.

## [0.37.0] — 2027-01-02

### Added
- Sketch Bridge, for a sketch that is open: joins two curve ends with a curve
  that is as curved as both of them where it meets them, or only tangent. The
  button is beside the fillets in FreeCAD's Sketcher Tools toolbar, and at the
  end of the Sketch menu. Click the two curves, near the ends to join; they
  can also be selected before. Lines, arcs, open splines and projected edges
  will do. The bridge keeps the curvature while the sketch is dragged and when
  a dimension changes, by constraints that every FreeCAD has: the sketch
  works without GenSurf too. Drag its poles to shape it. Where it meets an
  ellipse, another conic or a projected spline it has the curvature when it is
  made, and stays tangent after that; a message says so.
- Where edges or corners of several surfaces lie on each other, every panel
  says what else is there after a click, below the input that was filled:
  "Also here: Right.Edge4". A click on that button takes it instead, and so
  do the Up and Down keys while the mouse is still at the place. The surface
  that it belongs to lights up while the mouse is on the button.

## [0.36.1] — 2027-01-02

### Fixed
- Blend, and Loft GS between two sections: with a surface to continue on one
  side only, the other side is free now. The surface bends one way all along;
  it used to arrive there along the straight line between the two curves,
  which gave it an S. Surfaces made before keep their shape: right-click one
  and choose Upgrade to current algorithm.

## [0.36.0] — 2027-01-02

### Added
- Sketch GS, in place of FreeCAD's New Sketch in the Curves toolbar. It takes
  the plane or flat face that is selected, or the plane in the panel that is
  open; otherwise it asks, and the next click on a plane or flat face opens
  the sketch. A selected sketch opens again. A plane can be clicked on its
  border, and one of several planes by itself.
- Translate, Rotate, Scale, Symmetry and Reposition take an edge of a surface
  or a solid, or a corner, by itself: the result is a curve or a point, and
  the surface stays visible. A click on a face is still for the whole object.
- Every text in the panels, and every message in them, can be translated. The
  texts are in `freecad/GenSurf/resources/translations`, with how to add a
  language. There is none yet.

### Changed
- Planes are drawn like those of an origin: as large at every zoom, and seen
  through. FreeCAD's size for datum planes counts for them. Fit All looks at
  where a plane is, not at how large it is drawn. The size of the face that
  FreeCAD's own tools work with is still in the property editor.

### Fixed
- Surface Fillet sometimes failed along a contact line, with "the fillet and
  what is left of the supports do not fit together": rounding could leave an
  edge without length at one of its corners.

## [0.35.0] — 2027-01-02

### Added
- New Sketch, FreeCAD's own, is in the Curves toolbar. The sketch goes on the
  plane or flat face that is selected, and into the active Construction Set.
- Point does more:
  - *On curve*: by a share, by a length along the curve, by a straight
    distance or by a distance in a direction; from either end or from a
    point; one or several, or as many as there is room for. A click on the
    curve puts the point there.
  - *On plane*: at two distances from a point, in axes that stay with the
    document however the face was drawn; can be dropped onto a surface from
    there. *On surface*: where it is clicked, or a length over the surface
    from a point in a direction.
  - *Coordinates* in the axes of a coordinate system or a plane; new axes
    leave the point where it is.
  - *Between* along a curve, and several points evenly between.
  - New: *Centroid*, and *Parallel*, where a curve runs along a direction.
    *Center* takes spheres, rings and splines that are circles.
  - What is selected before the tool starts chooses the definition.
- Spine, *Between rails*: a curve that is exactly as far from one rail as from
  the other, not just halfway by length. Lines and arcs stay lines and arcs.
  It has a corner only where both rails have one; where one rail alone has a
  corner or a very tight bend, it goes on smoothly and the panel says where.
  *Full length* leads it on until planes across it have passed the ends of
  both rails, so that a surface along it is not cut short. *Ratio* puts it
  nearer to one rail. Two curves selected before the tool starts are taken as
  rails.
- Spine, *Across planes*, can be closed.
- Translate, Rotate, Scale and Symmetry do more:
  - Several elements at once. A click on any face picks the whole element.
  - *Result*: the moved elements alone, or *Both*, with the originals.
  - Translate: along a direction, from one point to another, or by X, Y and
    Z in the axes of a coordinate system. Rotate: by an angle, until a
    point, line or plane comes onto another one, or through points.
  - *Copies*: repeat the move; the distance or angle is that between two
    copies, or that to the last one. A whole turn is shared out evenly.
  - Scale: by a ratio, to a size (pick what to measure and say how long it
    should be), or by a ratio for each axis.
  - Symmetry, *Joined*: both halves in one surface, curve or solid. The
    panel says at what angle they meet.
  - A mirrored or evenly scaled circle, plane or cylinder is still one. It
    used to become a free-form shape, slightly off.
  Features in existing files stay as they are until you right-click them and
  choose "Upgrade to current algorithm".
- Reposition (GenSurf Transform): moves elements from one coordinate system
  to another, or from one datum plane to another.
- Untrim (GenSurf Edit, Cut & combine): takes trims off again.
  - Pick a face for everything at once, its holes only or its outline only;
    an edge of a hole for that hole; an edge of the outline for that edge.
    The edges next to it go on until they meet, or a straight line closes
    the gap. Several picks at once; other faces stay as they are.
  - Curves too: what was cut off at their ends.
  - After a Cut or a Trim in the same document, the element comes back as it
    was before. In other files, imported ones too, a free-form surface or a
    spline goes back to its own limits. Planes, cylinders and extruded
    surfaces have none: they reach as far as the furthest points of what is
    left. The panel says which limits it used.
  - *Full Turn*: cylinders, cones and arcs go all the way round.
- Plane has twelve definitions instead of one: Offset, Parallel (through a
  point), At an Angle, Midway (between two planes), Three Points, Two Lines,
  Point and Line, Flat Curve, Best Fit (closest to any points and curves),
  Across a Curve, Tangent, and Equation.
  - Select something first and the tool picks the definition that fits it.
    The panel shows the inputs of that definition only.
  - *Planes*: several at once. Each a step further for Offset and At an
    Angle; shared out evenly between two planes or along a curve.
  - Tangent goes through a point beside a cylinder or a cone, or lies
    parallel to a plane. *Opposite* gives the other plane that fits.
  - It says how far the points of Best Fit are from the plane, and where two
    lines pass each other instead of meeting.
- Edge Fillet and Surface Fillet have a second kind of fillet: *Continuity*,
  Curvature. Its sides continue the curvature of the faces, so that a
  reflection runs over them without a kink, and its middle is still a true
  arc.
  - *Lead In*: how much further out the fillet starts than a round one with
    the radius of its arc. More of it gives softer sides and a shorter arc.
  - *Radius Of*: the radius is that of the arc in the middle, or that of the
    round fillet it replaces, which touches the faces along the same lines.
  - Corners where three such edges meet get one patch that continues the
    curvature of all three fillets and of the three faces.
  - The panel says which radius came out, how much of the turn the arc takes
    and how close the sides are. Where the faces meet at such a sharp angle
    that no arc would be left, the radius grows, and it says so.
- Surface Fillet does what a ball does that rolls between the supports, also
  where they do not meet:
  - *Three supports*: the fillet touches all of them and takes the place of
    the one in the middle. Its radius follows, and the panel says it.
  - *Contact line*: pick a curve on one support, and the fillet touches the
    support there. Its radius follows along the way.
  - *Spine*: sections square to a curve, instead of those of a ball.
  - *Section*: round, or a conic that is fuller or flatter and touches the
    supports along the same lines.
  - *Ends*, where one support ends before the other: smooth or straight from
    one border to the other, or square at the shorter or the longer one.
  - Each support can be cut and joined to the fillet, or left as it is.
  - If there is no fillet, the panel says which radius would fit, or which
    side of a support to take. Where a fillet stops early, it says why.
  - It steps in by itself where a rounded edge fails.
- An error that GenSurf did not expect is now said in the panel as well.
- Edge Fillet and Surface Fillet can change along the edge:
  - *Changing*: one radius at the start, one at the end, and any number in
    between. Click on the edge, or on the fillet, to add a place; the list in
    the panel has its percentage and radius. Start, end and places are named
    in the 3D view.
  - *Between*: *Smooth* has no jump in curvature along the fillet and never
    goes beyond the radii given; *Straight* changes evenly.
  - Around a closed edge the fillet ends as it starts. Fillets that meet in a
    corner all start there.
- Edge Fillet and Surface Fillet can be given by *Width*, from one contact
  line straight across to the other. The two lines then run side by side,
  whatever the angle between the faces does. The width may change, too.
- Both work with round and with curvature-continuous sides. The result is
  measured and corrected, and the panel says how close it is.
- Edge Fillet and Chamfer can be on a part of an edge:
  - *Limits*: points on the edge, or planes, datum planes and surfaces that
    cross it. One limit: the fillet goes up to there; two: it is between
    them. *On the other side of the limits* turns that around.
  - *Stop short at start* and *at end*: a length that stays sharp. The 3D
    view shows which end is which.
  - Where it ends before the edge does, a flat or matching face closes the
    step. In a surface that is a choice, in a solid it always does.
  - *Result*: *Combined*, or *Separate* for the fillet or chamfer alone.
- Edge Fillet: *Section* Conic, with a parameter from 0.05 (flat) to 0.95
  (full), constant or changing. It touches the faces along the same lines as
  a round fillet of that radius.
- Edge Fillet: *Untouched edges*. Where the fillet is wider than the face
  beside it, it ends on the edge you pick, which stays exactly as it is. The
  radius stays; the fillet is tangent to the other side only.
- Edge Fillet: *Spine*. Sections square to a curve instead of a rolling ball.
- Edge Fillet: *Corner Reach*. Where three or more fillets meet, they end
  that far before the corner, and one smooth surface closes it.
- A radius that is too large is refused with the largest one that fits.
- Blend: each of its four corners can be aligned by itself. *Align sides 1*
  and *Align sides 2* have a Start and an End button: where one is on, the
  side edge continues the border of the support there. While the panel is
  open the corners are named in the 3D view, blue where aligned and grey
  where free. Start is the end where curve 1 starts, for both curves.
- Developable Surface: a third choice for Start and End, *Spread*. The
  surface reaches the line between the ends of the rails without an extra
  face there; the panel twists a little for it, and the panel window says
  by how much.
- Extend does much more:
  - *Result*: Combined (the element with its extension) or Separate (the
    extension alone).
  - *Limit*: a length, or up to a surface, plane or curve. The new edge lies
    exactly on that element.
  - Several picks at once: both ends of a curve, or several edges of a
    surface, with the corners between them filled. *Propagation* follows
    the smooth border from one pick, across joined faces; the other faces
    stay in the result.
  - Trimmed edges, the edges of holes, and the rims of tubes cut at an angle.
  - Natural gives one curve or one surface without a joint, instead of two
    pieces. Tangent and Curvature do too where the element is straight or
    round there anyway.
  - Even Length: the same length all along the edge.
  - It says when an exact continuation starts to curl up, closes, or
    cannot go that far.
  - *Shorten*: takes a length off instead, at the ends of a curve or along
    the edges of a surface, in every mode. It is a negative length. Up to
    does the same where the chosen element crosses the curve or surface.
  Extend features in existing files stay as they are until you right-click
  them and choose "Upgrade to current algorithm".
- Cut (called Split before) and Trim:
  - Several cutters at once, in any order; one may end at another. Trim
    takes more than two elements.
  - Click the part to keep in the 3D view, where the parts are labelled, or
    step through them with Previous and Next.
  - *Keep*, in Cut: the picked part, the rest, or all parts.
  - *Extend Cuts*: a cutter that stops short no longer fails. The cut goes on
    to the border as the cutter itself would, so a small plane or cylinder
    cuts like a large one; where that leads nowhere, it goes straight ahead.
  - A cutter that does nothing is named and left out.
- Curvature Comb works on surfaces too, and on several elements at once.
  - *Sections*: the surface's own lines (U, V or both), planes side by side,
    planes square to a spine, or the border. A number of them, or one at
    every whole multiple of a distance.
  - A section runs on from face to face, also where faces are not joined,
    and the panel says by how much direction and curvature differ where
    pieces meet. The largest step is marked in the 3D view, and so are the
    smallest radius and the places where a line starts to bend the other
    way.
  - *Keep Scale*: the teeth keep their scale when the shape changes, to
    compare before and after.
  - The teeth cannot be picked any more and are not exported: they are no
    longer part of the shape. Existing combs follow when they recompute.
- Isoparametric Curve (GenSurf Curves, Derive curves): a surface's own lines
  as curves, along U, V or both. Click the surface where the line should go,
  and click again to move it; or pick points, or spread several evenly. The
  curves are exactly on the surface and as simple as it is. They stop at
  trims and holes, and run on over the faces next to them.
- Extremum: where a curve, surface or solid is highest along a direction,
  farthest from a point, axis or plane, or turned the most around an axis.
  Level edges and faces come out whole; where several places tie, more
  directions choose. The value is shown, and can be used in formulas.
- Nearest Piece: keeps one piece of a result that has several, the nearest to
  something or the farthest. Intersection, Projection, Cut, the offset curves
  and Isoparametric Curve offer it in their panel when they give more than
  one piece (*Keep One Piece*).
- Offset Curve on Surface does more:
  - Pick a point, and the curve goes through it; the distance follows.
  - *Along the curve*: the distance is constant, or changes evenly or
    smoothly to another one at the end.
  - *Curves per side*: several at once, each a step further.
  - *Corners*: sharp or round, on flat supports and on faces of any shape.
  - *Up to the border*: an open curve goes on until the support ends.
  - It goes on over the edges between faces, rounded ones too. What would
    come closer to the curve than the distance is left out, and the panel
    says so.
  - Lines stay lines and circles stay circles.
- Offset Curve 3D: sharp or round corners. Seen along the direction, the
  result keeps its distance everywhere. A coil stays a coil, and a curve that
  passes over itself is not cut there.
- The sweeps have eight more ways to define their section:
  - Sweep Ruled: *Angle to curve* (measured from the way to a second
    curve), *Tangent to surface* (from the rail to where the line touches)
    and *Tangent to 2 surfaces* (like a belt around two wheels).
  - Sweep Arc: *2 rails + tangent surface*, *Rail + radius + tangent
    surface* and *Rail on surface + radius*.
  - Sweep Conic: *Through 3 rails* (tangent to a surface at both ends) and
    *Through 4 rails* (tangent at the first one).
  - Where several lines or arcs fit, the panel says how many, and *Solution*
    picks one. It stays the same one all along the rail.
  - *Join with surface* cuts the surface off where the sweep touches it and
    joins the two smoothly.
- Zebra (GenSurf Inspect): black and white stripes on the selected surfaces,
  or on everything visible, to see how smoothly they flow into each other.
  - A view, switched on and off with its button; nothing is added to the
    document. OK closes the panel and the stripes stay while you use other
    tools, and follow every change.
  - *Reflection*: the stripes run over the surface as you turn the model.
    *Fixed*: they stay on the model, along X, Y or Z.
  - The number of stripes, how much is black, and whether edges are shown.
  - Each surface gets a fine mesh of its own, whatever its display settings.
- Meet Edge (GenSurf Edit): changes a copy of a surface so that one of its
  edges, or two opposite ones, meets another surface in position, tangent or
  with its curvature. The rest of the surface changes as little as possible, or
  not at all beyond the *Reach*. The panel shows distance, angle and curvature
  before and after, and says where the aim cannot be met.
- All panels share one look: plain labels, hover help everywhere, rarely used
  options under *Advanced*, and no options that do nothing in the current
  mode. Messages say in plain words what is wrong and what to pick.
- Network (GenSurf Surfaces): a surface through a grid of crossing curves. Pick
  them in any order; the tool finds the crossings and sorts them into two
  directions. Both count the same, and the surface goes through all of them.
  A point can be a side, the grid can go round, and each border can continue a
  support, tangent or with its curvature. Curves that miss each other by a
  little are accepted, and the panel says by how much.
- Fill is new: one surface that continues every neighbour.
  - Each edge has its own continuity, and the list shows what was reached.
  - Holes, points and curves inside, and a *Bulge*.
  - *Four Sides* where the ring has four corners, or a larger surface cut
    along the ring.
  Fills in existing files stay as they are until you right-click them and
  choose "Upgrade to current algorithm".
- Smooth Curve (GenSurf Curves, Curve fillet & bridge): takes small gaps, slight
  angles and jumps of the curvature out of a curve, and never goes further
  from it than the largest deviation that you give; the panel shows how far
  it really is.
  - *Around breaks* replaces a short stretch on both sides of each break.
    Everything else stays exactly what it was, lines lines and arcs arcs.
  - *Whole curve* puts one smooth curve from corner to corner, for curves of
    very many pieces.
  - Real corners stay. Points and pieces can be kept as they are, and the
    result can stay on a surface.
- Two-View Curve: the curve in space that looks like one curve from one side
  and like another from another side, such as a line drawn in side view and
  in plan.
- Polyline: straight lines from point to point, open or closed, with one
  radius for all corners or one of its own for a corner.
- Spiral: flat, around a point; by end radius, pitch, turns or length, and
  three ways to grow.
- Line has fewer and wider types. Each end goes to a point or touches a curve;
  *Along a direction* covers lines, curves, planes and surfaces, with an
  angle; new are *Axis*, *Where planes meet* and *Midway*. Each end has its
  own rule: a distance, up to an element, or endless.
- Circle: *Around a center*, *Around an axis*, or *Through or touching*, each
  by a radius, a diameter, or up to one more point or curve. So a circle can
  touch two or three curves.
- Line and Circle start with the solution nearest to where the curves were
  clicked; *Another Solution* goes on to the next. Lines and circles in
  existing files stay as they are.
- Sweeps: a length, angle, radius, conic parameter or scale can change along
  the rail: *Linear* or *Smooth* from start to end, with more values in
  between, or as a *drawn curve* says. A click on the rail adds a place. An
  angle can make whole turns on the way. Sweep Curve has a *Scale*.
- Loft: *Matching points*. Click vertices or points on the sections that
  belong together, and the surface runs from one to the next. Each point
  finds its own section; a section without any takes the places in between.
  The surface stays one smooth face across them, unless the sections have a
  corner there. On closed sections the first point of each is the seam.
- When an input is deleted that a tool can do without (the direction of a
  move, a limit, a support), the tool says so and keeps its last result,
  until something else is picked or its panel is left with OK. It used to fall
  back to a default without a word: a move along a line became one along Z.
- Loft is rebuilt around its rails and supports:
  - Any number of rails, also between the borders.
  - Position, Tangent or Curvature on each rail along the border and on the
    first and last section, in any combination, each with its own support.
    Supports along rails and on the sections can be used together.
  - *Spine*, optional: planes across it decide which points of the rails
    belong together. Without one, GenSurf goes from section to section.
  - A corner in a rail gives an edge in the surface, where it was rounded.
  - *Align sides*: where no rail runs along a side, its edge continues the
    borders of the supports, so that the surface fits the ones beside it. It
    went straight from corner to corner before.
  - The panel says how close the finished surface is: to the sections and
    rails, to tangent, and to the curvature of the supports.
  - Where not everything can hold, for instance a section that meets a
    support at an angle, the sections and rails are kept and the panel says
    which two are in conflict. It also says so when a surface doubles back
    on itself.
  Lofts in existing files stay as they are until you right-click them and
  choose "Upgrade to current algorithm".
- The names and hints of the tools, toolbars and menus can be translated.
- `SECURITY.md`, and checks that run on GitHub for every change: the
  code, `package.xml` and the whole test suite on FreeCAD 26.3.

### Fixed
- What is picked on a fillet whose radius changes is no longer lost when the
  model below it changes.
- Fillets and chamfers no longer change the surface they are made on. One of
  its corners could become loose by as much as the size of the model, and
  what was built on it later failed or came out wrong, without a word.
- Blend: far weaker creases across the surface where a curve bends most, such
  as at the points of a spline. The edges meet their supports as closely as
  before.
- Cut GS: a body with a round fillet can be cut down its middle. Where the
  fillet's own seam lies in the cut, it was refused with "the cutter does not
  go all the way through".
- Trim and Cut: a cut that is carried on to the border leaves a smooth
  border, and is faster.
- Curvature fillets along very long edges stay on both faces up to the end.
- Offset Curve on Surface: a line up to the border ends exactly on it,
  without a tiny curl, and can cut the surface.
- Edges and faces picked on a joined Symmetry, on Join GS, Make Solid and
  other results made of several faces are no longer lost when sizes before
  them change. FreeCAD gives elements of the same name a random number at
  each recompute; GenSurf gives them a name that lasts. Picks in older files
  are carried over.
- Picks on lofts, sweeps and joined or closed results no longer move to
  another edge when a sketch before them gets one more line: they are found
  again, or the tool says which pick is gone.
- Symmetry, *Joined*, works on surfaces with a pole.
- Intersection, and cuts that are carried on, give smooth curves, not
  polygons of thousands of pieces.
- Edge Fillet with curvature-continuous sides or conic sections also works
  where three edges meet beside a strongly curved wall, and on long strips.
- Offset Surface of a closed body fills it to a wall all around, and names
  the face that has no offset at any distance.
- Edge Fillet: where three edges meet beside a curved face, the corner is an
  exact piece of a ball. It sagged by some percent of the radius, which showed
  in reflections. Existing fillets: *Upgrade to current algorithm*.
- Smooth Curve is much faster on curves with sharp corners, and what is kept
  beside a gap stays where it is.
- Edge Fillet and Chamfer GS keep every picked edge, holes, and the other
  pieces of the object, and work around inner corners and at any size.
- Fillets and chamfers on a solid from Make Solid or Cut came out wrong or were
  refused when its surfaces faced inwards. This also goes for solids from
  elsewhere. Recompute the Make Solid or Cut once.
- Polyline: the corners keep their own radii when a point is deleted.
- When a picked edge or face is no longer there after a change of the model,
  every tool says which one. Extract and Join gave a technical message.
- Closed curves had a small jump of the curvature where they close: curves
  projected onto a surface, offset curves with a changing distance. A Spine
  across planes had one at each plane.
- Edge Fillet and Chamfer GS:
  - Other solids, faces and curves of the same object disappeared, and a
    fillet that met another one at a corner could be dropped.
  - A changing radius was refused on every edge of 8 to 15 mm, and tiny
    solids with spline faces at random.
  - A chamfer where an inner and an outer edge meet could leave a face far
    outside of the solid.
- Things selected before a tool starts go to the inputs that they fit,
  whatever the order of the clicks.
- Warnings that only went to the report view (Join, Loft, Extract) are in the
  panel. Options without effect are hidden.
- Intersection: endless planes meet wherever they are; skew lines that are
  extended meet at their nearest place; crossings beside a shared part were
  lost.
- Symmetry joins halves over small gaps, and says when they stay apart.
- Boundary Curves goes on past joints that were closed over a gap.
- Isoparametric Curve stays inside the face. Revolve says when its profile
  crosses the axis. Loft makes no faces too narrow to see.
- Extrude says which direction it took by itself; from a flat face of a solid
  it goes outwards. Offset Surface checks a solid for crossings.
- When one of several picks was deleted, the settings of the picks after it
  moved to the wrong ones: the side to keep in Cut and Trim, the tangents of
  a Spline, the seam, support, continuity and direction of a Loft's
  sections, the propagation in Extract.
- Arcs that pass the start of their circle (from 270 to 450 degrees, say):
  the rails of a Loft on such sections were not followed, a limit of
  Boundary Curves was ignored, and a click with Isoparametric Curve or Point
  on such a face gave a place at its border.
- A length along an ellipse, a parabola or an offset curve was off by up to
  2 % of the curve, for instance in Point and in the matching of a Loft.
- Loft with many closed sections: three times as fast.
- Loft with rails, supports or matching points on large, wavy sections could
  stay 0.02 mm off them; it now adds points where they are needed. It no
  longer says that it doubles back where a section only turns sharply.
- In a Loft's panel, a click on a closed curve was taken for a seam point.
- A search for wrong results that nothing warned of, on shapes the tools are
  not usually tried on:
  - An input that is deleted, or a picked face that is gone, is an error
    that says so. The feature used to look fine, with its last shape.
  - Join and Heal close gaps up to the *Merging Distance*. They only closed
    gaps of less than 0.000001 mm, whatever the distance, and said nothing.
    Join also refuses the same surface or line twice, tells what only
    touches, and is faster with many faces.
  - Make Solid keeps every closed part, and holes stay holes. It kept the
    largest part only. It takes a single round face too.
  - Helix is right with any number of turns. Past about 40 it left its
    cylinder by far.
  - Curve Fillet finds the arc on moved objects and between any two curves,
    touches both, and keeps the rest of a polyline when it trims. Curves
    that are not in one plane are refused with the distance.
  - Projected Curve, *Normal*: goes on over the seam of a tube, over the pole
    of a ball and from face to face, stays closed where the curve is, and
    takes a fraction of a second on dense surfaces.
  - Spline with a support lies on it all along, and may cross several faces.
    Only its points did.
  - Offset Curve on Surface and Offset Curve 3D: corners are closed, a
    closed curve gives a closed one, and a distance with no room for the
    curve is refused. Corners stayed open or crossed, a curve through a point
    missed it where the curve was drawn the other way round, and on curved
    faces the curve could run off the support.
  - Offset Surface refuses a distance larger than the radius on that side,
    and names the radius. It could make a surface that crosses itself or a
    solid turned inside out.
  - Extend, *Natural*, takes faces with an inside corner.
  - Extremum finds the nearest place to a point; now and then it gave
    another one.
  - Intersection keeps crossings beside a piece the curves share, and
    *Extend* reaches as far as it takes.
  - Sweeps at an angle to a surface follow all of its faces, not only the
    first. With two rails, a profile that misses the second one is pointed
    out.
  - Datum planes have no end for Nearest Piece, Intersection and Projected
    Curve.
  - Spine takes several faces of one object. Boundary Curves leaves the seam
    of a tube out, and one limit is enough on an open border. Bridge Curve
    closes a curve onto itself.
  - Circle through two points, or around a centre through a point, goes
    through both when no support is given. With a support, it says how far
    the point is off its plane. Fill says which passing points it misses.
  - Blend says where a continuity has no effect for want of a support, and
    the panel's "at most" is measured at seven times as many places.
  Projected Curve, Spline on a surface, Curve Fillet, Circle, Offset Surface
  and the offset curves in existing files stay as they are until you right-click them and
  choose "Upgrade to current algorithm".
- Edge Fillet and Chamfer with *Tangency*, the usual setting, took every edge
  connected to the picked one, not only those that run on smoothly: one edge
  of a box rounded the whole box. Objects in existing files stay as they are
  and say so; to put them right, right-click them and choose "Upgrade to
  current algorithm".
- Edge Fillet and Chamfer with *Minimal* went on along smooth edges all the
  same. They now stop where the picked edges do. Objects in existing files
  stay as they are until you right-click them and choose "Upgrade to current
  algorithm".
- Edge Fillet with curvature-continuous sides was refused where two edges
  meet and one of the faces is steeper than the other.
- Plane: an offset from a face of a solid goes outwards. It went inwards for
  half of the faces of a box. Planes in existing files stay as they are until
  you right-click them and choose "Upgrade to current algorithm".
- Zebra: ragged stripes along the edges of patches that end in a point.
- Blend bulged near its ends where a side edge was aligned and the supports'
  borders are not square to the curve, and with Position too. What the
  corners ask for is now shared out evenly along the curve. Curvature is
  right on skewed blends, and the panel says how close the surface is. For
  a Blend in an existing file, right-click it and choose "Upgrade to current
  algorithm".
- Blend and Loft: Tangent or Curvature without a support is Position now,
  not an error. A support with Position changes nothing.
- The axes and planes of a coordinate system that was moved are found where
  they are. Datum lines can be picked as axis or direction.
- Panels could fail to open ("Signal source has been deleted") after another
  add-on had looked through the widgets of an earlier panel.
- Loft with a support along a rail could leave its rails and sections by many
  millimetres, and fold, without a warning. A Loft in an existing file that
  has one now carries a warning until you upgrade it.
- Extend: a circle stored as a spline, as in many imported files, left its
  circle: 5 mm off after 30 mm, for a radius of 50 mm. It now stays on it.
- The smoothness of a Fill next to an offset surface was judged by the
  surface it is offset from.
- Tools read what you pick where you see it. A curve or face inside a
  container (Part, Body) that had been moved was read at the place it had
  before the move, and so was one picked through a link to a container. A
  feature now also follows when such a container is moved later. Scale,
  Symmetry and Extract of a single face put their result in the wrong
  place when the source itself had been moved. Features in existing files
  stay as they are, with a warning where this matters, until you
  right-click them and choose "Upgrade to current algorithm".
- Fill with Curvature: the patch could leave an edge bending the opposite
  way from its neighbour. It now matches the neighbour's curvature, or comes
  much closer. Patches in existing files stay until you upgrade them.
- Fill says so when it does not reach what was asked: an angle of more than
  0.5° where Tangent was chosen, or a curvature that differs by more than
  10 % where Curvature was.
- Opening a file could move its sketches into the active construction set,
  and so could pasting, importing or undoing. Only a sketch that you create
  now joins the set, as an undoable step.
- Spine through a container's origin plane ended up far away.
- An error while a tool started could leave a half-made object and an open
  undo step behind.
- Developable Surface: where a rail ends on the other one, the panel now
  stops there. It used to carry on along the rest of the longer rail, which
  left a useless sliver (a spike in the flat shape) or an error. Surfaces
  in existing files stay as they are until you right-click them and choose
  "Upgrade to current algorithm".

### Changed
- New GenSurf objects are drawn more finely (6 degrees from facet to facet
  instead of 28.5), so that highlights run smoothly. Objects of older files
  follow with *Upgrade to current algorithm*; View tab > *Angular Deflection*
  sets it by hand.
- Sweep Conic *Through 5 rails* is an exact conic. It was a smooth curve
  through the five points, which is close to one. Where no conic passes the
  five rails, it now says so and where. Existing ones stay as they are until
  "Upgrade to current algorithm".
- The panels of Sweep Ruled, Arc and Conic start with the mode, and show only
  what that mode uses. In every panel, choosing a mode makes the next click
  fill that mode's first empty input.
- Number fields in the panels are FreeCAD's own: they take other units
  ("1 in"), sums and formulas, and keep all the decimals you type. The
  feature is rebuilt once a number is entered, not at every key.
- FreeCAD starts faster with GenSurf installed: the tools load when the
  workbench is first used or a file needs them, not at every start.
- Split is now called Cut. Existing files open as before. Scripts need the
  new properties: `Cutters` and `OtherSides` instead of `Cutter` and
  `KeepOtherSide`; in Trim, `Elements` and `OtherSides` instead of
  `Element1`, `Element2`, `KeepOtherSide1` and `KeepOtherSide2`.
- Scripts: Translate, Rotate, Scale and Symmetry have `Elements`, a list,
  instead of `Source`.
- The code moved from `gensurf` to `freecad.GenSurf`, the layout FreeCAD
  recommends. Files from earlier versions open as before, and macros that
  import `gensurf` keep working. A file saved with this version does not
  rebuild in an earlier GenSurf.
- Blend: the option `Borders` (all corners or none) became the four options
  `AlignStart1`, `AlignEnd1`, `AlignStart2` and `AlignEnd2`. Existing files
  keep their shape; scripts that set `Borders` need the new names.

### Removed
- The "Reload workbench code" button, a development tool.

## [0.34.0] — 2026-12-28

### Added
- **Developable Surface** (Surfaces from curves): the panel between two
  rails that can be cut from a flat sheet, such as plywood, metal or card,
  and bent into place without stretching. Asked for on the forum.
  - Pick two rails, open or closed, smooth or with corners; directions and
    pairing are found automatically. A square to a circle, for example,
    gives flat triangles and corner cones.
  - Start and End: *Fan* uses both rails from end to end, *Stop* leaves
    out what only one rail reaches.
  - The panel says whether the surface flattens exactly, or by how much it
    twists and roughly how much the sheet would stretch. While it is open
    the bending lines are drawn on the surface, the twisting ones in red.
- **Flat Shape**: the unrolled panel with its bending lines (Bend Lines
  sets how many, 0 for the bare outline), made by the same tool. It follows
  every change and stays where you move it.

## [0.33.0] — 2026-12-27

### Changed
- GenSurf now needs FreeCAD 26.3 or newer.
- Tools named like one of FreeCAD's own now end with "GS", in the menus and
  in the tree: Point, Line, Plane, Circle, Helix, Intersection, Extrude,
  Revolve, Sphere, Loft, Split, Trim, Join, Chamfer, Rotate, Scale and Heal.
  Existing files and scripts are not affected.

### Fixed
- Sweep Ruled between two rails started with a surface 20 mm too wide, past
  the first rail. It now ends on both rails unless you give it a length; the
  modes at an angle still start at 20 mm. Existing sweeps keep their length:
  set Length 1 to 0 to remove the overhang.

## [0.32.0] — 2026-12-25

### Changed
- This is the last version tested on FreeCAD 1.1. The next one needs
  FreeCAD 26.3 or newer.

### Added
- Surface Fillet runs across joined faces, on either support: it used only
  the first face. Folded and smooth joins both work. Surface Fillet
  algorithm version 2: existing ones keep their shape until upgraded
  (right-click, "Upgrade to current algorithm").

### Fixed
- Surface Fillet: on a wavy surface, "Reverse Side 1" could change nothing.
  The side is now read right beside the cut, as in Split and Trim.
- Sweep Curve along one rail (1 rail, Rail + direction): on a rail that is
  not made of lines and arcs the surface had small creases, up to about
  1 degree on a gently winding rail, which also made Offset Surface fail,
  and the profile turned inexactly (1.5 mm off on a helix). It is now one
  smooth surface, within 0.001 mm of the exact position, and usually with
  far fewer control points. Sweep Curve algorithm version 3: existing ones
  keep their shape until upgraded.
- Sweep Curve reports a corner of such a rail that cannot be joined, where
  it gave an invalid shape without a word.
- Surface Fillet says how far a support stops short, and that a radius is
  too large, instead of showing the kernel's message.

## [0.31.0] — 2026-12-25

### Fixed
- Split and Trim refused every surface made of joined faces, and with it
  every Offset Surface, even one with a single face ("cutter does not
  fully traverse the element"). Joined curves were refused too. All of
  them can be cut now. Reported on the forum.
- Split and Trim could take the wrong side, or keep both, when a piece is
  strongly curved: a flat sheet trimmed by a U-shaped hull kept its parts
  inside and outside. The side is now read right beside the cut, not from
  the centre of the piece. Split and Trim algorithm version 2: existing
  ones keep their shape until upgraded (right-click, "Upgrade to current
  algorithm").
- Trim calculated the same cut twice, once for each element. It now cuts
  once, and Split and Trim no longer search dense surfaces to find the
  side: on a reported hull, Trim takes about a sixth of the time.
- Split could give a solid that was inside out (a negative volume).
- When FreeCAD's geometry kernel failed in one of its two ways, GenSurf
  showed the kernel's raw message and did not try its fallbacks.

### Added
- Offset Surface: **Make Solid** fills the space between the surface and
  its offset, which gives a solid. Split cuts such solids.

### Changed
- Loft with rails: the surface keeps only the control points it needs.
  Taking the others out moves it by 0.0001 mm at most, and every later
  cut or offset gets faster: a reported hull went from 36,278 control
  points to 12,840, and cutting its solid skin takes half the time. Loft
  algorithm version 5: existing Lofts keep their surface until upgraded.
- Trim says so when an element is a solid, because it gives surfaces;
  Split cuts a solid and keeps it solid.
- Split and Trim say how far a cut stops from the border. Trim names the
  element that is not cut through, and points to Split, which cuts only
  one of the two.
- Surface Fillet warns when a support has several faces, because it uses
  only the first one.

## [0.30.0] — 2026-12-23

### Fixed
- Spline: a tangent on an inner point made the curvature jump there, and
  a closed spline had a jump where it joins, even without tangents. Both
  are now curvature continuous. The points, the tangents and their
  tension stay exact; a tangent changes only the two spans beside it. A
  closed spline takes a slightly different path than before. Spline
  algorithm version 2: existing Splines keep their shape until upgraded
  (right-click, "Upgrade to current algorithm").
- Spline panel: it was wider than a narrow task pane, which cut its right
  side off, and taller than it needed to be.

### Added
- Spline: a tangent can run **along a face** ("Along face"), in the
  direction closest to the one the spline takes by itself; off, it leaves
  at a right angle as before. Curved faces work too, for both.
- Spline: a tangent needs no geometry any more: X, Y, Z or a **typed
  direction** of three numbers. Axes of the document can be picked.

### Changed
- Spline: "Support" is now called "Project points onto" in the panel,
  which is what it does; "Set tangent" is "Pick" in the Tangent row.

## [0.29.1] — 2026-12-23

### Fixed
- Reopened documents: "object has no attribute 'vobj'" on opening,
  hiding, selecting or recolouring GenSurf features and sets, when
  FreeCAD restores them without attaching their view providers. Reported
  on the forum from a 27.1 development build.
- This change log gave too good a figure for how closely a Loft follows
  its rails (see 0.29.0).

## [0.29.0] — 2026-12-23

### Changed — GenSurf's own vocabulary and toolbar structure

Documents saved with earlier versions open unchanged: every rename below
is migrated automatically when the document loads (types, properties,
option values and expressions), and the objects recompute identically.

| Before | Now |
|---|---|
| Geometrical Set | Construction Set (plus a new **Set Active** command) |
| Multi-Sections (loft) | Loft; its guides are now **rails** (`Rails`, `RailSupports`, `RailSupportRows`, `RailContinuities`) |
| Sweep Explicit / Line / Circle / Conic | Sweep Curve / Sweep Ruled / Sweep Arc / Sweep Conic; `Subtype` → `Mode`, `Guide1…5` → `Rail1…5`, Conic `Tangency1/2` → `TangentSurface1/2` |
| Sweep modes: With reference surface / With two guide curves / With pulling direction | 1 rail / 2 rails / Rail + direction |
| Two limits / Limit and middle / With reference surface / With draft direction | Between rails / Rail 2 as middle / Angle to surface / Draft from direction |
| Three guides / Two guides and radius / Center and radius / Center and two angles | Through 3 rails / 2 rails + radius / Center rail + radius / Center rail + angles |
| Two guide curves / Five guide curves | Tangent to 2 surfaces / Through 5 rails |
| Connect Curve | Bridge Curve |
| Corner (Corner On Support / 3D Corner) | Curve Fillet (`FilletPlane`: Support plane / Curves' plane) |
| Parallel Curve (`Constant`, `ParallelMode`) | Offset Curve on Surface (`Distance`, `DistanceMode`) |
| 3D Curve Offset (`PullingDirection`) | Offset Curve 3D (`DirectionRef`) |
| Shape Fillet | Surface Fillet |
| Loft and Blend `Coupling` (ArcLength / Ratio / Parameter) | `Matching` (By length / By parameter) |
| Extract + Multiple Extract | **Extract**: one operator, several rows, per-row propagation (None / Connected / Tangent) and threshold, Complementary |
| Boundary (Point continuity / Complete boundary / Tangent continuity / No propagation) | Boundary Curves (Connected / Whole boundary / Tangent / None) |
| Healing | Heal |
| Close Surface | Make Solid |
| Continuity Position / Tangency (Tangent) / Curvature | G0 Position / G1 Tangent / G2 Curvature |
| Toolbars Structure / Wireframe / Surfaces / Operations / Analysis | **Sets · Curves · Surfaces · Edit · Inspect** (toolbars titled GenSurf Sets … GenSurf Inspect; submenus of the GenSurf menu), with fly-outs by task: Curve shapes, Curve fillet & bridge, Offset curves, Derive curves, Basic surfaces, Surfaces from curves, Cut & combine, Edges & fillets, Transform |

- Command names are now `GenSurf_<Operator>` (custom shortcuts or
  toolbars that used the old command names need to be re-assigned).
- Menus follow the toolbars, one submenu each.
- Docstrings, tooltips and the README describe GenSurf's own behaviour.
- A feature that still waits for inputs logs an informational message
  instead of a warning.
- Tested on FreeCAD 26.3 (geometry kernel OCCT 8.0) as well as 1.1.2;
  a property that FreeCAD 27.2 will remove is no longer used.
- README: problems are reported as GitHub issues (the forum thread it
  mentioned was never linked).

### Added
- Spline: a **point table** in the task panel (issue #4). Each row is a
  point with its tangent and tension. Picked points go after the
  selected row, before it, or in its place. "Set tangent" (or a
  double-click on the Tangent cell) takes a picked line, curve or
  planar face; "Reverse" flips the tangent; tension is set in the row.
  Tangents stay with their points when points are added or removed.
  Before, the tangent's point and tension could only be typed into the
  Property editor, and a tangent without them made the Spline fail.
- Spline: a **curve** can give a tangent: the spline follows the curve's
  own tangent where the curve passes the point (lines and planar faces
  work as before).
- Loft: a **seam point** for every closed section and a **direction**
  for every section, in every build path. Seams are picked (a vertex or
  a point: "Set seam") or matched to the previous section ("Auto
  seam"; any point of a smooth section, a vertex of one with corners);
  "Reverse" flips one section. The Loft warns when consecutive sections
  run in opposite directions or turn by more than `TwistLimit`
  (default 45°), and its panel shows the warnings. Without rails or end
  supports the surface is now skinned exactly through the sections as
  prepared, one face per edge column; closed sections with end supports
  or rails no longer twist when their seams are far apart. Loft
  algorithm version 2: existing Lofts keep their geometry, and warn if
  given seam points or reversed sections before being upgraded.
- Loft: **Matching** decides how points on consecutive sections pair up:
  By length, By parameter, or segment by segment At vertices, At
  tangent breaks (smooth joints ignored) or At tangent & curvature
  breaks. A rectangle lofted to a square At vertices keeps its corners
  on straight lines; By length lets them slide. When the sections have
  different numbers of segments the Loft names the counts and suggests
  another Matching. Matching applies to every build path (exact skin,
  end supports, rails). Loft algorithm version 3: new Lofts match By
  length (version 2 paired whole edges when every section had as many,
  and still does until upgraded; a version 2 Loft set to a break mode
  warns that it needs the upgrade).
- Set Active / Set Inactive on the right-click menu of every construction
  set (and as a toggle on the Sets toolbar). The active set's tree icon
  carries a check mark. With no active set, new features go to the top
  level of the document.
- Algorithm versioning: every feature has a hidden `GenSurfAlgo`
  version. When an operator's mathematics changes, existing objects keep
  their old behaviour; "Upgrade to current algorithm" (context menu,
  shown only on outdated objects) switches one explicitly.
- `gensurf/migrations.py`: the map from old names to new ones, applied
  on document restore; restored properties also pick up current groups,
  tooltips and option lists.
- Icon set in FreeCAD's native style, generated by `tools/gen_icons.py`.
- README screenshots of the demo model, the Blend panel and curvature
  combs; `tools/capture_screenshots.py` retakes them.
- `tools/gui_smoke.py`: a GUI smoke test run inside FreeCAD — every
  command creates its object, opens its panel, applies and cancels; every
  operator's panel opens in edit mode on the 0.28 legacy document.
- `docs/glossary.md`: the terms GenSurf uses.
- `docs/third_party.md`: licences of outside code, with an audit of the
  Curves workbench and the rules for reusing or studying other code.
- `docs/occt_python_exposure.md`: which OCCT features GenSurf can reach
  from Python, each one tested, with what it means for upcoming work.
- `GenSurfError(key, message, faulty_properties, sub_elements, severity)`:
  feature problems carry a stable key, the inputs at fault and a severity
  (Error, Warning, Info). Every recompute records them on the feature for
  the task panel; operators can report non-fatal warnings while still
  producing geometry. `GSFeatureError` remains as an alias. The task
  panels name the inputs at fault after the message.
- Tests: old documents recompute identically (the demo file and a 0.28
  document holding every renamed operator and mode), migration
  mechanisms, an identity lint, a static check of the command,
  toolbar and icon layout, and a measurement showing that Blend's G2
  mode matches the support's curvature across the edge (0.18 %).

### Fixed
- Loft: a rail that touches every section was refused with "a rail does
  not touch every section" and a gap that was not there, unless a
  section happened to start at one of the points sampled along the rail
  (typically only at its ends). The gap is now measured on the rail
  curve itself, for existing Lofts too. Reported on the forum with a
  boat hull.
- Loft: sections may be picked in either direction along a rail, and the
  messages name the rail and the section at fault.
- Loft with rails: the surface is much lighter and faster, and closer to
  its inputs. For the seven frames and two rails of that hull, the
  earlier method needs 90 seconds and 3326 x 153 control points to
  follow the rails to 0.003 mm; the new one takes about 3 seconds and
  187 x 185, and stays within 0.001 mm of the frames and within
  0.01 mm of the rails (0.001 mm except on one short stretch). Stations
  and section points are added where the surface needs them (`Stations`
  and `Samples` are the least used), and a Loft that still leaves a rail
  by more than 0.01 mm says where. Loft
  algorithm version 4: existing Lofts keep their geometry until
  upgraded.
- Blend: with `Borders = Align to supports` (the default), a side edge
  could turn back into its support, folding the corner and leaving the
  blend far from tangent there (up to 66° in a test). It happened where
  the support's face uses its border edge backwards.
- Blend, and Sweep Ruled between rails: the two curves may meet at an
  end (a hull's keel and sheer at the bow); both used to fail.
- Sweeps with several rails: a rail drawn in the opposite direction to
  rail 1 made the sweep cross itself. Rails are now turned to run
  together.
- Sweep Curve on a reference surface: a spine that only crossed the
  surface was accepted; it must now lie on it all along.
- Point on a curve was up to a few hundredths of a millimetre off long or
  round curves (enough for a Loft rail to miss a section drawn from
  it); it now lies on the curve.
- Line tangent to a curve with several edges was always tangent to the
  first one; it now takes the edge its point lies on.
- A line too short to see (under 0.00001 mm) in a sketch no longer
  counts as a second curve.
- These fixes to Blend, Sweep, Point and Line are algorithm version 2:
  existing objects keep their geometry, and those with a fault warn that
  "Upgrade to current algorithm" repairs it.
- Spline: while only one point is picked it now waits quietly instead
  of reporting an error.
- The Edit toolbar (Cut & combine, Edges & fillets, Extend, Transform,
  Heal) did not appear when FreeCAD's own Edit toolbar (Undo / Redo) was
  hidden: FreeCAD merges toolbars of the same title, so GenSurf's
  commands sat at the end of FreeCAD's toolbar. Every GenSurf toolbar
  title now starts with "GenSurf"; the GUI smoke test checks each
  toolbar's contents.
- GenSurf created a new construction set whenever there was no active set,
  for example after the user deleted every set. Now a set is created only
  for the first GenSurf feature of a document (no other GenSurf feature
  present and no active set); otherwise new features go into the active
  set, or to the top level if none is active. The report view explains the
  automatic set when it is created.
- Offset Curve 3D switched sides where the curve runs parallel to the
  direction (for example a curve whose own plane contains the
  direction), giving a kinked result. New objects keep one side and warn,
  with a hint when the direction lies in the curve's plane. Existing
  objects keep their geometry (algorithm version 1) but now warn, and
  "Upgrade to current algorithm" applies the fix. Reported on the forum.
- Documents saved without GUI data (scripts, tests, older files) showed
  generic tree icons, and double-clicking a GenSurf feature did not open
  its task panel: GenSurf's view providers are now attached whenever a
  document becomes active.
- A new Line no longer prints an error before its first point is picked.
- Task panels did not open on FreeCAD 1.1: PySide6 Qt enums no longer
  convert with `int()`, so the OK / Apply / Cancel buttons failed for
  every operator. A regression test now checks the conversion.
- A Blend saved before 0.25 (no `Borders` property) no longer changes
  shape on recompute: it restores with `Borders = Natural`, the
  behaviour it was built with.
- Sweep Curve, 2 rails mode: no longer fails when the profile's chord is
  parallel to the chord between the rails (some FreeCAD builds return a
  NaN rotation for parallel vectors).

- **Sweeps are smooth and accurate** (Sweep Ruled, Sweep Arc, Sweep
  Conic, and Sweep Curve with 2 rails). They were flat strips between 25
  positions, whatever the rail's length: on a rail of 1.5 m an arc could
  miss its second rail by millimetres. A sweep is now one smooth surface
  with exact lines, arcs and conics as sections, and follows its rails
  within about 0.001 mm; stations are added where the rail bends.
  - Closed rails give closed rings without a crease or twist, ready for
    Make Solid.
  - A corner in the rails or in the profile gives a sharp edge between
    two faces. Tubes, arcs, conics and drafted strips are **mitred**
    there, like a picture frame; tubes and Sweep Curve can be **rounded**
    instead (new option `Corners`). A corner that cannot be joined (almost
    a U-turn, or next to a stretch of rail shorter than the mitre) is
    left open, with a warning that says where.
  - Sweep Curve with 1 rail, or a rail and a direction, did not turn the
    profile at a corner; it does now.
  - Rails with the same number of corners run from corner to corner
    together, so the corners of an inner and an outer frame line up.
  - Straight stretches of a tube are true cylinders.
  - Rails may meet at an end.
  - The section of an arc from 2 rails, or of a conic tangent to 2
    surfaces, lies in the plane through both rail points, so it touches
    rail 2 wherever it runs.
  - A tube warns when its rail bends tighter than its radius.
  - Sweep Curve's Angle turns the profile about the rail's own direction
    at its start, instead of an estimate a few degrees off.

  This is part of Sweep algorithm version 2: existing sweeps keep their
  geometry until upgraded.

## [0.28.0] — 2026-07-25

### Added
- Heal: geometry repair, small-edge removal, merging of faces lying on
  the same surface, regularity encoding.
- Curvature Comb analysis of curves.
- Split and Trim: a fuzzy boolean `Tolerance` for near-touching geometry.

### Changed
- Fill rebuilt on OCCT's constrained filling: true per-edge G0 / G1 / G2
  continuity against the support faces (the plate-surface path remains
  as a fallback).
- Task panels run as real document transactions: OK commits, Cancel
  aborts, one undo step per feature.
- Linked inputs resolve through `Part.getShape` (safe with App::Link and
  containers), with `getElement` as fallback.

## [0.27.0] — 2026-07-25

### Changed
- Inputs consumed by an operator are hidden on OK (Join, Edge Fillet,
  Chamfer, Trim, Extend, transforms; Split hides the split element but
  keeps the cutter visible).
- Sequential picking: after each pick the next empty input arms
  automatically, optional supports included.
- Live preview is cancel-safe when editing an existing feature.

## [0.26.0] — 2026-07-25

### Fixed
- Twenty correctness and robustness fixes, among them: negative second
  length on Extrude and Revolve; Trim keeps curve pieces in mixed
  surface/curve trims; datum planes follow the face's true normal;
  Extend respects edge trim ranges and supports negative lengths; Loft
  G2 end supports merge correctly at both ends; Boundary Curves limits
  cut by arc length; offset curves walk wires in travel order; Surface
  Fillet keeps one-sided trims; Sweep Curve validates the spine it
  actually follows.
- Degenerate inputs raise clean feature errors instead of raw
  exceptions; Extrude's direction mode survives document restore.

## [0.25.0] — 2026-07-24

### Added
- Blend `Borders`: the side edges either continue the supports' own
  border edges or leave naturally along the coupling direction.

## [0.24.0] — 2026-07-24

### Added
- Make Solid: closed sets of surfaces become solids; planar openings are
  capped with flat faces.

## [0.23.0] — 2026-07-24

- First public release: 39 parametric operators (curves, surfaces,
  sweeps with four profile types, edit operations), sets with an
  active-set workflow, pick-driven task panels, fly-out toolbars and 166
  headless regression tests.
