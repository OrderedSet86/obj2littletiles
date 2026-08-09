"""Bake a textured multi-material model down to a coloured triangle soup, for the mesh path.

The voxel path samples the texture at each voxel's own UV and never needs vertex colours. The
mesh path does: a `.ltmesh` stores one packed RGB per vertex and nothing else, because the mod
draws the triangles through LittleTiles' own coloured-tile renderer. So the texture has to be
resolved here, in the converter, and three things about that are easy to get wrong.

**Bake per part, before concatenating.** `trimesh.util.concatenate` on textured parts packs every
texture into one atlas and rewrites the UVs to match. Sampling that atlas is not the same as
sampling the originals -- on the character model it reproduces only 80.7% of per-vertex samples
exactly, and 1.0% of alpha values differ, which is enough to mis-cut the transparent geometry.
Baking each part against its own image first sidesteps the atlas entirely, and concatenating
`ColorVisuals` afterwards is exact.

**Sample per corner, not per vertex.** A vertex on a UV seam has two correct colours, one for each
side. Storing colour per *vertex* has to pick one and smears the seam across a triangle; the
`.ltmesh` format is a triangle soup anyway, so there is no reason to.

**Cut out transparent triangles.** The mod has no alpha path -- every triangle it draws is opaque.
An alpha-cutout material therefore arrives as a solid slab: an iris texture that is 91% transparent
becomes a disc covering the whole eye, and a sheer cloth layer becomes a wall. Dropping the
triangles whose texture is transparent is the only way to get the authored shape back.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import trimesh

from .colorize import DEFAULT_COLOR, _texture, _vertex_colors, sample_texture

DEFAULT_ALPHA = 128
"""Texture alpha below which a sample counts as transparent, on the usual 0..255 scale."""

RULES = ("corners", "centroid", "any")
"""How many of a triangle's samples must be transparent before it is dropped.

``corners`` is the conservative one: all three corners have to be transparent. ``centroid``
samples the middle instead, and ``any`` drops a triangle if a single corner is transparent.
On the character model the difference is real but not dramatic -- ``centroid`` removes about
900 more cloth triangles than ``corners`` does.
"""

MAX_SUBDIVIDE_ITER = 12
"""Bisection passes `subdivide_to_size` may take. Each halves the longest edge, so 12 is a
4096x reduction -- far past the point where the triangle budget runs out first."""


@dataclass
class PartReport:
    name: str
    faces_in: int
    faces_subdivided: int
    faces_dropped: int
    textured: bool


@dataclass
class BakeReport:
    parts: list[PartReport] = field(default_factory=list)

    @property
    def faces_in(self) -> int:
        return sum(p.faces_in for p in self.parts)

    @property
    def faces_subdivided(self) -> int:
        return sum(p.faces_subdivided for p in self.parts)

    @property
    def faces_dropped(self) -> int:
        return sum(p.faces_dropped for p in self.parts)

    @property
    def untextured(self) -> list[str]:
        return [p.name for p in self.parts if not p.textured]

    def dropped_by_part(self) -> list[tuple[str, int, int]]:
        """``(name, dropped, of)`` for the parts that lost triangles, worst first."""
        rows = [(p.name, p.faces_dropped, p.faces_subdivided) for p in self.parts if p.faces_dropped]
        return sorted(rows, key=lambda row: -row[1])


def _name(part: trimesh.Trimesh, index: int) -> str:
    metadata = getattr(part, "metadata", None) or {}
    return str(metadata.get("name") or f"part{index}")


def _barycentric(triangles: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Barycentric coordinates of ``points`` in ``triangles``, NaN-guarded.

    Degenerate triangles yield NaN; falling back to the first corner is what
    :func:`obj2lt.colorize.sample_colors` already does, and it keeps a zero-area triangle from
    poisoning a whole part with NaN UVs.
    """
    bary = trimesh.triangles.points_to_barycentric(triangles, points)
    bad = ~np.isfinite(bary).all(axis=1)
    if bad.any():
        bary[bad] = (1.0, 0.0, 0.0)
    return bary


def _subdivide(part: trimesh.Trimesh, max_edge: float):
    """Bisect until every edge is under ``max_edge``, carrying per-corner attributes across.

    Returns ``(corners, parent)``: the (T, 3, 3) corner positions of the finer mesh, and the
    index of the original face each finer triangle came from. `subdivide_to_size` takes no
    vertex attributes in trimesh 5, so UVs and colours are recovered by the caller from
    ``parent`` -- which is more accurate anyway, since it interpolates the attribute rather
    than resampling a subdivided copy of it.
    """
    vertices, faces, parent = trimesh.remesh.subdivide_to_size(
        part.vertices, part.faces, max_edge, max_iter=MAX_SUBDIVIDE_ITER, return_index=True
    )
    return vertices[faces], np.asarray(parent, dtype=np.int64)


def _interpolate(corners: np.ndarray, parent: np.ndarray, part: trimesh.Trimesh, values: np.ndarray) -> np.ndarray:
    """Sample a per-vertex attribute of ``part`` at every corner of a subdivided copy.

    ``values`` is (V, k); the result is (T, 3, k).
    """
    parent_tris = np.repeat(part.triangles[parent], 3, axis=0)          # (3T, 3 corners, 3)
    bary = _barycentric(parent_tris, corners.reshape(-1, 3))            # (3T, 3)
    parent_values = np.repeat(values[part.faces[parent]], 3, axis=0)    # (3T, 3 corners, k)
    return np.einsum("nc,nck->nk", bary, parent_values).reshape(-1, 3, values.shape[1])


