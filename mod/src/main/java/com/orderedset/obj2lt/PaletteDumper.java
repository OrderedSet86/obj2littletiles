package com.orderedset.obj2lt;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.IntBuffer;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import net.minecraft.block.Block;
import net.minecraft.block.material.Material;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.texture.TextureAtlasSprite;
import net.minecraft.client.renderer.texture.TextureMap;
import net.minecraft.util.ChatComponentText;
import net.minecraft.util.ChunkCoordinates;
import net.minecraft.util.IIcon;
import net.minecraft.world.World;

import org.lwjgl.BufferUtils;
import org.lwjgl.opengl.GL11;
import org.lwjgl.opengl.GL12;

/**
 * Reads the block registry and the stitched block atlas to produce a palette JSON.
 *
 * Client-only, and it has to run on the client thread: sampling the atlas is a GL call,
 * while a command handler runs on the server thread even in single player.
 */
public final class PaletteDumper {

    private PaletteDumper() {}

    /** The block atlas, read back from the GPU as ARGB. */
    private static final class Atlas {

        final int width, height;
        final int[] pixels;

        Atlas(int width, int height, int[] pixels) {
            this.width = width;
            this.height = height;
            this.pixels = pixels;
        }

        /**
         * Mean colour of one sprite's rectangle, plus how far the texture strays from it.
         *
         * -> {r, g, b, spread}, ignoring near-transparent pixels.
         *
         * The atlas is the only place most blocks' textures can be read from at all:
         * TextureMap releases a sprite's own pixel data once it has been uploaded, keeping
         * it only for animated ones, so asking the sprite directly returns nothing for all
         * but a handful of blocks in a large pack.
         *
         * The spread matters because a mean describes a flat texture well and a patterned
         * one badly. Chisel's warning/death tile averages to a plausible mid grey while
         * actually being a black-on-yellow skull, so a colour matcher picks it for ordinary
         * stone and the build ends up dotted with hazard signs. Recording the spread lets
         * that be filtered on what a texture *is* rather than on what it is called.
         */
        int[] mean(TextureAtlasSprite sprite) {
            int x0 = sprite.getOriginX(), y0 = sprite.getOriginY();
            int w = sprite.getIconWidth(), h = sprite.getIconHeight();
            if (w <= 0 || h <= 0 || x0 < 0 || y0 < 0 || x0 + w > width || y0 + h > height) return null;

            long r = 0, g = 0, b = 0, n = 0;
            for (int y = y0; y < y0 + h; y++) {
                int row = y * width;
                for (int x = x0; x < x0 + w; x++) {
                    int argb = pixels[row + x];
                    if (((argb >>> 24) & 0xFF) <= 8) continue;
                    r += (argb >> 16) & 0xFF;
                    g += (argb >> 8) & 0xFF;
                    b += argb & 0xFF;
                    n++;
                }
            }
            if (n == 0) return null;
            int mr = (int) (r / n), mg = (int) (g / n), mb = (int) (b / n);

            double variance = 0;
            for (int y = y0; y < y0 + h; y++) {
                int row = y * width;
                for (int x = x0; x < x0 + w; x++) {
                    int argb = pixels[row + x];
                    if (((argb >>> 24) & 0xFF) <= 8) continue;
                    double dr = ((argb >> 16) & 0xFF) - mr;
                    double dg = ((argb >> 8) & 0xFF) - mg;
                    double db = (argb & 0xFF) - mb;
                    variance += dr * dr + dg * dg + db * db;
                }
            }
            return new int[] { mr, mg, mb, (int) Math.round(Math.sqrt(variance / n)) };
        }
    }

    private static Atlas readAtlas() {
        Minecraft mc = Minecraft.getMinecraft();
        mc.getTextureManager()
            .bindTexture(TextureMap.locationBlocksTexture);
        int w = GL11.glGetTexLevelParameteri(GL11.GL_TEXTURE_2D, 0, GL11.GL_TEXTURE_WIDTH);
        int h = GL11.glGetTexLevelParameteri(GL11.GL_TEXTURE_2D, 0, GL11.GL_TEXTURE_HEIGHT);
        if (w <= 0 || h <= 0) return null;

        IntBuffer buffer = BufferUtils.createIntBuffer(w * h);
        GL11.glGetTexImage(GL11.GL_TEXTURE_2D, 0, GL12.GL_BGRA, GL12.GL_UNSIGNED_INT_8_8_8_8_REV, buffer);
        int[] pixels = new int[w * h];
        buffer.get(pixels);
        return new Atlas(w, h, pixels);
    }

    /** Faces whose colour the game decides from the world, not the texture. */
    private static boolean isWorldTinted(Block block, int meta, World world, int x, int y, int z) {
        try {
            return block.colorMultiplier(world, x, y, z) != block.getRenderColor(meta);
        } catch (Throwable e) {
            return true; // if asking crashes, it is not a block we want in a palette
        }
    }

    /** Only blocks that fill their cell and render as an ordinary cube are usable. */
    private static boolean isPlainCube(Block block, int meta) {
        try {
            return block.isOpaqueCube() && block.renderAsNormalBlock() && !block.hasTileEntity(meta);
        } catch (Throwable e) {
            return false;
        }
    }

