"""The merge must be lossless: boxes re-expand to exactly the input voxels."""

import numpy as np
import pytest

from obj2lt.merge import expand_boxes, greedy_boxes, tiles_per_block


def _voxels_to_dict(indices, colors):
    return {tuple(int(v) for v in idx): int(c) for idx, c in zip(indices, colors)}


def test_single_voxel():
    indices = np.array([[0, 0, 0]])
    boxes = greedy_boxes(indices, np.array([0x112233]))
    assert boxes.tolist() == [[0, 0, 0, 1, 1, 1, 0x112233]]


def test_uniform_cube_collapses_to_one_box():
    grid = np.mgrid[0:4, 0:4, 0:4].reshape(3, -1).T
    boxes = greedy_boxes(grid, np.full(len(grid), 0xAABBCC))
    assert boxes.tolist() == [[0, 0, 0, 4, 4, 4, 0xAABBCC]]


def test_colour_boundary_splits_boxes():
    grid = np.mgrid[0:2, 0:1, 0:1].reshape(3, -1).T
    boxes = greedy_boxes(grid, np.array([0x111111, 0x222222]))
    assert len(boxes) == 2


def test_uncoloured_sentinel_survives():
    grid = np.mgrid[0:2, 0:1, 0:1].reshape(3, -1).T
    boxes = greedy_boxes(grid, np.array([-1, -1]))
    assert boxes.tolist() == [[0, 0, 0, 2, 1, 1, -1]]


@pytest.mark.parametrize("seed", range(8))
def test_merge_is_lossless(seed):
    """Random sparse colour grids: expanding the boxes must reproduce the input exactly.

    expand_boxes raises on overlap, so this covers overlaps, gaps and colour mix-ups.
    """
    rng = np.random.default_rng(seed)
    dense = rng.random((7, 6, 5)) < 0.55
    colors_grid = rng.integers(0, 4, size=dense.shape) * 0x101010

    indices = np.argwhere(dense)
    # Anchor at the origin so the dense grid shape matches what greedy_boxes derives.
    indices = np.vstack([indices, [[0, 0, 0], [6, 5, 4]]])
    indices = np.unique(indices, axis=0)
    colors = colors_grid[tuple(indices.T)]

    boxes = greedy_boxes(indices, colors)
    assert expand_boxes(boxes) == _voxels_to_dict(indices, colors)


def test_pitch_scales_coordinates():
    indices = np.array([[0, 0, 0], [1, 0, 0]])
    boxes = greedy_boxes(indices, np.array([7, 7]), pitch=4)
    assert boxes.tolist() == [[0, 0, 0, 8, 1 * 4, 1 * 4, 7]]
    assert expand_boxes(boxes, pitch=4) == {(0, 0, 0): 7, (1, 0, 0): 7}


def test_tiles_per_block_counts_every_block_a_box_touches():
    # One box spanning the boundary between block 0 and block 1 on X.
    boxes = np.array([[8, 0, 0, 24, 4, 4, 0]])
    assert tiles_per_block(boxes).tolist() == [1, 1]

    # A box that stops exactly on the boundary belongs to one block only.
    boxes = np.array([[0, 0, 0, 16, 4, 4, 0]])
    assert tiles_per_block(boxes).tolist() == [1]
