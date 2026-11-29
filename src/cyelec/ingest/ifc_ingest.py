"""Optional IFC2x3/IFC4/IFC4X3 BIM ingestion module backed by LGPLv3 ifcopenshell."""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from shapely.geometry import Point, Polygon

from cyelec.ingest.dxf.geometry import _infer_building_type, _polygonize_rooms_from_walls
from cyelec.ingest.ifc_geometry import (
    build_ifc_storey_codes,
    extract_ifc_mesh_footprint_mm,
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
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, load_standards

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


def build_model_from_ifc_records(
    *,
    spaces: list[IfcSpaceRecord],
    fixtures: list[IfcFixtureRecord] | None = None,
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
    """Convert extracted IFC space & sanitary records into a validated BuildingModel."""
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
        c: Point = fpoly.centroid
        target_rid: str | None = None
        for rid, rfl, rpoly in room_polys:
            if is_multistorey and rfl != fl:
                continue
            if rpoly.contains(c) or rpoly.touches(c):
                target_rid = rid
                break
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

    sub_boards: list[SubBoardSpec] = []
    active_floors = [fl for fl in ordered_floors if floor_rooms_map.get(fl)]
    if len(active_floors) >= 2:
        for f_idx, fl in enumerate(active_floors):
            host = _pick_dry_db_room(floor_rooms_map[fl])
            sub_boards.append(
                SubBoardSpec(
                    board_id=f"DB-{fl}",
                    floor=fl,
                    parent_board_id="MDB",
                    location_mm=host.centroid_mm(),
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
        host = _pick_dry_db_room(rooms)
        db_anchor = DistributionBoardAnchor(id="DB1", location_mm=host.centroid_mm())
        flags.append(
            ReviewFlag(
                code="DB_ANCHOR_INFERRED",
                severity=ReviewSeverity.WARNING,
                category="geometry",
                message=(
                    "No IfcElectricDistributionBoard found in IFC model; placed DB1 at "
                    f"{host.raw_label} centroid."
                ),
            )
        )

    inferred_type = _infer_building_type(rooms)
    if building_type is not None:
        resolved_type = building_type
    elif len(active_floors) >= 2 and inferred_type not in (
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


def ingest_ifc(
    ifc_path: Path,
    *,
    standards: StandardsBundle | None = None,
    standards_dir: Path | None = None,
    project_name: str | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    tier2_fallback: RoomClassifierFallback | None = None,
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

    std = standards or load_standards(standards_dir)
    sha256 = hashlib.sha256(ifc_path.read_bytes()).hexdigest()
    ifc_file = ifcopenshell.open(str(ifc_path))

    unit_scale_m = float(ifcopenshell.util.unit.calculate_unit_scale(ifc_file))
    to_mm = unit_scale_m * 1000.0
    settings = _configure_ifc_geom_settings(ifcopenshell.geom)
    storey_codes_by_id, _ordered_storeys = build_ifc_storey_codes(ifc_file, unit_scale_m)
    extra_flags: list[ReviewFlag] = []

    spaces: list[IfcSpaceRecord] = []
    for sp in safe_ifc_by_type(ifc_file, "IfcSpace"):
        label = str(getattr(sp, "LongName", None) or getattr(sp, "Name", None) or sp.GlobalId)
        st = get_ifc_storey(sp)
        floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            shape: Any = ifcopenshell.geom.create_shape(settings, sp)
            geom = getattr(shape, "geometry", None)
            verts = getattr(geom, "verts", None) or ()
            faces = getattr(geom, "faces", None) or ()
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

    fixtures: list[IfcFixtureRecord] = []
    for term, hint in find_ifc_sanitary_entities(ifc_file):
        st = get_ifc_storey(term)
        floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            shape = ifcopenshell.geom.create_shape(settings, term)
            geom = getattr(shape, "geometry", None)
            verts = getattr(geom, "verts", None) or ()
            if not verts:
                continue
            xs = [float(verts[i]) * 1000.0 for i in range(0, len(verts), 3)]
            ys = [float(verts[i + 1]) * 1000.0 for i in range(0, len(verts), 3)]
            minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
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

    db_loc: Point2D | None = None
    for board in safe_ifc_by_type(
        ifc_file, "IfcElectricDistributionBoard", "IfcElectricDistributionPoint"
    ):
        placement = getattr(board, "ObjectPlacement", None)
        rel = getattr(placement, "RelativePlacement", None)
        loc = getattr(rel, "Location", None)
        coords = getattr(loc, "Coordinates", None)
        if coords and len(coords) >= 2:
            db_loc = Point2D(
                x_mm=round(float(coords[0]) * to_mm, 2),
                y_mm=round(float(coords[1]) * to_mm, 2),
            )
            break

    return build_model_from_ifc_records(
        spaces=spaces,
        fixtures=fixtures,
        db_location_mm=db_loc,
        project_name=project_name or ifc_path.stem.replace("_", " ").title(),
        building_type=building_type,
        pv_capacity_kva=pv_capacity_kva,
        source_file=str(ifc_path),
        source_sha256=sha256,
        standards=std,
        tier2_fallback=tier2_fallback,
        extra_flags=extra_flags,
    )
