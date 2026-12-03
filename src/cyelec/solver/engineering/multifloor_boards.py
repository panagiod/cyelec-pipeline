"""Multi-floor Main Distribution Board (MDB) and floor Sub-DB layout builders."""

from __future__ import annotations

from cyelec.models.electrical import (
    BoardModuleSlot,
    DinRailBoardLayout,
)
from cyelec.solver.engineering.din_packing import _device_power_loss_w
from cyelec.solver.engineering.enclosures import (
    _DinBoardContext,
    _finalize_board,
    _meter_tails_spec,
)


def _build_multifloor_din_boards(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build Main Distribution Board (MDB) plus each floor Secondary Board (DB-GF, DB-1F...)."""
    design = ctx.design
    is_3p = ctx.is_3p
    brief = ctx.brief
    ipf_origin = ctx.ipf_origin
    min_icu = ctx.min_icu
    is_commercial = ctx.is_commercial
    supply_in = ctx.supply_in
    main_in = ctx.main_in
    spd_txt = ctx.spd_txt
    spd_lbl = ctx.spd_lbl
    incomer_ph = ctx.incomer_ph
    poles_lbl = ctx.poles_lbl
    w_main = ctx.w_main
    layouts: list[DinRailBoardLayout] = []
    # 1. Main Distribution Board (MDB) feeding all floor sub-mains
    is_pb = supply_in > 100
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
        mdb_slots.append(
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
        mdb_extra["F0"] = (
            f"{main_in}A {poles_lbl} 100mA Type-S RCCB (IEC 61008-1)",
            "Internal Busbar",
            "Upstream Time-Delayed Selective RCD (TT Earthing)",
        )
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
        mdb_slots.append(
            (
                "PV AC RCBO/ISOL",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=w_main,
                    kind="pv_isol",
                    code="Q-PV",
                    label=f"PV {design.building.pv_capacity_kva:g}kVA",
                    phase=incomer_ph,
                    rating_a=32,
                    power_loss_w=_device_power_loss_w("pv_isol", 32, is_3p),
                ),
            )
        )
        mdb_extra["Q-PV"] = (
            f"Lockable AC Isolator + Bidirectional RCBO ({design.building.pv_capacity_kva:g} kVA)",
            "6/6 mm² Cu",
            "RES Own Consumption PV Bidirectional Feeder (EAC 2026 Annex 1)",
        )
    for sm in design.sub_mains:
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
    mdb_direct = [c for c in design.circuits if c.spec.board_id == design.building.db_anchor.id]
    prot_mode = brief.final_circuit_protection
    final_prot_lbl = (
        "Per-Phase 30mA RCCBs + 1P MCBs" if prot_mode == "rccb_mcb" else "Final 30mA RCBOs"
    )
    max_sm_in = max((sm.breaker_in_a for sm in design.sub_mains), default=40)
    sel_ratio = main_in / max(max_sm_in, 1)
    sel_pass = sel_ratio >= 1.25 or design.include_tt_main_rcd_s
    sel_note = (
        f"Upstream {main_in}A + 100mA Type-S (Δt>=40ms) -> "
        f"Sub-mains <= {max_sm_in}A -> {final_prot_lbl}: "
        f"{'PASS (Time+Current Selective)' if sel_pass else 'VERIFY DISCRIMINATION'}"
    )
    layouts.append(
        _finalize_board(
            board_id=design.building.db_anchor.id,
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
        )
    )

    # 2. Each Floor Secondary Distribution Board (DB-GF, DB-1F, ...)
    sm_by_board = {sm.board_id: sm for sm in design.sub_mains}
    knx_floor = (
        "GF"
        if any(s.floor == "GF" for s in design.building.sub_boards)
        else design.building.sub_boards[0].floor
    )
    for sb in design.building.sub_boards:
        sub_m = sm_by_board.get(sb.board_id)
        sb_in = sub_m.breaker_in_a if sub_m else 63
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
                f"Local Disconnection for Secondary Board {sb.board_id} ({sb.floor})",
            )
        }
        board_circs = [c for c in design.circuits if c.spec.board_id == sb.board_id]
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
        sb_icu = 10.0 if sb_ipf > 6.0 else 6.0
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
            )
        )
    return layouts
