"""Single main DB, IP65 Swimming Pool DB, EPS Backup DB & top-level board dispatcher."""

from __future__ import annotations

from typing import Literal

from cyelec.models.electrical import (
    BoardModuleSlot,
    BoardOverride,
    CircuitCategory,
    DinRailBoardLayout,
    ElectricalDesignResult,
    SolvedCircuit,
)
from cyelec.solver.engineering.commercial_boards import _build_commercial_panelboards
from cyelec.solver.engineering.din_packing import (
    _COMMERCIAL_BUILDING_TYPES,
    _circuit_slot,
    _device_power_loss_w,
)
from cyelec.solver.engineering.enclosures import (
    _DinBoardContext,
    _finalize_board,
    _meter_tails_spec,
    _min_icu_for_ipf_ka,
    _pv_ac_feeder_spec,
    _resolve_board_spd,
    is_spd_type12_required,
)
from cyelec.solver.engineering.multifloor_boards import _build_multifloor_din_boards


def _select_eps_circuits(design: ElectricalDesignResult) -> list[SolvedCircuit]:
    """Select up to 8 essential/life-safety circuits exclusively backed by DB-EPS."""
    eps_cats = frozenset(
        {
            CircuitCategory.ELV_POWER,
            CircuitCategory.KNX_BUS,
            CircuitCategory.UPS_SERVER,
            CircuitCategory.SMOKE_DETECTION,
            CircuitCategory.WATER_PUMP,
            CircuitCategory.FIRE_ALARM,
            CircuitCategory.EMERGENCY_LIGHTING,
        }
    )
    eps_circs: list[SolvedCircuit] = [c for c in design.circuits if c.spec.category in eps_cats]
    first_light = next(
        (c for c in design.circuits if c.spec.category == CircuitCategory.LIGHTING), None
    )
    if first_light is not None and first_light not in eps_circs:
        eps_circs.insert(0, first_light)
    first_ring = next(
        (c for c in design.circuits if c.spec.category == CircuitCategory.SOCKET_RING), None
    )
    if first_ring is not None and first_ring not in eps_circs:
        eps_circs.append(first_ring)
    return eps_circs[:8]


