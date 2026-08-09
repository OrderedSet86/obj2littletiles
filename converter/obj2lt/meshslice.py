"""Split a mesh across the block grid so each block can emit its own triangles.

Chunk sections are built independently and a block can only contribute geometry during its own
`renderWorldBlock`, so a model that spans many blocks has to be cut up before it can be placed.

Assignment is by triangle centroid, which is simple and lossless — every triangle is emitted
exactly once, by exactly one block. The cost is that a triangle can stick out past the block that
owns it. That only matters when it sticks out far enough to cross a *chunk section* boundary,
because then the geometry lives in one section's buffer while being visible from another, and the
frustum can cull it while it is still on screen. :func:`spill_stats` measures that directly, so
the decision to add real clipping can be made from the model rather than from first principles.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh

from . import GRID

SECTION = 16
"""Blocks per chunk section edge. Spill only matters once it crosses one of these."""


@dataclass
class SlicedMesh:
    """Triangles grouped by the block that will emit them.

    ``blocks`` is (N, 3) int block coordinates, ``starts``/``counts`` index into ``order``, which
    holds triangle indices into the scaled mesh. Kept as parallel arrays rather than a dict of
    lists because the writer streams them and the counts are wanted for statistics anyway.
    """

    mesh: trimesh.Trimesh
    blocks: np.ndarray
    starts: np.ndarray
    counts: np.ndarray
    order: np.ndarray

    @property
    def triangles(self) -> int:
        return len(self.mesh.faces)

    def triangles_of(self, i: int) -> np.ndarray:
        return self.order[self.starts[i] : self.starts[i] + self.counts[i]]


def scale_mesh(
    mesh: trimesh.Trimesh,
    *,
    height: float | None = None,
    blocks_per_unit: float | None = None,
) -> trimesh.Trimesh:
    """Scale a copy of ``mesh`` into blocks, resting its minimum corner on 0.

    Blocks, not LittleTiles' 1/16 units: the mesh has no grid to snap to, which is the entire
    point of drawing it instead of voxelising it.

    Exactly one of ``height`` and ``blocks_per_unit`` applies. ``height`` derives the scale from
    the mesh's own bounds, which is what makes a lone model easy to place. ``blocks_per_unit``
    states it outright -- the same distinction :func:`obj2lt.voxelize.voxelize` draws for scene
    mode, and the one that matters for anything meant to sit at a world's scale rather than at a
    size of its own. A model exported in metres at 1.0 blocks per unit comes out life-size, which
    is the scale a district converts at.
    """
    if (height is None) == (blocks_per_unit is None):
        raise ValueError("pass exactly one of height and blocks_per_unit")

    mesh = mesh.copy()
    if blocks_per_unit is not None:
        if blocks_per_unit <= 0:
            raise ValueError("blocks per unit must be positive")
        mesh.apply_scale(blocks_per_unit)
    else:
        extents = mesh.extents
        if extents[1] <= 0:
            raise ValueError("mesh has zero height; cannot scale to a block height")
        mesh.apply_scale(height / extents[1])

    mesh.apply_translation(-mesh.bounds[0])
    return mesh


def scale_to_height(mesh: trimesh.Trimesh, height_blocks: float) -> trimesh.Trimesh:
    """Scale a copy of ``mesh`` to the given height in blocks."""
    return scale_mesh(mesh, height=height_blocks)


def _clip_polygon(poly, axis: int, value: float):
    """Sutherland-Hodgman split of one convex polygon by an axis-aligned plane.

    Each vertex is (position, colour); both are interpolated at the crossing so a split is
    invisible. Returns (below, above), either of which may be empty.
    """
    below, above = [], []
    n = len(poly)
    for i in range(n):
        (p0, c0), (p1, c1) = poly[i], poly[(i + 1) % n]
        d0, d1 = p0[axis] - value, p1[axis] - value
        if d0 <= 0:
            below.append((p0, c0))
        if d0 >= 0:
            above.append((p0, c0))
        if (d0 < 0 < d1) or (d1 < 0 < d0):
            t = d0 / (d0 - d1)
            cut = (p0 + (p1 - p0) * t, c0 + (c1 - c0) * t)
            below.append(cut)
            above.append(cut)
    return below, above


def split_at_section_bounds(mesh: trimesh.Trimesh, section: int = SECTION) -> trimesh.Trimesh:
    """Cut every triangle that straddles a chunk-section boundary.

    Only section boundaries, not block boundaries. A triangle may stick out of the block that
    emits it without any consequence -- the block is just a handle for getting geometry into a
    buffer. What it may not do is stick out of the *section*, because sections are frustum-culled
    independently, so geometry living in the wrong one disappears while still on screen. On the
    dragon that is 6.1% of triangles; splitting only those costs far less than clipping all of
    them to the block grid.
    """
    verts = mesh.vertices
    colors = np.asarray(mesh.visual.vertex_colors, dtype=np.float64)[:, :3]
    out_v, out_c, out_f = [], [], []

    for face in mesh.faces:
        polys = [[(verts[i], colors[i]) for i in face]]
        for axis in range(3):
            lo = int(np.floor(min(verts[i][axis] for i in face) / section))
            hi = int(np.floor(max(verts[i][axis] for i in face) / section))
            for plane in range(lo + 1, hi + 1):
                value = plane * section
                nxt = []
                for poly in polys:
                    a, b = _clip_polygon(poly, axis, value)
                    if len(a) >= 3:
                        nxt.append(a)
                    if len(b) >= 3:
                        nxt.append(b)
                polys = nxt or polys
        for poly in polys:
            base = len(out_v)
            out_v.extend(p for p, _ in poly)
            out_c.extend(c for _, c in poly)
            # Fan-triangulate; the pieces are convex because the clip planes are.
            for k in range(1, len(poly) - 1):
                out_f.append((base, base + k, base + k + 1))

    split = trimesh.Trimesh(
        vertices=np.array(out_v),
        faces=np.array(out_f, dtype=np.int64),
        process=False,
    )
    split.visual = trimesh.visual.ColorVisuals(
        split, vertex_colors=np.clip(np.array(out_c), 0, 255).astype(np.uint8)
    )
    return split


def slice_mesh(
    mesh: trimesh.Trimesh,
    height_blocks: float | None = None,
    *,
    blocks_per_unit: float | None = None,
) -> SlicedMesh:
    """Scale ``mesh`` and group its triangles by the block containing each centroid.

    Takes the same either/or scale as :func:`scale_mesh`.
    """
    scaled = split_at_section_bounds(scale_mesh(mesh, height=height_blocks, blocks_per_unit=blocks_per_unit))
    centroids = scaled.triangles.mean(axis=1)
    cells = np.floor(centroids).astype(np.int64)

    # Sort once and walk contiguous runs, the same grouping the voxel path uses.
    keys = (cells[:, 0] << 42) + (cells[:, 1] << 21) + cells[:, 2]
    order = np.argsort(keys, kind="stable")
    ordered = keys[order]
    starts = np.flatnonzero(np.concatenate(([True], ordered[1:] != ordered[:-1])))
    counts = np.diff(np.concatenate((starts, [len(ordered)])))

    return SlicedMesh(
        mesh=scaled,
        blocks=cells[order[starts]],
        starts=starts,
        counts=counts,
        order=order,
    )


def spill_stats(sliced: SlicedMesh) -> dict:
    """How far triangles reach beyond the block that owns them, in blocks.

    The number that decides whether centroid assignment is good enough is
    ``crossing_section``: triangles whose reach reaches past a 16-block section boundary are the
    only ones that can be wrongly culled. Anything smaller stays inside the section that draws it.
    """
    tris = sliced.mesh.triangles
    owner = np.repeat(sliced.blocks, sliced.counts, axis=0)
    verts = tris[sliced.order]

    low = verts.min(axis=1) - owner
    high = verts.max(axis=1) - (owner + 1)
    reach = np.maximum(np.maximum(-low, high).max(axis=1), 0.0)

    # A triangle crosses a section boundary when its own extent straddles one. The upper bound is
    # half-open: a vertex lying exactly on a boundary is still inside the lower section, and
    # counting it as the next one would report every clean cut as a crossing.
    lo_section = np.floor(verts.min(axis=1) / SECTION).astype(np.int64)
    hi_section = np.maximum(np.ceil(verts.max(axis=1) / SECTION).astype(np.int64) - 1, lo_section)
    owner_section = np.floor(owner / SECTION).astype(np.int64)
    crossing = np.any((lo_section != owner_section) | (hi_section != owner_section), axis=1)

    return {
        "triangles": int(len(reach)),
        "blocks": int(len(sliced.blocks)),
        "tris_per_block_mean": float(sliced.counts.mean()),
        "tris_per_block_max": int(sliced.counts.max()),
        "reach_mean_blocks": float(reach.mean()),
        "reach_p99_blocks": float(np.percentile(reach, 99)),
        "reach_max_blocks": float(reach.max()),
        "crossing_section": int(crossing.sum()),
        "crossing_section_fraction": float(crossing.mean()),
    }
