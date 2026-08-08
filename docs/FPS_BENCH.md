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

## Interpreting it

Compare `ms_p50` and `ms_p99`, not `fps_mean` — frame time is linear in the work done, framerate
is not, and a mean can look healthy while every chunk rebuild drops a visible hitch. `fps_1pct_low`
is the tail expressed as a framerate.

Always check `chunks` is non-zero and `viewport` is what you asked for before believing a row.
`--away` turns the camera around for a floor reading: the difference between it and the normal
run is what the model actually costs.
