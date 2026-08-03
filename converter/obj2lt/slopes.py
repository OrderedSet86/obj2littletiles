"""Fit planar ramps to a voxelized surface and emit them as sloped tiles.

The artefact this exists to remove is the staircase: a roof at any angle other than 45
degrees comes out of a voxelizer as a flight of steps, and no amount of resolution fixes it,
it only makes the steps smaller. A LittleTiles cutout can hold a real plane instead, at a
pitch of the fitter's choosing, and because a shape's extent is independent of the tile that
shows it, one ramp spans a whole roof while costing a tile only in the blocks its surface
actually crosses.

Two phases, and the separation is the point.

**Fit** asks only *where are the planes*. Roof-facing surface is the reliable signal for
that -- a coherent normal, one negligible component, a run long enough to measure -- so it is
the only thing that seeds a plane. Regions grow by 26-neighbour connectivity (a staircase's
treads meet at edges, not faces) and each is fitted through the **sub-voxel** centroids the
normal pass recorded, which is where the accuracy comes from. The pitch is the simplest
fraction the run can carry, so two faces of one roof agree exactly instead of meeting at a
kink.

**Assign and emit** asks, per block cell, *which plane bounds the material here*. That has
one answer per cell however the plane was found, which is why there is no separate pass for
a wall's raking edge: a gable end is bounded by the roof's own plane. An earlier design found
it twice -- once as a roof, once as a rake -- and then had the two fight over the cell, and
every artefact it produced came from that fight being settled by precedence.

A cell is refused when part of its material sits above the winning plane, because a tile
fills its whole box and that material would be swallowed. Refusals are counted and reported,
never silent: a cell the solver declines is a cell that stays a staircase, and on unfamiliar
geometry that is the first sign the fit is wrong.

Everything works in grid cells; the conversion to LittleTiles units is one multiply by
``pitch`` at the end, exactly as ``merge.minimize_tiles`` already does.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import GRID
from .ltmodel import SHAPE_STRIDE
from .orientations import TABLE as ORIENTATIONS
from .shapes import HALFSPACES, SLOPE
from .shapes import inside as _inside
from .shapes import slope_rotation

RIDGE_MAX = 0.20
"""Largest normal component on the ridge axis for a run to count as single-axis.

A true prism has none. This much slack lets a slightly-off-axis roof through, where the
fitted plane is still a better description than a staircase; beyond it the surface is
genuinely sloping two ways at once and wants a corner shape."""

SOLID_PROBE = 16
"""Samples per axis when asking whether the wedge reaches into a tile's box.

The question is only *does it intersect at all*, not *by how much*. Where a plane crosses a
cell near its floor the wedge is a sliver, but that sliver is the surface -- drop it and the
tile below, which is a full cube, becomes the top of the roof for that cell and the result is
a step. Refusing on a fraction rather than on emptiness put a line across every roof at each
run where the plane happened to graze a cell boundary.

It has to be asked at all, though: a box the wedge misses entirely makes LittleTiles' CSG
return an empty mesh, and its renderer treats that not as nothing to draw but as a failure --
`renderCutout` yields FAILED and the fallback draws a full **white** cube.

8 was too coarse to answer it. Of 98 cells an 8-probe called empty on the Wuling roof crop,
**20 were not**: raising the lattice to 16 finds a wedge filling about 1% of the box, which is
a real sliver of roof that was being handed back to the box mesher. The remaining 78 are empty
at 64 as well, so 16 is where the answer stops changing."""

PAD_REPEATS = 2
"""Whole pitch repeats added at each end of a ramp's extent, past the surface it was fitted to.

A ramp's extent used to stop exactly where its seed voxels did, which lands mid-block whenever
the run does not happen to be an even number of grid cells -- **26 of 27 ramps** on the Wuling
roof crop were off the block grid on at least one axis. Every block cell straddling that
boundary either loses its box outright (376 cells) or keeps a clipped one and hands the
remainder back to the mesher (412 cells), and a staircase step standing in a finished plane is
the "crossbeam" that gets reported from in game.

Padding is exact rather than approximate, which is why it is safe: adding one repeat at the low
end raises the plane's high edge by exactly the rise and drops its start by exactly the run, so
the line through the surface is unchanged. Two repeats put the boundary clear of any cell that
owns material. Measured over the crop: cells clipped 412 -> 0, cells with no box 376 -> 71.

