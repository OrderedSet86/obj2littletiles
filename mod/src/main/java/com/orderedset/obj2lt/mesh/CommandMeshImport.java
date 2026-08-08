package com.orderedset.obj2lt.mesh;

import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import net.minecraft.block.Block;
import net.minecraft.command.CommandBase;
import net.minecraft.command.ICommandSender;
import net.minecraft.command.WrongUsageException;
import net.minecraft.entity.player.EntityPlayer;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.ChatComponentText;
import net.minecraft.world.World;
import net.minecraft.world.gen.ChunkProviderServer;

import com.creativemd.littletiles.LittleTiles;
import com.creativemd.littletiles.common.tileentity.TileEntityLittleTiles;
import com.creativemd.littletiles.common.utils.LittleTile;
import com.creativemd.littletiles.common.utils.LittleTileMesh;
import com.creativemd.littletiles.common.utils.small.LittleTileBox;
import com.orderedset.obj2lt.Obj2LT;

/** {@code /meshimport place <name> [at=x,y,z]} -- place a {@code .ltmesh} in the world. */
public class CommandMeshImport extends CommandBase {

    @Override
    public String getCommandName() {
        return "meshimport";
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return "/meshimport <list|place> [name] [at=x,y,z]";
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 2;
    }

    @Override
    public List<String> addTabCompletionOptions(ICommandSender sender, String[] args) {
        if (args.length == 1) return getListOfStringsMatchingLastWord(args, "list", "place");
        if (args.length == 2) return getListOfStringsFromIterableMatchingLastWord(args, names());
        return null;
    }

