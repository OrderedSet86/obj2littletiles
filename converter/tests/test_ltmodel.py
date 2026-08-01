"""Round-trip and validity of the .ltmodel interchange file."""

import gzip

import numpy as np
import pytest

from obj2lt.colorize import NEAR_WHITE, WHITE, pack_rgb, quantize_levels
from obj2lt.ltmodel import DEFAULT_BLOCK, LtModel, load


def _model():
    boxes = np.array(
        [
            [0, 0, 0, 16, 4, 16, 0xFF0000],
            [0, 4, 0, 16, 8, 16, 0x00FF00],
            [0, 8, 0, 8, 12, 8, -1],
        ],
        dtype=np.int64,
    )
    return LtModel(name="test", boxes=boxes)


def test_round_trip(tmp_path):
    original = _model()
    path = original.save(tmp_path / "test.ltmodel")

    loaded = load(path)
    assert loaded.name == original.name
    assert loaded.block == DEFAULT_BLOCK == "littletiles:LTColoredBlock"
    assert loaded.meta == 0
    np.testing.assert_array_equal(loaded.boxes, original.boxes)


def test_file_is_gzipped_nbt(tmp_path):
    path = _model().save(tmp_path / "test.ltmodel")
    with gzip.open(path, "rb") as handle:
        head = handle.read(4)
    # TAG_Compound (0x0a) followed by a big-endian 2-byte empty root name.
    assert head[0] == 0x0A
    assert head[1:3] == b"\x00\x00"


def test_size_is_the_max_corner():
    assert _model().size == (16, 12, 16)


def test_rejects_ragged_box_array(tmp_path):
    path = tmp_path / "bad.ltmodel"
    _model().save(path)

    import nbtlib
    from nbtlib.tag import IntArray

    root = nbtlib.load(str(path))
    root["boxes"] = IntArray([1, 2, 3])
    root.save(str(path))

    with pytest.raises(ValueError, match="not a multiple of 7"):
        load(path)


def test_white_is_never_emitted():
    """0xFFFFFF is a LittleTiles sentinel meaning "strip the tint", not a colour."""
    rgb = np.array([[255, 255, 255], [254, 254, 254], [0, 0, 0]], dtype=np.uint8)
    packed = pack_rgb(rgb)
    assert packed.tolist() == [NEAR_WHITE, NEAR_WHITE, 0]
    assert WHITE not in packed.tolist()


def test_quantize_snaps_to_levels():
    rgb = np.array([[0, 127, 255]], dtype=np.uint8)
    assert quantize_levels(rgb, 2).tolist() == [[0, 0, 255]]
    assert quantize_levels(rgb, 256).tolist() == [[0, 127, 255]]
    with pytest.raises(ValueError):
        quantize_levels(rgb, 1)
