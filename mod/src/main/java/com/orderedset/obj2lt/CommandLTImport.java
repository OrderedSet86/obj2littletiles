package com.orderedset.obj2lt;

import java.util.ArrayList;
import java.util.List;

import net.minecraft.block.Block;
import net.minecraft.command.CommandBase;
import net.minecraft.command.ICommandSender;
import net.minecraft.command.WrongUsageException;
import net.minecraft.entity.player.EntityPlayerMP;
import net.minecraft.inventory.IInventory;
import net.minecraft.tileentity.TileEntity;
import net.minecraft.util.ChatComponentText;
import net.minecraft.util.EnumChatFormatting;
import net.minecraft.util.MovingObjectPosition;
import net.minecraft.util.Vec3;
import net.minecraft.world.World;

import com.creativemd.littletiles.LittleTiles;
import com.creativemd.littletiles.common.tileentity.TileEntityLittleTiles;
import com.creativemd.littletiles.common.utils.LittleTile;
import com.creativemd.littletiles.common.utils.LittleTileBlockColored;

public class CommandLTImport extends CommandBase {

    private static final int DEFAULT_PIECE_BLOCKS = 4;
    private static final double REACH = 128.0;

    @Override
    public String getCommandName() {
        return "ltimport";
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return "/ltimport <list|place|give|chest|verify> [name] [args]";
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 2;
    }

    @Override
    public List<String> addTabCompletionOptions(ICommandSender sender, String[] args) {
        if (args.length == 1) {
            return getListOfStringsMatchingLastWord(args, "list", "place", "give", "chest", "verify");
        }
        if (args.length == 2 && !"list".equals(args[0])) {
            List<String> names = ModelFile.list();
            return getListOfStringsMatchingLastWord(args, names.toArray(new String[names.size()]));
        }
        return null;
    }

