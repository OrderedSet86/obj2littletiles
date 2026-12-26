# obj2littletiles

Import `.obj` 3D models into Minecraft 1.7.10 (GTNH) as [LittleTiles](https://github.com/GTNewHorizons/LittleTiles)
structures.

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
  to place them in the world, hand you blueprint items, or write a Schematica schematic.

`examples/tree.ltmodel` is a finished file, so the mod half can be tried without installing the
converter at all: drop it in `config/obj2littletiles/` and `/ltimport place tree`.

Further reading: [docs/FORMAT.md](docs/FORMAT.md) for the `.ltmodel` format,
[docs/SLOPES.md](docs/SLOPES.md) for the slope fitter, and
[docs/LARGE_MODELS.md](docs/LARGE_MODELS.md) for whole scenes, cutting one model into pieces,
and the memory a large build needs.

## Requirements

- Python 3.10 or later for the converter.
- GTNH 2.9.1 or 2.9.2. The mod needs LittleTiles 1.6.67 or later.

The build downloads LittleTiles 1.6.67 from the GTNH Maven:

```sh
cd mod
./gradlew build            # jar lands in build/libs/
./gradlew runClient        # dev client with LittleTiles on the classpath
```

Put the jar in `mods/` on the server, or on the client for singleplayer. Players who join the server don't need the
jar. A player needs operator permission to run `/ltimport`.

## Conversion

```sh
cd converter
uv venv && uv pip install -e ".[dev]"
.venv/bin/obj2lt convert ../examples/tree.obj --height 5 --preview tree.png
```

`examples/tree.obj` is a low-poly tree in two flat colours, so a mirrored axis or a colour bleed is easy to spot.
`examples/make_examples.py` writes the tree again.

| Flag | Effect |
| --- | --- |
| `--height N` | Target height in blocks (required). |
| `--up z` | Source model is Z-up, as Blender exports by default. |
| `--solid` | Fill the interior. Default is a hollow shell. |
| `--pitch N` | Voxel size in 1/16 block units (1 = full resolution, 2 = 1/8 block). |
| `--quantize N` | Colour levels per channel (default 32). Lower merges more. |
| `--colors N` | Reduce to an N-entry median-cut palette in place of `--quantize`. |
| `--merge-tolerance N` | Flatten connected regions that vary by less than N (RGB distance) into one colour. Default 12, and 0 turns it off. |
| `--dither` | 3D Floyd–Steinberg dithering. See [Dithering](#dithering). |
| `--color R,G,B` | Flat colour for a model without colour variation. |
| `--rotate X,Y,Z` | Extra degrees after `--up`, such as `90,0,0` to stand up a face-down export. |
| `--blocks` | Ordinary blocks for full, single-colour block cells, and tiles for the rest. See [Plain blocks](#plain-blocks). |
| `--palette NAME` | Block palette for `--blocks`: a name under `converter/palettes/` or a path (default `vanilla_1710`). |
| `--block-fill F` | Share of a block cell that voxels must fill for a block (default 1.0). |
| `--max-tiles N` | Fail when the tile count is over N. |
| `--preview out.png` | Front, side, and top render, to check the model before you go in game. |

`obj2lt inspect model.ltmodel` prints the size, tile count, and colour count of a `.ltmodel` file.

### Plain blocks

`--blocks` writes each full, single-colour block cell as an ordinary block from a palette, and tiles for the rest. An
ordinary block doesn't have a tile entity.

```sh
obj2lt convert city.obj --height 203 --pitch 16 --blocks         # every voxel is a block
obj2lt convert tree.obj --height 12 --pitch 8 --solid --blocks   # blocks inside, tiles on the surface
```

When `--pitch` is 16, one voxel is one block, so the whole model is plain blocks. `--block-fill` sets how full a cell
must be. `--solid` fills the interior, so the interior becomes blocks and the surface stays tiles. The default palette
has the full opaque cubes of 1.7.10, and [docs/FORMAT.md](docs/FORMAT.md#blocks-and-palette) has the source of the palette.

A blueprint item has tiles only, so `give` and `chest` skip the blocks of a model and print a warning. Use `place`, or
write the world with `obj2lt world`.

## Placement in game

Copy the `.ltmodel` into `<instance>/config/obj2littletiles/`, then run `/ltimport` in game:

```
/ltimport list                      list available models
/ltimport place <name>              place at the block you're looking at
/ltimport place <name> <x> <y> <z>  place at explicit coordinates
/ltimport place <name> [x y z] rx=90 ry=180 rz=0    rotate in quarter turns
/ltimport give <name> [pieceBlocks] blueprint items into your inventory
/ltimport chest <name> [pieceBlocks] blueprint items into the container you're looking at
/ltimport schematic <name> [rx= ry= rz=]  write schematics/<name>.schematic for Schematica
/ltimport shapes <name> [rx= ry= rz=]  list a model's slopes without touching the world
/ltimport verify <name> <x> <y> <z>  read the placed tiles back and diff against the file
/ltimport verify <name> <x> <y> <z> strict   also measure each slope's real mesh
/ltimport verifyblueprint <name> [pieceBlocks]   check the blueprint items without placing them
```

The minimum corner of the model lands on the origin block, and the model extends in +X, +Y, and +Z. When the
command doesn't have coordinates, `place` uses the block above the block you aim at, so the model stands upright on whichever face you
click. When you aim at a replaceable block, such as tall grass or a snow layer, `place` uses that block, so the model
sits on the ground.

## Schematica export

`/ltimport schematic <name>` writes a model to `schematics/<name>.schematic` in the game directory, the default folder
of Schematica. The file has the tiles, the slopes, and the plain blocks of the model. The command doesn't change the
world, and doesn't need Schematica.

- On a dedicated server, the file goes to the `schematics` folder of the server. Copy the file to the client to load it.
- The command doesn't overwrite a file. Move or delete the old schematic first.
- The command skips each plain block that isn't registered in the pack, and prints a warning with the number of skipped
  blocks.
- A schematic holds up to 256 blocks of height, the world height. The width and the length can be up to 32,767 blocks,
  and the whole box up to about 2.1 billion blocks. The export takes about 2.6 KB of memory for each tile, and 2 bytes
  for each block of the box, air too.
- The block ids in the file are numbers for this file only, and Schematica finds each block by name. A program that
  doesn't read the `SchematicaMapping` tag shows wrong blocks.

## Rotation

By default `place` turns the north (−Z) side of the model toward you.

`rx=`, `ry=`, and `rz=` take multiples of 90 degrees. An explicit `ry=` replaces the automatic facing, so `ry=0` keeps
the orientation of the `.ltmodel`. `rx=` and `rz=` add to the automatic facing, and `rx=90` stands up a face-down
export. Sloped tiles turn with their boxes.

Boxes sit on a fixed 1/16 grid, so `place` turns in quarter turns only. For another angle, pass `--rotate` to the
converter. The converter rotates the mesh before voxelizing.

`verify` takes the same `rx=`, `ry=`, and `rz=`. `place` doesn't save the facing of the player, so `verify` doesn't
apply the automatic facing. `schematic` doesn't apply the automatic facing either, so the file doesn't depend on where
the player looks.

## Limits

### Tile count

LittleTiles renders all six faces of each tile, so tiles cost framerate. `obj2lt convert` prints the tile count of the
fullest block, and warns above 400.

Colour detail costs more tiles than shape. The jade dragon at 10 blocks tall is 2,240 tiles in one colour and 7,777
tiles in 24 colours. When a surface has a texture, most voxels differ a little from their neighbours, so few voxels merge.
`--merge-tolerance` costs colour detail only, and `--pitch` costs shape too, so raise `--merge-tolerance` first.
[docs/LARGE_MODELS.md](docs/LARGE_MODELS.md) has the tile count of each option on the dragon at 90 and 10 blocks.

### Chunk save limit

Vanilla 1.7.10 stores the sector count of a chunk in one byte, and drops a chunk over about 1020 KiB of compressed NBT
on save without an error. The model looks right until a reload, and then comes back cut off at chunk boundaries.

A tile costs about 16.6 compressed bytes in LittleTiles 1.6.67, so the limit is near 63,000 tiles in one chunk. A tall
model puts many tiles in one chunk column.

In GTNH, a chunk can be over the limit, because the `SPIGOT_EXTENDED_CHUNKS` mixin of Hodgepodge is on by default.
When a pack doesn't have Hodgepodge, keep the fullest chunk under about 44,000 tiles. `obj2lt convert` prints the tile count of the
fullest chunk, and warns above that count.

### Blueprint items

`give` and `chest` make blueprint items that you can trade and place by hand. The mod cuts a model into pieces of 4
blocks a side by default, and halves a piece until each piece is under two limits:

- The NBT of a blueprint goes to the server in one packet when a player places the blueprint, and the packet is capped
  at 32 KiB.
- A player can't place a blueprint with more tiles than the `maxRecipeTiles` setting of LittleTiles. The default is
  1,024.

Sneak while you place a piece. [docs/LARGE_MODELS.md](docs/LARGE_MODELS.md#blueprint-limits) has the details. `place`
writes tiles on the server without an item, so `place` doesn't have these limits.

### Size

Size is fixed at conversion. To resize, convert again with another `--height`, and overwrite the `.ltmodel`:

```sh
.venv/bin/obj2lt convert model.obj --height 12 -o <instance>/config/obj2littletiles/model.ltmodel
```

Then run `/ltimport place model` again.

## Worlds written outside the game

`obj2lt world` writes a save directory without the game. The directory has `level.dat` and `region/r.X.Z.mca`:

```sh
obj2lt world city.ltmodel -o ~/saves/wuling --at 0 4 0 --base void
```

Copy the directory into `saves/`. `--base void` leaves the world around the model empty. `--base flat` lays
superflat layers under the model and sets a superflat generator, so chunks that the game generates later match.

`--manifest scene.csv` takes the `model,x,y,z` rows that `/ltimport batch` reads, so a scene cut into pieces goes in at
the real offsets of the pieces in one run.

`obj2lt world` has two limits:

- `obj2lt world` writes blocks only. The converter doesn't write the tile-entity NBT of LittleTiles (see
  [docs/FORMAT.md](docs/FORMAT.md)), so `obj2lt world` skips the tiles of a model and prints their count. The save of a
  model of tiles only is empty. To place tiles without a client, use a
  [headless server](docs/LARGE_MODELS.md#headless-import).
- A chunk stores a numeric id for each block, so `obj2lt world` skips a block whose palette entry doesn't have an `id`.
  Each entry of `vanilla_1710.json` has an `id`.

For a modded pack, add `--fml-from`:

```sh
obj2lt world city.ltmodel -o ~/saves/wuling --base flat \
  --fml-from "~/instances/GTNH/.minecraft/saves/New World"
```

Forge assigns block ids when it creates a world, and saves the mapping under `FML` in `level.dat`. A world that
`obj2lt world` writes from scratch doesn't have a mapping, so Forge assigns ids on the first load, and those ids can
differ from the ids of the palette. `--fml-from` copies the mapping of a real world.

## Slopes

LittleTiles can cut a wedge or a corner out of a tile. The cut can span several blocks, so one ramp can follow the
real pitch of a roof. When `--slopes` is off, the converter writes a roof as steps of boxes.

`--slopes` fits ramps to sloped surfaces:

```sh
obj2lt convert roof.obj --height 61 --pitch 8 --slopes
#   slopes: 540 sloped tiles across 12 ramps, pitches 32:112, 32:376, 48:160 ...
```

A ramp falls back to boxes when its p95 deviation from the surface is over `--slope-tolerance`, and a region smaller
than `--slope-min-voxels` stays boxes too.

| Flag | Default | |
| --- | --- | --- |
| `--slopes` | off | fit ramps |
| `--slope-tolerance` | 0.75 | largest p95 deviation in voxels before a ramp falls back to boxes |
| `--slope-min-run` | 3 | shortest ramp to fit (voxels of run) |
| `--slope-min-voxels` | 24 | smallest region to fit |
| `--slope-coherence` | 0.6 | skip a voxel where more than one surface crosses |

The converter fits slopes before it splits off plain blocks, so with `--blocks` a full roof cell becomes a tile entity
in place of a vanilla block. `--slopes` is off by default, because the pass changes the geometry and adds tile entities.
When `--pitch` is 16, `--slopes` changes the shape of the roof and not the tile count.

The converter writes `SLOPE` for a surface that falls along one axis, and the corner shapes of
`converter/obj2lt/shapes.py` where two ramps cross, such as a hip or a valley. A cell without a fit stays boxes. The
converter doesn't write `SLOPE_CONCAVE` or `PILLAR`, so a wall that runs diagonally in plan stays a staircase. Turn
the model with `--rotate` to line the wall up with an axis.

[docs/SLOPES.md](docs/SLOPES.md) covers the fitter, `/ltimport dumpmesh`, `verify … strict`, and the dev server
script `mod/tools/ltdev.sh`.

## Dithering

`--dither` spreads the quantization error of each voxel over the later neighbours of the voxel in scan order (Floyd–Steinberg
dithering in 3D). LittleTiles takes any 24-bit colour for a tile, so `--quantize` and `--colors` exist to cut tiles, and
dithering adds tiles back. Pass `--dither` when bands of colour appear on a model with a small `--colors` value.

## Tests

`cd mod && ./gradlew test` runs the mod tests, and `cd converter && .venv/bin/python -m pytest` runs the
converter tests. [docs/SLOPES.md](docs/SLOPES.md#tests) has more about the tests.
