"""DXF room classification, leader text resolution, fixture attachment & openings builder."""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.geometry.base import BaseGeometry
from shapely.ops import polygonize, snap, unary_union
from shapely.prepared import PreparedGeometry, prep
from shapely.strtree import STRtree

from cyelec.ingest.arch_room_geometry import (
    bridge_architectural_openings,
    detect_glazing_openings_from_walls,
    filter_non_room_polygons,
    integrate_detected_stairwells,
    strip_interior_pergola_rafters,
    strip_sheet_frame_and_titleblock_lines,
)
from cyelec.ingest.arch_symbols import (
    ArchitecturalSign,
    detect_room_vector_signs,
    extract_wet_room_vector_fixtures,
)
from cyelec.ingest.arch_understanding import enhance_rooms_with_arch_understanding
from cyelec.ingest.dxf.geometry import (
    _classify_fixture_type,
    _dedup_dense_lines,
    _extract_wall_cavities,
    _find_containing_room,
    _is_wall_cavity_sliver,
    _polygonize_rooms_from_walls,
    _RoomSpatialIndex,
)
from cyelec.ingest.dxf.scanner import _DxfScanResult
from cyelec.ingest.messy_cad_recovery import (
    extract_parallel_double_wall_lines,
    score_room_detection_confidence,
)
from cyelec.ingest.room_classifier import (
    _EXACT_STAIR_DIRECTION_SIGNS,
    RoomClassifierFallback,
    classify_room_label,
    clean_room_label,
    is_architectural_note_or_titleblock,
    is_non_habitable_void_label,
)
from cyelec.models.building import (
    DistributionBoardAnchor,
    DoorOpening,
    FurnitureItem,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    WallSegment,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, normalize_label

_logger = logging.getLogger(__name__)


def _find_cad_split_cut(
    poly: Polygon,
    axis: Literal["x", "y"],
    lo_val: float,
    hi_val: float,
    guide_lines: list[tuple[Point2D, Point2D]] | None,
) -> float | None:
    """Snap an orthogonal split cut to the strongest actual CAD segment between two anchors."""
    if not guide_lines or (hi_val - lo_val) < 300.0:
        return None
    minx, miny, maxx, maxy = poly.bounds
    cross_span = (maxy - miny) if axis == "x" else (maxx - minx)
    if cross_span < 400.0:
        return None
    margin = min(140.0, (hi_val - lo_val) * 0.15)
    lo_lim, hi_lim = lo_val + margin, hi_val - margin
    if hi_lim <= lo_lim:
        return None

    buckets: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for p0, p1 in guide_lines:
        if axis == "x":
            if abs(p1.x_mm - p0.x_mm) > 35.0:
                continue
            cx = 0.5 * (p0.x_mm + p1.x_mm)
            if not (lo_lim <= cx <= hi_lim):
                continue
            sy0, sy1 = min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)
            ov = min(sy1, maxy) - max(sy0, miny)
            if ov >= 250.0:
                buckets[round(cx / 40.0)].append((cx, ov))
        else:
            if abs(p1.y_mm - p0.y_mm) > 35.0:
                continue
            cy = 0.5 * (p0.y_mm + p1.y_mm)
            if not (lo_lim <= cy <= hi_lim):
                continue
            sx0, sx1 = min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)
            ov = min(sx1, maxx) - max(sx0, minx)
            if ov >= 250.0:
                buckets[round(cy / 40.0)].append((cy, ov))

    best_coord: float | None = None
    best_len = cross_span * 0.35
    for items in buckets.values():
        tot = sum(ln for _, ln in items)
        if tot > best_len:
            best_len = tot
            best_coord = sum(c * ln for c, ln in items) / tot
    return best_coord


def _split_polygon_orthogonally(
    poly: Polygon,
    anchors: list[tuple[Point, str, RoomType]],
    guide_lines: list[tuple[Point2D, Point2D]] | None = None,
) -> list[Polygon]:
    """Recursively partition a merged multi-label room polygon via CAD-snapped orthogonal cuts."""
    if len(anchors) <= 1:
        return [poly]

    xs = [float(pt.x) for pt, _, _ in anchors]
    ys = [float(pt.y) for pt, _, _ in anchors]
    minx, miny, maxx, maxy = poly.bounds
    pad = 100.0

    if (max(xs) - min(xs)) >= (max(ys) - min(ys)):
        ordered = sorted(anchors, key=lambda item: float(item[0].x))
        gaps = [
            (float(ordered[i + 1][0].x) - float(ordered[i][0].x), i)
            for i in range(len(ordered) - 1)
        ]
        max_gap, idx = max(gaps)
        if max_gap < 400.0:
            return [poly]
        lo_x, hi_x = float(ordered[idx][0].x), float(ordered[idx + 1][0].x)
        snapped = _find_cad_split_cut(poly, "x", lo_x, hi_x, guide_lines)
        cut = snapped if snapped is not None else (lo_x + hi_x) * 0.5
        box_a = shapely_box(minx - pad, miny - pad, cut, maxy + pad)
        box_b = shapely_box(cut, miny - pad, maxx + pad, maxy + pad)
    else:
        ordered = sorted(anchors, key=lambda item: float(item[0].y))
        gaps = [
            (float(ordered[i + 1][0].y) - float(ordered[i][0].y), i)
            for i in range(len(ordered) - 1)
        ]
        max_gap, idx = max(gaps)
        if max_gap < 400.0:
            return [poly]
        lo_y, hi_y = float(ordered[idx][0].y), float(ordered[idx + 1][0].y)
        snapped = _find_cad_split_cut(poly, "y", lo_y, hi_y, guide_lines)
        cut = snapped if snapped is not None else (lo_y + hi_y) * 0.5
        box_a = shapely_box(minx - pad, miny - pad, maxx + pad, cut)
        box_b = shapely_box(minx - pad, cut, maxx + pad, maxy + pad)

    def _largest_poly(geom: object) -> Polygon | None:
        if isinstance(geom, Polygon) and not geom.is_empty:
            return geom
        if isinstance(geom, MultiPolygon):
            parts = [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
            return max(parts, key=lambda g: g.area) if parts else None
        return None

    part_a = _largest_poly(poly.intersection(box_a))
    part_b = _largest_poly(poly.intersection(box_b))
    if part_a is None or part_b is None or part_a.area < 1_000_000.0 or part_b.area < 1_000_000.0:
        return [poly]

    return _split_polygon_orthogonally(
        part_a, ordered[: idx + 1], guide_lines
    ) + _split_polygon_orthogonally(part_b, ordered[idx + 1 :], guide_lines)


def _split_merged_multi_label_polygons(
    room_raw_polys: list[Polygon],
    text_labels: list[tuple[str, Point, str]],
    std: StandardsBundle,
    flags: list[ReviewFlag],
    guide_lines: list[tuple[Point2D, Point2D]] | None = None,
) -> list[Polygon]:
    """Split polygons where unbridged interior doorways merged distinct labelled rooms."""
    tmpl_std = std.room_templates
    out_polys: list[Polygon] = []
    split_count = 0

    for poly in room_raw_polys:
        anchors: list[tuple[Point, str, RoomType]] = []
        for raw_t, pt, _lay in text_labels:
            if not (poly.contains(pt) or poly.touches(pt)):
                continue
            if is_architectural_note_or_titleblock(raw_t) or is_non_habitable_void_label(raw_t):
                continue
            cleaned = clean_room_label(raw_t)
            if not cleaned:
                continue
            # Never split an open-plan room using a bare UP/DOWN stair arrow; staircases are
            # carved along their exact physical tread geometry by integrate_detected_stairwells.
            if normalize_label(cleaned) in _EXACT_STAIR_DIRECTION_SIGNS:
                continue
            cls = classify_room_label(cleaned, tmpl_std)
            if cls.confidence < 0.90:
                continue
            # Deduplicate nearby identical/stacked texts (< 900 mm apart)
            if any(pt.distance(ept) < 900.0 for ept, _, _ in anchors):
                continue
            anchors.append((pt, cleaned, cls.normalized_type))

        if len(anchors) < 2:
            out_polys.append(poly)
            continue

        types = {rt for _, _, rt in anchors}
        # Preserve single open-plan Kitchen/Dining/Living spaces and Utility/Storage combos
        if len(anchors) <= 3 and types <= {
            RoomType.KITCHEN,
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN_LIVING,
        }:
            out_polys.append(poly)
            continue
        if len(anchors) == 2 and types == {RoomType.UTILITY, RoomType.STORAGE}:
            out_polys.append(poly)
            continue

        # Only split when anchors are clearly separated rooms (>= 1200 mm apart)
        max_sep = max(
            anchors[i][0].distance(anchors[j][0])
            for i in range(len(anchors))
            for j in range(i + 1, len(anchors))
        )
        if max_sep < 1200.0:
            out_polys.append(poly)
            continue

        pieces = _split_polygon_orthogonally(poly, anchors, guide_lines)
        if len(pieces) > 1:
            split_count += len(pieces) - 1
            out_polys.extend(pieces)
        else:
            out_polys.append(poly)

    if split_count > 0:
        flags.append(
            ReviewFlag(
                code="OPEN_PLAN_MULTI_LABEL_SPLIT",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Separated {split_count} merged multi-label room boundary(ies) via "
                    "orthogonal architectural partitioning to preserve distinct room circuits."
                ),
                requires_etek_signoff=False,
            )
        )
    return out_polys


