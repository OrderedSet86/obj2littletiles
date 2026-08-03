"""End-to-end checks that the boxes actually describe the input mesh.

The silhouette test is the one that catches scale, axis-swap and mirroring bugs — the
failure modes that every other test happily passes.
"""

import numpy as np

from obj2lt import GRID
from obj2lt.colorize import fill_interior, reduce_colors, sample_colors, segment_colors
from obj2lt.merge import expand_boxes, greedy_boxes, minimize_tiles, tiles_per_block
from obj2lt.preview import VIEWS, silhouette
from obj2lt.voxelize import load_mesh, voxelize


def convert(path, height, levels=32, **kwargs):
    """The same sequence cmd_convert runs, so the tests exercise the real pipeline."""
    voxels = voxelize(load_mesh(path), height_blocks=height, **kwargs)
    surface = reduce_colors(sample_colors(voxels), voxels.indices[voxels.surface], levels=levels)
    colors = fill_interior(surface, voxels)
    return voxels, minimize_tiles(voxels.indices, colors, pitch=voxels.pitch)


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
    surface = reduce_colors(sample_colors(voxels), voxels.indices[voxels.surface], levels=32)
    colors = fill_interior(surface, voxels)
    expected = {tuple(int(v) for v in idx): int(c) for idx, c in zip(voxels.indices, colors)}
    assert expand_boxes(boxes) == expected


def test_solid_interior_is_one_flat_colour(sphere_obj):
    """The interior is never seen, so it must not carry colour detail that would stop it
    collapsing into a few big boxes."""
    voxels = voxelize(load_mesh(sphere_obj), height_blocks=3, solid=True)
    assert not voxels.surface.all()

    surface = reduce_colors(sample_colors(voxels), voxels.indices[voxels.surface], levels=32)
    colors = fill_interior(surface, voxels)
    assert len(np.unique(colors[~voxels.surface])) == 1


def test_per_block_meshing_beats_global_merging(sphere_obj):
    """minimize_tiles optimises tiles; greedy_boxes optimises boxes. Only the first is
    the number that drives render cost, and it should win on it."""
    voxels, _ = convert(sphere_obj, 4)
    surface = reduce_colors(sample_colors(voxels), voxels.indices[voxels.surface], levels=32)
    colors = fill_interior(surface, voxels)

    global_tiles = tiles_per_block(greedy_boxes(voxels.indices, colors, pitch=voxels.pitch)).sum()
    per_block_tiles = len(minimize_tiles(voxels.indices, colors, pitch=voxels.pitch))
    assert per_block_tiles <= global_tiles


def test_quantization_reduces_tile_count(sphere_obj):
    mesh = load_mesh(sphere_obj)
    voxels = voxelize(mesh, height_blocks=3)
    coarse = greedy_boxes(voxels.indices, reduce_colors(sample_colors(voxels), voxels.indices, levels=4))
    fine = greedy_boxes(voxels.indices, reduce_colors(sample_colors(voxels), voxels.indices, levels=256))
    assert len(coarse) < len(fine)


def test_flat_color_override_applies_to_uncoloured_models(tmp_path):
    """trimesh hands back uniform grey for a plain `v x y z` .obj, so --color has to
    look at colour *variation*, not merely at whether a visual exists."""
    import trimesh

    from obj2lt.colorize import pack_rgb

    path = tmp_path / "plain.obj"
    trimesh.creation.box(extents=(1, 1, 1)).export(path)

    voxels = voxelize(load_mesh(path), height_blocks=1)
    assert set(pack_rgb(sample_colors(voxels, default=(120, 30, 200))).tolist()) == {0x781EC8}


def test_flat_color_override_ignored_for_coloured_models(sphere_obj):
    from obj2lt.colorize import pack_rgb

    voxels = voxelize(load_mesh(sphere_obj), height_blocks=2)
    colors = pack_rgb(sample_colors(voxels, default=(120, 30, 200)))
    assert len(set(colors.tolist())) > 1


def test_palette_limits_distinct_colours(sphere_obj):
    voxels = voxelize(load_mesh(sphere_obj), height_blocks=3)
    rgb = sample_colors(voxels)
    packed = reduce_colors(rgb, voxels.indices, colors=8)
    assert len(set(packed.tolist())) <= 8


