package com.orderedset.obj2lt;

import java.io.IOException;
import java.io.InputStream;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Properties;

import javax.annotation.Nullable;

import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityClientPlayerMP;
import net.minecraft.client.gui.GuiMainMenu;
import net.minecraft.util.ScreenShotHelper;

import org.lwjgl.LWJGLException;
import org.lwjgl.opengl.Display;
import org.lwjgl.opengl.DisplayMode;

import com.github.bsideup.jabel.Desugar;
import com.google.common.collect.ImmutableList;

import cpw.mods.fml.common.eventhandler.SubscribeEvent;
import cpw.mods.fml.common.gameevent.TickEvent;

/**
 * {@code FpsBench} measures frame times without a player at the controls, so two builds can be compared.
 *
 * A sample {@code config/ltbench.properties}:
 *
 * <pre>
 * autorun          = true
 * # free-form, written to the CSV row
 * label            = patched
 * world            = bench
 * setupCommands    = /gamemode 1;/time set 6000;/weather clear
 * # camera position
 * pos              = 40,120,-70
 * yaw              = 35
 * pitch            = 12
 * # ceiling of the warm-up. Meshing and the frame time settle before it
 * warmupSeconds    = 30
 * measureSeconds   = 30
 * renderDistance   = 12
 * resolution       = 1920x1080
 * settleTolerance  = 0.03
 * settleSamples    = 4
 * settleStable     = 4
 * quitAfter        = true
 * </pre>
 */
public final class FpsBench {

    private enum Stage {
        WAITING,
        SETUP,
        WARMUP,
        MEASURING,
        DONE
    }

    private static final double NANOS_PER_MILLISECOND = 1e6;
    private static final double NANOS_PER_SECOND = 1e9;
    private static final int UNLIMITED_FRAMERATE = 260;

    private final BenchConfig config;
    private final Path outFile;

    private Stage stage = Stage.WAITING;
    private boolean isWorldLaunched;
    private boolean isScreenshotTaken;

    private String lastDebug = "";
    private int idleMeshingSamples;
    private int rebuildsWhileMeasuring;
    private long settleNanos;

    private final long[] recent = new long[512];
    private int recentAt;
    private long lastCheck;
    private double lastMedian;
    private int stableMedianChecks;

    private long stageStart;
    private long lastFrame;
    private long[] frameTimes = new long[1 << 16];
    private int frames;

    private FpsBench(BenchConfig config, Path outFile) {
        this.config = config;
        this.outFile = outFile;
    }

    @Nullable
    public static FpsBench loadBench(Path configDir) {
        Path configFile = configDir.resolve("ltbench.properties");
        if (!Files.isRegularFile(configFile)) return null;
        Properties properties = new Properties();
        try (InputStream in = Files.newInputStream(configFile)) {
            properties.load(in);
        } catch (IOException e) {
            Obj2LT.LOG.warn("ltbench.config_unreadable path={}", configFile, e);
            return null;
        }
        if (!Boolean.parseBoolean(properties.getProperty("autorun", "false"))) return null;
        return new FpsBench(BenchConfig.parseConfig(properties), configDir.resolve("ltbench.csv"));
    }