def _resolve_leader_and_near_room_texts(
    room_raw_polys: list[Polygon],
    text_labels: list[tuple[str, Point, str]],
    leader_arrows: list[tuple[Point, Point]],
    std: StandardsBundle,
) -> dict[int, list[str]]:
    """Map external DXF LEADER arrows and near-boundary architectural room labels to rooms."""
    tmpl_std = std.room_templates
    outside_text_indices: list[int] = [
        ti
        for ti, (_t, pt, _l) in enumerate(text_labels)
        if not any(p.contains(pt) or p.touches(pt) for p in room_raw_polys)
    ]
    leader_texts_by_room_idx: dict[int, list[str]] = defaultdict(list)
    consumed_outside_text: set[int] = set()
    for tip_pt, tail_pt in leader_arrows:
        pointed_idx = next(
            (
                i
                for i, p in enumerate(room_raw_polys)
                if p.contains(tip_pt) or p.distance(tip_pt) <= 120.0
            ),
            None,
        )
        if pointed_idx is None:
            continue
        best_ti: int | None = None
        best_d = 2500.0
        for ti in outside_text_indices:
            if ti in consumed_outside_text:
                continue
            d = float(tail_pt.distance(text_labels[ti][1]))
            if d < best_d:
                best_d = d
                best_ti = ti
        if best_ti is not None:
            consumed_outside_text.add(best_ti)
            leader_texts_by_room_idx[pointed_idx].append(text_labels[best_ti][0])

    unlabelled_room_indices = [
        i
        for i, p in enumerate(room_raw_polys)
        if not leader_texts_by_room_idx.get(i)
        and not any(
            (p.contains(pt) or p.touches(pt)) and not is_architectural_note_or_titleblock(t)
            for t, pt, _l in text_labels
        )
    ]
    # Snap near-boundary architectural room labels whose MTEXT origin sits just outside a wall
    snap_candidates: list[tuple[float, int, int, str]] = []
    for ti in outside_text_indices:
        if ti in consumed_outside_text:
            continue
        txt_val, txt_pt, _ = text_labels[ti]
        if is_architectural_note_or_titleblock(txt_val) or is_non_habitable_void_label(txt_val):
            continue
        cls_probe = classify_room_label(clean_room_label(txt_val), tmpl_std)
        if cls_probe.confidence < 0.90:
            continue
        max_snap_mm = (
            1800.0 if cls_probe.normalized_type in (RoomType.VERANDA, RoomType.CORRIDOR) else 950.0
        )
        best_ri: int | None = None
        best_d = max_snap_mm
        for ri in unlabelled_room_indices:
            d = float(room_raw_polys[ri].distance(txt_pt))
            if d < best_d:
                best_d = d
                best_ri = ri
        if best_ri is not None:
            snap_candidates.append((best_d, ti, best_ri, txt_val))

    snap_candidates.sort(key=lambda item: item[0])
    for _dist, ti, ri, txt_val in snap_candidates:
        if ti in consumed_outside_text or leader_texts_by_room_idx.get(ri):
            continue
        consumed_outside_text.add(ti)
        leader_texts_by_room_idx[ri].append(txt_val)

    return leader_texts_by_room_idx


def _classify_single_room_polygon(
    idx: int,
    rid: str,
    poly: Polygon,
    inside_texts: list[str],
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    flags: list[ReviewFlag],
    room_flags_by_id: dict[str, list[ReviewFlag]],
) -> tuple[Room, bool]:
    """Resolve best label/classification for one room polygon; returns (Room, is_locked)."""
    tmpl_std = std.room_templates
    filtered_texts = [t for t in inside_texts if not is_architectural_note_or_titleblock(t)]
    effective_texts = filtered_texts
    if effective_texts:
        best_label = clean_room_label(effective_texts[0])
        best_cls = classify_room_label(
            best_label, tmpl_std, room_id=rid, tier2_fallback=tier2_fallback
        )
        if len(effective_texts) > 1:
            candidates = [
                (
                    clean_room_label(t),
                    classify_room_label(
                        clean_room_label(t),
                        tmpl_std,
                        room_id=rid,
                        tier2_fallback=tier2_fallback,
                    ),
                )
                for t in effective_texts
            ]
            joined_lbl = " ".join(c[0] for c in candidates if c[0] and not c[0][0].isdigit())
            if joined_lbl:
                candidates.append(
                    (
                        joined_lbl,
                        classify_room_label(
                            joined_lbl,
                            tmpl_std,
                            room_id=rid,
                            tier2_fallback=tier2_fallback,
                        ),
                    )
                )
            matched_types = {c[1].normalized_type for c in candidates if c[1].confidence >= 0.90}
            area_m2_est = float(poly.area) / 1_000_000.0

            if RoomType.KITCHEN in matched_types and RoomType.LIVING_ROOM in matched_types:
                best_label = " / ".join(
                    dict.fromkeys(
                        c[0] for c in candidates if c[1].confidence >= 0.90 and c[0] != joined_lbl
                    )
                )
                kl_cls = classify_room_label(
                    "kitchen/living", tmpl_std, room_id=rid, tier2_fallback=tier2_fallback
                )
                best_cls = replace(kl_cls, cleaned_label=best_label or kl_cls.cleaned_label)
            elif (
                RoomType.UTILITY in matched_types
                and RoomType.STORAGE in matched_types
                and RoomType.KITCHEN not in matched_types
            ):
                best_label, best_cls = next(
                    c for c in candidates if c[1].normalized_type == RoomType.UTILITY
                )
            elif (
                area_m2_est > 12.0
                and (RoomType.MASTER_BEDROOM in matched_types or RoomType.BEDROOM in matched_types)
                and (RoomType.ENSUITE in matched_types or RoomType.BATHROOM in matched_types)
            ):
                pref = (
                    RoomType.MASTER_BEDROOM
                    if RoomType.MASTER_BEDROOM in matched_types
                    else RoomType.BEDROOM
                )
                best_label, best_cls = next(c for c in candidates if c[1].normalized_type == pref)
                room_flags_by_id[rid].append(
                    ReviewFlag(
                        code="OPEN_PLAN_MULTI_LABEL_ROOM",
                        severity=ReviewSeverity.INFO,
                        category="geometry",
                        message=(
                            f"Room {rid} ({area_m2_est:.1f} m²) contains multiple labels "
                            f"({', '.join(t.value for t in sorted(matched_types))}); "
                            f"classified as '{pref.value}'. Verify archway/partition."
                        ),
                    )
                )
            else:
                high_conf_singles = [
                    c for c in candidates if c[1].confidence >= 0.90 and c[0] != joined_lbl
                ]
                if (
                    len(matched_types) == 1
                    and len({c[0].lower() for c in high_conf_singles}) >= 2
                    and RoomType.LIVING_ROOM in matched_types
                ):
                    best_label = " / ".join(dict.fromkeys(c[0] for c in high_conf_singles))
                    best_cls = replace(high_conf_singles[0][1], cleaned_label=best_label)
                else:
                    candidates.sort(
                        key=lambda item: (item[1].confidence, len(item[1].matched_alias or "")),
                        reverse=True,
                    )
                    best_label, best_cls = candidates[0]
        raw_label = best_label
        cls_res = best_cls
    else:
        raw_label = f"Unnamed Room {idx}"
        room_flags_by_id[rid].append(
            ReviewFlag(
                code="ROOM_LABEL_MISSING",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"Room {rid} ({poly.area / 1e6:.2f} m²) has no enclosing DXF text label; "
                    "defaulted conservatively to 'storage'."
                ),
            )
        )
        cls_res = classify_room_label(
            raw_label, tmpl_std, room_id=rid, tier2_fallback=tier2_fallback
        )

    if cls_res.flag is not None and effective_texts:
        room_flags_by_id[rid].append(cls_res.flag)

    is_locked = bool(effective_texts) and cls_res.confidence >= 0.75
    rt = tmpl_std.rooms[cls_res.normalized_type]
    poly, poly_pts = _ensure_valid_rounded_polygon(poly)
    used_wall_poly = any(f.code == "ROOMS_POLYGONIZED_FROM_WALLS" for f in flags)
    det_conf = score_room_detection_confidence(
        poly,
        has_matched_text_label=is_locked,
        from_explicit_room_layer=not used_wall_poly,
        from_pdf_vector=False,
    )
    return (
        Room(
            id=rid,
            raw_label=cls_res.cleaned_label or raw_label,
            normalized_type=cls_res.normalized_type,
            polygon_mm=poly_pts,
            area_m2=round(float(poly.area) / 1_000_000.0, 4),
            is_wet_room=rt.is_wet_room,
            is_outdoor=rt.is_outdoor,
            ambient_temp_c=(
                std.eac_rules.ambient_defaults_c.roof_outdoor_c if rt.is_outdoor else None
            ),
            fixtures=[],
            detection_confidence=det_conf,
        ),
        is_locked,
    )


def _ensure_valid_rounded_polygon(poly: Polygon) -> tuple[Polygon, list[Point2D]]:
    """Repair invalid CAD polygons both before and after 2-decimal millimetre rounding."""

    def _pick_largest(geom: object, fallback: Polygon) -> Polygon:
        if isinstance(geom, Polygon) and not geom.is_empty and geom.area > 0.0:
            return geom
        if isinstance(geom, MultiPolygon):
            parts = [g for g in geom.geoms if isinstance(g, Polygon) and g.area > 0.0]
            if parts:
                return max(parts, key=lambda g: g.area)
        if hasattr(geom, "geoms"):
            parts = [g for g in geom.geoms if isinstance(g, Polygon) and g.area > 0.0]
            if parts:
                return max(parts, key=lambda g: g.area)
        return fallback

    if not poly.is_valid:
        poly = _pick_largest(make_valid(poly), poly)
    ring_coords = list(poly.exterior.coords)[:-1]
    poly_pts = [Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in ring_coords]
    if len(poly_pts) >= 3:
        rounded = Polygon([(p.x_mm, p.y_mm) for p in poly_pts])
        if not rounded.is_valid:
            repaired = _pick_largest(make_valid(rounded), rounded)
            simplified = repaired.simplify(1.0, preserve_topology=True)
            if isinstance(simplified, Polygon) and simplified.is_valid and simplified.area > 0.0:
                repaired = simplified
            r_coords = list(repaired.exterior.coords)[:-1]
            r_pts = [Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in r_coords]
            if len(r_pts) >= 3 and Polygon([(p.x_mm, p.y_mm) for p in r_pts]).is_valid:
                return repaired, r_pts
    return poly, poly_pts


