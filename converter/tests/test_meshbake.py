"""Baking a textured model down to the coloured triangle soup the mesh path needs.

The parts are built in memory rather than round-tripped through a multi-material .obj, because
the thing under test is what happens to several *separately textured* parts — and exporting that
to .obj and reading it back is trimesh's problem, not this converter's.
"""

import numpy as np
import pytest
import trimesh
from PIL import Image

from obj2lt import ltmesh, meshbake
from obj2lt.meshslice import slice_mesh


def quad(image, uv=None, offset=(0.0, 0.0, 0.0), size=1.0):
    """A two-triangle unit quad in the XY plane carrying ``image`` as its texture."""
    corners = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float) * size
    mesh = trimesh.Trimesh(
        vertices=corners + np.asarray(offset, float),
        faces=[[0, 1, 2], [0, 2, 3]],
        process=False,
    )
    if uv is None:
        uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    mesh.visual = trimesh.visual.TextureVisuals(uv=np.asarray(uv, float), image=Image.fromarray(image))
    return mesh


def flat(rgba, size=4):
    return np.tile(np.asarray(rgba, np.uint8), (size, size, 1))


def strip(image, uvs):
    """One independent triangle per (3, 2) UV triple, so each face's lookup is its own."""
    vertices, faces = [], []
    for i in range(len(uvs)):
        faces.append([3 * i, 3 * i + 1, 3 * i + 2])
        vertices.extend([[i, 0, 0], [i + 1, 0, 0], [i, 1, 0]])
    mesh = trimesh.Trimesh(vertices=np.array(vertices, float), faces=faces, process=False)
    mesh.visual = trimesh.visual.TextureVisuals(
        uv=np.array(uvs, float).reshape(-1, 2), image=Image.fromarray(image)
    )
    return mesh


def colors_of(mesh):
    """The distinct RGB triples the baked mesh carries."""
    return {tuple(row) for row in np.asarray(mesh.visual.vertex_colors)[:, :3]}


def test_each_part_is_baked_against_its_own_texture():
    """Concatenating textured parts first would pack the images into one atlas and rewrite
    the UVs; sampling that atlas does not reproduce the originals. Bake per part instead."""
    red = quad(flat([255, 0, 0, 255]))
    blue = quad(flat([0, 0, 255, 255]), offset=(2.0, 0.0, 0.0))

    mesh, report = meshbake.bake([red, blue], blocks_per_unit=1.0)

    assert colors_of(mesh) == {(255, 0, 0), (0, 0, 255)}
    assert report.faces_in == 4
    assert report.faces_dropped == 0
    assert report.untextured == []


def test_transparent_faces_are_dropped():
    """The mod draws every triangle opaque, so an alpha-cutout material has to be cut here."""
    image = flat([120, 200, 90, 255], size=8)
    image[:, :4, 3] = 0                     # left half of the texture is transparent

    part = strip(image, [
        [[0.6, 0.1], [0.9, 0.1], [0.9, 0.9]],   # wholly in the opaque half
        [[0.1, 0.1], [0.4, 0.1], [0.4, 0.9]],   # wholly in the transparent half
    ])

    cut, report = meshbake.bake([part], blocks_per_unit=1.0, alpha=128)
    assert len(cut.faces) == 1
    assert report.faces_dropped == 1

    kept, report = meshbake.bake([part], blocks_per_unit=1.0, alpha=0)
    assert len(kept.faces) == 2
    assert report.faces_dropped == 0


def test_centroid_rule_is_stricter_than_corners():
    """A texture-authored hole can leave a triangle's corners opaque and its middle not."""
    image = flat([200, 200, 200, 255], size=16)
    image[8:12, 5:11, 3] = 0                # transparent island the corners miss

    part = strip(image, [
        [[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]],   # corners opaque, centroid over the island
        [[0.1, 0.1], [0.3, 0.1], [0.1, 0.3]],   # entirely opaque
    ])

    corners, _ = meshbake.bake([part], blocks_per_unit=1.0, rule="corners")
    centroid, _ = meshbake.bake([part], blocks_per_unit=1.0, rule="centroid")

    assert len(corners.faces) == 2
    assert len(centroid.faces) == 1


def test_any_rule_is_strictest():
    image = flat([200, 200, 200, 255], size=8)
    image[:, :4, 3] = 0

    part = strip(image, [
        [[0.9, 0.5], [0.8, 0.5], [0.1, 0.5]],   # one transparent corner of three
        [[0.9, 0.1], [0.8, 0.1], [0.9, 0.9]],   # entirely opaque
    ])

    corners, _ = meshbake.bake([part], blocks_per_unit=1.0, rule="corners")
    any_rule, _ = meshbake.bake([part], blocks_per_unit=1.0, rule="any")

    assert len(corners.faces) == 2
    assert len(any_rule.faces) == 1


def test_a_fully_transparent_part_is_an_error_not_an_empty_file():
    image = flat([200, 200, 200, 0], size=4)
    with pytest.raises(ValueError, match="every triangle was cut away"):
        meshbake.bake([quad(image)], blocks_per_unit=1.0)


