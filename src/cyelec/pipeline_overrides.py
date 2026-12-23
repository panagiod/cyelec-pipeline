"""Engineer override application (S1 room types, S2 anchors, S3 devices & corridor grouping).

Import DAG invariant: sits strictly below ``cyelec.pipeline``.
"""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    Point2D,
)
from cyelec.models.electrical import (
    CircuitSpec,
    DesignOverrides,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.models.spatial import (
    DeviceType,
    PlacedDevice,
    RoomWetZones,
    RoutedCircuit,
)
from cyelec.pipeline_boards import _COMMERCIAL_BUILDING_TYPES
from cyelec.solver.tree_overrides import apply_switch_group_overrides
from cyelec.standards_loader import StandardsBundle


def _apply_s1_room_type_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply room-type reclassification overrides (invalidates S1 wet zones onward)."""
    if overrides is None or not overrides.room_type_overrides:
        return building, []
    flags: list[ReviewFlag] = []
    new_rooms = []
    for room in building.rooms:
        new_type = overrides.room_type_overrides.get(room.id)
        if new_type is not None and new_type != room.normalized_type:
            tmpl = standards.room_templates.rooms[new_type]
            new_rooms.append(
                room.model_copy(
                    update={
                        "normalized_type": new_type,
                        "is_wet_room": tmpl.is_wet_room,
                        "is_outdoor": tmpl.is_outdoor,
                    }
                )
            )
            flags.append(
                ReviewFlag(
                    code="ROOM_TYPE_OVERRIDDEN",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"Room {room.id} ('{room.raw_label}') reclassified by engineer "
                        f"override: {room.normalized_type.value} -> {new_type.value}."
                    ),
                )
            )
        else:
            new_rooms.append(room)
    return building.model_copy(update={"rooms": new_rooms}), flags


def _apply_s2_building_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply ceiling-height, DB anchor, and service-anchor overrides (invalidates S2 onward)."""
    if overrides is None:
        return building, []
    flags: list[ReviewFlag] = []
    updated = building

    if overrides.room_ceiling_overrides_mm:
        new_rooms = []
        for room in updated.rooms:
            new_h = overrides.room_ceiling_overrides_mm.get(room.id)
            if new_h is not None and 2000.0 <= new_h <= 12000.0 and new_h != room.ceiling_height_mm:
                new_rooms.append(room.model_copy(update={"ceiling_height_mm": float(new_h)}))
                flags.append(
                    ReviewFlag(
                        code="ROOM_CEILING_OVERRIDDEN",
                        severity=ReviewSeverity.INFO,
                        category="geometry",
                        message=(
                            f"Room {room.id} ('{room.raw_label}') ceiling height overridden by "
                            f"engineer: {room.ceiling_height_mm:.0f} mm -> {new_h:.0f} mm."
                        ),
                    )
                )
            else:
                new_rooms.append(room)
        updated = updated.model_copy(update={"rooms": new_rooms})

    if overrides.db_location_override_mm is not None:
        loc = overrides.db_location_override_mm
        updated = updated.model_copy(
            update={
                "db_anchor": updated.db_anchor.model_copy(
                    update={"location_mm": loc, "wall_id": None}
                )
            }
        )
        flags.append(
            ReviewFlag(
                code="DB_LOCATION_OVERRIDDEN",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Main distribution board {updated.db_anchor.id} relocated by engineer "
                    f"override to ({loc.x_mm:.0f}, {loc.y_mm:.0f} mm); all conduits re-routed."
                ),
            )
        )

    for anchor_name, loc_ov in (
        ("EAC Meter Cabinet", overrides.meter_location_override_mm),
        ("TT Earth Pit", overrides.earth_pit_location_override_mm),
        ("9U Telecom Cabinet", overrides.telecom_location_override_mm),
    ):
        if loc_ov is not None:
            flags.append(
                ReviewFlag(
                    code="ANCHOR_LOCATION_OVERRIDDEN",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"{anchor_name} relocated by engineer override to "
                        f"({loc_ov.x_mm:.0f}, {loc_ov.y_mm:.0f} mm)."
                    ),
                )
            )

    return updated, flags


