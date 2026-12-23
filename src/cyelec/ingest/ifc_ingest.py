"""Optional IFC2x3/IFC4/IFC4X3 BIM ingestion module backed by LGPLv3 ifcopenshell."""

from __future__ import annotations

import hashlib
import logging
import os
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from shapely.geometry import Point, Polygon

from cyelec.ingest.arch_symbols import ArchitecturalSign
from cyelec.ingest.arch_understanding import enhance_rooms_with_arch_understanding
from cyelec.ingest.dxf.geometry import _infer_building_type, _polygonize_rooms_from_walls
from cyelec.ingest.ifc_geometry import (
    build_ifc_storey_codes,
    extract_ifc_element_xy_mm,
    extract_ifc_mesh_footprint_mm,
    extract_ifc_semantic_elements,
    extract_ifc_stair_footprints_by_storey,
    extract_ifc_wall_segments_by_storey,
    find_ifc_sanitary_entities,
    get_ifc_storey,
    is_non_habitable_ifc_space,
    safe_ifc_by_type,
)
from cyelec.ingest.room_classifier import RoomClassifierFallback, classify_room_label
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, load_standards
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)

_FLOOR_ORDER_RANK: dict[str, int] = {
    "FDN": -3,
    "B2": -2,
    "B1": -1,
    "GF": 0,
    "MZ": 1,
    "1F": 2,
    "2F": 3,
    "3F": 4,
    "4F": 5,
    "5F": 6,
    "AT": 8,
    "PH": 9,
    "RF": 10,
}


@dataclass(frozen=True)
class IfcSpaceRecord:
    """Normalized 2D footprint record extracted from an IfcSpace entity."""

    global_id: str
    name: str
    polygon_mm: list[Point2D]
    ceiling_height_mm: float = 2900.0
    floor: str = "GF"


@dataclass(frozen=True)
class IfcFixtureRecord:
    """Normalized 2D footprint record extracted from an IfcSanitaryTerminal/FlowTerminal entity."""

    global_id: str
    predefined_type: str
    polygon_mm: list[Point2D]
    floor: str = "GF"


def _map_ifc_sanitary_type(
    predefined_type: str,
) -> Literal["bathtub", "shower_tray", "basin", "wc", "sink"]:
    up = predefined_type.upper()
    if "BATH" in up or "WANNE" in up:
        return "bathtub"
    if "SHOWER" in up or "DUSCHE" in up:
        return "shower_tray"
    if "BASIN" in up or "LAVATORY" in up or "WASCHBECK" in up:
        return "basin"
    if "SINK" in up:
        return "sink"
    return "wc"


def _shift_pts(pts: list[Point2D], dx_mm: float, dy_mm: float) -> list[Point2D]:
    return [Point2D(x_mm=round(p.x_mm + dx_mm, 2), y_mm=round(p.y_mm + dy_mm, 2)) for p in pts]


def _pick_dry_db_room(floor_rooms: list[Room]) -> Room:
    dry = [r for r in floor_rooms if not r.is_wet_room and not r.is_outdoor]
    for pref in (
        RoomType.PLANT_ROOM,
        RoomType.CORRIDOR,
        RoomType.UTILITY,
        RoomType.STORAGE,
        RoomType.STAIRWELL,
        RoomType.OPEN_OFFICE,
        RoomType.LIVING_ROOM,
    ):
        found = next((r for r in dry if r.normalized_type == pref), None)
        if found is not None:
            return found
    return dry[0] if dry else floor_rooms[0]


