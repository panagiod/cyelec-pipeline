"""Wall-first architectural blueprint CV segmentation, doorway detection & source-plan cross-check.

Operates deterministically on grayscale scanned architectural floor plans using pure NumPy,
SciPy ndimage morphology, and Shapely orthogonal polygon geometry (zero ML weights or external
network calls).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy import ndimage
from shapely.geometry import box as shapely_box
from shapely.ops import unary_union

from cyelec.models.building import RoomType

_DIM_NUMBER_RE = re.compile(r"(?<![+±-])\b(\d{1,2}\.\d{2})\b")


class OcrRoomLabel(TypedDict):
    """Typed OCR label detection anchored in canvas pixel coordinates."""

    text: str
    kind: Literal["room", "void", "pool"]
    rtype: RoomType | None
    cx: float
    cy: float
    conf: float


class UnassignedChamber(BaseModel):
    """Enclosed interior chamber in the source blueprint not yet assigned to a room."""

    model_config = ConfigDict(extra="forbid")

    x0_px: float
    y0_px: float
    x1_px: float
    y1_px: float
    area_m2: float = Field(ge=0.0)


class FloorCrossCheck(BaseModel):
    """Quantitative cross-check comparing extracted rooms against the source architectural page."""

    model_config = ConfigDict(extra="forbid")

    source_footprint_m2: float = Field(ge=0.0)
    extracted_rooms_m2: float = Field(ge=0.0)
    footprint_coverage_pct: float = Field(ge=0.0, le=100.0)
    ocr_confirmed_count: int = Field(ge=0)
    wall_inferred_count: int = Field(ge=0)
    voids_excluded_count: int = Field(default=0, ge=0)
    voids_excluded_m2: float = Field(default=0.0, ge=0.0)
    doors_detected_count: int = Field(default=0, ge=0)
    unassigned_chambers: list[UnassignedChamber] = Field(default_factory=list)
    detected_features: list[str] = Field(default_factory=list)
    printed_max_span_m: float | None = None
    measured_footprint_span_m: float | None = None
    scale_deviation_pct: float | None = None
    scale_verified: bool = True
    status: Literal["pass", "review", "incomplete"] = "review"
    notes: list[str] = Field(default_factory=list)


@dataclass
class SegmentedChamber:
    """Single wall-bounded interior chamber extracted directly from blueprint structural walls."""

    cid: int
    mask: np.ndarray
    area_m2: float
    box: tuple[int, int, int, int]
    texture: Literal["plain", "veranda_hatch", "stair", "lift_x"]
    touches_outer_perimeter: bool = False
    labels: list[OcrRoomLabel] = field(default_factory=list)


@dataclass
class WallSegmentationResult:
    """Intermediate structural segmentation output for one scanned floor plan page."""

    roi: np.ndarray
    barriers: np.ndarray
    sealed: np.ndarray
    draw_bounds: tuple[int, int, int, int]
    chambers: list[SegmentedChamber]
    doors_px: list[tuple[float, float]]
    underlay_segments_px: list[tuple[float, float, float, float]]
    measured_footprint_span_m: float | None


def _rect_line_op(op: Any, img: np.ndarray, rows: int, cols: int) -> np.ndarray:
    out = img
    if cols > 1:
        out = op(out, structure=np.ones((1, cols), dtype=bool))
    if rows > 1:
        out = op(out, structure=np.ones((rows, 1), dtype=bool))
    return out


def _rect_opening(img: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Binary opening by a ``rows x cols`` all-ones rectangle via separable 1-D passes.

    A rectangle is the Minkowski sum of a row and a column segment, so eroding/dilating by
    each 1-D segment in turn is bit-identical to ``ndimage.binary_opening`` with
    ``np.ones((rows, cols))`` (same origins & zero border) at ``O(rows + cols)`` per pixel
    instead of ``O(rows * cols)``.
    """
    if rows <= 1 or cols <= 1:
        return np.asarray(
            ndimage.binary_opening(img, structure=np.ones((rows, cols), dtype=bool)), dtype=bool
        )
    eroded = _rect_line_op(ndimage.binary_erosion, img, rows, cols)
    return np.asarray(_rect_line_op(ndimage.binary_dilation, eroded, rows, cols), dtype=bool)


