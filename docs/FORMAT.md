# The `.ltmodel` format

A gzipped NBT file — the interchange between the Python converter and the Forge mod.

It is deliberately dumb: a flat list of coloured boxes and the block to tint. **No
LittleTiles NBT knowledge lives on the Python side.** The mod builds real tiles through
LittleTiles' own classes, so a change to the mod's tile serialisation cannot invalidate
files produced by the converter.

## Root compound

| Key | Type | Meaning |
| --- | --- | --- |
| `version` | TAG_Int | Format version. Currently `3`; readers accept `1` and `2`. |
| `name` | TAG_String | Display name, used for the blueprint item names. |
| `sizeX` / `sizeY` / `sizeZ` | TAG_Int | Extent in LittleTiles units (1/16 block), covering both layers. |
| `block` | TAG_String | Registry name of the block to tint. Default `littletiles:LTColoredBlock`. |
| `meta` | TAG_Int | Metadata of that block. Default `0`. |
| `boxes` | TAG_Int_Array | `7 * N` ints — see below. |
| `palette` | TAG_List of TAG_String | *v2, optional.* Block palette, `"minecraft:wool:14"`. |
| `paletteRgb` | TAG_Int_Array | *v2, optional.* One packed `0xRRGGBB` per palette entry. |
| `blocks` | TAG_Int_Array | *v2, optional.* `4 * K` ints — see below. |
| `shapes` | TAG_Int_Array | *v3, optional.* `17 * S` ints — see below. |

`version` is the **minimum reader** a file needs, not the writer's version. A model with no
block layer is still stamped `1`, so a mod jar built before v2 existed keeps reading
everything it could read before; only a file that actually uses the new keys demands a new
reader. In the other direction both readers accept 1 and 2. A model may instead have
`boxes` empty, when every voxel landed on the block grid.

## `boxes`

Stride 7: `minX, minY, minZ, maxX, maxY, maxZ, rgb`.

- Coordinates are in **LittleTiles units** (1/16 block), **absolute** relative to the
  model's minimum corner, and **max is exclusive**. A single 1/16 voxel at the origin is
  `0,0,0, 1,1,1`. Boxes routinely span more than one block; the mod splits them at block
  boundaries when placing.
- `rgb` is packed `0xRRGGBB`, matching `ColorUtils.RGBToInt`. There is **no alpha channel**
  in the 1.7.10 fork.
- `rgb == -1` means "no tint" — the mod emits a plain `BlockTileBlock` instead of a
  `BlockTileColored`.

## `blocks` and `palette`

Stride 4: `x, y, z, paletteIndex`.

A voxel that fills a whole block cell does not need to be a tile. Emitting it as an
ordinary block instead drops the tile entity entirely, and a model voxelized at one block
per cell (`--pitch 16`) becomes a plain build with no LittleTiles cost at all.

- Coordinates are in **whole blocks**, absolute relative to the model's minimum corner —
  *not* LittleTiles units. Block cell `(1,2,3)` is units `16..32, 32..48, 48..64`.
- `paletteIndex` indexes `palette`. Entries are `"<registry name>:<meta>"`; the metadata
  is split off the **last** colon, since registry names contain one themselves.
- `paletteRgb` is advisory. The mod resolves blocks by name and ignores it; it exists so
  `obj2lt inspect` and `--preview` can draw a file whose palette is not on this machine.
- An entry that does not resolve in the running pack is **skipped and counted**, not
  fatal — a palette built for another modpack should still place what it can.
- **Blueprints cannot carry these.** `/ltimport give` and `chest` build LittleTiles
  recipe items, which hold tiles only; the mod warns and drops them. `/ltimport place`
  writes both layers.

## `shapes`

Stride 17: `boxIndex, shapeId, originX, originY, originZ, sizeX, sizeY, sizeZ, m00 … m22`.

A box named by a shape record is **carved** rather than left a full cube — LittleTiles calls
this a cutout, and the box's only job is to select which slice of the shape this tile shows.

- `boxIndex` is a 0-based *record* index into `boxes`, not an int offset. The box supplies the
  geometry bounds and the colour; the shape record adds the carve. At most one shape per box.
- `shapeId` is a **converter-owned symbolic id, never the LittleTiles enum ordinal**:
  `0 SLOPE, 1 SLOPE_TRIANGLE, 2 SLOPE_TRIANGLE_ALT, 3 SLOPE_TRIANGLE_CORNER,
  4 SLOPE_OUTER_CORNER, 5 SLOPE_INNER_CORNER`, with `6 SLOPE_CONCAVE, 7 SLOPE_CONVEX,
  8 PILLAR` reserved and unemitted. `ShapeCatalog` maps it to `LittleTileShapeMode` **by
  name**, so a renumbered enum cannot silently change what a file means, and a file needing a
  shape this LittleTiles build lacks fails at read time naming the shape rather than placing
  something else. Only 1.6.37+ has the corner shapes; 1.6.31 has `SLOPE`.
