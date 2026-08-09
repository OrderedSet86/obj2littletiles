package com.orderedset.obj2lt;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileWriter;
import java.io.IOException;
import java.util.Arrays;
import java.util.Properties;

import net.minecraft.client.Minecraft;
import net.minecraft.client.entity.EntityClientPlayerMP;
import net.minecraft.client.gui.GuiMainMenu;
import net.minecraft.util.ScreenShotHelper;

import org.lwjgl.LWJGLException;
import org.lwjgl.opengl.Display;
import org.lwjgl.opengl.DisplayMode;

import cpw.mods.fml.common.eventhandler.SubscribeEvent;
import cpw.mods.fml.common.gameevent.TickEvent;

/**
 * Unattended framerate measurement, so two builds can be compared without a human holding the
 * mouse still.
 *
 * A framerate read off F3 is worth very little here: it moves with where you happen to be
 * standing, which way you are facing, what the sun is doing and whether the chunk you are looking
 * at has finished building. All of those change the answer by more than the thing being measured.
 * So this pins every one of them — position, angle, time of day, weather, render distance, vsync —
 * runs a fixed warm-up so chunk building is finished before timing starts, and reports frame times
 * rather than an averaged FPS counter, because the tail is what a player actually notices.
 *
 * Driven entirely by {@code config/ltbench.properties}; absent that file this class does nothing.
 * The run is fire-and-forget: load the world, wait, measure, append a CSV row, quit.
 *
 * <pre>
 * autorun          = true
 * label            = patched          # free-form, ends up in the CSV
 * setupCommands    = /gamemode 1;/time set 6000;/weather clear
 * pos              = 40,120,-70       # camera position
 * yaw              = 35
 * pitch            = 12
 * warmupSeconds    = 30               # chunk building must finish inside this
 * measureSeconds   = 30
 * renderDistance   = 12
 * out              = ltbench.csv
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

    private final File configFile;
    private final File outFile;

    private Properties config;
    private Stage stage = Stage.WAITING;
    private boolean launched;
    private boolean shot;

    /**
     * Sections meshed per second, straight off the counter the F3 overlay shows. Angelica's
     * MixinMinecraft_ChunkUpdates redirects WorldRenderer.chunksUpdated to
     * CeleritasDebug.readAndResetChunkUpdateCounter, so this is celeritas meshing completions --
     * i.e. exactly the work an ISBRH change makes more or less expensive. Reading Minecraft.debug
     * rather than the counter itself keeps it non-destructive; the counter is reset every frame by
     * the game and stealing from it would corrupt the reading.
     */
    private int meshingRate(Minecraft mc) {
        String debug = mc.debug;
        int at = debug == null ? -1 : debug.indexOf(" chunk updates");
        if (at < 0) return -1;
        int start = debug.lastIndexOf(' ', at - 1) + 1;
        try {
            return Integer.parseInt(debug.substring(start, at));
        } catch (RuntimeException e) {
            return -1;
        }
    }

    private String lastDebug = "";
    private int settledSamples;
    private int rebuildsWhileMeasuring;
    private long settleNanos;

    /**
     * Recent frame times, kept during warm-up as well as measurement, so the run can wait for the
     * frame time itself to converge rather than for a duration someone guessed.
     *
     * Waiting only for chunk meshing to stop is not enough: a scene settles its geometry in about
     * 25 s, but the render loop is still being JIT-compiled well after that, and starting there
     * produced a 36% spread between identical runs.
     */
    private final long[] recent = new long[512];
    private int recentAt;
    private long lastCheck;
    private double lastMedian;
    private int stableChecks;

    private double recentMedian() {
        int n = Math.min(recentAt, recent.length);
        if (n < 64) return -1;
        long[] copy = Arrays.copyOf(recent, n);
        Arrays.sort(copy);
        return copy[n / 2] / 1e6;
    }

    private double x, y, z;
    private float yaw, pitch;
    private long warmupNanos, measureNanos;
    private String label;
    private boolean quitAfter;

    private long stageStart;
    /** Wall clock at which measurement began, for correlating outside samples with these frames. */
    private long measureStartEpochMs;
    private long lastFrame;
    // Grows on demand. A fixed 65,536 silently truncated a 15 s run at 4,500 fps and then
    // reported the short duration as if it were the whole measurement.
    private long[] frameTimes = new long[1 << 16];
    private int frames;

    public FpsBench(File configDir) {
        this.configFile = new File(configDir, "ltbench.properties");
        this.outFile = new File(configDir, "ltbench.csv");
    }

    /** Whether a benchmark is configured at all. Callers skip registration when false. */
    public boolean enabled() {
        if (!configFile.isFile()) return false;
        config = new Properties();
        try (FileInputStream in = new FileInputStream(configFile)) {
            config.load(in);
        } catch (IOException e) {
            System.err.println("[ltbench] could not read " + configFile + ": " + e);
            return false;
        }
        return Boolean.parseBoolean(config.getProperty("autorun", "false"));
    }

    private String get(String key, String fallback) {
        return config.getProperty(key, fallback)
            .trim();
    }

    @SubscribeEvent
    public void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END || stage == Stage.DONE) return;

        Minecraft mc = Minecraft.getMinecraft();

        // Load the world ourselves rather than relying on a launcher flag, so the same config
        // drives a Prism instance and a Gradle runClient alike.
        String world = get("world", "");
        if (mc.theWorld == null && !world.isEmpty() && mc.currentScreen instanceof GuiMainMenu) {
            if (!launched) {
                launched = true;
                System.out.println("[ltbench] loading world " + world);
                mc.launchIntegratedServer(world, world, null);
            }
            return;
        }

        EntityClientPlayerMP player = mc.thePlayer;
        // A world plus a player plus no open GUI. The last one matters: the integrated server
        // pauses behind a GUI, so timing anything with the menu up measures a frozen world.
        if (mc.theWorld == null || player == null || mc.currentScreen != null) return;

        switch (stage) {
            case WAITING -> begin(mc, player);
            case SETUP -> {
                hold(player);
                if (elapsed() > 2_000_000_000L) enter(Stage.WARMUP);
            }
            case WARMUP -> {
                hold(player);
                // Wait for the scene to stop being built rather than guessing a duration. A large
                // import is meshed as a backlog spread over many frames under an adaptive budget,
                // so "how long is enough" depends on how expensive the mesher is -- which is the
                // very thing under test. A fixed warm-up therefore biases against the slower
                // build, by measuring more of its backlog. warmupSeconds is now only a ceiling.
                String debug = mc.debug == null ? "" : mc.debug;
                if (!debug.equals(lastDebug)) {
                    lastDebug = debug;
                    int rate = meshingRate(mc);
                    settledSamples = rate == 0 ? settledSamples + 1 : 0;
                }
                // Second gate: the frame time has to stop moving. Sampled on its own clock so it
                // is independent of how often Minecraft refreshes its debug string.
                if (System.nanoTime() - lastCheck > 2_000_000_000L) {
                    lastCheck = System.nanoTime();
                    double median = recentMedian();
                    if (median > 0 && lastMedian > 0
                        && Math.abs(median - lastMedian) / lastMedian
                            < Double.parseDouble(get("settleTolerance", "0.03"))) {
                        stableChecks++;
                    } else {
                        stableChecks = 0;
                    }
                    lastMedian = median;
                }
                boolean settled = settledSamples >= Integer.parseInt(get("settleSamples", "4"))
                    && stableChecks >= Integer.parseInt(get("settleStable", "4"));
                if (settled || elapsed() > warmupNanos) {
                    if (!settled) System.err.println(
                        "[ltbench] WARNING: warm-up ceiling hit with the scene still meshing;"
                            + " raise warmupSeconds; frame time had not converged");
                    settleNanos = elapsed();
                    frames = 0;
                    lastFrame = 0;
                    rebuildsWhileMeasuring = 0;
                    enter(Stage.MEASURING);
                }
            }
            case MEASURING -> {
                hold(player);
                String debug = mc.debug == null ? "" : mc.debug;
                if (!debug.equals(lastDebug)) {
                    lastDebug = debug;
                    int rate = meshingRate(mc);
                    if (rate > 0) rebuildsWhileMeasuring += rate;
                }
                // One frame captured mid-run. A culling change that made things faster by dropping
                // faces that were actually visible would look like a win in the numbers and like
                // holes in the picture, so the picture is part of the result.
                if (!shot) {
                    shot = true;
                    ScreenShotHelper.saveScreenshot(
                        mc.mcDataDir,
                        label + ".png",
                        mc.displayWidth,
                        mc.displayHeight,
                        mc.getFramebuffer());
                }
                if (elapsed() > measureNanos) finish(mc);
            }
            default -> {}
        }
    }

    /** One sample per drawn frame. RenderTickEvent END fires once per frame, unlike client ticks. */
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

    private long elapsed() {
        return System.nanoTime() - stageStart;
    }

    private void enter(Stage next) {
        stage = next;
        stageStart = System.nanoTime();
        // Wall clock, not nanoTime: the only consumer is fps-bench.sh, correlating this window
        // against GPU and CPU samples it took from outside the JVM.
        if (next == Stage.MEASURING) measureStartEpochMs = System.currentTimeMillis();
        System.out.println("[ltbench] " + next);
    }

    private void begin(Minecraft mc, EntityClientPlayerMP player) {
        String[] p = get("pos", "0,80,0").split(",");
        x = Double.parseDouble(p[0]);
        y = Double.parseDouble(p[1]);
        z = Double.parseDouble(p[2]);
        yaw = Float.parseFloat(get("yaw", "0"));
        pitch = Float.parseFloat(get("pitch", "0"));
        label = get("label", "unlabelled");
        warmupNanos = (long) (Double.parseDouble(get("warmupSeconds", "30")) * 1e9);
        measureNanos = (long) (Double.parseDouble(get("measureSeconds", "30")) * 1e9);
        quitAfter = Boolean.parseBoolean(get("quitAfter", "true"));

        // Everything that would otherwise vary between two runs of "the same" test.
        mc.gameSettings.renderDistanceChunks = Integer.parseInt(get("renderDistance", "12"));
        mc.gameSettings.limitFramerate = 260; // "unlimited" in 1.7.10
        // Both halves matter. The field alone changes nothing: vanilla only calls
        // Display.setVSyncEnabled from GameSettings.setOptionValue, so assigning it leaves vsync
        // genuinely on -- and with vsync on, a compositor that treats the window as occluded stops
        // sending frame callbacks, which pins the whole run to 1 fps.
        mc.gameSettings.enableVsync = false;
        Display.setVSyncEnabled(false);

        // Resolution is set here rather than left to the launcher. Minecraft opens at 854x480 by
        // default, and neither a gamescope -W/-H nor --force-windows-fullscreen moves it; at that
        // size there is almost no fill work, every build renders at thousands of fps and the
        // comparison resolves nothing. Fill rate is most of what a shadow pass costs, so the
        // resolution has to be the one being asked about.
        String[] res = get("resolution", "1920x1080").split("x");
        int width = Integer.parseInt(res[0].trim());
        int height = Integer.parseInt(res[1].trim());
        if (mc.displayWidth != width || mc.displayHeight != height) {
            try {
                Display.setDisplayMode(new DisplayMode(width, height));
                mc.resize(width, height);
            } catch (LWJGLException e) {
                System.err.println("[ltbench] could not set " + width + "x" + height + ": " + e);
            }
        }
        mc.gameSettings.pauseOnLostFocus = false; // the window will not be focused
        mc.gameSettings.hideGUI = true;
        mc.gameSettings.showDebugInfo = false;
        mc.gameSettings.fancyGraphics = true;

        for (String command : get("setupCommands", "").split(";")) {
            if (!command.trim()
                .isEmpty()) player.sendChatMessage(command.trim());
        }
        enter(Stage.SETUP);
    }

    /**
     * Pin the camera every tick rather than teleporting once. Gravity, knockback and the server's
     * own position corrections all pull the player off the mark over a 60-second run, and a camera
     * that drifts a few blocks is measuring a different scene by the end.
     */
    private void hold(EntityClientPlayerMP player) {
        player.setPositionAndRotation(x, y, z, yaw, pitch);
        player.motionX = player.motionY = player.motionZ = 0;
        player.capabilities.isFlying = true;
        player.onGround = false;
        player.rotationYaw = yaw;
        player.rotationPitch = pitch;
    }

    private void finish(Minecraft mc) {
        enter(Stage.DONE);
        if (frames < 2) {
            System.err.println("[ltbench] no frames recorded");
            return;
        }
        long[] sorted = Arrays.copyOf(frameTimes, frames);
        Arrays.sort(sorted);

        double totalMs = 0;
        for (long t : sorted) totalMs += t / 1e6;
        double meanFps = frames / (totalMs / 1000.0);

        // The slowest 1% of frames, expressed as the framerate they correspond to. This is the
        // number that tracks perceived stutter; a mean can look fine while every chunk rebuild
        // drops a visible hitch.
        int lowCount = Math.max(1, frames / 100);
        double lowMs = 0;
        for (int i = frames - lowCount; i < frames; i++) lowMs += sorted[i] / 1e6;
        double onePercentLow = 1000.0 / (lowMs / lowCount);

        // What was actually on screen, recorded alongside the timings rather than assumed.
        // A benchmark that renders a 1x1 surface, or an empty scene because the camera ended up
        // in the void, produces a beautiful number and means nothing; both show up here.
        String renders = mc.renderGlobal == null ? "?" : mc.renderGlobal.getDebugInfoRenders();
        int chunksDrawn = -1;
        try {
            chunksDrawn = Integer.parseInt(renders.substring(renders.indexOf(' ') + 1, renders.indexOf('/')));
        } catch (RuntimeException ignored) {
            // leave it at -1; the raw string is in the row either way
        }

        String row = String.format(
            "%s,%d,%.1f,%.2f,%.2f,%.2f,%.2f,%.1f,%dx%d,%d,%d,%.0f",
            label,
            frames,
            totalMs / 1000.0,
            meanFps,
            sorted[frames / 2] / 1e6,
            sorted[(int) (frames * 0.95)] / 1e6,
            sorted[(int) (frames * 0.99)] / 1e6,
            onePercentLow,
            mc.displayWidth,
            mc.displayHeight,
            chunksDrawn,
            rebuildsWhileMeasuring,
            settleNanos / 1e9);

        // Exactly which wall-clock interval the numbers above describe, so the machine's own state
        // over that interval can be judged rather than assumed. Timing a frame is pointless if
        // something else was on the GPU at the time, and that does not show up in the frame times
        // as anything but noise.
        System.out.println("[ltbench] window " + measureStartEpochMs + " " + System.currentTimeMillis());
        System.out.println("[ltbench] " + row);
        // A throttled window looks exactly like a catastrophically slow one, and silently
        // recording that would be worse than not measuring at all.
        if (meanFps < 5.0 || sorted[frames / 2] > 200e6) {
            System.err.println(
                "[ltbench] IMPLAUSIBLE: " + String.format("%.1f", meanFps)
                    + " fps -- the surface was throttled, not slow. This row is not trustworthy.");
        }
        if (mc.displayWidth < 640 || mc.displayHeight < 480) {
            System.err.println(
                "[ltbench] IMPLAUSIBLE: rendering at " + mc.displayWidth
                    + "x"
                    + mc.displayHeight
                    + ". Almost no fill work is being done, so the number is meaningless.");
        }
        if (rebuildsWhileMeasuring > 0) {
            System.err.println(
                "[ltbench] IMPLAUSIBLE: " + rebuildsWhileMeasuring
                    + " sections were still being"
                    + " meshed during the measurement. This times the chunk build, not the frame.");
        }
        if (chunksDrawn == 0) {
            System.err.println(
                "[ltbench] IMPLAUSIBLE: 0 chunk renderers drawn -- the camera is looking at"
                    + " nothing. Check pos/yaw/pitch against where the model actually is.");
        }
        try {
            boolean fresh = !outFile.isFile();
            try (FileWriter out = new FileWriter(outFile, true)) {
                if (fresh) out.write(
                    "label,frames,seconds,fps_mean,ms_p50,ms_p95,ms_p99,fps_1pct_low,viewport,chunks,meshed_during,settle_s\n");
                out.write(row + "\n");
            }
        } catch (IOException e) {
            System.err.println("[ltbench] could not write " + outFile + ": " + e);
        }

        if (quitAfter) mc.shutdown();
    }
}
