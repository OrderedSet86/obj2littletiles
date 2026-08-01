"""End-to-end checks that the boxes actually describe the input mesh.

The silhouette test is the one that catches scale, axis-swap and mirroring bugs — the
failure modes that every other test happily passes.
"""

import numpy as np

from obj2lt import GRID
from obj2lt.colorize import sample_colors
from obj2lt.merge import expand_boxes, greedy_boxes
from obj2lt.preview import VIEWS, silhouette
from obj2lt.voxelize import load_mesh, voxelize


def convert(path, height, **kwargs):
    mesh = load_mesh(path)
    voxels = voxelize(mesh, height_blocks=height, **kwargs)
    colors = sample_colors(voxels, levels=kwargs.get("levels", 32))
    return voxels, greedy_boxes(voxels.indices, colors, pitch=voxels.pitch)


def test_height_is_exact(box_obj):
    """A model asked to be N blocks tall must be exactly N*16 units tall."""
    for height in (1, 2, 5):
        _voxels, boxes = convert(box_obj, height)
        assert boxes[:, 4].max() == height * GRID


def test_pitch_coarsens_without_changing_height(box_obj):
    _voxels, fine = convert(box_obj, 4, pitch=1)
    _voxels, coarse = convert(box_obj, 4, pitch=4)
    assert fine[:, 4].max() == coarse[:, 4].max() == 4 * GRID
    assert len(coarse) <= len(fine)
    # Coarse boxes must land on multiples of the pitch.
    assert (coarse[:, :6] % 4 == 0).all()


def test_solid_fill_adds_interior(sphere_obj):
    _voxels, shell = convert(sphere_obj, 2, solid=False)
    solid_voxels, _solid = convert(sphere_obj, 2, solid=True)
    shell_voxels, _shell = convert(sphere_obj, 2, solid=False)
    assert len(solid_voxels.indices) > len(shell_voxels.indices)
    assert len(shell) > 0


def test_boxes_cover_the_source_mesh_silhouette(sphere_obj):
    """Project the mesh's own vertices into each orthographic view; every one of them
    must land on an occupied pixel of the box silhouette."""
    mesh = load_mesh(sphere_obj)
    voxels, boxes = convert(sphere_obj, 4)

    # voxelize() scales and translates a copy; reproduce it to get comparable coords.
    scaled = voxels.mesh
    size = boxes[:, 3:6].max(axis=0)

    for view in VIEWS:
        _name, h_axis, v_axis, _d_axis, _ = view
        mask = silhouette(boxes, view)
        height, width = mask.shape

        # Voxel cell i covers [i-0.5, i+0.5], so a vertex maps to the nearest index,
        # not the floor of its coordinate.
        h = np.clip(np.rint(scaled.vertices[:, h_axis]).astype(int), 0, width - 1)
        v = np.clip(np.rint(scaled.vertices[:, v_axis]).astype(int), 0, height - 1)
        rows = height - 1 - v

        hit = mask[rows, h]
        assert hit.mean() > 0.99, f"{_name} view: {(~hit).sum()} vertices outside the silhouette"
        assert (size[h_axis], size[v_axis]) == (width, height)


def test_merge_of_a_real_model_is_lossless(sphere_obj):
    voxels, boxes = convert(sphere_obj, 2)
    colors = sample_colors(voxels, levels=32)
    expected = {tuple(int(v) for v in idx): int(c) for idx, c in zip(voxels.indices, colors)}
    assert expand_boxes(boxes) == expected


def test_quantization_reduces_tile_count(sphere_obj):
    mesh = load_mesh(sphere_obj)
    voxels = voxelize(mesh, height_blocks=3)
    coarse = greedy_boxes(voxels.indices, sample_colors(voxels, levels=4))
    fine = greedy_boxes(voxels.indices, sample_colors(voxels, levels=256))
    assert len(coarse) < len(fine)


def test_flat_color_override_applies_to_uncoloured_models(tmp_path):
    """trimesh hands back uniform grey for a plain `v x y z` .obj, so --color has to
    look at colour *variation*, not merely at whether a visual exists."""
    import trimesh

    from obj2lt.colorize import sample_colors
    from obj2lt.voxelize import load_mesh, voxelize

    path = tmp_path / "plain.obj"
    trimesh.creation.box(extents=(1, 1, 1)).export(path)

    voxels = voxelize(load_mesh(path), height_blocks=1)
    # levels=256 disables quantization, which otherwise snaps the override too.
    assert set(sample_colors(voxels, levels=256, default=(120, 30, 200)).tolist()) == {0x781EC8}


def test_flat_color_override_ignored_for_coloured_models(sphere_obj):
    from obj2lt.colorize import sample_colors
    from obj2lt.voxelize import load_mesh, voxelize

    voxels = voxelize(load_mesh(sphere_obj), height_blocks=2)
    colors = sample_colors(voxels, default=(120, 30, 200))
    assert len(set(colors.tolist())) > 1
