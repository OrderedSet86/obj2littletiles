#!/usr/bin/env bash
# A/B two LittleTiles builds on one world, unattended, and print the frame times.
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
        *) echo "unknown flag $1" >&2; exit 1 ;;
    esac
done

CONFIG=run/client/config/ltbench.properties
CSV=run/client/config/ltbench.csv
mkdir -p run/client/config logs

# Disarm on the way out, however we leave. FpsBench pins the camera and quits the game after its
# measurement, so a config left saying autorun=true hijacks the next manual launch of the dev
# client -- the mouse does nothing and the window closes itself, which reads as the game being
# broken rather than as a leftover benchmark.
disarm() { [ -f "$CONFIG" ] && sed -i 's/^autorun .*/autorun        = false/' "$CONFIG"; }
trap disarm EXIT INT TERM

[ -d "run/client/saves/$WORLD" ] || { echo "no world at run/client/saves/$WORLD" >&2; exit 1; }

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

run_one() {                                   # $1 = jar label, $2 = jar path, $3 = iteration
    cat > "$CONFIG" <<EOF
autorun        = true
label          = $1$LABEL_SUFFIX#$3
world          = $WORLD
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
    local log="logs/fps-$1$LABEL_SUFFIX-$3.log"
    echo "  running $1 #$3 ..."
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
    grep -E 'ltbench\] (IMPLAUSIBLE|[a-z])' "$log" | tail -3 | sed 's/^.*ltbench\]/    /'
}

echo "mode=$([ "$HEADLESS" = 1 ] && echo headless-gamescope || echo windowed)  ${RES_W}x${RES_H}"
write_shader_config
echo "shaders=$([ "$SHADERS" = 1 ] && echo "on ($SHADERPACK, shadowDist=$SHADOW_DIST)" || echo off)"
echo "world=$WORLD  pos=$POS yaw=$YAW pitch=$PITCH  warmup=${WARMUP}s measure=${MEASURE}s rd=$RENDER_DIST"
rm -f "$CSV"

# Interleaved, and with the order flipped every iteration.
#
# Pair-level interleaving alone is not enough: running baseline first every time means any
# monotonic drift -- the GPU warming up, page cache, memory fragmentation -- always lands on
# whichever variant goes second, and reads as a difference between the builds. Alternating
# cancels that to first order. This was worth 3% on a scene where the real effect is about that
# size, i.e. it was the entire result.
for i in $(seq 1 "$REPEAT"); do
    if [ $(( i % 2 )) -eq 1 ]; then order="baseline patched"; else order="patched baseline"; fi
    for variant in $order; do
        jar="$JARS_DIR/$variant-dev.jar"
        [ -f "$jar" ] || { echo "missing $jar" >&2; exit 1; }
        run_one "$variant" "$jar" "$i"
    done
done

echo
if [ -f "$CSV" ]; then
    column -s, -t < "$CSV"
else
    echo "no results -- check logs/fps-*.log" >&2
    exit 1
fi
