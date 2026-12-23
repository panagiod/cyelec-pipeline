"""Per-board lighting, socket, A/C, shutter and kitchen appliance circuit builders."""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import Point2D, Room, RoomType
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ResidentialSystemsBrief,
)
from cyelec.solver.grouping.helpers import (
    COMMUNAL_ROOM_TYPES,
    _alloc_cid,
    _chunk_by_max_area,
    _chunk_by_max_watts,
    _estimate_radial_length_m,
    _estimate_ring_length_m,
    _resolve_ambient_c,
)
from cyelec.standards_loader import StandardsBundle


def _build_board_lighting_circuits(
    *,
    rooms: list[Room],
    db: Point2D,
    board_id: str,
    floor_prefix: str,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
    is_commercial: bool,
    exclude_lighting_room_ids: set[str] | None = None,
) -> list[CircuitSpec]:
    """Build BS 7671 Reg 314.1 split lighting circuits for a single board."""
    light_rooms = (
        [r for r in rooms if r.id not in exclude_lighting_room_ids]
        if exclude_lighting_room_ids
        else rooms
    )
    if not light_rooms:
        return []

    tmpl_std = standards.room_templates
    defaults = tmpl_std.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma

    lighting_w: dict[str, float] = {}
    day_rooms: list[Room] = []
    night_rooms: list[Room] = []
    for room in light_rooms:
        rt = tmpl_std.rooms[room.normalized_type]
        est_w = max(room.area_m2 * rt.lighting_w_per_m2, rt.min_lighting_points * 40.0)
        lighting_w[room.id] = round(est_w, 1)
        if rt.lighting_zone == "day":
            day_rooms.append(room)
        else:
            night_rooms.append(room)

    if (not day_rooms or not night_rooms) and len(light_rooms) >= 2:
        midpoint = math.ceil(len(light_rooms) / 2)
        day_rooms = light_rooms[:midpoint]
        night_rooms = light_rooms[midpoint:]

    is_communal_board = "COM" in board_id.upper() or all(
        r.normalized_type in COMMUNAL_ROOM_TYPES for r in light_rooms
    )
    use_general_labels = is_commercial or is_communal_board
    primary_light_lbl = (
        "Lighting - General / Task Zone" if use_general_labels else "Lighting - Day / Living Zone"
    )
    secondary_light_lbl = (
        "Lighting - Circulation / Perimeter Zone"
        if use_general_labels
        else "Lighting - Night / Sleeping Zone"
    )

    lighting_groups: list[tuple[str, list[Room]]] = []
    if day_rooms:
        day_chunks = _chunk_by_max_watts(
            day_rooms, lighting_w, defaults.lighting_circuit_max_connected_w
        )
        for i, chunk in enumerate(day_chunks, start=1):
            suffix = f" #{i}" if len(day_chunks) > 1 else ""
            lighting_groups.append((f"{floor_prefix}{primary_light_lbl}{suffix}", chunk))
    if night_rooms:
        night_chunks = _chunk_by_max_watts(
            night_rooms, lighting_w, defaults.lighting_circuit_max_connected_w
        )
        for i, chunk in enumerate(night_chunks, start=1):
            suffix = f" #{i}" if len(night_chunks) > 1 else ""
            lighting_groups.append((f"{floor_prefix}{secondary_light_lbl}{suffix}", chunk))

    circuits: list[CircuitSpec] = []
    for desc, grp_rooms in lighting_groups:
        conn_w = max(100.0, round(sum(lighting_w[r.id] for r in grp_rooms), 1))
        div_w = round(conn_w * defaults.lighting_diversity, 1)
        pf = defaults.lighting_power_factor
        ib = round(div_w / (u0 * pf), 2)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=board_id,
                description=desc,
                category=CircuitCategory.LIGHTING,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in grp_rooms],
                connected_load_w=conn_w,
                diversity_factor=defaults.lighting_diversity,
                diversified_load_w=div_w,
                power_factor=pf,
                design_current_ib_a=ib,
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    db, grp_rooms, defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c(grp_rooms, standards, overrides),
                grouping_count=1,
                preferred_curve=BreakerCurve.B,
                min_breaker_in_a=6,
                min_cable_mm2=1.5,
                rcd_protected=True,
                rcd_idn_ma=rcd_idn,
                vd_limit_pct=eac_std.voltage_drop_limits_pct.lighting,
            )
        )
    return circuits


