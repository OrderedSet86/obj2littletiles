"""Read/write the .ltmodel interchange file consumed by the companion Forge mod.

Deliberately dumb: a flat box list plus a base block. All LittleTiles NBT knowledge
lives on the Java side, so a LittleTiles update can't invalidate files produced here.
See docs/FORMAT.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import nbtlib
from nbtlib.tag import Compound, Int, IntArray, String

VERSION = 1
DEFAULT_BLOCK = "littletiles:LTColoredBlock"
"""LittleTiles' own tint target. Meta 0 is the sub-block literally named "clean" —
a flat, untextured full cube that exists to be coloured (BlockLTColored.subBlocks)."""
DEFAULT_META = 0


@dataclass
class LtModel:
    name: str
    boxes: np.ndarray  # (M, 7): minX,minY,minZ,maxX,maxY,maxZ,rgb — LittleTiles units
    block: str = DEFAULT_BLOCK
    meta: int = DEFAULT_META

    @property
    def size(self) -> tuple[int, int, int]:
        maxima = self.boxes[:, 3:6].max(axis=0)
        return tuple(int(v) for v in maxima)

    def to_nbt(self) -> Compound:
        size_x, size_y, size_z = self.size
        return Compound(
            {
                "version": Int(VERSION),
                "name": String(self.name),
                "sizeX": Int(size_x),
                "sizeY": Int(size_y),
                "sizeZ": Int(size_z),
                "block": String(self.block),
                "meta": Int(self.meta),
                "boxes": IntArray(self.boxes.astype(np.int32).reshape(-1).tolist()),
            }
        )

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        nbtlib.File(self.to_nbt(), gzipped=True).save(path)
        return path


def load(path: str | Path) -> LtModel:
    root = nbtlib.load(str(path))

    version = int(root["version"])
    if version != VERSION:
        raise ValueError(f"unsupported .ltmodel version {version}, expected {VERSION}")

    flat = np.asarray(root["boxes"], dtype=np.int64)
    if flat.size % 7:
        raise ValueError(f"boxes array length {flat.size} is not a multiple of 7")

    return LtModel(
        name=str(root["name"]),
        boxes=flat.reshape(-1, 7),
        block=str(root["block"]),
        meta=int(root["meta"]),
    )
