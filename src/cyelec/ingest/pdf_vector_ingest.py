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
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import pypdfium2 as pdfium
from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import (
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
)
from shapely.geometry import (
    box as shapely_box,
)
from shapely.ops import polygonize, unary_union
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
from cyelec.ingest.floor_combiner import combine_floor_models
from cyelec.ingest.messy_cad_recovery import (
    bridge_nearby_wall_endpoints,
    extract_parallel_double_wall_lines,
    score_room_detection_confidence,
    strip_mtext_formatting,
)
from cyelec.ingest.pdf_arch_recovery import (
    attach_appliance_markers_to_rooms,
    calibrate_brochure_scale_from_dims,
    extract_cyprus_appliance_markers,
    extract_glazing_opening_bridges,
    filter_brochure_schedule_tables,
    find_cut_wall_pen_tiers,
    recover_tiled_verandas,
    resolve_veranda_leader_labels,
    score_unscaled_brochure_candidate,
)
from cyelec.ingest.pdf_openings import extract_pdf_doors_and_windows
from cyelec.ingest.pdf_pdfium_extract import (
    PDFIUM_LOCK,
    extract_pdfium_page_segments_and_images,
    extract_pdfium_words,
    inspect_pdfium_page,
)
from cyelec.ingest.plan_splitter import split_side_by_side_plans
from cyelec.ingest.room_classifier import (
    classify_room_label,
    clean_room_label,
    is_architectural_note_or_titleblock,
    is_non_habitable_void_label,
    repair_split_kerning,
)
from cyelec.knowledge import load_knowledge_db
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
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
    "majlis",
    "family",
    "porch",
    "patio",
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
    "dental",
    "clinic",
    "operatory",
    "sterilization",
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
    "landing",
    "lift",
    "elevator",
    "garage",
    "utility",
    "laundry",
    "mudroom",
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
    best_idx, best_words, max_vec_segs, _segs = _select_best_floorplan_page_with_segs(doc)
    return best_idx, best_words, max_vec_segs


def _select_best_floorplan_page_with_segs(
    doc: pdfium.PdfDocument,
) -> tuple[
    int,
    list[dict[str, Any]],
    int,
    list[tuple[tuple[float, float], tuple[float, float], float]] | None,
]:
    """Score PDF pages via C++ PDFium, returning cached non-truncated segments for the winner."""
    best_idx = -1
    best_score = -(10**9)
    best_words: list[dict[str, Any]] = []
    best_segs: list[tuple[tuple[float, float], tuple[float, float], float]] | None = None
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
            best_segs = stats.segments_pt

    if best_idx < 0 or max_vec_segs < 25:
        raise ValueError(
            "Uploaded PDF appears to be a scanned raster image or contains insufficient "
            "CAD vector linework (<25 vector segments). Export a vector PDF directly from "
            "AutoCAD/Revit/ArchiCAD or upload a .dxf / .dwg file."
        )
    return best_idx, best_words, max_vec_segs, best_segs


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
        # Also search raw joined text preserving ':' so split tokens like "1" ":" "100" match
        joined = " ".join(_CID_RE.sub("", str(w.get("text", ""))).strip() for w in words)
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


_ROOM_INDEX_SUFFIX_RE = re.compile(r"^(?:[1-9]|[A-Da-d])$")