def _build_board_socket_circuits(
    *,
    rooms: list[Room],
    db: Point2D,
    board_id: str,
    floor_prefix: str,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
) -> list[CircuitSpec]:
    """Build 32 A indoor socket ring finals + dedicated 16 A outdoor veranda radial."""
    tmpl_std = standards.room_templates
    defaults = tmpl_std.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma

    kitchen_util_rooms: list[Room] = []
    general_socket_rooms: list[Room] = []
    outdoor_socket_rooms: list[Room] = []
    for room in rooms:
        rt = tmpl_std.rooms[room.normalized_type]
        if rt.socket_group == "kitchen_utility":
            kitchen_util_rooms.append(room)
        elif rt.socket_group == "general":
            if room.is_outdoor:
                outdoor_socket_rooms.append(room)
            else:
                general_socket_rooms.append(room)

    circuits: list[CircuitSpec] = []
    ring_groups = [
        (
            kitchen_util_rooms,
            "Socket Ring Final - Kitchen & Utility",
            defaults.kitchen_ring_connected_w,
            defaults.kitchen_ring_diversity,
        ),
        (
            general_socket_rooms,
            "Socket Ring Final - General",
            defaults.general_ring_connected_w,
            defaults.general_ring_diversity,
        ),
    ]
    for grp_rooms, base_label, conn_w, diversity in ring_groups:
        if not grp_rooms:
            continue
        chunks = _chunk_by_max_area(grp_rooms, defaults.socket_ring_max_area_m2)
        for i, chunk in enumerate(chunks, start=1):
            suffix = f" #{i}" if len(chunks) > 1 else ""
            div_w = round(conn_w * diversity, 1)
            pf = defaults.socket_power_factor
            ib = round(div_w / (u0 * pf), 2)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=f"{floor_prefix}{base_label}{suffix}",
                    category=CircuitCategory.SOCKET_RING,
                    topology=CircuitTopology.RING_FINAL,
                    room_ids=[r.id for r in chunk],
                    connected_load_w=conn_w,
                    diversity_factor=diversity,
                    diversified_load_w=div_w,
                    power_factor=pf,
                    design_current_ib_a=ib,
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_ring_length_m(db, chunk, defaults.vertical_drop_allowance_m),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c(chunk, standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.B,
                    min_breaker_in_a=32,
                    min_cable_mm2=2.5,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    if outdoor_socket_rooms:
        out_conn_w = round(min(3000.0, max(1200.0, 900.0 * len(outdoor_socket_rooms))), 1)
        out_div_w = round(out_conn_w * 0.70, 1)
        pf = defaults.socket_power_factor
        out_ib = round(out_div_w / (u0 * pf), 2)
        circuits.append(
            CircuitSpec(
                circuit_id=_alloc_cid(next_id),
                board_id=board_id,
                description=f"{floor_prefix}Outdoor / Veranda IP65 Socket Radial",
                category=CircuitCategory.SOCKET_RADIAL,
                topology=CircuitTopology.RADIAL,
                room_ids=[r.id for r in outdoor_socket_rooms],
                connected_load_w=out_conn_w,
                diversity_factor=0.70,
                diversified_load_w=out_div_w,
                power_factor=pf,
                design_current_ib_a=out_ib,
                nominal_voltage_v=u0,
                is_three_phase=False,
                length_m=_estimate_radial_length_m(
                    db, outdoor_socket_rooms, defaults.vertical_drop_allowance_m
                ),
                installation_method=method,
                ambient_temp_c=_resolve_ambient_c(outdoor_socket_rooms, standards, overrides),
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


def _build_board_ac_shutter_appliance_circuits(
    *,
    rooms: list[Room],
    db: Point2D,
    board_id: str,
    floor_prefix: str,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
    emitted_keys: set[str],
    is_commercial: bool,
    use_central_comm_hvac: bool = False,
) -> list[CircuitSpec]:
    """Build split A/C radials, motorized shutters, and dedicated room appliance circuits."""
    from cyelec.knowledge import load_knowledge_db

    kb = load_knowledge_db()
    tmpl_std = standards.room_templates
    defaults = tmpl_std.circuit_defaults
    eac_std = standards.eac_rules
    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    method: Literal["A", "B", "C", "D", "E", "F"] = (
        eac_std.ambient_defaults_c.default_installation_method
    )
    rcd_idn = eac_std.earthing.default_rcd_idn_ma
    brief = (
        overrides.residential_brief
        if (overrides is not None and overrides.residential_brief is not None)
        else ResidentialSystemsBrief()
    )
    circuits: list[CircuitSpec] = []

    always_split_types = set(
        kb.circuit_rules.commercial_hvac_policy.always_split_ac_commercial_rooms
    )
    if is_commercial or brief.hvac_mode == "split_ac":
        for room in rooms:
            rt = tmpl_std.rooms[room.normalized_type]
            if not rt.has_split_ac or rt.ac_electrical_w <= 0.0:
                continue
            if (
                is_commercial
                and use_central_comm_hvac
                and room.normalized_type not in always_split_types
            ):
                continue
            conn_w = rt.ac_electrical_w
            div_w = round(conn_w * defaults.split_ac_diversity, 1)
            pf = defaults.split_ac_power_factor
            ib = round(div_w / (u0 * pf), 2)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=f"{floor_prefix}Split A/C Unit - {room.raw_label}",
                    category=CircuitCategory.SPLIT_AC,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[room.id],
                    connected_load_w=conn_w,
                    diversity_factor=defaults.split_ac_diversity,
                    diversified_load_w=div_w,
                    power_factor=pf,
                    design_current_ib_a=ib,
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_radial_length_m(
                        db, [room], defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c([room], standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.C,
                    min_breaker_in_a=16,
                    min_cable_mm2=2.5,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    if (not is_commercial) and brief.include_electric_shutters:
        shutter_rooms = [
            r
            for r in rooms
            if r.normalized_type
            in (
                RoomType.LIVING_ROOM,
                RoomType.KITCHEN_LIVING,
                RoomType.MASTER_BEDROOM,
                RoomType.BEDROOM,
                RoomType.KITCHEN,
            )
        ]
        if shutter_rooms:
            sh_w = round(min(1200.0, max(450.0, 150.0 * len(shutter_rooms))), 1)
            sh_div = round(sh_w * 0.30, 1)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=f"{floor_prefix}Motorized Window Shutters / Blinds",
                    category=CircuitCategory.SHUTTERS,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[r.id for r in shutter_rooms],
                    connected_load_w=sh_w,
                    diversity_factor=0.30,
                    diversified_load_w=sh_div,
                    power_factor=0.90,
                    design_current_ib_a=round(sh_div / (u0 * 0.90), 2),
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_radial_length_m(
                        db, shutter_rooms, defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c(shutter_rooms, standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.B,
                    min_breaker_in_a=10,
                    min_cable_mm2=1.5,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    if (
        (not is_commercial)
        and brief.heating_provision == "electric_heaters"
        and brief.hvac_mode != "heat_pump_ufh"
    ):
        heater_rooms = [
            r
            for r in rooms
            if r.normalized_type
            in (
                RoomType.LIVING_ROOM,
                RoomType.KITCHEN_LIVING,
                RoomType.MASTER_BEDROOM,
                RoomType.BEDROOM,
                RoomType.OPEN_OFFICE,
            )
            and not r.is_outdoor
        ]
        # BS 7671 / Cyprus practice: max 3x 1.5 kW wall heater switches per 20A 2.5mm² RCBO circuit
        for chunk_i in range(0, len(heater_rooms), 3):
            chunk = heater_rooms[chunk_i : chunk_i + 3]
            htr_w = round(1500.0 * len(chunk), 1)
            htr_div = round(htr_w * 0.70, 1)
            sfx = f" #{chunk_i // 3 + 1}" if len(heater_rooms) > 3 else ""
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=(
                        f"{floor_prefix}Space Heating Provision — 20A DP Heater Switches{sfx}"
                    ),
                    category=CircuitCategory.SPACE_HEATING,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[r.id for r in chunk],
                    connected_load_w=htr_w,
                    diversity_factor=0.70,
                    diversified_load_w=htr_div,
                    power_factor=1.0,
                    design_current_ib_a=round(htr_div / u0, 2),
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_radial_length_m(
                        db, chunk, defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c(chunk, standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.B,
                    min_breaker_in_a=16,
                    min_cable_mm2=2.5,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    if (not is_commercial) and brief.include_bathroom_towel_rails:
        bath_rooms = [
            r for r in rooms if r.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE)
        ]
        if bath_rooms:
            tr_w = round(400.0 * len(bath_rooms), 1)
            tr_div = round(tr_w * 0.80, 1)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=(
                        f"{floor_prefix}Bathroom Heated Towel Rails (13A SFCU, Outside Zone 2)"
                    ),
                    category=CircuitCategory.SPACE_HEATING,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[r.id for r in bath_rooms],
                    connected_load_w=tr_w,
                    diversity_factor=0.80,
                    diversified_load_w=tr_div,
                    power_factor=1.0,
                    design_current_ib_a=round(tr_div / u0, 2),
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_radial_length_m(
                        db, bath_rooms, defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c(bath_rooms, standards, overrides),
                    grouping_count=1,
                    preferred_curve=BreakerCurve.B,
                    min_breaker_in_a=16,
                    min_cable_mm2=2.5,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )

    mu_pol = kb.circuit_rules.multi_unit_appliance_policy
    min_kitchen_m2 = 2.5 if floor_prefix else mu_pol.min_distinct_kitchen_area_m2
    for room in rooms:
        rt = tmpl_std.rooms[room.normalized_type]
        is_per_unit_res_room = (not is_commercial) and (
            (
                room.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
                and room.area_m2 >= min_kitchen_m2
            )
            or (
                room.normalized_type == RoomType.UTILITY
                and room.area_m2 >= mu_pol.min_distinct_utility_area_m2
            )
        )
        for app in rt.dedicated_appliances:
            if (
                is_commercial
                and room.normalized_type == RoomType.KITCHEN
                and app.category in (CircuitCategory.COOKER, CircuitCategory.OVEN)
            ):
                continue
            if (
                not is_commercial
                and room.normalized_type == RoomType.PLANT_ROOM
                and app.key == "plant_3p_hvac_chiller"
            ):
                continue
            if is_per_unit_res_room:
                unit_limit = (
                    mu_pol.max_residential_kitchen_units
                    if room.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
                    else mu_pol.max_residential_utility_units
                )
                scoped_prior = sum(1 for k in emitted_keys if k.startswith(f"{app.key}@"))
                prior_units = scoped_prior if scoped_prior > 0 else int(app.key in emitted_keys)
                emit_key = f"{app.key}@{room.id}"
                if prior_units >= unit_limit or emit_key in emitted_keys:
                    continue
                emitted_keys.add(emit_key)
                emitted_keys.add(app.key)
            else:
                if app.key in emitted_keys:
                    continue
                emitted_keys.add(app.key)
            div_w = round(app.connected_w * app.diversity, 1)
            v_nom = ul if app.is_three_phase else u0
            # Dedicated single fixed appliances size final circuit Ib at 100% rated load
            # (BS 7671 Reg 433.1); multi-element COOKER legally uses OSG Table A2 diversity.
            ib_load_w = (
                app.connected_w
                if app.category
                in (
                    CircuitCategory.WATER_HEATER,
                    CircuitCategory.OVEN,
                    CircuitCategory.APPLIANCE,
                    CircuitCategory.HEAT_PUMP,
                    CircuitCategory.HVAC_3P,
                    CircuitCategory.WATER_PUMP,
                )
                else div_w
            )
            ib = round(
                ib_load_w / (math.sqrt(3.0) * v_nom * app.power_factor)
                if app.is_three_phase
                else ib_load_w / (v_nom * app.power_factor),
                2,
            )
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=f"{floor_prefix}{app.label} ({room.raw_label})",
                    category=app.category,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[room.id],
                    connected_load_w=app.connected_w,
                    diversity_factor=app.diversity,
                    diversified_load_w=div_w,
                    power_factor=app.power_factor,
                    design_current_ib_a=ib,
                    nominal_voltage_v=v_nom,
                    is_three_phase=app.is_three_phase,
                    length_m=_estimate_radial_length_m(
                        db, [room], defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c([room], standards, overrides),
                    grouping_count=1,
                    preferred_curve=app.curve,
                    min_breaker_in_a=app.min_breaker_in_a,
                    min_cable_mm2=app.min_cable_mm2,
                    rcd_protected=True,
                    rcd_idn_ma=rcd_idn,
                    vd_limit_pct=eac_std.voltage_drop_limits_pct.power,
                )
            )
        if (
            is_commercial
            and room.normalized_type == RoomType.KITCHEN
            and "commercial_kitchenette_boiler" not in emitted_keys
        ):
            emitted_keys.add("commercial_kitchenette_boiler")
            kb_w = 2500.0
            kb_div = round(kb_w * 0.80, 1)
            kb_ib = round(kb_w / u0, 2)
            circuits.append(
                CircuitSpec(
                    circuit_id=_alloc_cid(next_id),
                    board_id=board_id,
                    description=(
                        f"{floor_prefix}Kitchenette Water Boiler / Coffee Radial ({room.raw_label})"
                    ),
                    category=CircuitCategory.APPLIANCE,
                    topology=CircuitTopology.RADIAL,
                    room_ids=[room.id],
                    connected_load_w=kb_w,
                    diversity_factor=0.80,
                    diversified_load_w=kb_div,
                    power_factor=1.0,
                    design_current_ib_a=kb_ib,
                    nominal_voltage_v=u0,
                    is_three_phase=False,
                    length_m=_estimate_radial_length_m(
                        db, [room], defaults.vertical_drop_allowance_m
                    ),
                    installation_method=method,
                    ambient_temp_c=_resolve_ambient_c([room], standards, overrides),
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


def _generate_board_circuits(
    *,
    rooms: list[Room],
    db: Point2D,
    board_id: str,
    floor_prefix: str,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    next_id: list[int],
    emitted_keys: set[str],
    is_commercial: bool = False,
    use_central_comm_hvac: bool = False,
    exclude_lighting_room_ids: set[str] | None = None,
) -> list[CircuitSpec]:
    """Generate lighting, socket ring, split A/C, and appliance circuits for one board."""
    circuits = _build_board_lighting_circuits(
        rooms=rooms,
        db=db,
        board_id=board_id,
        floor_prefix=floor_prefix,
        standards=standards,
        overrides=overrides,
        next_id=next_id,
        is_commercial=is_commercial,
        exclude_lighting_room_ids=exclude_lighting_room_ids,
    )
    circuits.extend(
        _build_board_socket_circuits(
            rooms=rooms,
            db=db,
            board_id=board_id,
            floor_prefix=floor_prefix,
            standards=standards,
            overrides=overrides,
            next_id=next_id,
        )
    )
    circuits.extend(
        _build_board_ac_shutter_appliance_circuits(
            rooms=rooms,
            db=db,
            board_id=board_id,
            floor_prefix=floor_prefix,
            standards=standards,
            overrides=overrides,
            next_id=next_id,
            emitted_keys=emitted_keys,
            is_commercial=is_commercial,
            use_central_comm_hvac=use_central_comm_hvac,
        )
    )
    return circuits
