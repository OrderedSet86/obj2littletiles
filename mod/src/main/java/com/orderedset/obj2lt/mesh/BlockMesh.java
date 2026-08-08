package com.orderedset.obj2lt.mesh;

import net.minecraft.block.Block;
import net.minecraft.block.material.Material;
import net.minecraft.client.renderer.texture.IIconRegister;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.AxisAlignedBB;
import net.minecraft.world.IBlockAccess;
import net.minecraft.world.World;

import cpw.mods.fml.relauncher.Side;
import cpw.mods.fml.relauncher.SideOnly;

/**
 * A block whose only job is to own a slice of a mesh and hand it to the chunk builder.
 *
 * It draws nothing of itself. Chunk sections are built independently and a block can only
 * contribute geometry during its own {@code renderWorldBlock}, so a model spanning many blocks
 * needs one of these per block it passes through.
 */
public class BlockMesh extends Block {

    public static int renderId = -1;

    public BlockMesh() {
        super(Material.rock);
        setBlockName("meshblock");
        setBlockTextureName("obj2lt:meshflat");
        setHardness(2.0F);
        setLightOpacity(0);
    }

    @Override
    public boolean hasTileEntity(int meta) {
        return true;
    }

    @Override
    public TileEntity createTileEntity(World world, int meta) {
        return new TileEntityMesh();
    }

    @Override
    public boolean isOpaqueCube() {
        return false;
    }

    @Override
    @SideOnly(Side.CLIENT)
    public boolean renderAsNormalBlock() {
        return false;
    }

    @Override
    public int getRenderType() {
        return renderId;
    }

    /**
     * Never draw the neighbouring block's face towards this one. The mesh does not fill the cube,
     * so a hidden face would leave a hole.
     */
    @Override
    @SideOnly(Side.CLIENT)
    public boolean shouldSideBeRendered(IBlockAccess world, int x, int y, int z, int side) {
        return true;
    }

    @Override
    public boolean isNormalCube() {
        return false;
    }

    /**
     * No collision. The block is a handle for getting triangles into a chunk buffer, not the
     * shape of anything -- its cube has almost nothing to do with the surface drawn through it.
     * Colliding with the cube would wall a statue off several blocks from where it looks solid,
     * and placing one without {@code at=} would entomb whoever ran the command.
     */
    @Override
    public AxisAlignedBB getCollisionBoundingBoxFromPool(World world, int x, int y, int z) {
        return null;
    }

    @Override
    public boolean canCollideCheck(int meta, boolean includeLiquid) {
        return false;
    }

    @Override
    @SideOnly(Side.CLIENT)
    public void registerBlockIcons(IIconRegister registry) {
        super.registerBlockIcons(registry);
        // Re-run on every resource reload, which is also when the old sprite stops being valid.
        MeshIcons.flat = blockIcon;
    }
}
