#!/usr/bin/env bash
# Generate a world from .ltmodel files with no game session and no typing in chat.
#
# This is the normal way to place tiles. `obj2lt world` writes block layers only -- tiles
# need LittleTiles' own NBT, which by design is never written from Python (docs/FORMAT.md)
# -- so a tiled model is placed by the mod, and the mod can be driven from a dedicated
# server's console. `/ltimport batch` takes `at=x,y,z`, so it needs no player.
#
#   ./headless-import.sh citylt.csv                       # everything, at 0,4,0
#   ./headless-import.sh citylt.csv 0,4,0 citylt_0_ citylt_1_
#
# Give group prefixes when the build is too large for one JVM. A placed tile costs ~2.8 KB
# resident while its chunk is loaded and `/ltimport batch` never unloads, so a few million
# tiles will hit `GC overhead limit exceeded`. Each prefix runs in its own server session,
# saving and exiting before the next, which returns the memory. Set obj2lt.serverHeap in
# gradle.properties to something generous first.
#
# The world lands in run/server/world; copy it into run/client/saves to walk it.
set -uo pipefail

cd "$(dirname "$0")"

MANIFEST=${1:?usage: headless-import.sh <manifest.csv> [x,y,z] [group-prefix ...]}
AT=${2:-0,4,0}
shift $(( $# > 1 ? 2 : 1 ))
PREFIXES=("$@")
[ ${#PREFIXES[@]} -eq 0 ] && PREFIXES=("")

CONFIG=run/server/config/obj2littletiles
[ -f "$CONFIG/$MANIFEST" ] || { echo "no $CONFIG/$MANIFEST" >&2; exit 1; }
mkdir -p logs

# A server left over from an earlier session holds 25565, and the next one dies at boot
# with BindException -- which reads as a stall rather than a failure.
if (ss -ltn 2>/dev/null || netstat -ltn 2>/dev/null) | grep -q ':25565'; then
    echo "port 25565 is in use -- stop the running server first" >&2; exit 1
fi

# Bounded wait for a line in the log. Also gives up the moment the server is visibly dead,
# so a boot failure is reported in seconds instead of blocking until the timeout.
await() {                     # $1 pattern  $2 seconds  $3 label  $4 log  $5 server pid
    local waited=0
    while ! grep -qE "$1" "$4" 2>/dev/null; do
        if grep -qE 'BindException|SERVER_STOPPED|FAILURE:|GC overhead|OutOfMemory' "$4" 2>/dev/null; then
            echo "  server died before $3: $(grep -oE 'BindException|GC overhead[^"]*|OutOfMemory[^ ]*' "$4" | head -1)" >&2
            return 1
        fi
        kill -0 "$5" 2>/dev/null || { echo "  server exited before $3" >&2; return 1; }
        sleep 3; waited=$(( waited + 3 ))
        if [ "$waited" -ge "$2" ]; then echo "  timed out after ${2}s waiting for $3" >&2; return 1; fi
    done
    return 0
}

session() {                   # $1 = group prefix ("" for all), $2 = log path
    local only=$1 log=$2 fifo gradle rc=0 cmd
    fifo=$(mktemp -u /tmp/ltimport.XXXXXX); mkfifo "$fifo"
    : > "$log"

    ./gradlew runServer --console=plain < "$fifo" >> "$log" 2>&1 &
    gradle=$!
    # The parent holds the write end open for the whole session. Doing this from a subshell
    # is what broke the first version: the subshell died and the server saw only EOF, which
    # it logged as an empty `Unknown command` and then sat idle forever.
    exec 3>"$fifo"
    echo y >&3                                       # eula prompt, if it asks

    if await 'Done \(' 300 'server start' "$log" "$gradle"; then
        cmd="ltimport batch $MANIFEST go at=$AT"
        [ -n "$only" ] && cmd="$cmd only=$only"
        echo "  sending: $cmd"
        echo "$cmd" >&3
        await 'Batch .*placed|Unknown command' 7200 'import' "$log" "$gradle" || rc=1
    else
        rc=1
    fi

    # A server-generated world is survival, and its spawn is wherever the flat generator
    # decided -- which for a district placed at 0,4,0 is routinely outside the build and at
    # bedrock. Fix both from the console while the server is still up; `defaultgamemode`
    # and `setworldspawn` take no player. SPAWN=x,y,z picks the spawn; pick a spot on top
    # of the model, not its bounding-box centre, or you spawn inside a building.
    echo 'defaultgamemode creative' >&3
    if [ -n "${SPAWN:-}" ]; then
        echo "  spawn -> ${SPAWN//,/ }"
        echo "setworldspawn ${SPAWN//,/ }" >&3
    fi
    sleep 2

    echo save-all >&3
    await 'Saved the world' 1800 'save' "$log" "$gradle" || true
    echo stop >&3
    exec 3>&-
    wait "$gradle" 2>/dev/null
    rm -f "$fifo"

    grep -E 'Batch .*placed' "$log" | tail -1
    return $rc
}

for group in "${PREFIXES[@]}"; do
    label=${group:-all}
    log="logs/headless-${label}.log"
    echo "=== ${label} -> $log"
    session "$group" "$log" || echo "  ${label} FAILED -- see $log" >&2
done

echo "world: $(du -sh run/server/world 2>/dev/null | cut -f1) at $(pwd)/run/server/world"
