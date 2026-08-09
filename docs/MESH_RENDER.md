# Rendering the mesh instead of voxelising it

Voxelising costs 10–42× the source geometry. The Wuling dragon is 41,772 triangles; the same
statue as LittleTiles is 426,162 quads at `--pitch 2` and 1,749,594 at `--pitch 1`. Face culling
recovers 44% of that and still leaves 5.7× the mesh. So the largest available win is not to
voxelise the surface at all, but to draw the mesh.

| | quads submitted | vs mesh |
|---|---|---|
| source mesh | 41,772 | 1× |
| pitch 2, culled | 237,352 | 5.7× |
| pitch 2, unculled | 426,162 | 10.2× |
| pitch 1, unculled | 1,749,594 | 41.9× |

(Minecraft's `Tessellator` is quad-mode. LittleTiles emits a triangle by repeating its third
vertex, so a triangle costs a quad's bandwidth — the mesh's 41,772 triangles are 41,772 quads,
not 20,886.)

## This does not fix everything

Measured on the voxelised statue without shaders: the dragons cost 0.73 ms of a 1.05 ms frame,
for 200 extra chunk sections — about 3.6 µs each. Cutting 44% of the quads changed that by
roughly nothing, which says the cost is **per-section overhead, not vertex throughput**.

A mesh occupies the same blocks as the voxel shell it replaces, so it touches the same ~200
sections. Ten times less geometry inside the same number of sections therefore buys:

- **a lot** for shader users, where each vertex does real G-buffer work and the shadow pass
  submits the geometry a second time;
- **little** for non-shader users on a fast GPU, who are bound by the section count.

Cutting section count needs a different architecture — see B below. Do not expect this to rescue
the non-shader case on its own.

## Architecture A: slice the mesh across blocks, emit from an ISBRH

LittleTiles already does exactly this for sloped tiles —
`LittleTilesBlockRenderHelper.renderTriangles` pushes arbitrary triangles straight into
`Tessellator.instance` during the chunk build:

```java
tess.addVertexWithUV(p1.x, p1.y, p1.z, tex1.x, tex1.y);
tess.addVertexWithUV(p2.x, p2.y, p2.z, tex2.x, tex2.y);
tess.addVertexWithUV(p3.x, p3.y, p3.z, tex3.x, tex3.y);
tess.addVertexWithUV(p3.x, p3.y, p3.z, tex3.x, tex3.y);   // quad-mode padding
```

That geometry lands in the terrain VBO, so it batches with everything else, costs nothing per
frame, and goes through the shader pack's terrain program. Slopes render correctly under
Complementary, so the path is proven rather than hoped for.

Consequences of following it:

- The mesh must be **split per block**, because chunk sections are built independently and a
  block can only emit geometry during its own `renderWorldBlock`.
- A block must actually exist at every position that owns triangles, so the placement step
  still writes ~3,000 blocks for the dragon. Same sections, same draw calls, less geometry.
- Lighting comes from `getMixedBrightnessForBlock` per block, which is per-block granularity —
  acceptable for a statue, visibly wrong for anything spanning a lighting gradient.
- Every block a tile occupies is also a thing the player walks into and can hit. LittleTiles
  collides entities against `LittleTile.boundingBox` and gates the selection and break raytrace on
  it, so the box cannot be the whole block or the model becomes a solid rectangular blob you can
  break by clicking any part of. `/meshimport place` therefore hands the triangles to
  `LittleTileMesh.setMesh`, which derives the box from them; the raytrace then refines onto the
  triangles themselves, exactly as it already does for a slope. Collision stays a single box per
  block — 1.7.10 entity physics is AABB-sweep only and has no triangle collider to give it.

## Placing one

```sh
cd converter
.venv/bin/obj2lt mesh model.obj --scale 1.0 --up z --name zfy -o zfy.ltmesh
cp zfy.ltmesh ../mod/run/server/config/obj2littletiles/
cp zfy.ltmesh ../mod/run/client/config/obj2littletiles/
cd ../mod && ./gradlew runClient -PltJar=/path/to/meshtile-dev.jar
```

then in game, `/meshimport place zfy at=0,64,0`. `/meshimport list` shows what is in the config
directory. **`-PltJar=` is not optional on this branch** — `LittleTileMesh` does not exist in the
published LittleTiles 1.6.39, so without a locally built jar the mod fails to compile, and a
prebuilt one silently drops the command at registration.