def _build_single_main_db(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build single-board DB1 / <=100A commercial MDB1 layout."""
    design = ctx.design
    board_id = design.building.db_anchor.id
    ov = ctx.board_overrides.get(board_id)
    is_3p = ctx.is_3p
    brief = ctx.brief
    ipf_origin = ctx.ipf_origin
    min_icu = ctx.min_icu
    is_commercial = ctx.is_commercial
    supply_in = ctx.supply_in
    main_in = (
        ov.main_isolator_a
        if (ov is not None and ov.main_isolator_a is not None)
        else ctx.main_in
    )
    include_spd, spd_txt, spd_lbl = _resolve_board_spd(
        ov, default_present=True, default_t12=ctx.spd_t12_default
    )
    incomer_ph = ctx.incomer_ph
    poles_lbl = ctx.poles_lbl
    w_main = ctx.w_main
    layouts: list[DinRailBoardLayout] = []
    # Single-board building (DB1 / <=100A commercial MDB1)
    db_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"MAIN ISOLATOR {main_in}A {poles_lbl}",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=w_main,
                kind="incomer",
                code="Q0",
                label=f"{main_in}A {poles_lbl}",
                phase=incomer_ph,
                rating_a=main_in,
                power_loss_w=_device_power_loss_w("incomer", main_in, is_3p),
            ),
        )
    ]
    db_extra: dict[str, tuple[str, str, str]] = {
        "Q0": (
            f"{main_in}A {poles_lbl} Main Isolator (IEC 60947-3)",
            _meter_tails_spec(supply_in, is_3p),
            "Main Incoming Supply Isolator from EAC Meter Cabinet",
        )
    }
    if design.include_tt_main_rcd_s:
        db_slots.append(
            (
                "MAIN RCD 100mA TYPE-S",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="rcd_s",
                    code="F0",
                    label="100mA-S",
                    phase=incomer_ph,
                    rating_a=main_in,
                    power_loss_w=_device_power_loss_w("rcd_s", main_in, is_3p),
                ),
            )
        )
        db_extra["F0"] = (
            f"{main_in}A {poles_lbl} 100mA Type-S RCCB (IEC 61008-1)",
            "Internal Busbar",
            "Upstream Time-Delayed Selective RCD (TT Earthing)",
        )
    if include_spd:
        db_slots.append(
            (
                spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="spd",
                    code="SPD",
                    label=spd_lbl,
                    phase=incomer_ph,
                    power_loss_w=_device_power_loss_w("spd", None, is_3p),
                ),
            )
        )
        db_extra["SPD"] = (
            spd_txt,
            "16mm² Cu PE (<0.5m)",
            "Transient Overvoltage Surge Protection (Reg 443)",
        )
    if design.building.pv_capacity_kva > 0:
        pv_a, pv_cbl = _pv_ac_feeder_spec(design.building.pv_capacity_kva, is_3p)
        db_slots.append(
            (
                f"PV AC RCBO/ISOL {pv_a}A",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="pv_isol",
                    code="Q-PV",
                    label=f"PV {design.building.pv_capacity_kva:g}kVA",
                    phase=incomer_ph,
                    rating_a=pv_a,
                    power_loss_w=_device_power_loss_w("pv_isol", pv_a, is_3p),
                ),
            )
        )
        db_extra["Q-PV"] = (
            f"{pv_a}A Lockable AC Isolator + Bidirectional RCBO "
            f"({design.building.pv_capacity_kva:g} kVA)",
            pv_cbl,
            "RES Own Consumption PV Bidirectional Feeder (EAC 2026 Annex 1)",
        )
    db_aux_slots: list[tuple[str, BoardModuleSlot]] = []
    if brief.include_knx:
        for k_code, k_title, k_lbl, k_desc in (
            ("KNX-P", "KNX PSU 640mA", "KNX PSU", "KNX 640mA Bus Power Supply + Choke"),
            (
                "KNX-S",
                "KNX 8-CH SWITCH ACTUATOR",
                "KNX 8CH",
                "KNX 8-Channel Lighting Relay Actuator",
            ),
            (
                "KNX-D",
                "KNX 4-CH SHUTTER/DIM ACT",
                "KNX DIM",
                "KNX 4-Channel Shutter & DALI Dimming Actuator",
            ),
        ):
            db_aux_slots.append(
                (
                    k_title,
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=4,
                        kind="knx",
                        code=k_code,
                        label=k_lbl,
                        phase="L1",
                        power_loss_w=_device_power_loss_w("knx", None, False),
                    ),
                )
            )
            db_extra[k_code] = ("4M DIN KNX Module", "KNX EIB Bus 2x2x0.8mm", k_desc)

    has_ext_timer = any(
        "photocell" in c.spec.description.lower() or "astro timer" in c.spec.description.lower()
        for c in design.circuits
    )
    if has_ext_timer:
        db_aux_slots.append(
            (
                "ASTRO / PHOTOCELL TIMER",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=2,
                    kind="timer",
                    code="TWL",
                    label="ASTRO 2M",
                    phase="L1",
                    power_loss_w=_device_power_loss_w("timer", None, False),
                ),
            )
        )
        db_extra["TWL"] = (
            "2M DIN Astronomical Timeclock + Twilight Photocell Relay",
            "1.5 mm² Control Loop",
            "Automatic Dusk-to-Dawn Exterior Facade & Perimeter Lighting Control (Sec. 714)",
        )
    has_stair_timer = any(
        "staircase timer" in c.spec.description.lower() for c in design.circuits
    )
    if has_stair_timer:
        db_aux_slots.append(
            (
                "STAIRCASE TIMER RELAY",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=1,
                    kind="timer",
                    code="KT1",
                    label="STAIR 1M",
                    phase="L1",
                    power_loss_w=_device_power_loss_w("timer", None, False),
                ),
            )
        )
        db_extra["KT1"] = (
            "1M DIN Staircase Time-Lag Relay (0.5–10 min + Pre-Off Warning)",
            "1.5 mm² Push-Button Loop",
            "Communal Stairwell & Landing Timed Push-Button Lighting Controller",
        )

    main_circs = (
        [c for c in design.circuits if c.spec.circuit_id not in ctx.eps_circuit_ids]
        if ctx.eps_circuit_ids
        else design.circuits
    )
    max_fin = max((c.breaker_in_a for c in main_circs), default=32)
    sel_ok = main_in >= max_fin
    prot_mode = (
        ov.protection_mode
        if (ov is not None and ov.protection_mode is not None)
        else brief.final_circuit_protection
    )
    db_prot_txt = (
        f"{'Per-Phase' if is_3p else 'Group'} 30mA RCCB + 1P MCBs"
        if prot_mode == "rccb_mcb"
        else f"{'Per-Phase Isolators + ' if is_3p else ''}Max Final {max_fin}A 30mA RCBO"
    )
    layouts.append(
        _finalize_board(
            board_id=board_id,
            floor="GF",
            board_role="main",
            parent_board_id=None,
            raw_slots=db_slots,
            circuits=main_circs,
            extra_legend=db_extra,
            incoming_supply_spec=_meter_tails_spec(supply_in, is_3p),
            incoming_ipf_ka=ipf_origin,
            min_device_icu_ka=min_icu,
            selectivity_pass=sel_ok,
            selectivity_note=(
                f"Main {main_in}A + 100mA Type-S -> {db_prot_txt} "
                f"(Ipf={ipf_origin:.1f} kA <= Icu={min_icu:.0f} kA)"
            ),
            busbar_req_a=main_in,
            is_commercial=is_commercial,
            per_phase_circuits=main_circs,
            aux_slots=db_aux_slots,
            protection_mode=prot_mode,
            is_three_phase_board=is_3p,
            board_override=ov,
        )
    )

    return layouts


def _build_pool_secondary_board(
    ctx: _DinBoardContext,
    pool_feeder: SolvedCircuit,
) -> list[DinRailBoardLayout]:
    """Build dedicated outdoor IP65 Pool Plant Secondary Board (DB-POOL, BS 7671 Sec 702)."""
    ov = ctx.board_overrides.get("DB-POOL")
    ipf_origin = ctx.ipf_origin
    layouts: list[DinRailBoardLayout] = []
    pool_parent = pool_feeder.spec.board_id
    pool_3p = pool_feeder.spec.is_three_phase
    pool_in = (
        ov.main_isolator_a
        if (ov is not None and ov.main_isolator_a is not None)
        else max(25, pool_feeder.breaker_in_a)
    )
    pool_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"LOCAL ISOLATOR {pool_in}A {'4P' if pool_3p else '2P'}",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4 if pool_3p else 2,
                kind="incomer",
                code="Q-P0",
                label=f"{pool_in}A {'4P' if pool_3p else '2P'}",
                phase="3P" if pool_3p else "L1",
                rating_a=pool_in,
                power_loss_w=_device_power_loss_w("incomer", pool_in, pool_3p),
            ),
        ),
        (
            "P1 POOL FILTRATION PUMP 16A C RCBO",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4 if pool_3p else 2,
                kind="rcbo",
                code="P1",
                label="16A C",
                phase="3P" if pool_3p else "L1",
                rating_a=16,
                power_loss_w=_device_power_loss_w("rcbo", 16, pool_3p),
            ),
        ),
        (
            "P2 UNDERWATER SELV 12V LED 6A B RCBO",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=2,
                kind="rcbo",
                code="P2",
                label="6A B",
                phase="L1",
                rating_a=6,
                power_loss_w=_device_power_loss_w("rcbo", 6, False),
            ),
        ),
        (
            "P3 SALT CHLORINATOR / DOSING 10A B RCBO",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=2,
                kind="rcbo",
                code="P3",
                label="10A B",
                phase="L2" if pool_3p else "L1",
                rating_a=10,
                power_loss_w=_device_power_loss_w("rcbo", 10, False),
            ),
        ),
        (
            "P4 PLANT ROOM IP65 SOCKET 16A B RCBO",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=2,
                kind="rcbo",
                code="P4",
                label="16A B",
                phase="L3" if pool_3p else "L1",
                rating_a=16,
                power_loss_w=_device_power_loss_w("rcbo", 16, False),
            ),
        ),
    ]
    pool_supply = (
        f"{pool_feeder.cable_mm2:g}/{pool_feeder.cpc_mm2:g}mm² XLPE/SWA from "
        f"{pool_parent} ({pool_feeder.spec.circuit_id} {pool_feeder.breaker_in_a}A "
        f"{pool_feeder.breaker_curve.value}, {pool_feeder.spec.length_m:g}m)"
    )
    pool_extra = {
        "Q-P0": (
            f"{pool_in}A {'4P' if pool_3p else '2P'} Local Isolator",
            pool_supply,
            "Pool Plant Room Main Disconnection (IP65 Lockable)",
        ),
        "P1": (
            f"16A {'3P' if pool_3p else '1P'} Type C 30mA RCBO",
            "2.5/2.5 mm² Cu",
            "Pool Circulation & Filtration Pump Motor (Zone 2/Plant)",
        ),
        "P2": (
            "6A 1P Type B 30mA RCBO + SELV 12V AC Tx",
            "1.5/1.5 mm² Cu",
            "Underwater Pool LED Lighting (BS 7671 Sec. 702 Zone 0 SELV)",
        ),
        "P3": (
            "10A 1P Type B 30mA RCBO",
            "1.5/1.5 mm² Cu",
            "Salt Electrolysis Chlorinator & Automatic pH Dosing",
        ),
        "P4": (
            "16A 1P Type B 30mA RCBO",
            "2.5/2.5 mm² Cu",
            "Pool Plant Room IP65 Maintenance Socket (>3.5m Zone 2)",
        ),
    }
    pool_inc_spd, pool_spd_txt, pool_spd_lbl = _resolve_board_spd(
        ov, default_present=False, default_t12=ctx.spd_t12_default
    )
    if pool_inc_spd:
        pool_slots.insert(
            1,
            (
                pool_spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4 if pool_3p else 2,
                    kind="spd",
                    code="SPD-P",
                    label=pool_spd_lbl,
                    phase="3P" if pool_3p else "L1",
                    power_loss_w=_device_power_loss_w("spd", None, pool_3p),
                ),
            ),
        )
        pool_extra["SPD-P"] = (
            pool_spd_txt,
            "16mm² Cu PE (<0.5m)",
            "Pool Plant Local Surge Protection (Reg 443)",
        )
    pool_ipf = round(
        (pool_feeder.ik1_min_a / 1000.0) if pool_feeder.ik1_min_a else max(0.8, ipf_origin * 0.45),
        2,
    )
    pool_icu = _min_icu_for_ipf_ka(max(0.5, pool_ipf))
    layouts.append(
        _finalize_board(
            board_id="DB-POOL",
            floor="SITE / POOL PLANT",
            board_role="secondary_pool",
            parent_board_id=pool_parent,
            raw_slots=pool_slots,
            circuits=[pool_feeder],
            extra_legend=pool_extra,
            incoming_supply_spec=pool_supply,
            incoming_ipf_ka=max(0.5, pool_ipf),
            min_device_icu_ka=pool_icu,
            selectivity_pass=True,
            selectivity_note=(
                f"Feeder {pool_feeder.spec.circuit_id} ({pool_feeder.breaker_in_a}A 100mA Type-S) "
                f"-> Local 30mA RCBOs + Sec. 702 Bonding "
                f"(Ipf={max(0.5, pool_ipf):.2f} kA <= {pool_icu:g} kA)"
            ),
            busbar_req_a=max(63, pool_in),
            is_outdoor_ip65=True,
            modules_per_row=12,
            min_rows=2,
            board_override=ov,
        )
    )

    return layouts


def _build_eps_backup_board(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build dedicated Essential / EPS Backup Secondary Board (DB-EPS, EAC 2026 Storage Guide)."""
    ov = ctx.board_overrides.get("DB-EPS")
    design = ctx.design
    is_3p = ctx.is_3p
    brief = ctx.brief
    ipf_origin = ctx.ipf_origin
    is_commercial = ctx.is_commercial
    incomer_ph = ctx.incomer_ph
    poles_lbl = ctx.poles_lbl
    w_main = ctx.w_main
    layouts: list[DinRailBoardLayout] = []
    eps_selected = _select_eps_circuits(design)

    eps_in = (
        ov.main_isolator_a if (ov is not None and ov.main_isolator_a is not None) else 40
    )
    eps_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"EPS ATS {eps_in}A + N-E ISLANDING RELAY",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="ats",
                code="ATS",
                label=f"ATS {eps_in}A",
                phase=incomer_ph,
                rating_a=eps_in,
                power_loss_w=_device_power_loss_w("ats", eps_in, is_3p),
            ),
        ),
        (
            f"EPS LOCAL ISOLATOR {eps_in}A {poles_lbl}",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=w_main,
                kind="incomer",
                code="Q-E0",
                label=f"{eps_in}A {poles_lbl}",
                phase=incomer_ph,
                rating_a=eps_in,
                power_loss_w=_device_power_loss_w("incomer", eps_in, is_3p),
            ),
        ),
    ]
    eps_supply = (
        f"Hybrid Inverter EPS Port ({brief.battery_storage_kwh:g} kWh LFP) -> "
        f"{eps_in}A ATS + Islanding N-E Bonding Contactor (EAC 2026 Storage Guide)"
    )
    eps_extra = {
        "ATS": (
            f"{eps_in}A Automatic Transfer Switch + N-E Contactor",
            "10/10 mm² Cu from Hybrid Inverter EPS",
            "EAC 2026 Anti-Islanding EPS Changeover & Neutral-Earth Interlock",
        ),
        "Q-E0": (
            f"{eps_in}A {poles_lbl} EPS Local Isolator",
            "Internal Busbar",
            "Essential Backup Loads Local Disconnection Switch",
        ),
    }
    eps_inc_spd, eps_spd_txt, eps_spd_lbl = _resolve_board_spd(
        ov, default_present=False, default_t12=ctx.spd_t12_default
    )
    if eps_inc_spd:
        eps_slots.append(
            (
                eps_spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="spd",
                    code="SPD-EPS",
                    label=eps_spd_lbl,
                    phase=incomer_ph,
                    power_loss_w=_device_power_loss_w("spd", None, is_3p),
                ),
            )
        )
        eps_extra["SPD-EPS"] = (
            eps_spd_txt,
            "16mm² Cu PE (<0.5m)",
            "EPS Backup Board Surge Protection (Reg 443)",
        )
    if ov is not None and ov.circuit_order:
        from cyelec.solver.engineering.enclosures import _sort_circuits_by_order

        eps_selected = _sort_circuits_by_order(eps_selected, ov.circuit_order)
    for c in eps_selected:
        eps_slots.append(_circuit_slot(c))
    eps_ipf = round(max(1.2, ipf_origin * 0.65), 2)
    eps_icu = _min_icu_for_ipf_ka(eps_ipf)
    layouts.append(
        _finalize_board(
            board_id="DB-EPS",
            floor="GF / EPS BACKUP",
            board_role="secondary_eps",
            parent_board_id=design.building.db_anchor.id,
            raw_slots=eps_slots,
            circuits=eps_selected,
            extra_legend=eps_extra,
            incoming_supply_spec=eps_supply,
            incoming_ipf_ka=eps_ipf,
            min_device_icu_ka=eps_icu,
            selectivity_pass=True,
            selectivity_note=(
                f"Hybrid Inverter EPS + {eps_in}A ATS -> Critical 30mA RCBOs "
                f"(Grid-mode Ipf={eps_ipf:.2f} kA <= Icu={eps_icu:.0f} kA; Island-mode N-E Bonded)"
            ),
            busbar_req_a=max(63, eps_in),
            is_commercial=is_commercial,
            board_override=ov,
        )
    )

    return layouts


