"""Multi-floor Main Distribution Board (MDB) and floor Sub-DB layout builders."""

from __future__ import annotations

from cyelec.models.electrical import (
    BoardModuleSlot,
    DinRailBoardLayout,
    EacMultiMeterBankSummary,
)
from cyelec.solver.engineering.din_packing import _device_power_loss_w
from cyelec.solver.engineering.enclosures import (
    _DinBoardContext,
    _finalize_board,
    _meter_tails_spec,
    _min_icu_for_ipf_ka,
    _pv_ac_feeder_spec,
    _resolve_board_spd,
)


def _build_eac_meter_bank_board(
    ctx: _DinBoardContext,
    bank: EacMultiMeterBankSummary,
) -> DinRailBoardLayout:
    """Build Cyprus EAC Central Multi-Meter Bank & Busbar Chamber (M-COM + M-101..M-10N)."""
    design = ctx.design
    board_id = design.building.db_anchor.id
    ov = ctx.board_overrides.get(board_id)
    sm_by_board = {sm.board_id: sm for sm in design.sub_mains}
    slots: list[tuple[str, BoardModuleSlot]] = []
    extra: dict[str, tuple[str, str, str]] = {}

    bus_a = (
        ov.main_isolator_a
        if (ov is not None and ov.main_isolator_a is not None)
        else bank.incoming_busbar_rating_a
    )
    slots.append(
        (
            f"EAC SERVICE BUSBAR CHAMBER {bus_a}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=6,
                kind="incomer",
                code="EAC-BUS",
                label=f"{bus_a}A BUS",
                phase="3P",
                rating_a=bus_a,
                power_loss_w=_device_power_loss_w("incomer", bus_a, True),
            ),
        )
    )
    extra["EAC-BUS"] = (
        f"EAC Sealed Cut-Out & {bus_a}A 3P+N Copper Busbar Chamber",
        f"4×{150 if bus_a >= 250 else 95} mm² Cu XLPE/SWA EAC Incoming Service",
        f"EAC Service Incoming Busbar Chamber (Coincident Block Demand "
        f"{bank.building_coincident_demand_kva:.1f} kVA, ks={bank.flat_coincidence_factor:.2f})",
    )

    com_entry = next(
        (e for e in bank.entries if e.service_role == "communal_landlord"), bank.entries[0]
    )
    com_sm = sm_by_board.get("DB-COM")
    com_mode = "CT Meter" if com_entry.ct_metering else "Direct kWh Meter"
    slots.append(
        (
            f"EAC METER {com_entry.meter_id} ({com_entry.supply_tier})",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="meter",
                code=com_entry.meter_id,
                label=f"3x{com_entry.breaker_in_a}A",
                phase="3P",
                rating_a=com_entry.breaker_in_a,
                power_loss_w=_device_power_loss_w("meter", None, True),
            ),
        )
    )
    extra[com_entry.meter_id] = (
        f"EAC {com_mode} — Communal Landlord ({com_entry.supply_tier})",
        _meter_tails_spec(com_entry.breaker_in_a, True),
        f"Independent Communal Landlord EAC Supply ({com_entry.diversified_kva:.1f} kVA) -> DB-COM",
    )

    com_brk = com_sm.breaker_in_a if com_sm else com_entry.breaker_in_a
    slots.append(
        (
            f"FEEDER Q-COM -> DB-COM {com_brk}A",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="feeder",
                code="Q-COM",
                label=f"DB-COM {com_brk}A",
                phase="3P",
                rating_a=com_brk,
                power_loss_w=_device_power_loss_w("feeder", com_brk, True),
            ),
        )
    )
    extra["Q-COM"] = (
        com_sm.device_label if com_sm else f"{com_brk}A 4P Isolator + 100mA Type-S RCD",
        com_entry.submain_cable_spec,
        "Independent Communal Rising Feeder from M-COM -> Secondary Board DB-COM (GF)",
    )

    flat_entries = [e for e in bank.entries if e.service_role == "residential_flat"]
    max_individual = 6
    shown_flats = flat_entries[:max_individual]
    for fe in shown_flats:
        slots.append(
            (
                f"FLAT METER {fe.meter_id} ({fe.supply_tier}) -> {fe.target_board_id}",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=3 if fe.supply_phases == 3 else 2,
                    kind="meter",
                    code=fe.meter_id,
                    label=f"{fe.supply_phases}x{fe.breaker_in_a}A",
                    phase="3P" if fe.supply_phases == 3 else "L1",
                    rating_a=fe.breaker_in_a,
                    power_loss_w=_device_power_loss_w("meter", None, fe.supply_phases == 3),
                ),
            )
        )
        sm_f = sm_by_board.get(fe.target_board_id)
        f_dev = (
            sm_f.device_label
            if sm_f is not None
            else (
                f"EAC Flat Meter {fe.meter_id} ({fe.supply_tier}) + "
                f"{fe.breaker_in_a}A {'4P' if fe.supply_phases == 3 else '2P'} "
                "Rising Sub-Main Switch + 100mA Type-S RCD"
            )
        )
        extra[fe.meter_id] = (
            f_dev,
            fe.submain_cable_spec,
            f"Independent Flat EAC Meter {fe.meter_id} -> Direct Rising Sub-Main to "
            f"{fe.target_board_id} (Not sub-metered via landlord MDB)",
        )
    if len(flat_entries) > max_individual:
        rem = len(flat_entries) - max_individual
        last_m = flat_entries[-1].meter_id
        first_rem = flat_entries[max_individual].meter_id
        slots.append(
            (
                f"ADDITIONAL {rem} FLAT METERS ({first_rem}..{last_m})",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="meter",
                    code=f"+{rem} FLATS",
                    label=f"{first_rem}..{last_m}",
                    phase="3P",
                    power_loss_w=float(rem) * 1.5,
                ),
            )
        )
        extra[f"+{rem} FLATS"] = (
            f"{rem}× Additional Independent EAC Flat Meters ({bank.flat_supply_tier})",
            flat_entries[0].submain_cable_spec,
            f"Additional Independent Flat Rising Sub-Mains ({first_rem}..{last_m})",
        )

    sel_note = (
        f"EAC Multi-Meter Bank: M-COM ({bank.communal_supply_tier}, "
        f"{'CT' if bank.communal_ct_metering else 'Direct'}) -> DB-COM | "
        f"{bank.flat_count}× Independent Flat Meters ({bank.flat_supply_tier}) -> Flat DBs "
        f"[Direct EAC Metering — Zero Flats Behind Landlord MDB]"
    )
    return _finalize_board(
        board_id=board_id,
        floor="GF / EAC METER ROOM",
        board_role="meter_bank",
        parent_board_id=None,
        raw_slots=slots,
        circuits=[],
        extra_legend=extra,
        incoming_supply_spec=(
            f"EAC Service Incoming Feeder -> {bus_a}A Cu Busbar Chamber | "
            f"Coincident Demand {bank.building_coincident_demand_kva:.1f} kVA "
            f"(M-COM {bank.communal_supply_tier} + {bank.flat_count}× {bank.flat_supply_tier})"
        ),
        incoming_ipf_ka=ctx.ipf_origin,
        min_device_icu_ka=max(10.0, ctx.min_icu),
        selectivity_pass=True,
        selectivity_note=sel_note,
        busbar_req_a=bus_a,
        is_panelboard_61439_2=True,
        is_commercial=ctx.is_commercial,
        per_phase_circuits=[],
        protection_mode=ctx.brief.final_circuit_protection,
        is_three_phase_board=True,
        board_override=ov,
    )


