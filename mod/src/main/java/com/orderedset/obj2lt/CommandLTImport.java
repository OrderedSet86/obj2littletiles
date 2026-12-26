package com.orderedset.obj2lt;

import java.io.IOException;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import javax.annotation.Nullable;

import net.minecraft.block.Block;
import net.minecraft.command.CommandBase;
import net.minecraft.command.ICommandSender;
import net.minecraft.command.WrongUsageException;
import net.minecraft.entity.player.EntityPlayerMP;
import net.minecraft.inventory.IInventory;
import net.minecraft.nbt.NBTTagCompound;
import net.minecraft.server.MinecraftServer;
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
import com.creativemd.littletiles.common.utils.small.LittleTileVec;
import com.github.bsideup.jabel.Desugar;
import com.google.common.collect.ImmutableList;
import com.google.common.collect.ImmutableMap;

/**
 * The server runs {@code /ltimport}, and a player who joins the server doesn't need this mod.
 *
 * <pre>
 * /ltimport list
 * /ltimport place tree
 * /ltimport place tree 100 64 -200 ry=90
 * /ltimport batch scene go at=500,70,500
 * /ltimport schematic tree ry=90
 * /ltimport give tree 6
 * /ltimport verify tree 100 64 -200 strict
 * </pre>
 */
public class CommandLTImport extends CommandBase {

    private static final int DEFAULT_PIECE_BLOCKS = 4;
    private static final double REACH_BLOCKS = 128.0;
    private static final List<String> SUBCOMMANDS = ImmutableList
        .of("list", "place", "batch", "schematic", "give", "chest", "shapes", "dumpmesh", "verify", "verifyblueprint");

    @Override
    public String getCommandName() {
        return "ltimport";
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return "/ltimport <" + String.join("|", SUBCOMMANDS) + "> [name] [args]";
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 2;
    }

    @Override
    public List<String> addTabCompletionOptions(ICommandSender sender, String[] args) {
        if (args.length == 1) return getListOfStringsFromIterableMatchingLastWord(args, SUBCOMMANDS);
        if (args.length == 2 && !"list".equals(args[0])) {
            try {
                return getListOfStringsFromIterableMatchingLastWord(args, ModelFile.listNames());
            } catch (IOException e) {
                return null;
            }
        }
        return null;
    }

