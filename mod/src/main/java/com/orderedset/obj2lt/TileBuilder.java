package com.orderedset.obj2lt;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import net.minecraft.block.Block;
import net.minecraft.block.BlockAir;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.util.Vec3;

import org.joml.Vector3i;

import com.creativemd.creativecore.common.utils.ColorUtils;
import com.creativemd.littletiles.LittleTilesConfig;
import com.creativemd.littletiles.common.utils.LittleTile;
import com.creativemd.littletiles.common.utils.LittleTileBlock;
import com.creativemd.littletiles.common.utils.LittleTileBlockColored;
import com.creativemd.littletiles.common.utils.LittleTileCutoutInfo;
import com.creativemd.littletiles.common.utils.small.LittleTileBox;

import cpw.mods.fml.common.registry.GameRegistry;

/**
 * Turns a {@link ModelFile}'s flat box list into actual LittleTiles data.
 *
 * Tiles are built through LittleTiles' own classes rather than by hand-writing NBT keys,
 * so a change to the mod's tile serialisation can't silently invalidate our output. The
 * only layout written by hand is the short {@code ItemRecipe} blueprint stack wrapper.
 */
public class TileBuilder {

    /** LittleTiles subdivisions per block. Hardcoded to 16 throughout the GTNH fork. */
    public static final int GRID = 16;

    /**
     * Maximum extent of a single blueprint piece, in LittleTiles units.
     *
     * PlacementHelper.getSize and getInternalOffset truncate box coordinates to a signed
     * byte, so a blueprint wider than 127 units on any axis computes a garbage placement
     * offset. 7 blocks keeps a comfortable margin.
     */
    public static final int MAX_PIECE_UNITS = 7 * GRID;

    /**
     * Byte budget for one blueprint piece's compressed stack NBT.
     *
     * Placing a blueprint sends the whole ItemStack from client to server in a
     * LittlePlacePacket, and C17PacketCustomPayload's constructor throws
     * "Payload may not be larger than 32k" above 32767 bytes. Hodgepodge lifts the
     * equivalent limit on S3F (server to client) but not on C17, so this bites on real
     * GTNH too. The margin covers the channel name, discriminator and the packet's other
     * fields.
     */
    public static final int MAX_PIECE_BYTES = 28_000;

    /**
     * A model's boxes grouped by the block cell they belong to, in local 0..16 coords.
     *
     * Each entry is {@code minX, minY, minZ, maxX, maxY, maxZ, rgb, shapeOffset}, where
     * {@code shapeOffset} indexes {@link ModelFile#shapes} or is -1 for a plain cube.
     */
    public static class BlockCell {

        public static final int LOCAL_STRIDE = 8;

        public final int x, y, z;
        public final List<int[]> boxes = new ArrayList<int[]>();

        BlockCell(int x, int y, int z) {
            this.x = x;
            this.y = y;
            this.z = z;
        }
    }

    public static Block resolveBlock(ModelFile model) {
        Block block = Block.getBlockFromName(model.block);
        if (block == null || block instanceof BlockAir) {
            // LittleTileBlock.loadTileExtra throws on air, which would drop every tile.
            throw new IllegalArgumentException("unknown or air base block: " + model.block);
        }
        return block;
    }

    /** One palette entry resolved against the block registry. */
    public static class PaletteEntry {

        public final Block block;
        public final int meta;

        PaletteEntry(Block block, int meta) {
            this.block = block;
            this.meta = meta;
        }
    }

