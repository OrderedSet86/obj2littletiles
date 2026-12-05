package com.orderedset.obj2lt;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.nbt.NBTTagList;
import net.minecraftforge.common.util.Constants;

import com.creativemd.littletiles.common.utils.small.LittleTileBox;

/**
 * {@code ModelFile} reads a .ltmodel file of the Python converter. The format is in docs/FORMAT.md.
 *
 * A file has a list of boxes in LittleTiles units of 1/16 block, and the name of the block to tint. A v2 file can also
 * have a palette of registry names and a list of block cells. A v3 file can also have a list of shape records, and the
 * box of each shape record is a slope. A shape record has an origin and a size apart from the box, because one ramp
 * spans many blocks, and the converter writes a box only in the cells that the surface of the ramp crosses.
 */
public class ModelFile {

    public static final String EXTENSION = ".ltmodel";
    public static final int VERSION = 3;

    /** Each box is minX, minY, minZ, maxX, maxY, maxZ, and rgb. */
    public static final int BOX_STRIDE = 7;
    public static final int BOX_RGB = 6;

    /** Each block cell is x, y, and z in blocks, and paletteIndex. */
    public static final int BLOCK_STRIDE = 4;
    public static final int BLOCK_PALETTE_INDEX = 3;

    /**
     * Each shape record is boxIndex, shapeId, originX, originY, originZ, sizeX, sizeY, and sizeZ, then a row-major 3x3
     * rotation.
     */
    public static final int SHAPE_STRIDE = 17;
    public static final int SHAPE_ID = 1;
    public static final int SHAPE_ORIGIN = 2;
    public static final int SHAPE_SIZE = 5;
    public static final int SHAPE_ROTATION = 8;
    public static final int NO_SHAPE = -1;

    /** The rgb of a tile without a tint. */
    public static final int UNCOLORED = -1;

    public final String name;
    public final String baseBlockName;
    public final int meta;
    public final int[] boxes;
    /** Registry names with metadata, such as {@code minecraft:wool:14}. A v1 file has an empty palette. */
    public final String[] palette;
    /** A v1 file doesn't have block cells. */
    public final int[] blockCells;
    /** Records of {@link #SHAPE_STRIDE} ints. A model without slopes doesn't have shape records. */
    public final int[] shapes;
    private final int[] shapeOffsetByBox;
    public final int sizeX, sizeY, sizeZ;

    private ModelFile(String name, String baseBlockName, int meta, int[] boxes, String[] palette, int[] blockCells,
        int[] shapes, int sizeX, int sizeY, int sizeZ) {
        this.name = name;
        this.baseBlockName = baseBlockName;
        this.meta = meta;
        this.boxes = boxes;
        this.palette = palette;
        this.blockCells = blockCells;
        this.shapes = shapes;
        this.sizeX = sizeX;
        this.sizeY = sizeY;
        this.sizeZ = sizeZ;

        this.shapeOffsetByBox = new int[boxes.length / BOX_STRIDE];
        Arrays.fill(this.shapeOffsetByBox, NO_SHAPE);
        for (int i = 0; i < shapes.length; i += SHAPE_STRIDE) this.shapeOffsetByBox[shapes[i]] = i;
    }

    public int boxCount() {
        return boxes.length / BOX_STRIDE;
    }

    public int blockCount() {
        return blockCells.length / BLOCK_STRIDE;
    }

    public int shapeCount() {
        return shapes.length / SHAPE_STRIDE;
    }

    public int shapeOffsetOf(int boxIndex) {
        return shapeOffsetByBox[boxIndex];
    }

    public LittleTileBox getBox(int boxOffset) {
        return new LittleTileBox(
            boxes[boxOffset],
            boxes[boxOffset + 1],
            boxes[boxOffset + 2],
            boxes[boxOffset + 3],
            boxes[boxOffset + 4],
            boxes[boxOffset + 5]);
    }

    public ModelFile rotated(Rotation rotation) {
        if (rotation.isIdentity()) return this;

        int[] extent = { sizeX, sizeY, sizeZ };
        int[] blockExtent = { TileBuilder.blocksAcross(sizeX), TileBuilder.blocksAcross(sizeY),
            TileBuilder.blocksAcross(sizeZ) };
        int[] turnedExtent = rotation.applyToSize(extent);
        return new ModelFile(
            name,
            baseBlockName,
            meta,
            rotation.applyToBoxes(boxes, extent),
            palette,
            rotation.applyToBlocks(blockCells, blockExtent),
            rotation.applyToShapes(shapes, extent),
            turnedExtent[0],
            turnedExtent[1],
            turnedExtent[2]);
    }

