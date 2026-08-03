"""Orthographic previews of a box set, so conversions can be eyeballed and tested
without ever launching Minecraft."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

# (name, horizontal axis, vertical axis, depth axis, depth is nearest-when-largest)
VIEWS = (
    ("front", 0, 1, 2, True),  # looking along -Z
    ("side", 2, 1, 0, True),  # looking along -X
    ("top", 0, 2, 1, True),  # looking down -Y
)


def _bounds(boxes: np.ndarray) -> np.ndarray:
    return boxes[:, 3:6].max(axis=0)


DEPTH_SAMPLES = 6
"""Slices through a sloped box when projecting it.

A wedge seen edge-on covers different pixels at different depths, so a single slice would
draw a triangle where the silhouette is a rectangle, or the reverse. Six is enough for a
16-unit box and cheap, since only sloped boxes take this path at all."""

SUPERSAMPLE = 4
"""Sub-pixel samples per axis when projecting a sloped box.

The preview is one pixel per LittleTiles unit, which is the same resolution as the grid the
boxes live on. A cutout is *not* on that grid -- it is a real plane -- so classifying whole
pixels renders a true ramp as a flight of 1/16-block steps and makes seamless geometry look
exactly like the staircase it replaced. Sampling 4x4 per pixel and keeping the coverage
fraction gets the edge back."""


def _slope_coverage(box: np.ndarray, shape: np.ndarray, h_axis: int, v_axis: int, d_axis: int) -> np.ndarray:
    """Per-pixel solid coverage of a sloped box's rectangle, 0..1.

    Uses `shapes.inside` -- the same predicate the fitter accepted the ramp with -- rather
    than a second, drifting idea of what the shape looks like.
    """
    from . import shapes as shape_lib

    low, high = box[:3].astype(np.int64), box[3:6].astype(np.int64)
    extent = high - low
    if (extent <= 0).any():
        return np.zeros((0, 0), dtype=np.float64)

    step = 1.0 / SUPERSAMPLE
    axis_h = np.arange(extent[h_axis] * SUPERSAMPLE) * step + step / 2
    axis_v = np.arange(extent[v_axis] * SUPERSAMPLE) * step + step / 2
    depth = (np.arange(DEPTH_SAMPLES) + 0.5) * extent[d_axis] / DEPTH_SAMPLES

    grid_h, grid_v, grid_d = np.meshgrid(axis_h, axis_v, depth, indexing="ij")
    points = np.empty((grid_h.size, 3), dtype=np.float64)
    points[:, h_axis] = grid_h.reshape(-1) + low[h_axis]
    points[:, v_axis] = grid_v.reshape(-1) + low[v_axis]
    points[:, d_axis] = grid_d.reshape(-1) + low[d_axis]

    solid = shape_lib.inside(
        int(shape[1]),
        shape[8:].reshape(3, 3),
        shape[2:5],
        shape[5:8],
        points,
    ).reshape(len(axis_h), len(axis_v), DEPTH_SAMPLES)

    # Along the view axis a pixel is covered if anything behind it is; across the pixel it is
    # covered in proportion.
    projected = solid.any(axis=2).astype(np.float64).T
    return projected.reshape(extent[v_axis], SUPERSAMPLE, extent[h_axis], SUPERSAMPLE).mean(axis=(1, 3))


def render_view(boxes: np.ndarray, view: tuple, shapes: np.ndarray | None = None
                ) -> tuple[np.ndarray, np.ndarray]:
    """Rasterize one orthographic view. Returns (rgb image, occupancy mask)."""
    _name, h_axis, v_axis, d_axis, nearest_is_max = view
    size = _bounds(boxes)
    width, height = int(size[h_axis]), int(size[v_axis])

    image = np.zeros((height, width, 3), dtype=np.uint8)
    drawn = np.zeros((height, width), dtype=bool)

    by_box = {}
    if shapes is not None and len(shapes):
        by_box = {int(row[0]): row for row in shapes}

    depth_key = boxes[:, 3 + d_axis] if nearest_is_max else -boxes[:, d_axis]
    depth_range = max(int(size[d_axis]), 1)

    for i in np.argsort(-depth_key):  # nearest first, so the first write wins
        box = boxes[i]
        h0, h1 = int(box[h_axis]), int(box[3 + h_axis])
        v0, v1 = int(box[v_axis]), int(box[3 + v_axis])
        color = int(box[6])
        rgb = np.array(
            [(color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF] if color >= 0 else [160, 160, 160],
            dtype=np.float64,
        )

        # Flip vertically: image row 0 is the top of the model.
        rows = slice(height - v1, height - v0)
        cols = slice(h0, h1)

        shade = 0.55 + 0.45 * (float(depth_key[i]) / depth_range)
        shaded = np.clip(rgb * shade, 0, 255).astype(np.uint8)

        coverage = np.ones((v1 - v0, h1 - h0), dtype=np.float64)
        if int(i) in by_box:
            coverage = _slope_coverage(box, by_box[int(i)], h_axis, v_axis, d_axis)[::-1]

        # Blend by coverage rather than filling: a sloped tile's edge crosses a pixel, and
        # rounding that to on-or-off is what makes a real plane read as steps.
        weight = (coverage * ~drawn[rows, cols])[:, :, None]
        image[rows, cols] = np.clip(
            image[rows, cols] * (1.0 - weight) + shaded * weight, 0, 255
        ).astype(np.uint8)
        drawn[rows, cols] |= coverage > 0.999

    return image, drawn


def silhouette(boxes: np.ndarray, view: tuple) -> np.ndarray:
    """Occupancy mask of one view — what the tests compare against the source mesh.

    Deliberately box-only, with no shape awareness: it is the check that catches a mirrored
    or mis-scaled model, and letting it carve away the parts a cutout removes would make it
    tolerant of exactly the under-coverage it exists to find.
    """
    return render_view(boxes, view)[1]


def render(boxes: np.ndarray, path: str | Path, target_size: int = 512,
           shapes: np.ndarray | None = None) -> Path:
    """Write a single PNG containing the front / side / top views side by side."""
    panels = [render_view(boxes, view, shapes)[0] for view in VIEWS]
    gap = 8
    height = max(p.shape[0] for p in panels)
    width = sum(p.shape[1] for p in panels) + gap * (len(panels) - 1)

    sheet = np.full((height, width, 3), 24, dtype=np.uint8)
    x = 0
    for panel in panels:
        sheet[height - panel.shape[0] : height, x : x + panel.shape[1]] = panel
        x += panel.shape[1] + gap

    image = Image.fromarray(sheet)
    scale = max(1, target_size // max(image.size))
    if scale > 1:
        image = image.resize((image.width * scale, image.height * scale), Image.NEAREST)

    path = Path(path)
    image.save(path)
    return path