- `origin` is the shape's minimum corner in **absolute LittleTiles units, the same frame as
  `boxes`**, and `size` is its extent. `size` **may exceed 16**: that is what makes one
  logical ramp span several blocks and keep its real pitch instead of being forced to 45°.
  Every box must satisfy `box ⊆ [origin, origin + size)` on all three axes — a box reaching
  outside the extent renders a wedge smaller than its own selection and collision box.
- **Many boxes normally share one identical `(shapeId, origin, size, rotation)`.** That is how
  a ramp costs a tile only in the cells its surface actually crosses.
- `m00 … m22` is a **row-major** integer rotation, orthogonal with `det = +1`, acting as
  `world = M · base` — so column *j* is the world image of the base shape's axis *j*, matching
  `Triangle3d.rotateVector`.

### Why a matrix and not an orientation id

`LittleTileCutoutInfo.orientation` is an index into `OrientationMapper.ORIENTATIONS`, a list
built at class-init from a `rotateX/rotateY/rotateZ` triple loop and numbered in first-seen
order. Those ids are an artefact of that loop, are documented nowhere, and the class lives in
a `client.` package. Writing them from Python would hard-code a private implementation detail
of the mod this format exists to be independent of. A matrix is self-describing and
machine-checkable, and `Orientation.idFor` does the lookup once on the Java side against a
table checked in at `mod/tools/orientations.txt` — generated by `mod/tools/OrientationDump.java`
and verified byte-identical between LittleTiles 1.6.31 and 1.6.37. `Orientation.selfCheck`
re-derives all 24 through `OrientationMapper` at mod init and fails startup on divergence.

### Fields deliberately absent

`negX/negY/negZ`, `thickness`, `faceStart` and `faceEnd` are read only by
`Mesh3dUtil.createWallMesh`, i.e. by `PILLAR`. The converter never emits a pillar, so
`ShapeCatalog.cutout` sets them to `false`/`0`/`UNKNOWN` and the format does not carry them.
Note that `LittleTileCutoutInfo`'s no-arg constructor leaves `type` and `pos` **null** and its
`writeToNBT` dereferences both, so every field has to be assigned explicitly.

## Constraints the converter must honour

- **Never emit `0xFFFFFF`.** `ColorUtils.WHITE` is a sentinel:
  `LittleTileBlockColored.setColor` strips the tint back to a plain tile when it sees it,
  and `ExtendedRenderBlocks` falls through to the block's own `colorMultiplier`. The
  converter clamps white to `0xFEFEFE`.
- **`max > min` on every axis.** `LittleTileBox.isValidBox` rejects degenerate boxes.
- **`block` must resolve to a non-air block.** `LittleTileBlock.loadTileExtra` throws
  `IllegalArgumentException` on air or an unknown name, which drops the tile and spams
  the log.
- **Boxes must not overlap.** `TileEntityLittleTiles.isSpaceForLittleTile` would reject
  them. The greedy merger produces a disjoint set by construction; `expand_boxes` in the
  test suite asserts it.

---

# LittleTiles data the mod writes

Notes from reading the GTNH fork (tag `1.6.31`), kept here so the Java side is auditable.

## Cutouts, and how a shape is split across blocks

`Mesh3dUtil.createMesh` builds a shape by

```
unit shape -> translate(-1/2) -> rotate(orientation) -> translate(+1/2)
           -> scale(size/16)  -> translate(pos/16)   -> translate(boxMin/16)
           -> clip by the six planes of the tile's LittleTileBox
```

Two things follow. **Rotation precedes the anisotropic scale**, so the 24 orientations are not
redundant relabellings of each other — the same ordinal at a different orientation is a
different family of solid. And **the box only clips**: the geometry comes entirely from
`(type, size, pos, orientation)`, so N tiles in N blocks carrying one cutout with per-block
`pos` render exactly the union of shape ∩ box.

`pos` is the shape's minimum corner relative to **this tile's box minimum corner**, and is
negative for every fragment after the first. `TileBuilder.splitByBlock` clips the box at block
boundaries exactly as it always did and **never clips the cutout** — only `pos` shifts:

```
pos = shapeOrigin - (blockIndex * 16 + localBoxMin)
```

which is `LittleTilePlacementPlan.getCutoutInfoCurrent` with the placement origin cancelled out.

The blueprint path needs a *different* `pos`. LittleTiles does its own per-block split when a
blueprint is placed, so `TileBuilder.blueprintTag` carries the **unsplit** offset relative to
the clipped box. Pre-splitting there as well would apply the shift twice.

Measured, on a `size = (16,16,48)` SLOPE at orientation 0 spanning three blocks — the
`obj2lt debug-slope` default — read back through `Mesh3dUtil` after a server restart:

| block | `pos` | mesh Y bounds | volume |
| --- | --- | --- | --- |
| 0,0,0 | `0,0,0` | 0.000 – 1.000 | 0.8333 |
| 0,0,1 | `0,0,-16` | 0.000 – 0.667 | 0.5000 |
| 0,0,2 | `0,0,-32` | 0.000 – 0.333 | 0.1667 |

