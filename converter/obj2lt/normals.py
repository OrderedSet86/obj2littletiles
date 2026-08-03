"""Per-voxel surface orientation, sampled off the source mesh.

Voxelizing throws away the thing slope fitting needs most. At one voxel per metre a 20-degree
roof rises one voxel every 2.7 m, and recovering the pitch from occupancy alone is worth
about +-5 degrees -- worse, occupancy cannot tell a shallow roof from a stepped stone podium,
and Wuling City has both. But the *orientation* of the surface inside a voxel is still exactly
recoverable, because the mesh is right there. That is where the sub-voxel accuracy in a
fitted slope comes from: a 1/16-accurate ramp fitted to a 16/16 grid.

This rides the same barycentric lattice ``voxelize._shell_indices`` already walks, so it costs
one more pass over points that were going to be generated anyway -- no subdivision, no new
geometry, and none of the memory behaviour that made ``mesh.voxelized()`` unusable here.

Two decisions worth keeping:

**Accumulate the outer product, not the normal.** The city OBJ is baked HLOD clusters with
inconsistent winding, so one flat surface produces both ``n`` and ``-n``, which cancel. The
outer product ``n n^T`` is invariant to that flip, and its dominant eigenvector recovers the
axis regardless. Never use ``mesh.face_normals`` signs directly.

The sign is then simply not recovered, and no consumer should expect it. Occupancy looks like
it could supply one — it is how you would orient a normal on a solid — but the default
voxelization is a one-voxel-thick shell, so a surface voxel has air on both sides and the
occupancy gradient just points along the sheet. An earlier version of this did exactly that
and produced roofs grouped by a fall direction that was noise.

**Keep the coherence.** The eigenvalue ratio says whether a voxel saw one surface or several.
It is what lets the fitter refuse to guess at a corner, an ornament, or a pair of z-fighting
sheets, instead of averaging them into a plausible-looking lie.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh

from .voxelize import _lattice


@dataclass
class SurfaceNormals:
    """Per-voxel surface orientation, aligned with the voxel order it was built from."""

    normal: np.ndarray      # (N, 3) unit — an AXIS, with no meaningful sign
    """The surface's orientation, not its facing.

    There is deliberately no outward direction here. The accumulation throws the sign away on
    purpose (see the module docstring), and occupancy cannot put it back: the default
    voxelization is a one-voxel-thick shell, so a surface voxel has air on *both* sides and
    the occupancy gradient is dominated by its neighbours along the sheet. Consumers that
    need a consistent sign should fix one component's sign themselves -- `slopes` forces the
    up component positive, which is all a ramp's fall direction needs."""
    coherence: np.ndarray   # (N,) 1.0 for a clean planar patch, ~1/3 where surfaces cross
    weight: np.ndarray      # (N,) total sampled mesh area, in squared voxel units
    centroid: np.ndarray    # (N, 3) area-weighted mean sample position, in grid cells
    """Where inside the voxel the surface actually passed.

    Together with ``normal`` this is a local plane, exact to the sampling density rather than
    to the voxel size, which is what lets a ramp be fitted more precisely than the grid it is
    fitted on. Fitting to voxel centres instead would cap the accuracy at half a voxel and
    make every shallow roof come out as a staircase of the fitter's own making."""


