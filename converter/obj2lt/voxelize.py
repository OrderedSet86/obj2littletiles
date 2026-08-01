"""Load an .obj and voxelize it onto the LittleTiles 1/16 grid."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh

from . import GRID


@dataclass
class VoxelModel:
    """A voxelized mesh, indexed on an integer grid.

    ``indices`` are zero-based grid cells. ``centers`` are the matching world-space
    voxel centres in LittleTiles units, used to sample colour off the source mesh.
    One grid cell spans ``pitch`` LittleTiles units along each axis.
    """

    indices: np.ndarray  # (N, 3) int
    centers: np.ndarray  # (N, 3) float, LittleTiles units
    surface: np.ndarray  # (N,) bool — False for voxels only present because of --solid
    pitch: int
    mesh: trimesh.Trimesh

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(self.indices.max(axis=0) + 1)

    @property
    def size_lt(self) -> tuple[int, int, int]:
        """Extent in LittleTiles units (1/16 block)."""
        return tuple(int(n) * self.pitch for n in self.shape)


def _as_color_visual(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Bake the mesh's visual down to vertex colours, but only as a last resort.

    Textured meshes are left alone so the colour sampler can read the texture at each
    voxel's own UV. Converting here would be lossy in a way no later step can undo: a
    2048-square texture collapses to one colour per vertex, so detail painted finer than
    the mesh is averaged away and then smeared across whole triangles. On the chubby lung
    that turned 28919 distinct texture pixels into 1086 vertex colours and wiped out the
    face entirely.
    """
    visual = getattr(mesh, "visual", None)
    if visual is None:
        return mesh
    if getattr(visual, "uv", None) is not None and getattr(visual, "material", None) is not None:
        return mesh

    if hasattr(visual, "to_color"):
        try:
            mesh.visual = visual.to_color()
        except Exception:  # noqa: BLE001 - broken/absent texture image, fall back below
            pass
    return mesh


def load_mesh(
    path,
    up: str = "y",
    rotate: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> trimesh.Trimesh:
    """Load an .obj (or anything trimesh reads) as a single colour-carrying mesh.

    ``rotate`` applies extra X, Y, Z degrees after the ``up`` correction — the fix for
    exports that are lying face down or facing the wrong way in model space.
    """
    loaded = trimesh.load(path, process=False)

    if isinstance(loaded, trimesh.Scene):
        parts = [_as_color_visual(g) for g in loaded.dump() if isinstance(g, trimesh.Trimesh)]
        if not parts:
            raise ValueError(f"no triangle geometry found in {path}")
        mesh = trimesh.util.concatenate(parts)
    elif isinstance(loaded, trimesh.Trimesh):
        mesh = _as_color_visual(loaded)
    else:
        raise ValueError(f"unsupported geometry type in {path}: {type(loaded).__name__}")

    if up == "z":
        # Blender's default .obj export is Z-up; Minecraft is Y-up.
        mesh.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
    elif up != "y":
        raise ValueError(f"--up must be 'y' or 'z', got {up!r}")

    for axis, degrees in enumerate(rotate):
        if degrees:
            direction = [0.0, 0.0, 0.0]
            direction[axis] = 1.0
            mesh.apply_transform(trimesh.transformations.rotation_matrix(np.radians(degrees), direction))

    return mesh


def voxelize(
    mesh: trimesh.Trimesh,
    height_blocks: float,
    pitch: int = 1,
    solid: bool = False,
) -> VoxelModel:
    """Scale ``mesh`` to ``height_blocks`` tall and voxelize it.

    ``pitch`` is the cell size in LittleTiles units: 1 gives full 1/16-block
    resolution, 2 gives 1/8, and so on. Coarser pitches are the escape hatch for
    models that would otherwise produce an unplayable number of tiles.
    """
    if pitch < 1:
        raise ValueError("pitch must be >= 1")

    mesh = mesh.copy()
    extents = mesh.extents
    if extents[1] <= 0:
        raise ValueError("mesh has zero height; cannot scale to a block height")

    target_lt = height_blocks * GRID
    if target_lt <= pitch:
        raise ValueError(f"--height {height_blocks} is smaller than one voxel at pitch {pitch}")

    # trimesh centres voxels ON a lattice anchored at the mesh minimum, so a mesh of
    # extent E yields floor(E / pitch) + 1 cells. Scaling to (target - pitch) makes the
    # cell count come out at exactly target/pitch — a 2-block model is 32 units, not 33.
    mesh.apply_scale((target_lt - pitch) / extents[1])
    mesh.apply_translation(-mesh.bounds[0])

    grid = mesh.voxelized(pitch=float(pitch))
    shell = np.asarray(grid.sparse_indices, dtype=np.int64)
    if shell.size == 0:
        raise ValueError("voxelization produced no cells; try a larger --height")

    if solid:
        grid = grid.fill()
        indices = np.asarray(grid.sparse_indices, dtype=np.int64)
    else:
        indices = shell

    centers = np.asarray(grid.indices_to_points(indices), dtype=np.float64)

    # Knowing which voxels are interior is what makes --solid cheap: they need no colour
    # sampling, and giving them one flat colour lets the mesher collapse them into a
    # handful of big boxes instead of following the surface's colour detail inwards.
    surface = np.ones(len(indices), dtype=bool)
    if solid:
        low = np.minimum(indices.min(axis=0), shell.min(axis=0))
        span = np.maximum(indices.max(axis=0), shell.max(axis=0)) - low + 1
        surface = np.isin(_pack(indices - low, span), _pack(shell - low, span))

    return VoxelModel(
        indices=indices - indices.min(axis=0),
        centers=centers,
        surface=surface,
        pitch=pitch,
        mesh=mesh,
    )


def _pack(indices: np.ndarray, span: np.ndarray) -> np.ndarray:
    """Fold 3D indices into one integer per voxel, for fast set membership."""
    return (indices[:, 0] * span[1] + indices[:, 1]) * span[2] + indices[:, 2]