def _apply_building_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply Pass-2 room-type and DB/anchor overrides before spatial & electrical solving."""
    if overrides is None:
        return building, []
    b1, f1 = _apply_s1_room_type_overrides(building, overrides, standards)
    b2, f2 = _apply_s2_building_overrides(b1, overrides)
    return b2, [*f1, *f2]


def _point_in_poly_mm(x_mm: float, y_mm: float, poly: list[Point2D]) -> bool:
    """Standard ray-casting point-in-polygon check in architectural mm coordinates."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i].x_mm, poly[i].y_mm
        xj, yj = poly[j].x_mm, poly[j].y_mm
        if ((yi > y_mm) != (yj > y_mm)) and (
            x_mm < (xj - xi) * (y_mm - yi) / ((yj - yi) or 1e-9) + xi
        ):
            inside = not inside
        j = i
    return inside


def _resolve_room_id_for_point(
    building: BuildingModel,
    preferred_room_id: str,
    x_mm: float,
    y_mm: float,
    *,
    floor_filter: str | None = None,
) -> str:
    """Resolve enclosing room ID for an engineer-placed/moved device, respecting active floor."""
    room_ids = {r.id for r in building.rooms}
    if preferred_room_id and preferred_room_id in room_ids:
        return preferred_room_id
    candidates = (
        [r for r in building.rooms if r.floor == floor_filter]
        if floor_filter
        else list(building.rooms)
    )
    if not candidates:
        candidates = list(building.rooms)
    for room in candidates:
        if _point_in_poly_mm(x_mm, y_mm, room.polygon_mm):
            return room.id
    if not candidates:
        return preferred_room_id or "R1"
    nearest = min(
        candidates,
        key=lambda r: math.hypot(r.centroid_mm().x_mm - x_mm, r.centroid_mm().y_mm - y_mm),
    )
    return nearest.id


_DEFAULT_CUSTOM_HEIGHT_MM: dict[DeviceType, float] = {
    DeviceType.LUMINAIRE: 2900.0,
    DeviceType.PENDANT_LIGHT: 2400.0,
    DeviceType.EMERGENCY_LUMINAIRE: 2900.0,
    DeviceType.EXIT_SIGN: 2300.0,
    DeviceType.SMOKE_DETECTOR: 2900.0,
    DeviceType.HEAT_DETECTOR: 2900.0,
    DeviceType.WIFI_AP: 2900.0,
    DeviceType.PIR_OCCUPANCY_SENSOR: 2900.0,
    DeviceType.SWITCH: 1200.0,
    DeviceType.DIMMER_SWITCH: 1200.0,
    DeviceType.SHUTTER_SWITCH: 1200.0,
    DeviceType.SHAVER_SOCKET: 1200.0,
    DeviceType.KNX_KEYPAD: 1200.0,
    DeviceType.FIRE_CALL_POINT: 1400.0,
    DeviceType.SOCKET_TWIN: 450.0,
    DeviceType.DATA_RJ45: 450.0,
    DeviceType.TV_OUTLET: 450.0,
    DeviceType.SPLIT_AC: 2200.0,
    DeviceType.FAN_ISOLATOR_3P: 2200.0,
    DeviceType.EXHAUST_FAN: 2400.0,
    DeviceType.MIRROR_LIGHT: 2000.0,
    DeviceType.WALL_SCONCE: 1800.0,
    DeviceType.COOKER_CONTROL_UNIT: 1150.0,
    DeviceType.WATER_HEATER_DP_SWITCH: 1200.0,
    DeviceType.KITCHEN_FCU: 1150.0,
    DeviceType.EV_WALLBOX: 1200.0,
}