The extent is padded for *emission only* -- `Ramp.bounds` keeps the fitted one, and `_assign`
uses that, so a longer shape never lets a ramp claim more than it explained."""

UP_RANGE = (0.35, 0.985)
"""How much of the normal must point along the up axis.

Below this it is a wall, not a roof, and the interesting case there is off-axis plan angles
rather than pitch. Above it the surface is flat enough that a slope buys nothing and would
only turn a free plain block into a tile entity."""


@dataclass
class Ramp:
    """One fitted plane, with the cutout that expresses it.

    Deliberately carries no boxes. Which tiles reveal a ramp is not a property of the ramp --
    it depends on what else shares those blocks -- so it is decided once, per cell, after every
    ramp is known.
    """

    shape: np.ndarray       # (SHAPE_STRIDE,) origin/size in grid cells; box index filled later
    run_axis: int
    up_axis: int
    ridge_axis: int
    matrix: np.ndarray
    surface: object         # run coordinate -> height, in cells
    residual: float
    # The extent as fitted, before `PAD_REPEATS` widened `shape` to reach block boundaries.
    # Assignment measures against this one: the padding exists so a tile's box has somewhere
    # legal to sit, not to give the ramp a longer reach over other people's geometry.
    bounds: np.ndarray = None       # (2, 3) origin, size in grid cells


@dataclass
class SlopeReport:
    """What the pass did, and what it could not do.

    Fallback is normal and silent failure is not: a cell the solver declines is a cell that
    goes back to being a staircase, and on new geometry that is the first sign the fit is
    wrong. The counts are printed by `obj2lt convert`.
    """

    ramps: int = 0
    tiles: int = 0
    cells_claimed: int = 0
    cells_contested: int = 0
    cells_blocked: int = 0
    cells_clipped: int = 0
    cells_empty: int = 0
    cells_cornered: int = 0

    def summary(self) -> str:
        parts = [f"{self.tiles} sloped tiles across {self.ramps} ramps"]
        if self.cells_contested:
            solved = f", {self.cells_cornered} solved with a corner shape" if self.cells_cornered else ""
            parts.append(f"{self.cells_contested} cells contested by two ramps{solved}")
        if self.cells_blocked:
            parts.append(f"{self.cells_blocked} cells fell back to boxes")
        if self.cells_clipped:
            parts.append(f"{self.cells_clipped} cells clipped at a ramp's end")
        if self.cells_empty:
            parts.append(f"{self.cells_empty} cells the wedge did not reach, left to the mesher")
        return ", ".join(parts)


def fit(
    indices: np.ndarray,
    colors: np.ndarray,
    surface: np.ndarray,
    normals,
    *,
    pitch: int = 1,
    min_run: int = 2,
    min_voxels: int = 24,
    min_boxes: int = 4,
    tolerance: float = 0.75,
    coherence: float = 0.6,
    up_axis: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, SlopeReport]:
    """-> (shape records, boxes, claimed mask, report). All in LittleTiles units.

    Two phases, and keeping them apart is what makes the result independent of the order
    things were found in.

    **Fit**, which asks only "where are the planes". Roof-facing surface is the reliable
    signal for that, so it is the only thing that seeds a plane.

    **Assign and emit**, which asks, per block cell, "which plane bounds the material here".
    That question has one answer per cell regardless of what found the plane, which is why
    there is no separate pass for a wall's raking edge: a gable end is bounded by the roof's
    own plane, and the earlier design's habit of finding it twice -- once as a roof, once as a
    rake -- and then having the two fight over the cell was the whole source of its
    order-dependence.

    ``claimed`` marks voxels the caller must drop before running the box mesher.
    """
    taken = np.zeros(len(indices), dtype=bool)
    report = SlopeReport()
    empty = (np.empty((0, SHAPE_STRIDE), np.int64), np.empty((0, 7), np.int64), taken, report)
    if not len(indices):
        return empty

    if GRID % pitch:
        raise ValueError(f"pitch {pitch} does not divide the {GRID}-unit block grid")
    cells_per_block = GRID // pitch

    ramps: list[Ramp] = []
    for group, members in _groups(indices, surface, normals, coherence, up_axis):
        for component in _components(indices, members):
            if len(component) < min_voxels:
                continue
            ramp = _fit_ramp(indices, normals, component, group, min_run, tolerance,
                             cells_per_block)
            if ramp is not None:
                ramps.append(ramp)
    if not ramps:
        return empty

    owner = _assign(indices, surface, ramps, tolerance)
    boxes, shape_records, taken, report = _emit(indices, colors, owner, ramps, cells_per_block,
                                                min_boxes)
    if not len(boxes):
        return (np.empty((0, SHAPE_STRIDE), np.int64), np.empty((0, 7), np.int64),
                np.zeros(len(indices), dtype=bool), report)

    boxes[:, :6] *= pitch
    shape_records[:, 2:8] *= pitch
    return shape_records, boxes, taken, report


def _assign(indices, surface, ramps, tolerance):
    """Which ramp, if any, bounds each surface voxel. -1 for none.

    A voxel belongs to a plane when it sits inside that plane's wedge and its own top face is
    close to the plane -- material *at* the surface, not material buried far beneath it. The
    second condition is what stops a ramp claiming the whole wall below a roof and deleting
    it; the first is what stops it claiming a neighbour's geometry through thin air.

    Nothing here cares what kind of surface a voxel is. A roof tile and the top of the gable
    wall under it are both bounded by the same plane and both end up owned by it, which is why
    the wall's raking edge needs no pass of its own.
    """
    owner = np.full(len(indices), -1, dtype=np.int64)
    best = np.full(len(indices), np.inf)

    rows = np.flatnonzero(surface)
    if not len(rows):
        return owner
    positions = indices[rows].astype(np.float64)

    for index, ramp in enumerate(ramps):
        # `bounds`, not `shape`: the shape was padded out to block boundaries so its tiles have
        # somewhere legal to sit, and letting that padding widen the claim would hand a ramp
        # whatever happens to lie beyond the roof it was fitted to.
        low = ramp.bounds[0]
        high = low + ramp.bounds[1]
        within = np.all((positions >= low - 1) & (positions < high + 1), axis=1)
        if not within.any():
            continue

        candidate = np.flatnonzero(within)
        here = positions[candidate]
        # Distance from the voxel's top face to the plane, along up.
        gap = np.abs((here[:, ramp.up_axis] + 1.0) - ramp.surface(here[:, ramp.run_axis]))
        near = gap <= tolerance + 1.0
        if not near.any():
            continue

        candidate, gap = candidate[near], gap[near]

        # Nearness to the plane is the whole test; being inside the wedge is deliberately not
        # required. A voxelized shell straddles the surface it represents -- roughly half its
        # voxels land on the air side -- and demanding they be inside leaves those for the box
        # mesher, which then draws the old staircase back on top of the new ramp.
        improves = gap < best[rows[candidate]]
        chosen = rows[candidate[improves]]
        owner[chosen] = index
        best[chosen] = gap[improves]

    return owner


def _emit(indices, colors, owner, ramps, cells_per_block, min_boxes):
    """Turn per-voxel ownership into tiles, one decision per block cell.

    Each cell is resolved on its own and only once. Its material either has a single owning
    plane, in which case it gets one tile spanning the cell, or it does not, in which case it
    gets none and the box mesher draws it as before. There is no precedence between ramps and
    no dependence on the order they were fitted, which is the property that failed on every
    earlier design.

    A cell is refused when part of its material sits *above* the winning plane. The tile fills
    its whole box, so that material would be swallowed and lost -- a hole rather than a
    staircase. Refusals are counted, not hidden.
    """
    # Every voxel, not just the owned ones. A tile fills its whole box, so a cell may only
    # have one if the ramp accounts for *everything* in it -- one stray voxel left for the box
    # mesher is a box overlapping the tile, which LittleTiles rejects outright.
    cells: dict[tuple[int, int, int], list[int]] = {}
    for row in range(len(indices)):
        cells.setdefault(tuple(int(v) // cells_per_block for v in indices[row]), []).append(row)

    report = SlopeReport(ramps=len(ramps))
    taken = np.zeros(len(indices), dtype=bool)
    per_ramp: dict[int, list] = {}
    grazed: dict[int, list] = {}
    corners: list = []

    for cell, rows in sorted(cells.items()):
        counts: dict[int, int] = {}
        for row in rows:
            counts[int(owner[row])] = counts.get(int(owner[row]), 0) + 1
        owners = {index for index in counts if index >= 0}
        if not owners:
            continue                                   # nothing here is ours
        if len(owners) > 1:
            # Two planes bound material in one cell -- a hip, a valley, a ridge, two roofs
            # meeting. No single SLOPE can express that, so try the shapes that can.
            report.cells_contested += 1
            corner = _fit_corner(indices, rows, sorted(owners), ramps, cells_per_block, cell)
            if corner is None:
                report.cells_blocked += 1
                continue
            record, box_low, box_high = corner
            box = np.empty(7, dtype=np.int64)
            box[:3], box[3:6], box[6] = box_low, box_high, _dominant_colour(colors, rows)
            corners.append((cell, record, box, rows, tuple(owners)))
            continue
        winner = next(iter(owners))
        ramp = ramps[winner]

        low = np.array(cell, dtype=np.int64) * cells_per_block
        high = low + cells_per_block
        box_low = np.maximum(low, ramp.shape[2:5])
        box_high = np.minimum(high, ramp.shape[2:5] + ramp.shape[5:8])
        if (box_high <= box_low).any():
            report.cells_blocked += 1
            continue

        # Nothing in this cell may sit meaningfully above the plane. The wedge fills the cell
        # *below* it, so everything under the plane is accounted for however far under it sits
        # -- that is why unowned voxels down there are not a problem and get claimed with the
        # rest. A voxel straddling the plane is the shell doing what shells do. A voxel clear
        # above it is separate geometry the tile would swallow, and losing that is a hole
        # rather than a staircase.
        here = indices[rows].astype(np.float64)
        above = here[:, ramp.up_axis] > ramp.surface(here[:, ramp.run_axis]) + 1.0
        if above.any():
            report.cells_blocked += 1
            continue

        rgb = _dominant_colour(colors, rows)

        # The wedge has to actually reach into this box. Owning voxels near the plane is not
        # the same thing: once the box is clipped to the shape's extent, the solid can miss it
        # entirely. LittleTiles does not treat that as an error -- `renderCutout` returns
        # FAILED and the fallback draws the tile as a **full white cube**, which is what the
        # stray white blocks scattered through a build were. Measured 78 of 1597 before this
        # check existed.
        cell = tuple(int(v) for v in cell)
        lattice = [(np.arange(SOLID_PROBE) + 0.5) / SOLID_PROBE * (box_high[a] - box_low[a])
                   + box_low[a] for a in range(3)]
        probe = np.stack(np.meshgrid(*lattice, indexing="ij"), axis=-1).reshape(-1, 3)
        reaches = _inside(int(ramp.shape[1]), ramp.matrix, ramp.shape[2:5], ramp.shape[5:8],
                          probe).any()
        if not reaches:
            # The surface only grazes this cell's boundary, so the neighbour's tile already
            # draws it. Remember the cell rather than dropping it: leaving its voxels to the
            # box mesher puts a thin slab where the neighbours are full wedges, and on a
            # hollow roof that reads as a beam laid across the slope. Whether it is safe to
            # claim them depends on a neighbour actually getting a tile, which is not known
            # until every cell has been decided.
            report.cells_empty += 1
            grazed.setdefault(winner, []).append((cell, rows))
            continue

        box = np.empty(7, dtype=np.int64)
        box[:3], box[3:6], box[6] = box_low, box_high, rgb

        # Claim only what the box covers. A cell straddling the end of the shape's extent gets
        # its box clipped, and the material below the clip is not drawn by this tile -- if it
        # were claimed anyway the box mesher would skip it too and it would simply vanish. That
        # is a notch out of the wall under an eave, which is what this looked like.
        inside_box = [row for row in rows
                      if (indices[row] >= box_low).all() and (indices[row] < box_high).all()]
        if len(inside_box) != len(rows):
            report.cells_clipped += 1
        per_ramp.setdefault(winner, []).append((cell, box, inside_box))

    boxes, records = [], []
    for winner, entries in per_ramp.items():
        # A ramp expressed by one or two tiles is not worth a shape record: it costs a tile
        # entity and some NBT for a slope nobody will see.
        if len(entries) < min_boxes:
            report.cells_blocked += len(entries)
            continue
        for _cell, box, rows in entries:
            records.append(_with_box_index(ramps[winner].shape, len(boxes)))
            boxes.append(box)
            taken[rows] = True
            report.cells_claimed += 1

    # Grazed cells keep their voxels. There used to be a second pass here that gave them up
    # when the cell above or below had a tile, on the reasoning that the neighbour's wedge
    # covered them. It cannot: `TileBuilder.splitByBlock` splits per block and every box is
    # clipped to its own cell, so a tile's solid never leaves the block it lives in. Checked
    # against the built geometry on the Wuling roof crop, **0 of 81** such cells were covered
    # and all 81 were holes -- lines of them, ten cells long, straight through the roof.
    #
    # What that pass was really treating was a thin slab left in a groove between full wedges,
    # and the cause of that was the extent stopping mid-block (see `PAD_REPEATS`), not the
    # grazing. Padding fixes it where it happens; deleting material nothing draws never can.

    # Corner tiles are emitted whatever their count: each one stands alone, expressing a
    # single cell that no ramp could, so the min-boxes rule that stops a ramp being spelt out
    # in one or two tiles does not apply.
    surviving = {winner for winner, entries in per_ramp.items() if len(entries) >= min_boxes}
    for cell, record, box, rows, owners in corners:
        # A corner only exists because two ramps meet there, so it means nothing if neither
        # ramp survived the min-boxes rule. Without this a model with no roof at all -- a tree
        # -- picks up a lone corner tile wherever two spurious fits happen to cross, and
        # `--slopes` stops being safe to leave on.
        if not surviving.intersection(owners):
            report.cells_blocked += 1
            continue
        records.append(_with_box_index(record, len(boxes)))
        boxes.append(box)
        taken[rows] = True
        report.cells_claimed += 1
        report.cells_cornered += 1

    report.tiles = len(boxes)
    report.ramps = len(per_ramp)
    if not boxes:
        return np.empty((0, 7), np.int64), np.empty((0, SHAPE_STRIDE), np.int64), taken, report
    return np.array(boxes, np.int64), np.array(records, np.int64), taken, report


CORNER_PROBE = 6
"""Samples per axis when scoring a corner candidate against the solid it should be.

