package com.orderedset.obj2lt;

import java.io.File;
import java.io.IOException;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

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
import net.minecraft.world.gen.ChunkProviderServer;

import com.creativemd.creativecore.lib.Vector3d;
import com.creativemd.littletiles.LittleTiles;
import com.creativemd.littletiles.client.util3d.Mesh3dUtil;
import com.creativemd.littletiles.client.util3d.Triangle3d;
import com.creativemd.littletiles.common.items.ItemRecipe;
import com.creativemd.littletiles.common.tileentity.TileEntityLittleTiles;
import com.creativemd.littletiles.common.utils.LittleTile;
import com.creativemd.littletiles.common.utils.LittleTileBlockColored;
import com.creativemd.littletiles.common.utils.LittleTileCutoutInfo;
import com.creativemd.littletiles.common.utils.LittleTilePreview;
import com.creativemd.littletiles.common.utils.small.LittleTileBox;
import com.creativemd.littletiles.common.utils.small.LittleTileSize;

public class CommandLTImport extends CommandBase {

    private static final int DEFAULT_PIECE_BLOCKS = 4;
    private static final double REACH = 128.0;

    @Override
    public String getCommandName() {
        return "ltimport";
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return "/ltimport <list|place|batch|give|chest|shapes|dumpmesh|verify|verifyblueprint> [name] [args]";
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 2;
    }

    @Override
    public List<String> addTabCompletionOptions(ICommandSender sender, String[] args) {
        if (args.length == 1) {
            return getListOfStringsMatchingLastWord(
                args,
                "list",
                "place",
                "batch",
                "give",
                "chest",
                "shapes",
                "dumpmesh",
                "verify",
                "verifyblueprint");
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
            } else if ("batch".equals(args[0])) {
                doBatch(sender, args);
            } else if ("shapes".equals(args[0])) {
                doShapes(sender, args);
            } else if ("dumpmesh".equals(args[0])) {
                doDumpMesh(sender, args);
            } else if ("verify".equals(args[0])) {
                doVerify(sender, args);
            } else if ("verifyblueprint".equals(args[0])) {
                doVerifyBlueprint(sender, args);
            } else {
                throw new WrongUsageException(getCommandUsage(sender));
            }
        } catch (WrongUsageException e) {
            throw e;
        } catch (Exception e) {
            error(
                sender,
                e.getClass()
                    .getSimpleName() + ": "
                    + e.getMessage());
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
        if (args.length < 2) {
            throw new WrongUsageException("/ltimport place <name> [x y z] [rx=deg] [ry=deg] [rz=deg]");
        }

        List<String> positional = new ArrayList<String>();
        Map<String, String> options = new HashMap<String, String>();
        for (int i = 2; i < args.length; i++) {
            int equals = args[i].indexOf('=');
            if (equals > 0) {
                options.put(
                    args[i].substring(0, equals)
                        .toLowerCase(),
                    args[i].substring(equals + 1));
            } else {
                positional.add(args[i]);
            }
        }

        ModelFile model = ModelFile.read(args[1])
            .rotated(resolveRotation(sender, options));
        Block block = TileBuilder.resolveBlock(model);
        World world = sender.getEntityWorld();

        int[] origin;
        if (positional.size() >= 3) {
            origin = new int[] { parseInt(sender, positional.get(0)), parseInt(sender, positional.get(1)),
                parseInt(sender, positional.get(2)) };
        } else {
            origin = placementOrigin(sender);
            if (origin == null) {
                error(sender, "Look at a block within " + (int) REACH + " blocks, or pass explicit x y z.");
                return;
            }
        }

        int[] result = placeModel(world, model, block, origin[0], origin[1], origin[2]);

        info(
            sender,
            String.format(
                "Placed %s: %d boxes -> %d tiles across %d blocks, plus %d plain block(s), at %d %d %d.",
                model.name,
                model.count(),
                result[0],
                result[1],
                result[4],
                origin[0],
                origin[1],
                origin[2]));
        if (result[2] > 0) warn(sender, result[2] + " block(s) skipped: outside the world height.");
        if (result[3] > 0) {
            warn(sender, result[3] + " block(s) skipped: setBlock did not create a tile entity there.");
        }
        if (result[5] > 0) {
            warn(sender, result[5] + " block(s) skipped: palette entry is not registered in this pack.");
        }
    }

