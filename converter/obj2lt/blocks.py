"""Split voxels into whole vanilla blocks and the LittleTiles remainder.

A voxel that fills its whole block cell does not need to be a tile. Emitting it as an
ordinary block instead removes a tile entity, so a model built at 1 block per voxel --
which is what ``--pitch 16`` gives -- becomes an ordinary build with no LittleTiles cost
at all. Anything finer keeps the tiles it actually needs.
"""

from __future__ import annotations

import numpy as np

from . import GRID


def split(indices: np.ndarray, colors: np.ndarray, pitch: int, fill: float = 1.0):
    """-> (block_cells, block_colors, keep_mask).

    ``block_cells`` are (K, 3) block coordinates whose voxels are at least ``fill`` full
    and all one colour; ``block_colors`` is the packed RGB for each; ``keep_mask`` selects
    the voxels that stay behind for the tile mesher.

    A cell is only taken when it is uniform in colour, because merging two colours into a
    single block is a visible lie at exactly the scale a viewer is closest to. Mixed cells
    stay as tiles, which is where tiles earn their cost.
    """
    if GRID % pitch:
        raise ValueError(
            f"--pitch {pitch} does not divide {GRID}, so voxels do not line up with "
            f"block boundaries; block output needs a pitch in 1, 2, 4, 8, 16")

    per_axis = GRID // pitch
    per_cell = per_axis**3
    need = per_cell if fill >= 1.0 else max(1, int(round(per_cell * fill)))

    cell = indices // per_axis
    # One integer key per cell so grouping is a sort, not a dict of tuples.
    span = cell.max(axis=0) + 1
    key = (cell[:, 0] * span[1] + cell[:, 1]) * span[2] + cell[:, 2]

    order = np.argsort(key, kind="stable")
    k_sorted, c_sorted = key[order], colors[order]
    uniq, start, count = np.unique(k_sorted, return_index=True, return_counts=True)

    # Groups are contiguous after the sort, so reduceat gives per-cell min/max directly;
    # a cell is uniform exactly when they agree.
    lo = np.minimum.reduceat(c_sorted, start)
    hi = np.maximum.reduceat(c_sorted, start)
    solid = (count >= need) & (lo == hi)

    taken_keys = uniq[solid]
    block_colors = lo[solid]

    cx = taken_keys // (span[1] * span[2])
    cy = (taken_keys // span[2]) % span[1]
    cz = taken_keys % span[2]
    block_cells = np.stack([cx, cy, cz], axis=1)

    keep = ~np.isin(key, taken_keys)
    return block_cells, block_colors, keep


def assign(cells: np.ndarray, colors: np.ndarray, palette) -> np.ndarray:
    """-> (K, 4) of x, y, z, paletteIndex, matching each cell to its nearest block."""
    if not len(cells):
        return np.empty((0, 4), dtype=np.int64)
    rgb = np.stack([(colors >> 16) & 0xFF, (colors >> 8) & 0xFF, colors & 0xFF], axis=1)
    return np.concatenate([cells, palette.nearest(rgb)[:, None]], axis=1)