    private static List<String> names() {
        List<String> out = new ArrayList<>();
        File[] files = Obj2LT.modelDir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.getName()
                    .endsWith(".ltmesh"))
                    out.add(
                        f.getName()
                            .replace(".ltmesh", ""));
            }
        }
        return out;
    }

    @Override
    public void processCommand(ICommandSender sender, String[] args) {
        if (args.length == 0) throw new WrongUsageException(getCommandUsage(sender));

        if ("list".equals(args[0])) {
            List<String> names = names();
            sender.addChatMessage(
                new ChatComponentText(
                    names.isEmpty() ? "no .ltmesh files in " + Obj2LT.modelDir : String.join(", ", names)));
            return;
        }
        if (!"place".equals(args[0]) || args.length < 2) {
            throw new WrongUsageException(getCommandUsage(sender));
        }

        File file = new File(Obj2LT.modelDir, args[1] + ".ltmesh");
        if (!file.isFile()) throw new WrongUsageException("no such mesh: " + file.getName());

        int[] at = origin(sender, Arrays.copyOfRange(args, 2, args.length));

        MeshFile mesh;
        try {
            mesh = MeshFile.read(file);
        } catch (Exception e) {
            throw new WrongUsageException("could not read " + file.getName() + ": " + e);
        }

        World world = sender.getEntityWorld();

        // Chunks must be loaded explicitly. Once the server has finished starting,
        // ChunkProviderServer.provideChunk returns defaultEmptyChunk for anything not already
        // loaded, and an EmptyChunk swallows writes without reporting failure -- setBlock returns
        // true and the world still reads air. Near spawn it happens to work, which is exactly what
        // makes this look intermittent. CommandLTImport hit the same thing.
        ChunkProviderServer provider = world.getChunkProvider() instanceof ChunkProviderServer
            ? (ChunkProviderServer) world.getChunkProvider()
            : null;

        // The block a mesh tile is "made of" decides its texture, sound and drop. LTColoredBlock
        // meta 0 is a 16x16 of pure white, so the baked vertex colours are the whole appearance.
        Block base = Block.getBlockFromName("littletiles:LTColoredBlock");
        int meta = 0;
        if (base == null) throw new WrongUsageException("littletiles:LTColoredBlock is missing");

        int placed = 0;
        int outOfRange = 0;
        int offset = 0;
        String firstFailure = null;
        for (int i = 0; i < mesh.blockCount(); i++) {
            int bx = at[0] + mesh.blocks[i * 3];
            int by = at[1] + mesh.blocks[i * 3 + 1];
            int bz = at[2] + mesh.blocks[i * 3 + 2];

            if (by < 0 || by >= world.getHeight()) {
                outOfRange++;
                offset += mesh.counts[i] * 3 * MeshFile.VERT_STRIDE;
                continue;
            }
            if (provider != null) provider.loadChunk(bx >> 4, bz >> 4);

            int length = mesh.counts[i] * 3 * MeshFile.VERT_STRIDE;
            int[] slice = new int[length];
            System.arraycopy(mesh.verts, offset, slice, 0, length);
            offset += length;

            boolean set = world.setBlock(bx, by, bz, LittleTiles.blockTile, 0, 2);
            TileEntity te = world.getTileEntity(bx, by, bz);
            if (te instanceof TileEntityLittleTiles) {
                TileEntityLittleTiles little = (TileEntityLittleTiles) te;

                LittleTileMesh tile = new LittleTileMesh(base, meta);
                // The box is the whole block. It is not the shape of anything -- the triangles do
                // not respect it and routinely hang outside -- but LittleTiles uses it for
                // selection, saw, and the tile's own bookkeeping, so it has to be a real box.
                tile.boundingBox = new LittleTileBox(0, 0, 0, 16, 16, 16);
                tile.cornerVec = tile.boundingBox.getMinVec();
                tile.verts = slice;
                tile.fixed = mesh.fixed;
                tile.te = little;

                ArrayList<LittleTile> tiles = new ArrayList<LittleTile>();
                tiles.add(tile);
                little.setTiles(tiles);
                little.updateTiles();
                world.markBlockForUpdate(bx, by, bz);
                placed++;
            } else if (firstFailure == null) {
                // A placement that reports zero without saying why is the worst kind of failure,
                // so keep whatever the world actually had at the first block that went wrong.
                firstFailure = String.format(
                    "at %d %d %d: setBlock=%s, block=%s, tileEntity=%s",
                    bx,
                    by,
                    bz,
                    set,
                    world.getBlock(bx, by, bz),
                    te == null ? "null"
                        : te.getClass()
                            .getName());
            }
        }

        if (placed == 0) {
            throw new WrongUsageException("placed nothing -- " + firstFailure);
        }
        sender.addChatMessage(
            new ChatComponentText(
                String.format(
                    "%s: %,d of %,d blocks, %,d triangles at %d %d %d",
                    mesh.name,
                    placed,
                    mesh.blockCount(),
                    mesh.triangles(),
                    at[0],
                    at[1],
                    at[2])));
        if (outOfRange > 0) {
            sender.addChatMessage(new ChatComponentText(outOfRange + " block(s) outside the world height"));
        }
        if (placed + outOfRange < mesh.blockCount()) {
            sender.addChatMessage(
                new ChatComponentText(
                    (mesh.blockCount() - placed - outOfRange) + " block(s) skipped -- " + firstFailure));
        }
    }

    /** {@code at=x,y,z} if given, otherwise the sender's own position, so it works from a console. */
    private static int[] origin(ICommandSender sender, String[] rest) {
        for (String arg : rest) {
            if (arg.startsWith("at=")) {
                String[] parts = arg.substring(3)
                    .split(",");
                if (parts.length != 3) throw new WrongUsageException("at= expects x,y,z");
                return new int[] { (int) Math.floor(Double.parseDouble(parts[0])),
                    (int) Math.floor(Double.parseDouble(parts[1])), (int) Math.floor(Double.parseDouble(parts[2])) };
            }
        }
        if (sender instanceof EntityPlayer) {
            EntityPlayer player = (EntityPlayer) sender;
            return new int[] { (int) Math.floor(player.posX), (int) Math.floor(player.posY),
                (int) Math.floor(player.posZ) };
        }
        throw new WrongUsageException("no player position available; pass at=x,y,z");
    }
}
