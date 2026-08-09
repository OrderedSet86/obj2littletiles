#!/usr/bin/env bash
# A/B two things, unattended, and print the frame times.
#
# There are two different questions, and they vary different axes:
#
#   two builds, one world    "did this renderer change help"       -- the default
#   one build, two worlds    "is this model cheaper than that one" -- --jar + --worlds
#
# The second is what mesh-vs-voxel needs. The same statue exists as 71,027 voxel tiles in one
# world and 47,078 triangles in another, so the thing being varied is the world and the build has
# to be held constant. Holding it constant is not a nicety: a jar without LittleTileMesh renders
# the mesh world as nothing at all, and "nothing at all" benchmarks extremely well.
#
# An FPS number read off F3 is nearly worthless for this: it moves with where you stand, which
# way you face, the time of day and whether the chunk you are looking at has finished building --
# all by more than the thing being measured. So the camera, angle, time, weather, render distance
# and vsync are pinned by the mod (see FpsBench), a warm-up runs before timing starts, and what
# comes out is a frame time distribution rather than an average.
#
#   ./fps-bench.sh                              # both jars, default scene, no window on screen
#   ./fps-bench.sh --repeat 3                   # interleaved, to see run-to-run spread
#   ./fps-bench.sh --away                       # camera turned away, for a floor reading
#   ./fps-bench.sh --windowed                   # visible window, if gamescope misbehaves
#
#   # one build, two worlds -- the voxel dragon against the mesh dragon
#   WARMUP=300 MEASURE=30 RENDER_DIST=16 POS=14,105,-70 ./fps-bench.sh \
#       --jar ~/Games/_endfield_work/lt-jars/meshtile-dev.jar \
#       --worlds bench,meshtile --labels voxel,mesh --shaders --repeat 3
#
# Needs run/client/saves/$WORLD to exist; build it with headless-import.sh and copy it over.
#
# By default the client runs inside a headless gamescope, so nothing appears on your desktop and
# nothing ever takes focus. That is not just politeness: a window on a real compositor gets its
# frame callbacks throttled the moment it is occluded, which reads as ~1 fps and is indis-
# tinguishable from a genuine collapse. Vsync is switched off as well, for the same reason.
# FpsBench refuses to trust a row that looks throttled.
set -uo pipefail
cd "$(dirname "$0")"

JARS_DIR=${JARS_DIR:-/home/order/Games/_endfield_work/lt-jars}
WORLD=${WORLD:-bench}
WARMUP=${WARMUP:-35}
MEASURE=${MEASURE:-30}
RENDER_DIST=${RENDER_DIST:-12}
POS=${POS:-14,100,-45}
YAW=${YAW:-0}
PITCH=${PITCH:--5}
REPEAT=1
LABEL_SUFFIX=""
HEADLESS=1
RES_W=${RES_W:-1920}
RES_H=${RES_H:-1080}
SHADERS=0
SHADOW_DIST=${SHADOW_DIST:-32}
SHADERPACK=${SHADERPACK:-"ComplementaryUnbound_r5.8.1 + EuphoriaPatches_1.9.3"}
SINGLE_JAR=${JAR:-}
WORLD_B=""
LABEL_A="voxel"
LABEL_B="mesh"

while [ $# -gt 0 ]; do
    case $1 in
        --repeat) REPEAT=$2; shift 2 ;;
        --away)   YAW=180; LABEL_SUFFIX="-away"; shift ;;
        --windowed) HEADLESS=0; shift ;;
        --shaders)  SHADERS=1; LABEL_SUFFIX="$LABEL_SUFFIX-sh"; shift ;;
        --shadow-dist) SHADOW_DIST=$2; shift 2 ;;
        --pos)    POS=$2; shift 2 ;;
        --yaw)    YAW=$2; shift 2 ;;
        --pitch)  PITCH=$2; shift 2 ;;
        --jar)    SINGLE_JAR=$2; shift 2 ;;
        --worlds) WORLD=${2%%,*}; WORLD_B=${2#*,}; shift 2 ;;
        --labels) LABEL_A=${2%%,*}; LABEL_B=${2#*,}; shift 2 ;;
        *) echo "unknown flag $1" >&2; exit 1 ;;
    esac
