#!/usr/bin/env python3
"""Pin a copied world's state so two benchmark runs see the same scene.

The world comes out of `headless-import.sh`, i.e. a dedicated server, and is copied into the
client's saves. That leaves `allowCommands=0`, so every `/time` and `/weather` the benchmark
sends is answered with "You do not have permission to use this command" -- in chat, which nothing
reads -- and the run quietly measures whatever the clock happened to say. Time of day is not a
detail here: it moves the sun, and with it shadow direction, shadow-map coverage and sky
brightness, all of which change the frame time by more than the thing being benchmarked.

So set it in level.dat rather than asking the game nicely.

    obj2littletiles/converter/.venv/bin/python prep-bench-world.py run/client/saves/bench
"""
import sys
from pathlib import Path

import nbtlib
from nbtlib import Byte, Int, Long, String

world = Path(sys.argv[1] if len(sys.argv) > 1 else "run/client/saves/bench")
path = world / "level.dat"
if not path.is_file():
    sys.exit(f"no level.dat at {path}")

level = nbtlib.load(str(path))
data = level["Data"]

data["allowCommands"] = Byte(1)  # /gamemode, /time, /weather actually take effect
data["GameType"] = Int(1)        # creative: no fall damage or drowning while the camera is pinned
data["hardcore"] = Byte(0)
data["Time"] = Long(6000)
data["DayTime"] = Long(6000)     # midday, sun overhead, shadows identical every run
data["raining"] = Byte(0)
data["thundering"] = Byte(0)
data["rainTime"] = Int(1_000_000)      # further out than any run, so weather never starts mid-measure
data["thunderTime"] = Int(1_000_000)

# Anything that ticks is a source of frame-to-frame variance that has nothing to do with the
# renderer, and mob spawning is also a source of *geometry* that differs between runs.
for key, value in (
    ("doDaylightCycle", "false"),
    ("doWeatherCycle", "false"),
    ("doMobSpawning", "false"),
    ("doFireTick", "false"),
    ("doMobLoot", "false"),
    ("doTileDrops", "false"),
    ("mobGriefing", "false"),
    ("randomTickSpeed", "0"),
):
    data["GameRules"][key] = String(value)

level.save()
print(f"pinned {path}: creative, cheats on, midday, clear, nothing ticking")
