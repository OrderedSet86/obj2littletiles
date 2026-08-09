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
    # Where this model's own zero sits on the shared lattice, in whole blocks. (0, 0, 0)
    # unless `voxelize` was given a scene origin. A piece of a tiled district is still
    # indexed from its own zero, because everything downstream assumes that; this is the
    # offset the piece has to be placed at for it to land where it belongs.
    block_offset: tuple[int, int, int] = (0, 0, 0)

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


def load_parts(path) -> list[trimesh.Trimesh]:
    """Load an .obj as its separate parts, exactly as the file declares them.

    One part per ``usemtl``, because that is how trimesh splits a multi-material .obj into a
    Scene. The voxel path immediately concatenates them; the mesh path does not, because
    concatenating textured parts makes trimesh pack every texture into one atlas and rewrite
    the UVs, and sampling that atlas afterwards does not reproduce the per-part textures.
    """
    loaded = trimesh.load(path, process=False)

    if isinstance(loaded, trimesh.Scene):
        parts = [g for g in loaded.dump() if isinstance(g, trimesh.Trimesh)]
        if not parts:
            raise ValueError(f"no triangle geometry found in {path}")
        return parts
    if isinstance(loaded, trimesh.Trimesh):
        return [loaded]
    raise ValueError(f"unsupported geometry type in {path}: {type(loaded).__name__}")


