package com.orderedset.obj2lt;

import java.util.Arrays;

/**
 * {@code Rotation} turns the boxes, block cells, and shapes of a model by whole quarter turns about X, Y, and Z.
 *
 * LittleTiles boxes are axis-aligned integers on the 1/16 grid. A quarter turn maps the grid onto the grid, and code
 * that turns by another angle would have to voxelize the model again.
 */
public class Rotation {

    private final int turnsX, turnsY, turnsZ;

    private Rotation(int turnsX, int turnsY, int turnsZ) {
        this.turnsX = turnsX;
        this.turnsY = turnsY;
        this.turnsZ = turnsZ;
    }

    public static final Rotation NONE = new Rotation(0, 0, 0);

    /** @throws IllegalArgumentException when an angle isn't a multiple of 90 */
    public static Rotation ofDegrees(int degreesX, int degreesY, int degreesZ) {
        return new Rotation(
            toQuarterTurns(degreesX, "rx"),
            toQuarterTurns(degreesY, "ry"),
            toQuarterTurns(degreesZ, "rz"));
    }

    public static Rotation snappedToQuarterTurns(double degreesX, double degreesY, double degreesZ) {
        return new Rotation(snapToQuarterTurns(degreesX), snapToQuarterTurns(degreesY), snapToQuarterTurns(degreesZ));
    }

    public static double largestSnapErrorDegrees(double degreesX, double degreesY, double degreesZ) {
        return Math.max(snapErrorDegrees(degreesX), Math.max(snapErrorDegrees(degreesY), snapErrorDegrees(degreesZ)));
    }

    private static double snapErrorDegrees(double degrees) {
        return Math.abs(degrees - Math.round(degrees / 90.0) * 90.0);
    }

    private static int snapToQuarterTurns(double degrees) {
        return (int) Math.floorMod(Math.round(degrees / 90.0), 4L);
    }

    /** @throws IllegalArgumentException when {@code degrees} isn't a multiple of 90 */
    private static int toQuarterTurns(int degrees, String name) {
        if (degrees % 90 != 0) {
            throw new IllegalArgumentException(name + " must be a multiple of 90, got " + degrees);
        }
        return Math.floorMod(degrees / 90, 4);
    }

    /**
     * Return the turn about Y for a player with the yaw {@code playerYaw} to see the north (-Z) side of the model.
     *
     * When the pitch is 0, {@code EntityLivingBase.getLook()} returns {@code (-sin yaw, 0, cos yaw)}, so a player at
     * yaw 0 looks along +Z. The model stands in front of the player. The +Z side of the model points along the look
     * vector, so the turn of the model equals the yaw of the player. {@code rotateY()} turns +Z to +X, a turn of -90
     * degrees in the yaw convention, so the count of quarter turns is negated.
     */
    public static Rotation yawFacingPlayer(float playerYaw) {
        int quarters = Math.floorMod(Math.round(playerYaw / 90.0f), 4);
        return new Rotation(0, (4 - quarters) % 4, 0);
    }

    public Rotation withYaw(Rotation yaw) {
        return new Rotation(turnsX, (turnsY + yaw.turnsY) % 4, turnsZ);
    }

    /** {@code extent} is the size of the model on each axis in the units of the boxes. */
    public int[] applyToBoxes(int[] boxes, int[] extent) {
        if (isIdentity()) return boxes;

        int[] out = boxes.clone();

        for (int i = 0; i < boxes.length; i += ModelFile.BOX_STRIDE) {
            int[][] corners = turnCorners(
                Arrays.copyOfRange(boxes, i, i + 3),
                Arrays.copyOfRange(boxes, i + 3, i + 6),
                extent);
            System.arraycopy(corners[0], 0, out, i, 3);
            System.arraycopy(corners[1], 0, out, i + 3, 3);
        }
        return out;
    }

    public boolean isIdentity() {
        return turnsX == 0 && turnsY == 0 && turnsZ == 0;
    }

    /** Coordinates and extent are in blocks. */
    public int[] applyToBlocks(int[] blocks, int[] extent) {
        if (isIdentity() || blocks.length == 0) return blocks;

        int[] out = blocks.clone();

        for (int i = 0; i < blocks.length; i += ModelFile.BLOCK_STRIDE) {
            int[] low = Arrays.copyOfRange(blocks, i, i + 3);
            // after a turn of the minimum corner alone, a mirrored cell would land one block past the cell
            int[] high = new int[] { low[0] + 1, low[1] + 1, low[2] + 1 };
            System.arraycopy(turnCorners(low, high, extent)[0], 0, out, i, 3);
        }
        return out;
    }

