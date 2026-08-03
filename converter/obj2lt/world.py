"""Write a model's block layer straight into a Minecraft 1.7.10 world.

Placing a million blocks through a command means a million world edits driven from chat;
writing the region files directly means a few hundred compressed chunks and no game
running at all. For a model that is all blocks -- which is what `--pitch 16` produces --
this is the whole placement.

**Blocks only.** Tiles need LittleTiles' own tile-entity NBT, and the deliberate rule in
this project is that no LittleTiles NBT layout is written from Python (see docs/FORMAT.md),
so a model with tiles is written as far as its blocks go and the rest is reported for
`/ltimport place`.

The output is a normal save directory: `level.dat` plus `region/r.X.Z.mca`.
"""

from __future__ import annotations

import io
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import nbtlib
from nbtlib.tag import Byte, ByteArray, Compound, Int, IntArray, List, Long, String

SECTOR = 4096
CHUNK = 16
SECTION = 16
WORLD_HEIGHT = 256
MAX_BLOCK_ID = 4095
"""Anvil stores a block id as a byte plus a nibble, so this is the ceiling."""

VOID_PRESET = "3;minecraft:air;1"
"""Superflat preset for a world with nothing in it. Layer list of bare air is the
standard way to get a void world without a mod."""

FLAT_PRESET = "3;minecraft:bedrock,2*minecraft:dirt,minecraft:grass;1"
"""Classic superflat, so anything we do not write matches what the game generates."""

FLAT_LAYERS = [(7, 0), (3, 0), (3, 0), (2, 0)]
"""(id, meta) from y=0 up, matching FLAT_PRESET: bedrock, dirt, dirt, grass."""


