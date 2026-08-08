package com.orderedset.obj2lt.mesh;

import net.minecraft.util.IIcon;

import cpw.mods.fml.relauncher.Side;
import cpw.mods.fml.relauncher.SideOnly;

/**
 * The sprite a mesh samples: one flat white texel, so the appearance is entirely vertex colour.
 *
 * This was borrowed from LittleTiles' {@code LTColoredBlock} at first, which was wrong in a way
 * that took a screenshot to see. `BlockLTColored.getIcon` reads
 * {@code if (meta > 0 && meta < subBlocks.length) return textures[meta];} — so meta 0, the
 * sub-block actually named "clean", falls through to the base {@code blockIcon} instead. The mesh
 * came out uniformly red. Registering our own sprite removes the dependency and the trap.
 */
@SideOnly(Side.CLIENT)
public final class MeshIcons {

    /** Set by {@link BlockMesh#registerBlockIcons}, which is re-run on every resource reload. */
    public static IIcon flat;

    private MeshIcons() {}
}