    /** The origin and size of each shape are model coordinates in the units of the boxes. */
    public int[] applyToShapes(int[] shapes, int[] extent) {
        if (isIdentity() || shapes.length == 0) return shapes;

        int[] out = shapes.clone();
        int[] turn = turnMatrix();

        for (int i = 0; i < shapes.length; i += ModelFile.SHAPE_STRIDE) {
            int[] low = Arrays.copyOfRange(shapes, i + ModelFile.SHAPE_ORIGIN, i + ModelFile.SHAPE_ORIGIN + 3);
            int[] high = new int[3];
            for (int axis = 0; axis < 3; axis++) high[axis] = low[axis] + shapes[i + ModelFile.SHAPE_SIZE + axis];

            int[][] corners = turnCorners(low, high, extent);
            for (int axis = 0; axis < 3; axis++) {
                out[i + ModelFile.SHAPE_ORIGIN + axis] = corners[0][axis];
                out[i + ModelFile.SHAPE_SIZE + axis] = corners[1][axis] - corners[0][axis];
            }

            // LittleTiles renders a turned box with an unturned cutout as a wedge in the wrong orientation, and from
            // most angles a player doesn't see the fault. The matrix maps base coordinates to world coordinates, so the
            // turn of the model multiplies on the left.
            int[] rotation = Orientation.multiply(turn, ModelFile.shapeRotation(shapes, i));
            System.arraycopy(rotation, 0, out, i + ModelFile.SHAPE_ROTATION, rotation.length);
        }
        return out;
    }

    /** Return the rotation as one row-major matrix. The X turns apply first, and the Z turns last. */
    private int[] turnMatrix() {
        int[] out = { 1, 0, 0, 0, 1, 0, 0, 0, 1 };
        for (int turn = 0; turn < turnsX; turn++) out = Orientation.multiply(QUARTER_X, out);
        for (int turn = 0; turn < turnsY; turn++) out = Orientation.multiply(QUARTER_Y, out);
        for (int turn = 0; turn < turnsZ; turn++) out = Orientation.multiply(QUARTER_Z, out);
        return out;
    }

    // Linear parts of rotateX(), rotateY(), and rotateZ(). The mirror against the extent is a translation, and a cutout
    // rotation doesn't have a translation.
    private static final int[] QUARTER_X = { 1, 0, 0, 0, 0, -1, 0, 1, 0 };
    private static final int[] QUARTER_Y = { 0, 0, 1, 0, 1, 0, -1, 0, 0 };
    private static final int[] QUARTER_Z = { 0, -1, 0, 1, 0, 0, 0, 0, 1 };

    public int[] applyToSize(int[] extent) {
        // a turn maps the box from 0 to the extent onto the box from 0 to the turned extent
        return turnCorners(new int[3], extent, extent)[1];
    }

    /**
     * Turn the box between two opposite corners. Return the minimum corner and then the maximum corner of the turned
     * box. A quarter turn can move a minimum corner to a maximum corner.
     */
    private int[][] turnCorners(int[] low, int[] high, int[] extent) {
        int[] size = extent;
        for (int turn = 0; turn < turnsX; turn++) {
            low = rotateX(low, size);
            high = rotateX(high, size);
            size = new int[] { size[0], size[2], size[1] };
        }
        for (int turn = 0; turn < turnsY; turn++) {
            low = rotateY(low, size);
            high = rotateY(high, size);
            size = new int[] { size[2], size[1], size[0] };
        }
        for (int turn = 0; turn < turnsZ; turn++) {
            low = rotateZ(low, size);
            high = rotateZ(high, size);
            size = new int[] { size[1], size[0], size[2] };
        }

        int[] min = new int[3];
        int[] max = new int[3];
        for (int axis = 0; axis < 3; axis++) {
            min[axis] = Math.min(low[axis], high[axis]);
            max[axis] = Math.max(low[axis], high[axis]);
        }
        return new int[][] { min, max };
    }

    // Each quarter turn swaps two axes, and mirrors one of the two against the extent of the model. After the mirror,
    // each coordinate is in 0..size, so the turned model starts at the origin.
    private static int[] rotateX(int[] corner, int[] size) {
        return new int[] { corner[0], size[2] - corner[2], corner[1] };
    }

    private static int[] rotateY(int[] corner, int[] size) {
        return new int[] { corner[2], corner[1], size[0] - corner[0] };
    }

    private static int[] rotateZ(int[] corner, int[] size) {
        return new int[] { size[1] - corner[1], corner[0], corner[2] };
    }
}
