"""Command line entry point: obj2lt convert model.obj --height 8 -o model.ltmodel"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from . import GRID, orientations
from .blocks import assign as assign_blocks
from .blocks import split as split_blocks
from .colorize import fill_interior, pack_rgb, reduce_colors, sample_colors, segment_colors
from . import ltmesh, meshbake
from .ltmodel import DEFAULT_BLOCK, DEFAULT_META, SHAPE_STRIDE, LtModel
from .meshslice import slice_mesh, spill_stats
from .merge import minimize_tiles, tiles_per_block, tiles_per_chunk
from .normals import accumulate as accumulate_normals
from .palette import DEFAULT_PALETTE
from .palette import load as load_palette
from .preview import render
from .slopes import fit as fit_slopes
from .voxelize import load_mesh, load_parts, orient, voxelize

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

MESH_BYTES_PER_TRIANGLE = 8.8
"""Measured gzipped cost of one triangle in a mesh tile entity's NBT (9993 tris -> 88.3 KiB)."""

VANILLA_PACKET_NBT_LIMIT = 32767
"""PacketBuffer.writeNBTTagCompoundToBuffer writes the gzipped length as a short, so a tile
entity's description packet is silently truncated above this and the client renders nothing.
Hodgepodge's MixinPacketBuffer lifts it to an int, and it is on by default."""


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


def parse_triple(value: str) -> tuple[int, int, int]:
    parts = value.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected X,Y,Z, got {value!r}")
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected three integers, got {value!r}") from None


