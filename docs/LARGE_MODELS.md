# Large models: scenes, districts and the memory they cost

The [README](../README.md) covers the ordinary path — one `.obj`, one `.ltmodel`, place it and
look at it. This is the rest: many pieces at one scale, one model too big to convert in a single
pass, and what that costs to run.

## Whole scenes

For a scene exported as many pieces plus a placement table, convert everything at one
world scale and place it from a manifest.

```sh
.venv/bin/obj2lt convert-all pieces/ --scale 0.5 -o <instance>/config/obj2littletiles/
```

`--scale` is blocks per source unit and replaces `--height`. Every piece then comes out at
a consistent size, which `--height` cannot express — it would make a 1-metre prop and a
30-metre building the same height. `convert-all` writes a `manifest.csv` skeleton whose
coordinates are each piece's own minimum corner scaled into blocks.

If your source meshes are already in world space, that skeleton is the answer. If instead
each mesh sits at its own origin and a separate table gives the instance transforms, add
those positions to these offsets.

```
# model,x,y,z[,rx,ry,rz]
statue_base,120,64,-340
statue_body,120,68,-340,0,90,0
```

### Cutting one big model into pieces

A scene of separate props is the easy case. Cutting *one* model up — a city district too large
to voxelize in a single pass — needs `--scene-origin`, or the pieces will not line up.

Two things go wrong without it, and neither is visible until you stand on a join. The scale is
derived from each mesh's own height, so pieces of different heights come out at different
blocks-per-metre; and the lattice is anchored at each mesh's own corner, so neighbours sit a
fraction of a block out of step.

```sh
.venv/bin/obj2lt convert piece_0_0.obj --scale 1.0 --pitch 2 \
    --scene-origin=994.2,221.4,-828.0 \
    --scene-clip=0,-1e6,0,127,1e6,163
```

`--scene-origin` states one lattice anchor for the whole district and makes `--scale` an exact
blocks-per-unit rather than something derived, so every piece shares one grid. The piece is
still indexed from its own zero, and the run prints the whole-block offset to place it at:

```
scene offset: place at (126, 27, 0) blocks relative to the scene origin
```

`--scene-clip` is the half-open box, in blocks from the origin, that this piece owns. **Cut the
pieces overlapping and clip here.** A cutter that keeps whole triangles hands a triangle lying
across a cut to one piece only, which then voxelizes it in full and spills into its neighbour —
measured at 26,701 doubly-claimed cells on a 2×2 test cut, and LittleTiles answers overlapping
tiles by dropping them. With a margin wider than the biggest straddling triangle plus the clip,
every cell lands in exactly one piece.

Checking a cut: expand every piece to voxels, add its offset, and compare against the same model
converted whole. Occupancy alone is not enough — it compares equal even when pieces overlap, so
count the duplicates too.

Then in game:

```
/ltimport batch scene                     dry run — totals, distinct models, missing files
/ltimport batch scene only=statue         restrict to names with that prefix
/ltimport batch scene go limit=20         place the first 20
/ltimport batch scene go at=500,70,500    shift the whole scene by that offset
/ltimport batch scene go origin=here      ...or to the block you are looking at
/ltimport batch scene go                  place everything at its manifest coordinates
```

Manifest coordinates are **absolute** and ignore where you are standing, because a scene's
layout belongs to the manifest. `at=` and `origin=here` shift the scene as a unit, which is
what you want when an extractor's coordinates are in the source game's world space.

Manifest rotations may be **any angle** and are snapped to the nearest quarter turn, with a
report of how far anything had to move. Snapping is not a loss worth avoiding: boxes are
axis-aligned integers on a 1/16 grid, so an off-axis rotation would have to re-voxelize to
avoid tearing the model. If a particular piece needs a true off-axis angle, bake it in at
conversion time with the converter's `--rotate` and emit it as its own model.

It dry-runs unless you add `go`, because a scene manifest can easily describe more tiles
than a world will render and every placement is a destructive edit. The dry run reports
the total tile count, how many distinct model files are involved, and names any that are
missing; malformed manifest lines are reported with their line numbers either way.

The automatic player-facing yaw is **not** applied in batch mode — a scene's orientation
comes from the manifest, not from where you happen to be standing.

