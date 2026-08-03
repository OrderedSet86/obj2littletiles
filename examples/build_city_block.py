#!/usr/bin/env python3
"""Build a city-block scene from Endfield HLOD0 cluster exports.

A worked example of the scene pipeline: many pieces at one world scale, plus a
manifest that /ltimport batch can place.

Why HLOD0 clusters, and why one per cell:

Each exported cluster is centred on its own origin — the true world transform lives in
streaming data that has not been decoded. What the filename does give is a grid cell,
`S_HLOD0_<gx>_<gy>_Cluster_<hash>`. HLOD0's grid is 50x49 against HLOD1's 25x24, so its
cells are half HLOD1's 125 m, i.e. 62.5 m.

Placing one cluster per cell at that cell's position therefore reproduces the real layout
at cell granularity, with no overlap. Taking *several* clusters from the same cell would
pile them on top of each other, since their intra-cell offset is exactly what is missing.
Largest cluster per cell is the representative, being the one most likely to be the
block's actual architecture rather than a detail pass.

Two things worth knowing about the result:

The district is authored **off-grid**. Fitting a principal axis to the ground footprint of
the ten largest clusters here gives a median of 48.8 degrees away from the world axes, so
the buildings come out diagonal and their walls staircase. Passing the measured angle to
the converter's --rotate axis-aligns a cluster, which both looks right and merges better —
one test cluster went from 40402 to 32665 tiles, 19% fewer.

These clusters cannot currently be located on the game map. map02_placements.csv has
446646 rows but only 802 distinct positions, up to 29843 instances sharing one: it stores
BVH region bounds, not placements. Every cluster in this patch resolves to the same node.

  build_city_block.py --cells 22,28 24,30 -o out/ --scale 1.0
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

HLOD0_CELL_METRES = 62.5

CLUSTER_RE = re.compile(r"S_HLOD0_(\d+)_(\d+)_Cluster_(.+)\.obj$")


def bounds(path: Path) -> tuple[np.ndarray, np.ndarray]:
    low = np.full(3, np.inf)
    high = np.full(3, -np.inf)
    with path.open() as handle:
        for line in handle:
            if line.startswith("v "):
                vertex = np.array([float(v) for v in line.split()[1:4]])
                low = np.minimum(low, vertex)
                high = np.maximum(high, vertex)
    return low, high


def pick_clusters(obj_dir: Path, x_range: range, y_range: range) -> dict[tuple[int, int], Path]:
    """Largest cluster in each requested cell, by file size."""
    chosen: dict[tuple[int, int], Path] = {}
    for path in sorted(obj_dir.glob("S_HLOD0_*.obj")):
        match = CLUSTER_RE.search(path.name)
        if not match:
            continue
        gx, gy = int(match.group(1)), int(match.group(2))
        if gx not in x_range or gy not in y_range:
            continue
        cell = (gx, gy)
        if cell not in chosen or path.stat().st_size > chosen[cell].stat().st_size:
            chosen[cell] = path
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # No default: this used to point at one machine's extraction directory, which is useless
    # to anyone else and looks like a supported path rather than a local accident.
    parser.add_argument("--obj-dir", type=Path, required=True,
                        help="directory of S_HLOD0_<gx>_<gy>_Cluster_<hash>.obj exports")
    parser.add_argument("--cells", nargs=2, metavar=("MINX,MINY", "MAXX,MAXY"), default=["22,28", "24,30"])
    parser.add_argument("-o", "--output", type=Path, required=True, help="directory for .ltmodel + manifest.csv")
    parser.add_argument("--scale", type=float, default=1.0, help="blocks per metre (default: 1)")
    parser.add_argument("--pitch", type=int, default=8, help="voxel size in 1/16 units (default: 8 = half block)")
    parser.add_argument("--color", default="190,185,180")
    parser.add_argument(
        "--base-y",
        type=int,
        default=0,
        help="manifest Y for every piece. 0 by default so batch's at= controls height "
        "outright — the tallest cluster here is 196 blocks, so a nonzero base easily "
        "pushes it past the 256 ceiling (default: 0)",
    )
    parser.add_argument(
        "--flip-x",
        action="store_true",
        default=True,
        help="negate grid X to match the exporter's negated vertex X (default: on)",
    )
    args = parser.parse_args()

    (min_x, min_y), (max_x, max_y) = (tuple(int(v) for v in c.split(",")) for c in args.cells)
    clusters = pick_clusters(args.obj_dir, range(min_x, max_x + 1), range(min_y, max_y + 1))
    if not clusters:
        print(f"error: no clusters in cells {args.cells}", file=sys.stderr)
        return 1

    args.output.mkdir(parents=True, exist_ok=True)
    cell_blocks = HLOD0_CELL_METRES * args.scale

    rows = []
    for (gx, gy), source in sorted(clusters.items()):
        name = f"blk_{gx}_{gy}"
        low, high = bounds(source)
        size = (high - low) * args.scale

        print(f"\n=== {name}  {source.name}  {size[0]:.0f}x{size[1]:.0f}x{size[2]:.0f} blocks")
        result = subprocess.run(
            [
                sys.executable, "-m", "obj2lt.cli", "convert", str(source),
                "--scale", str(args.scale),
                "--pitch", str(args.pitch),
                "--color", args.color,
                "--name", name,
                "-o", str(args.output / f"{name}.ltmodel"),
            ],
            capture_output=True,
            text=True,
        )
        print(result.stdout.strip() or result.stderr.strip())
        if result.returncode:
            print(f"  SKIPPED — conversion failed", file=sys.stderr)
            continue

        # Centre each cluster in its cell: placement anchors on the minimum corner, but
        # the cluster is centred on its own origin, so half its size has to come off.
        grid_x = (-gx if args.flip_x else gx) * cell_blocks
        grid_z = gy * cell_blocks
        rows.append((name, round(grid_x - size[0] / 2), round(grid_z - size[2] / 2), int(round(size[1]))))

    if not rows:
        return 1

    # Shift so the whole patch starts near the origin; batch's at= then positions it.
    origin_x = min(r[1] for r in rows)
    origin_z = min(r[2] for r in rows)

    manifest = args.output / "manifest.csv"
    with manifest.open("w") as handle:
        handle.write(f"# Endfield HLOD0 cells {args.cells[0]}..{args.cells[1]} at {args.scale} blocks/metre\n")
        handle.write("# model,x,y,z — coordinates relative to the patch corner; place with at=\n")
        for name, x, z, _height in rows:
            handle.write(f"{name},{x - origin_x},{args.base_y},{z - origin_z}\n")

    span_x = max(r[1] for r in rows) - origin_x
    span_z = max(r[2] for r in rows) - origin_z
    print(f"\n{len(rows)} cluster(s), scene spans {span_x} x {span_z} blocks")
    print(f"wrote {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