    @SubscribeEvent
    public void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END || stage == Stage.DONE) return;

        Minecraft minecraft = Minecraft.getMinecraft();

        boolean shouldLaunchWorld = minecraft.theWorld == null && !config.world()
            .isEmpty() && minecraft.currentScreen instanceof GuiMainMenu;
        if (shouldLaunchWorld) {
            if (!isWorldLaunched) {
                isWorldLaunched = true;
                Obj2LT.LOG.info("ltbench.world_loading world={}", config.world());
                minecraft.launchIntegratedServer(config.world(), config.world(), null);
            }
            return;
        }

        EntityClientPlayerMP player = minecraft.thePlayer;
        // the integrated server pauses while a screen whose doesGuiPauseGame() returns true is open
        boolean isInGameUnpaused = minecraft.theWorld != null && player != null && minecraft.currentScreen == null;
        if (!isInGameUnpaused) return;

        switch (stage) {
            case WAITING -> applySetup(minecraft, player);
            case SETUP -> {
                pinCamera(player);
                final long SETUP_NANOS = 2_000_000_000L;
                if (stageElapsedNanos() > SETUP_NANOS) enterStage(Stage.WARMUP);
            }
            case WARMUP -> {
                pinCamera(player);
                // Celeritas meshes a large import as a backlog over many frames. If the warm-up had a fixed length, the
                // measurement of the slower build would have more of the backlog.
                String debug = readNewDebugString(minecraft);
                if (debug != null) idleMeshingSamples = meshingRate(debug) == 0 ? idleMeshingSamples + 1 : 0;
                // The JIT still compiles the render loop after meshing stops. Runs that start when meshing stops spread
                // by 36% between identical builds.
                final long MEDIAN_CHECK_INTERVAL_NANOS = 2_000_000_000L;
                if (System.nanoTime() - lastCheck > MEDIAN_CHECK_INTERVAL_NANOS) {
                    lastCheck = System.nanoTime();
                    double median = recentMedianMillis();
                    boolean hasFrameTimeConverged = median > 0 && lastMedian > 0
                        && Math.abs(median - lastMedian) / lastMedian < config.settleTolerance();
                    stableMedianChecks = hasFrameTimeConverged ? stableMedianChecks + 1 : 0;
                    lastMedian = median;
                }
                boolean isMeshingIdle = idleMeshingSamples >= config.settleSamples();
                boolean isFrameTimeStable = stableMedianChecks >= config.settleStable();
                boolean isSettled = isMeshingIdle && isFrameTimeStable;
                if (isSettled || stageElapsedNanos() > config.warmupNanos()) {
                    if (!isSettled) warnWarmupCeiling(isMeshingIdle, isFrameTimeStable);
                    settleNanos = stageElapsedNanos();
                    frames = 0;
                    lastFrame = 0;
                    rebuildsWhileMeasuring = 0;
                    enterStage(Stage.MEASURING);
                }
            }
            case MEASURING -> {
                pinCamera(player);
                String debug = readNewDebugString(minecraft);
                if (debug != null) rebuildsWhileMeasuring += Math.max(0, meshingRate(debug));
                // a culling change that drops visible faces is faster in the CSV, and the holes show only in the
                // screenshot
                if (!isScreenshotTaken) {
                    isScreenshotTaken = true;
                    ScreenShotHelper.saveScreenshot(
                        minecraft.mcDataDir,
                        config.label() + ".png",
                        minecraft.displayWidth,
                        minecraft.displayHeight,
                        minecraft.getFramebuffer());
                }
                if (stageElapsedNanos() > config.measureNanos()) finish(minecraft);
            }
            case DONE -> {}
        }
    }

    /** Return {@code Minecraft.debug}, or null when {@code Minecraft.debug} is unchanged since the last call. */
    @Nullable
    private String readNewDebugString(Minecraft minecraft) {
        String debug = minecraft.debug == null ? "" : minecraft.debug;
        if (debug.equals(lastDebug)) return null;
        lastDebug = debug;
        return debug;
    }

    /**
     * Return the number of sections meshed in the last second.
     *
     * Angelica's {@code MixinMinecraft_ChunkUpdates} redirects {@code WorldRenderer.chunksUpdated} to
     * {@code CeleritasDebug.readAndResetChunkUpdateCounter()}, so the number is a count of Celeritas meshing
     * completions. {@code Minecraft.runGameLoop()} resets the counter once a second, when {@code runGameLoop()}
     * rebuilds {@code Minecraft.debug}. A call of {@code readAndResetChunkUpdateCounter()} from this class would take
     * sections from that count.
     */
    private static int meshingRate(String debug) {
        int at = debug.indexOf(" chunk updates");
        if (at < 0) return -1;
        int start = debug.lastIndexOf(' ', at - 1) + 1;
        try {
            return Integer.parseInt(debug.substring(start, at));
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    private double recentMedianMillis() {
        int sampleCount = Math.min(recentAt, recent.length);
        if (sampleCount < 64) return -1;
        long[] copy = Arrays.copyOf(recent, sampleCount);
        Arrays.sort(copy);
        return copy[sampleCount / 2] / NANOS_PER_MILLISECOND;
    }

    private static void warnWarmupCeiling(boolean isMeshingIdle, boolean isFrameTimeStable) {
        List<String> openGates = new ArrayList<>();
        if (!isMeshingIdle) openGates.add("meshing");
        if (!isFrameTimeStable) openGates.add("frame_time_unsettled");
        Obj2LT.LOG.warn("ltbench.warmup_ceiling open_gates={}", String.join(",", openGates));
    }

    /**
     * FML posts {@link TickEvent.RenderTickEvent} once per drawn frame. The rate of client ticks doesn't depend on the
     * framerate.
     */
    @SubscribeEvent
    public void onRenderTick(TickEvent.RenderTickEvent event) {
        if (event.phase != TickEvent.Phase.END || stage == Stage.DONE) return;
        long now = System.nanoTime();
        if (lastFrame != 0) {
            recent[recentAt++ % recent.length] = now - lastFrame;
            if (stage == Stage.MEASURING) {
                if (frames == frameTimes.length) frameTimes = Arrays.copyOf(frameTimes, frames * 2);
                frameTimes[frames++] = now - lastFrame;
            }
        }
        lastFrame = now;
    }

    private long stageElapsedNanos() {
        return System.nanoTime() - stageStart;
    }

    private void enterStage(Stage next) {
        stage = next;
        stageStart = System.nanoTime();
        Obj2LT.LOG.info("ltbench.stage stage={}", next);
    }

    private void applySetup(Minecraft minecraft, EntityClientPlayerMP player) {
        minecraft.gameSettings.renderDistanceChunks = config.renderDistance();
        minecraft.gameSettings.limitFramerate = UNLIMITED_FRAMERATE;
        // Minecraft calls Display.setVSyncEnabled() only at startup and in GameSettings.setOptionValue(), so vsync
        // stays on after an assignment to the field alone. When vsync is on, a compositor that takes the window for
        // occluded stops the frame callbacks, and the run drops to 1 fps.
        minecraft.gameSettings.enableVsync = false;
        Display.setVSyncEnabled(false);

        // Minecraft opens at 854x480, and the window stays 854x480 under gamescope -W/-H and
        // --force-windows-fullscreen. A frame of 854x480 has little fill work, so each build renders at thousands of
        // fps, and a person who compares the CSV rows can't tell two builds apart.
        int width = config.width();
        int height = config.height();
        if (minecraft.displayWidth != width || minecraft.displayHeight != height) {
            try {
                Display.setDisplayMode(new DisplayMode(width, height));
                minecraft.resize(width, height);
            } catch (LWJGLException e) {
                Obj2LT.LOG.warn("ltbench.resize_failed width={} height={}", width, height, e);
            }
        }
        minecraft.gameSettings.pauseOnLostFocus = false; // the bench window doesn't have focus
        minecraft.gameSettings.hideGUI = true;
        minecraft.gameSettings.showDebugInfo = false;
        minecraft.gameSettings.fancyGraphics = true;

        for (String command : config.setupCommands()) player.sendChatMessage(command);
        enterStage(Stage.SETUP);
    }

    /**
     * During a run, the player drifts under gravity, knockback, and the position corrections of the server. A camera
     * set once would drift a few blocks, and the frame times at the end of the run would be of another scene.
     */
    private void pinCamera(EntityClientPlayerMP player) {
        player.setPositionAndRotation(config.x(), config.y(), config.z(), config.yaw(), config.pitch());
        player.motionX = player.motionY = player.motionZ = 0;
        player.capabilities.isFlying = true;
        player.onGround = false;
        player.rotationYaw = config.yaw();
        player.rotationPitch = config.pitch();
    }

    private void finish(Minecraft minecraft) {
        enterStage(Stage.DONE);
        if (frames < 2) {
            Obj2LT.LOG.warn("ltbench.no_frames");
            return;
        }
        long[] sorted = Arrays.copyOf(frameTimes, frames);
        Arrays.sort(sorted);

        double totalMs = 0;
        for (long frameNanos : sorted) totalMs += frameNanos / NANOS_PER_MILLISECOND;
        double meanFps = frames / (totalMs / 1000.0);

        int lowCount = Math.max(1, frames / 100);
        double lowMs = 0;
        for (int i = frames - lowCount; i < frames; i++) lowMs += sorted[i] / NANOS_PER_MILLISECOND;
        double onePercentLow = 1000.0 / (lowMs / lowCount);

        String renders = minecraft.renderGlobal == null ? "?" : minecraft.renderGlobal.getDebugInfoRenders();
        int chunksDrawn = -1;
        int space = renders.indexOf(' ');
        int slash = renders.indexOf('/');
        if (0 <= space && space < slash) {
            try {
                chunksDrawn = Integer.parseInt(renders.substring(space + 1, slash));
            } catch (NumberFormatException ignored) {}
        }

        String row = String.format(
            "%s,%d,%.1f,%.2f,%.2f,%.2f,%.2f,%.1f,%dx%d,%d,%d,%.0f",
            config.label(),
            frames,
            totalMs / 1000.0,
            meanFps,
            sorted[frames / 2] / NANOS_PER_MILLISECOND,
            sorted[(int) (frames * 0.95)] / NANOS_PER_MILLISECOND,
            sorted[(int) (frames * 0.99)] / NANOS_PER_MILLISECOND,
            onePercentLow,
            minecraft.displayWidth,
            minecraft.displayHeight,
            chunksDrawn,
            rebuildsWhileMeasuring,
            settleNanos / NANOS_PER_SECOND);

        Obj2LT.LOG.info("ltbench.row {}", row);
        final double THROTTLED_MEDIAN_NANOS = 200e6;
        boolean isThrottled = meanFps < 5.0 || sorted[frames / 2] > THROTTLED_MEDIAN_NANOS;
        if (isThrottled) {
            Obj2LT.LOG.warn("ltbench.implausible reason=throttled fps_mean={}", String.format("%.1f", meanFps));
        }
        boolean isBelowRealFillResolution = minecraft.displayWidth < 640 || minecraft.displayHeight < 480;
        if (isBelowRealFillResolution) {
            Obj2LT.LOG.warn(
                "ltbench.implausible reason=small_viewport width={} height={}",
                minecraft.displayWidth,
                minecraft.displayHeight);
        }
        if (rebuildsWhileMeasuring > 0) {
            Obj2LT.LOG.warn("ltbench.implausible reason=meshed_during sections={}", rebuildsWhileMeasuring);
        }
        if (chunksDrawn == 0) {
            Obj2LT.LOG.warn("ltbench.implausible reason=no_chunks_drawn");
        }
        boolean isNewFile = !Files.isRegularFile(outFile);
        try (Writer out = Files
            .newBufferedWriter(outFile, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND)) {
            if (isNewFile) out.write(
                "label,frames,seconds,fps_mean,ms_p50,ms_p95,ms_p99,fps_1pct_low,viewport,chunks,meshed_during,settle_s\n");
            out.write(row + "\n");
        } catch (IOException e) {
            Obj2LT.LOG.warn("ltbench.csv_unwritable path={}", outFile, e);
        }

        if (config.quitAfter()) minecraft.shutdown();
    }

    @Desugar
    private record BenchConfig(String label, String world, List<String> setupCommands, double x, double y, double z,
        float yaw, float pitch, long warmupNanos, long measureNanos, int renderDistance, int width, int height,
        double settleTolerance, int settleSamples, int settleStable, boolean quitAfter) {

        BenchConfig {
            setupCommands = ImmutableList.copyOf(setupCommands);
        }

        static BenchConfig parseConfig(Properties properties) {
            String[] position = setting(properties, "pos", "0,80,0").split(",");
            String[] resolution = setting(properties, "resolution", "1920x1080").split("x");
            List<String> setupCommands = new ArrayList<>();
            for (String command : setting(properties, "setupCommands", "").split(";")) {
                if (!command.trim()
                    .isEmpty()) setupCommands.add(command.trim());
            }
            return new BenchConfig(
                setting(properties, "label", "unlabelled"),
                setting(properties, "world", ""),
                setupCommands,
                Double.parseDouble(position[0]),
                Double.parseDouble(position[1]),
                Double.parseDouble(position[2]),
                Float.parseFloat(setting(properties, "yaw", "0")),
                Float.parseFloat(setting(properties, "pitch", "0")),
                (long) (Double.parseDouble(setting(properties, "warmupSeconds", "30")) * NANOS_PER_SECOND),
                (long) (Double.parseDouble(setting(properties, "measureSeconds", "30")) * NANOS_PER_SECOND),
                Integer.parseInt(setting(properties, "renderDistance", "12")),
                Integer.parseInt(resolution[0].trim()),
                Integer.parseInt(resolution[1].trim()),
                Double.parseDouble(setting(properties, "settleTolerance", "0.03")),
                Integer.parseInt(setting(properties, "settleSamples", "4")),
                Integer.parseInt(setting(properties, "settleStable", "4")),
                Boolean.parseBoolean(setting(properties, "quitAfter", "true")));
        }

        private static String setting(Properties properties, String key, String fallback) {
            return properties.getProperty(key, fallback)
                .trim();
        }
    }
}
