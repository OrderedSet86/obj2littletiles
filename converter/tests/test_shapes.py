"""The shape catalogue against the mod's own template meshes.

This is the highest-value test in the slope work. An error in a half-space form or in the
orientation table is completely silent: the converter emits a well-formed file, the mod
places it without complaint, and the result is a building with some of its roofs facing the
wrong way. Nothing downstream catches that, so it has to be caught here.

The oracle is the shipped OBJs' **convex hulls**, not ``trimesh.contains``. Ray casting is
unreliable against these particular meshes -- every one of them has faces lying exactly on
the cube planes -- and it disagrees with the hull by 2-3% of sample points on the two-plane
shapes. The hull is computed from the meshes' own vertices and is exact.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import numpy as np
import pytest
import trimesh
from scipy.spatial import ConvexHull

from obj2lt import orientations, shapes

TEMPLATE_DIR = Path(__file__).parent / "data" / "littletiles_models"

# Deliberately off every rational plane the templates use, so no sample lands on a boundary
# and turns the comparison into a tie-break contest.
LATTICE = (np.arange(21) + 0.31739) / 21.0
SAMPLES = np.array(list(itertools.product(LATTICE, LATTICE, LATTICE)))


def load_template(shape_id: int) -> trimesh.Trimesh:
    path = TEMPLATE_DIR / shapes.TEMPLATE_OBJ[shape_id]
    if not path.exists():
        pytest.skip(f"template {path.name} not vendored")
    mesh = trimesh.load(path, force="mesh", process=True)
    mesh.fix_normals()
    return mesh


def test_orientation_table_matches_littletiles_dump():
    """The checked-in table is what LittleTiles' own OrientationMapper produced."""
    dump = Path(__file__).parents[2] / "mod" / "tools" / "orientations.txt"
    rows = [[int(v) for v in line.split()] for line in dump.read_text().splitlines() if line.strip()]
    assert len(rows) == 24
    for row in rows:
        assert np.array_equal(orientations.TABLE[row[0]].reshape(-1), np.array(row[1:]))


def test_orientation_table_is_reproducible():
    """Our own enumeration of the rotations agrees with the dump, entry for entry.

    LittleTiles numbers orientations by the order a `rotateX/rotateY/rotateZ` triple loop
    first produces them, and JOML's `rotateN` post-multiplies. Composing those in the wrong
    order yields a permutation of the right table -- still 24 valid rotations, so nothing
    looks wrong until a model is placed.
    """
    assert np.array_equal(orientations.generate(), orientations.TABLE)


def test_orientations_are_proper_rotations():
    for index, matrix in enumerate(orientations.TABLE):
        assert np.array_equal(matrix @ matrix.T, np.eye(3, dtype=np.int64)), index
        assert round(float(np.linalg.det(matrix))) == 1, index
    assert len({m.tobytes() for m in orientations.TABLE}) == 24


def polytope_volume(planes: list[tuple[tuple[int, int, int], float]]) -> float:
    """Exact volume of the unit cube intersected with ``normal . x >= offset`` half-spaces.

    Enumerates candidate vertices as the intersections of every plane triple, keeps the
    feasible ones and hulls them. Exact for a convex region, and unlike sampling it has no
    bias on the diagonal planes these shapes are made of.
    """
    cube = [((1, 0, 0), 0.0), ((-1, 0, 0), -1.0), ((0, 1, 0), 0.0),
            ((0, -1, 0), -1.0), ((0, 0, 1), 0.0), ((0, 0, -1), -1.0)]
    every = [(np.array(n, dtype=float), float(d)) for n, d in cube + list(planes)]

    corners = []
    for triple in itertools.combinations(every, 3):
        matrix = np.array([n for n, _ in triple])
        if abs(np.linalg.det(matrix)) < 1e-9:
            continue
        point = np.linalg.solve(matrix, np.array([d for _, d in triple]))
        if all(point @ n >= d - 1e-9 for n, d in every):
            corners.append(point)

    if len(corners) < 4:
        return 0.0
    return float(ConvexHull(np.array(corners)).volume)


