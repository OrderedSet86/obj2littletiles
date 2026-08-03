# Handoff — sloped tiles

Read this before touching `converter/obj2lt/slopes.py`. It records what is verified, what the
measurements actually were, and which mistakes cost the most time. `README.md` documents the
feature for someone using it; this is for whoever changes it next.

**State:** roofs come out as real planes and verify clean in game. Stairs, cliffs and most
hips still fall back to boxes, and the report says so on every run.

The crossbeams and the see-through slits reported from in game are fixed, and neither was where
it looked: both came from a ramp's extent stopping mid-block, not from the emitter. Fallback
cells on the Wuling roof crop went 1070 to 523 and clipped cells 410 to 0, with 2.3% *fewer*
tiles overall. `--slopes` is still off by default, and at `--pitch 2` it should stay off — see
problem 0.

---

## Run it

```sh
cd converter && .venv/bin/obj2lt convert model.obj --height 61 --pitch 8 --slopes
```

Then, to see it in a real client — **boot the server once**, not per test:

```sh
cd mod
./tools/ltdev.sh start                         # ~17 s, leave it up all session
./tools/ltdev.sh place ../out.ltmodel 0 5 0    # 0.2 s
./tools/ltdev.sh verify <name> 0 5 0           # 0.2 s
./tools/ltdev.sh mesh   <name> 0 5 0           # LittleTiles' own geometry as .obj
./tools/ltdev.sh save   myworld                # creative singleplayer save, spawn set
```

Only a change to the **mod's Java** needs a restart; converter changes never do, because
`/ltimport` reads the `.ltmodel` at command time.

---

## Verified facts

Trust these; each was measured, and several replaced a confident guess that was wrong.

**LittleTiles 1.6.31 does not tint cutout tiles.** `LittleTilesBlockRenderHelper` in 1.6.31
contains **zero** calls to `setColorOpaque_I`; 1.6.37 has one, in `renderTriangles`. A sloped
tile on 1.6.31 draws with whatever colour was last current, which against `LTColoredBlock`'s
untextured "clean" sub-block is pure white. This is invisible from the data — the colour is
correct in the `.ltmodel` *and* in the placed tile's NBT — and it is not Angelica.
`mod/dependencies.gradle` now pins the 1.6.37 jar from `mod/libs/` through `rfg.deobf`.

**An empty cutout renders as a white cube, not as nothing.** `renderCutout` returns
`FAILED` and the fallback draws the whole box. So a tile whose wedge misses its box is loudly
visible. `_emit` checks that the wedge reaches the box on an 8³ probe; before that check
existed, 78 of 1597 tiles came back with zero triangles.

**A shape's `size` may exceed one block**, and that is what makes a real pitch possible: a
roof at 2:3 is one cutout of extent `(x, 64, 96)`, not a staircase. Confirmed by
`/ltimport verify … strict`, which runs the mod's own CSG: a three-block 3:1 ramp reads
`0.8333 / 0.5 / 0.1667`, summing to exactly half of three blocks, each block's top edge the
next one's start. Three identical `0.5`s would mean the extent was being clamped per block.

**The orientation table is recoverable offline.** `OrientationMapper` lives in a `client.`
package but depends only on the JDK and JOML. `mod/tools/orientations.txt` is its dump;
`converter/obj2lt/orientations.py` carries the same 24 matrices and
`tests/test_shapes.py` checks the two against each other.

**All six shapes are half-spaces over the unit cube.** Derived by convex-hull decomposition
of the OBJs the mod ships, vendored at `converter/tests/data/littletiles_models/`. Four are
an intersection, `SLOPE_INNER_CORNER` is a union. `converter/obj2lt/shapes.py` carries them;
`tests/test_shapes.py` re-derives and compares.

> `trimesh.contains` **disagrees with the hull** on the two-plane shapes by 2–3% of samples —
> every template has faces lying exactly on the cube planes. The hull is the oracle. Do not
> reintroduce `contains` here.

