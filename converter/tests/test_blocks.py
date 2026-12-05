"""The whole-block layer: which voxels become blocks, and the file round trip."""

from pathlib import Path

import numpy as np
import pytest

from obj2lt import GRID
from obj2lt.blocks import split
from obj2lt.ltmodel import LtModel, load
from obj2lt.palette import load as load_palette


def _cell(cx, cy, cz, per_axis):
    """Every voxel index inside one block cell."""
    r = np.arange(per_axis)
    g = np.stack(np.meshgrid(r, r, r, indexing="ij"), axis=-1).reshape(-1, 3)
    return g + np.array([cx, cy, cz]) * per_axis


def test_pitch_16_makes_every_voxel_a_block():
    indices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 2]])
    colors = np.array([0xFF0000, 0x00FF00, 0xFF0000])
    cells, cell_colors, keep = split(indices, colors, pitch=16)
    assert len(cells) == 3
    assert not keep.any()
    assert sorted(cell_colors.tolist()) == [0x00FF00, 0xFF0000, 0xFF0000]


def test_partial_cell_stays_tiles():
    # A single voxel in an 8x8x8 cell is nowhere near full, so it must not become a block.
    cells, _, keep = split(np.array([[0, 0, 0]]), np.array([0xFF0000]), pitch=2)
    assert len(cells) == 0
    assert keep.all()


def test_full_uniform_cell_becomes_one_block():
    per_axis = GRID // 4
    indices = _cell(0, 0, 0, per_axis)
    colors = np.full(len(indices), 0x336699)
    cells, cell_colors, keep = split(indices, colors, pitch=4)
    assert cells.tolist() == [[0, 0, 0]]
    assert cell_colors.tolist() == [0x336699]
    assert not keep.any()


def test_full_but_mixed_cell_stays_tiles():
    """Two colours in one cell would have to be flattened to one; that is a visible lie."""
    per_axis = GRID // 4
    indices = _cell(0, 0, 0, per_axis)
    colors = np.full(len(indices), 0x336699)
    colors[0] = 0x996633
    cells, _, keep = split(indices, colors, pitch=4)
    assert len(cells) == 0
    assert keep.all()


def test_block_fill_threshold_admits_a_partial_cell():
    per_axis = GRID // 4
    indices = _cell(0, 0, 0, per_axis)[:-1]          # one voxel short of full
    colors = np.full(len(indices), 0x336699)
    assert len(split(indices, colors, pitch=4, fill=1.0)[0]) == 0
    assert len(split(indices, colors, pitch=4, fill=0.9)[0]) == 1


def test_pitch_must_divide_the_grid():
    with pytest.raises(ValueError, match="does not divide"):
        split(np.array([[0, 0, 0]]), np.array([0]), pitch=3)


def test_round_trip_keeps_blocks_and_palette(tmp_path):
    model = LtModel(
        name="mixed",
        boxes=np.array([[0, 0, 0, 16, 4, 16, 0xFF0000]], dtype=np.int64),
        palette=["minecraft:wool:14", "minecraft:stone:0"],
        palette_rgb=np.array([0xB02E26, 0x7D7D7D], dtype=np.int64),
        blocks=np.array([[0, 1, 0, 1], [2, 3, 4, 0]], dtype=np.int64),
    )
    reloaded = load(model.save(tmp_path / "m.ltmodel"))
    assert reloaded.palette == model.palette
    np.testing.assert_array_equal(reloaded.blocks, model.blocks)
    np.testing.assert_array_equal(reloaded.palette_rgb, model.palette_rgb)


def test_size_covers_the_block_layer(tmp_path):
    """A block at cell 2 reaches 48 units even though the only tile stops at 16."""
    model = LtModel(
        name="m",
        boxes=np.array([[0, 0, 0, 16, 16, 16, 0xFF0000]], dtype=np.int64),
        palette=["minecraft:stone:0"],
        palette_rgb=np.array([0x7D7D7D], dtype=np.int64),
        blocks=np.array([[2, 0, 0, 0]], dtype=np.int64),
    )
    assert model.size == (48, 16, 16)


