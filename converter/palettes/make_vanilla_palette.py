#!/usr/bin/env python3
"""Build a block palette by averaging the real block textures out of a client jar.

Guessed "average colour of stone" tables are always slightly wrong and the error shows
up as a wash over the whole model, so the palette is measured instead: every entry names
the texture the block shows on its *sides*, and the colour is that PNG's mean over its
non-transparent pixels.

Only full opaque cubes are listed. Blocks whose render colour depends on biome (grass,
leaves, vines) are deliberately absent -- their textures are greyscale and tinted at
runtime, so a sampled colour would be a lie.

  make_vanilla_palette.py ~/.gradle/.../1.7.10/client.jar -o vanilla_1710.json
"""
from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

TEX = "assets/minecraft/textures/blocks/{}.png"

# Numeric ids, needed only to write chunks directly (`obj2lt world`); placing through the
# mod goes by registry name. Vanilla 1.7.10 ids are fixed, and all of these are under 256,
# so no chunk needs the `Add` nibble array.
IDS = {
    "minecraft:stone": 1, "minecraft:dirt": 3, "minecraft:cobblestone": 4,
    "minecraft:planks": 5, "minecraft:sand": 12, "minecraft:gravel": 13,
    "minecraft:log": 17, "minecraft:lapis_block": 22, "minecraft:sandstone": 24,
    "minecraft:wool": 35, "minecraft:gold_block": 41, "minecraft:iron_block": 42,
    "minecraft:brick_block": 45, "minecraft:mossy_cobblestone": 48,
    "minecraft:obsidian": 49, "minecraft:diamond_block": 57, "minecraft:snow": 80,
    "minecraft:clay": 82, "minecraft:netherrack": 87, "minecraft:soul_sand": 88,
    "minecraft:glowstone": 89, "minecraft:stonebrick": 98, "minecraft:mycelium": 110,
    "minecraft:nether_brick": 112, "minecraft:end_stone": 121,
    "minecraft:emerald_block": 133, "minecraft:redstone_block": 152,
    "minecraft:quartz_block": 155, "minecraft:stained_hardened_clay": 159,
    "minecraft:log2": 162, "minecraft:hardened_clay": 172, "minecraft:coal_block": 173,
}

DYE = ["white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
       "silver", "cyan", "purple", "blue", "brown", "green", "red", "black"]

# (registry name, meta, texture stem, display label)
BLOCKS: list[tuple[str, int, str, str]] = []
BLOCKS += [("minecraft:wool", i, f"wool_colored_{c}", f"{c} wool") for i, c in enumerate(DYE)]
BLOCKS += [("minecraft:stained_hardened_clay", i, f"hardened_clay_stained_{c}", f"{c} stained clay")
           for i, c in enumerate(DYE)]
