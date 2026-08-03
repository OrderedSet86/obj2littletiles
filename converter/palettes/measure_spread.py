#!/usr/bin/env python3
"""Add a `spread` to each palette entry: how far its texture strays from its mean colour.

A palette entry claims a block is one colour. That describes a flat texture well and a
patterned one badly, and the matcher has no way to tell the difference -- so it picks
Chisel's warning/death tile for ordinary stone because the black-on-yellow skull averages
to a plausible mid grey, and Ztones' zkul for lawns because yellow glyphs on dark average
to olive. Both look nothing like what was asked for.

Spread is the RMS distance of a texture's pixels from its own mean. Flat blocks score
under ~40, loud patterned ones over ~100, and filtering on it removes the whole class
rather than the instances someone happened to notice.

Textures are read from the pack's own jars, matched on the `texture` field the dump
records, so this needs no second trip through the game.

  measure_spread.py gtnh_284.json --mods ~/.../mods -o gtnh_284.json
"""
from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image


def build_index(jars: list[Path]) -> dict[str, tuple[Path, str]]:
    """-> {"modid:path": (jar, entry)} for every block texture in every jar."""
    index: dict[str, tuple[Path, str]] = {}
    for jar in jars:
        try:
            names = zipfile.ZipFile(jar).namelist()
        except Exception:
            continue
        for name in names:
            if not name.endswith(".png") or "/textures/blocks/" not in name:
                continue
            parts = name.split("/")
            if len(parts) < 5 or parts[0] != "assets":
                continue
            key = f"{parts[1]}:{'/'.join(parts[4:])[:-4]}"
            index.setdefault(key.lower(), (jar, name))
    return index


def stats(data: bytes) -> tuple[tuple[int, int, int], float] | None:
    image = np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"), dtype=np.float64)
    keep = image[..., 3] > 8
    pixels = image[..., :3][keep]
    if not len(pixels):
        return None
    mean = pixels.mean(axis=0)
    spread = float(np.sqrt(((pixels - mean) ** 2).sum(axis=1).mean()))
    return tuple(int(round(v)) for v in mean), spread


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("palette", type=Path)
    ap.add_argument("--mods", type=Path, required=True, help="the pack's mods directory")
    ap.add_argument("--jar", type=Path, action="append", default=[],
                    help="extra jar to search, e.g. the vanilla client for minecraft: textures")
    ap.add_argument("-o", "--output", type=Path, required=True)
    a = ap.parse_args()

    jars = sorted(a.mods.glob("*.jar")) + list(a.jar)
    index = build_index(jars)
    print(f"{len(index):,} block textures across {len(jars)} jars")

    doc = json.loads(a.palette.read_text())
    cache: dict[str, tuple] = {}
    found = missing = drift = 0

    for entry in doc["entries"]:
        texture = entry.get("texture", "")
        key = (texture if ":" in texture else f"minecraft:{texture}").lower()
        if key not in cache:
            hit = index.get(key)
            cache[key] = None
            if hit:
                jar, name = hit
                try:
                    cache[key] = stats(zipfile.ZipFile(jar).read(name))
                except Exception:
                    cache[key] = None
        result = cache[key]
        if result is None:
            missing += 1
            continue
        mean, spread = result
        entry["spread"] = round(spread, 1)
        # The dump's colour is authoritative -- it includes the block's own render tint,
        # which the raw texture does not -- so only the spread is taken from the jar.
        if max(abs(m - c) for m, c in zip(mean, entry["rgb"])) > 24:
            drift += 1
        found += 1

    spreads = np.array([e["spread"] for e in doc["entries"] if "spread" in e])
    print(f"measured {found:,}, no texture found for {missing:,}, {drift:,} differ from the dump")
    print(f"spread percentiles: " + "  ".join(
        f"p{p}={np.percentile(spreads, p):.0f}" for p in (10, 25, 50, 75, 90, 99)))
    for cut in (40, 60, 80, 100):
        print(f"  spread > {cut:3d} would drop {int((spreads > cut).sum()):5,} of {len(spreads):,}")

    a.output.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"-> {a.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
