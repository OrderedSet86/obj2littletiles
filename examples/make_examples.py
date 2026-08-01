"""Regenerate the example .obj files.

Kept as a script rather than only committing the .obj so the models stay reproducible and
easy to tweak. Run from the repo root with the converter venv:

    converter/.venv/bin/python examples/make_examples.py
"""

from pathlib import Path

import numpy as np
import trimesh

HERE = Path(__file__).parent


def paint(mesh, rgb):
    mesh.visual.vertex_colors = np.tile(np.array([*rgb, 255], np.uint8), (len(mesh.vertices), 1))
    return mesh


def tree():
    """Low-poly tree: two flat, well-separated colours over a tapering silhouette.

    Deliberately simple — a conversion bug (mirrored axis, wrong scale, colour bleed
    between regions) is obvious at a glance instead of hiding in gradient noise.
    """
    # trimesh builds cylinders and cones along +Z, so the assembly is stacked in Z and
    # rotated to Y-up at the end.
    trunk = paint(trimesh.creation.cylinder(radius=0.12, height=0.9, sections=12), (110, 70, 40))
    trunk.apply_translation([0, 0, 0.45])

    canopy = []
    for i, (radius, height, base) in enumerate([(0.62, 0.75, 0.75), (0.48, 0.65, 1.2), (0.32, 0.55, 1.6)]):
        cone = trimesh.creation.cone(radius=radius, height=height, sections=16)
        cone.apply_translation([0, 0, base])
        canopy.append(paint(cone, (40 + i * 18, 120 + i * 22, 45 + i * 10)))

    # Cones are built Z-up; rotate the whole assembly to the Y-up convention .obj expects.
    mesh = trimesh.util.concatenate([trunk, *canopy])
    mesh.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
    mesh.apply_translation(-mesh.bounds[0])
    return mesh


def main():
    for name, mesh in (("tree", tree()),):
        path = HERE / f"{name}.obj"
        mesh.export(path, include_color=True)
        print(f"wrote {path} ({len(mesh.faces)} faces)")


if __name__ == "__main__":
    main()
