package com.orderedset.obj2lt;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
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
import com.github.bsideup.jabel.Desugar;

import cpw.mods.fml.common.registry.GameRegistry;

/**
 * {@code TileBuilder} turns the box list of a {@link ModelFile} into LittleTiles tiles.
 *
 * TileBuilder builds each tile as a LittleTiles object, and LittleTiles serialises the tile. Tile NBT written by hand
 * would be wrong after a change of the tile NBT in LittleTiles.
 */
public class TileBuilder {

    /** LittleTiles subdivisions per block. */
    public static final int GRID = LittleTile.maxPos;

    /**
     * Byte budget for the compressed stack NBT of one blueprint piece.
     *
     * {@code LittlePlacePacket.writeBytes()} of LittleTiles writes the whole blueprint stack to the packet from client
     * to server. The constructor of {@code C17PacketCustomPayload} throws "Payload may not be larger than 32k" for a
     * payload of 32767 bytes or more. Hodgepodge has a mixin for the size limit of the S3F packet from server to
     * client, and doesn't have a mixin for C17. The margin below 32767 is for the channel name, the discriminator, and
     * the other fields of the packet.
     */
    public static final int MAX_PIECE_BYTES = 28_000;

    /** Each coordinate of a fragment box is local to the block, and is from 0 to {@link #GRID}. */
    public static class BlockCell {

        public final int x, y, z;
        public final List<Fragment> fragments = new ArrayList<>();

        BlockCell(int x, int y, int z) {
            this.x = x;
            this.y = y;
            this.z = z;
        }
    }

    /**
     * Resolve the "name:meta" palette entries of a model against the block registry.
     *
     * The returned entry of an unknown or air block is null.
     */
    public static PaletteEntry[] resolvePalette(ModelFile model) {
        PaletteEntry[] out = new PaletteEntry[model.palette.length];
        for (int i = 0; i < out.length; i++) {
            String entry = model.palette[i];
            // a registry name such as minecraft:stone has a colon too
            int split = entry.lastIndexOf(':');
            int meta = 0;
            String name = entry;
            if (split > 0) {
                try {
                    meta = Integer.parseInt(entry.substring(split + 1));
                    name = entry.substring(0, split);
                } catch (NumberFormatException ignored) {
                    // the entry doesn't end in metadata, so the whole entry is the registry name
                }
            }
            Block block = Block.getBlockFromName(name);
            out[i] = isMissingOrAir(block) ? null : new PaletteEntry(block, meta);
        }
        return out;
    }

    private static boolean isMissingOrAir(Block block) {
        return block == null || block instanceof BlockAir;
    }