def _is_titleblock_or_void_cell(
    poly: Polygon,
    inside_texts: list[str],
    std: StandardsBundle,
) -> bool:
    """Return True if a CAD cell is a pure titleblock box or a non-habitable void (O.T.S./VOID)."""
    if not inside_texts:
        return False
    if all(
        is_non_habitable_void_label(t) or is_architectural_note_or_titleblock(t)
        for t in inside_texts
    ):
        if any(is_non_habitable_void_label(t) for t in inside_texts):
            return True
        if (poly.area / 1_000_000.0) <= 12.0 and any(
            any(
                kw in t.lower()
                for kw in (
                    "designer",
                    "college",
                    "foundation",
                    "project title",
                    "sheet no",
                    "checked by",
                    "drawn by",
                    "date:",
                )
            )
            for t in inside_texts
        ):
            return True
    # Also exclude a compact box whose ONLY non-note text is a pure void label
    non_notes = [t for t in inside_texts if not is_architectural_note_or_titleblock(t)]
    return bool(
        non_notes
        and all(is_non_habitable_void_label(t) for t in non_notes)
        and not any(
            classify_room_label(clean_room_label(t), std.room_templates).confidence >= 0.90
            for t in non_notes
        )
    )


def _merge_contiguous_covered_terrace_bays(
    out_polys: list[Polygon],
    adopted_veranda_indices: list[int],
    candidates: list[Polygon],
    base_footprint: BaseGeometry,
    adopted_union: BaseGeometry,
    wall_lines: list[tuple[Point2D, Point2D]],
    symbol_lines: list[tuple[Point2D, Point2D]] | None,
) -> int:
    """Merge contiguous column-bounded/furnished covered terrace bays into sibling verandas.

    Architects often place one 'COVERED TERRACE' label across a multi-bay colonnaded veranda
    divided by a column-grid line. Distinguishes real covered bays from bare concrete perimeter
    sidewalks by requiring structural wall/column piers on the outer edge (or outdoor furniture),
    solid rectangular proportions (>= 1.5 m clear depth), and shared edges with both the labeled
    veranda (>= 1.4 m) and the main building wall footprint (>= 1.8 m).
    """
    if not adopted_veranda_indices or not candidates:
        return 0

    adopted_index = _make_overlap_index(adopted_union)
    merged_bays = 0
    fp_bound = base_footprint.boundary
    for v_idx in adopted_veranda_indices:
        changed = True
        while changed:
            changed = False
            v_poly = out_polys[v_idx]
            for sib in candidates:
                if not (3_000_000.0 <= sib.area <= 45_000_000.0):
                    continue
                if (sib.area / max(sib.convex_hull.area, 1.0)) < 0.72:
                    continue
                sminx, sminy, smaxx, smaxy = sib.bounds
                if min(smaxx - sminx, smaxy - sminy) < 1500.0:
                    continue
                if _exceeds_overlap_ratio(sib, adopted_index, 0.15):
                    continue
                # Must share a substantial edge with the labeled veranda AND the building envelope
                if float(sib.buffer(180.0).intersection(v_poly.boundary).length) < 1400.0:
                    continue
                if float(sib.buffer(300.0).intersection(fp_bound).length) < 1800.0:
                    continue

                # Structural corroboration: outer A-WALL column/parapet OR outdoor furniture inside
                sib_ext = sib.exterior
                outer_wall_hits = 0
                for p0, p1 in wall_lines:
                    mid = Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
                    if (
                        float(sib_ext.distance(mid)) <= 240.0
                        and float(base_footprint.distance(mid)) > 500.0
                    ):
                        outer_wall_hits += 1
                        if outer_wall_hits >= 2:
                            break
                has_furn = False
                if outer_wall_hits < 2 and symbol_lines:
                    inner = sib.buffer(-180.0)
                    if not inner.is_empty:
                        prep_inner = prep(inner)
                        furn_hits = 0
                        for p0, p1 in symbol_lines:
                            if (
                                sminx <= p0.x_mm <= smaxx
                                and sminy <= p0.y_mm <= smaxy
                                and prep_inner.contains(
                                    Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
                                )
                            ):
                                furn_hits += 1
                                if furn_hits >= 8:
                                    has_furn = True
                                    break
                if outer_wall_hits < 2 and not has_furn:
                    continue

                raw_u = unary_union([v_poly, sib])
                if not isinstance(raw_u, Polygon):
                    closed_u = raw_u.buffer(120.0, join_style="mitre").buffer(
                        -120.0, join_style="mitre"
                    )
                    if isinstance(closed_u, Polygon) and closed_u.is_valid:
                        raw_u = closed_u
                if isinstance(raw_u, Polygon) and raw_u.is_valid:
                    out_polys[v_idx] = raw_u
                    adopted_index.add(sib)
                    merged_bays += 1
                    changed = True
                    break
    return merged_bays


_OVERLAP_EXTRAS_TREE_THRESHOLD = 64


def _bboxes_may_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    """Return True if two 2D bounding boxes overlap (conservative True on NaN coords)."""
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


