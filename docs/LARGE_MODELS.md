# Large models

## Whole scenes

For a scene exported as many `.obj` pieces, `obj2lt convert-all` converts each piece at one world scale and writes a
manifest for `/ltimport batch`.

```sh
.venv/bin/obj2lt convert-all pieces/ --scale 0.5 -o <instance>/config/obj2littletiles/
```

`--scale` is blocks per source unit. `convert-all` requires `--scale`, and `convert` takes `--scale` in place of
`--height`. When you pass `--scale`, the relative sizes of the pieces match the source meshes. `--height` sets each
piece to the same height, so a 1-metre prop and a 30-metre building would come out at one height.

`convert-all` voxelizes each piece on one lattice. The lattice starts at the lowest corner of all pieces. `convert-all`
writes `manifest.csv` with the minimum corner of each piece in blocks. When the source meshes are in world space, the
manifest has the final positions. When each mesh sits at the origin of the mesh file and a separate table has the
instance transforms, add the positions of the table to the manifest coordinates.

```
# model,x,y,z[,rx,ry,rz]
statue_base,120,64,-340
statue_body,120,68,-340,0,90,0
```

### One model cut into pieces

For one model too large to voxelize in one pass, such as a city district, cut the model into pieces and convert each
piece with `--scene-origin` and `--scene-clip`. When the command doesn't have `--scene-origin`, `convert` anchors the
voxel lattice at the corner of each piece, and neighbouring pieces sit a fraction of a block out of step.

```sh
.venv/bin/obj2lt convert piece_0_0.obj --scale 1.0 --pitch 2 \
    --scene-origin=994.2,221.4,-828.0 \
    --scene-clip=0,-1e6,0,127,1e6,163
```

`--scene-origin` sets one lattice anchor in source units for the whole district, and requires `--scale`. Each piece then
has the same grid and the same blocks per unit. `convert` prints the whole-block offset to place the piece at:

```
scene offset: place at (126, 27, 0) blocks relative to the scene origin
```

`--scene-clip` is the half-open box of the piece in blocks from the scene origin. `convert` drops each voxel outside the
box. Cut the pieces with an overlap, and clip each piece with `--scene-clip`. When the cutting tool doesn't split
triangles, each triangle across a cut lands in one piece. `convert` then voxelizes the whole triangle in that piece, and
the voxels reach into the space of the neighbouring piece. When the overlap is wider than the largest triangle across a
cut, each cell lands in one piece after the clip.

To check a cut, expand each piece to voxels, add the offset of the piece, and compare the result with the model
converted whole. Count the duplicate cells too, because a comparison of occupancy is equal even when pieces overlap.

### Placement in game

```
/ltimport batch scene                     dry run — totals, distinct models, missing files
/ltimport batch scene only=statue         restrict to names with that prefix
/ltimport batch scene go limit=20         place the first 20
/ltimport batch scene go at=500,70,500    shift the whole scene by that offset
/ltimport batch scene go origin=here      ...or to the block you are looking at
/ltimport batch scene go                  place everything at its manifest coordinates
```

The coordinates of a manifest line are the block that the minimum corner of the model lands on. These coordinates are
absolute. `at=` and `origin=here` shift the whole scene, for an extractor whose coordinates are in the world space of
the source game.

`Manifest.read()` snaps each rotation to the nearest quarter turn, and `/ltimport batch` prints a warning with the
number of snapped rotations and the largest snap in degrees. Boxes are axis-aligned on the 1/16 grid, so the mod can't
place a model at an off-axis angle without a new voxelization. For an off-axis angle, pass the angle to `--rotate` at
conversion, and write the piece as a separate model.

`/ltimport batch` is a dry run unless the command has `go`. The dry run prints the number of placements, the number of
distinct model files, each missing model file, and the total tile count. `/ltimport batch` prints a warning with the
line number for each malformed manifest line. The warning appears in a dry run and with `go`.

`/ltimport batch` doesn't turn the models to face the player. The orientation of each model comes from the manifest.

### City block example