def test_tile_only_model_is_still_stamped_v1(tmp_path):
    """An old mod jar checks version == 1, so a file it could read must keep saying 1."""
    import nbtlib

    tiles = LtModel(name="t", boxes=np.array([[0, 0, 0, 16, 16, 16, 0xFF0000]], dtype=np.int64))
    assert int(nbtlib.load(str(tiles.save(tmp_path / "tiles.ltmodel")))["version"]) == 1

    mixed = LtModel(
        name="m",
        boxes=np.array([[0, 0, 0, 16, 16, 16, 0xFF0000]], dtype=np.int64),
        palette=["minecraft:stone:0"],
        palette_rgb=np.array([0x7D7D7D], dtype=np.int64),
        blocks=np.array([[0, 1, 0, 0]], dtype=np.int64),
    )
    assert int(nbtlib.load(str(mixed.save(tmp_path / "mixed.ltmodel")))["version"]) == 2


def test_v1_file_still_loads(tmp_path):
    """Files written before the block layer existed must keep working."""
    import nbtlib
    from nbtlib.tag import Compound, Int, IntArray, String

    path = tmp_path / "old.ltmodel"
    nbtlib.File(
        Compound({
            "version": Int(1),
            "name": String("old"),
            "sizeX": Int(16), "sizeY": Int(16), "sizeZ": Int(16),
            "block": String("littletiles:LTColoredBlock"),
            "meta": Int(0),
            "boxes": IntArray([0, 0, 0, 16, 16, 16, 0xFF0000]),
        }),
        gzipped=True,
    ).save(path)

    model = load(path)
    assert len(model.boxes) == 1
    assert len(model.blocks) == 0
    assert model.palette == []


def test_palette_nearest_picks_the_obvious_block():
    palette = load_palette("vanilla_1710")
    idx = palette.nearest(np.array([[250, 250, 250], [10, 10, 10], [20, 20, 200]]))
    labels = [palette.labels[i] for i in idx]
    assert "white" in labels[0] or "quartz" in labels[0] or "snow" in labels[0]
    assert "black" in labels[1] or "obsidian" in labels[1] or "coal" in labels[1]
    assert "blue" in labels[2] or "lapis" in labels[2]


@pytest.mark.parametrize(
    "extra",
    [
        ["--pitch", "16"],                  # every voxel is a block, no tiles at all
        ["--pitch", "8", "--solid"],        # hybrid: blocks inside, tiles on the surface
        ["--pitch", "2"],                   # hollow shell, nothing fills a cell
    ],
)
def test_cli_convert_with_blocks(tmp_path, extra):
    """The reporting path indexes into tile statistics that are empty in block-only mode."""
    from obj2lt.cli import main

    src = Path(__file__).resolve().parent.parent.parent / "examples" / "tree.obj"
    out = tmp_path / "m.ltmodel"
    assert main(["convert", str(src), "--height", "12", "--blocks", "-o", str(out), *extra]) == 0

    model = load(out)
    assert len(model.blocks) or len(model.boxes)
    if len(model.blocks):
        assert model.palette
        assert model.blocks[:, 3].max() < len(model.palette)


@pytest.mark.parametrize("scale", [10.0, 60.0, 200.0])
def test_rasterizer_agrees_with_trimesh(scale):
    """Not bit-equality: the two differ on ~2% of cells, in both directions.

    Both sample the same surface and round to the same lattice, but trimesh reaches its
    sample points by iterated subdivision and ours writes them down directly, so samples
    sitting exactly on a cell boundary can fall either way. What matters is that the two
    describe the same surface, not that they agree on every edge case.
    """
    from obj2lt.voxelize import _shell_indices, load_mesh

    mesh = load_mesh(Path(__file__).resolve().parent.parent.parent / "examples" / "tree.obj")
    mesh.apply_scale(scale)

    reference = mesh.voxelized(pitch=1.0)
    theirs = set(map(tuple, (
        np.asarray(reference.sparse_indices) + np.round(reference.transform[:3, 3]).astype(int)
    ).tolist()))
    ours = set(map(tuple, _shell_indices(mesh, 1.0).tolist()))

    assert len(ours & theirs) / len(ours | theirs) > 0.95


def test_rasterizer_has_no_holes():
    """A hollow shell must be closed, or a voxelized wall gets see-through pinholes.

    Checked by flood-filling the bounding box from outside: if the surface is closed, the
    fill cannot reach the interior, so some non-shell cell is left unvisited.
    """
    import trimesh

    from obj2lt.voxelize import _shell_indices

    mesh = trimesh.creation.box(extents=(9.0, 7.0, 5.0))
    shell = _shell_indices(mesh, 1.0)

    low, high = shell.min(axis=0) - 1, shell.max(axis=0) + 1
    size = high - low + 1
    blocked = np.zeros(size, dtype=bool)
    blocked[tuple((shell - low).T)] = True

    seen = np.zeros(size, dtype=bool)
    stack = [(0, 0, 0)]
    seen[0, 0, 0] = True
    while stack:
        x, y, z = stack.pop()
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            n = (x + dx, y + dy, z + dz)
            if all(0 <= n[i] < size[i] for i in range(3)) and not seen[n] and not blocked[n]:
                seen[n] = True
                stack.append(n)

    assert not seen.all(), "outside reached the interior, so the shell has a hole"