@dataclass(slots=True)
class _IncrementalOverlapIndex:
    """Immutable base geometry + incrementally accepted polygons with lazy `STRtree`."""

    base_geom: BaseGeometry
    base_bounds: tuple[float, float, float, float]
    base_prep: PreparedGeometry
    base_has_finite_bounds: bool
    extras: list[Polygon] = field(default_factory=list)
    extra_bounds: list[tuple[float, float, float, float]] = field(default_factory=list)
    _tree: STRtree | None = None
    _tree_size: int = 0

    def add(self, poly: Polygon) -> None:
        self.extras.append(poly)
        self.extra_bounds.append(poly.bounds)

    def query_extra_indices(self, cand: Polygon) -> list[int] | range:
        total = len(self.extras)
        if total <= _OVERLAP_EXTRAS_TREE_THRESHOLD:
            return range(total)
        if self._tree is None or (total - self._tree_size) >= max(16, self._tree_size // 2):
            self._tree = STRtree(self.extras)
            self._tree_size = total
        hits = [int(k) for k in self._tree.query(cand)]
        if self._tree_size < total:
            hits.extend(range(self._tree_size, total))
        hits.sort()
        return hits


def _make_overlap_index(base_geom: BaseGeometry) -> _IncrementalOverlapIndex:
    bounds = base_geom.bounds
    is_finite = len(bounds) == 4 and all(math.isfinite(v) for v in bounds)
    safe_bounds = bounds if is_finite else (0.0, 0.0, 0.0, 0.0)
    return _IncrementalOverlapIndex(
        base_geom=base_geom,
        base_bounds=safe_bounds,
        base_prep=prep(base_geom),
        base_has_finite_bounds=is_finite,
    )


def _exceeds_overlap_ratio(
    cand: Polygon,
    index: _IncrementalOverlapIndex,
    min_ratio: float,
) -> bool:
    """Return True iff `intersection(cand, union(base, extras)).area / max(area, 1) >= min_ratio`.

    Uses exact local `unary_union(hits)` when `>= 2` polygons intersect `cand` and fast
    upper/lower bounds are inconclusive — preventing double-counting when extras overlap.
    """
    if min_ratio <= 0.0:
        return True
    if cand.is_empty:
        return False
    denom = max(float(cand.area), 1.0)
    cb = cand.bounds
    cb_finite = len(cb) == 4 and all(math.isfinite(v) for v in cb)

    hits: list[BaseGeometry] = []
    if (
        not index.base_geom.is_empty
        and (
            not cb_finite
            or not index.base_has_finite_bounds
            or _bboxes_may_overlap(cb, index.base_bounds)
        )
        and index.base_prep.intersects(cand)
    ):
        hits.append(index.base_geom)

    for idx in index.query_extra_indices(cand):
        ep = index.extras[idx]
        if ep.is_empty:
            continue
        eb = index.extra_bounds[idx]
        if cb_finite and len(eb) == 4 and not _bboxes_may_overlap(cb, eb):
            continue
        if cand.intersects(ep):
            hits.append(ep)

    if not hits:
        return False
    if len(hits) == 1:
        return (float(cand.intersection(hits[0]).area) / denom) >= min_ratio

    return (float(cand.intersection(unary_union(hits)).area) / denom) >= min_ratio


def _augment_labeled_attached_spaces(
    room_raw_polys: list[Polygon],
    *,
    wall_lines: list[tuple[Point2D, Point2D]],
    extra_structural_lines: list[tuple[Point2D, Point2D]],
    door_arcs: list[tuple[Point2D, float, float, float]],
    window_lines: list[tuple[Point2D, Point2D]],
    door_leaves: list[tuple[Point2D, Point2D]],
    opening_support_lines: list[tuple[Point2D, Point2D]],
    text_labels: list[tuple[str, Point, str]],
    std: StandardsBundle,
    flags: list[ReviewFlag],
    symbol_lines: list[tuple[Point2D, Point2D]] | None = None,
    cleaned_extra_out: list[list[tuple[Point2D, Point2D]]] | None = None,
) -> list[Polygon]:
    """Recover architect-labeled semi-open/exterior spaces bounded on non-wall slab/railing layers.

    Covered verandas, terraces, balconies, porches, and semi-outdoor laundry zones are typically
    bounded by masonry walls on 1-2 sides and slab-edge/railing lines on unmatched CAD layers
    (e.g. `A-FLOR`, `SLAB`, `TERRACE`, `inne_gulv`). This Stage-2 pass ONLY runs when at least one
    high-confidence room label sits outside all Stage-1 wall-enclosed rooms, adopts attached
    polygons enclosing unclaimed room labels, and completes contiguous column-bounded terrace bays.
    """
    if not room_raw_polys or not extra_structural_lines or not text_labels:
        return room_raw_polys

    tmpl_std = std.room_templates
    unclaimed_labels: list[tuple[str, Point, RoomType]] = []
    for raw_t, pt, _lay in text_labels:
        if is_architectural_note_or_titleblock(raw_t) or is_non_habitable_void_label(raw_t):
            continue
        cleaned = clean_room_label(raw_t)
        if not cleaned or normalize_label(cleaned) in _EXACT_STAIR_DIRECTION_SIGNS:
            continue
        if any(p.contains(pt) or p.touches(pt) for p in room_raw_polys):
            continue
        cls = classify_room_label(cleaned, tmpl_std)
        if cls.confidence >= 0.90:
            unclaimed_labels.append((cleaned, pt, cls.normalized_type))

    if not unclaimed_labels:
        return room_raw_polys

    cleaned_extra = strip_interior_pergola_rafters(
        strip_sheet_frame_and_titleblock_lines(extra_structural_lines, text_labels)
    )
    if cleaned_extra_out is not None:
        cleaned_extra_out.append(cleaned_extra)
    if not cleaned_extra:
        return room_raw_polys

    seg_lines: list[LineString] = []
    for src in (wall_lines, cleaned_extra, window_lines, door_leaves):
        for p0, p1 in src:
            if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 10.0:
                seg_lines.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
    for center, radius, start_ang, end_ang in door_arcs:
        for ang in (start_ang, end_ang):
            rad = math.radians(ang)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            seg_lines.append(
                LineString(
                    [
                        (center.x_mm - 160.0 * cos_a, center.y_mm - 160.0 * sin_a),
                        (
                            center.x_mm + (radius + 160.0) * cos_a,
                            center.y_mm + (radius + 160.0) * sin_a,
                        ),
                    ]
                )
            )
    if len(wall_lines) >= 12 and len(seg_lines) <= 2600:
        seg_lines.extend(
            bridge_architectural_openings(wall_lines, support_lines=opening_support_lines)
        )

    if len(seg_lines) > 2400:
        seg_lines = _dedup_dense_lines(seg_lines, max_lines=2400)

    try:
        merged_l = unary_union(seg_lines)
        if len(seg_lines) > 950:
            noded_l = unary_union(set_precision(merged_l, 25.0))
        else:
            snap_tol = 65.0 if len(seg_lines) > 450 else 80.0
            noded_l = unary_union(snap(merged_l, merged_l, snap_tol))
    except GEOSException:
        noded_l = unary_union([set_precision(ln, 25.0) for ln in seg_lines])

    stage2_raw = [
        p
        for p in polygonize(noded_l)
        if isinstance(p, Polygon)
        and 1_200_000.0 <= p.area <= 250_000_000.0
        and not _is_wall_cavity_sliver(p)
    ]
    if not stage2_raw:
        return room_raw_polys

    # Subtract Stage-1 interior footprint so attached terraces hug exterior walls cleanly
    existing_union = unary_union(room_raw_polys)
    existing_pad = existing_union.buffer(40.0)
    base_footprint = existing_union
    candidates: list[Polygon] = []
    for cand in stage2_raw:
        if cand.intersects(existing_union):
            ov_ratio = cand.intersection(existing_union).area / max(cand.area, 1.0)
            if ov_ratio >= 0.85:
                continue
            try:
                diff = cand.difference(existing_pad)
            except GEOSException:
                diff = make_valid(cand).difference(make_valid(existing_pad))
            parts = (
                list(diff.geoms)
                if isinstance(diff, MultiPolygon)
                else ([diff] if isinstance(diff, Polygon) else [])
            )
            for part in parts:
                if (
                    isinstance(part, Polygon)
                    and part.is_valid
                    and 1_200_000.0 <= part.area <= 250_000_000.0
                    and not _is_wall_cavity_sliver(part)
                ):
                    candidates.append(part)
        else:
            candidates.append(cand)

    if not candidates:
        return room_raw_polys

    out_polys = list(room_raw_polys)
    adopted_index = _make_overlap_index(existing_union)
    added_names: list[str] = []
    adopted_veranda_indices: list[int] = []
    # Prefer tighter, more specific labeled enclosures first
    candidates.sort(key=lambda p: p.area)
    for cand in candidates:
        if cand.distance(base_footprint) > 600.0:
            continue
        matched = [
            (lbl, rtype)
            for lbl, pt, rtype in unclaimed_labels
            if cand.contains(pt) or cand.touches(pt)
        ]
        if not matched:
            continue
        if _exceeds_overlap_ratio(cand, adopted_index, 0.20):
            continue
        out_polys.append(cand)
        adopted_index.add(cand)
        added_names.append(matched[0][0])
        if matched[0][1] == RoomType.VERANDA:
            adopted_veranda_indices.append(len(out_polys) - 1)

    merged_bays = 0
    if adopted_veranda_indices:
        adopted_union = (
            unary_union([existing_union, *adopted_index.extras])
            if adopted_index.extras
            else existing_union
        )
        merged_bays = _merge_contiguous_covered_terrace_bays(
            out_polys,
            adopted_veranda_indices,
            candidates,
            base_footprint,
            adopted_union,
            wall_lines,
            symbol_lines,
        )

    if added_names:
        bay_note = f" (+ {merged_bays} contiguous bay(s))" if merged_bays else ""
        flags.append(
            ReviewFlag(
                code="ROOMS_AUGMENTED_LABELED_EXTERIOR_SPACES",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Recovered {len(added_names)} architect-labeled attached/semi-open space(s)"
                    f"{bay_note} from non-wall floor/slab boundaries"
                    f" ({', '.join(added_names[:6])})."
                ),
            )
        )
    return out_polys


def _classify_polygons_with_stairs(
    room_raw_polys: list[Polygon],
    *,
    stair_poly_refs: list[Polygon],
    landing_poly_refs: list[Polygon] | None = None,
    text_labels: list[tuple[str, Point, str]],
    leader_arrows: list[tuple[Point, Point]],
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    flags: list[ReviewFlag],
) -> tuple[list[Room], list[tuple[str, Polygon]], dict[str, list[ReviewFlag]], set[str]]:
    """Sort polygons deterministically, attach leader/inside texts, and classify with stair lock."""
    room_raw_polys.sort(key=lambda p: (-round(p.centroid.y, 1), round(p.centroid.x, 1)))
    leader_texts_by_room_idx = _resolve_leader_and_near_room_texts(
        room_raw_polys, text_labels, leader_arrows, std
    )

    rooms: list[Room] = []
    room_poly_pairs: list[tuple[str, Polygon]] = []
    room_flags_by_id: dict[str, list[ReviewFlag]] = defaultdict(list)
    locked_room_ids: set[str] = set()

    for idx, poly in enumerate(room_raw_polys, start=1):
        rid = f"R{idx}"
        room_poly_pairs.append((rid, poly))
        is_geom_stair = any(
            poly.equals(sp)
            or (
                poly.intersects(sp)
                and poly.intersection(sp).area >= min(poly.area, sp.area) * 0.70
                and poly.area <= 28_000_000.0
            )
            for sp in stair_poly_refs
        )
        is_carved_landing = (not is_geom_stair) and any(
            poly.equals(lp)
            or (
                poly.intersects(lp) and poly.intersection(lp).area >= min(poly.area, lp.area) * 0.85
            )
            for lp in (landing_poly_refs or ())
        )
        inside_texts = [
            t
            for t, pt, _ in text_labels
            if (poly.contains(pt) or poly.touches(pt))
            and not (
                not is_geom_stair
                and stair_poly_refs
                and normalize_label(clean_room_label(t)) in _EXACT_STAIR_DIRECTION_SIGNS
                and any(sp.distance(pt) <= 1200.0 for sp in stair_poly_refs)
            )
        ]
        valid_inside = [t for t in inside_texts if not is_architectural_note_or_titleblock(t)]
        if not valid_inside and leader_texts_by_room_idx.get(idx - 1):
            inside_texts = list(leader_texts_by_room_idx[idx - 1])
            valid_inside = [t for t in inside_texts if not is_architectural_note_or_titleblock(t)]
        if is_geom_stair and not valid_inside:
            inside_texts = ["Stairwell"]
        elif is_carved_landing and not valid_inside:
            inside_texts = ["Corridor / Hall"]
        room_obj, is_locked = _classify_single_room_polygon(
            idx, rid, poly, inside_texts, std, tier2_fallback, flags, room_flags_by_id
        )
        if is_geom_stair and room_obj.normalized_type != RoomType.STAIRWELL:
            has_stair_text = any(
                classify_room_label(clean_room_label(t), std.room_templates).normalized_type
                == RoomType.STAIRWELL
                for t in valid_inside
            )
            if (not is_locked) or has_stair_text or room_obj.normalized_type == RoomType.STORAGE:
                rt_st = std.room_templates.rooms[RoomType.STAIRWELL]
                room_obj.normalized_type = RoomType.STAIRWELL
                room_obj.raw_label = "Stairwell"
                room_obj.is_wet_room = rt_st.is_wet_room
                room_obj.is_outdoor = rt_st.is_outdoor
                is_locked = True
        rooms.append(room_obj)
        if is_locked:
            locked_room_ids.add(rid)

    return rooms, room_poly_pairs, room_flags_by_id, locked_room_ids


