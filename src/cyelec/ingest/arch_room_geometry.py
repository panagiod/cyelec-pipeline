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
from collections import defaultdict
from dataclasses import dataclass

from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import unary_union
from shapely.prepared import prep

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


def bridge_architectural_openings(
    wall_lines: list[tuple[Point2D, Point2D]],
    *,
    min_gap_mm: float = 500.0,
    max_colinear_gap_mm: float = 1550.0,
    max_t_gap_mm: float = 1400.0,
) -> list[LineString]:
    """Synthesize virtual doorway closure segments across un-arced wall jamb openings.

    Real AutoCAD/Revit drawings break wall segments at every doorway or passage (`600-1400 mm`).
    When door swing arcs are absent, on another layer, or exploded into blocks, `polygonize` leaves
    rooms open and drops them completely. This bridges:
    1. Colinear opposing wall jambs separated by `500-1550 mm` (same wall axis within 150 mm).
    2. Dangling wall ends facing a perpendicular wall across a `500-1400 mm` doorway gap.
    """
    # Filter to structural wall segments (>= 300 mm) so tiny furniture/hatch ticks never bridge
    segs: list[tuple[float, float, float, float, float, float, float]] = []
    # (x0, y0, x1, y1, ux, uy, length)
    for p0, p1 in wall_lines:
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if ln < 300.0:
            continue
        segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm, dx / ln, dy / ln, ln))

    if len(segs) < 4 or len(segs) > 3500:
        return []

    # Build a spatial grid (cell = 300 mm) of endpoints + segments to identify dangling wall tips
    cell_sz = 300.0
    ep_grid: dict[tuple[int, int], list[tuple[int, float, float, float, float]]] = defaultdict(list)
    seg_grid: dict[tuple[int, int], list[int]] = defaultdict(list)

    for idx, (x0, y0, x1, y1, ux, uy, ln) in enumerate(segs):
        # Outward unit vectors at each endpoint: (-ux, -uy) at p0, (+ux, +uy) at p1
        for px, py, ox, oy in ((x0, y0, -ux, -uy), (x1, y1, ux, uy)):
            ep_grid[(math.floor(px / cell_sz), math.floor(py / cell_sz))].append(
                (idx, px, py, ox, oy)
            )
        steps = max(1, min(40, int(ln / cell_sz) + 1))
        for s in range(steps + 1):
            t = s / steps
            gx = math.floor((x0 + (x1 - x0) * t) / cell_sz)
            gy = math.floor((y0 + (y1 - y0) * t) / cell_sz)
            seg_grid[(gx, gy)].append(idx)

    # Identify dangling/jamb endpoints: endpoints not continuing onto another long colinear/T wall
    # (allow short double-wall jamb end-caps <= 360 mm touching the endpoint!)
    jambs: list[tuple[int, float, float, float, float]] = []
    for idx, (x0, y0, x1, y1, ux, uy, _ln) in enumerate(segs):
        for px, py, ox, oy in ((x0, y0, -ux, -uy), (x1, y1, ux, uy)):
            gx, gy = math.floor(px / cell_sz), math.floor(py / cell_sz)
            # Check if another structural segment (>= 400 mm) closes or continues past this tip
            is_closed_corner = False
            for dx_c in (-1, 0, 1):
                for dy_c in (-1, 0, 1):
                    for oidx in seg_grid.get((gx + dx_c, gy + dy_c), ()):
                        if oidx == idx:
                            continue
                        ax, ay, bx, by, oux, ouy, oln = segs[oidx]
                        if oln < 380.0:
                            continue
                        # Distance from (px, py) to segment oidx
                        vx, vy = px - ax, py - ay
                        proj = max(0.0, min(oln, vx * oux + vy * ouy))
                        cx, cy = ax + oux * proj, ay + ouy * proj
                        d = math.hypot(px - cx, py - cy)
                        if d <= 85.0:
                            # Perpendicular segment touching the tip forms a closed wall corner
                            dot = abs(ox * oux + oy * ouy)
                            if dot < 0.35 or (80.0 < proj < oln - 80.0):
                                is_closed_corner = True
                                break
                            # If oidx is colinear and extends forward past (px, py), wall continues!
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

    if not jambs:
        return []

    # Spatial index for jambs (cell = 800 mm)
    jcell = 800.0
    jamb_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for j_i, (_sidx, px, py, _ox, _oy) in enumerate(jambs):
        jamb_grid[(math.floor(px / jcell), math.floor(py / jcell))].append(j_i)

    def _is_clear_span(
        x0: float, y0: float, x1: float, y1: float, skip_a: int, skip_b: int
    ) -> bool:
        """Return True if no existing long wall crosses the middle of the candidate bridge."""
        span_len = math.hypot(x1 - x0, y1 - y0)
        if span_len < 100.0:
            return False
        # Trim 80 mm off both ends so touching the two endpoint walls isn't flagged as crossing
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

    bridges: list[LineString] = []
    seen_bridge_keys: set[tuple[int, int, int, int]] = set()
    bridged_jambs: set[int] = set()

    def _add_bridge(ax: float, ay: float, bx: float, by: float) -> None:
        q0 = (round(ax / 60.0), round(ay / 60.0))
        q1 = (round(bx / 60.0), round(by / 60.0))
        key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        if key not in seen_bridge_keys:
            seen_bridge_keys.add(key)
            # Extend 40 mm into each wall so shapely noding joins reliably
            dx, dy = bx - ax, by - ay
            ln = max(math.hypot(dx, dy), 1.0)
            ux, uy = dx / ln, dy / ln
            bridges.append(
                LineString([(ax - ux * 40.0, ay - uy * 40.0), (bx + ux * 40.0, by + uy * 40.0)])
            )

    # Pass 1: Colinear opposing jamb pairs (standard doorways & open archways)
    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        gx, gy = math.floor(ax / jcell), math.floor(ay / jcell)
        best_j: int | None = None
        best_gap = max_colinear_gap_mm + 1.0
        for dx_c in (-2, -1, 0, 1, 2):
            for dy_c in (-2, -1, 0, 1, 2):
                for j in jamb_grid.get((gx + dx_c, gy + dy_c), ()):
                    if j <= i:
                        continue
                    sidx_b, bx, by, ox_b, oy_b = jambs[j]
                    if sidx_b == sidx_a:
                        continue
                    # Must point almost directly opposite each other (cos <= -0.99 -> <= 8 deg)
                    if (ox_a * ox_b + oy_a * oy_b) > -0.985:
                        continue
                    vx, vy = bx - ax, by - ay
                    fwd = vx * ox_a + vy * oy_a
                    if not (min_gap_mm <= fwd <= max_colinear_gap_mm):
                        continue
                    perp = abs(-vy * ox_a + vx * oy_a)
                    if perp > 140.0:
                        continue
                    if fwd < best_gap:
                        best_gap = fwd
                        best_j = j
        if best_j is not None:
            sidx_b, bx, by, _ox_b, _oy_b = jambs[best_j]
            if _is_clear_span(ax, ay, bx, by, sidx_a, sidx_b):
                _add_bridge(ax, ay, bx, by)
                bridged_jambs.add(i)
                bridged_jambs.add(best_j)

    # Pass 2: Perpendicular T-jamb closure (doorway opening directly into a perpendicular wall)
    for i, (sidx_a, ax, ay, ox_a, oy_a) in enumerate(jambs):
        if i in bridged_jambs:
            continue
        ray_x1 = ax + ox_a * max_t_gap_mm
        ray_y1 = ay + oy_a * max_t_gap_mm
        cx0 = math.floor(min(ax, ray_x1) / cell_sz) - 1
        cx1 = math.floor(max(ax, ray_x1) / cell_sz) + 1
        cy0 = math.floor(min(ay, ray_y1) / cell_sz) - 1
        cy1 = math.floor(max(ay, ray_y1) / cell_sz) + 1
        best_hit: tuple[float, float, float, int] | None = None
        checked: set[int] = {sidx_a}
        for gx in range(cx0, cx1 + 1):
            for gy in range(cy0, cy1 + 1):
                for sidx_b in seg_grid.get((gx, gy), ()):
                    if sidx_b in checked:
                        continue
                    checked.add(sidx_b)
                    bx0, by0, bx1, by1, oux, ouy, bln = segs[sidx_b]
                    if bln < 450.0:
                        continue
                    # Must be nearly perpendicular (|dot| <= 0.18 -> 80-100 deg)
                    if abs(ox_a * oux + oy_a * ouy) > 0.18:
                        continue
                    # Ray-segment intersection: P + t*O = B0 + u*(B1 - B0)
                    denom = ox_a * (by1 - by0) - oy_a * (bx1 - bx0)
                    if abs(denom) < 1e-6:
                        continue
                    t_param = ((bx0 - ax) * (by1 - by0) - (by0 - ay) * (bx1 - bx0)) / denom
                    u_param = ((bx0 - ax) * oy_a - (by0 - ay) * ox_a) / denom
                    if not (min_gap_mm <= t_param <= max_t_gap_mm):
                        continue
                    if not (-0.05 <= u_param <= 1.05):
                        continue
                    hx, hy = ax + ox_a * t_param, ay + oy_a * t_param
                    if best_hit is None or t_param < best_hit[0]:
                        best_hit = (t_param, hx, hy, sidx_b)
        if best_hit is not None:
            _t, hx, hy, sidx_b = best_hit
            if _is_clear_span(ax, ay, hx, hy, sidx_a, sidx_b):
                _add_bridge(ax, ay, hx, hy)
                bridged_jambs.add(i)

    return bridges