**A ramp's extent has to land on block boundaries, and nothing was making it.** The ridge extent
came straight from the seed component's voxel range and the run/up extents from the fitted line,
so at `--pitch 8` — two grid cells to a block — an end landed mid-block about half the time.
**26 of 27 ramps** on the Wuling roof crop were off the grid on at least one axis. A tile's box
must sit inside the shape's extent (`shapes.inside` clips every template to its own cube, and a
box outside it renders as a white cube), so every straddling cell either lost its box outright —
376 cells — or kept a clipped one and handed the remainder back to the mesher — 412 cells. Those
788 cells are lines of staircase standing in finished planes, which is what gets reported from in
game as crossbeams.

`PAD_REPEATS` fixes it by extending along the fall line in whole pitch repeats, which is exact
rather than approximate: adding a repeat at the low end raises the plane's high edge by the rise
and drops its start by the run, so the rise/run quotient — and therefore the line — is unchanged.
Padding is applied **after** assignment (`Ramp.bounds` keeps the fitted extent) so a longer shape
never lets a ramp claim more than it explained.

| | clipped | no box | clean |
|---|---|---|---|
| before | 412 | 376 | 1189 |
| ridge snap only | 382 | 376 | 1219 |
| pad 2 + ridge snap | **0** | **71** | **1906** |

**A tile's box never leaves its own block, so a neighbour cannot cover anything.**
`TileBuilder.splitByBlock` splits per block and `_emit` clips every box to its cell. There used to
be a pass giving a grazed cell's voxels up when the cell above or below had a tile, on the
reasoning that its wedge covered them. Checked against the built geometry: **0 of 81** such cells
were covered and all 81 were holes, in lines up to ten cells long. The pass is deleted. What it
was really treating was the beam above, whose cause was the extent, not the grazing.

**`SOLID_PROBE` at 8 was too coarse to ask its own question.** Of 98 cells an 8-probe called
empty, **20 were not** — a 16-probe finds a wedge filling about 1% of the box, which is a real
sliver of roof being handed back to the mesher. The other 78 are still empty at 64, so 16 is
where the answer stops changing.

**Surface normals have no reliable sign.** The city OBJ is baked HLOD clusters with
inconsistent winding, so `normals.py` accumulates `n nᵀ` and recovers only an axis. Occupancy
cannot put the sign back: the default voxelization is a one-voxel shell, so a surface voxel
has air on both sides. `slopes.py` forces the up component positive instead, which is all a
fall direction needs.

---

## Design

Two phases, and the separation is the whole point.

**Fit** asks only *where are the planes*. Roof-facing surface is the only thing that seeds
one. Regions grow by **26-neighbour** connectivity — a staircase's treads meet at edges, not
faces, and 6-neighbour split one roof face into thirty two-cell strips. Each region is fitted
through the **sub-voxel centroids** the normal pass recorded, and the pitch is snapped to the
simplest fraction the run can carry, so two faces of one roof agree exactly instead of
getting 15/23 and 16/24 and meeting at a kink.

**Assign and emit** asks, per block cell, *which plane bounds the material here*. One answer
per cell, however the plane was found.

That second phase is the load-bearing idea and it took three attempts:

| attempt | what broke |
|---|---|
| one tile per cell, whole-cell box, biggest-fit-wins | any cell with two surfaces served only one; artefacts settled by precedence, so behaviour on 66k tiles didn't follow from behaviour on a gable |
| tighten the box to the voxels it explains | tiles stopped meeting; roof came out grooved |
| tighten on the **ridge axis only** | seams remained, and it didn't help the case it was for |

What works: a cell gets a tile only if the winning plane accounts for **everything** in it.
One stray voxel left for the box mesher would be a box overlapping the tile, which
LittleTiles rejects outright. That is a structural guarantee, not a tuned one.

A separate pass for a wall's raking edge was written and then **deleted**: a gable end is
bounded by the roof's *own* plane. Finding it twice — once as a roof, once as a rake — and
having the two fight over the cell was the entire source of the old design's
order-dependence. If you find yourself adding a second way to *emit*, stop; add a second way
to **seed** instead and let phase two stay as it is.

