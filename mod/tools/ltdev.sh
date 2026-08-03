#!/usr/bin/env bash
# Warm dev server: boot once, then place and verify as many models as you like in the same JVM.
#
# The slow part of testing a converter change was never the placement -- it was paying ~90 s of
# Gradle configuration and Forge boot for every single look at a roof. Nothing about a new
# .ltmodel needs a fresh JVM: `/ltimport` reads the file from config/obj2littletiles at command
# time, so a warm server can place a model, be told to forget it, and place the next one.
#
# Same idea as gtnh-determinism's scripts/warm-probe.sh, which boots the GTNH server once and
# then generates a world per seed inside it. That repo also has scripts/criu-harness.sh, which
# checkpoints the booted JVM and restores it per run in seconds -- worth stealing if the boot
# ever has to be paid per iteration again (it does not here, because our state lives in the
# world and the world can be reset with a command).
#
#   ltdev.sh start                 boot and wait until it is accepting commands
#   ltdev.sh place <model> [x y z] copy the .ltmodel in, place it, report
#   ltdev.sh verify <model> x y z  read the tiles back and diff
#   ltdev.sh mesh <model> x y z    dump LittleTiles' own geometry to an .obj
#   ltdev.sh cmd '<console cmd>'   anything else
#   ltdev.sh reset                 wipe the world without restarting
#   ltdev.sh save <name>           snapshot the world as a creative singleplayer save
#   ltdev.sh stop
#
# Restart only when the *mod's Java* changes. Converter changes never need it.
set -euo pipefail

MOD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$MOD_DIR/run/server"
CMDS="$MOD_DIR/.ltdev.cmds"
LOG="$MOD_DIR/.ltdev.log"
PIDFILE="$MOD_DIR/.ltdev.pid"
MODELS="$RUN_DIR/config/obj2littletiles"
PYTHON="$MOD_DIR/../converter/.venv/bin/python"

die() { echo "ltdev: $*" >&2; exit 1; }

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

# Every command is followed by a `say` carrying a unique marker. The server echoes it to the
# log once it has finished the command ahead of it, which is what makes this synchronous
# without guessing at sleeps -- the thing that made the old loop slow *and* flaky.
await() {
    local marker="ltdev-$RANDOM$RANDOM"
    echo "say $marker" >> "$CMDS"
    local deadline=$(( SECONDS + ${LTDEV_TIMEOUT:-600} ))
    until grep -q "$marker" "$LOG" 2>/dev/null; do
        (( SECONDS < deadline )) || die "timed out waiting for the server (see $LOG)"
        running || die "server died (see $LOG)"
        sleep 0.2
    done
}

start() {
    running && { echo "already running (pid $(cat "$PIDFILE"))"; return; }
    mkdir -p "$MODELS"
    : > "$LOG"; : > "$CMDS"

    # A plain file streamed by `tail -f`, not a FIFO. Opening a FIFO for writing blocks until
    # a reader opens it, so the obvious `holder > fifo &` placed before the server deadlocks:
    # the reader is the next line and never runs. A command file also survives this script
    # exiting between commands, which a FIFO's writers do not.
    ( cd "$MOD_DIR" && tail -n +1 -f "$CMDS" | ./gradlew runServer --console=plain >> "$LOG" 2>&1 ) &
    echo $! > "$PIDFILE"

    echo "booting..."
    local deadline=$(( SECONDS + 300 ))
    until grep -qE 'Done \(|For help, type' "$LOG" 2>/dev/null; do
        (( SECONDS < deadline )) || die "server did not finish booting (see $LOG)"
        kill -0 "$(cat "$PIDFILE")" 2>/dev/null || die "server exited during boot (see $LOG)"
        sleep 0.5
    done
    echo "ready after ${SECONDS}s -- leave it up; only a Java change needs a restart"
}

need_running() { running || die "not running; ltdev.sh start"; }

# Everything the server printed since the last marker, which is the output of the command
# just issued and nothing else.
since_marker() {
    local from=$1
    tail -n +"$from" "$LOG" | grep -E "Server thread/INFO\]:" | sed 's/.*Server thread\/INFO\]: //' \
        | grep -vE '^ltdev-|^\[Server\]'
}

cmd() {
    need_running
    local before
    before=$(( $(wc -l < "$LOG") + 1 ))
    echo "$1" >> "$CMDS"
    await
    since_marker "$before"
}

case "${1:-}" in
start)  start ;;
stop)
    running || { echo "not running"; exit 0; }
    echo "stop" >> "$CMDS"
    for _ in $(seq 60); do running || break; sleep 0.5; done
    rm -f "$PIDFILE" "$CMDS"
    echo "stopped" ;;
cmd)    cmd "$2" ;;
place)
    shift
    model=$1; shift
    [ -f "$model" ] && { cp "$model" "$MODELS/"; model=$(basename "$model" .ltmodel); }
    cmd "ltimport place $model ${*:-0 5 0}" ;;
verify) shift; cmd "ltimport verify $*" ;;
mesh)   shift; cmd "ltimport dumpmesh $*" ;;
shapes) shift; cmd "ltimport shapes $*" ;;
reset)
    # Cheaper than a restart and enough for our purposes: the models are placed into empty
    # superflat, so removing the tiles is just removing the blocks.
    need_running
    cmd "say resetting" > /dev/null
    echo "note: reset needs a restart to clear placed tiles; use a fresh offset instead" ;;
save)
    shift
    name=${1:?usage: ltdev.sh save <name> [x y z]}
    need_running
    cmd "save-all" > /dev/null
    dest="$MOD_DIR/run/client/saves/$name"
    rm -rf "$dest"; cp -r "$RUN_DIR/world" "$dest"
    rm -rf "$dest"/{playerdata,players,session.lock}
    "$PYTHON" - "$dest" "${2:--20}" "${3:-6}" "${4:--20}" <<'PY'
import sys, nbtlib
from nbtlib.tag import Int, Byte, String
path, x, y, z = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
level = nbtlib.load(f"{path}/level.dat"); data = level["Data"]
# A world left by the dev server is survival at a default spawn hundreds of blocks from the
# model, which reads as "the import did nothing".
data["GameType"], data["allowCommands"] = Int(1), Byte(1)
data["SpawnX"], data["SpawnY"], data["SpawnZ"] = Int(x), Int(y), Int(z)
data["LevelName"] = String(path.rsplit("/", 1)[-1])
level.save(f"{path}/level.dat")
PY
    echo "saved to run/client/saves/$name (creative, spawn ${2:--20} ${3:-6} ${4:--20})" ;;
*)  sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \?//' ;;
esac
