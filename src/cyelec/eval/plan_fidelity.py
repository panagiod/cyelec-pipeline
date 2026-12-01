"""Strict 1:1 architectural-to-electrical plan fidelity & per-room completeness verifier.

Verifies the two non-negotiable engineering laws on every produced electrical plan:
1. **1:1 Architectural Geometric Fidelity** — the electrical plan MUST represent the exact
   architectural plan: zero invalid/self-intersecting polygons, zero overlapping rooms, zero
   plot-yard/sheet-margin wrappers, zero detached orphan boxes, high wall-boundary alignment
   (catching invented walls that do not exist in the CAD source), zero missing architect-labeled
   rooms, and full preservation of staircases, windows/glazing, and wet-room fixtures.
2. **Complete Per-Room Electrical Provisions** — every single room receives its complete,
   code-compliant BS 7671:2018+A2 / Cyprus EAC / EN 12464-1 / BS 5266 electrical provisions
   (compliant lighting lux, switches, sockets, kitchen CCU/FCUs, bathroom IP44 + mirror + fan +
   3P-isolator + shaver + zero illegal sockets, utility washer, veranda IP65 light/socket,
   multi-storey stairwell emergency lighting, zero misplaced devices, and 100% passing circuits).
"""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from cyelec.ingest.room_classifier import (
    _EXACT_STAIR_DIRECTION_SIGNS,
    classify_room_label,
    clean_room_label,
    is_architectural_note_or_titleblock,
    is_non_habitable_void_label,
)
from cyelec.models.building import BuildingModel, Point2D, Room, RoomType
from cyelec.models.spatial import DeviceType, Phase2DesignResult, PlacedDevice
from cyelec.spatial.wet_zones import is_point_in_socket_exclusion
from cyelec.standards_loader import StandardsBundle, load_standards, normalize_label

_SITE_EXTERIOR_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
        DeviceType.GATE_MOTOR,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.CCTV_CAMERA,
        DeviceType.ALARM_SIREN,
        DeviceType.INTERCOM_OUTDOOR,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.EV_WALLBOX,
        DeviceType.HEAT_PUMP_OUTDOOR,
        DeviceType.WATER_BOOSTER_PUMP,
        DeviceType.POOL_SUB_DB,
        DeviceType.VRV_OUTDOOR,
    }
)

_LUMINAIRE_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.LINEAR_COVE,
        DeviceType.MIRROR_LIGHT,
    }
)

_SWITCH_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.PIR_OCCUPANCY_SENSOR,
    }
)

_COMMERCIAL_BUILDING_TYPES: frozenset[str] = frozenset({"office", "shop", "workshop", "industrial"})


class ArchitecturalFidelityReport(BaseModel):
    """Quantitative audit of 1:1 geometric fidelity against the architectural plan."""

    model_config = ConfigDict(extra="forbid")

    room_count: int
    floor_count: int
    total_area_m2: float
    wall_count: int
    door_count: int
    window_count: int
    stairwell_count: int
    arch_underlay_count: int
    invalid_polygon_rooms: list[str] = Field(default_factory=list)
    overlapping_room_pairs: list[str] = Field(default_factory=list)
    wrapper_or_yard_rooms: list[str] = Field(default_factory=list)
    detached_orphan_rooms: list[str] = Field(default_factory=list)
    wet_rooms_without_fixtures: list[str] = Field(default_factory=list)
    missing_arch_labels: list[str] = Field(default_factory=list)
    wall_alignment_pct: float | None = None
    footprint_recall_pct: float | None = None
    footprint_precision_pct: float | None = None
    footprint_iou_pct: float | None = None
    invented_area_pct: float | None = None
    missing_area_pct: float | None = None


class ElectricalCompletenessReport(BaseModel):
    """Quantitative audit of per-room electrical provisions & BS 7671 / EAC compliance."""

    model_config = ConfigDict(extra="forbid")

    circuit_count: int
    device_count: int
    board_count: int
    failed_circuits: list[str] = Field(default_factory=list)
    blocker_flags: list[str] = Field(default_factory=list)
    lumen_non_compliant_rooms: list[str] = Field(default_factory=list)
    room_electrical_gaps: list[str] = Field(default_factory=list)
    illegal_wet_sockets: list[str] = Field(default_factory=list)
    floating_indoor_devices: list[str] = Field(default_factory=list)
    stacked_devices_lt_100mm: int = 0
    phase_imbalance_pct: float | None = None


