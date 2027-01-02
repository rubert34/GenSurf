# GenSurf glossary

The words GenSurf uses, each followed by the general concept behind it.
Most are standard terms of surface modelling and of the geometry
textbooks; where GenSurf gives a word a precise meaning, the entry says
so.

## Organisation

| Term | Meaning |
|---|---|
| **Construction Set** | A container in the model tree that groups related geometry: helper points, curves and planes apart from the surfaces built from them. Sets can be nested. An *ordered* set keeps its children as a linear history. |
| **Active set** | The construction set that receives every newly created feature (and new sketches). There is at most one per document; with none, new features go to the top level of the document. A set is created and made active automatically only for the first GenSurf feature of a document (no other GenSurf feature present, no active set); after that GenSurf never creates one by itself. The active set's tree icon carries a check mark. |
| **Set Active / Set Inactive** | Right-click a construction set (or use the toolbar button) to make it the active one, or, if it already is, to switch it off. |
| **Operator** | One kind of GenSurf feature (Loft, Fill, Cut …), created from a toolbar command. |
| **GS** | Ends the name of a tool, and of its new features in the tree, when FreeCAD has a tool of the same name: *Loft GS*. This glossary leaves it out. |
| **Feature** | One parametric object made by an operator. It recomputes when its inputs change. |
| **Input** / **role** | A slot of an operator that takes picked geometry, such as *Profile*, *Rail 1* or *Support*. |
| **Advanced** | The part of a panel that is folded away: options whose usual value suits most shapes. It is open when one of them was changed. |
| **Algorithm version** (`GenSurfAlgo`) | The version of an operator's mathematics a feature is built with. Old features keep their version, so old documents recompute identically; *Upgrade to current algorithm* moves one forward. |
| **Migration** | The renaming of old types, properties and option values when a document saved by an earlier version is opened. |

## Curves and references

| Term | Meaning |
|---|---|
| **Support** | The surface (or plane) that a curve lies on, or against which a continuity condition is measured. |
| **Section** | A curve that a surface must pass through, across its main direction (Loft). |
| **Seam point** | Where a closed section starts. Consecutive sections are joined seam to seam, so seams set how the surface turns around the loft. Picked (a vertex or a point) or matched automatically to the previous section. |
| **Direction** (of a section) | The way a section runs from its seam. Consecutive sections run the same way; a reversed section makes the surface fold through itself. |
| **Twist** | How far the surface turns around the loft between two consecutive sections, measured from seam to seam (Loft warns above the angle *Warn of twist above*). |
| **Profile** | The curve that is moved along a path to make a sweep. |
| **Rail** | A curve that a surface must follow along its main direction (Loft, sweeps). |
| **Developable surface** | A surface that unrolls into a plane without stretching, so it can be cut from a flat sheet and bent into place. It is made of straight lines (*rulings*), along each of which the tangent plane stays the same. |
| **Twist** (of a ruling) | The angle between the tangent planes at its two ends. A panel flattens exactly when no ruling twists. |
| **Fan** / **Stop** / **Spread** | What a developable surface does at an end where one rail runs on alone: cover the rest from one point (a piece of cone), stop at the last ruling, or run on to the line between the ends of the rails without an extra face, which twists the panel a little. |
| **Flat shape** | A developable surface unrolled into a plane, with the lines along which it bends. |
| **Spine** | A curve that sets the orientation of the moving profile planes, independent of the rails. In a Loft, the planes across it decide which points of the rails belong together. In a Surface Fillet or an Edge Fillet, its sections are square to it. The Spine operator builds one that crosses given planes at right angles, or one that runs exactly in the middle between two rails (*Ratio* moves it towards one of them, *Full length* leads it on past the ends of both). |
| **Datum plane** | A construction plane; conceptually infinite, displayed as a patch whose size never affects other geometry. *Midway* lies between two planes, or halves the angle between them; *Flat Curve* is the plane that a curve lies in; *Best Fit* is the plane closest to a set of points and curves. |
| **Direction reference** | A picked straight edge (its direction) or planar face (its normal) that sets a direction. |
| **Limit** | A point that cuts a derived curve (Boundary Curves). |

## Continuity