`examples/build_city_block.py` builds a scene from Endfield HLOD0 cluster exports. Each exported cluster is centred on
the origin of the cluster file, and the export doesn't have the world transform of the cluster. The file name has a grid
cell, `S_HLOD0_<gx>_<gy>_Cluster_<hash>`, and an HLOD0 cell is 62.5 m wide. `build_city_block.py` converts the largest
cluster of each cell, and writes `manifest.csv` with each cluster centred in the cell of the cluster. The layout is then
right to one cell, and clusters don't overlap.

```sh
converter/.venv/bin/python examples/build_city_block.py \
    --cells 22,28 24,30 --scale 1.0 --pitch 8 \
    -o <instance>/config/obj2littletiles/
```

`--scale 1.0` is one block per metre, and `--pitch 8` is half-block detail. A city block of 70 × 46 × 84 m at full 1/16
resolution would be a voxel grid of about a billion cells.

## `--solid` and framerate

`--solid` adds tiles and lowers the framerate. LittleTiles 1.6.67 renders each face between adjacent opaque tiles.
`LittleTilesFaceCuller.ignoreForCulling()` skips each opaque tile:

```java
return cube.block == null || cube.meta == -1 || cube.block.isOpaqueCube();
```

`LittleTilesBlockRenderHelper` then calls `renderBlockAllFaces()`, which renders each face of each tile. The face culler
covers only non-opaque tiles that match a neighbour in block, meta, and colour, such as glass. `--solid` fills the
interior with tiles, and `renderBlockAllFaces()` renders the six faces of each tile, even inside the shell.
`BlockTile.canRenderInPass()` returns true for pass 0 and pass 1, so a chunk rebuild renders each tile twice. Render
cost grows with the tile count.

Measured on the 90-block jade dragon, `--colors 24`:

| | tiles | worst block | worst chunk |
|---|---:|---:|---:|
| hollow | 291,599 | 446 | 1776 KiB |
| `--solid` | 374,394 | 525 | 2331 KiB |

`--solid` adds 82,795 tiles (+28%), and the added tiles have about 500,000 faces inside the shell. Use `--solid` for a
model whose shell a later edit would cut open.

These options lower the tile count. The table has measurements on the same model at the same height:

| | tiles | worst block |
|---|---:|---:|
| `--merge-tolerance 12` (default) | 291,599 | 446 |
| `--merge-tolerance 36` | 205,055 | 281 |
| `--merge-tolerance 48` | 187,087 | 263 |
| `--pitch 2` | 104,859 | 165 |

A higher `--merge-tolerance` adds colour banding, and a `--pitch 2` voxel is 1/8 block.

The same dragon at `--height 10 --colors 24` has these counts:

| | tiles | worst block |
|---|---:|---:|
| `--merge-tolerance 0` | 8,742 | 764 |
| `--merge-tolerance 12` (default) | 7,777 | 669 |
| `--merge-tolerance 20` | 6,756 | 581 |
| `--merge-tolerance 30` | 5,803 | 491 |
| `--merge-tolerance 45` | 4,865 | 414 |
| `--solid` | 8,135 | 746 |
| `--colors 1` in place of `--colors 24` | 2,240 | 205 |
| `--colors 1 --solid` | 1,744 | 135 |

The 10-block dragon in one colour has 29% of the tiles of the dragon in 24 colours. `--solid` adds 358 tiles (+5%) to
the 10-block dragon in 24 colours, and removes 496 tiles (-22%) from the dragon in one colour.

## Chunk size

`obj2lt convert` estimates the compressed size of the fullest chunk from the tile count. The estimate takes 16.62 bytes
for each tile. That cost was measured on GTNH 2.9.1 with the 90-block dragon at `--colors 24`. The minimum corner of the dragon was
at block 200 5 200:

| chunk | tiles | compressed NBT |
|---|---:|---:|
| 13, 13 | 215,441 | 3,580,668 bytes |
| 13, 12 | 32,087 | 527,453 bytes |
| 14, 13 | 19,784 | 329,844 bytes |