def accumulate(
    mesh: trimesh.Trimesh,
    indices: np.ndarray,
    pitch: float,
    budget: int = 4_000_000,
) -> SurfaceNormals:
    """Sample ``mesh`` and reduce it to one orientation per voxel of ``indices``.

    ``indices`` are absolute lattice cells as ``_shell_indices`` returns them, and the output
    rows line up with them.
    """
    low = indices.min(axis=0) - 1
    span = indices.max(axis=0) - low + 2
    stride_y, stride_z = int(span[1]), int(span[2])

    # Compact cell -> row lookup. This is the same shape of allocation colorize.segment_colors
    # already makes, so it introduces no new memory ceiling at any pitch.
    slots = np.full(int(span.prod()), -1, dtype=np.int64)
    flat = ((indices[:, 0] - low[0]) * stride_y + (indices[:, 1] - low[1])) * stride_z + (indices[:, 2] - low[2])
    slots[flat] = np.arange(len(indices))

    tris = mesh.vertices[mesh.faces]
    gram = np.zeros((len(indices), 6), dtype=np.float64)   # xx, yy, zz, xy, xz, yz
    weight = np.zeros(len(indices), dtype=np.float64)
    moment = np.zeros((len(indices), 3), dtype=np.float64)

    if len(tris):
        areas = mesh.area_faces
        face_normals = np.asarray(mesh.face_normals, dtype=np.float64)

        max_edge = pitch / 2.0
        edges = np.linalg.norm(tris[:, [1, 2, 0]] - tris, axis=2).max(axis=1)
        levels = np.ceil(np.log2(np.maximum(edges / max_edge, 1.0)))
        subdivisions = np.left_shift(1, np.maximum(levels, 0).astype(np.int64))

        for n in np.unique(subdivisions):
            bary = _lattice(int(n))
            select = subdivisions == n
            group, group_normals = tris[select], face_normals[select]
            # Area per sample, so a big triangle does not out-vote a small one per point but
            # does per unit of surface -- which is the weighting a plane fit wants.
            group_weights = areas[select] / (len(bary) * pitch * pitch)

            rows = max(1, budget // len(bary))
            for start in range(0, len(group), rows):
                stop = start + rows
                points = np.einsum("pb,tbc->tpc", bary, group[start:stop]).reshape(-1, 3)
                hit = np.round(points / pitch).astype(np.int64) - low
                row = slots[(hit[:, 0] * stride_y + hit[:, 1]) * stride_z + hit[:, 2]]

                keep = row >= 0
                if not keep.any():
                    continue
                row = row[keep]

                sample_count = len(bary)
                normals = np.repeat(group_normals[start:stop], sample_count, axis=0)[keep]
                weights = np.repeat(group_weights[start:stop], sample_count)[keep]

                products = np.stack(
                    [
                        normals[:, 0] * normals[:, 0], normals[:, 1] * normals[:, 1],
                        normals[:, 2] * normals[:, 2], normals[:, 0] * normals[:, 1],
                        normals[:, 0] * normals[:, 2], normals[:, 1] * normals[:, 2],
                    ],
                    axis=1,
                ) * weights[:, None]

                for component in range(6):
                    gram[:, component] += np.bincount(row, products[:, component], minlength=len(indices))
                weight += np.bincount(row, weights, minlength=len(indices))

                cells = points[keep] / pitch
                for axis in range(3):
                    moment[:, axis] += np.bincount(row, cells[:, axis] * weights, minlength=len(indices))

    return _reduce(gram, weight, moment, indices)


def _reduce(gram: np.ndarray, weight: np.ndarray, moment: np.ndarray, indices: np.ndarray) -> SurfaceNormals:
    """Gram matrices -> unit normals plus a planarity score."""
    matrices = np.empty((len(gram), 3, 3), dtype=np.float64)
    matrices[:, 0, 0], matrices[:, 1, 1], matrices[:, 2, 2] = gram[:, 0], gram[:, 1], gram[:, 2]
    matrices[:, 0, 1] = matrices[:, 1, 0] = gram[:, 3]
    matrices[:, 0, 2] = matrices[:, 2, 0] = gram[:, 4]
    matrices[:, 1, 2] = matrices[:, 2, 1] = gram[:, 5]

    values, vectors = np.linalg.eigh(matrices)          # ascending
    normal = vectors[:, :, 2]
    total = values.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        coherence = np.where(total > 0, values[:, 2] / total, 0.0)

    # Voxels the sampler never reached keep their own centre, so downstream code can treat
    # every row as a position without special-casing.
    with np.errstate(invalid="ignore", divide="ignore"):
        centroid = np.where(weight[:, None] > 0, moment / np.maximum(weight, 1e-12)[:, None],
                            indices.astype(np.float64))

    return SurfaceNormals(normal=normal, coherence=coherence, weight=weight, centroid=centroid)
