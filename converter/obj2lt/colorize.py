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

COLOR_BATCH = 250_000
"""Surface voxels per nearest-surface query.

The query is what sets this pipeline's peak memory, and peak memory is what decides how small
a district has to be cut before it will convert at all. trimesh keeps roughly two dozen
candidate triangles per query point, so asking for every voxel at once means a single float64
array of 24x the voxel count: an ordinary 80 m crop at --pitch 2 is 2.6 M voxels, one 1.38 GiB
allocation, and 23 GB resident for the run.

Nothing about the answer is global -- each voxel's nearest point on the mesh is independent of
every other -- so batching is byte-identical and turns the peak into a constant. 250k points
is about 130 MB of candidates, small enough to disappear next to the voxel grid itself."""


def pack_rgb(rgb: np.ndarray) -> np.ndarray:
    """Pack (N, 3) uint8 into the 0xRRGGBB ints LittleTiles' ColorUtils expects."""
    rgb = rgb.astype(np.int64)
    packed = (rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]
    packed[packed == WHITE] = NEAR_WHITE
    return packed


def _texture(mesh: trimesh.Trimesh, mode: str = "RGB") -> tuple[np.ndarray, np.ndarray] | None:
    """The mesh's texture image and per-vertex UVs, if it has both.

    ``mode`` is the Pillow mode to decode the image into. The mesh path asks for ``"RGBA"``
    because it has to cut transparent triangles out itself — the mod draws every triangle
    opaque, so an alpha-cutout material arrives as a solid slab if nobody removes it.
    """
    visual = getattr(mesh, "visual", None)
    uv = getattr(visual, "uv", None)
    material = getattr(visual, "material", None)
    if uv is None or material is None or len(uv) != len(mesh.vertices):
        return None

    image = None
    for attribute in ("image", "baseColorTexture"):
        image = getattr(material, attribute, None)
        if image is not None:
            break
    if image is None:
        return None

    return np.asarray(image.convert(mode)), np.asarray(uv, dtype=np.float64)


