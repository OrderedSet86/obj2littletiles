"""Write the `.ltmesh` interchange file: a mesh cut up per block, for drawing rather than
voxelising.

Same bargain as `.ltmodel` — deliberately dumb, no renderer knowledge on this side. A flat vertex
soup grouped by the block that will emit it, and nothing about how Minecraft submits geometry.

Positions are fixed-point integers because 1.7.10's NBT has no float array: the tag set is Byte,
Short, Int, Long, Float, Double, ByteArray, String, List, Compound, IntArray, and a `List` of
`Float` costs a tag header per value. At 1/1024 of a block the quantisation error is 1/64 of a
LittleTiles unit, far below anything visible on a 90-block statue.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import nbtlib
import numpy as np
from nbtlib.tag import Compound, Int, IntArray, String

VERSION = 1

FIXED = 1024
"""Fixed-point denominator for vertex positions, in block units."""

VERT_STRIDE = 4
"""``x, y, z, rgb`` per vertex. Three consecutive vertices make a triangle."""


@dataclass
class LtMesh:
    name: str
    blocks: np.ndarray   # (B, 3) int, block coords relative to the model's minimum corner
    counts: np.ndarray   # (B,) int, triangles owned by each block
    verts: np.ndarray    # (3 * T, 4) int, fixed-point x/y/z block-LOCAL plus packed rgb
    size: tuple[int, int, int]

    @property
    def triangles(self) -> int:
        return len(self.verts) // 3


def build(sliced, name: str) -> LtMesh:
    """Turn a :class:`~obj2lt.meshslice.SlicedMesh` into the on-disk arrangement.

    Vertices are stored block-local, because that is how they are emitted: the mod translates by
    the block's own coordinates, exactly as LittleTiles does for sloped tiles. A triangle that
    hangs outside its block simply has a coordinate outside 0..1, which is fine and expected.
    """
    mesh = sliced.mesh
    tris = mesh.triangles                                        # (T, 3, 3)
    colors = np.asarray(mesh.visual.vertex_colors, dtype=np.int64)[:, :3]
    face_colors = colors[mesh.faces]                             # (T, 3, 3)

    order = sliced.order
    owner = np.repeat(sliced.blocks, sliced.counts, axis=0)      # (T, 3) block per triangle

    local = tris[order] - owner[:, None, :]
    packed = (face_colors[order][..., 0] << 16) | (face_colors[order][..., 1] << 8) \
        | face_colors[order][..., 2]

    verts = np.empty((len(order) * 3, VERT_STRIDE), dtype=np.int64)
    verts[:, :3] = np.rint(local.reshape(-1, 3) * FIXED).astype(np.int64)
    verts[:, 3] = packed.reshape(-1)

    extent = np.ceil(mesh.bounds[1]).astype(np.int64)
    return LtMesh(
        name=name,
        blocks=sliced.blocks,
        counts=sliced.counts,
        verts=verts,
        size=(int(extent[0]), int(extent[1]), int(extent[2])),
    )


def write(mesh: LtMesh, path: str | Path) -> Path:
    root = Compound(
        {
            "version": Int(VERSION),
            "name": String(mesh.name),
            "sizeX": Int(mesh.size[0]),
            "sizeY": Int(mesh.size[1]),
            "sizeZ": Int(mesh.size[2]),
            "fixed": Int(FIXED),
            "blocks": IntArray(mesh.blocks.astype(np.int32).reshape(-1).tolist()),
            "counts": IntArray(mesh.counts.astype(np.int32).tolist()),
            "verts": IntArray(mesh.verts.astype(np.int32).reshape(-1).tolist()),
        }
    )
    path = Path(path)
    nbtlib.File(root, gzipped=True, root_name="").save(str(path))
    return path
