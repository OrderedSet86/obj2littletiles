"""Convert .obj 3D models into LittleTiles geometry for Minecraft 1.7.10 (GTNH)."""

__version__ = "0.1.0"

GRID = 16
"""LittleTiles subdivisions per block. Hardcoded to 16 in the GTNH fork."""

UNCOLORED = -1
"""Sentinel rgb value meaning "place a plain BlockTileBlock, do not tint"."""