    @Override
    public void processCommand(ICommandSender sender, String[] args) {
        if (args.length == 0) throw new WrongUsageException(getCommandUsage(sender));

        try {
            switch (args[0]) {
                case "list" -> doList(sender);
                case "place" -> doPlace(sender, args);
                case "give" -> doGive(sender, args, false);
                case "chest" -> doGive(sender, args, true);
                case "batch" -> doBatch(sender, args);
                case "schematic" -> doSchematic(sender, args);
                case "shapes" -> doShapes(sender, args);
                case "dumpmesh" -> doDumpMesh(sender, args);
                case "verify" -> doVerify(sender, args);
                case "verifyblueprint" -> doVerifyBlueprint(sender, args);
                default -> throw new WrongUsageException(getCommandUsage(sender));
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

    private void doList(ICommandSender sender) throws IOException {
        List<String> names = ModelFile.listNames();
        if (names.isEmpty()) {
            info(sender, "No models in " + Obj2LT.modelDir + " — put .ltmodel files there.");
            return;
        }
        info(sender, names.size() + " model(s): " + String.join(", ", names));
    }

    private void doPlace(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) {
            throw new WrongUsageException("/ltimport place <name> [x y z] [rx=deg] [ry=deg] [rz=deg]");
        }

        CommandArguments arguments = CommandArguments.parse(args, 2);
        ModelFile model = ModelFile.read(args[1])
            .rotated(rotationFacingPlayer(sender, arguments));

        BlockPos origin;
        if (arguments.positional()
            .size() >= 3) {
            origin = parseBlockPos(sender, arguments.positional());
        } else {
            origin = findPlacementOrigin(sender);
            if (origin == null) {
                error(sender, "Look at a block within " + (int) REACH_BLOCKS + " blocks, or pass explicit x y z.");
                return;
            }
        }

        PlaceResult result = placeModel(sender.getEntityWorld(), model, origin);

        info(
            sender,
            String.format(
                "Placed %s: %d boxes -> %d tiles across %d blocks, plus %d plain block(s), at %d %d %d.",
                model.name,
                model.boxCount(),
                result.tiles(),
                result.tileBlocks(),
                result.plainBlocks(),
                origin.x(),
                origin.y(),
                origin.z()));
        warnSkippedBlocks(sender, result);
    }

    private void warnSkippedBlocks(ICommandSender sender, PlaceResult result) {
        if (result.outOfRange() > 0) warn(sender, result.outOfRange() + " block(s) skipped: outside the world height.");
        if (result.noTileEntity() > 0) {
            warn(sender, result.noTileEntity() + " block(s) skipped: setBlock did not create a tile entity there.");
        }
        if (result.unresolvedPalette() > 0) {
            warn(
                sender,
                result.unresolvedPalette() + " block(s) skipped: palette entry is not registered in this pack.");
        }
    }

    private PlaceResult placeModel(World world, ModelFile model, BlockPos origin) {
        Block block = TileBuilder.resolveBlock(model);
        int tiles = 0;
        int tileBlocks = 0;
        int outOfRange = 0;
        int noTileEntity = 0;
        int plainBlocks = 0;
        int unresolvedPalette = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            BlockPos pos = origin.offset(cell.x, cell.y, cell.z);
            if (isOutsideWorldHeight(world, pos.y())) {
                outOfRange++;
                continue;
            }

            loadChunk(world, pos);

            boolean wasBlockSet = world.setBlock(pos.x(), pos.y(), pos.z(), LittleTiles.blockTile, 0, 2);
            TileEntity tileEntity = world.getTileEntity(pos.x(), pos.y(), pos.z());
            if (!(tileEntity instanceof TileEntityLittleTiles littleTiles)) {
                if (noTileEntity == 0) {
                    Obj2LT.LOG.warn(
                        "place.no_tile_entity x={} y={} z={} set_block={} block={} tile_entity={} loaded={}",
                        pos.x(),
                        pos.y(),
                        pos.z(),
                        wasBlockSet,
                        Block.blockRegistry.getNameForObject(world.getBlock(pos.x(), pos.y(), pos.z())),
                        tileEntity,
                        world.blockExists(pos.x(), pos.y(), pos.z()));
                }
                noTileEntity++;
                continue;
            }

            tiles += fillTileEntity(littleTiles, cell, block, model);
            littleTiles.updateTiles();
            world.markBlockForUpdate(pos.x(), pos.y(), pos.z());

            tileBlocks++;
        }

        if (model.blockCount() > 0) {
            TileBuilder.PaletteEntry[] palette = TileBuilder.resolvePalette(model);
            int[] blockCells = model.blockCells;
            for (int i = 0; i < blockCells.length; i += ModelFile.BLOCK_STRIDE) {
                TileBuilder.PaletteEntry entry = palette[blockCells[i + ModelFile.BLOCK_PALETTE_INDEX]];
                if (entry == null) {
                    unresolvedPalette++;
                    continue;
                }
                BlockPos pos = origin.offset(blockCells[i], blockCells[i + 1], blockCells[i + 2]);
                if (isOutsideWorldHeight(world, pos.y())) {
                    outOfRange++;
                    continue;
                }
                loadChunk(world, pos);
                if (world.setBlock(pos.x(), pos.y(), pos.z(), entry.block(), entry.meta(), 2)) plainBlocks++;
            }
        }

        return new PlaceResult(tiles, tileBlocks, outOfRange, noTileEntity, plainBlocks, unresolvedPalette);
    }

    /** Return the number of tiles in {@code cell}. */
    private static int fillTileEntity(TileEntityLittleTiles littleTiles, TileBuilder.BlockCell cell, Block block,
        ModelFile model) {
        List<LittleTile> tiles = TileBuilder.buildTiles(cell, block, model);
        for (LittleTile tile : tiles) {
            tile.te = littleTiles;
        }
        littleTiles.setTiles(tiles);
        return tiles.size();
    }

    private static boolean isOutsideWorldHeight(World world, int y) {
        return y < 0 || y >= world.getHeight();
    }

    /**
     * When the server has started, {@link ChunkProviderServer#provideChunk} returns {@code defaultEmptyChunk} for a
     * chunk that isn't loaded. {@code EmptyChunk} drops each write, and {@code setBlock()} into an {@code EmptyChunk}
     * returns {@code true}.
     */
    private static void loadChunk(World world, BlockPos pos) {
        if (world.getChunkProvider() instanceof ChunkProviderServer provider) {
            provider.loadChunk(pos.x() >> 4, pos.z() >> 4);
        }
    }

    private void doSchematic(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport schematic <name> [rx=deg] [ry=deg] [rz=deg]");

        ModelFile model = ModelFile.read(args[1])
            .rotated(
                CommandArguments.parse(args, 2)
                    .explicitRotation());

        // ModelFile.read() rejects a name with a path separator. The name inside the model file isn't checked, so the
        // schematic has the name of the model file.
        String name = args[1].endsWith(ModelFile.EXTENSION)
            ? args[1].substring(0, args[1].length() - ModelFile.EXTENSION.length())
            : args[1];
        // the default directory of Schematica
        Path directory = MinecraftServer.getServer()
            .getFile("schematics")
            .toPath();
        Path file = directory.resolve(name + SchematicFile.EXTENSION);
        if (Files.exists(file)) {
            error(sender, "schematics/" + file.getFileName() + " exists. Move or delete the file first.");
            return;
        }

        SchematicFile schematic = new SchematicFile(
            TileBuilder.blocksAcross(model.sizeX),
            TileBuilder.blocksAcross(model.sizeY),
            TileBuilder.blocksAcross(model.sizeZ));
        PlaceResult result = fillSchematic(schematic, model);
        Files.createDirectories(directory);
        schematic.write(file);

        info(
            sender,
            String.format(
                "Wrote schematics/%s: %d boxes -> %d tiles across %d blocks, plus %d plain block(s).",
                file.getFileName(),
                model.boxCount(),
                result.tiles(),
                result.tileBlocks(),
                result.plainBlocks()));
        warnSkippedBlocks(sender, result);
    }

    private static PlaceResult fillSchematic(SchematicFile schematic, ModelFile model) {
        Block block = TileBuilder.resolveBlock(model);
        int tiles = 0;
        int tileBlocks = 0;
        int plainBlocks = 0;
        int unresolvedPalette = 0;

        TileBuilder.PaletteEntry[] palette = TileBuilder.resolvePalette(model);
        int[] blockCells = model.blockCells;
        for (int i = 0; i < blockCells.length; i += ModelFile.BLOCK_STRIDE) {
            TileBuilder.PaletteEntry entry = palette[blockCells[i + ModelFile.BLOCK_PALETTE_INDEX]];
            if (entry == null) {
                unresolvedPalette++;
                continue;
            }
            schematic.setBlock(
                blockCells[i],
                blockCells[i + 1],
                blockCells[i + 2],
                Block.blockRegistry.getNameForObject(entry.block()),
                entry.meta());
            plainBlocks++;
        }

        String tileBlockName = Block.blockRegistry.getNameForObject(LittleTiles.blockTile);
        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            // in placeModel() a plain block replaces the tiles of the same cell
            if (!schematic.isAir(cell.x, cell.y, cell.z)) continue;

            TileEntityLittleTiles littleTiles = new TileEntityLittleTiles();
            littleTiles.xCoord = cell.x;
            littleTiles.yCoord = cell.y;
            littleTiles.zCoord = cell.z;
            tiles += fillTileEntity(littleTiles, cell, block, model);
            tileBlocks++;

            NBTTagCompound tag = new NBTTagCompound();
            littleTiles.writeToNBT(tag);
            schematic.setBlock(cell.x, cell.y, cell.z, tileBlockName, 0);
            schematic.addTileEntity(tag);
        }

        return new PlaceResult(tiles, tileBlocks, 0, 0, plainBlocks, unresolvedPalette);
    }