_SOCKET_WET_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SOCKET_TWIN,
        DeviceType.EXTERIOR_SOCKET_IP65,
    }
)
_SWITCH_ZONE2_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.SPLIT_AC,
        DeviceType.SHUTTER_SWITCH,
        DeviceType.WATER_HEATER_DP_SWITCH,
        DeviceType.HEATER_DP_SWITCH,
        DeviceType.COOKER_CONTROL_UNIT,
        DeviceType.KITCHEN_FCU,
        DeviceType.ROOM_THERMOSTAT,
    }
)
_LUMINAIRE_ZONE1_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
    }
)


def _check_wet_zone_override_violation(
    dev: PlacedDevice,
    prepared_by_room: dict[str, object],
    *,
    action_verb: str,
) -> ReviewFlag | None:
    """Validate an engineer-moved/added device against BS 7671 Section 701 wet zones."""
    from cyelec.spatial.wet_zones import PreparedWetZone

    pwz = prepared_by_room.get(dev.room_id)
    if not isinstance(pwz, PreparedWetZone):
        return None
    zclass = pwz.classify_xy(dev.location_mm.x_mm, dev.location_mm.y_mm)
    if zclass == "outside":
        return None
    dt = dev.device_type
    if dt in _SOCKET_WET_EXCLUDED_TYPES and zclass in (
        "zone_0",
        "zone_1",
        "zone_2",
        "socket_exclusion",
    ):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Section 701 / Reg 701.512.3",
            message=(
                f"Engineer {action_verb} socket '{dev.device_id}' ({dt.value}) inside "
                f"bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; standard "
                "230V socket-outlets are prohibited inside the Section 701 exclusion zone."
            ),
            requires_etek_signoff=True,
        )
    if dt in _SWITCH_ZONE2_EXCLUDED_TYPES and zclass in ("zone_0", "zone_1", "zone_2"):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Reg 701.512.3",
            message=(
                f"Engineer {action_verb} switchgear/accessory '{dev.device_id}' ({dt.value}) "
                f"inside bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; "
                "relocate outside Zone 2 or use SELV/pull-cord."
            ),
            requires_etek_signoff=True,
        )
    if dt in _LUMINAIRE_ZONE1_EXCLUDED_TYPES and zclass in ("zone_0", "zone_1"):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Reg 701.512.2",
            message=(
                f"Engineer {action_verb} luminaire '{dev.device_id}' ({dt.value}) inside "
                f"bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; verify IPX4/SELV "
                "Zone 1 luminaire rating or relocate outside Zone 1."
            ),
            requires_etek_signoff=True,
        )
    return None