---

## Reading the report

Every run prints what it could not do. Silence would be worse than fallback: a refused cell
is a cell that stays a staircase, and on unfamiliar geometry that is the first sign the fit
is wrong.

```
slopes: 2396 sloped tiles across 27 ramps, 1036 cells contested by two ramps,
        597 solved with a corner shape, 523 cells fell back to boxes,
        94 cells the wedge did not reach, left to the mesher
```

- **contested** — two planes bound one cell. A hip, valley or ridge.
- **solved with a corner shape** — template-matched against the solid the two planes
  describe, all 6 shapes × 24 rotations, accepted at IoU ≥ 0.90.
- **clipped at a ramp's end** — the cell straddles the extent boundary; only the voxels the
  clipped box covers are claimed. Claiming the rest deleted material with nothing drawn, which
  looked like a notch out of the wall under an eave. Since `PAD_REPEATS` this should be **0** on
  ordinary geometry; if it comes back, the padding failed to reach a block boundary and the
  crossbeams are back with it, so the count is worth watching rather than skimming.
- **the wedge did not reach** — surface only grazes the cell boundary. The cell keeps its voxels
  and the mesher draws them. It used to give them up when a neighbour had a tile; that neighbour
  could never actually cover them and every such cell was a hole.

---

## Reported failure cases

Everything below was seen in a real client and traced. Symptom first, because that is what
you will have. "Fixed" means fixed and verified in game, not merely believed.

| what you see | cause | status |
|---|---|---|
| Sloped surfaces are **pure white**, ordinary tiles beside them correctly tinted | LittleTiles **1.6.31** never calls `setColorOpaque_I` in its cutout path, so the tile draws with whatever colour was current — and `LTColoredBlock` meta 0 is a white texture | **fixed** by pinning 1.6.37 in `dependencies.gradle` |
| Scattered **solid white cubes** among otherwise good geometry | a tile whose wedge missed its box: LittleTiles' CSG returns an empty mesh, `renderCutout` yields `FAILED`, and the fallback draws the full box | **fixed** — `_emit` requires the wedge to reach the box (78 of 1597 before) |
| **Beams laid across a slope**, parallel to the ridge | *not* the grazed cells, as first believed — the ramp's extent stops mid-block, so cells at its edge lose their box and fall back to the staircase | **fixed** — `PAD_REPEATS`, see below |
| A **notch cut out of the wall** under an eave | a cell straddling the end of a ramp's extent had its box clipped, but *all* its voxels were claimed, so the material below the clip was drawn by nobody | **fixed** — only what the box covers is claimed |
| A **step and a vertical face at the ridge**, where two roof faces should meet | the apex cell is bounded by two planes; one `SLOPE` cannot express both, so one face wins and the other terminates | **open** — see problem 2 |
| **Stairs and cliffs stay blocky** while roofs go smooth | a staircase is flat treads plus vertical risers, both outside the seed band, so no plane is ever proposed there | **open** — see problem 1 |
| Roof colours look like **random noise** | the source roof is finely striped and a stripe is thinner than a voxel | **open, has a knob** — see problem 4 |
| **See-through slits** along a roof, ten cells long | grazed cells gave their voxels up believing a neighbouring tile covered them; a tile's box never leaves its own block, so nothing did | **fixed** — the claim is deleted, they keep their voxels |
| **Floating slopes** under the pavilion eaves | nothing floats: the slope pass adds **zero** disconnected geometry. What is there is a thickened eave — the wedge fills its whole block cell below the plane, and at a free edge that is up to a block of solid where the source was a thin shell | **not a defect**, measured; see below |

Two of these — the beams and the ridge step — looked like one symptom and were two unrelated
causes. Measure before grouping.

## What to do next, in order