def _has_full_span_void_x(poly: Polygon, all_lines: list[tuple[Point2D, Point2D]]) -> bool:
    """Return True if a polygon contains an Open-To-Sky / Lightwell diagonal-X cross.

    Rejects large X-crossed voids (`>= 4.5 m²`) AND elongated side-facade lightwell shafts
    (`>= 2.0 m²`, aspect `>= 2.0`), while preserving compact square interior lift shafts
    (`1.5–4.5 m²`, aspect `< 2.0`) for `LIFT_SHAFT` recognition.
    """
    area_m2 = poly.area / 1_000_000.0
    if area_m2 < 2.0:
        return False
    minx, miny, maxx, maxy = poly.bounds
    bw, bh = maxx - minx, maxy - miny
    short_d, long_d = min(bw, bh), max(bw, bh)
    aspect = long_d / max(short_d, 1.0)
    if area_m2 < 4.5 and aspect < 2.0:
        return False
    diag_len = math.hypot(bw, bh)
    if diag_len < 1900.0:
        return False
    padded = poly.buffer(140.0)
    cx, cy = (minx + maxx) * 0.5, (miny + maxy) * 0.5
    pos_diags: list[LineString] = []
    neg_diags: list[LineString] = []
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
        if ln < diag_len * 0.52:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        if not (8.0 <= ang <= 82.0 or 98.0 <= ang <= 172.0):
            continue
        seg = LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
        if seg.distance(Point(cx, cy)) > max(short_d * 0.35, 350.0):
            continue
        if padded.contains(seg):
            if ang < 90.0:
                pos_diags.append(seg)
            else:
                neg_diags.append(seg)
    return bool(pos_diags and neg_diags)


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

    hulls: list[Polygon] = [Polygon(p.exterior) for p in polys]
    rep_pts: list[Point] = [p.representative_point() for p in polys]
    bounds_list: list[tuple[float, float, float, float]] = [p.bounds for p in polys]
    g_minx = min(b[0] for b in bounds_list)
    g_miny = min(b[1] for b in bounds_list)
    g_maxx = max(b[2] for b in bounds_list)
    g_maxy = max(b[3] for b in bounds_list)
    g_span_x = max(g_maxx - g_minx, 1.0)
    g_span_y = max(g_maxy - g_miny, 1.0)

    keep_mask = [True] * len(polys)

    # Pass 1: Reject wrapper / frame / wall-skin / plot-yard polygons
    for i, poly in enumerate(polys):
        solid_i = hulls[i]
        solid_area = max(solid_i.area, 1.0)
        ch_area = max(poly.convex_hull.area, 1.0)
        solidity = poly.area / ch_area

        enclosed_count = 0
        enclosed_area = 0.0
        for j, rpt in enumerate(rep_pts):
            if i == j or polys[j].area >= solid_area * 0.72:
                continue
            if solid_i.contains(rpt):
                enclosed_count += 1
                enclosed_area += polys[j].area

        directly_contained = sum(
            1
            for j, rpt in enumerate(rep_pts)
            if i != j and poly.area > polys[j].area * 1.15 and poly.contains(rpt)
        )
        if directly_contained >= 2:
            keep_mask[i] = False
            continue

        if len(poly.interiors) > 0 and enclosed_count >= 1:
            keep_mask[i] = False
            continue

        if enclosed_count >= 2 and solidity < 0.68:
            bx0, by0, bx1, by1 = bounds_list[i]
            touches_outer_edges = sum(
                [
                    bx0 <= g_minx + g_span_x * 0.04,
                    bx1 >= g_maxx - g_span_x * 0.04,
                    by0 <= g_miny + g_span_y * 0.04,
                    by1 >= g_maxy - g_span_y * 0.04,
                ]
            )
            try:
                wide_core = poly.buffer(-1350.0, quad_segs=1, join_style="mitre")
            except GEOSException:
                wide_core = make_valid(set_precision(poly, 10.0)).buffer(-1350.0, quad_segs=1)
            is_wide_yard = (not wide_core.is_empty) and (wide_core.area > 1_500_000.0)
            if (
                touches_outer_edges >= 3
                or enclosed_count >= 3
                or (is_wide_yard and enclosed_area >= poly.area * 0.45)
            ):
                keep_mask[i] = False
                continue

        # Bounding-box wrapper check: catches split yard halves (dwg_abhishekh) AND thin
        # C-shaped exterior wall-cavity skins wrapping around an entire floor (dwg_codealpha)!
        bx_poly = shapely_box(*bounds_list[i])
        bx_enclosed = sum(
            1
            for j, rpt in enumerate(rep_pts)
            if i != j and polys[j].area < bx_poly.area * 0.55 and bx_poly.contains(rpt)
        )
        if (bx_enclosed >= 2 and solidity < 0.35 and poly.area >= 6_000_000.0) or (
            bx_enclosed >= 3 and solidity < 0.58 and poly.area >= 12_000_000.0
        ):
            keep_mask[i] = False
            continue

    # Pass 2: Reject bottom/right aligned title-block table cells along the extreme drawing edge
    if sum(keep_mask) >= 3:
        for i, poly in enumerate(polys):
            if not keep_mask[i]:
                continue
            bx0, by0, bx1, by1 = bounds_list[i]
            bw, bh = (bx1 - bx0) / 1000.0, (by1 - by0) / 1000.0
            min_d, max_d = min(bw, bh), max(bw, bh)
            area_m2 = poly.area / 1_000_000.0
            if area_m2 <= 6.5 and min_d <= 1.05 and max_d >= 2.2 * min_d:
                near_bot = by0 <= g_miny + g_span_y * 0.10
                near_right = bx1 >= g_maxx - g_span_x * 0.12
                if near_bot or near_right:
                    has_tb_text = False
                    if text_labels:
                        for raw_t, pt, _ in text_labels:
                            if poly.contains(pt) and any(
                                tok in normalize_label(raw_t) for tok in _TITLEBLOCK_HEADER_TOKENS
                            ):
                                has_tb_text = True
                                break
                    peer_strips = sum(
                        1
                        for j, p2 in enumerate(polys)
                        if i != j
                        and p2.area / 1e6 <= 6.5
                        and min(
                            bounds_list[j][2] - bounds_list[j][0],
                            bounds_list[j][3] - bounds_list[j][1],
                        )
                        <= 1150.0
                        and poly.distance(p2) <= 250.0
                    )
                    touches_interior_room = any(
                        keep_mask[j]
                        and i != j
                        and polys[j].area >= 6_000_000.0
                        and poly.distance(polys[j]) <= 350.0
                        for j in range(len(polys))
                    )
                    if has_tb_text or (peer_strips >= 1 and not touches_interior_room):
                        keep_mask[i] = False

    # Pass 3: Reject Open-To-Sky / Lightwell diagonal-X void boxes
    # Pre-filter to long diagonal segments (>= 1000 mm) ONCE so dense CAD files stay O(P * D)
    if all_lines and sum(keep_mask) >= 2:
        diag_lines: list[tuple[Point2D, Point2D]] = []
        for p0, p1 in all_lines:
            dx = p1.x_mm - p0.x_mm
            dy = p1.y_mm - p0.y_mm
            if abs(dx) < 120.0 or abs(dy) < 120.0:
                continue
            if dx * dx + dy * dy < 1_000_000.0:
                continue
            ang = math.degrees(math.atan2(dy, dx)) % 180.0
            if 8.0 <= ang <= 82.0 or 98.0 <= ang <= 172.0:
                diag_lines.append((p0, p1))
        if diag_lines:
            for i, poly in enumerate(polys):
                if not keep_mask[i]:
                    continue
                if _has_full_span_void_x(poly, diag_lines):
                    keep_mask[i] = False

    # Pass 4: Reject isolated circular callout / keynote / north-arrow bubbles
    if sum(keep_mask) >= 3:
        _filter_isolated_callout_bubbles(polys, keep_mask)

    kept = [p for p, ok in zip(polys, keep_mask, strict=True) if ok]
    return kept if kept else polys