The first chunk is over the vanilla limit of 1,044,480 bytes. Hodgepodge saved the chunk, and after a restart of the
server `/ltimport verify` matched each of the 291,599 tiles.

## Blueprint limits

`/ltimport give` and `/ltimport chest` split a model into blueprint pieces. `TileBuilder.splitIntoBlueprintPieces()` starts from
a grid of cubes of the piece size. The piece size is 4 blocks by default. `splitIntoBlueprintPieces()`
halves a piece at a block boundary on the longest axis of the piece until each piece is under both of these limits:

- `TileBuilder.MAX_PIECE_BYTES` of gzipped stack NBT. A player who places a blueprint sends the whole stack NBT to the
  server in one `C17PacketCustomPayload`, and the constructor of `C17PacketCustomPayload` throws
  `IllegalArgumentException: Payload may not be larger than 32k` for a payload of 32,767 bytes or more. Hodgepodge
  2.7.227 changes the limit of the server-to-client `S3FPacketCustomPayload`, and doesn't change the limit of
  `C17PacketCustomPayload`.
- `LittleTilesConfig.maxRecipeTiles` tiles. The default is 1024. In LittleTiles 1.6.67, a player can't place a blueprint
  with more tiles.

When one block cell is over either limit, the command stops with an error. `/ltimport place` writes the tiles into the
world without a blueprint, and these limits don't apply to `/ltimport place`.

Sneak while you place each piece. Each piece name has the block offset of the piece from the model origin.

## Headless import

`/ltimport batch` takes `at=x,y,z` in place of a player position, so a tiled build goes into a world without a client.
`mod/headless-import.sh` starts the dev server, runs `/ltimport batch` from the console, then saves and stops:

```sh
cd mod
cp *.ltmodel run/server/config/obj2littletiles/
cp scene.csv  run/server/config/obj2littletiles/
./headless-import.sh scene.csv                 # everything, at 0,4,0
```

The script saves the world in `mod/run/server/world`. To walk the world, copy `mod/run/server/world` into
`mod/run/client/saves/`.

Pass group prefixes to place each group in a separate server session. The script saves and stops the server before the
next group, so the memory of each group comes back:

```sh
./headless-import.sh scene.csv 0,4,0 piece_0_ piece_1_ piece_2_
```

Size the groups so each group stays under about `heap / 2.8 KB` tiles. [Memory](#memory) has the heap settings.

A world from the server is in survival mode, and the spawn of the world is often outside the build and at bedrock, so
the build looks missing. The script runs `defaultgamemode creative` in each session, and runs `setworldspawn` with the
coordinates in `SPAWN`:

```sh
SPAWN=345,82,632 ./headless-import.sh scene.csv 0,4,0 piece_0_ piece_1_
```

Pick a point on top of the model. A spawn at the centre of the bounding box can be inside a building. A point of the
model is at `(source - min_corner) * scale + at` in the world, and `obj2lt convert --scale` prints `source min corner`.

## Memory

A placed LittleTiles tile takes about 2.8 KB of memory while the chunk of the tile is loaded. `/ltimport batch` doesn't
unload chunks, so a heap too small for the tile count ends in `GC overhead limit exceeded`.

RetroFuturaGradle (RFG) starts the dev server with a 4 GB heap and the dev client with a 6 GB heap.
`mod/gradle.properties` raises the two heaps:

```properties
obj2lt.serverHeap = 24G
obj2lt.clientHeap = 12G
```

Delete a line to use the RFG default. A client takes the same 2.8 KB for each tile in the loaded chunks, so budget
client memory by the tiles in view. When a chunk has about 12,000 tiles, the tiles in view take about 10 GB at render
distance 8 and 21 GB at render distance 12, before rendering.

RFG configures the run tasks after Gradle evaluates `build.gradle.kts`, so `build.gradle.kts` sets the heap in
`doFirst`. To check the heap of a running JVM, run `ps -o args= -p <pid> | grep -o '\-Xmx[0-9]*[GM]'`.