def _build_ev_parking_secondary_board(
    ctx: _DinBoardContext,
    ev_feeder: SolvedCircuit,
) -> list[DinRailBoardLayout]:
    """Build dedicated IP65/IK08 EPBD EV-Ready Load-Managed Sub-DB (DB-EV, BS 7671 Sec. 722)."""
    ov = ctx.board_overrides.get("DB-EV")
    ipf_origin = ctx.ipf_origin
    brief = ctx.brief
    ev_parent = ev_feeder.spec.board_id
    ev_in = (
        ov.main_isolator_a
        if (ov is not None and ov.main_isolator_a is not None)
        else max(40, ev_feeder.breaker_in_a)
    )
    n_ways = max(2, min(brief.apartment_count, 6))
    ev_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"LOCAL ISOLATOR {ev_in}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="incomer",
                code="Q-EV0",
                label=f"{ev_in}A 4P",
                phase="3P",
                rating_a=ev_in,
                power_loss_w=_device_power_loss_w("incomer", ev_in, True),
            ),
        ),
    ]
    ev_supply = (
        f"{ev_feeder.cable_mm2:g}/{ev_feeder.cpc_mm2:g}mm² Cu XLPE/SWA from "
        f"{ev_parent} ({ev_feeder.spec.circuit_id} {ev_feeder.breaker_in_a}A "
        f"{ev_feeder.breaker_curve.value}, {ev_feeder.spec.length_m:g}m)"
    )
    ev_extra: dict[str, tuple[str, str, str]] = {
        "Q-EV0": (
            f"{ev_in}A 4P Lockable Local Main Isolator (IP65)",
            ev_supply,
            "EV Parking Sub-DB Main Disconnection (BS 7671 Sec. 722)",
        ),
    }
    ev_inc_spd, ev_spd_txt, ev_spd_lbl = _resolve_board_spd(
        ov, default_present=True, default_t12=False
    )
    if ev_inc_spd:
        ev_slots.append(
            (
                f"{ev_spd_txt} 4P",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="spd",
                    code="SPD-EV",
                    label=ev_spd_lbl,
                    phase="3P",
                    power_loss_w=_device_power_loss_w("spd", None, True),
                ),
            )
        )
        ev_extra["SPD-EV"] = (
            f"{ev_spd_txt} 4P Surge Protection Device",
            "16mm² Cu PE (<0.5m)",
            "EV Sub-Distribution Transient Overvoltage Protection",
        )
    ev_slots.append(
        (
            "DYNAMIC LOAD MANAGER (DLM)",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="dlm",
                code="DLM",
                label="EV DLM",
                phase="3P",
                power_loss_w=_device_power_loss_w("dlm", None, True),
            ),
        )
    )
    ev_extra["DLM"] = (
        "4M DIN Dynamic Load Management Controller + 3x CT Clamps",
        "Modbus RTU / RS485 Bus",
        "Dynamic Load Balancing across Parking EV Bays (EU EPBD 2024/1275)",
    )
    phases: tuple[Literal["L1", "L2", "L3"], ...] = ("L1", "L2", "L3")
    for idx in range(1, n_ways + 1):
        ph = phases[(idx - 1) % 3]
        code = f"EV{idx}"
        ev_slots.append(
            (
                f"{code} BAY #{idx} 32A TYPE-A+6mA DC RCBO",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=2,
                    kind="rcbo",
                    code=code,
                    label="32A EV",
                    phase=ph,
                    rating_a=32,
                    power_loss_w=_device_power_loss_w("rcbo", 32, False),
                ),
            )
        )
        ev_extra[code] = (
            "32A 1P Type A + 6mA DC RDC-DD EV RCBO (BS 7671 Sec. 722)",
            "6.0/6.0 mm² Cu XLPE in Conduit / Tray",
            f"Parking Bay #{idx} Mode 3 EV Charger Point (7.4 kW DLM Controlled)",
        )

    ev_ipf = round(
        (ev_feeder.ik1_min_a / 1000.0) if ev_feeder.ik1_min_a else max(1.0, ipf_origin * 0.55),
        2,
    )
    ev_icu = _min_icu_for_ipf_ka(max(0.6, ev_ipf))
    return [
        _finalize_board(
            board_id="DB-EV",
            floor="PARKING / EV CHARGING",
            board_role="secondary_ev",
            parent_board_id=ev_parent,
            raw_slots=ev_slots,
            circuits=[ev_feeder],
            extra_legend=ev_extra,
            incoming_supply_spec=ev_supply,
            incoming_ipf_ka=max(0.6, ev_ipf),
            min_device_icu_ka=ev_icu,
            selectivity_pass=True,
            selectivity_note=(
                f"Feeder {ev_feeder.spec.circuit_id} ({ev_feeder.breaker_in_a}A 3P 100mA Type-S) "
                f"-> DLM Controller + {n_ways}x 32A Type A+6mA DC EV RCBOs (BS 7671 Sec. 722)"
            ),
            busbar_req_a=max(63, ev_in),
            is_outdoor_ip65=True,
            modules_per_row=18,
            min_rows=2,
            board_override=ov,
        )
    ]


