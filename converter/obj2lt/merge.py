"""Greedy meshing: collapse same-colour voxel runs into as few boxes as possible."""

from __future__ import annotations

import numpy as np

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
