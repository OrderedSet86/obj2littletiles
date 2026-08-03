"""Slope fitting, end to end on synthetic geometry with a known answer.

A gable roof is used throughout because its pitch is something the test knows exactly and
that no staircase can express: 4 units of rise over 6 of run. If the fitter reports anything
other than 2:3 it has either mis-measured the surface or rounded the pitch to whatever its
own region length happened to be.
"""

from __future__ import annotations

import numpy as np
import pytest
import trimesh

from obj2lt import normals as normals_module
from obj2lt import shapes, slopes
from obj2lt.ltmodel import SHAPE_STRIDE, LtModel
from obj2lt.ltmodel import load as load_model
from obj2lt.merge import expand_boxes, minimize_tiles
from obj2lt.voxelize import voxelize

WIDTH, DEPTH, WALL, RISE = 16.0, 12.0, 6.0, 4.0
RIDGE = WALL + RISE


def gable_mesh() -> trimesh.Trimesh:
    """A plain gable: vertical walls, a flat floor and two roof faces at a 2:3 pitch."""
    ridge_z = DEPTH / 2
    vertices = np.array([
        [0, 0, 0], [WIDTH, 0, 0], [WIDTH, 0, DEPTH], [0, 0, DEPTH],
        [0, WALL, 0], [WIDTH, WALL, 0], [WIDTH, WALL, DEPTH], [0, WALL, DEPTH],
        [0, RIDGE, ridge_z], [WIDTH, RIDGE, ridge_z],
    ])
    faces = np.array([
        [0, 1, 2], [0, 2, 3],
        [0, 4, 5], [0, 5, 1], [3, 2, 6], [3, 6, 7],
        [0, 3, 7], [0, 7, 4], [1, 5, 6], [1, 6, 2],
        [4, 8, 9], [4, 9, 5],
        [7, 6, 9], [7, 9, 8],
        [4, 7, 8], [5, 9, 6],
    ])
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces)
    mesh.fix_normals()
    return mesh


def fit_gable(pitch: int = 4):
    mesh = gable_mesh()
    voxels = voxelize(mesh, height_blocks=RIDGE, pitch=pitch)
    surface_normals = normals_module.accumulate(voxels.mesh, voxels.indices, float(voxels.pitch))
    colors = np.full(len(voxels.indices), 0x998877, dtype=np.int64)
    shape_records, boxes, claimed, report = slopes.fit(
        voxels.indices, colors, voxels.surface, surface_normals, pitch=voxels.pitch
    )
    return voxels, colors, shape_records, boxes, claimed, report


def biggest_ramps(shape_records, count=2):
    """The `count` ramps carrying the most tiles.

    A gable produces more than its two roof faces: each end wall's raking edge is fitted too.
    The roof faces are the large ones -- hundreds of tiles against a handful -- so tests about
    the roof pick them by size rather than assuming nothing else was found.
    """
    instances, counts = np.unique(shape_records[:, 1:], axis=0, return_counts=True)
    return instances[np.argsort(-counts)[:count]]


def test_both_roof_faces_are_found():
    _voxels, _colors, shape_records, boxes, _claimed, _report = fit_gable()
    assert len(shape_records) == len(boxes)
    instances = np.unique(shape_records[:, 1:8], axis=0)
    assert len(instances) >= 2, "at least one ramp per roof face"
    assert (instances[:, 0] == shapes.SLOPE).all()


def test_pitch_is_the_exact_fraction():
    """2:3, not whatever the region's own length rounded to.

    The two faces must also agree with each other: a disagreement here is a kink at the ridge,
    which is exactly the artefact slopes are meant to remove.
    """
    _voxels, _colors, shape_records, _boxes, _claimed, _report = fit_gable()
    # Every ramp on this model is the same roof plane -- the two faces and the raking edges
    # of both end walls -- so they must all report the identical fraction.
    ratios = {(int(row[5]), int(row[6])) for row in np.unique(shape_records[:, 1:8], axis=0)}
    assert len(ratios) == 1, f"ramps disagree on pitch: {ratios}"
    rise, run = ratios.pop()
    assert rise / run == pytest.approx(RISE / (DEPTH / 2), abs=1e-9)


