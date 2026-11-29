"""Direct CAD-exported vector architectural PDF ingestion (C++ PDFium via pypdfium2).

Extracts real floor-plan wall geometry, door/window openings, architectural scale (1:50 /
1:100 / 1:200), and multilingual room text coordinates directly from vector PDF plans
exported from AutoCAD/Revit/ArchiCAD — with ZERO manual redrawing and strict fail-fast
rejection (`ValueError`) on scanned bitmap/raster PDFs.
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any, Literal

import pypdfium2 as pdfium
from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep

from cyelec.ingest.arch_room_geometry import (
    bridge_architectural_openings,
    detect_pdf_titleblock_clip_box,
    filter_non_room_polygons,
    integrate_detected_stairwells,
)
from cyelec.ingest.arch_symbols import ArchitecturalSign, detect_room_vector_signs
from cyelec.ingest.arch_understanding import enhance_rooms_with_arch_understanding
from cyelec.ingest.dxf.geometry import _infer_building_type
from cyelec.ingest.messy_cad_recovery import (
    bridge_nearby_wall_endpoints,
    extract_parallel_double_wall_lines,
    score_room_detection_confidence,
    strip_mtext_formatting,
)
from cyelec.ingest.pdf_pdfium_extract import (
    extract_pdfium_page_segments_and_images,
    extract_pdfium_words,
    inspect_pdfium_page,
)
from cyelec.ingest.room_classifier import (
    classify_room_label,
    clean_room_label,
    is_architectural_note_or_titleblock,
    is_non_habitable_void_label,
    repair_split_kerning,
)
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
    WallSegment,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, load_standards, normalize_label

_SCALE_RE = re.compile(r"\b1\s*:\s*(20|25|50|75|100|125|150|200|250|500)\b")
_CID_RE = re.compile(r"\(cid:\d+\)")
_NUMERIC_OR_ELEV_RE = re.compile(r"^[±+\-.,0-9/\s%()°m²]+$", re.IGNORECASE)

_PLAN_TITLE_TOKENS = (
    "κατοψη",
    "κάτοψη",
    "floor plan",
    "ground floor",
    "first floor",
    "second floor",
    "basement",
    "layout",
    "erdgeschoss",
    "obergeschoss",
    "etage",
)
_ELEV_NOISE_TOKENS = (
    "προσοψη",
    "πρόσοψη",
    "οψη",
    "όψη",
    "τομη",
    "τομή",
    "κλιμακα",
    "κλίμακα",
    "scale",
    "παραρτημα",
    "παράρτημα",
    "κατοψη",
    "κάτοψη",
    "ασκηση",
    "άσκηση",
    "σχημα",
    "σχήμα",
    "φυλλο",
    "φύλλο",
    "εξετασεις",
    "εξετάσεις",
    "μοναδες",
    "μονάδες",
    "αρχιτεκτονικο",
    "αρχιτεκτονικό",
    "σχεδιο",
    "σχέδιο",
    "σημειωσεις",
    "σημειώσεις",
)
_ROOM_HINT_STEMS = (
    "κουζιν",
    "υπνοδωμ",
    "καθιστ",
    "τραπεζ",
    "μπανι",
    "λουτρ",
    "βεραντ",
    "διαδρομ",
    "αποθηκ",
    "πλυστ",
    "χωλ",
    "εισοδ",
    "σαλον",
    "γραφε",
    "wc",
    "bedroom",
    "kitchen",
    "living",
    "lounge",
    "dining",
    "bath",
    "corridor",
    "hall",
    "foyer",
    "lobby",
    "veranda",
    "balcony",
    "terrace",
    "office",
    "meeting",
    "conference",
    "reception",
    "waiting",
    "exam",
    "treatment",
    "surgery",
    "pharmacy",
    "laboratory",
    "retail",
    "shop",
    "cafe",
    "restaurant",
    "warehouse",
    "workshop",
    "plant",
    "boiler",
    "server",
    "stair",
    "lift",
    "elevator",
    "garage",
    "utility",
    "laundry",
    "storage",
    "store",
    "pantry",
    "closet",
    "toilet",
    "ensuite",
    "study",
    "tco",
    "ldu",
    "cbct",
    "breakout",
    "phone room",
    "grab room",
    "meeting pod",
    "open plan desk",
    "multi-working",
    "kuche",
    "kueche",
    "flur",
    "buro",
    "buero",
    "wohnen",
    "schlaf",
    "zimmer",
    "technik",
    "keller",
    "cuisine",
    "chambre",
    "sejour",
    "bureau",
)


def _clean_pdf_word(raw: str) -> str:
    no_cid = _CID_RE.sub("", raw)
    return repair_split_kerning(strip_mtext_formatting(no_cid)).strip(" ,;:")


def _is_room_hint_word(word: str) -> bool:
    if is_architectural_note_or_titleblock(word) or is_non_habitable_void_label(word):
        return False
    norm = normalize_label(repair_split_kerning(word))
    if len(norm) < 2 or len(norm.split()) > 6:
        return False
    if "consultant" in norm or "workshop drawing" in norm:
        return False
    return any(stem in norm for stem in _ROOM_HINT_STEMS)


def _is_noise_word(word: str) -> bool:
    if not word or len(word) < 2:
        return True
    if _NUMERIC_OR_ELEV_RE.match(word):
        return True
    norm = normalize_label(word)
    if not norm or len(norm) < 2:
        return True
    return any(tok in norm for tok in _ELEV_NOISE_TOKENS)


def _extract_page_segments_pt(
    page: pdfium.PdfPage,
    *,
    max_total_segs: int = 25_000,
    max_objects: int = 80_000,
) -> list[tuple[tuple[float, float], tuple[float, float], float]]:
    """Extract vector segments ((x0, y0), (x1, y1), linewidth_pt) from a PDFium page."""
    segs, _img_cnt, _max_cov = extract_pdfium_page_segments_and_images(
        page,
        max_total_segs=max_total_segs,
        max_objects=max_objects,
    )
    return segs


def _select_best_floorplan_page(
    doc: pdfium.PdfDocument,
) -> tuple[int, list[dict[str, Any]], int]:
    """Score PDF pages via C++ PDFium and pick the primary architectural floor-plan sheet."""
    best_idx = -1
    best_score = -(10**9)
    best_words: list[dict[str, Any]] = []
    max_vec_segs = 0

    limit = min(len(doc), 25)
    for idx in range(limit):
        pg = doc[idx]
        try:
            stats = inspect_pdfium_page(pg)
        finally:
            pg.close()

        # Treat raster-dominant pages wrapped in a thin vector border as scanned raster
        if stats.max_image_coverage >= 0.40 and stats.segment_count < 250:
            continue
        n_vecs = stats.segment_count
        max_vec_segs = max(max_vec_segs, n_vecs)
        if n_vecs < 25:
            continue

        words = stats.text_words
        cleaned = [_clean_pdf_word(str(w.get("text", ""))) for w in words]
        norm_all = " ".join(normalize_label(t) for t in cleaned if t)

        room_hits = sum(1 for t in cleaned if _is_room_hint_word(t))
        uniq_room_stems = len(
            {stem for t in cleaned for stem in _ROOM_HINT_STEMS if stem in normalize_label(t)}
        )
        has_plan_title = any(tok in norm_all for tok in _PLAN_TITLE_TOKENS)
        thick_cnt = stats.thick_segment_count

        score = (
            uniq_room_stems * 35
            + room_hits * 12
            + (25 if has_plan_title else 0)
            + (20 if thick_cnt >= 40 else 0)
            + min(30, n_vecs // 20)
        )
        if len(words) > 150 and uniq_room_stems < 3:
            score -= 60
        if score > best_score:
            best_score = score
            best_idx = idx
            best_words = words

    if best_idx < 0 or max_vec_segs < 25:
        raise ValueError(
            "Uploaded PDF appears to be a scanned raster image or contains insufficient "
            "CAD vector linework (<25 vector segments). Export a vector PDF directly from "
            "AutoCAD/Revit/ArchiCAD or upload a .dxf / .dwg file."
        )
    return best_idx, best_words, max_vec_segs


def _detect_pdf_scale(
    words: list[dict[str, Any]],
) -> tuple[int, bool]:
    """Extract architectural drawing scale `1:N` (prioritizing scale nearest ΚΑΤΟΨΗ/PLAN)."""
    # Find floor-plan anchor word positions if present
    plan_pts: list[tuple[float, float]] = []
    scale_cands: list[tuple[int, float, float]] = []

    for w in words:
        txt = _clean_pdf_word(str(w.get("text", "")))
        cx = (float(w["x0"]) + float(w["x1"])) * 0.5
        cy = (float(w["top"]) + float(w["bottom"])) * 0.5
        norm = normalize_label(txt)
        if any(tok in norm for tok in ("κατοψη", "floor", "plan", "κλιμακα", "scale")):
            plan_pts.append((cx, cy))
        m = _SCALE_RE.search(txt)
        if m:
            scale_cands.append((int(m.group(1)), cx, cy))

    if not scale_cands:
        # Also search joined line text in case "1:" and "100" split across words
        joined = " ".join(_clean_pdf_word(str(w.get("text", ""))) for w in words)
        m2 = _SCALE_RE.search(joined)
        if m2:
            return int(m2.group(1)), True
        return 100, False

    if plan_pts:
        # Prefer scale ratio closest to ΚΑΤΟΨΗ / κλίμακα / SCALE text
        best_n = min(
            scale_cands,
            key=lambda sc: min(math.hypot(sc[1] - px, sc[2] - py) for px, py in plan_pts),
        )[0]
        return best_n, True

    # Prefer standard floorplan scales 1:100 or 1:50 over 1:20 detail scales
    for pref in (100, 50, 75, 200):
        if any(sc[0] == pref for sc in scale_cands):
            return pref, True
    return scale_cands[0][0], True


def _merge_room_words(
    words: list[dict[str, Any]],
    page_h_pt: float,
    mm_per_pt: float,
) -> list[tuple[str, Point2D, bool]]:
    """Merge multi-word horizontal & vertically stacked architectural room labels."""
    items: list[dict[str, Any]] = []
    for w in words:
        txt = _clean_pdf_word(str(w.get("text", "")))
        if _is_noise_word(txt):
            continue
        x0, x1 = float(w["x0"]), float(w["x1"])
        top, bot = float(w["top"]), float(w["bottom"])
        items.append(
            {
                "text": txt,
                "x0": x0,
                "x1": x1,
                "top": top,
                "bot": bot,
                "cx": (x0 + x1) * 0.5,
                "cy": (top + bot) * 0.5,
            }
        )

    # Sort top-to-bottom, left-to-right and merge same-line adjacent words first
    items.sort(key=lambda d: (round(d["cy"] / 4.0), d["x0"]))
    merged_h: list[dict[str, Any]] = []
    for it in items:
        if merged_h:
            prev = merged_h[-1]
            same_line = abs(it["cy"] - prev["cy"]) <= 6.5
            close_x = -2.0 <= (it["x0"] - prev["x1"]) <= 18.0
            if same_line and close_x:
                prev["text"] = f"{prev['text']} {it['text']}"
                prev["x1"] = max(prev["x1"], it["x1"])
                prev["cx"] = (prev["x0"] + prev["x1"]) * 0.5
                prev["bot"] = max(prev["bot"], it["bot"])
                continue
        merged_h.append(dict(it))
    for entry in merged_h:
        entry["text"] = repair_split_kerning(str(entry["text"]))

    # Merge vertically stacked 2-line modifier + noun pairs (e.g. 'καλυμμένη' over 'βεράντα')
    used = [False] * len(merged_h)
    final_labels: list[tuple[str, Point2D, bool]] = []
    for i, a in enumerate(merged_h):
        if used[i]:
            continue
        used[i] = True
        txt = a["text"]
        cx_pt, cy_pt = a["cx"], a["cy"]
        for j in range(i + 1, len(merged_h)):
            if used[j]:
                continue
            b = merged_h[j]
            dy = b["top"] - a["bot"]
            x_overlap = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            close_cx = abs(a["cx"] - b["cx"]) <= 28.0
            if (
                0.0 <= dy <= 14.0
                and (x_overlap > 0.0 or close_cx)
                and _is_room_hint_word(b["text"])
                and not _is_room_hint_word(a["text"])
            ):
                txt = repair_split_kerning(f"{a['text']} {b['text']}")
                cx_pt = (a["cx"] + b["cx"]) * 0.5
                cy_pt = (a["cy"] + b["cy"]) * 0.5
                used[j] = True
                break

        pt_mm = Point2D(
            x_mm=round(cx_pt * mm_per_pt, 1),
            y_mm=round((page_h_pt - cy_pt) * mm_per_pt, 1),
        )
        final_labels.append((txt, pt_mm, _is_room_hint_word(txt)))

    return final_labels


def _safe_lines_buffer(lines: list[LineString], buffer_mm: float) -> Any:
    """Buffer a line collection in one C++ GEOS MultiLineString call with precision fallback."""
    multi = MultiLineString(lines)
    try:
        return multi.buffer(buffer_mm, quad_segs=1, cap_style=2, join_style=2)
    except GEOSException:
        cleaned = set_precision(multi, 10.0)
        return make_valid(cleaned.buffer(buffer_mm, quad_segs=1, cap_style=2, join_style=2))


def _dedup_and_cap_wall_segs(
    segs: list[tuple[Point2D, Point2D]],
    *,
    grid_mm: float = 25.0,
    min_len_mm: float = 60.0,
    max_segs: int = 2200,
) -> list[tuple[Point2D, Point2D]]:
    """Deduplicate overlapping/multi-pass PDF CAD strokes on a 25 mm grid and keep longest walls."""
    seen: set[tuple[int, int, int, int]] = set()
    kept: list[tuple[float, tuple[Point2D, Point2D]]] = []
    for p0, p1 in segs:
        seg_len = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
        if seg_len < min_len_mm:
            continue
        q0 = (round(p0.x_mm / grid_mm), round(p0.y_mm / grid_mm))
        q1 = (round(p1.x_mm / grid_mm), round(p1.y_mm / grid_mm))
        if q0 == q1:
            continue
        key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        if key in seen:
            continue
        seen.add(key)
        kept.append((seg_len, (p0, p1)))
    if len(kept) > max_segs:
        kept.sort(key=lambda item: item[0], reverse=True)
        kept = kept[:max_segs]
    return [seg for _ln, seg in kept]


def _isolate_floorplan_island_fast(
    struct_segs: list[tuple[Point2D, Point2D]],
    labels: list[tuple[str, Point2D, bool]],
    room_hint_pts: list[Point],
    *,
    cell_mm: float = 650.0,
) -> tuple[list[tuple[Point2D, Point2D]], list[tuple[str, Point2D, bool]]]:
    """Isolate main floorplan island: exact GEOS <=1000 segs (<0.25s), O(N) grid UF >1000 segs."""
    n = len(struct_segs)
    if n <= 1:
        return struct_segs, labels

    if n <= 1000:
        struct_lines = [
            LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]) for p0, p1 in struct_segs
        ]
        island_union = _safe_lines_buffer(struct_lines, 750.0)
        islands = (
            list(island_union.geoms)
            if isinstance(island_union, MultiPolygon)
            else ([island_union] if isinstance(island_union, Polygon) else [])
        )
        if len(islands) <= 1:
            return struct_segs, labels

        def _island_score(isl: Polygon) -> float:
            isl_prep = prep(isl.buffer(400.0))
            hits = sum(1 for pt in room_hint_pts if isl_prep.contains(pt))
            return float(hits * 1000.0 + (float(isl.area) / 1_000_000.0))

        plan_island = max(islands, key=_island_score)
        keep_prep = prep(Polygon(plan_island.exterior).buffer(650.0))
        kept_segs = [
            (p0, p1)
            for p0, p1 in struct_segs
            if keep_prep.intersects(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
        ]
        kept_labels = [
            (txt, pt, hint)
            for txt, pt, hint in labels
            if keep_prep.contains(Point(pt.x_mm, pt.y_mm))
        ]
        return kept_segs, kept_labels

    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    cell_owner: dict[tuple[int, int], int] = {}
    for idx, (p0, p1) in enumerate(struct_segs):
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        dist = math.hypot(dx, dy)
        steps = max(1, min(60, int(dist / (cell_mm * 0.85)) + 1))
        for s in range(steps + 1):
            t = s / steps
            gx = math.floor((p0.x_mm + dx * t) / cell_mm)
            gy = math.floor((p0.y_mm + dy * t) / cell_mm)
            key = (gx, gy)
            prev = cell_owner.get(key)
            if prev is None:
                cell_owner[key] = idx
            else:
                _union(idx, prev)
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                nbr = cell_owner.get((gx + ox, gy + oy))
                if nbr is not None:
                    _union(idx, nbr)

    clusters: dict[int, list[int]] = {}
    for idx in range(n):
        clusters.setdefault(_find(idx), []).append(idx)
    if len(clusters) <= 1:
        return struct_segs, labels

    cluster_info: list[tuple[int, list[int], float, float, float, float, float]] = []
    for root, idxs in clusters.items():
        xs = [c for i in idxs for c in (struct_segs[i][0].x_mm, struct_segs[i][1].x_mm)]
        ys = [c for i in idxs for c in (struct_segs[i][0].y_mm, struct_segs[i][1].y_mm)]
        bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
        area_m2 = ((bx1 - bx0) * (by1 - by0)) / 1_000_000.0
        cluster_info.append((root, idxs, bx0, by0, bx1, by1, area_m2))

    has_major_plan = any(
        len(idxs) >= 40 and area_m2 >= 20.0 for _, idxs, *_, area_m2 in cluster_info
    )

    def _cluster_score(item: tuple[int, list[int], float, float, float, float, float]) -> float:
        _root, idxs, bx0, by0, bx1, by1, area_m2 = item
        if has_major_plan and len(idxs) < 20:
            return -1.0
        hits = sum(
            1
            for pt in room_hint_pts
            if (bx0 - 400.0) <= pt.x <= (bx1 + 400.0) and (by0 - 400.0) <= pt.y <= (by1 + 400.0)
        )
        return float(hits * 1000.0 + area_m2)

    best = max(cluster_info, key=_cluster_score)
    _root, best_idxs, kx0, ky0, kx1, ky1, _area = best
    keep_set = set(best_idxs)
    for _r, idxs, bx0, by0, bx1, by1, _a in cluster_info:
        if bx0 >= kx0 - 200.0 and bx1 <= kx1 + 200.0 and by0 >= ky0 - 200.0 and by1 <= ky1 + 200.0:
            keep_set.update(idxs)

    kept_segs = [struct_segs[i] for i in sorted(keep_set)]
    kept_labels = [
        (txt, pt, hint)
        for txt, pt, hint in labels
        if (kx0 - 650.0) <= pt.x_mm <= (kx1 + 650.0) and (ky0 - 650.0) <= pt.y_mm <= (ky1 + 650.0)
    ]
    return kept_segs, kept_labels


def _extract_cavities_from_lines(
    lines: list[LineString],
    *,
    buffer_mm: float,
    subtract_thin_mm: float = 65.0,
    precomputed_thin: Any | None = None,
) -> list[Polygon]:
    """Morphologically seal double walls / doorway gaps and recover interior room cavities."""
    if not lines:
        return []
    wall_band = _safe_lines_buffer(lines, buffer_mm)
    if precomputed_thin is not None:
        wall_thin = precomputed_thin
    else:
        wall_thin = (
            _safe_lines_buffer(lines, subtract_thin_mm)
            if subtract_thin_mm > 0.0 and len(lines) <= 3500
            else None
        )
    geoms = (
        list(wall_band.geoms)
        if isinstance(wall_band, MultiPolygon)
        else ([wall_band] if isinstance(wall_band, Polygon) else [])
    )
    cavities: list[Polygon] = []
    for g in geoms:
        for interior in g.interiors:
            hole = Polygon(interior)
            if hole.area < 150_000.0:
                continue
            try:
                exp = hole.buffer(max(20.0, buffer_mm - 20.0), quad_segs=1, join_style=2)
                if wall_thin is not None:
                    exp = exp.difference(wall_thin)
            except GEOSException:
                exp = make_valid(set_precision(hole, 10.0)).buffer(
                    max(20.0, buffer_mm - 20.0), quad_segs=1, join_style=2
                )
            if isinstance(exp, MultiPolygon):
                exp = max(exp.geoms, key=lambda p: p.area)
            if isinstance(exp, Polygon) and exp.is_valid:
                simp = exp.simplify(35.0, preserve_topology=True)
                if isinstance(simp, Polygon) and simp.is_valid:
                    area_m2 = simp.area / 1_000_000.0
                    perim_m = max(simp.length / 1000.0, 0.1)
                    compact = (4.0 * math.pi * area_m2) / (perim_m * perim_m)
                    if 1.2 <= area_m2 <= 650.0 and compact >= 0.12:
                        cavities.append(simp)
    return cavities


def _polygonize_pdf_wall_subset(
    struct_segs: list[tuple[Point2D, Point2D]],
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    labels: list[tuple[str, Point2D, bool]],
    room_hint_pts: list[Point],
) -> tuple[list[Polygon], list[tuple[str, Point2D, bool]], int]:
    """Isolate main floorplan island from a wall-segment subset and polygonize room cavities."""
    struct_segs = _dedup_and_cap_wall_segs(
        struct_segs, grid_mm=20.0, min_len_mm=60.0, max_segs=2600
    )
    if not struct_segs:
        return [], labels, 0

    struct_segs, filtered_labels = _isolate_floorplan_island_fast(
        struct_segs, labels, room_hint_pts
    )
    struct_lines = [LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]) for p0, p1 in struct_segs]
    if not struct_lines:
        return [], filtered_labels, 0

    wall_union_thin = _safe_lines_buffer(struct_lines, 160.0)
    wall_union_prep = prep(wall_union_thin)
    bridging_thin: list[LineString] = []
    for p0, p1, lw in all_segs_mm:
        if lw <= 0.0 or lw >= 0.35:
            continue
        seg_len = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
        if not (550.0 <= seg_len <= 2800.0):
            continue
        if wall_union_prep.contains(Point(p0.x_mm, p0.y_mm)) and wall_union_prep.contains(
            Point(p1.x_mm, p1.y_mm)
        ):
            bridging_thin.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
            if len(bridging_thin) >= 900:
                break

    gap_bridges = bridge_nearby_wall_endpoints(struct_segs, min_gap_mm=10.0, max_gap_mm=150.0)
    gap_lines = [LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)]) for a, b in gap_bridges]
    jamb_lines = bridge_architectural_openings(
        struct_segs, min_gap_mm=480.0, max_colinear_gap_mm=1450.0, max_t_gap_mm=1200.0
    )
    combined_lines = struct_lines + bridging_thin + gap_lines + jamb_lines

    plain_all = [(p0, p1) for p0, p1, _lw in all_segs_mm[:6000]]
    shared_thin = _safe_lines_buffer(combined_lines, 65.0) if len(combined_lines) <= 3500 else None
    tight_polys = filter_non_room_polygons(
        _extract_cavities_from_lines(
            combined_lines, buffer_mm=160.0, subtract_thin_mm=65.0, precomputed_thin=shared_thin
        ),
        all_lines=plain_all,
    )
    bridged_polys = filter_non_room_polygons(
        _extract_cavities_from_lines(
            combined_lines,
            buffer_mm=480.0,
            subtract_thin_mm=65.0,
            precomputed_thin=shared_thin,
        ),
        all_lines=plain_all,
    )

    def _eval_polys(polys: list[Polygon]) -> tuple[int, int, float]:
        if not polys:
            return (0, 0, 0.0)
        prepped = [prep(p.buffer(150.0)) for p in polys]
        # Score by DISTINCT rooms capturing room labels (penalizes 1 giant blob holding all labels)
        distinct_labeled = sum(1 for pp in prepped if any(pp.contains(pt) for pt in room_hint_pts))
        matched_hints = sum(1 for pt in room_hint_pts if any(pp.contains(pt) for pp in prepped))
        return (distinct_labeled * 15 + matched_hints * 4, len(polys), sum(p.area for p in polys))

    raw_polys = (
        bridged_polys if _eval_polys(bridged_polys) >= _eval_polys(tight_polys) else tight_polys
    )
    if not raw_polys:
        raw_polys = tight_polys or bridged_polys
    if len(raw_polys) > 150:
        raw_polys.sort(key=lambda p: p.area, reverse=True)
        raw_polys = raw_polys[:150]
    return raw_polys, filtered_labels, len(struct_segs)


def _count_distinct_labeled_rooms(polys: list[Polygon], room_hint_pts: list[Point]) -> int:
    if not polys or not room_hint_pts:
        return 0
    return sum(1 for p in polys if any(prep(p.buffer(180.0)).contains(pt) for pt in room_hint_pts))


def _extract_pdf_wall_cavities(
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    labels: list[tuple[str, Point2D, bool]],
    room_hint_pts: list[Point],
    *,
    page_idx: int,
    scale_n: int,
) -> tuple[list[Polygon], list[tuple[str, Point2D, bool]], str]:
    """Separate structural walls, strip title blocks, isolate floorplan & polygonize rooms."""
    # Strip dedicated CAD title-block columns / bars (e.g. UK/EU right-side A1/A3 title column)
    tb_clip = detect_pdf_titleblock_clip_box(all_segs_mm, labels)
    if tb_clip is not None:
        cx0, cy0, cx1, cy1 = tb_clip
        clipped_segs = [
            (p0, p1, lw)
            for p0, p1, lw in all_segs_mm
            if cx0 <= p0.x_mm <= cx1
            and cy0 <= p0.y_mm <= cy1
            and cx0 <= p1.x_mm <= cx1
            and cy0 <= p1.y_mm <= cy1
        ]
        if len(clipped_segs) >= 30:
            all_segs_mm = clipped_segs
            labels = [
                (txt, pt, hint)
                for txt, pt, hint in labels
                if cx0 <= pt.x_mm <= cx1 and cy0 <= pt.y_mm <= cy1
            ]
            room_hint_pts = [
                pt for pt in room_hint_pts if cx0 <= pt.x <= cx1 and cy0 <= pt.y <= cy1
            ]

    thick_segs = [(p0, p1) for p0, p1, lw in all_segs_mm if lw >= 0.35]
    raw_polys: list[Polygon] = []
    filtered_labels = labels
    wall_method = "parallel double-wall cavity pairing"
    used_seg_count = 0

    def _cand_rank(polys: list[Polygon]) -> tuple[int, int, float]:
        if not polys:
            return (0, 0, 0.0)
        dist_lbl = _count_distinct_labeled_rooms(polys, room_hint_pts)
        return (dist_lbl, len(polys), sum(p.area for p in polys))

    used_thick = len(thick_segs) >= 30
    if used_thick:
        raw_polys, filtered_labels, used_seg_count = _polygonize_pdf_wall_subset(
            thick_segs, all_segs_mm, labels, room_hint_pts
        )
        wall_method = "CAD pen-weight (>=0.35 pt)"

    # Automatic fallback when pen-weight filtering missed rooms or captured only title borders
    best_dist_lbl = _count_distinct_labeled_rooms(raw_polys, room_hint_pts)
    low_label_recall = len(room_hint_pts) >= 4 and best_dist_lbl < max(
        3, int(len(room_hint_pts) * 0.50)
    )
    need_all_fallback = (
        (not raw_polys)
        or low_label_recall
        or (
            used_thick
            and len(thick_segs) < int(len(all_segs_mm) * 0.35)
            and (len(raw_polys) < 2 or used_seg_count < 40)
        )
    )
    if need_all_fallback:
        achrom_segs = [(p0, p1) for p0, p1, lw in all_segs_mm if lw > 0.0]
        plain_segs = (
            achrom_segs
            if len(achrom_segs) >= max(24, int(len(all_segs_mm) * 0.50))
            else [(p0, p1) for p0, p1, _lw in all_segs_mm]
        )
        paired = extract_parallel_double_wall_lines(plain_segs)
        if len(paired) >= 16:
            p_polys, p_labels, p_cnt = _polygonize_pdf_wall_subset(
                paired, all_segs_mm, labels, room_hint_pts
            )
            if _cand_rank(p_polys) > _cand_rank(raw_polys):
                raw_polys, filtered_labels, used_seg_count = p_polys, p_labels, p_cnt
                wall_method = "parallel double-wall cavity pairing"

        # If double-wall pairing missed >15% of architectural room labels (e.g. UK/EU Revit
        # stud/glass partitions drawn as single 0.05 pt lines), fuse paired + achromatic strokes
        # >= 420 mm. Guard against desk-grid fragmentation collapsing total floor area >30%!
        cur_dist_lbl = _count_distinct_labeled_rooms(raw_polys, room_hint_pts)
        cur_area = sum(p.area for p in raw_polys)
        already_rich_unlabeled = (
            len(raw_polys) >= 12 and cur_area >= 80_000_000.0 and len(room_hint_pts) < 4
        )
        still_missing_rooms = (not raw_polys) or (
            (not already_rich_unlabeled)
            and len(room_hint_pts) >= 3
            and cur_dist_lbl < max(3, int(len(room_hint_pts) * 0.85))
        )
        if still_missing_rooms and plain_segs:
            long_struct = [
                (p0, p1)
                for p0, p1 in plain_segs
                if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 420.0
            ]
            fused_input = (list(paired) + long_struct) if long_struct else plain_segs
            f_polys, f_labels, f_cnt = _polygonize_pdf_wall_subset(
                fused_input, all_segs_mm, labels, room_hint_pts
            )
            if not f_polys and fused_input is not plain_segs:
                f_polys, f_labels, f_cnt = _polygonize_pdf_wall_subset(
                    plain_segs, all_segs_mm, labels, room_hint_pts
                )
            f_area = sum(p.area for p in f_polys)
            no_area_collapse = (not raw_polys) or (f_area >= cur_area * 0.70)
            if no_area_collapse and _cand_rank(f_polys) > _cand_rank(raw_polys):
                raw_polys, filtered_labels, used_seg_count = f_polys, f_labels, f_cnt
                wall_method = "architectural wall + partition fusion"

    if not raw_polys:
        raise ValueError(
            f"Vector PDF page {page_idx + 1} parsed {used_seg_count} wall segments "
            f"(scale 1:{scale_n}), but no enclosed architectural rooms (>=1.2 m²) could be "
            "polygonized. Verify the PDF contains closed floor-plan wall geometry."
        )
    return raw_polys, filtered_labels, wall_method


def _build_pdf_rooms_and_walls(
    raw_polys: list[Polygon],
    labels: list[tuple[str, Point2D, bool]],
    std: StandardsBundle,
    *,
    all_segs_mm: list[tuple[Point2D, Point2D, float]] | None = None,
    flags: list[ReviewFlag] | None = None,
    source_hint: str = "",
) -> tuple[list[Room], list[WallSegment], list[str]]:
    """Shift PDF room cavities to (0, 0), match text labels, run sign+topology reasoning & walls."""
    all_x = [c[0] for p in raw_polys for c in p.exterior.coords]
    all_y = [c[1] for p in raw_polys for c in p.exterior.coords]
    ox, oy = min(all_x), min(all_y)

    shifted_polys = [
        Polygon([(x - ox, y - oy) for x, y in list(p.exterior.coords)[:-1]]) for p in raw_polys
    ]
    shifted_labels = [
        (txt, Point2D(x_mm=round(pt.x_mm - ox, 1), y_mm=round(pt.y_mm - oy, 1)), hint)
        for txt, pt, hint in labels
    ]
    shifted_segs: list[tuple[Point2D, Point2D]] = (
        [
            (
                Point2D(x_mm=round(p0.x_mm - ox, 1), y_mm=round(p0.y_mm - oy, 1)),
                Point2D(x_mm=round(p1.x_mm - ox, 1), y_mm=round(p1.y_mm - oy, 1)),
            )
            for p0, p1, _lw in all_segs_mm[:8000]
        ]
        if all_segs_mm
        else []
    )

    # First-class staircase detection on vector PDF geometry (locks stair rooms, carves stairwells
    # out of merged open-plan blobs, and adds unwalled open-landing staircases)
    geom_stair_indices: set[int] = set()
    if shifted_segs:
        stair_res = integrate_detected_stairwells(shifted_polys, all_lines=shifted_segs)
        if stair_res.locked_room_indices or stair_res.new_stair_polys:
            shifted_polys = list(stair_res.updated_room_polys)
            geom_stair_indices.update(stair_res.locked_room_indices)
            for new_sp in stair_res.new_stair_polys:
                geom_stair_indices.add(len(shifted_polys))
                shifted_polys.append(new_sp)

    poly_labels: dict[int, list[str]] = {i: [] for i in range(len(shifted_polys))}
    for txt, pt, is_hint in shifted_labels:
        if not is_hint:
            continue
        sp = Point(pt.x_mm, pt.y_mm)
        containing = [i for i, p in enumerate(shifted_polys) if p.contains(sp)]
        if containing:
            idx_best = min(containing, key=lambda i: shifted_polys[i].area)
            if txt not in poly_labels[idx_best]:
                poly_labels[idx_best].append(txt)
        else:
            dists = [(float(p.distance(sp)), i) for i, p in enumerate(shifted_polys)]
            min_d, idx_near = min(dists)
            if min_d <= 850.0 and txt not in poly_labels[idx_near]:
                poly_labels[idx_near].append(txt)

    rooms: list[Room] = []
    room_polys_map: dict[str, Polygon] = {}
    locked_room_ids: set[str] = set()
    for idx, poly in enumerate(shifted_polys, start=1):
        coords = list(poly.exterior.coords)[:-1]
        if len(coords) < 3:
            continue
        rid = f"R{idx}"
        pts_mm = [Point2D(x_mm=round(x, 1), y_mm=round(y, 1)) for x, y in coords]
        area_m2 = poly.area / 1_000_000.0
        matched = poly_labels.get(idx - 1, [])
        if matched:
            raw_lbl = clean_room_label(" / ".join(matched))
            cls = classify_room_label(raw_lbl, std.room_templates, room_id=rid)
            norm_type = cls.normalized_type
            has_text = cls.confidence >= 0.75
            if has_text:
                locked_room_ids.add(rid)
        elif (idx - 1) in geom_stair_indices:
            raw_lbl = "Stairwell"
            norm_type = RoomType.STAIRWELL
            has_text = True
            locked_room_ids.add(rid)
        else:
            raw_lbl = f"Room {idx} (Unlabelled)"
            norm_type = RoomType.STORAGE
            has_text = False

        if (idx - 1) in geom_stair_indices and not has_text:
            raw_lbl = "Stairwell"
            norm_type = RoomType.STAIRWELL
            has_text = True
            locked_room_ids.add(rid)

        conf: Literal["high", "medium", "low"] = score_room_detection_confidence(
            poly,
            has_matched_text_label=has_text,
            from_explicit_room_layer=False,
            from_pdf_vector=True,
        )
        rt = std.room_templates.rooms[norm_type]
        rooms.append(
            Room(
                id=rid,
                raw_label=raw_lbl,
                normalized_type=norm_type,
                polygon_mm=pts_mm,
                area_m2=round(area_m2, 2),
                ceiling_height_mm=2900.0,
                is_wet_room=rt.is_wet_room,
                is_outdoor=rt.is_outdoor,
                ambient_temp_c=(
                    std.eac_rules.ambient_defaults_c.roof_outdoor_c if rt.is_outdoor else None
                ),
                floor="GF",
                detection_confidence=conf,
            )
        )
        room_polys_map[rid] = poly

    if not rooms:
        raise ValueError("Vector PDF ingestion recovered zero valid rooms after polygon cleanup.")

    # Detect geometric architectural signs (stair treads, lift X, tubs, beds, desks, tables)
    signs_by_room: dict[str, list[ArchitecturalSign]] = {}
    if shifted_segs and len(locked_room_ids) < len(rooms):
        for r in rooms:
            if r.id in locked_room_ids:
                continue
            rpoly = room_polys_map.get(r.id)
            if rpoly is None:
                continue
            vsigns = detect_room_vector_signs(rpoly, lines=shifted_segs)
            if vsigns:
                signs_by_room[r.id] = vsigns

    # Unified context-aware architectural sign & spatial topology reasoning
    local_flags: list[ReviewFlag] = flags if flags is not None else []
    enhance_rooms_with_arch_understanding(
        rooms=rooms,
        room_polys=room_polys_map,
        doors=[],
        windows=[],
        signs_by_room=signs_by_room,
        locked_room_ids=locked_room_ids,
        std=std,
        flags=local_flags,
        source_hint=source_hint,
        extra_doc_texts=[txt for txt, _pt, _h in shifted_labels],
        allow_topology_inference=True,
    )

    low_conf_rooms = [r.raw_label for r in rooms if r.detection_confidence == "low"]

    outer_ring = unary_union(shifted_polys).boundary
    walls: list[WallSegment] = []
    seen_edges: set[tuple[int, int, int, int]] = set()
    for r in rooms:
        rpts = r.polygon_mm
        for i in range(len(rpts)):
            a, b = rpts[i], rpts[(i + 1) % len(rpts)]
            if math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm) < 120.0:
                continue
            k1 = (round(a.x_mm / 50), round(a.y_mm / 50), round(b.x_mm / 50), round(b.y_mm / 50))
            k2 = (k1[2], k1[3], k1[0], k1[1])
            if k1 in seen_edges or k2 in seen_edges:
                continue
            seen_edges.add(k1)
            mid = Point((a.x_mm + b.x_mm) * 0.5, (a.y_mm + b.y_mm) * 0.5)
            is_ext = float(outer_ring.distance(mid)) < 90.0
            walls.append(WallSegment(id=f"W{len(walls) + 1}", start=a, end=b, is_exterior=is_ext))
    return rooms, walls, low_conf_rooms


def _extract_at_scale(
    raw_segs_pt: list[tuple[tuple[float, float], tuple[float, float], float]],
    words: list[dict[str, Any]],
    page_h_pt: float,
    page_idx: int,
    scale_n: int,
) -> tuple[
    list[Polygon],
    list[tuple[str, Point2D, bool]],
    str,
    list[tuple[Point2D, Point2D, float]],
]:
    mm_per_pt = (25.4 / 72.0) * float(scale_n)
    all_segs_mm: list[tuple[Point2D, Point2D, float]] = [
        (
            Point2D(x_mm=round(x0 * mm_per_pt, 1), y_mm=round((page_h_pt - y0) * mm_per_pt, 1)),
            Point2D(x_mm=round(x1 * mm_per_pt, 1), y_mm=round((page_h_pt - y1) * mm_per_pt, 1)),
            lw,
        )
        for (x0, y0), (x1, y1), lw in raw_segs_pt
    ]
    labels = _merge_room_words(words, page_h_pt, mm_per_pt)
    room_hint_pts = [Point(pt.x_mm, pt.y_mm) for _txt, pt, is_hint in labels if is_hint]
    polys, flabels, method = _extract_pdf_wall_cavities(
        all_segs_mm, labels, room_hint_pts, page_idx=page_idx, scale_n=scale_n
    )
    return polys, flabels, method, all_segs_mm


def _ocr_outlined_vector_words(
    pg: Any,
    w_pt: float,
    h_pt: float,
) -> list[dict[str, Any]]:
    """Rescue CAD SHX-outlined Greek/English room labels & scale via isolated Tesseract TSV."""
    from cyelec.ingest.ocr_blueprint import _run_tesseract_pil, is_ocr_available

    if not is_ocr_available() or w_pt <= 1.0 or h_pt <= 1.0:
        return []
    render_scale = min(2.4, 1800.0 / max(w_pt, h_pt, 1.0))
    try:
        pil_img = pg.render(scale=render_scale).to_pil()
    except Exception:
        return []
    tsv = _run_tesseract_pil(pil_img, psm="11", tsv=True)
    if not tsv:
        return []
    inv = 1.0 / render_scale
    ocr_words: list[dict[str, Any]] = []
    for line in tsv.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12:
            continue
        txt = parts[11].strip()
        if len(txt) < 2:
            continue
        try:
            conf = float(parts[10])
            left = float(parts[6])
            top = float(parts[7])
            width = float(parts[8])
            height = float(parts[9])
        except ValueError:
            continue
        if conf < 28.0 or width <= 1.0 or height <= 1.0:
            continue
        ocr_words.append(
            {
                "text": txt,
                "x0": left * inv,
                "x1": (left + width) * inv,
                "top": top * inv,
                "bottom": (top + height) * inv,
            }
        )
    return ocr_words


def _maybe_rescue_outlined_words(
    pg: Any,
    w_pt: float,
    h_pt: float,
    words: list[dict[str, Any]],
    raw_segs_pt: list[tuple[tuple[float, float], tuple[float, float], float]],
    flags: list[ReviewFlag],
) -> list[dict[str, Any]]:
    """Run SHX-outlined OCR rescue only when CAD vector PDF has zero embedded room-hint text."""
    if len(raw_segs_pt) < 20:
        return words
    embedded_hints = sum(
        1 for w in words if _is_room_hint_word(_clean_pdf_word(str(w.get("text", ""))))
    )
    if embedded_hints > 0:
        return words
    rescued = _ocr_outlined_vector_words(pg, w_pt, h_pt)
    if not rescued:
        return words
    rescued_hints = sum(
        1 for w in rescued if _is_room_hint_word(_clean_pdf_word(str(w.get("text", ""))))
    )
    if rescued_hints == 0 and not _detect_pdf_scale(rescued)[1]:
        return words
    flags.append(
        ReviewFlag(
            code="PDF_SHX_OUTLINED_TEXT_OCR_RESCUED",
            severity=ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Vector PDF contained outlined/SHX CAD fonts with 0 embedded room labels; "
                f"rescued {rescued_hints} architectural room text hint(s) via OCR overlay."
            ),
            requires_etek_signoff=False,
        )
    )
    return [*words, *rescued]


def ingest_vector_pdf(
    pdf_path: Path,
    *,
    standards: StandardsBundle | None = None,
    standards_dir: Path | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    page_index: int | None = None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Ingest a CAD-exported vector architectural PDF directly into a BuildingModel."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    std = standards or load_standards(standards_dir)
    sha256 = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    flags: list[ReviewFlag] = []

    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            n_pages = len(doc)
            if page_index is not None:
                if page_index < 0 or page_index >= n_pages:
                    raise ValueError(
                        f"Requested PDF page {page_index + 1} out of range (1..{n_pages})."
                    )
                page_idx = page_index
                pg = doc[page_idx]
                try:
                    w_pt, h_pt = pg.get_size()
                    page_h_pt = float(h_pt)
                    words = extract_pdfium_words(pg)
                    raw_segs_pt = _extract_page_segments_pt(pg)
                    words = _maybe_rescue_outlined_words(
                        pg, float(w_pt), page_h_pt, words, raw_segs_pt, flags
                    )
                finally:
                    pg.close()
            else:
                page_idx, words, _ = _select_best_floorplan_page(doc)
                pg = doc[page_idx]
                try:
                    w_pt, h_pt = pg.get_size()
                    page_h_pt = float(h_pt)
                    raw_segs_pt = _extract_page_segments_pt(pg)
                    words = _maybe_rescue_outlined_words(
                        pg, float(w_pt), page_h_pt, words, raw_segs_pt, flags
                    )
                finally:
                    pg.close()
        finally:
            doc.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            f"Uploaded PDF '{pdf_path.name}' is corrupted or unreadable: {exc}"
        ) from exc

    if len(raw_segs_pt) < 20:
        raise ValueError(
            "Uploaded PDF does not contain sufficient vector architectural geometry "
            "to reconstruct rooms. Upload a CAD-exported vector PDF or .dxf / .dwg file."
        )

    scale_n, scale_detected = _detect_pdf_scale(words)
    raw_polys: list[Polygon] = []
    labels: list[tuple[str, Point2D, bool]] = []
    wall_method = ""
    chosen_segs_mm: list[tuple[Point2D, Point2D, float]] = []
    candidate_scales = [scale_n] if scale_detected else [100, 200, 250, 50]
    last_err: ValueError | None = None
    best_score = -1.0
    for cand_sc in candidate_scales:
        try:
            cand_polys, cand_labels, cand_method, cand_segs = _extract_at_scale(
                raw_segs_pt, words, page_h_pt, page_idx, cand_sc
            )
            tot_m2 = sum(p.area for p in cand_polys) / 1_000_000.0
            max_m2 = max((p.area / 1_000_000.0 for p in cand_polys), default=0.0)
            habitable_ok = len(cand_polys) < 4 or max_m2 >= 7.5
            cand_score = (
                (1000.0 if (tot_m2 >= 12.0 and habitable_ok) else 0.0)
                + len(cand_polys) * 10.0
                + min(tot_m2, 500.0) * 0.1
            )
            if not raw_polys or cand_score > best_score:
                raw_polys, labels, wall_method, chosen_segs_mm = (
                    cand_polys,
                    cand_labels,
                    cand_method,
                    cand_segs,
                )
                scale_n = cand_sc
                best_score = cand_score
            if tot_m2 >= 12.0 and habitable_ok:
                break
        except ValueError as exc:
            last_err = exc
            continue
    if not raw_polys:
        if last_err is not None:
            raise last_err
        raise ValueError(
            f"Vector PDF page {page_idx + 1} yielded no enclosed architectural rooms (>=1.2 m²)."
        )

    if not scale_detected:
        flags.append(
            ReviewFlag(
                code="PDF_SCALE_ASSUMED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"No explicit scale annotation (e.g. 1:50 / 1:100) found on PDF page "
                    f"{page_idx + 1}; assumed 1:{scale_n}. Verify room dimensions before filing."
                ),
                requires_etek_signoff=True,
            )
        )

    proj = project_name or pdf_path.stem.replace("_", " ").title()
    rooms, walls, low_conf_rooms = _build_pdf_rooms_and_walls(
        raw_polys,
        labels,
        std,
        all_segs_mm=chosen_segs_mm,
        flags=flags,
        source_hint=f"{proj} {pdf_path.stem}",
    )

    dry_indoor = [r for r in rooms if not r.is_wet_room and not r.is_outdoor]
    corridor = next((r for r in dry_indoor if r.normalized_type == RoomType.CORRIDOR), None)
    db_room = corridor or (max(dry_indoor, key=lambda r: r.area_m2) if dry_indoor else rooms[0])
    db_pt = db_room.centroid_mm()

    inferred_bt = building_type if building_type is not None else _infer_building_type(rooms)

    high_or_med = sum(1 for r in rooms if r.detection_confidence in ("high", "medium"))
    flags.append(
        ReviewFlag(
            code="PDF_VECTOR_INGESTION_SUMMARY",
            severity=ReviewSeverity.WARNING if low_conf_rooms else ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Direct vector PDF ingestion (page {page_idx + 1}, scale 1:{scale_n}, "
                f"{wall_method}): recovered {len(rooms)} room(s) "
                f"({sum(r.area_m2 for r in rooms):.1f} m² total; "
                f"{high_or_med}/{len(rooms)} matched/inferred via signs & topology). "
                + (
                    f"Low-confidence unlabelled cavities requiring ETEK check: "
                    f"{', '.join(low_conf_rooms[:4])}."
                    if low_conf_rooms
                    else "Verify recovered room boundaries & door openings on E-101/E-102."
                )
            ),
            requires_etek_signoff=True,
        )
    )

    model = BuildingModel(
        project_name=proj,
        building_type=inferred_bt,
        source_file=str(pdf_path),
        source_sha256=sha256,
        total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 2),
        rooms=rooms,
        walls=walls,
        doors=[],
        windows=[],
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=db_pt),
        pv_capacity_kva=pv_capacity_kva,
    )
    return model, flags