def _recover_rooms_from_fallback_pools(
    scan: _DxfScanResult,
    primary_walls: list[tuple[Point2D, Point2D]],
    door_arcs: list[tuple[Point2D, float, float, float]],
    all_geom_lines: list[tuple[Point2D, Point2D]],
    flags: list[ReviewFlag],
) -> tuple[list[Polygon], list[tuple[Point2D, Point2D]]]:
    """Multi-tier structural fallback when primary wall_lines yield 0 closed rooms.

    Handles real-world CAD cases where:
      1. A stray false-positive wall layer or single Layer-0 border blocked custom architect layers.
      2. Exterior walls live on A-WALL while partitions/columns live on custom layers or Layer 0.
      3. The entire floorplan lives inside an AutoCAD INSERT block / bound XREF.
      4. Wide sliding patio doors / double archways (>1.16 m) leak all rooms on standard passes.
    """
    pools: list[tuple[str, list[tuple[Point2D, Point2D]]]] = []
    if primary_walls and scan.unmatched_lines:
        pools.append(("wall + custom architectural layers", primary_walls + scan.unmatched_lines))
    if len(scan.unmatched_lines) >= 4:
        pools.append(("custom architectural layers", list(scan.unmatched_lines)))
    combined_nonblock = primary_walls + scan.unmatched_lines + scan.layer0_lines
    if len(combined_nonblock) > len(primary_walls) and len(combined_nonblock) >= 4:
        pools.append(("combined wall, custom & layer-0 lines", combined_nonblock))
    if scan.block_structural_lines:
        if combined_nonblock:
            pools.append(
                (
                    "combined modelspace & INSERT block walls",
                    combined_nonblock + scan.block_structural_lines,
                )
            )
        pools.append(("INSERT block / bound XREF geometry", list(scan.block_structural_lines)))

    for desc, raw_pool in pools:
        clean_pool = strip_sheet_frame_and_titleblock_lines(raw_pool, scan.text_labels)
        candidates_to_try: list[list[tuple[Point2D, Point2D]]] = []
        if len(clean_pool) >= 80:
            paired = extract_parallel_double_wall_lines(clean_pool)
            if len(paired) >= 16:
                candidates_to_try.append(paired)
        candidates_to_try.append(clean_pool)

        for cand_walls in candidates_to_try:
            polys = _polygonize_rooms_from_walls(
                cand_walls,
                door_arcs,
                scan.window_lines,
                door_leaves=scan.door_leaves,
                flags=flags,
                all_lines=all_geom_lines + cand_walls,
                opening_support_lines=scan.opening_support_lines,
                text_labels=scan.text_labels,
            )
            if polys:
                flags.append(
                    ReviewFlag(
                        code="ROOMS_RECOVERED_FROM_FALLBACK_LAYERS",
                        severity=ReviewSeverity.WARNING,
                        category="geometry",
                        message=(
                            f"Primary wall layer yielded 0 closed rooms; automatically recovered "
                            f"{len(polys)} room polygon(s) from {desc}. Verify room boundaries "
                            "or adjust Layer Mapping if needed."
                        ),
                    )
                )
                return polys, cand_walls

    # Last-resort wide-opening morphological cavity recovery (<=1.56 m thresholds / archways)
    mega_pool = (
        primary_walls
        + scan.unmatched_lines
        + scan.layer0_lines
        + scan.block_structural_lines
        + scan.window_lines
        + scan.door_leaves
        + scan.opening_support_lines
    )
    if len(mega_pool) >= 8:
        clean_mega = strip_sheet_frame_and_titleblock_lines(mega_pool, scan.text_labels)
        seg_lines = [
            LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
            for p0, p1 in clean_mega
            if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 10.0
        ]
        if len(seg_lines) > 2400:
            seg_lines = _dedup_dense_lines(seg_lines, max_lines=2400)
        wide_cavs = [
            p
            for p in _extract_wall_cavities(seg_lines, buffer_mm=780.0, subtract_thin_mm=80.0)
            if not _is_wall_cavity_sliver(p)
        ]
        if wide_cavs:
            filtered = filter_non_room_polygons(
                wide_cavs,
                all_lines=all_geom_lines + clean_mega,
                text_labels=scan.text_labels,
            )
            if filtered:
                flags.append(
                    ReviewFlag(
                        code="ROOMS_RECOVERED_WIDE_OPENING_FALLBACK",
                        severity=ReviewSeverity.WARNING,
                        category="geometry",
                        message=(
                            f"Recovered {len(filtered)} enclosed room polygon(s) using wide-"
                            "opening threshold bridging (<=1.56 m) across all structural layers. "
                            "Verify room boundaries."
                        ),
                    )
                )
                return filtered, clean_mega

    return [], primary_walls


