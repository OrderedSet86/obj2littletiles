package com.orderedset.obj2lt;

import java.io.File;

import cpw.mods.fml.common.Mod;
import cpw.mods.fml.common.event.FMLPreInitializationEvent;
import cpw.mods.fml.common.event.FMLServerStartingEvent;

@Mod(
    modid = Obj2LT.MODID,
    version = Tags.VERSION,
    name = "Obj2LittleTiles",
    acceptedMinecraftVersions = "[1.7.10]",
    dependencies = "required-after:littletiles")
public class Obj2LT {

    public static final String MODID = "obj2lt";

    /** Where the Python converter's .ltmodel files are expected to live. */
    public static File modelDir;

    @Mod.EventHandler
    public void preInit(FMLPreInitializationEvent event) {
        modelDir = new File(event.getModConfigurationDirectory(), "obj2littletiles");
        if (!modelDir.exists() && !modelDir.mkdirs()) {
            throw new RuntimeException("could not create model directory " + modelDir);
        }
    }

    @Mod.EventHandler
    public void serverStarting(FMLServerStartingEvent event) {
        event.registerServerCommand(new CommandLTImport());
    }
}