    private void doBatch(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) {
            throw new WrongUsageException(
                "/ltimport batch <manifest> [go] [at=x,y,z|origin=here] [limit=N] [only=prefix]");
        }

        CommandArguments arguments = CommandArguments.parse(args, 2);
        Map<String, String> options = arguments.options();
        // If doBatch() placed the models when the arguments lack `go`, doBatch() would overwrite the world before the
        // player sees the totals. A manifest can have more tiles than a client can render.
        boolean shouldPlace = arguments.positional()
            .stream()
            .anyMatch("go"::equalsIgnoreCase);
        int limit = options.containsKey("limit") ? parseInt(sender, options.get("limit")) : Integer.MAX_VALUE;
        String only = options.get("only");

        BlockPos shift = new BlockPos(0, 0, 0);
        if (options.containsKey("at")) {
            String[] parts = options.get("at")
                .split(",");
            if (parts.length != 3) throw new WrongUsageException("at= expects x,y,z");
            shift = parseBlockPos(sender, Arrays.asList(parts));
        } else if ("here".equalsIgnoreCase(options.get("origin"))) {
            shift = findPlacementOrigin(sender);
            if (shift == null) {
                error(sender, "Look at a block to use origin=here, or pass at=x,y,z.");
                return;
            }
        }

        Manifest manifest = Manifest.read(args[1]);
        for (String problem : manifest.problems) {
            warn(sender, "manifest " + problem);
        }
        if (manifest.noticeableSnapCount > 0) {
            warn(
                sender,
                String.format(
                    "%d rotation(s) snapped to quarter turns, worst by %.1f degrees.",
                    manifest.noticeableSnapCount,
                    manifest.worstSnapDegrees));
        }

