"""The solid geometry of LittleTiles' cutout shapes.

The mod ships each shape as a unit-cube OBJ under ``assets/littletiles/models/`` and builds
it at render time with

    unit shape -> translate(-1/2) -> rotate(orientation) -> translate(+1/2)
               -> scale(size/16)  -> translate(pos/16)   -> translate(boxMin/16)
               -> clip by the tile box

Two consequences shape this module. **Rotation happens before the anisotropic scale**, so the
24 orientations are not redundant relabellings — the same shape at a different orientation is
a genuinely different family of solid, and a fitter has to search all of them. And because
the scale is applied in world axes after the rotation, the shape's *own* frame is always the
plain unit cube: every template below is size-independent, and all the anisotropy lives in
the world-to-base mapping in :func:`inside`.

Every shape in scope is at most **two half-spaces** combined with an intersection or a union,
clipped to the cube. That is the single most useful fact here: fitting geometry to these is
plane fitting, and choosing a shape is a lookup keyed on how many planes there are and
whether they meet convexly.

The forms below were derived from the shipped OBJs by convex-hull decomposition, not by
reading them off the vertices, and ``tests/test_shapes.py`` re-derives them the same way.
Note that ``trimesh.contains`` disagrees with the hull on the two-plane shapes — it is ray
casting against meshes whose faces lie exactly on the cube planes — so the hull is the oracle
and ``contains`` is not used anywhere.
"""

from __future__ import annotations

import numpy as np

from .orientations import TABLE as ORIENTATIONS

SLOPE = 0
SLOPE_TRIANGLE = 1
SLOPE_TRIANGLE_ALT = 2
SLOPE_TRIANGLE_CORNER = 3
SLOPE_OUTER_CORNER = 4
SLOPE_INNER_CORNER = 5

NAMES = {
    SLOPE: "SLOPE",
    SLOPE_TRIANGLE: "SLOPE_TRIANGLE",
    SLOPE_TRIANGLE_ALT: "SLOPE_TRIANGLE_ALT",
    SLOPE_TRIANGLE_CORNER: "SLOPE_TRIANGLE_CORNER",
    SLOPE_OUTER_CORNER: "SLOPE_OUTER_CORNER",
    SLOPE_INNER_CORNER: "SLOPE_INNER_CORNER",
}

TEMPLATE_OBJ = {
    SLOPE: "slope.obj",
    SLOPE_TRIANGLE: "slope_triangle.obj",
    SLOPE_TRIANGLE_ALT: "slope_triangle_alternate.obj",
    SLOPE_TRIANGLE_CORNER: "slope_triangle_corner.obj",
    SLOPE_OUTER_CORNER: "slope_outer.obj",
    SLOPE_INNER_CORNER: "slope_inner.obj",
}
"""Which shipped OBJ defines each shape, for the test that re-derives the forms."""

# (combining op, [(normal, offset), ...]) with each half-space read as `normal . b >= offset`
# over base coordinates b in the unit cube. Volumes are the fraction of the cube filled.
HALFSPACES = {
    #                                                                          volume
    SLOPE: ("and", (((0, -1, -1), -1),)),                                     # 1/2
    SLOPE_TRIANGLE: ("and", (((1, -1, -1), 0),)),                             # 1/6
    SLOPE_TRIANGLE_ALT: ("and", (((0, -1, -1), -1), ((-1, 0, 1), 0))),        # 1/6
    SLOPE_TRIANGLE_CORNER: ("and", (((1, -1, -1), -1),)),                     # 5/6
    SLOPE_OUTER_CORNER: ("and", (((0, -1, -1), -1), ((1, 0, -1), 0))),        # 1/3
    SLOPE_INNER_CORNER: ("or", (((1, 0, -1), 0), ((0, -1, -1), -1))),         # 2/3
}

VOLUME = {
    SLOPE: 1 / 2,
    SLOPE_TRIANGLE: 1 / 6,
    SLOPE_TRIANGLE_ALT: 1 / 6,
    SLOPE_TRIANGLE_CORNER: 5 / 6,
    SLOPE_OUTER_CORNER: 1 / 3,
    SLOPE_INNER_CORNER: 2 / 3,
}
"""Fraction of the shape's bounding extent that is solid. Independent of size, since the
scale is applied to the whole shape."""


def to_base(
    points: np.ndarray,
    rotation: np.ndarray,
    origin: np.ndarray,
    size: np.ndarray,
) -> np.ndarray:
    """World points -> the shape's own unit-cube frame.

    The inverse of the mod's build chain. ``rotation`` is row-major mapping base to world, so
    the inverse is its transpose; the divide by ``size`` is what turns a 3:1 ramp back into
    the plain 45-degree wedge the template actually is.
    """
    unit = (np.asarray(points, dtype=np.float64) - np.asarray(origin, dtype=np.float64)) / np.asarray(
        size, dtype=np.float64
    )
    return (unit - 0.5) @ np.asarray(rotation, dtype=np.float64) + 0.5


def inside(
    shape_id: int,
    rotation: np.ndarray,
    origin: np.ndarray,
    size: np.ndarray,
    points: np.ndarray,
    tolerance: float = 0.0,
) -> np.ndarray:
    """Which of ``points`` (world, LittleTiles units) fall inside the solid.

    Exact and vectorized: the whole point of carrying the shapes as half-spaces rather than
    as meshes is that this is a couple of dot products instead of a ray cast, which is what
    makes it affordable inside the fitter's accept/reject loop.

    ``tolerance`` widens every half-space, in base-frame units. Use it when classifying
    voxel *centres* against a surface that ought to pass through them.
    """
    base = to_base(points, rotation, origin, size)
    op, planes = HALFSPACES[shape_id]

    # The cube itself is part of every shape: the mod clips the template to it.
    tests = [np.all((base >= -tolerance) & (base <= 1 + tolerance), axis=1)]

    cuts = [base @ np.asarray(n, dtype=np.float64) >= d - tolerance for n, d in planes]
    combined = cuts[0]
    for cut in cuts[1:]:
        combined = combined & cut if op == "and" else combined | cut
    tests.append(combined)

    return np.logical_and.reduce(tests)


def slope_rotation(run_axis: int, falls_positive: bool, up_axis: int = 1) -> tuple[int, np.ndarray]:
    """The orientation putting a plain SLOPE's fall line along ``run_axis``.

    The base wedge is ``y + z <= 1``: full height over the face at ``z = 0`` and gone by
    ``z = 1``, unchanged along x. So the template's **z is the run** — the direction the
    surface falls — **y is up**, and **x is the ridge**. This searches the 24 rotations for
    the one sending those template axes to the world axes asked for.

    ``falls_positive`` says the surface is high at the low-coordinate end of ``run_axis``,
    which is what the template already does along +z, hence orientation 0 for
    ``run_axis=2, falls_positive=True``.
    """
    if run_axis == up_axis:
        raise ValueError("run and up axes must differ")

    want_run = np.zeros(3, dtype=np.int64)
    want_run[run_axis] = 1 if falls_positive else -1
    want_up = np.zeros(3, dtype=np.int64)
    want_up[up_axis] = 1

    for orientation, matrix in enumerate(ORIENTATIONS):
        # Column j is the world image of base axis j: 1 is y (up), 2 is z (the run).
        if np.array_equal(matrix[:, 2], want_run) and np.array_equal(matrix[:, 1], want_up):
            return orientation, matrix

    raise ValueError(f"no orientation maps the template onto run={run_axis} up={up_axis}")