    /**
     * Writes one model into the world.
     *
     * Returns {tiles, tile blocks written, out of range, no tile entity, plain blocks
     * written, unresolved palette entries}. The skip reasons are counted separately
     * because they mean completely different things: out of range is the model overflowing
     * the world height, a missing tile entity means setBlock itself did not take, and an
     * unresolved palette entry means the file was built for a pack this one is not.
     */
    private int[] placeModel(World world, ModelFile model, Block block, int ox, int oy, int oz) {
        int tiles = 0;
        int written = 0;
        int outOfRange = 0;
        int noTileEntity = 0;
        int plainBlocks = 0;
        int unresolved = 0;

        // Chunks must be loaded explicitly. ChunkProviderServer.provideChunk hands back
        // defaultEmptyChunk for anything not already loaded once the server has finished
        // starting, and an EmptyChunk swallows writes without complaint — so setBlock into
        // unloaded terrain silently does nothing. Near spawn it happens to work, which is
        // what made this look intermittent.
        ChunkProviderServer provider = world.getChunkProvider() instanceof ChunkProviderServer
            ? (ChunkProviderServer) world.getChunkProvider()
            : null;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            int x = ox + cell.x;
            int y = oy + cell.y;
            int z = oz + cell.z;

            if (y < 0 || y >= world.getHeight()) {
                outOfRange++;
                continue;
            }

            if (provider != null) provider.loadChunk(x >> 4, z >> 4);

            boolean set = world.setBlock(x, y, z, LittleTiles.blockTile, 0, 2);
            TileEntity tileEntity = world.getTileEntity(x, y, z);
            if (!(tileEntity instanceof TileEntityLittleTiles)) {
                if (noTileEntity == 0) {
                    System.out.println(
                        "[obj2lt] first failure at " + x
                            + ","
                            + y
                            + ","
                            + z
                            + " setBlock="
                            + set
                            + " block="
                            + Block.blockRegistry.getNameForObject(world.getBlock(x, y, z))
                            + " te="
                            + tileEntity
                            + " loaded="
                            + world.blockExists(x, y, z));
                }
                noTileEntity++;
                continue;
            }

            TileEntityLittleTiles te = (TileEntityLittleTiles) tileEntity;
            ArrayList<LittleTile> placed = TileBuilder.tilesFor(cell, block, model.meta, model);
            for (LittleTile tile : placed) {
                tile.te = te;
            }
            te.setTiles(new ArrayList<LittleTile>(placed));
            te.updateTiles();
            world.markBlockForUpdate(x, y, z);

            tiles += placed.size();
            written++;
        }

        // The whole-block layer. No tile entity, no split by block: a cell is one setBlock.
        if (model.blockCount() > 0) {
            TileBuilder.PaletteEntry[] palette = TileBuilder.resolvePalette(model);
            for (int i = 0; i < model.blocks.length; i += ModelFile.BLOCK_STRIDE) {
                TileBuilder.PaletteEntry entry = palette[model.blocks[i + 3]];
                if (entry == null) {
                    unresolved++;
                    continue;
                }
                int x = ox + model.blocks[i];
                int y = oy + model.blocks[i + 1];
                int z = oz + model.blocks[i + 2];
                if (y < 0 || y >= world.getHeight()) {
                    outOfRange++;
                    continue;
                }
                if (provider != null) provider.loadChunk(x >> 4, z >> 4);
                if (world.setBlock(x, y, z, entry.block, entry.meta, 2)) plainBlocks++;
            }
        }

