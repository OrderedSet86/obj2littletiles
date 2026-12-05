# Sloped tiles

`obj2lt convert --slopes` replaces the staircase of a sloped surface with LittleTiles shaped
tiles. A shaped tile is a box with a cutout. The cutout is a wedge or corner template. LittleTiles
scales the template to an extent, and the extent can span many blocks. LittleTiles renders the part of the template inside the
box. One ramp has the fitted pitch across a whole roof, and `_emit()` places one tile in each block on
the surface. The pass is off by default. Stairs, cliffs, and most hips fall back to boxes (see
**Known limits**), and each run prints the counts.

`converter/obj2lt/slopes.py` fits the ramps and sets the shape of each tile. `shapes.py` and
`orientations.py` model the LittleTiles templates and rotations. The mod places the tiles through
`TileBuilder.java`, `ShapeCatalog.java`, and `Orientation.java`.

## Invariants

A change to the fitter or to the placement code has to keep these true.

- **A tile's box lies inside the extent of the tile's shape.** `ModelFile` rejects a box
  outside the extent when the mod reads the file. `_ramp_from_samples()` extends each ramp's
  extent past the fitted surface by `PAD_REPEATS` whole pitch repeats at each end, and rounds the
  ridge axis of the extent out to block boundaries. When a ramp end lies inside a block, the box of
  each cell at that end is clipped or empty, and a line of staircase stays in the finished plane.
- **Padding leaves the plane unchanged.** A pitch repeat adds the rise to the height of the extent and the
  run to the length, so the ratio and the line stay the same. `Ramp.bounds` is the fitted
  extent, and `_assign()` measures against `bounds`, so the padding doesn't widen the set of
  voxels assigned to a ramp.
- **The wedge reaches into each box.** When a box doesn't intersect the wedge, LittleTiles
  builds an empty mesh, `renderCutout` returns `FAILED`, and LittleTiles renders the full box.
  `_emit()` samples the box on a lattice of `SOLID_PROBE` points per axis. When each point is
  outside the wedge, the cell stays with the box mesher. When the lattice is coarser, wedges
  that fill about 1% of the box fall between the points.
- **Each voxel inside a tile's box is removed before the box mesher runs.** LittleTiles drops
  overlapping tiles. `_emit()` claims the voxels inside each tile's box, and `split_layers()` removes the
  claimed voxels before the box mesher runs. The voxels of a cell outside a clipped box stay
  with the box mesher, or the material below the clip disappears.
- **A tile's solid stays inside the tile's block.** `TileBuilder.splitByBlock()` splits each
  box at block boundaries, and `_emit()` clips each box to the block cell. A tile in the cell
  above or below can't cover a cell where the plane crosses only the cell boundary, so `_emit()` leaves the voxels of
  that cell to the box mesher.
- **The box is clipped and the cutout isn't.** Each fragment from `splitByBlock()` has the full
  shape extent, and `buildCutout()` sets `pos` to the shape origin minus the fragment's minimum
  corner. `pos` is negative for each fragment after the first. When the cutout is clamped to the
  block, LittleTiles renders a separate wedge in each block in place of one plane.
- **The box isn't shrunk to the voxels.** A box shrunk to the voxels of the cell leaves gaps
  between neighbouring tiles, and the roof comes out grooved.
- **Converter shape ids match `ShapeCatalog`.** `shapes.py` and `ShapeCatalog.java` number the
  six shapes in the order of the table below. `ShapeCatalog` maps each shape id to a
  `LittleTileShapeMode` constant, so a shape id doesn't depend on the enum ordinal.
- **The file has the rotation matrix, and the mod resolves the orientation id.** The matrix is
  row-major, and column j is the world image of template axis j. `mod/tools/orientations.txt` is a
  dump of `OrientationMapper`, and `orientations.py` has the same 24 matrices. The mod gets the id
  from `OrientationMapper.toId()`. LittleTiles 1.6.67 has 48 orientation ids, and ids 24 to 47
  are mirrored. `ModelFile` rejects a matrix with a determinant other than 1, so the converter
  uses ids 0 to 23.
- **The half-space forms match the templates.** `shapes.py` defines each template as one or two
  half-spaces over the unit cube. `tests/test_shapes.py` checks each form against the convex
  hull of the template OBJ in `converter/tests/data/littletiles_models/`. Each template has
  faces on the cube planes, and `trimesh.contains` differs from the hull on 2% to 3% of
  samples for the two-plane shapes. Use the hull as the reference.

| id | `LittleTileShapeMode` | half-spaces |
|---:|---|---|
| 0 | `SLOPE` | one |
| 1 | `SLOPE_TRIANGLE` | one |
| 2 | `SLOPE_TRIANGLE_ALT` | two, intersection |
| 3 | `SLOPE_TRIANGLE_CORNER` | one |
| 4 | `SLOPE_OUTER_CORNER` | two, intersection |
| 5 | `SLOPE_INNER_CORNER` | two, union |

## Two phases