def _build_and_classify_rooms(
    scan: _DxfScanResult,
    dxf_path: Path,
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    flags: list[ReviewFlag],
    *,
    xref_names: list[str] | None = None,
    top_layer_summary: str = "",
) -> tuple[list[Room], list[tuple[str, Polygon]], dict[str, list[ReviewFlag]], set[str]]:
    """Pass 2: polygonize walls if needed, filter outer shells/voids & classify room labels."""
    room_raw_polys = scan.room_raw_polys
    wall_lines = scan.wall_lines
    layer0_lines = scan.layer0_lines
    unmatched_lines = scan.unmatched_lines
    door_arcs = scan.door_arcs
    fallback_door_arcs = scan.fallback_door_arcs
    door_leaves = scan.door_leaves
    window_lines = scan.window_lines
    text_labels = scan.text_labels
    leader_arrows = scan.leader_arrows

    unfiltered_fallback_lines: list[tuple[Point2D, Point2D]] = []
    if not room_raw_polys and not wall_lines and (layer0_lines or unmatched_lines):
        # Prefer custom architectural layers if layer '0' only contains a handful of border strokes
        if unmatched_lines and len(layer0_lines) < 12 <= len(unmatched_lines):
            src_lines = unmatched_lines
            src_desc = "unmatched structural CAD layer(s)"
        elif layer0_lines:
            src_lines = layer0_lines
            src_desc = "default layer '0'"
        else:
            src_lines = unmatched_lines
            src_desc = "unmatched structural CAD layer(s)"
        if len(src_lines) >= 80:
            paired_walls = extract_parallel_double_wall_lines(src_lines)
            if len(paired_walls) >= 16:
                wall_lines = paired_walls
                unfiltered_fallback_lines = src_lines
            else:
                wall_lines = src_lines
        else:
            wall_lines = src_lines
        flags.append(
            ReviewFlag(
                code="WALLS_INFERRED_FROM_LAYER_0",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"No dedicated wall or room layer found; inferred {len(wall_lines)} wall "
                    f"segment(s) from {src_desc}. Verify room geometry or supply "
                    "DxfLayerMapping."
                ),
            )
        )

    if not door_arcs and fallback_door_arcs:
        door_arcs = fallback_door_arcs

    if not room_raw_polys and wall_lines:
        wall_lines = strip_sheet_frame_and_titleblock_lines(wall_lines, text_labels)
    if unfiltered_fallback_lines:
        unfiltered_fallback_lines = strip_sheet_frame_and_titleblock_lines(
            unfiltered_fallback_lines, text_labels
        )
    all_geom_lines = list(scan.symbol_lines) + list(wall_lines)
    derived_from_walls = False
    if not room_raw_polys and wall_lines:
        derived_from_walls = True
        room_raw_polys = _polygonize_rooms_from_walls(
            wall_lines,
            door_arcs,
            window_lines,
            door_leaves=door_leaves,
            flags=flags,
            all_lines=all_geom_lines,
            opening_support_lines=scan.opening_support_lines,
            text_labels=text_labels,
        )
        # If double-wall pairing stripped single-line interior partitions / windows and left
        # zero or very few rooms, retry with all unfiltered structural segments (bounded <=600).
        if unfiltered_fallback_lines and (
            not room_raw_polys
            or (len(room_raw_polys) <= 3 and len(unfiltered_fallback_lines) <= 600)
        ):
            alt_polys = _polygonize_rooms_from_walls(
                unfiltered_fallback_lines,
                door_arcs,
                window_lines,
                door_leaves=door_leaves,
                flags=flags,
                all_lines=all_geom_lines,
                opening_support_lines=scan.opening_support_lines,
                text_labels=text_labels,
            )
            if len(alt_polys) > len(room_raw_polys) and (
                not room_raw_polys
                or sum(p.area for p in alt_polys) >= sum(p.area for p in room_raw_polys)
            ):
                room_raw_polys = alt_polys
                wall_lines = unfiltered_fallback_lines
        if room_raw_polys:
            flags.append(
                ReviewFlag(
                    code="ROOMS_POLYGONIZED_FROM_WALLS",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"No closed room polylines found; automatically derived "
                        f"{len(room_raw_polys)} room polygon(s) from wall/door geometry. "
                        "Verify room boundaries."
                    ),
                )
            )
            # Stage 2: recover labeled covered verandas/terraces/porches bounded on non-wall layers
            if unmatched_lines or layer0_lines:
                cleaned_out: list[list[tuple[Point2D, Point2D]]] | None = (
                    [] if not layer0_lines else None
                )
                room_raw_polys = _augment_labeled_attached_spaces(
                    room_raw_polys,
                    wall_lines=wall_lines,
                    extra_structural_lines=list(unmatched_lines) + list(layer0_lines),
                    door_arcs=door_arcs,
                    window_lines=window_lines,
                    door_leaves=door_leaves,
                    opening_support_lines=scan.opening_support_lines,
                    text_labels=text_labels,
                    std=std,
                    flags=flags,
                    symbol_lines=scan.symbol_lines,
                    cleaned_extra_out=cleaned_out,
                )
                if cleaned_out:
                    scan._cached_cleaned_unmatched = (
                        len(unmatched_lines),
                        len(text_labels),
                        cleaned_out[0],
                    )
    elif room_raw_polys and wall_lines:
        wall_derived = _polygonize_rooms_from_walls(
            wall_lines,
            door_arcs,
            window_lines,
            door_leaves=door_leaves,
            flags=flags,
            all_lines=all_geom_lines,
            opening_support_lines=scan.opening_support_lines,
            text_labels=text_labels,
        )
        added_hybrid = 0
        if wall_derived:
            hybrid_index = _make_overlap_index(unary_union(room_raw_polys))
            for cand in wall_derived:
                if cand.area < 1_000_000.0:
                    continue
                if _exceeds_overlap_ratio(cand, hybrid_index, 0.25):
                    continue
                room_raw_polys.append(cand)
                hybrid_index.add(cand)
                added_hybrid += 1
        if added_hybrid > 0:
            flags.append(
                ReviewFlag(
                    code="ROOMS_HYBRID_AUGMENTED_FROM_WALLS",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"Augmented {len(room_raw_polys) - added_hybrid} explicit room "
                        f"polyline(s) with {added_hybrid} additional wall-enclosed room(s) "
                        "lacking A-ROOM outlines."
                    ),
                )
            )

    # Multi-tier fallback recovery when primary pass yielded 0 rooms (stray wall/layer-0 lines,
    # INSERT block / bound XREF floorplans, or wide unglazed openings)
    if not room_raw_polys:
        derived_from_walls = True
        room_raw_polys, wall_lines = _recover_rooms_from_fallback_pools(
            scan, wall_lines, door_arcs, all_geom_lines, flags
        )
        if room_raw_polys:
            scan.wall_lines = wall_lines
            all_geom_lines = list(scan.symbol_lines) + list(wall_lines)

    if len(room_raw_polys) >= 3:
        room_raw_polys = filter_non_room_polygons(
            room_raw_polys,
            all_lines=all_geom_lines if derived_from_walls else None,
            text_labels=text_labels if derived_from_walls else None,
        )

    if not room_raw_polys:
        total_segs = (
            len(wall_lines)
            + len(unmatched_lines)
            + len(layer0_lines)
            + len(scan.block_structural_lines)
        )
        if xref_names and total_segs < 16:
            raise ValueError(
                f"No closed room polygons (>= 0.5 m²) or polygonizable wall loops found in "
                f"DXF '{dxf_path}': drawing references external XREF(s) "
                f"({', '.join(xref_names[:4])}) with only {total_segs} embedded line(s). "
                "In AutoCAD run XREF -> Bind -> Insert, save as R2018 ASCII .dxf, and re-upload."
            )
        layer_hint = f"; top layers: {top_layer_summary}" if top_layer_summary else ""
        raise ValueError(
            f"No closed room polygons (>= 0.5 m²) or polygonizable wall loops found in "
            f"DXF '{dxf_path}' (inspected {total_segs} segment(s), scale={scan.scale:g} mm/unit"
            f"{layer_hint}). Open Layer Mapping above to assign your Wall & Window layers "
            "(or use DxfLayerMapping)."
        )

    # Split merged multi-label polygons (e.g. open doorways joining BEDROOM + TOILET + DINING)
    room_raw_polys = _split_merged_multi_label_polygons(
        room_raw_polys,
        text_labels,
        std,
        flags,
        guide_lines=list(wall_lines) + list(scan.opening_support_lines),
    )

    # Re-prune any split yard/frame wrappers created by orthogonal cuts across exterior plot yards
    if derived_from_walls and len(room_raw_polys) >= 3:
        room_raw_polys = filter_non_room_polygons(
            room_raw_polys, all_lines=all_geom_lines, text_labels=text_labels
        )

    # Exclude non-habitable voids (O.T.S./OPEN TO BELOW) and titleblock cells when real rooms exist
    non_void_polys = [
        p
        for p in room_raw_polys
        if not _is_titleblock_or_void_cell(
            p, [t for t, pt, _ in text_labels if p.contains(pt) or p.touches(pt)], std
        )
    ]
    if non_void_polys and len(non_void_polys) < len(room_raw_polys):
        excluded_n = len(room_raw_polys) - len(non_void_polys)
        room_raw_polys = non_void_polys
        flags.append(
            ReviewFlag(
                code="DXF_VOIDS_AND_TITLEBLOCKS_EXCLUDED",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Excluded {excluded_n} non-habitable void / O.T.S. / titleblock cell(s) "
                    "from electrical room scheduling."
                ),
                requires_etek_signoff=False,
            )
        )

    # First-class staircase detection: lock stairwell rooms, carve open stairs out of blobs & add
    # unwalled stair flights when stair geometry is present (preserving explicit A-ROOM plans).
    stair_poly_refs: list[Polygon] = []
    landing_poly_refs: list[Polygon] = []
    if derived_from_walls or scan.stair_lines:
        stair_res = integrate_detected_stairwells(
            room_raw_polys,
            stair_layer_lines=scan.stair_lines,
            all_lines=all_geom_lines if derived_from_walls else None,
            wall_lines=wall_lines,
        )
        if stair_res.locked_room_indices or stair_res.new_stair_polys:
            room_raw_polys = list(stair_res.updated_room_polys)
            for s_idx in stair_res.locked_room_indices:
                stair_poly_refs.append(room_raw_polys[s_idx])
            for l_idx in stair_res.carved_landing_indices:
                if 0 <= l_idx < len(room_raw_polys):
                    landing_poly_refs.append(room_raw_polys[l_idx])
            for new_sp in stair_res.new_stair_polys:
                room_raw_polys.append(new_sp)
                stair_poly_refs.append(new_sp)
            flags.append(
                ReviewFlag(
                    code="STAIRWELLS_DETECTED_FROM_GEOMETRY",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"Detected {len(stair_poly_refs)} architectural staircase(s) from "
                        "stair-layer/tread geometry."
                    ),
                    requires_etek_signoff=False,
                )
            )

    rooms, room_poly_pairs, room_flags_by_id, locked_room_ids = _classify_polygons_with_stairs(
        room_raw_polys,
        stair_poly_refs=stair_poly_refs,
        landing_poly_refs=landing_poly_refs,
        text_labels=text_labels,
        leader_arrows=leader_arrows,
        std=std,
        tier2_fallback=tier2_fallback,
        flags=flags,
    )

    used_layer0_fallback = any(f.code == "WALLS_INFERRED_FROM_LAYER_0" for f in flags)
    unlabelled_count = sum(1 for r in rooms if r.raw_label.startswith("Unnamed Room"))
    if (
        used_layer0_fallback
        and len(rooms) > 40
        and unlabelled_count == len(rooms)
        and not text_labels
    ):
        raise ValueError(
            f"Input DXF '{dxf_path.name}' appears to be an unlayered raw vector/PDF export "
            f"({len(rooms)} unlabelled cells on layer '0' and 0 readable DXF room text labels). "
            "Export a native layered AutoCAD/BIM DXF/DWG with TEXT/MTEXT room labels (e.g. "
            "A-WALL, A-ROOM, A-DOOR) or supply DxfLayerMapping."
        )

    scan.room_raw_polys = room_raw_polys
    scan.wall_lines = wall_lines
    scan.door_arcs = door_arcs
    return rooms, room_poly_pairs, room_flags_by_id, locked_room_ids


def _attach_fixtures_and_furniture(
    scan: _DxfScanResult,
    rooms: list[Room],
    rooms_by_id: dict[str, Room],
    room_poly_pairs: list[tuple[str, Polygon]],
    flags: list[ReviewFlag],
) -> None:
    """Pass 3: attach sanitary fixtures (with wet-room life-safety promotion) and furniture."""
    fixture_polys = scan.fixture_polys
    fixture_texts = scan.fixture_texts
    furniture_polys = scan.furniture_polys
    room_index = _RoomSpatialIndex(room_poly_pairs) if (fixture_polys or furniture_polys) else None
    # Attach plumbing fixtures (using block-name hint or nearby text label)
    for f_idx, (fpoly, f_hint) in enumerate(fixture_polys, start=1):
        target_rid = _find_containing_room(
            fpoly.centroid, room_poly_pairs, max_fallback_dist_mm=500.0, room_index=room_index
        )
        if target_rid is None:
            continue
        room_obj = rooms_by_id[target_rid]
        matched_label: str | None = f_hint
        if not matched_label:
            for ftxt, fpt in fixture_texts:
                if fpoly.contains(fpt) or fpoly.distance(fpt) < 400.0:
                    matched_label = ftxt
                    break
        ftype = _classify_fixture_type(matched_label, fpoly, room_obj.is_wet_room)
        fcoords = list(fpoly.exterior.coords)[:-1]
        fixt = PlumbingFixture(
            id=f"FIXT-{f_idx}",
            room_id=target_rid,
            fixture_type=ftype,
            polygon_mm=[
                Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in fcoords
            ],
        )
        room_obj.fixtures.append(fixt)
        if ftype in ("bathtub", "shower_tray") and not room_obj.is_wet_room:
            room_obj.is_wet_room = True

    # P0 Life-Safety Promotion: unlabelled rooms containing bathtub/shower/WC MUST NOT stay STORAGE!
    for room_obj in rooms:
        if (
            room_obj.normalized_type == RoomType.STORAGE
            and room_obj.raw_label.startswith("Unnamed Room")
            and room_obj.fixtures
        ):
            ftypes = {str(fx.fixture_type) for fx in room_obj.fixtures}
            promoted_type: RoomType | None = None
            promoted_lbl: str | None = None
            if "bathtub" in ftypes or "shower_tray" in ftypes:
                promoted_type = RoomType.BATHROOM
                promoted_lbl = "Bathroom (inferred)"
            elif "wc" in ftypes:
                promoted_type = RoomType.WC
                promoted_lbl = "WC (inferred)"
            if promoted_type is not None and promoted_lbl is not None:
                room_obj.normalized_type = promoted_type
                room_obj.is_wet_room = True
                room_obj.raw_label = promoted_lbl
                flags[:] = [
                    f
                    for f in flags
                    if not (f.code == "ROOM_LABEL_MISSING" and f"Room {room_obj.id} " in f.message)
                ]
                flags.append(
                    ReviewFlag(
                        code="WET_ROOM_INFERRED_FROM_FIXTURES",
                        severity=ReviewSeverity.INFO,
                        category="bs7671",
                        message=(
                            f"Unlabelled room {room_obj.id} ({room_obj.area_m2:.2f} m²) contains "
                            f"sanitary fixtures ({', '.join(sorted(ftypes))}); automatically "
                            f"promoted to '{promoted_type.value}' with full BS 7671 Sec. 701 "
                            "wet-zone safety rules."
                        ),
                    )
                )

    # Attach detected furniture/joinery items for furniture-aware electrical placement
    for furn_idx, (furn_poly, furn_kind) in enumerate(furniture_polys, start=1):
        target_rid = _find_containing_room(
            furn_poly.centroid, room_poly_pairs, max_fallback_dist_mm=300.0, room_index=room_index
        )
        if target_rid is None:
            continue
        room_obj = rooms_by_id[target_rid]
        fc = list(furn_poly.exterior.coords)[:-1]
        if len(fc) < 3:
            continue
        cent = furn_poly.centroid
        room_obj.furniture.append(
            FurnitureItem(
                id=f"FURN-{furn_idx}",
                room_id=target_rid,
                furniture_type=furn_kind,
                polygon_mm=[
                    Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in fc
                ],
                centroid_mm=Point2D(x_mm=round(float(cent.x), 2), y_mm=round(float(cent.y), 2)),
            )
        )


