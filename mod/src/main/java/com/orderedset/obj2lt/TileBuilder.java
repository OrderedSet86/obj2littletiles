package com.orderedset.obj2lt;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import net.minecraft.block.Block;
import net.minecraft.block.BlockAir;
import net.minecraft.item.Item;
import net.minecraft.item.ItemStack;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.util.Vec3;

import com.creativemd.creativecore.common.utils.ColorUtils;
import com.creativemd.littletiles.common.utils.LittleTile;
import com.creativemd.littletiles.common.utils.LittleTileBlock;
import com.creativemd.littletiles.common.utils.LittleTileBlockColored;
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

    /** A model's boxes grouped by the block cell they belong to, in local 0..16 coords. */
    public static class BlockCell {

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

    /**
     * Split every box at block boundaries and group the fragments by block cell.
     *
     * The direct-placement path stores boxes in coordinates local to their block, so the
     * splitting LittleTiles would do at blueprint-placement time has to happen here.
     */
    public static List<BlockCell> splitByBlock(ModelFile model) {
        Map<Long, BlockCell> cells = new HashMap<Long, BlockCell>();
        List<BlockCell> ordered = new ArrayList<BlockCell>();

        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            int minX = model.boxes[i], minY = model.boxes[i + 1], minZ = model.boxes[i + 2];
            int maxX = model.boxes[i + 3], maxY = model.boxes[i + 4], maxZ = model.boxes[i + 5];
            int rgb = model.boxes[i + 6];

            for (int bx = Math.floorDiv(minX, GRID); bx <= Math.floorDiv(maxX - 1, GRID); bx++) {
                for (int by = Math.floorDiv(minY, GRID); by <= Math.floorDiv(maxY - 1, GRID); by++) {
                    for (int bz = Math.floorDiv(minZ, GRID); bz <= Math.floorDiv(maxZ - 1, GRID); bz++) {
                        int[] local = new int[] { clampLow(minX, bx), clampLow(minY, by), clampLow(minZ, bz),
                            clampHigh(maxX, bx), clampHigh(maxY, by), clampHigh(maxZ, bz), rgb };

                        long key = (((long) bx & 0xFFFFF) << 40) | (((long) by & 0xFFFFF) << 20) | ((long) bz
                            & 0xFFFFF);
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
        return tile;
    }

    public static ArrayList<LittleTile> tilesFor(BlockCell cell, Block block, int meta) {
        ArrayList<LittleTile> tiles = new ArrayList<LittleTile>(cell.boxes.size());
        for (int[] b : cell.boxes) {
            tiles.add(makeTile(block, meta, b[6], new LittleTileBox(b[0], b[1], b[2], b[3], b[4], b[5])));
        }
        return tiles;
    }

    // ================ Blueprint items ================

    /** One blueprint piece: a placeable {@code littletiles:multiTiles} stack. */
    public static class Piece {

        public final int blockX, blockY, blockZ;
        public final ItemStack stack;
        public final int tiles;

        Piece(int blockX, int blockY, int blockZ, ItemStack stack, int tiles) {
            this.blockX = blockX;
            this.blockY = blockY;
            this.blockZ = blockZ;
            this.stack = stack;
            this.tiles = tiles;
        }
    }

    /**
     * Chop the model into blueprint pieces of at most {@code pieceBlocks} cubed.
     *
     * Boxes are clipped to piece bounds and re-expressed relative to the piece origin, so
     * every coordinate stays inside {@link #MAX_PIECE_UNITS}.
     */
    public static List<Piece> blueprintPieces(ModelFile model, int pieceBlocks) {
        int span = pieceBlocks * GRID;
        if (span > MAX_PIECE_UNITS) {
            throw new IllegalArgumentException(
                "piece size " + pieceBlocks + " blocks exceeds the " + (MAX_PIECE_UNITS / GRID)
                    + "-block limit imposed by PlacementHelper's byte truncation");
        }

        Block block = resolveBlock(model);
        Item multiTiles = GameRegistry.findItem("littletiles", "multiTiles");
        if (multiTiles == null) {
            throw new IllegalStateException("littletiles:multiTiles is not registered");
        }

        Map<Long, List<int[]>> pieces = new HashMap<Long, List<int[]>>();
        List<long[]> ordered = new ArrayList<long[]>();

        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            int minX = model.boxes[i], minY = model.boxes[i + 1], minZ = model.boxes[i + 2];
            int maxX = model.boxes[i + 3], maxY = model.boxes[i + 4], maxZ = model.boxes[i + 5];
            int rgb = model.boxes[i + 6];

            for (int px = minX / span; px <= (maxX - 1) / span; px++) {
                for (int py = minY / span; py <= (maxY - 1) / span; py++) {
                    for (int pz = minZ / span; pz <= (maxZ - 1) / span; pz++) {
                        int[] clipped = new int[] { Math.max(minX - px * span, 0), Math.max(minY - py * span, 0),
                            Math.max(minZ - pz * span, 0), Math.min(maxX - px * span, span),
                            Math.min(maxY - py * span, span), Math.min(maxZ - pz * span, span), rgb };

                        long key = (((long) px & 0xFFFFF) << 40) | (((long) py & 0xFFFFF) << 20) | ((long) pz
                            & 0xFFFFF);
                        List<int[]> bucket = pieces.get(key);
                        if (bucket == null) {
                            bucket = new ArrayList<int[]>();
                            pieces.put(key, bucket);
                            ordered.add(new long[] { key, px, py, pz });
                        }
                        bucket.add(clipped);
                    }
                }
            }
        }

        List<Piece> out = new ArrayList<Piece>(ordered.size());
        for (long[] entry : ordered) {
            List<int[]> boxes = pieces.get(entry[0]);
            ItemStack stack = new ItemStack(multiTiles);
            stack.setTagCompound(blueprintTag(boxes, block, model.meta));

            int px = (int) entry[1], py = (int) entry[2], pz = (int) entry[3];
            stack.setStackDisplayName(
                String.format("%s %02d,%02d,%02d", model.name, px * pieceBlocks, py * pieceBlocks, pz * pieceBlocks));
            out.add(new Piece(px * pieceBlocks, py * pieceBlocks, pz * pieceBlocks, stack, boxes.size()));
        }
        return out;
    }

    /**
     * Serialise the {@code ItemRecipe} stack layout.
     *
     * Each entry carries the box twice: once unindexed as {@code bBox*} for the preview
     * that drives placement, and once via saveTile as {@code bBox0*} for the tile that
     * actually gets created. Both are load-bearing. Root x/y/z must stay absent, or
     * ItemRecipe treats the stack as a half-finished selection instead of a blueprint.
     */
    private static NBTTagCompound blueprintTag(List<int[]> boxes, Block block, int meta) {
        NBTTagCompound tag = new NBTTagCompound();
        tag.setInteger("tiles", boxes.size());

        for (int i = 0; i < boxes.size(); i++) {
            int[] b = boxes.get(i);
            LittleTileBox box = new LittleTileBox(b[0], b[1], b[2], b[3], b[4], b[5]);

            NBTTagCompound entry = new NBTTagCompound();
            box.writeToNBT("bBox", entry);
            makeTile(block, meta, b[6], box).saveTile(entry);

            tag.setTag("tile" + i, entry);
        }
        return tag;
    }
}