def test_rasterizer_handles_meshes_subdivision_cannot():
    """trimesh gives up past 10 subdivision rounds; a triangle can be bigger than that."""
    import trimesh
    from trimesh import remesh

    from obj2lt.voxelize import _shell_indices

    # max_edge is pitch/2, so 10 rounds covers edges up to ~512; 600 needs an 11th.
    mesh = trimesh.creation.box(extents=(600.0, 600.0, 600.0))
    with pytest.raises(ValueError, match="max_iter"):
        remesh.subdivide_to_size(mesh.vertices, mesh.faces, max_edge=0.5)

    shell = _shell_indices(mesh, 1.0)
    assert len(shell) > 0


def test_preview_boxes_expands_blocks_to_cubes():
    model = LtModel(
        name="m",
        boxes=np.empty((0, 7), dtype=np.int64),
        palette=["minecraft:stone:0"],
        palette_rgb=np.array([0x7D7D7D], dtype=np.int64),
        blocks=np.array([[1, 2, 3, 0]], dtype=np.int64),
    )
    boxes = model.preview_boxes()
    assert boxes.tolist() == [[16, 32, 48, 32, 48, 64, 0x7D7D7D]]


def test_nearest_scales_to_a_modpack_palette():
    """A dumped pack palette is thousands of entries against millions of cells."""
    from obj2lt.palette import Palette

    rng = np.random.default_rng(1)
    big = Palette(
        name="big",
        keys=[f"m:b{i}:0" for i in range(4000)],
        labels=[f"b{i}" for i in range(4000)],
        rgb=(colours := rng.integers(0, 256, (4000, 3), dtype=np.uint8)),
        match=colours,
        ids=np.full(4000, 5, dtype=np.int64),
        metas=np.zeros(4000, dtype=np.int64),
    )
    colours = rng.integers(0, 256, (200_000, 3))

    # Chunking must not change the answer. Comparing against a genuinely unchunked run over all
    # 200k colours is the obvious way to say that, and is what this test used to do -- but
    # `chunk` bounds the N x P matrix in *entries*, so one shot at this size demands
    # 200,000 x 4,000 float64s plus intermediates. That measured 43 GB peak: fine on a large
    # workstation, OOM-killed on any CI runner. It is also circular, since that allocation is
    # precisely what chunking exists to avoid.
    #
    # Two bounded runs at very different chunk sizes cover the same ground -- 50k is dozens of
    # chunks, 5M is a handful, and agreement between them is what invariance means.
    many_chunks = big.nearest(colours, chunk=50_000)
    few_chunks = big.nearest(colours, chunk=5_000_000)
    assert np.array_equal(many_chunks, few_chunks)

    # The unchunked path still needs covering, so exercise it on a slice whose whole matrix is
    # ~8 M entries rather than 800 M.
    assert np.array_equal(big.nearest(colours[:2_000], chunk=10**9), many_chunks[:2_000])
    assert np.array_equal(big.nearest(colours[:10]), many_chunks[:10])


def test_match_rgb_picks_a_block_for_a_colour_it_does_not_have(tmp_path):
    import json

    olive = [105, 104, 48]
    entries = [
        {"block": "minecraft:grass", "id": 2, "meta": 0, "rgb": [80, 160, 100], "match_rgb": olive},
        {"block": "minecraft:stained_hardened_clay", "id": 159, "meta": 13, "rgb": [110, 100, 50]},
    ]
    path = tmp_path / "substitution.json"
    path.write_text(json.dumps({"name": "substitution", "entries": entries}))

    pal = load_palette(path)
    assert pal.nearest(np.array([olive]))[0] == 0
    assert pal.nearest(np.array([[110, 100, 50]]))[0] == 1


def test_nearest_is_exact_on_palette_colours():
    """Matching a palette's own colours must return that colour, though not necessarily
    that index -- several blocks share one, e.g. cracked and chiselled stone bricks."""
    from obj2lt.palette import load as load_palette

    pal = load_palette("vanilla_1710")
    picked = pal.nearest(pal.rgb)
    np.testing.assert_array_equal(pal.rgb[picked], pal.rgb)