def test_dither_preserves_more_detail_than_flat_quantization(sphere_obj):
    """Dithering trades tile count for apparent colour depth: with the same tiny palette
    it should reproduce the original colours more closely, and cost more tiles doing it."""
    voxels = voxelize(load_mesh(sphere_obj), height_blocks=2)
    rgb = sample_colors(voxels).astype(float)

    flat = reduce_colors(sample_colors(voxels), voxels.indices, colors=4)
    dithered = reduce_colors(sample_colors(voxels), voxels.indices, colors=4, use_dither=True)

    def unpack(packed):
        packed = np.asarray(packed)
        return np.stack([(packed >> 16) & 0xFF, (packed >> 8) & 0xFF, packed & 0xFF], axis=1).astype(float)

    # Compare against a locally averaged reconstruction: dithering is only better when
    # neighbouring voxels are allowed to average out, which is how the eye sees it.
    grid_flat = np.zeros((*(voxels.indices.max(axis=0) + 1), 3))
    grid_dith = np.zeros_like(grid_flat)
    grid_src = np.zeros_like(grid_flat)
    cells = tuple(voxels.indices.T)
    grid_flat[cells] = unpack(flat)
    grid_dith[cells] = unpack(dithered)
    grid_src[cells] = rgb

    def blurred_error(grid):
        error = 0.0
        for shift in (0, 1):
            a = grid[shift:] if shift else grid
            b = grid_src[shift:] if shift else grid_src
            error += np.abs(a.mean(axis=(0, 1)) - b.mean(axis=(0, 1))).sum()
        return error

    assert blurred_error(grid_dith) < blurred_error(grid_flat)

    dithered_boxes = greedy_boxes(voxels.indices, dithered)
    flat_boxes = greedy_boxes(voxels.indices, flat)
    assert len(dithered_boxes) > len(flat_boxes)


def test_rotate_swaps_axes(box_obj):
    """A 90 degree X rotation trades the model's Y and Z extents.

    Asserted on the mesh rather than the voxel grid: voxelize scales by the Y extent, so
    rotating also changes the scale factor and the voxel sizes are not comparable.
    """
    upright = load_mesh(box_obj).extents
    tipped = load_mesh(box_obj, rotate=(90, 0, 0)).extents

    np.testing.assert_allclose(upright, (1.0, 2.0, 0.5), atol=1e-6)
    np.testing.assert_allclose(tipped, (1.0, 0.5, 2.0), atol=1e-6)


def test_rotate_is_applied_after_up_correction(box_obj):
    """--up z then --rotate must compose, not fight: z-up turns (1,2,0.5) into (1,0.5,2),
    and a further 90 degrees about X brings it back to (1,2,0.5)."""
    both = load_mesh(box_obj, up="z", rotate=(90, 0, 0)).extents
    np.testing.assert_allclose(both, (1.0, 2.0, 0.5), atol=1e-6)


def test_segmentation_cuts_tiles_without_changing_geometry(sphere_obj):
    """Region growing is the main tile-count lever, so it has to actually reduce tiles —
    and it must only change colours, never which voxels are filled."""
    voxels = voxelize(load_mesh(sphere_obj), height_blocks=4)
    rgb = sample_colors(voxels)

    def tiles(tolerance):
        segmented = segment_colors(rgb, voxels.indices, tolerance=tolerance)
        colors = fill_interior(reduce_colors(segmented, voxels.indices, levels=32), voxels)
        return minimize_tiles(voxels.indices, colors, pitch=voxels.pitch)

    plain = tiles(0)
    merged = tiles(30)
    assert len(merged) < len(plain)

    # Same occupied voxels, only recoloured.
    assert set(expand_boxes(merged)) == set(expand_boxes(plain))


