"""Sample a colour for every voxel off the source mesh."""

from __future__ import annotations

import numpy as np
import trimesh

from .voxelize import VoxelModel

DEFAULT_COLOR = (0xFF, 0xFF, 0xFF)

WHITE = 0xFFFFFF
"""ColorUtils.WHITE is a sentinel, not a colour: LittleTileBlockColored.setColor strips
the tint back to a plain tile when it sees it, and the renderer falls through to the
block's own colorMultiplier. Emitting it would silently lose the tile's colour."""
NEAR_WHITE = 0xFEFEFE


def quantize(rgb: np.ndarray, levels: int) -> np.ndarray:
    """Snap 8-bit channels to ``levels`` steps.

    Fewer distinct colours means longer same-colour runs, which the greedy merger
    turns directly into fewer tiles. This is the main tile-count lever after --pitch.
    """
    if levels >= 256:
        return rgb
    if levels < 2:
        raise ValueError("quantize levels must be >= 2")
    step = 255.0 / (levels - 1)
    return (np.rint(rgb / step) * step).astype(np.uint8)


def pack_rgb(rgb: np.ndarray) -> np.ndarray:
    """Pack (N, 3) uint8 into the 0xRRGGBB ints LittleTiles' ColorUtils expects."""
    rgb = rgb.astype(np.int64)
    packed = (rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]
    packed[packed == WHITE] = NEAR_WHITE
    return packed


def _vertex_colors(mesh: trimesh.Trimesh) -> np.ndarray | None:
    visual = getattr(mesh, "visual", None)
    if visual is None or getattr(visual, "kind", None) not in ("vertex", "face"):
        return None
    try:
        return np.asarray(mesh.visual.vertex_colors, dtype=np.float64)[:, :3]
    except Exception:  # noqa: BLE001 - visual present but not resolvable to colours
        return None


def sample_colors(
    model: VoxelModel,
    levels: int = 32,
    default: tuple[int, int, int] | None = None,
) -> np.ndarray:
    """Return a packed 0xRRGGBB int per voxel of ``model``.

    Each voxel centre is projected to its nearest point on the mesh surface, then the
    hit triangle's vertex colours are barycentrically interpolated.

    ``default`` overrides the result for meshes that carry no real colour variation.
    That case is more common than it looks: trimesh hands back uniform grey
    ``ColorVisuals`` for a plain ``v x y z`` .obj, so "has colours" is not the same
    question as "has colours worth sampling". Models with actual per-vertex or textured
    colour ignore ``default``.
    """
    n = len(model.indices)
    vcolors = _vertex_colors(model.mesh)
    flat = vcolors is None or len(np.unique(vcolors, axis=0)) <= 1

    if flat:
        if default is None:
            default = tuple(vcolors[0].astype(np.uint8)) if vcolors is not None else DEFAULT_COLOR
        rgb = np.tile(np.array(default, dtype=np.uint8), (n, 1))
        return pack_rgb(quantize(rgb, levels))

    query = trimesh.proximity.ProximityQuery(model.mesh)
    closest, _distance, triangle_id = query.on_surface(model.centers)

    triangles = model.mesh.triangles[triangle_id]
    bary = trimesh.triangles.points_to_barycentric(triangles, closest)
    # Degenerate triangles yield NaN barycentrics; fall back to the first vertex.
    bad = ~np.isfinite(bary).all(axis=1)
    if bad.any():
        bary[bad] = (1.0, 0.0, 0.0)

    corner_colors = vcolors[model.mesh.faces[triangle_id]]  # (N, 3 corners, 3 channels)
    rgb = np.einsum("nc,nck->nk", bary, corner_colors)
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)

    return pack_rgb(quantize(rgb, levels))
