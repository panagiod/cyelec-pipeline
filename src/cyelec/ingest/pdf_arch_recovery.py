"""Cyprus & European CAD vector PDF architectural recovery helpers.

Modular, deterministic geometric helpers invoked by `pdf_vector_ingest.py`:
1. ISO 128 / Cyprus CAD structural cut-wall pen-weight tier discovery.
2. Verified parallel glazing / sliding patio-door opening bridges anchored to structural jambs.
3. Exterior tiled veranda / porch outer-envelope recovery from crossing H x V floor-tile grids.
4. Oblique leader-line resolution for external Greek/English veranda labels.
5. Cyprus architectural appliance tag extraction (Ψ=fridge, Φ=oven/hob, ΠΛ/W.M./D.W.).
6. Developer brochure area-schedule table pruning & unscaled brochure scale calibration.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Literal

from shapely import GEOSException, make_valid
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep

from cyelec.ingest.room_classifier import classify_room_label
from cyelec.models.building import FurnitureItem, Point2D, Room, RoomType
from cyelec.standards_loader import StandardsBundle, normalize_label

_APPLIANCE_TAG_MAP: dict[str, Literal["fridge", "stove", "kitchen_counter"]] = {
    "ψ": "fridge",
    "ψυγ": "fridge",
    "ψυγειο": "fridge",
    "ref": "fridge",
    "fr": "fridge",
    "φ": "stove",
    "φουρνοσ": "stove",
    "πλ": "kitchen_counter",
    "πλυν": "kitchen_counter",
    "wm": "kitchen_counter",
    "w.m": "kitchen_counter",
    "w.m.": "kitchen_counter",
    "dw": "kitchen_counter",
    "d.w": "kitchen_counter",
    "d.w.": "kitchen_counter",
}

_SCHEDULE_TABLE_TOKENS: tuple[str, ...] = (
    "apartment number",
    "flat no",
    "unit no",
    "internal area",
    "covered area",
    "total area",
    "συνολικο εμβαδον",
    "εμβαδον διαμερισμ",
    "καλυμμενοι χωροι",
    "ακαλυπτοι χωροι",
    "common area",
    "plot area",
    "price",
)


def find_cut_wall_pen_tiers(
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
) -> list[float]:
    """Identify distinct structural cut-wall linewidth thresholds (in pt) for CAD-plotted PDFs.

    Cyprus AutoCAD / ArchiCAD / BS 7671 exports typically plot 25 cm cut exterior masonry walls at
    ~0.96-1.44 pt and 10 cm brick partitions at ~0.60-1.13 pt while floor tile grids, furniture,
    and dimension chains sit at 0.05-0.48 pt. Returns 0-2 descending thresholds (with -0.02 pt
    float tolerance) strictly above the thin-line noise floor.
    """
    pos_lws = [lw for _a, _b, lw in all_segs_mm if lw > 0.0]
    if len(pos_lws) < 40:
        return []

    bins = Counter(round(lw, 2) for lw in pos_lws if lw >= 0.45)
    if not bins:
        return []

    # Highest pen weight with a genuine structural population (>=18 strokes)
    significant = sorted((lw_b for lw_b, cnt in bins.items() if cnt >= 18), reverse=True)
    if not significant:
        return []
    top_lw = significant[0]
    if top_lw < 0.62:
        return []

    # Only use cut-wall tiering when thinner non-wall drafting lines also exist on the sheet
    thin_cnt = sum(1 for lw in pos_lws if lw < max(0.50, top_lw * 0.50))
    if thin_cnt < 15:
        return []

    tiers: list[float] = []
    # Tier 1: Mid structural cut-wall floor (catches both 25 cm exterior & 10 cm partition walls)
    mid_thresh = round(max(0.55, top_lw * 0.52) - 0.02, 3)
    mid_cnt = sum(1 for lw in pos_lws if lw >= mid_thresh)
    if 24 <= mid_cnt <= int(len(pos_lws) * 0.85):
        tiers.append(mid_thresh)

    # Tier 2: Pure heavy cut-wall floor (when top pen >= 0.90 pt separates walls from 0.48-0.60 pt
    # architectural annotations/glazing, as on MOEC 2022/2024/2026 & Bahrain T8!)
    if top_lw >= 0.90:
        high_thresh = round(top_lw - 0.02, 3)
        high_cnt = sum(1 for lw in pos_lws if lw >= high_thresh)
        if high_thresh > mid_thresh + 0.14 and 36 <= high_cnt <= int(len(pos_lws) * 0.72):
            tiers.insert(0, high_thresh)

    return tiers


def _merge_glazing_intervals(
    spans: list[tuple[float, float, float]],
) -> list[tuple[float, float, float]]:
    """Merge overlapping/adjacent colinear glazing twin intervals `(n_pos, t0, t1)`."""
    if not spans:
        return []
    spans.sort(key=lambda item: (round(item[0] / 120.0), item[1]))
    merged: list[tuple[float, float, float]] = []
    for n_pos, t0, t1 in spans:
        if merged and abs(n_pos - merged[-1][0]) <= 150.0 and t0 <= merged[-1][2] + 180.0:
            pn, pt0, pt1 = merged[-1]
            merged[-1] = ((pn + n_pos) * 0.5, min(pt0, t0), max(pt1, t1))
        else:
            merged.append((n_pos, t0, t1))
    return merged


def extract_glazing_opening_bridges(
    wall_union_prep: Any,
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    *,
    max_lw: float,
    max_bridges: int = 350,
) -> list[LineString]:
    """Recover verified window & sliding-patio-door glazing bridges anchored between cut walls.

    Matches parallel thin glazing twin lines (10-185 mm apart, >=450 mm long) and merges multi-leaf
    sliding doors up to 5.5 m wide, emitting a centerline bridge ONLY when BOTH outer ends anchor
    within `wall_union_prep` (never splitting open interiors along furniture or tile lines).
    """
    # Bucket thin segments by canonical 3-deg orientation basis (0° and 90° are exact: 90/3 = 30!)
    buckets: dict[int, list[tuple[float, float, float, float]]] = {}
    for p0, p1, lw in all_segs_mm[:14000]:
        if lw <= 0.0 or lw >= max_lw:
            continue
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if not (450.0 <= ln <= 5400.0):
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        b = round(ang / 3.0) % 60
        rad = math.radians(b * 3.0)
        ux_b, uy_b = math.cos(rad), math.sin(rad)
        nx_b, ny_b = -uy_b, ux_b
        t0 = p0.x_mm * ux_b + p0.y_mm * uy_b
        t1 = p1.x_mm * ux_b + p1.y_mm * uy_b
        if t1 < t0:
            t0, t1 = t1, t0
        n_pos = 0.5 * ((p0.x_mm + p1.x_mm) * nx_b + (p0.y_mm + p1.y_mm) * ny_b)
        buckets.setdefault(b, []).append((n_pos, t0, t1, ln))

    bridges: list[LineString] = []
    for b, raw_items in buckets.items():
        if len(raw_items) < 2:
            continue
        # Cap giant hatch buckets cleanly
        items = (
            sorted(raw_items, key=lambda it: it[3], reverse=True)[:1500]
            if len(raw_items) > 1500
            else list(raw_items)
        )
        items.sort(key=lambda it: it[0])

        twin_spans: list[tuple[float, float, float]] = []
        rad = math.radians(b * 3.0)
        ux_b, uy_b = math.cos(rad), math.sin(rad)
        nx_b, ny_b = -uy_b, ux_b
        n_items = len(items)
        for i in range(n_items):
            n1, a0, a1, la = items[i]
            for j in range(i + 1, n_items):
                n2, b0, b1, lb = items[j]
                sep = n2 - n1
                if sep > 185.0:
                    break
                if sep < 10.0:
                    continue
                ov = min(a1, b1) - max(a0, b0)
                if ov >= 0.45 * min(la, lb):
                    twin_spans.append(((n1 + n2) * 0.5, min(a0, b0), max(a1, b1)))
                    break

        for n_mid, t_lo, t_hi in _merge_glazing_intervals(twin_spans):
            span_len = t_hi - t_lo
            if not (480.0 <= span_len <= 5600.0):
                continue
            x0 = t_lo * ux_b + n_mid * nx_b
            y0 = t_lo * uy_b + n_mid * ny_b
            x1 = t_hi * ux_b + n_mid * nx_b
            y1 = t_hi * uy_b + n_mid * ny_b
            # Strict jamb-anchor guard: BOTH ends must terminate at cut structural walls
            if wall_union_prep.contains(Point(x0, y0)) and wall_union_prep.contains(Point(x1, y1)):
                bridges.append(LineString([(x0, y0), (x1, y1)]))
                if len(bridges) >= max_bridges:
                    return bridges
    return bridges


def recover_tiled_verandas(
    indoor_polys: list[Polygon],
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    *,
    max_lw: float,
) -> list[Polygon]:
    """Recover exterior tiled veranda / patio slab polygons outside enclosed indoor rooms.

    Detects crossing orthogonal H x V thin floor-tile grid segments (>=750 mm long so exterior
    dimension tick marks are strictly excluded) abutting the indoor building envelope, then
    reconstructs clean exterior veranda polygons (2.0-80.0 m²).
    """
    if not indoor_polys or not all_segs_mm:
        return []

    indoor_union = unary_union(indoor_polys)
    if indoor_union.is_empty:
        return []

    ix0, iy0, ix1, iy1 = indoor_union.bounds
    search_pad = 6800.0
    indoor_excl_prep = prep(indoor_union.buffer(40.0))

    h_segs: list[tuple[float, float, float]] = []  # (y, x0, x1)
    v_segs: list[tuple[float, float, float]] = []  # (x, y0, y1)
    for p0, p1, lw in all_segs_mm[:14000]:
        if lw <= 0.0 or lw >= max_lw:
            continue
        mx = 0.5 * (p0.x_mm + p1.x_mm)
        my = 0.5 * (p0.y_mm + p1.y_mm)
        if not (
            ix0 - search_pad <= mx <= ix1 + search_pad
            and iy0 - search_pad <= my <= iy1 + search_pad
        ):
            continue
        dx = abs(p1.x_mm - p0.x_mm)
        dy = abs(p1.y_mm - p0.y_mm)
        if dx >= 750.0 and dy <= 25.0 and not indoor_excl_prep.contains(Point(mx, my)):
            h_segs.append((my, min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)))
        elif dy >= 750.0 and dx <= 25.0 and not indoor_excl_prep.contains(Point(mx, my)):
            v_segs.append((mx, min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)))

    if len(h_segs) < 2 or len(v_segs) < 2:
        return []
    if len(h_segs) > 900:
        h_segs = h_segs[:900]
    if len(v_segs) > 900:
        v_segs = v_segs[:900]

    # Retain only segments belonging to genuine crossing H x V tile grids (>=2 crossings)
    # Sort V by x and H by y so each lookup only scans the overlapping coordinate band via bisect
    import bisect

    v_sorted = sorted(v_segs, key=lambda s: s[0])
    v_xs = [s[0] for s in v_sorted]
    h_sorted = sorted(h_segs, key=lambda s: s[0])
    h_ys = [s[0] for s in h_sorted]

    cross_lines: list[LineString] = []
    for hy, hx0, hx1 in h_segs:
        lo = bisect.bisect_left(v_xs, hx0 - 40.0)
        hi = bisect.bisect_right(v_xs, hx1 + 40.0)
        hits = 0
        for idx in range(lo, hi):
            _vx, vy0, vy1 = v_sorted[idx]
            if (vy0 - 40.0) <= hy <= (vy1 + 40.0):
                hits += 1
                if hits >= 2:
                    cross_lines.append(LineString([(hx0, hy), (hx1, hy)]))
                    break
    for vx, vy0, vy1 in v_segs:
        lo = bisect.bisect_left(h_ys, vy0 - 40.0)
        hi = bisect.bisect_right(h_ys, vy1 + 40.0)
        hits = 0
        for idx in range(lo, hi):
            _hy, hx0, hx1 = h_sorted[idx]
            if (hx0 - 40.0) <= vx <= (hx1 + 40.0):
                hits += 1
                if hits >= 2:
                    cross_lines.append(LineString([(vx, vy0), (vx, vy1)]))
                    break

    if len(cross_lines) < 4:
        return []

    try:
        # Close 250-650 mm tile gaps into solid slab in one C++ GEOS MultiLineString call
        from shapely.geometry import MultiLineString

        slab = MultiLineString(cross_lines).buffer(360.0, quad_segs=1, cap_style=2, join_style=2)
        slab = slab.buffer(-320.0, quad_segs=1, join_style=2)
        slab = slab.difference(indoor_union.buffer(35.0, quad_segs=1, join_style=2))
    except GEOSException:
        return []

    parts = (
        list(slab.geoms)
        if isinstance(slab, MultiPolygon)
        else ([slab] if isinstance(slab, Polygon) else [])
    )

    verandas: list[Polygon] = []
    for raw_part in parts:
        geom = make_valid(raw_part) if not raw_part.is_valid else raw_part
        if isinstance(geom, MultiPolygon):
            geom = max(geom.geoms, key=lambda g: g.area)
        if not isinstance(geom, Polygon) or geom.is_empty:
            continue
        # Fill any tiny interior column holes inside veranda tile slabs
        outer = Polygon(geom.exterior).simplify(35.0, preserve_topology=True)
        if not isinstance(outer, Polygon) or not outer.is_valid:
            continue
        area_m2 = outer.area / 1_000_000.0
        if not (2.0 <= area_m2 <= 80.0):
            continue
        if float(outer.distance(indoor_union)) > 480.0:
            continue
        bx0, by0, bx1, by1 = outer.bounds
        min_dim_m = min(bx1 - bx0, by1 - by0) / 1000.0
        if min_dim_m < 0.85:
            continue
        solidity = outer.area / max(outer.convex_hull.area, 1.0)
        if solidity < 0.55:
            continue
        if any(
            outer.intersects(ip) and outer.intersection(ip).area > outer.area * 0.25
            for ip in indoor_polys
        ):
            continue
        verandas.append(outer)
    return verandas


def resolve_veranda_leader_labels(
    shifted_polys: list[Polygon],
    veranda_indices: set[int],
    shifted_labels: list[tuple[str, Point2D, bool]],
    shifted_segs_lw: list[tuple[Point2D, Point2D, float]],
    poly_labels: dict[int, list[str]],
    std: StandardsBundle,
) -> None:
    """Follow oblique leader lines from external Greek/EN veranda labels into veranda polygons."""
    if not shifted_polys or not shifted_labels:
        return

    veranda_labels: list[tuple[str, Point2D]] = []
    for txt, pt, is_hint in shifted_labels:
        if not is_hint:
            continue
        cls = classify_room_label(txt, std.room_templates)
        if cls.normalized_type != RoomType.VERANDA or cls.confidence < 0.75:
            continue
        sp = Point(pt.x_mm, pt.y_mm)
        already_local = any(
            txt in poly_labels.get(i, ()) and float(shifted_polys[i].distance(sp)) <= 850.0
            for i in range(len(shifted_polys))
        )
        if not already_local:
            veranda_labels.append((txt, pt))

    if not veranda_labels:
        return

    # Candidate target polygons: tiled veranda polygons first, else unlabelled outer polygons
    cand_indices = sorted(veranda_indices) or [
        i for i, p in enumerate(shifted_polys) if not poly_labels.get(i)
    ]
    if not cand_indices:
        return

    for txt, pt in veranda_labels:
        sp = Point(pt.x_mm, pt.y_mm)
        # 1. Follow thin leader segment anchored within <= 700 mm of the veranda label text
        leader_target: int | None = None
        best_leader_d = 450.0
        for p0, p1, lw in shifted_segs_lw[:10000]:
            if lw <= 0.0 or lw > 0.60:
                continue
            seg_l = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
            if not (350.0 <= seg_l <= 5200.0):
                continue
            d0 = math.hypot(p0.x_mm - pt.x_mm, p0.y_mm - pt.y_mm)
            d1 = math.hypot(p1.x_mm - pt.x_mm, p1.y_mm - pt.y_mm)
            if min(d0, d1) > 1250.0:
                continue
            tip = Point(p1.x_mm, p1.y_mm) if d0 <= d1 else Point(p0.x_mm, p0.y_mm)
            for idx in cand_indices:
                td = float(shifted_polys[idx].distance(tip))
                if td < best_leader_d:
                    best_leader_d = td
                    leader_target = idx
        if leader_target is not None:
            if txt not in poly_labels[leader_target]:
                poly_labels[leader_target].append(txt)
            continue

        # 2. Proximity fallback to nearest unlabelled tiled veranda within <= 4.5 m
        unlabeled_verandas = [i for i in sorted(veranda_indices) if not poly_labels.get(i)]
        if unlabeled_verandas:
            min_d, idx_near = min(
                (float(shifted_polys[i].distance(sp)), i) for i in unlabeled_verandas
            )
            if min_d <= 4500.0 and txt not in poly_labels[idx_near]:
                poly_labels[idx_near].append(txt)


def extract_cyprus_appliance_markers(
    words: list[dict[str, Any]],
    page_h_pt: float,
    mm_per_pt: float,
) -> list[tuple[Literal["fridge", "stove", "kitchen_counter"], Point2D]]:
    """Extract Cyprus architectural kitchen/utility appliance letters (Ψ, Φ, ΠΛ, W.M., D.W.)."""
    markers: list[tuple[Literal["fridge", "stove", "kitchen_counter"], Point2D]] = []
    for w in words:
        raw = str(w.get("text", "")).strip(" ,;:()[]")
        if not raw or len(raw) > 8:
            continue
        norm = normalize_label(raw)
        ftype = _APPLIANCE_TAG_MAP.get(norm)
        if ftype is None:
            continue
        cx = (float(w["x0"]) + float(w["x1"])) * 0.5
        cy = (float(w["top"]) + float(w["bottom"])) * 0.5
        markers.append(
            (
                ftype,
                Point2D(
                    x_mm=round(cx * mm_per_pt, 1),
                    y_mm=round((page_h_pt - cy) * mm_per_pt, 1),
                ),
            )
        )
    return markers


def attach_appliance_markers_to_rooms(
    rooms: list[Room],
    room_polys_map: dict[str, Polygon],
    markers: list[tuple[Literal["fridge", "stove", "kitchen_counter"], Point2D]],
    ox: float,
    oy: float,
) -> None:
    """Attach extracted Cyprus appliance markers into containing kitchen/utility Room.furniture."""
    if not markers or not rooms:
        return
    eligible_types = {RoomType.KITCHEN, RoomType.KITCHEN_LIVING, RoomType.UTILITY}
    eligible_rooms = [r for r in rooms if r.normalized_type in eligible_types]
    if not eligible_rooms:
        return

    for ftype, pt in markers:
        sx = round(pt.x_mm - ox, 1)
        sy = round(pt.y_mm - oy, 1)
        sp = Point(sx, sy)
        target_room: Room | None = None
        for r in eligible_rooms:
            rp = room_polys_map.get(r.id)
            if rp is not None and rp.buffer(220.0).contains(sp):
                target_room = r
                break
        if target_room is None:
            continue
        # Deduplicate near-identical markers of same type inside one room
        if any(
            f.furniture_type == ftype
            and math.hypot(f.centroid_mm.x_mm - sx, f.centroid_mm.y_mm - sy) <= 500.0
            for f in target_room.furniture
        ):
            continue
        half = 300.0
        target_room.furniture.append(
            FurnitureItem(
                id=f"PDF-F{len(target_room.furniture) + 1}-{target_room.id}",
                room_id=target_room.id,
                furniture_type=ftype,
                polygon_mm=[
                    Point2D(x_mm=sx - half, y_mm=sy - half),
                    Point2D(x_mm=sx + half, y_mm=sy - half),
                    Point2D(x_mm=sx + half, y_mm=sy + half),
                    Point2D(x_mm=sx - half, y_mm=sy + half),
                ],
                centroid_mm=Point2D(x_mm=sx, y_mm=sy),
            )
        )


def filter_brochure_schedule_tables(
    polys: list[Polygon],
    labels: list[tuple[str, Point2D, bool]],
    std: StandardsBundle,
) -> list[Polygon]:
    """Reject developer-brochure area-schedule boxes that mistakenly polygonized as fake rooms."""
    if len(polys) <= 1 or not labels:
        return polys

    kept: list[Polygon] = []
    for p in polys:
        pp = prep(p.buffer(120.0))
        inside_texts = [txt for txt, pt, _ in labels if pp.contains(Point(pt.x_mm, pt.y_mm))]
        if not inside_texts:
            kept.append(p)
            continue
        joined_norm = normalize_label(" ".join(inside_texts))
        # Reject explicit developer brochure area summary tables
        if any(tok in joined_norm for tok in _SCHEDULE_TABLE_TOKENS):
            continue
        # Reject single box packing >=4 unrelated room types (e.g. legend / apartment table)
        non_ldk_types: set[RoomType] = set()
        for txt in inside_texts:
            cls = classify_room_label(txt, std.room_templates)
            if cls.confidence >= 0.75:
                non_ldk_types.add(cls.normalized_type)
        # Open-plan LDK is <=2 types; >=4 distinct types in one box indicates a table/legend
        if len(non_ldk_types) >= 4:
            continue
        kept.append(p)
    return kept or polys


_METRIC_DIM_RE = re.compile(r"^(\d{1,2})[,.](\d{2})\s*m?$", re.IGNORECASE)
_MM_DIM_RE = re.compile(r"^(\d{4,5})\s*mm$", re.IGNORECASE)
_CM_DIM_RE = re.compile(r"^(\d{3,4})\s*cm$", re.IGNORECASE)
_STD_ARCH_SCALES = (25, 50, 75, 100, 125, 150, 200, 250)


def _parse_printed_dim_mm(text: str) -> float | None:
    """Parse a printed metric dimension label (m, cm, or mm) into millimetres."""
    cleaned = text.strip()
    m = _METRIC_DIM_RE.match(cleaned)
    if m:
        val_m = float(f"{m.group(1)}.{m.group(2)}")
        if 1.2 <= val_m <= 30.0:
            return val_m * 1000.0
        return None
    m_mm = _MM_DIM_RE.match(cleaned)
    if m_mm:
        val_mm = float(m_mm.group(1))
        if 1200.0 <= val_mm <= 30000.0:
            return val_mm
        return None
    m_cm = _CM_DIM_RE.match(cleaned)
    if m_cm:
        val_cm = float(m_cm.group(1))
        if 120.0 <= val_cm <= 3000.0:
            return val_cm * 10.0
    return None


def calibrate_brochure_scale_from_dims(
    words: list[dict[str, Any]],
    raw_segs_pt: list[tuple[tuple[float, float], tuple[float, float], float]],
    page_h_pt: float,
) -> int | None:
    """Estimate scale denominator 1:N by matching printed dims to nearby line spans."""
    if not words or not raw_segs_pt or page_h_pt <= 0.0:
        return None

    # Pre-filter axis-aligned dimension/wall segments in PDF points (15..650 pt)
    h_segs: list[tuple[float, float, float, float]] = []  # (min_x, max_x, y, length)
    v_segs: list[tuple[float, float, float, float]] = []  # (min_y, max_y, x, length)
    for (x0, y0), (x1, y1), _lw in raw_segs_pt[:12000]:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        if dx >= 15.0 and dx <= 650.0 and dy <= 2.5:
            h_segs.append((min(x0, x1), max(x0, x1), (y0 + y1) * 0.5, dx))
        elif dy >= 15.0 and dy <= 650.0 and dx <= 2.5:
            v_segs.append((min(y0, y1), max(y0, y1), (x0 + x1) * 0.5, dy))

    if not h_segs and not v_segs:
        return None

    pt_to_mm = 25.4 / 72.0
    estimates: list[float] = []
    for w in words:
        dim_mm = _parse_printed_dim_mm(str(w.get("text", "")))
        if dim_mm is None:
            continue
        x0, x1 = float(w.get("x0", 0.0)), float(w.get("x1", 0.0))
        top, bot = float(w.get("top", 0.0)), float(w.get("bottom", 0.0))
        cx, cy = (x0 + x1) * 0.5, (top + bot) * 0.5

        best_len: float | None = None
        best_dist = 24.0
        for sx0, sx1, sy, slen in h_segs:
            if sx0 - 6.0 <= cx <= sx1 + 6.0:
                d = abs(cy - sy)
                # Prefer segments roughly centered on the dimension text
                center_err = abs(cx - (sx0 + sx1) * 0.5) / max(slen, 1.0)
                if d < best_dist and center_err <= 0.35:
                    best_dist = d
                    best_len = slen
        for sy0, sy1, sx, slen in v_segs:
            if sy0 - 6.0 <= cy <= sy1 + 6.0:
                d = abs(cx - sx)
                center_err = abs(cy - (sy0 + sy1) * 0.5) / max(slen, 1.0)
                if d < best_dist and center_err <= 0.35:
                    best_dist = d
                    best_len = slen

        if best_len is not None and best_len > 0.0:
            est_n = dim_mm / (best_len * pt_to_mm)
            if 20.0 <= est_n <= 400.0:
                estimates.append(est_n)

    if len(estimates) < 2:
        return None

    estimates.sort()
    mid = estimates[len(estimates) // 2]
    inliers = [e for e in estimates if abs(e - mid) / max(mid, 1.0) <= 0.15]
    if len(inliers) < 2:
        return None

    inliers.sort()
    median_n = inliers[len(inliers) // 2]
    for std_n in _STD_ARCH_SCALES:
        if abs(median_n - std_n) / float(std_n) <= 0.04:
            return std_n
    return max(20, min(400, round(median_n)))


def score_unscaled_brochure_candidate(
    polys: list[Polygon],
    labels: list[tuple[str, Point2D, bool]],
    std: StandardsBundle,
) -> float:
    """Score an unscaled vector PDF extraction by architectural room-area realism."""
    if not polys:
        return -1e9
    areas = [float(p.area) / 1_000_000.0 for p in polys]
    tot_m2 = sum(areas)
    max_m2 = max(areas)
    if tot_m2 < 12.0 or (len(polys) >= 4 and max_m2 < 7.0):
        return -1e6 + tot_m2

    # Evaluate labeled bedrooms, bathrooms, and kitchens against real Cyprus architectural ranges
    realism_bonus = 0.0
    oversize_penalty = 0.0
    bed_areas: list[float] = []
    bath_areas: list[float] = []
    for p in polys:
        pp = prep(p.buffer(150.0))
        a = float(p.area) / 1_000_000.0
        for txt, pt, is_hint in labels:
            if not is_hint or not pp.contains(Point(pt.x_mm, pt.y_mm)):
                continue
            cls = classify_room_label(txt, std.room_templates)
            if cls.normalized_type in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM):
                bed_areas.append(a)
                if 8.5 <= a <= 26.0:
                    realism_bonus += 120.0
                elif a > 34.0:
                    oversize_penalty += (a - 34.0) * 12.0
                elif a < 6.0:
                    oversize_penalty += 80.0
            elif cls.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE, RoomType.WC):
                bath_areas.append(a)
                if 2.0 <= a <= 10.5:
                    realism_bonus += 80.0
                elif a > 16.0:
                    oversize_penalty += (a - 16.0) * 15.0

    # Penalize unrealistically huge unscaled brochure totals (>480 m² with <=30 rooms)
    if tot_m2 > 480.0 and len(polys) <= 35:
        oversize_penalty += (tot_m2 - 480.0) * 1.5
    if max_m2 > 140.0 and bed_areas:
        oversize_penalty += (max_m2 - 140.0) * 4.0

    return 1000.0 + len(polys) * 10.0 + realism_bonus - oversize_penalty + min(tot_m2, 300.0) * 0.1