def _merge_room_words(
    words: list[dict[str, Any]],
    page_h_pt: float,
    mm_per_pt: float,
) -> list[tuple[str, Point2D, bool]]:
    """Merge multi-word horizontal & vertically stacked architectural room labels."""
    items: list[dict[str, Any]] = []
    for w in words:
        txt = _clean_pdf_word(str(w.get("text", "")))
        is_suffix = bool(_ROOM_INDEX_SUFFIX_RE.match(txt))
        if not is_suffix and _is_noise_word(txt):
            continue
        x0, x1 = float(w["x0"]), float(w["x1"])
        top, bot = float(w["top"]), float(w["bottom"])
        items.append(
            {
                "text": txt,
                "is_suffix": is_suffix,
                "x0": x0,
                "x1": x1,
                "top": top,
                "bot": bot,
                "h": max(bot - top, 1.0),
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
            min_h = min(float(it["h"]), float(prev["h"]))
            max_h = max(float(it["h"]), float(prev["h"]))
            similar_font = (max_h / max(min_h, 0.5)) <= 1.65
            same_line = abs(it["cy"] - prev["cy"]) <= min(6.5, max(2.5, min_h * 0.9))
            max_gap = min(18.0, max(5.5, min_h * 2.2))
            close_x = -2.0 <= (it["x0"] - prev["x1"]) <= max_gap
            # Attach trailing room suffix ('1', '2', 'A') ONLY to a non-suffix room phrase
            allow_pair = (not prev["is_suffix"]) and (
                (not it["is_suffix"]) or _is_room_hint_word(str(prev["text"]))
            )
            if same_line and close_x and similar_font and allow_pair:
                prev["text"] = f"{prev['text']} {it['text']}"
                prev["x1"] = max(prev["x1"], it["x1"])
                prev["cx"] = (prev["x0"] + prev["x1"]) * 0.5
                prev["bot"] = max(prev["bot"], it["bot"])
                continue
        merged_h.append(dict(it))
    for entry in merged_h:
        entry["text"] = repair_split_kerning(str(entry["text"]))

    # Merge vertically stacked 2-line modifier+noun, noun+modifier, or room+index pairs
    # (e.g. 'καλυμμένη' over 'βεράντα', 'βεράντα' over 'ακάλυπτη', 'υπνοδωμάτιο' over '1')
    used = [False] * len(merged_h)
    final_labels: list[tuple[str, Point2D, bool]] = []
    for i, a in enumerate(merged_h):
        if used[i] or a["is_suffix"]:
            continue
        used[i] = True
        txt = str(a["text"])
        cx_pt, cy_pt = float(a["cx"]), float(a["cy"])
        a_hint = _is_room_hint_word(txt)
        for j in range(i + 1, len(merged_h)):
            if used[j]:
                continue
            b = merged_h[j]
            dy = float(b["top"]) - float(a["bot"])
            x_overlap = min(float(a["x1"]), float(b["x1"])) - max(float(a["x0"]), float(b["x0"]))
            close_cx = abs(float(a["cx"]) - float(b["cx"])) <= 28.0
            if not (-1.0 <= dy <= 14.0 and (x_overlap > 0.0 or close_cx)):
                continue
            b_txt = str(b["text"])
            if b["is_suffix"] and a_hint and len(txt.split()) <= 2:
                txt = f"{txt} {b_txt}"
                used[j] = True
                break
            if b["is_suffix"]:
                continue
            b_hint = _is_room_hint_word(b_txt)
            mod_over_noun = (
                b_hint
                and not a_hint
                and not is_architectural_note_or_titleblock(txt)
                and len(txt.split()) <= 2
            )
            noun_over_mod = (
                a_hint
                and not b_hint
                and not is_architectural_note_or_titleblock(b_txt)
                and len(b_txt.split()) <= 2
            )
            if mod_over_noun or noun_over_mod:
                txt = repair_split_kerning(f"{txt} {b_txt}")
                cx_pt = (float(a["cx"]) + float(b["cx"])) * 0.5
                cy_pt = (float(a["cy"]) + float(b["cy"])) * 0.5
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

        def _island_metrics(isl: Polygon) -> tuple[int, float, float]:
            isl_prep = prep(isl.buffer(400.0))
            hits = sum(1 for pt in room_hint_pts if isl_prep.contains(pt))
            area_m2 = float(isl.area) / 1_000_000.0
            return hits, area_m2, float(hits * 1000.0 + area_m2)

        scored = [(isl, *_island_metrics(isl)) for isl in islands]
        scored.sort(key=lambda item: item[3], reverse=True)
        best_isl, best_hits, best_area, _ = scored[0]
        # Preserve peer side-by-side floor plans AND adjacent building wings/corner piers
        # separated by wide 2.0-4.5 m Cyprus sliding patio-door/window openings
        keep_islands = [best_isl]
        for isl, hits, area_m2, _sc in scored[1:]:
            if len(keep_islands) >= 24:
                break
            is_peer_floor = (hits >= 2 and area_m2 >= max(25.0, best_area * 0.25)) or (
                best_hits == 0 and area_m2 >= max(40.0, best_area * 0.45)
            )
            is_adjacent_wing = (hits >= 1 or area_m2 >= 1.5) and any(
                float(isl.distance(k)) <= 3800.0 for k in keep_islands
            )
            if is_peer_floor or is_adjacent_wing:
                keep_islands.append(isl)
        keep_geom = unary_union([Polygon(isl.exterior).buffer(650.0) for isl in keep_islands])
        keep_prep = prep(keep_geom)
        # Keep external veranda leader labels located up to 4.5 m outside cut interior walls
        label_geom = unary_union([shapely_box(*isl.bounds).buffer(4500.0) for isl in keep_islands])
        label_prep = prep(label_geom)
        kept_segs = [
            (p0, p1)
            for p0, p1 in struct_segs
            if keep_prep.intersects(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
        ]
        kept_labels = [
            (txt, pt, hint)
            for txt, pt, hint in labels
            if label_prep.contains(Point(pt.x_mm, pt.y_mm))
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

    def _cluster_hits(item: tuple[int, list[int], float, float, float, float, float]) -> int:
        _root, _idxs, bx0, by0, bx1, by1, _area_m2 = item
        return sum(
            1
            for pt in room_hint_pts
            if (bx0 - 400.0) <= pt.x <= (bx1 + 400.0) and (by0 - 400.0) <= pt.y <= (by1 + 400.0)
        )

    def _cluster_score(item: tuple[int, list[int], float, float, float, float, float]) -> float:
        _root, idxs, _bx0, _by0, _bx1, _by1, area_m2 = item
        if has_major_plan and len(idxs) < 20:
            return -1.0
        return float(_cluster_hits(item) * 1000.0 + area_m2)

    ranked_clusters = sorted(cluster_info, key=_cluster_score, reverse=True)
    best = ranked_clusters[0]
    _root, best_idxs, kx0, ky0, kx1, ky1, best_area = best
    best_hits = _cluster_hits(best)
    kept_boxes: list[tuple[float, float, float, float]] = [(kx0, ky0, kx1, ky1)]
    keep_set = set(best_idxs)
    for item in ranked_clusters[1:]:
        _r, idxs, bx0, by0, bx1, by1, area_m2 = item
        if bx0 >= kx0 - 200.0 and bx1 <= kx1 + 200.0 and by0 >= ky0 - 200.0 and by1 <= ky1 + 200.0:
            keep_set.update(idxs)
            continue
        c_hits = _cluster_hits(item)
        # Preserve adjacent cut-wall wing across wide patio sliding doors (<= 4.2 m box gap)
        box_dx = max(0.0, bx0 - kx1, kx0 - bx1)
        box_dy = max(0.0, by0 - ky1, ky0 - by1)
        near_wing = math.hypot(box_dx, box_dy) <= 4200.0 and (c_hits >= 1 or area_m2 >= 1.8)
        if near_wing:
            keep_set.update(idxs)
            kept_boxes.append((bx0, by0, bx1, by1))
            continue
        if (
            len(kept_boxes) < 4
            and len(idxs) >= 30
            and (
                (c_hits >= 2 and area_m2 >= max(25.0, best_area * 0.25))
                or (best_hits == 0 and area_m2 >= max(45.0, best_area * 0.45))
            )
        ):
            keep_set.update(idxs)
            kept_boxes.append((bx0, by0, bx1, by1))

    kept_segs = [struct_segs[i] for i in sorted(keep_set)]
    kept_labels = [
        (txt, pt, hint)
        for txt, pt, hint in labels
        if any(
            (bx0 - 4500.0) <= pt.x_mm <= (bx1 + 4500.0)
            and (by0 - 4500.0) <= pt.y_mm <= (by1 + 4500.0)
            for bx0, by0, bx1, by1 in kept_boxes
        )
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
    *,
    bridging_thin_max_lw: float = 0.35,
    wall_touch_tol_mm: float = 160.0,
) -> tuple[list[Polygon], list[tuple[str, Point2D, bool]], int]:
    """Isolate main floorplan island(s) from a wall-segment subset and polygonize room cavities."""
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

    wall_union_thin = _safe_lines_buffer(struct_lines, max(wall_touch_tol_mm, 240.0))
    wall_union_prep = prep(wall_union_thin)
    bridging_thin: list[LineString] = []
    for p0, p1, lw in all_segs_mm:
        if lw <= 0.0 or lw >= bridging_thin_max_lw:
            continue
        seg_len = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
        if not (450.0 <= seg_len <= 4600.0):
            continue
        if wall_union_prep.contains(Point(p0.x_mm, p0.y_mm)) and wall_union_prep.contains(
            Point(p1.x_mm, p1.y_mm)
        ):
            bridging_thin.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
            if len(bridging_thin) >= 1100:
                break

    glazing_lines = extract_glazing_opening_bridges(
        wall_union_prep, all_segs_mm, max_lw=bridging_thin_max_lw
    )
    gap_bridges = bridge_nearby_wall_endpoints(struct_segs, min_gap_mm=10.0, max_gap_mm=150.0)
    gap_lines = [LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)]) for a, b in gap_bridges]
    jamb_lines = bridge_architectural_openings(
        struct_segs, min_gap_mm=480.0, max_colinear_gap_mm=1850.0, max_t_gap_mm=1250.0
    )
    combined_lines = struct_lines + bridging_thin + glazing_lines + gap_lines + jamb_lines

    plain_all = [(p0, p1) for p0, p1, _lw in all_segs_mm[:6000]]

    from cyelec.rust_accel import get_geom

    rust_geom = get_geom()
    rust_multi: list[list[list[tuple[float, float]]]] | None = None
    if rust_geom is not None:
        raw_seg_tuples: list[tuple[float, float, float, float]] = []
        for ln in combined_lines:
            coords = ln.coords
            if len(coords) >= 2:
                raw_seg_tuples.append(
                    (
                        float(coords[0][0]),
                        float(coords[0][1]),
                        float(coords[-1][0]),
                        float(coords[-1][1]),
                    )
                )
        rust_multi = rust_geom.extract_wall_cavities_multi(
            raw_seg_tuples,
            [160.0, 480.0],
            65.0,
            150_000.0,
            1.2,
            650.0,
            0.12,
            35.0,
        )

    if rust_multi is not None and len(rust_multi) == 2:
        def _rings_to_polys(rings: list[list[tuple[float, float]]]) -> list[Polygon]:
            out: list[Polygon] = []
            for ring in rings:
                if len(ring) < 3:
                    continue
                p = Polygon(ring)
                if not p.is_valid:
                    p = make_valid(p)
                    if isinstance(p, MultiPolygon):
                        p = max(p.geoms, key=lambda g: g.area)
                if isinstance(p, Polygon) and p.is_valid and not p.is_empty:
                    out.append(p)
            return out

        tight_polys = filter_non_room_polygons(_rings_to_polys(rust_multi[0]), all_lines=plain_all)
        bridged_polys = filter_non_room_polygons(
            _rings_to_polys(rust_multi[1]), all_lines=plain_all
        )
    else:
        shared_thin = (
            _safe_lines_buffer(combined_lines, 65.0) if len(combined_lines) <= 3500 else None
        )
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
        # Score by DISTINCT rooms capturing room labels (penalizes 1 blob absorbing multiple rooms)
        per_poly_hits = [sum(1 for pt in room_hint_pts if pp.contains(pt)) for pp in prepped]
        distinct_labeled = sum(1 for h in per_poly_hits if h > 0)
        matched_hints = sum(1 for pt in room_hint_pts if any(pp.contains(pt) for pp in prepped))
        # Penalize over-merged cavities swallowing >3 hints (open-plan LDK legitimately has 2-3)
        overmerged = sum(max(0, h - 3) for h in per_poly_hits)
        score = distinct_labeled * 22 + matched_hints * 4 - overmerged * 18
        return (score, len(polys), sum(p.area for p in polys))

    raw_polys = (
        bridged_polys if _eval_polys(bridged_polys) >= _eval_polys(tight_polys) else tight_polys
    )
    if not raw_polys:
        raw_polys = tight_polys or bridged_polys
    if raw_polys and bridging_thin:
        raw_polys = _restore_thin_clipped_alcoves(raw_polys, struct_lines, combined_lines)
    if len(raw_polys) > 150:
        raw_polys.sort(key=lambda p: p.area, reverse=True)
        raw_polys = raw_polys[:150]
    return raw_polys, filtered_labels, len(struct_segs)


def _restore_thin_clipped_alcoves(
    raw_polys: list[Polygon],
    struct_lines: list[LineString],
    combined_lines: list[LineString],
) -> list[Polygon]:
    """Merge discarded thin-bounded pockets (0.30..1.2 m²) back into adjacent small/wet rooms."""
    small_indices = [i for i, p in enumerate(raw_polys) if 1.2 <= (p.area / 1_000_000.0) <= 14.0]
    if not small_indices or not combined_lines or not struct_lines:
        return raw_polys

    # Restrict polygonization to line segments near small rooms to keep overhead negligible
    search_boxes = [raw_polys[i].buffer(2200.0) for i in small_indices]
    search_region = prep(unary_union(search_boxes))
    local_lines = [ln for ln in combined_lines if search_region.intersects(ln)]
    if len(local_lines) < 4:
        return raw_polys

    try:
        noded = unary_union(local_lines)
        cand_pockets = [
            p
            for p in polygonize(noded)
            if isinstance(p, Polygon)
            and p.is_valid
            and 0.30 <= (p.area / 1_000_000.0) < 1.2
        ]
    except Exception:
        return raw_polys

    if not cand_pockets:
        return raw_polys

    existing_union = unary_union(raw_polys)
    struct_buf = _safe_lines_buffer(
        [ln for ln in struct_lines if search_region.intersects(ln)], 160.0
    )
    updated = list(raw_polys)

    for pkt in cand_pockets:
        # Ignore pockets already covered by an existing room
        if pkt.intersection(existing_union).area > pkt.area * 0.25:
            continue
        pkt_buf = pkt.buffer(200.0)
        best_idx = -1
        best_shared_len = 380.0
        for idx in small_indices:
            room_p = updated[idx]
            if not room_p.intersects(pkt_buf):
                continue
            shared = room_p.boundary.intersection(pkt_buf)
            slen = float(shared.length)
            if slen <= best_shared_len:
                continue
            # Only merge when the separating edge is NOT a structural wall (<40% structural cover)
            struct_cover = (
                float(shared.intersection(struct_buf).length) if not struct_buf.is_empty else 0.0
            )
            if struct_cover / max(slen, 1.0) < 0.40:
                best_shared_len = slen
                best_idx = idx
        if best_idx >= 0:
            merged = unary_union([updated[best_idx], pkt])
            if isinstance(merged, Polygon) and merged.is_valid and not merged.is_empty:
                updated[best_idx] = merged
                existing_union = unary_union([existing_union, pkt])

    return updated


def _count_distinct_labeled_rooms(polys: list[Polygon], room_hint_pts: list[Point]) -> int:
    if not polys or not room_hint_pts:
        return 0
    pt_coords = [(pt.x, pt.y, pt) for pt in room_hint_pts if not pt.is_empty]
    if not pt_coords:
        return 0
    count = 0
    for p in polys:
        if p.is_empty:
            continue
        minx, miny, maxx, maxy = p.bounds
        bx0 = minx - 181.0
        by0 = miny - 181.0
        bx1 = maxx + 181.0
        by1 = maxy + 181.0
        cands = [pt for x, y, pt in pt_coords if bx0 <= x <= bx1 and by0 <= y <= by1]
        if not cands:
            continue
        pp = prep(p.buffer(180.0))
        if any(pp.contains(pt) for pt in cands):
            count += 1
    return count


def _clip_pdf_titleblock(
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    labels: list[tuple[str, Point2D, bool]],
    room_hint_pts: list[Point],
) -> tuple[
    list[tuple[Point2D, Point2D, float]],
    list[tuple[str, Point2D, bool]],
    list[Point],
]:
    """Strip dedicated CAD title-block columns/bars when enough floorplan segments remain."""
    tb_clip = detect_pdf_titleblock_clip_box(all_segs_mm, labels)
    if tb_clip is None:
        return all_segs_mm, labels, room_hint_pts
    cx0, cy0, cx1, cy1 = tb_clip
    clipped_segs = [
        (p0, p1, lw)
        for p0, p1, lw in all_segs_mm
        if cx0 <= p0.x_mm <= cx1
        and cy0 <= p0.y_mm <= cy1
        and cx0 <= p1.x_mm <= cx1
        and cy0 <= p1.y_mm <= cy1
    ]
    if len(clipped_segs) < 30:
        return all_segs_mm, labels, room_hint_pts
    clipped_labels = [
        (txt, pt, hint)
        for txt, pt, hint in labels
        if cx0 <= pt.x_mm <= cx1 and cy0 <= pt.y_mm <= cy1
    ]
    clipped_hints = [pt for pt in room_hint_pts if cx0 <= pt.x <= cx1 and cy0 <= pt.y <= cy1]
    return clipped_segs, clipped_labels, clipped_hints


def _rank_cavity_candidates(
    polys: list[Polygon],
    room_hint_pts: list[Point],
) -> tuple[int, int, float]:
    """Rank polygonized room cavities while penalizing micro-fragmented boxes."""
    if not polys:
        return (0, 0, 0.0)
    dist_lbl = _count_distinct_labeled_rooms(polys, room_hint_pts)
    tiny_cnt = sum(1 for p in polys if (p.area / 1_000_000.0) < 3.2)
    habitable_cnt = sum(1 for p in polys if (p.area / 1_000_000.0) >= 6.0)
    excess_tiny = max(0, tiny_cnt - max(3, habitable_cnt))
    quality_score = dist_lbl * 26 + min(habitable_cnt, 30) * 4 - excess_tiny * 8
    return (quality_score, dist_lbl, sum(p.area for p in polys))


def _is_clean_high_recall_cavities(
    polys: list[Polygon],
    room_hint_pts: list[Point],
) -> bool:
    """Return True when cavities cleanly capture >=90% of room hints without excess slivers."""
    if not polys or len(room_hint_pts) < 4:
        return False
    dist_lbl = _count_distinct_labeled_rooms(polys, room_hint_pts)
    if dist_lbl < math.ceil(len(room_hint_pts) * 0.90):
        return False
    tiny_cnt = sum(1 for p in polys if (p.area / 1_000_000.0) < 3.2)
    habitable_cnt = sum(1 for p in polys if (p.area / 1_000_000.0) >= 6.0)
    return tiny_cnt <= max(3, habitable_cnt)


def _extract_pdf_wall_cavities(
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    labels: list[tuple[str, Point2D, bool]],
    room_hint_pts: list[Point],
    *,
    page_idx: int,
    scale_n: int,
) -> tuple[list[Polygon], list[tuple[str, Point2D, bool]], str]:
    """Separate structural walls, strip title blocks, isolate floorplan & polygonize rooms."""
    all_segs_mm, labels, room_hint_pts = _clip_pdf_titleblock(all_segs_mm, labels, room_hint_pts)

    pw_rules = load_knowledge_db().arch_literacy.pen_weight_hierarchy
    pos_lws = [round(lw, 2) for _a, _b, lw in all_segs_mm if lw > 0.0]
    lw_mode = Counter(pos_lws).most_common(1)[0][0] if pos_lws else 0.25
    adaptive_heavy_lw = max(
        pw_rules.absolute_heavy_floor_pt,
        round(lw_mode * pw_rules.heavy_to_mode_ratio_min, 2),
    )

    heavy_segs = [(p0, p1) for p0, p1, lw in all_segs_mm if lw >= adaptive_heavy_lw]
    thick_segs = [(p0, p1) for p0, p1, lw in all_segs_mm if lw >= 0.35]
    raw_polys: list[Polygon] = []
    filtered_labels = labels
    wall_method = "parallel double-wall cavity pairing"
    used_seg_count = 0

    def _cand_rank(polys: list[Polygon]) -> tuple[int, int, float]:
        return _rank_cavity_candidates(polys, room_hint_pts)

    seen_tier_counts: set[int] = set()
    short_circuited = False

    # 0. Structural cut-wall pen tier(s) (Cyprus/EU ISO 128: separates 0.60-1.44 pt cut walls
    #    from 0.05-0.48 pt floor tile grids, furniture, and dimension chains!)
    for tier_lw in find_cut_wall_pen_tiers(all_segs_mm):
        tier_segs = [(p0, p1) for p0, p1, lw in all_segs_mm if lw >= tier_lw]
        if len(tier_segs) < 24 or len(tier_segs) in seen_tier_counts:
            continue
        seen_tier_counts.add(len(tier_segs))
        c_polys, c_labels, c_cnt = _polygonize_pdf_wall_subset(
            tier_segs,
            all_segs_mm,
            labels,
            room_hint_pts,
            bridging_thin_max_lw=tier_lw,
            wall_touch_tol_mm=max(pw_rules.wall_endpoint_touch_tol_mm, 240.0),
        )
        if _cand_rank(c_polys) > _cand_rank(raw_polys):
            raw_polys, filtered_labels, used_seg_count = c_polys, c_labels, c_cnt
            wall_method = f"CAD cut-wall pen tier (>={tier_lw:.2f} pt)"
        if _is_clean_high_recall_cavities(raw_polys, room_hint_pts):
            short_circuited = True
            break

    # 1. Knowledge DB ISO 128 adaptive heavy-pen structural wall tier (excludes thin dim chains!)
    has_adaptive_tier = (
        not short_circuited
        and adaptive_heavy_lw > 0.40
        and len(heavy_segs) >= pw_rules.min_heavy_segments
        and len(heavy_segs) <= int(len(all_segs_mm) * pw_rules.max_heavy_share_of_total)
        and len(heavy_segs) not in seen_tier_counts
    )
    if has_adaptive_tier:
        seen_tier_counts.add(len(heavy_segs))
        h_polys, h_labels, h_cnt = _polygonize_pdf_wall_subset(
            heavy_segs,
            all_segs_mm,
            labels,
            room_hint_pts,
            bridging_thin_max_lw=adaptive_heavy_lw,
            wall_touch_tol_mm=pw_rules.wall_endpoint_touch_tol_mm,
        )
        if _cand_rank(h_polys) > _cand_rank(raw_polys):
            raw_polys, filtered_labels, used_seg_count = h_polys, h_labels, h_cnt
            wall_method = f"adaptive CAD cut-wall pen (>={adaptive_heavy_lw:.2f} pt)"
        if _is_clean_high_recall_cavities(raw_polys, room_hint_pts):
            short_circuited = True

    # 2. Classic >=0.35 pt CAD pen-weight pass (compared fairly via fragmentation-aware rank)
    used_thick = len(thick_segs) >= 30
    if not short_circuited and used_thick and len(thick_segs) not in seen_tier_counts:
        seen_tier_counts.add(len(thick_segs))
        t_polys, t_labels, t_cnt = _polygonize_pdf_wall_subset(
            thick_segs, all_segs_mm, labels, room_hint_pts
        )
        if _cand_rank(t_polys) > _cand_rank(raw_polys):
            raw_polys, filtered_labels, used_seg_count = t_polys, t_labels, t_cnt
            wall_method = "CAD pen-weight (>=0.35 pt)"

    # Automatic fallback when pen-weight filtering missed rooms or captured only title borders
    best_dist_lbl = _count_distinct_labeled_rooms(raw_polys, room_hint_pts)
    low_label_recall = len(room_hint_pts) >= 4 and best_dist_lbl < max(
        3, int(len(room_hint_pts) * 0.50)
    )
    cur_total_m2 = sum(p.area for p in raw_polys) / 1_000_000.0
    need_all_fallback = (
        (not raw_polys)
        or low_label_recall
        or len(raw_polys) < 3
        or (cur_total_m2 < 42.0 and len(all_segs_mm) >= 250)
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


def _merge_pdf_sheet_titles(
    words: list[dict[str, Any]],
    page_h_pt: float,
    mm_per_pt: float,
) -> list[tuple[str, Point2D]]:
    """Merge horizontal text lines (preserving floor-plan titles like 'GROUND FLOOR PLAN')."""
    items: list[dict[str, Any]] = []
    for w in words:
        txt = _clean_pdf_word(str(w.get("text", "")))
        if not txt or _NUMERIC_OR_ELEV_RE.match(txt):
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
    items.sort(key=lambda d: (round(d["cy"] / 4.5), d["x0"]))
    merged: list[dict[str, Any]] = []
    for it in items:
        if merged:
            prev = merged[-1]
            same_line = abs(it["cy"] - prev["cy"]) <= 7.0
            close_x = -2.0 <= (it["x0"] - prev["x1"]) <= 22.0
            if same_line and close_x:
                prev["text"] = f"{prev['text']} {it['text']}"
                prev["x1"] = max(prev["x1"], it["x1"])
                prev["cx"] = (prev["x0"] + prev["x1"]) * 0.5
                continue
        merged.append(dict(it))
    return [
        (
            str(m["text"]),
            Point2D(
                x_mm=round(float(m["cx"]) * mm_per_pt, 1),
                y_mm=round((page_h_pt - float(m["cy"])) * mm_per_pt, 1),
            ),
        )
        for m in merged
    ]


def _attach_tiled_verandas_and_renormalize(
    shifted_polys: list[Polygon],
    shifted_labels: list[tuple[str, Point2D, bool]],
    shifted_segs_lw: list[tuple[Point2D, Point2D, float]],
    ox: float,
    oy: float,
) -> tuple[
    list[Polygon],
    list[tuple[str, Point2D, bool]],
    list[tuple[Point2D, Point2D, float]],
    set[int],
    list[float],
    float,
    float,
]:
    """Append recovered exterior tiled verandas and re-normalize origin if coordinates go < 0."""
    veranda_indices: set[int] = set()
    cut_tiers = find_cut_wall_pen_tiers(shifted_segs_lw) if shifted_segs_lw else []
    if not (cut_tiers and shifted_polys):
        return shifted_polys, shifted_labels, shifted_segs_lw, veranda_indices, cut_tiers, ox, oy

    tiled_verandas = recover_tiled_verandas(shifted_polys, shifted_segs_lw, max_lw=max(cut_tiers))
    for vpoly in tiled_verandas:
        veranda_indices.add(len(shifted_polys))
        shifted_polys.append(vpoly)
    if not veranda_indices:
        return shifted_polys, shifted_labels, shifted_segs_lw, veranda_indices, cut_tiers, ox, oy

    v_xs = [c[0] for p in shifted_polys for c in p.exterior.coords]
    v_ys = [c[1] for p in shifted_polys for c in p.exterior.coords]
    dx_v, dy_v = min(0.0, *v_xs), min(0.0, *v_ys)
    if dx_v < -0.5 or dy_v < -0.5:
        ox += dx_v
        oy += dy_v
        shifted_polys = [
            Polygon([(x - dx_v, y - dy_v) for x, y in list(p.exterior.coords)[:-1]])
            for p in shifted_polys
        ]
        shifted_labels = [
            (
                txt,
                Point2D(x_mm=round(pt.x_mm - dx_v, 1), y_mm=round(pt.y_mm - dy_v, 1)),
                hint,
            )
            for txt, pt, hint in shifted_labels
        ]
        shifted_segs_lw = [
            (
                Point2D(x_mm=round(a.x_mm - dx_v, 1), y_mm=round(a.y_mm - dy_v, 1)),
                Point2D(x_mm=round(b.x_mm - dx_v, 1), y_mm=round(b.y_mm - dy_v, 1)),
                lw,
            )
            for a, b, lw in shifted_segs_lw
        ]
    return shifted_polys, shifted_labels, shifted_segs_lw, veranda_indices, cut_tiers, ox, oy


def _integrate_pdf_stairwells(
    shifted_polys: list[Polygon],
    veranda_indices: set[int],
    shifted_segs: list[tuple[Point2D, Point2D]],
) -> tuple[list[Polygon], set[int], set[int]]:
    """Detect indoor stairwells on vector PDF geometry without overriding exterior verandas."""
    geom_stair_indices: set[int] = set()
    if not shifted_segs:
        return shifted_polys, veranda_indices, geom_stair_indices

    indoor_polys_only = [p for i, p in enumerate(shifted_polys) if i not in veranda_indices]
    veranda_polys_list = [shifted_polys[i] for i in sorted(veranda_indices)]
    stair_res = integrate_detected_stairwells(indoor_polys_only, all_lines=shifted_segs)
    if not (stair_res.locked_room_indices or stair_res.new_stair_polys):
        return shifted_polys, veranda_indices, geom_stair_indices

    updated_all = list(stair_res.updated_room_polys)
    new_veranda_indices: set[int] = set()
    for vp in veranda_polys_list:
        new_veranda_indices.add(len(updated_all))
        updated_all.append(vp)
    geom_stair_indices.update(stair_res.locked_room_indices)
    for new_sp in stair_res.new_stair_polys:
        if any(
            vp.intersects(new_sp)
            and vp.intersection(new_sp).area >= min(vp.area, new_sp.area) * 0.25
            for vp in veranda_polys_list
        ):
            continue
        geom_stair_indices.add(len(updated_all))
        updated_all.append(new_sp)
    return updated_all, new_veranda_indices, geom_stair_indices


def _build_pdf_rooms_and_walls(
    raw_polys: list[Polygon],
    labels: list[tuple[str, Point2D, bool]],
    std: StandardsBundle,
    *,
    all_segs_mm: list[tuple[Point2D, Point2D, float]] | None = None,
    sheet_titles_mm: list[tuple[str, Point2D]] | None = None,
    appliance_markers: list[tuple[Literal["fridge", "stove", "kitchen_counter"], Point2D]]
    | None = None,
    flags: list[ReviewFlag] | None = None,
    source_hint: str = "",
) -> tuple[
    list[Room],
    list[WallSegment],
    list[DoorOpening],
    list[WindowOpening],
    DistributionBoardAnchor | None,
    list[SubBoardSpec],
    list[str],
]:
    """Shift PDF room cavities to (0, 0), match labels, extract openings, split floors & walls."""
    raw_polys = filter_brochure_schedule_tables(raw_polys, labels, std)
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
    shifted_segs_lw: list[tuple[Point2D, Point2D, float]] = (
        [
            (
                Point2D(x_mm=round(p0.x_mm - ox, 1), y_mm=round(p0.y_mm - oy, 1)),
                Point2D(x_mm=round(p1.x_mm - ox, 1), y_mm=round(p1.y_mm - oy, 1)),
                lw,
            )
            for p0, p1, lw in all_segs_mm[:14000]
        ]
        if all_segs_mm
        else []
    )
    shifted_polys, shifted_labels, shifted_segs_lw, veranda_indices, cut_tiers, ox, oy = (
        _attach_tiled_verandas_and_renormalize(
            shifted_polys, shifted_labels, shifted_segs_lw, ox, oy
        )
    )
    shifted_segs: list[tuple[Point2D, Point2D]] = [(a, b) for a, b, _lw in shifted_segs_lw[:10000]]
    shifted_polys, veranda_indices, geom_stair_indices = _integrate_pdf_stairwells(
        shifted_polys, veranda_indices, shifted_segs
    )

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

    resolve_veranda_leader_labels(
        shifted_polys, veranda_indices, shifted_labels, shifted_segs_lw, poly_labels, std
    )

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
        elif (idx - 1) in veranda_indices:
            raw_lbl = "Veranda"
            norm_type = RoomType.VERANDA
            has_text = True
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

    # Extract architectural door swings & exterior window glazing lines from PDF vectors
    door_wall_lw = max(cut_tiers) if cut_tiers else 0.35
    doors, windows = extract_pdf_doors_and_windows(
        rooms, shifted_segs_lw, heavy_wall_lw=door_wall_lw
    )

    # Detect geometric architectural signs (stair treads, lift X, tubs, beds, desks, tables).
    # Always inspect wet rooms even when text-locked so BS 7671 Sec 701 tub/shower fixtures attach!
    signs_by_room: dict[str, list[ArchitecturalSign]] = {}
    if shifted_segs:
        for r in rooms:
            is_wet_candidate = r.is_wet_room or r.normalized_type in (
                RoomType.BATHROOM,
                RoomType.ENSUITE,
                RoomType.WC,
            )
            if r.id in locked_room_ids and not is_wet_candidate:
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
        doors=doors,
        windows=windows,
        signs_by_room=signs_by_room,
        locked_room_ids=locked_room_ids,
        std=std,
        flags=local_flags,
        source_hint=source_hint,
        extra_doc_texts=[txt for txt, _pt, _h in shifted_labels],
        allow_topology_inference=True,
    )

    if appliance_markers:
        attach_appliance_markers_to_rooms(rooms, room_polys_map, appliance_markers, ox, oy)

    # Multi-floor side-by-side plan splitting (e.g. GROUND FLOOR PLAN + FIRST FLOOR PLAN on 1 sheet)
    split_db_anchor: DistributionBoardAnchor | None = None
    sub_boards: list[SubBoardSpec] = []
    if len(rooms) >= 4:
        split_titles: list[tuple[str, Point, str]] = [
            (txt, Point(pt.x_mm - ox, pt.y_mm - oy), "PDF_TITLE")
            for txt, pt in (sheet_titles_mm or [])
        ]
        split_titles.extend(
            (txt, Point(pt.x_mm, pt.y_mm), "PDF_TEXT") for txt, pt, _h in shifted_labels
        )
        split_res = split_side_by_side_plans(
            rooms=rooms,
            room_poly_pairs=[(r.id, room_polys_map[r.id]) for r in rooms if r.id in room_polys_map],
            text_labels=split_titles,
            db_points=[],
        )
        if split_res.did_split_floors or split_res.did_exclude_non_floor:
            rooms = split_res.rooms
            room_polys_map = dict(split_res.room_poly_pairs)
            sub_boards = split_res.sub_boards
            split_db_anchor = split_res.db_anchor
            local_flags.extend(split_res.flags)
            remap = split_res.room_id_remap
            doors = [
                d.model_copy(update={"room_id": remap[d.room_id]})
                for d in doors
                if d.room_id in remap
            ]
            windows = [
                w.model_copy(update={"room_id": remap[w.room_id]})
                for w in windows
                if w.room_id in remap
            ]

    low_conf_rooms = [r.raw_label for r in rooms if r.detection_confidence == "low"]

    active_polys = [room_polys_map[r.id] for r in rooms if r.id in room_polys_map]
    outer_ring = unary_union(active_polys or shifted_polys).boundary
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
    return rooms, walls, doors, windows, split_db_anchor, sub_boards, low_conf_rooms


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
    # Trusted internal floats (``round(float, 1)``): ``model_construct`` skips per-field
    # validation for the tens of thousands of segment endpoints built per candidate scale.
    mk = Point2D.model_construct
    all_segs_mm: list[tuple[Point2D, Point2D, float]] = [
        (
            mk(x_mm=round(x0 * mm_per_pt, 1), y_mm=round((page_h_pt - y0) * mm_per_pt, 1)),
            mk(x_mm=round(x1 * mm_per_pt, 1), y_mm=round((page_h_pt - y1) * mm_per_pt, 1)),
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
    from cyelec.ingest.pdf_pdfium_extract import bounded_pdfium_scale

    if not is_ocr_available() or w_pt <= 1.0 or h_pt <= 1.0:
        return []
    render_scale = bounded_pdfium_scale(
        w_pt,
        h_pt,
        target_max_dim_px=1800.0,
        max_scale=2.4,
        min_scale=0.1,
    )
    try:
        bmp = pg.render(scale=render_scale)
        try:
            pil_img = bmp.to_pil()
        finally:
            bmp.close()
    except Exception:
        return []
    try:
        tsv = _run_tesseract_pil(pil_img, psm="11", tsv=True)
    finally:
        pil_img.close()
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


_FLOOR_TITLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("B1", re.compile(r"\b(?:basement|b1|sub.?ground|υπογει\w*)", re.IGNORECASE)),
    (
        "GF",
        re.compile(
            r"\b(?:ground\s+floor|ground\s+level|gf|ισογει\w*|level\s*0|floor\s*0)\b",
            re.IGNORECASE,
        ),
    ),
    ("MZ", re.compile(r"\b(?:mezzanine|μεσοπατ\w*)", re.IGNORECASE)),
    (
        "1F",
        re.compile(
            r"\b(?:first\s+floor|1st\s+floor|1f|1ος\s+οροφ\w*|α['’]?\s*οροφ\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "2F",
        re.compile(
            r"\b(?:second\s+floor|2nd\s+floor|2f|2ος\s+οροφ\w*|β['’]?\s*οροφ\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "3F",
        re.compile(
            r"\b(?:third\s+floor|3rd\s+floor|3f|3ος\s+οροφ\w*|γ['’]?\s*οροφ\w*)\b",
            re.IGNORECASE,
        ),
    ),
    ("RF", re.compile(r"\b(?:roof\s+plan|roof\s+garden|δωμα\w*)\b", re.IGNORECASE)),
)
_FLOOR_SORT_ORDER = {
    "B2": -2,
    "B1": -1,
    "GF": 0,
    "MZ": 1,
    "1F": 2,
    "2F": 3,
    "3F": 4,
    "4F": 5,
    "RF": 9,
}


def _detect_pdf_page_floor_code(words: list[dict[str, Any]]) -> str | None:
    """Detect canonical Cyprus floor code (B1/GF/1F/2F/3F/MZ/RF) from a PDF page's words."""
    if not words:
        return None
    joined = " ".join(_clean_pdf_word(str(w.get("text", ""))) for w in words[:400])
    norm = normalize_label(joined)
    for code, pat in _FLOOR_TITLE_PATTERNS:
        if pat.search(joined) or pat.search(norm):
            return code
    return None


def _find_multifloor_vector_pages(doc: pdfium.PdfDocument) -> list[tuple[str, int]]:
    """Return distinct `(floor_code, page_index)` pairs for multi-page architectural PDFs."""
    n_pages = min(len(doc), 25)
    if n_pages < 2:
        return []
    best_by_floor: dict[str, tuple[int, int]] = {}  # floor -> (score, page_idx)
    for idx in range(n_pages):
        pg = doc[idx]
        try:
            stats = inspect_pdfium_page(pg)
        finally:
            pg.close()
        if stats.max_image_coverage >= 0.40 and stats.segment_count < 250:
            continue
        if stats.segment_count < 25:
            continue
        fl_code = _detect_pdf_page_floor_code(stats.text_words)
        if fl_code is None:
            continue
        cleaned = [_clean_pdf_word(str(w.get("text", ""))) for w in stats.text_words]
        norm_all = " ".join(normalize_label(t) for t in cleaned if t)
        room_hits = sum(1 for t in cleaned if _is_room_hint_word(t))
        uniq_room_stems = len(
            {stem for t in cleaned for stem in _ROOM_HINT_STEMS if stem in normalize_label(t)}
        )
        has_plan_title = any(tok in norm_all for tok in _PLAN_TITLE_TOKENS)
        score = (
            uniq_room_stems * 35
            + room_hits * 12
            + (25 if has_plan_title else 0)
            + (20 if stats.thick_segment_count >= 40 else 0)
            + min(30, stats.segment_count // 20)
        )
        if score < 45:
            continue
        prev = best_by_floor.get(fl_code)
        if prev is None or score > prev[0]:
            best_by_floor[fl_code] = (score, idx)
    if len(best_by_floor) < 2:
        return []
    ordered = sorted(
        ((fl, pg_i) for fl, (_sc, pg_i) in best_by_floor.items()),
        key=lambda item: (_FLOOR_SORT_ORDER.get(item[0], 50), item[1]),
    )
    return ordered[:8]


def _ingest_multifloor_vector_pdf(
    pdf_path: Path,
    mf_pages: list[tuple[str, int]],
    *,
    std: StandardsBundle,
    project_name: str | None,
    building_type: BuildingType | None,
    pv_capacity_kva: float,
) -> tuple[BuildingModel, list[ReviewFlag]] | None:
    """Ingest multiple distinct floor pages from a vector PDF and merge into one BuildingModel."""
    floor_entries: list[tuple[str, BuildingModel, list[ReviewFlag], Path | None]] = []
    for fl_code, pg_idx in mf_pages:
        try:
            f_model, f_flags = ingest_vector_pdf(
                pdf_path,
                standards=std,
                project_name=project_name,
                building_type=building_type,
                pv_capacity_kva=pv_capacity_kva,
                page_index=pg_idx,
                merge_floors=False,
            )
            floor_entries.append((fl_code, f_model, f_flags, pdf_path))
        except ValueError:
            continue
    if len(floor_entries) < 2:
        return None
    return combine_floor_models(
        floor_entries,
        project_name=project_name or pdf_path.stem.replace("_", " ").title(),
        building_type=building_type,
        pv_capacity_kva=pv_capacity_kva,
        flag_code="MULTIFLOOR_PDF_COMBINED",
        source_kind_label="PDF",
    )


def ingest_vector_pdf(
    pdf_path: Path,
    *,
    standards: StandardsBundle | None = None,
    standards_dir: Path | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    page_index: int | None = None,
    merge_floors: bool = False,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Ingest a CAD-exported vector architectural PDF directly into a BuildingModel."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    std = standards or load_standards(standards_dir)
    if merge_floors and page_index is None:
        try:
            with PDFIUM_LOCK:
                mf_doc = pdfium.PdfDocument(str(pdf_path))
                try:
                    mf_pages = _find_multifloor_vector_pages(mf_doc)
                finally:
                    mf_doc.close()
        except Exception:
            mf_pages = []
        if len(mf_pages) >= 2:
            merged = _ingest_multifloor_vector_pdf(
                pdf_path,
                mf_pages,
                std=std,
                project_name=project_name,
                building_type=building_type,
                pv_capacity_kva=pv_capacity_kva,
            )
            if merged is not None:
                return merged

    sha256 = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    flags: list[ReviewFlag] = []

    try:
        with PDFIUM_LOCK:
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
                    page_idx, words, _, cached_segs = _select_best_floorplan_page_with_segs(doc)
                    pg = doc[page_idx]
                    try:
                        w_pt, h_pt = pg.get_size()
                        page_h_pt = float(h_pt)
                        raw_segs_pt = (
                            cached_segs
                            if cached_segs is not None
                            else _extract_page_segments_pt(pg)
                        )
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
    dim_scale: int | None = None
    if not scale_detected:
        dim_scale = calibrate_brochure_scale_from_dims(words, raw_segs_pt, page_h_pt)
    raw_polys: list[Polygon] = []
    labels: list[tuple[str, Point2D, bool]] = []
    wall_method = ""
    chosen_segs_mm: list[tuple[Point2D, Point2D, float]] = []
    if scale_detected:
        candidate_scales = [scale_n]
    else:
        base_scales = [100, 50, 75, 200, 250]
        candidate_scales = (
            [dim_scale, *[s for s in base_scales if s != dim_scale]]
            if dim_scale is not None
            else base_scales
        )
    last_err: ValueError | None = None
    best_score = -1e12
    for cand_sc in candidate_scales:
        try:
            cand_polys, cand_labels, cand_method, cand_segs = _extract_at_scale(
                raw_segs_pt, words, page_h_pt, page_idx, cand_sc
            )
            tot_m2 = sum(p.area for p in cand_polys) / 1_000_000.0
            max_m2 = max((p.area / 1_000_000.0 for p in cand_polys), default=0.0)
            habitable_ok = len(cand_polys) < 4 or max_m2 >= 7.5
            cand_score = (
                score_unscaled_brochure_candidate(cand_polys, cand_labels, std)
                if not scale_detected
                else (
                    (1000.0 if (tot_m2 >= 12.0 and habitable_ok) else 0.0)
                    + len(cand_polys) * 10.0
                    + min(tot_m2, 500.0) * 0.1
                )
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
            # Fast early exit when explicit scale matched OR unscaled candidate looks sane and
            # agrees with printed brochure dimensions (if calibrated) within 15%.
            dim_disagrees = (
                dim_scale is not None and abs(cand_sc - dim_scale) / max(dim_scale, 1) > 0.15
            )
            if scale_detected or (
                not dim_disagrees and 12.0 <= tot_m2 <= 360.0 and habitable_ok and max_m2 <= 65.0
            ):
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
    mm_per_pt_final = (25.4 / 72.0) * float(scale_n)
    sheet_titles_mm = _merge_pdf_sheet_titles(words, page_h_pt, mm_per_pt_final)
    appliance_markers = extract_cyprus_appliance_markers(words, page_h_pt, mm_per_pt_final)
    (
        rooms,
        walls,
        doors,
        windows,
        split_db_anchor,
        sub_boards,
        low_conf_rooms,
    ) = _build_pdf_rooms_and_walls(
        raw_polys,
        labels,
        std,
        all_segs_mm=chosen_segs_mm,
        sheet_titles_mm=sheet_titles_mm,
        appliance_markers=appliance_markers,
        flags=flags,
        source_hint=f"{proj} {pdf_path.stem}",
    )

    if split_db_anchor is not None:
        db_anchor = split_db_anchor
    else:
        from cyelec.ingest.plan_splitter import select_accessible_db_location

        room_polys = [Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]) for r in rooms]
        _db_room, db_loc = select_accessible_db_location(rooms, room_polys, [], doors=doors)
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=db_loc)

    inferred_bt = building_type if building_type is not None else _infer_building_type(rooms)
    if (
        building_type is None
        and len({r.floor for r in rooms}) >= 2
        and inferred_bt
        not in (
            BuildingType.APARTMENT_BLOCK,
            BuildingType.OFFICE,
            BuildingType.SHOP,
            BuildingType.WORKSHOP,
            BuildingType.INDUSTRIAL,
        )
    ):
        inferred_bt = BuildingType.INDEPENDENT_HOUSE

    high_or_med = sum(1 for r in rooms if r.detection_confidence in ("high", "medium"))
    flags.append(
        ReviewFlag(
            code="PDF_VECTOR_INGESTION_SUMMARY",
            severity=ReviewSeverity.WARNING if low_conf_rooms else ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Direct vector PDF ingestion (page {page_idx + 1}, scale 1:{scale_n}, "
                f"{wall_method}): recovered {len(rooms)} room(s), {len(doors)} door(s), "
                f"{len(windows)} window(s) ({sum(r.area_m2 for r in rooms):.1f} m² total; "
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
        doors=doors,
        windows=windows,
        db_anchor=db_anchor,
        sub_boards=sub_boards,
        pv_capacity_kva=pv_capacity_kva,
    )
    return model, flags
