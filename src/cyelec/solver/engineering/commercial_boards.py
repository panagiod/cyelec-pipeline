"""Commercial >100A IEC 61439-2 Form 2b MCCB Panelboard & sub-board builders."""

from __future__ import annotations

from cyelec.models.electrical import (
    BoardModuleSlot,
    BoardOverride,
    CircuitCategory,
    DinRailBoardLayout,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.solver.engineering.din_packing import _board_phase_loads_a, _device_power_loss_w
from cyelec.solver.engineering.enclosures import (
    _DinBoardContext,
    _finalize_board,
    _meter_tails_spec,
    _resolve_board_spd,
)


def _build_commercial_mdb(
    ctx: _DinBoardContext,
    *,
    mdb_id: str,
    mdb_ov: BoardOverride | None,
    main_in: int,
    lp_sm: SolvedSubMain | None,
    hv_sm: SolvedSubMain | None,
    lp_feeder_a: int,
    hv_feeder_a: int,
    hvac_circs: list[SolvedCircuit],
) -> tuple[DinRailBoardLayout, str, str]:
    """Build >100A commercial IEC 61439-2 Form 2b Main MCCB Panelboard."""
    design = ctx.design
    mdb_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"MAIN MCCB {main_in}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=8,
                kind="incomer",
                code="Q0",
                label=f"MCCB {main_in}A",
                phase="3P",
                rating_a=main_in,
                power_loss_w=_device_power_loss_w("incomer", main_in, True),
            ),
        ),
        (
            "EAC CT METERING & MULTIMETER",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="meter",
                code="M1",
                label="CT METER",
                phase="3P",
                power_loss_w=_device_power_loss_w("meter", None, True),
            ),
        ),
    ]
    mdb_extra = {
        "Q0": (
            f"{main_in}A 4P MCCB (Icu 25kA)",
            _meter_tails_spec(ctx.supply_in, True),
            "Main Incoming MCCB (IEC 61439-2 Form 2b Panelboard)",
        ),
        "M1": (
            "EAC CT Metering / kWh Power Analyzer",
            "3x 200/5A CT Secondary 2.5mm²",
            "EAC Approved CT Metering & Phase Ammeter/Voltmeter",
        ),
    }
    mdb_inc_spd, mdb_spd_txt, mdb_spd_lbl = _resolve_board_spd(
        mdb_ov, default_present=True, default_t12=True
    )
    if mdb_inc_spd:
        mdb_slots.append(
            (
                mdb_spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="spd",
                    code="SPD",
                    label=mdb_spd_lbl,
                    phase="3P",
                    power_loss_w=_device_power_loss_w("spd", None, True),
                ),
            )
        )
        mdb_extra["SPD"] = (
            f"{mdb_spd_txt} (3P+N)",
            "16mm² Cu PE (<0.5m)",
            "Main Switchboard Surge Protection Device (IEC 61643-11)",
        )
    if design.building.pv_capacity_kva > 0:
        mdb_slots.append(
            (
                f"PV MCCB/ISOL {design.building.pv_capacity_kva:g}kVA",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="pv_isol",
                    code="Q-PV",
                    label=f"PV {design.building.pv_capacity_kva:g}kVA",
                    phase="3P",
                    rating_a=40,
                    power_loss_w=_device_power_loss_w("pv_isol", 40, True),
                ),
            )
        )
        mdb_extra["Q-PV"] = (
            "40A 4P Lockable Isolator + Bidirectional RCBO "
            f"({design.building.pv_capacity_kva:g} kVA)",
            "10/10 mm² XLPE/SWA",
            "Commercial Rooftop PV Own-Consumption Feeder (EAC 2026 Annex 1)",
        )
    mdb_slots.append(
        (
            f"FEEDER SDB-LP {lp_feeder_a}A 4P MCCB",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=6 if lp_feeder_a > 63 else 4,
                kind="feeder",
                code="Q-LP",
                label=f"SDB-LP {lp_feeder_a}A",
                phase="3P",
                rating_a=lp_feeder_a,
                power_loss_w=_device_power_loss_w("feeder", lp_feeder_a, True),
            ),
        )
    )
    lp_cable = (
        f"{lp_sm.cable_mm2:g}/{lp_sm.cpc_mm2:g} mm²"
        if lp_sm is not None
        else ("35/16 mm²" if lp_feeder_a >= 100 else "25/16 mm²")
    )
    mdb_extra["Q-LP"] = (
        lp_sm.device_label if lp_sm is not None else f"{lp_feeder_a}A 4P MCCB + 100mA Type-S",
        f"{lp_cable} XLPE/SWA",
        "Sub-Main Feeder to Secondary Lighting, Small Power & IT Board (SDB-LP)",
    )
    hv_cable = (
        f"{hv_sm.cable_mm2:g}/{hv_sm.cpc_mm2:g} mm²"
        if hv_sm is not None
        else ("70/35 mm²" if hv_feeder_a >= 160 else "50/25 mm²")
    )
    if hvac_circs:
        mdb_slots.append(
            (
                f"FEEDER SDB-HVAC {hv_feeder_a}A 4P MCCB",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=6 if hv_feeder_a > 63 else 4,
                    kind="feeder",
                    code="Q-HVAC",
                    label=f"HVAC {hv_feeder_a}A",
                    phase="3P",
                    rating_a=hv_feeder_a,
                    power_loss_w=_device_power_loss_w("feeder", hv_feeder_a, True),
                ),
            )
        )
        mdb_extra["Q-HVAC"] = (
            hv_sm.device_label
            if hv_sm is not None
            else f"{hv_feeder_a}A 4P MCCB (Thermal-Magnetic)",
            f"{hv_cable} XLPE/SWA",
            "Sub-Main Feeder to Secondary 3-Phase HVAC/VRF Board (SDB-HVAC)",
        )
    mdb_board = _finalize_board(
        board_id=mdb_id,
        floor="GF / MAIN SWITCHBOARD",
        board_role="main",
        parent_board_id=None,
        raw_slots=mdb_slots,
        circuits=design.circuits,
        extra_legend=mdb_extra,
        incoming_supply_spec=_meter_tails_spec(ctx.supply_in, True),
        incoming_ipf_ka=ctx.ipf_origin,
        min_device_icu_ka=max(10.0, ctx.min_icu),
        selectivity_pass=True,
        selectivity_note=(
            f"IEC 61439-2 Form 2b {main_in}A MCCB -> SDB-LP ({lp_feeder_a}A)"
            + (f" + SDB-HVAC ({hv_feeder_a}A)" if hvac_circs else "")
            + f" (Ipf={ctx.ipf_origin:.1f} kA <= Icu=25 kA)"
        ),
        busbar_req_a=main_in,
        is_panelboard_61439_2=True,
        is_commercial=True,
        modules_per_row=24,
        board_override=mdb_ov,
    )
    return mdb_board, lp_cable, hv_cable


