package com.orderedset.obj2lt;

/**
 * Quarter-turn rotations of a model's box list.
 *
 * Restricted to 90 degree steps on purpose: boxes are axis-aligned integers on a fixed
 * 1/16 grid, so any other angle would have to re-voxelize to avoid tearing the model into
 * gaps and overlaps. Whole quarter turns are an exact relabelling of the coordinates.
 */
public class Rotation {

    private final int turnsX, turnsY, turnsZ;

    private Rotation(int turnsX, int turnsY, int turnsZ) {
        this.turnsX = turnsX;
        this.turnsY = turnsY;
        this.turnsZ = turnsZ;
    }

    public static final Rotation NONE = new Rotation(0, 0, 0);

    /** Build from degrees, which must be whole multiples of 90. */
    public static Rotation ofDegrees(int degreesX, int degreesY, int degreesZ) {
        return new Rotation(turns(degreesX, "rx"), turns(degreesY, "ry"), turns(degreesZ, "rz"));
    }

    /**
     * Build from arbitrary degrees, snapping each axis to the nearest quarter turn.
     *
     * For manifests generated from a real engine's transforms, where angles are whatever
     * they happen to be. Snapping is not a loss worth avoiding: boxes are axis-aligned
     * integers on a 1/16 grid, so an off-axis rotation would have to re-voxelize to avoid
     * tearing the model into gaps and overlaps.
     */
    public static Rotation snapped(double degreesX, double degreesY, double degreesZ) {
        return new Rotation(snapTurns(degreesX), snapTurns(degreesY), snapTurns(degreesZ));
    }

    /** Largest angle in degrees that snapping can move any axis. */
    public static double snapError(double degreesX, double degreesY, double degreesZ) {
        return Math.max(axisError(degreesX), Math.max(axisError(degreesY), axisError(degreesZ)));
    }

    private static double axisError(double degrees) {
        double remainder = Math.abs(degrees - Math.round(degrees / 90.0) * 90.0);
        return remainder;
    }

    private static int snapTurns(double degrees) {
        return (int) (((Math.round(degrees / 90.0) % 4) + 4) % 4);
    }

    private static int turns(int degrees, String name) {
        if (degrees % 90 != 0) {
            throw new IllegalArgumentException(name + " must be a multiple of 90, got " + degrees);
        }
        return ((degrees / 90) % 4 + 4) % 4;
    }

    public boolean isIdentity() {
        return turnsX == 0 && turnsY == 0 && turnsZ == 0;
    }

    /**
     * Yaw that turns the model's north (-Z) side towards the given viewer.
     *
     * EntityLivingBase.getLook reduces at pitch 0 to {@code (-sin yaw, 0, cos yaw)}, so
     * yaw 0 looks along +Z. The model stands in front of the player, so for its -Z side
     * to face back at them its +Z must point along the look vector — a model-space yaw
     * equal to the player's.
     *
     * {@link #rotateY} maps +Z to +X, which is a *minus* 90 degree step in that
     * convention, so the quarter-turn count is negated.
     */
    public static Rotation facing(float playerYaw) {
        int quarters = Math.floorMod(Math.round(playerYaw / 90.0f), 4);
        return new Rotation(0, (4 - quarters) % 4, 0);
    }

    public Rotation withYaw(Rotation yaw) {
        return new Rotation(turnsX, (turnsY + yaw.turnsY) % 4, turnsZ);
    }

    /**
     * Rotate a flat box array in place-safe fashion, returning a new array.
     *
     * Each box is rotated as a pair of opposite corners and then re-normalised, because a
     * quarter turn can send a minimum corner to a maximum one. The per-turn mirror against
     * the model's own extent keeps every coordinate inside 0..size, so the model still
     * starts at the origin and no translation is needed afterwards.
     */
    public int[] apply(int[] boxes, int sizeX, int sizeY, int sizeZ) {
        if (isIdentity()) return boxes;

        int[] out = new int[boxes.length];
        int[] extent = new int[] { sizeX, sizeY, sizeZ };

        for (int i = 0; i < boxes.length; i += ModelFile.STRIDE) {
            int[] low = new int[] { boxes[i], boxes[i + 1], boxes[i + 2] };
            int[] high = new int[] { boxes[i + 3], boxes[i + 4], boxes[i + 5] };
            int[] size = extent.clone();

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

            for (int axis = 0; axis < 3; axis++) {
                out[i + axis] = Math.min(low[axis], high[axis]);
                out[i + 3 + axis] = Math.max(low[axis], high[axis]);
            }
            out[i + 6] = boxes[i + 6];
        }
        return out;
    }

