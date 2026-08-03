package com.orderedset.obj2lt;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.nbt.NBTTagList;

/**
 * A .ltmodel file as produced by the Python converter: a flat list of coloured boxes in
 * LittleTiles units (1/16 block), plus the block to tint. See docs/FORMAT.md.
 *
 * A v2 file may also carry a whole-block layer -- a palette of registry names and a list
 * of block cells indexing into it. Those are placed as ordinary blocks, which is both far
 * cheaper than tiles and what a model voxelized at one block per cell wants anyway.
 *
 * A v3 file may also carry a shape layer: a box named by a shape record is carved into a slope
 * rather than left a full cube. The shape's own extent is carried separately from the box,
 * because one logical ramp spans many blocks while costing a tile only in the cells its surface
 * actually crosses.
 */
public class ModelFile {

    public static final String EXTENSION = ".ltmodel";
    public static final int VERSION = 3;

    /** Stride of the flat box array: minX, minY, minZ, maxX, maxY, maxZ, rgb. */
    public static final int STRIDE = 7;

    /** Stride of the flat block array: x, y, z, paletteIndex -- in BLOCK units. */
    public static final int BLOCK_STRIDE = 4;

    /**
     * Stride of the flat shape array:
     * boxIndex, shapeId, originX, originY, originZ, sizeX, sizeY, sizeZ, then a row-major 3x3
     * rotation. See docs/FORMAT.md.
     */
    public static final int SHAPE_STRIDE = 17;

    /** rgb sentinel meaning "plain untinted tile". */
    public static final int UNCOLORED = -1;

    public final String name;
    public final String block;
    public final int meta;
    public final int[] boxes;
    /** Registry names with metadata, "minecraft:wool:14". Empty for a v1 file. */
    public final String[] palette;
    /** x, y, z, paletteIndex per entry, in block units. Empty for a v1 file. */
    public final int[] blocks;
    /** Shape records, SHAPE_STRIDE ints each. Empty unless the model has slopes. */
    public final int[] shapes;
    /** Box index -> offset into {@link #shapes}, or -1. Built once so lookup is O(1). */
    private final int[] boxToShape;
    public final int sizeX, sizeY, sizeZ;

    private ModelFile(String name, String block, int meta, int[] boxes, String[] palette, int[] blocks, int[] shapes,
        int sizeX, int sizeY, int sizeZ) {
        this.name = name;
        this.block = block;
        this.meta = meta;
        this.boxes = boxes;
        this.palette = palette;
        this.blocks = blocks;
        this.shapes = shapes;
        this.sizeX = sizeX;
        this.sizeY = sizeY;
        this.sizeZ = sizeZ;

        this.boxToShape = new int[boxes.length / STRIDE];
        java.util.Arrays.fill(this.boxToShape, -1);
        for (int i = 0; i < shapes.length; i += SHAPE_STRIDE) this.boxToShape[shapes[i]] = i;
    }

    public int count() {
        return boxes.length / STRIDE;
    }

    public int blockCount() {
        return blocks.length / BLOCK_STRIDE;
    }

    public int shapeCount() {
        return shapes.length / SHAPE_STRIDE;
    }

    /** Offset into {@link #shapes} for the given box, or -1 when that box is a plain cube. */
    public int shapeOf(int boxIndex) {
        return boxToShape[boxIndex];
    }

    /** A copy of this model turned by whole quarter turns. */
    public ModelFile rotated(Rotation rotation) {
        if (rotation.isIdentity()) return this;

        int[] size = rotation.applyToSize(sizeX, sizeY, sizeZ);
        return new ModelFile(
            name,
            block,
            meta,
            rotation.apply(boxes, sizeX, sizeY, sizeZ),
            palette,
            rotation.applyToBlocks(blocks, blocksAcross(sizeX), blocksAcross(sizeY), blocksAcross(sizeZ)),
            rotation.applyToShapes(shapes, sizeX, sizeY, sizeZ),
            size[0],
            size[1],
            size[2]);
    }

    /** Model extent in whole blocks, rounded up: a box may stop part-way through one. */
    private static int blocksAcross(int units) {
        return (units + TileBuilder.GRID - 1) / TileBuilder.GRID;
    }

    public static List<String> list() {
        List<String> names = new ArrayList<String>();
        File[] files = Obj2LT.modelDir.listFiles();
        if (files == null) return names;
        for (File file : files) {
            String fileName = file.getName();
            if (file.isFile() && fileName.endsWith(EXTENSION)) {
                names.add(fileName.substring(0, fileName.length() - EXTENSION.length()));
            }
        }
        return names;
    }