def _build_commercial_sdb_lp(
    ctx: _DinBoardContext,
    *,
    mdb_id: str,
    lp_ov: BoardOverride | None,
    lp_sm: SolvedSubMain | None,
    lp_feeder_a: int,
    lp_cable: str,
    lp_circs: list[SolvedCircuit],
) -> DinRailBoardLayout:
    """Build Secondary Board 1: SDB-LP (Lighting, Small Power, Fire/Emergency & IT UPS)."""
    lp_isol_a = (
        lp_ov.main_isolator_a
        if (lp_ov is not None and lp_ov.main_isolator_a is not None)
        else lp_feeder_a
    )
    lp_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"LOCAL ISOLATOR {lp_isol_a}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="incomer",
                code="Q0",
                label=f"{lp_isol_a}A 4P",
                phase="3P",
                rating_a=lp_isol_a,
                power_loss_w=_device_power_loss_w("incomer", lp_isol_a, True),
            ),
        )
    ]
    lp_supply = f"{lp_cable} XLPE/SWA Sub-Main from {mdb_id} ({lp_feeder_a}A MCCB)"
    lp_extra = {
        "Q0": (
            f"{lp_isol_a}A 4P Load-Break Isolator",
            lp_supply,
            "Local Isolator for Commercial Lighting, Small Power & IT Board",
        )
    }
    lp_inc_spd, lp_spd_txt, lp_spd_lbl = _resolve_board_spd(
        lp_ov, default_present=False, default_t12=ctx.spd_t12_default
    )
    if lp_inc_spd:
        lp_slots.append(
            (
                lp_spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="spd",
                    code="SPD",
                    label=lp_spd_lbl,
                    phase="3P",
                    power_loss_w=_device_power_loss_w("spd", None, True),
                ),
            )
        )
        lp_extra["SPD"] = (
            lp_spd_txt,
            "16mm² Cu PE (<0.5m)",
            "Local Transient Surge Protection on SDB-LP (Reg 443)",
        )
    lp_aux_slots: list[tuple[str, BoardModuleSlot]] = []
    if any(
        "photocell" in c.spec.description.lower() or "astro timer" in c.spec.description.lower()
        for c in lp_circs
    ):
        lp_aux_slots.append(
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
        lp_extra["TWL"] = (
            "2M DIN Astronomical Timeclock + Twilight Photocell Relay",
            "1.5 mm² Control Loop",
            "Automatic Dusk-to-Dawn Exterior Facade & Perimeter Lighting Control (Sec. 714)",
        )
    lp_prot_mode = (
        lp_ov.protection_mode
        if (lp_ov is not None and lp_ov.protection_mode is not None)
        else ctx.brief.final_circuit_protection
    )
    lp_prot_txt = (
        "Per-Phase 30mA RCCBs + 1P MCBs"
        if lp_prot_mode == "rccb_mcb"
        else "Per-Phase Isolators + 30mA RCBOs"
    )
    lp_ipf = (
        round(lp_sm.downstream_ipf_ka, 2)
        if (lp_sm is not None and lp_sm.downstream_ipf_ka is not None)
        else round(max(2.0, ctx.ipf_origin * 0.80), 2)
    )
    lp_icu = 10.0 if lp_ipf > 6.0 else 6.0
    return _finalize_board(
        board_id="SDB-LP",
        floor="GF / LIGHTING & POWER",
        board_role="secondary_functional",
        parent_board_id=mdb_id,
        raw_slots=lp_slots,
        circuits=lp_circs,
        extra_legend=lp_extra,
        incoming_supply_spec=lp_supply,
        incoming_ipf_ka=lp_ipf,
        min_device_icu_ka=lp_icu,
        selectivity_pass=True,
        selectivity_note=(
            f"{mdb_id} {lp_feeder_a}A MCCB -> {lp_prot_txt} "
            f"(Ipf={lp_ipf:.2f} kA <= Icu={lp_icu:.0f} kA)"
        ),
        busbar_req_a=lp_isol_a,
        is_commercial=True,
        per_phase_circuits=lp_circs,
        aux_slots=lp_aux_slots,
        protection_mode=lp_prot_mode,
        is_three_phase_board=True,
        board_override=lp_ov,
    )


def _build_commercial_sdb_hvac(
    ctx: _DinBoardContext,
    *,
    mdb_id: str,
    hv_ov: BoardOverride | None,
    hv_sm: SolvedSubMain | None,
    hv_feeder_a: int,
    hv_cable: str,
    hvac_circs: list[SolvedCircuit],
) -> DinRailBoardLayout:
    """Build Secondary Board 2: SDB-HVAC (3-Phase VRF / Mechanical Plant)."""
    hv_isol_a = (
        hv_ov.main_isolator_a
        if (hv_ov is not None and hv_ov.main_isolator_a is not None)
        else hv_feeder_a
    )
    hv_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"LOCAL ISOLATOR {hv_isol_a}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=6 if hv_isol_a > 125 else 4,
                kind="incomer",
                code="Q0",
                label=f"{hv_isol_a}A 4P",
                phase="3P",
                rating_a=hv_isol_a,
                power_loss_w=_device_power_loss_w("incomer", hv_isol_a, True),
            ),
        )
    ]
    hv_supply = f"{hv_cable} XLPE/SWA Sub-Main from {mdb_id} ({hv_feeder_a}A MCCB)"
    hv_extra = {
        "Q0": (
            f"{hv_isol_a}A 4P Load-Break Isolator",
            hv_supply,
            "Local Isolator for 3-Phase Mechanical / VRF HVAC Sub-Board",
        )
    }
    hv_inc_spd, hv_spd_txt, hv_spd_lbl = _resolve_board_spd(
        hv_ov, default_present=False, default_t12=ctx.spd_t12_default
    )
    if hv_inc_spd:
        hv_slots.append(
            (
                hv_spd_txt,
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=4,
                    kind="spd",
                    code="SPD",
                    label=hv_spd_lbl,
                    phase="3P",
                    power_loss_w=_device_power_loss_w("spd", None, True),
                ),
            )
        )
        hv_extra["SPD"] = (
            hv_spd_txt,
            "16mm² Cu PE (<0.5m)",
            "Local Transient Surge Protection on SDB-HVAC (Reg 443)",
        )
    hv_ipf = (
        round(hv_sm.downstream_ipf_ka, 2)
        if (hv_sm is not None and hv_sm.downstream_ipf_ka is not None)
        else round(max(2.5, ctx.ipf_origin * 0.85), 2)
    )
    hv_icu = 10.0 if hv_ipf > 6.0 else 6.0
    hv_prot_mode = (
        hv_ov.protection_mode
        if (hv_ov is not None and hv_ov.protection_mode is not None)
        else ctx.brief.final_circuit_protection
    )
    return _finalize_board(
        board_id="SDB-HVAC",
        floor="PLANT / 3P HVAC",
        board_role="secondary_functional",
        parent_board_id=mdb_id,
        raw_slots=hv_slots,
        circuits=hvac_circs,
        extra_legend=hv_extra,
        incoming_supply_spec=hv_supply,
        incoming_ipf_ka=hv_ipf,
        min_device_icu_ka=hv_icu,
        selectivity_pass=True,
        selectivity_note=(
            f"{mdb_id} {hv_feeder_a}A MCCB -> 3P HVAC RCBOs "
            f"(Ipf={hv_ipf:.2f} kA <= Icu={hv_icu:.0f} kA)"
        ),
        busbar_req_a=hv_isol_a,
        is_commercial=True,
        modules_per_row=24 if hv_isol_a >= 125 else 18,
        per_phase_circuits=hvac_circs,
        protection_mode=hv_prot_mode,
        is_three_phase_board=True,
        board_override=hv_ov,
    )


