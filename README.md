# obj2littletiles

Import `.obj` 3D models into Minecraft 1.7.10 (GTNH) as [LittleTiles](https://github.com/GTNewHorizons/LittleTiles)
structures, scaled to a given height in blocks.

Two halves:

- **`converter/`** — a Python CLI that voxelizes an `.obj`, samples colour off its texture
  or vertex colours, greedy-merges the voxels into as few boxes as possible, and writes a
  `.ltmodel` file.
- **`mod/`** — a small 1.7.10 Forge mod that reads `.ltmodel` files and adds `/ltimport`
  to place them in the world or hand you blueprint items.

## Why this exists

The only other OBJ importer for LittleTiles is
[LT-3D-Importer-Exporter](https://github.com/Timardo/LT-3D-Importer-Exporter), which is
**Minecraft 1.12.2 only** and targets the modern LittleTiles line. GTNH runs 1.7.10 with a
fork of the *old*, pre-1.10 LittleTiles — different classes, different NBT, no shared code.
[Minecraft-Littletiles-Reader](https://github.com/Gaksy/Minecraft-Littletiles-Reader) goes
the other direction (LittleTiles → OBJ).

## Usage

### 1. Convert

```sh
cd converter
uv venv && uv pip install -e ".[dev]"
.venv/bin/obj2lt convert ../examples/tree.obj --height 5 --preview tree.png
```

`examples/tree.obj` is a low-poly tree with two flat, well-separated colours — a good first
conversion, because a mirrored axis or colour bleed is obvious at a glance. Regenerate or
tweak it with `converter/.venv/bin/python examples/make_examples.py`.

Useful flags:

| Flag | Effect |
| --- | --- |
| `--height N` | Target height in blocks (required). |
| `--up z` | Source model is Z-up, as Blender exports by default. |
| `--solid` | Fill the interior. Default is a hollow shell. |
| `--pitch N` | Coarsen resolution: 1 = 1/16 block, 2 = 1/8, ... The main tile-count lever. |
| `--quantize N` | Colour levels per channel (default 32). Lower merges more aggressively. |
| `--colors N` | Reduce to an N-entry median-cut palette instead of `--quantize`. |
| `--merge-tolerance N` | Flatten connected regions varying by less than N (RGB distance) into one colour. The main tile-count lever; default 12, 0 disables. |
| `--dither` | Floyd–Steinberg error diffusion in 3D. See the note below. |
| `--color R,G,B` | Flat colour for models with no colour variation. Ignored if the model is really coloured. |
| `--rotate X,Y,Z` | Extra degrees applied after `--up`, e.g. `90,0,0` to stand up a face-down export. |
| `--max-tiles N` | Fail rather than emit more than N tiles. |
| `--preview out.png` | Orthographic front/side/top render, so you can check before going in-game. |

`obj2lt inspect model.ltmodel` re-reads a finished file and reports its size, tile count
and colour count.

### 2. Place

Drop the `.ltmodel` into `<instance>/config/obj2littletiles/`, then in game:

```
/ltimport list                      list available models
/ltimport place <name>              place at the block you're looking at
/ltimport place <name> <x> <y> <z>  place at explicit coordinates
/ltimport place <name> [x y z] rx=90 ry=180 rz=0    rotate in quarter turns
/ltimport give <name> [pieceBlocks] blueprint items into your inventory
/ltimport chest <name> [pieceBlocks] blueprint items into the container you're looking at
/ltimport verify <name> <x> <y> <z>  read the placed tiles back and diff against the file
/ltimport verifyblueprint <name> [pieceBlocks]   check the blueprint items without placing them
```

The model's **minimum corner** lands on the origin block, extending +X/+Y/+Z from there.

For `place` without explicit coordinates, the origin is the block **directly above** the
one you are aiming at, so the model always lands upright and in the same spot regardless
of which face you happened to click. Aiming at something replaceable (tall grass, a snow
layer) uses that block directly, so the model still sits on the ground. Pass explicit
`x y z` when you want the corner at an exact spot.

## Rotation

By default `place` yaws the model so its **north (−Z) side faces you**, so a statue looks
back at whoever placed it no matter where they stand.

Override with `rx=`, `ry=`, `rz=` in whole multiples of 90 degrees. An explicit `ry=`
*replaces* the automatic facing rather than adding to it, so `ry=0` pins the model to its
authored orientation. `rx=`/`rz=` are always applied on top — `rx=90` is what stands up an
export that is lying face down.

Only quarter turns are accepted. Boxes are axis-aligned integers on a fixed 1/16 grid, so
any other angle would have to re-voxelize to avoid tearing the model into gaps and
overlaps; for those, use the converter's `--rotate`, which rotates the mesh before
voxelizing and so handles arbitrary angles cleanly.

`verify` accepts the same `rx=`/`ry=`/`rz=` tokens, but never applies the automatic
facing — it has no way to know which way the placer was looking.

## The chunk save limit

Vanilla `RegionFile.write` stores a chunk's sector count in a **single byte**:

```java
int k1 = (p_76706_4_ + 5) / 4096 + 1;
if (k1 >= 256) { return; }          // silently discards the chunk
```

A chunk whose compressed NBT exceeds 255 × 4096 ≈ 1020 KiB is dropped on save with no
exception and no log line. The offset table keeps pointing at the previous version, so the
model looks correct until you reload and then comes back truncated along chunk boundaries.

Tall models are the dangerous shape, because **height concentrates into one chunk column**.
The 70-block dragon puts 79639 of its 135822 tiles — 87% — into a single 16×16 column,
roughly 1.8 MiB compressed. Measured cost is about **15.2 compressed bytes per tile**, so
the vanilla ceiling lands near 68000 tiles in one chunk.

**GTNH is unaffected**: Hodgepodge's `SPIGOT_EXTENDED_CHUNKS` mixin
(`remove2MBChunkLimit`, default on) writes 255 as an overflow sentinel and stores the real
length in the sector header. Hodgepodge is therefore a **required** dependency for
tile-heavy models, not an optional one, and it is in the dev runtime so `runClient`
matches. Confirmed working: the dragon's hot chunk saves with `sector count = 255,
real payload 1821 KiB` and verifies 135822/135822 after a reload.

On a stock 1.7.10 pack without Hodgepodge, keep the worst chunk under ~48000 tiles. The
converter reports the figure and warns when it is over.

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

## Resizing

Size is fixed at conversion time — re-run `convert` with a different `--height` and
overwrite the `.ltmodel`:

```sh
.venv/bin/obj2lt convert model.obj --height 12 -o <instance>/config/obj2littletiles/model.ltmodel
```

Then `/ltimport place model` again. There is no in-game resize: the LittleTiles grid is
fixed at 16 subdivisions per block, so changing size means re-voxelizing against that grid.
Scaling the boxes in-place would only work for whole-number factors, and even then it just
makes the existing voxels chunkier rather than adding detail. Re-converting is both more
accurate and about as fast.

**`place` is the path to prefer.** It writes tiles directly server-side, so it works at
any model size.

`give`/`chest` produce a portable, tradeable artifact you can position by hand, but they
are bounded by two separate limits, both explained in [docs/FORMAT.md](docs/FORMAT.md):

- Placing a blueprint sends the whole stack NBT client→server, and that packet is
  [hard-capped at 32k](docs/FORMAT.md#the-32k-packet-budget) — going over crashes the game
  outright, on real GTNH too. Pieces are automatically subdivided to stay under budget, so
  a detailed model becomes many pieces.
- Each piece is capped at [7 blocks per axis](docs/FORMAT.md#the-7-block-piece-limit)
  because the placement offset maths truncates coordinates to a signed byte.

Always **sneak** while placing blueprint pieces — non-sneak placement goes through the
truncating offset path.

## Tile count

Tile count, not file size, is the real constraint: every tile becomes six quads in the
chunk mesh. The converter reports the worst-loaded block and warns past 400 tiles in one.

**Colour detail costs far more than geometry does.** The jade dragon at 10 blocks tall
needs 2392 tiles in one flat colour, but 10048 with a 24-entry palette — 4x more. On a
textured surface almost every voxel differs slightly from its neighbours, so runs never
form and the tile count approaches the voxel count. Shrinking the palette barely helps,
because the speckle just redistributes between fewer entries.

`--merge-tolerance` is therefore the lever that matters. It grows connected regions whose
colour stays within the given RGB distance and flattens each to its mean, which creates
large uniform runs the mesher can collapse while leaving real colour boundaries intact:

| `--merge-tolerance` | tiles | worst block |
| --- | --- | --- |
| 0 (off) | 10254 | 1250 |
| 12 (default) | 6458 | 797 |
| 20 | 4860 | 574 |
| 30 | 3591 | 375 |
| 45 | 2676 | 291 |

Around 20 the marbling still reads clearly; by 45 it has visibly flattened. Raise it before
reaching for `--pitch`, which throws away shape as well as colour.

`--solid` is worth trying too, but only on chunky shapes. A hollow cube needs at least six
slabs while a solid one is a single box, so solid wins by 3x there. On a slender model
there is barely any interior to collapse and it comes out slightly *worse* than a shell —
the dragon is 1845 tiles solid vs 2392 hollow in one colour, but 10698 vs 10048 at 24
colours, because the surface detail dominates either way. Measure, don't assume.

Rotating at place time (`ry=` and friends) costs a few percent, because the per-block
optimisation is done at conversion time and a rotated model straddles block boundaries
differently. If a model always wants the same orientation, use the converter's `--rotate`
instead: it re-voxelizes and so re-optimises.

## A note on dithering

`--dither` implements Floyd–Steinberg error diffusion generalised to 3D: voxels are walked
in scan order and each one's quantization error is spread over the neighbours that come
later, weighted by inverse distance.

It matters far less here than it does in [mapartcraft](https://github.com/rebane2001/mapartcraft),
and it is worth understanding why before reaching for it. Map art is forced onto a fixed
palette of about 62 block colours, so dithering is the only way to suggest a colour that
isn't in the palette. LittleTiles tints each tile with an arbitrary 24-bit RGB value, so
there is no forced palette — `--quantize`/`--colors` exist to cut *tile count*, not because
the colours are unavailable.

So dithering only helps when you have deliberately squeezed the palette small and want the
lost gradient back. On a low-contrast source like the jade marble statue, 24 colours is
already indistinguishable from the original with or without it. Reach for `--dither` when a
small `--colors` value is visibly banding, not by default.

## Building the mod

```sh
cd mod
./gradlew build            # jar lands in build/libs/
./gradlew runClient        # dev client with LittleTiles on the classpath
```

## Testing

```sh
cd converter && .venv/bin/python -m pytest
```

The converter tests cover greedy-merge losslessness (boxes must re-expand to exactly the
input voxel set, with no overlaps), `.ltmodel` round-trips, and an orthographic silhouette
check that catches scale, axis-swap and mirroring errors.

For the mod, `/ltimport verify` is the end-to-end check — it reads the tiles back out of
the world and diffs them against the source file. A headless dev server is enough to
exercise it:

```sh
cd mod
mkdir -p run/server/config/obj2littletiles
cp your.ltmodel run/server/config/obj2littletiles/
(echo y; sleep 60; printf 'ltimport place your 0 70 0\nltimport verify your 0 70 0\nstop\n') | ./gradlew runServer --console=plain
```

Re-running with only the `verify` line afterwards confirms the tiles survived being
written to and read back from disk.

`verifyblueprint` covers the `give`/`chest` items without needing anyone to right-click
them: it builds the pieces, reads each back through LittleTiles' own `ItemRecipe.getPreview`,
reassembles them into model coordinates and diffs the voxels against the source file. It
also compares `ItemRecipe.getSize` — the byte-truncating path — against each piece's true
extent, so an oversized piece is caught rather than silently misplaced.

What that still cannot reach is the client: actually right-clicking a blueprint to place
it, the item tooltip and preview rendering, and inserting into a container. Those need
`./gradlew runClient`.
