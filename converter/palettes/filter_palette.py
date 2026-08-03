#!/usr/bin/env python3
"""Cut a dumped modpack palette down to blocks that are safe to build a city out of.

A raw `/blockpalette` dump of a big pack is thousands of blocks, and the colour matcher
will cheerfully reach for an ore, a machine casing or a broken texture whenever it happens
to be the closest match. Restricting it is an **allowlist**, not a denylist: a pack has far
too many mods to enumerate the bad ones, and a mod missed by a denylist fails silently and
ends up in the build.

Matching is on the **registry name**, never the texture name. Texture names produce
convincing false positives -- `chisel:sand_snakestone` is not a falling block,
`chisel:technical/pipesLarge` is not a pipe, and `chisel:iron/terrain-iron-crate-light` is
a lighter shade rather than a light source.

  filter_palette.py gtnh_284.json -o gtnh_284_build.json
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ALLOW: list[tuple[str, str]] = [
    (r"^chisel:", "Chisel - the pack's decorative block set"),
    (r"^Ztones:", "Ztones - flat colour and pattern sets"),
    (r"^Botania:quartz", "Botania quartz only; the rest of Botania is functional"),
    (r"^etfuturum:", "Et Futurum - later-version vanilla blocks"),
    (r"^minecraft:", "vanilla"),
    (r"^Natura:", "Natura - woods and planks"),
]

DENY: list[tuple[str, str]] = [
    # Anything that obeys gravity collapses the moment the build is disturbed. Cheap to
    # exclude and expensive to get wrong, so a suspected faller goes on this list without
    # waiting for proof.
    (r"^minecraft:(sand|gravel)$", "falling block"),
    (r"^etfuturum:(concrete_powder|old_gravel)$", "falling block"),
    (r"^Natura:heatsand$", "falling block (nether sand variant, precautionary)"),
    # Ores read as speckled noise at building scale, and allowing a mod wholesale lets its
    # ores in with everything else -- vanilla and Et Futurum contributed 118 k blocks of
    # iron ore to a city before this rule existed. Word-bounded so it cannot catch a name
    # that merely contains the letters.
    (r"(^|[^a-z])ores?([^a-z]|$)", "ore"),
    (r"^etfuturum:magma$", "hurts anything standing on it"),
    (r"^minecraft:tnt$", "explosive"),
    # A mean colour describes a flat texture well and a high-contrast one badly. Chisel's
    # warning set averages to plausible greys -- warning/death is (158,158,158) -- while
    # actually being black-on-yellow hazard tiles, so the matcher picks them for ordinary
    # stone and the result is a city dotted with skull signs. 23 k blocks before this rule.
    (r"^chisel:warningSign$", "high-contrast hazard tile, mean colour is not what you see"),
]

MAX_SPREAD = 80.0
"""How far a texture may stray from its own mean colour before it is dropped.

A palette entry claims a block is one colour, and the matcher has no way to know whether
that is a fair summary. Chisel's warning/death tile averages to a plausible mid grey while
being a black-on-yellow skull (spread 111); Ztones' zkul averages to olive while being
yellow glyphs on dark (spread 120), which is how a city ended up with hazard signs in its
walls and glyph tiles for lawns. Measured across this pack: median 41, p90 86, so 80 keeps
ordinary stonework and drops the loud patterns.

Set by `measure_spread.py`; entries without one are kept, since an unmeasured texture is
not evidence of a bad one.
"""

BROKEN_TEXTURE = "missingno"
"""Chisel registers metas with no texture; they sample as the placeholder checkerboard."""

EXTRA: list[dict] = [
    # Biome-tinted blocks are excluded from a dump on purpose -- their textures are
    # greyscale and coloured at runtime, so a sampled colour would be a lie. That leaves no
    # grass in the palette at all, and lawns get matched to whatever untinted green is
    # nearest. Adding it back means supplying the colour it will actually render as.
    #
    # grass_top.png averages (147,147,147); ColorizerGrass looks up the plains entry of
    # colormap/grass.png at temperature 0.8, rainfall 0.4 -- pixel (51, 173) -- giving
    # (145,189,89). Rendered = texture * tint / 255.
    {
        "block": "minecraft:grass",
        "id": 2,
        "meta": 0,
        "label": "grass block (Jade Cliffs tint)",
        "texture": "grass_top",
        # BiomeGenJadeCliffs overrides getBiomeGrassColor to the constant 0x8ACC6A,
        # (138,204,106), so grass_top's (147,147,147) renders as (80,118,61) there.
        "rgb": [80, 118, 61],
        # ...but the source's lawns bake to olive (105,104,48), which no green block is
        # near. Matching on that instead is a deliberate substitution: lawns become grass
        # because they are lawns, not because the colours agree.
        "match_rgb": [105, 104, 48],
        "spread": 11.0,
    },
]
"""Entries a dump cannot produce, added back by hand with a justified colour."""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("palette", type=Path)
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--max-spread", type=float, default=MAX_SPREAD,
                    help=f"drop textures straying further than this from their mean colour "
                         f"(default: {MAX_SPREAD:g}); 0 disables")
    ap.add_argument("--name", help="name to store in the filtered palette")
    a = ap.parse_args()

    doc = json.loads(a.palette.read_text())
    entries = doc["entries"]

    allow = [(re.compile(p), why) for p, why in ALLOW]
    deny = [(re.compile(p), why) for p, why in DENY]

    kept: list[dict] = []
    counts: dict[str, int] = {}
    cut: dict[str, list[str]] = {}

    for entry in entries:
        name = entry["block"]
        if entry.get("texture") == BROKEN_TEXTURE:
            cut.setdefault("broken texture", []).append(name)
            continue
        rule = next((why for rx, why in allow if rx.search(name)), None)
        if rule is None:
            cut.setdefault("not in an allowed mod", []).append(name)
            continue
        blocked = next((why for rx, why in deny if rx.search(name)), None)
        if blocked:
            cut.setdefault(blocked, []).append(name)
            continue
        if a.max_spread and entry.get("spread", 0.0) > a.max_spread:
            cut.setdefault(f"texture too patterned for one colour (spread > {a.max_spread:g})",
                           []).append(name)
            continue
        kept.append(entry)
        counts[rule] = counts.get(rule, 0) + 1

    print(f"{len(entries)} entries in, {len(kept)} kept\n")
    for _, why in ALLOW:
        print(f"  {counts.get(why, 0):5d}  {why}")
    print()
    for why, names in sorted(cut.items(), key=lambda kv: -len(kv[1])):
        unique = sorted(set(names))
        shown = ", ".join(unique[:6]) + (" ..." if len(unique) > 6 else "")
        print(f"  -{len(names):5d}  {why}: {shown}")

    for entry in EXTRA:
        if any(rx.search(entry["block"]) for rx, _ in deny):
            continue
        kept.append(entry)
    if EXTRA:
        print(f"\n  +{len(EXTRA):5d}  added by hand: " + ", ".join(e["label"] for e in EXTRA))

    doc["entries"] = kept
    doc["name"] = a.name or a.output.stem
    doc["description"] = (
        doc.get("description", "") + " Filtered by filter_palette.py to an allowlist of "
        "decorative mods, with falling blocks and broken textures removed."
    )
    a.output.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"\n-> {a.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