### A worked example: an Endfield city block

`examples/build_city_block.py` builds a scene from Endfield HLOD0 cluster exports.

Each exported cluster is centred on its own origin — the true world transform lives in
streaming data that has not been decoded. But the filename carries a grid cell,
`S_HLOD0_<gx>_<gy>_Cluster_<hash>`, and HLOD0's grid is 50x49 against HLOD1's 25x24, so
its cells are half HLOD1's 125 m: **62.5 m**. Placing one cluster per cell reproduces the
layout at cell granularity with nothing overlapping. Several clusters from the *same* cell
would pile up, since the intra-cell offset is exactly what is missing.

```sh
converter/.venv/bin/python examples/build_city_block.py \
    --cells 22,28 24,30 --scale 1.0 --pitch 8 \
    -o <instance>/config/obj2littletiles/
```

`--scale 1.0` is one block per metre, which matches Minecraft's own human scale.
`--pitch 8` is half-block detail: at full 1/16 resolution a 70x46x84 m block would be a
billion-cell voxel grid, and architecture has little sub-half-block detail to lose.

## `--solid` does not help framerate. It costs it.

The intuition is that a hollow shell wastes geometry on its inward-facing interior surface, and
filling it would let those faces cull away. **LittleTiles does not cull faces between adjacent
opaque tiles at all**, so there is nothing to recover — filling the interior only adds tiles,
and every one of them emits all six quads whether or not it is buried.

The gate is explicit, in `LittleTilesFaceCuller.ignoreForCulling`:

```java
return cube.block == null || cube.meta == -1 || cube.block.isOpaqueCube();
// "Clipping opaque blocks costs more CPU than the saved GPU work is worth."
```

and `LittleTilesBlockRenderHelper` then calls `renderBlockAllFaces`, which sets vanilla's
`renderAllFaces = true` and so suppresses every `shouldSideBeRendered` check. The culler that
does exist only fires for non-opaque tiles matching a neighbour in block, meta *and* colour —
glass and ice, not `LTColoredBlock`. Cost is linear in tile count, in both render passes
(`BlockTile.canRenderInPass` returns true for 0 and 1, so a chunk rebuild does all of it twice).

Measured on the 90-block jade dragon, `--colors 24`:

| | tiles | worst block | worst chunk |
|---|---|---|---|
| hollow | 291,599 | 446 | 1624 KiB |
| `--solid` | 374,394 | 525 | 2132 KiB |

+28% tiles and roughly half a million additional quads, none of them visible. `--solid` is for
models whose shell would be cut open by later editing, not for performance.

**The levers that do work** reduce tile count. Same model, same height:

| | tiles | worst block |
|---|---|---|
| `--merge-tolerance 12` (default) | 291,599 | 446 |
| `--merge-tolerance 36` | 205,055 | 281 |
| `--merge-tolerance 48` | 187,087 | 263 |
| `--pitch 2` | 104,859 | 165 |

Raising `--merge-tolerance` costs only colour banding and is the first thing to reach for;
`--pitch 2` halves the resolution but is by far the biggest single win.

## Dev-runtime memory

RetroFuturaGradle gives the dev server 4 GB and the dev client 6 GB, which is right for the
ordinary case and far too small once a model runs to millions of tiles: **a placed LittleTiles
tile costs about 2.8 KB resident**, so a large import dies on `GC overhead limit exceeded`
somewhere past 3 M tiles. Both overrides are off by default — uncomment them in
`mod/gradle.properties` when you need them:

```properties
obj2lt.serverHeap = 24G
obj2lt.clientHeap = 32G
```

The same 2.8 KB is what a *client* pays for the chunks it has loaded, so it is worth budgeting
by tiles in view rather than by total: at ~12k tiles per chunk that is roughly 10 GB at render
distance 8 and 21 GB at 12, before rendering. A build that only fits by brute force is one
nobody can walk around in.

If you set these and the JVM still comes up on the default, check
`ps -o args= -p <pid> | grep -o '\-Xmx[0-9]*[GM]'` rather than trusting the build script —
RFG configures its run tasks *after* the build script is evaluated, so the values have to be
applied in `doFirst` (they are, in `build.gradle.kts`) or they are silently overwritten.
