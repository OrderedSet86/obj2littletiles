package com.orderedset.obj2lt;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.LinkedHashMap;
import java.util.Map;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.nbt.NBTTagList;

/**
 * {@code SchematicFile} builds a {@code .schematic} file for Schematica without a dependency on Schematica.
 *
 * Block ids differ between worlds, so Schematica looks up each id of a file in {@code SchematicaMapping}, and gets the
 * block by name. The ids don't have to be the ids of this world. {@code SchematicFile} numbers the blocks from 1 in the
 * order of use, so the ids fit the 12 bits that each version of Schematica reads. A GTNH id can be over 4095, and only
 * newer versions of Schematica read the wider layout of such an id.
 */
public class SchematicFile {

    public static final String EXTENSION = ".schematic";
    /** The world height of 1.7.10. */
    public static final int MAX_HEIGHT = 256;
    static final int MAX_BLOCK_ID = 0xFFF;

    /** The largest array that a JVM allocates is a few entries under {@code Integer.MAX_VALUE}. */
    private static final long MAX_VOLUME = Integer.MAX_VALUE - 8;

    private final int width, height, length;
    private final byte[] blocks;
    private final byte[] metadata;
    /** Bits 8 to 11 of each id, two ids to a byte. Null until an id is over 255. */
    private byte[] highIds;
    /** Bits 8 to 15 of each metadata value. Null until a value is over 255. */
    private byte[] highMetadata;
    private final Map<String, Integer> idsByName = new LinkedHashMap<>();
    private final NBTTagList tileEntities = new NBTTagList();

    /**
     * Width, height, and length are the X, Y, and Z sizes in blocks.
     *
     * @throws IllegalArgumentException when the format, the world height, or the free memory is too small for the size
     */
    public SchematicFile(int width, int height, int length) {
        String size = width + "x" + height + "x" + length + " blocks";
        if (width < 1 || height < 1 || length < 1) throw new IllegalArgumentException("empty model: " + size);
        if (height > MAX_HEIGHT) {
            throw new IllegalArgumentException(size + " is over the world height of " + MAX_HEIGHT);
        }
        if (width > Short.MAX_VALUE || length > Short.MAX_VALUE || (long) width * height * length > MAX_VOLUME) {
            throw new IllegalArgumentException(
                size + " is too large for a schematic, which holds "
                    + Short.MAX_VALUE
                    + " blocks a side and "
                    + MAX_VOLUME
                    + " blocks in total");
        }

        this.width = width;
        this.height = height;
        this.length = length;
        try {
            blocks = new byte[width * height * length];
            metadata = new byte[blocks.length];
        } catch (OutOfMemoryError e) {
            // CommandLTImport doesn't catch an Error, and an Error in a command stops the server
            throw new IllegalArgumentException("not enough free memory for a schematic of " + size, e);
        }
    }

    /**
     * @throws IllegalArgumentException when the position is outside the schematic
     * @throws IllegalArgumentException when the schematic has more than {@link #MAX_BLOCK_ID} distinct blocks
     */
    public void setBlock(int x, int y, int z, String name, int meta) {
        int index = index(x, y, z);
        Integer id = idsByName.get(name);
        if (id == null) {
            id = idsByName.size() + 1;
            if (id > MAX_BLOCK_ID) throw new IllegalArgumentException("more than " + MAX_BLOCK_ID + " distinct blocks");
            idsByName.put(name, id);
        }

        blocks[index] = (byte) (int) id;
        if (id > 0xFF && highIds == null) highIds = new byte[(blocks.length + 1) / 2];
        if (highIds != null) {
            int shift = (index & 1) == 0 ? 4 : 0;
            highIds[index >> 1] = (byte) (highIds[index >> 1] & ~(0xF << shift) | id >> 8 << shift);
        }

        metadata[index] = (byte) meta;
        if (meta >> 8 != 0 && highMetadata == null) highMetadata = new byte[blocks.length];
        if (highMetadata != null) highMetadata[index] = (byte) (meta >> 8);
    }

    public boolean isAir(int x, int y, int z) {
        int index = index(x, y, z);
        return blocks[index] == 0
            && (highIds == null || (highIds[index >> 1] >> ((index & 1) == 0 ? 4 : 0) & 0xF) == 0);
    }

    private int index(int x, int y, int z) {
        if (x < 0 || y < 0 || z < 0 || x >= width || y >= height || z >= length) {
            throw new IllegalArgumentException("block " + x + "," + y + "," + z + " is outside the size of the model");
        }
        return x + (y * length + z) * width;
    }

    /** The {@code x}, {@code y}, and {@code z} of the tag are relative to the minimum corner of the schematic. */
    public void addTileEntity(NBTTagCompound tag) {
        tileEntities.appendTag(tag);
    }

    NBTTagCompound toNBT() {
        NBTTagCompound root = new NBTTagCompound();
        root.setString("Materials", "Alpha");
        root.setShort("Width", (short) width);
        root.setShort("Height", (short) height);
        root.setShort("Length", (short) length);
        root.setByteArray("Blocks", blocks);
        root.setByteArray("Data", metadata);
        if (highIds != null) root.setByteArray("AddBlocks", highIds);
        if (highMetadata != null) root.setByteArray("SchematicaDataHigh", highMetadata);

        NBTTagCompound mapping = new NBTTagCompound();
        mapping.setShort("minecraft:air", (short) 0);
        for (Map.Entry<String, Integer> entry : idsByName.entrySet()) {
            mapping.setShort(
                entry.getKey(),
                entry.getValue()
                    .shortValue());
        }
        root.setTag("SchematicaMapping", mapping);
        root.setTag("TileEntities", tileEntities);
        root.setTag("Entities", new NBTTagList());
        return root;
    }

    /** @throws java.nio.file.FileAlreadyExistsException when {@code file} exists */
    public void write(Path file) throws IOException {
        OutputStream stream = Files.newOutputStream(file, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
        try {
            // writeCompressed() closes the stream
            CompressedStreamTools.writeCompressed(toNBT(), stream);
        } catch (IOException e) {
            Files.deleteIfExists(file);
            throw e;
        }
    }
}