Total 1.5000, exactly half of three blocks, and each block's upper bound is the next one's
starting height — one continuous plane, not three wedges. If `size` were being clamped to a
block, all three would read 0.5.

## Direct placement (`/ltimport place`)

`TileEntityLittleTiles` NBT is `tilesCount` (TAG_Int) plus `t0`..`tN-1` compounds. Box
coordinates there are **local to the block**, in `0..16`. The mod does the splitting
itself in `TileBuilder.splitByBlock` and then hands `LittleTile` objects to
`TileEntityLittleTiles.setTiles`, so it never writes these keys by hand.

## Blueprint items (`/ltimport give` / `chest`)

`littletiles:multiTiles` stack tag, per `ItemRecipe.saveTiles`:

```
tiles  : TAG_Int   N
tile0  : TAG_Compound { ...tile keys..., bBoxminX .. bBoxmaxZ }
...
```

Each entry carries the box **twice**:

- `bBoxminX/minY/minZ/maxX/maxY/maxZ` (unindexed) — read by
  `LittleTilePreview.getPreviewFromNBT` to build the preview that drives placement.
- `bBox0minX/...` plus `tID`, `block`, `meta`, `bSize`, `cVec*`, and `color` — written by
  `LittleTile.saveTile`, used to build the tile that actually gets created.

Both are load-bearing and must agree.

Root `x`/`y`/`z` **must be absent**: `ItemRecipe` treats their presence as "the user has
clicked the first corner but not the second", i.e. a half-finished selection rather than
a finished blueprint.

`structure` is deliberately omitted. Setting it marks every tile as a structure member,
which inflates the NBT and makes `LittleStructure.checkForStructure` do a cross-block
tile-entity lookup per tile on load.

### The 7-block piece limit

`PlacementHelper.getInternalOffset` and `PlacementHelper.getSize` do:

```java
byte minX = LittleTile.maxPos;
minX = (byte) Math.min(minX, tile.box.minX);
```

`LittleTileBox`'s fields are `int`, but the placement offset math truncates them to a
**signed byte**. Any blueprint with a coordinate above 127 — i.e. wider than 7.94 blocks
on any axis — computes a garbage offset and lands in the wrong place.

`TileBuilder.MAX_PIECE_UNITS` caps pieces at `7 * 16 = 112` units for that reason.
Sneak-placing also avoids the bug: `PlacementHelper.getPreviewTiles` skips the offset
entirely when `canPlaceNormal` is true, which is why `/ltimport give` tells you to sneak.

This limit does not apply to `/ltimport place`, which bypasses the item path completely.

### The 32k packet budget

Placing a blueprint sends the **entire stack NBT from client to server**:

```java
// LittlePlacePacket.writeBytes
ByteBufUtils.writeItemStack(buf, stack);
```

That rides a `C17PacketCustomPayload`, whose constructor throws outright:

```
java.lang.IllegalArgumentException: Payload may not be larger than 32k
	at net.minecraft.network.play.client.C17PacketCustomPayload.<init>(C17PacketCustomPayload.java:39)
	at cpw.mods.fml.common.network.internal.FMLProxyPacket.toC17Packet(FMLProxyPacket.java:129)
```

**This is not a dev-environment artifact.** GTNH's Hodgepodge does lift the equivalent
limit, but only on `S3F` — server to client — via
`MixinS3FPacketCustomPayload_LengthLimit`. There is no `C17` counterpart anywhere in the
pack, so a large blueprint crashes on real GTNH exactly the same way.

`ByteBufUtils.writeItemStack` routes through `PacketBuffer.writeNBTTagCompoundToBuffer`,
which gzips, so the budget applies to the **compressed** size. Tile NBT compresses roughly
tenfold.

### The minimum-seeding bug

`ItemRecipe.getSize` and `PlacementHelper.getInternalOffset` both start their minima at
`LittleTile.maxPos`, which is **16**, not at a large sentinel:

```java
byte minX = LittleTile.maxPos;     // == 16
...
minX = (byte) Math.min(minX, tile.box.minX);
```

So a blueprint whose content never reaches below unit 16 on some axis gets that minimum
clamped to 16, and both its reported size and its placement offset come out wrong.

`TileBuilder.tighten` avoids this by shrinking every piece to the block-aligned bounding
box of its own content before serialising. That guarantees each axis has content in its
first block, i.e. a local minimum in `0..15`, which keeps both methods honest.
`verifyblueprint` compares `ItemRecipe.getSize` against each piece's true extent and
reports any disagreement as `size-overflowed`.

---

`TileBuilder.MAX_PIECE_BYTES` is therefore the real constraint on piece size, not the
block extent. `blueprintPieces` seeds a regular grid at the requested piece size, measures
each piece's compressed NBT, and recursively halves any piece over budget along its
longest axis — always on block boundaries, so every piece still lands on a whole-block
offset. A single block cell that cannot fit is a hard error pointing at `/ltimport place`.
