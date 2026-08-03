package com.orderedset.obj2lt;

import net.minecraft.command.CommandBase;
import net.minecraft.command.ICommandSender;
import net.minecraft.command.WrongUsageException;
import net.minecraft.util.ChatComponentText;
import net.minecraft.util.ChunkCoordinates;
import net.minecraft.util.EnumChatFormatting;
import net.minecraft.world.World;

import cpw.mods.fml.common.FMLCommonHandler;
import cpw.mods.fml.relauncher.Side;

/**
 * Writes out this pack's block palette: every full opaque cube, with its numeric id and
 * the average colour of its own texture.
 *
 * A modpack's block ids are handed out when a world is created and only recorded in that
 * world's level.dat, and a modded block's texture cannot be found from its jar without
 * running the game -- the mapping lives in code. So both halves of a palette have to be
 * read from a running client, which is what this is for.
 *
 * Deliberately free of any LittleTiles import. The pack's LittleTiles may not match the
 * one this mod was built against, and a palette dump should not depend on it either way.
 */
public class CommandBlockPalette extends CommandBase {

    @Override
    public String getCommandName() {
        return "blockpalette";
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return "/blockpalette [name] - dump this pack's blocks and their colours to config/obj2littletiles/";
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 2;
    }

    @Override
    public void processCommand(ICommandSender sender, String[] args) {
        if (args.length > 1) throw new WrongUsageException(getCommandUsage(sender));

        // Texture data only exists on a client. On a dedicated server the class that reads
        // it must never even load, so it is reached by name rather than by import.
        if (FMLCommonHandler.instance()
            .getSide() != Side.CLIENT) {
            sender.addChatMessage(
                new ChatComponentText(
                    EnumChatFormatting.RED + "Block colours can only be read on a client; run this in single player."));
            return;
        }

        final String name = args.length == 1 ? args[0] : "palette";
        final World world = sender.getEntityWorld();
        final ChunkCoordinates where = sender.getPlayerCoordinates();

        // Sampling the atlas is a GL call, and this handler is on the server thread even in
        // single player, so the work is queued onto the client thread. It reports for itself
        // from there rather than through this sender, which will have moved on.
        sender.addChatMessage(new ChatComponentText("Reading the block atlas; the game will pause briefly."));
        ClientDispatch.later(new Runnable() {

            @Override
            public void run() {
                try {
                    PaletteDumper.dump(world, where, name);
                } catch (Throwable e) {
                    System.err.println("[obj2lt] palette dump failed");
                    e.printStackTrace();
                }
            }
        });
    }
}