def _filter_isolated_callout_bubbles(polys: list[Polygon], keep_mask: list[bool]) -> None:
    """Reject isolated circular callout / keynote / north-arrow bubbles (Pass 4)."""
    for i, poly in enumerate(polys):
        if not keep_mask[i]:
            continue
        area_m2 = poly.area / 1_000_000.0
        perim_m = max(poly.length / 1000.0, 0.1)
        circularity = (4.0 * math.pi * area_m2) / (perim_m * perim_m)
        n_verts = len(poly.exterior.coords) - 1
        if area_m2 <= 3.5 and circularity >= 0.85 and n_verts >= 8:
            touches_other = any(
                keep_mask[j] and i != j and poly.distance(polys[j]) <= 400.0
                for j in range(len(polys))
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

    flights: list[Polygon] = []
    min_treads = 4 if from_explicit_stair_layer else 5
    t_bin_size = 350.0

    for raw_items in by_bucket.values():
        if len(raw_items) < min_treads:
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
            if len(lane) < min_treads:
                continue
            lane.sort(key=lambda k: items[k][0])

            # Walk monotonic chains with uniform step pitch 150-380 mm
            chain: list[int] = [lane[0]]
            for k in lane[1:]:
                gap = items[k][0] - items[chain[-1]][0]
                if gap < 80.0:
                    continue
                if 150.0 <= gap <= 390.0:
                    chain.append(k)
                else:
                    if len(chain) >= min_treads:
                        _append_flight_if_valid(chain, items, flights, used)
                    chain = [k]
            if len(chain) >= min_treads:
                _append_flight_if_valid(chain, items, flights, used)

    if not flights:
        return []

    # Merge adjacent flights (e.g. U-turn / L-turn dog-leg stairs + landing within <= 1200 mm)
    # into clean stairwell core polygons
    if len(flights) > 120:
        flights.sort(key=lambda f: f.area, reverse=True)
        flights = flights[:120]
    n_f = len(flights)
    adj: dict[int, set[int]] = {i: set() for i in range(n_f)}
    for i in range(n_f):
        for j in range(i + 1, n_f):
            if flights[i].distance(flights[j]) <= 1350.0:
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
        comb = unary_union([flights[k] for k in comp])
        # Use tight oriented bounding rectangle (minimum_rotated_rectangle) so U-turn flights
        # include their central landing cleanly!
        env = comb.minimum_rotated_rectangle if len(comp) <= 4 else comb.envelope
        if isinstance(env, Polygon) and env.is_valid:
            area_m2 = env.area / 1_000_000.0
            if 2.2 <= area_m2 <= 30.0:
                merged_stairs.append(env)
    return merged_stairs


def _append_flight_if_valid(
    chain: list[int],
    items: list[tuple[float, float, float, float, float, float, float]],
    flights: list[Polygon],
    used: list[bool],
) -> None:
    """Validate uniform tread pitch and append oriented flight footprint polygon."""
    ns = [items[k][0] for k in chain]
    gaps = [ns[i + 1] - ns[i] for i in range(len(ns) - 1)]
    if not gaps:
        return
    med_gap = sorted(gaps)[len(gaps) // 2]
    if not (160.0 <= med_gap <= 370.0):
        return
    consistent = sum(1 for g in gaps if abs(g - med_gap) <= max(65.0, med_gap * 0.30))
    if consistent < max(3, int(len(gaps) * 0.72)):
        return
    run_len = ns[-1] - ns[0]
    if run_len < 850.0:
        return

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
    if poly.is_valid and 1.5e6 <= poly.area <= 22e6:
        flights.append(poly)
        for k in chain:
            used[k] = True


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
    new_stairs: list[Polygon] = []

    for sbox in stair_boxes:
        if not building_near.intersects(sbox):
            continue
        # Reject huge exterior stair aprons / elevation line arrays
        if sbox.area < 2_200_000.0 or sbox.area > 28_000_000.0:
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
        sbox_area_m2 = sbox.area / 1_000_000.0

        # Case 1: Stair already matches a dedicated compact room (<= 26 m² and stair covers >= 30%)
        if host_area_m2 <= 26.0 and best_inter >= host.area * 0.30:
            locked_stair_indices.add(best_idx)
            continue

        # Case 2: Stair sits inside a giant over-merged blob (> 26 m²): carve the stairwell cleanly!
        if (
            host_area_m2 > 26.0
            and best_inter >= sbox.area * 0.55
            and host_area_m2 - sbox_area_m2 >= 6.0
        ):
            try:
                carved = host.difference(sbox.buffer(20.0))
            except GEOSException:
                carved = make_valid(host).difference(make_valid(sbox))
            if isinstance(carved, MultiPolygon):
                parts = [
                    g for g in carved.geoms if isinstance(g, Polygon) and g.area >= 2_500_000.0
                ]
                if parts:
                    carved = max(parts, key=lambda g: g.area)
            if isinstance(carved, Polygon) and carved.is_valid and carved.area >= 4_000_000.0:
                # If carving left only a thin U/C-wrapper skin around the stair, replace host
                carved_sol = carved.area / max(carved.convex_hull.area, 1.0)
                if carved_sol < 0.42 and carved.convex_hull.contains(sbox.representative_point()):
                    updated[best_idx] = sbox
                    locked_stair_indices.add(best_idx)
                else:
                    updated[best_idx] = carved
                    new_stairs.append(sbox)

    return StairEnclosureResult(
        locked_room_indices=locked_stair_indices,
        new_stair_polys=new_stairs,
        updated_room_polys=updated,
    )