done

# One arm per row of the output: a label, the jar it runs, and the world it runs in. The default
# varies the jar and holds the world; --worlds varies the world and holds the jar.
if [ -n "$WORLD_B" ]; then
    [ -n "$SINGLE_JAR" ] || { echo "--worlds needs --jar: the build must be held constant" >&2; exit 1; }
    ARM_LABELS=("$LABEL_A" "$LABEL_B")
    ARM_JARS=("$SINGLE_JAR" "$SINGLE_JAR")
    ARM_WORLDS=("$WORLD" "$WORLD_B")
else
    [ -z "$SINGLE_JAR" ] || { echo "--jar only means anything with --worlds" >&2; exit 1; }
    ARM_LABELS=(baseline patched)
    ARM_JARS=("$JARS_DIR/baseline-dev.jar" "$JARS_DIR/patched-dev.jar")
    ARM_WORLDS=("$WORLD" "$WORLD")
fi

CONFIG=run/client/config/ltbench.properties
CSV=run/client/config/ltbench.csv
mkdir -p run/client/config logs

# Disarm on the way out, however we leave. FpsBench pins the camera and quits the game after its
# measurement, so a config left saying autorun=true hijacks the next manual launch of the dev
# client -- the mouse does nothing and the window closes itself, which reads as the game being
# broken rather than as a leftover benchmark.
SAMPLER_PID=""
stop_sampler() {
    [ -n "$SAMPLER_PID" ] || return 0
    pkill -P "$SAMPLER_PID" 2>/dev/null            # the sleep, first, or it is orphaned
    kill "$SAMPLER_PID" 2>/dev/null
    wait "$SAMPLER_PID" 2>/dev/null
    SAMPLER_PID=""
}
disarm() {
    stop_sampler
    [ -f "$CONFIG" ] && sed -i 's/^autorun .*/autorun        = false/' "$CONFIG"
}
trap disarm EXIT INT TERM

# What the machine was doing while the frames were being timed.
#
# A frame time says nothing on its own about whether the machine was quiet. A compile in another
# terminal, or the GPU deciding to sit at a lower boost clock because it warmed up over a long
# run, moves the result by more than the effects being measured and looks exactly like a real
# difference. Sampling it costs one nvidia-smi per second on a 16-core machine, and turns a
# silently wrong number into a labelled one.
# Columns: epoch_s, gpu_mhz, gpu_c, gpu_util, throttle_mask, throttling, cpu_busy_pct
sampler() {                                   # $1 = output csv
    local prev_idle=0 prev_total=0 u n s i iow irq sirq st idle total busy gpu mask thr
    while :; do
        read -r _ u n s i iow irq sirq st _ < /proc/stat
        idle=$(( i + iow ))
        total=$(( u + n + s + i + iow + irq + sirq + st ))
        busy=0
        if [ "$prev_total" -gt 0 ] && [ $(( total - prev_total )) -gt 0 ]; then
            busy=$(( 100 - 100 * (idle - prev_idle) / (total - prev_total) ))
        fi
        prev_idle=$idle; prev_total=$total
        gpu=$(nvidia-smi --query-gpu=clocks.sm,temperature.gpu,utilization.gpu,clocks_throttle_reasons.active \
            --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -d ' ')
        gpu=${gpu:-0,0,0,0x0}
        # Only the reasons that mean the card failed to do what was asked. Bit 0 is GpuIdle and
        # bit 1 is ApplicationsClocksSetting -- the latter is set by exactly the clock lock you
        # would apply to make runs comparable, so counting it would mark every properly pinned
        # run as contaminated.
        mask=${gpu##*,}
        case $mask in 0x*) thr=$(( (mask & 0xFC) != 0 ? 1 : 0 )) ;; *) thr=0 ;; esac
        # Whole seconds, from the shell rather than date(1). This machine's date is uutils
        # coreutils, which ignores the width modifier in %3N and hands back full nanoseconds --
        # so a "milliseconds" timestamp silently becomes a 19-digit one and every window
        # comparison stops matching. One-second resolution is ample for a 30 s window.
        printf '%s,%s,%s,%s\n' "${EPOCHSECONDS:-$(date +%s)}" "$gpu" "$thr" "$busy"
        sleep 1
    done > "$1"
}

