"""Resilient R12-R2018 DXF ingestion orchestrator (delegates to cyelec.ingest.dxf)."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.entities.dxfgfx import DXFGraphic
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from cyelec.ingest.dxf.geometry import _infer_building_type
from cyelec.ingest.dxf.layers import _iter_resolved_entities, inspect_dxf_layers
from cyelec.ingest.dxf.rooms_and_openings import (
    _attach_fixtures_and_furniture,
    _attach_vector_wet_fixtures,
    _build_and_classify_rooms,
    _build_arch_underlay_lines,
    _build_walls_openings_and_db,
    _enhance_dxf_rooms_architecturally,
)
from cyelec.ingest.dxf.scanner import _DxfScanResult, _scan_dxf_entities
from cyelec.ingest.dxf_sanitize import (
    _read_dxf_resilient_with_meta,
    _scan_dxf_preflight,
    inspect_dxf_proxy_and_underlay_diagnostics,
)
from cyelec.ingest.plan_splitter import split_side_by_side_plans
from cyelec.ingest.room_classifier import (
    RoomClassifierFallback,
)
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    DxfLayerMapping,
    FloorUnderlayRef,
    FurnitureItem,
    PlumbingFixture,
    Point2D,
    Room,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, load_standards
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)


def _summarize_top_layers(
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    *,
    limit: int = 6,
) -> str:
    """Format top entity-bearing DXF layers for actionable diagnostic messages."""
    counts: Counter[str] = Counter(layer for _ent, layer, _bh in resolved_entities if layer)
    if not counts:
        return ""
    return ", ".join(f"{name} ({cnt})" for name, cnt in counts.most_common(limit))


def _try_alternative_scales(
    doc: Drawing,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    *,
    tried_scale: float,
    layer_mapping: DxfLayerMapping | None,
    dxf_path: Path,
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    flags: list[ReviewFlag],
) -> (
    tuple[
        _DxfScanResult,
        list[Room],
        list[tuple[str, Polygon]],
        dict[str, list[ReviewFlag]],
        set[str],
    ]
    | None
):
    """Retry standard architectural unit scales when initial scale produced 0 valid rooms."""
    if len(resolved_entities) < 4:
        return None
    for alt_scale, unit_name in (
        (1000.0, "metres"),
        (10.0, "centimetres"),
        (25.4, "inches"),
        (1.0, "millimetres"),
    ):
        if abs(alt_scale - tried_scale) < 1e-6:
            continue
        trial_flags: list[ReviewFlag] = []
        alt_scan = _scan_dxf_entities(
            doc, resolved_entities, layer_mapping, trial_flags, scale_override=alt_scale
        )
        try:
            rooms, pairs, rflags, locked = _build_and_classify_rooms(
                alt_scan, dxf_path, std, tier2_fallback, trial_flags
            )
        except ValueError:
            continue
        total_area = sum(r.area_m2 for r in rooms)
        if rooms and 2.0 <= total_area <= 50_000.0:
            flags.extend(trial_flags)
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Initial scale ({tried_scale:g} mm/unit) yielded 0 rooms; automatically "
                        f"re-scaled drawing as {unit_name} ({alt_scale:g} mm/unit) to recover "
                        f"{len(rooms)} room(s) ({total_area:.1f} m²). Verify drawing scale."
                    ),
                )
            )
            return alt_scan, rooms, pairs, rflags, locked
    return None


def _scan_and_build_with_recovery(
    doc: Drawing,
    dxf_path: Path,
    std: StandardsBundle,
    tier2_fallback: RoomClassifierFallback | None,
    layer_mapping: DxfLayerMapping | None,
    xref_names: list[str],
    flags: list[ReviewFlag],
) -> tuple[
    _DxfScanResult,
    list[Room],
    list[tuple[str, Polygon]],
    dict[str, list[ReviewFlag]],
    set[str],
]:
    """Scan Model Space with automatic scale rescue and Paper Space layout fallback."""
    msp = doc.modelspace()
    resolved_entities = list(_iter_resolved_entities(list(msp)))
    top_layers = _summarize_top_layers(resolved_entities)

    primary_flags: list[ReviewFlag] = []
    scan = _scan_dxf_entities(doc, resolved_entities, layer_mapping, primary_flags)
    primary_err: ValueError | None = None
    try:
        rooms, room_poly_pairs, room_flags_by_id, locked_room_ids = _build_and_classify_rooms(
            scan,
            dxf_path,
            std,
            tier2_fallback,
            primary_flags,
            xref_names=xref_names,
            top_layer_summary=top_layers,
        )
        flags.extend(primary_flags)
        return scan, rooms, room_poly_pairs, room_flags_by_id, locked_room_ids
    except ValueError as exc:
        if "No closed room polygons" not in str(exc):
            raise
        primary_err = exc

    # Pass B: Unit-scale rescue (e.g. metre/cm drawing mis-scaled by outlier or wrong $INSUNITS)
    rescued = _try_alternative_scales(
        doc,
        resolved_entities,
        tried_scale=scan.scale,
        layer_mapping=layer_mapping,
        dxf_path=dxf_path,
        std=std,
        tier2_fallback=tier2_fallback,
        flags=flags,
    )
    if rescued is not None:
        return rescued

    # Pass C: Paper Space fallback when architect drew/exported floorplan inside a layout tab
    ps_candidates: list[tuple[int, str, list[tuple[DXFGraphic, str, str | None]]]] = []
    for layout in doc.layouts:
        if layout.name.lower() == "model":
            continue
        ps_resolved = list(_iter_resolved_entities(list(layout)))
        if len(ps_resolved) >= 4:
            ps_candidates.append((len(ps_resolved), layout.name, ps_resolved))
    ps_candidates.sort(key=lambda item: item[0], reverse=True)
    for _cnt, layout_name, ps_resolved in ps_candidates[:3]:
        ps_flags: list[ReviewFlag] = []
        ps_scan = _scan_dxf_entities(doc, ps_resolved, layer_mapping, ps_flags)
        try:
            rooms, pairs, rflags, locked = _build_and_classify_rooms(
                ps_scan, dxf_path, std, tier2_fallback, ps_flags
            )
        except ValueError:
            ps_rescued = _try_alternative_scales(
                doc,
                ps_resolved,
                tried_scale=ps_scan.scale,
                layer_mapping=layer_mapping,
                dxf_path=dxf_path,
                std=std,
                tier2_fallback=tier2_fallback,
                flags=ps_flags,
            )
            if ps_rescued is None:
                continue
            ps_scan, rooms, pairs, rflags, locked = ps_rescued
        flags.extend(ps_flags)
        flags.append(
            ReviewFlag(
                code="DXF_PAPERSPACE_FALLBACK",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"Model Space yielded 0 rooms; recovered {len(rooms)} room(s) from "
                    f"Paper Space layout '{clean_utf8_text(layout_name)}'. Verify drawing scale."
                ),
            )
        )
        return ps_scan, rooms, pairs, rflags, locked

    if primary_err is not None:
        raise primary_err
    raise ValueError(
        f"No closed room polygons (>= 0.5 m²) or polygonizable wall loops found in "
        f"DXF '{dxf_path}'."
    )


def ingest_dxf(
    dxf_path: Path,
    *,
    standards: StandardsBundle | None = None,
    standards_dir: Path | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    tier2_fallback: RoomClassifierFallback | None = None,
    layer_mapping: DxfLayerMapping | None = None,
    auto_split_multi_plan: bool = True,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Ingest a DXF floorplan into a validated BuildingModel plus ingestion ReviewFlags."""
    if not dxf_path.is_file():
        raise FileNotFoundError(f"DXF file not found: {dxf_path}")

    std = standards or load_standards(standards_dir)
    preflight = _scan_dxf_preflight(dxf_path)
    sha256 = preflight.sha256_hex
    doc, was_recovered, recover_errs, needs_audit = _read_dxf_resilient_with_meta(
        dxf_path, _preflight=preflight
    )
    safe_dxf_name = clean_utf8_text(dxf_path.name)

    flags: list[ReviewFlag] = []
    if was_recovered:
        flags.append(
            ReviewFlag(
                code="DXF_RECOVERED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"Input DXF '{safe_dxf_name}' required automatic structure/encoding recovery "
                    f"({recover_errs} recovery audit issue(s)); verify geometry overlay."
                ),
            )
        )
    if needs_audit:
        auditor = doc.audit()
        if auditor.errors:
            flags.append(
                ReviewFlag(
                    code="DXF_AUDIT_ERRORS",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Input DXF '{safe_dxf_name}' reported {len(auditor.errors)} ezdxf audit "
                        "issue(s); geometry verified best-effort."
                    ),
                )
            )

    # Detect unresolved external XREF attachments common in Cyprus architect DWGs
    xref_names = sorted(
        clean_utf8_text(str(blk.name))
        for blk in doc.blocks
        if blk.block is not None
        and (
            getattr(blk.block, "is_xref", False)
            or getattr(blk.block, "is_xref_overlay", False)
            or bool(str(blk.block.dxf.get("xref_path", "")).strip())
        )
    )
    proxy_count, underlay_refs = inspect_dxf_proxy_and_underlay_diagnostics(
        doc, dxf_path, _preflight=preflight
    )
    all_external_refs = sorted({*xref_names, *underlay_refs})
    if all_external_refs:
        flags.append(
            ReviewFlag(
                code="DXF_UNRESOLVED_XREFS",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"Input CAD references {len(all_external_refs)} external XREF/underlay "
                    f"attachment(s) ({', '.join(all_external_refs[:5])}). Bind XREFs in AutoCAD "
                    "(XREF -> Bind -> Insert) or upload architectural PDFs directly if walls or "
                    "sanitary fixtures are missing."
                ),
                requires_etek_signoff=True,
            )
        )
    if proxy_count > 0:
        flags.append(
            ReviewFlag(
                code="DWG_PROXY_ENTITIES_DETECTED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"Detected {proxy_count} AutoCAD AEC Proxy object(s) (ACAD_PROXY_ENTITY) "
                    "typically produced by Revit / ArchiCAD / AutoCAD Architecture. Run "
                    "EXPORTTOAUTOCAD (with PROXYGRAPHICS=1) in AutoCAD, or export directly as "
                    "IFC4 (.ifc) for lossless BIM walls, doors, and room boundaries."
                ),
                requires_etek_signoff=True,
            )
        )

    scan, rooms, room_poly_pairs, room_flags_by_id, locked_room_ids = _scan_and_build_with_recovery(
        doc,
        dxf_path,
        std,
        tier2_fallback,
        layer_mapping,
        xref_names,
        flags,
    )
    scale = scan.scale
    room_raw_polys = scan.room_raw_polys
    text_labels = scan.text_labels
    db_points = scan.db_points
    door_arcs = scan.door_arcs
    wall_lines = scan.wall_lines
    window_lines = scan.window_lines
    # Automatic side-by-side / stacked multi-plan cluster splitting & non-floor sheet exclusion
    sub_boards: list[SubBoardSpec] = []
    auto_split_db_anchor: DistributionBoardAnchor | None = None
    excluded_room_ids: set[str] = set()
    room_id_remap: dict[str, str] = {r.id: r.id for r in rooms}
    did_auto_split_floors = False

    if auto_split_multi_plan:
        split_res = split_side_by_side_plans(
            rooms=rooms,
            room_poly_pairs=room_poly_pairs,
            text_labels=text_labels,
            db_points=db_points,
        )
        rooms = split_res.rooms
        room_poly_pairs = split_res.room_poly_pairs
        room_raw_polys = [poly for _rid, poly in room_poly_pairs]
        sub_boards = split_res.sub_boards
        auto_split_db_anchor = split_res.db_anchor
        excluded_room_ids = split_res.excluded_room_ids
        room_id_remap = split_res.room_id_remap
        did_auto_split_floors = split_res.did_split_floors

        if split_res.did_exclude_non_floor and room_raw_polys:
            retained_union = unary_union(room_raw_polys)
            wall_lines = [
                (p0, p1)
                for p0, p1 in wall_lines
                if retained_union.distance(
                    Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
                )
                <= 1000.0
            ]
            door_arcs = [
                arc
                for arc in door_arcs
                if retained_union.distance(Point(arc[0].x_mm, arc[0].y_mm)) <= 1000.0
            ]
            window_lines = [
                (p0, p1)
                for p0, p1 in window_lines
                if retained_union.distance(
                    Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
                )
                <= 1000.0
            ]

    for old_rid, r_flags in room_flags_by_id.items():
        if old_rid in excluded_room_ids:
            continue
        new_rid = room_id_remap.get(old_rid, old_rid)
        for rf in r_flags:
            if new_rid != old_rid and f"Room {old_rid} " in rf.message:
                updated_msg = rf.message.replace(f"Room {old_rid} ", f"Room {new_rid} ")
                flags.append(rf.model_copy(update={"message": updated_msg}))
            else:
                flags.append(rf)

    if auto_split_multi_plan:
        flags.extend(split_res.flags)

    remapped_locked = {
        room_id_remap.get(old_id, old_id)
        for old_id in locked_room_ids
        if old_id not in excluded_room_ids
    }
    rooms_by_id = {r.id: r for r in rooms}

    scan.room_raw_polys = room_raw_polys
    scan.door_arcs = door_arcs
    scan.wall_lines = wall_lines
    scan.window_lines = window_lines
    _attach_fixtures_and_furniture(scan, rooms, rooms_by_id, room_poly_pairs, flags)
    walls, doors, windows, db_anchor = _build_walls_openings_and_db(
        scan, rooms, room_poly_pairs, auto_split_db_anchor, flags
    )
    _enhance_dxf_rooms_architecturally(
        scan,
        rooms,
        room_poly_pairs,
        doors,
        windows,
        remapped_locked,
        std,
        flags,
        source_hint=project_name or dxf_path.stem,
    )
    _attach_vector_wet_fixtures(scan, rooms, room_poly_pairs, doors)
    arch_underlay_lines = _build_arch_underlay_lines(scan, room_raw_polys, wall_lines)
    # Keep inferred DB/Sub-DB anchors accessible per BS 7671 Reg. 132.12 (never inside wet rooms,
    # outdoor spaces, or private closets) after door-inferred corridor promotion.
    from cyelec.ingest.plan_splitter import select_accessible_db_location

    if sub_boards and not db_points:
        poly_by_rid = dict(room_poly_pairs)
        refreshed_sbs: list[SubBoardSpec] = []
        for sb in sub_boards:
            flr_rooms = [r for r in rooms if r.floor == sb.floor]
            flr_polys = [poly_by_rid[r.id] for r in flr_rooms if r.id in poly_by_rid]
            if flr_rooms and len(flr_polys) == len(flr_rooms):
                _host, wall_loc = select_accessible_db_location(
                    flr_rooms, flr_polys, db_points, doors=doors
                )
                refreshed_sbs.append(sb.model_copy(update={"location_mm": wall_loc}))
            else:
                refreshed_sbs.append(sb)
        sub_boards = refreshed_sbs
        if auto_split_db_anchor is not None and sub_boards:
            primary_sb = next((sb for sb in sub_boards if sb.floor == "GF"), sub_boards[0])
            flr_polys = [
                poly_by_rid[r.id]
                for r in rooms
                if r.floor == primary_sb.floor and r.id in poly_by_rid
            ]
            if flr_polys:
                f_union = unary_union(flr_polys)
                minx, _miny, maxx, _maxy = f_union.bounds
                mdb_x = primary_sb.location_mm.x_mm - 450.0
                if mdb_x < minx + 150.0:
                    mdb_x = min(maxx - 150.0, primary_sb.location_mm.x_mm + 450.0)
                db_anchor = DistributionBoardAnchor(
                    id=db_anchor.id,
                    location_mm=Point2D(
                        x_mm=round(mdb_x, 2), y_mm=round(primary_sb.location_mm.y_mm, 2)
                    ),
                )
    elif auto_split_db_anchor is None and not db_points:
        _host, wall_loc = select_accessible_db_location(
            rooms, [poly for _rid, poly in room_poly_pairs], db_points, doors=doors
        )
        db_anchor = DistributionBoardAnchor(id=db_anchor.id, location_mm=wall_loc)

    inferred_type = _infer_building_type(rooms)
    if building_type is not None:
        resolved_type = building_type
    elif did_auto_split_floors and inferred_type not in (
        BuildingType.APARTMENT_BLOCK,
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    ):
        resolved_type = BuildingType.INDEPENDENT_HOUSE
    else:
        resolved_type = inferred_type
    total_area = round(sum(r.area_m2 for r in rooms), 4)

    raw_proj = project_name or dxf_path.stem.replace("_", " ").title()
    clean_proj = clean_utf8_text(raw_proj).strip()[:200] or "DXF Architectural Plan"

    model = BuildingModel(
        project_name=clean_proj,
        building_type=resolved_type,
        units="mm",
        total_floor_area_m2=total_area,
        rooms=rooms,
        walls=walls,
        doors=doors,
        windows=windows,
        db_anchor=db_anchor,
        sub_boards=sub_boards,
        pv_capacity_kva=pv_capacity_kva,
        source_file=str(dxf_path),
        source_sha256=sha256,
        source_unit_scale_to_mm=scale,
        arch_underlay_lines=arch_underlay_lines,
    )
    return model, flags