def _build_walls_openings_and_db(
    scan: _DxfScanResult,
    rooms: list[Room],
    room_poly_pairs: list[tuple[str, Polygon]],
    auto_split_db_anchor: DistributionBoardAnchor | None,
    flags: list[ReviewFlag],
) -> tuple[
    list[WallSegment],
    list[DoorOpening],
    list[WindowOpening],
    DistributionBoardAnchor,
]:
    """Pass 4: build exterior/interior walls, doors, windows & resolve/infer DB1 anchor."""
    room_raw_polys = scan.room_raw_polys
    wall_lines = scan.wall_lines
    door_arcs = scan.door_arcs
    door_leaves = scan.door_leaves
    window_lines = scan.window_lines
    db_points = scan.db_points
    # Build WallSegments (exact exterior perimeter via room-union boundary)
    outer_ring = unary_union(room_raw_polys).boundary

    walls: list[WallSegment] = []
    for w_idx, (p0, p1) in enumerate(wall_lines, start=1):
        if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) < 10.0:
            continue
        seg = LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
        is_ext = float(outer_ring.distance(seg.interpolate(0.5, normalized=True))) < 50.0
        walls.append(
            WallSegment(
                id=f"W-{w_idx}",
                start=Point2D(x_mm=round(p0.x_mm, 2), y_mm=round(p0.y_mm, 2)),
                end=Point2D(x_mm=round(p1.x_mm, 2), y_mm=round(p1.y_mm, 2)),
                thickness_mm=250.0 if is_ext else 150.0,
                is_exterior=is_ext,
            )
        )

    room_index = _RoomSpatialIndex(room_poly_pairs) if (door_arcs or window_lines) else None

    # Build DoorOpenings from DXF swing arcs + matching leaf lines
    doors: list[DoorOpening] = []
    for d_idx, (center, radius, start_ang, end_ang) in enumerate(door_arcs, start=1):
        mid_rad = math.radians((start_ang + ((end_ang - start_ang) % 360.0) / 2.0) % 360.0)
        probe = Point(
            center.x_mm + 0.5 * radius * math.cos(mid_rad),
            center.y_mm + 0.5 * radius * math.sin(mid_rad),
        )
        target_rid = (
            _find_containing_room(probe, room_poly_pairs, room_index=room_index) or rooms[0].id
        )

        swing_dir: Literal["cw", "ccw"] = "ccw"
        angle_deg = start_ang % 360.0
        for ls, le in door_leaves:
            if math.hypot(ls.x_mm - center.x_mm, ls.y_mm - center.y_mm) < 25.0:
                leaf_ang = math.degrees(math.atan2(le.y_mm - ls.y_mm, le.x_mm - ls.x_mm)) % 360.0
                if abs(((leaf_ang - start_ang + 180.0) % 360.0) - 180.0) < 15.0:
                    swing_dir = "cw"
                    angle_deg = end_ang % 360.0
                break
            if math.hypot(le.x_mm - center.x_mm, le.y_mm - center.y_mm) < 25.0:
                leaf_ang = math.degrees(math.atan2(ls.y_mm - le.y_mm, ls.x_mm - le.x_mm)) % 360.0
                if abs(((leaf_ang - start_ang + 180.0) % 360.0) - 180.0) < 15.0:
                    swing_dir = "cw"
                    angle_deg = end_ang % 360.0
                break

        doors.append(
            DoorOpening(
                id=f"D-{d_idx}",
                room_id=target_rid,
                hinge=Point2D(x_mm=round(center.x_mm, 2), y_mm=round(center.y_mm, 2)),
                width_mm=round(radius, 2),
                angle_deg=round(angle_deg, 2),
                swing_dir=swing_dir,
            )
        )

    # Promote unlabelled compact circulation hubs (>= 3 doors touching boundary, <= 16 m²)
    poly_by_rid = dict(room_poly_pairs)
    for room_obj in rooms:
        if (
            room_obj.normalized_type == RoomType.STORAGE
            and room_obj.raw_label.startswith("Unnamed Room")
            and not room_obj.is_wet_room
            and not room_obj.is_outdoor
            and room_obj.area_m2 <= 16.0
        ):
            rpoly = poly_by_rid.get(room_obj.id)
            if rpoly is None:
                continue
            touching_doors = sum(
                1
                for d in doors
                if d.room_id == room_obj.id
                or float(rpoly.exterior.distance(Point(d.hinge.x_mm, d.hinge.y_mm))) <= 150.0
            )
            if touching_doors >= 3:
                room_obj.normalized_type = RoomType.CORRIDOR
                has_multi_flr = room_obj.floor and len({r.floor for r in rooms}) >= 2
                flr_tag = f" ({room_obj.floor})" if has_multi_flr else ""
                room_obj.raw_label = f"Corridor / Hall{flr_tag}"
                flags[:] = [
                    f
                    for f in flags
                    if not (f.code == "ROOM_LABEL_MISSING" and f"Room {room_obj.id} " in f.message)
                ]
                flags.append(
                    ReviewFlag(
                        code="CORRIDOR_INFERRED_FROM_DOORS",
                        severity=ReviewSeverity.INFO,
                        category="geometry",
                        message=(
                            f"Unlabelled room {room_obj.id} ({room_obj.area_m2:.2f} m²) serves "
                            f"{touching_doors} doorways; promoted to 'corridor' for 2-way "
                            "circulation switching and DB placement."
                        ),
                    )
                )

    # Build WindowOpenings (explicit A-WIND layer + glazing-corroborated wall-jamb fallback)
    windows: list[WindowOpening] = []
    for win_idx, (p0, p1) in enumerate(window_lines, start=1):
        mid = Point((p0.x_mm + p1.x_mm) / 2.0, (p0.y_mm + p1.y_mm) / 2.0)
        target_rid = (
            _find_containing_room(mid, room_poly_pairs, room_index=room_index) or rooms[0].id
        )
        windows.append(
            WindowOpening(
                id=f"WIN-{win_idx}",
                room_id=target_rid,
                start=Point2D(x_mm=round(p0.x_mm, 2), y_mm=round(p0.y_mm, 2)),
                end=Point2D(x_mm=round(p1.x_mm, 2), y_mm=round(p1.y_mm, 2)),
            )
        )
    if not window_lines and scan.opening_support_lines and wall_lines:
        windows.extend(
            _synthesize_glazing_windows(
                wall_lines=wall_lines,
                opening_support_lines=scan.opening_support_lines,
                rooms=rooms,
                room_poly_pairs=room_poly_pairs,
                doors=doors,
                existing_windows=windows,
            )
        )

    # Distribution Board Anchor
    if auto_split_db_anchor is not None:
        db_anchor = auto_split_db_anchor
    elif db_points:
        db_id = "DB1"
        for label, _ in db_points:
            if label and label != "DB1":
                db_id = label
                break
        db_anchor = DistributionBoardAnchor(
            id=db_id,
            location_mm=Point2D(
                x_mm=round(db_points[0][1].x_mm, 2),
                y_mm=round(db_points[0][1].y_mm, 2),
            ),
        )
    else:
        from cyelec.ingest.plan_splitter import select_accessible_db_location

        host_room, c_pt = select_accessible_db_location(
            rooms, [poly for _rid, poly in room_poly_pairs], db_points, doors=doors
        )
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=c_pt)
        flags.append(
            ReviewFlag(
                code="DB_ANCHOR_INFERRED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"No DB anchor found on layer A-DB; placed DB1 in accessible dry space "
                    f"'{host_room.raw_label}' ({c_pt.x_mm:.0f}, {c_pt.y_mm:.0f} mm) per "
                    "BS 7671 Reg. 132.12. Confirm DB location on plan."
                ),
            )
        )

    return walls, doors, windows, db_anchor


