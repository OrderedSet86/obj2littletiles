import numpy as np
import pytest
import trimesh


@pytest.fixture
def box_obj(tmp_path):
    """A flat-red 1 x 2 x 0.5 box."""
    mesh = trimesh.creation.box(extents=(1.0, 2.0, 0.5))
    mesh.visual.vertex_colors = np.tile([200, 40, 40, 255], (len(mesh.vertices), 1))
    path = tmp_path / "box.obj"
    mesh.export(path)
    return path


@pytest.fixture
def sphere_obj(tmp_path):
    """A sphere with a position-derived colour gradient, so colour handling is exercised."""
    mesh = trimesh.creation.icosphere(subdivisions=3, radius=0.5)
    colors = (np.abs(mesh.vertices) / 0.5 * 255).clip(0, 255).astype(np.uint8)
    mesh.visual.vertex_colors = np.column_stack([colors, np.full(len(colors), 255, np.uint8)])
    path = tmp_path / "sphere.obj"
    mesh.export(path)
    return path
