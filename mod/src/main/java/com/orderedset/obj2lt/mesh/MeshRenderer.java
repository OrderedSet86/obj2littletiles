package com.orderedset.obj2lt.mesh;

import net.minecraft.block.Block;
import net.minecraft.client.renderer.RenderBlocks;
import net.minecraft.client.renderer.Tessellator;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.IIcon;
import net.minecraft.world.IBlockAccess;

import com.gtnewhorizons.angelica.api.ThreadSafeISBRH;

import cpw.mods.fml.client.registry.ISimpleBlockRenderingHandler;
import cpw.mods.fml.relauncher.Side;
import cpw.mods.fml.relauncher.SideOnly;

/**
 * Pushes a block's triangles straight into the terrain buffer during the chunk build.
 *
 * This is the same route LittleTiles uses for sloped tiles, and it is chosen for what it avoids: a
 * TESR would draw every frame, outside the chunk batching, and through the shader pack's
 * entity program rather than its terrain program. Here the geometry is baked into the section's
 * buffer once and costs nothing per frame.
 *
 * Thread-safe because Angelica's chunk builder runs this off the render thread; without the
 * annotation every block would be deferred to a 5 ms-per-frame main-thread queue instead.
 */
@SideOnly(Side.CLIENT)
@ThreadSafeISBRH(perThread = true)
public class MeshRenderer implements ISimpleBlockRenderingHandler {

    /**
     * Must have a no-arg constructor. {@code perThread = true} makes Angelica build one of these
     * per chunk-builder thread by reflection, so a constructor taking the render id fails with
     * NoSuchMethodException -- which Angelica catches, falls back to a standard cube, and the
     * model draws as a solid block of missing texture rather than as itself.
     */
    public MeshRenderer() {}

    @Override
    public boolean renderWorldBlock(IBlockAccess world, int x, int y, int z, Block block, int modelId,
        RenderBlocks renderer) {
        if (renderer.hasOverrideBlockTexture()) return false;
        TileEntity te = world.getTileEntity(x, y, z);
        if (!(te instanceof TileEntityMesh)) return false;
        TileEntityMesh mesh = (TileEntityMesh) te;
        if (mesh.isEmpty()) return false;

        int[] verts = mesh.getVerts();
        float scale = mesh.scale();
        IIcon icon = MeshIcons.flat;
        if (icon == null) return false;
        // One texel, sampled at its centre: the appearance is entirely vertex colour, so any
        // interior point of a flat sprite does. Sampling an edge would bleed the neighbouring
        // sprite in once the atlas mipmaps.
        double u = icon.getInterpolatedU(8.0D);
        double v = icon.getInterpolatedV(8.0D);

        Tessellator tess = Tessellator.instance;
        tess.setBrightness(block.getMixedBrightnessForBlock(world, x, y, z));

        final int stride = MeshFile.VERT_STRIDE;
        for (int i = 0; i + 3 * stride <= verts.length; i += 3 * stride) {
            double x1 = x + verts[i] * scale, y1 = y + verts[i + 1] * scale, z1 = z + verts[i + 2] * scale;
            double x2 = x + verts[i + stride] * scale, y2 = y + verts[i + stride + 1] * scale,
                z2 = z + verts[i + stride + 2] * scale;
            double x3 = x + verts[i + 2 * stride] * scale, y3 = y + verts[i + 2 * stride + 1] * scale,
                z3 = z + verts[i + 2 * stride + 2] * scale;

            // Face normal. Vanilla terrain derives lighting per face, but a shader pack reads the
            // normal attribute, and an unset one leaves the whole model lit as if it faced +Y.
            double ax = x2 - x1, ay = y2 - y1, az = z2 - z1;
            double bx = x3 - x1, by = y3 - y1, bz = z3 - z1;
            double nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
            double len = Math.sqrt(nx * nx + ny * ny + nz * nz);
            if (len > 1.0e-9) tess.setNormal((float) (nx / len), (float) (ny / len), (float) (nz / len));

            // Quad-mode: the third vertex is repeated to pad a triangle out to four vertices.
            tess.setColorOpaque_I(verts[i + 3]);
            tess.addVertexWithUV(x1, y1, z1, u, v);
            tess.setColorOpaque_I(verts[i + stride + 3]);
            tess.addVertexWithUV(x2, y2, z2, u, v);
            tess.setColorOpaque_I(verts[i + 2 * stride + 3]);
            tess.addVertexWithUV(x3, y3, z3, u, v);
            tess.addVertexWithUV(x3, y3, z3, u, v);
        }
        return true;
    }

    @Override
    public void renderInventoryBlock(Block block, int metadata, int modelId, RenderBlocks renderer) {}

    @Override
    public boolean shouldRender3DInInventory(int modelId) {
        return false;
    }

    @Override
    public int getRenderId() {
        return BlockMesh.renderId;
    }
}