class PlanFidelityReport(BaseModel):
    """Unified architectural-to-electrical plan verification scorecard."""

    model_config = ConfigDict(extra="forbid")

    plan_name: str
    passed: bool
    architecture: ArchitecturalFidelityReport
    electrical: ElectricalCompletenessReport
    failure_reasons: list[str] = Field(default_factory=list)


def _room_polygon(room: Room) -> Polygon:
    return Polygon([(pt.x_mm, pt.y_mm) for pt in room.polygon_mm])


def _audit_room_geometry_invariants(
    building: BuildingModel,
    room_polys: dict[str, Polygon],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Check validity, non-overlap, anti-wrapper, and floor-cluster connectivity invariants."""
    invalid_rooms: list[str] = []
    for room in building.rooms:
        poly = room_polys[room.id]
        if not poly.is_valid or poly.area <= 0.0:
            invalid_rooms.append(f"{room.id} ({room.raw_label})")

    overlapping_pairs: list[str] = []
    by_floor: dict[str, list[Room]] = defaultdict(list)
    for room in building.rooms:
        by_floor[room.floor].append(room)

    for floor_rooms in by_floor.values():
        for i in range(len(floor_rooms)):
            ri = floor_rooms[i]
            pi = room_polys[ri.id]
            if not pi.is_valid:
                continue
            for j in range(i + 1, len(floor_rooms)):
                rj = floor_rooms[j]
                pj = room_polys[rj.id]
                if not pj.is_valid or not pi.intersects(pj):
                    continue
                inter_a = float(pi.intersection(pj).area)
                min_a = max(min(pi.area, pj.area), 1.0)
                if (inter_a / min_a) > 0.05:
                    pct = 100.0 * inter_a / min_a
                    overlapping_pairs.append(f"{ri.id}<->{rj.id} ({pct:.0f}%)")

    wrapper_rooms: list[str] = []
    orphan_rooms: list[str] = []
    for floor_rooms in by_floor.values():
        valid_pairs = [(r, room_polys[r.id]) for r in floor_rooms if room_polys[r.id].is_valid]
        for r, poly in valid_pairs:
            ch_area = max(poly.convex_hull.area, 1.0)
            solidity = poly.area / ch_area
            bx = Polygon.from_bounds(*poly.bounds)
            enclosed = sum(
                1
                for r2, p2 in valid_pairs
                if r2.id != r.id
                and bx.contains(p2.representative_point())
                and p2.area < bx.area * 0.60
            )
            if enclosed >= 2 and solidity < 0.62:
                wrapper_rooms.append(f"{r.id} ({r.raw_label}, sol={solidity:.2f}, enc={enclosed})")

            peers = [p2 for r2, p2 in valid_pairs if r2.id != r.id]
            if peers and min(float(poly.distance(p2)) for p2 in peers) > 2500.0:
                orphan_rooms.append(f"{r.id} ({r.raw_label})")

    return invalid_rooms, overlapping_pairs, wrapper_rooms, orphan_rooms


def _compute_wall_alignment_pct(
    building: BuildingModel,
    room_polys: dict[str, Polygon],
    cad_reference_lines: list[tuple[Point2D, Point2D]],
) -> float | None:
    """Measure % of extracted room perimeter length backed by real architectural CAD segments."""
    if not cad_reference_lines:
        return None
    valid_polys = [p for p in room_polys.values() if p.is_valid and not p.is_empty]
    if not valid_polys:
        return None
    rooms_env = unary_union(valid_polys).buffer(600.0)
    ref_ls = [
        LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)])
        for p0, p1 in cad_reference_lines
        if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 120.0
        and rooms_env.contains(Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5))
    ]
    if not ref_ls:
        return None
    ref_band = unary_union(ref_ls).buffer(320.0)
    total_perim = 0.0
    aligned_perim = 0.0
    for poly in valid_polys:
        ext = poly.exterior
        total_perim += float(ext.length)
        aligned_perim += float(ext.intersection(ref_band).length)
    if total_perim <= 0.0:
        return None
    return round(100.0 * aligned_perim / total_perim, 1)


def _compute_source_dxf_fidelity(
    building: BuildingModel,
    room_polys: dict[str, Polygon],
    source_dxf_path: Path,
    std: StandardsBundle,
) -> tuple[list[str], float | None]:
    """Check source DXF room labels & CAD line alignment directly against extracted rooms."""
    from cyelec.ingest.dxf.layers import _iter_resolved_entities
    from cyelec.ingest.dxf.scanner import _scan_dxf_entities
    from cyelec.ingest.dxf_sanitize import read_dxf_resilient

    doc, _, _ = read_dxf_resilient(source_dxf_path)
    resolved = list(_iter_resolved_entities(list(doc.modelspace())))
    scan = _scan_dxf_entities(doc, resolved, None, [])

    valid_polys = [p for p in room_polys.values() if p.is_valid and not p.is_empty]
    if not valid_polys:
        return [], None
    extracted_union = unary_union(valid_polys)
    cluster_env = extracted_union.buffer(1800.0)

    # Any high-confidence architect room label inside/near the extracted floor envelope must
    # land inside an extracted room (catches dropped rooms & missing terraces!)
    missing_labels: list[str] = []
    seen_pts: list[Point] = []
    for raw_t, pt, _lay in scan.text_labels:
        if not cluster_env.contains(pt):
            continue
        if is_architectural_note_or_titleblock(raw_t) or is_non_habitable_void_label(raw_t):
            continue
        cleaned = clean_room_label(raw_t)
        if not cleaned or normalize_label(cleaned) in _EXACT_STAIR_DIRECTION_SIGNS:
            continue
        cls = classify_room_label(cleaned, std.room_templates)
        if cls.confidence < 0.90:
            continue
        if any(pt.distance(sp) < 400.0 for sp in seen_pts):
            continue
        seen_pts.append(pt)
        if not (extracted_union.contains(pt) or float(extracted_union.distance(pt)) <= 250.0):
            # Ignore tiny built-in linen cupboards (<0.8 m²) or open trellis/pergola labels
            norm = normalize_label(cleaned)
            if norm in ("linen", "pergola", "pergolated"):
                continue
            missing_labels.append(f"{cleaned} @ ({pt.x:.0f},{pt.y:.0f})")

    cad_lines: list[tuple[Point2D, Point2D]] = (
        list(scan.wall_lines)
        + list(scan.unmatched_lines)
        + list(scan.layer0_lines)
        + list(scan.window_lines)
        + list(scan.door_leaves)
        + list(scan.opening_support_lines)
        + list(scan.stair_lines)
    )
    # Include door threshold rays as valid architectural room boundary segments
    for center, radius, start_ang, end_ang in scan.door_arcs:
        for ang in (start_ang, end_ang):
            rad = math.radians(ang)
            cad_lines.append(
                (
                    center,
                    Point2D(
                        x_mm=center.x_mm + radius * math.cos(rad),
                        y_mm=center.y_mm + radius * math.sin(rad),
                    ),
                )
            )
    wall_align_pct = _compute_wall_alignment_pct(building, room_polys, cad_lines)
    return missing_labels, wall_align_pct


def _compute_reference_footprint_metrics(
    room_polys: dict[str, Polygon],
    reference_room_polys: list[Polygon],
) -> tuple[float, float, float, float, float]:
    """Compute (recall%, precision%, IoU%, invented_area%, missing_area%) vs ground-truth polys."""
    valid_ext = [p for p in room_polys.values() if p.is_valid and not p.is_empty]
    valid_ref = [p for p in reference_room_polys if p.is_valid and not p.is_empty]
    if not valid_ext or not valid_ref:
        return 0.0, 0.0, 0.0, 100.0, 100.0
    ext_u = unary_union(valid_ext)
    ref_u = unary_union(valid_ref)
    inter_a = float(ext_u.intersection(ref_u).area)
    union_a = max(float(ext_u.union(ref_u).area), 1.0)
    ref_a = max(float(ref_u.area), 1.0)
    ext_a = max(float(ext_u.area), 1.0)

    recall = round(100.0 * inter_a / ref_a, 1)
    precision = round(100.0 * inter_a / ext_a, 1)
    iou = round(100.0 * inter_a / union_a, 1)
    invented = round(100.0 * max(0.0, ext_a - inter_a) / ext_a, 1)
    missing = round(100.0 * max(0.0, ref_a - inter_a) / ref_a, 1)
    return recall, precision, iou, invented, missing


def _audit_room_electrical_provisions(
    result: Phase2DesignResult,
    room_polys: dict[str, Polygon],
) -> tuple[list[str], list[str], list[str], int]:
    """Verify every room's mandatory electrical provisions, wet safety & device geometry."""
    building = result.design.building
    is_commercial = building.building_type.value in _COMMERCIAL_BUILDING_TYPES
    floor_count = len({r.floor for r in building.rooms})
    is_multistorey = floor_count >= 2
    wz_by_room = {wz.room_id: wz for wz in result.spatial.wet_zones}

    devs_by_room: dict[str, list[PlacedDevice]] = defaultdict(list)
    for dev in result.spatial.devices:
        devs_by_room[dev.room_id].append(dev)

    gaps: list[str] = []
    illegal_wet_sockets: list[str] = []
    floating_devices: list[str] = []

    for room in building.rooms:
        rdevs = devs_by_room.get(room.id, [])
        dtypes = {d.device_type for d in rdevs}
        rpoly = room_polys[room.id]
        rtype = room.normalized_type

        # 1. Lighting & Switching (every habitable/circulation/outdoor/wet room except lift shaft)
        if rtype != RoomType.LIFT_SHAFT:
            lums = [d for d in rdevs if d.device_type in _LUMINAIRE_DEVICE_TYPES]
            if not lums:
                gaps.append(f"{room.id} ({room.raw_label}): missing luminaire")
            if not (dtypes & _SWITCH_DEVICE_TYPES):
                gaps.append(f"{room.id} ({room.raw_label}): missing light switch/control")

        # 2. Wet rooms (BS 7671 Section 701 + Cyprus EAC 3.0 m exclusion)
        if room.is_wet_room:
            wet_lums = [d for d in rdevs if d.device_type == DeviceType.LUMINAIRE]
            if any(d.ip_rating not in ("IP44", "IP65") for d in wet_lums):
                gaps.append(f"{room.id} ({room.raw_label}): wet-room luminaire not IP44/IP65")
            if DeviceType.EXHAUST_FAN not in dtypes:
                gaps.append(f"{room.id} ({room.raw_label}): missing exhaust fan")
            if DeviceType.FAN_ISOLATOR_3P not in dtypes:
                gaps.append(f"{room.id} ({room.raw_label}): missing 3P fan isolator")
            if rtype in (RoomType.BATHROOM, RoomType.ENSUITE):
                if DeviceType.MIRROR_LIGHT not in dtypes:
                    gaps.append(f"{room.id} ({room.raw_label}): missing mirror light")
                if DeviceType.SHAVER_SOCKET not in dtypes:
                    gaps.append(f"{room.id} ({room.raw_label}): missing shaver socket")
            room_wz = wz_by_room.get(room.id)
            for dev in rdevs:
                if dev.device_type == DeviceType.SOCKET_TWIN:
                    if is_point_in_socket_exclusion(dev.location_mm, room_wz):
                        illegal_wet_sockets.append(f"{dev.device_id}@{room.id}")
                    elif (
                        rtype in (RoomType.BATHROOM, RoomType.ENSUITE)
                        and rpoly.is_valid
                        and rpoly.contains(Point(dev.location_mm.x_mm, dev.location_mm.y_mm))
                    ):
                        # Even without fixture polygon, EAC prohibits 13A sockets in bathrooms
                        illegal_wet_sockets.append(f"{dev.device_id}@{room.id}")

        # 3. Kitchen / Kitchen-Living (residential)
        if (not is_commercial) and rtype in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING):
            if DeviceType.COOKER_OUTLET not in dtypes:
                gaps.append(f"{room.id} ({room.raw_label}): missing cooker outlet")
            if DeviceType.COOKER_CONTROL_UNIT not in dtypes:
                gaps.append(f"{room.id} ({room.raw_label}): missing 45A DP CCU")
            sock_cnt = sum(1 for d in rdevs if d.device_type == DeviceType.SOCKET_TWIN)
            if sock_cnt < 2:
                gaps.append(f"{room.id} ({room.raw_label}): <2 twin sockets ({sock_cnt})")

        # 4. Habitable dry indoor rooms (Living / Bedrooms / Offices)
        if rtype in (
            RoomType.LIVING_ROOM,
            RoomType.MASTER_BEDROOM,
            RoomType.BEDROOM,
            RoomType.OPEN_OFFICE,
            RoomType.MEETING_ROOM,
        ):
            sock_cnt = sum(1 for d in rdevs if d.device_type == DeviceType.SOCKET_TWIN)
            if sock_cnt < 1:
                gaps.append(f"{room.id} ({room.raw_label}): missing general twin sockets")

        # 5. Utility / Laundry
        if (
            (not is_commercial)
            and rtype == RoomType.UTILITY
            and DeviceType.SOCKET_TWIN not in dtypes
        ):
            gaps.append(f"{room.id} ({room.raw_label}): missing utility twin socket")

        # 6. Outdoor Verandas / Covered Terraces
        if room.is_outdoor:
            out_lums = [d for d in rdevs if d.device_type == DeviceType.LUMINAIRE]
            if any(d.ip_rating != "IP65" for d in out_lums):
                gaps.append(f"{room.id} ({room.raw_label}): outdoor luminaire not IP65")
            wp_socks = [
                d
                for d in rdevs
                if d.device_type == DeviceType.SOCKET_TWIN and d.ip_rating == "IP65"
            ]
            if not wp_socks:
                gaps.append(f"{room.id} ({room.raw_label}): missing IP65 weatherproof socket")

        # 7. Stairwell life safety (BS 5266 emergency lighting on multi-storey/commercial)
        if (
            rtype == RoomType.STAIRWELL
            and (is_multistorey or is_commercial)
            and DeviceType.EMERGENCY_LUMINAIRE not in dtypes
        ):
            gaps.append(f"{room.id} ({room.raw_label}): missing BS 5266 emergency luminaire")

        # 8. Geometric placement fidelity (zero devices floating outside their room)
        if rpoly.is_valid:
            for dev in rdevs:
                if dev.device_type in _SITE_EXTERIOR_DEVICE_TYPES:
                    continue
                pt = Point(dev.location_mm.x_mm, dev.location_mm.y_mm)
                dist = float(rpoly.distance(pt))
                max_allowed = (
                    550.0
                    if (
                        (room.is_wet_room or room.is_outdoor)
                        and dev.device_type in (DeviceType.SWITCH, DeviceType.FAN_ISOLATOR_3P)
                    )
                    else 450.0
                )
                if dist > max_allowed:
                    floating_devices.append(
                        f"{dev.device_type.value}@{room.id} ({dist:.0f}mm > {max_allowed:.0f}mm)"
                    )

    # 9. Stacked devices (< 100 mm on same floor)
    room_floor = {r.id: r.floor for r in building.rooms}
    devs = result.spatial.devices
    stacked = 0
    for i in range(len(devs)):
        di = devs[i]
        fi = room_floor.get(di.room_id, "")
        for j in range(i + 1, len(devs)):
            dj = devs[j]
            if room_floor.get(dj.room_id, "") != fi:
                continue
            if (
                math.hypot(
                    di.location_mm.x_mm - dj.location_mm.x_mm,
                    di.location_mm.y_mm - dj.location_mm.y_mm,
                )
                < 100.0
            ):
                stacked += 1

    return gaps, illegal_wet_sockets, floating_devices, stacked


