package com.orderedset.obj2lt;

import org.joml.Vector3i;

import com.creativemd.littletiles.common.utils.LittleTileCutoutInfo;
import com.creativemd.littletiles.common.utils.LittleTileShapeMode;

/**
 * {@code ShapeCatalog} maps the shape id of a .ltmodel file to a {@link LittleTileShapeMode} constant, so a .ltmodel
 * file doesn't depend on the order of the LittleTiles enum.
 */
public final class ShapeCatalog {

    /** {@code MODES[shapeId]} is the constant of a shape id of the Python module {@code obj2lt.shapes}. */
    private static final LittleTileShapeMode[] MODES = { LittleTileShapeMode.SLOPE, LittleTileShapeMode.SLOPE_TRIANGLE,
        LittleTileShapeMode.SLOPE_TRIANGLE_ALT, LittleTileShapeMode.SLOPE_TRIANGLE_CORNER,
        LittleTileShapeMode.SLOPE_OUTER_CORNER, LittleTileShapeMode.SLOPE_INNER_CORNER };

    private ShapeCatalog() {}

    /**
     * Build the cutout for one tile.
     *
     * @param pos offset in LittleTiles units of the minimum corner of the shape from the minimum corner of the tile
     *            box. The offset is negative when the shape starts before the tile.
     * @throws IllegalArgumentException when {@code shapeId} is unknown
     */
    public static LittleTileCutoutInfo makeCutout(int shapeId, int orientation, Vector3i size, Vector3i pos) {
        if (!isKnown(shapeId)) {
            throw new IllegalArgumentException(
                "unknown shape id " + shapeId + " (expected a shape id from 0 to " + (MODES.length - 1) + ")");
        }

        // LittleTileCutoutInfo() leaves type and pos null, and writeToNBT() throws a NullPointerException on either
        LittleTileCutoutInfo cutout = new LittleTileCutoutInfo();
        cutout.type = MODES[shapeId];
        cutout.size = size;
        cutout.pos = pos;
        cutout.orientation = orientation;
        return cutout;
    }

    public static boolean isKnown(int shapeId) {
        return shapeId >= 0 && shapeId < MODES.length;
    }

    public static String name(int shapeId) {
        return isKnown(shapeId) ? MODES[shapeId].name() : "shape#" + shapeId;
    }
}
