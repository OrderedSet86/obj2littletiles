package com.orderedset.obj2lt;

import net.minecraftforge.common.util.ForgeDirection;

import org.joml.Vector3i;

import com.creativemd.littletiles.common.utils.LittleTileCutoutInfo;
import com.creativemd.littletiles.common.utils.LittleTileShapeMode;

/**
 * The only place that knows about {@link LittleTileShapeMode}.
 *
 * A .ltmodel carries a converter-owned shape id, not the enum ordinal, so that the file format
 * survives LittleTiles adding or reordering shapes. This maps one to the other **by name**:
 * {@code LittleTileShapeMode.valueOf} rather than a constant reference, for two reasons. A
 * renumbered enum then cannot silently change what a file means; and the six corner shapes
 * exist only from 1.6.37, so referencing them directly would stop the mod compiling against the
 * 1.6.31 artifact -- which is otherwise a complete substrate, since it already has
 * {@code LittleTileCutoutInfo}, {@code setCutoutInfo} and {@code SLOPE}.
 *
 * An id that does not resolve is a hard, named failure at read time rather than a tile quietly
 * placed as a box.
 */
public final class ShapeCatalog {

    /** Converter shape ids, indexed to match {@code obj2lt.shapes}. */
    public static final int SLOPE = 0;
    public static final int SLOPE_TRIANGLE = 1;
    public static final int SLOPE_TRIANGLE_ALT = 2;
    public static final int SLOPE_TRIANGLE_CORNER = 3;
    public static final int SLOPE_OUTER_CORNER = 4;
    public static final int SLOPE_INNER_CORNER = 5;

    /** Shape id -> LittleTileShapeMode constant name. Index is the converter id. */
    private static final String[] NAMES = { "SLOPE", "SLOPE_TRIANGLE", "SLOPE_TRIANGLE_ALT", "SLOPE_TRIANGLE_CORNER",
        "SLOPE_OUTER_CORNER", "SLOPE_INNER_CORNER" };

    private ShapeCatalog() {}

    public static boolean known(int shapeId) {
        return shapeId >= 0 && shapeId < NAMES.length;
    }

    public static String name(int shapeId) {
        return known(shapeId) ? NAMES[shapeId] : "shape#" + shapeId;
    }

    /** The enum constant for a shape id, or null when this LittleTiles build lacks it. */
    public static LittleTileShapeMode mode(int shapeId) {
        if (!known(shapeId)) return null;
        try {
            return LittleTileShapeMode.valueOf(NAMES[shapeId]);
        } catch (IllegalArgumentException absent) {
            return null;
        }
    }

    public static boolean supported(int shapeId) {
        return mode(shapeId) != null;
    }

    /**
     * Build the cutout for one tile.
     *
     * Every field is set explicitly. The no-arg {@link LittleTileCutoutInfo} constructor leaves
     * {@code type} and {@code pos} null and its {@code writeToNBT} dereferences both, so a
     * partially-filled instance is an NPE at save time rather than a visible defect.
     * {@code thickness} and {@code faceStart}/{@code faceEnd} are read only by
     * {@code createWallMesh}, i.e. PILLAR, which the converter never emits.
     *
     * @param pos offset of the shape's minimum corner from this tile's box minimum corner, in
     *            LittleTiles units. Negative whenever the shape starts before the tile does,
     *            which is the normal case for every fragment after the first.
     */
    public static LittleTileCutoutInfo cutout(int shapeId, int orientation, Vector3i size, Vector3i pos) {
        LittleTileShapeMode mode = mode(shapeId);
        if (mode == null) {
            throw new IllegalArgumentException(
                "LittleTiles build has no shape " + name(shapeId) + "; a 1.6.37+ jar is needed for the corner shapes");
        }

        LittleTileCutoutInfo info = new LittleTileCutoutInfo();
        info.type = mode;
        info.size = size;
        info.pos = pos;
        info.orientation = orientation;
        info.thickness = 0;
        info.faceStart = ForgeDirection.UNKNOWN;
        info.faceEnd = ForgeDirection.UNKNOWN;
        info.negX = false;
        info.negY = false;
        info.negZ = false;
        return info;
    }
}