    /**
     * Resolve a model's palette of "name:meta" strings against the block registry.
     *
     * An unresolved name yields null rather than throwing, so one absent mod costs only
     * the blocks that used it and the caller can report how many; a palette built for
     * another pack should place what it can. Registry names contain a colon themselves,
     * so the metadata is split off the *last* one.
     */
    public static PaletteEntry[] resolvePalette(ModelFile model) {
        PaletteEntry[] out = new PaletteEntry[model.palette.length];
        for (int i = 0; i < out.length; i++) {
            String entry = model.palette[i];
            int split = entry.lastIndexOf(':');
            int meta = 0;
            String name = entry;
            if (split > 0) {
                try {
                    meta = Integer.parseInt(entry.substring(split + 1));
                    name = entry.substring(0, split);
                } catch (NumberFormatException ignored) {
                    // no trailing metadata, so the whole string is the registry name
                }
            }
            Block block = Block.getBlockFromName(name);
            out[i] = (block == null || block instanceof BlockAir) ? null : new PaletteEntry(block, meta);
        }
        return out;
    }

    /**
     * Split every box at block boundaries and group the fragments by block cell.
     *
     * The direct-placement path stores boxes in coordinates local to their block, so the
     * splitting LittleTiles would do at blueprint-placement time has to happen here.
     *
     * A sloped box splits exactly the same way. **The cutout is never clipped** -- only the
     * box is. "Clamp the cutout too" is the obvious instinct and it is wrong: the box's job is
     * purely to select which part of the shape this tile shows, so a shape spanning four
     * blocks keeps its full extent in all four fragments and only its {@code pos} shifts. That
     * is what makes one logical ramp render as one continuous surface rather than four wedges.
     */
    public static List<BlockCell> splitByBlock(ModelFile model) {
        Map<Long, BlockCell> cells = new HashMap<Long, BlockCell>();
        List<BlockCell> ordered = new ArrayList<BlockCell>();

        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            int minX = model.boxes[i], minY = model.boxes[i + 1], minZ = model.boxes[i + 2];
            int maxX = model.boxes[i + 3], maxY = model.boxes[i + 4], maxZ = model.boxes[i + 5];
            int rgb = model.boxes[i + 6];
            int shape = model.shapeOf(i / ModelFile.STRIDE);

            for (int bx = Math.floorDiv(minX, GRID); bx <= Math.floorDiv(maxX - 1, GRID); bx++) {
                for (int by = Math.floorDiv(minY, GRID); by <= Math.floorDiv(maxY - 1, GRID); by++) {
                    for (int bz = Math.floorDiv(minZ, GRID); bz <= Math.floorDiv(maxZ - 1, GRID); bz++) {
                        int[] local = new int[] { clampLow(minX, bx), clampLow(minY, by), clampLow(minZ, bz),
                            clampHigh(maxX, bx), clampHigh(maxY, by), clampHigh(maxZ, bz), rgb, shape };

                        long key = (((long) bx & 0xFFFFF) << 40) | (((long) by & 0xFFFFF) << 20)
                            | ((long) bz & 0xFFFFF);
                        BlockCell cell = cells.get(key);
                        if (cell == null) {
                            cell = new BlockCell(bx, by, bz);
                            cells.put(key, cell);
                            ordered.add(cell);
                        }
                        cell.boxes.add(local);
                    }
                }
            }
        }
        return ordered;
    }

    private static int clampLow(int value, int blockIndex) {
        return Math.max(value - blockIndex * GRID, 0);
    }

    private static int clampHigh(int value, int blockIndex) {
        return Math.min(value - blockIndex * GRID, GRID);
    }

    /** Build a single tile. {@code box} coordinates are used verbatim. */
    public static LittleTile makeTile(Block block, int meta, int rgb, LittleTileBox box) {
        return makeTile(block, meta, rgb, box, null);
    }

    /**
     * Build a single tile, optionally carving it with a cutout.
     *
     * The cutout does not need writing by hand anywhere: {@code LittleTile.saveTileCore} emits
     * it alongside {@code bBox0*}, and both the direct-placement path
     * ({@code TileEntityLittleTiles.setTiles}) and the blueprint path
     * ({@link #blueprintTag}, via {@code saveTile}) go through LittleTiles' own serialisation.
     * So this one call covers both.
     */
    public static LittleTile makeTile(Block block, int meta, int rgb, LittleTileBox box, LittleTileCutoutInfo cutout) {
        if (!box.isValidBox()) {
            throw new IllegalArgumentException("degenerate box " + box.minX + ".." + box.maxX);
        }

        LittleTile tile;
        if (rgb == ModelFile.UNCOLORED || rgb == ColorUtils.WHITE) {
            // ColorUtils.WHITE is a sentinel that strips the tint, so it is not worth a
            // coloured tile: emit a plain one and save the colour tag.
            tile = new LittleTileBlock(block, meta);
        } else {
            Vec3 color = Vec3.createVectorHelper((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF);
            tile = new LittleTileBlockColored(block, meta, color);
        }

        tile.boundingBox = box;
        tile.updateCorner();
        if (cutout != null) tile.setCutoutInfo(cutout);
        return tile;
    }

    public static ArrayList<LittleTile> tilesFor(BlockCell cell, Block block, int meta, ModelFile model) {
        ArrayList<LittleTile> tiles = new ArrayList<LittleTile>(cell.boxes.size());
        for (int[] b : cell.boxes) {
            LittleTileBox box = new LittleTileBox(b[0], b[1], b[2], b[3], b[4], b[5]);
            tiles.add(makeTile(block, meta, b[6], box, cutoutFor(model, b[7], cell.x, cell.y, cell.z, b)));
        }
        return tiles;
    }

    /**
     * The cutout for one block-local fragment, or null when the box is a plain cube.
     *
     * {@code pos} is the shape's minimum corner expressed relative to this fragment's own
     * minimum corner, which is what
     * {@code LittleTilePlacementPlan.getCutoutInfoCurrent} computes when LittleTiles splits a
     * multi-block shape itself:
     *
     * <pre>
     * pos += (origin - blockPos) * 16 + shapeBoxMin - fragmentBoxMin
     * </pre>
     *
     * reducing, once the placement origin cancels, to {@code shapeOrigin - absoluteFragmentMin}.
     * Every fragment after the first therefore has a negative {@code pos} on the run axis --
     * that is the shape starting before this block does, not an error.
     */
    public static LittleTileCutoutInfo cutoutFor(ModelFile model, int shapeOffset, int blockX, int blockY, int blockZ,
        int[] local) {
        if (shapeOffset < 0) return null;

        int[] shapes = model.shapes;
        Vector3i size = new Vector3i(shapes[shapeOffset + 5], shapes[shapeOffset + 6], shapes[shapeOffset + 7]);
        Vector3i pos = new Vector3i(
            shapes[shapeOffset + 2] - (blockX * GRID + local[0]),
            shapes[shapeOffset + 3] - (blockY * GRID + local[1]),
            shapes[shapeOffset + 4] - (blockZ * GRID + local[2]));

        int[] rotation = new int[9];
        System.arraycopy(shapes, shapeOffset + 8, rotation, 0, 9);

        return ShapeCatalog.cutout(shapes[shapeOffset + 1], Orientation.idFor(rotation), size, pos);
    }

    // ================ Blueprint items ================

    /** One blueprint piece: a placeable {@code littletiles:multiTiles} stack. */
    public static class Piece {

        public final int blockX, blockY, blockZ;
        public final ItemStack stack;
        public final int tiles;
        public final int bytes;

        Piece(int blockX, int blockY, int blockZ, ItemStack stack, int tiles, int bytes) {
            this.blockX = blockX;
            this.blockY = blockY;
            this.blockZ = blockZ;
            this.stack = stack;
            this.tiles = tiles;
            this.bytes = bytes;
        }
    }

    /** A half-open block-space region of the model, used while subdividing pieces. */
    private static class Region {

        final int x0, y0, z0, x1, y1, z1;

        Region(int x0, int y0, int z0, int x1, int y1, int z1) {
            this.x0 = x0;
            this.y0 = y0;
            this.z0 = z0;
            this.x1 = x1;
            this.y1 = y1;
            this.z1 = z1;
        }

        int blocks(int axis) {
            return axis == 0 ? x1 - x0 : axis == 1 ? y1 - y0 : z1 - z0;
        }

        boolean isSingleBlock() {
            return blocks(0) == 1 && blocks(1) == 1 && blocks(2) == 1;
        }
    }

    /**
     * Chop the model into blueprint pieces of at most {@code pieceBlocks} cubed.
     *
     * Boxes are clipped to piece bounds and re-expressed relative to the piece origin, so
     * every coordinate stays inside {@link #MAX_PIECE_UNITS}.
     *
     * @throws IllegalArgumentException when {@code pieceBlocks} blocks are wider than {@link #MAX_PIECE_UNITS}
     * @throws IllegalStateException    when LittleTiles doesn't register {@code multiTiles}
     * @throws IllegalStateException    when one block is over the tile limit or the byte limit of one blueprint
     */
    public static List<Piece> blueprintPieces(ModelFile model, int pieceBlocks) {
        if (pieceBlocks * GRID > MAX_PIECE_UNITS) {
            throw new IllegalArgumentException(
                "piece size " + pieceBlocks
                    + " blocks exceeds the "
                    + (MAX_PIECE_UNITS / GRID)
                    + "-block limit imposed by PlacementHelper's byte truncation");
        }

        Block block = resolveBlock(model);
        Item multiTiles = GameRegistry.findItem("littletiles", "multiTiles");
        if (multiTiles == null) {
            throw new IllegalStateException("littletiles:multiTiles is not registered");
        }

        int blocksX = ceilDiv(model.sizeX, GRID);
        int blocksY = ceilDiv(model.sizeY, GRID);
        int blocksZ = ceilDiv(model.sizeZ, GRID);

        // Seed the queue with a regular grid, then subdivide anything over budget. Splits
        // stay on block boundaries so every piece is still placed at a whole-block offset.
        List<Region> queue = new ArrayList<Region>();
        for (int x = 0; x < blocksX; x += pieceBlocks) {
            for (int y = 0; y < blocksY; y += pieceBlocks) {
                for (int z = 0; z < blocksZ; z += pieceBlocks) {
                    queue.add(
                        new Region(
                            x,
                            y,
                            z,
                            Math.min(x + pieceBlocks, blocksX),
                            Math.min(y + pieceBlocks, blocksY),
                            Math.min(z + pieceBlocks, blocksZ)));
                }
            }
        }

        List<Piece> out = new ArrayList<Piece>();
        while (!queue.isEmpty()) {
            Region region = tighten(model, queue.remove(queue.size() - 1));
            if (region == null) continue;

            List<int[]> boxes = clipBoxes(model, region);
            if (boxes.isEmpty()) continue;

            NBTTagCompound tag = blueprintTag(
                boxes,
                block,
                model.meta,
                model,
                region.x0 * GRID,
                region.y0 * GRID,
                region.z0 * GRID);
            int bytes = compressedSize(tag);

            if (bytes > MAX_PIECE_BYTES || boxes.size() > LittleTilesConfig.maxRecipeTiles) {
                if (region.isSingleBlock()) {
                    throw new IllegalStateException(
                        String.format(
                            "block %d,%d,%d alone has %d tiles in %d bytes, over the limit of %d tiles or %d bytes "
                                + "for one blueprint. "
                                + "Use /ltimport place, or re-convert with a lower --quantize or higher --pitch.",
                            region.x0,
                            region.y0,
                            region.z0,
                            boxes.size(),
                            bytes,
                            LittleTilesConfig.maxRecipeTiles,
                            MAX_PIECE_BYTES));
                }
                queue.addAll(halve(region));
                continue;
            }

            ItemStack stack = new ItemStack(multiTiles);
            stack.setTagCompound(tag);
            stack.setStackDisplayName(String.format("%s %02d,%02d,%02d", model.name, region.x0, region.y0, region.z0));
            out.add(new Piece(region.x0, region.y0, region.z0, stack, boxes.size(), bytes));
        }

        // Placement order: bottom-up, then front-to-back, so the user builds upwards.
        Collections.sort(out, new Comparator<Piece>() {

            @Override
            public int compare(Piece a, Piece b) {
                if (a.blockY != b.blockY) return a.blockY - b.blockY;
                if (a.blockX != b.blockX) return a.blockX - b.blockX;
                return a.blockZ - b.blockZ;
            }
        });
        return out;
    }

    /**
     * Shrink a region to the block-aligned bounding box of the content inside it.
     * Returns null when the region is empty.
     *
     * This is not just an optimisation. ItemRecipe.getSize and
     * PlacementHelper.getInternalOffset seed their minima with LittleTile.maxPos (16)
     * rather than a large sentinel, so a piece whose content never reaches below unit 16
     * on some axis gets its minimum clamped to 16 and its size and placement offset come
     * out wrong. Tightening guarantees every axis has content in its first block, i.e. a
     * local minimum in 0..15, which keeps those two methods honest.
     */
    private static Region tighten(ModelFile model, Region region) {
        int lowX = region.x0 * GRID, lowY = region.y0 * GRID, lowZ = region.z0 * GRID;
        int highX = region.x1 * GRID, highY = region.y1 * GRID, highZ = region.z1 * GRID;

        int minX = Integer.MAX_VALUE, minY = Integer.MAX_VALUE, minZ = Integer.MAX_VALUE;
        int maxX = Integer.MIN_VALUE, maxY = Integer.MIN_VALUE, maxZ = Integer.MIN_VALUE;

        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            int x0 = Math.max(model.boxes[i], lowX), x1 = Math.min(model.boxes[i + 3], highX);
            int y0 = Math.max(model.boxes[i + 1], lowY), y1 = Math.min(model.boxes[i + 4], highY);
            int z0 = Math.max(model.boxes[i + 2], lowZ), z1 = Math.min(model.boxes[i + 5], highZ);
            if (x0 >= x1 || y0 >= y1 || z0 >= z1) continue;

            minX = Math.min(minX, x0);
            minY = Math.min(minY, y0);
            minZ = Math.min(minZ, z0);
            maxX = Math.max(maxX, x1);
            maxY = Math.max(maxY, y1);
            maxZ = Math.max(maxZ, z1);
        }
        if (minX == Integer.MAX_VALUE) return null;

        return new Region(
            Math.floorDiv(minX, GRID),
            Math.floorDiv(minY, GRID),
            Math.floorDiv(minZ, GRID),
            Math.floorDiv(maxX - 1, GRID) + 1,
            Math.floorDiv(maxY - 1, GRID) + 1,
            Math.floorDiv(maxZ - 1, GRID) + 1);
    }

    /** Split a region in two along its longest axis, on a block boundary. */
    private static List<Region> halve(Region region) {
        int axis = 0;
        for (int candidate = 1; candidate < 3; candidate++) {
            if (region.blocks(candidate) > region.blocks(axis)) axis = candidate;
        }
        int mid = region.blocks(axis) / 2;

        List<Region> halves = new ArrayList<Region>(2);
        if (axis == 0) {
            halves.add(new Region(region.x0, region.y0, region.z0, region.x0 + mid, region.y1, region.z1));
            halves.add(new Region(region.x0 + mid, region.y0, region.z0, region.x1, region.y1, region.z1));
        } else if (axis == 1) {
            halves.add(new Region(region.x0, region.y0, region.z0, region.x1, region.y0 + mid, region.z1));
            halves.add(new Region(region.x0, region.y0 + mid, region.z0, region.x1, region.y1, region.z1));
        } else {
            halves.add(new Region(region.x0, region.y0, region.z0, region.x1, region.y1, region.z0 + mid));
            halves.add(new Region(region.x0, region.y0, region.z0 + mid, region.x1, region.y1, region.z1));
        }
        return halves;
    }

    /** Boxes overlapping {@code region}, clipped to it and made relative to its origin. */
    private static List<int[]> clipBoxes(ModelFile model, Region region) {
        int lowX = region.x0 * GRID, lowY = region.y0 * GRID, lowZ = region.z0 * GRID;
        int highX = region.x1 * GRID, highY = region.y1 * GRID, highZ = region.z1 * GRID;

        List<int[]> out = new ArrayList<int[]>();
        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            int minX = Math.max(model.boxes[i], lowX), maxX = Math.min(model.boxes[i + 3], highX);
            int minY = Math.max(model.boxes[i + 1], lowY), maxY = Math.min(model.boxes[i + 4], highY);
            int minZ = Math.max(model.boxes[i + 2], lowZ), maxZ = Math.min(model.boxes[i + 5], highZ);
            if (minX >= maxX || minY >= maxY || minZ >= maxZ) continue;

            out.add(
                new int[] { minX - lowX, minY - lowY, minZ - lowZ, maxX - lowX, maxY - lowY, maxZ - lowZ,
                    model.boxes[i + 6], model.shapeOf(i / ModelFile.STRIDE) });
        }
        return out;
    }

    /**
     * Size of the stack NBT as the network sees it.
     *
     * ByteBufUtils.writeItemStack goes through PacketBuffer.writeNBTTagCompoundToBuffer,
     * which gzips, so measuring compressed is what matches the 32k packet check.
     */
    private static int compressedSize(NBTTagCompound tag) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try {
            CompressedStreamTools.writeCompressed(tag, out);
        } catch (IOException e) {
            throw new RuntimeException("could not measure blueprint size", e);
        }
        return out.size();
    }

    private static int ceilDiv(int value, int divisor) {
        return (value + divisor - 1) / divisor;
    }

    /**
     * Serialise the {@code ItemRecipe} stack layout.
     *
     * Each entry carries the box twice: once unindexed as {@code bBox*} for the preview
     * that drives placement, and once via saveTile as {@code bBox0*} for the tile that
     * actually gets created. Both are load-bearing. Root x/y/z must stay absent, or
     * ItemRecipe treats the stack as a half-finished selection instead of a blueprint.
     *
     * A cutout's {@code pos} is computed differently here than on the place path, and the
     * difference matters. LittleTiles does its *own* per-block split when the blueprint is
     * placed, running {@code getCutoutInfoCurrent} over each fragment, so what the item must
     * carry is the **unsplit** offset relative to the clipped box. Pre-splitting it here as
     * well would apply the same shift twice and slide every wedge off its block.
     */
    private static NBTTagCompound blueprintTag(List<int[]> boxes, Block block, int meta, ModelFile model, int lowX,
        int lowY, int lowZ) {
        NBTTagCompound tag = new NBTTagCompound();
        tag.setInteger("tiles", boxes.size());

        for (int i = 0; i < boxes.size(); i++) {
            int[] b = boxes.get(i);
            LittleTileBox box = new LittleTileBox(b[0], b[1], b[2], b[3], b[4], b[5]);

            LittleTileCutoutInfo cutout = null;
            if (b[7] >= 0) {
                int[] shapes = model.shapes;
                int s = b[7];
                cutout = ShapeCatalog.cutout(
                    shapes[s + 1],
                    Orientation.idFor(java.util.Arrays.copyOfRange(shapes, s + 8, s + 17)),
                    new Vector3i(shapes[s + 5], shapes[s + 6], shapes[s + 7]),
                    new Vector3i(
                        shapes[s + 2] - lowX - b[0],
                        shapes[s + 3] - lowY - b[1],
                        shapes[s + 4] - lowZ - b[2]));
            }

            NBTTagCompound entry = new NBTTagCompound();
            box.writeToNBT("bBox", entry);
            makeTile(block, meta, b[6], box, cutout).saveTile(entry);

            tag.setTag("tile" + i, entry);
        }
        return tag;
    }
}