def parse_rotation(value: str) -> tuple[float, float, float]:
    parts = value.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected X,Y,Z degrees, got {value!r}")
    try:
        return tuple(float(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected three numbers, got {value!r}") from None


def parse_origin(value: str) -> tuple[float, float, float]:
    parts = value.split(",")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"expected X,Y,Z in source units, got {value!r}")
    try:
        return tuple(float(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected three numbers, got {value!r}") from None


def parse_clip(value: str) -> tuple[float, float, float, float, float, float]:
    parts = value.split(",")
    if len(parts) != 6:
        raise argparse.ArgumentTypeError(f"expected X0,Y0,Z0,X1,Y1,Z1 in blocks, got {value!r}")
    try:
        return tuple(float(p) for p in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected six numbers, got {value!r}") from None


def add_slope_flags(parser: argparse.ArgumentParser) -> None:
    """Slope fitting, shared by `convert` and `convert-all`.

    Off by default. It is a real change of geometry on a build that may be a quarter of a
    million tiles, and it trades plain blocks for tile entities wherever it fires, so it
    should be something you asked for.
    """
    parser.add_argument(
        "--slopes",
        action="store_true",
        help="fit planar ramps to sloped surfaces and emit them as sloped tiles, instead of "
        "staircasing them out of boxes",
    )
    parser.add_argument(
        "--slope-tolerance",
        type=float,
        default=0.75,
        help="largest p95 deviation, in voxels, between a fitted ramp and the surface it "
        "replaces; above it the region falls back to boxes (default: 0.75)",
    )
    parser.add_argument(
        "--slope-min-run",
        type=int,
        default=3,
        help="shortest ramp worth fitting, in voxels of run (default: 3)",
    )
    parser.add_argument(
        "--slope-min-voxels",
        type=int,
        default=24,
        help="smallest surface region worth fitting (default: 24)",
    )
    parser.add_argument(
        "--slope-coherence",
        type=float,
        default=0.6,
        help="reject voxels where more than one surface crosses, 0-1 (default: 0.6). Lower "
        "admits noisier geometry; raise it if ornament is being swallowed by a ramp",
    )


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
    convert.add_argument(
        "--scene-origin",
        type=parse_origin,
        help="X,Y,Z in source units to anchor the voxel lattice at, instead of this model's own "
        "corner. Requires --scale. Use it for a district cut into pieces: without it each piece "
        "gets its own lattice and its own scale, so neighbours sit a fraction of a block out of "
        "step and a wall crossing the join gets a notch. The run prints the block offset to "
        "place the piece at",
    )
    convert.add_argument(
        "--scene-clip",
        type=parse_clip,
        help="X0,Y0,Z0,X1,Y1,Z1 in blocks from --scene-origin: the half-open box this piece "
        "owns. Cut the pieces overlapping and clip here, or triangles lying across a cut get "
        "voxelized by both neighbours and LittleTiles drops the overlapping tiles",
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
    convert.add_argument(
        "--blocks",
        action="store_true",
        help="emit ordinary blocks wherever a voxel fills its whole block cell, and tiles "
        "only for the rest; at --pitch 16 that is the whole model",
    )
    convert.add_argument(
        "--palette",
        default=DEFAULT_PALETTE,
        help=f"block palette: a name under palettes/ or a path (default: {DEFAULT_PALETTE})",
    )
    convert.add_argument(
        "--block-fill",
        type=float,
        default=1.0,
        help="how full a block cell must be before it becomes a block instead of tiles "
        "(default: 1.0, completely full)",
    )
    add_slope_flags(convert)
    convert.add_argument("--max-tiles", type=int, default=0, help="fail if the merged tile count exceeds this")
    convert.add_argument("--preview", type=Path, help="also write an orthographic preview PNG here")

    mesh = sub.add_parser("mesh", help="cut an .obj into a .ltmesh, drawn rather than voxelised")
    mesh.add_argument("model")
    mesh_scale = mesh.add_mutually_exclusive_group(required=True)
    mesh_scale.add_argument("--height", type=float, help="target height in blocks")
    mesh_scale.add_argument(
        "--scale",
        type=float,
        help="blocks per source unit, instead of --height. Use this to match a world's scale "
        "rather than a size of the model's own: 1.0 on a model exported in metres is life-size",
    )
    mesh.add_argument("-o", "--output")
    mesh.add_argument("--name")
    mesh.add_argument("--up", choices=("y", "z"), default="y")
    mesh.add_argument("--rotate", type=parse_rotation, default=(0.0, 0.0, 0.0))
    mesh.add_argument(
        "--alpha-cutout",
        type=int,
        default=meshbake.DEFAULT_ALPHA,
        metavar="N",
        help="drop triangles whose texture alpha is below N (default: "
        f"{meshbake.DEFAULT_ALPHA}, 0 disables). The mod draws every triangle opaque, so "
        "without this an alpha-cutout material comes out as a solid slab",
    )
    mesh.add_argument(
        "--alpha-rule",
        choices=meshbake.RULES,
        default="corners",
        help="how much of a triangle must be transparent before it is dropped (default: corners)",
    )
    mesh.add_argument(
        "--subdivide",
        type=float,
        default=0.0,
        metavar="BLOCKS",
        help="bisect edges longer than this many post-scale blocks before sampling the texture, "
        "for detail painted finer than the mesh is dense (default: 0, off)",
    )
    mesh.add_argument(
        "--double-sided",
        action="store_true",
        help="emit every triangle twice, reversed, for parts with inconsistent winding",
    )
    mesh.add_argument("--max-block-tris", type=int, default=0, help="fail if any one block owns more triangles")

    inspect = sub.add_parser("inspect", help="summarise an existing .ltmodel")
    inspect.add_argument("model", type=Path)
    inspect.add_argument("--preview", type=Path, help="write an orthographic preview PNG here")

    world = sub.add_parser(
        "world",
        help="write models' block layers straight into a Minecraft save, no game needed",
    )
    world.add_argument("models", type=Path, nargs="*", help=".ltmodel files to place")
    world.add_argument("-o", "--output", type=Path, required=True, help="save directory to create")
    world.add_argument(
        "--manifest",
        type=Path,
        help="CSV of 'model,x,y,z' rows instead of positional models, so a scene cut into "
        "tiles goes in at its real offsets (same format as /ltimport batch)",
    )
    world.add_argument(
        "--at",
        type=int,
        nargs=3,
        metavar=("X", "Y", "Z"),
        default=(0, 4, 0),
        help="block the model's minimum corner lands on (default: 0 4 0)",
    )
    world.add_argument(
        "--base",
        choices=("void", "flat"),
        default="void",
        help="what fills the world around the model (default: void)",
    )
    world.add_argument(
        "--spawn",
        type=int,
        nargs=3,
        metavar=("X", "Y", "Z"),
        help="spawn point (default: on top of the model, near its middle)",
    )
    world.add_argument(
        "--fml-from",
        type=Path,
        help="copy the FML block-id registry out of this existing world, so a modded pack's "
        "numeric ids mean the same thing here as they do there",
    )
    world.add_argument(
        "--biome",
        type=int,
        default=1,
        help="biome id for every written chunk (default: 1, plains). Tints grass, foliage "
        "and water, so it has to agree with whatever tint the palette assumed",
    )
    world.add_argument("--name", default="obj2lt", help="level name")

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
    batch.add_argument("--blocks", action="store_true")
    batch.add_argument("--palette", default=DEFAULT_PALETTE)
    batch.add_argument("--block-fill", type=float, default=1.0)
    batch.add_argument(
        "--clips",
        type=Path,
        help="CSV of 'name,x0,y0,z0,x1,y1,z1' in blocks from the scene origin: the half-open "
        "box each piece owns. Cut the pieces with an overlapping margin and give this, and a "
        "triangle lying across a join is voxelized by both neighbours but kept by exactly "
        "one. Without it the overlap is double-claimed, and LittleTiles drops overlapping "
        "tiles, which is what puts gaps along the seams",
    )
    batch.add_argument(
        "--skip-existing",
        action="store_true",
        help="skip any piece whose .ltmodel is already in --output, and append to the "
        "manifest instead of rewriting it — so an interrupted district run resumes",
    )
    batch.add_argument(
        "--no-scene",
        action="store_true",
        help="voxelize each piece on its own lattice, as this did before. Pieces of one "
        "district then sit a fraction of a block out of phase and show gaps along the "
        "seams; only use it for unrelated models that happen to share a directory",
    )
    add_slope_flags(batch)

    probe = sub.add_parser(
        "debug-slope",
        help="emit one hand-specified sloped shape, for checking the cutout path in game",
    )
    probe.add_argument("-o", "--output", type=Path, required=True)
    probe.add_argument(
        "--shape",
        type=int,
        default=0,
        help="converter shape id: 0 SLOPE, 1 SLOPE_TRIANGLE, 2 SLOPE_TRIANGLE_ALT, "
        "3 SLOPE_TRIANGLE_CORNER, 4 SLOPE_OUTER_CORNER, 5 SLOPE_INNER_CORNER (default: 0)",
    )
    probe.add_argument(
        "--size",
        type=parse_triple,
        default=(16, 16, 48),
        metavar="X,Y,Z",
        help="shape extent in 1/16 units; over 16 on an axis makes it span blocks "
        "(default: 16,16,48, a 3:1 ramp across three blocks)",
    )
    probe.add_argument(
        "--orientation",
        type=int,
        default=0,
        help="index into the 24 cube rotations (default: 0, identity)",
    )
    probe.add_argument("--color", type=parse_color, default=(200, 190, 170))

    return parser


def split_layers(voxels, colors, args, surface_normals=None):
    """-> (palette or None, block records or None, tile boxes, shape records).

    Shared by `convert` and `convert-all` so the two cannot drift on what becomes a block.

    Slopes are fitted **before** the block layer is split off, which is the opposite of what
    cost alone would suggest -- a full cell is cheaper as a vanilla block than as any kind of
    tile. But at one voxel per block every cell of a staircased roof is full, so letting
    blocks go first would leave the fitter nothing to work with and no roof would ever come
    out smooth. Claiming first costs a tile entity per roof block and buys the silhouette,
    which is the entire point; `--slope-*` is what bounds the bill.
    """
    indices = voxels.indices
    palette = block_records = None
    shapes = np.empty((0, SHAPE_STRIDE), dtype=np.int64)
    slope_report = []
    slope_boxes = np.empty((0, 7), dtype=np.int64)

    if getattr(args, "slopes", False) and surface_normals is not None:
        shapes, slope_boxes, claimed, report = fit_slopes(
            indices,
            colors,
            voxels.surface,
            surface_normals,
            pitch=voxels.pitch,
            min_run=args.slope_min_run,
            min_voxels=args.slope_min_voxels,
            tolerance=args.slope_tolerance,
            coherence=args.slope_coherence,
        )
        slope_report.append(report)
        indices, colors = indices[~claimed], colors[~claimed]

    if getattr(args, "blocks", False):
        palette = load_palette(args.palette)
        cells, cell_colors, keep = split_blocks(
            indices, colors, pitch=voxels.pitch, fill=args.block_fill
        )
        block_records = assign_blocks(cells, cell_colors, palette)
        indices, colors = indices[keep], colors[keep]

    boxes = (
        minimize_tiles(indices, colors, pitch=voxels.pitch)
        if len(indices)
        else np.empty((0, 7), dtype=np.int64)
    )

    if len(slope_boxes):
        # Shape records index the box array, so they have to be renumbered past the plain
        # boxes they are being concatenated after.
        shapes = shapes.copy()
        shapes[:, 0] += len(boxes)
        boxes = np.concatenate([boxes, slope_boxes])

    return palette, block_records, boxes, shapes, (slope_report[0] if slope_report else None)


def cmd_convert(args: argparse.Namespace) -> int:
    mesh = load_mesh(args.model, up=args.up, rotate=args.rotate)

    source_min = mesh.bounds[0]
    height = args.height if args.height is not None else mesh.extents[1] * args.scale

    scene_origin = getattr(args, "scene_origin", None)
    if scene_origin is not None and args.scale is None:
        print("error: --scene-origin needs --scale, since a piece cannot take its scale from"
              " its own height and still tile with its neighbours", file=sys.stderr)
        return 2
    voxels = voxelize(
        mesh,
        height_blocks=height,
        pitch=args.pitch,
        solid=args.solid,
        scene_origin=scene_origin,
        blocks_per_unit=args.scale if scene_origin is not None else None,
        scene_clip=getattr(args, "scene_clip", None),
    )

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

    surface_normals = None
    if args.slopes:
        if args.pitch >= GRID:
            print("  note: at --pitch 16 a slope is tile-neutral -- one voxel per block leaves"
                  " no staircase to smooth. It still buys the silhouette.", file=sys.stderr)
        surface_normals = accumulate_normals(voxels.mesh, voxels.indices, float(voxels.pitch))

    # Whatever becomes a whole block leaves the tile mesher with that much less to do.
    palette, block_records, boxes, shapes, report = split_layers(voxels, colors, args, surface_normals)

    model = LtModel(
        name=args.name or args.model.stem,
        boxes=boxes,
        block=args.block,
        meta=args.meta,
        palette=palette.keys if palette else [],
        palette_rgb=pack_rgb(palette.rgb) if palette else None,
        blocks=block_records,
        shapes=shapes,
    )

    voxel_count = len(voxels.indices)
    size_x, size_y, size_z = model.size
    merge = f" ({voxel_count / len(boxes):.1f}x merge)" if len(boxes) else ""
    print(f"{args.model.name}: {voxel_count} voxels -> {len(model.blocks)} blocks + {len(boxes)} tiles{merge}")
    if palette is not None:
        counts = np.bincount(model.blocks[:, 3], minlength=len(palette)) if len(model.blocks) else np.zeros(1, int)
        print(f"  palette {palette.name}: {int((counts > 0).sum())} of {len(palette)} blocks used")
        for i in np.argsort(-counts)[:5]:
            if counts[i]:
                print(f"    {palette.labels[i]:24s} {counts[i]:>9,}  ({100 * counts[i] / len(model.blocks):4.1f}%)")
    print(f"  distinct tile colours: {len(np.unique(boxes[:, 6])) if len(boxes) else 0}"
          + (" (dithered)" if args.dither else ""))
    if report is not None and (len(shapes) or report.cells_blocked):
        instances = np.unique(shapes[:, 1:8], axis=0) if len(shapes) else []
        pitches = sorted({f"{row[5]}:{row[6]}" for row in instances})
        print(f"  slopes: {report.summary()}")
        if pitches:
            print(f"    pitches {', '.join(pitches[:6])}{' ...' if len(pitches) > 6 else ''}")
    print(f"  size: {size_x}x{size_y}x{size_z} in 1/16 units ({size_x / GRID:.1f}x{size_y / GRID:.1f}x{size_z / GRID:.1f} blocks)")

    if scene_origin is not None:
        # In scene mode the answer is exact and there is nothing to round: the piece was
        # voxelized on the district's own lattice, so this offset is a whole number of blocks
        # and placing every piece at its own offset reassembles the district seamlessly.
        offset = voxels.block_offset
        print(f"  scene offset: place at ({offset[0]}, {offset[1]}, {offset[2]}) blocks "
              f"relative to the scene origin")
    elif args.scale is not None:
        # The manifest needs where this piece belongs in the world. Placement anchors on
        # the model's minimum corner, so that is the corner to report.
        corner = source_min * args.scale
        print(
            f"  scale {args.scale:g} blocks/unit; source min corner "
            f"({source_min[0]:.3f}, {source_min[1]:.3f}, {source_min[2]:.3f}) "
            f"-> block ({corner[0]:.2f}, {corner[1]:.2f}, {corner[2]:.2f})"
        )

    # Chunk footprint spans both layers, but only tiles count against the NBT budget --
    # plain blocks live in the chunk's block array, which is a fixed cost either way.
    chunk_keys = set()
    if len(model.blocks):
        chunk_keys.update(map(tuple, model.blocks[:, [0, 2]] // 16))
    per_chunk = tiles_per_chunk(boxes) if len(boxes) else np.empty(0, dtype=np.int64)
    chunks = max(len(chunk_keys), len(per_chunk)) if chunk_keys else len(per_chunk)
    worst_tiles = int(per_chunk[0]) if len(per_chunk) else 0
    worst_bytes = worst_tiles * BYTES_PER_TILE
    print(
        f"  chunks touched: {chunks}, worst chunk holds {worst_tiles} tiles "
        f"(~{worst_bytes / 1024:.0f} KiB of the {VANILLA_CHUNK_LIMIT / 1024:.0f} KiB vanilla chunk limit)"
    )
    if worst_tiles > WARN_TILES_PER_CHUNK:
        print(
            f"  WARNING: ~{worst_bytes / 1024:.0f} KiB in one chunk. Vanilla 1.7.10 silently"
            f" drops chunks over {VANILLA_CHUNK_LIMIT / 1024:.0f} KiB on save, so the model comes"
            f" back truncated after a reload. GTNH is fine (Hodgepodge lifts the limit); on a"
            f" stock pack, reduce --height or raise --merge-tolerance.",
            file=sys.stderr,
        )

    per_block = tiles_per_block(boxes) if len(boxes) else np.empty(0, dtype=np.int64)
    worst_in_block = int(per_block[0]) if len(per_block) else 0
    print(f"  block cells holding tiles: {len(per_block)}, worst holds {worst_in_block} tiles")
    if worst_in_block > WARN_TILES_PER_BLOCK:
        print(
            f"  WARNING: {worst_in_block} tiles in one block will hurt framerate."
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
        render(model.preview_boxes(), args.preview, shapes=model.shapes)
        print(f"  wrote {args.preview}")

    return 0


def cmd_debug_slope(args: argparse.Namespace) -> int:
    """Emit a single hand-specified sloped shape.

    The point of this is to exercise the cutout path with geometry nobody had to fit, so that
    when a roof comes out wrong it is already known whether the fault is in the fitter or in
    the way the shape reaches LittleTiles.

    The default is deliberately the awkward case rather than the easy one: a shape three
    blocks long, so the surface is stitched from three tiles that share one cutout and differ
    only in ``pos``. If the per-fragment arithmetic is wrong the ramp visibly steps at each
    block boundary; if a shape's extent is silently clamped to a block, only the first third
    of it appears.

    One box per block cell of the shape's extent, including cells the wedge may not reach --
    those are exactly the cells that reveal whether an empty fragment renders as nothing or
    as a full cube.
    """
    origin = np.zeros(3, dtype=np.int64)
    extent = np.asarray(args.size, dtype=np.int64)
    if (extent <= 0).any():
        print(f"error: --size must be positive on every axis, got {tuple(extent)}", file=sys.stderr)
        return 1
    if not 0 <= args.orientation < len(orientations.TABLE):
        print(f"error: --orientation must be 0..{len(orientations.TABLE) - 1}", file=sys.stderr)
        return 1

    cells = [range(0, -(-int(extent[axis]) // GRID)) for axis in range(3)]
    rgb = int(pack_rgb(np.array([args.color], dtype=np.int64))[0])
    rotation = orientations.TABLE[args.orientation].reshape(-1)

    boxes, shapes = [], []
    for cell_x in cells[0]:
        for cell_y in cells[1]:
            for cell_z in cells[2]:
                low = np.array([cell_x, cell_y, cell_z], dtype=np.int64) * GRID
                # Clip to the shape's extent: a box reaching outside it would render a wedge
                # smaller than its own selection box, which the mod rejects at read time.
                high = np.minimum(low + GRID, origin + extent)
                boxes.append([*low, *high, rgb])
                shapes.append([len(boxes) - 1, args.shape, *origin, *extent, *rotation])

    model = LtModel(
        name=args.output.stem,
        boxes=np.array(boxes, dtype=np.int64),
        shapes=np.array(shapes, dtype=np.int64),
    )
    model.save(args.output)

    size_x, size_y, size_z = model.size
    print(f"{model.name}: 1 shape instance over {len(boxes)} boxes")
    print(f"  shape {args.shape}, orientation {args.orientation}, extent {'x'.join(map(str, extent))} units")
    print(f"  size: {size_x}x{size_y}x{size_z} in 1/16 units "
          f"({size_x / GRID:g}x{size_y / GRID:g}x{size_z / GRID:g} blocks)")
    print(f"  wrote {args.output} ({args.output.stat().st_size} bytes)")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    from .ltmodel import load

    model = load(args.model)
    size_x, size_y, size_z = model.size
    print(f"{model.name}: {len(model.blocks)} blocks + {len(model.boxes)} tiles, "
          f"base block {model.block}:{model.meta}")
    print(f"  size: {size_x}x{size_y}x{size_z} in 1/16 units")
    print(f"  distinct tile colours: {len(np.unique(model.boxes[:, 6])) if len(model.boxes) else 0}")
    if len(model.shapes):
        kinds = {tuple(row[1:]) for row in model.shapes.tolist()}
        print(f"  sloped boxes: {len(model.shapes)} across {len(kinds)} distinct shape instances")
    if len(model.blocks):
        counts = np.bincount(model.blocks[:, 3], minlength=len(model.palette))
        print(f"  palette: {int((counts > 0).sum())} of {len(model.palette)} entries used")
        for i in np.argsort(-counts)[:5]:
            if counts[i]:
                print(f"    {model.palette[i]:34s} {counts[i]:>9,}")

    if args.preview:
        render(model.preview_boxes(), args.preview, shapes=model.shapes)
        print(f"  wrote {args.preview}")

    return 0


def _try_load(source: Path, up: str):
    """Load a mesh for the pre-pass, or None; the main loop reports the failure."""
    try:
        return load_mesh(source, up=up)
    except Exception:  # noqa: BLE001
        return None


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

    # One lattice for the whole scene.  Deriving each piece's height from its own extents
    # and anchoring it to its own bounds -- what this used to do -- leaves neighbouring
    # tiles a fraction of a block out of phase with each other, and the assembled district
    # shows thin gaps along every seam.  The scene origin is the lowest corner over all
    # pieces, so every piece snaps to the same grid.
    scene_origin = None
    if not args.no_scene:
        corners = [m.bounds[0] for m in
                   (_try_load(source, args.up) for source in sources) if m is not None]
        if corners:
            scene_origin = np.min(np.asarray(corners), axis=0)
            print(f"scene lattice: origin {np.round(scene_origin, 3).tolist()}, "
                  f"{args.scale} blocks/unit, shared by {len(sources)} pieces")

    clips = {}
    if args.clips:
        for line in args.clips.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, *nums = line.split(",")
            if len(nums) != 6:
                print(f"error: {args.clips}: '{name}' needs 6 numbers, got {len(nums)}",
                      file=sys.stderr)
                return 1
            clips[name.strip()] = tuple(float(v) for v in nums)
        if scene_origin is None:
            print("error: --clips needs the shared lattice; drop --no-scene", file=sys.stderr)
            return 1
        print(f"clip boxes for {len(clips)} piece(s)")

    # A district at sub-block pitch is hours of work, so the manifest is written a row at
    # a time rather than at the end: an interrupted run then leaves both the .ltmodel files
    # and their placements, and --skip-existing picks up where it stopped.
    resuming = args.skip_existing and manifest_path.exists()
    manifest = manifest_path.open("a" if resuming else "w")
    if not resuming:
        manifest.write("# model,x,y,z[,rx,ry,rz] — coordinates are each piece's min corner\n")
        manifest.flush()

    rows = []
    total_tiles = 0
    total_blocks = 0
    failures = 0
    skipped = 0

    for source in sources:
        name = source.stem
        if args.skip_existing and (args.output / f"{name}.ltmodel").exists():
            skipped += 1
            continue
        try:
            mesh = load_mesh(source, up=args.up)
            corner = mesh.bounds[0] * args.scale
            height = mesh.extents[1] * args.scale

            if scene_origin is None:
                voxels = voxelize(mesh, height_blocks=height, pitch=args.pitch, solid=args.solid)
            else:
                voxels = voxelize(
                    mesh,
                    height,          # ignored in scene mode; the scale is stated outright
                    pitch=args.pitch,
                    solid=args.solid,
                    blocks_per_unit=args.scale,
                    scene_origin=scene_origin,
                    scene_clip=clips.get(name),
                )
            rgb = segment_colors(
                sample_colors(voxels),
                voxels.indices[voxels.surface],
                tolerance=args.merge_tolerance,
            )
            surface = reduce_colors(
                rgb, voxels.indices[voxels.surface], levels=args.quantize, colors=args.colors
            )
            palette, block_records, boxes, shapes, _report = split_layers(
                voxels,
                fill_interior(surface, voxels),
                args,
                accumulate_normals(voxels.mesh, voxels.indices, float(voxels.pitch))
                if args.slopes
                else None,
            )

            LtModel(
                name=name,
                boxes=boxes,
                shapes=shapes,
                block=args.block,
                meta=args.meta,
                palette=palette.keys if palette else [],
                palette_rgb=pack_rgb(palette.rgb) if palette else None,
                blocks=block_records,
            ).save(args.output / f"{name}.ltmodel")

            total_tiles += len(boxes)
            n_blocks = 0 if block_records is None else len(block_records)
            total_blocks += n_blocks
            # In scene mode the piece is already rebased on the shared lattice, so its
            # placement is the block offset voxelize handed back -- not its own corner,
            # which would re-introduce the rounding this is meant to remove.
            place = voxels.block_offset if scene_origin is not None else corner
            x, y, z = (int(round(v)) for v in place)
            rows.append((name, x, y, z, len(boxes)))
            manifest.write(f"{name},{x},{y},{z}\n")
            manifest.flush()
            print(f"{name}: {n_blocks} blocks + {len(boxes)} tiles, {height:.1f} blocks tall",
                  flush=True)
        except Exception as e:  # noqa: BLE001 - one bad mesh should not abort the scene
            failures += 1
            print(f"{name}: FAILED — {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    manifest.close()
    print(f"\n{len(rows)} model(s), {total_blocks} blocks + {total_tiles} tiles total, "
          f"{failures} failed" + (f", {skipped} already present" if skipped else ""))
    print(f"wrote {manifest_path}")
    return 1 if failures else 0


def cmd_world(args: argparse.Namespace) -> int:
    """Write block layers directly into region files."""
    from .ltmodel import load
    from .world import World, place, read_fml

    placements = []
    if args.manifest:
        for n, line in enumerate(args.manifest.read_text().splitlines(), 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                print(f"error: {args.manifest}:{n}: expected model,x,y,z", file=sys.stderr)
                return 1
            path = Path(parts[0])
            if not path.suffix:
                path = args.manifest.parent / f"{parts[0]}.ltmodel"
            placements.append((path, tuple(int(float(v)) for v in parts[1:4])))
    placements += [(m, tuple(args.at)) for m in args.models]

    if not placements:
        print("error: pass at least one .ltmodel or a --manifest", file=sys.stderr)
        return 1

    world = World(base=args.base, biome=args.biome)
    total = skipped = tiles = 0
    for path, origin in placements:
        model = load(path)
        written, no_id = place(model, world, origin=origin)
        total += written
        skipped += no_id
        tiles += len(model.boxes)
        print(f"  {path.name}: {written:,} blocks at {origin[0]},{origin[1]},{origin[2]}")

    fml = read_fml(args.fml_from) if args.fml_from else None
    if args.fml_from and fml is None:
        print(f"error: no FML registry in {args.fml_from}", file=sys.stderr)
        return 1
    spawn = tuple(args.spawn) if args.spawn else world.spawn_on_top()
    world.save(args.output, name=args.name, spawn=spawn, fml=fml)
    size = sum(p.stat().st_size for p in (args.output / "region").glob("*.mca"))
    print(f"{total:,} blocks in {len(world.chunks):,} chunks -> {args.output} "
          f"({size / (1 << 20):.1f} MiB of region data, {args.base} base)")
    print(f"  spawn {spawn[0]} {spawn[1]} {spawn[2]}, biome {args.biome}")
    if skipped:
        print(f"WARNING: {skipped:,} blocks skipped: their palette entry has no numeric "
              f"block id, so this writer cannot place them.", file=sys.stderr)
    if tiles:
        print(f"WARNING: {tiles:,} tiles were NOT written. Tiles need LittleTiles' own NBT, "
              f"which only the mod writes — run /ltimport place for those.", file=sys.stderr)
    return 0


def cmd_mesh(args) -> int:
    parts = [orient(part, up=args.up, rotate=args.rotate) for part in load_parts(args.model)]

    if args.scale is not None:
        blocks_per_unit = args.scale
    else:
        low = np.min([part.bounds[0] for part in parts], axis=0)
        high = np.max([part.bounds[1] for part in parts], axis=0)
        if high[1] <= low[1]:
            raise ValueError("mesh has zero height; cannot scale to a block height")
        blocks_per_unit = args.height / (high[1] - low[1])

    source, report = meshbake.bake(
        parts,
        blocks_per_unit=blocks_per_unit,
        subdivide=args.subdivide,
        alpha=args.alpha_cutout,
        rule=args.alpha_rule,
        double_sided=args.double_sided,
    )
    sliced = slice_mesh(source, args.height, blocks_per_unit=args.scale)
    stats = spill_stats(sliced)

    name = args.name or Path(args.model).stem
    built = ltmesh.build(sliced, name)
    out = Path(args.output) if args.output else Path(args.model).with_suffix(".ltmesh")
    ltmesh.write(built, out)

    parts_word = "part" if len(report.parts) == 1 else "parts"
    print(f"{Path(args.model).name}: {report.faces_in:,} tris in {len(report.parts)} {parts_word}")
    if args.subdivide > 0:
        print(f"  subdivided at {args.subdivide} blocks: {report.faces_in:,} -> "
              f"{report.faces_subdivided:,} tris ({report.faces_subdivided / report.faces_in:.1f}x)")
    if report.faces_dropped:
        detail = ", ".join(f"{part} {dropped:,}/{total:,}" for part, dropped, total in report.dropped_by_part())
        print(f"  alpha cutout below {args.alpha_cutout} ({args.alpha_rule}): "
              f"{report.faces_dropped:,} tris dropped — {detail}")
    # Only worth saying on a mixed model, where a part arriving untextured is a missing .mtl
    # or a missing image rather than the way the model was authored.
    if report.untextured and len(report.untextured) < len(report.parts):
        print(f"  no texture, coloured from vertices or flat: {', '.join(report.untextured)}", file=sys.stderr)
    print(f"  {len(source.faces):,} tris -> {built.triangles:,} after splitting at section bounds "
          f"(+{built.triangles / len(source.faces) - 1:.1%})")
    print(f"  blocks emitting geometry: {len(built.blocks):,}  "
          f"(mean {stats['tris_per_block_mean']:.1f} tris, max {stats['tris_per_block_max']:,})")
    print(f"  size: {built.size[0]}x{built.size[1]}x{built.size[2]} blocks")
    # The only artefact that matters: geometry filed under a section it is not inside gets
    # frustum-culled while still on screen.
    print(f"  triangles crossing a chunk section: {stats['crossing_section']:,}")
    print(f"  wrote {out} ({out.stat().st_size / 1024:.1f} KiB)")

    heaviest = stats["tris_per_block_max"] * MESH_BYTES_PER_TRIANGLE
    if heaviest > VANILLA_PACKET_NBT_LIMIT:
        print(f"WARNING: the heaviest block needs ~{heaviest / 1024:.0f} KiB of tile-entity NBT. "
              f"Vanilla 1.7.10 writes a description packet's NBT length as a short, so anything "
              f"over {VANILLA_PACKET_NBT_LIMIT / 1024:.0f} KiB is truncated and the client renders "
              f"nothing; Hodgepodge's CHANGE_MAX_NETWORK_NBT_SIZE_LIMIT lifts it. Raise --height "
              f"or lower --scale to spread the model over more blocks.", file=sys.stderr)

    if args.max_block_tris and stats["tris_per_block_max"] > args.max_block_tris:
        print(f"ERROR: {stats['tris_per_block_max']:,} triangles in one block exceeds "
              f"--max-block-tris {args.max_block_tris:,}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "convert":
        return cmd_convert(args)
    if args.command == "convert-all":
        return cmd_convert_all(args)
    if args.command == "world":
        return cmd_world(args)
    if args.command == "debug-slope":
        return cmd_debug_slope(args)
    if args.command == "mesh":
        return cmd_mesh(args)
    return cmd_inspect(args)


if __name__ == "__main__":
    raise SystemExit(main())
