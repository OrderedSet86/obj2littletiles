# Measuring framerate on a build

An FPS number read off F3 cannot answer "did this renderer change help". It moves with where you
stand, which way you face, the time of day, and whether the chunk you are looking at has finished
building — each by more than the effect being measured. This harness pins all of that and reports
frame times rather than an average, because the tail is what a player notices.

Three pieces:

| | |
|---|---|
| `FpsBench.java` | in-game half: loads the world, pins the camera and world state, times frames, writes a CSV row, quits |
| `fps-bench.sh` | A/Bs two LittleTiles jars against one world, interleaved |
| `prep-bench-world.py` | pins `level.dat` so the scene is identical every run |

## Running one

```sh
# 1. Build a world containing the model, with no game session
printf '# model,x,y,z\ndragonbaked90p2,0,60,0\n' > run/server/config/obj2littletiles/bench.csv
SPAWN=14,110,-45 ./headless-import.sh bench.csv 0,0,0

# 2. Stage it for the client and pin its state
cp -r run/server/world run/client/saves/bench
../converter/.venv/bin/python prep-bench-world.py run/client/saves/bench

# 3. Put the two jars where the script looks, then run
ls /home/order/Games/_endfield_work/lt-jars/{baseline,patched}-dev.jar
WORLD=bench ./fps-bench.sh --repeat 3
```

Output columns are `label, frames, seconds, fps_mean, ms_p50, ms_p95, ms_p99, fps_1pct_low,
viewport, chunks`. A screenshot per run lands in `run/client/screenshots/<label>.png`.

## Comparing two models rather than two builds

The default varies the jar and holds the world. Mesh-vs-voxel is the other way round — the same
statue exists as 71,027 voxel tiles in `bench` and 47,078 triangles in `meshtile`, both placed at
`0,60,0` — so pass `--jar` and `--worlds`:

```sh
WARMUP=300 MEASURE=30 RENDER_DIST=16 POS=14,105,-70 ./fps-bench.sh \
    --jar ~/Games/_endfield_work/lt-jars/meshtile-dev.jar \
    --worlds bench,meshtile --labels voxel,mesh --shaders --repeat 3
```

`--worlds` without `--jar` is refused. Holding the build constant is not tidiness: a jar without
`LittleTileMesh` renders the mesh world as nothing at all, and nothing at all benchmarks extremely
well.

Build both worlds the same way and at the same origin, or the comparison silently becomes a
comparison of two camera framings. `headless-import.sh` takes `MODE=mesh` for `.ltmesh` models:

```sh
LTJAR=~/…/littletiles-…-dev.jar MODE=mesh SPAWN=14,110,-70 \
    ./headless-import.sh benchmesh9.csv 0,0,0
```

**Place meshes at a y that is a multiple of 16.** The slicer splits triangles at chunk-section
planes in the model's own coordinates and placement then adds the origin, so a y of 60 puts every
split 4 blocks off. Geometry filed under a section it does not sit in is frustum-culled while
still on screen — the model loses pieces from some angles, which reads as a rendering bug and
benchmarks as a speedup.

## Was the machine quiet?

Every row carries what the hardware was doing over exactly the interval it describes:
`gpu_mhz_min, gpu_mhz_mean, gpu_temp_max, cpu_busy_max, throttle, state`. `state` is `clean` or
`DIRTY-clock` / `DIRTY-cpu` / `DIRTY-throttled`, and a dirty row is called out on stdout as the
run finishes. Thresholds are `CLOCK_DRIFT_PCT` (default 5) and `CPU_BUSY_MAX` (default 50).

This is not paranoia. A compile in another terminal, or the card drifting down a boost bin as it
warms over a six-run session, moves frame time by more than the effects being measured, and shows
up in the timings as nothing but noise. The window comes from the mod itself — `FpsBench` prints
`[ltbench] window <startMs> <endMs>` — because warm-up is settle-gated and so its length is not
known in advance.

`throttle` deliberately ignores `GpuIdle` and `ApplicationsClocksSetting`. The latter is set by
exactly the `nvidia-smi --lock-gpu-clocks` you would apply to make runs comparable in the first
place, so counting it would mark every properly pinned run as contaminated.

## Things that silently produce a wrong number

Every one of these was hit while building this, and each produced a plausible-looking result
rather than an error. They are why the harness records `viewport` and `chunks` next to the timings
and shouts `IMPLAUSIBLE` rather than trusting itself.

**Setting `gameSettings.enableVsync = false` does nothing.** Vanilla only ever calls
`Display.setVSyncEnabled` from `GameSettings.setOptionValue`, so assigning the field leaves vsync
genuinely on. With vsync on, a compositor that considers the window occluded stops sending frame
callbacks, and the run records **1 fps at exactly 1001 ms per frame** — indistinguishable from a
catastrophic regression. `FpsBench` calls `Display.setVSyncEnabled(false)` directly.

**Don't fix that by raising the window.** An earlier version re-focused the game every five
seconds, which makes the machine unusable for the length of the run. The client runs inside
`gamescope --backend headless` instead: no window, nothing to occlude, nothing to focus.

**A world copied from a dedicated server has `allowCommands=0`.** Every `/time` and `/weather` the
bench sends is refused, in chat, where nothing reads it — so the run measures whatever the clock
happened to say, and time of day moves shadow direction and sky brightness. `prep-bench-world.py`
sets it in `level.dat` instead, along with fixed midday, clear weather and no ticking.

**Minecraft opens at 854x480 and neither `gamescope -W/-H` nor `--force-windows-fullscreen` moves
it.** At that size there is almost no fill work; every build renders at ~3,000 fps and the
comparison resolves nothing. `FpsBench` calls `Display.setDisplayMode` itself.

**One model is not enough load.** A single 90-block statue costs ~0.1 ms/frame on a 4070 at 1080p,
against ~0.02 ms of run-to-run noise — the effect is real but barely above the floor. Nine of them
(639,243 tiles) put the scene at ~1 ms/frame, where a 20% change is unmistakable.

**A fixed frame-time buffer truncates.** 65,536 entries fills in 14.4 s at 4,500 fps, and the run
then reports that short duration as though it were the whole measurement. It grows now.

**`date +%s%3N` does not truncate here.** This machine's `date` is uutils coreutils, which ignores
the width modifier in `%N` and returns full nanoseconds — so a "milliseconds" timestamp becomes a
19-digit one, every window comparison stops matching, and the contamination columns come back
`unsampled` rather than wrong. The sampler uses bash's `EPOCHSECONDS` instead.

**Adding a dependency breaks the bench until you fetch it once.** The script runs Gradle
`--offline`, and `gradlew dependencies` resolves metadata without downloading artifacts — so a
newly declared mod looks resolved and then fails every run with `No cached version available for
offline mode`, which reads as the harness being broken. Force the artifacts down once with a task
that actually resolves the configuration to files before benching.

## Interpreting it

Compare `ms_p50` and `ms_p99`, not `fps_mean` — frame time is linear in the work done, framerate
is not, and a mean can look healthy while every chunk rebuild drops a visible hitch. `fps_1pct_low`
is the tail expressed as a framerate.

Always check `chunks` is non-zero and `viewport` is what you asked for before believing a row.
`--away` turns the camera around for a floor reading: the difference between it and the normal
run is what the model actually costs.
