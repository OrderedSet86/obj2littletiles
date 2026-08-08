#!/usr/bin/env bash
# Same A/B as fps-bench.sh, but inside a real GTNH instance rather than the dev client.
#
# The dev client is a superflat with four mods; a GTNH instance is ~400 mods, its own renderer
# settings and a full resource stack. A renderer change that measures well in the dev client can
# be swamped there, so this is the run that decides whether the change is worth shipping.
#
#   ./fps-bench-prism.sh --repeat 2            # no shaders
#   ./fps-bench-prism.sh --shaders --repeat 2  # NeonTech / Complementary + Euphoria Patches
#
# The instance is a COPY (GTNH-LTBench). Nothing here touches a playable instance: swapping
# LittleTiles under an existing world risks the NBT of anything already built with it.
set -uo pipefail
cd "$(dirname "$0")"

PRISM_DIR=${PRISM_DIR:-/home/order/.var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/instances}
INSTANCE=${INSTANCE:-GTNH-LTBench}
D="$PRISM_DIR/$INSTANCE"
MC="$D/.minecraft"
JARS=${JARS:-/home/order/Games/_endfield_work/lt-jars}

REPEAT=1
SHADERS=0
SUFFIX=""
SHADOW_DIST=${SHADOW_DIST:-32}
SHADERPACK=${SHADERPACK:-"ComplementaryUnbound_r5.8.1 + EuphoriaPatches_1.9.3"}

while [ $# -gt 0 ]; do
    case $1 in
        --repeat)  REPEAT=$2; shift 2 ;;
        --shaders) SHADERS=1; SUFFIX="-sh"; shift ;;
        --away)    SUFFIX="$SUFFIX-away"; shift ;;
        *) echo "unknown flag $1" >&2; exit 1 ;;
    esac
done

[ -d "$MC/saves/bench9" ] || { echo "no bench9 world in $MC/saves" >&2; exit 1; }
mkdir -p logs

if [ "$SHADERS" = 1 ]; then
    cat > "$MC/config/shaders.properties" <<EOF
shaderPack=$SHADERPACK
enableShaders=true
maxShadowRenderDistance=$SHADOW_DIST
allowUnknownShaders=true
disableUpdateMessage=true
EOF
    sed -i 's/^resourcePacks:.*/resourcePacks:["Neon.Horizons.v1.2.zip"]/' "$MC/options.txt" 2>/dev/null
else
    printf 'shaderPack=\nenableShaders=false\n' > "$MC/config/shaders.properties"
fi

# Settings the bench depends on, applied before the display is created. FpsBench re-applies them
# at runtime, but vsync is cheaper to get right up front -- and with vsync on, an unfocused window
# gets its frame callbacks throttled and the whole run reads ~1 fps.
if [ -f "$MC/options.txt" ]; then
    sed -i -e 's/^enableVsync:.*/enableVsync:false/' \
           -e 's/^maxFps:.*/maxFps:260/' \
           -e 's/^pauseOnLostFocus:.*/pauseOnLostFocus:false/' \
           -e 's/^renderDistance:.*/renderDistance:16/' "$MC/options.txt"
fi

run_one() {                                   # $1 label, $2 jar, $3 iteration
    rm -f "$MC/mods/littletiles-"*.jar
    cp "$2" "$MC/mods/"
    sed -i "s/^label .*/label          = $1$SUFFIX#$3/" "$MC/config/ltbench.properties"

    local log="logs/prism-$1$SUFFIX-$3.log"
    echo "  $1$SUFFIX #$3  ($(basename "$2"))"
    # Prism blocks until the game exits, and FpsBench quits by itself once it has written its row.
    timeout 1800 flatpak run org.prismlauncher.PrismLauncher \
        --launch "$INSTANCE" --offline Dev > "$log" 2>&1
    grep -E 'ltbench\] (IMPLAUSIBLE|WARNING|[a-z])' "$MC/../.minecraft/logs/latest.log" 2>/dev/null | tail -3 | sed 's/^.*ltbench\]/    /'
    grep -E '^\[ltbench\]|ltbench\]' "$log" 2>/dev/null | tail -2 | sed 's/^.*ltbench\]/    /'
}

CSV="$MC/config/ltbench.csv"
rm -f "$CSV"
echo "instance=$INSTANCE  shaders=$([ "$SHADERS" = 1 ] && echo on || echo off)  world=bench9"

for i in $(seq 1 "$REPEAT"); do
    for variant in baseline patched; do
        case $variant in
            baseline) jar="$D/littletiles-1.6.41-baseline.jar" ;;
            patched)  jar="/home/order/Games/_endfield_work/littletiles-1.6.41+opaque-cull-perf.jar" ;;
        esac
        [ -f "$jar" ] || { echo "missing $jar" >&2; exit 1; }
        run_one "$variant" "$jar" "$i"
    done
done

echo
[ -f "$CSV" ] && column -s, -t < "$CSV" || { echo "no results -- see logs/prism-*.log and $MC/logs/latest.log" >&2; exit 1; }