    /** Runs on the client thread. Writes the file and reports into chat itself. */
    public static void dump(World world, ChunkCoordinates where, String name) {
        Minecraft mc = Minecraft.getMinecraft();
        Atlas atlas = readAtlas();
        if (atlas == null) {
            say(mc, "could not read the block atlas from the GPU");
            return;
        }

        List<String> entries = new ArrayList<String>();
        int blocks = 0, skippedShape = 0, skippedTinted = 0, skippedNoTexture = 0;

        for (Object key : Block.blockRegistry.getKeys()) {
            String registryName = String.valueOf(key);
            Block block = (Block) Block.blockRegistry.getObject(key);
            if (block == null || block.getMaterial() == Material.air) continue;

            int id = Block.getIdFromBlock(block);
            if (id <= 0) continue;

            boolean any = false;
            Set<String> seen = new HashSet<String>();
            for (int meta = 0; meta < 16; meta++) {
                if (!isPlainCube(block, meta)) {
                    if (meta == 0) skippedShape++;
                    continue;
                }
                if (isWorldTinted(block, meta, world, where.posX, where.posY, where.posZ)) {
                    if (meta == 0) skippedTinted++;
                    continue;
                }

                IIcon icon;
                try {
                    icon = block.getIcon(2, meta); // 2 = a side face, the one you mostly see
                } catch (Throwable e) {
                    continue;
                }
                if (!(icon instanceof TextureAtlasSprite)) {
                    if (meta == 0) skippedNoTexture++;
                    continue;
                }

                // Most blocks return one icon for every meta; keep the first of each.
                String iconName = icon.getIconName();
                int tint = block.getRenderColor(meta);
                if (!seen.add(iconName + "#" + tint)) continue;

                int[] rgb = atlas.mean((TextureAtlasSprite) icon);
                if (rgb == null) {
                    skippedNoTexture++;
                    continue;
                }
                if (tint != 0xFFFFFF && tint != 0) {
                    rgb[0] = rgb[0] * ((tint >> 16) & 0xFF) / 255;
                    rgb[1] = rgb[1] * ((tint >> 8) & 0xFF) / 255;
                    rgb[2] = rgb[2] * (tint & 0xFF) / 255;
                }

                String label;
                try {
                    label = block.getLocalizedName();
                } catch (Throwable e) {
                    label = registryName;
                }
                entries.add(
                    String.format(
                        "  {\"block\": %s, \"id\": %d, \"meta\": %d, \"label\": %s, \"texture\": %s, "
                            + "\"rgb\": [%d, %d, %d], \"spread\": %d}",
                        quote(registryName),
                        id,
                        meta,
                        quote(label),
                        quote(iconName),
                        rgb[0],
                        rgb[1],
                        rgb[2],
                        rgb[3]));
                any = true;
            }
            if (any) blocks++;
        }

        File out = new File(Obj2LT.modelDir, name.endsWith(".json") ? name : name + ".json");
        try {
            write(out, name, entries);
        } catch (IOException e) {
            say(mc, "could not write " + out + ": " + e.getMessage());
            return;
        }

        say(mc, entries.size() + " entries from " + blocks + " blocks -> " + out.getName());
        say(
            mc,
            "atlas " + atlas.width
                + "x"
                + atlas.height
                + "; skipped "
                + skippedShape
                + " not full cubes, "
                + skippedTinted
                + " world-tinted, "
                + skippedNoTexture
                + " without texture");
        say(mc, "copy it to converter/palettes/ and use --palette " + name);
    }

    private static void write(File out, String name, List<String> entries) throws IOException {
        Writer writer = new OutputStreamWriter(new FileOutputStream(out), Charset.forName("UTF-8"));
        try {
            writer.write("{\n");
            writer.write(" \"name\": " + quote(name) + ",\n");
            writer.write(
                " \"description\": \"Dumped in game with /blockpalette. Full opaque cubes with no "
                    + "tile entity; world-tinted blocks excluded. Numeric ids are only valid for "
                    + "worlds created by this exact pack instance.\",\n");
            writer.write(" \"entries\": [\n");
            for (int i = 0; i < entries.size(); i++) {
                writer.write(entries.get(i));
                writer.write(i + 1 < entries.size() ? ",\n" : "\n");
            }
            writer.write(" ]\n}\n");
        } finally {
            writer.close();
        }
    }

    private static void say(Minecraft mc, String message) {
        if (mc.thePlayer != null) mc.thePlayer.addChatMessage(new ChatComponentText("[obj2lt] " + message));
        System.out.println("[obj2lt] " + message);
    }

    private static String quote(String s) {
        return "\"" + escape(s) + "\"";
    }

    private static String escape(String s) {
        StringBuilder out = new StringBuilder(s.length() + 8);
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"' || c == '\\') out.append('\\')
                .append(c);
            else if (c < 0x20) out.append(' ');
            else out.append(c);
        }
        return out.toString();
    }
}
