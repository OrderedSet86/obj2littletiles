"""Map sampled colours onto a palette of real blocks.

A palette is a JSON file of measured block colours -- see ``palettes/vanilla_1710.json``
and the generator beside it. Keeping it as data rather than a table in the source is the
point: swapping in a GTNH or modpack-specific palette is then a `--palette` away, with no
code change and no rebuild of the mod.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

PALETTE_DIR = Path(__file__).resolve().parent.parent / "palettes"
DEFAULT_PALETTE = "vanilla_1710"


@dataclass
class Palette:
    name: str
    keys: list[str]          # "minecraft:wool:14", the wire form
    labels: list[str]
    rgb: np.ndarray          # (N, 3) uint8 -- what the block looks like
    match: np.ndarray        # (N, 3) uint8 -- what a source colour must look like to pick it
    ids: np.ndarray          # (N,) numeric block id, or -1 where the palette omits it
    metas: np.ndarray        # (N,)

    def __len__(self) -> int:
        return len(self.keys)

    def nearest(self, colors: np.ndarray, chunk: int = 4_000_000) -> np.ndarray:
        """-> index into this palette for each (N, 3) RGB row.

        Distance is Thiadmer Riemersma's "redmean" approximation rather than plain
        Euclidean RGB: it costs one extra multiply and is markedly better at not
        matching, say, a warm grey roof onto blue-grey stone.

        The comparison is a full N x P matrix, which a modpack palette makes expensive --
        2 M cells against 5,000 blocks is 10 G distances. Two things keep it small: only
        *distinct* colours are ever matched (quantisation leaves far fewer than there are
        cells), and those are still processed in chunks so the matrix never exceeds
        ``chunk`` entries at once.
        """
        c = np.asarray(colors, dtype=np.float64).reshape(-1, 3)
        if not len(c):
            return np.empty(0, dtype=np.int64)

        unique, inverse = np.unique(c, axis=0, return_inverse=True)
        p = self.match.astype(np.float64)
        rows = max(1, chunk // max(1, len(p)))
        best = np.empty(len(unique), dtype=np.int64)
        for start in range(0, len(unique), rows):
            u = unique[start:start + rows]
            rbar = (u[:, None, 0] + p[None, :, 0]) * 0.5
            dr = u[:, None, 0] - p[None, :, 0]
            dg = u[:, None, 1] - p[None, :, 1]
            db = u[:, None, 2] - p[None, :, 2]
            d2 = (2 + rbar / 256) * dr**2 + 4 * dg**2 + (2 + (255 - rbar) / 256) * db**2
            best[start:start + rows] = np.argmin(d2, axis=1)
        return best[inverse]


def load(name_or_path: str | Path = DEFAULT_PALETTE) -> Palette:
    path = Path(name_or_path)
    if not path.exists():
        path = PALETTE_DIR / f"{name_or_path}.json"
    if not path.exists():
        available = ", ".join(sorted(p.stem for p in PALETTE_DIR.glob("*.json"))) or "none"
        raise FileNotFoundError(f"no palette {name_or_path!r}; available: {available}")

    doc = json.loads(path.read_text())
    entries = doc["entries"]
    if not entries:
        raise ValueError(f"palette {path} has no entries")

    return Palette(
        name=doc.get("name", path.stem),
        keys=[f"{e['block']}:{e['meta']}" for e in entries],
        labels=[e.get("label", e["block"]) for e in entries],
        rgb=np.array([e["rgb"] for e in entries], dtype=np.uint8),
        # `match_rgb` lets an entry be chosen for a colour it does not itself have. Colour
        # matching cannot know intent: a lawn baked into the source atlas samples as olive
        # (105,104,48), so grass -- which renders jade green here -- loses to a stained clay
        # that happens to be nearer. Saying "pick this when the source looks like that" is
        # honest about being a deliberate substitution, where editing `rgb` would quietly
        # corrupt the preview and every later comparison.
        match=np.array([e.get("match_rgb", e["rgb"]) for e in entries], dtype=np.uint8),
        # Numeric ids are optional: only the direct chunk writer needs them, and a palette
        # for a modded pack cannot know them without that pack's registry.
        ids=np.array([e.get("id", -1) for e in entries], dtype=np.int64),
        metas=np.array([e["meta"] for e in entries], dtype=np.int64),
    )