def _apply_device_overrides(
    building: BuildingModel,
    placed_devices: list[PlacedDevice],
    overrides: DesignOverrides | None,
    *,
    wet_zones: list[RoomWetZones] | None = None,
) -> tuple[list[PlacedDevice], dict[str, str], list[ReviewFlag]]:
    """Apply interactive CAD device delete, move, add & circuit reassignment overrides."""
    if overrides is None:
        return placed_devices, {}, []

    from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
    from cyelec.spatial.wet_zones import prepare_wet_zone

    flags: list[ReviewFlag] = []
    explicit_circuit_map: dict[str, str] = dict(overrides.device_circuit_overrides)
    rotation_map = overrides.device_rotation_overrides_deg
    deleted_set = set(overrides.deleted_device_ids)
    moved_map = overrides.moved_devices_mm
    rooms_by_id = {r.id: r for r in building.rooms}
    prepared_wz_by_room: dict[str, object] = (
        {wz.room_id: prepare_wet_zone(wz) for wz in wet_zones} if wet_zones else {}
    )

    out: list[PlacedDevice] = []
    removed_ids: list[str] = []
    moved_ids: list[str] = []
    rotated_ids: list[str] = []

    for dev in placed_devices:
        if dev.device_id in deleted_set:
            removed_ids.append(dev.device_id)
            continue
        has_rot_ovr = dev.device_id in rotation_map
        if dev.device_id in moved_map:
            new_pt = moved_map[dev.device_id]
            orig_room = rooms_by_id.get(dev.room_id)
            orig_floor = orig_room.floor if orig_room is not None else None
            new_rid = _resolve_room_id_for_point(
                building, "", new_pt.x_mm, new_pt.y_mm, floor_filter=orig_floor
            )
            new_room = rooms_by_id.get(new_rid)
            if has_rot_ovr:
                new_ang = round(float(rotation_map[dev.device_id]) % 360.0, 1)
                rotated_ids.append(dev.device_id)
            else:
                new_ang = compute_smart_wall_angle_deg(
                    building, new_room, new_pt.x_mm, new_pt.y_mm, floor_filter=orig_floor
                )
            moved_dev = dev.model_copy(
                update={
                    "location_mm": new_pt,
                    "room_id": new_rid,
                    "wall_angle_deg": new_ang,
                    "rotation_is_manual": has_rot_ovr,
                }
            )
            out.append(moved_dev)
            moved_ids.append(dev.device_id)
            wz_flag = _check_wet_zone_override_violation(
                moved_dev, prepared_wz_by_room, action_verb="moved"
            )
            if wz_flag is not None:
                flags.append(wz_flag)
        elif has_rot_ovr:
            new_ang = round(float(rotation_map[dev.device_id]) % 360.0, 1)
            out.append(
                dev.model_copy(update={"wall_angle_deg": new_ang, "rotation_is_manual": True})
            )
            rotated_ids.append(dev.device_id)
        else:
            out.append(dev)

    if removed_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_DELETED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer removed {len(removed_ids)} auto-placed device(s) in CAD Workbench: "
                    f"{', '.join(removed_ids[:8])}{'…' if len(removed_ids) > 8 else ''}."
                ),
            )
        )
    if moved_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_MOVED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer relocated {len(moved_ids)} device(s) on plan; conduits & lengths "
                    f"re-routed ({', '.join(moved_ids[:8])}{'…' if len(moved_ids) > 8 else ''})."
                ),
            )
        )

    existing_ids = {d.device_id for d in out}
    added_ids: list[str] = []
    for spec in overrides.custom_devices:
        try:
            dt = DeviceType(spec.device_type)
        except ValueError:
            flags.append(
                ReviewFlag(
                    code="CUSTOM_DEVICE_TYPE_INVALID",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Ignored custom device '{spec.device_id}': unknown device_type "
                        f"'{spec.device_type}'."
                    ),
                )
            )
            continue
        rid = _resolve_room_id_for_point(
            building, spec.room_id, spec.x_mm, spec.y_mm, floor_filter=spec.floor
        )
        room = rooms_by_id.get(rid)
        is_wet = bool(room and room.is_wet_room)
        is_ext = bool(room and room.is_outdoor)
        ip = "IP65" if is_ext else ("IP44" if is_wet else "IP20")
        mh = (
            spec.mounting_height_mm
            if spec.mounting_height_mm is not None
            else _DEFAULT_CUSTOM_HEIGHT_MM.get(dt, 1200.0)
        )
        dev_id = spec.device_id
        if dev_id in existing_ids:
            dev_id = f"{dev_id}_c{len(added_ids) + 1}"
        existing_ids.add(dev_id)

        if dev_id in rotation_map:
            wall_ang = round(float(rotation_map[dev_id]) % 360.0, 1)
            rot_manual = True
            rotated_ids.append(dev_id)
        elif spec.wall_angle_deg is not None:
            wall_ang = round(float(spec.wall_angle_deg) % 360.0, 1)
            rot_manual = True
        else:
            wall_ang = compute_smart_wall_angle_deg(
                building, room, spec.x_mm, spec.y_mm, floor_filter=spec.floor
            )
            rot_manual = False

        is_light = dt in (
            DeviceType.LUMINAIRE,
            DeviceType.PENDANT_LIGHT,
            DeviceType.WALL_SCONCE,
            DeviceType.MIRROR_LIGHT,
        )
        default_lbl = dt.value.replace("_", " ").title()
        clean_spec_lbl = spec.label.strip()[:48] if spec.label else ""
        has_custom_lbl = bool(clean_spec_lbl and clean_spec_lbl.lower() != default_lbl.lower())
        placed = PlacedDevice(
            device_id=dev_id,
            room_id=rid,
            device_type=dt,
            label=clean_spec_lbl or default_lbl,
            label_is_custom=has_custom_lbl,
            location_mm=Point2D(x_mm=spec.x_mm, y_mm=spec.y_mm),
            mounting_height_mm=mh,
            wall_angle_deg=wall_ang,
            rotation_is_manual=rot_manual,
            ip_rating=ip,
            luminaire_wattage_w=12.0 if is_light else None,
            luminaire_fixture_type="LED Downlight (Engineer Added)" if is_light else None,
            lumens=1100 if is_light else None,
        )
        out.append(placed)
        added_ids.append(dev_id)
        wz_flag = _check_wet_zone_override_violation(
            placed, prepared_wz_by_room, action_verb="placed"
        )
        if wz_flag is not None:
            flags.append(wz_flag)
        if spec.circuit_id:
            explicit_circuit_map[dev_id] = spec.circuit_id

    if rotated_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_ROTATED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer manually oriented {len(rotated_ids)} symbol(s) on plan "
                    f"({', '.join(rotated_ids[:8])}{'…' if len(rotated_ids) > 8 else ''})."
                ),
            )
        )

    if added_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_ADDED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer added {len(added_ids)} custom device(s) via CAD symbol palette: "
                    f"{', '.join(added_ids[:8])}{'…' if len(added_ids) > 8 else ''}."
                ),
            )
        )
    if explicit_circuit_map:
        flags.append(
            ReviewFlag(
                code="DEVICE_CIRCUIT_OVERRIDDEN",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer assigned explicit circuit binding(s) for "
                    f"{len(explicit_circuit_map)} device(s)."
                ),
            )
        )

    out, sw_flags = apply_switch_group_overrides(out, overrides)
    flags.extend(sw_flags)
    return out, explicit_circuit_map, flags


