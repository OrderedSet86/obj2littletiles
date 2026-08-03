"""Direct chunk writing: does a block put at (x, y, z) come back out of the region file?

Nothing here trusts the writer's own reporting. Each test re-reads the .mca the way
Minecraft does -- sector table, zlib frame, NBT -- and indexes the raw section arrays.
"""

import io
import zlib
from pathlib import Path

import nbtlib
import numpy as np
import pytest

from obj2lt.ltmodel import LtModel
from obj2lt.world import SECTOR, World, place


def read_chunk(directory: Path, cx: int, cz: int):
    """Pull one chunk's Level compound back out of the region file, the game's way."""
    path = directory / "region" / f"r.{cx >> 5}.{cz >> 5}.mca"
    raw = path.read_bytes()

    index = ((cx & 31) + (cz & 31) * 32) * 4
    offset = int.from_bytes(raw[index:index + 3], "big")
    count = raw[index + 3]
    assert offset >= 2, "chunk not present, or pointing into the header"
    assert count > 0

    start = offset * SECTOR
    length = int.from_bytes(raw[start:start + 4], "big")
    assert raw[start + 4] == 2, "expected zlib compression"
    payload = zlib.decompress(raw[start + 5:start + 4 + length])
    return nbtlib.File.parse(io.BytesIO(payload))["Level"]


def _nibble(packed, i):
    byte = int(np.asarray(packed, dtype=np.int64)[i // 2]) & 0xFF
    return (byte >> 4) if i % 2 else (byte & 0xF)


def block_at(level, x: int, y: int, z: int):
    """-> (id, meta) at chunk-local x, z and absolute y, honouring the Add nibble."""
    for section in level["Sections"]:
        if int(section["Y"]) != y // 16:
            continue
        i = (y % 16) * 256 + z * 16 + x
        block_id = int(np.asarray(section["Blocks"], dtype=np.int64)[i]) & 0xFF
        if "Add" in section:
            block_id |= _nibble(section["Add"], i) << 8
        return block_id, _nibble(section["Data"], i)
    return 0, 0


def _model(blocks, palette=("minecraft:wool:14",)):
    return LtModel(
        name="t",
        boxes=np.empty((0, 7), dtype=np.int64),
        palette=list(palette),
        palette_rgb=np.zeros(len(palette), dtype=np.int64),
        blocks=np.array(blocks, dtype=np.int64),
    )


def test_block_lands_where_it_was_put(tmp_path):
    world = World(base="void")
    written, skipped = place(_model([[0, 0, 0, 0]]), world, origin=(5, 70, 9))
    assert (written, skipped) == (1, 0)
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    assert block_at(level, 5, 70, 9) == (35, 14)          # wool, meta 14 = red
    assert block_at(level, 6, 70, 9) == (0, 0)            # and nothing next to it


def test_negative_coordinates_reach_the_right_region(tmp_path):
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(-40, 70, -33))
    world.save(tmp_path)

    assert (tmp_path / "region" / "r.-1.-1.mca").is_file()
    level = read_chunk(tmp_path, -40 >> 4, -33 >> 4)
    assert int(level["xPos"]) == -3 and int(level["zPos"]) == -3
    assert block_at(level, -40 & 15, 70, -33 & 15) == (35, 14)


def test_metadata_packs_into_both_nibbles(tmp_path):
    """Two blocks in adjacent cells share one Data byte; the low/high split must hold."""
    palette = ["minecraft:wool:1", "minecraft:wool:2"]
    world = World(base="void")
    place(_model([[0, 0, 0, 0], [1, 0, 0, 1]], palette), world, origin=(0, 64, 0))
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    assert block_at(level, 0, 64, 0) == (35, 1)
    assert block_at(level, 1, 64, 0) == (35, 2)


def test_flat_base_lays_the_superflat_layers(tmp_path):
    world = World(base="flat")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    assert block_at(level, 3, 0, 3)[0] == 7               # bedrock
    assert block_at(level, 3, 1, 3)[0] == 3               # dirt
    assert block_at(level, 3, 3, 3)[0] == 2               # grass
    assert block_at(level, 3, 4, 3)[0] == 0               # and air above it


def test_void_base_leaves_everything_else_empty(tmp_path):
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)
    level = read_chunk(tmp_path, 0, 0)
    assert block_at(level, 3, 0, 3) == (0, 0)
    # Only the one section that holds the block is stored.
    assert [int(s["Y"]) for s in level["Sections"]] == [4]


