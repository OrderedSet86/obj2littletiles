package com.orderedset.obj2lt;

import com.github.bsideup.jabel.Desugar;

/** Each instance is a block in the world, or a shift of a whole scene in blocks. */
@Desugar
public record BlockPos(int x, int y, int z) {

    public BlockPos offset(int dx, int dy, int dz) {
        return new BlockPos(x + dx, y + dy, z + dz);
    }

    public BlockPos offset(BlockPos shift) {
        return offset(shift.x, shift.y, shift.z);
    }
}
