# LittleTiles shape templates

Copied verbatim out of `assets/littletiles/models/` in the GTNH LittleTiles jar. These are
the unit-cube polyhedra the mod inscribes in a tile when it carries a cutout, so they are the
definition of what each `LittleTileShapeMode` *is* — `obj2lt/shapes.py` carries a half-space
form of each one, and `tests/test_shapes.py` checks that form against these meshes.

Verified byte-identical between LittleTiles 1.6.31 and 1.6.37, so they are not tied to a
particular build.

Not used at runtime: the converter evaluates the half-space forms directly, which is why it
does not need trimesh loaded to place a slope.