`slopes.fit()` runs in two phases. In the fit phase, `fit()` finds the planes. In the
assignment phase, `_assign()` and `_emit()` choose one plane for each block cell, or leave the
cell to the box mesher. The choice doesn't depend on the source of the plane or on the order of
the ramps. A new source of planes, such as a seeder for stairs, belongs in the fit phase and adds
ramps to the list. When a second path emits tiles, two passes compete for one cell, and the
output depends on which pass runs first.

`fit()` computes in grid cells of `--pitch` LittleTiles units, and multiplies the boxes and
shapes by the pitch at the end.

## Fit phase

1. `normals.py` sums `n nᵀ` for each voxel and recovers the axis of the surface without a sign.
   The source meshes have inconsistent winding, and a one-voxel shell has air on both sides of
   each surface voxel, so the sign can't come from occupancy. `_groups()` makes the up component
   positive, and the fall direction follows from the sign of the run component.
2. `_groups()` keeps a surface voxel when the coherence is at least `--slope-coherence`, the up
   component is in `UP_RANGE`, and the ridge component is at most `RIDGE_MAX`. `_groups()`
   groups the voxels by run axis, fall direction, and pitch in buckets of 8°.
3. `_components()` splits each group by 26-neighbour adjacency. The treads of a voxelized slope
   meet at edges and corners, and one roof face breaks into strips too short to fit when
   `_components()` uses face adjacency.
4. `_ramp_from_samples()` fits a weighted least-squares line through the sub-voxel centroids
   from `normals.py`. Then `_ramp_from_samples()` snaps the gradient to the simplest fraction with
   a denominator up to the run length, so two faces of one roof get the same pitch and meet at
   the ridge without a kink. `_ramp_from_samples()` drops the ramp when the snapped plane is
   outside `UP_RANGE`, when the fall direction of the fit differs from the fall direction of the normals, or when the p95
   deviation from the samples is above `--slope-tolerance`.

Each ramp is a `SLOPE` shape with an extent of whole pitch repeats. The template wedge is
`y + z <= 1`. Template z is the run, y is up, and x is the ridge. `slope_rotation()` picks the
orientation that maps those axes to the world axes of the ramp.

## Assignment phase

`_assign()` gives each surface voxel to the ramp with the plane nearest the voxel's top face.
The gap has to be at most `--slope-tolerance` plus one voxel, and the voxel has to be within one
voxel of the ramp's `bounds`. The voxel doesn't have to be inside the wedge. A voxelized shell
lies on both sides of the surface, and about half of the shell voxels lie above the plane.

`_emit()` then decides each block cell once:

- A cell without an assigned voxel stays with the box mesher.
- A cell with voxels of two ramps is contested, and goes to the corner search.
- A cell with one ramp gets a box. The box is the cell clipped to the shape extent. The cell falls back
  to boxes when the box is empty, or when a voxel lies more than one voxel above the plane. Such a
  voxel lies outside the wedge, and the voxel would disappear when `_emit()` claims the cell.
  `_emit()` claims the voxels below the plane with the rest.
- The cells of a ramp with fewer than `min_boxes` tiles fall back to boxes. A corner tile is
  emitted only when one of the corner's two ramps has tiles.

## Corner search

`_fit_corner()` samples the cell on a lattice of `CORNER_PROBE` points per axis, and builds the
solid that the two planes bound in the cell. The solid is the intersection of the two regions below the
planes when most voxels of the cell lie below both planes, and the union otherwise. `_fit_corner()`
scores the six shapes at the 24 orientations on three extents, and takes the best match with an
intersection over union above `CORNER_MIN_IOU`. The three extents are the cell and the extents
of the two ramps. When the extent is one cell, both planes of the shape are at 45°, and the
match is at most 0.875. A hip is one ramp's plane cut by a second plane, so a ramp's extent can match a
hip.

## Report

`obj2lt convert --slopes` prints the counts of `SlopeReport` on one line, and leaves out a count
of zero. A run on a roof prints a line such as:

```
slopes: 2396 sloped tiles across 27 ramps, 1036 cells contested by two ramps,
        597 solved with a corner shape, 523 cells fell back to boxes,
        94 cells the wedge did not reach, left to the mesher
```

| count | cells |
|---|---|
| contested by two ramps | cells with voxels of two ramps. Such a cell is at a hip, valley, or ridge |
| solved with a corner shape | contested cells with a corner tile |
| fell back to boxes | cells left to the box mesher by a failed corner search, a voxel above the plane, an empty box, a ramp under `min_boxes` tiles, or a corner without a ramp that has tiles |
| clipped at a ramp's end | tiles whose box covers part of the cell's voxels. A nonzero count means a ramp end inside a block |
| the wedge did not reach | cells where the plane crosses only the cell boundary. `_emit()` leaves the voxels of these cells to the box mesher |

A cell that falls back stays a staircase. When the geometry is new, a high fallback count is the
first sign of a bad fit.

## Checks in game

`obj2lt debug-slope` writes a small test model with one shape. Place the test model on the server of the test loop below,
and measure the slope:

```sh
cd converter && .venv/bin/obj2lt debug-slope -o ../slope3.ltmodel
cd converter && .venv/bin/obj2lt debug-slope -o ../wedge.ltmodel --size 16,16,16 --orientation 5
```