def test_heightmap_tracks_the_tallest_column(tmp_path):
    world = World(base="void")
    place(_model([[0, 0, 0, 0], [0, 20, 0, 0]]), world, origin=(2, 64, 3))
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    heights = np.asarray(level["HeightMap"], dtype=np.int64).reshape(16, 16)   # z-major
    assert heights[3, 2] == 85                            # 64 + 20 + 1
    assert heights[0, 0] == 0


def test_out_of_range_y_is_dropped_not_wrapped(tmp_path):
    world = World(base="void")
    written, _ = place(_model([[0, 0, 0, 0], [0, 300, 0, 0]]), world, origin=(0, 0, 0))
    assert written == 1


def test_root_compound_is_not_double_wrapped(tmp_path):
    """The shape Minecraft actually reads, checked against a real save's layout.

    nbtlib's File already *is* the unnamed root compound. Wrapping the payload in another
    "" compound produces files that round-trip through this module perfectly and that the
    game silently refuses to load, so asserting the round trip is not enough -- these
    assert the absolute key path, which is what a real level.dat and chunk have.
    """
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    assert list(nbtlib.load(str(tmp_path / "level.dat"))) == ["Data"]

    raw = (tmp_path / "region" / "r.0.0.mca").read_bytes()
    start = int.from_bytes(raw[0:3], "big") * SECTOR
    length = int.from_bytes(raw[start:start + 4], "big")
    payload = zlib.decompress(raw[start + 5:start + 4 + length])
    assert list(nbtlib.File.parse(io.BytesIO(payload))) == ["Level"]


def test_chunk_has_the_keys_a_real_one_does(tmp_path):
    """Key set taken from a chunk Minecraft 1.7.10 generated itself."""
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    assert {"Biomes", "Entities", "HeightMap", "InhabitedTime", "LastUpdate",
            "LightPopulated", "Sections", "TerrainPopulated", "TileEntities",
            "V", "xPos", "zPos"} <= set(level)
    assert set(level["Sections"][0]) == {"BlockLight", "Blocks", "Data", "SkyLight", "Y"}
    assert len(level["Sections"][0]["Blocks"]) == 4096
    assert len(level["Sections"][0]["Data"]) == 2048
    assert len(level["HeightMap"]) == 256 and len(level["Biomes"]) == 256


def test_world_is_creative_with_cheats(tmp_path):
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    data = nbtlib.load(str(tmp_path / "level.dat"))["Data"]
    assert int(data["GameType"]) == 1        # 1 = creative
    assert int(data["allowCommands"]) == 1
    assert int(data["hardcore"]) == 0


def test_level_dat_is_readable_and_declares_the_generator(tmp_path):
    world = World(base="void")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path, name="city", spawn=(1, 66, 2))

    data = nbtlib.load(str(tmp_path / "level.dat"))["Data"]
    assert str(data["LevelName"]) == "city"
    assert int(data["version"]) == 19133
    assert str(data["generatorName"]) == "flat"
    assert str(data["generatorOptions"]) == "3;minecraft:air;1"
    assert (int(data["SpawnX"]), int(data["SpawnY"]), int(data["SpawnZ"])) == (1, 66, 2)


def test_unknown_palette_entry_is_skipped_and_counted(tmp_path):
    world = World(base="void")
    written, skipped = place(_model([[0, 0, 0, 0]], ["notamod:nosuchblock:0"]), world)
    assert (written, skipped) == (0, 1)


def test_many_chunks_get_distinct_sector_allocations(tmp_path):
    """A model wider than one chunk must not overwrite its own sectors."""
    blocks = [[x, 0, z, 0] for x in range(0, 64, 16) for z in range(0, 64, 16)]
    world = World(base="void")
    place(_model(blocks), world, origin=(0, 64, 0))
    world.save(tmp_path)

    for x in range(0, 64, 16):
        for z in range(0, 64, 16):
            level = read_chunk(tmp_path, x >> 4, z >> 4)
            assert block_at(level, 0, 64, 0) == (35, 14)


def test_cli_world_end_to_end(tmp_path):
    from obj2lt.cli import main

    src = Path(__file__).resolve().parent.parent.parent / "examples" / "tree.obj"
    model = tmp_path / "tree.ltmodel"
    assert main(["convert", str(src), "--height", "12", "--pitch", "16", "--blocks",
                 "-o", str(model)]) == 0
    out = tmp_path / "save"
    assert main(["world", str(model), "-o", str(out), "--at", "0", "64", "0"]) == 0
    assert (out / "level.dat").is_file()
    assert list((out / "region").glob("*.mca"))


