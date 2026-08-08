package com.orderedset.obj2lt;

import java.io.File;

import net.minecraft.block.Block;

import com.orderedset.obj2lt.mesh.BlockMesh;
import com.orderedset.obj2lt.mesh.TileEntityMesh;

import cpw.mods.fml.common.FMLCommonHandler;
import cpw.mods.fml.common.Mod;
import cpw.mods.fml.common.event.FMLInitializationEvent;
import cpw.mods.fml.common.event.FMLPreInitializationEvent;
import cpw.mods.fml.common.event.FMLServerStartingEvent;
import cpw.mods.fml.common.registry.GameRegistry;

@Mod(
    modid = Obj2LT.MODID,
    version = Tags.VERSION,
    name = "Obj2LittleTiles",
    acceptedMinecraftVersions = "[1.7.10]",
    // Nothing here registers a block, item or network channel: models are written as
    // LittleTiles tile entities server-side and LittleTiles alone syncs and draws them.
    // Without this, FML defaults to "only this version" and would refuse a client that
    // does not carry the identical jar, which for a server-side tool is pure friction.
    acceptableRemoteVersions = "*",
    dependencies = "required-after:littletiles")
public class Obj2LT {

    public static final String MODID = "obj2lt";

    /** Where the Python converter's .ltmodel files are expected to live. */
    public static File modelDir;

    /**
     * The block that carries a slice of a drawn mesh.
     *
     * Note this makes obj2lt register content, where before it registered none -- which is what
     * `acceptableRemoteVersions = "*"` was written for. A client without the same jar can no
     * longer render these, though everything else still degrades gracefully.
     */
    public static Block blockMesh;

    @Mod.EventHandler
    public void preInit(FMLPreInitializationEvent event) {
        modelDir = new File(event.getModConfigurationDirectory(), "obj2littletiles");
        if (!modelDir.exists() && !modelDir.mkdirs()) {
            throw new RuntimeException("could not create model directory " + modelDir);
        }

        // Sloped tiles are placed by orientation id, looked up in a table checked in here
        // rather than read from LittleTiles' client-only OrientationMapper. If the two ever
        // diverge, every slope in every model turns to face somewhere else -- geometry that
        // still looks like a building, so nothing downstream would catch it. Fail here
        // instead. selfCheck returns null when the mapper is not loadable at all, which is a
        // dedicated server and exactly the case the table exists for.
        blockMesh = new BlockMesh();
        GameRegistry.registerBlock(blockMesh, "meshblock");
        GameRegistry.registerTileEntity(TileEntityMesh.class, "obj2ltMesh");

        String complaint = Orientation.selfCheck();
        if (complaint != null) throw new RuntimeException("[obj2lt] " + complaint);

        // Opt-in, and only when config/ltbench.properties says so, so an ordinary client never
        // notices this exists.
        if (event.getSide()
            .isClient()) registerBench(event.getModConfigurationDirectory());
    }

    /**
     * Separate method so the verifier only resolves {@link FpsBench} -- and through it
     * {@code Minecraft} -- on a client. Inlined, it would drag Minecraft onto a dedicated server.
     */
    private static void registerBench(File configDir) {
        FpsBench bench = new FpsBench(configDir);
        if (bench.enabled()) {
            FMLCommonHandler.instance()
                .bus()
                .register(bench);
            System.out.println("[obj2lt] framerate benchmark armed");
        }
    }

    @Mod.EventHandler
    public void init(FMLInitializationEvent event) {
        if (event.getSide()
            .isClient()) registerMeshRenderer();
    }

    /** Separate so the verifier only resolves the client-only renderer on a client. */
    private static void registerMeshRenderer() {
        int id = cpw.mods.fml.client.registry.RenderingRegistry.getNextAvailableRenderId();
        BlockMesh.renderId = id;
        cpw.mods.fml.client.registry.RenderingRegistry
            .registerBlockHandler(new com.orderedset.obj2lt.mesh.MeshRenderer());
    }

    @Mod.EventHandler
    public void serverStarting(FMLServerStartingEvent event) {
        // The palette dump touches no LittleTiles API, so it registers first and works even
        // in a pack whose LittleTiles is not the one this was built against. Placement does
        // touch it, and a version gap shows up as a LinkageError when that command class
        // loads -- worth degrading to "the palette still works" rather than taking the whole
        // mod down with it.
        event.registerServerCommand(new CommandBlockPalette());
        try {
            event.registerServerCommand(new CommandLTImport());
            event.registerServerCommand(new com.orderedset.obj2lt.mesh.CommandMeshImport());
        } catch (LinkageError e) {
            System.err.println(
                "[obj2lt] /ltimport unavailable: this pack's LittleTiles is not the version this "
                    + "mod was built against ("
                    + e
                    + "). /blockpalette still works.");
        }
    }
}