    public static List<String> listNames() throws IOException {
        List<String> names = new ArrayList<>();
        try (DirectoryStream<Path> files = Files.newDirectoryStream(Obj2LT.modelDir, "*" + EXTENSION)) {
            for (Path file : files) {
                if (!Files.isRegularFile(file)) continue;
                String fileName = file.getFileName()
                    .toString();
                names.add(fileName.substring(0, fileName.length() - EXTENSION.length()));
            }
        }
        return names;
    }

    public static ModelFile read(String name) throws IOException {
        final NBTTagCompound root;
        try (InputStream stream = Files.newInputStream(Obj2LT.findModelDirFile(name, EXTENSION, "model"))) {
            root = CompressedStreamTools.readCompressed(stream);
        }

        int version = root.getInteger("version");
        if (version < 1 || version > VERSION) {
            throw new IOException("unsupported .ltmodel version " + version + ", expected 1 to " + VERSION);
        }

        int[] boxes = root.getIntArray("boxes");
        if (boxes.length % BOX_STRIDE != 0) {
            throw new IOException("box array length " + boxes.length + " is not a multiple of " + BOX_STRIDE);
        }

        int[] blockCells = root.getIntArray("blocks");
        if (blockCells.length % BLOCK_STRIDE != 0) {
            throw new IOException("block array length " + blockCells.length + " is not a multiple of " + BLOCK_STRIDE);
        }
        if (boxes.length == 0 && blockCells.length == 0) {
            throw new IOException("model has neither tiles nor blocks");
        }

        NBTTagList paletteTag = root.getTagList("palette", Constants.NBT.TAG_STRING);
        String[] palette = new String[paletteTag.tagCount()];
        for (int i = 0; i < palette.length; i++) palette[i] = paletteTag.getStringTagAt(i);
        for (int i = BLOCK_PALETTE_INDEX; i < blockCells.length; i += BLOCK_STRIDE) {
            if (blockCells[i] < 0 || blockCells[i] >= palette.length) {
                throw new IOException("block references palette index " + blockCells[i] + " of " + palette.length);
            }
        }

        int[] shapes = root.getIntArray("shapes");
        validateShapes(shapes, boxes);

        return new ModelFile(
            root.getString("name"),
            root.getString("block"),
            root.getInteger("meta"),
            boxes,
            palette,
            blockCells,
            shapes,
            root.getInteger("sizeX"),
            root.getInteger("sizeY"),
            root.getInteger("sizeZ"));
    }

    /**
     * A slope turned the wrong way and a wedge smaller than the box of the shape record are placed without an error.
     * Each message here has the number of the record.
     */
    private static void validateShapes(int[] shapes, int[] boxes) throws IOException {
        if (shapes.length % SHAPE_STRIDE != 0) {
            throw new IOException("shape array length " + shapes.length + " is not a multiple of " + SHAPE_STRIDE);
        }

        int boxCount = boxes.length / BOX_STRIDE;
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

            int shapeId = shapes[i + SHAPE_ID];
            if (!ShapeCatalog.isKnown(shapeId)) {
                throw new IOException("shape " + record + " has unknown " + ShapeCatalog.name(shapeId));
            }

            int[] rotation = shapeRotation(shapes, i);
            if (!Orientation.isProperRotation(rotation)) {
                throw new IOException(
                    "shape " + record
                        + " has a rotation matrix that is not a proper rotation"
                        + " (determinant "
                        + Orientation.determinant(rotation)
                        + ")");
            }

            for (int axis = 0; axis < 3; axis++) {
                int origin = shapes[i + SHAPE_ORIGIN + axis], extent = shapes[i + SHAPE_SIZE + axis];
                if (extent <= 0) {
                    throw new IOException("shape " + record + " has extent " + extent + " on axis " + axis);
                }
                // The shape is clipped to the box. LittleTiles renders a box that reaches past the extent of the shape
                // as a wedge smaller than the collision and selection box of the tile.
                int boxMin = boxes[boxIndex * BOX_STRIDE + axis], boxMax = boxes[boxIndex * BOX_STRIDE + 3 + axis];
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

    public static int[] shapeRotation(int[] shapes, int shapeOffset) {
        return Arrays.copyOfRange(shapes, shapeOffset + SHAPE_ROTATION, shapeOffset + SHAPE_STRIDE);
    }
}
