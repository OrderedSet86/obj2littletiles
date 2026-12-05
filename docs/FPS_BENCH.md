# Framerate benchmark

The FPS number on the F3 screen changes with the camera position, the view direction, the time of day, and whether the
chunks in view have finished meshing. Each of these changes the number by more than a renderer change does. `FpsBench`
pins the camera and world state, waits for the frame time to settle, and writes frame-time percentiles to a CSV file. A
player notices slow frames, and slow frames barely change a mean framerate.

| File | Role |
|---|---|
| `FpsBench.java` | In-game half. Loads the world, pins the camera and world state, waits for meshing and frame time to settle, times frames, appends a CSV row, and quits. |
| `fps-bench.sh` | Runs an A/B test of two LittleTiles jars on one world in the dev client. |
| `fps-bench-prism.sh` | Runs the same A/B test in `GTNH-LTBench`, a copy of a GTNH Prism instance. |
| `prep-bench-world.py` | Pins `level.dat`, so each run has the same scene. |
| `headless-import.sh` | Builds the world from a manifest through the console of a dedicated server. |

## Benchmark run

Run these steps from `mod/`:

```sh
# 1. Build a world containing the model, with no game session
printf '# model,x,y,z\ndragonbaked90p2,0,60,0\n' > run/server/config/obj2littletiles/bench.csv
SPAWN=14,110,-45 ./headless-import.sh bench.csv 0,0,0

# 2. Stage it for the client and pin its state
cp -r run/server/world run/client/saves/bench
../converter/.venv/bin/python prep-bench-world.py run/client/saves/bench

# 3. Put baseline-dev.jar and patched-dev.jar in $JARS_DIR, then run
ls "$JARS_DIR"/{baseline,patched}-dev.jar
WORLD=bench ./fps-bench.sh --repeat 3
```

`JARS_DIR` defaults to `/home/order/Games/_endfield_work/lt-jars`. `fps-bench.sh` prints `run/client/config/ltbench.csv`
as a table with these columns: `label, frames, seconds, fps_mean, ms_p50, ms_p95, ms_p99, fps_1pct_low, viewport,
chunks, meshed_during, settle_s`. `FpsBench` saves a screenshot of each run in `run/client/screenshots/<label>.png`.

## Sources of wrong numbers

A run with one of these problems ends without an error, and `FpsBench` writes a plausible number. `FpsBench` writes
`viewport`, `chunks`, and `meshed_during` beside the timings, and logs `ltbench.implausible` for a row with one of these
signs:

- a mean below 5 fps, or a median frame time above 200 ms
- a viewport smaller than 640 × 480
- sections meshed during the measurement
- 0 chunk renderers drawn

`fps-bench.sh` prints the last three `ltbench` lines of each run, such as the `ltbench.implausible` lines.

**`gameSettings.enableVsync = false` alone leaves vsync on.** Vanilla calls `Display.setVSyncEnabled` only from
`GameSettings.setOptionValue`. When vsync is on and the window is occluded, the compositor stops sending frame
callbacks, and `FpsBench` records about 1 fps. `FpsBench` calls `Display.setVSyncEnabled(false)`.

**The compositor can throttle a visible window.** `fps-bench.sh` runs the client inside `gamescope --backend headless`,
so the compositor can't occlude the window, and the client doesn't take focus. `--windowed` runs the client in a visible
window.

**A world from a dedicated server has `allowCommands=0`.** Each `/time` and `/weather` command from the benchmark fails
with a permission error, and the error appears in chat only. `FpsBench` then measures at the time of day that the world
had, and time of day moves the shadow direction and the sky brightness. `prep-bench-world.py` sets creative mode,
cheats, midday, and clear weather in `level.dat`, and turns off the daylight cycle, weather cycle, mob spawning, and
random ticks.

**Minecraft opens at 854 × 480.** `gamescope -W/-H` and `--force-windows-fullscreen` don't change that size. The GPU
does little fill work at 854 × 480, and each build runs at thousands of fps. `FpsBench` calls `Display.setDisplayMode`
with `resolution` from `ltbench.properties`. The default `resolution` is 1920x1080.

**One model is a small load.** One 90-block statue adds about 0.1 ms per frame on an RTX 4070 at 1080p, and the noise
between runs is about 0.02 ms. Nine statues (639,243 tiles) put the scene at about 1 ms per frame, where a 20% change is
clear.

**A short warm-up times the chunk build.** `FpsBench` starts the measurement when meshing stops and the median frame
time settles, or at `warmupSeconds`. When the log has `ltbench.warmup_ceiling`, run `fps-bench.sh`
again with a higher `WARMUP`, such as `WARMUP=60 ./fps-bench.sh`.

## Results

Compare `ms_p50` and `ms_p99`. Frame time grows linearly with the work of a frame, and framerate doesn't. A mean can
look fine while each chunk rebuild drops a frame that a player sees. `fps_1pct_low` is the mean framerate of the slowest
1% of frames.

Before you trust a row, check that `chunks` is above 0, `meshed_during` is 0, and `viewport` is the resolution you asked
for. Pass `--repeat 2` or more. `fps-bench.sh` flips the order of the two jars on each repeat, and the flip cancels a
drift such as GPU warm-up.

`--away` turns the camera 180° for a floor reading. The difference between the normal run and the `--away` run is the
cost of the model.
