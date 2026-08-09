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
# MODE=mesh switches from `/ltimport batch` to `/meshimport place`, for .ltmesh models drawn as
# triangles rather than voxelised into tiles. The manifest format is the same, so the same nine-
# model grid works either way and the two can be compared:
#
#   LTJAR=~/…/littletiles-…-dev.jar MODE=mesh SPAWN=14,110,-70 \
#       ./headless-import.sh benchmesh9.csv 0,0,0
#
# `/meshimport place` has no batch form, so mesh mode sends one command per manifest row and waits
# for each. Rotation columns are ignored -- the command takes a position only.
#
# Place a mesh at a y that is a multiple of 16. The slicer splits triangles at chunk-section
# planes in the model's own coordinates; placement then adds this origin, and if that origin is
# not section-aligned the splits land mid-section. Geometry filed under a section it does not sit
# in is frustum-culled while still on screen, which looks like holes in the model from some angles
# and like nothing at all from others.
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

MODE=${MODE:-voxel}
case $MODE in voxel|mesh) ;; *) echo "MODE must be voxel or mesh, got '$MODE'" >&2; exit 1 ;; esac
IFS=, read -r ATX ATY ATZ <<< "$AT"

# LTJAR is not optional on this branch, in either mode. CommandMeshImport references
# LittleTileMesh, which does not exist in the published LittleTiles, so without a locally built
# jar the mod fails to compile and the server never starts -- which the await loop reports as
# "server died before server start", giving no hint that the cause is a missing property.
LTJAR=${LTJAR:?set LTJAR=/path/to/littletiles-...-dev.jar (see docs/MESH_RENDER.md)}
[ -f "$LTJAR" ] || { echo "no jar at $LTJAR" >&2; exit 1; }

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
await() {                     # $1 pattern  $2 seconds  $3 label  $4 log  $5 pid  [$6 extra fail re]
    local waited=0 fail='BindException|SERVER_STOPPED|FAILURE:|GC overhead|OutOfMemory'
    [ -n "${6:-}" ] && fail="$fail|$6"
    while ! grep -qE "$1" "$4" 2>/dev/null; do
        if grep -qE "$fail" "$4" 2>/dev/null; then
            echo "  server died before $3: $(grep -oE "$fail" "$4" | head -1)" >&2
            return 1
        fi
        kill -0 "$5" 2>/dev/null || { echo "  server exited before $3" >&2; return 1; }
        sleep 3; waited=$(( waited + 3 ))
        if [ "$waited" -ge "$2" ]; then echo "  timed out after ${2}s waiting for $3" >&2; return 1; fi
    done
    return 0
}

# One `/meshimport place` per manifest row, because the command has no batch form.
#
# All of them are sent up front and only the last is waited on. Console commands run on the server
# thread in the order they arrive, so the last one's success line cannot appear before the rest are
# done -- and each line ends in its own coordinates, which is what makes it identifiable in a log
# that only ever grows.
#
# `Unknown command` is deliberately NOT a failure here. `session` sends a bare `y` up front in case
# the server asks about the EULA, and when it does not ask, that `y` is read as a command and logs
# exactly that -- so treating it as failure aborts every run before it starts.
place_mesh() {                # $1 = group prefix  $2 = log  $3 = server pid  (writes on fd 3)
    local only=$1 log=$2 gradle=$3 rc=0 want=0 got=0
    local model x y z px py pz last=""
    while IFS=, read -r model x y z _; do
        model=${model//[[:space:]]/}
        case $model in ''|'#'*) continue ;; esac
        if [ -n "$only" ]; then case $model in "$only"*) ;; *) continue ;; esac; fi
        px=$(( ATX + ${x//[[:space:]]/} ))
        py=$(( ATY + ${y//[[:space:]]/} ))
        pz=$(( ATZ + ${z//[[:space:]]/} ))
        echo "  sending: meshimport place $model at=$px,$py,$pz"
        echo "meshimport place $model at=$px,$py,$pz" >&3
        last="$model: .*triangles at $px $py $pz\$"
        want=$(( want + 1 ))
    done < "$CONFIG/$MANIFEST"

    if [ "$want" -eq 0 ]; then
        echo "  no rows matched in $MANIFEST" >&2
        return 1
    fi
    await "$last" 7200 "place ($want models)" "$log" "$gradle" \
        'placed nothing|no such mesh|could not read' || rc=1

    # Count what actually landed rather than trusting the last line: a middle row can fail on its
    # own without stopping the ones behind it in the queue.
    got=$(grep -cE 'triangles at' "$log" 2>/dev/null); got=${got:-0}
    echo "  placed $got of $want model(s)"
    [ "$got" -eq "$want" ] || rc=1
    return $rc
}

session() {                   # $1 = group prefix ("" for all), $2 = log path
    local only=$1 log=$2 fifo gradle rc=0 cmd
    fifo=$(mktemp -u /tmp/ltimport.XXXXXX); mkfifo "$fifo"
    : > "$log"

    ./gradlew runServer --console=plain -PltJar="$LTJAR" < "$fifo" >> "$log" 2>&1 &
    gradle=$!
    # The parent holds the write end open for the whole session. Doing this from a subshell
    # is what broke the first version: the subshell died and the server saw only EOF, which
    # it logged as an empty `Unknown command` and then sat idle forever.
    exec 3>"$fifo"
    echo y >&3                                       # eula prompt, if it asks

    if await 'Done \(' 300 'server start' "$log" "$gradle"; then
        if [ "$MODE" = mesh ]; then
            place_mesh "$only" "$log" "$gradle" || rc=1
        else
            cmd="ltimport batch $MANIFEST go at=$AT"
            [ -n "$only" ] && cmd="$cmd only=$only"
            echo "  sending: $cmd"
            echo "$cmd" >&3
            await 'Batch .*placed|Unknown command' 7200 'import' "$log" "$gradle" || rc=1
        fi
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

    if [ "$MODE" = mesh ]; then
        grep -E 'triangles at' "$log" | tail -1
    else
        grep -E 'Batch .*placed' "$log" | tail -1
    fi
    return $rc
}

FAILED=0
for group in "${PREFIXES[@]}"; do
    label=${group:-all}
    # Named after the manifest as well as the group: a caller building several worlds in a row
    # otherwise overwrites the evidence of each failure with the next run's log.
    log="logs/headless-${MANIFEST%.csv}-${label}.log"
    echo "=== ${label} -> $log"
    session "$group" "$log" || { echo "  ${label} FAILED -- see $log" >&2; FAILED=1; }
done

echo "world: $(du -sh run/server/world 2>/dev/null | cut -f1) at $(pwd)/run/server/world"
# Exit status has to mean something: the previous version reported success even when a session
# failed, so a caller copied a half-placed world into place and benchmarked it.
exit $FAILED