    @Override
    public void processCommand(ICommandSender sender, String[] args) {
        if (args.length == 0) throw new WrongUsageException(getCommandUsage(sender));

        try {
            if ("list".equals(args[0])) {
                doList(sender);
            } else if ("place".equals(args[0])) {
                doPlace(sender, args);
            } else if ("give".equals(args[0])) {
                doGive(sender, args, false);
            } else if ("chest".equals(args[0])) {
                doGive(sender, args, true);
            } else if ("verify".equals(args[0])) {
                doVerify(sender, args);
            } else {
                throw new WrongUsageException(getCommandUsage(sender));
            }
        } catch (WrongUsageException e) {
            throw e;
        } catch (Exception e) {
            error(sender, e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private void doList(ICommandSender sender) {
        List<String> names = ModelFile.list();
        if (names.isEmpty()) {
            info(sender, "No models in " + Obj2LT.modelDir + " — put .ltmodel files there.");
            return;
        }
        info(sender, names.size() + " model(s): " + String.join(", ", names));
    }

    /** Directly writes the tiles into the world. No item, no packet-size ceiling. */
    private void doPlace(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport place <name> [x y z]");

        ModelFile model = ModelFile.read(args[1]);
        Block block = TileBuilder.resolveBlock(model);
        World world = sender.getEntityWorld();

        int[] origin;
        if (args.length >= 5) {
            origin = new int[] { parseInt(sender, args[2]), parseInt(sender, args[3]), parseInt(sender, args[4]) };
        } else {
            origin = lookingAt(sender);
            if (origin == null) {
                error(sender, "Look at a block within " + (int) REACH + " blocks, or pass explicit x y z.");
                return;
            }
        }

        List<TileBuilder.BlockCell> cells = TileBuilder.splitByBlock(model);
        int placed = 0;
        int skipped = 0;

        for (TileBuilder.BlockCell cell : cells) {
            int x = origin[0] + cell.x;
            int y = origin[1] + cell.y;
            int z = origin[2] + cell.z;

            if (y < 0 || y >= world.getHeight()) {
                skipped++;
                continue;
            }

            world.setBlock(x, y, z, LittleTiles.blockTile, 0, 2);
            TileEntity tileEntity = world.getTileEntity(x, y, z);
            if (!(tileEntity instanceof TileEntityLittleTiles)) {
                skipped++;
                continue;
            }

            TileEntityLittleTiles te = (TileEntityLittleTiles) tileEntity;
            ArrayList<LittleTile> tiles = TileBuilder.tilesFor(cell, block, model.meta);
            for (LittleTile tile : tiles) {
                tile.te = te;
            }
            te.setTiles(new ArrayList<LittleTile>(tiles));
            te.updateTiles();
            world.markBlockForUpdate(x, y, z);
            placed += tiles.size();
        }

        info(
            sender,
            String.format(
                "Placed %s: %d boxes -> %d tiles across %d blocks at %d %d %d.",
                model.name,
                model.count(),
                placed,
                cells.size() - skipped,
                origin[0],
                origin[1],
                origin[2]));
        if (skipped > 0) {
            warn(sender, skipped + " block(s) skipped (outside the world or not replaceable).");
        }
    }

    /**
     * Reads the tiles back out of the world and compares them against the model file.
     *
     * This is the end-to-end check: it proves the tiles were not merely accepted without
     * an exception, but survived construction with the exact boxes and colours intended.
     */
    private void doVerify(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 5) throw new WrongUsageException("/ltimport verify <name> <x> <y> <z>");

        ModelFile model = ModelFile.read(args[1]);
        World world = sender.getEntityWorld();
        int ox = parseInt(sender, args[2]), oy = parseInt(sender, args[3]), oz = parseInt(sender, args[4]);

        int matched = 0;
        int missing = 0;
        int unexpected = 0;
        int missingBlocks = 0;
        int expectedTotal = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            expectedTotal += cell.boxes.size();
            List<String> expected = new ArrayList<String>(cell.boxes.size());
            for (int[] b : cell.boxes) {
                expected.add(describe(b[0], b[1], b[2], b[3], b[4], b[5], b[6]));
            }

            TileEntity tileEntity = world.getTileEntity(ox + cell.x, oy + cell.y, oz + cell.z);
            if (!(tileEntity instanceof TileEntityLittleTiles)) {
                missingBlocks++;
                missing += expected.size();
                continue;
            }

            List<String> actual = new ArrayList<String>();
            for (LittleTile tile : ((TileEntityLittleTiles) tileEntity).getTiles()) {
                int rgb = tile instanceof LittleTileBlockColored ? ((LittleTileBlockColored) tile).color
                    : ModelFile.UNCOLORED;
                actual.add(
                    describe(
                        tile.boundingBox.minX,
                        tile.boundingBox.minY,
                        tile.boundingBox.minZ,
                        tile.boundingBox.maxX,
                        tile.boundingBox.maxY,
                        tile.boundingBox.maxZ,
                        rgb));
            }

            List<String> remaining = new ArrayList<String>(actual);
            for (String want : expected) {
                if (remaining.remove(want)) matched++;
                else missing++;
            }
            unexpected += remaining.size();
        }

        // Compare against the post-split tile count: one box spanning a block boundary
        // becomes several tiles, so model.count() is not the number to expect in world.
        String summary = String.format(
            "verify %s: %d/%d tiles matched, %d missing, %d unexpected, %d blocks absent",
            model.name,
            matched,
            expectedTotal,
            missing,
            unexpected,
            missingBlocks);

        if (missing == 0 && unexpected == 0 && missingBlocks == 0) {
            info(sender, "OK " + summary);
        } else {
            error(sender, "FAIL " + summary);
        }
    }

    private static String describe(int minX, int minY, int minZ, int maxX, int maxY, int maxZ, int rgb) {
        return minX + "," + minY + "," + minZ + "," + maxX + "," + maxY + "," + maxZ + ",#" + Integer.toHexString(rgb);
    }

    /** Hands over blueprint items, either into the player's inventory or a chest. */
    private void doGive(ICommandSender sender, String[] args, boolean toChest) throws Exception {
        if (args.length < 2) {
            throw new WrongUsageException("/ltimport " + (toChest ? "chest" : "give") + " <name> [pieceBlocks]");
        }
        EntityPlayerMP player = getCommandSenderAsPlayer(sender);

        ModelFile model = ModelFile.read(args[1]);
        int pieceBlocks = args.length >= 3 ? parseIntBounded(sender, args[2], 1, TileBuilder.MAX_PIECE_UNITS / 16)
            : DEFAULT_PIECE_BLOCKS;

        List<TileBuilder.Piece> pieces = TileBuilder.blueprintPieces(model, pieceBlocks);

        IInventory target = null;
        if (toChest) {
            int[] pos = lookingAt(sender);
            TileEntity te = pos == null ? null : player.worldObj.getTileEntity(pos[0], pos[1], pos[2]);
            if (!(te instanceof IInventory)) {
                error(sender, "Look at a chest or other container first.");
                return;
            }
            target = (IInventory) te;
            if (target.getSizeInventory() < pieces.size()) {
                error(
                    sender,
                    String.format(
                        "%d pieces do not fit in %d slots. Use a bigger container or a larger piece size (max %d).",
                        pieces.size(),
                        target.getSizeInventory(),
                        TileBuilder.MAX_PIECE_UNITS / 16));
                return;
            }
        }

        for (int i = 0; i < pieces.size(); i++) {
            TileBuilder.Piece piece = pieces.get(i);
            if (toChest) {
                target.setInventorySlotContents(i, piece.stack);
            } else if (!player.inventory.addItemStackToInventory(piece.stack)) {
                player.dropPlayerItemWithRandomChoice(piece.stack, false);
            }
        }
        if (toChest) target.markDirty();

        info(
            sender,
            String.format(
                "%s: %d blueprint piece(s), %d tiles total, %d blocks per piece.",
                model.name,
                pieces.size(),
                model.count(),
                pieceBlocks));
        info(sender, "Sneak while placing. Piece names carry their x,y,z block offset from the model origin.");
    }

    /** Server-side raytrace to whatever block the sender is looking at. */
    private int[] lookingAt(ICommandSender sender) {
        if (!(sender instanceof EntityPlayerMP)) return null;
        EntityPlayerMP player = (EntityPlayerMP) sender;

        Vec3 eye = Vec3.createVectorHelper(player.posX, player.posY + player.getEyeHeight(), player.posZ);
        Vec3 look = player.getLookVec();
        Vec3 end = eye.addVector(look.xCoord * REACH, look.yCoord * REACH, look.zCoord * REACH);

        MovingObjectPosition hit = player.worldObj.rayTraceBlocks(eye, end);
        if (hit == null || hit.typeOfHit != MovingObjectPosition.MovingObjectType.BLOCK) return null;
        return new int[] { hit.blockX, hit.blockY, hit.blockZ };
    }

    private void info(ICommandSender sender, String message) {
        sender.addChatMessage(new ChatComponentText(message));
    }

    private void warn(ICommandSender sender, String message) {
        sender.addChatMessage(new ChatComponentText(EnumChatFormatting.YELLOW + message));
    }

    private void error(ICommandSender sender, String message) {
        sender.addChatMessage(new ChatComponentText(EnumChatFormatting.RED + message));
    }
}
