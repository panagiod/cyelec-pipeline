"""Architectural room-boundary reasoning: door-jamb bridging, stair extraction & non-room pruning.

Provides shared, deterministic geometric reasoning across DXF, DWG, IFC, and Vector PDF ingestion:
1. Sheet-border and title-block table stripping so drawing frames and metadata tables never become
   fake rooms.
2. Architectural doorway/opening jamb closure (colinear jamb pairs and perpendicular T-jambs) so
   rooms with un-arced or open doorways close cleanly along their real walls without shrinking
   narrow corridors or WCs.
3. Non-room polygon rejection (hollow annular/U-shaped sheet margins, exterior plot compound yards
   wrapping the building, title-block strip cells, and large Open-To-Sky diagonal-X lightwells).
4. First-class architectural staircase detection (from explicit stair layers OR periodic parallel
   tread geometry) that locks stair rooms, carves stairwells out of over-merged open-plan blobs,
   and recovers open-landing staircases that have no enclosing door.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field

from shapely import GEOSException, make_valid, set_precision
from shapely.affinity import translate
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

from cyelec.models.building import Point2D
from cyelec.standards_loader import normalize_label

_TITLEBLOCK_HEADER_TOKENS: tuple[str, ...] = (
    "drawing no",
    "dwg no",
    "drawing scale",
    "drawn by",
    "checked by",
    "approved by",
    "client",
    "project no",
    "job ref",
    "arch ref",
    "revision",
    "important notes",
    "all dimensions are in",
    "copyright",
    "do not scale",
    "general arrangement",
    "studio type",
)


@dataclass(frozen=True)
class StairEnclosureResult:
    """Detected architectural staircase footprints and how they relate to candidate rooms."""

    locked_room_indices: set[int]
    new_stair_polys: list[Polygon]
    updated_room_polys: list[Polygon]
    carved_landing_indices: set[int] = field(default_factory=set)


def _seg_len(p0: Point2D, p1: Point2D) -> float:
    return math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)


def detect_pdf_titleblock_clip_box(
    segments: list[tuple[Point2D, Point2D, float]],
    labels: list[tuple[str, Point2D, bool]],
) -> tuple[float, float, float, float] | None:
    """Detect a full-height right-side or full-width bottom title-block band in a CAD PDF.

    Returns a clip rectangle `(minx, miny, maxx, maxy)` for the *floorplan* region (excluding the
    title-block panel), or `None` if no dedicated title-block panel is present.
    """
    if len(segments) < 40 or not labels:
        return None
    xs = [c for p0, p1, _ in segments for c in (p0.x_mm, p1.x_mm)]
    ys = [c for p0, p1, _ in segments for c in (p0.y_mm, p1.y_mm)]
    gx0, gx1 = min(xs), max(xs)
    gy0, gy1 = min(ys), max(ys)
    span_x = gx1 - gx0
    span_y = gy1 - gy0
    if span_x < 4000.0 or span_y < 4000.0:
        return None

    tb_pts: list[Point2D] = []
    hint_pts: list[Point2D] = []
    for txt, pt, is_hint in labels:
        norm = normalize_label(txt)
        if any(tok in norm for tok in _TITLEBLOCK_HEADER_TOKENS):
            tb_pts.append(pt)
        elif is_hint:
            hint_pts.append(pt)

    if len(tb_pts) < 2:
        return None

    # Check right-side vertical title-block column (classic UK/EU architectural A1/A3 sheets)
    right_cut_candidates = [
        min(p0.x_mm, p1.x_mm)
        for p0, p1, _ in segments
        if abs(p0.x_mm - p1.x_mm) <= 80.0
        and abs(p1.y_mm - p0.y_mm) >= span_y * 0.60
        and (gx0 + span_x * 0.52) <= p0.x_mm <= (gx1 - span_x * 0.12)
    ]
    if right_cut_candidates:
        # Pick leftmost full-height vertical divider that leaves room hints on left & TB on right
        for div_x in sorted(right_cut_candidates):
            tb_right = sum(1 for pt in tb_pts if pt.x_mm >= div_x - 100.0)
            hints_left = sum(1 for pt in hint_pts if pt.x_mm < div_x - 50.0)
            hints_right = sum(1 for pt in hint_pts if pt.x_mm >= div_x - 50.0)
            if tb_right >= 2 and (not hint_pts or (hints_left >= 2 and hints_left > hints_right)):
                return (gx0 - 50.0, gy0 - 50.0, div_x - 50.0, gy1 + 50.0)

    # Check bottom horizontal title-block bar (classic AutoCAD/Cyprus A3/A1 horizontal title strips)
    bottom_cut_candidates = [
        max(p0.y_mm, p1.y_mm)
        for p0, p1, _ in segments
        if abs(p0.y_mm - p1.y_mm) <= 80.0
        and abs(p1.x_mm - p0.x_mm) >= span_x * 0.60
        and (gy0 + span_y * 0.05) <= p0.y_mm <= (gy0 + span_y * 0.32)
    ]
    if bottom_cut_candidates:
        for div_y in sorted(bottom_cut_candidates, reverse=True):
            tb_below = sum(1 for pt in tb_pts if pt.y_mm <= div_y + 100.0)
            hints_above = sum(1 for pt in hint_pts if pt.y_mm > div_y + 50.0)
            hints_below = sum(1 for pt in hint_pts if pt.y_mm <= div_y + 50.0)
            if tb_below >= 2 and (not hint_pts or (hints_above >= 2 and hints_above > hints_below)):
                return (gx0 - 50.0, div_y + 50.0, gx1 + 50.0, gy1 + 50.0)

    return None


def strip_sheet_frame_and_titleblock_lines(
    wall_lines: list[tuple[Point2D, Point2D]],
    text_labels: list[tuple[str, Point, str]] | None = None,
) -> list[tuple[Point2D, Point2D]]:
    """Remove CAD sheet border frames & bottom/right title-block dividers before polygonization.

    Preserves all genuine exterior building walls: only strips long axis-aligned frame lines that
    surround a completely detached outer margin band (empty sheet margin >= 350 mm wide) or a
    bottom/right tabular title-block strip outside the actual floorplan walls.
    """
    if len(wall_lines) < 16:
        return wall_lines

    xs = [c for p0, p1 in wall_lines for c in (p0.x_mm, p1.x_mm)]
    ys = [c for p0, p1 in wall_lines for c in (p0.y_mm, p1.y_mm)]
    gx0, gx1 = min(xs), max(xs)
    gy0, gy1 = min(ys), max(ys)
    span_x = gx1 - gx0
    span_y = gy1 - gy0
    if span_x < 6000.0 or span_y < 5000.0:
        return wall_lines

    # Detect nested rectangular outer sheet frames spanning >= 85% of drawing width/height
    long_h: list[tuple[int, float, float, float]] = []
    long_v: list[tuple[int, float, float, float]] = []
    for idx, (p0, p1) in enumerate(wall_lines):
        dx = abs(p1.x_mm - p0.x_mm)
        dy = abs(p1.y_mm - p0.y_mm)
        if dy <= 25.0 and dx >= span_x * 0.72:
            long_h.append(
                (idx, 0.5 * (p0.y_mm + p1.y_mm), min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm))
            )
        elif dx <= 25.0 and dy >= span_y * 0.72:
            long_v.append(
                (idx, 0.5 * (p0.x_mm + p1.x_mm), min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm))
            )

    if len(long_h) < 2 or len(long_v) < 2:
        return wall_lines

    # Find outermost frame rectangle(s) where >= 2 concentric rectangles wrap the interior
    drop_indices: set[int] = set()
    # Count how many distinct long vertical lines sit on left/right outer 18% bands
    left_vs = sorted([v for v in long_v if v[1] <= gx0 + span_x * 0.18], key=lambda t: t[1])
    right_vs = sorted([v for v in long_v if v[1] >= gx1 - span_x * 0.18], key=lambda t: -t[1])
    bot_hs = sorted([h for h in long_h if h[1] <= gy0 + span_y * 0.25], key=lambda t: t[1])
    top_hs = sorted([h for h in long_h if h[1] >= gy1 - span_y * 0.15], key=lambda t: -t[1])

    # Signature of a CAD sheet border (like dwg_louise_floorplan2.dwg):
    # At least 2 concentric full-height vertical border lines on BOTH left & right margins
    # separated by 350..2500 mm (far wider than any 100-350 mm double masonry wall!)
    has_left_margin = len(left_vs) >= 2 and any(
        380.0 <= (b[1] - a[1]) <= 3000.0 for a in left_vs for b in left_vs
    )
    has_right_margin = len(right_vs) >= 2 and any(
        380.0 <= (a[1] - b[1]) <= 3000.0 for a in right_vs for b in right_vs
    )
    if has_left_margin and has_right_margin and top_hs and bot_hs:
        # Drop the outer concentric border lines & any bottom title-block bar below the inner frame
        inner_left = max(v[1] for v in left_vs)
        inner_right = min(v[1] for v in right_vs)
        inner_bot = max(h[1] for h in bot_hs)
        for v in left_vs:
            drop_indices.add(v[0])
        for v in right_vs:
            drop_indices.add(v[0])
        for h in top_hs:
            # Keep the innermost top line only if building walls touch it from below
            if h[1] > top_hs[-1][1] + 50.0:
                drop_indices.add(h[0])
        for h in bot_hs:
            drop_indices.add(h[0])
        # Drop title-block horizontal/vertical dividers sitting entirely below inner_bot
        if inner_bot > gy0 + 400.0:
            for idx, (p0, p1) in enumerate(wall_lines):
                if max(p0.y_mm, p1.y_mm) <= inner_bot + 40.0:
                    drop_indices.add(idx)
        # Drop any stray frame edge lines completely outside (inner_left, inner_right)
        for idx, (p0, p1) in enumerate(wall_lines):
            if (
                max(p0.x_mm, p1.x_mm) <= inner_left - 40.0
                or min(p0.x_mm, p1.x_mm) >= inner_right + 40.0
            ):
                drop_indices.add(idx)

    # Also check explicit title-block texts along bottom strip when a horizontal bar separates it
    if not drop_indices and text_labels and bot_hs:
        tb_ys = [
            float(pt.y)
            for txt, pt, _ in text_labels
            if any(tok in normalize_label(txt) for tok in _TITLEBLOCK_HEADER_TOKENS)
        ]
        if len(tb_ys) >= 2:
            max_tb_y = max(tb_ys)
            sep_bars = [h for h in bot_hs if max_tb_y - 50.0 <= h[1] <= gy0 + span_y * 0.28]
            if sep_bars:
                cut_y = max(h[1] for h in sep_bars)
                for idx, (p0, p1) in enumerate(wall_lines):
                    if max(p0.y_mm, p1.y_mm) <= cut_y + 30.0:
                        drop_indices.add(idx)

    if not drop_indices or len(wall_lines) - len(drop_indices) < 12:
        kept_pass1 = wall_lines
    else:
        kept_pass1 = [seg for idx, seg in enumerate(wall_lines) if idx not in drop_indices]
        core_xs = [
            c
            for p0, p1 in kept_pass1
            if not (abs(p1.y_mm - p0.y_mm) <= 25.0 and abs(p1.x_mm - p0.x_mm) >= span_x * 0.55)
            for c in (p0.x_mm, p1.x_mm)
        ]
        if core_xs:
            ix0, ix1 = min(core_xs), max(core_xs)
            trimmed: list[tuple[Point2D, Point2D]] = []
            for p0, p1 in kept_pass1:
                if abs(p1.y_mm - p0.y_mm) <= 25.0 and (
                    min(p0.x_mm, p1.x_mm) < ix0 - 400.0 or max(p0.x_mm, p1.x_mm) > ix1 + 400.0
                ):
                    cy = 0.5 * (p0.y_mm + p1.y_mm)
                    trimmed.append((Point2D(x_mm=ix0, y_mm=cy), Point2D(x_mm=ix1, y_mm=cy)))
                else:
                    trimmed.append((p0, p1))
            kept_pass1 = trimmed

    return _strip_detached_viewport_box(kept_pass1)


def _strip_detached_viewport_box(
    wall_lines: list[tuple[Point2D, Point2D]],
) -> list[tuple[Point2D, Point2D]]:
    """Peel a remaining single-line 3/4-sided CAD viewport frame separated by >=650 mm empty margin.

    Unlike real exterior masonry walls (which either have a parallel wall twin 40-420 mm away or
    interior partition walls T-junctioning into them), a CAD sheet viewport frame sits outside the
    floorplan on >=3 sides with zero interior walls touching its inner span and >=650 mm empty air.
    """
    if len(wall_lines) < 16:
        return wall_lines

    xs = [c for p0, p1 in wall_lines for c in (p0.x_mm, p1.x_mm)]
    ys = [c for p0, p1 in wall_lines for c in (p0.y_mm, p1.y_mm)]
    gx0, gx1 = min(xs), max(xs)
    gy0, gy1 = min(ys), max(ys)
    span_x, span_y = gx1 - gx0, gy1 - gy0
    if span_x < 5000.0 or span_y < 4000.0:
        return wall_lines

    # Find longest single axis-aligned edge lines near each outer boundary
    v_cands: list[tuple[int, float, float, float]] = []
    h_cands: list[tuple[int, float, float, float]] = []
    for idx, (p0, p1) in enumerate(wall_lines):
        dx = abs(p1.x_mm - p0.x_mm)
        dy = abs(p1.y_mm - p0.y_mm)
        if dx <= 25.0 and dy >= span_y * 0.65:
            v_cands.append(
                (idx, 0.5 * (p0.x_mm + p1.x_mm), min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm))
            )
        elif dy <= 25.0 and dx >= span_x * 0.65:
            h_cands.append(
                (idx, 0.5 * (p0.y_mm + p1.y_mm), min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm))
            )

    if len(v_cands) < 2 or not h_cands:
        return wall_lines

    left_edge = min(v_cands, key=lambda t: (t[1], -(t[3] - t[2])))
    right_edge = max(v_cands, key=lambda t: (t[1], t[3] - t[2]))
    bot_edge = min(h_cands, key=lambda t: (t[1], -(t[3] - t[2])))
    top_edge = max(h_cands, key=lambda t: (t[1], t[3] - t[2]))
    if right_edge[1] - left_edge[1] < span_x * 0.55:
        return wall_lines

    edge_ids = {left_edge[0], right_edge[0], bot_edge[0], top_edge[0]}

    def _is_detached_vertical(edge: tuple[int, float, float, float], is_left: bool) -> bool:
        e_idx, ex, ey0, ey1 = edge
        if (ey1 - ey0) < 3000.0:
            return False
        min_gap = float("inf")
        for idx, (p0, p1) in enumerate(wall_lines):
            if idx == e_idx or idx in edge_ids:
                continue
            sy0, sy1 = min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)
            sx0, sx1 = min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)
            if sy1 < ey0 + 180.0 or sy0 > ey1 - 180.0:
                continue
            gap = (sx0 - ex) if is_left else (ex - sx1)
            if gap < -120.0:
                continue
            if gap < 650.0:
                return False
            if gap < min_gap:
                min_gap = gap
        return 650.0 <= min_gap <= 4500.0

    def _is_detached_horizontal(edge: tuple[int, float, float, float], is_bot: bool) -> bool:
        e_idx, ey, ex0, ex1 = edge
        if (ex1 - ex0) < 3000.0:
            return False
        min_gap = float("inf")
        for idx, (p0, p1) in enumerate(wall_lines):
            if idx == e_idx or idx in edge_ids:
                continue
            sx0, sx1 = min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)
            sy0, sy1 = min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)
            if sx1 < ex0 + 180.0 or sx0 > ex1 - 180.0:
                continue
            gap = (sy0 - ey) if is_bot else (ey - sy1)
            if gap < -120.0:
                continue
            if gap < 650.0:
                return False
            if gap < min_gap:
                min_gap = gap
        return 650.0 <= min_gap <= 4500.0

    detached_ids: set[int] = set()
    if _is_detached_vertical(left_edge, is_left=True):
        detached_ids.add(left_edge[0])
    if _is_detached_vertical(right_edge, is_left=False):
        detached_ids.add(right_edge[0])
    if _is_detached_horizontal(bot_edge, is_bot=True):
        detached_ids.add(bot_edge[0])
    if top_edge[0] != bot_edge[0] and _is_detached_horizontal(top_edge, is_bot=False):
        detached_ids.add(top_edge[0])

    if len(detached_ids) < 3:
        return wall_lines

    # Also drop any stray segments sitting strictly outside the detached viewport edges
    lx, rx = left_edge[1], right_edge[1]
    by = bot_edge[1]
    for idx, (p0, p1) in enumerate(wall_lines):
        if (
            max(p0.x_mm, p1.x_mm) <= lx + 40.0
            or min(p0.x_mm, p1.x_mm) >= rx - 40.0
            or max(p0.y_mm, p1.y_mm) <= by + 40.0
        ):
            detached_ids.add(idx)

    if len(wall_lines) - len(detached_ids) < 12:
        return wall_lines

    # Trim any remaining shared top/bottom frame bar whose endpoints overhang >400 mm past building
    inner_segs = [seg for idx, seg in enumerate(wall_lines) if idx not in detached_ids]
    core_xs = [
        c
        for p0, p1 in inner_segs
        if not (abs(p1.y_mm - p0.y_mm) <= 25.0 and abs(p1.x_mm - p0.x_mm) >= span_x * 0.85)
        for c in (p0.x_mm, p1.x_mm)
    ]
    if core_xs:
        ix0, ix1 = min(core_xs), max(core_xs)
        out_segs: list[tuple[Point2D, Point2D]] = []
        for p0, p1 in inner_segs:
            if abs(p1.y_mm - p0.y_mm) <= 25.0 and (
                min(p0.x_mm, p1.x_mm) < ix0 - 400.0 or max(p0.x_mm, p1.x_mm) > ix1 + 400.0
            ):
                cy = 0.5 * (p0.y_mm + p1.y_mm)
                out_segs.append((Point2D(x_mm=ix0, y_mm=cy), Point2D(x_mm=ix1, y_mm=cy)))
            else:
                out_segs.append((p0, p1))
        return out_segs
    return inner_segs


_RAFTER_T_CELL_MM = 180.0 * 1.05  # > 180 mm so |dt| <= 180 => |dbin| <= 1 up to span/cell <= 1e12
_RAFTER_LOG_LEN_CELL = 0.11  # strictly > |log(0.90)| = 0.1053605 for exact asymmetric ratio match
_BIN_OFFSETS_3X3: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 0),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)


def _flush_rafter_chain(
    ch: list[int],
    rafters: list[list[int]],
    items: list[tuple[int, float, float, float]],
    visited: list[bool],
    drop_indices: set[int],
    min_rafters: int,
) -> None:
    """Keep outermost perimeter beams (ch[0], ch[-1]); mark only interior slats dropped."""
    if len(ch) < min_rafters:
        return
    for r_i in ch[1:-1]:
        for j in rafters[r_i]:
            drop_indices.add(items[j][0])
            visited[j] = True


def _strip_rafter_bucket(
    items: list[tuple[int, float, float, float]],
    drop_indices: set[int],
    *,
    min_rafters: int,
    min_spacing_mm: float,
    max_spacing_mm: float,
) -> None:
    """Detect and drop interior periodic slats within one 3-degree orientation bucket."""
    n_items = len(items)
    t_min = min(it[2] for it in items)
    t_max = max(it[2] for it in items)
    t_span = t_max - t_min
    use_grid = math.isfinite(t_span) and (t_span / _RAFTER_T_CELL_MM) <= 1e12

    bins: dict[tuple[int, int], list[int]] = defaultdict(list)
    item_bins: list[tuple[int, int]] = []
    by_t_idx: list[int] = []
    by_t_vals: list[float] = []
    if use_grid:
        for j, (_idx, _n, tj, lnj) in enumerate(items):
            bk = (
                math.floor((tj - t_min) / _RAFTER_T_CELL_MM),
                math.floor(math.log(lnj) / _RAFTER_LOG_LEN_CELL),
            )
            item_bins.append(bk)
            bins[bk].append(j)
    else:
        by_t_idx = sorted(range(n_items), key=lambda j: items[j][2])
        by_t_vals = [items[j][2] for j in by_t_idx]

    visited = [False] * n_items
    seen_seeds: set[tuple[float, float]] = set()
    for i in range(n_items):
        if visited[i]:
            continue
        _idx0, _n0, t0, ln0 = items[i]
        seed = (t0, ln0)
        if seed in seen_seeds:
            continue
        seen_seeds.add(seed)

        grp: list[int] = []
        if use_grid:
            tb, lb = item_bins[i]
            for dt, dl in _BIN_OFFSETS_3X3:
                members = bins.get((tb + dt, lb + dl))
                if not members:
                    continue
                for j in members:
                    if abs(items[j][2] - t0) <= 180.0 and 0.90 <= (items[j][3] / ln0) <= 1.10:
                        grp.append(j)
        else:
            pad_t = 180.0 + math.ulp(max(abs(t0), 180.0, 1.0)) * 4.0
            lo_t = bisect_left(by_t_vals, t0 - pad_t)
            hi_t = bisect_right(by_t_vals, t0 + pad_t)
            for k in range(lo_t, hi_t):
                j = by_t_idx[k]
                if abs(items[j][2] - t0) <= 180.0 and 0.90 <= (items[j][3] / ln0) <= 1.10:
                    grp.append(j)

        if len(grp) < min_rafters:
            continue
        # Stable secondary sort by original bucket index `j` reproduces exact Timsort order
        grp.sort(key=lambda j: (items[j][1], j))

        # Collapse thin double-line joist twins (<= 130 mm) into a single rafter beam
        rafters: list[list[int]] = []
        cur_rafter: list[int] = [grp[0]]
        for j in grp[1:]:
            if items[j][1] - items[cur_rafter[-1]][1] <= 130.0:
                cur_rafter.append(j)
            else:
                rafters.append(cur_rafter)
                cur_rafter = [j]
        rafters.append(cur_rafter)
        if len(rafters) < min_rafters:
            continue

        centers = [sum(items[j][1] for j in r) / len(r) for r in rafters]
        chain: list[int] = [0]
        for ri in range(1, len(rafters)):
            gap = centers[ri] - centers[chain[-1]]
            if min_spacing_mm <= gap <= max_spacing_mm:
                chain.append(ri)
            else:
                _flush_rafter_chain(chain, rafters, items, visited, drop_indices, min_rafters)
                chain = [ri]
        _flush_rafter_chain(chain, rafters, items, visited, drop_indices, min_rafters)


def strip_interior_pergola_rafters(
    lines: list[tuple[Point2D, Point2D]],
    *,
    min_rafters: int = 4,
    min_spacing_mm: float = 300.0,
    max_spacing_mm: float = 900.0,
) -> list[tuple[Point2D, Point2D]]:
    """Strip interior periodic parallel pergola/canopy rafter lines while keeping perimeter beams.

    Architectural plans draw overhead pergolas, slatted canopies, and trellis roofs as arrays of
    >= 4 equal-length parallel lines (often 40-100 mm double-line joists) spaced 300-900 mm apart.
    Removing ONLY the interior joists preserves the outer perimeter rectangle (e.g. a covered
    laundry/patio porch) so polygonization yields one clean space instead of tiny sliver cells.
    """
    if len(lines) < min_rafters:
        return lines
    from cyelec.rust_accel import get_geom

    rust_geom = get_geom()
    if rust_geom is not None:
        raw_lines = [(p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm) for p0, p1 in lines]
        dropped = set(
            rust_geom.strip_interior_pergola_rafters(
                raw_lines, min_rafters, min_spacing_mm, max_spacing_mm
            )
        )
        if not dropped:
            return lines
        return [seg for idx, seg in enumerate(lines) if idx not in dropped]

    by_bucket: dict[int, list[tuple[int, float, float, float]]] = defaultdict(list)
    for idx, (p0, p1) in enumerate(lines):
        if not (
            math.isfinite(p0.x_mm)
            and math.isfinite(p0.y_mm)
            and math.isfinite(p1.x_mm)
            and math.isfinite(p1.y_mm)
        ):
            continue
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if not math.isfinite(ln) or ln < 500.0:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        bucket = round(ang / 3.0) % 60
        ux, uy = dx / ln, dy / ln
        mx, my = 0.5 * (p0.x_mm + p1.x_mm), 0.5 * (p0.y_mm + p1.y_mm)
        nx, ny = -uy, ux
        n_val = mx * nx + my * ny
        t_val = mx * ux + my * uy
        if not (math.isfinite(n_val) and math.isfinite(t_val)):
            continue
        by_bucket[bucket].append((idx, n_val, t_val, ln))

    drop_indices: set[int] = set()
    for items in by_bucket.values():
        if len(items) < min_rafters:
            continue
        _strip_rafter_bucket(
            items,
            drop_indices,
            min_rafters=min_rafters,
            min_spacing_mm=min_spacing_mm,
            max_spacing_mm=max_spacing_mm,
        )

    if not drop_indices:
        return lines
    return [seg for idx, seg in enumerate(lines) if idx not in drop_indices]


def _extract_wall_segs_and_jambs(
    wall_lines: list[tuple[Point2D, Point2D]],
) -> tuple[
    list[tuple[float, float, float, float, float, float, float]],
    dict[tuple[int, int], list[int]],
    list[tuple[int, float, float, float, float]],
]:
    """Filter structural wall segments (>=300 mm), spatially index them, and find dangling jambs."""
    segs: list[tuple[float, float, float, float, float, float, float]] = []
    for p0, p1 in wall_lines:
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if ln < 300.0:
            continue
        segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm, dx / ln, dy / ln, ln))

    if len(segs) < 4 or len(segs) > 3500:
        return [], {}, []

    cell_sz = 300.0
    seg_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (x0, y0, x1, y1, _ux, _uy, ln) in enumerate(segs):
        steps = max(1, min(40, int(ln / cell_sz) + 1))
        for s in range(steps + 1):
            t = s / steps
            gx = math.floor((x0 + (x1 - x0) * t) / cell_sz)
            gy = math.floor((y0 + (y1 - y0) * t) / cell_sz)
            seg_grid[(gx, gy)].append(idx)

    jambs: list[tuple[int, float, float, float, float]] = []
    for idx, (x0, y0, x1, y1, ux, uy, _ln) in enumerate(segs):
        for px, py, ox, oy in ((x0, y0, -ux, -uy), (x1, y1, ux, uy)):
            gx, gy = math.floor(px / cell_sz), math.floor(py / cell_sz)
            is_closed_corner = False
            for dx_c in (-1, 0, 1):
                for dy_c in (-1, 0, 1):
                    for oidx in seg_grid.get((gx + dx_c, gy + dy_c), ()):
                        if oidx == idx:
                            continue
                        ax, ay, bx, by, oux, ouy, oln = segs[oidx]
                        if oln < 380.0:
                            continue
                        vx, vy = px - ax, py - ay
                        proj = max(0.0, min(oln, vx * oux + vy * ouy))
                        cx, cy = ax + oux * proj, ay + ouy * proj
                        if math.hypot(px - cx, py - cy) <= 85.0:
                            dot = abs(ox * oux + oy * ouy)
                            if dot < 0.35 or (80.0 < proj < oln - 80.0):
                                is_closed_corner = True
                                break
                            fwd_a = (ax - px) * ox + (ay - py) * oy
                            fwd_b = (bx - px) * ox + (by - py) * oy
                            if max(fwd_a, fwd_b) > 150.0:
                                is_closed_corner = True
                                break
                    if is_closed_corner:
                        break
                if is_closed_corner:
                    break
            if not is_closed_corner:
                jambs.append((idx, px, py, ox, oy))
    return segs, seg_grid, jambs


def _index_opening_support_lines(
    support_lines: list[tuple[Point2D, Point2D]] | None,
) -> tuple[
    list[tuple[float, float, float, float, float, float, float]],
    dict[tuple[int, int], list[int]],
]:
    """Spatially index non-wall glazing/frame/sliding-door segments for opening corroboration."""
    sup_segs: list[tuple[float, float, float, float, float, float, float]] = []
    sup_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    scell = 500.0
    if not support_lines:
        return sup_segs, sup_grid
    for p0, p1 in support_lines[:8000]:
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if ln < 250.0:
            continue
        sidx = len(sup_segs)
        sup_segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm, dx / ln, dy / ln, ln))
        steps = max(1, min(40, int(ln / scell) + 1))
        for s in range(steps + 1):
            t = s / steps
            sup_grid[
                (math.floor((p0.x_mm + dx * t) / scell), math.floor((p0.y_mm + dy * t) / scell))
            ].append(sidx)
    return sup_segs, sup_grid


def _has_collinear_opening_support(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    sup_segs: list[tuple[float, float, float, float, float, float, float]],
    sup_grid: dict[tuple[int, int], list[int]],
) -> bool:
    """Return True if non-wall glazing/frame segments cover >= 45% of a wall gap."""
    if not sup_segs:
        return False
    dx, dy = bx - ax, by - ay
    gap = math.hypot(dx, dy)
    if gap < 100.0:
        return False
    ux, uy = dx / gap, dy / gap
    scell = 500.0
    cx0 = math.floor(min(ax, bx) / scell) - 1
    cx1 = math.floor(max(ax, bx) / scell) + 1
    cy0 = math.floor(min(ay, by) / scell) - 1
    cy1 = math.floor(max(ay, by) / scell) + 1
    intervals: list[tuple[float, float]] = []
    seen_sup: set[int] = set()
    for gx in range(cx0, cx1 + 1):
        for gy in range(cy0, cy1 + 1):
            for si in sup_grid.get((gx, gy), ()):
                if si in seen_sup:
                    continue
                seen_sup.add(si)
                sx0, sy0, sx1, sy1, sux, suy, _sln = sup_segs[si]
                if abs(ux * sux + uy * suy) < 0.96:
                    continue
                perp0 = abs(-(sy0 - ay) * ux + (sx0 - ax) * uy)
                perp1 = abs(-(sy1 - ay) * ux + (sx1 - ax) * uy)
                if max(perp0, perp1) > 220.0:
                    continue
                t0 = (sx0 - ax) * ux + (sy0 - ay) * uy
                t1 = (sx1 - ax) * ux + (sy1 - ay) * uy
                lo = max(0.0, min(t0, t1))
                hi = min(gap, max(t0, t1))
                if hi > lo + 50.0:
                    intervals.append((lo, hi))
    if not intervals:
        return False
    intervals.sort()
    covered = 0.0
    cur_lo, cur_hi = intervals[0]
    for lo, hi in intervals[1:]:
        if lo <= cur_hi + 20.0:
            cur_hi = max(cur_hi, hi)
        else:
            covered += cur_hi - cur_lo
            cur_lo, cur_hi = lo, hi
    covered += cur_hi - cur_lo
    return covered >= gap * 0.45


def _is_clear_wall_span(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    skip_a: int,
    skip_b: int,
    segs: list[tuple[float, float, float, float, float, float, float]],
    seg_grid: dict[tuple[int, int], list[int]],
) -> bool:
    """Return True if no existing long wall crosses the middle of the candidate bridge."""
    span_len = math.hypot(x1 - x0, y1 - y0)
    if span_len < 100.0:
        return False
    cell_sz = 300.0
    trim = min(80.0 / span_len, 0.25)
    mx0 = x0 + (x1 - x0) * trim
    my0 = y0 + (y1 - y0) * trim
    mx1 = x1 - (x1 - x0) * trim
    my1 = y1 - (y1 - y0) * trim
    cand = LineString([(mx0, my0), (mx1, my1)])
    cx0 = math.floor(min(mx0, mx1) / cell_sz) - 1
    cx1 = math.floor(max(mx0, mx1) / cell_sz) + 1
    cy0 = math.floor(min(my0, my1) / cell_sz) - 1
    cy1 = math.floor(max(my0, my1) / cell_sz) + 1
    checked: set[int] = {skip_a, skip_b}
    for gx in range(cx0, cx1 + 1):
        for gy in range(cy0, cy1 + 1):
            for sidx in seg_grid.get((gx, gy), ()):
                if sidx in checked:
                    continue
                checked.add(sidx)
                ax, ay, bx, by, _u, _v, sln = segs[sidx]
                if sln < 350.0:
                    continue
                if cand.crosses(LineString([(ax, ay), (bx, by)])):
                    return False
    return True


def _find_parallel_wall_stub_support_bridges(
    jambs: list[tuple[int, float, float, float, float]],
    jamb_grid: dict[tuple[int, int], list[int]],
    sup_segs: list[tuple[float, float, float, float, float, float, float]],
    segs: list[tuple[float, float, float, float, float, float, float]],
    seg_grid: dict[tuple[int, int], list[int]],
) -> list[tuple[float, float, float, float]]:
    """Find drawn sliding-door/alcove support segments joining two parallel alcove walls.

    Matches both free dangling wall stubs AND L-corner wall endpoints where two parallel
    same-side walls (e.g., built-in closet/alcove side walls) are directly closed by a
    drawn threshold/door-track segment in ``support_lines``.
    """
    if not sup_segs or not segs:
        return []
    jcell = 800.0
    # Index all structural wall endpoints (sidx, ex, ey, outward_ux, outward_uy) so recessed
    # built-in closets where one wall meets a continuing partition at an L-corner are fenced too.
    wall_ends: list[tuple[int, float, float, float, float]] = []
    end_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for sidx, (x0, y0, x1, y1, ux, uy, sln) in enumerate(segs):
        if sln < 350.0:
            continue
        for ex, ey, ox, oy in ((x0, y0, -ux, -uy), (x1, y1, ux, uy)):
            e_i = len(wall_ends)
            wall_ends.append((sidx, ex, ey, ox, oy))
            end_grid[(math.floor(ex / jcell), math.floor(ey / jcell))].append(e_i)

    found: list[tuple[float, float, float, float]] = []

    def _perp_candidates(
        px: float, py: float, sux: float, suy: float
    ) -> list[tuple[int, float, float, float, float]]:
        gx, gy = math.floor(px / jcell), math.floor(py / jcell)
        matches: list[tuple[float, int, float, float, float, float]] = []
        for dx_c in (-1, 0, 1):
            for dy_c in (-1, 0, 1):
                for e_i in end_grid.get((gx + dx_c, gy + dy_c), ()):
                    sidx, jx, jy, ox, oy = wall_ends[e_i]
                    if abs(sux * ox + suy * oy) > 0.35:
                        continue
                    d = math.hypot(px - jx, py - jy)
                    if d <= 95.0:
                        matches.append((d, sidx, jx, jy, ox, oy))
        matches.sort(key=lambda item: item[0])
        return [(s, x, y, ox, oy) for _d, s, x, y, ox, oy in matches]

    for sx0, sy0, sx1, sy1, sux, suy, sln in sup_segs:
        if not (500.0 <= sln <= 2500.0):
            continue
        cands_a = _perp_candidates(sx0, sy0, sux, suy)
        if not cands_a:
            continue
        cands_b = _perp_candidates(sx1, sy1, sux, suy)
        if not cands_b:
            continue
        best_pair: (
            tuple[tuple[int, float, float, float, float], tuple[int, float, float, float, float]]
            | None
        ) = None
        for ja in cands_a:
            for jb in cands_b:
                if jb[0] == ja[0]:
                    continue
                # Parallel same-facing alcove/closet side walls (built-in wardrobe sliding door)
                if (ja[3] * jb[3] + ja[4] * jb[4]) >= 0.85:
                    best_pair = (ja, jb)
                    break
            if best_pair is not None:
                break
        if best_pair is None:
            continue
        ja, jb = best_pair
        if _is_clear_wall_span(ja[1], ja[2], jb[1], jb[2], ja[0], jb[0], segs, seg_grid):
            found.append((ja[1], ja[2], jb[1], jb[2]))
    return found


def detect_glazing_openings_from_walls(
    wall_lines: list[tuple[Point2D, Point2D]],
    support_lines: list[tuple[Point2D, Point2D]] | None,
    *,
    min_gap_mm: float = 550.0,
    max_gap_mm: float = 5200.0,
) -> list[tuple[Point2D, Point2D]]:
    """Detect glazing-corroborated wall openings (windows/sliding glass doors) from wall jambs.

    Returns deduplicated centreline `(start, end)` spans for colinear wall gaps backed by
    non-wall glazing/sill/track segments (`support_lines`) covering >= 45% of the opening.
    """
    if not support_lines:
        return []
    segs, seg_grid, jambs = _extract_wall_segs_and_jambs(wall_lines)
    if not jambs:
        return []
    sup_segs, sup_grid = _index_opening_support_lines(support_lines)
    if not sup_segs:
        return []

    jcell = 800.0
    jrad = math.ceil(max_gap_mm / jcell) + 1
    jamb_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for j_i, (_sidx, px, py, _ox, _oy) in enumerate(jambs):
        jamb_grid[(math.floor(px / jcell), math.floor(py / jcell))].append(j_i)

    raw_spans: list[tuple[float, float, float, float, float, float, float]] = []
    matched_jambs: set[int] = set()

    def _record_span(ax: float, ay: float, bx: float, by: float) -> None:
        ln = math.hypot(bx - ax, by - ay)
        if ln < min_gap_mm:
            return
        ux, uy = (bx - ax) / ln, (by - ay) / ln
        if ux < -1e-6 or (abs(ux) <= 1e-6 and uy < 0.0):
            ax, ay, bx, by = bx, by, ax, ay
            ux, uy = -ux, -uy
        raw_spans.append((ax, ay, bx, by, ux, uy, ln))

    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        if segs[sidx_a][6] < 350.0:
            continue
        gx, gy = math.floor(ax / jcell), math.floor(ay / jcell)
        best_j: int | None = None
        best_gap = max_gap_mm + 1.0
        for dx_c in range(-jrad, jrad + 1):
            for dy_c in range(-jrad, jrad + 1):
                for j in jamb_grid.get((gx + dx_c, gy + dy_c), ()):
                    if j <= i:
                        continue
                    sidx_b, bx, by, ox_b, oy_b = jambs[j]
                    if sidx_b == sidx_a or segs[sidx_b][6] < 350.0:
                        continue
                    if (ox_a * ox_b + oy_a * oy_b) > -0.985:
                        continue
                    vx, vy = bx - ax, by - ay
                    fwd = vx * ox_a + vy * oy_a
                    if not (min_gap_mm <= fwd <= max_gap_mm):
                        continue
                    if abs(-vy * ox_a + vx * oy_a) > 140.0:
                        continue
                    if fwd < best_gap:
                        best_gap = fwd
                        best_j = j
        if best_j is None:
            continue
        sidx_b, bx, by, _ox_b, _oy_b = jambs[best_j]
        if not _has_collinear_opening_support(ax, ay, bx, by, sup_segs, sup_grid):
            continue
        if _is_clear_wall_span(ax, ay, bx, by, sidx_a, sidx_b, segs, seg_grid):
            _record_span(ax, ay, bx, by)
            matched_jambs.add(i)
            matched_jambs.add(best_j)

    # Corner / T-jamb glazing windows (e.g. bathroom window terminating at a perpendicular wall)
    cell_sz = 300.0
    max_t_win = 2200.0
    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        if i in matched_jambs or segs[sidx_a][6] < 350.0:
            continue
        ray_x1, ray_y1 = ax + ox_a * max_t_win, ay + oy_a * max_t_win
        cx0, cx1 = (
            math.floor(min(ax, ray_x1) / cell_sz) - 1,
            math.floor(max(ax, ray_x1) / cell_sz) + 1,
        )
        cy0, cy1 = (
            math.floor(min(ay, ray_y1) / cell_sz) - 1,
            math.floor(max(ay, ray_y1) / cell_sz) + 1,
        )
        best_hit: tuple[float, float, float, int] | None = None
        checked: set[int] = {sidx_a}
        for gx in range(cx0, cx1 + 1):
            for gy in range(cy0, cy1 + 1):
                for sidx_b in seg_grid.get((gx, gy), ()):
                    if sidx_b in checked:
                        continue
                    checked.add(sidx_b)
                    bx0, by0, bx1, by1, oux, ouy, bln = segs[sidx_b]
                    if bln < 450.0 or abs(ox_a * oux + oy_a * ouy) > 0.18:
                        continue
                    denom = ox_a * (by1 - by0) - oy_a * (bx1 - bx0)
                    if abs(denom) < 1e-6:
                        continue
                    t_p = ((bx0 - ax) * (by1 - by0) - (by0 - ay) * (bx1 - bx0)) / denom
                    u_p = ((bx0 - ax) * oy_a - (by0 - ay) * ox_a) / denom
                    if (
                        min_gap_mm <= t_p <= max_t_win
                        and -0.05 <= u_p <= 1.05
                        and (best_hit is None or t_p < best_hit[0])
                    ):
                        best_hit = (t_p, ax + ox_a * t_p, ay + oy_a * t_p, sidx_b)
        if best_hit is None:
            continue
        _t, hx, hy, sidx_b = best_hit
        if _has_collinear_opening_support(
            ax, ay, hx, hy, sup_segs, sup_grid
        ) and _is_clear_wall_span(ax, ay, hx, hy, sidx_a, sidx_b, segs, seg_grid):
            _record_span(ax, ay, hx, hy)

    if not raw_spans:
        return []

    # Collapse parallel inner/outer double-wall face duplicates (<= 380 mm apart) into centrelines
    used = [False] * len(raw_spans)
    merged: list[tuple[Point2D, Point2D]] = []
    for i, (ax, ay, bx, by, ux, uy, ln) in enumerate(raw_spans):
        if used[i]:
            continue
        used[i] = True
        group = [(ax, ay, bx, by)]
        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
        for j in range(i + 1, len(raw_spans)):
            if used[j]:
                continue
            cx, cy, dx_p, dy_p, ux2, uy2, ln2 = raw_spans[j]
            if abs(ux * ux2 + uy * uy2) < 0.98:
                continue
            mx2, my2 = 0.5 * (cx + dx_p), 0.5 * (cy + dy_p)
            perp = abs(-(my2 - my) * ux + (mx2 - mx) * uy)
            along = abs((mx2 - mx) * ux + (my2 - my) * uy)
            if perp <= 380.0 and along <= max(ln, ln2) * 0.35:
                used[j] = True
                group.append((cx, cy, dx_p, dy_p))
        n_g = len(group)
        p0 = Point2D(
            x_mm=round(sum(g[0] for g in group) / n_g, 2),
            y_mm=round(sum(g[1] for g in group) / n_g, 2),
        )
        p1 = Point2D(
            x_mm=round(sum(g[2] for g in group) / n_g, 2),
            y_mm=round(sum(g[3] for g in group) / n_g, 2),
        )
        merged.append((p0, p1))
    return merged


def bridge_architectural_openings(
    wall_lines: list[tuple[Point2D, Point2D]],
    *,
    min_gap_mm: float = 500.0,
    max_colinear_gap_mm: float = 1550.0,
    max_t_gap_mm: float = 1400.0,
    support_lines: list[tuple[Point2D, Point2D]] | None = None,
    max_supported_colinear_gap_mm: float = 5500.0,
) -> list[LineString]:
    """Synthesize virtual doorway/glazing closure segments across wall jamb openings.

    Real AutoCAD/Revit drawings break wall segments at every doorway, window, sliding patio
    door (`600-5000 mm`), and built-in alcove/closet opening. This bridges:
    1. Colinear opposing wall jambs separated by `500-1550 mm` (standard doorways/windows).
    2. Wide colinear glazed/sliding-door openings (`1550-5500 mm`) corroborated by collinear
       non-wall framing/sill/track segments (`support_lines`) covering >= 45% of the gap.
    3. Dangling wall ends facing a perpendicular wall across a `500-1400 mm` doorway gap.
    4. Parallel wall-stub openings (e.g. built-in closet/alcove sliding doors) directly closed
       by a perpendicular drawn segment in `support_lines` connecting both jamb tips.
    """
    segs, seg_grid, jambs = _extract_wall_segs_and_jambs(wall_lines)
    if not jambs:
        return []

    sup_segs, sup_grid = _index_opening_support_lines(support_lines)
    cell_sz = 300.0
    jcell = 800.0
    eff_max_colinear = (
        max(max_colinear_gap_mm, max_supported_colinear_gap_mm) if sup_segs else max_colinear_gap_mm
    )
    jrad = math.ceil(eff_max_colinear / jcell) + 1
    jamb_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for j_i, (_sidx, px, py, _ox, _oy) in enumerate(jambs):
        jamb_grid[(math.floor(px / jcell), math.floor(py / jcell))].append(j_i)

    bridges: list[LineString] = []
    seen_bridge_keys: set[tuple[int, int, int, int]] = set()
    bridged_jambs: set[int] = set()

    def _add_bridge(ax: float, ay: float, bx: float, by: float) -> None:
        q0 = (round(ax / 60.0), round(ay / 60.0))
        q1 = (round(bx / 60.0), round(by / 60.0))
        key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        if key not in seen_bridge_keys:
            seen_bridge_keys.add(key)
            dx, dy = bx - ax, by - ay
            ln = max(math.hypot(dx, dy), 1.0)
            ux, uy = dx / ln, dy / ln
            bridges.append(
                LineString([(ax - ux * 40.0, ay - uy * 40.0), (bx + ux * 40.0, by + uy * 40.0)])
            )

    # Pass 1: Colinear opposing jamb pairs (standard doorways + glazing-supported wide openings)
    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        gx, gy = math.floor(ax / jcell), math.floor(ay / jcell)
        best_j: int | None = None
        best_gap = eff_max_colinear + 1.0
        for dx_c in range(-jrad, jrad + 1):
            for dy_c in range(-jrad, jrad + 1):
                for j in jamb_grid.get((gx + dx_c, gy + dy_c), ()):
                    if j <= i:
                        continue
                    sidx_b, bx, by, ox_b, oy_b = jambs[j]
                    if sidx_b == sidx_a:
                        continue
                    if (ox_a * ox_b + oy_a * oy_b) > -0.985:
                        continue
                    vx, vy = bx - ax, by - ay
                    fwd = vx * ox_a + vy * oy_a
                    if not (min_gap_mm <= fwd <= eff_max_colinear):
                        continue
                    if abs(-vy * ox_a + vx * oy_a) > 140.0:
                        continue
                    if fwd > max_colinear_gap_mm:
                        if segs[sidx_a][6] < 350.0 or segs[sidx_b][6] < 350.0:
                            continue
                        if not _has_collinear_opening_support(ax, ay, bx, by, sup_segs, sup_grid):
                            continue
                    if fwd < best_gap:
                        best_gap = fwd
                        best_j = j
        if best_j is not None:
            sidx_b, bx, by, _ox_b, _oy_b = jambs[best_j]
            if _is_clear_wall_span(ax, ay, bx, by, sidx_a, sidx_b, segs, seg_grid):
                _add_bridge(ax, ay, bx, by)
                bridged_jambs.add(i)
                bridged_jambs.add(best_j)

    def _find_t_jamb_hit(
        ax: float, ay: float, ox: float, oy: float, skip_sidx: int
    ) -> tuple[float, float, float, int] | None:
        ray_x1 = ax + ox * max_t_gap_mm
        ray_y1 = ay + oy * max_t_gap_mm
        cx0 = math.floor(min(ax, ray_x1) / cell_sz) - 1
        cx1 = math.floor(max(ax, ray_x1) / cell_sz) + 1
        cy0 = math.floor(min(ay, ray_y1) / cell_sz) - 1
        cy1 = math.floor(max(ay, ray_y1) / cell_sz) + 1
        best: tuple[float, float, float, int] | None = None
        checked: set[int] = {skip_sidx}
        for gx in range(cx0, cx1 + 1):
            for gy in range(cy0, cy1 + 1):
                for sidx_b in seg_grid.get((gx, gy), ()):
                    if sidx_b in checked:
                        continue
                    checked.add(sidx_b)
                    bx0, by0, bx1, by1, oux, ouy, bln = segs[sidx_b]
                    if bln < 450.0 or abs(ox * oux + oy * ouy) > 0.18:
                        continue
                    denom = ox * (by1 - by0) - oy * (bx1 - bx0)
                    if abs(denom) < 1e-6:
                        continue
                    t_param = ((bx0 - ax) * (by1 - by0) - (by0 - ay) * (bx1 - bx0)) / denom
                    u_param = ((bx0 - ax) * oy - (by0 - ay) * ox) / denom
                    if not (min_gap_mm <= t_param <= max_t_gap_mm):
                        continue
                    if not (-0.05 <= u_param <= 1.05):
                        continue
                    hx, hy = ax + ox * t_param, ay + oy * t_param
                    if best is None or t_param < best[0]:
                        best = (t_param, hx, hy, sidx_b)
        return best

    # Pass 2: Perpendicular T-jamb closure (doorway opening directly into a perpendicular wall)
    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        if i in bridged_jambs:
            continue
        best_hit = _find_t_jamb_hit(ax, ay, ox_a, oy_a, sidx_a)
        if best_hit is not None:
            _t, hx, hy, sidx_b = best_hit
            if _is_clear_wall_span(ax, ay, hx, hy, sidx_a, sidx_b, segs, seg_grid):
                _add_bridge(ax, ay, hx, hy)
                bridged_jambs.add(i)

    # Pass 3: Drawn sliding-door/alcove closures spanning between parallel alcove walls, plus
    # any adjacent perpendicular doorway gap (500-1400 mm) continuing from the closet front.
    for ax, ay, bx, by in _find_parallel_wall_stub_support_bridges(
        jambs, jamb_grid, sup_segs, segs, seg_grid
    ):
        _add_bridge(ax, ay, bx, by)
        bdx, bdy = bx - ax, by - ay
        blen = math.hypot(bdx, bdy)
        if blen >= 500.0:
            bux, buy = bdx / blen, bdy / blen
            for ex, ey, eox, eoy in ((ax, ay, -bux, -buy), (bx, by, bux, buy)):
                hit = _find_t_jamb_hit(ex, ey, eox, eoy, -1)
                if hit is not None:
                    _t, hx, hy, sidx_b = hit
                    if _is_clear_wall_span(ex, ey, hx, hy, -1, sidx_b, segs, seg_grid):
                        _add_bridge(ex, ey, hx, hy)

    return bridges


def _bounds_are_finite(bounds: tuple[float, ...]) -> bool:
    """Return True when a Shapely bounds tuple holds 4 finite coordinates."""
    return len(bounds) == 4 and all(math.isfinite(v) for v in bounds)


def _get_lazy_poly_tree(polys: list[Polygon], slot: list[STRtree | None]) -> STRtree:
    """Build `STRtree(polys)` at most once and cache inside a 1-element list slot."""
    tree = slot[0]
    if tree is None:
        tree = STRtree(polys)
        slot[0] = tree
    return tree


def _query_dwithin_candidates(
    polys: list[Polygon],
    tree_slot: list[STRtree | None],
    poly: Polygon,
    dist_mm: float,
    max_abs_coord: float,
) -> list[int]:
    """Query `STRtree` with ULP-padded `dwithin`, falling back safely on `GEOSException`."""
    if poly.is_empty:
        return []
    tree = _get_lazy_poly_tree(polys, tree_slot)
    pad = dist_mm + math.ulp(max(max_abs_coord, dist_mm, 1.0)) * 4.0
    try:
        return [int(j) for j in tree.query(poly, predicate="dwithin", distance=pad)]
    except GEOSException:
        return list(range(len(polys)))


def _has_full_span_void_x(
    poly: Polygon,
    all_lines: list[tuple[Point2D, Point2D]],
    *,
    diag_items: list[tuple[LineString, float, float]] | None = None,
    diag_tree: STRtree | None = None,
) -> bool:
    """Return True if a polygon contains an Open-To-Sky / Lightwell diagonal-X cross.

    Rejects large X-crossed voids (`>= 4.5 m²`) AND elongated side-facade lightwell shafts
    (`>= 2.0 m²`, aspect `>= 2.0`), while preserving compact square interior lift shafts
    (`1.5–4.5 m²`, aspect `< 2.0`) for `LIFT_SHAFT` recognition.
    """
    if poly.is_empty:
        return False
    area_m2 = poly.area / 1_000_000.0
    if area_m2 < 2.0:
        return False
    bounds = poly.bounds
    if not _bounds_are_finite(bounds):
        return False
    minx, miny, maxx, maxy = bounds
    bw, bh = maxx - minx, maxy - miny
    short_d, long_d = min(bw, bh), max(bw, bh)
    aspect = long_d / max(short_d, 1.0)
    if area_m2 < 4.5 and aspect < 2.0:
        return False
    diag_len = math.hypot(bw, bh)
    if diag_len < 1900.0:
        return False
    prep_padded = prep(poly.buffer(140.0))
    cx = minx + (maxx - minx) * 0.5
    cy = miny + (maxy - miny) * 0.5
    center_pt = Point(cx, cy)
    max_center_dist = max(short_d * 0.35, 350.0)
    min_diag_ln = diag_len * 0.52
    has_pos = False
    has_neg = False

    if diag_items is not None and diag_tree is not None:
        query_box = shapely_box(minx - 140.0, miny - 140.0, maxx + 140.0, maxy + 140.0)
        for raw_k in diag_tree.query(query_box):
            seg, ln, ang = diag_items[int(raw_k)]
            if ln < min_diag_ln:
                continue
            if seg.distance(center_pt) > max_center_dist:
                continue
            if prep_padded.contains(seg):
                if ang < 90.0:
                    has_pos = True
                else:
                    has_neg = True
                if has_pos and has_neg:
                    return True
        return False

    for p0, p1 in all_lines:
        if (
            max(p0.x_mm, p1.x_mm) < minx - 140.0
            or min(p0.x_mm, p1.x_mm) > maxx + 140.0
            or max(p0.y_mm, p1.y_mm) < miny - 140.0
            or min(p0.y_mm, p1.y_mm) > maxy + 140.0
        ):
            continue
        dx, dy = p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if ln < min_diag_ln:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        if not (8.0 <= ang <= 82.0 or 98.0 <= ang <= 172.0):
            continue
        seg = LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
        if seg.distance(center_pt) > max_center_dist:
            continue
        if prep_padded.contains(seg):
            if ang < 90.0:
                has_pos = True
            else:
                has_neg = True
            if has_pos and has_neg:
                return True
    return False


def _prune_titleblock_strip_polygons(
    polys: list[Polygon],
    keep_mask: list[bool],
    bounds_list: list[tuple[float, float, float, float]],
    global_box: tuple[float, float, float, float, float, float],
    text_labels: list[tuple[str, Point, str]] | None,
    *,
    areas: list[float] | None = None,
    poly_tree_slot: list[STRtree | None] | None = None,
    max_abs_coord: float = 1.0,
) -> None:
    """Reject bottom/right aligned title-block table cells and detached sheet-edge banners."""
    if sum(keep_mask) < 3:
        return
    poly_areas = areas if areas is not None else [p.area for p in polys]
    tree_slot = poly_tree_slot if poly_tree_slot is not None else [None]
    text_tree: STRtree | None = None
    _g_minx, g_miny, g_maxx, _g_maxy, g_span_x, g_span_y = global_box
    for i, poly in enumerate(polys):
        if not keep_mask[i] or poly.is_empty:
            continue
        bi = bounds_list[i]
        if not _bounds_are_finite(bi):
            continue
        bx0, by0, bx1, by1 = bi
        bw, bh = (bx1 - bx0) / 1000.0, (by1 - by0) / 1000.0
        min_d, max_d = min(bw, bh), max(bw, bh)
        area_m2 = poly_areas[i] / 1_000_000.0
        is_small_tb_cell = area_m2 <= 6.5 and min_d <= 1.05 and max_d >= 2.2 * min_d
        is_wide_tb_banner = min_d <= 1.05 and max_d >= 8.0 * min_d
        if not (is_small_tb_cell or is_wide_tb_banner):
            continue
        near_bot = by0 <= g_miny + g_span_y * 0.10
        near_right = bx1 >= g_maxx - g_span_x * 0.12
        if not (near_bot or near_right):
            continue
        has_tb_text = False
        has_any_text = False
        if text_labels:
            if text_tree is None:
                text_tree = STRtree([pt for _, pt, _ in text_labels])
            prep_poly = prep(poly)
            for t_idx in sorted(int(k) for k in text_tree.query(poly)):
                raw_t, pt, _ = text_labels[t_idx]
                if prep_poly.contains(pt):
                    has_any_text = True
                    if any(tok in normalize_label(raw_t) for tok in _TITLEBLOCK_HEADER_TOKENS):
                        has_tb_text = True
                        break
        if has_tb_text:
            keep_mask[i] = False
            continue
        # Live keep_mask[j] read in strict 0..P-1 order matches baseline mutation semantics
        room_cands = _query_dwithin_candidates(polys, tree_slot, poly, 350.0, max_abs_coord)
        touches_interior_room = any(
            keep_mask[j]
            and i != j
            and poly_areas[j] >= 6_000_000.0
            and poly.distance(polys[j]) <= 350.0
            for j in room_cands
        )
        if touches_interior_room:
            continue
        if is_wide_tb_banner and not has_any_text:
            keep_mask[i] = False
            continue
        if is_small_tb_cell:
            peer_cands = _query_dwithin_candidates(polys, tree_slot, poly, 250.0, max_abs_coord)
            has_peer = any(
                i != j
                and poly_areas[j] / 1e6 <= 6.5
                and _bounds_are_finite(bounds_list[j])
                and min(
                    bounds_list[j][2] - bounds_list[j][0],
                    bounds_list[j][3] - bounds_list[j][1],
                )
                <= 1150.0
                and poly.distance(polys[j]) <= 250.0
                for j in peer_cands
            )
            if has_peer:
                keep_mask[i] = False


def _is_wrapper_polygon(
    i: int,
    poly: Polygon,
    solid_i: Polygon,
    bounds_i: tuple[float, float, float, float],
    areas: list[float],
    rep_pts: list[Point],
    rep_tree: STRtree,
    global_box: tuple[float, float, float, float, float, float],
) -> bool:
    """Return True if polygon `i` is an outer-shell / hollow ring / yard / skin wrapper."""
    bx0, by0, bx1, by1 = bounds_i
    bx_poly = shapely_box(bx0, by0, bx1, by1)
    cand_js = sorted(int(j) for j in rep_tree.query(bx_poly))

    area_i = areas[i]
    solid_area = max(solid_i.area, 1.0)
    ch_area = max(poly.convex_hull.area, 1.0)
    solidity = area_i / ch_area

    prep_solid = prep(solid_i)
    enclosed_count = 0
    enclosed_area = 0.0
    solid_cap = solid_area * 0.72
    for j in cand_js:
        if i == j or areas[j] >= solid_cap:
            continue
        if prep_solid.contains(rep_pts[j]):
            enclosed_count += 1
            enclosed_area += areas[j]

    prep_poly = prep_solid if not poly.interiors else prep(poly)
    directly_contained = 0
    for j in cand_js:
        if i != j and area_i > areas[j] * 1.15 and prep_poly.contains(rep_pts[j]):
            directly_contained += 1
            if directly_contained >= 2:
                return True

    if poly.interiors and (
        enclosed_count >= 2 or (enclosed_count >= 1 and enclosed_area >= solid_area * 0.30)
    ):
        return True

    g_minx, g_miny, g_maxx, g_maxy, g_span_x, g_span_y = global_box
    if enclosed_count >= 2 and solidity < 0.68:
        touches_outer_edges = sum(
            (
                bx0 <= g_minx + g_span_x * 0.04,
                bx1 >= g_maxx - g_span_x * 0.04,
                by0 <= g_miny + g_span_y * 0.04,
                by1 >= g_maxy - g_span_y * 0.04,
            )
        )
        try:
            wide_core = poly.buffer(-1350.0, quad_segs=1, join_style="mitre")
        except GEOSException:
            wide_core = make_valid(set_precision(poly, 10.0)).buffer(-1350.0, quad_segs=1)
        is_wide_yard = (not wide_core.is_empty) and (wide_core.area > 1_500_000.0)
        if (
            touches_outer_edges >= 3
            or enclosed_count >= 3
            or (is_wide_yard and enclosed_area >= area_i * 0.45)
        ):
            return True

    # Gate bounding-box wrapper check before scanning candidates
    check_2 = solidity < 0.35 and area_i >= 6_000_000.0
    check_3 = solidity < 0.58 and area_i >= 12_000_000.0
    if check_2 or check_3:
        bx_cap = bx_poly.area * 0.55
        bx_enclosed = 0
        needed = 2 if check_2 else 3
        for j in cand_js:
            if i == j or areas[j] >= bx_cap:
                continue
            rpt = rep_pts[j]
            if not rpt.is_empty and bx0 < rpt.x < bx1 and by0 < rpt.y < by1:
                bx_enclosed += 1
                if bx_enclosed >= needed:
                    return True
    return False


def _prune_void_x_polygons(
    polys: list[Polygon],
    keep_mask: list[bool],
    all_lines: list[tuple[Point2D, Point2D]],
) -> None:
    """Reject Open-To-Sky / Lightwell diagonal-X void boxes using an `STRtree` of diagonals."""
    diag_items: list[tuple[LineString, float, float]] = []
    diag_segs: list[LineString] = []
    for p0, p1 in all_lines:
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        if abs(dx) < 120.0 or abs(dy) < 120.0:
            continue
        if dx * dx + dy * dy < 1_000_000.0:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        if 8.0 <= ang <= 82.0 or 98.0 <= ang <= 172.0:
            seg = LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
            diag_segs.append(seg)
            diag_items.append((seg, math.hypot(dx, dy), ang))
    if not diag_items:
        return
    diag_tree = STRtree(diag_segs)
    for i, poly in enumerate(polys):
        if not keep_mask[i]:
            continue
        if _has_full_span_void_x(poly, [], diag_items=diag_items, diag_tree=diag_tree):
            keep_mask[i] = False


def filter_non_room_polygons(
    polys: list[Polygon],
    *,
    all_lines: list[tuple[Point2D, Point2D]] | None = None,
    text_labels: list[tuple[str, Point, str]] | None = None,
) -> list[Polygon]:
    """Prune non-room architectural artifacts while keeping every genuine interior room.

    Rejects:
    1. Outer-shell, hollow annular ring, sheet-margin, wall-cavity skin, and exterior
       plot-compound-yard wrapper polygons that wrap around multiple interior rooms.
    2. Narrow aligned title-block table cells sitting along the outer sheet border.
    3. Large Open-To-Sky / Lightwell / Atrium diagonal-X void boxes.
    """
    if len(polys) <= 1:
        return polys

    bounds_list: list[tuple[float, float, float, float]] = [p.bounds for p in polys]
    valid_bounds = [b for b in bounds_list if _bounds_are_finite(b)]
    if not valid_bounds:
        return polys

    hulls: list[Polygon] = [Polygon() if p.is_empty else Polygon(p.exterior) for p in polys]
    rep_pts: list[Point] = [p.representative_point() for p in polys]
    areas: list[float] = [p.area for p in polys]

    g_minx = min(b[0] for b in valid_bounds)
    g_miny = min(b[1] for b in valid_bounds)
    g_maxx = max(b[2] for b in valid_bounds)
    g_maxy = max(b[3] for b in valid_bounds)
    g_span_x = max(g_maxx - g_minx, 1.0)
    g_span_y = max(g_maxy - g_miny, 1.0)
    global_box = (g_minx, g_miny, g_maxx, g_maxy, g_span_x, g_span_y)
    max_abs_coord = max(abs(g_minx), abs(g_miny), abs(g_maxx), abs(g_maxy), 1.0)

    keep_mask = [True] * len(polys)
    rep_tree = STRtree(rep_pts)

    # Pass 1: Reject wrapper / frame / wall-skin / plot-yard polygons
    for i, poly in enumerate(polys):
        bi = bounds_list[i]
        if poly.is_empty or not _bounds_are_finite(bi):
            continue
        if _is_wrapper_polygon(i, poly, hulls[i], bi, areas, rep_pts, rep_tree, global_box):
            keep_mask[i] = False

    # Shared lazy STRtree across Passes 2 & 4
    poly_tree_slot: list[STRtree | None] = [None]

    # Pass 2: Reject bottom/right aligned title-block table cells & detached banners
    _prune_titleblock_strip_polygons(
        polys,
        keep_mask,
        bounds_list,
        global_box,
        text_labels,
        areas=areas,
        poly_tree_slot=poly_tree_slot,
        max_abs_coord=max_abs_coord,
    )

    # Pass 3: Reject Open-To-Sky / Lightwell diagonal-X void boxes
    if all_lines and sum(keep_mask) >= 2:
        _prune_void_x_polygons(polys, keep_mask, all_lines)

    # Pass 4: Reject isolated circular callout / keynote / north-arrow bubbles
    if sum(keep_mask) >= 3:
        _filter_isolated_callout_bubbles(
            polys,
            keep_mask,
            areas=areas,
            poly_tree_slot=poly_tree_slot,
            max_abs_coord=max_abs_coord,
        )

    kept = [p for p, ok in zip(polys, keep_mask, strict=True) if ok]
    return kept if kept else polys


def _filter_isolated_callout_bubbles(
    polys: list[Polygon],
    keep_mask: list[bool],
    *,
    areas: list[float] | None = None,
    poly_tree_slot: list[STRtree | None] | None = None,
    max_abs_coord: float = 1.0,
) -> None:
    """Reject isolated circular callout / keynote / north-arrow bubbles (Pass 4)."""
    poly_areas = areas if areas is not None else [p.area for p in polys]
    tree_slot = poly_tree_slot if poly_tree_slot is not None else [None]
    for i, poly in enumerate(polys):
        if not keep_mask[i] or poly.is_empty:
            continue
        area_m2 = poly_areas[i] / 1_000_000.0
        perim_m = max(poly.length / 1000.0, 0.1)
        circularity = (4.0 * math.pi * area_m2) / (perim_m * perim_m)
        n_verts = len(poly.exterior.coords) - 1
        if area_m2 <= 3.5 and circularity >= 0.85 and n_verts >= 8:
            cands = _query_dwithin_candidates(polys, tree_slot, poly, 400.0, max_abs_coord)
            touches_other = any(
                keep_mask[j] and i != j and poly.distance(polys[j]) <= 400.0 for j in cands
            )
            if not touches_other:
                keep_mask[i] = False


def _extract_stair_flight_boxes(
    lines: list[tuple[Point2D, Point2D]],
    *,
    from_explicit_stair_layer: bool = False,
) -> list[Polygon]:
    """Detect rectangular stair flight footprints from periodic parallel tread line segments."""
    if len(lines) < 4:
        return []

    # Deduplicate overlapping segments on a 20 mm grid and bucket by 5-deg orientation
    seen_segs: set[tuple[int, int, int, int]] = set()
    by_bucket: dict[int, list[tuple[float, float, float, float, float, float, float]]] = (
        defaultdict(list)
    )
    for p0, p1 in lines:
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if not (600.0 <= ln <= 2800.0):
            continue
        q0 = (round(p0.x_mm / 20.0), round(p0.y_mm / 20.0))
        q1 = (round(p1.x_mm / 20.0), round(p1.y_mm / 20.0))
        skey = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        if skey in seen_segs:
            continue
        seen_segs.add(skey)

        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        b = round(ang / 5.0) % 36
        ux, uy = dx / ln, dy / ln
        # Project midpoint along tangent (u) and normal (n = -uy, ux)
        mx, my = 0.5 * (p0.x_mm + p1.x_mm), 0.5 * (p0.y_mm + p1.y_mm)
        nx, ny = -uy, ux
        t_proj = mx * ux + my * uy
        n_proj = mx * nx + my * ny
        by_bucket[b].append((n_proj, t_proj, ln, mx, my, ux, uy))

    flights: list[tuple[Polygon, float, float]] = []  # (poly, ux, uy)
    short_returns: list[tuple[Polygon, float, float]] = []
    min_treads = 4 if from_explicit_stair_layer else 5
    t_bin_size = 350.0

    for raw_items in by_bucket.values():
        if len(raw_items) < 3:
            continue
        # Cap giant unlayered hatch dumps while preserving spatial diversity
        items = (
            raw_items[:4000]
            if (not from_explicit_stair_layer and len(raw_items) > 4000)
            else raw_items
        )

        used = [False] * len(items)
        # Spatial hash by tangent projection bin -> O(K) neighbor lookup instead of O(K^2)!
        t_bins: dict[int, list[int]] = defaultdict(list)
        for idx, it in enumerate(items):
            t_bins[math.floor(it[1] / t_bin_size)].append(idx)

        for start_i in range(len(items)):
            if used[start_i]:
                continue
            _ref_n, ref_t, ref_ln, _mx, _my, _ux, _uy = items[start_i]
            t_tol = max(280.0, ref_ln * 0.25)
            bin_rad = math.ceil(t_tol / t_bin_size)
            c_bin = math.floor(ref_t / t_bin_size)
            lane: list[int] = []
            for nb in range(c_bin - bin_rad, c_bin + bin_rad + 1):
                for k in t_bins.get(nb, ()):
                    if used[k]:
                        continue
                    it = items[k]
                    if abs(it[1] - ref_t) <= t_tol and 0.72 <= (it[2] / ref_ln) <= 1.38:
                        lane.append(k)
            if len(lane) < 3:
                continue
            lane.sort(key=lambda k: items[k][0])

            # Walk monotonic chains with uniform step pitch 150-390 mm, tolerating a single
            # diagonal stair cut-line break (~2x pitch) splitting a mid-flight tread!
            chain: list[int] = [lane[0]]
            for lane_pos in range(1, len(lane)):
                k = lane[lane_pos]
                gap = items[k][0] - items[chain[-1]][0]
                if gap < 80.0:
                    continue
                if 150.0 <= gap <= 390.0:
                    chain.append(k)
                    continue
                # Check for a single stair cut-line split tread (gap ~= 2 * local pitch)
                is_cutline_hop = False
                if 390.0 < gap <= 740.0:
                    if len(chain) >= 2:
                        prev_g = items[chain[-1]][0] - items[chain[-2]][0]
                        if 150.0 <= prev_g <= 390.0 and 1.65 <= (gap / prev_g) <= 2.35:
                            is_cutline_hop = True
                    if not is_cutline_hop and lane_pos + 1 < len(lane):
                        next_g = items[lane[lane_pos + 1]][0] - items[k][0]
                        if 150.0 <= next_g <= 390.0 and 1.65 <= (gap / next_g) <= 2.35:
                            is_cutline_hop = True
                if is_cutline_hop:
                    chain.append(k)
                else:
                    added_primary = (
                        _append_flight_if_valid(chain, items, flights, used)
                        if len(chain) >= min_treads
                        else False
                    )
                    if (not added_primary) and len(chain) >= 3:
                        _append_flight_if_valid(
                            chain,
                            items,
                            short_returns,
                            used,
                            min_run_mm=550.0,
                            min_area_mm2=650_000.0,
                        )
                    chain = [k]
            added_primary = (
                _append_flight_if_valid(chain, items, flights, used)
                if len(chain) >= min_treads
                else False
            )
            if (not added_primary) and len(chain) >= 3:
                _append_flight_if_valid(
                    chain, items, short_returns, used, min_run_mm=550.0, min_area_mm2=650_000.0
                )

    if not flights:
        return []

    # Reject 2D floor tile grids (crossing perpendicular periodic lines inside the same box,
    # e.g. 30x30 cm Cyprus veranda ceramic tiles that mimic 160-370 mm stair tread pitch!)
    if not from_explicit_stair_layer:
        filtered_flights: list[tuple[Polygon, float, float]] = []
        for fpoly, ux, uy in flights:
            fx0, fy0, fx1, fy1 = fpoly.bounds
            perp_projs: list[float] = []
            for p0, p1 in lines:
                if (
                    max(p0.x_mm, p1.x_mm) < fx0
                    or min(p0.x_mm, p1.x_mm) > fx1
                    or max(p0.y_mm, p1.y_mm) < fy0
                    or min(p0.y_mm, p1.y_mm) > fy1
                ):
                    continue
                dx, dy = p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm
                ln = math.hypot(dx, dy)
                if ln < 450.0:
                    continue
                # Nearly perpendicular to the stair treads (|dot| <= 0.20)
                if abs((dx / ln) * ux + (dy / ln) * uy) > 0.20:
                    continue
                mx, my = 0.5 * (p0.x_mm + p1.x_mm), 0.5 * (p0.y_mm + p1.y_mm)
                if fpoly.contains(Point(mx, my)):
                    proj = mx * ux + my * uy
                    if all(abs(proj - ep) >= 120.0 for ep in perp_projs):
                        perp_projs.append(proj)
                        if len(perp_projs) >= 3:
                            break
            if len(perp_projs) < 3:
                filtered_flights.append((fpoly, ux, uy))
        flights = filtered_flights
        if not flights:
            return []

    # Merge adjacent primary flights (e.g. U-turn / L-turn dog-leg stairs + landing <= 1350 mm)
    if len(flights) > 120:
        flights.sort(key=lambda f: f[0].area, reverse=True)
        flights = flights[:120]
    n_f = len(flights)
    adj: dict[int, set[int]] = {i: set() for i in range(n_f)}
    for i in range(n_f):
        for j in range(i + 1, n_f):
            if flights[i][0].distance(flights[j][0]) <= 1350.0:
                adj[i].add(j)
                adj[j].add(i)

    seen: set[int] = set()
    merged_stairs: list[Polygon] = []
    for i in range(n_f):
        if i in seen:
            continue
        stack = [i]
        comp: list[int] = []
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u)
            comp.append(u)
            stack.extend(adj[u] - seen)
        comp_polys = [flights[k][0] for k in comp]
        comb = unary_union(comp_polys)
        # Use tight oriented bounding rectangle (minimum_rotated_rectangle) so U-turn flights
        # include their central landing cleanly!
        env = comb.minimum_rotated_rectangle if len(comp) <= 4 else comb.envelope
        if not (isinstance(env, Polygon) and env.is_valid):
            continue

        # Attach perpendicular 3-4 tread L-turn return flights touching this verified staircase
        # (including the corner landing square) without inflating the L-shape into a full box!
        if len(comp) == 1 and short_returns:
            p_poly, p_ux, p_uy = flights[comp[0]]
            for sr_poly, s_ux, s_uy in short_returns:
                if abs(p_ux * s_ux + p_uy * s_uy) > 0.25:
                    continue
                if p_poly.distance(sr_poly) > 1150.0:
                    continue
                px0, py0, px1, py1 = p_poly.bounds
                sx0, sy0, sx1, sy1 = sr_poly.bounds
                # Candidate corner landing bridges the X-extent of one flight & Y-extent of other
                cand_a = shapely_box(px0, sy0, px1, sy1)
                cand_b = shapely_box(sx0, py0, sx1, py1)
                landing = (
                    cand_a
                    if (cand_a.distance(p_poly) + cand_a.distance(sr_poly))
                    <= (cand_b.distance(p_poly) + cand_b.distance(sr_poly))
                    else cand_b
                )
                if landing.area <= 4_500_000.0:
                    l_union = unary_union([env, sr_poly, landing])
                    if not isinstance(l_union, Polygon):
                        l_union = unary_union(
                            [env, sr_poly, landing.buffer(150.0, join_style="mitre")]
                        )
                    if isinstance(l_union, Polygon) and l_union.is_valid:
                        env = l_union
                        break

        area_m2 = env.area / 1_000_000.0
        if 1.9 <= area_m2 <= 30.0:
            merged_stairs.append(env)
    return merged_stairs


def _append_flight_if_valid(
    chain: list[int],
    items: list[tuple[float, float, float, float, float, float, float]],
    flights: list[tuple[Polygon, float, float]],
    used: list[bool],
    *,
    min_run_mm: float = 850.0,
    min_area_mm2: float = 1_500_000.0,
) -> bool:
    """Validate uniform tread pitch and append oriented flight footprint polygon."""
    ns = [items[k][0] for k in chain]
    gaps = [ns[i + 1] - ns[i] for i in range(len(ns) - 1)]
    if not gaps:
        return False
    normal_gaps = [g for g in gaps if g <= 400.0]
    if not normal_gaps:
        return False
    med_gap = sorted(normal_gaps)[len(normal_gaps) // 2]
    if not (160.0 <= med_gap <= 370.0):
        return False
    cutline_gaps = sum(
        1 for g in gaps if g > 400.0 and abs(g - 2.0 * med_gap) <= max(95.0, med_gap * 0.45)
    )
    if cutline_gaps > 1:
        return False
    consistent = (
        sum(1 for g in gaps if abs(g - med_gap) <= max(65.0, med_gap * 0.30)) + cutline_gaps
    )
    min_consistent = 2 if len(gaps) <= 3 else max(3, int(len(gaps) * 0.72))
    if consistent < min_consistent:
        return False
    run_len = ns[-1] - ns[0]
    if run_len < min_run_mm:
        return False

    # Construct flight rectangle in (t, n) coordinates transformed back to (x, y)
    ux = items[chain[0]][5]
    uy = items[chain[0]][6]
    nx, ny = -uy, ux
    med_t = sorted(items[k][1] for k in chain)[len(chain) // 2]
    med_w = sorted(items[k][2] for k in chain)[len(chain) // 2]
    t0, t1 = med_t - med_w * 0.5, med_t + med_w * 0.5
    n0, n1 = ns[0] - med_gap * 0.5, ns[-1] + med_gap * 0.5
    corners = [
        (t0 * ux + n0 * nx, t0 * uy + n0 * ny),
        (t1 * ux + n0 * nx, t1 * uy + n0 * ny),
        (t1 * ux + n1 * nx, t1 * uy + n1 * ny),
        (t0 * ux + n1 * nx, t0 * uy + n1 * ny),
    ]
    poly = Polygon(corners)
    if poly.is_valid and min_area_mm2 <= poly.area <= 22_000_000.0:
        flights.append((poly, ux, uy))
        for k in chain:
            used[k] = True
        return True
    return False


def _carve_stair_without_interior_hole(
    host: Polygon, sbox: Polygon
) -> tuple[BaseGeometry, Polygon]:
    """Carve stair `sbox` out of `host` without leaving an interior hole in `host`.

    Simple room rings drop interior holes on serialization, causing 100%-overlapping stair rooms.
    When stair treads sit 30-460 mm inset from adjacent host wall(s) (stringer/balustrade gap),
    snap ONLY the wall-adjacent face(s) flush to `host.exterior` without inflating open sides.
    For freestanding interior island stairs > 460 mm from every wall, slice a thin seam to the
    nearest exterior edge so `host` stays hole-free and `sbox` keeps its exact footprint.
    """
    stair_cut = sbox
    try:
        carved: BaseGeometry = host.difference(sbox.buffer(20.0))
    except GEOSException:
        carved = make_valid(host).difference(make_valid(sbox))
    if not (isinstance(carved, Polygon) and len(carved.interiors) > 0):
        return carved, stair_cut

    # Directional flush-snap ONLY along cardinal face(s) within <= 460 mm of host's boundary
    snapped: BaseGeometry = sbox
    did_snap = False
    for dx_dir, dy_dir in ((-1.0, 0.0), (1.0, 0.0), (0.0, -1.0), (0.0, 1.0)):
        snap_step = 0.0
        for step in (60.0, 120.0, 180.0, 260.0, 360.0, 460.0):
            shifted = translate(sbox, xoff=dx_dir * step, yoff=dy_dir * step)
            if not host.contains(shifted):
                snap_step = step
                break
        if snap_step > 0.0:
            did_snap = True
            base_geom = snapped
            snapped = unary_union(
                [
                    base_geom,
                    translate(
                        base_geom, xoff=dx_dir * snap_step * 0.5, yoff=dy_dir * snap_step * 0.5
                    ),
                    translate(base_geom, xoff=dx_dir * snap_step, yoff=dy_dir * snap_step),
                ]
            )
    if did_snap:
        try:
            snapped_in = host.intersection(snapped)
            flushed = host.difference(snapped.buffer(5.0))
        except GEOSException:
            snapped_in = sbox
            flushed = carved
        if (isinstance(flushed, Polygon) and len(flushed.interiors) == 0) or isinstance(
            flushed, MultiPolygon
        ):
            if isinstance(snapped_in, Polygon) and snapped_in.is_valid:
                stair_cut = snapped_in
            return flushed, stair_cut

    # Fallback for freestanding island staircases > 460 mm from every wall: thin exterior seam
    try:
        pt_s, pt_h = nearest_points(sbox, host.exterior)
        seam = LineString([pt_s, pt_h])
        if seam.length > 0.0:
            slit_cut = host.difference(unary_union([sbox.buffer(20.0), seam.buffer(25.0)]))
            if (isinstance(slit_cut, Polygon) and len(slit_cut.interiors) == 0) or isinstance(
                slit_cut, MultiPolygon
            ):
                return slit_cut, sbox
    except GEOSException:
        pass
    return carved, stair_cut


def integrate_detected_stairwells(
    room_polys: list[Polygon],
    *,
    stair_layer_lines: list[tuple[Point2D, Point2D]] | None = None,
    all_lines: list[tuple[Point2D, Point2D]] | None = None,
    wall_lines: list[tuple[Point2D, Point2D]] | None = None,
) -> StairEnclosureResult:
    """Detect staircases, lock stair rooms, carve stairwells out of blobs & add open stairs."""
    if not room_polys:
        return StairEnclosureResult(set(), [], list(room_polys))

    stair_boxes: list[Polygon] = []
    if stair_layer_lines:
        stair_boxes.extend(
            _extract_stair_flight_boxes(stair_layer_lines, from_explicit_stair_layer=True)
        )
    if all_lines:
        geom_boxes = _extract_stair_flight_boxes(all_lines, from_explicit_stair_layer=False)
        for gb in geom_boxes:
            if not any(
                sb.intersects(gb) and sb.intersection(gb).area >= min(sb.area, gb.area) * 0.30
                for sb in stair_boxes
            ):
                stair_boxes.append(gb)

    if not stair_boxes:
        return StairEnclosureResult(set(), [], list(room_polys))

    # Keep only staircases spatially attached to the building footprint (<= 2.3 m landing gap)
    building_union = unary_union(room_polys)
    if wall_lines:
        w_ls = [
            LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
            for p0, p1 in wall_lines[:2000]
            if _seg_len(p0, p1) >= 250.0
        ]
        if w_ls:
            building_ref = unary_union([building_union, unary_union(w_ls).buffer(150.0)])
        else:
            building_ref = building_union
    else:
        building_ref = building_union
    building_near = prep(building_ref.buffer(2300.0))

    updated = list(room_polys)
    locked_stair_indices: set[int] = set()
    carved_landing_indices: set[int] = set()
    new_stairs: list[Polygon] = []

    for sbox in stair_boxes:
        if not building_near.intersects(sbox):
            continue
        # Reject huge exterior stair aprons / elevation line arrays
        if sbox.area < 1_900_000.0 or sbox.area > 28_000_000.0:
            continue

        # Check overlap with existing room polygons
        overlaps: list[tuple[int, float]] = []
        for idx, rpoly in enumerate(updated):
            if not rpoly.intersects(sbox):
                continue
            inter_a = float(rpoly.intersection(sbox).area)
            if inter_a > 500_000.0:
                overlaps.append((idx, inter_a))

        if not overlaps:
            # Open unwalled staircase separated by a stairwell landing (<= 2.2 m)
            if building_union.distance(sbox) <= 2200.0:
                new_stairs.append(sbox)
            continue

        best_idx, best_inter = max(overlaps, key=lambda kv: kv[1])
        host = updated[best_idx]
        host_area_m2 = host.area / 1_000_000.0

        rem_area_m2 = host_area_m2 - (best_inter / 1_000_000.0)
        host_solidity = host.area / max(host.convex_hull.area, 1.0)
        # Case 1: Dedicated compact stairwell enclosure (convex rectangular stair room, or
        # stair occupies >=68% / leaves <2.2 m² of non-convex landing)
        if host_area_m2 <= 26.0 and (
            best_inter >= host.area * 0.68
            or (best_inter >= host.area * 0.30 and (rem_area_m2 < 2.2 or host_solidity >= 0.95))
        ):
            locked_stair_indices.add(best_idx)
            continue

        # Case 2: Stair sits inside a merged hallway/landing or open-plan room (>=2.2 m² remainder)
        min_rem_mm2 = 2_000_000.0 if host_area_m2 <= 26.0 else 4_000_000.0
        if best_inter >= sbox.area * 0.50 and rem_area_m2 >= 2.2:
            carved, stair_cut = _carve_stair_without_interior_hole(host, sbox)
            # Clip carved stair strictly inside host so it never overlaps adjacent closets/rooms
            try:
                clipped_stair = host.intersection(stair_cut)
            except GEOSException:
                clipped_stair = stair_cut
            if isinstance(clipped_stair, MultiPolygon):
                st_parts = [g for g in clipped_stair.geoms if isinstance(g, Polygon)]
                clipped_stair = max(st_parts, key=lambda g: g.area) if st_parts else stair_cut
            if (
                isinstance(clipped_stair, Polygon)
                and clipped_stair.is_valid
                and clipped_stair.area >= 1_800_000.0
            ):
                stair_cut = clipped_stair

            if isinstance(carved, MultiPolygon):
                parts = [
                    g
                    for g in carved.geoms
                    if isinstance(g, Polygon) and g.area >= min_rem_mm2 and len(g.interiors) == 0
                ]
                if parts:
                    carved = max(parts, key=lambda g: g.area)
            if (
                isinstance(carved, Polygon)
                and carved.is_valid
                and len(carved.interiors) == 0
                and carved.area >= min_rem_mm2
            ):
                carved = _prune_thin_carve_slivers(carved)
                # If carving left only a thin U/C-wrapper skin around the stair, replace host
                carved_sol = carved.area / max(carved.convex_hull.area, 1.0)
                if carved_sol < 0.42 and carved.convex_hull.contains(
                    stair_cut.representative_point()
                ):
                    updated[best_idx] = stair_cut
                    locked_stair_indices.add(best_idx)
                else:
                    updated[best_idx] = carved
                    if host_area_m2 <= 26.0:
                        carved_landing_indices.add(best_idx)
                    new_stairs.append(stair_cut)
                continue

        # Safe fallback when carving could not yield a clean remainder on a compact stair room
        if host_area_m2 <= 26.0 and best_inter >= host.area * 0.30:
            locked_stair_indices.add(best_idx)

    return StairEnclosureResult(
        locked_room_indices=locked_stair_indices,
        new_stair_polys=new_stairs,
        updated_room_polys=updated,
        carved_landing_indices=carved_landing_indices,
    )


def _prune_thin_carve_slivers(poly: Polygon, min_width_mm: float = 300.0) -> Polygon:
    """Remove thin (<300 mm) stringer-gap needle tails left after subtracting stair treads."""
    half = min_width_mm * 0.5
    try:
        opened = poly.buffer(-half, quad_segs=1, join_style="mitre").buffer(
            half + 5.0, quad_segs=1, join_style="mitre"
        )
        cleaned = poly.intersection(opened)
    except GEOSException:
        return poly
    if isinstance(cleaned, MultiPolygon):
        parts = [g for g in cleaned.geoms if isinstance(g, Polygon) and len(g.interiors) == 0]
        if not parts:
            return poly
        cleaned = max(parts, key=lambda g: g.area)
    if (
        isinstance(cleaned, Polygon)
        and cleaned.is_valid
        and len(cleaned.interiors) == 0
        and cleaned.area >= poly.area * 0.75
    ):
        return cleaned
    return poly