1. **A boundary seeder** (problem 1). Biggest change to what the output looks like: it is the
   only thing that will touch stairs, cliffs, terraces and podiums, which are most of Wuling.
   Feed it into the ramp list; do not let it emit. Problem 0 makes this more urgent, not less —
   at fine pitch the normal-seeded regions fragment and the fallback count roughly triples.
2. **Vectorise the corner search.** 1036 cells x 3 extents x 6 shapes x 24 rotations is 447k
   `shapes.inside` calls, 24% of the converter's runtime at `--pitch 8`. Note it is *not* the
   bottleneck at fine pitch — contested cells barely grow while voxels grow 4x per halving — so
   measure before optimising: at `--pitch 2` the time is in `minimize_tiles` and colour sampling.
3. **Mark the three slow tests** `@pytest.mark.slow` — 62 of the suite's 78 s is
   `test_nearest_scales_to_a_modpack_palette` and two rasterizer tests, none of which touch
   slopes. `pytest tests/test_slopes.py tests/test_shapes.py` is 7 s.
4. **Then the whole district**, not before: the report's fallback counts are the gate. A district
   does not fit in memory in one pass, so it has to be cut — use scene mode (below) rather than
   converting pieces independently.

Both of the things this list used to open with are done. The floating slopes were not a defect
(see the failure table) and the crossbeams were the extent, not the emitter.

## Open problems

**0. The fit gets *worse* as the pitch gets finer, which is the opposite of the intuition.**
Same crop, same fitter, only `--pitch` changed:

| pitch | ramps | sloped tiles | cells fell back to boxes |
|---|---|---|---|
| 8 | 27 | 2396 | 523 |
| 4 | 51 | 1652 | 1620 |
| 2 | 92 | 2333 | 1765 |

Finer voxels fragment the seed regions — a roof face that was one 26-connected component at
half-block voxels breaks into several at eighth-block ones, and each fragment is separately too
short, too noisy, or disagrees with its neighbours on pitch. So a boundary seeder (problem 1)
matters **more** at fine pitch, not less, and anyone reaching for `--pitch 2` to get more detail
should know they are also getting a worse fit. At `--pitch 2` on Wuling the honest answer today
is to leave `--slopes` off.

**1. Stairs and cliffs are never fitted, and cannot be.** Measured band distribution of the
Wuling crop's surface:

```
|n.y| 0.000–0.050   40.9%   vertical wall
      0.050–0.350    5.3%   rejected as wall
      0.350–0.985   10.1%   in the seed band
      0.985–0.999    2.8%   rejected as too flat
      0.999–1.010   40.8%   dead flat
```

82% is dead-flat or vertical, and a staircase is exactly that. It yields **no seed voxels**,
so no plane is ever proposed. The fix is a second seeder over a region's **upper boundary**
rather than its normals — fit a plane to the top of a stepped region. Phase two needs no
change. An earlier version of this existed as `_monotonic_rakes`; recover it from git rather
than rewriting, but feed it into the ramp list instead of emitting from it.

**2. Corner shapes rarely win on merit.** Of 1845 shaped tiles, 1828 are plain `SLOPE` and
only 17 are corners (`SLOPE_TRIANGLE` 6, `SLOPE_TRIANGLE_CORNER` 6, `SLOPE_INNER_CORNER` 5).
Most contested cells turn out to be better described by *one* plane at the right extent.

The extent candidate is what matters, and it is worth knowing why. Over 200 contested cells:

| shape extent | mean IoU | ≥ 0.90 |
|---|---|---|
| the cell | 0.755 | **0 of 200** |
| a ramp's own extent | 0.833 | **131 of 200** (max 1.000) |

Forcing the cell extent pins both of the shape's planes to 45°, capping the match at 0.875
forever. Inheriting a ramp's extent *is* what a hip is — that ramp's plane, cut by a second.
373 further contested cells are entirely solid (both planes above them) and correctly need no
tile at all.

**3. Off-axis walls are untouched.** Wuling is authored ~48.8° from the world axes, so walls
staircase *in plan*, which no axis-aligned cutout helps. Bake the angle in with the
converter's `--rotate`; `examples/build_city_block.py` measures 19% fewer tiles from doing so.