```sh
./tools/ltdev.sh place  ../slope3.ltmodel 0 5 0
./tools/ltdev.sh shapes slope3
./tools/ltdev.sh verify slope3 0 5 0 strict
```

`/ltimport shapes` resolves each shape and rotation of the model, and doesn't place tiles.

- `--preview` draws one pixel per 1/16 block, so a sloped tile appears in the preview as a
  staircase. `/ltimport dumpmesh` writes the mesh that LittleTiles builds.
- `dumpmesh` writes each tile as a closed solid. Two touching tiles then have coincident faces,
  and a renderer z-fights the faces into a dark line. In game, LittleTiles doesn't render such
  faces. Before you chase such a
  line, check whether the boxes touch.
- `/ltimport verify` compares the placed tiles with an expectation built from the same file, so
  a misreading of the cutout passes. `verify … strict` builds the mesh of each sloped tile with `Mesh3dUtil.meshFromTile()` of
  LittleTiles, and prints the bounds and volume of the mesh. When `strict` runs on the default `obj2lt debug-slope` ramp (a
  ramp that rises 1 block over 3 blocks), the readings are `0.8333 / 0.5 / 0.1667`. The three readings sum to 1.5 blocks. Three readings of 0.5 mean that the extent is clamped to each block.
- Check the seams between sloped tiles along the ridge axis as well as the run and up axes.
- Sloped tiles in pure white beside tinted plain tiles mean a LittleTiles build without the
  `Tessellator.setColorOpaque_I` call in the cutout path. In 1.6.67 the call is at
  `LittleTilesBlockRenderHelper.java:262`. Gradle takes the LittleTiles version of the dev client and
  server from `mod/dependencies.gradle`.

## Test loop

```sh
cd converter && .venv/bin/obj2lt convert model.obj --height 61 --pitch 8 --slopes -o ../out.ltmodel
```

From `mod/`:

```sh
./tools/ltdev.sh start
./tools/ltdev.sh place ../out.ltmodel 0 5 0
./tools/ltdev.sh verify <name> 0 5 0
./tools/ltdev.sh mesh   <name> 0 5 0
./tools/ltdev.sh save   myworld
```

Restart the server only after a change to the mod's Java. `/ltimport` reads the `.ltmodel`
file each time the command runs. Redirect the output of `ltdev.sh start` to a file. `ltdev.sh
start` starts the server in the background on the script's stdout, so a reader of a pipe never
gets end of file, and the command hangs.

## Tests

`cd converter && .venv/bin/python -m pytest` runs the suite. Two tests check for errors that the
mod doesn't report:

- `tests/test_shapes.py` checks each half-space form against the template meshes, and the
  orientation table against the LittleTiles dump. A wrong form or table gives a valid file with
  roofs in the wrong orientation.
- `tests/test_slopes.py::test_claimed_voxels_are_removed_not_duplicated` expands the sloped and
  plain boxes together, and fails when two boxes overlap.

These commands check the mod on a dev server:

- `/ltimport verify` reads the tiles back from the world and compares them with the `.ltmodel` file. Run `verify` again
  after a restart of the server to check the tiles that the server saved and loaded.
- `/ltimport verifyblueprint <name> [pieceBlocks]` builds the blueprint pieces of `/ltimport give` without giving an item, reads each
  piece back with `ItemRecipe.getPreview()` of LittleTiles, and compares the voxels with the `.ltmodel` file.

A client (`./gradlew runClient`) is needed to check how a player places a blueprint, the item tooltip, and the
preview.

## Known limits

- **Stairs and cliffs.** Flat treads and vertical risers are outside `UP_RANGE`, so a staircase
  doesn't seed a ramp. In the roof crop[^1], 82% of the surface is flat or vertical. A seeder
  that fits a plane to the upper boundary of a stepped region is open work, and belongs in the
  fit phase.
- **Fine pitch.** When the pitch is finer, one roof face breaks into several seed regions, and
  each region is shorter and noisier. Fewer cells fall back at `--pitch 8` than at a finer pitch:

  | `--pitch` | ramps | sloped tiles | cells fell back to boxes |
  |---:|---:|---:|---:|
  | 8 | 27 | 2396 | 523 |
  | 4 | 51 | 1652 | 1620 |
  | 2 | 92 | 2333 | 1765 |

- **Ridges and hips.** A cell at a ridge apex lies under two planes, and one `SLOPE` has one
  plane. When the corner search fails, the cell falls back to boxes, and a step appears at the
  ridge.
- **Off-axis walls.** An axis-aligned cutout can't follow a wall at an angle to the world axes.
  `--rotate` turns the model so that the walls align with the axes.
- **Free edges.** The wedge fills the cell below the plane, so at an eave, a verge, or a ridge
  cap a tile is up to one block thick where the source was a thin shell.

[^1]: Measurements on this page come from a crop of the Wuling city model. The crop is 79 x 61 x
    89 m and has 18,756 triangles. The conversion ran at `--pitch 8`, and the fine-pitch table
    has the other pitches.