def compute_din_rail_layouts(
    design: ElectricalDesignResult,
    board_overrides: dict[str, BoardOverride] | None = None,
) -> list[DinRailBoardLayout]:
    """Build complete IEC 61439 Main & Secondary Distribution Board designs + door schedules."""
    from cyelec.solver.eac_compliance import iec_din_incomer_rating_a

    eac = design.eac_compliance
    is_3p = eac.supply_phases == 3
    spd_t12 = is_spd_type12_required(design)
    ipf_origin = design.prospective_fault_current_ka
    if (
        design.power_source_design is not None
        and design.power_source_design.transformer_ik3_ka is not None
    ):
        ipf_origin = max(ipf_origin, design.power_source_design.transformer_ik3_ka)
    supply_in = eac.recommended_main_breaker_a
    din_main_in = iec_din_incomer_rating_a(supply_in)
    eps_active = bool(
        design.residential_brief.include_eps_backup
        and design.residential_brief.battery_storage_kwh > 0
    )
    eps_ids = (
        frozenset(c.spec.circuit_id for c in _select_eps_circuits(design))
        if eps_active
        else frozenset()
    )
    ctx = _DinBoardContext(
        design=design,
        is_3p=is_3p,
        brief=design.residential_brief,
        ipf_origin=ipf_origin,
        min_icu=_min_icu_for_ipf_ka(ipf_origin, ct_metering=eac.ct_metering_required),
        is_commercial=design.building.building_type in _COMMERCIAL_BUILDING_TYPES,
        supply_in=supply_in,
        main_in=din_main_in,
        spd_txt="SPD TYPE 1+2 50kA" if spd_t12 else "SPD TYPE 2 40kA",
        spd_lbl="T1+2 50kA" if spd_t12 else "T2 40kA",
        incomer_ph="3P" if is_3p else "L1",
        poles_lbl="4P" if is_3p else "2P",
        w_main=4 if is_3p else 2,
        spd_t12_default=spd_t12,
        board_overrides=dict(board_overrides) if board_overrides else {},
        eps_circuit_ids=eps_ids,
    )

    if design.building.sub_boards:
        layouts = _build_multifloor_din_boards(ctx)
    elif ctx.is_commercial and ctx.supply_in > 100:
        layouts = _build_commercial_panelboards(ctx)
    else:
        layouts = _build_single_main_db(ctx)

    pool_feeder = next(
        (c for c in design.circuits if c.spec.category == CircuitCategory.POOL), None
    )
    if ctx.brief.include_pool and pool_feeder is not None:
        layouts.extend(_build_pool_secondary_board(ctx, pool_feeder))

    ev_sub_feeder = next(
        (
            c
            for c in design.circuits
            if c.spec.category == CircuitCategory.EV_CHARGER
            and "db-ev" in c.spec.description.lower()
        ),
        None,
    )
    if ev_sub_feeder is not None:
        layouts.extend(_build_ev_parking_secondary_board(ctx, ev_sub_feeder))

    if eps_active:
        layouts.extend(_build_eps_backup_board(ctx))

    return layouts
