# `.ltmodel` format

A `.ltmodel` file is a gzipped NBT compound. `converter/obj2lt/ltmodel.py` writes the file, and `ModelFile.read()` in
the mod reads the file. The file has a list of coloured boxes, an optional layer of whole blocks, and optional slope
shapes. The converter doesn't write LittleTiles NBT. The mod builds tiles through LittleTiles classes, so the format
stays the same when the tile NBT of LittleTiles changes.

## Root compound

| Key | Type | Meaning |
| --- | --- | --- |
| `version` | TAG_Int | Lowest format version that has each key of the file, `1` to `3`. |
| `name` | TAG_String | Display name. Each blueprint item name starts with `name`. |
| `sizeX` / `sizeY` / `sizeZ` | TAG_Int | Extent in LittleTiles units (1/16 block) of both layers. |
| `block` | TAG_String | Registry name of the block to tint. Default `littletiles:LTColoredBlock`. |
| `meta` | TAG_Int | Metadata of that block. Default `0`. |
| `boxes` | TAG_Int_Array | `7 * N` ints. See `boxes`. |
| `palette` | TAG_List of TAG_String | *v2, optional.* Block palette, `"minecraft:wool:14"`. |
| `paletteRgb` | TAG_Int_Array | *v2, optional.* One packed `0xRRGGBB` for each palette entry. |
| `blocks` | TAG_Int_Array | *v2, optional.* `4 * K` ints. See `blocks` and `palette`. |
| `shapes` | TAG_Int_Array | *v3, optional.* `17 * S` ints. See `shapes`. |

`ltmodel.py` writes `version` 3 when the file has `shapes`, 2 when the file has `blocks`, and 1 otherwise. A reader that
accepts only version 1 can read each file without blocks and shapes. `ModelFile.read()` and `ltmodel.load()` accept
versions 1 to 3. `boxes` can be empty when the model is all whole blocks, and `ModelFile.read()` rejects a file when
`boxes` and `blocks` are both empty.

## `boxes`

Stride 7: `minX, minY, minZ, maxX, maxY, maxZ, rgb`.

- Coordinates are in LittleTiles units (1/16 block) from the minimum corner of the model, and max is exclusive. A 1/16
  voxel at the origin is `0,0,0, 1,1,1`. A box can span more than one block, and `TileBuilder.splitByBlock()` splits
  each box at block boundaries.
- `rgb` is packed `0xRRGGBB`, the layout of `ColorUtils.RGBToInt`. The colour doesn't have an alpha channel.
- `TileBuilder.makeTile()` builds an untinted `LittleTileBlock` for `rgb == -1` (`ModelFile.UNCOLORED`). For another
  value, `makeTile()` builds a `LittleTileBlockColored`, except for `0xFFFFFF` under **Converter constraints**.

## `blocks` and `palette`

Stride 4: `x, y, z, paletteIndex`.

When `obj2lt convert` runs with `--blocks`, the converter writes the block cells that the model fills to `blocks`. The
mod places each entry as an ordinary block without a tile entity.

- Coordinates are in whole blocks from the minimum corner of the model. Block cell `(1,2,3)` covers units `16..32,
  32..48, 48..64`.
- `paletteIndex` is an index into `palette`. Each palette entry is `"<registry name>:<meta>"`. A registry name has a
  colon too, so `TileBuilder.resolvePalette()` splits the metadata off at the last colon.
- `paletteRgb` has one colour for each palette entry. The mod resolves blocks by name and doesn't read `paletteRgb`.
  `obj2lt inspect` and `--preview` read `paletteRgb` to draw a file whose palette blocks aren't on the machine.
- `/ltimport place` skips each block whose palette entry isn't registered in the running pack, places the rest, and
  prints a warning with the number of skipped blocks.
- A LittleTiles blueprint item has tiles only, so `/ltimport give` and `/ltimport chest` warn and leave the block layer
  out. `/ltimport place` and `/ltimport schematic` write both layers.

`converter/palettes/vanilla_1710.json` has the full opaque cubes of 1.7.10. `palettes/make_vanilla_palette.py` takes
the colour of each block from the mean of the side texture in a 1.7.10 `client.jar`. The palette leaves out grass,
leaves, and vines, because Minecraft tints their greyscale textures by biome. To build the palette again:

```sh
cd converter && .venv/bin/python palettes/make_vanilla_palette.py path/to/client.jar -o palettes/vanilla_1710.json
```

## `shapes`

Stride 17: `boxIndex, shapeId, originX, originY, originZ, sizeX, sizeY, sizeZ, m00 … m22`.

The box of a shape record is a cutout, the LittleTiles term for a tile carved into a slope. LittleTiles renders the part
of the shape inside the box.

- `boxIndex` is a 0-based record index into `boxes`, and isn't an int offset. The bounds and colour of the tile come
  from the box, and the carve comes from the shape record. A box has at most one shape.
- `shapeId` is the converter's id: `0 SLOPE, 1 SLOPE_TRIANGLE, 2 SLOPE_TRIANGLE_ALT, 3 SLOPE_TRIANGLE_CORNER, 4
  SLOPE_OUTER_CORNER, 5 SLOPE_INNER_CORNER`. `ShapeCatalog` maps the id to the `LittleTileShapeMode` constant,
  so the meaning of a file stays the same when LittleTiles renumbers the enum. `ModelFile.read()` rejects a file with a
  shape id outside 0 to 5.
- `origin` is the minimum corner of the shape in LittleTiles units. `origin` and `boxes` share one frame. `size` is the
  extent of the shape, and can exceed 16. One ramp can then span several blocks at the real pitch of the ramp.
- LittleTiles renders a box outside the shape extent as a wedge smaller than the selection and collision box of the
  tile, so `ModelFile.read()` rejects a box that doesn't lie inside `[origin, origin + size)` on all three axes.
- Many boxes can share one `(shapeId, origin, size, rotation)`. The converter then writes a tile only in the cells that
  the ramp surface crosses.
- `m00 … m22` is a row-major integer rotation with `det = +1`, applied as `world = M · base`. Column *j* is the world
  image of axis *j* of the base shape. This convention matches `Triangle3d.rotateVector`.

### Rotation matrix

`LittleTileCutoutInfo.orientation` is an index into the orientation list of `OrientationMapper`. LittleTiles builds the
list at class load from a loop over `rotateX`, `rotateY`, and `rotateZ`, and numbers the 24 rotations in first-seen
order. LittleTiles then adds the 24 mirrored orientations, and the list has 48 ids. The ids aren't in the LittleTiles
documentation.

A shape record has the matrix in place of the id. `Orientation.idFor()` gets the id from `OrientationMapper.toId()`.
A matrix with `det = -1` is a mirrored orientation. `ModelFile.read()` rejects such a matrix, so a model uses ids 0 to 23.
`mod/tools/OrientationDump.java` writes `mod/tools/orientations.txt`, and `obj2lt.orientations` of the converter has a
copy of the 24 rotations in that file.

### Pillar fields

The format doesn't have `negX`, `negY`, `negZ`, `thickness`, `faceStart`, and `faceEnd`. Only
`Mesh3dUtil.createWallMesh()` of LittleTiles reads these fields. `createWallMesh()` builds the `PILLAR` shape, and the
converter doesn't write a pillar. `ShapeCatalog.makeCutout()` doesn't set these fields, and
`new LittleTileCutoutInfo()` leaves the fields at `false`, `0`, and `ForgeDirection.UNKNOWN`.

## Converter constraints

- **Don't write `0xFFFFFF`.** `LittleTileBlockColored.setColor()` treats `ColorUtils.WHITE` (`0xFFFFFF`) as no tint, and
  `TileBuilder.makeTile()` builds an untinted tile for that value. `colorize.py` replaces `0xFFFFFF` with `0xFEFEFE`.
- **`max > min` on each axis.** `TileBuilder.makeTile()` throws `IllegalArgumentException` on a box that fails
  `LittleTileBox.isValidBox()`.
- **`block` names a registered non-air block.** `TileBuilder.resolveBlock()` throws `IllegalArgumentException` on air or
  an unknown name, before the mod builds a tile. LittleTiles 1.6.67 loads a saved tile with an unknown or air block as a
  missing-block tile.
- **Boxes don't overlap.** `expand_boxes()` in `obj2lt.merge` raises on an overlap, and the converter tests call
  `expand_boxes()` on the converter output.

## Tiles from the mod

The mod builds LittleTiles tiles from `boxes` and `shapes` on three paths: direct placement, blueprint items, and
schematics.[^lt]

### Shape split across blocks

`Mesh3dUtil.createMesh()` builds a cutout in this order:

```
template shape -> rotate(orientation) -> scale(size) -> translate(pos + boxMin)
               -> clip by the six planes of the tile's LittleTileBox