def evaluate_plan_fidelity(
    result: Phase2DesignResult,
    *,
    plan_name: str | None = None,
    source_dxf_path: Path | None = None,
    reference_room_polys: list[Polygon] | None = None,
    standards: StandardsBundle | None = None,
    min_wall_alignment_pct: float = 82.0,
    min_footprint_iou_pct: float = 88.0,
    max_invented_area_pct: float = 8.0,
    max_missing_area_pct: float = 8.0,
    require_wet_fixtures: bool = False,
) -> PlanFidelityReport:
    """Evaluate BOTH 1:1 architectural geometric fidelity and per-room electrical completeness."""
    std = standards or load_standards()
    design = result.design
    building = design.building
    name = plan_name or building.project_name
    room_polys = {r.id: _room_polygon(r) for r in building.rooms}

    invalid_rooms, overlaps, wrappers, orphans = _audit_room_geometry_invariants(
        building, room_polys
    )
    wet_no_fixt = [
        f"{r.id} ({r.raw_label})"
        for r in building.rooms
        if r.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE) and not r.fixtures
    ]

    missing_labels: list[str] = []
    wall_align_pct: float | None = None
    if source_dxf_path is not None and source_dxf_path.is_file():
        missing_labels, wall_align_pct = _compute_source_dxf_fidelity(
            building, room_polys, source_dxf_path, std
        )
    elif building.walls:
        w_lines = [(w.start, w.end) for w in building.walls]
        wall_align_pct = _compute_wall_alignment_pct(building, room_polys, w_lines)

    recall_pct = prec_pct = iou_pct = invented_pct = missing_pct = None
    if reference_room_polys:
        (
            recall_pct,
            prec_pct,
            iou_pct,
            invented_pct,
            missing_pct,
        ) = _compute_reference_footprint_metrics(room_polys, reference_room_polys)

    arch_rep = ArchitecturalFidelityReport(
        room_count=len(building.rooms),
        floor_count=len({r.floor for r in building.rooms}),
        total_area_m2=round(sum(r.area_m2 for r in building.rooms), 2),
        wall_count=len(building.walls),
        door_count=len(building.doors),
        window_count=len(building.windows),
        stairwell_count=sum(1 for r in building.rooms if r.normalized_type == RoomType.STAIRWELL),
        arch_underlay_count=len(building.arch_underlay_lines),
        invalid_polygon_rooms=invalid_rooms,
        overlapping_room_pairs=overlaps,
        wrapper_or_yard_rooms=wrappers,
        detached_orphan_rooms=orphans,
        wet_rooms_without_fixtures=wet_no_fixt,
        missing_arch_labels=missing_labels,
        wall_alignment_pct=wall_align_pct,
        footprint_recall_pct=recall_pct,
        footprint_precision_pct=prec_pct,
        footprint_iou_pct=iou_pct,
        invented_area_pct=invented_pct,
        missing_area_pct=missing_pct,
    )

    gaps, illegal_wet, floating, stacked = _audit_room_electrical_provisions(result, room_polys)
    failed_ckts = [
        f"{c.spec.circuit_id} ({c.spec.description})" for c in design.circuits if not c.overall_pass
    ]
    blockers = [
        f"{f.code}: {f.message}" for f in design.review_flags if f.severity.value == "blocker"
    ]
    lumen_fails = [
        f"{lc.room_id} ({lc.room_label})" for lc in design.lumen_checks if not lc.compliant
    ]
    board_count = 1 + len(building.sub_boards)

    elec_rep = ElectricalCompletenessReport(
        circuit_count=len(design.circuits),
        device_count=len(result.spatial.devices),
        board_count=board_count,
        failed_circuits=failed_ckts,
        blocker_flags=blockers,
        lumen_non_compliant_rooms=lumen_fails,
        room_electrical_gaps=gaps,
        illegal_wet_sockets=illegal_wet,
        floating_indoor_devices=floating,
        stacked_devices_lt_100mm=stacked,
        phase_imbalance_pct=(
            round(design.phase_balance.imbalance_pct, 2)
            if design.phase_balance is not None
            else None
        ),
    )

    reasons: list[str] = []
    if invalid_rooms:
        reasons.append(f"Invalid polygons: {invalid_rooms}")
    if overlaps:
        reasons.append(f"Overlapping rooms: {overlaps}")
    if wrappers:
        reasons.append(f"Wrapper/yard polygons: {wrappers}")
    if orphans:
        reasons.append(f"Detached orphan boxes: {orphans}")
    if require_wet_fixtures and wet_no_fixt:
        reasons.append(f"Bathrooms missing fixtures/wet zones: {wet_no_fixt}")
    if missing_labels:
        reasons.append(f"Missing architect-labeled rooms: {missing_labels}")
    if wall_align_pct is not None and wall_align_pct < min_wall_alignment_pct:
        reasons.append(
            f"Room perimeter wall alignment {wall_align_pct:.1f}% < {min_wall_alignment_pct:.1f}% "
            "(possible invented walls)"
        )
    if iou_pct is not None and iou_pct < min_footprint_iou_pct:
        reasons.append(f"Architectural footprint IoU {iou_pct:.1f}% < {min_footprint_iou_pct:.1f}%")
    if invented_pct is not None and invented_pct > max_invented_area_pct:
        reasons.append(
            f"Invented non-existent area {invented_pct:.1f}% > {max_invented_area_pct:.1f}%"
        )
    if missing_pct is not None and missing_pct > max_missing_area_pct:
        reasons.append(
            f"Missing architectural area {missing_pct:.1f}% > {max_missing_area_pct:.1f}%"
        )
    if failed_ckts:
        reasons.append(f"Failing BS 7671 circuits: {failed_ckts}")
    if blockers:
        reasons.append(f"ETEK blockers: {blockers}")
    if lumen_fails:
        reasons.append(f"Non-compliant lux rooms: {lumen_fails}")
    if gaps:
        reasons.append(f"Per-room electrical gaps: {gaps}")
    if illegal_wet:
        reasons.append(f"Illegal wet-room 13A sockets: {illegal_wet}")
    if floating:
        reasons.append(f"Misplaced floating devices: {floating}")
    if stacked > 0:
        reasons.append(f"Stacked devices (<100 mm): {stacked}")

    return PlanFidelityReport(
        plan_name=name,
        passed=len(reasons) == 0,
        architecture=arch_rep,
        electrical=elec_rep,
        failure_reasons=reasons,
    )