def _synthesize_glazing_windows(
    *,
    wall_lines: list[tuple[Point2D, Point2D]],
    opening_support_lines: list[tuple[Point2D, Point2D]],
    rooms: list[Room],
    room_poly_pairs: list[tuple[str, Polygon]],
    doors: list[DoorOpening],
    existing_windows: list[WindowOpening],
) -> list[WindowOpening]:
    """Synthesize exterior WindowOpenings from glazing-corroborated wall-jamb openings."""
    indoor_pairs = [
        (r.id, poly)
        for r, (_rid, poly) in zip(rooms, room_poly_pairs, strict=True)
        if not r.is_outdoor
    ]
    if not indoor_pairs:
        return []
    indoor_union = unary_union([poly for _, poly in indoor_pairs])
    indoor_bound = indoor_union.boundary
    indoor_core = indoor_union.buffer(-260.0)

    door_pts: list[Point] = []
    for d in doors:
        hx, hy = d.hinge.x_mm, d.hinge.y_mm
        rad = math.radians(d.angle_deg)
        door_pts.append(Point(hx, hy))
        door_pts.append(
            Point(hx + 0.5 * d.width_mm * math.cos(rad), hy + 0.5 * d.width_mm * math.sin(rad))
        )

    exist_win_segs = [
        LineString([(w.start.x_mm, w.start.y_mm), (w.end.x_mm, w.end.y_mm)])
        for w in existing_windows
    ]

    indoor_index = _RoomSpatialIndex(indoor_pairs)
    synthesized: list[WindowOpening] = []
    next_idx = len(existing_windows) + 1
    for p0, p1 in detect_glazing_openings_from_walls(wall_lines, opening_support_lines):
        seg = LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
        mid = seg.interpolate(0.5, normalized=True)
        # Must sit along the exterior perimeter of an indoor room (not an interior wall or yard)
        if float(indoor_bound.distance(mid)) > 280.0:
            continue
        if (not indoor_core.is_empty) and indoor_core.contains(mid):
            continue
        if any(float(seg.distance(dp)) <= 450.0 for dp in door_pts):
            continue
        if any(float(seg.distance(ws)) <= 350.0 for ws in exist_win_segs):
            continue
        target_rid = _find_containing_room(
            mid, indoor_pairs, max_fallback_dist_mm=450.0, room_index=indoor_index
        )
        if target_rid is None:
            continue
        synthesized.append(
            WindowOpening(
                id=f"WIN-{next_idx}",
                room_id=target_rid,
                start=p0,
                end=p1,
            )
        )
        exist_win_segs.append(seg)
        next_idx += 1
    return synthesized


def _attach_vector_wet_fixtures(
    scan: _DxfScanResult,
    rooms: list[Room],
    room_poly_pairs: list[tuple[str, Polygon]],
    doors: list[DoorOpening],
) -> None:
    """Recover bathtub/shower polygons for wet rooms lacking named A-FIXT CAD blocks."""
    if not (scan.symbol_lines or scan.wall_lines):
        return
    poly_by_rid = dict(room_poly_pairs)
    all_lines = list(scan.symbol_lines) + list(scan.wall_lines)
    next_idx = sum(len(r.fixtures) for r in rooms) + 1
    for room in rooms:
        if not room.is_wet_room or room.fixtures:
            continue
        rpoly = poly_by_rid.get(room.id)
        if rpoly is None:
            continue
        door_pts: list[Point] = []
        for d in doors:
            h_pt = Point(d.hinge.x_mm, d.hinge.y_mm)
            if d.room_id == room.id or float(rpoly.exterior.distance(h_pt)) <= 220.0:
                door_pts.append(h_pt)
                mid_ang = math.radians(d.angle_deg + (45.0 if d.swing_dir == "ccw" else -45.0))
                door_pts.append(
                    Point(
                        d.hinge.x_mm + 0.55 * d.width_mm * math.cos(mid_ang),
                        d.hinge.y_mm + 0.55 * d.width_mm * math.sin(mid_ang),
                    )
                )
        found = extract_wet_room_vector_fixtures(rpoly, lines=all_lines, door_points=door_pts)
        for ftype, fpoly in found:
            coords = list(fpoly.exterior.coords)[:-1]
            if len(coords) < 3:
                continue
            room.fixtures.append(
                PlumbingFixture(
                    id=f"FIXT-{next_idx}",
                    room_id=room.id,
                    fixture_type=ftype,
                    polygon_mm=[
                        Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in coords
                    ],
                )
            )
            next_idx += 1


def _resolve_cleaned_unmatched_lines(scan: _DxfScanResult) -> list[tuple[Point2D, Point2D]]:
    """Reuse Stage-2 stripped unmatched lines ONLY when `layer0_lines` was empty and unchanged."""
    if not scan.unmatched_lines:
        return []
    cached = scan._cached_cleaned_unmatched
    if (
        cached is not None
        and not scan.layer0_lines
        and cached[0] == len(scan.unmatched_lines)
        and cached[1] == len(scan.text_labels)
    ):
        return cached[2]
    return strip_interior_pergola_rafters(
        strip_sheet_frame_and_titleblock_lines(scan.unmatched_lines, scan.text_labels)
    )


def _build_arch_underlay_lines(
    scan: _DxfScanResult,
    room_raw_polys: list[Polygon],
    wall_lines: list[tuple[Point2D, Point2D]],
    *,
    max_segments: int = 2200,
) -> list[tuple[Point2D, Point2D]]:
    """Build crisp deduplicated CAD underlay segments clipped tightly to extracted rooms."""
    if not room_raw_polys:
        return []
    rooms_env = unary_union(room_raw_polys).buffer(320.0)
    prep_env = prep(rooms_env)
    minx, miny, maxx, maxy = rooms_env.bounds

    # Index wall lines on a 25 mm grid so underlay does not duplicate thick walls
    wall_keys: set[tuple[int, int, int, int]] = set()
    for p0, p1 in wall_lines:
        q0 = (round(p0.x_mm / 25.0), round(p0.y_mm / 25.0))
        q1 = (round(p1.x_mm / 25.0), round(p1.y_mm / 25.0))
        key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        wall_keys.add(key)

    seen: set[tuple[int, int, int, int]] = set()
    out: list[tuple[Point2D, Point2D]] = []
    # Prioritize stair treads/arrows first, then interior symbols/fixtures; defer unmatched
    # pergola/titleblock stripping until needed (when len(out) < max_segments).
    sources: list[list[tuple[Point2D, Point2D]] | None] = [
        scan.stair_lines,
        scan.symbol_lines,
        None,
    ]
    for src in sources:
        if len(out) >= max_segments:
            return out
        seg_list = _resolve_cleaned_unmatched_lines(scan) if src is None else src
        for p0, p1 in seg_list:
            if len(out) >= max_segments:
                return out
            if (
                max(p0.x_mm, p1.x_mm) < minx
                or min(p0.x_mm, p1.x_mm) > maxx
                or max(p0.y_mm, p1.y_mm) < miny
                or min(p0.y_mm, p1.y_mm) > maxy
            ):
                continue
            ln = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
            if not (45.0 <= ln <= 12_000.0):
                continue
            mid = Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
            if not prep_env.contains(mid):
                continue
            if not (
                prep_env.contains(Point(p0.x_mm, p0.y_mm))
                and prep_env.contains(Point(p1.x_mm, p1.y_mm))
            ):
                continue
            wq0 = (round(p0.x_mm / 25.0), round(p0.y_mm / 25.0))
            wq1 = (round(p1.x_mm / 25.0), round(p1.y_mm / 25.0))
            wkey = (
                (wq0[0], wq0[1], wq1[0], wq1[1]) if wq0 <= wq1 else (wq1[0], wq1[1], wq0[0], wq0[1])
            )
            if wkey in wall_keys:
                continue
            q0 = (round(p0.x_mm / 15.0), round(p0.y_mm / 15.0))
            q1 = (round(p1.x_mm / 15.0), round(p1.y_mm / 15.0))
            if q0 == q1:
                continue
            key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
            if key in seen:
                continue
            seen.add(key)
            out.append(
                (
                    Point2D(x_mm=round(p0.x_mm, 1), y_mm=round(p0.y_mm, 1)),
                    Point2D(x_mm=round(p1.x_mm, 1), y_mm=round(p1.y_mm, 1)),
                )
            )
    return out


def _enhance_dxf_rooms_architecturally(
    scan: _DxfScanResult,
    rooms: list[Room],
    room_poly_pairs: list[tuple[str, Polygon]],
    doors: list[DoorOpening],
    windows: list[WindowOpening],
    locked_room_ids: set[str],
    std: StandardsBundle,
    flags: list[ReviewFlag],
    *,
    source_hint: str = "",
) -> None:
    """Pass 5: fuse DXF block signs, raw vector geometric signs & spatial topology reasoning."""
    poly_by_rid = dict(room_poly_pairs)
    signs_by_room: dict[str, list[ArchitecturalSign]] = defaultdict(list)

    # 1. Attach INSERT block signs to their enclosing or nearest room (<= 550 mm)
    if scan.block_signs:
        room_index = _RoomSpatialIndex(room_poly_pairs)
        for bsign in scan.block_signs:
            pt = Point(bsign.centroid_mm.x_mm, bsign.centroid_mm.y_mm)
            target_rid = _find_containing_room(
                pt, room_poly_pairs, max_fallback_dist_mm=550.0, room_index=room_index
            )
            if target_rid is not None:
                signs_by_room[target_rid].append(bsign)

    # 2. Pure geometric vector sign detection inside unlocked rooms (stairs, lift X, hob, bed...)
    has_sym_geom = bool(scan.symbol_lines or scan.symbol_arcs or scan.symbol_circles)
    if has_sym_geom:
        for r in rooms:
            if r.id in locked_room_ids:
                continue
            rpoly = poly_by_rid.get(r.id)
            if rpoly is None:
                continue
            vec_signs = detect_room_vector_signs(
                rpoly,
                lines=scan.symbol_lines,
                arcs=scan.symbol_arcs,
                circles=scan.symbol_circles,
            )
            if vec_signs:
                signs_by_room[r.id].extend(vec_signs)

    # 3. Also treat rooms already promoted earlier by fixtures/doors as locked only if already named
    effective_locked = set(locked_room_ids)
    for r in rooms:
        if (
            r.id not in effective_locked
            and not r.raw_label.lower().startswith("unnamed room")
            and r.normalized_type != RoomType.STORAGE
        ):
            effective_locked.add(r.id)

    enhance_rooms_with_arch_understanding(
        rooms=rooms,
        room_polys=poly_by_rid,
        doors=doors,
        windows=windows,
        signs_by_room=signs_by_room,
        locked_room_ids=effective_locked,
        std=std,
        flags=flags,
        source_hint=source_hint,
        extra_doc_texts=[raw_t for raw_t, _pt, _lay in scan.text_labels],
        allow_topology_inference=True,
    )