| Term | Meaning |
|---|---|
| **G0 Position** | The two elements touch: no gap. |
| **G1 Tangent** | G0, and the tangents (curves) or tangent planes (surfaces) agree: no crease. |
| **G2 Curvature** | G1, and the curvatures agree: no sudden change in reflections. |
| **G3** | G2, and the rate of change of curvature agrees as well. |
| **Tension** | A factor scaling the end derivatives of a bridge or blend: higher tension holds the end direction longer. 1 is proportional to the chord length. |
| **Matching** | How points on two curves or sections pair up. *By length*: equal fractions of their length. *By parameter*: equal fractions of their parameter range. A Loft can also match segment by segment: *At vertices* (vertices pair up in order, so every section needs as many edges), *At tangent breaks* (only corners pair up; smooth joints are ignored), *At tangent & curvature breaks* (corners and points where the curvature jumps). Between paired points the sections follow their length. *Matching points* are picked by hand, on any section: those that belong together lie on one line of the surface. |

## Propagation

| Term | Meaning |
|---|---|
| **None** | Only the picked element. |
| **Connected** | Everything connected to the picked element: faces through shared edges, edges through shared vertices. |
| **Tangent** | Connected, and smooth across each junction within a threshold angle. |
| **Whole boundary** | The complete free-boundary loop containing the picked edge (Boundary Curves). |
| **All except these** | Everything of the source except what is in the list (Extract). |

## Operators

