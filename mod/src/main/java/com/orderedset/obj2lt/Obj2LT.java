package com.orderedset.obj2lt;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

import cpw.mods.fml.common.FMLCommonHandler;
import cpw.mods.fml.common.Mod;
import cpw.mods.fml.common.event.FMLPreInitializationEvent;
import cpw.mods.fml.common.event.FMLServerStartingEvent;

/**
 * Obj2LT registers the {@code /ltimport} command. {@link CommandLTImport} places the models of
 * {@code config/obj2littletiles} as LittleTiles tiles.
 */
@Mod(
    modid = Obj2LT.MODID,
    version = Tags.VERSION,
    name = "Obj2LittleTiles",
    acceptedMinecraftVersions = "[1.7.10]",
    // The mod doesn't register a block, item, or network channel, so a player without the mod can join. When
    // acceptableRemoteVersions is empty, a player can join only with the same version of the mod.
    acceptableRemoteVersions = "*",
    dependencies = "required-after:littletiles@[1.6.67,)")
public class Obj2LT {

    public static final String MODID = "obj2lt";
    public static final Logger LOG = LogManager.getLogger(MODID);

    /** Directory for the {@code .ltmodel} files of the Python converter. */
    public static Path modelDir;

    @Mod.EventHandler
    public void preInit(FMLPreInitializationEvent event) throws IOException {
        final Path configDir = event.getModConfigurationDirectory()
            .toPath();
        modelDir = Files.createDirectories(configDir.resolve("obj2littletiles"));

        if (event.getSide()
            .isClient()) registerBench(configDir);
    }

    private static void registerBench(Path configDir) {
        FpsBench bench = FpsBench.loadBench(configDir);
        if (bench != null) {
            FMLCommonHandler.instance()
                .bus()
                .register(bench);
            LOG.info("ltbench.armed");
        }
    }

    /**
     * Find {@code name} in {@link #modelDir}, and add {@code extension} to a name without the extension.
     *
     * @param kind the word for the file in the error messages, such as {@code model}
     */
    static Path findModelDirFile(String name, String extension, String kind) throws IOException {
        // a name with a path separator or `..` could resolve outside `modelDir`
        if (name.contains("/") || name.contains("\\") || name.contains("..")) {
            throw new IOException("invalid " + kind + " name: " + name);
        }

        final Path file = modelDir.resolve(name.endsWith(extension) ? name : name + extension);
        if (!Files.isRegularFile(file)) throw new IOException("no such " + kind + ": " + file.getFileName());
        return file;
    }

    @Mod.EventHandler
    public void serverStarting(FMLServerStartingEvent event) {
        event.registerServerCommand(new CommandLTImport());
    }
}
