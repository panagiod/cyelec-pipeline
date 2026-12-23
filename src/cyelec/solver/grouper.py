"""Deterministic final circuit grouper per BS 7671 Reg 314.1, Appendix 15 & Cyprus EAC."""

from __future__ import annotations

from typing import Literal

from cyelec.floors import StairwellFloorLink, compute_stairwell_floor_links, floor_sort_key
from cyelec.models.building import BuildingModel, Point2D, Room, RoomType
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.solver.grouping.board_circuits import _generate_board_circuits
from cyelec.solver.grouping.exterior_and_communal import (
    build_communal_parking_and_plant_circuits,
    build_exterior_power_and_lighting_circuits,
)
from cyelec.solver.grouping.helpers import (
    COMMUNAL_ROOM_TYPES,
    _alloc_cid,
    _estimate_radial_length_m,
    _estimate_ring_length_m,
    _resolve_ambient_c,
    is_apartment_block,
    is_commercial_building,
    is_communal_building,
)
from cyelec.solver.grouping.stage5_circuits import (
    _build_ev_and_commercial_feeders,
    _build_stage5_elv_site_and_knx_circuits,
    _build_stage5_hvac_and_plant_circuits,
)
from cyelec.standards_loader import StandardsBundle


def _build_shared_stair_and_life_safety_circuits(
    *,
    building: BuildingModel,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    brief: ResidentialSystemsBrief,
    linked_stair_rooms: list[Room],
    stair_links: dict[str, StairwellFloorLink],
    primary_board_id: str,
    primary_db: Point2D,
    primary_board_floor: str,
    emitted_keys: set[str],
    is_commercial: bool,
    is_apt_block: bool,
    is_communal: bool,
    has_dwelling_rooms: bool,
    has_lift_shaft: bool,
    has_ug_garage: bool,
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build cross-floor stairwell, solar immersion, BS 5266 emergency & BS 5839 fire circuits."""
    from cyelec.knowledge import load_knowledge_db

    kb = load_knowledge_db()
    defaults = standards.room_templates.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    circuits: list[CircuitSpec] = []

    if linked_stair_rooms:
        tmpl_std = standards.room_templates
        stair_conn_w = max(
            120.0,
            round(
                sum(
                    max(
                        r.area_m2 * tmpl_std.rooms[r.normalized_type].lighting_w_per_m2,
                        tmpl_std.rooms[r.normalized_type].min_lighting_points * 40.0,
                    )
                    for r in linked_stair_rooms
                ),
                1,
            ),
        )
        stair_div_w = round(stair_conn_w * defaults.lighting_diversity, 1)
        stair_pf = defaults.lighting_power_factor
        stair_ib = round(stair_div_w / (u0 * stair_pf), 2)
        ordered_stair_flrs = sorted(stair_links.keys(), key=floor_sort_key)
        flr_span = "–".join(ordered_stair_flrs)
        if is_communal and brief.include_staircase_timer:
            stair_desc = (
                f"Communal Stairwell Lighting ({flr_span}, Staircase Timer / PIR Push-Buttons, "
                f"Shared from {primary_board_id})"
            )
        else:
            sw_mode = "2-Way + Intermediate" if len(ordered_stair_flrs) >= 3 else "2-Way"
            stair_desc = (
                f"Stairwell Lighting ({flr_span}, Cross-Floor {sw_mode}, "
                f"Shared from {primary_board_id})"
            )
        base_stair_rooms = [
            r for r in linked_stair_rooms if r.floor == primary_board_floor
        ] or linked_stair_rooms[:1]
        base_len = _estimate_radial_length_m(
            primary_db, base_stair_rooms, defaults.vertical_drop_allowance_m
        )
        riser_strapper_m = (len(ordered_stair_flrs) - 1) * 4.5
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=stair_desc,
                category=CircuitCategory.LIGHTING,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in linked_stair_rooms],
                connected_load_w=stair_conn_w,
                diversity_factor=defaults.lighting_diversity,
                diversified_load_w=stair_div_w,
                power_factor=stair_pf,
                design_current_ib_a=stair_ib,
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=round(base_len + riser_strapper_m, 2),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c(linked_stair_rooms, standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=6,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.lighting,
            )
        )

    # Single-dwelling solar immersion heater (skip on communal-only apartment block boards)
    if (
        (not is_commercial)
        and ("solar_water_heater" not in emitted_keys)
        and (has_dwelling_rooms or not is_communal)
    ):
        dwelling_water_room = next(
            (r for r in building.rooms if r.normalized_type not in COMMUNAL_ROOM_TYPES),
            building.rooms[0],
        )
        water_room = dwelling_water_room if is_apt_block else building.rooms[0]
        wh_board_id = primary_board_id
        wh_db = primary_db
        if is_apt_block and building.sub_boards:
            flat_sb = next(
                (
                    sb
                    for sb in building.sub_boards
                    if sb.floor == water_room.floor and "COM" not in sb.board_id.upper()
                ),
                None,
            )
            if flat_sb is not None:
                wh_board_id = flat_sb.board_id
                wh_db = flat_sb.location_mm
        div_w = 3000.0
        base_wh_len = _estimate_radial_length_m(
            wh_db, [water_room], defaults.vertical_drop_allowance_m
        )
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=wh_board_id,
                description="Immersion / Solar Water Heater Booster (Roof Tank, 20A DP)",
                category=CircuitCategory.WATER_HEATER,
                topology=CircuitTopology.RADIAL,
                room_ids=[water_room.id],
                connected_load_w=3000.0,
                diversity_factor=1.0,
                diversified_load_w=div_w,
                power_factor=1.0,
                design_current_ib_a=round(div_w / u0, 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=round(max(16.0, base_wh_len + 11.5), 2),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([water_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    is_multistorey = len({r.floor for r in building.rooms}) >= 2
    emg_rooms_all: list[Room] = []
    emg_est_w = 0.0
    ls_pol = kb.circuit_rules.life_safety_circuits
    for room in building.rooms:
        needs_em, em_cnt, needs_exit = kb.requires_emergency_lighting(
            room.normalized_type,
            room.area_m2,
            is_commercial=is_commercial,
            is_multistorey=is_multistorey,
            is_communal=is_communal,
        )
        if needs_em:
            emg_rooms_all.append(room)
            emg_est_w += em_cnt * ls_pol.emergency_watts_per_luminaire + (
                ls_pol.exit_sign_watts_per_unit if needs_exit else 0.0
            )

    if is_commercial or is_communal or emg_rooms_all:
        emg_rooms = emg_rooms_all or building.rooms[:1]
        emg_w = round(
            max(
                300.0 if (is_commercial or is_communal) else ls_pol.emergency_lighting_min_load_w,
                min(1200.0, emg_est_w),
            ),
            1,
        )
        use_fp_emg = is_commercial or is_apt_block or is_communal
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Emergency Lighting (BS 5266 / EN 1838)",
                category=CircuitCategory.EMERGENCY_LIGHTING,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in emg_rooms],
                connected_load_w=emg_w,
                diversity_factor=1.0,
                diversified_load_w=emg_w,
                power_factor=0.95,
                design_current_ib_a=round(emg_w / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, emg_rooms, defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                insulation_type="fp_cwz" if use_fp_emg else "pvc_70c",
                fire_resistant_cwz=use_fp_emg,
                ambient_temp_c=_resolve_ambient_c(emg_rooms, standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=6,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.lighting,
            )
        )
    if is_commercial or is_apt_block or has_lift_shaft or has_ug_garage:
        fa_w = ls_pol.fire_alarm_min_load_w
        fa_desc = (
            "Communal Fire Alarm Panel & Lift Fire Recall Spur "
            "(BS 5839-1 — FP200 CWZ, Dedicated 100mA Type-S)"
            if (is_apt_block or (not is_commercial and has_lift_shaft))
            else "Fire Alarm Panel Dedicated Spur (BS 5839-1 — FP200 CWZ, 100mA Type-S)"
        )
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=fa_desc,
                category=CircuitCategory.FIRE_ALARM,
                topology=CircuitTopology.RADIAL,
                room_ids=[building.rooms[0].id],
                connected_load_w=fa_w,
                diversity_factor=1.0,
                diversified_load_w=fa_w,
                power_factor=0.95,
                design_current_ib_a=round(fa_w / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=12.0,
                installation_method=method,
                insulation_type="fp_cwz",
                fire_resistant_cwz=True,
                ambient_temp_c=_resolve_ambient_c(building.rooms[:1], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=6,
                min_cable_mm2=1.5,
                rcd_protected=True,
                # BS 5839-1 life-safety circuit: 100mA Type-S avoids 30mA nuisance trip on TT
                rcd_idn_ma=100,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
    return circuits


def generate_circuits(
    building: BuildingModel,
    standards: StandardsBundle,
    *,
    overrides: DesignOverrides | None = None,
) -> list[CircuitSpec]:
    """Deterministically generate BS 7671 + Cyprus EAC final circuits from a BuildingModel."""
    from cyelec.knowledge import load_knowledge_db

    kb = load_knowledge_db()
    eac_std = standards.eac_rules
    is_commercial = is_commercial_building(building)
    is_apt_block = is_apartment_block(building)
    is_communal = is_communal_building(building)
    has_plant_room = any(r.normalized_type == RoomType.PLANT_ROOM for r in building.rooms)
    has_lift_shaft = any(r.normalized_type == RoomType.LIFT_SHAFT for r in building.rooms)
    has_ug_garage = any(r.normalized_type == RoomType.UNDERGROUND_GARAGE for r in building.rooms)
    has_dwelling_rooms = any(
        r.normalized_type
        in (
            RoomType.KITCHEN,
            RoomType.KITCHEN_LIVING,
            RoomType.BEDROOM,
            RoomType.MASTER_BEDROOM,
            RoomType.BATHROOM,
        )
        for r in building.rooms
    )
    use_central_comm_hvac = is_commercial and kb.uses_central_commercial_hvac(
        building.total_floor_area_m2, len(building.rooms), has_plant_room=has_plant_room
    )
    brief = (
        overrides.residential_brief
        if (overrides is not None and overrides.residential_brief is not None)
        else ResidentialSystemsBrief()
    )

    # BS 7671 Reg 314.1: Multi-storey stairwells share ONE lighting circuit from ONE board
    # (never split across two floor distribution boards due to borrowed-neutral / isolation hazard).
    stair_links = compute_stairwell_floor_links(building)
    linked_stair_rooms: list[Room] = (
        sorted(
            [r for r in building.rooms if r.normalized_type == RoomType.STAIRWELL],
            key=lambda r: (floor_sort_key(r.floor), r.id),
        )
        if stair_links
        else []
    )
    exclude_stair_ids: set[str] | None = (
        {r.id for r in linked_stair_rooms} if linked_stair_rooms else None
    )

    next_id = [1]
    emitted_keys: set[str] = set()
    circuits: list[CircuitSpec] = []

    if building.sub_boards:
        floor_to_board = {sb.floor: sb for sb in building.sub_boards}
        rooms_by_board: dict[str, list[Room]] = {sb.board_id: [] for sb in building.sub_boards}
        communal_sb = next(
            (sb for sb in building.sub_boards if "COM" in sb.board_id.upper()),
            None,
        )
        default_board = communal_sb or floor_to_board.get("GF", building.sub_boards[0])
        for room in building.rooms:
            if (
                is_apt_block
                and communal_sb is not None
                and room.normalized_type in COMMUNAL_ROOM_TYPES
            ):
                rooms_by_board[communal_sb.board_id].append(room)
            else:
                target_sb = floor_to_board.get(room.floor, default_board)
                rooms_by_board[target_sb.board_id].append(room)

        for sb in building.sub_boards:
            b_rooms = rooms_by_board[sb.board_id]
            if not b_rooms:
                continue
            circuits.extend(
                _generate_board_circuits(
                    rooms=b_rooms,
                    db=sb.location_mm,
                    board_id=sb.board_id,
                    floor_prefix=f"[{sb.floor}] ",
                    standards=standards,
                    overrides=overrides,
                    next_id=next_id,
                    emitted_keys=emitted_keys,
                    is_commercial=is_commercial,
                    use_central_comm_hvac=use_central_comm_hvac,
                    exclude_lighting_room_ids=exclude_stair_ids,
                )
            )
        primary_board_id = default_board.board_id
        primary_db = default_board.location_mm
        primary_board_floor = default_board.floor
    else:
        primary_board_id = building.db_anchor.id
        primary_db = building.db_anchor.location_mm
        primary_board_floor = building.rooms[0].floor if building.rooms else "GF"
        circuits.extend(
            _generate_board_circuits(
                rooms=building.rooms,
                db=primary_db,
                board_id=primary_board_id,
                floor_prefix="",
                standards=standards,
                overrides=overrides,
                next_id=next_id,
                emitted_keys=emitted_keys,
                is_commercial=is_commercial,
                use_central_comm_hvac=use_central_comm_hvac,
                exclude_lighting_room_ids=exclude_stair_ids,
            )
        )

    circuits.extend(
        _build_shared_stair_and_life_safety_circuits(
            building=building,
            standards=standards,
            overrides=overrides,
            brief=brief,
            linked_stair_rooms=linked_stair_rooms,
            stair_links=stair_links,
            primary_board_id=primary_board_id,
            primary_db=primary_db,
            primary_board_floor=primary_board_floor,
            emitted_keys=emitted_keys,
            is_commercial=is_commercial,
            is_apt_block=is_apt_block,
            is_communal=is_communal,
            has_dwelling_rooms=has_dwelling_rooms,
            has_lift_shaft=has_lift_shaft,
            has_ug_garage=has_ug_garage,
            next_id=next_id,
        )
    )

    primary_room = building.rooms[0]
    utility_room = next(
        (
            r
            for r in building.rooms
            if r.normalized_type
            in (RoomType.UTILITY, RoomType.PLANT_ROOM, RoomType.METER_ROOM, RoomType.CORRIDOR)
        ),
        primary_room,
    )
    outdoor_ambient = (
        overrides.ambient_temp_c
        if (overrides is not None and overrides.ambient_temp_c is not None)
        else eac_std.ambient_defaults_c.roof_outdoor_c
    )

    if not is_commercial:
        circuits.extend(
            _build_stage5_hvac_and_plant_circuits(
                building=building,
                brief=brief,
                primary_board_id=primary_board_id,
                primary_db=primary_db,
                primary_room=primary_room,
                utility_room=utility_room,
                outdoor_ambient=outdoor_ambient,
                standards=standards,
                overrides=overrides,
                next_id=next_id,
            )
        )
        circuits.extend(
            _build_stage5_elv_site_and_knx_circuits(
                building=building,
                brief=brief,
                primary_board_id=primary_board_id,
                primary_db=primary_db,
                primary_room=primary_room,
                utility_room=utility_room,
                outdoor_ambient=outdoor_ambient,
                standards=standards,
                overrides=overrides,
                next_id=next_id,
            )
        )

    # Module A: Dedicated Exterior Facade/Perimeter Lighting & IP65 Power (ALL Whole Buildings)
    circuits.extend(
        build_exterior_power_and_lighting_circuits(
            building=building,
            brief=brief,
            primary_board_id=primary_board_id,
            primary_room=primary_room,
            outdoor_ambient=outdoor_ambient,
            standards=standards,
            existing_circuits=circuits,
            next_id=next_id,
        )
    )

    # Module B: Gate/Barrier, Underground Garage CO/Sump, Residential Plant Pumps & EPBD DB-EV
    mod_b_circuits, emitted_ev_sub_db = build_communal_parking_and_plant_circuits(
        building=building,
        brief=brief,
        primary_board_id=primary_board_id,
        primary_db=primary_db,
        primary_room=primary_room,
        outdoor_ambient=outdoor_ambient,
        standards=standards,
        overrides=overrides,
        next_id=next_id,
    )
    circuits.extend(mod_b_circuits)

    circuits.extend(
        _build_ev_and_commercial_feeders(
            building=building,
            brief=brief,
            primary_board_id=primary_board_id,
            standards=standards,
            overrides=overrides,
            next_id=next_id,
            skip_ev_wallbox=emitted_ev_sub_db and brief.ev_charger_kw is None,
        )
    )
    return circuits


def _spatial_halves(rooms: list[Room]) -> tuple[list[Room], list[Room]]:
    """Split rooms into two spatially compact halves along their dominant centroid axis."""
    xs = [r.centroid_mm().x_mm for r in rooms]
    ys = [r.centroid_mm().y_mm for r in rooms]
    use_x = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    ordered = sorted(
        rooms,
        key=lambda r: (
            (r.centroid_mm().x_mm, r.centroid_mm().y_mm)
            if use_x
            else (r.centroid_mm().y_mm, r.centroid_mm().x_mm)
        ),
    )
    mid = max(1, len(ordered) // 2)
    return ordered[:mid], ordered[mid:]


def split_oversized_routed_circuits(
    building: BuildingModel,
    specs: list[CircuitSpec],
    routed_lengths_m: dict[str, float],
    standards: StandardsBundle,
    *,
    overrides: DesignOverrides | None = None,
    max_lighting_length_m: float = 95.0,
    max_ring_length_m: float = 120.0,
) -> tuple[list[CircuitSpec], list[ReviewFlag], bool]:
    """Auto-split over-long multi-room lighting (>95 m) and ring (>120 m) circuits after routing.

    Keeps 6 A lighting circuits on installable 1.5 mm² terminals (avoiding 4.0 mm² ceiling-rose
    clashes) and keeps 32 A socket rings within the practical BS 7671 Appendix 15 length guideline
    while conserving total diversified kVA across split rings.
    """
    rooms_by_id = {r.id: r for r in building.rooms}
    boards_by_id = {sb.board_id: sb.location_mm for sb in building.sub_boards}
    default_db = building.db_anchor.location_mm
    tmpl_std = standards.room_templates
    defaults = tmpl_std.circuit_defaults
    u0 = standards.eac_rules.system_nominal.u0_v
    protected_ids: set[str] = set()
    if overrides is not None:
        protected_ids.update(overrides.circuit_overrides.keys())
        protected_ids.update(c.circuit_id.strip() for c in overrides.custom_circuits)
        protected_ids.update(cid.strip() for cid in overrides.deleted_circuit_ids)

    new_specs: list[CircuitSpec] = []
    flags: list[ReviewFlag] = []
    did_split = False

    for spec in specs:
        actual_len = routed_lengths_m.get(spec.circuit_id, spec.length_m)
        spec_rooms = [rooms_by_id[rid] for rid in spec.room_ids if rid in rooms_by_id]
        db_pt = boards_by_id.get(spec.board_id, default_db)

        should_split_light = (
            spec.category == CircuitCategory.LIGHTING
            and len(spec_rooms) >= 2
            and actual_len > max_lighting_length_m
            and spec.circuit_id not in protected_ids
        )
        should_split_ring = (
            spec.category == CircuitCategory.SOCKET_RING
            and len(spec_rooms) >= 2
            and actual_len > max_ring_length_m
            and spec.circuit_id not in protected_ids
        )

        if not (should_split_light or should_split_ring):
            new_specs.append(spec)
            continue

        did_split = True
        left_rooms, right_rooms = _spatial_halves(spec_rooms)
        base_desc = spec.description.split(" (Split")[0]

        for part_idx, part_rooms in enumerate((left_rooms, right_rooms), start=1):
            if should_split_light:
                conn_w = max(
                    100.0,
                    round(
                        sum(
                            max(
                                r.area_m2 * tmpl_std.rooms[r.normalized_type].lighting_w_per_m2,
                                tmpl_std.rooms[r.normalized_type].min_lighting_points * 40.0,
                            )
                            for r in part_rooms
                        ),
                        1,
                    ),
                )
                div_w = round(conn_w * spec.diversity_factor, 1)
                ib = round(div_w / (u0 * spec.power_factor), 2)
                est_len = _estimate_radial_length_m(
                    db_pt, part_rooms, defaults.vertical_drop_allowance_m
                )
            else:
                # Conserve building diversified demand across split rings (floor 2300 W/ring)
                share = len(part_rooms) / max(1, len(spec_rooms))
                conn_w = max(2300.0, round(spec.connected_load_w * share, 1))
                div_w = round(conn_w * spec.diversity_factor, 1)
                ib = round(div_w / (u0 * spec.power_factor), 2)
                est_len = _estimate_ring_length_m(
                    db_pt, part_rooms, defaults.vertical_drop_allowance_m
                )

            new_specs.append(
                spec.model_copy(
                    update={
                        "description": f"{base_desc} (Split {part_idx})",
                        "room_ids": [r.id for r in part_rooms],
                        "connected_load_w": conn_w,
                        "diversified_load_w": div_w,
                        "design_current_ib_a": ib,
                        "length_m": est_len,
                        "ambient_temp_c": _resolve_ambient_c(part_rooms, standards, overrides),
                    }
                )
            )

        limit_m = max_lighting_length_m if should_split_light else max_ring_length_m
        flags.append(
            ReviewFlag(
                code="CIRCUIT_AUTO_SPLIT_FOR_PRACTICABILITY",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg 314.1 & Appendix 15",
                message=(
                    f"Auto-split oversized {spec.category.value} circuit '{spec.description}' "
                    f"(routed {actual_len:.1f} m > {limit_m:.0f} m practical limit) into 2 "
                    "spatially compact circuits to preserve standard terminal/conductor sizing."
                ),
            )
        )

    if not did_split:
        return specs, [], False

    # Deterministically renumber auto-generated circuits C1..CN consistently across runs
    # (preserving engineer-defined custom_circuits IDs verbatim).
    custom_ids = (
        {c.circuit_id.strip() for c in overrides.custom_circuits if c.circuit_id.strip()}
        if overrides is not None
        else set()
    )
    next_idx = 1
    renumbered: list[CircuitSpec] = []
    for s in new_specs:
        if s.circuit_id in custom_ids:
            renumbered.append(s)
            continue
        while f"C{next_idx}" in custom_ids:
            next_idx += 1
        renumbered.append(s.model_copy(update={"circuit_id": f"C{next_idx}"}))
        next_idx += 1
    return renumbered, flags, True


__all__ = ["generate_circuits", "is_commercial_building", "split_oversized_routed_circuits"]