    /**
     * Rotate a flat block array, returning a new one.
     *
     * The same relabelling as {@link #apply}, but coordinates are whole blocks rather than
     * 1/16 units, so the extent passed in must be in blocks too. A cell is rotated as the
     * corner pair (x, x+1) and the minimum kept, which is what puts the mirrored result on
     * the cell instead of one past it.
     */
    public int[] applyToBlocks(int[] blocks, int sizeX, int sizeY, int sizeZ) {
        if (isIdentity() || blocks.length == 0) return blocks;

        int[] out = new int[blocks.length];
        int[] extent = new int[] { sizeX, sizeY, sizeZ };

        for (int i = 0; i < blocks.length; i += ModelFile.BLOCK_STRIDE) {
            int[] low = new int[] { blocks[i], blocks[i + 1], blocks[i + 2] };
            int[] high = new int[] { low[0] + 1, low[1] + 1, low[2] + 1 };
            int[] size = extent.clone();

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

            for (int axis = 0; axis < 3; axis++) {
                out[i + axis] = Math.min(low[axis], high[axis]);
            }
            out[i + 3] = blocks[i + 3];
        }
        return out;
    }

    /**
     * Rotate a flat shape array, returning a new one.
     *
     * Two halves, and both are load-bearing. The shape's extent is a corner pair in the same
     * absolute units as the boxes, so it relabels exactly like {@link #apply} does. The 3x3
     * rotation must be turned as well: a sloped tile whose box moves but whose cutout does not
     * renders a wedge facing the wrong way, which is geometry that looks plausible from most
     * angles and is easy to ship.
     *
     * The matrix maps base coordinates to world, so the model's own turn composes on the left,
     * in the order {@link #apply} applies it -- X first, then Y, then Z, meaning Z ends up
     * outermost.
     */
    public int[] applyToShapes(int[] shapes, int sizeX, int sizeY, int sizeZ) {
        if (isIdentity() || shapes.length == 0) return shapes;

        int[] out = shapes.clone();
        int[] extent = new int[] { sizeX, sizeY, sizeZ };
        int[] turn = turnMatrix();

        for (int i = 0; i < shapes.length; i += ModelFile.SHAPE_STRIDE) {
            int[] low = new int[] { shapes[i + 2], shapes[i + 3], shapes[i + 4] };
            int[] high = new int[] { low[0] + shapes[i + 5], low[1] + shapes[i + 6], low[2] + shapes[i + 7] };
            int[] size = extent.clone();

            for (int t = 0; t < turnsX; t++) {
                low = rotateX(low, size);
                high = rotateX(high, size);
                size = new int[] { size[0], size[2], size[1] };
            }
            for (int t = 0; t < turnsY; t++) {
                low = rotateY(low, size);
                high = rotateY(high, size);
                size = new int[] { size[2], size[1], size[0] };
            }
            for (int t = 0; t < turnsZ; t++) {
                low = rotateZ(low, size);
                high = rotateZ(high, size);
                size = new int[] { size[1], size[0], size[2] };
            }

            for (int axis = 0; axis < 3; axis++) {
                int min = Math.min(low[axis], high[axis]);
                out[i + 2 + axis] = min;
                out[i + 5 + axis] = Math.max(low[axis], high[axis]) - min;
            }

            int[] rotation = new int[9];
            System.arraycopy(shapes, i + 8, rotation, 0, 9);
            System.arraycopy(Orientation.multiply(turn, rotation), 0, out, i + 8, 9);
        }
        return out;
    }

    /** The whole rotation as one row-major matrix, X applied first and Z last. */
    private int[] turnMatrix() {
        int[] out = { 1, 0, 0, 0, 1, 0, 0, 0, 1 };
        for (int t = 0; t < turnsX; t++) out = Orientation.multiply(QUARTER_X, out);
        for (int t = 0; t < turnsY; t++) out = Orientation.multiply(QUARTER_Y, out);
        for (int t = 0; t < turnsZ; t++) out = Orientation.multiply(QUARTER_Z, out);
        return out;
    }

    // The linear parts of rotateX/rotateY/rotateZ below, with the extent mirror dropped --
    // that term is a translation and does not belong in the cutout's rotation.
    private static final int[] QUARTER_X = { 1, 0, 0, 0, 0, -1, 0, 1, 0 };
    private static final int[] QUARTER_Y = { 0, 0, 1, 0, 1, 0, -1, 0, 0 };
    private static final int[] QUARTER_Z = { 0, -1, 0, 1, 0, 0, 0, 0, 1 };

    /** Extent of the model after this rotation, given its original extent. */
    public int[] applyToSize(int sizeX, int sizeY, int sizeZ) {
        int[] size = new int[] { sizeX, sizeY, sizeZ };
        for (int turn = 0; turn < turnsX; turn++) size = new int[] { size[0], size[2], size[1] };
        for (int turn = 0; turn < turnsY; turn++) size = new int[] { size[2], size[1], size[0] };
        for (int turn = 0; turn < turnsZ; turn++) size = new int[] { size[1], size[0], size[2] };
        return size;
    }

    // Each quarter turn maps one axis onto another and mirrors the third against the
    // model's extent along it, which is what keeps the result inside 0..size.
    private static int[] rotateX(int[] p, int[] size) {
        return new int[] { p[0], size[2] - p[2], p[1] };
    }

    private static int[] rotateY(int[] p, int[] size) {
        return new int[] { p[2], p[1], size[0] - p[0] };
    }

    private static int[] rotateZ(int[] p, int[] size) {
        return new int[] { size[1] - p[1], p[0], p[2] };
    }
}