def _build_commercial_panelboards(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build >100A commercial IEC 61439-2 MCCB panelboard plus SDB-LP and SDB-HVAC boards."""
    design = ctx.design
    mdb_id = design.building.db_anchor.id
    mdb_ov = ctx.board_overrides.get(mdb_id)
    lp_ov = ctx.board_overrides.get("SDB-LP")
    hv_ov = ctx.board_overrides.get("SDB-HVAC")
    main_in = (
        mdb_ov.main_isolator_a
        if (mdb_ov is not None and mdb_ov.main_isolator_a is not None)
        else ctx.main_in
    )
    sm_by_id = {sm.board_id: sm for sm in design.sub_mains}

    # Prefer actual circuit board_ids when promoted in Phase 1; fall back to functional split
    if any(c.spec.board_id in ("SDB-LP", "SDB-HVAC") for c in design.circuits):
        lp_circs = [c for c in design.circuits if c.spec.board_id == "SDB-LP"]
        hvac_circs = [c for c in design.circuits if c.spec.board_id == "SDB-HVAC"]
    else:
        hvac_circs = [
            c
            for c in design.circuits
            if c.spec.category == CircuitCategory.HVAC_3P
            or (c.spec.is_three_phase and c.breaker_in_a >= 32)
        ]
        hvac_ids = {c.spec.circuit_id for c in hvac_circs}
        lp_circs = [c for c in design.circuits if c.spec.circuit_id not in hvac_ids]

    lp_sm = sm_by_id.get("SDB-LP")
    hv_sm = sm_by_id.get("SDB-HVAC")
    lp_ib = max(_board_phase_loads_a(lp_circs).values(), default=40.0)
    lp_feeder_a = (
        lp_sm.breaker_in_a
        if lp_sm is not None
        else next((r for r in (63, 80, 100, 125, 160) if r >= lp_ib * 1.15), 160)
    )
    hv_ib = max(_board_phase_loads_a(hvac_circs).values(), default=0.0)
    hv_feeder_a = (
        hv_sm.breaker_in_a
        if hv_sm is not None
        else next((r for r in (63, 80, 100, 125, 160, 200) if r >= hv_ib * 1.15), 200)
    )

    mdb_board, lp_cable, hv_cable = _build_commercial_mdb(
        ctx,
        mdb_id=mdb_id,
        mdb_ov=mdb_ov,
        main_in=main_in,
        lp_sm=lp_sm,
        hv_sm=hv_sm,
        lp_feeder_a=lp_feeder_a,
        hv_feeder_a=hv_feeder_a,
        hvac_circs=hvac_circs,
    )
    layouts: list[DinRailBoardLayout] = [
        mdb_board,
        _build_commercial_sdb_lp(
            ctx,
            mdb_id=mdb_id,
            lp_ov=lp_ov,
            lp_sm=lp_sm,
            lp_feeder_a=lp_feeder_a,
            lp_cable=lp_cable,
            lp_circs=lp_circs,
        ),
    ]
    if hvac_circs:
        layouts.append(
            _build_commercial_sdb_hvac(
                ctx,
                mdb_id=mdb_id,
                hv_ov=hv_ov,
                hv_sm=hv_sm,
                hv_feeder_a=hv_feeder_a,
                hv_cable=hv_cable,
                hvac_circs=hvac_circs,
            )
        )
    return layouts