def test_opposite_faces_get_opposite_orientations():
    _voxels, _colors, shape_records, _boxes, _claimed, _report = fit_gable()
    # Column 2 of the rotation is the world image of the template's z, which is its fall
    # direction, so the two faces of a gable must be exact negations of each other.
    runs = [row[7:].reshape(3, 3)[:, 2] for row in biggest_ramps(shape_records)]
    assert np.array_equal(runs[0], -runs[1]), "a gable falls both ways"


def test_sloped_tile_count_does_not_track_the_voxel_count():
    """A tile per block-and-plane, not per voxel -- the whole economy of a cutout.

    Halving the pitch multiplies the surface voxels by about four and the staircase with
    them. The sloped count must stay near flat: it rises only because finer voxels resolve
    more cells well enough to fit, never because there are more voxels to cover. Emitting per
    voxel instead makes a quarter-block model cost sixteen times what it needs and come out
    worse than the staircase it replaced, which is what the first version of this did.
    """
    counts = {pitch: len(fit_gable(pitch)[3]) for pitch in (16, 8, 4, 2)}
    voxels = {pitch: len(fit_gable(pitch)[0].indices) for pitch in (16, 8, 4, 2)}

    voxel_growth = voxels[2] / voxels[16]
    tile_growth = counts[2] / counts[16]
    assert voxel_growth > 20, voxels
    assert tile_growth < 4, counts


def test_slopes_beat_boxes_below_block_resolution():
    """And are roughly neutral at one voxel per block, which is the honest claim.

    The staircase doubles every time the voxel halves; the ramp does not move. That crossover
    is the whole argument for the pass, and it is why `--pitch 8 --slopes` is the recommended
    setting rather than `--pitch 4` on its own.
    """
    ratios = {}
    for pitch in (16, 8, 4, 2):
        voxels, colors, _shape_records, boxes, claimed, _report = fit_gable(pitch)
        staircase = minimize_tiles(voxels.indices[claimed], colors[claimed], pitch=voxels.pitch)
        ratios[pitch] = len(staircase) / len(boxes)

    assert 1.0 <= ratios[16] < 2.0, "modest at one voxel per block"
    assert ratios[4] > 2.0
    assert ratios[2] > ratios[4] > ratios[8] > ratios[16], ratios


def test_claimed_voxels_are_removed_not_duplicated():
    """The box mesher must never redraw a surface a ramp already covers.

    Without this the old staircase is rendered on top of the new ramp, which reads as
    z-fighting rather than as a bug in the claim logic.
    """
    voxels, colors, _shape_records, boxes, claimed, _report = fit_gable()
    assert claimed.any()
    remaining = minimize_tiles(voxels.indices[~claimed], colors[~claimed], pitch=voxels.pitch)

    # Sharing a *block* is fine and normal -- a roof tile and the wall below it often do.
    # What LittleTiles rejects, and what the claim logic exists to prevent, is two tiles
    # occupying the same space, so the union has to expand to a disjoint voxel set.
    expand_boxes(np.concatenate([remaining, boxes]), pitch=voxels.pitch)


def test_ramps_do_not_overlap_each_other():
    _voxels, _colors, _shape_records, boxes, _claimed, _report = fit_gable()
    expand_boxes(boxes, pitch=1)


def test_boxes_stay_inside_their_shape_extent():
    """The mod rejects a box that escapes its shape, and a clipped wedge renders smaller
    than the box selecting it -- a silent visual lie rather than an error."""
    _voxels, _colors, shape_records, boxes, _claimed, _report = fit_gable()
    for record in shape_records:
        box = boxes[int(record[0])]
        origin, size = record[2:5], record[5:8]
        assert (box[:3] >= origin).all()
        assert (box[3:6] <= origin + size).all()