@dataclass
class Chunk:
    cx: int
    cz: int
    biome: int = 1
    # Full-height columns; sparse sections are worked out at serialise time.
    ids: np.ndarray = field(default_factory=lambda: np.zeros((CHUNK, WORLD_HEIGHT, CHUNK), np.uint16))
    data: np.ndarray = field(default_factory=lambda: np.zeros((CHUNK, WORLD_HEIGHT, CHUNK), np.uint8))

    def to_nbt(self) -> Compound:
        sections = []
        for sy in range(WORLD_HEIGHT // SECTION):
            block = self.ids[:, sy * SECTION:(sy + 1) * SECTION, :]
            if not block.any():
                continue          # Anvil sections are sparse; an empty one is just absent
            meta = self.data[:, sy * SECTION:(sy + 1) * SECTION, :]
            flat = _yzx(block)
            section = Compound({
                "Y": Byte(sy),
                "Blocks": ByteArray((flat & 0xFF).astype(np.int8).tolist()),
                "Data": ByteArray(_nibbles(_yzx(meta))),
                "BlockLight": ByteArray([0] * (SECTION * CHUNK * CHUNK // 2)),
                # Fully lit rather than fully dark: the game relights on load because
                # LightPopulated is 0, but until it does, bright is the harmless mistake.
                "SkyLight": ByteArray([-1] * (SECTION * CHUNK * CHUNK // 2)),
            })
            # Blocks holds only the low byte. A modded pack runs well past id 255 -- GTNH
            # reaches 2964 -- and those ids need their top nibble in Add, or every one of
            # them silently becomes whatever block sits at id & 0xFF.
            if (flat > 0xFF).any():
                section["Add"] = ByteArray(_nibbles(flat >> 8))
            sections.append(section)

        solid = self.ids != 0
        heights = np.where(solid.any(axis=1), WORLD_HEIGHT - np.argmax(solid[:, ::-1, :], axis=1), 0)

        # nbtlib's File *is* the unnamed root compound, so "Level" goes straight in.
        # Wrapping it in another "" compound produces a file that round-trips through this
        # code perfectly and that Minecraft cannot read at all.
        return Compound({"Level": Compound({
            "xPos": Int(self.cx),
            "zPos": Int(self.cz),
            "LastUpdate": Long(0),
            "InhabitedTime": Long(0),
            "V": Byte(1),
            "TerrainPopulated": Byte(1),
            "LightPopulated": Byte(0),
            "Biomes": ByteArray([_signed_byte(self.biome)] * (CHUNK * CHUNK)),
            "HeightMap": IntArray(heights.T.reshape(-1).astype(np.int32).tolist()),
            "Sections": List[Compound](sections),
            "Entities": List[Compound]([]),
            "TileEntities": List[Compound]([]),
        })})


def _signed_byte(value: int) -> int:
    """Biome ids are stored in a signed byte, so a modded id past 127 wraps negative."""
    if not 0 <= value <= 255:
        raise ValueError(f"biome id {value} does not fit in a byte")
    return value - 256 if value > 127 else value


def _yzx(a: np.ndarray) -> np.ndarray:
    """(x, y, z) -> the y*256 + z*16 + x order Anvil stores a section in."""
    return a.transpose(1, 2, 0).reshape(-1)


def _nibbles(values: np.ndarray) -> list[int]:
    """Pack 4-bit values two per byte, low nibble first, as signed bytes."""
    v = values.astype(np.uint8) & 0xF
    packed = (v[0::2] | (v[1::2] << 4)).astype(np.uint8)
    return packed.astype(np.int8).tolist()


class World:
    """Accumulates blocks and writes them out as region files."""

    def __init__(self, base: str = "void", biome: int = 1):
        if base not in ("void", "flat"):
            raise ValueError("base must be 'void' or 'flat'")
        self.base = base
        # Grass, foliage and water are tinted per biome, so this decides what half the
        # build looks like. A palette entry's colour is only right for one of them.
        self.biome = biome
        self.chunks: dict[tuple[int, int], Chunk] = {}

    def _chunk(self, cx: int, cz: int) -> Chunk:
        key = (cx, cz)
        chunk = self.chunks.get(key)
        if chunk is None:
            chunk = Chunk(cx, cz, biome=self.biome)
            if self.base == "flat":
                for y, (bid, meta) in enumerate(FLAT_LAYERS):
                    chunk.ids[:, y, :] = bid
                    chunk.data[:, y, :] = meta
            self.chunks[key] = chunk
        return chunk

    def add_blocks(self, xs, ys, zs, ids, metas) -> int:
        """Set blocks at absolute world coordinates. -> number written."""
        xs, ys, zs = np.asarray(xs), np.asarray(ys), np.asarray(zs)
        ids, metas = np.asarray(ids), np.asarray(metas)

        if len(ids) and int(np.max(ids)) > MAX_BLOCK_ID:
            raise ValueError(
                f"block id {int(np.max(ids))} exceeds the {MAX_BLOCK_ID} an Anvil chunk can store")

        inside = (ys >= 0) & (ys < WORLD_HEIGHT)
        xs, ys, zs, ids, metas = xs[inside], ys[inside], zs[inside], ids[inside], metas[inside]
        if not len(xs):
            return 0

        # Group by chunk so each dense array is touched once rather than per block.
        cx, cz = xs >> 4, zs >> 4
        order = np.lexsort((cz, cx))
        xs, ys, zs, ids, metas = xs[order], ys[order], zs[order], ids[order], metas[order]
        cx, cz = cx[order], cz[order]
        starts = np.flatnonzero(np.r_[True, (cx[1:] != cx[:-1]) | (cz[1:] != cz[:-1])])

        for i, start in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(xs)
            chunk = self._chunk(int(cx[start]), int(cz[start]))
            lx, lz = xs[start:end] & 15, zs[start:end] & 15
            chunk.ids[lx, ys[start:end], lz] = ids[start:end]
            chunk.data[lx, ys[start:end], lz] = metas[start:end]
        return len(xs)

    def spawn_on_top(self) -> tuple[int, int, int]:
        """A standable spawn: above the tallest column of the most central written chunk.

        The obvious choice, the model's own corner, is the one place guaranteed to be bad
        in a void world -- it is the outside edge, so a player spawns beside the build and
        falls out of the world before seeing any of it.
        """
        if not self.chunks:
            return (0, 64, 0)
        keys = np.array(list(self.chunks))
        centre = keys.mean(axis=0)
        cx, cz = keys[np.argmin(((keys - centre) ** 2).sum(axis=1))]
        chunk = self.chunks[(int(cx), int(cz))]

        solid = chunk.ids != 0
        columns = np.argwhere(solid.any(axis=1))
        lx, lz = columns[len(columns) // 2]
        top = int(np.flatnonzero(solid[lx, :, lz])[-1])
        return (int(cx) * CHUNK + int(lx), min(top + 2, WORLD_HEIGHT - 2), int(cz) * CHUNK + int(lz))

    def save(self, directory: str | Path, name: str = "obj2lt", spawn=(0, 64, 0), fml=None) -> Path:
        directory = Path(directory)
        (directory / "region").mkdir(parents=True, exist_ok=True)
        _write_level_dat(directory, name, self.base, spawn, fml)

        regions: dict[tuple[int, int], list[Chunk]] = {}
        for chunk in self.chunks.values():
            regions.setdefault((chunk.cx >> 5, chunk.cz >> 5), []).append(chunk)
        for (rx, rz), chunks in regions.items():
            _write_region(directory / "region" / f"r.{rx}.{rz}.mca", chunks)
        return directory


def read_fml(source: str | Path):
    """Lift the FML compound out of an existing world's level.dat.

    A modded pack hands out numeric block ids at world creation and records the mapping
    here. A world written from scratch has no mapping, so the game assigns its own on load
    -- which happens to agree today, but only because the mod set has not changed. Copying
    the real one makes that a fact rather than a coincidence.
    """
    source = Path(source)
    if source.is_dir():
        source = source / "level.dat"
    root = nbtlib.load(str(source))
    # Forge writes FML as a sibling of Data at the root, not inside it.
    return root.get("FML")


def _write_level_dat(directory: Path, name: str, base: str, spawn, fml=None) -> None:
    data = Compound({
        "version": Int(19133),
        "initialized": Byte(1),
        "LevelName": String(name),
        "generatorName": String("flat"),
        "generatorVersion": Int(0),
        "generatorOptions": String(VOID_PRESET if base == "void" else FLAT_PRESET),
        "RandomSeed": Long(0),
        "MapFeatures": Byte(0),
        "LastPlayed": Long(0),
        "SizeOnDisk": Long(0),
        "allowCommands": Byte(1),
        "hardcore": Byte(0),
        "GameType": Int(1),          # creative
        "Difficulty": Byte(0),
        "DifficultyLocked": Byte(0),
        "Time": Long(0),
        "DayTime": Long(6000),       # noon, so a fresh load is not pitch dark
        "SpawnX": Int(int(spawn[0])),
        "SpawnY": Int(int(spawn[1])),
        "SpawnZ": Int(int(spawn[2])),
        "raining": Byte(0),
        "rainTime": Int(100000),
        "thundering": Byte(0),
        "thunderTime": Int(100000),
        "GameRules": Compound({"doDaylightCycle": String("false"), "doMobSpawning": String("false")}),
    })
    root = {"Data": data}
    if fml is not None:
        root["FML"] = fml      # sibling of Data, which is where Forge looks for it
    nbtlib.File(Compound(root), gzipped=True).save(directory / "level.dat")


def _write_region(path: Path, chunks: list[Chunk]) -> None:
    """One .mca: an 8 KiB header of sector pointers, then zlib chunks on sector bounds."""
    locations = bytearray(SECTOR)
    timestamps = bytearray(SECTOR)
    body = bytearray()
    sector = 2                                      # the two header sectors come first

    for chunk in chunks:
        buffer = io.BytesIO()
        nbtlib.File(chunk.to_nbt()).write(buffer)          # uncompressed NBT
        payload = zlib.compress(buffer.getvalue(), 6)
        # The length counts the compression byte as well as the payload; off by that one
        # and the game reads a truncated stream.
        frame = (len(payload) + 1).to_bytes(4, "big") + b"\x02" + payload   # 2 = zlib
        pad = (-len(frame)) % SECTOR
        count = (len(frame) + pad) // SECTOR
        if count > 255:
            raise ValueError(f"chunk {chunk.cx},{chunk.cz} needs {count} sectors, over the 255 limit")

        index = ((chunk.cx & 31) + (chunk.cz & 31) * 32) * 4
        locations[index:index + 3] = sector.to_bytes(3, "big")
        locations[index + 3] = count
        timestamps[index:index + 4] = (0).to_bytes(4, "big")

        body += frame + bytes(pad)
        sector += count

    path.write_bytes(bytes(locations) + bytes(timestamps) + bytes(body))


def place(model, world: World, origin=(0, 4, 0)) -> tuple[int, int]:
    """Add a model's block layer at ``origin``. -> (written, skipped for no numeric id)."""
    if not len(model.blocks):
        return 0, 0

    ids = np.full(len(model.palette), -1, dtype=np.int64)
    metas = np.zeros(len(model.palette), dtype=np.int64)
    # The file carries registry names; numeric ids live in the palette definition, which
    # is looked up by matching keys rather than by trusting index order.
    for candidate in _candidate_palettes():
        lookup = {k: i for i, k in enumerate(candidate.keys)}
        for i, key in enumerate(model.palette):
            j = lookup.get(key)
            if j is not None and candidate.ids[j] >= 0:
                ids[i], metas[i] = candidate.ids[j], candidate.metas[j]
        if (ids >= 0).all():
            break

    index = model.blocks[:, 3]
    known = ids[index] >= 0
    written = world.add_blocks(
        model.blocks[known, 0] + origin[0],
        model.blocks[known, 1] + origin[1],
        model.blocks[known, 2] + origin[2],
        ids[index[known]],
        metas[index[known]],
    )
    return written, int((~known).sum())


def _candidate_palettes():
    """Every palette shipped here, so a file's registry names can be given numeric ids."""
    from .palette import PALETTE_DIR
    from .palette import load as load_palette

    for path in sorted(PALETTE_DIR.glob("*.json")):
        try:
            yield load_palette(path)
        except Exception:
            continue