def test_fml_registry_is_carried_across(tmp_path):
    """A modded pack's block ids only mean anything alongside its own registry."""
    from nbtlib.tag import Compound, Int, List, String

    from obj2lt.world import read_fml

    donor = tmp_path / "donor"
    donor.mkdir()
    fml = Compound({"ItemData": List[Compound]([Compound({"K": String("mod:thing"), "V": Int(4321)})])})
    # Forge puts FML beside Data at the root, not inside it -- copied from a real GTNH save.
    nbtlib.File(
        Compound({"Data": Compound({"LevelName": String("d")}), "FML": fml}), gzipped=True
    ).save(donor / "level.dat")

    world = World(base="flat")
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path / "out", fml=read_fml(donor))

    root = nbtlib.load(str(tmp_path / "out" / "level.dat"))
    assert "FML" in root and "FML" not in root["Data"], "FML must sit beside Data, not in it"
    assert str(root["FML"]["ItemData"][0]["K"]) == "mod:thing"
    assert int(root["FML"]["ItemData"][0]["V"]) == 4321


def test_read_fml_returns_none_without_one(tmp_path):
    from nbtlib.tag import Compound, String

    from obj2lt.world import read_fml

    plain = tmp_path / "plain"
    plain.mkdir()
    nbtlib.File(Compound({"Data": Compound({"LevelName": String("p")})}), gzipped=True).save(
        plain / "level.dat"
    )
    assert read_fml(plain) is None


def test_modded_block_ids_survive_the_add_nibble(tmp_path):
    """Anvil's Blocks array is a byte. A modded pack runs well past 255.

    Without the Add nibble every id silently becomes `id & 0xFF` -- a different block
    entirely, and one that still loads, so nothing complains. GTNH reaches 2964.
    """
    palette = ["mod:low:0", "mod:high:3", "mod:higher:0"]
    model = _model([[0, 0, 0, 0], [1, 0, 0, 1], [2, 0, 0, 2]], palette)

    world = World(base="void")
    world.add_blocks(
        [0, 1, 2], [64, 64, 64], [0, 0, 0], [45, 1581, 2964], [0, 3, 0]
    )
    world.save(tmp_path)

    level = read_chunk(tmp_path, 0, 0)
    assert block_at(level, 0, 64, 0) == (45, 0)          # fits in a byte
    assert block_at(level, 1, 64, 0) == (1581, 3)        # needs Add, and keeps its meta
    assert block_at(level, 2, 64, 0) == (2964, 0)
    assert "Add" in level["Sections"][0]


def test_section_without_high_ids_omits_add(tmp_path):
    """Vanilla-only chunks should not carry 2 KiB of zeros per section."""
    world = World(base="void")
    world.add_blocks([0], [64], [0], [35], [14])
    world.save(tmp_path)
    assert "Add" not in read_chunk(tmp_path, 0, 0)["Sections"][0]


def test_block_id_beyond_the_format_is_refused(tmp_path):
    world = World(base="void")
    with pytest.raises(ValueError, match="exceeds"):
        world.add_blocks([0], [64], [0], [5000], [0])


def test_biome_is_written_to_every_column(tmp_path):
    world = World(base="void", biome=72)          # Biomes O' Plenty Jade Cliffs
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    biomes = np.asarray(read_chunk(tmp_path, 0, 0)["Biomes"], dtype=np.int64)
    assert len(biomes) == 256
    assert set(biomes.tolist()) == {72}


def test_modded_biome_id_past_127_wraps_into_the_signed_byte(tmp_path):
    """Biomes is a byte array, so a modded id above 127 has to be stored negative."""
    world = World(base="void", biome=200)
    place(_model([[0, 0, 0, 0]]), world, origin=(0, 64, 0))
    world.save(tmp_path)

    raw = np.asarray(read_chunk(tmp_path, 0, 0)["Biomes"], dtype=np.int64)
    assert raw[0] == -56                       # 200 - 256
    assert (raw[0] & 0xFF) == 200              # which the game reads back as 200


def test_biome_id_outside_a_byte_is_refused():
    world = World(base="void", biome=300)
    with pytest.raises(ValueError, match="does not fit"):
        world.add_blocks([0], [64], [0], [1], [0])
        world.save("/tmp/should-not-exist-obj2lt")