def test_unknown_alpha_rule_is_rejected():
    with pytest.raises(ValueError, match="alpha-rule"):
        meshbake.bake([quad(flat([1, 2, 3, 255]))], blocks_per_unit=1.0, rule="sometimes")


def test_subdivision_resolves_detail_finer_than_the_mesh():
    """Per-corner colour can only resolve what the mesh is dense enough to carry. A
    checkerboard on a two-triangle quad needs subdivision before it is anything but flat."""
    checker = np.zeros((64, 64, 4), np.uint8)
    checker[..., 3] = 255
    checker[::8, :, :3] = 255
    checker[:, ::8, :3] = 255

    part = quad(checker)

    coarse, _ = meshbake.bake([part], blocks_per_unit=1.0)
    fine, report = meshbake.bake([part], blocks_per_unit=1.0, subdivide=0.05)

    assert len(coarse.faces) == 2
    assert len(fine.faces) > 100
    assert report.faces_subdivided == len(fine.faces)
    assert len(colors_of(fine)) > len(colors_of(coarse))


def test_subdivide_is_stated_in_post_scale_blocks():
    """The flag is in blocks the viewer sees, so the same value must cut a model placed
    twice as large into four times as many triangles."""
    part = quad(flat([10, 20, 30, 255]))

    small, _ = meshbake.bake([part], blocks_per_unit=1.0, subdivide=0.25)
    large, _ = meshbake.bake([part], blocks_per_unit=2.0, subdivide=0.25)

    assert len(large.faces) > len(small.faces)


def test_double_sided_duplicates_with_reversed_winding():
    """Nothing here is watertight and some parts have inconsistent winding, so a back-face
    culled renderer drops cards seen from the wrong side."""
    part = quad(flat([9, 9, 9, 255]))

    single, _ = meshbake.bake([part], blocks_per_unit=1.0)
    double, _ = meshbake.bake([part], blocks_per_unit=1.0, double_sided=True)

    assert len(double.faces) == 2 * len(single.faces)
    normals = double.face_normals
    assert np.allclose(normals[: len(single.faces)], -normals[len(single.faces):])


def test_untextured_parts_still_convert():
    """A plain .obj part has no texture to sample; it must fall back, not abort the run."""
    plain = trimesh.creation.box(extents=(1.0, 1.0, 1.0))
    plain.visual.vertex_colors = np.tile([12, 34, 56, 255], (len(plain.vertices), 1))

    mesh, report = meshbake.bake([plain], blocks_per_unit=1.0)

    assert colors_of(mesh) == {(12, 34, 56)}
    assert report.untextured, "an untextured part should be reported"


def test_voxel_path_still_gets_an_unbaked_texture_visual(tmp_path):
    """load_mesh must keep leaving textures alone — the voxel colour sampler reads the
    texture at each voxel's own UV, and baking it here would flatten that away."""
    from obj2lt.voxelize import load_mesh

    checker = np.zeros((32, 32, 3), np.uint8)
    checker[::2, ::2] = 255

    part = quad(checker)
    path = tmp_path / "checker.obj"
    part.export(path, include_texture=True)

    assert isinstance(load_mesh(path).visual, trimesh.visual.TextureVisuals)


def test_baked_mesh_survives_slicing_and_packing():
    """Colour has to reach the .ltmesh intact: packed RGB, alpha discarded rather than
    leaking into the high byte."""
    red = quad(flat([255, 0, 0, 255]), size=2.0)
    blue = quad(flat([0, 0, 255, 200]), offset=(0.0, 0.0, 1.0), size=2.0)

    mesh, _ = meshbake.bake([red, blue], blocks_per_unit=1.0)
    built = ltmesh.build(slice_mesh(mesh, blocks_per_unit=1.0), "test")

    packed = set(built.verts[:, 3].tolist())
    assert packed == {0xFF0000, 0x0000FF}
    assert built.triangles == len(mesh.faces)


def test_scale_places_a_model_at_a_stated_size():
    """--scale is blocks per source unit, so a 2-unit model at 1.0 is 2 blocks, whatever
    its own proportions are — that is the point of it over --height."""
    part = quad(flat([1, 2, 3, 255]), size=2.0)
    mesh, _ = meshbake.bake([part], blocks_per_unit=1.0)

    sliced = slice_mesh(mesh, blocks_per_unit=1.0)
    assert sliced.mesh.extents[0] == pytest.approx(2.0)

    half = slice_mesh(mesh, blocks_per_unit=0.5)
    assert half.mesh.extents[0] == pytest.approx(1.0)


def test_scale_and_height_are_mutually_exclusive():
    part = quad(flat([1, 2, 3, 255]))
    mesh, _ = meshbake.bake([part], blocks_per_unit=1.0)

    with pytest.raises(ValueError, match="exactly one"):
        slice_mesh(mesh, 4.0, blocks_per_unit=1.0)
    with pytest.raises(ValueError, match="exactly one"):
        slice_mesh(mesh)