def orient(
    mesh: trimesh.Trimesh,
    up: str = "y",
    rotate: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> trimesh.Trimesh:
    """Rotate a loaded mesh into Minecraft's axes, in place.

    ``rotate`` applies extra X, Y, Z degrees after the ``up`` correction — the fix for
    exports that are lying face down or facing the wrong way in model space.
    """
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


def load_mesh(
    path,
    up: str = "y",
    rotate: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> trimesh.Trimesh:
    """Load an .obj (or anything trimesh reads) as a single colour-carrying mesh."""
    parts = [_as_color_visual(part) for part in load_parts(path)]
    mesh = parts[0] if len(parts) == 1 else trimesh.util.concatenate(parts)
    return orient(mesh, up=up, rotate=rotate)


def voxelize(
    mesh: trimesh.Trimesh,
    height_blocks: float,
    pitch: int = 1,
    solid: bool = False,
    *,
    scene_origin: np.ndarray | None = None,
    blocks_per_unit: float | None = None,
    scene_clip: tuple[float, float, float, float, float, float] | None = None,
) -> VoxelModel:
    """Scale ``mesh`` to ``height_blocks`` tall and voxelize it.

    ``pitch`` is the cell size in LittleTiles units: 1 gives full 1/16-block
    resolution, 2 gives 1/8, and so on. Coarser pitches are the escape hatch for
    models that would otherwise produce an unplayable number of tiles.

    **Scene mode.** Pass ``blocks_per_unit`` and ``scene_origin`` together to voxelize one
    piece of something larger. Both defaults are what make a lone model easy -- the scale
    comes from the mesh's own height and the lattice is anchored at its own minimum corner --
    and both are exactly wrong for a district cut into pieces, because every piece then gets a
    scale and a lattice of its own. Two neighbouring pieces end up a fraction of a block out of
    step, and a wall crossing the join gets a notch in it.

    In scene mode the scale is stated outright rather than derived, and the lattice is anchored
    at ``scene_origin`` in source units, so every piece of a district shares one grid. The
    piece is still returned indexed from its own zero, since everything downstream assumes
    that; ``block_offset`` says where that zero sits, in whole blocks, and the caller places
    the piece there. Rounding the offset down to a whole block is what keeps it expressible as
    a placement at all -- a sub-block remainder could not be, so it is kept inside the piece.

    ``scene_clip`` is the half-open box, in blocks from the scene origin, that this piece owns.
    Cutting a district by triangle keeps a face whole, so a triangle lying across a cut is
    voxelized in full by whichever piece got it and spills into its neighbour -- measured at
    4.3% of cells double-claimed on a 2x2 test cut, and LittleTiles answers overlapping tiles
    by dropping them. Cut the pieces with an overlapping margin instead and clip here: the
    lattice is shared, so every cell falls in exactly one piece's half-open range, and a
    triangle that straddles is voxelized by both and kept by one.
    """
    if pitch < 1:
        raise ValueError("pitch must be >= 1")
    if (scene_origin is None) != (blocks_per_unit is None):
        raise ValueError("scene mode needs both scene_origin and blocks_per_unit")
    if scene_clip is not None and scene_origin is None:
        raise ValueError("scene_clip only means anything in scene mode")

    mesh = mesh.copy()
    extents = mesh.extents
    if extents[1] <= 0:
        raise ValueError("mesh has zero height; cannot scale to a block height")

    cells_per_block = GRID // pitch
    if GRID % pitch:
        raise ValueError(f"pitch {pitch} does not divide the {GRID}-unit block grid")

    if blocks_per_unit is None:
        target_lt = height_blocks * GRID
        if target_lt <= pitch:
            raise ValueError(f"--height {height_blocks} is smaller than one voxel at pitch {pitch}")

        # trimesh centres voxels ON a lattice anchored at the mesh minimum, so a mesh of
        # extent E yields floor(E / pitch) + 1 cells. Scaling to (target - pitch) makes the
        # cell count come out at exactly target/pitch — a 2-block model is 32 units, not 33.
        mesh.apply_scale((target_lt - pitch) / extents[1])
        mesh.apply_translation(-mesh.bounds[0])
    else:
        # Stated, not derived: two pieces of one district differ in height, so anything
        # computed from `extents` gives them different scales and they no longer tile.
        mesh.apply_scale(blocks_per_unit * GRID)
        mesh.apply_translation(-np.asarray(scene_origin, dtype=np.float64) * blocks_per_unit * GRID)

    if solid:
        grid = mesh.voxelized(pitch=float(pitch))
        shell = np.asarray(grid.sparse_indices, dtype=np.int64)
    else:
        shell = _shell_indices(mesh, float(pitch))
    if shell.size == 0:
        raise ValueError("voxelization produced no cells; try a larger --height")

    if solid:
        grid = grid.fill()
        indices = np.asarray(grid.sparse_indices, dtype=np.int64)
        centers = np.asarray(grid.indices_to_points(indices), dtype=np.float64)
    else:
        # _shell_indices works in absolute lattice coordinates, so a centre is just the
        # index scaled up -- the same points trimesh's own transform would produce.
        indices = shell
        centers = indices.astype(np.float64) * pitch

    # Knowing which voxels are interior is what makes --solid cheap: they need no colour
    # sampling, and giving them one flat colour lets the mesher collapse them into a
    # handful of big boxes instead of following the surface's colour detail inwards.
    surface = np.ones(len(indices), dtype=bool)
    if solid:
        low = np.minimum(indices.min(axis=0), shell.min(axis=0))
        span = np.maximum(indices.max(axis=0), shell.max(axis=0)) - low + 1
        surface = np.isin(_pack(indices - low, span), _pack(shell - low, span))

    # Keep only the cells this piece owns. Indices are still absolute on the shared lattice
    # here, which is the only place the comparison is meaningful.
    if scene_clip is not None:
        low = np.asarray(scene_clip[:3], dtype=np.float64) * cells_per_block
        high = np.asarray(scene_clip[3:], dtype=np.float64) * cells_per_block
        keep = np.all((indices >= low) & (indices < high), axis=1)
        if not keep.any():
            raise ValueError("scene_clip kept no cells; is the clip box in the right units?")
        indices, centers, surface = indices[keep], centers[keep], surface[keep]

    # A lone model is rebased on its own lowest voxel. A scene piece is rebased on the whole
    # block below it instead: the leftover cells inside that block have to stay part of the
    # piece, because a placement can only name a block, and dropping them would shift the
    # piece against its neighbours by exactly the amount this is here to prevent.
    if scene_origin is None:
        base = indices.min(axis=0)
        block_offset = (0, 0, 0)
    else:
        base = (indices.min(axis=0) // cells_per_block) * cells_per_block
        block_offset = tuple(int(v) for v in base // cells_per_block)

    return VoxelModel(
        indices=indices - base,
        centers=centers,
        surface=surface,
        pitch=pitch,
        mesh=mesh,
        block_offset=block_offset,
    )


def _lattice(n: int) -> np.ndarray:
    """Barycentric coordinates of the n-th uniform subdivision, (P, 3) rows summing to 1."""
    i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
    keep = (i + j) <= n
    i, j = i[keep], j[keep]
    return (np.stack([i, j, n - i - j], axis=1) / float(n)).astype(np.float64)


def _shell_indices(mesh: trimesh.Trimesh, pitch: float, budget: int = 4_000_000) -> np.ndarray:
    """Surface voxels as absolute lattice indices.

    Samples every triangle on a barycentric lattice fine enough that neighbouring samples
    are at most half a voxel apart, then marks the cells they land in. Half-voxel spacing
    is what guarantees no holes: consecutive samples cannot skip a cell.

    This replaces subdividing the mesh, which is what trimesh's voxelizer does and what
    used to run out of memory here -- a 918 k-triangle city at one voxel per metre expands
    to 168 M faces. Recursive midpoint 4-splitting *is* this lattice (k rounds give
    n = 2^k), so the same points are reachable without ever building the geometry: no face
    arrays, no edge tables, no iterating to a fixed point.

    Two things follow from dropping subdivision, beyond it being 6-8x quicker:

    - ``subdivide_to_size`` gives up with "max_iter exceeded" past 10 rounds, so a triangle
      more than ~1000 voxels across could not be voxelized at all. Here the level is
      computed directly and there is no cap.
    - Deduplication is a scatter into a bool grid rather than a lexsort over millions of
      rows, which is where most of the old runtime actually went.

    Output agrees with trimesh's voxelizer on ~98% of cells; the rest is boundary noise
    where a sample lands exactly on a cell edge, and differs in both directions.
    """
    tris = mesh.vertices[mesh.faces]
    if not len(tris):
        return np.empty((0, 3), np.int64)

    max_edge = pitch / 2.0
    edges = np.linalg.norm(tris[:, [1, 2, 0]] - tris, axis=2).max(axis=1)
    levels = np.ceil(np.log2(np.maximum(edges / max_edge, 1.0)))
    subdivisions = np.left_shift(1, np.maximum(levels, 0).astype(np.int64))

    # One bool per cell of the model's bounding box, with a margin for rounding outwards.
    low = np.floor(mesh.bounds[0] / pitch).astype(np.int64) - 1
    shape = np.ceil(mesh.bounds[1] / pitch).astype(np.int64) + 1 - low + 1
    grid = np.zeros(int(shape.prod()), dtype=bool)
    stride_y, stride_z = int(shape[1]), int(shape[2])

    for n in np.unique(subdivisions):
        bary = _lattice(int(n))
        group = tris[subdivisions == n]
        rows = max(1, budget // len(bary))
        for start in range(0, len(group), rows):
            points = np.einsum("pb,tbc->tpc", bary, group[start:start + rows]).reshape(-1, 3)
            hit = np.round(points / pitch).astype(np.int64) - low
            grid[(hit[:, 0] * stride_y + hit[:, 1]) * stride_z + hit[:, 2]] = True

    flat = np.flatnonzero(grid)
    out = np.empty((len(flat), 3), np.int64)
    out[:, 0], remainder = np.divmod(flat, stride_y * stride_z)
    out[:, 1], out[:, 2] = np.divmod(remainder, stride_z)
    return out + low


def _pack(indices: np.ndarray, span: np.ndarray) -> np.ndarray:
    """Fold 3D indices into one integer per voxel, for fast set membership."""
    return (indices[:, 0] * span[1] + indices[:, 1]) * span[2] + indices[:, 2]