**4. Fine stripes alias.** The roofs are finely striped in the source and a stripe is thinner
than a voxel at `--pitch 8`, so colour comes out as per-tile noise. `--merge-tolerance` is the
lever, not slopes:

| `--merge-tolerance` | tiles | colours |
|---|---|---|
| 12 (default) | 64,145 | 529 |
| 25 | 52,019 | 440 |
| 40 | 46,696 | 340 |

**And no pitch will recover them, because they are not in the source.** The roof ribs visible in
the game are neither geometry nor available in the atlas:

- the crop is 18,756 triangles over 79 x 61 x 89 m, median edge **1.05 m**. Only 18% of triangles
  are smaller than a `--pitch 8` voxel and 4.3% smaller than `--pitch 4`. It is a baked HLOD
  shell; there are no ribs to find.
- the baked HLOD0 atlases carry **2.5–4.6 texels per metre** — a 256² atlas over a 64 m cluster is
  exactly 4/m. At `--pitch 8` we take 2 samples per block, under the texture. **`--pitch 4` matches
  it. Past `--pitch 4` there is no more information and finer voxels only interpolate.**

So `--pitch 4` is the resolution ceiling of this data, and the crispness in the game screenshots
lives on the original prop meshes and their own textures — the `P_` prefab instances in the
extraction repo's open problem 2, not anything the converter can do.

**5. Floating slopes — closed, nothing floats.** Rasterizing the mod's own `dumpmesh` output and
labelling 26-connected components at 0.25-block separation gives **one** detached piece in the
whole crop, and that piece is already detached in the source voxels. The slope pass adds no
disconnected geometry at all.

What is really there is a thickened eave, and it is inherent rather than a bug: a tile's wedge
fills its whole block cell below the plane, so at a free edge — eave soffit, verge, ridge cap —
that becomes up to a block of solid where the source was a thin shell. Against the box build,
the slope pass adds 137 block volumes and removes 585; nothing it adds is more than **1.02
blocks** from a source voxel, and 90% is within half a block.

Worth knowing before trying to "fix" it: the design notes above record that tightening the box
to the voxels it explains was tried twice and grooved the roof both times. Any fix here refuses
cells; it does not shrink boxes.

---

## Cutting a district into pieces

A district does not fit in memory in one pass, so it has to be cut. Converting the pieces
independently does not work, and the reason is worth stating because both halves are invisible
until you look at a join.

**The scale is derived per piece.** `voxelize` scales by `(height x 16 - pitch) / extents_y`, and
two pieces of one district are different heights, so they come out at different blocks-per-metre.
`--scale` alone does not fix this; it still normalises against the mesh's own bounds.

**The lattice is anchored per piece.** Each is rebased on its own lowest voxel, so neighbours sit
a fraction of a block out of step and a wall crossing the join gets a notch.

`--scene-origin X,Y,Z` with `--scale` fixes both: the scale is stated rather than derived and the
lattice is anchored at one point for the whole district. The piece is still indexed from its own
zero, and the run prints the whole-block offset to place it at.

**And the pieces must be cut overlapping.** `crop_obj.py` keeps a face whose centroid is inside
the box, so a triangle lying across a cut is voxelized whole by whichever piece owns it and spills
into its neighbour — measured at **26,701 cells double-claimed** on a 2x2 test cut, and
LittleTiles answers overlapping tiles by dropping them. Cut with a margin larger than the biggest
straddling triangle and pass `--scene-clip` to give each piece the half-open box it owns. Then
every cell falls in exactly one piece.

Verified on the roof crop, four pieces against the same model converted whole:

```
whole 589,377 cells | pieces 589,377 cells
  identical occupancy: True     missing: 0     extra: 0     OVERLAP: 0
```

Without the clip the same cut is `OVERLAP: 26,701`, and occupancy still compares equal — so
comparing occupancy alone will tell you it works when it does not. Count the duplicates.