The target comes from the fitted *planes*, not from the cell's own voxels, so it is accurate
well below the voxel size and there is no reason to sample at the voxel grid. Six per axis is
216 points per candidate, and there are 144 candidates per contested cell."""

CORNER_MIN_IOU = 0.90
"""How well a corner shape has to match before it is worth using.

A cell that no shape fits is not a disaster -- it falls back to boxes like any other. Fitting
one badly is worse than not fitting it, because a wrong corner is a visible lie at exactly the
place the eye is drawn to."""


def _dominant_colour(colors, rows):
    """Mode, not mean: adjacent tiles must agree, and averaging invents a colour at the
    boundary between two real ones."""
    counts: dict[int, int] = {}
    for row in rows:
        rgb = int(colors[row])
        counts[rgb] = counts.get(rgb, 0) + 1
    return max(counts.items(), key=lambda item: item[1])[0]


def _fit_corner(indices, rows, owners, ramps, cells_per_block, cell):
    """A shape for a cell that two planes bound. -> (shape record, box low, box high) or None.

    A hip, a valley, a ridge: places where one `SLOPE` is not enough and the earlier design
    simply gave up, which on real roofs was most of what it gave up on. LittleTiles 1.6.37
    carries six shapes rather than 1.6.31's four, and the corner variants are exactly these
    cases.

    Rather than reason about which shape means "hip" and which means "valley" -- the templates
    are not documented and the answer depends on orientation and mirroring anyway -- this
    builds the solid the two planes describe and searches all six shapes at all 24 rotations
    for whichever reproduces it. Scoring against the planes rather than against the cell's
    voxels matters: the planes were fitted from hundreds of samples and are accurate well
    below the voxel size, while the cell itself may only be two voxels across.

    Whether the two planes intersect or unite is decided the same way, by trying both and
    keeping whichever the cell's own material agrees with.
    """
    low = np.array(cell, dtype=np.int64) * cells_per_block
    high = low + cells_per_block

    # Both planes must actually be present in this cell, or there is nothing to corner.
    first, second = ramps[owners[0]], ramps[owners[1]]

    axis = [(np.arange(CORNER_PROBE) + 0.5) / CORNER_PROBE * (high[a] - low[a]) + low[a]
            for a in range(3)]
    probe = np.stack(np.meshgrid(*axis, indexing="ij"), axis=-1).reshape(-1, 3)

    under = []
    for ramp in (first, second):
        under.append(probe[:, ramp.up_axis] <= ramp.surface(probe[:, ramp.run_axis]))
    intersection, union = under[0] & under[1], under[0] | under[1]

    # Which of the two the cell's material actually looks like.
    here = indices[rows].astype(np.float64) + 0.5
    votes = []
    for ramp in (first, second):
        votes.append(here[:, ramp.up_axis] <= ramp.surface(here[:, ramp.run_axis]))
    solid_frac = float(np.mean(votes[0] & votes[1]))
    target = intersection if solid_frac >= 0.5 else union
    if not target.any() or target.all():
        return None                                    # one plane would have done

    # Extent candidates. The cell itself is the obvious one and is almost always wrong: it
    # forces both of the shape's planes to 45 degrees, which caps the match at 0.875 and never
    # clears the threshold. Inheriting a *ramp's* extent is what a hip actually is -- that
    # ramp's own plane, cut by a second -- and it produces exact matches. Measured over 200
    # contested cells: cell extent 0 of 200 above 0.9, ramp extent 131.
    candidates = [(low, (high - low).astype(np.int64))]
    for ramp in (first, second):
        candidates.append((ramp.shape[2:5].copy(), ramp.shape[5:8].copy()))

    best, best_score = None, CORNER_MIN_IOU
    for origin, size in candidates:
        for shape_id in sorted(HALFSPACES):
            for matrix in ORIENTATIONS:
                filled = _inside(shape_id, matrix, origin, size, probe)
                combined = np.count_nonzero(filled | target)
                if not combined:
                    continue
                score = np.count_nonzero(filled & target) / combined
                if score > best_score:
                    best_score, best = score, (shape_id, matrix, origin, size)

    if best is None:
        return None

    shape_id, matrix, origin, size = best
    # The box still has to sit inside whatever extent won, or the mod rejects it.
    box_low = np.maximum(low, origin)
    box_high = np.minimum(high, origin + size)
    if (box_high <= box_low).any():
        return None

    record = np.zeros(SHAPE_STRIDE, dtype=np.int64)
    record[1] = shape_id
    record[2:5] = origin
    record[5:8] = size
    record[8:] = matrix.reshape(-1)
    return record, box_low, box_high


def _with_box_index(shape: np.ndarray, box_index: int) -> np.ndarray:
    out = shape.copy()
    out[0] = box_index
    return out


def _groups(indices, surface, normals, coherence_floor, up_axis):
    """Split the surface voxels into (up, run, direction, pitch bucket) groups.

    Grouping before connected components is what keeps two roofs that touch along a ridge
    from being grown into one region and fitted as a single meaningless plane.
    """
    # `normals.normal` is an axis with no reliable sign -- a hollow shell gives occupancy no
    # way to say which side is outside. Forcing the up component positive makes the *run*
    # component's sign meaningful, and a fall direction is all this needs.
    normal = np.asarray(normals.normal, dtype=np.float64).copy()
    normal[normal[:, up_axis] < 0] *= -1

    usable = surface & (normals.coherence >= coherence_floor)
    if not usable.any():
        return

    up = np.abs(normal[:, up_axis])
    others = [a for a in range(3) if a != up_axis]
    run_axis = np.where(np.abs(normal[:, others[0]]) >= np.abs(normal[:, others[1]]),
                        others[0], others[1])
    ridge_axis = np.where(run_axis == others[0], others[1], others[0])

    rows = np.arange(len(normal))
    ridge = np.abs(normal[rows, ridge_axis])
    run = np.abs(normal[rows, run_axis])

    usable &= (up >= UP_RANGE[0]) & (up <= UP_RANGE[1]) & (ridge <= RIDGE_MAX) & (run > 1e-6)
    if not usable.any():
        return

    # Fall direction: the surface descends the way its normal leans.
    falls_positive = normal[rows, run_axis] > 0
    # Bucket the pitch so that only genuinely similar slopes grow together. 8 buckets over
    # the plausible range is coarse on purpose -- the plane fit refines it afterwards, and a
    # fine bucketing just fragments regions that should have been one roof.
    slope = run / np.maximum(up, 1e-9)
    bucket = np.clip((np.degrees(np.arctan(slope)) / 8.0).astype(np.int64), 0, 16)

    key = (run_axis * 2 + falls_positive.astype(np.int64)) * 32 + bucket
    for value in np.unique(key[usable]):
        members = np.flatnonzero(usable & (key == value))
        if len(members):
            yield (int(run_axis[members[0]]), bool(falls_positive[members[0]]), up_axis), members


_NEIGHBOURS = [(dx, dy, dz)
               for dx in (0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
               if (dx, dy, dz) > (0, 0, 0)]
"""The 13 forward offsets of the 26-neighbourhood.

