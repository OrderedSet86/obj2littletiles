"""Sample a colour for every voxel off the source mesh, then reduce the palette."""

from __future__ import annotations

import numpy as np
import trimesh
from PIL import Image

from .voxelize import VoxelModel

DEFAULT_COLOR = (0xFF, 0xFF, 0xFF)

WHITE = 0xFFFFFF
"""ColorUtils.WHITE is a sentinel, not a colour: LittleTileBlockColored.setColor strips
the tint back to a plain tile when it sees it, and the renderer falls through to the
block's own colorMultiplier. Emitting it would silently lose the tile's colour."""
NEAR_WHITE = 0xFEFEFE

LUT_BITS = 6
"""Resolution of the RGB->palette lookup table, per channel. 6 bits caps the lookup's
own error at 2/255, far below what dithering introduces."""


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


def sample_colors(model: VoxelModel, default: tuple[int, int, int] | None = None) -> np.ndarray:
    """Return the raw (N, 3) uint8 colour of every voxel in ``model``.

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
        return np.tile(np.array(default, dtype=np.uint8), (n, 1))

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
    return np.clip(rgb, 0, 255).astype(np.uint8)


# ================ Palette reduction ================


def quantize_levels(rgb: np.ndarray, levels: int) -> np.ndarray:
    """Snap 8-bit channels to ``levels`` evenly spaced steps."""
    if levels >= 256:
        return rgb
    if levels < 2:
        raise ValueError("quantize levels must be >= 2")
    step = 255.0 / (levels - 1)
    return (np.rint(rgb / step) * step).astype(np.uint8)


def build_palette(rgb: np.ndarray, count: int) -> np.ndarray:
    """Pick ``count`` representative colours by median cut.

    Reuses Pillow's well-tested implementation by reshaping the voxel colours into a
    one-pixel-wide image, which avoids hand-rolling k-means for no gain.
    """
    if count < 2:
        raise ValueError("--colors must be >= 2")

    image = Image.fromarray(rgb.reshape(-1, 1, 3), "RGB")
    reduced = image.quantize(colors=count, method=Image.Quantize.MEDIANCUT)
    palette = np.array(reduced.getpalette(), dtype=np.uint8).reshape(-1, 3)

    # Pillow pads the palette out to 256 entries. Keeping the unused ones would leave
    # black slots that dark voxels could snap to, so take only what the image uses.
    used = sorted({index for _count, index in reduced.getcolors(1 << 24)})
    return palette[used]


def _palette_lut(palette: np.ndarray) -> np.ndarray:
    """Map every LUT_BITS-per-channel RGB cell to its nearest palette index.

    Precomputing this turns the per-voxel nearest-colour search — the inner loop of
    dithering — into a single array index.
    """
    side = 1 << LUT_BITS
    step = 255.0 / (side - 1)

    axis = np.arange(side, dtype=np.float64) * step
    grid = np.stack(np.meshgrid(axis, axis, axis, indexing="ij"), axis=-1).reshape(-1, 3)

    # Chunked so the (cells, palette, 3) intermediate stays small.
    out = np.empty(len(grid), dtype=np.int32)
    for start in range(0, len(grid), 4096):
        chunk = grid[start : start + 4096]
        distance = ((chunk[:, None, :] - palette[None, :, :].astype(np.float64)) ** 2).sum(axis=2)
        out[start : start + 4096] = distance.argmin(axis=1)
    return out.reshape(side, side, side)


def _lut_lookup(lut: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    side = lut.shape[0]
    cell = np.clip(np.rint(np.asarray(rgb, dtype=np.float64) / 255.0 * (side - 1)), 0, side - 1).astype(np.int32)
    return lut[cell[..., 0], cell[..., 1], cell[..., 2]]


def _forward_kernel() -> list[tuple[tuple[int, int, int], float]]:
    """The half of the 26-neighbourhood that comes later in (z, y, x) scan order.

    Error is spread over all of them, weighted by inverse distance — the 3D
    generalisation of Floyd-Steinberg's forward-only diffusion. Restricting to forward
    neighbours is what makes a single pass correct: a voxel's error only ever lands on
    voxels that have not been quantized yet.
    """
    kernel: list[tuple[tuple[int, int, int], float]] = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if (dz, dy, dx) <= (0, 0, 0):
                    continue
                kernel.append(((dx, dy, dz), 1.0 / np.sqrt(dx * dx + dy * dy + dz * dz)))

    total = sum(weight for _offset, weight in kernel)
    return [(offset, weight / total) for offset, weight in kernel]


def dither(rgb: np.ndarray, indices: np.ndarray, quantizer) -> np.ndarray:
    """Floyd-Steinberg error diffusion in 3D.

    ``quantizer`` maps one accumulated (3,) float colour to its nearest representable
    (3,) uint8 colour. Taking a callable rather than a palette lets the uniform level
    grid reuse this path without materialising its levels-cubed worth of entries.

    Returns the (N, 3) uint8 colour chosen for each voxel, in the same order as
    ``indices``.
    """
    shape = tuple(indices.max(axis=0) + 1)
    kernel = _forward_kernel()

    # Dense working buffers: accumulated colour, and a slot index per voxel (-1 = empty).
    working = np.zeros((*shape, 3), dtype=np.float64)
    slot = np.full(shape, -1, dtype=np.int64)
    cells = tuple(indices.T)
    working[cells] = rgb
    slot[cells] = np.arange(len(indices))

    order = np.lexsort((indices[:, 0], indices[:, 1], indices[:, 2]))
    out = np.empty((len(indices), 3), dtype=np.uint8)
    limit_x, limit_y, limit_z = shape

    for i in order:
        x, y, z = (int(v) for v in indices[i])
        current = working[x, y, z]
        chosen = quantizer(current)
        out[i] = chosen

        error = current - chosen.astype(np.float64)
        if not error.any():
            continue

        for (dx, dy, dz), weight in kernel:
            nx, ny, nz = x + dx, y + dy, z + dz
            if not (0 <= nx < limit_x and 0 <= ny < limit_y and 0 <= nz < limit_z):
                continue
            if slot[nx, ny, nz] < 0:
                continue
            working[nx, ny, nz] += error * weight

    return out


def reduce_colors(
    rgb: np.ndarray,
    indices: np.ndarray,
    levels: int = 32,
    colors: int | None = None,
    use_dither: bool = False,
) -> np.ndarray:
    """Reduce sampled colours and pack them for the .ltmodel file.

    ``colors`` selects a median-cut palette of that many entries; otherwise channels are
    snapped to ``levels`` evenly spaced steps. Fewer distinct colours means longer
    same-colour runs, which the greedy merger turns directly into fewer tiles.

    ``dither`` trades that back: error diffusion reproduces shading and texture detail a
    flat palette would band away, but it scatters colours voxel by voxel and so defeats
    merging. Expect several times more tiles.
    """
    if colors is not None:
        palette = build_palette(rgb, colors)
        lut = _palette_lut(palette)
        if use_dither:
            reduced = dither(rgb, indices, lambda c: palette[_lut_lookup(lut, c)])
        else:
            reduced = palette[_lut_lookup(lut, rgb)]
    elif use_dither:
        step = 255.0 / (levels - 1)
        reduced = dither(
            rgb,
            indices,
            lambda c: (np.rint(np.clip(c, 0, 255) / step) * step).astype(np.uint8),
        )
    else:
        reduced = quantize_levels(rgb, levels)

    return pack_rgb(reduced)
