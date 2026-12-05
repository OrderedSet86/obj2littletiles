# LittleTiles shape templates

These OBJ files are copied from `assets/littletiles/models/` in the LittleTiles 1.6.67 jar. Each file is the
unit-cube polyhedron of one `LittleTileShapeMode`, and LittleTiles renders the polyhedron in a tile with a cutout.

`obj2lt/shapes.py` has a half-space form of each shape except `slope_concave.obj` and `slope_convex.obj`.
`tests/test_shapes.py` checks each half-space form against the mesh of the shape. The converter doesn't read these
files.