    public static ModelFile read(String name) throws IOException {
        // Reject path separators so a command argument can't escape the config directory.
        if (name.contains("/") || name.contains("\\") || name.contains("..")) {
            throw new IOException("invalid model name: " + name);
        }

        File file = new File(Obj2LT.modelDir, name.endsWith(EXTENSION) ? name : name + EXTENSION);
        if (!file.isFile()) {
            throw new IOException("no such model: " + file.getName());
        }

        NBTTagCompound nbt;
        InputStream stream = new FileInputStream(file);
        try {
            nbt = CompressedStreamTools.readCompressed(stream);
        } finally {
            stream.close();
        }

        int version = nbt.getInteger("version");
        if (version < 1 || version > VERSION) {
            throw new IOException("unsupported .ltmodel version " + version + ", expected 1 to " + VERSION);
        }

        int[] boxes = nbt.getIntArray("boxes");
        if (boxes.length % STRIDE != 0) {
            throw new IOException("box array length " + boxes.length + " is not a multiple of " + STRIDE);
        }

        int[] blocks = nbt.getIntArray("blocks");
        if (blocks.length % BLOCK_STRIDE != 0) {
            throw new IOException("block array length " + blocks.length + " is not a multiple of " + BLOCK_STRIDE);
        }
        if (boxes.length == 0 && blocks.length == 0) {
            throw new IOException("model has neither tiles nor blocks");
        }

        NBTTagList paletteTag = nbt.getTagList("palette", 8); // 8 = TAG_String
        String[] palette = new String[paletteTag.tagCount()];
        for (int i = 0; i < palette.length; i++) palette[i] = paletteTag.getStringTagAt(i);
        for (int i = 3; i < blocks.length; i += BLOCK_STRIDE) {
            if (blocks[i] < 0 || blocks[i] >= palette.length) {
                throw new IOException("block references palette index " + blocks[i] + " of " + palette.length);
            }
        }

        int[] shapes = nbt.getIntArray("shapes");
        validateShapes(shapes, boxes);

        return new ModelFile(
            nbt.getString("name"),
            nbt.getString("block"),
            nbt.getInteger("meta"),
            boxes,
            palette,
            blocks,
            shapes,
            nbt.getInteger("sizeX"),
            nbt.getInteger("sizeY"),
            nbt.getInteger("sizeZ"));
    }

    /**
     * Reject a malformed shape layer outright rather than placing part of it.
     *
     * Every one of these failures would otherwise be silent and visual: a slope facing the
     * wrong way, a wedge smaller than the box it is selected by, a corner shape quietly
     * dropped because this LittleTiles build predates it. None of them throws on its own, and
     * none is obvious in a 250k-tile build, so they are all fatal here where the message can
     * name the offending record.
     */
    private static void validateShapes(int[] shapes, int[] boxes) throws IOException {
        if (shapes.length % SHAPE_STRIDE != 0) {
            throw new IOException("shape array length " + shapes.length + " is not a multiple of " + SHAPE_STRIDE);
        }

        int boxCount = boxes.length / STRIDE;
        boolean[] claimed = new boolean[boxCount];

        for (int i = 0; i < shapes.length; i += SHAPE_STRIDE) {
            int record = i / SHAPE_STRIDE;
            int boxIndex = shapes[i];
            if (boxIndex < 0 || boxIndex >= boxCount) {
                throw new IOException("shape " + record + " references box " + boxIndex + " of " + boxCount);
            }
            if (claimed[boxIndex]) {
                throw new IOException("box " + boxIndex + " is claimed by more than one shape");
            }
            claimed[boxIndex] = true;

            int shapeId = shapes[i + 1];
            if (!ShapeCatalog.supported(shapeId)) {
                throw new IOException(
                    "shape " + record
                        + " needs "
                        + ShapeCatalog.name(shapeId)
                        + ", which this LittleTiles build does not have");
            }

            int[] rotation = new int[9];
            System.arraycopy(shapes, i + 8, rotation, 0, 9);
            if (!Orientation.isProperRotation(rotation)) {
                throw new IOException(
                    "shape " + record
                        + " has a rotation that is not one of the 24 cube orientations"
                        + " (determinant "
                        + Orientation.determinant(rotation)
                        + ")");
            }
            if (Orientation.idFor(rotation) < 0) {
                throw new IOException("shape " + record + " has an unrecognised rotation");
            }

            for (int axis = 0; axis < 3; axis++) {
                int origin = shapes[i + 2 + axis], extent = shapes[i + 5 + axis];
                if (extent <= 0) {
                    throw new IOException("shape " + record + " has extent " + extent + " on axis " + axis);
                }
                // The box only clips the shape, so a box reaching outside the shape's extent
                // renders a smaller wedge than the collision and selection box it came with.
                int boxMin = boxes[boxIndex * STRIDE + axis], boxMax = boxes[boxIndex * STRIDE + 3 + axis];
                if (boxMin < origin || boxMax > origin + extent) {
                    throw new IOException(
                        "shape " + record
                            + " box axis "
                            + axis
                            + " ["
                            + boxMin
                            + ","
                            + boxMax
                            + ") escapes the shape extent ["
                            + origin
                            + ","
                            + (origin + extent)
                            + ")");
                }
            }
        }
    }
}