| Term | Meaning |
|---|---|
| **Point, Line, Plane, Circle, Spline, Helix** | The classic construction elements, each with several ways to define it. |
| **Polyline** | Straight lines through points in order, open or closed. One **radius** rounds all corners; a corner can have its own instead (0 keeps it sharp). |
| **Ratio, Length, Straight, Direction** | In Point, how a place on a curve is measured: by a share of its length, by a length along it, by the straight distance, or by the distance in a direction. |
| **Spiral** | A flat curve that winds around a center. *Pitch* is the distance from one turn to the next. *Growth* says how the radius grows: *Even* (the same amount each turn), *Smooth* (gently at both ends, so that it continues a circle without a jump in curvature) or *Proportional* (by the same factor each turn). |
| **Curve Fillet** | An arc of given radius tangent to two curves, optionally trimming them. |
| **Bridge Curve** | A curve joining the ends of two curves with chosen continuity (G0 / G1 / G2) and tension at each end. |
| **Sketch Bridge** | The same inside an open sketch: a spline of the sketch that joins two curve ends, tangent or with the same curvature, and follows them. Helper lines that are not drawn keep the curvature. |
| **Smooth Curve** | Takes breaks out of a curve without going further from it than a largest deviation. *Around breaks* replaces a short stretch on both sides of each break and leaves everything else exactly as it was; *Whole curve* puts one smooth curve from corner to corner. |
| **Break** | A place where a curve is not smooth: a small gap, an angle, or a jump of the curvature (its *Step* in the Curvature Comb). Above the sizes given in Smooth Curve it is a corner, and stays. |
| **Largest deviation** | How far a result may be from what it was made from, anywhere. The *measured* deviation is how far it really is, seen from both curves. |
| **Offset Curve on Surface** | A curve at a distance from another on the same support, measured *Straight* or *Along the surface*, as with a tape measure. The distance is constant, changes along the curve, or follows from a **point** the curve goes through. |
| **Corners: Sharp, Round** | In the offset curves, what happens outside a corner: both sides go on until they meet, or an arc around the corner. |
| **Offset Curve 3D** | A curve offset perpendicular to a direction, so that the two curves look parallel when viewed along it. |
| **Extract** | Faces or edges pulled out of a shape as their own feature, with propagation. |
| **Boundary Curves** | The free boundary of a surface as a curve. |
| **Intersection, Projection** | The common geometry of two elements; a curve projected onto a surface. |
| **Two-View Curve** | The curve in space that looks like one given curve from one side, and like another from another side. It is exact where it can be: with a straight view, and where two circles or splines match. The two directions are square to the curves' planes, unless others are picked. |
| **Isoparametric curve** | One of a surface's own lines, where one of its two parameters, U or V, stays the same. |
| **Extremum** | Where something is largest or smallest: height along a direction, distance, or angle around an axis. *Level*: all at the same height, like the top line of a lying tube. |
| **Piece** | A part of a result that does not hang together with the rest. **Nearest Piece** keeps one. |
| **Extrude, Revolve, Sphere, Offset Surface** | Surfaces from a profile pushed along a direction, turned about an axis, a sphere, or a surface offset along its normals (**Make Solid** fills the space between the two). |
| **Sweep** | A surface made by moving a profile along one or more rails. GenSurf has four sweeps, named by profile: *Curve* (any curve), *Ruled* (a straight line), *Arc* (a circle or arc) and *Conic* (an exact conic). Their modes are named by geometry, e.g. *2 rails*, *Rail + direction*, *Angle to surface*. |
| **Solution** (sweeps) | Which of several possible lines or arcs is meant, counted from 0. The panel says how many there are. |
| **Along the rail** (sweeps) | How a length, angle, radius, conic parameter or scale goes along rail 1: *Constant*; *Linear*, evenly from a value at the start to one at the end; *Smooth*, the same with a level start and end; *Curve*, as a drawn curve says. |
| **In between** (sweeps) | The places along rail 1, in percent of its length, where a changing value is given as well. The section is exact there. |
| **Drawn curve** (sweeps) | A curve whose height above a straight line gives a changing value. Its whole width is stretched over the whole rail. In a sketch the line is the sketch's horizontal axis, unless another is picked. |
| **Turns added at the end** (sweeps) | Whole or part turns of 360° that an angle makes on the way, to twist the surface more than once around. |
| **Join with surface** (sweeps) | Cuts the surface off along the line where the sweep touches it, and joins the part that carries on smoothly. |
| **Conic parameter** | The fullness of a conic section: 0.5 is a parabola, below is an ellipse, above a hyperbola. |
| **Loft** | A surface through ordered sections, optionally following any number of rails, with optional continuity to supports at the end sections and along the rails at its borders. |
| **Network** | One surface through a grid of crossing curves, with optional continuity to supports on its borders. The curves of both directions count the same: the surface goes through all of them. |
| **Along, Across** (Network) | The two directions of a grid of curves. A curve of one crosses every curve of the other, and none of its own. *Along* is the direction of the curve that was picked first. *First along*, *Last across* and so on are the curves on the borders. |
| **Gap** (Network) | How far two curves that should cross miss each other. *Accept gaps up to* this size: the surface then runs half-way between them, or stays on those of one direction. |
| **Unevenness** (Network) | How differently the curves of one direction are divided by those of the other, in percent of their length. The higher it is, the more the surface between the curves is a guess. |
| **Meet Edge** | A changed copy of a surface, of which one edge meets a *target*: in position, tangent, or with the same curvature. The opposite edge stays where it is, or gets a target of its own. |
| **Target** (Meet Edge) | The edge, chain of edges or curve that the edge goes to. It never changes. The surface it lies on is its *support*. |
| **Reach** (Meet Edge) | How much of the surface may change, measured from the edge inwards. The change fades on the way; beyond the reach the surface stays exactly as it was. |
| **Ends** (Meet Edge) | Where the two ends of the edge go: *Nearest*, to the nearest place on the target, or *End to end*, to the ends of the target. |
| **Fill** | A surface inside a closed ring of edges that continues the surfaces around it. Each edge has its own continuity; rings inside the ring are holes; it can be led through points and curves. |
| **Ring** | In Fill: the edges around the surface, in any order. Small gaps between them are closed. |
| **Four Sides, Trimmed** | In Fill: a surface whose own four borders are the sides of the ring, or a larger one cut along the ring. *Automatic* takes four sides where the ring has four corners. |
| **Neighbour** | In Fill: the surface that is continued at an edge. It is the face the edge belongs to; for a curve that belongs to none it is picked. |
| **Within** | In Fill: how far the surface may stay away from the points and curves inside, to be calmer. |
| **Bulge** | In Fill: swells the surface by a height at its highest place. What is asked for at the edges stays. |
| **Blend** | A surface between two curves with chosen continuity to the supports on each side. |
| **Cut, Trim** | Cut (Split until 0.34) cuts one element by one or more others and keeps the picked part, the rest, or all parts. Trim cuts two or more elements by each other and joins what is kept, so each has to be cut through. The picked part is remembered as its *side* of each cutter, not as a place, so it stays the same part when the model changes. |
| **Untrim** | Takes trims off again. *Hole*: a closed line of the border with no surface inside it; *Outline*: the border around the face. *Gap*: what closes the border where an edge of the outline is taken out; *Extend edges* continues the edges next to it until they meet or the surface ends, *Straight across* joins their ends. A surface or spline without limits of its own (plane, cylinder, line …) goes back to the element that was cut, or to the furthest points of what is left. |
| **Extend cuts** | In Cut and Trim: where a cutter stops short, the line of the cut goes on to the border, as the cutter itself would go on, or else straight ahead. It only cuts; nothing of it is in the result. |
| **Join** | Assemble surfaces or curves into one element, with connectivity, manifold and tangency checks. |
| **Make Solid** | Turn a closed set of surfaces into a solid. |
| **Surface Fillet, Edge Fillet, Chamfer** | A rolling-ball fillet between two surfaces, each of one or several joined faces; rounding or bevelling the edges of a surface. |
| **Three supports** | In Surface Fillet: the fillet touches all three and takes the place of the support in the middle. Its radius is the one it takes to do so, and can differ along the way. |
| **Contact line** | Where a fillet touches a support. In Surface Fillet it can be given: a curve on one of the supports. The radius then follows from it. |
| **Ends** | In Surface Fillet, where one support ends before the other. *Smooth*: from one border to the other, starting out as the borders run. *Straight*: the same in a straight line. *Shortest*, *Longest*: square to the fillet, where the first or the last support ends. |
| **Changing** | In a fillet: a size that is given at the start, at the end and at any places in between, in percent of the length of the edge. *Smooth* changes without a jump in curvature, *Straight* evenly. |
| **Width** | In a fillet: the distance straight across from one contact line to the other. The radius follows from it at each place, so the two lines run side by side where the angle between the faces changes. |
| **Lead-in** | In a fillet with Continuity *Curvature*: the parts on both sides of the arc, where the curvature goes from that of the face to that of the arc. Its size says how much further out the fillet starts than a round one with the same arc: with 50 %, a fillet with an arc of 2 mm touches the faces where a round one of 3 mm would. |
| **Limits** | In Edge Fillet and Chamfer: points, planes or surfaces at which the fillet or chamfer ends before the edge does. |
| **Stop short** | In Edge Fillet and Chamfer: a length of the edge that stays sharp, at its start or its end. |
| **Step** | Where a fillet or chamfer ends before its edge does: the small face that closes the gap to the sharp edge. |
| **Corner reach** | In Edge Fillet, where three or more rounded edges meet: how far before the corner the fillets end. One smooth surface closes the corner, tangent to the fillets and to the faces (curvature-continuous with Continuity *Curvature*). At 0 the fillets go up to the corner. |
| **Untouched edges** | In Edge Fillet: edges that stay exactly as they are. Where the fillet is wider than the face beside it, it ends on such an edge: it keeps its size and stays tangent to the face on the other side, but meets the edge at an angle. |
| **Extend** | Continue a curve past its ends or a surface past its edges, by a length or up to another element. A negative length (*Shorten*) takes as much off, and an element that crosses it is where it then ends. *Natural* continues the underlying mathematics exactly: an arc stays on its circle, a spline follows the formula of its last piece, and what had been cut off comes back first. *Tangent* goes straight on, *Curvature* in an arc bent as the element is at the border. *Combined* gives the element with its extension, as one curve or surface where the extension lies on it; *Separate* gives the extension alone. |
| **Translate, Rotate, Scale, Symmetry** | Transformed copies of elements. *Both* adds the originals to the result. *Copies* repeats a move. Symmetry can also give both halves *Joined* into one. |
| **Reposition** | Moves elements so that they lie in one coordinate system as they lay in another. |
| **Align sides** | In Blend and Loft: the side edges of the surface go on in the direction of the supports' borders, and with Curvature in their bend too, instead of straight for the other side. |
| **Heal** | Repair surfaces: fix invalid geometry, remove tiny edges, merge faces lying on the same surface. |
| **Zebra** | Black and white stripes on surfaces that show how they flow into each other; a way of looking, not an object. *Reflection*: as if the surface were a mirror between long lights, so the stripes move as the model turns. *Fixed*: each stripe is where the surface leans by the same angle to a direction, so they stay in place. Where two surfaces meet, offset stripes mean an angle, a kink means tangent, and stripes that flow on mean curvature continuous. |
| **Curvature Comb** | A comb of teeth along a line: each points away from the centre of the bend and is as long as the line is curved there. On a surface the line is one of the surface's own, or a section by a plane. *Step*: how much the curvature changes where two pieces meet, as a share of the larger one; 0% is curvature continuous, 100% a bend that meets a straight. |
| **Solution** | When a construction has several valid results (e.g. fillets on either side), the one to keep. Line and Circle start with the one nearest to where the curves were clicked; *Another solution* goes on to the next, and the chosen one stays the same when the model changes. |
| **Touch** | To meet a curve at one place and run in its direction there. |
| **Ends of a line** | Each end has its own rule: a *Distance*, *Up to* an element, or *Endless* (100 m). |
| **Mitred / rounded corner** | How a sweep turns a corner of its rail: both sides run on until they meet in a sharp edge, like a picture frame, or a rounded piece closes the outside of the bend. |
| **Station** | One of the positions along a rail where a sweep or loft builds its section before the sections are joined. In a Loft with rails or supports, *Sections in between* says how many, and *Points on each section* how closely each is followed. |
