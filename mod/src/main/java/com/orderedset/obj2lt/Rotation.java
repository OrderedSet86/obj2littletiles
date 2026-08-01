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
