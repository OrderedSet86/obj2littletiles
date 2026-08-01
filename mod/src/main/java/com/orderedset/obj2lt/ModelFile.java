package com.orderedset.obj2lt;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;

/**
 * A .ltmodel file as produced by the Python converter: a flat list of coloured boxes in
 * LittleTiles units (1/16 block), plus the block to tint. See docs/FORMAT.md.
 */
public class ModelFile {

    public static final String EXTENSION = ".ltmodel";
    public static final int VERSION = 1;

    /** Stride of the flat box array: minX, minY, minZ, maxX, maxY, maxZ, rgb. */
    public static final int STRIDE = 7;

    /** rgb sentinel meaning "plain untinted tile". */
    public static final int UNCOLORED = -1;

    public final String name;
    public final String block;
    public final int meta;
    public final int[] boxes;
    public final int sizeX, sizeY, sizeZ;

    private ModelFile(String name, String block, int meta, int[] boxes, int sizeX, int sizeY, int sizeZ) {
        this.name = name;
        this.block = block;
        this.meta = meta;
        this.boxes = boxes;
        this.sizeX = sizeX;
        this.sizeY = sizeY;
        this.sizeZ = sizeZ;
    }

    public int count() {
        return boxes.length / STRIDE;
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
            size[0],
            size[1],
            size[2]);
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
        if (version != VERSION) {
            throw new IOException("unsupported .ltmodel version " + version + ", expected " + VERSION);
        }

        int[] boxes = nbt.getIntArray("boxes");
        if (boxes.length == 0 || boxes.length % STRIDE != 0) {
            throw new IOException("box array length " + boxes.length + " is not a positive multiple of " + STRIDE);
        }

        return new ModelFile(
            nbt.getString("name"),
            nbt.getString("block"),
            nbt.getInteger("meta"),
            boxes,
            nbt.getInteger("sizeX"),
            nbt.getInteger("sizeY"),
            nbt.getInteger("sizeZ"));
    }
}
