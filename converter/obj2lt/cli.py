"""Command line entry point: obj2lt convert model.obj --height 8 -o model.ltmodel"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from . import GRID
from .colorize import fill_interior, reduce_colors, sample_colors, segment_colors
from .ltmodel import DEFAULT_BLOCK, DEFAULT_META, LtModel
from .merge import minimize_tiles, tiles_per_block, tiles_per_chunk
from .preview import render
from .voxelize import load_mesh, voxelize

WARN_TILES_PER_BLOCK = 400
"""Above this many tiles in a single block, framerate starts to suffer noticeably."""

BYTES_PER_TILE = 15.2
"""Measured compressed cost of one tile in saved chunk NBT (14089 tiles -> 209 KiB)."""

VANILLA_CHUNK_LIMIT = 255 * 4096
"""RegionFile stores a chunk's sector count in one byte, so a chunk over this many
compressed bytes is silently dropped on save. GTNH lifts this via Hodgepodge's
SPIGOT_EXTENDED_CHUNKS mixin, on by default; stock 1.7.10 does not."""

WARN_TILES_PER_CHUNK = int(VANILLA_CHUNK_LIMIT / BYTES_PER_TILE * 0.7)
"""Leave headroom for terrain data and for compression varying by model."""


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
    size = convert.add_mutually_exclusive_group(required=True)
    size.add_argument("--height", type=float, help="target height in blocks")
    size.add_argument(
        "--scale",
        type=float,
        help="blocks per source unit. Use this instead of --height when converting many "
        "pieces of one scene, so they all come out at a consistent world scale",
    )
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

    batch = sub.add_parser(
        "convert-all",
        help="convert every .obj in a directory at one scale, and emit a manifest skeleton",
    )
    batch.add_argument("directory", type=Path)
    batch.add_argument("--scale", type=float, required=True, help="blocks per source unit")
    batch.add_argument("-o", "--output", type=Path, required=True, help="directory to write .ltmodel files into")
    batch.add_argument("--manifest", type=Path, help="write a manifest skeleton here (default: <output>/manifest.csv)")
    batch.add_argument("--up", choices=("y", "z"), default="y")
    batch.add_argument("--solid", action="store_true")
    batch.add_argument("--pitch", type=int, default=1)
    batch.add_argument("--quantize", type=int, default=32)
    batch.add_argument("--colors", type=int)
    batch.add_argument("--merge-tolerance", type=float, default=12.0)
    batch.add_argument("--block", default=DEFAULT_BLOCK)
    batch.add_argument("--meta", type=int, default=DEFAULT_META)

    return parser


def cmd_convert(args: argparse.Namespace) -> int:
    mesh = load_mesh(args.model, up=args.up, rotate=args.rotate)

    source_min = mesh.bounds[0]
    height = args.height if args.height is not None else mesh.extents[1] * args.scale
    voxels = voxelize(mesh, height_blocks=height, pitch=args.pitch, solid=args.solid)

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

    if args.scale is not None:
        # The manifest needs where this piece belongs in the world. Placement anchors on
        # the model's minimum corner, so that is the corner to report.
        corner = source_min * args.scale
        print(
            f"  scale {args.scale:g} blocks/unit; source min corner "
            f"({source_min[0]:.3f}, {source_min[1]:.3f}, {source_min[2]:.3f}) "
            f"-> block ({corner[0]:.2f}, {corner[1]:.2f}, {corner[2]:.2f})"
        )

    per_chunk = tiles_per_chunk(boxes)
    worst_bytes = per_chunk[0] * BYTES_PER_TILE
    print(
        f"  chunks touched: {len(per_chunk)}, worst chunk holds {per_chunk[0]} tiles "
        f"(~{worst_bytes / 1024:.0f} KiB of the {VANILLA_CHUNK_LIMIT / 1024:.0f} KiB vanilla chunk limit)"
    )
    if per_chunk[0] > WARN_TILES_PER_CHUNK:
        print(
            f"  WARNING: ~{worst_bytes / 1024:.0f} KiB in one chunk. Vanilla 1.7.10 silently"
            f" drops chunks over {VANILLA_CHUNK_LIMIT / 1024:.0f} KiB on save, so the model comes"
            f" back truncated after a reload. GTNH is fine (Hodgepodge lifts the limit); on a"
            f" stock pack, reduce --height or raise --merge-tolerance.",
            file=sys.stderr,
        )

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


def cmd_convert_all(args: argparse.Namespace) -> int:
    """Convert a whole scene's worth of pieces at one uniform scale.

    Emits a manifest skeleton alongside the .ltmodel files. The coordinates in it are each
    piece's own minimum corner scaled into blocks, which is where the piece belongs if the
    source meshes are already in world space. If instead each mesh sits at its own origin
    and a separate table gives the instance transforms, add those positions to these
    offsets to get the final placement.
    """
    sources = sorted(p for p in args.directory.iterdir() if p.suffix.lower() == ".obj")
    if not sources:
        print(f"error: no .obj files in {args.directory}", file=sys.stderr)
        return 1

    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.manifest or args.output / "manifest.csv"

    rows = []
    total_tiles = 0
    failures = 0

    for source in sources:
        name = source.stem
        try:
            mesh = load_mesh(source, up=args.up)
            corner = mesh.bounds[0] * args.scale
            height = mesh.extents[1] * args.scale

            voxels = voxelize(mesh, height_blocks=height, pitch=args.pitch, solid=args.solid)
            rgb = segment_colors(
                sample_colors(voxels),
                voxels.indices[voxels.surface],
                tolerance=args.merge_tolerance,
            )
            surface = reduce_colors(
                rgb, voxels.indices[voxels.surface], levels=args.quantize, colors=args.colors
            )
            boxes = minimize_tiles(voxels.indices, fill_interior(surface, voxels), pitch=voxels.pitch)

            LtModel(name=name, boxes=boxes, block=args.block, meta=args.meta).save(args.output / f"{name}.ltmodel")

            total_tiles += len(boxes)
            rows.append((name, *(int(round(v)) for v in corner), len(boxes)))
            print(f"{name}: {len(boxes)} tiles, {height:.1f} blocks tall")
        except Exception as e:  # noqa: BLE001 - one bad mesh should not abort the scene
            failures += 1
            print(f"{name}: FAILED — {type(e).__name__}: {e}", file=sys.stderr)

    with manifest_path.open("w") as handle:
        handle.write("# model,x,y,z[,rx,ry,rz] — coordinates are each piece's min corner\n")
        for name, x, y, z, tiles in rows:
            handle.write(f"{name},{x},{y},{z}\n")

    print(f"\n{len(rows)} model(s), {total_tiles} tiles total, {failures} failed")
    print(f"wrote {manifest_path}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "convert":
        return cmd_convert(args)
    if args.command == "convert-all":
        return cmd_convert_all(args)
    return cmd_inspect(args)


if __name__ == "__main__":
    raise SystemExit(main())