        World world = sender.getEntityWorld();
        Map<String, ModelFile> cache = new HashMap<String, ModelFile>();
        Set<String> missingModels = new LinkedHashSet<String>();

        long totalTiles = 0;
        int considered = 0;
        int placedModels = 0;
        PlaceResult placed = PlaceResult.NONE;

        for (Manifest.Entry entry : manifest.entries) {
            if (only != null && !entry.model()
                .startsWith(only)) continue;
            if (considered >= limit) break;
            considered++;

            ModelFile base = cache.get(entry.model());
            if (base == null) {
                if (missingModels.contains(entry.model())) continue;
                try {
                    base = ModelFile.read(entry.model());
                    cache.put(entry.model(), base);
                } catch (IOException e) {
                    missingModels.add(entry.model());
                    continue;
                }
            }

            ModelFile model = base.rotated(entry.rotation());
            totalTiles += model.boxCount();

            if (shouldPlace) {
                placed = placed.plus(
                    placeModel(
                        world,
                        model,
                        entry.position()
                            .offset(shift)));
                placedModels++;
            }
        }

        for (String name : missingModels) {
            error(sender, "missing model: " + name + ModelFile.EXTENSION);
        }

        if (shouldPlace) {
            info(
                sender,
                String.format(
                    "Batch %s: placed %d model(s), %d tiles, %d plain block(s), %d distinct model file(s), offset %d %d %d.",
                    args[1],
                    placedModels,
                    placed.tiles(),
                    placed.plainBlocks(),
                    cache.size(),
                    shift.x(),
                    shift.y(),
                    shift.z()));
            warnSkippedBlocks(sender, placed);
        } else {
            info(
                sender,
                String.format(
                    "Dry run of %s: %d placement(s), %d distinct model(s), %d missing, ~%d tiles total.",
                    args[1],
                    considered,
                    cache.size(),
                    missingModels.size(),
                    totalTiles));
            info(
                sender,
                "Add 'go' to actually place. at=x,y,z or origin=here shifts the whole scene;"
                    + " limit=N and only=prefix narrow it down first.");
        }
    }

    private void doVerify(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 5) {
            throw new WrongUsageException("/ltimport verify <name> <x> <y> <z> [rx=deg] [ry=deg] [rz=deg]");
        }

        // If doVerify() used rotationFacingPlayer(), doVerify() would report a false failure on a correctly placed
        // model. The yaw of the player at verify can differ from the yaw at place.
        CommandArguments arguments = CommandArguments.parse(args, 5);
        ModelFile model = ModelFile.read(args[1])
            .rotated(arguments.explicitRotation());
        World world = sender.getEntityWorld();
        BlockPos origin = parseBlockPos(
            sender,
            Arrays.asList(args)
                .subList(2, 5));

        int matched = 0;
        int missingTiles = 0;
        int unexpected = 0;
        int wrongShape = 0;
        int missingBlocks = 0;
        int expectedTotal = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            // model.boxCount() would undercount the tiles. splitByBlock() cuts a box that crosses a block boundary into
            // one tile for each block.
            expectedTotal += cell.fragments.size();
            List<TileSignature> expected = new ArrayList<>(cell.fragments.size());
            for (TileBuilder.Fragment fragment : cell.fragments) {
                expected.add(
                    describeTile(
                        fragment.box(),
                        fragment.rgb(),
                        TileBuilder.buildCutout(model, fragment, cell.x, cell.y, cell.z)));
            }

            TileEntityLittleTiles littleTiles = findLittleTilesAt(world, origin, cell);
            if (littleTiles == null) {
                missingBlocks++;
                missingTiles += expected.size();
                continue;
            }

            List<TileSignature> actual = new ArrayList<>();
            for (LittleTile tile : littleTiles.getTiles()) {
                int rgb = tile instanceof LittleTileBlockColored colored ? colored.color : ModelFile.UNCOLORED;
                actual.add(describeTile(tile.boundingBox, rgb, tile.getCutoutInfo()));
            }

            // If doVerify() matched on the whole signature alone, doVerify() would count a tile with a wrong cutout as
            // one missing tile and one unexpected tile.
            List<TileSignature> remaining = new ArrayList<>(actual);
            List<TileSignature> deferred = new ArrayList<>();
            for (TileSignature want : expected) {
                if (remaining.remove(want)) matched++;
                else deferred.add(want);
            }
            for (TileSignature want : deferred) {
                int found = -1;
                for (int i = 0; i < remaining.size(); i++) {
                    if (remaining.get(i)
                        .box()
                        .equals(want.box())) {
                        found = i;
                        break;
                    }
                }
                if (found < 0) {
                    missingTiles++;
                } else {
                    if (wrongShape == 0) {
                        error(sender, "  wanted " + want.box() + want.cutout());
                        error(
                            sender,
                            "  got    " + remaining.get(found)
                                .box()
                                + remaining.get(found)
                                    .cutout());
                    }
                    remaining.remove(found);
                    wrongShape++;
                }
            }
            unexpected += remaining.size();
        }

        String summary = String.format(
            "verify %s: %d/%d tiles matched, %d missing, %d unexpected, %d wrong shape, %d blocks absent",
            model.name,
            matched,
            expectedTotal,
            missingTiles,
            unexpected,
            wrongShape,
            missingBlocks);

        boolean isStrict = arguments.positional()
            .contains("strict");
        if (isStrict) reportMeshes(sender, world, model, origin);

        boolean isExactMatch = missingTiles == 0 && unexpected == 0 && wrongShape == 0 && missingBlocks == 0;
        if (isExactMatch) {
            info(sender, "OK " + summary);
        } else {
            error(sender, "FAIL " + summary);
        }
    }

    private void doVerifyBlueprint(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport verifyblueprint <name> [pieceBlocks]");

        ModelFile model = ModelFile.read(args[1]);
        int pieceBlocks = parsePieceBlocks(sender, args);

        final long MAX_VOXEL_DIFF_VOLUME = 8_000_000L;
        long volume = 0;
        for (int i = 0; i < model.boxes.length; i += ModelFile.BOX_STRIDE) {
            LittleTileBox box = model.getBox(i);
            volume += (long) (box.maxX - box.minX) * (box.maxY - box.minY) * (box.maxZ - box.minZ);
        }
        if (volume > MAX_VOXEL_DIFF_VOLUME) {
            error(sender, "model is too large to voxel-diff (" + volume + " units); use a smaller test model");
            return;
        }

        Map<Long, Integer> expected = new HashMap<Long, Integer>();
        for (int i = 0; i < model.boxes.length; i += ModelFile.BOX_STRIDE) {
            addVoxels(expected, model.getBox(i), model.boxes[i + ModelFile.BOX_RGB]);
        }

        List<TileBuilder.Piece> pieces = TileBuilder.splitIntoBlueprintPieces(model, pieceBlocks);
        warnIfBlocksDropped(sender, model);
        Map<Long, Integer> actual = new HashMap<Long, Integer>();
        int overlaps = 0;
        int oversized = 0;

        for (TileBuilder.Piece piece : pieces) {
            if (piece.bytes() > TileBuilder.MAX_PIECE_BYTES) oversized++;

            // PlacementHelper.getPreviewTiles() of LittleTiles reads a blueprint through getLittlePreview(), and
            // getLittlePreview() calls getPreview().
            List<LittleTilePreview> previews = ItemRecipe.getPreview(piece.stack());
            if (previews == null) {
                error(
                    sender,
                    "piece " + piece.stack()
                        .getDisplayName() + " has no readable preview");
                return;
            }

            LittleTileVec pieceOffset = new LittleTileVec(
                piece.blockX() * TileBuilder.GRID,
                piece.blockY() * TileBuilder.GRID,
                piece.blockZ() * TileBuilder.GRID);
            for (LittleTilePreview preview : previews) {
                LittleTileBox box = preview.box.copy();
                box.addOffset(pieceOffset);
                int rgb = preview.nbt.hasKey("color") ? preview.nbt.getInteger("color") : ModelFile.UNCOLORED;
                if (!addVoxels(actual, box, rgb)) overlaps++;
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
                + "%d overlapping, %d over packet budget (largest %d/%d bytes)",
            model.name,
            pieces.size(),
            expected.size() - missing - wrongColor,
            expected.size(),
            missing,
            actual.size(),
            wrongColor,
            overlaps,
            oversized,
            largestPieceBytes(pieces),
            TileBuilder.MAX_PIECE_BYTES);

        boolean isExactMatch = missing == 0 && actual.isEmpty() && wrongColor == 0 && overlaps == 0 && oversized == 0;
        if (isExactMatch) {
            info(sender, "OK " + summary);
        } else {
            error(sender, "FAIL " + summary);
        }
    }

    /** Returns false if any voxel in the range was already occupied. */
    private static boolean addVoxels(Map<Long, Integer> into, LittleTileBox box, int rgb) {
        boolean hasNoOverlap = true;
        for (int x = box.minX; x < box.maxX; x++) {
            for (int y = box.minY; y < box.maxY; y++) {
                for (int z = box.minZ; z < box.maxZ; z++) {
                    long key = (((long) x & 0x1FFFFF) << 42) | (((long) y & 0x1FFFFF) << 21) | ((long) z & 0x1FFFFF);
                    if (into.put(key, rgb) != null) hasNoOverlap = false;
                }
            }
        }
        return hasNoOverlap;
    }

    private static TileSignature describeTile(LittleTileBox box, int rgb, @Nullable LittleTileCutoutInfo cutout) {
        return new TileSignature(
            box.minX + ","
                + box.minY
                + ","
                + box.minZ
                + ","
                + box.maxX
                + ","
                + box.maxY
                + ","
                + box.maxZ
                + ",#"
                + Integer.toHexString(rgb),
            describeCutout(cutout));
    }

    /**
     * When {@link TileBuilder#buildCutout} sets {@code pos} or a multi-block {@code size} to a value that LittleTiles
     * reads another way, the tile passes {@code verify}. {@link #doVerify} compares the cutout of each placed tile with
     * a cutout from the same {@link TileBuilder#buildCutout} code.
     */
    private void reportMeshes(ICommandSender sender, World world, ModelFile model, BlockPos origin) {
        double total = 0.0;
        int measured = 0;

        for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
            TileEntityLittleTiles littleTiles = findLittleTilesAt(world, origin, cell);
            if (littleTiles == null) continue;

            for (LittleTile tile : littleTiles.getTiles()) {
                LittleTileCutoutInfo cutout = tile.getCutoutInfo();
                if (cutout == null) continue;

                List<Triangle3d> triangles;
                try {
                    // Mesh3dUtil is in a client package of LittleTiles. LittleTiles.Init() calls initializeMeshes() on
                    // each side, and meshFromTile() passes a null block, so createMesh() doesn't set textures.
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
                    // Signed volume of the tetrahedron from the origin to the triangle. The sum over a closed mesh is
                    // the volume inside the mesh.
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

    private void doDumpMesh(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 5) throw new WrongUsageException("/ltimport dumpmesh <name> <x> <y> <z> [slopesonly]");

        ModelFile model = ModelFile.read(args[1]);
        World world = sender.getEntityWorld();
        BlockPos origin = parseBlockPos(
            sender,
            Arrays.asList(args)
                .subList(2, 5));
        boolean slopesOnly = args.length > 5 && "slopesonly".equals(args[5]);

        Path out = Obj2LT.modelDir.resolve(model.name + (slopesOnly ? "_slopes" : "") + "_mesh.obj");
        int vertices = 0, tiles = 0;

        try (PrintWriter writer = new PrintWriter(Files.newBufferedWriter(out))) {
            writer.println("# " + model.name + " as LittleTiles built it");
            for (TileBuilder.BlockCell cell : TileBuilder.splitByBlock(model)) {
                TileEntityLittleTiles littleTiles = findLittleTilesAt(world, origin, cell);
                if (littleTiles == null) continue;

                for (LittleTile tile : littleTiles.getTiles()) {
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
        }
        info(
            sender,
            String.format(
                "wrote %s: %d tiles, %d triangles",
                out.getFileName(),
                Integer.valueOf(tiles),
                Integer.valueOf(vertices / 3)));
    }

    /**
     * The triangles are in blocks from the corner of the block. {@link Mesh3dUtil#meshFromTile} uses the same space.
     */
    private static List<Triangle3d> boxTriangles(LittleTileBox box) {
        double unitsPerBlock = TileBuilder.GRID;
        double x0 = box.minX / unitsPerBlock, y0 = box.minY / unitsPerBlock, z0 = box.minZ / unitsPerBlock;
        double x1 = box.maxX / unitsPerBlock, y1 = box.maxY / unitsPerBlock, z1 = box.maxZ / unitsPerBlock;
        double[][] corner = { { x0, y0, z0 }, { x1, y0, z0 }, { x1, y1, z0 }, { x0, y1, z0 }, { x0, y0, z1 },
            { x1, y0, z1 }, { x1, y1, z1 }, { x0, y1, z1 } };
        int[][] quads = { { 0, 1, 2, 3 }, { 5, 4, 7, 6 }, { 4, 0, 3, 7 }, { 1, 5, 6, 2 }, { 4, 5, 1, 0 },
            { 3, 2, 6, 7 } };

        List<Triangle3d> out = new ArrayList<Triangle3d>(12);
        for (int[] quad : quads) {
            Vector3d a = toVector(corner[quad[0]]), b = toVector(corner[quad[1]]), c = toVector(corner[quad[2]]),
                d = toVector(corner[quad[3]]);
            out.add(new Triangle3d(a, b, c));
            out.add(new Triangle3d(a, c, d));
        }
        return out;
    }

    private static Vector3d toVector(double[] xyz) {
        return new Vector3d(xyz[0], xyz[1], xyz[2]);
    }

    private void doShapes(ICommandSender sender, String[] args) throws Exception {
        if (args.length < 2) throw new WrongUsageException("/ltimport shapes <name> [rx=90 ry=180 rz=0]");

        ModelFile model = ModelFile.read(args[1])
            .rotated(
                CommandArguments.parse(args, 2)
                    .explicitRotation());

        if (model.shapeCount() == 0) {
            info(sender, model.name + ": no shapes, every box is a plain cube");
            return;
        }

        // each box of one ramp has a shape record with the same shape id, rotation, size, and origin
        Map<String, Integer> counts = new LinkedHashMap<>();
        int[] shapes = model.shapes;
        for (int i = 0; i < shapes.length; i += ModelFile.SHAPE_STRIDE) {
            int origin = i + ModelFile.SHAPE_ORIGIN;
            int size = i + ModelFile.SHAPE_SIZE;
            String key = String.format(
                "%-22s orientation %2d  size %dx%dx%d  origin %d,%d,%d",
                ShapeCatalog.name(shapes[i + ModelFile.SHAPE_ID]),
                Integer.valueOf(Orientation.idFor(ModelFile.shapeRotation(shapes, i))),
                Integer.valueOf(shapes[size]),
                Integer.valueOf(shapes[size + 1]),
                Integer.valueOf(shapes[size + 2]),
                Integer.valueOf(shapes[origin]),
                Integer.valueOf(shapes[origin + 1]),
                Integer.valueOf(shapes[origin + 2]));
            counts.merge(key, 1, Integer::sum);
        }

        final int MAX_SHAPE_GROUPS_SHOWN = 20;
        info(sender, model.name + ": " + model.shapeCount() + " shaped boxes of " + model.boxCount());
        int shown = 0;
        for (Map.Entry<String, Integer> entry : counts.entrySet()) {
            if (shown++ >= MAX_SHAPE_GROUPS_SHOWN) {
                info(sender, "  ... and " + (counts.size() - MAX_SHAPE_GROUPS_SHOWN) + " more distinct shapes");
                break;
            }
            info(sender, "  " + entry.getValue() + "x  " + entry.getKey());
        }
    }

    /**
     * LittleTiles doesn't throw on a cutout with a wrong type, orientation, size, or pos, and each field can be wrong
     * alone. {@link #doVerify} misses an error in a field that {@code describeCutout()} leaves out.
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

    private void doGive(ICommandSender sender, String[] args, boolean toChest) throws Exception {
        if (args.length < 2) {
            throw new WrongUsageException("/ltimport " + (toChest ? "chest" : "give") + " <name> [pieceBlocks]");
        }
        EntityPlayerMP player = getCommandSenderAsPlayer(sender);

        ModelFile model = ModelFile.read(args[1]);
        int pieceBlocks = parsePieceBlocks(sender, args);

        List<TileBuilder.Piece> pieces = TileBuilder.splitIntoBlueprintPieces(model, pieceBlocks);
        warnIfBlocksDropped(sender, model);

        IInventory target = null;
        if (toChest) {
            BlockPos aimed = findAimedBlockPosition(sender);
            TileEntity container = aimed == null ? null
                : player.worldObj.getTileEntity(aimed.x(), aimed.y(), aimed.z());
            if (!(container instanceof IInventory inventory)) {
                error(sender, "Look at a chest or other container first.");
                return;
            }
            target = inventory;
            if (target.getSizeInventory() < pieces.size()) {
                error(
                    sender,
                    String.format(
                        "%d pieces do not fit in %d slots. Use a bigger container or a larger piece size.",
                        pieces.size(),
                        target.getSizeInventory()));
                return;
            }
        }

        for (int i = 0; i < pieces.size(); i++) {
            TileBuilder.Piece piece = pieces.get(i);
            if (toChest) {
                target.setInventorySlotContents(i, piece.stack());
            } else if (!player.inventory.addItemStackToInventory(piece.stack())) {
                player.dropPlayerItemWithRandomChoice(piece.stack(), false);
            }
        }
        if (toChest) target.markDirty();

        info(
            sender,
            String.format(
                "%s: %d blueprint piece(s), %d tiles total, largest piece %d bytes (budget %d).",
                model.name,
                pieces.size(),
                model.boxCount(),
                largestPieceBytes(pieces),
                TileBuilder.MAX_PIECE_BYTES));
        info(sender, "Sneak while placing. Piece names carry their x,y,z block offset from the model origin.");
    }

    private static int parsePieceBlocks(ICommandSender sender, String[] args) {
        return args.length >= 3 ? parseIntWithMin(sender, args[2], 1) : DEFAULT_PIECE_BLOCKS;
    }

    private static int largestPieceBytes(List<TileBuilder.Piece> pieces) {
        int largest = 0;
        for (TileBuilder.Piece piece : pieces) largest = Math.max(largest, piece.bytes());
        return largest;
    }

    private static Rotation rotationFacingPlayer(ICommandSender sender, CommandArguments arguments) {
        if (arguments.options()
            .containsKey("ry")) return arguments.explicitRotation();

        Rotation base = Rotation.ofDegrees(arguments.parseDegreesOption("rx"), 0, arguments.parseDegreesOption("rz"));
        if (!(sender instanceof EntityPlayerMP player)) return base;
        return base.withYaw(Rotation.yawFacingPlayer(player.rotationYaw));
    }

    private static BlockPos parseBlockPos(ICommandSender sender, List<String> words) {
        return new BlockPos(
            parseInt(sender, words.get(0)),
            parseInt(sender, words.get(1)),
            parseInt(sender, words.get(2)));
    }

    @Nullable
    private static BlockPos findPlacementOrigin(ICommandSender sender) {
        BlockPos aimed = findAimedBlockPosition(sender);
        if (aimed == null) return null;

        World world = sender.getEntityWorld();
        Block target = world.getBlock(aimed.x(), aimed.y(), aimed.z());
        if (target != null && target.isReplaceable(world, aimed.x(), aimed.y(), aimed.z())) return aimed;
        // an offset along the side that the ray hits would put the model beside a wall that the player aims at
        return aimed.offset(0, 1, 0);
    }

    @Nullable
    private static BlockPos findAimedBlockPosition(ICommandSender sender) {
        if (!(sender instanceof EntityPlayerMP player)) return null;

        Vec3 eye = Vec3.createVectorHelper(player.posX, player.posY + player.getEyeHeight(), player.posZ);
        Vec3 look = player.getLookVec();
        Vec3 end = eye.addVector(look.xCoord * REACH_BLOCKS, look.yCoord * REACH_BLOCKS, look.zCoord * REACH_BLOCKS);

        MovingObjectPosition hit = player.worldObj.rayTraceBlocks(eye, end);
        if (hit == null || hit.typeOfHit != MovingObjectPosition.MovingObjectType.BLOCK) return null;
        return new BlockPos(hit.blockX, hit.blockY, hit.blockZ);
    }

    @Nullable
    private static TileEntityLittleTiles findLittleTilesAt(World world, BlockPos origin, TileBuilder.BlockCell cell) {
        BlockPos pos = origin.offset(cell.x, cell.y, cell.z);
        return world.getTileEntity(pos.x(), pos.y(), pos.z()) instanceof TileEntityLittleTiles littleTiles ? littleTiles
            : null;
    }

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

    @Desugar
    private record PlaceResult(int tiles, int tileBlocks, int outOfRange, int noTileEntity, int plainBlocks,
        int unresolvedPalette) {

        static final PlaceResult NONE = new PlaceResult(0, 0, 0, 0, 0, 0);

        PlaceResult plus(PlaceResult other) {
            return new PlaceResult(
                tiles + other.tiles,
                tileBlocks + other.tileBlocks,
                outOfRange + other.outOfRange,
                noTileEntity + other.noTileEntity,
                plainBlocks + other.plainBlocks,
                unresolvedPalette + other.unresolvedPalette);
        }
    }

    @Desugar
    private record TileSignature(String box, String cutout) {}

    @Desugar
    private record CommandArguments(List<String> positional, Map<String, String> options) {

        CommandArguments {
            positional = ImmutableList.copyOf(positional);
            options = ImmutableMap.copyOf(options);
        }

        static CommandArguments parse(String[] args, int from) {
            List<String> positional = new ArrayList<>();
            Map<String, String> options = new HashMap<>();
            for (int i = from; i < args.length; i++) {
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
            return new CommandArguments(positional, options);
        }

        Rotation explicitRotation() {
            return Rotation.ofDegrees(parseDegreesOption("rx"), parseDegreesOption("ry"), parseDegreesOption("rz"));
        }

        int parseDegreesOption(String key) {
            String value = options.get(key);
            if (value == null) return 0;
            try {
                return Integer.parseInt(value);
            } catch (NumberFormatException e) {
                WrongUsageException usage = new WrongUsageException(
                    key + " must be a whole number of degrees, got " + value);
                usage.initCause(e);
                throw usage;
            }
        }
    }
}