@pytest.mark.parametrize("shape_id", sorted(shapes.HALFSPACES))
def test_halfspace_form_matches_template_hull(shape_id):
    """Our half-space form and the template mesh describe the same solid.

    For the five convex shapes the hull *is* the mesh, so agreeing with the hull at every
    sample is agreeing with the mesh. SLOPE_INNER_CORNER is a union rather than an
    intersection, so it is checked through its complement -- which is convex, and whose exact
    volume has to be the cube minus the mesh.
    """
    mesh = load_template(shape_id)
    hull = ConvexHull(mesh.vertices)
    identity = np.eye(3, dtype=np.int64)
    ours = shapes.inside(shape_id, identity, np.zeros(3), np.ones(3), SAMPLES)
    op, planes = shapes.HALFSPACES[shape_id]

    if op == "and":
        assert np.isclose(mesh.volume, hull.volume, atol=1e-6), "expected a convex template"
        in_hull = np.all(SAMPLES @ hull.equations[:, :3].T + hull.equations[:, 3] <= 1e-9, axis=1)
        assert np.array_equal(ours, in_hull)
        assert np.isclose(polytope_volume(list(planes)), mesh.volume, atol=1e-9)
    else:
        # not (A or B) == (not A) and (not B): flipping each half-space gives the convex
        # piece the shape is the cube minus.
        removed = [((-n[0], -n[1], -n[2]), -d - 1e-12) for n, d in planes]
        assert np.isclose(polytope_volume(removed), 1.0 - mesh.volume, atol=1e-9)
        # The template really is non-convex, so the hull check above would not have applied.
        assert hull.volume > mesh.volume + 1e-6


@pytest.mark.parametrize("shape_id", sorted(shapes.HALFSPACES))
def test_template_vertices_are_all_inside(shape_id):
    """Every vertex of the mod's own mesh satisfies our form, and no other cube corner does.

    Independent of the hull check and of any sampling: it pins the solid by its corners.
    """
    mesh = load_template(shape_id)
    identity = np.eye(3, dtype=np.int64)

    verts = np.asarray(mesh.vertices)
    assert shapes.inside(shape_id, identity, np.zeros(3), np.ones(3), verts, tolerance=1e-9).all()

    corners = np.array(list(itertools.product((0.0, 1.0), repeat=3)))
    ours = shapes.inside(shape_id, identity, np.zeros(3), np.ones(3), corners, tolerance=1e-9)
    on_mesh = np.array([np.isclose(verts, corner, atol=1e-6).all(axis=1).any() for corner in corners])
    assert np.array_equal(ours, on_mesh)


@pytest.mark.parametrize("shape_id", sorted(shapes.HALFSPACES))
def test_declared_volume(shape_id):
    mesh = load_template(shape_id)
    assert np.isclose(mesh.volume, shapes.VOLUME[shape_id], atol=1e-6)


@pytest.mark.parametrize("orientation", range(24))
def test_rotation_preserves_volume(orientation):
    """A rotated shape fills the same fraction of its extent, at any anisotropic size.

    Catches a transposed rotation, which otherwise shows up only as a roof pointing the wrong
    way. Sampled on a lattice offset off the diagonals, so the tolerance is sampling noise
    rather than slack in the geometry.
    """
    matrix = orientations.TABLE[orientation]
    size = np.array([16, 32, 48])
    points = SAMPLES * size
    filled = shapes.inside(shapes.SLOPE, matrix, np.zeros(3), size, points).mean()
    assert np.isclose(filled, shapes.VOLUME[shapes.SLOPE], atol=0.03)


def test_slope_rotation_reproduces_the_measured_ramp():
    """The 3:1 ramp measured in game, recomputed here.

    `/ltimport verify ... strict` on `obj2lt debug-slope`'s default read back solid volumes of
    0.8333 / 0.5 / 0.1667 over the three blocks, from LittleTiles' own CSG after a server
    restart. Those are the numbers this has to reproduce, or the converter and the mod do not
    agree about what a shape record means.
    """
    orientation, matrix = shapes.slope_rotation(run_axis=2, falls_positive=True)
    assert orientation == 0

    size = np.array([16, 16, 48])
    lattice = (np.arange(40) + 0.5) / 40
    for block, expected in enumerate((5 / 6, 1 / 2, 1 / 6)):
        points = np.array([[x, y, block + z] for x in lattice for y in lattice for z in lattice]) * 16
        filled = shapes.inside(shapes.SLOPE, matrix, np.zeros(3), size, points).mean()
        assert np.isclose(filled, expected, atol=0.01), block


def test_slope_rotation_covers_every_axis_and_direction():
    seen = set()
    for run_axis in range(3):
        for up_axis in range(3):
            if up_axis == run_axis:
                continue
            for falls_positive in (True, False):
                orientation, matrix = shapes.slope_rotation(run_axis, falls_positive, up_axis)
                assert np.array_equal(matrix, orientations.TABLE[orientation])
                seen.add(orientation)
    # Six (run, up) axis pairs times two directions, all distinct rotations.
    assert len(seen) == 12