# Reduce the samples inside the mod's own measurement window and append them to the row it just
# wrote. The window comes from the mod rather than being guessed from when the client exited,
# because warm-up is settle-gated and so its length is not known in advance.
CONTAM_COLS="gpu_mhz_min,gpu_mhz_mean,gpu_temp_max,cpu_busy_max,throttle,state"
annotate() {                                  # $1 = client log  $2 = samples csv
    local win start end extra
    win=$(grep -oE '\[ltbench\] window [0-9]+ [0-9]+' "$1" 2>/dev/null | tail -1)
    [ -n "$win" ] && [ -s "$CSV" ] || return 0
    start=$(( $(echo "$win" | awk '{print $3}') / 1000 ))   # the mod reports millis
    end=$(( $(echo "$win" | awk '{print $4}') / 1000 ))

    extra=$(awk -F, -v s="$start" -v e="$end" \
        -v drift="${CLOCK_DRIFT_PCT:-5}" -v cpucap="${CPU_BUSY_MAX:-50}" '
        $1 >= s && $1 <= e {
            n++; clk += $2
            if (minclk == 0 || $2 < minclk) minclk = $2
            if ($2 > maxclk) maxclk = $2
            if ($3 > maxt) maxt = $3
            if ($6 > 0) thr = 1
            if ($7 > maxcpu) maxcpu = $7
        }
        END {
            if (n == 0) { print "?,?,?,?,?,unsampled"; exit }
            mean = clk / n
            state = "clean"
            # A clock that moved during the window means the two halves of the measurement were
            # not run on the same machine, in the only sense that matters.
            if (maxclk > 0 && (maxclk - minclk) * 100 / maxclk > drift) state = "DIRTY-clock"
            else if (maxcpu > cpucap) state = "DIRTY-cpu"
            else if (thr) state = "DIRTY-throttled"
            printf "%d,%.0f,%d,%d,%s,%s", minclk, mean, maxt, maxcpu, thr ? "yes" : "no", state
        }' "$2")

    # The mod writes the header when it creates the file and knows nothing about these columns.
    if ! head -1 "$CSV" | grep -q "$CONTAM_COLS"; then
        sed -i "1s|\$|,$CONTAM_COLS|" "$CSV"
    fi
    sed -i "\$s|\$|,$extra|" "$CSV"
    case $extra in *DIRTY*) echo "    contaminated: $extra" ;; esac
}

for w in "${ARM_WORLDS[@]}"; do
    [ -d "run/client/saves/$w" ] || { echo "no world at run/client/saves/$w" >&2; exit 1; }
done
for j in "${ARM_JARS[@]}"; do
    [ -f "$j" ] || { echo "missing $j" >&2; exit 1; }
done

# Start from the settings the bench wants rather than whatever was last used interactively.
# FpsBench re-applies these at runtime too, but vsync in particular is cheaper to get right
# before the display is created than to turn off afterwards.
if [ -f run/client/options.txt ]; then
    sed -i -e 's/^enableVsync:.*/enableVsync:false/' \
           -e 's/^maxFps:.*/maxFps:260/' \
           -e 's/^pauseOnLostFocus:.*/pauseOnLostFocus:false/' \
           -e "s/^renderDistance:.*/renderDistance:$RENDER_DIST/" run/client/options.txt
fi

# Iris/Angelica keeps its shader state in a plain properties file, so the pack can be selected
# without touching the video-settings GUI. EuphoriaPatcher generates the patched pack directory
# from ComplementaryUnbound_r5.8.1.zip on first boot; SHADERPACK must name that result.
write_shader_config() {
    mkdir -p run/client/config
    # LabPBR resourcepack: NeonTech's emissives and reflections read from it, so leaving it off
    # would measure a different shader workload than the one being asked about.
    if [ -f run/client/options.txt ] && [ "$SHADERS" = 1 ]; then
        sed -i 's/^resourcePacks:.*/resourcePacks:["Neon.Horizons.v1.2.zip"]/' run/client/options.txt
        grep -q '^resourcePacks:' run/client/options.txt || echo 'resourcePacks:["Neon.Horizons.v1.2.zip"]' >> run/client/options.txt
    fi
    if [ "$SHADERS" = 1 ]; then
        cat > run/client/config/shaders.properties <<EOF
shaderPack=$SHADERPACK
enableShaders=true
maxShadowRenderDistance=$SHADOW_DIST
enableDebugOptions=false
allowUnknownShaders=true
disableUpdateMessage=true
EOF
    else
        printf 'shaderPack=\nenableShaders=false\n' > run/client/config/shaders.properties
    fi
}