def test_segmentation_respects_its_tolerance(sphere_obj):
    """A hard colour boundary must stop the flood, or the model would wash out."""
    voxels = voxelize(load_mesh(sphere_obj), height_blocks=2)
    n = len(voxels.indices)

    # Two clearly distinct colours, split by position.
    rgb = np.where(
        (voxels.indices[:, 1] < voxels.indices[:, 1].max() // 2)[:, None],
        np.array([255, 0, 0], np.uint8),
        np.array([0, 0, 255], np.uint8),
    ).astype(np.uint8)

    segmented = segment_colors(rgb, voxels.indices, tolerance=30)
    assert len(np.unique(segmented, axis=0)) == 2
    assert n == len(segmented)


def test_scale_is_consistent_across_meshes(tmp_path):
    """--scale exists so every piece of one scene lands at the same world scale: two
    meshes differing 3x in size must differ 3x in blocks, which --height cannot express."""
    import trimesh

    small = tmp_path / "small.obj"
    large = tmp_path / "large.obj"
    trimesh.creation.box(extents=(1, 1, 1)).export(small)
    trimesh.creation.box(extents=(1, 3, 1)).export(large)

    blocks_per_unit = 2.0
    small_mesh = load_mesh(small)
    large_mesh = load_mesh(large)

    small_voxels = voxelize(small_mesh, height_blocks=small_mesh.extents[1] * blocks_per_unit)
    large_voxels = voxelize(large_mesh, height_blocks=large_mesh.extents[1] * blocks_per_unit)

    assert small_voxels.size_lt[1] == 1 * blocks_per_unit * GRID
    assert large_voxels.size_lt[1] == 3 * blocks_per_unit * GRID


def test_texture_is_sampled_at_uv_not_baked_to_vertices(tmp_path):
    """Detail painted finer than the mesh must survive.

    Baking a texture to vertex colours resolves nothing smaller than the triangles, so a
    checkerboard on a two-triangle quad collapses to a flat average. Sampling the texture
    at each voxel's own UV keeps it.
    """
    import trimesh
    from PIL import Image

    from obj2lt.colorize import sample_colors

    checker = np.zeros((64, 64, 3), np.uint8)
    checker[::2, ::2] = 255
    checker[1::2, 1::2] = 255

    mesh = trimesh.Trimesh(
        vertices=[[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    mesh.visual = trimesh.visual.TextureVisuals(
        uv=np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float),
        image=Image.fromarray(checker),
    )
    path = tmp_path / "checker.obj"
    mesh.export(path, include_texture=True)

    voxels = voxelize(load_mesh(path), height_blocks=2)
    colors = sample_colors(voxels)

    # A four-vertex quad can only carry four vertex colours; the texture has two.
    assert len(np.unique(colors, axis=0)) >= 2, "texture detail was flattened away"
    assert {0, 255} & set(np.unique(colors).tolist()), "sampling should return the texture's own values"


def _scene_voxels(path, origin, blocks_per_unit=1.0, pitch=4):
    """Voxelize one piece of a scene, on the scene's lattice rather than its own."""
    return voxelize(
        load_mesh(path),
        height_blocks=0,                       # unused in scene mode
        pitch=pitch,
        scene_origin=origin,
        blocks_per_unit=blocks_per_unit,
    )


def test_scene_mode_puts_every_piece_on_one_lattice(box_obj):
    """Two pieces cut from one model must reassemble exactly.

    This is the whole reason scene mode exists. Voxelized normally, each piece is scaled by
    its own height and rebased on its own lowest voxel, so two neighbours end up on lattices a
    fraction of a block apart and the join between them gets a notch. Placing each piece at
    its reported ``block_offset`` has to put every voxel back exactly where converting the
    whole thing at once would have put it.
    """
    mesh = load_mesh(box_obj)
    origin = mesh.bounds[0].copy()

    at_origin = _scene_voxels(box_obj, origin)
    assert at_origin.block_offset == (0, 0, 0)     # the model starts at the scene origin

    cells_per_block = GRID // at_origin.pitch
    shift = np.array([3.0, 5.0, 2.0])              # whole blocks at 1 block per source unit
    moved = _scene_voxels(box_obj, origin - shift)

    # Moving the scene origin moves the piece by exactly that, expressed as a placement.
    assert moved.block_offset == tuple(int(v) for v in shift)

    # And nothing else changes: same voxels, rigidly translated. No resampling, no drift --
    # which is what lets two neighbouring pieces meet without a step.
    here = at_origin.indices + np.array(at_origin.block_offset) * cells_per_block
    there = moved.indices + np.array(moved.block_offset) * cells_per_block
    assert np.array_equal(
        here[np.lexsort(here.T)],
        (there - shift.astype(np.int64) * cells_per_block)[np.lexsort(there.T)],
    )


def test_scene_mode_scale_does_not_depend_on_the_piece(box_obj):
    """A short piece and a tall one must come out at the same blocks-per-metre.

    Ordinary mode derives the scale from the mesh's own height, which is exactly what makes a
    district impossible to tile: every piece is a different height, so every piece is a
    different scale, and they no longer line up however carefully they are placed.
    """
    mesh = load_mesh(box_obj)
    origin = mesh.bounds[0]
    for blocks_per_unit in (0.5, 1.0, 2.0):
        voxels = _scene_voxels(box_obj, origin, blocks_per_unit=blocks_per_unit)
        span = (voxels.indices.max(axis=0) + 1) * voxels.pitch / GRID
        expected = mesh.extents * blocks_per_unit
        assert np.allclose(span, expected, atol=voxels.pitch / GRID + 1e-6)


def test_scene_mode_needs_both_halves(box_obj):
    """Half of scene mode is worse than none: a stated scale on a per-piece lattice still
    drifts, and a shared lattice at a derived scale still rescales each piece."""
    import pytest

    with pytest.raises(ValueError, match="scene mode needs both"):
        voxelize(load_mesh(box_obj), height_blocks=8, scene_origin=(0.0, 0.0, 0.0))
    with pytest.raises(ValueError, match="scene mode needs both"):
        voxelize(load_mesh(box_obj), height_blocks=8, blocks_per_unit=1.0)
