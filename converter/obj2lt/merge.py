"""Greedy meshing: collapse same-colour voxel runs into as few boxes as possible."""

from __future__ import annotations


import numpy as np

from . import GRID

EMPTY = -2
"""Grid sentinel for "no voxel here". -1 is a real value (UNCOLORED), so it can't be used."""


def build_grid(indices: np.ndarray, colors: np.ndarray) -> np.ndarray:
    """Scatter sparse (indices, colors) into a dense colour grid."""
    shape = tuple(indices.max(axis=0) + 1)
    grid = np.full(shape, EMPTY, dtype=np.int64)
    grid[tuple(indices.T)] = colors
    return grid


def greedy_boxes(indices: np.ndarray, colors: np.ndarray, pitch: int = 1) -> np.ndarray:
    """Merge voxels into axis-aligned boxes of uniform colour.

    Grows each seed voxel along Z, then Y, then X, taking a slab only when every cell
    in it matches the seed colour and is still unclaimed. The result exactly tiles the
    input voxel set: no overlaps, no gaps.

    Returns an (M, 7) int array of ``minX, minY, minZ, maxX, maxY, maxZ, rgb`` in
    LittleTiles units, with max exclusive (a single voxel at pitch 1 spans x..x+1).
    """
    grid = build_grid(indices, colors)
    size_x, size_y, size_z = grid.shape
    visited = np.zeros(grid.shape, dtype=bool)

    # X-major so boxes are emitted in a spatially coherent order.
    order = np.lexsort((indices[:, 2], indices[:, 1], indices[:, 0]))
    boxes: list[tuple[int, int, int, int, int, int, int]] = []

    for i in order:
        x, y, z = (int(v) for v in indices[i])
        if visited[x, y, z]:
            continue
        color = int(grid[x, y, z])

        z2 = z
        while z2 + 1 < size_z and grid[x, y, z2 + 1] == color and not visited[x, y, z2 + 1]:
            z2 += 1

        y2 = y
        while y2 + 1 < size_y:
            row_colors = grid[x, y2 + 1, z : z2 + 1]
            row_visited = visited[x, y2 + 1, z : z2 + 1]
            if not np.all(row_colors == color) or np.any(row_visited):
                break
            y2 += 1

        x2 = x
        while x2 + 1 < size_x:
            slab_colors = grid[x2 + 1, y : y2 + 1, z : z2 + 1]
            slab_visited = visited[x2 + 1, y : y2 + 1, z : z2 + 1]
            if not np.all(slab_colors == color) or np.any(slab_visited):
                break
            x2 += 1

        visited[x : x2 + 1, y : y2 + 1, z : z2 + 1] = True
        boxes.append((x, y, z, x2 + 1, y2 + 1, z2 + 1, color))

    out = np.array(boxes, dtype=np.int64)
    out[:, :6] *= pitch
    return out


def _boxes_in_order(indices: np.ndarray, colors: np.ndarray, order: tuple[int, int, int]) -> np.ndarray:
    """Run the greedy mesher with the axes permuted, then map the result back.

    The mesher grows along its last axis first, so the axis order decides which runs get
    priority. Permuting the input and un-permuting the output reuses one implementation
    for all six orders.
    """
    boxes = greedy_boxes(indices[:, list(order)], colors)

    out = np.empty_like(boxes)
    for position, axis in enumerate(order):
        out[:, axis] = boxes[:, position]
        out[:, 3 + axis] = boxes[:, 3 + position]
    out[:, 6] = boxes[:, 6]
    return out


AXIS_ORDERS = ((2, 1, 0),)
"""Axis orders to mesh with, keeping whichever gives the fewest boxes.

This was all six permutations, on the reasoning that the best order depends on whether a region
is horizontal or vertical and that the regions are small enough for six to be cheap. The second
half of that is wrong. `minimize_tiles` meshes each block cell separately, so six orders means
six numpy calls on a cell holding 64 voxels at --pitch 4, and the per-call overhead swamps the
work: **162,594 calls, 38% of the converter's whole runtime**.

Measured over the Wuling roof crop at --pitch 4, 29,353 block cells:

    best of all six    147,406 boxes    40.4 s
    order (2, 1, 0)    149,416 boxes     6.7 s    +1.36%

1.4% more boxes for a sixth of the cost. The six also land within 0.2% of each other, so no
order is badly wrong to pick -- the gain came from per-cell variation, not from any one order
being better. Widen this tuple if a model ever turns out to care.
"""


def best_boxes(indices: np.ndarray, colors: np.ndarray) -> np.ndarray:
    """Mesh with each order in `AXIS_ORDERS` and keep whichever produced fewest boxes."""
    return min((_boxes_in_order(indices, colors, order) for order in AXIS_ORDERS), key=len)