def _shift_point(pt: Point2D, dx_mm: float) -> Point2D:
    return Point2D(x_mm=round(pt.x_mm + dx_mm, 2), y_mm=round(pt.y_mm, 2))


def ingest_multi_floor_dxf(
    floor_files: list[tuple[str, Path]],
    *,
    submain_lengths_m: dict[str, float] | None = None,
    standards: StandardsBundle | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    tier2_fallback: RoomClassifierFallback | None = None,
    layer_mapping: DxfLayerMapping | None = None,
    floor_gap_mm: float = 3000.0,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Combine multiple architectural floor DXF files into one multi-board BuildingModel."""
    if not floor_files:
        raise ValueError("Provide at least one (floor_label, dxf_path) entry.")

    std = standards or load_standards()
    combined_rooms: list[Room] = []
    combined_walls: list[WallSegment] = []
    combined_doors: list[DoorOpening] = []
    combined_windows: list[WindowOpening] = []
    combined_underlay_lines: list[tuple[Point2D, Point2D]] = []
    sub_boards: list[SubBoardSpec] = []
    floor_underlays: list[FloorUnderlayRef] = []
    combined_flags: list[ReviewFlag] = []
    hasher = hashlib.sha256()

    cursor_x = 0.0
    mdb_location: Point2D | None = None

    for idx, (raw_floor, dxf_path) in enumerate(floor_files):
        floor = raw_floor.strip().upper() or f"F{idx}"
        f_model, f_flags = ingest_dxf(
            dxf_path,
            standards=std,
            project_name=project_name,
            building_type=building_type,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
            auto_split_multi_plan=False,
        )
        hasher.update(f"{floor}:{f_model.source_sha256 or ''}".encode())
        combined_flags.extend(f_flags)

        all_x = [p.x_mm for r in f_model.rooms for p in r.polygon_mm]
        min_x = min(all_x) if all_x else 0.0
        max_x = max(all_x) if all_x else 10_000.0
        dx = cursor_x - min_x
        floor_underlays.append(
            FloorUnderlayRef(
                floor=floor,
                source_file=str(dxf_path),
                dx_mm=round(dx, 2),
                unit_scale_to_mm=f_model.source_unit_scale_to_mm,
            )
        )

        for r in f_model.rooms:
            new_rid = f"{floor}-{r.id}"
            shifted_fixts = [
                PlumbingFixture(
                    id=f"{floor}-{fx.id}",
                    room_id=new_rid,
                    fixture_type=fx.fixture_type,
                    polygon_mm=[_shift_point(p, dx) for p in fx.polygon_mm],
                )
                for fx in r.fixtures
            ]
            shifted_furn = [
                FurnitureItem(
                    id=f"{floor}-{fn.id}",
                    room_id=new_rid,
                    furniture_type=fn.furniture_type,
                    polygon_mm=[_shift_point(p, dx) for p in fn.polygon_mm],
                    centroid_mm=_shift_point(fn.centroid_mm, dx),
                )
                for fn in r.furniture
            ]
            combined_rooms.append(
                r.model_copy(
                    update={
                        "id": new_rid,
                        "floor": floor,
                        "raw_label": f"{r.raw_label} ({floor})",
                        "polygon_mm": [_shift_point(p, dx) for p in r.polygon_mm],
                        "fixtures": shifted_fixts,
                        "furniture": shifted_furn,
                    }
                )
            )

        for w in f_model.walls:
            combined_walls.append(
                w.model_copy(
                    update={
                        "id": f"{floor}-{w.id}",
                        "start": _shift_point(w.start, dx),
                        "end": _shift_point(w.end, dx),
                    }
                )
            )
        for d in f_model.doors:
            combined_doors.append(
                d.model_copy(
                    update={
                        "id": f"{floor}-{d.id}",
                        "room_id": f"{floor}-{d.room_id}",
                        "hinge": _shift_point(d.hinge, dx),
                    }
                )
            )
        for win in f_model.windows:
            combined_windows.append(
                win.model_copy(
                    update={
                        "id": f"{floor}-{win.id}",
                        "room_id": f"{floor}-{win.room_id}",
                        "start": _shift_point(win.start, dx),
                        "end": _shift_point(win.end, dx),
                    }
                )
            )
        for u0, u1 in f_model.arch_underlay_lines:
            combined_underlay_lines.append((_shift_point(u0, dx), _shift_point(u1, dx)))

        shifted_db = _shift_point(f_model.db_anchor.location_mm, dx)
        if mdb_location is None:
            mdb_location = Point2D(x_mm=max(0.0, shifted_db.x_mm - 500.0), y_mm=shifted_db.y_mm)

        default_len = 6.0 + 10.0 * idx
        sm_len = (
            submain_lengths_m.get(floor, default_len)
            if submain_lengths_m is not None
            else default_len
        )
        sub_boards.append(
            SubBoardSpec(
                board_id=f"DB-{floor}",
                floor=floor,
                parent_board_id="MDB",
                location_mm=shifted_db,
                submain_length_m=sm_len,
                is_three_phase=True,
            )
        )
        cursor_x = (max_x + dx) + floor_gap_mm

    inferred_mf = _infer_building_type(combined_rooms)
    resolved_type = building_type or (
        inferred_mf
        if inferred_mf
        in (
            BuildingType.APARTMENT_BLOCK,
            BuildingType.OFFICE,
            BuildingType.SHOP,
            BuildingType.WORKSHOP,
            BuildingType.INDUSTRIAL,
        )
        else BuildingType.INDEPENDENT_HOUSE
    )
    total_area = round(sum(r.area_m2 for r in combined_rooms), 4)
    floor_list = ", ".join(sb.floor for sb in sub_boards)

    combined_flags.append(
        ReviewFlag(
            code="MULTIFLOOR_DXF_COMBINED",
            severity=ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Combined {len(sub_boards)} architectural floor DXF file(s) ({floor_list}) "
                f"into unified MDB -> {', '.join(sb.board_id for sb in sub_boards)} hierarchy "
                f"({total_area:.1f} m² total)."
            ),
        )
    )

    if mdb_location is None:
        raise RuntimeError("Multi-floor ingestion completed without resolving an MDB location.")
    model = BuildingModel(
        project_name=project_name or f"Multi-Floor Building ({floor_list})",
        building_type=resolved_type,
        units="mm",
        total_floor_area_m2=total_area,
        rooms=combined_rooms,
        walls=combined_walls,
        doors=combined_doors,
        windows=combined_windows,
        db_anchor=DistributionBoardAnchor(id="MDB", location_mm=mdb_location),
        sub_boards=sub_boards if len(sub_boards) >= 2 else [],
        pv_capacity_kva=pv_capacity_kva,
        source_file=",".join(str(p) for _, p in floor_files),
        source_sha256=hasher.hexdigest(),
        floor_underlays=floor_underlays,
        arch_underlay_lines=combined_underlay_lines,
    )
    return model, combined_flags


__all__ = ["ingest_dxf", "ingest_multi_floor_dxf", "inspect_dxf_layers", "_infer_building_type"]
