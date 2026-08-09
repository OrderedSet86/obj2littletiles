# obj2littletiles

Import `.obj` 3D models into Minecraft 1.7.10 (GTNH) as [LittleTiles](https://github.com/GTNewHorizons/LittleTiles)
structures, scaled to a given height in blocks.

![A 90-block jade dragon statue, imported and placed in a plaza](docs/img/dragon-90.png)

Generated with:

```sh
obj2lt convert wuling_dragon_statue_baked.obj --height 90 --colors 24 \
    --name dragonbaked90 -o dragonbaked90.ltmodel --preview db90.png
```

Two halves:

- **`converter/`** — a Python CLI that voxelizes an `.obj`, samples colour off its texture
  or vertex colours, greedy-merges the voxels into as few boxes as possible, and writes a
  `.ltmodel` file.
- **`mod/`** — a small 1.7.10 Forge mod that reads `.ltmodel` files and adds `/ltimport`
  to place them in the world or hand you blueprint items.

`examples/tree.ltmodel` is a finished file, so the mod half can be tried without installing the
converter at all: drop it in `config/obj2littletiles/` and `/ltimport place tree`.

There is a second, newer path that does not voxelise at all: `obj2lt mesh` cuts the model into a
`.ltmesh` of raw triangles and `/meshimport place` draws them, which costs 10–42× less geometry
than the boxes do. It needs a locally built LittleTiles jar (`-PltJar=`), so it is not what a
fresh clone gets — see [docs/MESH_RENDER.md](docs/MESH_RENDER.md).

Further reading: [docs/FORMAT.md](docs/FORMAT.md) for the `.ltmodel` format,
[docs/SLOPES.md](docs/SLOPES.md) for the slope fitter, and
[docs/LARGE_MODELS.md](docs/LARGE_MODELS.md) for whole scenes, cutting one model into pieces,
and the memory a large build needs.

## Why this exists

The only other OBJ importer for LittleTiles is
[LT-3D-Importer-Exporter](https://github.com/Timardo/LT-3D-Importer-Exporter), which is
**Minecraft 1.12.2 only** and targets the modern LittleTiles line. GTNH runs 1.7.10 with a
fork of the *old*, pre-1.10 LittleTiles — different classes, different NBT, no shared code.
[Minecraft-Littletiles-Reader](https://github.com/Gaksy/Minecraft-Littletiles-Reader) goes
the other direction (LittleTiles → OBJ).

## Prerequisites

Python 3.10+ for the converter; nothing else. The mod resolves **LittleTiles 1.6.39** from the
GTNH Maven, so `./gradlew build` works on a fresh clone.

One version note worth knowing if you ever pin an older one: LittleTiles **1.6.31 and earlier**
never call `Tessellator.setColorOpaque_I` in the cutout path, so every sloped tile draws pure
white while ordinary tiles beside it are tinted correctly. Nothing in the data shows it — the
colour is right in the `.ltmodel` *and* right in the placed tile's NBT — so it can only be seen
in game. 1.6.32+ is fine, and models without `--slopes` are unaffected either way.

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
| `--blocks` | Emit ordinary blocks wherever a voxel fills its whole block cell, tiles only for the rest. See below. |
| `--palette NAME` | Block palette for `--blocks`: a name under `converter/palettes/` or a path (default `vanilla_1710`). |
| `--block-fill F` | How full a cell must be before it becomes a block (default 1.0, completely full). |
| `--max-tiles N` | Fail rather than emit more than N tiles. |
| `--preview out.png` | Orthographic front/side/top render, so you can check before going in-game. |

`obj2lt inspect model.ltmodel` re-reads a finished file and reports its size, tile count
and colour count.

### Blocks instead of tiles

A voxel that fills a whole block cell gains nothing from being a tile — it just adds a
tile entity. `--blocks` emits those as ordinary blocks matched to a palette, and keeps
tiles for the cells that actually need sub-block detail:

```sh
obj2lt convert city.obj --height 203 --pitch 16 --blocks     # every voxel is a block
obj2lt convert tree.obj --height 12 --pitch 8 --solid --blocks   # blocks inside, tiles on the surface
```

At `--pitch 16` one voxel *is* one block, so the whole model comes out as plain blocks and
LittleTiles is not involved at all. Below that, only full cells qualify — and only if they
are a single colour, because flattening two colours into one block is a visible lie at
exactly the scale a viewer stands closest to. `--solid` is what makes the hybrid pay: it
fills the interior, so the inside becomes blocks and only the skin stays tiles.

The palette is data, not code. `converter/palettes/vanilla_1710.json` is generated by
`palettes/make_vanilla_palette.py` from a real 1.7.10 `client.jar`, averaging each block's
own side texture rather than guessing:

```sh
python3 palettes/make_vanilla_palette.py path/to/client.jar -o palettes/vanilla_1710.json
```

Only full opaque cubes are in it, and biome-tinted blocks (grass, leaves) are deliberately
left out — their textures are greyscale and tinted at runtime, so a sampled colour would
be wrong.

### Palettes for a modpack

A pack's palette can only be read from the running game. Numeric block ids are handed out
at world creation and recorded in that world's `level.dat`, and a modded block's texture
cannot be found from its jar — the block→icon mapping lives in code. So the mod carries a
dumper:

```
/blockpalette gtnh_284
```

It walks the block registry, keeps full opaque cubes with no tile entity, and averages
each block's own side texture. The texture comes from the **stitched atlas read back off
the GPU**, not from the sprite: `TextureMap` frees a sprite's pixel data once uploaded and
keeps it only for animated ones, so asking the sprite directly returns nothing for all but
a handful of blocks. Blocks whose colour depends on the world (`colorMultiplier !=
getRenderColor`) are skipped for the same reason vanilla's grass is.

Output lands in `config/obj2littletiles/`. GTNH 2.8.4 gives 4,167 entries from 960 blocks.

That raw dump is too permissive to build with — the matcher will reach for an ore or a
machine casing whenever it is the closest colour. `palettes/filter_palette.py` cuts it down
to an **allowlist** of decorative mods:

```sh
python3 palettes/filter_palette.py palettes/gtnh_284.json -o palettes/gtnh_284_build.json
```

Matching is on the **registry name, never the texture name**. Texture names produce
convincing false positives: `chisel:sand_snakestone` is not a falling block,
`chisel:technical/pipesLarge` is not a pipe, and `chisel:iron/terrain-iron-crate-light` is
a lighter shade rather than a light source — filtering on `light` alone would have thrown
away 270 usable blocks. Falling blocks are excluded outright, since anything that obeys
gravity collapses the first time the build is disturbed.

**Blueprints cannot carry blocks.** `/ltimport give` and `chest` produce LittleTiles recipe
items, which hold tiles only; the mod warns and skips them. Use `/ltimport place`, or write
the world directly.

### Writing straight into a world

Placing a million blocks through a command means a million world edits driven from chat.
`obj2lt world` skips the game entirely and writes the region files itself:

```sh
obj2lt world city.ltmodel -o ~/saves/wuling --at 0 4 0 --base void
```

That is a complete save directory — `level.dat` plus `region/r.X.Z.mca` — which you can
drop straight into `saves/` and open. `--base void` leaves everything around the model
empty; `--base flat` lays the classic superflat layers under it and sets a matching
generator so chunks you walk into later line up.

`--manifest scene.csv` takes `model,x,y,z` rows instead (the same format `/ltimport batch`
reads), so a scene cut into pieces goes in at its real offsets in one pass.

Two limits worth knowing:

- **Blocks only.** Tiles need LittleTiles' own tile-entity NBT, and nothing here writes a
  LittleTiles NBT layout from Python on purpose (see `docs/FORMAT.md`) — so a hybrid model
  gets its blocks written and the tile count reported. A model that is *all* tiles writes
  an **empty save** here. That is not a dead end: a tiled build still goes in headlessly,
  through the dedicated server — see [Writing tiles into a
  world](#writing-tiles-into-a-world-also-headless) directly below.
- **Numeric block ids.** Chunks store ids, not registry names, so the palette must carry
  an `id` per entry. The shipped vanilla palette does, and `/blockpalette` records them
  for a modded pack.

For a modded pack, add `--fml-from`:

```sh
obj2lt world city.ltmodel -o ~/saves/wuling --base flat \
  --fml-from "~/instances/GTNH/.minecraft/saves/New World"
```

A pack hands out block ids when a world is created and records the mapping in that world's
`level.dat` under `FML`. A world written from scratch has no mapping, so the game assigns
its own on load — which happens to agree as long as the mod set is unchanged, but only by
coincidence. `--fml-from` copies the real registry across and makes it a fact. Cross-check
the palette against it first; for GTNH 2.8.4 all 2,233 filtered entries matched the world's
registry exactly.

### Writing tiles into a world, also headless

**This is the normal way to place a tiled build.** No client, no logging in, no typing in
chat — you ask for a world and then load into it.

`obj2lt world` cannot write tiles (above). The mod can, and the mod does not need a game
session: `/ltimport batch` accepts `at=x,y,z` instead of a player position, so a dedicated
server started from Gradle will do the whole placement from its console and exit.

```sh
cd mod
cp *.ltmodel run/server/config/obj2littletiles/
cp scene.csv  run/server/config/obj2littletiles/
./headless-import.sh scene.csv                 # everything, at 0,4,0
```

The world lands in `mod/run/server/world`; copy it into `mod/run/client/saves/` to walk it.
`headless-import.sh` is a thin wrapper over the underlying trick, which is just piping
console commands into `runServer`:

```sh
(echo y; sleep 60; printf 'ltimport batch scene.csv go at=0,4,0\nsave-all\nstop\n') \
  | ./gradlew runServer --console=plain
```

**Large builds have to be split.** A placed tile costs roughly 2.8 KB resident while its
chunk is loaded, and `/ltimport batch` never unloads as it goes, so a few million tiles
reach `GC overhead limit exceeded` however big the heap is. Pass group prefixes and each
one runs in its own server session, saving and exiting before the next so the memory comes
back:

```sh
./headless-import.sh scene.csv 0,4,0 piece_0_ piece_1_ piece_2_
```

**Set the spawn, and expect creative.** A server-generated world is survival by default and
its spawn is wherever the flat generator put it — for a district placed at `0,4,0` that is
routinely *outside* the build and at bedrock, which looks exactly like "the tiles were
never placed". The script issues `defaultgamemode creative` every session, and takes the
spawn from `SPAWN`:

```sh
SPAWN=345,82,632 ./headless-import.sh scene.csv 0,4,0 piece_0_ piece_1_
```

Pick a point *on top of the model*, not the centre of its bounding box, or you spawn
inside a building. Model coordinates are `source - min_corner + at`, and the converter
prints `source min corner` on every run, so a rooftop in source units converts directly.
`server.properties` also carries `gamemode=1` so a fresh world starts creative.

Raise the heap first — `obj2lt.serverHeap = 24G` in `gradle.properties` — and size the
groups so each stays under roughly `heap / 2.8 KB` tiles. A 29.5 M-tile district at 24 G
wants six or so groups.

### 2. Place

Drop the `.ltmodel` into `<instance>/config/obj2littletiles/`, then in game:

```
/ltimport list                      list available models
/ltimport place <name>              place at the block you're looking at
/ltimport place <name> <x> <y> <z>  place at explicit coordinates
/ltimport place <name> [x y z] rx=90 ry=180 rz=0    rotate in quarter turns
/ltimport give <name> [pieceBlocks] blueprint items into your inventory
/ltimport chest <name> [pieceBlocks] blueprint items into the container you're looking at
/ltimport shapes <name> [rx= ry= rz=]  list a model's slopes without touching the world
/ltimport verify <name> <x> <y> <z>  read the placed tiles back and diff against the file
/ltimport verify <name> <x> <y> <z> strict   also measure each slope's real mesh
/ltimport verifyblueprint <name> [pieceBlocks]   check the blueprint items without placing them
```

The model's **minimum corner** lands on the origin block, extending +X/+Y/+Z from there.

For `place` without explicit coordinates, the origin is the block **directly above** the
one you are aiming at, so the model always lands upright and in the same spot regardless
of which face you happened to click. Aiming at something replaceable (tall grass, a snow
layer) uses that block directly, so the model still sits on the ground. Pass explicit
`x y z` when you want the corner at an exact spot.

## Slopes

Not every tile has to be a box. LittleTiles can attach a **cutout** to one — a wedge or a
corner carved out of the tile's bounds — and the shape's own extent is independent of the
tile, so a single logical ramp spans as many blocks as it likes and keeps its real pitch
instead of staircasing. A 3:1 roof is one shape 48 units long, not sixteen steps.

`--slopes` fits them:

```sh
obj2lt convert roof.obj --height 61 --pitch 8 --slopes
#   slopes: 540 sloped tiles across 12 ramps, pitches 32:112, 32:376, 48:160 ...
```

It finds surfaces that slope along a single axis, groups them by axis, fall direction and
approximate pitch, takes connected regions, and fits a plane to each through **sub-voxel**
surface positions rather than voxel centres — which is where the accuracy comes from. A ramp
whose p95 deviation from the real surface exceeds `--slope-tolerance` falls back to boxes,
and so does anything smaller than `--slope-min-voxels`.

The pitch is an exact fraction, not a rounding. It comes from the simplest ratio the run can
carry, scaled up to cover the region, so two faces of one roof agree instead of coming out as
15/23 and 16/24 and meeting at the ridge with a visible kink.

| flag | default | |
| --- | --- | --- |
| `--slopes` | off | enable the pass |
| `--slope-tolerance` | 0.75 | largest p95 deviation, in voxels, before falling back to boxes |
| `--slope-min-run` | 3 | shortest ramp worth fitting, in voxels of run |
| `--slope-min-voxels` | 24 | smallest region worth fitting |
| `--slope-coherence` | 0.6 | reject voxels where more than one surface crosses |

### What it costs

A sloped tile describes its surface to 1/16 of a block, so **one tile per block** is enough
however fine the voxel grid under it was. That makes the sloped tile count independent of
`--pitch`, while the staircase it replaces doubles every time the voxel halves. Measured on a
16 x 12 gable at a 2:3 pitch — the roof band only:

| `--pitch` | boxes | slopes | |
| --- | --- | --- | --- |
| 16 | 216 | 210 | 1.03x — neutral |
| 8 | 402 | 320 | 1.26x |
| 4 | 703 | 320 | 2.20x |
| 2 | 1280 | 320 | 4.00x |

So **at `--pitch 16` slopes buy fidelity, not tile count**. The argument for them there is
against the alternative that gets the same look: a smooth roof out of boxes needs `--pitch 4`
and 16x the surface voxels. The sweet spot is `--pitch 8` with `--slopes`.

There is a real cost on the other side. Slopes are fitted *before* the block layer is split
off, so a roof block that would have been a free vanilla block becomes a tile entity. That is
deliberate — at one voxel per block every cell of a staircased roof is full, so letting
`--blocks` go first would leave nothing to fit — but it is why the pass is off by default.

### Probing it by hand

```sh
obj2lt debug-slope -o slope3.ltmodel                       # a 3:1 ramp across three blocks
obj2lt debug-slope -o wedge.ltmodel --size 16,16,16 --orientation 5
```

```
/ltimport shapes slope3                       # resolve every shape and rotation, place nothing
/ltimport place slope3 0 70 0
/ltimport verify slope3 0 70 0 strict         # measure what LittleTiles actually built
```

`strict` is the one that matters. A plain `verify` compares the placed tiles against an
expectation built from the same code that placed them, so a misunderstanding of the cutout
passes it cleanly; `strict` runs the mod's own CSG per tile and reports the real bounds and
volume. On the default probe that reads 0.8333 / 0.5 / 0.1667 over the three blocks, summing
to exactly half of three blocks — one continuous plane, and each block's top edge is the next
one's starting height. Three identical 0.5s would mean the extent was being clamped to a block.

### Seeing the real geometry

```
/ltimport dumpmesh <name> <x> <y> <z> [slopesonly]
```

Writes the placed tiles out as an OBJ, built from LittleTiles' own `Mesh3d`, into
`config/obj2littletiles/`. Render it with anything.

This exists because **neither `verify` nor `--preview` can show you a slope.** `verify`
checks our expectation against a tile built from that expectation. And `--preview` rasterises
at one pixel per 1/16 block, which is the resolution of the box grid but *not* of a cutout —
a cutout is a real plane, so the preview draws it with 1/16-block stair pixels and a perfectly
seamless roof looks exactly like the staircase it replaced. `dumpmesh` is the only output in
this repo that shows the actual surface.

One artefact to expect from it: each tile is written as its own closed solid, so where two
tiles meet you get two coincident faces back to back, and a renderer will z-fight them into a
thin dark line across an otherwise flat roof. In game LittleTiles culls those faces. Before
chasing such a line, check whether the tiles actually touch — group the boxes by column and
compare each one's maximum against the next one's minimum. A real gap is a different shape of
problem and shows up in the converter's own `cells clipped` / `cells fell back` counts.

The format is `docs/FORMAT.md`; the geometry LittleTiles builds from it is documented there
too, because none of it is written down anywhere upstream. **`docs/SLOPES.md` is the handoff
for changing the fitter** — what is measured, what is still open, and which mistakes cost the
most time.

### Testing it in game

Boot the server **once** and drive it, rather than paying Gradle and Forge per test:

```sh
cd mod
./tools/ltdev.sh start                         # ~17 s, leave it up
./tools/ltdev.sh place ../out.ltmodel 0 5 0    # 0.2 s
./tools/ltdev.sh verify <name> 0 5 0
./tools/ltdev.sh save   myworld                # creative save with the spawn on the model
```

Only a change to the mod's Java needs a restart; `/ltimport` reads the `.ltmodel` at command
time. Boot is 9 seconds and placing 52,000 tiles is under one — an iteration that took five
minutes was a hardcoded `sleep` and nothing else.

### What it does not do yet

Only plain `SLOPE` — a surface falling along one axis. `converter/obj2lt/shapes.py` carries
the half-space form of all six shapes, validated against the mod's own template meshes, but
the fitter does not yet emit the corner variants, so a hip, a valley or a pyramidal roof
facet still falls back to boxes. `SLOPE_CONCAVE` and `PILLAR` are out of scope entirely.

Off-axis walls are also untouched: a wall running diagonally in plan staircases in plan, and
an axis-aligned cutout does nothing for it. Bake the angle in with the converter's
`--rotate` instead — `examples/build_city_block.py` measures 19% fewer tiles from doing that
on a Wuling cluster, and it makes roof planes axis-aligned so the fitter works better too.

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

A rotated sloped tile turns its **cutout** as well as its box. That is worth stating because
forgetting it is silent: the wedge keeps pointing the way it was authored while the model
turns around it, which still looks like a building from most angles. `verify … ry=90` is the
check; a mismatch reports as `wrong shape` with both signatures printed, rather than as a
missing tile plus an unexpected one.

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
