"""Command line entry point: obj2lt convert model.obj --height 8 -o model.ltmodel"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from . import GRID
from .colorize import fill_interior, reduce_colors, sample_colors, segment_colors
from .ltmodel import DEFAULT_BLOCK, DEFAULT_META, LtModel
from .merge import minimize_tiles, tiles_per_block
from .preview import render
from .voxelize import load_mesh, voxelize

WARN_TILES_PER_BLOCK = 400
"""Above this many tiles in a single block, framerate starts to suffer noticeably."""


def parse_color(value: str) -> tuple[int, int, int]:
    parts = value.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected R,G,B, got {value!r}")
    try:
        channels = tuple(int(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected three integers, got {value!r}") from None
    if not all(0 <= c <= 255 for c in channels):
        raise argparse.ArgumentTypeError(f"channels must be 0-255, got {value!r}")
    return channels


def parse_rotation(value: str) -> tuple[float, float, float]:
    parts = value.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected X,Y,Z degrees, got {value!r}")
    try:
        return tuple(float(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected three numbers, got {value!r}") from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="obj2lt", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    convert = sub.add_parser("convert", help="convert an .obj into a .ltmodel")
    convert.add_argument("model", type=Path, help="input .obj (or any format trimesh reads)")
    convert.add_argument("--height", type=float, required=True, help="target height in blocks")
    convert.add_argument("-o", "--output", type=Path, help="output .ltmodel (default: alongside input)")
    convert.add_argument("--name", help="model name stored in the file (default: input stem)")
    convert.add_argument("--up", choices=("y", "z"), default="y", help="up axis of the source model")
    convert.add_argument("--solid", action="store_true", help="fill the interior instead of a hollow shell")
    convert.add_argument(
        "--pitch",
        type=int,
        default=1,
        help="voxel size in 1/16 units: 1 = full resolution, 2 = 1/8 block, ... (default: 1)",
    )
    convert.add_argument(
        "--quantize",
        type=int,
        default=32,
        help="colour levels per channel; lower merges more aggressively (default: 32)",
    )
    convert.add_argument(
        "--colors",
        type=int,
        help="reduce to this many median-cut palette colours instead of using --quantize",
    )
    convert.add_argument(
        "--merge-tolerance",
        type=float,
        default=12.0,
        help="flatten connected regions whose colour varies by less than this (RGB "
        "distance) into one colour. The main tile-count lever; 0 disables (default: 12)",
    )
    convert.add_argument(
        "--dither",
        action="store_true",
        help="Floyd-Steinberg error diffusion; keeps texture detail a flat palette bands "
        "away, at the cost of several times more tiles",
    )
    convert.add_argument(
        "--rotate",
        type=parse_rotation,
        default=(0.0, 0.0, 0.0),
        help="extra X,Y,Z rotation in degrees, applied after --up (e.g. 90,0,0 to stand "
        "up a face-down export)",
    )
    convert.add_argument(
        "--color",
        type=parse_color,
        help="flat R,G,B for models with no colour variation; ignored if the model is really coloured",
    )
    convert.add_argument("--block", default=DEFAULT_BLOCK, help=f"base block to tint (default: {DEFAULT_BLOCK})")
    convert.add_argument("--meta", type=int, default=DEFAULT_META, help="base block metadata")
    convert.add_argument("--max-tiles", type=int, default=0, help="fail if the merged tile count exceeds this")
    convert.add_argument("--preview", type=Path, help="also write an orthographic preview PNG here")

    inspect = sub.add_parser("inspect", help="summarise an existing .ltmodel")
    inspect.add_argument("model", type=Path)
    inspect.add_argument("--preview", type=Path, help="write an orthographic preview PNG here")

    return parser


def cmd_convert(args: argparse.Namespace) -> int:
    mesh = load_mesh(args.model, up=args.up, rotate=args.rotate)
    voxels = voxelize(mesh, height_blocks=args.height, pitch=args.pitch, solid=args.solid)

    rgb = sample_colors(voxels, default=args.color)
    rgb = segment_colors(rgb, voxels.indices[voxels.surface], tolerance=args.merge_tolerance)
    surface_colors = reduce_colors(
        rgb,
        voxels.indices[voxels.surface],
        levels=args.quantize,
        colors=args.colors,
        use_dither=args.dither,
    )
    colors = fill_interior(surface_colors, voxels)
    boxes = minimize_tiles(voxels.indices, colors, pitch=voxels.pitch)

    model = LtModel(
        name=args.name or args.model.stem,
        boxes=boxes,
        block=args.block,
        meta=args.meta,
    )

    voxel_count = len(voxels.indices)
    size_x, size_y, size_z = model.size
    print(f"{args.model.name}: {voxel_count} voxels -> {len(boxes)} tiles ({voxel_count / len(boxes):.1f}x merge)")
    print(f"  distinct colours: {len(np.unique(boxes[:, 6]))}" + (" (dithered)" if args.dither else ""))
    print(f"  size: {size_x}x{size_y}x{size_z} in 1/16 units ({size_x / GRID:.1f}x{size_y / GRID:.1f}x{size_z / GRID:.1f} blocks)")

    per_block = tiles_per_block(boxes)
    print(f"  blocks touched: {len(per_block)}, worst block holds {per_block[0]} tiles")
    if per_block[0] > WARN_TILES_PER_BLOCK:
        print(
            f"  WARNING: {per_block[0]} tiles in one block will hurt framerate."
            f" Raise --merge-tolerance (currently {args.merge_tolerance:g}) before reaching"
            f" for --pitch {args.pitch + 1}; it costs far less detail per tile saved.",
            file=sys.stderr,
        )

    if args.max_tiles and len(boxes) > args.max_tiles:
        print(f"error: {len(boxes)} tiles exceeds --max-tiles {args.max_tiles}", file=sys.stderr)
        return 1

    output = args.output or args.model.with_suffix(".ltmodel")
    model.save(output)
    print(f"  wrote {output} ({output.stat().st_size / 1024:.1f} KiB)")

    if args.preview:
        render(boxes, args.preview)
        print(f"  wrote {args.preview}")

    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    from .ltmodel import load

    model = load(args.model)
    size_x, size_y, size_z = model.size
    print(f"{model.name}: {len(model.boxes)} tiles, base block {model.block}:{model.meta}")
    print(f"  size: {size_x}x{size_y}x{size_z} in 1/16 units")
    print(f"  distinct colours: {len(np.unique(model.boxes[:, 6]))}")

    if args.preview:
        render(model.boxes, args.preview)
        print(f"  wrote {args.preview}")

    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "convert":
        return cmd_convert(args)
    return cmd_inspect(args)


if __name__ == "__main__":
    raise SystemExit(main())