def _layout_multistorey_offsets(
    spaces: list[IfcSpaceRecord],
    *,
    floor_gap_mm: float = 4000.0,
) -> tuple[list[str], dict[str, tuple[float, float]]]:
    """Compute side-by-side XY offsets per storey so multi-floor IFC rooms never stack."""
    by_floor: dict[str, list[IfcSpaceRecord]] = defaultdict(list)
    for sp in spaces:
        by_floor[sp.floor or "GF"].append(sp)

    ordered_floors = sorted(
        by_floor.keys(),
        key=lambda fl: (_FLOOR_ORDER_RANK.get(fl, 50), fl),
    )
    if len(ordered_floors) <= 1:
        return ordered_floors, {ordered_floors[0]: (0.0, 0.0)}

    offsets: dict[str, tuple[float, float]] = {}
    cursor_x = 0.0
    for fl in ordered_floors:
        xs = [p.x_mm for sp in by_floor[fl] for p in sp.polygon_mm]
        ys = [p.y_mm for sp in by_floor[fl] for p in sp.polygon_mm]
        min_x = min(xs) if xs else 0.0
        max_x = max(xs) if xs else 10_000.0
        min_y = min(ys) if ys else 0.0
        dx = cursor_x - min_x
        dy = -min_y
        offsets[fl] = (dx, dy)
        cursor_x += (max_x - min_x) + floor_gap_mm
    return ordered_floors, offsets


def _derive_ifc_walls(rooms: list[Room]) -> list[WallSegment]:
    seen: set[tuple[int, int, int, int]] = set()
    walls: list[WallSegment] = []
    for r in rooms:
        pts = r.polygon_mm
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            if abs(b.x_mm - a.x_mm) + abs(b.y_mm - a.y_mm) < 150.0:
                continue
            k1 = (round(a.x_mm / 50), round(a.y_mm / 50), round(b.x_mm / 50), round(b.y_mm / 50))
            k2 = (k1[2], k1[3], k1[0], k1[1])
            key = min(k1, k2)
            if key in seen:
                continue
            seen.add(key)
            walls.append(WallSegment(id=f"IFC-W{len(walls) + 1}", start=a, end=b))
    return walls


def _map_ifc_point_to_room(
    pt: Point,
    floor: str,
    room_polys: list[tuple[str, str, Polygon]],
    *,
    is_multistorey: bool,
    max_dist_mm: float = 650.0,
) -> str | None:
    best_rid: str | None = None
    best_d = max_dist_mm
    px, py = pt.x, pt.y
    for rid, rfl, rpoly in room_polys:
        if is_multistorey and rfl != floor:
            continue
        bx0, by0, bx1, by1 = rpoly.bounds
        if px < bx0 - best_d or px > bx1 + best_d or py < by0 - best_d or py > by1 + best_d:
            continue
        if rpoly.contains(pt) or rpoly.touches(pt):
            return rid
        d = float(rpoly.distance(pt))
        if d < best_d:
            best_d = d
            best_rid = rid
    return best_rid