```

The rotation comes before the scale. When `size` differs between two axes, two orientations of one shape are two
different solids. `createMesh()` uses the box only to clip the shape. The geometry comes from `type`, `size`, `pos`, and
`orientation`, so LittleTiles renders N tiles in N blocks with one cutout and a `pos` for each block as the union of
shape ∩ box.

`pos` is the minimum corner of the shape relative to the minimum corner of the tile's box. `pos` is negative on the run
axis for each fragment after the first. `TileBuilder.splitByBlock()` clips the box at block boundaries and doesn't clip
the cutout. `TileBuilder.buildCutout()` shifts `pos`:

```
pos = shapeOrigin - (blockIndex * 16 + localBoxMin)
```

`TileBuilder.writeBlueprintTag()` writes another `pos` for a blueprint. LittleTiles splits a blueprint by block when a player
places the blueprint, and `LittleTilePlacementPlan.getCutoutInfoCurrent()` shifts `pos` for each block. So
`writeBlueprintTag()` writes the unsplit offset relative to the clipped box. When `writeBlueprintTag()` also split the shape by
block, LittleTiles would shift `pos` twice.

`obj2lt debug-slope` writes a `size = (16,16,48)` SLOPE at orientation 0 across three blocks. These are the expected
values of the three blocks in `Mesh3dUtil`:

| block | `pos` | mesh Y bounds | volume |
| --- | --- | --- | --- |
| 0,0,0 | `0,0,0` | 0.000 to 1.000 | 0.8333 |
| 0,0,1 | `0,0,-16` | 0.000 to 0.667 | 0.5000 |
| 0,0,2 | `0,0,-32` | 0.000 to 0.333 | 0.1667 |

The volumes add to 1.5 blocks, and the slope is one plane across the three blocks. When the volume in each block is 0.5,
the mod has clamped `size` to one block.

### Direct placement

`/ltimport place` and `/ltimport batch` split the boxes in `TileBuilder.splitByBlock()`. Each fragment has box
coordinates in `0..16` local to the block. The mod passes the `LittleTile` objects to
`TileEntityLittleTiles.setTiles()`, and doesn't write tile-entity NBT keys.

### Blueprint items

`TileBuilder.writeBlueprintTag()` writes the `littletiles:multiTiles` stack tag:

```
tiles  : TAG_Int   N
tile0  : TAG_Compound { ...tile keys... }
...
```

`LittleTile.saveTile()` writes the tile keys, such as `tID`, `bSize`, `bBox0minX` to `bBox0maxZ`, `cVec*`, `block`,
`meta`, `color`, and the cutout keys. When the item is in an inventory, the LittleTiles 1.6.67 server rewrites a stack in this layout into a `tileData` byte array.

Root `x`, `y`, and `z` must be absent. `ItemRecipe` treats a stack with `x` as a selection in progress.

### Schematics

`/ltimport schematic` splits the boxes and builds the tiles in the same way as direct placement, but the tile entities
aren't in a world. `TileEntityLittleTiles.writeToNBT()` writes the tile-entity NBT, with `x`, `y`, and `z` relative to
the minimum corner of the model. `SchematicFile` writes the tile entities and the block layer in the `Alpha` format of
Schematica:

- The index of a block in `Blocks` and `Data` is `x + (y * Length + z) * Width`.
- The block ids count from 1 in the order of use, and `SchematicaMapping` maps each block name to the id. A GTNH id can
  be over 4095, and older versions of Schematica read only 12 bits. Ids that count from 1 fit 12 bits, so each version
  gets the right blocks.
- `AddBlocks` has bits 8 to 11 of each id, two ids to a byte, with the even index in the high half. The file has
  `AddBlocks` only when an id is over 255.
- `SchematicaDataHigh` has bits 8 to 15 of the metadata. The file has `SchematicaDataHigh` only when a palette entry has
  metadata over 255. Schematica 1.12.7 keeps only the low 4 bits of the metadata.

[^lt]: The LittleTiles class and method names on this page are from LittleTiles 1.6.67.
