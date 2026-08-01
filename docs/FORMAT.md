# The `.ltmodel` format

A gzipped NBT file — the interchange between the Python converter and the Forge mod.

It is deliberately dumb: a flat list of coloured boxes and the block to tint. **No
LittleTiles NBT knowledge lives on the Python side.** The mod builds real tiles through
LittleTiles' own classes, so a change to the mod's tile serialisation cannot invalidate
files produced by the converter.

## Root compound

| Key | Type | Meaning |
| --- | --- | --- |
| `version` | TAG_Int | Format version. Currently `1`. |
| `name` | TAG_String | Display name, used for the blueprint item names. |
| `sizeX` / `sizeY` / `sizeZ` | TAG_Int | Extent in LittleTiles units (1/16 block). |
| `block` | TAG_String | Registry name of the block to tint. Default `littletiles:LTColoredBlock`. |
| `meta` | TAG_Int | Metadata of that block. Default `0`. |
| `boxes` | TAG_Int_Array | `7 * N` ints — see below. |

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