def _build_standard_mdb_board(ctx: _DinBoardContext) -> DinRailBoardLayout:
    """Build standard Main Distribution Board (MDB) feeding floor sub-mains."""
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

    is_pb = supply_in > 100 or main_in > 125
    mdb_slots: list[tuple[str, BoardModuleSlot]] = []
    mdb_extra: dict[str, tuple[str, str, str]] = {}
    inc_w = 8 if is_pb else w_main
    inc_kind_txt = "MAIN MCCB" if is_pb else "MAIN ISOLATOR"
    mdb_slots.append(
        (
            f"{inc_kind_txt} {main_in}A {poles_lbl}",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=inc_w,
                kind="incomer",
                code="Q0",
                label=f"{main_in}A {poles_lbl}",
                phase=incomer_ph,
                rating_a=main_in,
                power_loss_w=_device_power_loss_w("incomer", main_in, is_3p),
            ),
        )
    )
    mdb_extra["Q0"] = (
        f"{main_in}A {poles_lbl} {'MCCB' if is_pb else 'Main Isolator (IEC 60947-3)'}",
        _meter_tails_spec(supply_in, is_3p),
        "Main Incoming Supply Isolator from EAC Meter Cabinet",
    )
    if is_pb:
        mdb_slots.append(
            (
                "CT METERING & MULTIMETER",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="meter",
                    code="M1",
                    label="CT METER",
                    phase="3P",
                    power_loss_w=_device_power_loss_w("meter", None, True),
                ),
            )
        )
        mdb_extra["M1"] = (
            "EAC CT Metering / kWh Analyzer",
            "3x CT Secondary 2.5mm²",
            "Three-Phase CT Metering & Power Analyzer",
        )
    if design.include_tt_main_rcd_s and not is_pb:
        # 3-tier TT selectivity: 300mA Type-S on MDB F0 -> 100mA Type-S sub-mains -> 30mA finals
        # (Ra * 0.3A <= 50V holds whenever Ra <= 166 Ohm, BS 7671 Reg 411.5.3 & 536.4.1.4)
        mdb_rcd_ma = 300 if (design.sub_mains and design.ze_or_ra_ohm <= 166.0) else 100
        mdb_slots.append(
            (
                f"MAIN RCD {mdb_rcd_ma}mA TYPE-S",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="rcd_s",
                    code="F0",
                    label=f"{mdb_rcd_ma}mA-S",
                    phase=incomer_ph,
                    rating_a=main_in,
                    power_loss_w=_device_power_loss_w("rcd_s", main_in, is_3p),
                ),
            )
        )
        mdb_extra["F0"] = (
            f"{main_in}A {poles_lbl} {mdb_rcd_ma}mA Type-S RCCB (IEC 61008-1)",
            "Internal Busbar",
            "Upstream Time-Delayed Selective RCD (TT Earthing)",
        )
    if include_spd:
        mdb_slots.append(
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
        mdb_extra["SPD"] = (
            spd_txt,
            "16mm² Cu PE (<0.5m)",
            "Transient Overvoltage Surge Protection (Reg 443)",
        )
    if design.building.pv_capacity_kva > 0:
        pv_a, pv_cbl = _pv_ac_feeder_spec(design.building.pv_capacity_kva, is_3p)
        mdb_slots.append(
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
        mdb_extra["Q-PV"] = (
            f"{pv_a}A Lockable AC Isolator + Bidirectional RCBO "
            f"({design.building.pv_capacity_kva:g} kVA)",
            pv_cbl,
            "RES Own Consumption PV Bidirectional Feeder (EAC 2026 Annex 1)",
        )
    sub_board_id_set = {sb.board_id for sb in design.building.sub_boards}
    for sm in design.sub_mains:
        # Only mount direct children of MDB on MDB; deeper tiers mount on their parent sub-board
        if sm.parent_board_id in sub_board_id_set and sm.parent_board_id != board_id:
            continue
        fcode = f"Q-{sm.board_id}"
        fw = 4 if sm.is_three_phase else 2
        mdb_slots.append(
            (
                f"FEEDER {sm.board_id} {sm.breaker_in_a}A {sm.breaker_curve.value}",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=fw,
                    kind="feeder",
                    code=fcode,
                    label=f"{sm.board_id} {sm.breaker_in_a}A",
                    phase="3P" if sm.is_three_phase else "L1",
                    rating_a=sm.breaker_in_a,
                    power_loss_w=_device_power_loss_w("feeder", sm.breaker_in_a, sm.is_three_phase),
                ),
            )
        )
        mdb_extra[fcode] = (
            sm.device_label,
            f"{sm.cable_mm2:g}/{sm.cpc_mm2:g} mm² Cu ({sm.length_m:g}m)",
            f"Sub-Main Feeder to Secondary Board {sm.board_id} ({sm.floor})",
        )
    mdb_direct = [
        c
        for c in design.circuits
        if c.spec.board_id == board_id and c.spec.circuit_id not in ctx.eps_circuit_ids
    ]
    prot_mode = (
        ov.protection_mode
        if (ov is not None and ov.protection_mode is not None)
        else brief.final_circuit_protection
    )
    final_prot_lbl = (
        "Per-Phase 30mA RCCBs + 1P MCBs" if prot_mode == "rccb_mcb" else "Final 30mA RCBOs"
    )
    max_sm_in = max((sm.breaker_in_a for sm in design.sub_mains), default=40)
    sel_ratio = main_in / max(max_sm_in, 1)
    sel_pass = sel_ratio >= 1.25 or design.include_tt_main_rcd_s
    mdb_rcd_lbl = (
        "300mA Type-S (Δt>=40ms)"
        if (design.sub_mains and design.ze_or_ra_ohm <= 166.0)
        else "100mA Type-S (Δt>=40ms)"
    )
    sel_note = (
        f"Upstream {main_in}A + {mdb_rcd_lbl} -> "
        f"Sub-mains <= {max_sm_in}A -> {final_prot_lbl}: "
        f"{'Time+Current Selective' if sel_pass else 'VERIFY DISCRIMINATION'}"
    )
    return _finalize_board(
        board_id=board_id,
        floor="GF / MAIN",
        board_role="main",
        parent_board_id=None,
        raw_slots=mdb_slots,
        circuits=design.circuits,
        extra_legend=mdb_extra,
        incoming_supply_spec=_meter_tails_spec(supply_in, is_3p),
        incoming_ipf_ka=ipf_origin,
        min_device_icu_ka=min_icu,
        selectivity_pass=sel_pass,
        selectivity_note=sel_note,
        busbar_req_a=main_in,
        is_panelboard_61439_2=is_pb,
        is_commercial=is_commercial,
        per_phase_circuits=mdb_direct,
        protection_mode=prot_mode,
        is_three_phase_board=is_3p,
        board_override=ov,
    )


def _build_multifloor_din_boards(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build Main Distribution Board (or EAC Multi-Meter Bank) plus Secondary Boards."""
    design = ctx.design
    brief = ctx.brief
    ipf_origin = ctx.ipf_origin
    is_commercial = ctx.is_commercial
    main_in = ctx.main_in
    layouts: list[DinRailBoardLayout] = []
    meter_bank = design.eac_compliance.eac_meter_bank

    if meter_bank is not None:
        layouts.append(_build_eac_meter_bank_board(ctx, meter_bank))
    else:
        layouts.append(_build_standard_mdb_board(ctx))

    # 2. Each Floor / Communal / Independent Flat Secondary Distribution Board
    sm_by_board = {sm.board_id: sm for sm in design.sub_mains}
    knx_floor = (
        "GF"
        if any(s.floor == "GF" for s in design.building.sub_boards)
        else design.building.sub_boards[0].floor
    )
    for sb in design.building.sub_boards:
        sb_ov = ctx.board_overrides.get(sb.board_id)
        prot_mode = (
            sb_ov.protection_mode
            if (sb_ov is not None and sb_ov.protection_mode is not None)
            else brief.final_circuit_protection
        )
        sub_m = sm_by_board.get(sb.board_id)
        default_sb_in = sub_m.breaker_in_a if sub_m else 63
        sb_in = (
            sb_ov.main_isolator_a
            if (sb_ov is not None and sb_ov.main_isolator_a is not None)
            else default_sb_in
        )
        sb_poles = "4P" if sb.is_three_phase else "2P"
        sb_w = 4 if sb.is_three_phase else 2
        sb_slots: list[tuple[str, BoardModuleSlot]] = [
            (
                f"LOCAL ISOLATOR {sb_in}A {sb_poles}",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=sb_w,
                    kind="incomer",
                    code="Q0",
                    label=f"{sb_in}A {sb_poles}",
                    phase="3P" if sb.is_three_phase else "L1",
                    rating_a=sb_in,
                    power_loss_w=_device_power_loss_w("incomer", sb_in, sb.is_three_phase),
                ),
            )
        ]
        if sb.independent_eac_meter and sb.eac_meter_id:
            if sub_m is not None:
                sub_supply = (
                    f"Independent EAC Meter {sb.eac_meter_id} -> "
                    f"{sub_m.cable_mm2:g}/{sub_m.cpc_mm2:g}mm² Cu Rising Sub-Main "
                    f"({sub_m.breaker_in_a}A {sub_m.breaker_curve.value}, {sub_m.length_m:g}m)"
                )
            else:
                sub_supply = f"Independent EAC Meter {sb.eac_meter_id} ({sb.parent_board_id})"
        else:
            sub_supply = (
                f"{sub_m.cable_mm2:g}/{sub_m.cpc_mm2:g}mm² Cu Sub-Main from "
                f"{sub_m.parent_board_id} ({sub_m.breaker_in_a}A {sub_m.breaker_curve.value}, "
                f"{sub_m.length_m:g}m)"
                if sub_m
                else f"Sub-Main Feeder from {sb.parent_board_id}"
            )
        sb_extra: dict[str, tuple[str, str, str]] = {
            "Q0": (
                f"{sb_in}A {sb_poles} Local Main Isolator",
                sub_supply,
                (
                    f"Local Main Isolator — Independent EAC Meter {sb.eac_meter_id} ({sb.floor})"
                    if (sb.independent_eac_meter and sb.eac_meter_id)
                    else f"Local Disconnection for Secondary Board {sb.board_id} ({sb.floor})"
                ),
            )
        }
        # Independently metered boards OR sub-boards >10m downstream of main SPD require
        # cascading Type 2 SPD protection (BS 7671 Reg 534.4.7), unless overridden to "none".
        is_long_submain = sub_m is not None and sub_m.length_m > 10.0
        default_sb_spd = bool(
            (sb.independent_eac_meter and meter_bank is not None) or is_long_submain
        )
        sb_inc_spd, sb_spd_txt, sb_spd_lbl = _resolve_board_spd(
            sb_ov,
            default_present=default_sb_spd,
            default_t12=(ctx.spd_t12_default if sb.independent_eac_meter else False),
        )
        if sb_inc_spd:
            sb_slots.append(
                (
                    sb_spd_txt,
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=sb_w,
                        kind="spd",
                        code="SPD",
                        label=sb_spd_lbl,
                        phase="3P" if sb.is_three_phase else "L1",
                        power_loss_w=_device_power_loss_w("spd", None, sb.is_three_phase),
                    ),
                )
            )
            sb_extra["SPD"] = (
                sb_spd_txt,
                "16mm² Cu PE (<0.5m)",
                (
                    f"Local Transient Surge Protection on {sb.eac_meter_id} Service (Reg 443)"
                    if (sb.independent_eac_meter and sb.eac_meter_id)
                    else (
                        f"Cascading Local Type 2 SPD on {sb.board_id} "
                        "(Sub-main >10m, BS 7671 Reg 534.4.7)"
                        if is_long_submain
                        else f"Local Transient Surge Protection on {sb.board_id} (Reg 443)"
                    )
                ),
            )
        # Mount any downstream child sub-main feeders fed directly from this sub-board (multi-tier)
        for child_sm in design.sub_mains:
            if child_sm.parent_board_id != sb.board_id:
                continue
            cf_code = f"Q-{child_sm.board_id}"
            cf_w = 4 if child_sm.is_three_phase else 2
            sb_slots.append(
                (
                    f"FEEDER {child_sm.board_id} {child_sm.breaker_in_a}A "
                    f"{child_sm.breaker_curve.value}",
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=cf_w,
                        kind="feeder",
                        code=cf_code,
                        label=f"{child_sm.board_id} {child_sm.breaker_in_a}A",
                        phase="3P" if child_sm.is_three_phase else "L1",
                        rating_a=child_sm.breaker_in_a,
                        power_loss_w=_device_power_loss_w(
                            "feeder", child_sm.breaker_in_a, child_sm.is_three_phase
                        ),
                    ),
                )
            )
            sb_extra[cf_code] = (
                child_sm.device_label,
                f"{child_sm.cable_mm2:g}/{child_sm.cpc_mm2:g} mm² Cu ({child_sm.length_m:g}m)",
                f"Sub-Main Feeder to Child Board {child_sm.board_id} ({child_sm.floor})",
            )
        # Apartment block communal PV ties strictly to DB-COM (M-COM), never to a mixed MDB
        if (
            meter_bank is not None
            and sb.board_id == "DB-COM"
            and design.building.pv_capacity_kva > 0
        ):
            pv_a, pv_cbl = _pv_ac_feeder_spec(
                design.building.pv_capacity_kva, sb.is_three_phase
            )
            sb_slots.append(
                (
                    f"COMMUNAL PV AC RCBO/ISOL {pv_a}A",
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=sb_w,
                        kind="pv_isol",
                        code="Q-PV",
                        label=f"PV {design.building.pv_capacity_kva:g}kVA",
                        phase="3P" if sb.is_three_phase else "L1",
                        rating_a=pv_a,
                        power_loss_w=_device_power_loss_w("pv_isol", pv_a, sb.is_three_phase),
                    ),
                )
            )
            sb_extra["Q-PV"] = (
                f"{pv_a}A Lockable AC Isolator + Bidirectional RCBO "
                f"({design.building.pv_capacity_kva:g} kVA on M-COM)",
                pv_cbl,
                "Communal Own-Consumption PV Tied Strictly to M-COM (EAC 2026 Annex 1)",
            )
        board_circs = [
            c
            for c in design.circuits
            if c.spec.board_id == sb.board_id and c.spec.circuit_id not in ctx.eps_circuit_ids
        ]
        sb_aux_slots: list[tuple[str, BoardModuleSlot]] = []
        if brief.include_knx and sb.floor == knx_floor:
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
                sb_aux_slots.append(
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
                sb_extra[k_code] = ("4M DIN KNX Module", "KNX EIB Bus 2x2x0.8mm", k_desc)

        if any(
            "photocell" in c.spec.description.lower() or "astro timer" in c.spec.description.lower()
            for c in board_circs
        ):
            sb_aux_slots.append(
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
            sb_extra["TWL"] = (
                "2M DIN Astronomical Timeclock + Twilight Photocell Relay",
                "1.5 mm² Control Loop",
                "Automatic Dusk-to-Dawn Exterior Facade & Perimeter Lighting Control (Sec. 714)",
            )
        if any("staircase timer" in c.spec.description.lower() for c in board_circs):
            sb_aux_slots.append(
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
            sb_extra["KT1"] = (
                "1M DIN Staircase Time-Lag Relay (0.5–10 min + Pre-Off Warning)",
                "1.5 mm² Push-Button Loop",
                "Communal Stairwell & Landing Timed Push-Button Lighting Controller",
            )

        sb_ipf = (
            sub_m.downstream_ipf_ka
            if (sub_m and sub_m.downstream_ipf_ka)
            else max(1.5, ipf_origin * 0.7)
        )
        sb_icu = _min_icu_for_ipf_ka(sb_ipf)
        max_fin = max((c.breaker_in_a for c in board_circs), default=32)
        up_in = sub_m.breaker_in_a if sub_m else main_in
        sel_ok = up_in >= max_fin
        sb_prot_txt = (
            "Per-Phase 30mA RCCBs + 1P MCBs"
            if prot_mode == "rccb_mcb"
            else "Per-Phase Isolators + 30mA RCBOs"
        )
        layouts.append(
            _finalize_board(
                board_id=sb.board_id,
                floor=sb.floor,
                board_role="secondary_floor",
                parent_board_id=sb.parent_board_id,
                raw_slots=sb_slots,
                circuits=board_circs,
                extra_legend=sb_extra,
                incoming_supply_spec=sub_supply,
                incoming_ipf_ka=sb_ipf,
                min_device_icu_ka=sb_icu,
                selectivity_pass=sel_ok,
                selectivity_note=(
                    f"Sub-main {up_in}A -> {sb_prot_txt} (Max {max_fin}A, "
                    f"Ipf={sb_ipf:.2f} kA <= Icu={sb_icu:.0f} kA)"
                ),
                busbar_req_a=sb_in,
                is_commercial=is_commercial,
                per_phase_circuits=board_circs,
                aux_slots=sb_aux_slots,
                protection_mode=prot_mode,
                is_three_phase_board=sb.is_three_phase,
                eac_meter_id=sb.eac_meter_id,
                board_override=sb_ov,
            )
        )
    return layouts
