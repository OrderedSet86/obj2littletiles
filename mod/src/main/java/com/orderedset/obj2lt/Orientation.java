package com.orderedset.obj2lt;

import org.joml.Matrix3f;

import com.creativemd.littletiles.client.util3d.OrientationMapper;

/**
 * {@code Orientation} converts the rotation matrix of a shape record to the {@code cutoutOrientation} id of
 * LittleTiles.
 */
public final class Orientation {

    private Orientation() {}

    /**
     * Return the LittleTiles orientation id of the row-major matrix {@code rowMajor}. {@code Triangle3d.rotateVector()}
     * of LittleTiles computes {@code world = rowMajor * base}.
     *
     * @throws IllegalArgumentException when {@code rowMajor} isn't a signed permutation matrix
     */
    public static int idFor(int[] rowMajor) {
        // Matrix3f(float...) of JOML takes the matrix column by column, so the row-major entries go in transposed
        return OrientationMapper.toId(
            new Matrix3f(
                rowMajor[0],
                rowMajor[3],
                rowMajor[6],
                rowMajor[1],
                rowMajor[4],
                rowMajor[7],
                rowMajor[2],
                rowMajor[5],
                rowMajor[8]));
    }

    public static boolean isProperRotation(int[] rowMajor) {
        return rowMajor.length == 9 && isSignedPermutation(rowMajor) && determinant(rowMajor) == 1;
    }

    private static boolean isSignedPermutation(int[] rowMajor) {
        for (int i = 0; i < 3; i++) {
            int rowHits = 0, columnHits = 0;
            for (int j = 0; j < 3; j++) {
                int row = rowMajor[i * 3 + j], column = rowMajor[j * 3 + i];
                if (row != 0) {
                    if (row != 1 && row != -1) return false;
                    rowHits++;
                }
                if (column != 0) columnHits++;
            }
            if (rowHits != 1 || columnHits != 1) return false;
        }
        return true;
    }

    public static int determinant(int[] matrix) {
        return matrix[0] * (matrix[4] * matrix[8] - matrix[5] * matrix[7])
            - matrix[1] * (matrix[3] * matrix[8] - matrix[5] * matrix[6])
            + matrix[2] * (matrix[3] * matrix[7] - matrix[4] * matrix[6]);
    }

    /** Return the product {@code a * b} of two row-major matrices. */
    public static int[] multiply(int[] a, int[] b) {
        int[] out = new int[9];
        for (int row = 0; row < 3; row++) {
            for (int column = 0; column < 3; column++) {
                out[row * 3 + column] = a[row * 3] * b[column] + a[row * 3 + 1] * b[3 + column]
                    + a[row * 3 + 2] * b[6 + column];
            }
        }
        return out;
    }
}