def sample_texture(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Nearest-neighbour texture lookup. Returns as many channels as ``image`` has.

    Nearest, not bilinear: the features that matter on a stylised model are hard-edged —
    an eyebrow, an eye outline — and filtering them would blur exactly the detail this
    path exists to keep, while inflating the distinct-colour count that drives tile count.
    """
    height, width = image.shape[:2]
    # OBJ V runs bottom-up, image rows run top-down. Wrap rather than clamp so tiled UVs
    # outside 0..1 land where the renderer would put them.
    column = np.clip(np.rint(np.mod(uv[:, 0], 1.0) * (width - 1)), 0, width - 1).astype(np.int64)
    row = np.clip(np.rint((1.0 - np.mod(uv[:, 1], 1.0)) * (height - 1)), 0, height - 1).astype(np.int64)
    return image[row, column]


def _vertex_colors(mesh: trimesh.Trimesh) -> np.ndarray | None:
    visual = getattr(mesh, "visual", None)
    if visual is None or getattr(visual, "kind", None) not in ("vertex", "face"):
        return None
    try:
        return np.asarray(mesh.visual.vertex_colors, dtype=np.float64)[:, :3]
    except Exception:  # noqa: BLE001 - visual present but not resolvable to colours
        return None


def sample_colors(model: VoxelModel, default: tuple[int, int, int] | None = None) -> np.ndarray:
    """Return the raw uint8 colour of every *surface* voxel in ``model``.

    The result has one row per ``model.surface`` voxel, in the order they appear in
    ``model.indices``. Interior voxels are skipped entirely — they are invisible, and the
    nearest-surface query is the most expensive step in the pipeline.

    Each voxel centre is projected to its nearest point on the mesh surface, then the
    hit triangle's vertex colours are barycentrically interpolated.

    ``default`` overrides the result for meshes that carry no real colour variation.
    That case is more common than it looks: trimesh hands back uniform grey
    ``ColorVisuals`` for a plain ``v x y z`` .obj, so "has colours" is not the same
    question as "has colours worth sampling". Models with actual per-vertex or textured
    colour ignore ``default``.
    """
    n = int(model.surface.sum())
    texture = _texture(model.mesh)
    vcolors = None if texture else _vertex_colors(model.mesh)

    if texture is None and (vcolors is None or len(np.unique(vcolors, axis=0)) <= 1):
        if default is None:
            default = tuple(vcolors[0].astype(np.uint8)) if vcolors is not None else DEFAULT_COLOR
        return np.tile(np.array(default, dtype=np.uint8), (n, 1))

    query = trimesh.proximity.ProximityQuery(model.mesh)
    centers = model.centers[model.surface]

    out = np.empty((len(centers), 3), dtype=np.uint8)
    for start in range(0, len(centers), COLOR_BATCH):     # see COLOR_BATCH
        stop = min(start + COLOR_BATCH, len(centers))
        closest, _distance, triangle_id = query.on_surface(centers[start:stop])

        triangles = model.mesh.triangles[triangle_id]
        bary = trimesh.triangles.points_to_barycentric(triangles, closest)
        # Degenerate triangles yield NaN barycentrics; fall back to the first vertex.
        bad = ~np.isfinite(bary).all(axis=1)
        if bad.any():
            bary[bad] = (1.0, 0.0, 0.0)

        corners = model.mesh.faces[triangle_id]  # (batch, 3 corners)

        if texture is not None:
            # Interpolate the UV, then read the texture there. Interpolating *colours* instead
            # would only ever resolve detail as fine as the mesh is dense.
            image, uv = texture
            hit_uv = np.einsum("nc,nck->nk", bary, uv[corners])
            out[start:stop] = sample_texture(image, hit_uv)
        else:
            rgb = np.einsum("nc,nck->nk", bary, vcolors[corners])
            out[start:stop] = np.clip(rgb, 0, 255).astype(np.uint8)
    return out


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
    if count < 1:
        raise ValueError("--colors must be >= 1")
    if count == 1:
        # Pillow's quantizer needs at least two entries; the mean is the answer anyway.
        return np.rint(rgb.astype(np.float64).mean(axis=0)).astype(np.uint8).reshape(1, 3)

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


def segment_colors(rgb: np.ndarray, indices: np.ndarray, tolerance: float) -> np.ndarray:
    """Flatten the colour field into large connected regions of one colour each.

    This is the single biggest lever on tile count, and it is worth understanding why.
    Merging is defeated by speckle, not by the number of distinct colours: on a textured
    surface almost every voxel differs slightly from its neighbours, so runs never form
    and the tile count approaches the voxel count. The jade dragon needs 2392 tiles in one
    flat colour but 10048 at a 24-entry palette — colour detail costs 4x more than the
    geometry does. Shrinking the palette barely helps, because the speckle just moves
    between fewer entries.

    So instead of quantizing each voxel independently, grow connected regions: seed at a
    voxel and flood outward through face neighbours, taking any whose colour is within
    ``tolerance`` (Euclidean RGB distance) of the region's running mean, then paint the
    whole region its mean colour. Regions come out large and merge well by construction,
    while real colour boundaries stop the flood and survive.
    """
    if tolerance <= 0:
        return rgb

    # int32, not int64: at 70 blocks tall this grid is ~137M cells, where the wider dtype
    # would cost an extra half gigabyte for no benefit — a voxel index cannot overflow it.
    shape = tuple(indices.max(axis=0) + 1)
    slot = np.full(shape, -1, dtype=np.int32)
    slot[tuple(indices.T)] = np.arange(len(indices), dtype=np.int32)

    values = rgb.astype(np.float64)
    out = np.empty_like(rgb)
    visited = np.zeros(len(indices), dtype=bool)
    limit_x, limit_y, limit_z = shape

    # Scan order rather than anything cleverer: it grows regions along one axis first,
    # which is exactly the shape the greedy mesher then collapses into single boxes.
    for seed in np.lexsort((indices[:, 2], indices[:, 1], indices[:, 0])):
        if visited[seed]:
            continue

        visited[seed] = True
        members = [seed]
        queue = [seed]
        total = values[seed].copy()
        count = 1

        while queue:
            current = queue.pop()
            x, y, z = (int(v) for v in indices[current])

            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                nx, ny, nz = x + dx, y + dy, z + dz
                if not (0 <= nx < limit_x and 0 <= ny < limit_y and 0 <= nz < limit_z):
                    continue

                neighbour = slot[nx, ny, nz]
                if neighbour < 0 or visited[neighbour]:
                    continue
                if np.linalg.norm(values[neighbour] - total / count) > tolerance:
                    continue

                visited[neighbour] = True
                members.append(neighbour)
                queue.append(neighbour)
                total += values[neighbour]
                count += 1

        out[members] = np.rint(total / count).astype(np.uint8)

    return out


def fill_interior(surface_colors: np.ndarray, model: VoxelModel) -> np.ndarray:
    """Expand surface-only packed colours to every voxel, flat-filling the interior.

    The interior takes the single most common surface colour. Any constant would do
    visually, since none of it is ever seen, but matching the dominant surface colour
    lets interior boxes merge straight through into the shell wherever they touch.
    """
    if model.surface.all():
        return surface_colors

    colors = np.empty(len(model.indices), dtype=np.int64)
    colors[model.surface] = surface_colors

    values, counts = np.unique(surface_colors, return_counts=True)
    colors[~model.surface] = values[counts.argmax()]
    return colors