def _rect_closing(img: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Binary closing by a ``rows x cols`` all-ones rectangle via separable 1-D passes."""
    if rows <= 1 or cols <= 1:
        return np.asarray(
            ndimage.binary_closing(img, structure=np.ones((rows, cols), dtype=bool)), dtype=bool
        )
    dilated = _rect_line_op(ndimage.binary_dilation, img, rows, cols)
    return np.asarray(_rect_line_op(ndimage.binary_erosion, dilated, rows, cols), dtype=bool)


def detect_drawing_bounds(gray_arr: np.ndarray) -> tuple[int, int, int, int]:
    """Locate the main architectural drawing frame, excluding title block & footer when present."""
    h, w = gray_arr.shape
    margin_x = max(8, int(w * 0.02))
    margin_y = max(8, int(h * 0.02))
    dark = gray_arr < 185

    # Find strong vertical title-block divider line in rightmost 26% of sheet
    # (7px horizontal max-filter handles slightly skewed scanned A1/A3 permit plots)
    inner_dark = dark[margin_y : max(margin_y + 1, h - margin_y), :]
    col_density = inner_dark.mean(axis=0)
    col_density_skew = ndimage.maximum_filter1d(inner_dark, size=7, axis=1).mean(axis=0)
    x_start = int(w * 0.74)
    x_end = int(w * 0.94)
    tb_candidates = [
        x
        for x in range(x_start, x_end)
        if float(col_density[x]) > 0.50 or float(col_density_skew[x]) > 0.65
    ]
    draw_x1 = min(tb_candidates) - 10 if tb_candidates else (w - margin_x)
    draw_x1 = max(margin_x + 40, min(w - margin_x, draw_x1))

    # Find strong horizontal footer divider line in bottom 20% of sheet
    sub_dark = dark[:, margin_x : max(margin_x + 1, draw_x1)]
    row_density = sub_dark.mean(axis=1)
    row_density_skew = ndimage.maximum_filter1d(sub_dark, size=7, axis=0).mean(axis=1)
    y_start = int(h * 0.80)
    y_end = int(h * 0.96)
    ft_candidates = [
        y
        for y in range(y_start, y_end)
        if float(row_density[y]) > 0.45 or float(row_density_skew[y]) > 0.62
    ]
    draw_y1 = min(ft_candidates) - 8 if ft_candidates else (h - margin_y)
    draw_y1 = max(margin_y + 40, min(h - margin_y, draw_y1))
    return (margin_x, margin_y, draw_x1, draw_y1)


def _has_periodic_stair_treads(sub: np.ndarray, mm_per_px: float) -> bool:
    """Detect >=6 evenly spaced 1D parallel stair tread lines (160-400 mm pitch) on raster patch."""
    if mm_per_px <= 0.0 or sub.shape[0] < 18 or sub.shape[1] < 18:
        return False
    min_gap_px = max(2, round(160.0 / mm_per_px))
    max_gap_px = max(min_gap_px + 2, round(400.0 / mm_per_px))
    axis_periodic = [False, False]
    for axis in (0, 1):
        profile = sub.mean(axis=axis)
        if profile.size < 14:
            continue
        peaks: list[int] = []
        thresh = max(0.34, float(profile.mean()) + 0.16)
        i = 1
        while i < profile.size - 1:
            is_local_peak = (
                profile[i] >= thresh
                and profile[i] >= profile[i - 1]
                and profile[i] >= profile[i + 1]
            )
            if is_local_peak and (not peaks or (i - peaks[-1]) >= min_gap_px):
                peaks.append(i)
            i += 1
        if len(peaks) < 6:
            continue
        gaps = [peaks[k + 1] - peaks[k] for k in range(len(peaks) - 1)]
        valid = [g for g in gaps if min_gap_px <= g <= max_gap_px]
        if len(valid) >= 5:
            mean_g = sum(valid) / len(valid)
            var_g = sum((g - mean_g) ** 2 for g in valid) / len(valid)
            if mean_g > 0.0 and (float(np.sqrt(var_g)) / mean_g) <= 0.30:
                axis_periodic[axis] = True
    # True staircases are 1D parallel runs; both axes periodic indicates a 2D floor tile grid!
    return axis_periodic[0] ^ axis_periodic[1]


def _has_lift_diagonal_cross(sub: np.ndarray, area_m2: float) -> bool:
    """Detect universal elevator shaft diagonal X cross inside a compact chamber."""
    if not (1.5 <= area_m2 <= 8.0):
        return False
    h, w = sub.shape
    if min(h, w) < 16 or (max(h, w) / max(min(h, w), 1)) > 1.8:
        return False
    overall_ink = float(sub.mean())
    if overall_ink < 0.04 or overall_ink > 0.36:
        return False
    # Sample 24 interior steps along both main diagonals (avoiding outer 12% wall edges)
    n_steps = 24
    hits_d1 = 0
    hits_d2 = 0
    for k in range(3, n_steps - 2):
        t = k / float(n_steps)
        x = int(t * (w - 1))
        y1 = int(t * (h - 1))
        y2 = int((1.0 - t) * (h - 1))
        patch1 = sub[max(0, y1 - 2) : min(h, y1 + 3), max(0, x - 2) : min(w, x + 3)]
        patch2 = sub[max(0, y2 - 2) : min(h, y2 + 3), max(0, x - 2) : min(w, x + 3)]
        if bool((patch1 > 0.5).any()):
            hits_d1 += 1
        if bool((patch2 > 0.5).any()):
            hits_d2 += 1
    total = n_steps - 5
    return (hits_d1 / total) >= 0.58 and (hits_d2 / total) >= 0.58


def _classify_chamber_texture(
    roi: np.ndarray,
    mask: np.ndarray,
    box: tuple[int, int, int, int],
    *,
    mm_per_px: float = 0.0,
    area_m2: float = 0.0,
) -> Literal["plain", "veranda_hatch", "stair", "lift_x"]:
    """Distinguish lift-shaft X, periodic parallel stair treads & diagonal veranda cross-hatch."""
    x0, y0, x1, y1 = box
    sub = roi[y0:y1, x0:x1].astype(np.float32)
    m = mask[y0:y1, x0:x1]
    if sub.size < 100 or not bool(m.any()):
        return "plain"

    if _has_lift_diagonal_cross(sub, area_m2):
        return "lift_x"
    if (
        mm_per_px > 0.0
        and 2.5 <= area_m2 <= 22.0
        and _has_periodic_stair_treads(sub * m.astype(np.float32), mm_per_px)
    ):
        return "stair"

    ink = float(sub[m].mean())
    if ink < 0.14:
        return "plain"

    diag1 = (
        float(np.mean(sub[:-2, :-2] * sub[2:, 2:]))
        if sub.shape[0] > 3 and sub.shape[1] > 3
        else 0.0
    )
    diag2 = (
        float(np.mean(sub[:-2, 2:] * sub[2:, :-2]))
        if sub.shape[0] > 3 and sub.shape[1] > 3
        else 0.0
    )
    orth_v = float(np.mean(sub[:-3, :] * sub[3:, :])) if sub.shape[0] > 4 else 0.0
    orth_h = float(np.mean(sub[:, :-3] * sub[:, 3:])) if sub.shape[1] > 4 else 0.0
    diag_score = (diag1 + diag2) * 0.5
    orth_score = max(orth_v, orth_h)

    if diag_score > orth_score * 0.90 and diag_score > 0.045:
        return "veranda_hatch"
    aspect = max(sub.shape) / max(min(sub.shape), 1)
    if (
        (mm_per_px <= 0.0 or 3.0 <= area_m2 <= 14.0)
        and aspect >= 1.50
        and orth_score > max(0.11, diag_score * 1.90)
        and ink > 0.28
    ):
        return "stair"
    return "plain"


def _extract_doorway_points(
    barriers: np.ndarray,
    sealed: np.ndarray,
    interior_mask: np.ndarray,
    px_per_m: float,
) -> list[tuple[float, float]]:
    """Detect doorway centers where collinear closing bridged a 0.6-1.45 m wall gap."""
    bridges = sealed & (~barriers)
    # Keep only bridges immediately adjacent to the enclosed building interior
    near_int = ndimage.binary_dilation(interior_mask, iterations=4)
    bridges = bridges & near_int
    lbl, n = ndimage.label(bridges)
    if n == 0:
        return []

    min_len = max(12.0, px_per_m * 0.55)
    max_len = max(min_len + 8.0, px_per_m * 1.55)
    max_thick = max(8.0, px_per_m * 0.45)

    doors: list[tuple[float, float]] = []
    slices = ndimage.find_objects(lbl)
    for slc in slices:
        if slc is None:
            continue
        ys, xs = slc
        bh = float(ys.stop - ys.start)
        bw = float(xs.stop - xs.start)
        long_side = max(bw, bh)
        short_side = min(bw, bh)
        if not (min_len <= long_side <= max_len and short_side <= max_thick):
            continue
        cx = round((xs.start + xs.stop) * 0.5, 1)
        cy = round((ys.start + ys.stop) * 0.5, 1)
        if not any(
            abs(cx - dx) < px_per_m * 0.6 and abs(cy - dy) < px_per_m * 0.6 for dx, dy in doors
        ):
            doors.append((cx, cy))
        if len(doors) >= 48:
            break
    return doors


def _extract_underlay_segments(
    barriers: np.ndarray, px_per_m: float, max_segments: int = 180
) -> list[tuple[float, float, float, float]]:
    """Extract clean horizontal & vertical structural wall underlay lines in canvas pixels."""
    min_run = max(14, round(px_per_m * 0.50))
    h_runs = _rect_opening(barriers, 2, min_run)
    v_runs = _rect_opening(barriers, min_run, 2)
    segs: list[tuple[float, float, float, float]] = []

    lbl_h, _ = ndimage.label(h_runs)
    for slc in ndimage.find_objects(lbl_h):
        if slc is None:
            continue
        ys, xs = slc
        if xs.stop - xs.start >= min_run:
            ym = round((ys.start + ys.stop) * 0.5, 1)
            segs.append((float(xs.start), ym, float(xs.stop), ym))

    lbl_v, _ = ndimage.label(v_runs)
    for slc in ndimage.find_objects(lbl_v):
        if slc is None:
            continue
        ys, xs = slc
        if ys.stop - ys.start >= min_run:
            xm = round((xs.start + xs.stop) * 0.5, 1)
            segs.append((xm, float(ys.start), xm, float(ys.stop)))

    # Keep longest structural wall strokes first
    segs.sort(key=lambda s: -max(abs(s[2] - s[0]), abs(s[3] - s[1])))
    return segs[:max_segments]


def _run_wall_segmentation_pass(
    gray_arr: np.ndarray,
    *,
    mm_per_px: float,
    draw_bounds: tuple[int, int, int, int],
    dark_thresh: int = 185,
    min_bar_factor: float = 0.58,
    solid_thick: int = 2,
    door_m: float = 1.25,
) -> WallSegmentationResult:
    """Execute one morphological wall-barrier + doorway-closing + chamber flood-fill pass."""
    px_per_m = 1000.0 / max(mm_per_px, 1.0)
    margin_x, margin_y, draw_x1, draw_y1 = draw_bounds

    dark = gray_arr < dark_thresh
    roi = np.zeros_like(dark)
    roi[margin_y:draw_y1, margin_x:draw_x1] = dark[margin_y:draw_y1, margin_x:draw_x1]
    roi_area_px = max(1, (draw_x1 - margin_x) * (draw_y1 - margin_y))

    if int(roi.sum()) < 200:
        empty = np.zeros_like(roi)
        return WallSegmentationResult(
            roi=roi,
            barriers=empty,
            sealed=empty,
            draw_bounds=draw_bounds,
            chambers=[],
            doors_px=[],
            underlay_segments_px=[],
            measured_footprint_span_m=None,
        )

    # 1. Double-line glazing/partition + thick masonry barrier detector:
    # Single 1px dimension lines & furniture edges fail the 3px opening after perpendicular closing;
    # 10cm double-line partitions, 25cm walls & multi-line glass sliders fuse into solid >=3px bars!
    min_bar = max(12, round(px_per_m * min_bar_factor))
    fuse_gap = max(7, min(11, round(px_per_m * 0.30)))
    h_fused = _rect_closing(roi, fuse_gap, 1)
    h_bars = _rect_opening(h_fused, 3, min_bar)
    v_fused = _rect_closing(roi, 1, fuse_gap)
    v_bars = _rect_opening(v_fused, min_bar, 3)

    # Subtract fat filled cross-hatch blobs (> 8px interior distance) so verandas stay open
    dist_h = ndimage.distance_transform_edt(h_bars)
    dist_v = ndimage.distance_transform_edt(v_bars)
    hatch_fill = ndimage.binary_dilation((dist_h > 8.0) | (dist_v > 8.0), iterations=7)

    solid_len = max(10, int(px_per_m * 0.40))
    true_solid = _rect_opening(roi, solid_thick, solid_len) | _rect_opening(
        roi, solid_len, solid_thick
    )
    barriers = true_solid | ((h_bars | v_bars) & (~hatch_fill))

    # Drop tiny disconnected specks (< 80 px area)
    lbl_b, n_b = ndimage.label(barriers)
    if n_b > 0:
        # Per-label pixel counts in one O(N) pass (barriers is boolean, so sum == count).
        sizes_b = np.bincount(lbl_b.ravel(), minlength=n_b + 1)
        min_speck = 80.0 if solid_thick >= 2 else 40.0
        keep = sizes_b >= min_speck
        keep[0] = False
        barriers = keep[lbl_b]

    # 2. Collinearly seal standard 0.8-1.35 m doorway gaps
    door_px = max(16, round(px_per_m * door_m))
    sealed = barriers | _rect_closing(barriers, 3, door_px) | _rect_closing(barriers, door_px, 3)
    dist_s = ndimage.distance_transform_edt(sealed)
    sealed = barriers | (sealed & (~ndimage.binary_dilation(dist_s > 9.0, iterations=8)))

    # 3. Flood-fill from sheet border to isolate enclosed building interior
    free = ~sealed
    lbl_all, _ = ndimage.label(free)
    border_lbls = (
        set(np.unique(lbl_all[0, :]).tolist())
        | set(np.unique(lbl_all[-1, :]).tolist())
        | set(np.unique(lbl_all[:, 0]).tolist())
        | set(np.unique(lbl_all[:, -1]).tolist())
    )
    outside_mask = np.isin(lbl_all, list(border_lbls))
    interior_free = (~outside_mask) & free

    chambers_clean = _rect_opening(interior_free, 5, 5)
    lbl_ch, n_ch = ndimage.label(chambers_clean)

    # Dilate outside mask slightly to detect peripheral chambers (verandas / outer bays)
    near_outside = ndimage.binary_dilation(outside_mask, iterations=max(8, int(px_per_m * 0.45)))

    chambers: list[SegmentedChamber] = []
    px_area_m2 = (mm_per_px / 1000.0) ** 2
    ch_sizes = np.bincount(lbl_ch.ravel(), minlength=n_ch + 1)
    ch_slices = ndimage.find_objects(lbl_ch)
    for cid in range(1, n_ch + 1):
        area_px = float(ch_sizes[cid])
        if area_px > 0.78 * roi_area_px:
            # Reject outer sheet border frame mistakenly enclosed as one giant room
            continue
        area_m2 = area_px * px_area_m2
        if area_m2 < 1.4:
            continue
        slc = ch_slices[cid - 1]
        if slc is None:
            continue
        ys_sl, xs_sl = slc
        x0, x1 = int(xs_sl.start), int(xs_sl.stop) - 1
        y0, y1 = int(ys_sl.start), int(ys_sl.stop) - 1
        w_m = (x1 - x0) * mm_per_px / 1000.0
        h_m = (y1 - y0) * mm_per_px / 1000.0
        if min(w_m, h_m) < 0.85:
            continue
        m = np.zeros(lbl_ch.shape, dtype=bool)
        m[slc] = lbl_ch[slc] == cid
        tex = _classify_chamber_texture(
            roi, m, (x0, y0, x1, y1), mm_per_px=mm_per_px, area_m2=area_m2
        )
        touches_outer = bool((m & near_outside).any())
        chambers.append(
            SegmentedChamber(
                cid=cid,
                mask=m,
                area_m2=round(area_m2, 2),
                box=(x0, y0, x1, y1),
                texture=tex,
                touches_outer_perimeter=touches_outer,
            )
        )

    doors_px = _extract_doorway_points(barriers, sealed, interior_free, px_per_m)
    underlay_segs = _extract_underlay_segments(barriers, px_per_m)

    measured_span: float | None = None
    if chambers:
        all_x0 = min(c.box[0] for c in chambers)
        all_x1 = max(c.box[2] for c in chambers)
        all_y0 = min(c.box[1] for c in chambers)
        all_y1 = max(c.box[3] for c in chambers)
        span_x_m = (all_x1 - all_x0) * mm_per_px / 1000.0
        span_y_m = (all_y1 - all_y0) * mm_per_px / 1000.0
        measured_span = round(max(span_x_m, span_y_m), 2)

    return WallSegmentationResult(
        roi=roi,
        barriers=barriers,
        sealed=sealed,
        draw_bounds=draw_bounds,
        chambers=chambers,
        doors_px=doors_px,
        underlay_segments_px=underlay_segs,
        measured_footprint_span_m=measured_span,
    )


def segment_blueprint_walls_and_chambers(
    gray_arr: np.ndarray,
    *,
    mm_per_px: float,
) -> WallSegmentationResult:
    """Segment double-line/solid structural walls, doorways & enclosed architectural chambers."""
    draw_bounds = detect_drawing_bounds(gray_arr)
    primary = _run_wall_segmentation_pass(
        gray_arr,
        mm_per_px=mm_per_px,
        draw_bounds=draw_bounds,
        dark_thresh=185,
        min_bar_factor=0.58,
        solid_thick=2,
        door_m=1.25,
    )
    if primary.chambers:
        return primary
    if gray_arr.size == 0 or (int(gray_arr.max()) - int(gray_arr.min())) < 10:
        return primary

    # Adaptive fallback for faint grey-wall or thin-line raster floor plans
    mx0, my0, mx1, my1 = draw_bounds
    sub = gray_arr[my0:my1, mx0:mx1]
    bg_p75 = float(np.percentile(sub, 75)) if sub.size > 0 else 250.0
    alt_thresh = min(218, max(165, int(bg_p75 - 26)))
    fallback = _run_wall_segmentation_pass(
        gray_arr,
        mm_per_px=mm_per_px,
        draw_bounds=draw_bounds,
        dark_thresh=alt_thresh,
        min_bar_factor=0.42,
        solid_thick=1,
        door_m=1.40,
    )
    return fallback if fallback.chambers else primary


def mask_to_orthogonal_polygon(mask: np.ndarray, *, step: int = 4) -> list[tuple[float, float]]:
    """Convert a binary room mask into a crisp wall-hugging orthogonal polygon in canvas pixels."""
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return []
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    rects = []
    for y in range(y0, y1 + 1, step):
        y_end = min(y + step, y1 + 1)
        band = mask[y:y_end, x0 : x1 + 1].any(axis=0)
        # Vectorized run-length edges: +1 = run start, -1 = run end (exclusive); a run reaching
        # the band end closes at len(band) == x1 + 1 - x0, matching the original scalar loop.
        edges = np.diff(np.concatenate(([0], band.view(np.int8), [0])))
        for rs, re_ in zip(
            np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist(), strict=True
        ):
            rects.append(shapely_box(x0 + rs, y, x0 + re_, y_end))

    if not rects:
        return [
            (float(x0), float(y0)),
            (float(x1), float(y0)),
            (float(x1), float(y1)),
            (float(x0), float(y1)),
        ]
    geom = unary_union(rects)
    if geom.geom_type == "MultiPolygon":
        geom = max(geom.geoms, key=lambda g: g.area)
    simp = geom.simplify(10.0, preserve_topology=True)
    if simp.geom_type != "Polygon" or simp.is_empty:
        simp = geom.envelope
    coords = list(simp.exterior.coords)[:-1]
    # Enforce <= 48 vertices for clean CAD export
    if len(coords) > 48:
        simp = geom.simplify(18.0, preserve_topology=True)
        if simp.geom_type == "Polygon" and not simp.is_empty:
            coords = list(simp.exterior.coords)[:-1]
    return [(round(float(cx), 1), round(float(cy), 1)) for cx, cy in coords]


def orthogonal_partition_chamber(
    mask: np.ndarray, labels: list[OcrRoomLabel]
) -> list[tuple[OcrRoomLabel, np.ndarray]]:
    """Partition an open-plan chamber cleanly using 90-degree axis cuts between label centroids."""
    if len(labels) <= 1:
        return [(labels[0], mask)] if labels else []

    def _split(
        sub_mask: np.ndarray, sub_lbs: list[OcrRoomLabel]
    ) -> list[tuple[OcrRoomLabel, np.ndarray]]:
        if len(sub_lbs) == 1:
            return [(sub_lbs[0], sub_mask)]
        xs = [lb["cx"] for lb in sub_lbs]
        ys = [lb["cy"] for lb in sub_lbs]
        if (max(xs) - min(xs)) >= (max(ys) - min(ys)):
            ordered = sorted(sub_lbs, key=lambda item: item["cx"])
            gaps = [(ordered[i + 1]["cx"] - ordered[i]["cx"], i) for i in range(len(ordered) - 1)]
            _, idx = max(gaps)
            cut = round((ordered[idx]["cx"] + ordered[idx + 1]["cx"]) * 0.5)
            left_m = sub_mask.copy()
            left_m[:, cut:] = False
            right_m = sub_mask.copy()
            right_m[:, :cut] = False
            return _split(left_m, ordered[: idx + 1]) + _split(right_m, ordered[idx + 1 :])

        ordered = sorted(sub_lbs, key=lambda item: item["cy"])
        gaps = [(ordered[i + 1]["cy"] - ordered[i]["cy"], i) for i in range(len(ordered) - 1)]
        _, idx = max(gaps)
        cut = round((ordered[idx]["cy"] + ordered[idx + 1]["cy"]) * 0.5)
        top_m = sub_mask.copy()
        top_m[cut:, :] = False
        bot_m = sub_mask.copy()
        bot_m[:cut, :] = False
        return _split(top_m, ordered[: idx + 1]) + _split(bot_m, ordered[idx + 1 :])

    return _split(mask, labels)


_DIM_COMMA_OR_DOT_RE = re.compile(r"(?<![+±-])\b(\d{1,2}[.,]\d{2})\b")
_DIM_EXPLICIT_MM_RE = re.compile(r"(?<![+±-])\b(\d{4,5})\s*mm\b", re.IGNORECASE)
_DIM_EXPLICIT_CM_RE = re.compile(r"(?<![+±-])\b(\d{3,4})\s*cm\b", re.IGNORECASE)
_DIM_BARE_INT_RE = re.compile(r"(?<![+±\-/.,])\b(\d{3,5})\b(?![.,]\d)")


def extract_printed_max_span_m(raw_ocr_texts: list[str]) -> float | None:
    """Extract the largest plausible overall building dimension (6.0-60.0 m) printed on the plan."""
    dims: list[float] = []
    has_cm_hint = any(re.search(r"\bcm\b", t, re.IGNORECASE) for t in raw_ocr_texts)
    for txt in raw_ocr_texts:
        for m in _DIM_COMMA_OR_DOT_RE.finditer(txt):
            val = float(m.group(1).replace(",", "."))
            if 6.0 <= val <= 60.0:
                dims.append(val)
        for m in _DIM_EXPLICIT_MM_RE.finditer(txt):
            val_m = float(m.group(1)) / 1000.0
            if 6.0 <= val_m <= 60.0:
                dims.append(val_m)
        for m in _DIM_EXPLICIT_CM_RE.finditer(txt):
            val_m = float(m.group(1)) / 100.0
            if 6.0 <= val_m <= 60.0:
                dims.append(val_m)
        for m in _DIM_BARE_INT_RE.finditer(txt):
            iv = int(m.group(1))
            if 6000 <= iv <= 60000 and iv % 5 == 0:
                dims.append(iv / 1000.0)
            elif has_cm_hint and 600 <= iv <= 5995 and iv % 5 == 0 and not (1900 <= iv <= 2100):
                dims.append(iv / 100.0)
    return round(max(dims), 2) if dims else None


def build_floor_cross_check(
    *,
    floor: str,
    chambers: list[SegmentedChamber],
    covered_interior_area_m2: float,
    total_extracted_area_m2: float,
    ocr_confirmed_count: int,
    wall_inferred_count: int,
    voids_excluded_count: int,
    voids_excluded_m2: float,
    doors_detected_count: int,
    unassigned_chambers: list[UnassignedChamber],
    detected_features: list[str],
    measured_footprint_span_m: float | None,
    printed_max_span_m: float | None,
) -> FloorCrossCheck:
    """Compute quantitative cross-check comparing extracted electrical rooms vs source blueprint."""
    source_footprint_m2 = round(max(0.0, sum(c.area_m2 for c in chambers) - voids_excluded_m2), 2)
    if source_footprint_m2 > 0.5:
        coverage_pct = round(
            min(100.0, (covered_interior_area_m2 / source_footprint_m2) * 100.0), 1
        )
    elif total_extracted_area_m2 > 0.5:
        coverage_pct = 100.0
    else:
        coverage_pct = 0.0

    scale_dev: float | None = None
    scale_ok = True
    notes: list[str] = []

    if (
        printed_max_span_m is not None
        and measured_footprint_span_m is not None
        and printed_max_span_m > 0
    ):
        # Compare against overall building footprint span first; if Tesseract only read an interior
        # room dimension (e.g. 10.95 m inside a 28 m floor), verify against chamber bounding spans.
        overall_dev = (
            abs(measured_footprint_span_m - printed_max_span_m) / printed_max_span_m * 100.0
        )
        span_px = (
            max(
                1,
                max(ch.box[2] for ch in chambers) - min(ch.box[0] for ch in chambers),
                max(ch.box[3] for ch in chambers) - min(ch.box[1] for ch in chambers),
            )
            if chambers
            else 1
        )
        m_per_px = measured_footprint_span_m / span_px
        chamber_spans = [
            max((c.box[2] - c.box[0]) * m_per_px, (c.box[3] - c.box[1]) * m_per_px)
            for c in chambers
        ]
        best_room_dev = min(
            (abs(sp - printed_max_span_m) / printed_max_span_m * 100.0 for sp in chamber_spans),
            default=overall_dev,
        )
        effective_dev = min(overall_dev, best_room_dev)
        scale_dev = round(effective_dev, 1)
        if scale_dev > 40.0:
            scale_ok = False
            notes.append(
                f"{floor}: Calibrated span ({measured_footprint_span_m:.1f} m) differs by "
                f"{scale_dev:.0f}% from printed {printed_max_span_m:.1f} m — verify scale."
            )

    if voids_excluded_count > 0:
        notes.append(
            f"{floor}: Excluded {voids_excluded_count} double-height void(s) "
            f"({voids_excluded_m2:.1f} m², e.g. OPEN DOWN) from electrical wiring."
        )
    if wall_inferred_count > 0:
        notes.append(
            f"{floor}: {wall_inferred_count} enclosed room(s) segmented from walls without "
            "clear OCR text — review amber room labels if needed."
        )
    if unassigned_chambers:
        notes.append(f"{floor}: {len(unassigned_chambers)} enclosed chamber(s) unassigned.")
    if detected_features:
        notes.append(f"{floor}: Detected architectural features: {', '.join(detected_features)}.")

    large_missed = [u for u in unassigned_chambers if u.area_m2 >= 4.0]
    if (
        coverage_pct >= 85.0
        and not large_missed
        and (ocr_confirmed_count + wall_inferred_count) >= 1
    ):
        status: Literal["pass", "review", "incomplete"] = "pass"
    elif coverage_pct >= 60.0 and (ocr_confirmed_count + wall_inferred_count) >= 1:
        status = "review"
    else:
        status = "incomplete"

    return FloorCrossCheck(
        source_footprint_m2=source_footprint_m2,
        extracted_rooms_m2=round(total_extracted_area_m2, 2),
        footprint_coverage_pct=coverage_pct,
        ocr_confirmed_count=ocr_confirmed_count,
        wall_inferred_count=wall_inferred_count,
        voids_excluded_count=voids_excluded_count,
        voids_excluded_m2=round(voids_excluded_m2, 2),
        doors_detected_count=doors_detected_count,
        unassigned_chambers=unassigned_chambers,
        detected_features=sorted(set(detected_features)),
        printed_max_span_m=printed_max_span_m,
        measured_footprint_span_m=measured_footprint_span_m,
        scale_deviation_pct=scale_dev,
        scale_verified=scale_ok,
        status=status,
        notes=notes,
    )