run_one() {                     # $1 = label, $2 = jar path, $3 = world, $4 = iteration
    cat > "$CONFIG" <<EOF
autorun        = true
label          = $1$LABEL_SUFFIX#$4
world          = $3
setupCommands  = /gamemode 1;/time set 6000;/weather clear;/gamerule doDaylightCycle false
pos            = $POS
yaw            = $YAW
pitch          = $PITCH
warmupSeconds  = $WARMUP
settleSamples  = ${SETTLE:-4}
measureSeconds = $MEASURE
renderDistance = $RENDER_DIST
resolution     = ${RES_W}x${RES_H}
quitAfter      = true
EOF
    local log="logs/fps-$1$LABEL_SUFFIX-$4.log"
    local samples="logs/samples-$1$LABEL_SUFFIX-$4.csv"
    echo "  running $1 #$4 (world=$3) ..."
    sampler "$samples" &
    SAMPLER_PID=$!
    # A run is warmup + measure plus load; the timeout is the backstop for a client that hangs
    # at the main menu instead of loading the world.
    if [ "$HEADLESS" = 1 ]; then
        timeout $(( WARMUP + MEASURE + 300 )) \
            gamescope --backend headless --force-windows-fullscreen \
                -W "$RES_W" -H "$RES_H" -w "$RES_W" -h "$RES_H" -- \
            ./gradlew runClient --offline --console=plain -PltJar="$2" > "$log" 2>&1
    else
        timeout $(( WARMUP + MEASURE + 300 )) \
            ./gradlew runClient --offline --console=plain -PltJar="$2" > "$log" 2>&1
    fi
    stop_sampler
    grep -E 'ltbench\] (IMPLAUSIBLE|[a-z])' "$log" | grep -v 'ltbench\] window' | tail -3 \
        | sed 's/^.*ltbench\]/    /'
    annotate "$log" "$samples"
}

echo "mode=$([ "$HEADLESS" = 1 ] && echo headless-gamescope || echo windowed)  ${RES_W}x${RES_H}"
write_shader_config
echo "shaders=$([ "$SHADERS" = 1 ] && echo "on ($SHADERPACK, shadowDist=$SHADOW_DIST)" || echo off)"
if [ -n "$WORLD_B" ]; then
    echo "arms=${ARM_LABELS[0]}:${ARM_WORLDS[0]} vs ${ARM_LABELS[1]}:${ARM_WORLDS[1]}  jar=$(basename "$SINGLE_JAR")"
else
    echo "arms=${ARM_LABELS[0]} vs ${ARM_LABELS[1]}  world=$WORLD"
fi
echo "pos=$POS yaw=$YAW pitch=$PITCH  warmup=${WARMUP}s measure=${MEASURE}s rd=$RENDER_DIST"
rm -f "$CSV"

# Interleaved, and with the order flipped every iteration.
#
# Pair-level interleaving alone is not enough: running baseline first every time means any
# monotonic drift -- the GPU warming up, page cache, memory fragmentation -- always lands on
# whichever variant goes second, and reads as a difference between the builds. Alternating
# cancels that to first order. This was worth 3% on a scene where the real effect is about that
# size, i.e. it was the entire result.
for i in $(seq 1 "$REPEAT"); do
    if [ $(( i % 2 )) -eq 1 ]; then order="0 1"; else order="1 0"; fi
    for a in $order; do
        run_one "${ARM_LABELS[$a]}" "${ARM_JARS[$a]}" "${ARM_WORLDS[$a]}" "$i"
    done
done

echo
if [ -f "$CSV" ]; then
    column -s, -t < "$CSV"
else
    echo "no results -- check logs/fps-*.log" >&2
    exit 1
fi
