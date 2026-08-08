package com.orderedset.obj2lt.mesh;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;

/**
 * A {@code .ltmesh}: a mesh already cut up per block, ready to be handed to the chunk builder.
 *
 * The converter owns the cutting. Nothing here knows how the geometry reaches the screen, and
 * nothing on the Python side knows how Minecraft submits it -- the same split that keeps
 * {@code .ltmodel} readable across LittleTiles updates.
 *
 * Positions are fixed-point because 1.7.10's NBT has no float array. {@link #fixed} is the
 * denominator, in block units.
 */
public final class MeshFile {

    public static final int VERT_STRIDE = 4;   // x, y, z, rgb

    public final String name;
    public final int sizeX, sizeY, sizeZ;
    public final int fixed;
    /** Block coordinates relative to the model's minimum corner, stride 3. */
    public final int[] blocks;
    /** Triangles owned by each block, parallel to {@link #blocks}. */
    public final int[] counts;
    /** Vertex soup in block order, stride {@link #VERT_STRIDE}, positions block-LOCAL. */
    public final int[] verts;

    private MeshFile(NBTTagCompound nbt) {
        this.name = nbt.getString("name");
        this.sizeX = nbt.getInteger("sizeX");
        this.sizeY = nbt.getInteger("sizeY");
        this.sizeZ = nbt.getInteger("sizeZ");
        this.fixed = Math.max(1, nbt.getInteger("fixed"));
        this.blocks = nbt.getIntArray("blocks");
        this.counts = nbt.getIntArray("counts");
        this.verts = nbt.getIntArray("verts");

        if (blocks.length != counts.length * 3) {
            throw new IllegalArgumentException(
                "blocks/counts mismatch: " + blocks.length + " vs " + counts.length * 3);
        }
        long expected = 0;
        for (int c : counts) expected += 3L * c;
        if (verts.length != expected * VERT_STRIDE) {
            throw new IllegalArgumentException(
                "verts length " + verts.length + " does not match " + expected + " vertices");
        }
    }

    public static MeshFile read(File file) throws IOException {
        try (InputStream in = new FileInputStream(file)) {
            return new MeshFile(CompressedStreamTools.readCompressed(in));
        }
    }

    public int blockCount() {
        return counts.length;
    }

    public int triangles() {
        int total = 0;
        for (int c : counts) total += c;
        return total;
    }

    /** The slice of {@link #verts} belonging to block {@code i}, as its own array. */
    public int[] vertsOf(int i) {
        int offset = 0;
        for (int b = 0; b < i; b++) offset += counts[b] * 3 * VERT_STRIDE;
        int length = counts[i] * 3 * VERT_STRIDE;
        int[] out = new int[length];
        System.arraycopy(verts, offset, out, 0, length);
        return out;
    }
}