        return new int[] { tiles, written, outOfRange, noTileEntity, plainBlocks, unresolved };
    }

    /**
     * Places a whole scene from a CSV manifest.
     *
     * Always dry-runs unless told otherwise. A scene manifest can easily describe more
     * tiles than a world will render, and every placement is a destructive world edit, so
     * the totals are worth seeing before any of it lands.
     */
    private void doBatch(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) {
            throw new WrongUsageException(
                "/ltimport batch <manifest> [go] [at=x,y,z|origin=here] [limit=N] [only=prefix]");
        }

        Map<String, String> options = new HashMap<String, String>();
        boolean commit = false;
        for (int i = 2; i < args.length; i++) {
            int equals = args[i].indexOf('=');
            if (equals > 0) options.put(
                args[i].substring(0, equals)
                    .toLowerCase(),
                args[i].substring(equals + 1));
            else if ("go".equalsIgnoreCase(args[i])) commit = true;
        }

        int limit = options.containsKey("limit") ? Integer.parseInt(options.get("limit")) : Integer.MAX_VALUE;
        String only = options.get("only");

        // Manifest coordinates are absolute by default, since a scene's layout belongs to
        // the manifest rather than to wherever the player is standing. But an extractor's
        // coordinates are in the source game's world space, which is rarely where you want
        // the thing in Minecraft, so the whole scene can be shifted as a unit.
        int[] shift = new int[] { 0, 0, 0 };
        if (options.containsKey("at")) {
            String[] parts = options.get("at")
                .split(",");
            if (parts.length != 3) throw new WrongUsageException("at= expects x,y,z");
            for (int i = 0; i < 3; i++) shift[i] = Integer.parseInt(parts[i].trim());
        } else if ("here".equalsIgnoreCase(options.get("origin"))) {
            int[] here = placementOrigin(sender);
            if (here == null) {
                error(sender, "Look at a block to use origin=here, or pass at=x,y,z.");
                return;
            }
            shift = here;
        }

        Manifest manifest = Manifest.read(args[1]);
        for (String problem : manifest.problems) {
            warn(sender, "manifest " + problem);
        }
        if (manifest.snapped > 0) {
            warn(
                sender,
                String.format(
                    "%d rotation(s) snapped to quarter turns, worst by %.1f degrees.",
                    manifest.snapped,
                    manifest.worstSnap));
        }

        World world = sender.getEntityWorld();
        Map<String, ModelFile> cache = new HashMap<String, ModelFile>();
        Set<String> missing = new LinkedHashSet<String>();

        long totalTiles = 0;
        int considered = 0;
        int placedModels = 0;
        long placedTiles = 0;
        long placedPlainBlocks = 0;
        int skippedBlocks = 0;

        for (Manifest.Entry entry : manifest.entries) {
            if (only != null && !entry.model.startsWith(only)) continue;
            if (considered >= limit) break;
            considered++;

            ModelFile base = cache.get(entry.model);
            if (base == null) {
                if (missing.contains(entry.model)) continue;
                try {
                    base = ModelFile.read(entry.model);
                    cache.put(entry.model, base);
                } catch (IOException e) {
                    missing.add(entry.model);
                    continue;
                }
            }

            ModelFile model = base.rotated(entry.rotation);
            totalTiles += model.count();

            if (commit) {
                int[] result = placeModel(
                    world,
                    model,
                    TileBuilder.resolveBlock(model),
                    entry.x + shift[0],
                    entry.y + shift[1],
                    entry.z + shift[2]);
                placedTiles += result[0];
                placedPlainBlocks += result[4];
                skippedBlocks += result[2] + result[3] + result[5];
                placedModels++;
            }
        }

        for (String name : missing) {
            error(sender, "missing model: " + name + ModelFile.EXTENSION);
        }

        if (commit) {
            info(
                sender,
                String.format(
                    "Batch %s: placed %d model(s), %d tiles, %d plain block(s), %d distinct model file(s), offset %d %d %d.",
                    args[1],
                    placedModels,
                    placedTiles,
                    placedPlainBlocks,
                    cache.size(),
                    shift[0],
                    shift[1],
                    shift[2]));
            if (skippedBlocks > 0) warn(sender, skippedBlocks + " block(s) skipped (outside the world).");
        } else {
            info(
                sender,
                String.format(
                    "Dry run of %s: %d placement(s), %d distinct model(s), %d missing, ~%d tiles total.",
                    args[1],
                    considered,
                    cache.size(),
                    missing.size(),
                    totalTiles));
            info(
                sender,
                "Add 'go' to actually place. at=x,y,z or origin=here shifts the whole scene;"
                    + " limit=N and only=prefix narrow it down first.");
        }
    }

    /**
     * Reads the tiles back out of the world and compares them against the model file.
     *
     * This is the end-to-end check: it proves the tiles were not merely accepted without
     * an exception, but survived construction with the exact boxes and colours intended.
     */
    private void doVerify(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 5) {
            throw new WrongUsageException("/ltimport verify <name> <x> <y> <z> [rx=deg] [ry=deg] [rz=deg]");
        }

        // Explicit rotation only, never the automatic player-facing yaw: verify has no way
        // to know which direction the placer was looking, so guessing would report false
        // failures on a correctly placed model.
        Map<String, String> options = new HashMap<String, String>();
        for (int i = 5; i < args.length; i++) {
            int equals = args[i].indexOf('=');
            if (equals > 0) options.put(
                args[i].substring(0, equals)
                    .toLowerCase(),
                args[i].substring(equals + 1));
        }
        Rotation rotation = Rotation
            .ofDegrees(optionDegrees(options, "rx"), optionDegrees(options, "ry"), optionDegrees(options, "rz"));

        ModelFile model = ModelFile.read(args[1])
            .rotated(rotation);
        World world = sender.getEntityWorld();
        int ox = parseInt(sender, args[2]), oy = parseInt(sender, args[3]), oz = parseInt(sender, args[4]);

        int matched = 0;
        int missing = 0;
        int unexpected = 0;
        int wrongShape = 0;
        int missingBlocks = 0;
        int expectedTotal = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            expectedTotal += cell.boxes.size();
            List<String> expected = new ArrayList<String>(cell.boxes.size());
            for (int[] b : cell.boxes) {
                expected.add(
                    describe(b[0], b[1], b[2], b[3], b[4], b[5], b[6])
                        + describeCutout(TileBuilder.cutoutFor(model, b[7], cell.x, cell.y, cell.z, b)));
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
                        rgb) + describeCutout(tile.getCutoutInfo()));
            }

            // Match the whole signature first, then fall back to the box-only prefix. A tile
            // in the right place with the wrong cutout is one defect, and reporting it as a
            // missing tile plus an unexpected tile buries the cause in the noise.
            List<String> remaining = new ArrayList<String>(actual);
            List<String> deferred = new ArrayList<String>();
            for (String want : expected) {
                if (remaining.remove(want)) matched++;
                else deferred.add(want);
            }
            for (String want : deferred) {
                String prefix = boxPrefix(want);
                int found = -1;
                for (int i = 0; i < remaining.size(); i++) {
                    if (boxPrefix(remaining.get(i)).equals(prefix)) {
                        found = i;
                        break;
                    }
                }
                if (found < 0) {
                    missing++;
                } else {
                    if (wrongShape == 0) {
                        error(sender, "  wanted " + want);
                        error(sender, "  got    " + remaining.get(found));
                    }
                    remaining.remove(found);
                    wrongShape++;
                }
            }
            unexpected += remaining.size();
        }

        // Compare against the post-split tile count: one box spanning a block boundary
        // becomes several tiles, so model.count() is not the number to expect in world.
        String summary = String.format(
            "verify %s: %d/%d tiles matched, %d missing, %d unexpected, %d wrong shape, %d blocks absent",
            model.name,
            matched,
            expectedTotal,
            missing,
            unexpected,
            wrongShape,
            missingBlocks);

        boolean strict = false;
        for (int i = 5; i < args.length; i++) if ("strict".equals(args[i])) strict = true;
        if (strict) reportMeshes(sender, world, model, ox, oy, oz);

        if (missing == 0 && unexpected == 0 && wrongShape == 0 && missingBlocks == 0) {
            info(sender, "OK " + summary);
        } else {
            error(sender, "FAIL " + summary);
        }
    }

    /**
     * Checks the blueprint items without needing a player to right-click them.
     *
     * Builds the pieces, reads each back through LittleTiles' own
     * {@link ItemRecipe#getPreview} — the same call the placement path uses — reassembles
     * the previews into model coordinates, and diffs the result against the source file.
     * That covers the blueprint NBT layout and the piece clipping maths.
     *
     * It also compares {@link ItemRecipe#getSize} against each piece's true extent. That
     * method truncates coordinates to a signed byte, so a disagreement means the piece is
     * large enough to trip the overflow described in docs/FORMAT.md.
     */
    private void doVerifyBlueprint(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport verifyblueprint <name> [pieceBlocks]");

        ModelFile model = ModelFile.read(args[1]);
        int pieceBlocks = args.length >= 3 ? parseIntBounded(sender, args[2], 1, TileBuilder.MAX_PIECE_UNITS / 16)
            : DEFAULT_PIECE_BLOCKS;

        long volume = 0;
        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            volume += (long) (model.boxes[i + 3] - model.boxes[i]) * (model.boxes[i + 4] - model.boxes[i + 1])
                * (model.boxes[i + 5] - model.boxes[i + 2]);
        }
        if (volume > 8_000_000L) {
            error(sender, "model is too large to voxel-diff (" + volume + " units); use a smaller test model");
            return;
        }

        Map<Long, Integer> expected = new HashMap<Long, Integer>();
        for (int i = 0; i < model.boxes.length; i += ModelFile.STRIDE) {
            addVoxels(
                expected,
                model.boxes[i],
                model.boxes[i + 1],
                model.boxes[i + 2],
                model.boxes[i + 3],
                model.boxes[i + 4],
                model.boxes[i + 5],
                model.boxes[i + 6]);
        }

        List<TileBuilder.Piece> pieces = TileBuilder.blueprintPieces(model, pieceBlocks);
        warnIfBlocksDropped(sender, model);
        Map<Long, Integer> actual = new HashMap<Long, Integer>();
        int overflowing = 0;
        int overlaps = 0;
        int oversized = 0;
        int biggest = 0;

        for (TileBuilder.Piece piece : pieces) {
            // Placing sends the whole stack in a C17 packet, capped at 32k. See
            // TileBuilder.MAX_PIECE_BYTES.
            biggest = Math.max(biggest, piece.bytes);
            if (piece.bytes > TileBuilder.MAX_PIECE_BYTES) oversized++;

            List<LittleTilePreview> previews = ItemRecipe.getPreview(piece.stack);
            if (previews == null) {
                error(sender, "piece " + piece.stack.getDisplayName() + " has no readable preview");
                return;
            }

            int maxX = 0, maxY = 0, maxZ = 0, minX = Integer.MAX_VALUE, minY = Integer.MAX_VALUE,
                minZ = Integer.MAX_VALUE;
            for (LittleTilePreview preview : previews) {
                LittleTileBox box = preview.box;
                minX = Math.min(minX, box.minX);
                minY = Math.min(minY, box.minY);
                minZ = Math.min(minZ, box.minZ);
                maxX = Math.max(maxX, box.maxX);
                maxY = Math.max(maxY, box.maxY);
                maxZ = Math.max(maxZ, box.maxZ);

                int rgb = preview.nbt.hasKey("color") ? preview.nbt.getInteger("color") : ModelFile.UNCOLORED;
                if (!addVoxels(
                    actual,
                    box.minX + piece.blockX * TileBuilder.GRID,
                    box.minY + piece.blockY * TileBuilder.GRID,
                    box.minZ + piece.blockZ * TileBuilder.GRID,
                    box.maxX + piece.blockX * TileBuilder.GRID,
                    box.maxY + piece.blockY * TileBuilder.GRID,
                    box.maxZ + piece.blockZ * TileBuilder.GRID,
                    rgb)) {
                    overlaps++;
                }
            }

            // ItemRecipe.getSize is the byte-truncating path; if it disagrees with the
            // real extent, this piece would be misplaced in world.
            LittleTileSize reported = ItemRecipe.getSize(piece.stack);
            if (reported.sizeX != maxX - minX || reported.sizeY != maxY - minY || reported.sizeZ != maxZ - minZ) {
                overflowing++;
            }
        }

        int missing = 0;
        int wrongColor = 0;
        for (Map.Entry<Long, Integer> entry : expected.entrySet()) {
            Integer got = actual.remove(entry.getKey());
            if (got == null) missing++;
            else if (!got.equals(entry.getValue())) wrongColor++;
        }

        String summary = String.format(
            "verifyblueprint %s: %d pieces, %d/%d voxels matched, %d missing, %d extra, %d wrong colour, "
                + "%d overlapping, %d size-overflowed, %d over packet budget (largest %d/%d bytes)",
            model.name,
            pieces.size(),
            expected.size() - missing - wrongColor,
            expected.size(),
            missing,
            actual.size(),
            wrongColor,
            overlaps,
            overflowing,
            oversized,
            biggest,
            TileBuilder.MAX_PIECE_BYTES);

        if (missing == 0 && actual.isEmpty()
            && wrongColor == 0
            && overlaps == 0
            && overflowing == 0
            && oversized == 0) {
            info(sender, "OK " + summary);
        } else {
            error(sender, "FAIL " + summary);
        }
    }

    /** Returns false if any voxel in the range was already occupied. */
    private static boolean addVoxels(Map<Long, Integer> into, int minX, int minY, int minZ, int maxX, int maxY,
        int maxZ, int rgb) {
        boolean clean = true;
        for (int x = minX; x < maxX; x++) {
            for (int y = minY; y < maxY; y++) {
                for (int z = minZ; z < maxZ; z++) {
                    long key = (((long) x & 0x1FFFFF) << 42) | (((long) y & 0x1FFFFF) << 21) | ((long) z & 0x1FFFFF);
                    if (into.put(key, rgb) != null) clean = false;
                }
            }
        }
        return clean;
    }

    private static String describe(int minX, int minY, int minZ, int maxX, int maxY, int maxZ, int rgb) {
        return minX + "," + minY + "," + minZ + "," + maxX + "," + maxY + "," + maxZ + ",#" + Integer.toHexString(rgb);
    }

    /**
     * Measure what LittleTiles actually builds for each placed sloped tile.
     *
     * {@code verify} on its own cannot settle whether the cutout means what we think it does:
     * it compares our expectation against a tile built from that same expectation, so a
     * misunderstanding of {@code pos} or of a multi-block {@code size} passes cleanly. This
     * runs the mod's own CSG instead and reports each tile's real bounds and volume, which is
     * the only thing that distinguishes "a ramp across three blocks" from "the same half-block
     * wedge three times".
     *
     * {@code Mesh3dUtil} lives in a {@code client.} package but is safe here:
     * {@code initializeMeshes} is called unconditionally from {@code LittleTiles.Init}, and
     * {@code meshFromTile} passes a null block, which {@code createMesh} checks before doing
     * anything with textures. A LinkageError is still caught, because "this only works on a
     * client" is a useful thing to learn rather than a crash.
     */
    private void reportMeshes(ICommandSender sender, World world, ModelFile model, int ox, int oy, int oz) {
        double total = 0.0;
        int measured = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            TileEntity tileEntity = world.getTileEntity(ox + cell.x, oy + cell.y, oz + cell.z);
            if (!(tileEntity instanceof TileEntityLittleTiles)) continue;

            for (LittleTile tile : ((TileEntityLittleTiles) tileEntity).getTiles()) {
                LittleTileCutoutInfo cutout = tile.getCutoutInfo();
                if (cutout == null) continue;

                List<Triangle3d> triangles;
                try {
                    triangles = Mesh3dUtil.meshFromTile(tile.boundingBox, cutout)
                        .getTriangles();
                } catch (LinkageError unavailable) {
                    error(sender, "  mesh oracle unavailable in this environment: " + unavailable);
                    return;
                }

                double[] low = { Double.MAX_VALUE, Double.MAX_VALUE, Double.MAX_VALUE };
                double[] high = { -Double.MAX_VALUE, -Double.MAX_VALUE, -Double.MAX_VALUE };
                double volume = 0.0;
                for (Triangle3d triangle : triangles) {
                    Vector3d a = triangle.getP1(), b = triangle.getP2(), c = triangle.getP3();
                    // Signed tetrahedron volume against the origin, summed over a closed
                    // surface: the divergence theorem, and cheaper than any hull.
                    volume += (a.x * (b.y * c.z - b.z * c.y) + a.y * (b.z * c.x - b.x * c.z)
                        + a.z * (b.x * c.y - b.y * c.x)) / 6.0;
                    for (Vector3d p : new Vector3d[] { a, b, c }) {
                        low[0] = Math.min(low[0], p.x);
                        low[1] = Math.min(low[1], p.y);
                        low[2] = Math.min(low[2], p.z);
                        high[0] = Math.max(high[0], p.x);
                        high[1] = Math.max(high[1], p.y);
                        high[2] = Math.max(high[2], p.z);
                    }
                }

                volume = Math.abs(volume);
                total += volume;
                measured++;
                info(
                    sender,
                    String.format(
                        "  block %d,%d,%d pos %d,%d,%d: %d tris, bounds %.3f-%.3f %.3f-%.3f %.3f-%.3f, volume %.4f",
                        Integer.valueOf(cell.x),
                        Integer.valueOf(cell.y),
                        Integer.valueOf(cell.z),
                        Integer.valueOf(cutout.pos.x),
                        Integer.valueOf(cutout.pos.y),
                        Integer.valueOf(cutout.pos.z),
                        Integer.valueOf(triangles.size()),
                        Double.valueOf(low[0]),
                        Double.valueOf(high[0]),
                        Double.valueOf(low[1]),
                        Double.valueOf(high[1]),
                        Double.valueOf(low[2]),
                        Double.valueOf(high[2]),
                        Double.valueOf(volume)));
            }
        }
        info(
            sender,
            String.format(
                "  %d sloped tiles, total solid volume %.4f blocks",
                Integer.valueOf(measured),
                Double.valueOf(total)));
    }

    /**
     * Export the placed tiles' real geometry as an OBJ.
     *
     * The only way to see what LittleTiles actually built, short of standing in front of it.
     * `verify` compares our expectation against a tile built from that same expectation, and
     * the converter's own preview rasterises to the 1/16 grid, so both can agree perfectly
     * while the geometry is something else. This writes the mod's own `Mesh3d` out and can be
     * rendered by anything.
     *
     * Sloped tiles go through the CSG; plain boxes are written as cubes so a dump can be
     * compared against the source model as a whole.
     */
    private void doDumpMesh(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 5) throw new WrongUsageException("/ltimport dumpmesh <name> <x> <y> <z> [slopesonly]");

        ModelFile model = ModelFile.read(args[1]);
        World world = sender.getEntityWorld();
        int ox = parseInt(sender, args[2]), oy = parseInt(sender, args[3]), oz = parseInt(sender, args[4]);
        boolean slopesOnly = args.length > 5 && "slopesonly".equals(args[5]);

        File out = new File(Obj2LT.modelDir, model.name + (slopesOnly ? "_slopes" : "") + "_mesh.obj");
        PrintWriter writer = new PrintWriter(out);
        int vertices = 0, tiles = 0;

        try {
            writer.println("# " + model.name + " as LittleTiles built it");
            for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
                TileEntity tileEntity = world.getTileEntity(ox + cell.x, oy + cell.y, oz + cell.z);
                if (!(tileEntity instanceof TileEntityLittleTiles)) continue;

                for (LittleTile tile : ((TileEntityLittleTiles) tileEntity).getTiles()) {
                    LittleTileCutoutInfo cutout = tile.getCutoutInfo();
                    if (cutout == null && slopesOnly) continue;

                    List<Triangle3d> triangles = cutout != null ? Mesh3dUtil.meshFromTile(tile.boundingBox, cutout)
                        .getTriangles() : boxTriangles(tile.boundingBox);

                    for (Triangle3d triangle : triangles) {
                        for (Vector3d point : new Vector3d[] { triangle.getP1(), triangle.getP2(), triangle.getP3() }) {
                            writer.printf(
                                "v %.5f %.5f %.5f%n",
                                Double.valueOf(point.x + cell.x),
                                Double.valueOf(point.y + cell.y),
                                Double.valueOf(point.z + cell.z));
                        }
                        writer.printf(
                            "f %d %d %d%n",
                            Integer.valueOf(vertices + 1),
                            Integer.valueOf(vertices + 2),
                            Integer.valueOf(vertices + 3));
                        vertices += 3;
                    }
                    tiles++;
                }
            }
        } finally {
            writer.close();
        }
        info(
            sender,
            String.format(
                "wrote %s: %d tiles, %d triangles",
                out.getName(),
                Integer.valueOf(tiles),
                Integer.valueOf(vertices / 3)));
    }

    /** A plain tile's box as triangles, in the same block-local space the CSG produces. */
    private static List<Triangle3d> boxTriangles(LittleTileBox box) {
        double x0 = box.minX / 16.0, y0 = box.minY / 16.0, z0 = box.minZ / 16.0;
        double x1 = box.maxX / 16.0, y1 = box.maxY / 16.0, z1 = box.maxZ / 16.0;
        double[][] corner = { { x0, y0, z0 }, { x1, y0, z0 }, { x1, y1, z0 }, { x0, y1, z0 }, { x0, y0, z1 },
            { x1, y0, z1 }, { x1, y1, z1 }, { x0, y1, z1 } };
        int[][] quads = { { 0, 1, 2, 3 }, { 5, 4, 7, 6 }, { 4, 0, 3, 7 }, { 1, 5, 6, 2 }, { 4, 5, 1, 0 },
            { 3, 2, 6, 7 } };

        List<Triangle3d> out = new ArrayList<Triangle3d>(12);
        for (int[] quad : quads) {
            Vector3d a = vec(corner[quad[0]]), b = vec(corner[quad[1]]), c = vec(corner[quad[2]]),
                d = vec(corner[quad[3]]);
            out.add(new Triangle3d(a, b, c));
            out.add(new Triangle3d(a, c, d));
        }
        return out;
    }

    private static Vector3d vec(double[] xyz) {
        return new Vector3d(xyz[0], xyz[1], xyz[2]);
    }

    /**
     * Report a model's shape layer without touching the world.
     *
     * The cheapest check there is, and the one to run first: it resolves every shape id
     * against the running LittleTiles and every rotation against the orientation table, so a
     * file the mod cannot place fails here, in one line, rather than half-way through a
     * quarter-million {@code setBlock} calls.
     */
    private void doShapes(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport shapes <name> [rx=90 ry=180 rz=0]");

        Map<String, String> options = new HashMap<String, String>();
        for (int i = 2; i < args.length; i++) {
            int equals = args[i].indexOf('=');
            if (equals > 0) options.put(
                args[i].substring(0, equals)
                    .toLowerCase(),
                args[i].substring(equals + 1));
        }
        ModelFile model = ModelFile.read(args[1])
            .rotated(
                Rotation.ofDegrees(
                    optionDegrees(options, "rx"),
                    optionDegrees(options, "ry"),
                    optionDegrees(options, "rz")));

        if (model.shapeCount() == 0) {
            info(sender, model.name + ": no shapes, every box is a plain cube");
            return;
        }

        // Group by everything but the box, since one logical ramp is many boxes sharing a
        // single shape instance -- that grouping is the thing worth seeing.
        Map<String, int[]> counts = new java.util.LinkedHashMap<String, int[]>();
        for (int i = 0; i < model.shapes.length; i += ModelFile.SHAPE_STRIDE) {
            int[] rotation = java.util.Arrays.copyOfRange(model.shapes, i + 8, i + 17);
            String key = String.format(
                "%-22s orientation %2d  size %dx%dx%d  origin %d,%d,%d",
                ShapeCatalog.name(model.shapes[i + 1]),
                Integer.valueOf(Orientation.idFor(rotation)),
                Integer.valueOf(model.shapes[i + 5]),
                Integer.valueOf(model.shapes[i + 6]),
                Integer.valueOf(model.shapes[i + 7]),
                Integer.valueOf(model.shapes[i + 2]),
                Integer.valueOf(model.shapes[i + 3]),
                Integer.valueOf(model.shapes[i + 4]));
            int[] count = counts.get(key);
            if (count == null) counts.put(key, count = new int[1]);
            count[0]++;
        }

        info(sender, model.name + ": " + model.shapeCount() + " shaped boxes of " + model.count());
        int shown = 0;
        for (Map.Entry<String, int[]> entry : counts.entrySet()) {
            if (shown++ >= 20) {
                info(sender, "  ... and " + (counts.size() - 20) + " more distinct shapes");
                break;
            }
            info(sender, "  " + entry.getValue()[0] + "x  " + entry.getKey());
        }
    }

    /** The box-and-colour part of a signature, dropping any cutout suffix. */
    private static String boxPrefix(String signature) {
        int cutout = signature.indexOf(",S");
        return cutout < 0 ? signature : signature.substring(0, cutout);
    }

    /**
     * The cutout half of a tile's signature, or "" for a plain cube.
     *
     * Every field here is one that can be wrong on its own and wrong invisibly: the shape
     * (a wedge where a pyramid belongs), the orientation (a roof facing the wrong way), the
     * size (the right shape at the wrong pitch), and the position (a ramp that steps
     * discontinuously at a block boundary, which is what a sign error in the per-fragment
     * arithmetic looks like). None of them throws, so verify is the only thing that catches
     * them.
     */
    private static String describeCutout(LittleTileCutoutInfo cutout) {
        if (cutout == null) return "";
        return ",S" + cutout.type.name()
            + "/"
            + cutout.orientation
            + "/"
            + cutout.size.x
            + "x"
            + cutout.size.y
            + "x"
            + cutout.size.z
            + "@"
            + cutout.pos.x
            + ","
            + cutout.pos.y
            + ","
            + cutout.pos.z;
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
        warnIfBlocksDropped(sender, model);

        IInventory target = null;
        if (toChest) {
            int[] pos = lookingAtBlock(sender);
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

        int biggest = 0;
        for (TileBuilder.Piece piece : pieces) {
            biggest = Math.max(biggest, piece.bytes);
        }

        info(
            sender,
            String.format(
                "%s: %d blueprint piece(s), %d tiles total, largest piece %d bytes (budget %d).",
                model.name,
                pieces.size(),
                model.count(),
                biggest,
                TileBuilder.MAX_PIECE_BYTES));
        info(sender, "Sneak while placing. Piece names carry their x,y,z block offset from the model origin.");
    }

    /**
     * Work out the model rotation for a place command.
     *
     * By default the model is yawed so its north (-Z) side faces the player, which keeps
     * a statue looking at whoever placed it regardless of where they stand. An explicit
     * {@code ry=} replaces that rather than adding to it, so the value the user typed is
     * the value they get. {@code rx=}/{@code rz=} are always extra — there is nothing
     * automatic to override on those axes, and they are what stands up a face-down
     * export.
     */
    private Rotation resolveRotation(ICommandSender sender, Map<String, String> options) {
        int rx = optionDegrees(options, "rx");
        int rz = optionDegrees(options, "rz");

        if (options.containsKey("ry")) {
            return Rotation.ofDegrees(rx, optionDegrees(options, "ry"), rz);
        }

        Rotation base = Rotation.ofDegrees(rx, 0, rz);
        if (!(sender instanceof EntityPlayerMP)) return base;
        return base.withYaw(Rotation.facing(((EntityPlayerMP) sender).rotationYaw));
    }

    private int optionDegrees(Map<String, String> options, String key) {
        String value = options.get(key);
        if (value == null) return 0;
        try {
            return Integer.parseInt(value);
        } catch (NumberFormatException e) {
            throw new WrongUsageException(key + " must be a whole number of degrees, got " + value);
        }
    }

    /** Server-side raytrace to whatever block the sender is looking at. */
    private MovingObjectPosition lookingAt(ICommandSender sender) {
        if (!(sender instanceof EntityPlayerMP)) return null;
        EntityPlayerMP player = (EntityPlayerMP) sender;

        Vec3 eye = Vec3.createVectorHelper(player.posX, player.posY + player.getEyeHeight(), player.posZ);
        Vec3 look = player.getLookVec();
        Vec3 end = eye.addVector(look.xCoord * REACH, look.yCoord * REACH, look.zCoord * REACH);

        MovingObjectPosition hit = player.worldObj.rayTraceBlocks(eye, end);
        if (hit == null || hit.typeOfHit != MovingObjectPosition.MovingObjectType.BLOCK) return null;
        return hit;
    }

    /** The block a container the sender is aiming at occupies. */
    private int[] lookingAtBlock(ICommandSender sender) {
        MovingObjectPosition hit = lookingAt(sender);
        return hit == null ? null : new int[] { hit.blockX, hit.blockY, hit.blockZ };
    }

    /**
     * Where the model's 0,0,0 corner should land: the block above the one being aimed at.
     *
     * Deliberately not the hit face's normal. Following the face would make the model's
     * footprint depend on which side you happened to click, so aiming at a wall would
     * stand it off sideways. Always going up keeps the model upright and its position
     * predictable regardless of view angle. Replaceable targets (tall grass, snow layers)
     * are used as-is so the model still sits on the ground rather than hovering above it.
     */
    private int[] placementOrigin(ICommandSender sender) {
        MovingObjectPosition hit = lookingAt(sender);
        if (hit == null) return null;

        World world = sender.getEntityWorld();
        Block target = world.getBlock(hit.blockX, hit.blockY, hit.blockZ);
        if (target != null && target.isReplaceable(world, hit.blockX, hit.blockY, hit.blockZ)) {
            return new int[] { hit.blockX, hit.blockY, hit.blockZ };
        }
        return new int[] { hit.blockX, hit.blockY + 1, hit.blockZ };
    }

    /**
     * A blueprint is a LittleTiles item and can only carry tiles.
     *
     * Silence here would be the worst outcome: the blueprint places, looks broadly right,
     * and is quietly missing whatever the model expressed as plain blocks — which for a
     * model built at one block per voxel is all of it.
     */
    private void warnIfBlocksDropped(ICommandSender sender, ModelFile model) {
        if (model.blockCount() > 0) {
            warn(
                sender,
                model.blockCount() + " plain block(s) are not in this blueprint; blueprints hold tiles only. "
                    + "Use /ltimport place for the whole model.");
        }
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