def resolve_containment_grouping_mode(
    building_type: BuildingType,
    overrides: DesignOverrides | None,
) -> Literal["separate_conduits", "perforated_tray", "enclosed_trunking"]:
    """Resolve effective BS 7671 Table 4C1 main containment grouping mode.

    When mode is 'auto':
    - Commercial/non-residential buildings default to 'perforated_tray'
      (Table 4C1 Item 4, single layer on perforated cable tray, Method E).
    - Residential buildings default to 'separate_conduits'
      (chased Cyprus masonry/slab PVC conduits >= 2xD spacing, Cg = 1.00).
    - Legacy callers setting `apply_corridor_grouping=True` resolve to
      'enclosed_trunking' (Table 4C1 Item 1, Cg = 0.57 for 6 loaded circuits).
    """
    if overrides is not None:
        if overrides.containment_grouping_mode != "auto":
            return overrides.containment_grouping_mode
        if overrides.apply_corridor_grouping:
            return "enclosed_trunking"
    if building_type in _COMMERCIAL_BUILDING_TYPES:
        return "perforated_tray"
    return "separate_conduits"


def _apply_corridor_containment_grouping(
    building: BuildingModel,
    specs: list[CircuitSpec],
    routed_circuits: list[RoutedCircuit],
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[list[CircuitSpec], list[ReviewFlag]]:
    """Apply BS 7671 Table 4C1 grouping (conduits / Item 4 tray / Item 1 trunking)."""
    flags: list[ReviewFlag] = []
    trunk_counts = {rc.circuit_id: rc.max_parallel_circuits_on_trunk for rc in routed_circuits}
    peak_corridor = max(trunk_counts.values(), default=1)
    mode = resolve_containment_grouping_mode(building.building_type, overrides)
    explicit_ov = overrides.circuit_overrides if overrides is not None else {}

    if mode == "perforated_tray" and peak_corridor > 1:
        updated_specs: list[CircuitSpec] = []
        affected = 0
        for sp in specs:
            par = trunk_counts.get(sp.circuit_id, 1)
            ov = explicit_ov.get(sp.circuit_id)
            has_manual_cg = ov is not None and ov.grouping_count is not None
            has_manual_method = ov is not None and ov.installation_method is not None
            if par > 1 and sp.installation_method != "D":
                updates: dict[str, object] = {}
                if not has_manual_cg:
                    # BS 7671 Table 4C1 Item 4 (perforated tray) asymptotes at Cg=0.72 (>=8 ckts)
                    updates["grouping_count"] = min(par, 9)
                    updates["grouping_arrangement"] = "perforated_tray"
                if (
                    not has_manual_method
                    and sp.installation_method == "B"
                    and not sp.fire_resistant_cwz
                ):
                    # BS 7671 Table 4A2 Item 31: multicore on perforated tray = Method E
                    updates["installation_method"] = "E"
                if updates:
                    updated_specs.append(sp.model_copy(update=updates))
                    affected += 1
                    continue
            updated_specs.append(sp)
        ref_cg, _ = standards.cables.get_cg(min(peak_corridor, 9), arrangement="perforated_tray")
        flags.append(
            ReviewFlag(
                code="CORRIDOR_CG_GROUPING_APPLIED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 Item 4 (Perforated Cable Tray Cg)",
                message=(
                    f"Perforated cable tray mode active (BS 7671 Table 4C1 Item 4, Method E): "
                    f"applied single-layer tray Cg={ref_cg:.2f} derating to {affected} co-routed "
                    f"circuit(s) (peak corridor density: {peak_corridor})."
                ),
            )
        )
        return updated_specs, flags

    if mode == "enclosed_trunking" and peak_corridor > 1:
        updated_specs = []
        affected = 0
        for sp in specs:
            par = trunk_counts.get(sp.circuit_id, 1)
            ov = explicit_ov.get(sp.circuit_id)
            has_manual_cg = ov is not None and ov.grouping_count is not None
            if par > 1 and not has_manual_cg and sp.installation_method != "D":
                # Practical enclosed trunking bundle: up to 6 loaded circuits (Item 1, Cg=0.57)
                eff_grp = min(par, 6)
                updated_specs.append(
                    sp.model_copy(
                        update={
                            "grouping_count": eff_grp,
                            "grouping_arrangement": "bunched_enclosed",
                        }
                    )
                )
                affected += 1
            else:
                updated_specs.append(sp)
        ref_cg, _ = standards.cables.get_cg(min(peak_corridor, 6), arrangement="bunched_enclosed")
        flags.append(
            ReviewFlag(
                code="CORRIDOR_CG_GROUPING_APPLIED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 Item 1 (Enclosed Trunking Cg)",
                message=(
                    f"Enclosed trunking/bundled conduit mode active (BS 7671 Table 4C1 Item 1): "
                    f"applied Cg={ref_cg:.2f} derating to {affected} co-routed circuit(s) "
                    f"(peak corridor density: {peak_corridor})."
                ),
            )
        )
        return updated_specs, flags

    if peak_corridor >= 4:
        tray_cg, _ = standards.cables.get_cg(min(peak_corridor, 9), arrangement="perforated_tray")
        trunk_cg, _ = standards.cables.get_cg(min(peak_corridor, 6), arrangement="bunched_enclosed")
        flags.append(
            ReviewFlag(
                code="CONDUIT_CORRIDOR_GROUPING_CHECK",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 (Grouping Factor Cg)",
                message=(
                    f"Peak {peak_corridor} circuits share a main corridor/DB departure route. "
                    "Separate recessed Cyprus masonry PVC conduits (>=2xD spacing) retain Cg=1.00; "
                    f"if routed on a shared perforated cable tray "
                    f"(Table 4C1 Item 4, Cg={tray_cg:.2f}) "
                    f"or enclosed trunking (Item 1, Cg={trunk_cg:.2f}), select the matching "
                    "'Main Containment & Grouping' mode in Standards & Supply."
                ),
                requires_etek_signoff=True,
            )
        )
    return specs, flags
