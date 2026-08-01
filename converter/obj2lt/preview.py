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


def render_view(boxes: np.ndarray, view: tuple) -> tuple[np.ndarray, np.ndarray]:
    """Rasterize one orthographic view. Returns (rgb image, occupancy mask)."""
    _name, h_axis, v_axis, d_axis, nearest_is_max = view
    size = _bounds(boxes)
    width, height = int(size[h_axis]), int(size[v_axis])

    image = np.zeros((height, width, 3), dtype=np.uint8)
    drawn = np.zeros((height, width), dtype=bool)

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

        patch = image[rows, cols]
        unpainted = ~drawn[rows, cols]
        patch[unpainted] = shaded
        image[rows, cols] = patch
        drawn[rows, cols] = True

    return image, drawn


def silhouette(boxes: np.ndarray, view: tuple) -> np.ndarray:
    """Occupancy mask of one view — what the tests compare against the source mesh."""
    return render_view(boxes, view)[1]


def render(boxes: np.ndarray, path: str | Path, target_size: int = 512) -> Path:
    """Write a single PNG containing the front / side / top views side by side."""
    panels = [render_view(boxes, view)[0] for view in VIEWS]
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