    /**
     * Split each box at block boundaries and group the fragments by block cell.
     *
     * A LittleTiles tile box is in coordinates local to the block of the tile. {@code LittleTilePlacementPlan} of
     * LittleTiles splits a box at block boundaries only for a blueprint.
     *
     * {@code splitByBlock()} clips the box of a sloped tile at block boundaries, and doesn't clip the cutout. The tile
     * has the part of the shape inside the tile box. When the cutout is clipped to the box, one ramp is a separate
     * wedge in each block.
     */
    public static List<BlockCell> splitByBlock(ModelFile model) {
        Map<Long, BlockCell> cells = new HashMap<Long, BlockCell>();
        List<BlockCell> ordered = new ArrayList<BlockCell>();

        for (int i = 0; i < model.boxes.length; i += ModelFile.BOX_STRIDE) {
            int minX = model.boxes[i], minY = model.boxes[i + 1], minZ = model.boxes[i + 2];
            int maxX = model.boxes[i + 3], maxY = model.boxes[i + 4], maxZ = model.boxes[i + 5];
            int rgb = model.boxes[i + ModelFile.BOX_RGB];
            int shapeOffset = model.shapeOffsetOf(i / ModelFile.BOX_STRIDE);

            for (int bx = Math.floorDiv(minX, GRID); bx <= Math.floorDiv(maxX - 1, GRID); bx++) {
                for (int by = Math.floorDiv(minY, GRID); by <= Math.floorDiv(maxY - 1, GRID); by++) {
                    for (int bz = Math.floorDiv(minZ, GRID); bz <= Math.floorDiv(maxZ - 1, GRID); bz++) {
                        LittleTileBox local = new LittleTileBox(
                            clampLow(minX, bx),
                            clampLow(minY, by),
                            clampLow(minZ, bz),
                            clampHigh(maxX, bx),
                            clampHigh(maxY, by),
                            clampHigh(maxZ, bz));

                        long key = (((long) bx & 0xFFFFF) << 40) | (((long) by & 0xFFFFF) << 20)
                            | ((long) bz & 0xFFFFF);
                        BlockCell cell = cells.get(key);
                        if (cell == null) {
                            cell = new BlockCell(bx, by, bz);
                            cells.put(key, cell);
                            ordered.add(cell);
                        }
                        cell.fragments.add(new Fragment(local, rgb, shapeOffset));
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

    public static List<LittleTile> buildTiles(BlockCell cell, Block block, ModelFile model) {
        List<LittleTile> tiles = new ArrayList<>(cell.fragments.size());
        for (Fragment fragment : cell.fragments) {
            tiles.add(
                makeTile(
                    block,
                    model.meta,
                    fragment.rgb(),
                    fragment.box(),
                    buildCutout(model, fragment, cell.x, cell.y, cell.z)));
        }
        return tiles;
    }

    /**
     * Build a tile, and cut the tile by {@code cutout} when {@code cutout} isn't null.
     *
     * @throws IllegalArgumentException when {@code box} is degenerate
     */
    public static LittleTile makeTile(Block block, int meta, int rgb, LittleTileBox box, LittleTileCutoutInfo cutout) {
        if (!box.isValidBox()) {
            throw new IllegalArgumentException("degenerate box " + box.minX + ".." + box.maxX);
        }

        LittleTile tile;
        if (isUntinted(rgb)) {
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

    private static boolean isUntinted(int rgb) {
        // LittleTileBlockColored.setColor() removes the tint for ColorUtils.WHITE
        return rgb == ModelFile.UNCOLORED || rgb == ColorUtils.WHITE;
    }

    /**
     * Build the cutout of a fragment, or return null when the box of the fragment is a plain cube.
     *
     * {@code LittleTilePlacementPlan.getCutoutInfoCurrent()} of LittleTiles computes {@code pos} the same way when
     * LittleTiles splits a blueprint:
     *
     * <pre>
     * pos += (origin - blockPos) * 16 + shapeBoxMin - fragmentBoxMin
     * </pre>
     *
     * The placement origin cancels, and {@code pos} is {@code shapeOrigin - absoluteFragmentMin}.
     */
    public static LittleTileCutoutInfo buildCutout(ModelFile model, Fragment fragment, int blockX, int blockY,
        int blockZ) {
        int shapeOffset = fragment.shapeOffset();
        if (shapeOffset == ModelFile.NO_SHAPE) return null;

        int[] shapes = model.shapes;
        int size = shapeOffset + ModelFile.SHAPE_SIZE;
        int origin = shapeOffset + ModelFile.SHAPE_ORIGIN;
        LittleTileBox box = fragment.box();
        return ShapeCatalog.makeCutout(
            shapes[shapeOffset + ModelFile.SHAPE_ID],
            Orientation.idFor(ModelFile.shapeRotation(shapes, shapeOffset)),
            new Vector3i(shapes[size], shapes[size + 1], shapes[size + 2]),
            new Vector3i(
                shapes[origin] - (blockX * GRID + box.minX),
                shapes[origin + 1] - (blockY * GRID + box.minY),
                shapes[origin + 2] - (blockZ * GRID + box.minZ)));
    }

    // ================ Blueprint items ================

    /**
     * Chop the model into blueprint pieces of at most {@code pieceBlocks} cubed.
     *
     * Pieces sort by (blockY, blockX, blockZ).
     *
     * @throws IllegalStateException when LittleTiles doesn't register {@code multiTiles}
     * @throws IllegalStateException when one block is over the tile limit or the byte limit of one blueprint
     */
    public static List<Piece> splitIntoBlueprintPieces(ModelFile model, int pieceBlocks) {
        Block block = resolveBlock(model);
        Item multiTiles = GameRegistry.findItem("littletiles", "multiTiles");
        if (multiTiles == null) {
            throw new IllegalStateException("littletiles:multiTiles is not registered");
        }

        int blocksX = blocksAcross(model.sizeX);
        int blocksY = blocksAcross(model.sizeY);
        int blocksZ = blocksAcross(model.sizeZ);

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
            Region region = shrinkToContent(model, queue.remove(queue.size() - 1));
            if (region == null) continue;

            List<Fragment> fragments = clipBoxes(model, region);
            if (fragments.isEmpty()) continue;

            NBTTagCompound tag = writeBlueprintTag(fragments, block, model, region);
            int bytes = measureCompressedSize(tag);

            boolean isOverPieceLimit = bytes > MAX_PIECE_BYTES || fragments.size() > LittleTilesConfig.maxRecipeTiles;
            if (isOverPieceLimit) {
                if (region.isSingleBlock()) {
                    throw new IllegalStateException(
                        String.format(
                            "block %d,%d,%d alone has %d tiles in %d bytes, over the limit of %d tiles or %d bytes "
                                + "for one blueprint. "
                                + "Use /ltimport place, or re-convert with a lower --quantize or higher --pitch.",
                            region.x0,
                            region.y0,
                            region.z0,
                            fragments.size(),
                            bytes,
                            LittleTilesConfig.maxRecipeTiles,
                            MAX_PIECE_BYTES));
                }
                queue.addAll(halve(region));
                continue;
            }

            ItemStack stack = new ItemStack(multiTiles);
            stack.setTagCompound(tag);
            // PlacementHelper.getPreviewTiles() of LittleTiles moves the minimum corner of the tiles to the placement
            // position, so the coordinates in the name are the block where the player places the piece
            stack.setStackDisplayName(String.format("%s %02d,%02d,%02d", model.name, region.x0, region.y0, region.z0));
            out.add(new Piece(region.x0, region.y0, region.z0, stack, bytes));
        }

        out.sort(
            Comparator.comparingInt(Piece::blockY)
                .thenComparingInt(Piece::blockX)
                .thenComparingInt(Piece::blockZ));
        return out;
    }

    public static Block resolveBlock(ModelFile model) {
        Block block = Block.getBlockFromName(model.baseBlockName);
        if (isMissingOrAir(block)) {
            // LittleTiles loads a tile of an unknown or air block as a missing-block placeholder
            throw new IllegalArgumentException("unknown or air base block: " + model.baseBlockName);
        }
        return block;
    }

    /**
     * Shrink {@code region} to the block-aligned bounds of the parts of the boxes inside {@code region}, or return null
     * when {@code region} doesn't have a box.
     */
    private static Region shrinkToContent(ModelFile model, Region region) {
        int minX = Integer.MAX_VALUE, minY = Integer.MAX_VALUE, minZ = Integer.MAX_VALUE;
        int maxX = Integer.MIN_VALUE, maxY = Integer.MIN_VALUE, maxZ = Integer.MIN_VALUE;

        for (int i = 0; i < model.boxes.length; i += ModelFile.BOX_STRIDE) {
            LittleTileBox clipped = clipToRegion(model, i, region);
            if (!clipped.isValidBox()) continue;

            minX = Math.min(minX, clipped.minX);
            minY = Math.min(minY, clipped.minY);
            minZ = Math.min(minZ, clipped.minZ);
            maxX = Math.max(maxX, clipped.maxX);
            maxY = Math.max(maxY, clipped.maxY);
            maxZ = Math.max(maxZ, clipped.maxZ);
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

    /**
     * Return the parts of the boxes inside {@code region}. The coordinates are relative to the minimum corner of the
     * region.
     */
    private static List<Fragment> clipBoxes(ModelFile model, Region region) {
        int lowX = region.x0 * GRID, lowY = region.y0 * GRID, lowZ = region.z0 * GRID;

        List<Fragment> out = new ArrayList<>();
        for (int i = 0; i < model.boxes.length; i += ModelFile.BOX_STRIDE) {
            LittleTileBox clipped = clipToRegion(model, i, region);
            if (!clipped.isValidBox()) continue;

            clipped.set(
                clipped.minX - lowX,
                clipped.minY - lowY,
                clipped.minZ - lowZ,
                clipped.maxX - lowX,
                clipped.maxY - lowY,
                clipped.maxZ - lowZ);
            out.add(
                new Fragment(
                    clipped,
                    model.boxes[i + ModelFile.BOX_RGB],
                    model.shapeOffsetOf(i / ModelFile.BOX_STRIDE)));
        }
        return out;
    }

    private static LittleTileBox clipToRegion(ModelFile model, int boxOffset, Region region) {
        int[] boxes = model.boxes;
        return new LittleTileBox(
            Math.max(boxes[boxOffset], region.x0 * GRID),
            Math.max(boxes[boxOffset + 1], region.y0 * GRID),
            Math.max(boxes[boxOffset + 2], region.z0 * GRID),
            Math.min(boxes[boxOffset + 3], region.x1 * GRID),
            Math.min(boxes[boxOffset + 4], region.y1 * GRID),
            Math.min(boxes[boxOffset + 5], region.z1 * GRID));
    }

    /**
     * Return the size of the gzip-compressed stack NBT.
     *
     * {@code ByteBufUtils.writeItemStack()} writes the stack NBT through {@code PacketBuffer}, and {@code PacketBuffer}
     * gzips the NBT.
     *
     * @throws UncheckedIOException when gzip compression fails
     */
    private static int measureCompressedSize(NBTTagCompound tag) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try {
            CompressedStreamTools.writeCompressed(tag, out);
        } catch (IOException e) {
            throw new UncheckedIOException("could not measure blueprint size", e);
        }
        return out.size();
    }

    static int blocksAcross(int units) {
        return (units + GRID - 1) / GRID;
    }

    /**
     * Serialise the {@code ItemRecipe} stack layout.
     *
     * The root tag doesn't have an {@code x} key. {@code ItemRecipe} takes a stack with {@code x} for an empty recipe.
     * A player selects an area with an empty recipe.
     *
     * {@code LittleTilePlacementPlan} of LittleTiles splits a blueprint at block boundaries, and
     * {@code getCutoutInfoCurrent()} shifts the cutout of each fragment. The cutout in the item has the offset from the
     * clipped box before the split. If this method split the cutout too, {@code getCutoutInfoCurrent()} would shift the
     * cutout a second time, and each wedge would be outside the block of the wedge.
     */
    private static NBTTagCompound writeBlueprintTag(List<Fragment> fragments, Block block, ModelFile model,
        Region region) {
        NBTTagCompound tag = new NBTTagCompound();
        tag.setInteger("tiles", fragments.size());

        for (int i = 0; i < fragments.size(); i++) {
            Fragment fragment = fragments.get(i);
            LittleTileCutoutInfo cutout = buildCutout(model, fragment, region.x0, region.y0, region.z0);

            NBTTagCompound entry = new NBTTagCompound();
            makeTile(block, model.meta, fragment.rgb(), fragment.box(), cutout).saveTile(entry);

            tag.setTag("tile" + i, entry);
        }
        return tag;
    }

    /**
     * Each fragment is the part of a model box inside one block cell or one blueprint piece.
     *
     * {@code shapeOffset} is an offset into {@link ModelFile#shapes}, or {@link ModelFile#NO_SHAPE} for a plain cube.
     */
    @Desugar
    public record Fragment(LittleTileBox box, int rgb, int shapeOffset) {}

    @Desugar
    public record PaletteEntry(Block block, int meta) {}

    @Desugar
    public record Piece(int blockX, int blockY, int blockZ, ItemStack stack, int bytes) {}

    /** Bounds in blocks. {@code x1}, {@code y1}, and {@code z1} are exclusive. */
    @Desugar
    private record Region(int x0, int y0, int z0, int x1, int y1, int z1) {

        int blocks(int axis) {
            return axis == 0 ? x1 - x0 : axis == 1 ? y1 - y0 : z1 - z0;
        }

        boolean isSingleBlock() {
            return blocks(0) == 1 && blocks(1) == 1 && blocks(2) == 1;
        }
    }
}