`--scale` is blocks per source unit and replaces `--height`, exactly as it does for `convert`
(see [LARGE_MODELS.md](LARGE_MODELS.md)). Use it when the model has to sit at a world's scale
rather than at a size of its own: an export in metres at `--scale 1.0` is life-size beside a
district converted at the same number.

### What a character model needs that a stone statue does not

The dragon is one material, opaque, with colour that barely varies. Everything below is a thing
that only shows up on a model with several textured parts, and every one of them is silent —
you get a wrong-looking model, not an error.

- **Textures are baked per part, before the parts are merged.** Merging textured parts first makes
  trimesh pack every image into one atlas and rewrite the UVs; sampling that atlas afterwards
  reproduces only 80.7% of samples exactly. `meshbake.bake` therefore takes the parts separately,
  which is why `cmd_mesh` calls `load_parts` rather than `load_mesh`.
- **Colour is per corner, not per vertex.** A vertex on a UV seam has two correct colours. The
  `.ltmesh` is a triangle soup anyway, so there is no reason to average them.
- **Transparent triangles have to be cut out here.** The mod draws every triangle opaque, so an
  alpha-cutout material arrives as a solid slab: an iris texture that is 91% transparent becomes a
  disc over the whole eye. `--alpha-cutout` (default 128) drops them; `--alpha-rule centroid`
  catches holes whose corners are opaque. On a model whose textures have no alpha channel nothing
  is dropped and the flag costs nothing.
- **`--subdivide BLOCKS` buys detail finer than the mesh is dense.** Per-corner colour cannot
  represent anything smaller than a triangle, so a face painted onto four triangles bakes flat.
  Stated in post-scale blocks; costs triangles with roughly the square of the reduction. Off by
  default, because a character mesh is usually already dense enough everywhere except its flat
  overlay parts (eyeshadow, iris, sheer cloth).
- **`--double-sided` for parts with inconsistent winding.** Hair cards especially. The geometry
  goes into the back-face-culled terrain buffer, so a card wound the wrong way is invisible from
  one side. Costs 2× triangles, so check whether it is needed before paying for it.

### The per-block ceiling

Triangles are grouped by the block that owns them, and a block's tile entity ships its whole
vertex array in one description packet. Vanilla 1.7.10 writes that packet's NBT length as a
**short** (`PacketBuffer.writeNBTTagCompoundToBuffer`), so above 32 KiB it truncates, the client
reads null, and the model renders as nothing at all. Hodgepodge's
`CHANGE_MAX_NETWORK_NBT_SIZE_LIMIT` lifts it to an int and is on by default; GTNH has it, stock
1.7.10 does not.

`obj2lt mesh` prints the heaviest block and warns past that limit. The lever is scale, not
triangle count: the same model at a larger `--height` spreads over more blocks and each one gets
smaller. A life-size figure is the worst case — a 1.9-block model puts all 80,000 triangles into
6 blocks, ~425 KiB in the heaviest.

## Architecture B: one tile entity, one VBO, one draw call

Keep the mesh whole, upload it once, draw it from a TESR with a render bounding box covering the
model. That collapses ~200 sections to 1 draw call and would help the non-shader case too.

Risks, in order:

1. **Shader compatibility is not proven.** A TESR renders through the entity/block-entity path,
   not the terrain path. Iris/Angelica handle it, but the vertex attributes a pack expects
   (normal, tangent, midTexCoord, block id) are supplied differently. This is the make-or-break
   and should be tested before any of B is built.
2. No frustum culling below the whole-model bounding box.
3. Translucency sorting is the caller's problem.

B is the bigger prize. A is the safe one and shares the converter work, so A first.

## Open questions

- **Texture.** Settled for now: the converter samples the texture per triangle corner and stores
  packed RGB, drawn against `LTColoredBlock`'s solid white sprite. That is lossy in one specific
  way — nothing finer than a triangle survives, which `--subdivide` trades triangles against.
  Real textures mean registering the image into the block atlas and giving `.ltmesh` a UV per
  vertex; the format has room for it, the renderer does not yet.
- **Collision.** None initially. A statue does not need it; if it does, a coarse voxel hull from
  the existing pipeline is cheap.
- **Triangle assignment at block borders.** Assigning by centroid is simple and lets a triangle
  spill outside its block, which risks culling artifacts at section boundaries. Clipping each
  triangle against the block's six planes is correct but needs re-triangulation. Start with
  centroid, measure whether spill exceeds a section boundary, clip only if it does.
