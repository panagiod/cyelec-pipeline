"""Stage-5 turnkey HVAC, pool, plant, ELV, site works, KNX, EV & commercial feeders."""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import BuildingModel, BuildingType, Point2D, Room
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ResidentialSystemsBrief,
)
from cyelec.solver.grouping.helpers import (
    _alloc_cid,
    _estimate_radial_length_m,
    _resolve_ambient_c,
)
from cyelec.standards_loader import StandardsBundle


def _build_stage5_hvac_and_plant_circuits(
    *,
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    primary_board_id: str,
    primary_db: Point2D,
    primary_room: Room,
    utility_room: Room,
    outdoor_ambient: int,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build Stage 5 residential central HVAC (Heat Pump / VRV), water pump & gate circuits."""
    tmpl_std = standards.room_templates
    defaults = tmpl_std.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    method: Literal["B", "C"] = eac_std.ambient_defaults_c.default_installation_method
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    is_house = building.building_type == BuildingType.INDEPENDENT_HOUSE
    circuits: list[CircuitSpec] = []

    if brief.hvac_mode == "heat_pump_ufh":
        hp_w = round(brief.heat_pump_kw * 1000.0, 1)
        hp_div = round(hp_w * 0.90, 1)
        hp_ib = round(hp_div / (math.sqrt(3.0) * ul * 0.90), 2)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=(
                    f"Air-to-Water Heat Pump 3P Outdoor Unit ({brief.heat_pump_kw:g} kWe)"
                ),
                category=CircuitCategory.HEAT_PUMP,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=hp_w,
                diversity_factor=0.90,
                diversified_load_w=hp_div,
                power_factor=0.90,
                design_current_ib_a=hp_ib,
                nominal_voltage_v=ul,
                is_three_phase=True,
                length_m=18.0,
                installation_method=method,
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
        ufh_w = 1800.0
        ufh_div = round(ufh_w * 0.80, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Heat Pump Hydrobox, UFH Manifolds & Room Thermostats",
                category=CircuitCategory.HEAT_PUMP,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=ufh_w,
                diversity_factor=0.80,
                diversified_load_w=ufh_div,
                power_factor=0.95,
                design_current_ib_a=round(ufh_div / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, [utility_room], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([utility_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
    elif brief.hvac_mode == "vrv":
        vrv_w = round(brief.vrv_outdoor_kw * 1000.0, 1)
        vrv_div = round(vrv_w * 0.85, 1)
        vrv_ib = round(vrv_div / (math.sqrt(3.0) * ul * 0.90), 2)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=f"VRV / VRF 3P Outdoor Condenser ({brief.vrv_outdoor_kw:g} kWe)",
                category=CircuitCategory.HVAC_3P,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=vrv_w,
                diversity_factor=0.85,
                diversified_load_w=vrv_div,
                power_factor=0.90,
                design_current_ib_a=vrv_ib,
                nominal_voltage_v=ul,
                is_three_phase=True,
                length_m=20.0,
                installation_method=method,
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=20,
                min_cable_mm2=4.0,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
        fcu_rooms = [
            r for r in building.rooms if tmpl_std.rooms[r.normalized_type].has_split_ac
        ] or [primary_room]
        fcu_w = round(max(400.0, 120.0 * len(fcu_rooms)), 1)
        fcu_div = round(fcu_w * 0.85, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="VRV Concealed Indoor Fan-Coil Units & Controllers",
                category=CircuitCategory.SPLIT_AC,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in fcu_rooms],
                connected_load_w=fcu_w,
                diversity_factor=0.85,
                diversified_load_w=fcu_div,
                power_factor=0.92,
                design_current_ib_a=round(fcu_div / (u0 * 0.92), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, fcu_rooms, defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c(fcu_rooms, standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=10,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if brief.heating_provision == "central_boiler":
        blr_w = 1500.0
        blr_div = round(blr_w * 0.85, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Central Heating Boiler, Circulation Pump & Room Thermostats (20A DP)",
                category=CircuitCategory.SPACE_HEATING,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=blr_w,
                diversity_factor=0.85,
                diversified_load_w=blr_div,
                power_factor=0.90,
                design_current_ib_a=round(blr_div / (u0 * 0.90), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, [utility_room], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([utility_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if brief.include_water_pumps:
        wp_w = 750.0
        wp_div = round(wp_w * 0.50, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Water Pressure Booster & Hot-Water Recirculation Pumps",
                category=CircuitCategory.WATER_PUMP,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=wp_w,
                diversity_factor=0.50,
                diversified_load_w=wp_div,
                power_factor=0.88,
                design_current_ib_a=round(wp_div / (u0 * 0.88), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, [utility_room], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([utility_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if brief.include_gate_motor and is_house:
        gt_w = 500.0
        gt_div = round(gt_w * 0.30, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Sliding Yard Gate / Garage Door Motor & Photocells",
                category=CircuitCategory.GATE_GARAGE,
                topology=CircuitTopology.RADIAL,
                room_ids=[primary_room.id],
                connected_load_w=gt_w,
                diversity_factor=0.30,
                diversified_load_w=gt_div,
                power_factor=0.85,
                design_current_ib_a=round(gt_div / (u0 * 0.85), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=max(15.0, brief.street_setback_m + 10.0),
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
    return circuits


def _build_stage5_elv_site_and_knx_circuits(
    *,
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    primary_board_id: str,
    primary_db: Point2D,
    primary_room: Room,
    utility_room: Room,
    outdoor_ambient: int,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build Stage 5 smoke detection, ELV power, garden lighting, pool feeder & KNX circuits."""
    defaults = standards.room_templates.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    method: Literal["B", "C"] = eac_std.ambient_defaults_c.default_installation_method
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    is_house = building.building_type == BuildingType.INDEPENDENT_HOUSE
    circuits: list[CircuitSpec] = []

    if brief.include_smoke_detectors:
        smk_w = 120.0
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Interlinked Smoke & Kitchen Heat Detectors (BS 5839-6 Grade D1)",
                category=CircuitCategory.SMOKE_DETECTION,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in building.rooms[:6]],
                connected_load_w=smk_w,
                diversity_factor=1.0,
                diversified_load_w=smk_w,
                power_factor=0.95,
                design_current_ib_a=round(smk_w / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    primary_db, building.rooms[:4], defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([primary_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=6,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.lighting,
            )
        )

    if brief.include_elv:
        elv_w = 350.0
        elv_div = round(elv_w * 0.80, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="ELV Telecom Rack, PoE Switch, Intercom, Alarm & CCTV Spur",
                category=CircuitCategory.ELV_POWER,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=elv_w,
                diversity_factor=0.80,
                diversified_load_w=elv_div,
                power_factor=0.95,
                design_current_ib_a=round(elv_div / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=10.0,
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([utility_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=16,
                min_cable_mm2=2.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if brief.include_site_works and is_house:
        grd_w = 400.0
        grd_div = round(grd_w * 0.80, 1)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="External Garden & Perimeter Lighting (Photocell / Astro Timer)",
                category=CircuitCategory.LIGHTING,
                topology=CircuitTopology.RADIAL,
                room_ids=[primary_room.id],
                connected_load_w=grd_w,
                diversity_factor=0.80,
                diversified_load_w=grd_div,
                power_factor=0.95,
                design_current_ib_a=round(grd_div / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=max(20.0, brief.plot_length_m),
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

    if brief.include_pool:
        pool_w = 4500.0
        pool_div = round(pool_w * 0.80, 1)
        pool_ib = round(pool_div / (math.sqrt(3.0) * ul * 0.88), 2)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="Swimming Pool Sub-DB Feeder (BS 7671 Sec. 702, Pump + SELV 12V)",
                category=CircuitCategory.POOL,
                topology=CircuitTopology.RADIAL,
                room_ids=[primary_room.id],
                connected_load_w=pool_w,
                diversity_factor=0.80,
                diversified_load_w=pool_div,
                power_factor=0.88,
                design_current_ib_a=pool_ib,
                nominal_voltage_v=ul,
                is_three_phase=True,
                length_m=max(22.0, brief.plot_length_m * 0.85),
                installation_method=method,
                ambient_temp_c=outdoor_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.C,
                min_breaker_in_a=20,
                min_cable_mm2=4.0,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if brief.include_knx:
        knx_w = 200.0
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description="KNX Bus Power Supply (640mA), Actuators & DALI Gateway",
                category=CircuitCategory.KNX_BUS,
                topology=CircuitTopology.RADIAL,
                room_ids=[utility_room.id],
                connected_load_w=knx_w,
                diversity_factor=1.0,
                diversified_load_w=knx_w,
                power_factor=0.95,
                design_current_ib_a=round(knx_w / (u0 * 0.95), 2),
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=8.0,
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c([utility_room], standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=10,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )
    return circuits


def _build_ev_and_commercial_feeders(
    *,
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    primary_board_id: str,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build optional EV Mode 3 charger and commercial 3-phase HVAC/process feeders."""
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    method: Literal["B", "C"] = eac_std.ambient_defaults_c.default_installation_method
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    circuits: list[CircuitSpec] = []

    effective_ev_kw = (
        brief.ev_charger_kw if brief.ev_charger_kw is not None else building.ev_charger_kw
    )
    if effective_ev_kw > 0.0:
        ev_w = round(effective_ev_kw * 1000.0, 1)
        is_3p_ev = effective_ev_kw > 7.4
        ev_v = ul if is_3p_ev else u0
        ev_ib = round(ev_w / (math.sqrt(3.0) * ev_v) if is_3p_ev else ev_w / ev_v, 2)
        ev_ambient = (
            overrides.ambient_temp_c
            if (overrides is not None and overrides.ambient_temp_c is not None)
            else eac_std.ambient_defaults_c.roof_outdoor_c
        )
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=primary_board_id,
                description=f"EV Charger Mode 3 ({effective_ev_kw:g} kW)",
                category=CircuitCategory.EV_CHARGER,
                topology=CircuitTopology.RADIAL,
                room_ids=[building.rooms[0].id],
                connected_load_w=ev_w,
                diversity_factor=1.0,
                diversified_load_w=ev_w,
                power_factor=1.0,
                design_current_ib_a=ev_ib,
                nominal_voltage_v=ev_v,
                is_three_phase=is_3p_ev,
                length_m=18.0,
                installation_method=method,
                ambient_temp_c=ev_ambient,
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=32 if not is_3p_ev else 16,
                min_cable_mm2=6.0 if not is_3p_ev else 4.0,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
            )
        )

    if building.extra_three_phase_load_kva > 0.0:
        total_extra = building.extra_three_phase_load_kva
        chunk_max = 60.0 if total_extra > 120.0 else 30.0
        n_feeders = max(1, math.ceil(total_extra / chunk_max))
        each_kva = round(total_extra / n_feeders, 3)
        for feeder_idx in range(1, n_feeders + 1):
            pf = 0.90
            watts = round(each_kva * 1000.0 * pf, 1)
            ib_3p = round((each_kva * 1000.0) / (math.sqrt(3.0) * ul), 2)
            use_mccb = ib_3p > 63.0
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=primary_board_id,
                    description=f"3-Phase Commercial HVAC / VRF Feeder #{feeder_idx}",
                    category=CircuitCategory.HVAC_3P,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[building.rooms[0].id],
                    connected_load_w=watts,
                    diversity_factor=1.0,
                    diversified_load_w=watts,
                    power_factor=pf,
                    design_current_ib_a=ib_3p,
                    nominal_voltage_v=ul,
                    is_three_phase=True,
                    length_m=22.0,
                    installation_method=method,
                    insulation_type="xlpe_90c" if use_mccb else "pvc_70c",
                    ambient_temp_c=_resolve_ambient_c(building.rooms[:1], standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.MCCB if use_mccb else BreakerCurve.C,
                    min_breaker_in_a=80 if use_mccb else (32 if each_kva >= 15.0 else 16),
                    min_cable_mm2=25.0 if use_mccb else (6.0 if each_kva >= 15.0 else 4.0),
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )
    return circuits
