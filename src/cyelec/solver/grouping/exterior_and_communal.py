"""Module A (Exterior Lighting & IP65 Power) and Module B (Communal, Parking & Plant) circuits."""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import BuildingModel, BuildingType, Point2D, Room, RoomType
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ResidentialSystemsBrief,
)
from cyelec.solver.grouping.helpers import (
    PARKING_ROOM_TYPES,
    _alloc_cid,
    _estimate_radial_length_m,
    _resolve_ambient_c,
    is_apartment_block,
    is_commercial_building,
    is_whole_building_exterior_scope,
)
from cyelec.standards_loader import StandardsBundle


def build_exterior_power_and_lighting_circuits(
    *,
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    primary_board_id: str,
    primary_room: Room,
    outdoor_ambient: int,
    standards: StandardsBundle,
    existing_circuits: list[CircuitSpec],
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build BS 7671 Sec. 714 exterior perimeter lighting & dedicated 30 mA RCBO IP65 power."""
    if not (
        brief.include_site_works
        and brief.include_exterior_power_lighting
        and is_whole_building_exterior_scope(building)
    ):
        return []

    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    is_house = building.building_type == BuildingType.INDEPENDENT_HOUSE
    circuits: list[CircuitSpec] = []

    # 1. Dedicated Exterior Facade, Entrance & Perimeter Lighting (Photocell / Astro Timer)
    if is_house:
        ext_l_w = 480.0
        ext_l_div = round(ext_l_w * 0.80, 1)
        ext_l_desc = "External Garden, Facade & Perimeter Lighting (Photocell / Astro Timer)"
    else:
        ext_l_w = 900.0 if building.total_floor_area_m2 >= 350.0 else 600.0
        ext_l_div = round(ext_l_w * 0.85, 1)
        ext_l_desc = (
            "External Facade, Entrance & Perimeter Lighting "
            "(Photocell / Astro Timer, BS 7671 Sec. 714)"
        )

    circuits.append(
        CircuitSpec(
            circuit_id=_alloc_cid(next_id),
            board_id=primary_board_id,
            description=ext_l_desc,
            category=CircuitCategory.LIGHTING,
            topology=CircuitTopology.RADIAL,
            room_ids=[primary_room.id],
            connected_load_w=ext_l_w,
            diversity_factor=0.80 if is_house else 0.85,
            diversified_load_w=ext_l_div,
            power_factor=0.95,
            design_current_ib_a=round(ext_l_div / (u0 * 0.95), 2),
            nominal_voltage_v=u0,
            is_three_phase=False,
            length_m=round(max(20.0, brief.plot_length_m), 1),
            installation_method=method,
            ambient_temp_c=outdoor_ambient,
            grouping_count=1,
            preferred_curve=BreakerCurve.B,
            min_breaker_in_a=10,
            min_cable_mm2=1.5,
            rcd_protected=True,
            rcd_idn_ma=rcd_idn,
            vd_limit_pct=eac_std.voltage_drop_limits_pct.lighting,
        )
    )

    # 2. Dedicated 30 mA RCBO Exterior Weatherproof IP65 Power Circuit (BS 7671 Reg. 411.3.3)
    has_outdoor_sock_on_primary = any(
        c.board_id == primary_board_id
        and c.category == CircuitCategory.SOCKET_RADIAL
        and "outdoor" in c.description.lower()
        for c in existing_circuits
    )
    if not has_outdoor_sock_on_primary:
        ext_p_w = 1600.0
        ext_p_div = round(ext_p_w * 0.70, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=(
                    "External Weatherproof IP65 Power Sockets "
                    "(Dedicated 30 mA RCBO, BS 7671 Reg. 411.3.3)"
                ),
                category=CircuitCategory.SOCKET_RADIAL,
                topology=CircuitTopology.RADIAL,
                room_ids=[primary_room.id],
                connected_load_w=ext_p_w,
                diversity_factor=0.70,
                diversified_load_w=ext_p_div,
                power_factor=0.95,
                design_current_ib_a=round(ext_p_div / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=round(max(18.0, brief.plot_width_m), 1),
                installation_method=method,
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
    return circuits


def build_communal_parking_and_plant_circuits(
    *,
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    primary_board_id: str,
    primary_db: Point2D,
    primary_room: Room,
    outdoor_ambient: int,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
) -> tuple[list[CircuitSpec], bool]:
    """Build communal gate/barrier, underground CO/sump, residential plant pumps & EPBD DB-EV.

    Returns ``(circuits, emitted_ev_sub_db)``.
    """
    defaults = standards.room_templates.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma

    is_comm = is_commercial_building(building)
    is_apt_block = is_apartment_block(building)
    is_house = building.building_type == BuildingType.INDEPENDENT_HOUSE
    ug_rooms = [r for r in building.rooms if r.normalized_type == RoomType.UNDERGROUND_GARAGE]
    parking_rooms = [r for r in building.rooms if r.normalized_type in PARKING_ROOM_TYPES]
    plant_rooms = [r for r in building.rooms if r.normalized_type == RoomType.PLANT_ROOM]
    distinct_floors = {r.floor for r in building.rooms}

    circuits: list[CircuitSpec] = []
    emitted_ev_sub_db = False

    # 1. Vehicular Sliding Gate / Parking Barrier / Garage Roller-Shutter Motor
    if brief.include_gate_motor and (is_house or is_apt_block or bool(parking_rooms)):
        gt_w = 650.0 if (is_apt_block or parking_rooms) else 500.0
        gt_div = round(gt_w * 0.40, 1) if (is_apt_block or parking_rooms) else round(gt_w * 0.30, 1)
        gt_desc = (
            "Vehicular Parking Barrier / Garage Roller-Shutter Motor & Beacon (IP65)"
            if (is_apt_block or parking_rooms)
            else "Sliding Yard Gate / Garage Door Motor & Photocells"
        )
        gt_room = parking_rooms[0] if parking_rooms else primary_room
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=gt_desc,
                category=CircuitCategory.GATE_GARAGE,
                topology=CircuitTopology.RADIAL,
                room_ids=[gt_room.id],
                connected_load_w=gt_w,
                diversity_factor=0.40 if (is_apt_block or parking_rooms) else 0.30,
                diversified_load_w=gt_div,
                power_factor=0.85,
                design_current_ib_a=round(gt_div / (u0 * 0.85), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=round(max(15.0, brief.street_setback_m + 10.0), 1),
                installation_method=method,
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=10,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    # 2. Underground Garage CO/NO2 Extraction & Jet-Fan + Stormwater/Sewage Sump Pump
    if ug_rooms:
        ug_area = sum(r.area_m2 for r in ug_rooms)
        is_3p_vent = ug_area >= 120.0
        vent_w = 5500.0 if is_3p_vent else 2200.0
        vent_div = round(vent_w * 0.90, 1)
        vent_pf = 0.85
        vent_v = ul if is_3p_vent else u0
        vent_ib = round(
            vent_div / (math.sqrt(3.0) * vent_v * vent_pf)
            if is_3p_vent
            else vent_div / (vent_v * vent_pf),
            2,
        )
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=(
                    "Underground Garage CO/NO2 Detection & Jet-Fan Smoke Extraction Feeder"
                ),
                category=CircuitCategory.HVAC_3P,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in ug_rooms],
                connected_load_w=vent_w,
                diversity_factor=0.90,
                diversified_load_w=vent_div,
                power_factor=vent_pf,
                design_current_ib_a=vent_ib,
                nominal_voltage_v=vent_v,
                is_three_phase=is_3p_vent,
                length_m=_estimate_radial_length_m(
                    primary_db, ug_rooms, defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c(ug_rooms, standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

        sump_w = 1500.0
        sump_div = round(sump_w * 0.80, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Underground Garage Stormwater / Sewage Sump Pump Set (Duty/Standby)",
                category=CircuitCategory.WATER_PUMP,
                topology=CircuitTopology.RADIAL,
                room_ids=[ug_rooms[0].id],
                connected_load_w=sump_w,
                diversity_factor=0.80,
                diversified_load_w=sump_div,
                power_factor=0.85,
                design_current_ib_a=round(sump_div / (u0 * 0.85), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, [ug_rooms[0]], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([ug_rooms[0]], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    # 3. Residential Plant Room Mechanical Pumps (instead of commercial 22 kW chiller)
    if (not is_comm) and plant_rooms:
        pr = plant_rooms[0]
        is_3p_pump = is_apt_block
        pump_w = 3000.0 if is_3p_pump else 1500.0
        pump_div = round(pump_w * 0.80, 1)
        pump_v = ul if is_3p_pump else u0
        pump_ib = round(
            pump_div / (math.sqrt(3.0) * pump_v * 0.85)
            if is_3p_pump
            else pump_div / (pump_v * 0.85),
            2,
        )
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=(
                    f"Communal Duty/Standby Cold-Water Booster Pump Set ({pr.raw_label})"
                    if is_apt_block
                    else f"Domestic Water Booster & Plant Circulation Pump Set ({pr.raw_label})"
                ),
                category=CircuitCategory.WATER_PUMP,
                topology=CircuitTopology.RADIAL,
                room_ids=[pr.id],
                connected_load_w=pump_w,
                diversity_factor=0.80,
                diversified_load_w=pump_div,
                power_factor=0.85,
                design_current_ib_a=pump_ib,
                nominal_voltage_v=pump_v,
                is_three_phase=is_3p_pump,
                length_m=_estimate_radial_length_m(
                    primary_db, [pr], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([pr], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
        if is_apt_block and (len(distinct_floors) >= 4 or brief.building_height_m >= 12.0):
            fp_w = 7500.0
            fp_ib = round(fp_w / (math.sqrt(3.0) * ul * 0.85), 2)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=primary_board_id,
                    description=(
                        "Fire-Fighting Booster & Jockey Pump Feeder "
                        f"(FP200 Fire-Rated, {pr.raw_label})"
                    ),
                    category=CircuitCategory.WATER_PUMP,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[pr.id],
                    connected_load_w=fp_w,
                    diversity_factor=1.0,
                    diversified_load_w=fp_w,
                    power_factor=0.85,
                    design_current_ib_a=fp_ib,
                    nominal_voltage_v=ul,
                    is_three_phase=True,
                    length_m=_estimate_radial_length_m(
                        primary_db, [pr], defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    insulation_type="fp_cwz",
                    fire_resistant_cwz=True,
                    ambient_temp_c=_resolve_ambient_c([pr], standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.D,
                    min_breaker_in_a=20,
                    min_cable_mm2=4.0,
                    rcd_protected=True,
                    rcd_idn_ma=100,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    # 4. EU EPBD / Cyprus EV-Ready Parking Sub-DB Feeder (DB-EV, Dynamic Load Managed)
    if (is_apt_block or bool(parking_rooms)) and brief.include_ev_parking_provision:
        emitted_ev_sub_db = True
        bays = max(2, min(brief.apartment_count if is_apt_block else 4, 16))
        high_cap = bays > 6
        ev_conn_w = round(bays * 7400.0, 1)
        ev_div_w = 34000.0 if high_cap else 20000.0
        ev_div_factor = round(min(1.0, max(0.30, ev_div_w / max(ev_conn_w, 1.0))), 2)
        ev_ib = round(ev_div_w / (math.sqrt(3.0) * ul * 0.98), 2)
        ev_room = parking_rooms[0] if parking_rooms else primary_room
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=(
                    f"EV-Ready Parking Sub-DB Feeder (DB-EV, {bays} Bays Dynamic Load Managed, "
                    "BS 7671 Sec. 722)"
                ),
                category=CircuitCategory.EV_CHARGER,
                topology=CircuitTopology.RADIAL,
                room_ids=[ev_room.id],
                connected_load_w=ev_conn_w,
                diversity_factor=ev_div_factor,
                diversified_load_w=ev_div_w,
                power_factor=0.98,
                design_current_ib_a=ev_ib,
                nominal_voltage_v=ul,
                is_three_phase=True,
                length_m=round(
                    max(
                        18.0,
                        _estimate_radial_length_m(
                            primary_db, [ev_room], defaults.vertical_drop_allowance_m
                        ),
                    ),
                    1,
                ),
                installation_method=method,
                insulation_type="xlpe_90c" if high_cap else "pvc_70c",
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=63 if high_cap else 32,
                min_cable_mm2=16.0 if high_cap else 6.0,
                rcd_protected=True,
                # 100mA Type-S selective upstream of DB-EV local 30mA Type-A+6mA DC RCBOs
                rcd_idn_ma=100,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    return circuits, emitted_ev_sub_db