def minimize_tiles(indices: np.ndarray, colors: np.ndarray, pitch: int = 1) -> np.ndarray:
    """Mesh for the fewest *tiles*, which is not the same as the fewest boxes.

    A box spanning several blocks is split at block boundaries by LittleTiles, costing one
    tile per block it touches, so a globally minimal box set can still be a poor tile set.
    Clipping to block cells first and meshing each independently makes the box count and
    the tile count the same number, which is the one that actually drives render cost.
    """
    cells_per_block = GRID // pitch
    if GRID % pitch:
        raise ValueError(f"pitch {pitch} does not divide the {GRID}-unit block grid")

    block_of = indices // cells_per_block
    keys = (block_of[:, 0].astype(np.int64) << 42) | (block_of[:, 1].astype(np.int64) << 21) | block_of[:, 2]

    # Sort once and walk contiguous runs. The obvious `for key in np.unique(keys): keys == key`
    # is quadratic in disguise -- a full scan of every voxel for every block cell, which on an
    # 80 m crop at --pitch 2 is 29,574 cells times 2.64 M voxels, 78 billion comparisons and
    # **46% of the converter's entire runtime**. Grouping is what a sort is for.
    order = np.argsort(keys, kind="stable")
    ordered = keys[order]
    starts = np.flatnonzero(np.concatenate(([True], ordered[1:] != ordered[:-1])))
    stops = np.concatenate((starts[1:], [len(ordered)]))

    pieces = []
    for start, stop in zip(starts, stops):
        member = order[start:stop]
        local = indices[member]
        origin = local.min(axis=0)

        boxes = best_boxes(local - origin, colors[member])
        boxes[:, :3] += origin
        boxes[:, 3:6] += origin
        pieces.append(boxes)

    out = np.concatenate(pieces)
    out[:, :6] *= pitch
    return out


def expand_boxes(boxes: np.ndarray, pitch: int = 1) -> dict[tuple[int, int, int], int]:
    """Inverse of :func:`greedy_boxes` — re-expand boxes back to a voxel->colour map.

    Used by the tests to prove the merge is lossless.
    """
    voxels: dict[tuple[int, int, int], int] = {}
    for min_x, min_y, min_z, max_x, max_y, max_z, color in boxes.tolist():
        for x in range(min_x // pitch, max_x // pitch):
            for y in range(min_y // pitch, max_y // pitch):
                for z in range(min_z // pitch, max_z // pitch):
                    if (x, y, z) in voxels:
                        raise AssertionError(f"boxes overlap at {(x, y, z)}")
                    voxels[(x, y, z)] = color
    return voxels


def tiles_per_chunk(boxes: np.ndarray, grid: int = 16, chunk: int = 16) -> np.ndarray:
    """Count tiles per 16x16 chunk column, descending.

    This is the number that decides whether a model survives a save. Vanilla
    RegionFile.write stores a chunk's sector count in a single byte and silently returns
    without writing when it would exceed 255, so a chunk over ~1 MiB compressed is dropped
    and the model comes back truncated after a reload. A tall model is the dangerous
    shape: 70 blocks of height all stack into the same 16x16 column.
    """
    span = grid * chunk
    counts: dict[tuple[int, int], int] = {}
    for min_x, min_y, min_z, max_x, max_y, max_z, _color in boxes.tolist():
        for cx in range(min_x // span, (max_x - 1) // span + 1):
            for cz in range(min_z // span, (max_z - 1) // span + 1):
                counts[(cx, cz)] = counts.get((cx, cz), 0) + 1
    return np.array(sorted(counts.values(), reverse=True), dtype=np.int64)


def tiles_per_block(boxes: np.ndarray, grid: int = 16) -> np.ndarray:
    """Count how many tiles each 1x1x1 block would end up holding after placement.

    A box spanning several blocks is split at block boundaries by LittleTiles at
    placement time, so it contributes a tile to every block it touches. High counts
    are the main framerate risk, so the CLI reports the worst offender.
    """
    counts: dict[tuple[int, int, int], int] = {}
    for min_x, min_y, min_z, max_x, max_y, max_z, _color in boxes.tolist():
        for bx in range(min_x // grid, (max_x - 1) // grid + 1):
            for by in range(min_y // grid, (max_y - 1) // grid + 1):
                for bz in range(min_z // grid, (max_z - 1) // grid + 1):
                    key = (bx, by, bz)
                    counts[key] = counts.get(key, 0) + 1
    return np.array(sorted(counts.values(), reverse=True), dtype=np.int64)