BLOCKS += [
    ("minecraft:stone", 0, "stone", "stone"),
    ("minecraft:cobblestone", 0, "cobblestone", "cobblestone"),
    ("minecraft:mossy_cobblestone", 0, "cobblestone_mossy", "mossy cobblestone"),
    ("minecraft:stonebrick", 0, "stonebrick", "stone bricks"),
    ("minecraft:stonebrick", 1, "stonebrick_mossy", "mossy stone bricks"),
    ("minecraft:stonebrick", 2, "stonebrick_cracked", "cracked stone bricks"),
    ("minecraft:stonebrick", 3, "stonebrick_carved", "chiselled stone bricks"),
    ("minecraft:sandstone", 0, "sandstone_normal", "sandstone"),
    ("minecraft:sandstone", 1, "sandstone_carved", "chiselled sandstone"),
    ("minecraft:sandstone", 2, "sandstone_smooth", "smooth sandstone"),
    ("minecraft:brick_block", 0, "brick", "bricks"),
    ("minecraft:nether_brick", 0, "nether_brick", "nether brick"),
    ("minecraft:netherrack", 0, "netherrack", "netherrack"),
    ("minecraft:soul_sand", 0, "soul_sand", "soul sand"),
    ("minecraft:end_stone", 0, "end_stone", "end stone"),
    ("minecraft:obsidian", 0, "obsidian", "obsidian"),
    ("minecraft:dirt", 0, "dirt", "dirt"),
    ("minecraft:gravel", 0, "gravel", "gravel"),
    ("minecraft:sand", 0, "sand", "sand"),
    ("minecraft:clay", 0, "clay", "clay"),
    ("minecraft:hardened_clay", 0, "hardened_clay", "hardened clay"),
    ("minecraft:snow", 0, "snow", "snow block"),
    ("minecraft:glowstone", 0, "glowstone", "glowstone"),
    ("minecraft:mycelium", 0, "mycelium_side", "mycelium"),
    ("minecraft:planks", 0, "planks_oak", "oak planks"),
    ("minecraft:planks", 1, "planks_spruce", "spruce planks"),
    ("minecraft:planks", 2, "planks_birch", "birch planks"),
    ("minecraft:planks", 3, "planks_jungle", "jungle planks"),
    ("minecraft:planks", 4, "planks_acacia", "acacia planks"),
    ("minecraft:planks", 5, "planks_big_oak", "dark oak planks"),
    ("minecraft:log", 0, "log_oak", "oak log"),
    ("minecraft:log", 1, "log_spruce", "spruce log"),
    ("minecraft:log", 2, "log_birch", "birch log"),
    ("minecraft:log", 3, "log_jungle", "jungle log"),
    ("minecraft:log2", 0, "log_acacia", "acacia log"),
    ("minecraft:log2", 1, "log_big_oak", "dark oak log"),
    ("minecraft:quartz_block", 0, "quartz_block_side", "quartz block"),
    ("minecraft:quartz_block", 1, "quartz_block_chiseled", "chiselled quartz"),
    ("minecraft:quartz_block", 2, "quartz_block_lines", "quartz pillar"),
    ("minecraft:iron_block", 0, "iron_block", "iron block"),
    ("minecraft:gold_block", 0, "gold_block", "gold block"),
    ("minecraft:diamond_block", 0, "diamond_block", "diamond block"),
    ("minecraft:emerald_block", 0, "emerald_block", "emerald block"),
    ("minecraft:lapis_block", 0, "lapis_block", "lapis block"),
    ("minecraft:redstone_block", 0, "redstone_block", "redstone block"),
    ("minecraft:coal_block", 0, "coal_block", "coal block"),
]


def mean_colour(data: bytes) -> tuple[int, int, int]:
    """Mean RGB over non-transparent pixels; animated strips average every frame."""
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    a = np.asarray(im, dtype=np.float64)
    rgb, alpha = a[..., :3], a[..., 3]
    keep = alpha > 8
    if not keep.any():
        raise ValueError("texture is fully transparent")
    m = rgb[keep].mean(axis=0)
    return tuple(int(round(v)) for v in m)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("jar", type=Path, help="Minecraft 1.7.10 client.jar")
    ap.add_argument("-o", "--output", type=Path, required=True)
    a = ap.parse_args()

    entries, missing = [], []
    with zipfile.ZipFile(a.jar) as z:
        names = set(z.namelist())
        for block, meta, stem, label in BLOCKS:
            path = TEX.format(stem)
            if path not in names:
                missing.append(stem)
                continue
            if block not in IDS:
                raise KeyError(f"no numeric id for {block}; add it to IDS")
            r, g, b = mean_colour(z.read(path))
            entries.append({"block": block, "id": IDS[block], "meta": meta, "label": label,
                            "texture": stem, "rgb": [r, g, b]})

    doc = {
        "name": "vanilla_1710",
        "description": "Full opaque vanilla 1.7.10 cubes, mean texture colour. "
                       "Biome-tinted blocks are excluded on purpose. `id` is the numeric "
                       "block id, needed only by the direct chunk writer.",
        "source": a.jar.name,
        "entries": entries,
    }
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"{len(entries)} entries -> {a.output}")
    if missing:
        print(f"missing textures (skipped): {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