def build_model_from_ifc_records(
    *,
    spaces: list[IfcSpaceRecord],
    fixtures: list[IfcFixtureRecord] | None = None,
    element_signs: list[tuple[str, ArchitecturalSign]] | None = None,
    ifc_doors: Sequence[tuple[str, Point2D, float] | tuple[str, Point2D, float, float]]
    | None = None,
    ifc_windows: Sequence[tuple[str, Point2D] | tuple[str, Point2D, Point2D]] | None = None,
    db_location_mm: Point2D | None = None,
    project_name: str = "IFC Architectural Model",
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    source_file: str | None = None,
    source_sha256: str | None = None,
    standards: StandardsBundle | None = None,
    tier2_fallback: RoomClassifierFallback | None = None,
    extra_flags: list[ReviewFlag] | None = None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Convert extracted IFC space, sanitary & architectural element records into BuildingModel."""
    if not spaces:
        raise ValueError("IFC model contains no IfcSpace records.")

    habitable = [sp for sp in spaces if not is_non_habitable_ifc_space(sp.name)]
    active_spaces = habitable if habitable else list(spaces)

    std = standards or load_standards()
    tmpl_std = std.room_templates
    flags: list[ReviewFlag] = list(extra_flags) if extra_flags else []
    if len(active_spaces) < len(spaces):
        flags.append(
            ReviewFlag(
                code="IFC_NON_HABITABLE_SPACES_EXCLUDED",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Excluded {len(spaces) - len(active_spaces)} non-habitable BIM space(s) "
                    "(roof/void/shaft) from electrical load scheduling."
                ),
                requires_etek_signoff=False,
            )
        )

    ordered_floors, floor_offsets = _layout_multistorey_offsets(active_spaces)
    is_multistorey = len(ordered_floors) >= 2

    rooms: list[Room] = []
    room_polys: list[tuple[str, str, Polygon]] = []
    floor_rooms_map: dict[str, list[Room]] = defaultdict(list)
    locked_room_ids: set[str] = set()

    for idx, sp in enumerate(active_spaces, start=1):
        fl = sp.floor or "GF"
        dx, dy = floor_offsets.get(fl, (0.0, 0.0))
        shifted_pts = _shift_pts(sp.polygon_mm, dx, dy) if is_multistorey else sp.polygon_mm
        poly = Polygon([(p.x_mm, p.y_mm) for p in shifted_pts])
        if not poly.is_valid or poly.area <= 0.0:
            poly = poly.buffer(0.0)
        area_m2 = round(float(poly.area) / 1_000_000.0, 4)
        if area_m2 < 0.4:
            continue

        rid = f"{fl}-R{idx}" if is_multistorey else f"R{idx}"
        cls_res = classify_room_label(
            sp.name,
            tmpl_std,
            room_id=rid,
            tier2_fallback=tier2_fallback,
        )
        if cls_res.flag is not None:
            flags.append(cls_res.flag)
        if cls_res.confidence >= 0.75:
            locked_room_ids.add(rid)

        rt = tmpl_std.rooms[cls_res.normalized_type]
        room = Room(
            id=rid,
            raw_label=cls_res.cleaned_label or sp.name,
            normalized_type=cls_res.normalized_type,
            floor=fl,
            polygon_mm=shifted_pts,
            area_m2=area_m2,
            ceiling_height_mm=sp.ceiling_height_mm,
            is_wet_room=rt.is_wet_room,
            is_outdoor=rt.is_outdoor,
            ambient_temp_c=(
                std.eac_rules.ambient_defaults_c.roof_outdoor_c if rt.is_outdoor else None
            ),
            fixtures=[],
        )
        rooms.append(room)
        room_polys.append((rid, fl, poly))
        floor_rooms_map[fl].append(room)

    if not rooms:
        raise ValueError("IFC model contains no valid habitable IfcSpace footprints (>= 0.4 m²).")

    rooms_by_id = {r.id: r for r in rooms}

    for f_idx, fixt_rec in enumerate(fixtures or [], start=1):
        fl = fixt_rec.floor or "GF"
        dx, dy = floor_offsets.get(fl, (0.0, 0.0))
        fpts = _shift_pts(fixt_rec.polygon_mm, dx, dy) if is_multistorey else fixt_rec.polygon_mm
        fpoly = Polygon([(p.x_mm, p.y_mm) for p in fpts])
        target_rid = _map_ifc_point_to_room(
            fpoly.centroid, fl, room_polys, is_multistorey=is_multistorey, max_dist_mm=500.0
        )
        if target_rid is None:
            continue
        ftype = _map_ifc_sanitary_type(fixt_rec.predefined_type)
        room_obj = rooms_by_id[target_rid]
        room_obj.fixtures.append(
            PlumbingFixture(
                id=f"IFC-FIXT-{f_idx}",
                room_id=target_rid,
                fixture_type=ftype,
                polygon_mm=fpts,
            )
        )
        if ftype in ("bathtub", "shower_tray"):
            room_obj.is_wet_room = True

    # Build shifted IFC DoorOpening and WindowOpening models
    doors: list[DoorOpening] = []
    for d_idx, d_rec in enumerate(ifc_doors or [], start=1):
        if len(d_rec) == 4:
            fl, d_pt, w_mm, d_ang = d_rec
        else:
            fl, d_pt, w_mm = d_rec
            d_ang = 0.0
        dx, dy = floor_offsets.get(fl, (0.0, 0.0))
        shifted_pt = Point2D(x_mm=round(d_pt.x_mm + dx, 1), y_mm=round(d_pt.y_mm + dy, 1))
        target_rid = _map_ifc_point_to_room(
            Point(shifted_pt.x_mm, shifted_pt.y_mm),
            fl,
            room_polys,
            is_multistorey=is_multistorey,
            max_dist_mm=650.0,
        )
        if target_rid is None:
            continue
        doors.append(
            DoorOpening(
                id=f"IFC-D{d_idx}",
                room_id=target_rid,
                hinge=shifted_pt,
                width_mm=w_mm,
                angle_deg=round(float(d_ang) % 360.0, 1),
            )
        )

    windows: list[WindowOpening] = []
    for w_idx, w_rec in enumerate(ifc_windows or [], start=1):
        if len(w_rec) == 3:
            fl, ws_pt, we_pt = w_rec
            dx, dy = floor_offsets.get(fl, (0.0, 0.0))
            w_start = Point2D(x_mm=round(ws_pt.x_mm + dx, 1), y_mm=round(ws_pt.y_mm + dy, 1))
            w_end = Point2D(x_mm=round(we_pt.x_mm + dx, 1), y_mm=round(we_pt.y_mm + dy, 1))
            wx, wy = (w_start.x_mm + w_end.x_mm) * 0.5, (w_start.y_mm + w_end.y_mm) * 0.5
        else:
            fl, w_pt = w_rec
            dx, dy = floor_offsets.get(fl, (0.0, 0.0))
            wx, wy = round(w_pt.x_mm + dx, 1), round(w_pt.y_mm + dy, 1)
            w_start = Point2D(x_mm=wx - 450.0, y_mm=wy)
            w_end = Point2D(x_mm=wx + 450.0, y_mm=wy)
        target_rid = _map_ifc_point_to_room(
            Point(wx, wy),
            fl,
            room_polys,
            is_multistorey=is_multistorey,
            max_dist_mm=750.0,
        )
        if target_rid is None:
            continue
        windows.append(
            WindowOpening(
                id=f"IFC-WIN{w_idx}",
                room_id=target_rid,
                start=w_start,
                end=w_end,
            )
        )

    # Map IFC architectural element signs (furniture, stairs, lifts, sanitary) into rooms
    signs_by_room: dict[str, list[ArchitecturalSign]] = defaultdict(list)
    for fl, sign in element_signs or []:
        dx, dy = floor_offsets.get(fl, (0.0, 0.0))
        sx = round(sign.centroid_mm.x_mm + dx, 1)
        sy = round(sign.centroid_mm.y_mm + dy, 1)
        target_rid = _map_ifc_point_to_room(
            Point(sx, sy),
            fl,
            room_polys,
            is_multistorey=is_multistorey,
            max_dist_mm=700.0,
        )
        if target_rid is not None:
            signs_by_room[target_rid].append(
                ArchitecturalSign(
                    sign_type=sign.sign_type,
                    room_vote=sign.room_vote,
                    weight=sign.weight,
                    centroid_mm=Point2D(x_mm=sx, y_mm=sy),
                    evidence=sign.evidence,
                    fixture_hint=sign.fixture_hint,
                    furniture_hint=sign.furniture_hint,
                )
            )

    if len(locked_room_ids) < len(rooms) or signs_by_room:
        enhance_rooms_with_arch_understanding(
            rooms=rooms,
            room_polys={rid: poly for rid, _fl, poly in room_polys},
            doors=doors,
            windows=windows,
            signs_by_room=signs_by_room,
            locked_room_ids=locked_room_ids,
            std=std,
            flags=flags,
            source_hint=project_name,
            allow_topology_inference=bool(element_signs is not None or ifc_doors is not None),
        )

    from cyelec.ingest.plan_splitter import select_accessible_db_location

    poly_by_room_id = {rid: poly for rid, _fl, poly in room_polys}
    sub_boards: list[SubBoardSpec] = []
    active_floors = [fl for fl in ordered_floors if floor_rooms_map.get(fl)]
    if len(active_floors) >= 2:
        for f_idx, fl in enumerate(active_floors):
            fl_rooms = floor_rooms_map[fl]
            fl_polys = [
                poly_by_room_id.get(r.id, Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]))
                for r in fl_rooms
            ]
            _host, sb_loc = select_accessible_db_location(fl_rooms, fl_polys, [], doors=doors)
            sub_boards.append(
                SubBoardSpec(
                    board_id=f"DB-{fl}",
                    floor=fl,
                    parent_board_id="MDB",
                    location_mm=sb_loc,
                    submain_length_m=6.0 + 10.0 * f_idx,
                    is_three_phase=True,
                )
            )
        first_sb_loc = sub_boards[0].location_mm
        mdb_loc = Point2D(
            x_mm=max(0.0, round(first_sb_loc.x_mm - 400.0, 2)), y_mm=first_sb_loc.y_mm
        )
        db_anchor = DistributionBoardAnchor(id="MDB", location_mm=mdb_loc)
        flags.append(
            ReviewFlag(
                code="MULTIFLOOR_IFC_DETECTED",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"IFC model contains {len(active_floors)} storeys "
                    f"({', '.join(active_floors)}); "
                    f"generated MDB -> {', '.join(sb.board_id for sb in sub_boards)} hierarchy."
                ),
                requires_etek_signoff=False,
            )
        )
    elif db_location_mm is not None:
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=db_location_mm)
    else:
        all_polys = [
            poly_by_room_id.get(r.id, Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]))
            for r in rooms
        ]
        host, db_loc = select_accessible_db_location(rooms, all_polys, [], doors=doors)
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=db_loc)
        flags.append(
            ReviewFlag(
                code="DB_ANCHOR_INFERRED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    "No IfcElectricDistributionBoard found in IFC model; placed DB1 on "
                    f"accessible interior wall of {host.raw_label}."
                ),
            )
        )

    inferred_type = _infer_building_type(rooms)
    if building_type is not None:
        resolved_type = building_type
    elif len(active_floors) >= 2 and inferred_type not in (
        BuildingType.APARTMENT_BLOCK,
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    ):
        resolved_type = BuildingType.INDEPENDENT_HOUSE
    else:
        resolved_type = inferred_type

    model = BuildingModel(
        project_name=project_name,
        building_type=resolved_type,
        units="mm",
        total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 4),
        rooms=rooms,
        walls=_derive_ifc_walls(rooms),
        doors=doors,
        windows=windows,
        db_anchor=db_anchor,
        sub_boards=sub_boards,
        pv_capacity_kva=pv_capacity_kva,
        source_file=source_file,
        source_sha256=source_sha256,
    )
    return model, flags


def _configure_ifc_geom_settings(ifcopenshell_geom: Any) -> Any:
    settings = ifcopenshell_geom.settings()
    for key, val in (("use-world-coords", True), ("disable-opening-subtractions", True)):
        try:
            settings.set(key, val)
        except Exception:
            _logger.debug("IFC geom setting '%s' unavailable in this ifcopenshell build.", key)
    return settings


# Below this many entities the iterator's thread-pool start-up outweighs any gain.
_IFC_ITERATOR_MIN_ENTITIES = 8


def _ifc_geom_threads() -> int:
    raw = os.environ.get("CYELEC_IFC_GEOM_THREADS", "").strip()
    if raw.isdigit():
        return max(1, min(8, int(raw)))
    return max(1, min(2, os.cpu_count() or 1))


def _prefetch_ifc_meshes(
    ifcopenshell_geom: Any,
    settings: Any,
    ifc_file: Any,
    entities: list[Any],
    *,
    min_entities: int = _IFC_ITERATOR_MIN_ENTITIES,
) -> dict[int, tuple[tuple[float, ...], tuple[int, ...]]]:
    """Tessellate ``entities`` in one multithreaded ``ifcopenshell.geom.iterator`` pass.

    Returns ``{entity_id: (verts, faces)}`` (world coords, metres). The iterator shares the exact
    ``settings`` used by ``create_shape`` and yields bit-identical meshes; any entity missing from
    the result (or any iterator failure) transparently falls back to per-entity ``create_shape``.
    """
    if len(entities) < min_entities or not hasattr(ifcopenshell_geom, "iterator"):
        return {}
    out: dict[int, tuple[tuple[float, ...], tuple[int, ...]]] = {}
    try:
        it = ifcopenshell_geom.iterator(settings, ifc_file, _ifc_geom_threads(), include=entities)
        if not it.initialize():
            return {}
        while True:
            shp = it.get()
            geom = getattr(shp, "geometry", None)
            out[int(shp.id)] = (
                tuple(getattr(geom, "verts", None) or ()),
                tuple(getattr(geom, "faces", None) or ()),
            )
            if not it.next():
                break
    except Exception:
        _logger.debug("IFC geometry iterator unavailable; using create_shape.", exc_info=True)
        return {}
    return out


def _ifc_mesh(
    ifcopenshell_geom: Any,
    settings: Any,
    entity: Any,
    cache: dict[int, tuple[tuple[float, ...], tuple[int, ...]]],
) -> tuple[Any, Any]:
    hit = cache.get(int(entity.id()))
    if hit is not None:
        return hit
    shape: Any = ifcopenshell_geom.create_shape(settings, entity)
    geom = getattr(shape, "geometry", None)
    return (getattr(geom, "verts", None) or (), getattr(geom, "faces", None) or ())


def _file_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


_MAX_IFC_FILE_BYTES = 120 * 1024 * 1024


def ingest_ifc(
    ifc_path: Path,
    *,
    standards: StandardsBundle | None = None,
    standards_dir: Path | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    tier2_fallback: RoomClassifierFallback | None = None,
    max_spaces: int = 250,
    max_sanitary: int = 400,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Ingest an IFC2x3/IFC4/IFC4X3 file using optional LGPLv3 ifcopenshell."""
    try:
        import ifcopenshell
        import ifcopenshell.geom
        import ifcopenshell.util.unit
    except ImportError as exc:
        raise ImportError(
            "IFC ingestion requires the optional 'bim' dependency (LGPLv3 ifcopenshell). "
            "Install with: pip install 'cyelec-pipeline[bim]'"
        ) from exc

    if not ifc_path.is_file():
        raise FileNotFoundError(f"IFC file not found: {ifc_path}")
    file_bytes = ifc_path.stat().st_size
    if file_bytes > _MAX_IFC_FILE_BYTES:
        raise ValueError(
            f"Uploaded IFC '{ifc_path.name}' ({file_bytes // (1024 * 1024)} MB) exceeds the "
            f"maximum supported size of {_MAX_IFC_FILE_BYTES // (1024 * 1024)} MB."
        )

    std = standards or load_standards(standards_dir)
    sha256 = _file_sha256(ifc_path)
    try:
        ifc_file = ifcopenshell.open(str(ifc_path))
    except Exception as exc:
        raise ValueError(
            f"Uploaded IFC '{ifc_path.name}' is corrupted or unreadable: {exc}"
        ) from exc

    unit_scale_m = float(ifcopenshell.util.unit.calculate_unit_scale(ifc_file))
    to_mm = unit_scale_m * 1000.0
    settings = _configure_ifc_geom_settings(ifcopenshell.geom)
    storey_codes_by_id, _ordered_storeys = build_ifc_storey_codes(ifc_file, unit_scale_m)
    extra_flags: list[ReviewFlag] = []

    spaces: list[IfcSpaceRecord] = []
    all_ifc_spaces = list(safe_ifc_by_type(ifc_file, "IfcSpace"))
    ifc_spaces = all_ifc_spaces[:max_spaces]
    all_sanitary = list(find_ifc_sanitary_entities(ifc_file))
    sanitary = all_sanitary[:max_sanitary]
    if len(all_ifc_spaces) > max_spaces or len(all_sanitary) > max_sanitary:
        extra_flags.append(
            ReviewFlag(
                code="IFC_ENTITY_CAP_APPLIED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    f"IFC model contained {len(all_ifc_spaces)} spaces and {len(all_sanitary)} "
                    f"sanitary fixtures; bounded ingestion to {max_spaces} spaces and "
                    f"{max_sanitary} fixtures to stay within compute budget."
                ),
            )
        )
    mesh_cache = _prefetch_ifc_meshes(
        ifcopenshell.geom, settings, ifc_file, ifc_spaces + [t for t, _h in sanitary]
    )
    for sp in ifc_spaces:
        label = clean_utf8_text(
            str(
                getattr(sp, "LongName", None)
                or getattr(sp, "Description", None)
                or getattr(sp, "Name", None)
                or sp.GlobalId
            )
        )
        st = get_ifc_storey(sp)
        floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            verts, faces = _ifc_mesh(ifcopenshell.geom, settings, sp, mesh_cache)
            fp = extract_ifc_mesh_footprint_mm(verts, faces)
            if fp is None:
                continue
            poly_pts, height = fp
            spaces.append(
                IfcSpaceRecord(
                    global_id=str(sp.GlobalId),
                    name=label,
                    polygon_mm=poly_pts,
                    ceiling_height_mm=height,
                    floor=floor_code,
                )
            )
        except Exception:
            _logger.debug("Skipping IFC space with unreadable geometry.", exc_info=True)
            continue

    # Wall-polygonization fallback when BIM export omits IfcSpace room volumes
    if not spaces:
        walls_by_storey = extract_ifc_wall_segments_by_storey(
            ifc_file, settings, storey_codes_by_id
        )
        for fl_code, segs in walls_by_storey.items():
            polys = _polygonize_rooms_from_walls(segs, [], [])
            for p_idx, poly in enumerate(polys, start=1):
                ring = list(poly.exterior.coords)[:-1]
                if len(ring) < 3:
                    continue
                spaces.append(
                    IfcSpaceRecord(
                        global_id=f"WALL-{fl_code}-{p_idx}",
                        name=f"Room {p_idx}",
                        polygon_mm=[
                            Point2D(x_mm=round(float(x), 1), y_mm=round(float(y), 1))
                            for x, y in ring
                        ],
                        ceiling_height_mm=2900.0,
                        floor=fl_code,
                    )
                )
        if spaces:
            extra_flags.append(
                ReviewFlag(
                    code="IFC_ROOMS_DERIVED_FROM_WALLS",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"IFC model contained 0 IfcSpace entities; automatically derived "
                        f"{len(spaces)} room footprint(s) from IfcWall geometry. Verify room types."
                    ),
                )
            )

    # Synthesize real STAIRWELL rooms for BIM IfcStair footprints lacking dedicated stairwell spaces
    stair_fps = extract_ifc_stair_footprints_by_storey(ifc_file, settings, storey_codes_by_id)
    if stair_fps:
        added_stairs = 0
        for fl_code, s_list in stair_fps.items():
            for s_idx, (s_pts, s_h) in enumerate(s_list, start=1):
                s_poly = Polygon([(p.x_mm, p.y_mm) for p in s_pts])
                if not s_poly.is_valid or s_poly.area <= 0.0:
                    continue
                # Check if an existing IfcSpace already represents this stairwell
                covered_by_existing = False
                large_hosts: list[tuple[int, Polygon]] = []
                for sp_i, sp in enumerate(spaces):
                    if (sp.floor or "GF") != fl_code:
                        continue
                    ep = Polygon([(p.x_mm, p.y_mm) for p in sp.polygon_mm])
                    if not ep.is_valid:
                        ep = ep.buffer(0.0)
                    if not isinstance(ep, Polygon) or not ep.intersects(s_poly):
                        continue
                    inter_a = float(ep.intersection(s_poly).area)
                    if inter_a < s_poly.area * 0.35:
                        continue
                    sp_cls = classify_room_label(sp.name, std.room_templates)
                    if sp_cls.normalized_type == RoomType.STAIRWELL or ep.area <= 26_000_000.0:
                        covered_by_existing = True
                        if (
                            sp_cls.normalized_type != RoomType.STAIRWELL
                            and sp_cls.confidence < 0.75
                        ):
                            spaces[sp_i] = IfcSpaceRecord(
                                global_id=sp.global_id,
                                name="Stairwell",
                                polygon_mm=sp.polygon_mm,
                                ceiling_height_mm=sp.ceiling_height_mm,
                                floor=sp.floor,
                            )
                        break
                    large_hosts.append((sp_i, ep))
                if covered_by_existing:
                    continue
                # Carve stairwell footprint cleanly out of any giant enclosing Lobby/Atrium space.
                # If carving leaves an interior island hole (which single-ring Room polygons cannot
                # punch out), avoid duplicating a 100%-overlapping stair polygon on top of the host.
                blocked_by_hole = False
                for sp_i, ep in large_hosts:
                    carved = ep.difference(s_poly.buffer(20.0))
                    if hasattr(carved, "geoms"):
                        parts = [
                            g
                            for g in carved.geoms
                            if isinstance(g, Polygon) and g.area >= 4_000_000.0
                        ]
                        carved = max(parts, key=lambda g: g.area) if parts else ep
                    if isinstance(carved, Polygon) and len(carved.interiors) > 0:
                        blocked_by_hole = True
                        continue
                    if isinstance(carved, Polygon) and carved.is_valid and carved.area >= 4e6:
                        c_ring = list(carved.exterior.coords)[:-1]
                        if len(c_ring) >= 3:
                            spaces[sp_i] = IfcSpaceRecord(
                                global_id=spaces[sp_i].global_id,
                                name=spaces[sp_i].name,
                                polygon_mm=[
                                    Point2D(x_mm=round(float(x), 1), y_mm=round(float(y), 1))
                                    for x, y in c_ring
                                ],
                                ceiling_height_mm=spaces[sp_i].ceiling_height_mm,
                                floor=spaces[sp_i].floor,
                            )
                if blocked_by_hole:
                    continue
                spaces.append(
                    IfcSpaceRecord(
                        global_id=f"STAIR-{fl_code}-{s_idx}",
                        name="Stairwell",
                        polygon_mm=s_pts,
                        ceiling_height_mm=s_h,
                        floor=fl_code,
                    )
                )
                added_stairs += 1
        if added_stairs > 0:
            extra_flags.append(
                ReviewFlag(
                    code="IFC_STAIRWELLS_SYNTHESIZED_FROM_BIM",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"Synthesized {added_stairs} stairwell room(s) directly from BIM "
                        "IfcStair geometry lacking explicit IfcSpace volumes."
                    ),
                    requires_etek_signoff=False,
                )
            )

    fixtures: list[IfcFixtureRecord] = []
    for term, hint in sanitary:
        st = get_ifc_storey(term)
        floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            verts, _faces = _ifc_mesh(ifcopenshell.geom, settings, term, mesh_cache)
            if not verts:
                continue
            # Coarse XY bbox only (sanitary fixtures are boxed), vectorized over all vertices.
            # Element-wise ``float * 1000.0`` in float64 is bit-identical to the scalar loop.
            arr = np.asarray(verts, dtype=np.float64)
            xs_a = arr[0::3] * 1000.0
            ys_a = arr[1::3] * 1000.0
            if len(ys_a) != len(xs_a):
                raise IndexError("IFC vertex buffer length is not a multiple of 3")
            minx, maxx = float(xs_a.min()), float(xs_a.max())
            miny, maxy = float(ys_a.min()), float(ys_a.max())
            fixtures.append(
                IfcFixtureRecord(
                    global_id=str(term.GlobalId),
                    predefined_type=hint,
                    polygon_mm=[
                        Point2D(x_mm=round(minx, 2), y_mm=round(miny, 2)),
                        Point2D(x_mm=round(maxx, 2), y_mm=round(miny, 2)),
                        Point2D(x_mm=round(maxx, 2), y_mm=round(maxy, 2)),
                        Point2D(x_mm=round(minx, 2), y_mm=round(maxy, 2)),
                    ],
                    floor=floor_code,
                )
            )
        except Exception:
            _logger.debug("Skipping IFC sanitary terminal with unreadable geometry.", exc_info=True)
            continue

    element_signs, ifc_doors, ifc_windows = extract_ifc_semantic_elements(
        ifc_file, storey_codes_by_id, to_mm
    )

    db_loc: Point2D | None = None
    for board in safe_ifc_by_type(
        ifc_file, "IfcElectricDistributionBoard", "IfcElectricDistributionPoint"
    ):
        world_pt = extract_ifc_element_xy_mm(board, to_mm)
        if world_pt is not None:
            db_loc = world_pt
            break

    raw_proj = project_name or ifc_path.stem.replace("_", " ").title()
    clean_proj = clean_utf8_text(raw_proj).strip()[:200] or "IFC Architectural Model"

    return build_model_from_ifc_records(
        spaces=spaces,
        fixtures=fixtures,
        element_signs=element_signs,
        ifc_doors=ifc_doors,
        ifc_windows=ifc_windows,
        db_location_mm=db_loc,
        project_name=clean_proj,
        building_type=building_type,
        pv_capacity_kva=pv_capacity_kva,
        source_file=str(ifc_path),
        source_sha256=sha256,
        standards=std,
        tier2_fallback=tier2_fallback,
        extra_flags=extra_flags,
    )