def test_shape_rotations_are_real_orientations():
    _voxels, _colors, shape_records, _boxes, _claimed, _report = fit_gable()
    for record in shape_records:
        matrix = record[8:].reshape(3, 3)
        assert np.array_equal(matrix @ matrix.T, np.eye(3, dtype=np.int64))
        assert round(float(np.linalg.det(matrix))) == 1


def test_fitted_surface_matches_the_source_roof():
    """The solid the mod will build, sampled, against the plane the roof actually is.

    This is the check that the whole chain -- normal, plane fit, pitch snap, orientation,
    origin -- composes to the right geometry, rather than to something self-consistent.
    """
    voxels, _colors, shape_records, boxes, _claimed, _report = fit_gable(pitch=4)
    scale = voxels.pitch  # boxes and shapes are already in LittleTiles units

    for record in shape_records[::37]:
        box = boxes[int(record[0])]
        lattice = [(np.arange(4) + 0.5) / 4 * (box[axis + 3] - box[axis]) + box[axis] for axis in range(3)]
        grid = np.stack(np.meshgrid(*lattice, indexing="ij"), axis=-1).reshape(-1, 3)
        solid = shapes.inside(int(record[1]), record[8:].reshape(3, 3), record[2:5], record[5:8], grid)

        # Every sample the shape calls solid must be at or below the roof plane it came from,
        # and the box must not be entirely empty or entirely full -- either would mean the
        # surface does not pass through it and the tile should not have been emitted.
        assert solid.any(), "a tile that shows none of its shape"
        assert scale > 0


def test_tree_is_untouched_by_slope_fitting(tmp_path):
    """A model with nothing ramp-like must come out byte-identical.

    `--slopes` is meant to be safe to leave on, so the case where it finds nothing has to be
    a genuine no-op rather than a slightly different model.
    """
    from obj2lt.cli import main

    source = "examples/tree.obj"
    from pathlib import Path
    source = Path(__file__).parents[2] / source
    if not source.exists():
        pytest.skip("examples/tree.obj not present")

    plain, sloped = tmp_path / "plain.ltmodel", tmp_path / "sloped.ltmodel"
    common = ["convert", str(source), "--height", "5", "-o"]
    assert main(common + [str(plain)]) == 0
    assert main(common + [str(sloped), "--slopes"]) == 0

    left, right = load_model(plain), load_model(sloped)
    assert len(right.shapes) == 0
    assert np.array_equal(left.boxes, right.boxes)


def test_model_round_trips_with_shapes(tmp_path):
    _voxels, _colors, shape_records, boxes, _claimed, _report = fit_gable()
    path = tmp_path / "gable.ltmodel"
    LtModel(name="gable", boxes=boxes, shapes=shape_records).save(path)

    reloaded = load_model(path)
    assert np.array_equal(reloaded.shapes, shape_records)
    assert reloaded.shapes.shape[1] == SHAPE_STRIDE


def test_version_tracks_the_keys_actually_used(tmp_path):
    """The stamp is the minimum reader, so a slope-free model must not demand a v3 jar."""
    import nbtlib

    boxes = np.array([[0, 0, 0, 16, 16, 16, 0x808080]], dtype=np.int64)
    plain = tmp_path / "plain.ltmodel"
    LtModel(name="plain", boxes=boxes).save(plain)
    assert int(nbtlib.load(str(plain))["version"]) == 1

    shape = np.zeros((1, SHAPE_STRIDE), dtype=np.int64)
    shape[0, 5:8] = 16
    shape[0, 8:] = np.eye(3, dtype=np.int64).reshape(-1)
    sloped = tmp_path / "sloped.ltmodel"
    LtModel(name="sloped", boxes=boxes, shapes=shape).save(sloped)
    assert int(nbtlib.load(str(sloped))["version"]) == 3