def _corner_colors(part: trimesh.Trimesh, corners: np.ndarray, parent: np.ndarray | None):
    """RGBA at every triangle corner, and whether it came from a texture.

    Falls back to the part's vertex colours, then to a flat :data:`~obj2lt.colorize.DEFAULT_COLOR`,
    so an untextured part still converts rather than aborting the run.
    """
    texture = _texture(part, mode="RGBA")
    if texture is not None:
        image, uv = texture
        if parent is None:
            corner_uv = uv[part.faces]
        else:
            corner_uv = _interpolate(corners, parent, part, uv)
        rgba = sample_texture(image, corner_uv.reshape(-1, 2)).reshape(-1, 3, 4)
        return rgba.astype(np.uint8), True

    vcolors = _vertex_colors(part)
    if vcolors is None:
        rgb = np.broadcast_to(np.array(DEFAULT_COLOR, dtype=np.float64), (len(corners), 3, 3))
    elif parent is None:
        rgb = vcolors[part.faces]
    else:
        rgb = _interpolate(corners, parent, part, vcolors)

    rgba = np.empty((len(corners), 3, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[..., 3] = 255
    return rgba, False


def _keep_mask(part, corners, parent, rgba, alpha: int, rule: str) -> np.ndarray:
    """Which triangles survive the alpha cutout."""
    if rule not in RULES:
        raise ValueError(f"--alpha-rule must be one of {', '.join(RULES)}, got {rule!r}")

    if rule == "centroid":
        # The corners of a cutout triangle can both be opaque while its middle is not, which
        # is exactly how a texture-authored hole is drawn. Sample the middle instead.
        texture = _texture(part, mode="RGBA")
        if texture is None:
            return np.ones(len(corners), dtype=bool)
        image, uv = texture
        corner_uv = uv[part.faces] if parent is None else _interpolate(corners, parent, part, uv)
        middle = sample_texture(image, corner_uv.mean(axis=1))
        return middle[:, 3] >= alpha

    below = rgba[..., 3] < alpha
    return ~below.all(axis=1) if rule == "corners" else ~below.any(axis=1)


def bake(
    parts: list[trimesh.Trimesh],
    *,
    blocks_per_unit: float,
    subdivide: float = 0.0,
    alpha: int = DEFAULT_ALPHA,
    rule: str = "corners",
    double_sided: bool = False,
) -> tuple[trimesh.Trimesh, BakeReport]:
    """Bake ``parts`` into one exploded, vertex-coloured mesh.

    ``blocks_per_unit`` is the scale the model will be placed at, and exists only so
    ``subdivide`` can be stated in blocks -- the size the viewer actually sees -- while the
    subdivision itself happens in source units, before any scaling.

    ``subdivide`` is the longest edge to allow, in post-scale blocks; 0 disables it. It buys
    texture detail finer than the mesh is dense, which is the one thing per-vertex colour
    cannot represent, and costs triangles roughly with the square of the reduction.

    ``alpha`` and ``rule`` control the cutout; ``alpha <= 0`` disables it. On a model whose
    textures have no alpha channel Pillow reports 255 everywhere and nothing is dropped.
    """
    if not parts:
        raise ValueError("no parts to bake")
    if blocks_per_unit <= 0:
        raise ValueError("blocks_per_unit must be positive")

    max_edge = subdivide / blocks_per_unit if subdivide > 0 else 0.0
    report = BakeReport()
    baked = []

    for index, part in enumerate(parts):
        faces_in = len(part.faces)
        if faces_in == 0:
            continue

        if max_edge > 0:
            corners, parent = _subdivide(part, max_edge)
        else:
            corners, parent = part.triangles, None

        rgba, textured = _corner_colors(part, corners, parent)
        faces_subdivided = len(corners)

        dropped = 0
        if alpha > 0:
            keep = _keep_mask(part, corners, parent, rgba, alpha, rule)
            corners, rgba = corners[keep], rgba[keep]
            dropped = faces_subdivided - len(corners)

        report.parts.append(
            PartReport(
                name=_name(part, index),
                faces_in=faces_in,
                faces_subdivided=faces_subdivided,
                faces_dropped=dropped,
                textured=textured,
            )
        )
        if len(corners) == 0:
            continue

        # Explode to a soup: every corner is its own vertex, so a UV seam keeps both of its
        # colours. This is the shape `meshslice.split_at_section_bounds` produces anyway.
        vertices = corners.reshape(-1, 3)
        faces = np.arange(len(vertices), dtype=np.int64).reshape(-1, 3)
        colors = rgba.reshape(-1, 4)

        if double_sided:
            faces = np.vstack((faces, faces[:, ::-1]))

        soup = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        soup.visual = trimesh.visual.ColorVisuals(soup, vertex_colors=colors)
        baked.append(soup)

    if not baked:
        raise ValueError("every triangle was cut away; try a lower --alpha-cutout")

    mesh = baked[0] if len(baked) == 1 else trimesh.util.concatenate(baked)
    return mesh, report