---

## Gotchas that cost real time

- **`--preview` cannot show you a slope.** It rasterises one pixel per 1/16 block, which is
  the box grid's resolution but not a cutout's — a cutout is a real plane. A seamless roof
  renders as the staircase it replaced. `/ltimport dumpmesh` is the only honest view.
- **`dumpmesh` writes each tile as a closed solid**, so where two meet you get coincident
  faces and a renderer z-fights them into a dark line. In game LittleTiles culls those. Before
  chasing such a line, group the boxes by column and check whether the tiles actually touch.
- **`verify` cannot catch a misunderstanding of the cutout**, because it compares our
  expectation against a tile built from that same expectation. `verify … strict` runs the
  mod's CSG and reports real bounds and volumes. Use it.
- **Check all three adjacency directions.** Gaps between sloped tiles appeared only along the
  **ridge** axis; run and up were clean, and checking just those two said everything was fine.
- **The dev runtime resolves LittleTiles from Gradle, not from `run/*/mods`.** Everything was
  tested against 1.6.31 for a long time while the 1.6.37 jar sat unused in `~/Downloads`.
  Check `dependencies.gradle` before trusting any in-game observation.
- **Never hardcode a sleep around the server.** Boot is 9 s and placing 52k tiles is under a
  second; a loop that took 5–6 minutes was 290 s of `sleep` and nothing else. `ltdev.sh`
  synchronises on a `say <marker>` echoed back into the log.
- **Watch out for shadowed locals.** A `first` meaning "lower axis" was clobbered by a
  pre-existing `first` meaning "lower level" once per loop iteration, collapsing 319 boxes
  onto 21 positions. The tests caught it; reading the code twice had not.
- **`pkill -f` matches the invoking shell.** It killed the agent's own session twice. `pgrep -f`
  has the same edge and it is worse, because it fails silently: `while pgrep -f "foo.py"; do
  sleep 30; done` never exits, since the waiting shell's own command line contains `foo.py` and
  matches. Wait on a **file** condition instead — `grep -q done run.log`.
- **Never pipe `ltdev.sh start`.** It detaches a subshell whose `tail -f` inherits your stdout, so
  `| tail -2` never sees EOF and hangs until the harness kills the process group — taking the
  server you just booted with it. Redirect to a file. A leftover server then holds port 25565 and
  the next three boots die on `FAILED TO BIND TO PORT`, which reads like a different problem.
- **The dev heaps are far too small and the obvious fix does not work.** RFG gives the server 4 GB
  and the client 6 GB; a placed LittleTiles tile costs about **2.8 KB resident**, so a district
  dies on `GC overhead limit exceeded` after ~3 M tiles. `obj2lt.serverHeap` / `obj2lt.clientHeap`
  in `gradle.properties` set them. They have to be applied in `doFirst` — RFG configures its run
  tasks after the build script is evaluated, so a plain `maxHeapSize =` is silently overwritten
  and the JVM still comes up on the default. Check `ps -o args= -p <pid> | grep -o '\-Xmx[0-9]*[GM]'`
  rather than trusting the build script.
- **The same 2.8 KB is what the client pays for loaded chunks.** At a district's ~12k tiles per
  chunk that is ~10 GB at render distance 8 and ~21 GB at 12, before rendering. A build that only
  fits the server by brute force is one nobody can walk around in.

---

## Tests

`cd converter && .venv/bin/python -m pytest` — 143 tests.

The two that matter most:

- `tests/test_shapes.py` — every half-space form against the mod's own template meshes, plus
  the orientation table against LittleTiles' dump. An error here is completely silent: the
  converter emits a well-formed file, the mod places it without complaint, and a roof faces
  the wrong way.
- `tests/test_slopes.py::test_claimed_voxels_are_removed_not_duplicated` — expands the sloped
  and plain boxes together and asserts a disjoint voxel set. This is the one that catches an
  overlap, which LittleTiles resolves by dropping tiles rather than by complaining.
