"""Read/write the .ltmodel interchange file consumed by the companion Forge mod.

Deliberately dumb: a flat box list plus a base block, and optionally a flat list of whole
vanilla blocks. All LittleTiles NBT knowledge lives on the Java side, so a LittleTiles
update can't invalidate files produced here. See docs/FORMAT.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import nbtlib
from nbtlib.tag import Compound, Int, IntArray, List, String

VERSION = 3
"""v2 adds ``palette`` and ``blocks``; v3 adds ``shapes``.

The number written is the *minimum reader* a file needs, not the writer's version: a
model with no block layer is still stamped 1, so an unchanged mod jar keeps reading
everything it could read before. Only a file that actually uses the new keys demands a
new reader.
"""

SHAPE_STRIDE = 17
"""``boxIndex, shapeId, originX/Y/Z, sizeX/Y/Z, m00..m22`` -- see docs/FORMAT.md.

The rotation is carried as a row-major 3x3 rather than as LittleTiles' own orientation id
because those ids are generation-order artefacts of a private client-package class. The mod
resolves the matrix to an id against its own table, which is what keeps LittleTiles' NBT
conventions off this side of the fence.
"""

DEFAULT_BLOCK = "littletiles:LTColoredBlock"
"""LittleTiles' own tint target. Meta 0 is the sub-block literally named "clean" —
a flat, untextured full cube that exists to be coloured (BlockLTColored.subBlocks)."""
DEFAULT_META = 0

GRID = 16
"""LittleTiles units per block."""


@dataclass
class LtModel:
    name: str
    boxes: np.ndarray  # (M, 7): minX,minY,minZ,maxX,maxY,maxZ,rgb — LittleTiles units
    block: str = DEFAULT_BLOCK
    meta: int = DEFAULT_META
    # A whole-block layer, for the parts of a model that land on the block grid anyway.
    # Orders of magnitude cheaper than tiles: one ordinary block instead of up to 4096
    # tiles, and no tile entity to tick or render.
    palette: list[str] = field(default_factory=list)   # "minecraft:wool:14"
    blocks: np.ndarray | None = None                   # (K, 4): x,y,z,paletteIndex — BLOCK units
    # The mod does not need these -- it resolves blocks by registry name -- but carrying
    # them makes the file self-describing, so `inspect` and `--preview` can draw a model
    # built with a palette that is not on this machine.
    palette_rgb: np.ndarray | None = None              # (P,) packed 0xRRGGBB
    # Sloped boxes. A box named here is carved rather than left a full cube. The shape's own
    # extent is separate from the box because one logical ramp spans many blocks while
    # costing a tile only in the cells its surface crosses -- so many rows may share one
    # (shapeId, origin, size, rotation) and differ only in which box they point at.
    shapes: np.ndarray | None = None                   # (S, SHAPE_STRIDE)

    def __post_init__(self) -> None:
        if self.blocks is None:
            self.blocks = np.empty((0, 4), dtype=np.int64)
        if self.palette_rgb is None:
            self.palette_rgb = np.empty(0, dtype=np.int64)
        if self.shapes is None:
            self.shapes = np.empty((0, SHAPE_STRIDE), dtype=np.int64)

    def preview_boxes(self) -> np.ndarray:
        """Tiles plus one full-cube box per block, for rendering the model as it will look."""
        if not len(self.blocks):
            return self.boxes
        b = self.blocks[:, :3] * GRID
        rgb = (self.palette_rgb[self.blocks[:, 3]] if len(self.palette_rgb)
               else np.full(len(self.blocks), 0x808080, dtype=np.int64))
        cubes = np.concatenate([b, b + GRID, rgb[:, None]], axis=1)
        return np.concatenate([self.boxes, cubes]) if len(self.boxes) else cubes

    @property
    def size(self) -> tuple[int, int, int]:
        """Extent in LittleTiles units, covering both layers."""
        maxima = np.zeros(3, dtype=np.int64)
        if len(self.boxes):
            maxima = np.maximum(maxima, self.boxes[:, 3:6].max(axis=0))
        if len(self.blocks):
            maxima = np.maximum(maxima, (self.blocks[:, :3].max(axis=0) + 1) * GRID)
        return tuple(int(v) for v in maxima)

    def to_nbt(self) -> Compound:
        size_x, size_y, size_z = self.size
        # The stamp is the *minimum reader*, so it tracks which optional keys are actually
        # present rather than which writer produced the file.
        version = 3 if len(self.shapes) else 2 if len(self.blocks) else 1
        root = {
            "version": Int(version),
            "name": String(self.name),
            "sizeX": Int(size_x),
            "sizeY": Int(size_y),
            "sizeZ": Int(size_z),
            "block": String(self.block),
            "meta": Int(self.meta),
            "boxes": IntArray(self.boxes.astype(np.int32).reshape(-1).tolist()),
        }
        if len(self.blocks):
            root["palette"] = List[String]([String(s) for s in self.palette])
            root["paletteRgb"] = IntArray(np.asarray(self.palette_rgb, np.int32).tolist())
            root["blocks"] = IntArray(self.blocks.astype(np.int32).reshape(-1).tolist())
        if len(self.shapes):
            root["shapes"] = IntArray(self.shapes.astype(np.int32).reshape(-1).tolist())
        return Compound(root)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        nbtlib.File(self.to_nbt(), gzipped=True).save(path)
        return path


def load(path: str | Path) -> LtModel:
    root = nbtlib.load(str(path))

    version = int(root["version"])
    if not 1 <= version <= VERSION:
        raise ValueError(f"unsupported .ltmodel version {version}, expected 1 to {VERSION}")

    flat = np.asarray(root["boxes"], dtype=np.int64)
    if flat.size % 7:
        raise ValueError(f"boxes array length {flat.size} is not a multiple of 7")

    palette = [str(s) for s in root.get("palette", [])]
    raw = np.asarray(root.get("blocks", []), dtype=np.int64)
    if raw.size % 4:
        raise ValueError(f"blocks array length {raw.size} is not a multiple of 4")
    blocks = raw.reshape(-1, 4)
    if len(blocks) and blocks[:, 3].max() >= len(palette):
        raise ValueError("blocks reference a palette index past the end of the palette")

    raw_shapes = np.asarray(root.get("shapes", []), dtype=np.int64)
    if raw_shapes.size % SHAPE_STRIDE:
        raise ValueError(f"shape array length {raw_shapes.size} is not a multiple of {SHAPE_STRIDE}")
    shapes = raw_shapes.reshape(-1, SHAPE_STRIDE)
    if len(shapes):
        boxes = flat.reshape(-1, 7)
        if shapes[:, 0].min() < 0 or shapes[:, 0].max() >= len(boxes):
            raise ValueError("a shape references a box index past the end of the box list")
        if len(np.unique(shapes[:, 0])) != len(shapes):
            raise ValueError("a box is claimed by more than one shape")

    return LtModel(
        name=str(root["name"]),
        boxes=flat.reshape(-1, 7),
        block=str(root["block"]),
        meta=int(root["meta"]),
        palette=palette,
        blocks=blocks,
        palette_rgb=np.asarray(root.get("paletteRgb", []), dtype=np.int64),
        shapes=shapes,
    )