Face adjacency alone is not enough here. A sloped surface voxelizes to a staircase, and
consecutive treads meet at an edge or a corner rather than a face -- on a 34-degree roof at
quarter-block voxels that split one face into thirty separate strips, each two cells long,
none of them long enough to be worth fitting. Diagonal adjacency is what makes a roof one
region."""


def _components(indices, members):
    """Connected components of ``members`` under 26-neighbour adjacency."""
    if len(members) < 2:
        yield members
        return

    local = indices[members]
    low = local.min(axis=0) - 1
    span = local.max(axis=0) - low + 2
    stride_y, stride_z = int(span[1]), int(span[2])

    lookup = np.full(int(span.prod()), -1, dtype=np.int64)
    shifted = local - low
    flat = (shifted[:, 0] * stride_y + shifted[:, 1]) * stride_z + shifted[:, 2]
    lookup[flat] = np.arange(len(members))

    rows, cols = [], []
    for offset in _NEIGHBOURS:
        probe = shifted + np.array(offset, dtype=np.int64)
        inside = ((probe >= 0) & (probe < span)).all(axis=1)
        flat = np.where(inside, (probe[:, 0] * stride_y + probe[:, 1]) * stride_z + probe[:, 2], 0)
        neighbour = np.where(inside, lookup[flat], -1)
        link = neighbour >= 0
        rows.append(np.flatnonzero(link))
        cols.append(neighbour[link])

    rows, cols = np.concatenate(rows), np.concatenate(cols)
    graph = coo_matrix((np.ones(len(rows), np.int8), (rows, cols)),
                       shape=(len(members), len(members)))
    count, labels = connected_components(graph, directed=False)
    for label in range(count):
        yield members[labels == label]


def _fit_ramp(indices, normals, component, group, min_run, tolerance, cells_per_block=1):
    """Fit one plane through a component's own surface samples.

    The roof case: the voxels *are* the sloped surface, so the sub-voxel centroids the normal
    pass recorded are the thing to fit.
    """
    run_axis, falls_positive, up_axis = group
    points = normals.centroid[component]
    return _ramp_from_samples(
        indices, component, run_axis, up_axis,
        points[:, run_axis], points[:, up_axis], np.maximum(normals.weight[component], 1e-9),
        falls_positive, min_run, tolerance, cells_per_block,
    )


def _ramp_from_samples(indices, component, run_axis, up_axis, run, height, weights,
                       falls_positive, min_run, tolerance, cells_per_block=1):
    """Turn (run, height) samples into a plane and the cutout that expresses it.

    ``falls_positive`` is the fall direction the caller already believes, or None when it has
    no independent opinion and the fit alone decides.
    """
    ridge_axis = 3 - run_axis - up_axis

    run_lo, run_hi = int(np.floor(run.min())), int(np.ceil(run.max()))
    run_cells = run_hi - run_lo
    if run_cells < min_run:
        return None

    # Weighted least squares for height = gradient * run + intercept.
    total = weights.sum()
    mean_run = float((run * weights).sum() / total)
    mean_height = float((height * weights).sum() / total)
    spread = float((weights * (run - mean_run) ** 2).sum())
    if spread <= 1e-9:
        return None
    gradient = float((weights * (run - mean_run) * (height - mean_height)).sum() / spread)

    # Express the pitch as the simplest fraction that the run can carry, then scale it up to
    # cover the component. Rounding `gradient * run_cells` instead would tie the pitch to
    # whatever length this particular region happened to have -- two faces of the same roof
    # would get 15/23 and 16/24, a 0.9-degree disagreement, and meet at the ridge with a
    # visible kink. Going through the fraction gives both of them 2/3.
    ratio = Fraction(abs(gradient)).limit_denominator(max(run_cells, 1))
    if ratio.numerator < 1:
        return None

    # Hold the fitted plane to the same band its evidence had to satisfy.
    #
    # `UP_RANGE` gates the voxels that seed a ramp, but nothing was checking the plane those
    # voxels produced, and the two can disagree badly. A terrace -- a flat roof stepping down
    # once across its width -- is made of faces every one of which is steep enough to pass the
    # seed gate, while the trend through them is nearly level. That was being fitted as a
    # 25-block ramp at 2 degrees, whose wedge is a few percent solid and renders as a stack of
    # thin sheets rather than as a roof.
    up_component = 1.0 / math.hypot(1.0, float(ratio))
    if not UP_RANGE[0] <= up_component <= UP_RANGE[1]:
        return None
    repeats = -(-run_cells // ratio.denominator)
    rise_cells = ratio.numerator * repeats
    extent_cells = ratio.denominator * repeats

    # The normal said which way this group falls; the plane fit is the second opinion. When
    # they disagree the component is not the clean ramp it looked like -- usually two faces
    # that met at a ridge and grew together -- so drop it rather than fit the average.
    descends_positive = gradient < 0
    if falls_positive is not None and descends_positive != falls_positive:
        return None

    # Cell-align the shape's top edge. Every box it names has to sit wholly inside its extent
    # -- the mod rejects one that escapes, and a clipped wedge would render smaller than the
    # box selecting it -- so the ramp's ends land on cell boundaries by construction.
    slope = float(ratio) * (-1 if descends_positive else 1)
    intercept = mean_height - slope * mean_run
    top = int(round(max(slope * run_lo + intercept, slope * run_hi + intercept)))
    if top - rise_cells < 0:
        return None

    origin = np.zeros(3, dtype=np.int64)
    size = np.zeros(3, dtype=np.int64)
    ridge_lo = int(indices[component][:, ridge_axis].min())
    ridge_hi = int(indices[component][:, ridge_axis].max()) + 1

    # The extent may run past the component; that costs nothing, since boxes are only emitted
    # where the surface actually is, and it is what lets the pitch stay an exact fraction.
    origin[run_axis] = run_lo if descends_positive else run_hi - extent_cells
    size[run_axis] = extent_cells
    origin[up_axis], size[up_axis] = top - rise_cells, rise_cells
    origin[ridge_axis], size[ridge_axis] = ridge_lo, ridge_hi - ridge_lo

    # Measure and select boxes against the shape the mod will actually build, not against the
    # least-squares plane it came from. Those differ by the snapping, and letting them drift
    # apart is how a box ends up naming a cell the wedge never reaches.
    #
    # The wedge is full at base z = 0 and empty at z = 1, and `slope_rotation` sends base z to
    # +run for a descending ramp and to -run for an ascending one -- so the high end is
    # whichever end of the run the shape's own z = 0 landed on.
    extent_lo = int(origin[run_axis])

    def surface(at_run):
        along = (at_run - extent_lo) if descends_positive else (extent_lo + extent_cells - at_run)
        return top - rise_cells * along / extent_cells

    residual = float(np.percentile(np.abs(height - surface(run)), 95))
    if residual > tolerance:
        return None

    orientation, matrix = slope_rotation(run_axis, descends_positive, up_axis)

    # Widen the extent so every block cell holding this ramp's material has somewhere legal to
    # put a box. See `PAD_REPEATS`: extending along the fall line by whole pitch repeats leaves
    # `surface` describing exactly the same line -- the rise and the run grow in the fitted
    # ratio, so their quotient does not move -- which is why `surface` above is left alone.
    bounds = np.stack([origin.copy(), size.copy()])
    repeats = PAD_REPEATS
    while repeats and origin[up_axis] - repeats * ratio.numerator < 0:
        repeats -= 1                                   # never push the wedge below the model
    origin[run_axis] -= repeats * ratio.denominator
    size[run_axis] += 2 * repeats * ratio.denominator
    origin[up_axis] -= repeats * ratio.numerator
    size[up_axis] += 2 * repeats * ratio.numerator

    # The ridge is a pure prism direction, so snapping it is free: no plane depends on where
    # the extent ends, and it costs only the cells the ramp already covers.
    ridge_high = origin[ridge_axis] + size[ridge_axis]
    origin[ridge_axis] = (origin[ridge_axis] // cells_per_block) * cells_per_block
    ridge_high = -(-ridge_high // cells_per_block) * cells_per_block
    size[ridge_axis] = ridge_high - origin[ridge_axis]

    record = np.zeros(SHAPE_STRIDE, dtype=np.int64)
    record[1] = SLOPE
    record[2:5] = origin
    record[5:8] = size
    record[8:] = matrix.reshape(-1)
    return Ramp(
        shape=record,
        bounds=bounds,
        run_axis=run_axis,
        up_axis=up_axis,
        ridge_axis=ridge_axis,
        matrix=matrix,
        surface=surface,
        residual=residual,
    )
