package com.orderedset.obj2lt.mesh;

import net.minecraft.entity.player.EntityPlayerMP;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.network.NetworkManager;
import net.minecraft.network.Packet;
import net.minecraft.network.play.server.S35PacketUpdateTileEntity;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.AxisAlignedBB;

import cpw.mods.fml.relauncher.Side;
import cpw.mods.fml.relauncher.SideOnly;

/** Holds one block's worth of triangles: fixed-point x/y/z plus packed rgb, three per triangle. */
public class TileEntityMesh extends TileEntity {

    private int[] verts = new int[0];
    private int fixed = 1024;

    public void setGeometry(int[] verts, int fixed) {
        this.verts = verts;
        this.fixed = Math.max(1, fixed);
        markDirty();
    }

    public int[] getVerts() {
        return verts;
    }

    public float scale() {
        return 1.0f / fixed;
    }

    public boolean isEmpty() {
        return verts.length == 0;
    }

    @Override
    public void writeToNBT(NBTTagCompound nbt) {
        super.writeToNBT(nbt);
        nbt.setIntArray("verts", verts);
        nbt.setInteger("fixed", fixed);
    }

    @Override
    public void readFromNBT(NBTTagCompound nbt) {
        super.readFromNBT(nbt);
        verts = nbt.getIntArray("verts");
        fixed = Math.max(1, nbt.getInteger("fixed"));
    }

    // The geometry only exists on the server until it is sent, and the client cannot rebuild it
    // from anything else, so the description packet carries the whole vertex array.
    @Override
    public Packet getDescriptionPacket() {
        NBTTagCompound nbt = new NBTTagCompound();
        writeToNBT(nbt);
        return new S35PacketUpdateTileEntity(xCoord, yCoord, zCoord, 0, nbt);
    }

    @Override
    public void onDataPacket(NetworkManager net, S35PacketUpdateTileEntity packet) {
        readFromNBT(packet.func_148857_g());
        // Geometry changed, so this block and its neighbours have to be re-meshed.
        worldObj.markBlockRangeForRenderUpdate(xCoord - 1, yCoord - 1, zCoord - 1,
            xCoord + 1, yCoord + 1, zCoord + 1);
    }

    /**
     * Triangles routinely hang outside the block that emits them -- the block is only a handle for
     * reaching a chunk buffer. The bounding box has to cover that or the block is culled while its
     * geometry is still on screen. The converter guarantees nothing crosses a chunk section, and a
     * section is 16 blocks, so a 3-block skirt is comfortably beyond the worst measured reach.
     */
    @Override
    @SideOnly(Side.CLIENT)
    public AxisAlignedBB getRenderBoundingBox() {
        return AxisAlignedBB.getBoundingBox(xCoord - 3, yCoord - 3, zCoord - 3,
            xCoord + 4, yCoord + 4, zCoord + 4);
    }
}
