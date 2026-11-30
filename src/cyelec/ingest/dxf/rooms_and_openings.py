"""DXF room classification, leader text resolution, fixture attachment & openings builder."""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Literal

from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import polygonize, snap, unary_union

from cyelec.ingest.arch_room_geometry import (
    bridge_architectural_openings,
    filter_non_room_polygons,
    integrate_detected_stairwells,
    strip_interior_pergola_rafters,
    strip_sheet_frame_and_titleblock_lines,
)
from cyelec.ingest.arch_symbols import ArchitecturalSign, detect_room_vector_signs
from cyelec.ingest.arch_understanding import enhance_rooms_with_arch_understanding
from cyelec.ingest.dxf.geometry import (
    _classify_fixture_type,
    _dedup_dense_lines,
    _find_containing_room,
    _is_wall_cavity_sliver,
    _polygonize_rooms_from_walls,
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


def _split_polygon_orthogonally(
    poly: Polygon,
    anchors: list[tuple[Point, str, RoomType]],
) -> list[Polygon]:
    """Recursively partition a merged multi-label CAD room polygon via orthogonal axis cuts."""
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
        cut = (float(ordered[idx][0].x) + float(ordered[idx + 1][0].x)) * 0.5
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
        cut = (float(ordered[idx][0].y) + float(ordered[idx + 1][0].y)) * 0.5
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

    return _split_polygon_orthogonally(part_a, ordered[: idx + 1]) + _split_polygon_orthogonally(
        part_b, ordered[idx + 1 :]
    )


def _split_merged_multi_label_polygons(
    room_raw_polys: list[Polygon],
    text_labels: list[tuple[str, Point, str]],
    std: StandardsBundle,
    flags: list[ReviewFlag],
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

        pieces = _split_polygon_orthogonally(poly, anchors)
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
    if not poly.is_valid:
        repaired = poly.buffer(0.0)
        if isinstance(repaired, MultiPolygon):
            parts = [g for g in repaired.geoms if isinstance(g, Polygon) and g.area > 0.0]
            if parts:
                poly = max(parts, key=lambda g: g.area)
        elif isinstance(repaired, Polygon) and repaired.area > 0.0:
            poly = repaired
    ring_coords = list(poly.exterior.coords)[:-1]
    poly_pts = [Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in ring_coords]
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
) -> list[Polygon]:
    """Recover architect-labeled semi-open/exterior spaces bounded on non-wall slab/railing layers.

    Covered verandas, terraces, balconies, porches, and semi-outdoor laundry zones are typically
    bounded by masonry walls on 1-2 sides and slab-edge/railing lines on unmatched CAD layers
    (e.g. `A-FLOR`, `SLAB`, `TERRACE`, `inne_gulv`). This Stage-2 pass ONLY runs when at least one
    high-confidence room label sits outside all Stage-1 wall-enclosed rooms, and ONLY adopts
    attached polygons that enclose an unclaimed room label without overlapping Stage-1 rooms.
    """
    if not room_raw_polys or not extra_structural_lines or not text_labels:
        return room_raw_polys

    tmpl_std = std.room_templates
    unclaimed_labels: list[tuple[str, Point]] = []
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
            unclaimed_labels.append((cleaned, pt))

    if not unclaimed_labels:
        return room_raw_polys

    cleaned_extra = strip_interior_pergola_rafters(
        strip_sheet_frame_and_titleblock_lines(extra_structural_lines, text_labels)
    )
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
    adopted_union = existing_union
    added_names: list[str] = []
    # Prefer tighter, more specific labeled enclosures first
    candidates.sort(key=lambda p: p.area)
    for cand in candidates:
        if cand.distance(base_footprint) > 600.0:
            continue
        matched = [lbl for lbl, pt in unclaimed_labels if cand.contains(pt) or cand.touches(pt)]
        if not matched:
            continue
        if (cand.intersection(adopted_union).area / max(cand.area, 1.0)) >= 0.20:
            continue
        out_polys.append(cand)
        adopted_union = unary_union([adopted_union, cand])
        added_names.append(matched[0])

    if added_names:
        flags.append(
            ReviewFlag(
                code="ROOMS_AUGMENTED_LABELED_EXTERIOR_SPACES",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Recovered {len(added_names)} architect-labeled attached/semi-open space(s) "
                    f"from non-wall floor/slab boundaries ({', '.join(added_names[:6])})."
                ),
            )
        )
    return out_polys


def _classify_polygons_with_stairs(
    room_raw_polys: list[Polygon],
    *,
    stair_poly_refs: list[Polygon],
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
        if is_geom_stair and not valid_inside:
            inside_texts = ["Stairwell"]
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


def _build_and_classify_rooms(
    scan: _DxfScanResult,
    dxf_path: Path,
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    flags: list[ReviewFlag],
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
        src_lines = layer0_lines if layer0_lines else unmatched_lines
        if len(src_lines) >= 80:
            paired_walls = extract_parallel_double_wall_lines(src_lines)
            if len(paired_walls) >= 16:
                wall_lines = paired_walls
                unfiltered_fallback_lines = src_lines
            else:
                wall_lines = src_lines
        else:
            wall_lines = src_lines
        src_desc = "default layer '0'" if layer0_lines else "unmatched structural CAD layer(s)"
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
        existing_union = unary_union(room_raw_polys)
        added_hybrid = 0
        for cand in wall_derived:
            if cand.area < 1_000_000.0:
                continue
            if (cand.intersection(existing_union).area / max(cand.area, 1.0)) >= 0.25:
                continue
            room_raw_polys.append(cand)
            existing_union = unary_union([existing_union, cand])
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

    if len(room_raw_polys) >= 3:
        room_raw_polys = filter_non_room_polygons(
            room_raw_polys,
            all_lines=all_geom_lines if derived_from_walls else None,
            text_labels=text_labels if derived_from_walls else None,
        )

    if not room_raw_polys:
        raise ValueError(
            f"No closed room polygons (>= 0.5 m²) or polygonizable wall loops found in "
            f"DXF '{dxf_path}'. Use DxfLayerMapping to map custom architect layers."
        )

    # Split merged multi-label polygons (e.g. open doorways joining BEDROOM + TOILET + DINING)
    room_raw_polys = _split_merged_multi_label_polygons(room_raw_polys, text_labels, std, flags)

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
    # Attach plumbing fixtures (using block-name hint or nearby text label)
    for f_idx, (fpoly, f_hint) in enumerate(fixture_polys, start=1):
        target_rid = _find_containing_room(
            fpoly.centroid, room_poly_pairs, max_fallback_dist_mm=500.0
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
            furn_poly.centroid, room_poly_pairs, max_fallback_dist_mm=300.0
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

    # Build DoorOpenings from DXF swing arcs + matching leaf lines
    doors: list[DoorOpening] = []
    for d_idx, (center, radius, start_ang, end_ang) in enumerate(door_arcs, start=1):
        mid_rad = math.radians((start_ang + ((end_ang - start_ang) % 360.0) / 2.0) % 360.0)
        probe = Point(
            center.x_mm + 0.5 * radius * math.cos(mid_rad),
            center.y_mm + 0.5 * radius * math.sin(mid_rad),
        )
        target_rid = _find_containing_room(probe, room_poly_pairs) or rooms[0].id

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
                room_obj.raw_label = "Corridor / Hall (inferred)"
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

    # Build WindowOpenings
    windows: list[WindowOpening] = []
    for win_idx, (p0, p1) in enumerate(window_lines, start=1):
        mid = Point((p0.x_mm + p1.x_mm) / 2.0, (p0.y_mm + p1.y_mm) / 2.0)
        target_rid = _find_containing_room(mid, room_poly_pairs) or rooms[0].id
        windows.append(
            WindowOpening(
                id=f"WIN-{win_idx}",
                room_id=target_rid,
                start=Point2D(x_mm=round(p0.x_mm, 2), y_mm=round(p0.y_mm, 2)),
                end=Point2D(x_mm=round(p1.x_mm, 2), y_mm=round(p1.y_mm, 2)),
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
        # BS 7671 Section 701: NEVER place an inferred DB1 inside a wet room or outdoors!
        dry_indoor = [r for r in rooms if not r.is_wet_room and not r.is_outdoor]
        pref_order = (
            RoomType.PLANT_ROOM,
            RoomType.CORRIDOR,
            RoomType.UTILITY,
            RoomType.STORAGE,
            RoomType.STAIRWELL,
            RoomType.OPEN_OFFICE,
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN_LIVING,
        )
        host_room: Room | None = None
        for rtype in pref_order:
            host_room = next((r for r in dry_indoor if r.normalized_type == rtype), None)
            if host_room is not None:
                break
        if host_room is None:
            host_room = dry_indoor[0] if dry_indoor else rooms[0]
        c_pt = host_room.centroid_mm()
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=c_pt)
        flags.append(
            ReviewFlag(
                code="DB_ANCHOR_INFERRED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"No DB anchor found on layer A-DB; placed DB1 in dry indoor space "
                    f"'{host_room.raw_label}' ({c_pt.x_mm:.0f}, {c_pt.y_mm:.0f} mm). "
                    "Confirm DB location on plan."
                ),
            )
        )

    return walls, doors, windows, db_anchor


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
    for bsign in scan.block_signs:
        pt = Point(bsign.centroid_mm.x_mm, bsign.centroid_mm.y_mm)
        target_rid = _find_containing_room(pt, room_poly_pairs, max_fallback_dist_mm=550.0)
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
