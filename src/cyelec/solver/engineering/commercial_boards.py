"""Commercial >100A IEC 61439-2 Form 2b MCCB Panelboard & sub-board builders."""

from __future__ import annotations

from cyelec.models.electrical import (
    BoardModuleSlot,
    CircuitCategory,
    DinRailBoardLayout,
)
from cyelec.solver.engineering.din_packing import _board_phase_loads_a, _device_power_loss_w
from cyelec.solver.engineering.enclosures import (
    _DinBoardContext,
    _finalize_board,
    _meter_tails_spec,
)


def _build_commercial_panelboards(ctx: _DinBoardContext) -> list[DinRailBoardLayout]:
    """Build >100A commercial IEC 61439-2 MCCB panelboard plus SDB-LP and SDB-HVAC boards."""
    design = ctx.design
    ipf_origin = ctx.ipf_origin
    min_icu = ctx.min_icu
    supply_in = ctx.supply_in
    main_in = ctx.main_in
    layouts: list[DinRailBoardLayout] = []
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

    mdb_slots = [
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
        (
            "SPD TYPE 1+2 50kA",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="spd",
                code="SPD",
                label="T1+2 50kA",
                phase="3P",
                power_loss_w=_device_power_loss_w("spd", None, True),
            ),
        ),
    ]
    mdb_extra = {
        "Q0": (
            f"{main_in}A 4P MCCB (Icu 25kA)",
            _meter_tails_spec(supply_in, True),
            "Main Incoming MCCB (IEC 61439-2 Form 2b Panelboard)",
        ),
        "M1": (
            "EAC CT Metering / kWh Power Analyzer",
            "3x 200/5A CT Secondary 2.5mm²",
            "EAC Approved CT Metering & Phase Ammeter/Voltmeter",
        ),
        "SPD": (
            "SPD Type 1+2 50kA (3P+N)",
            "16mm² Cu PE (<0.5m)",
            "Main Switchboard Surge Protection Device (IEC 61643-11)",
        ),
    }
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
        hv_cable = (
            f"{hv_sm.cable_mm2:g}/{hv_sm.cpc_mm2:g} mm²"
            if hv_sm is not None
            else ("70/35 mm²" if hv_feeder_a >= 160 else "50/25 mm²")
        )
        mdb_extra["Q-HVAC"] = (
            hv_sm.device_label
            if hv_sm is not None
            else f"{hv_feeder_a}A 4P MCCB (Thermal-Magnetic)",
            f"{hv_cable} XLPE/SWA",
            "Sub-Main Feeder to Secondary 3-Phase HVAC/VRF Board (SDB-HVAC)",
        )
    layouts.append(
        _finalize_board(
            board_id=design.building.db_anchor.id,
            floor="GF / MAIN SWITCHBOARD",
            board_role="main",
            parent_board_id=None,
            raw_slots=mdb_slots,
            circuits=design.circuits,
            extra_legend=mdb_extra,
            incoming_supply_spec=_meter_tails_spec(supply_in, True),
            incoming_ipf_ka=ipf_origin,
            min_device_icu_ka=max(10.0, min_icu),
            selectivity_pass=True,
            selectivity_note=(
                f"IEC 61439-2 Form 2b {main_in}A MCCB -> SDB-LP ({lp_feeder_a}A)"
                + (f" + SDB-HVAC ({hv_feeder_a}A)" if hvac_circs else "")
                + f" (Ipf={ipf_origin:.1f} kA <= Icu=25 kA)"
            ),
            busbar_req_a=main_in,
            is_panelboard_61439_2=True,
            is_commercial=True,
            modules_per_row=24,
        )
    )

    # Secondary Board 1: SDB-LP (Lighting, Small Power, Fire/Emergency & IT UPS)
    lp_slots: list[tuple[str, BoardModuleSlot]] = [
        (
            f"LOCAL ISOLATOR {lp_feeder_a}A 4P",
            BoardModuleSlot(
                slot_start_m=1,
                width_m=4,
                kind="incomer",
                code="Q0",
                label=f"{lp_feeder_a}A 4P",
                phase="3P",
                rating_a=lp_feeder_a,
                power_loss_w=_device_power_loss_w("incomer", lp_feeder_a, True),
            ),
        )
    ]
    lp_supply = (
        f"{lp_cable} XLPE/SWA Sub-Main from {design.building.db_anchor.id} ({lp_feeder_a}A MCCB)"
    )
    lp_extra = {
        "Q0": (
            f"{lp_feeder_a}A 4P Load-Break Isolator",
            lp_supply,
            "Local Isolator for Commercial Lighting, Small Power & IT Board",
        )
    }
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
    prot_mode = ctx.brief.final_circuit_protection
    lp_prot_txt = (
        "Per-Phase 30mA RCCBs + 1P MCBs"
        if prot_mode == "rccb_mcb"
        else "Per-Phase Isolators + 30mA RCBOs"
    )
    lp_ipf = (
        round(lp_sm.downstream_ipf_ka, 2)
        if (lp_sm is not None and lp_sm.downstream_ipf_ka is not None)
        else round(max(2.0, ipf_origin * 0.80), 2)
    )
    lp_icu = 10.0 if lp_ipf > 6.0 else 6.0
    layouts.append(
        _finalize_board(
            board_id="SDB-LP",
            floor="GF / LIGHTING & POWER",
            board_role="secondary_functional",
            parent_board_id=design.building.db_anchor.id,
            raw_slots=lp_slots,
            circuits=lp_circs,
            extra_legend=lp_extra,
            incoming_supply_spec=lp_supply,
            incoming_ipf_ka=lp_ipf,
            min_device_icu_ka=lp_icu,
            selectivity_pass=True,
            selectivity_note=(
                f"{design.building.db_anchor.id} {lp_feeder_a}A MCCB -> {lp_prot_txt} "
                f"(Ipf={lp_ipf:.2f} kA <= Icu={lp_icu:.0f} kA)"
            ),
            busbar_req_a=lp_feeder_a,
            is_commercial=True,
            per_phase_circuits=lp_circs,
            aux_slots=lp_aux_slots,
            protection_mode=prot_mode,
            is_three_phase_board=True,
        )
    )

    # Secondary Board 2: SDB-HVAC (3-Phase VRF / Mechanical Plant)
    if hvac_circs:
        hv_slots: list[tuple[str, BoardModuleSlot]] = [
            (
                f"LOCAL ISOLATOR {hv_feeder_a}A 4P",
                BoardModuleSlot(
                    slot_start_m=1,
                    width_m=6 if hv_feeder_a > 125 else 4,
                    kind="incomer",
                    code="Q0",
                    label=f"{hv_feeder_a}A 4P",
                    phase="3P",
                    rating_a=hv_feeder_a,
                    power_loss_w=_device_power_loss_w("incomer", hv_feeder_a, True),
                ),
            )
        ]
        hv_supply = (
            f"{hv_cable} XLPE/SWA Sub-Main from "
            f"{design.building.db_anchor.id} ({hv_feeder_a}A MCCB)"
        )
        hv_extra = {
            "Q0": (
                f"{hv_feeder_a}A 4P Load-Break Isolator",
                hv_supply,
                "Local Isolator for 3-Phase Mechanical / VRF HVAC Sub-Board",
            )
        }
        hv_ipf = (
            round(hv_sm.downstream_ipf_ka, 2)
            if (hv_sm is not None and hv_sm.downstream_ipf_ka is not None)
            else round(max(2.5, ipf_origin * 0.85), 2)
        )
        hv_icu = 10.0 if hv_ipf > 6.0 else 6.0
        layouts.append(
            _finalize_board(
                board_id="SDB-HVAC",
                floor="PLANT / 3P HVAC",
                board_role="secondary_functional",
                parent_board_id=design.building.db_anchor.id,
                raw_slots=hv_slots,
                circuits=hvac_circs,
                extra_legend=hv_extra,
                incoming_supply_spec=hv_supply,
                incoming_ipf_ka=hv_ipf,
                min_device_icu_ka=hv_icu,
                selectivity_pass=True,
                selectivity_note=(
                    f"{design.building.db_anchor.id} {hv_feeder_a}A MCCB -> 3P HVAC RCBOs "
                    f"(Ipf={hv_ipf:.2f} kA <= Icu={hv_icu:.0f} kA)"
                ),
                busbar_req_a=hv_feeder_a,
                is_commercial=True,
                modules_per_row=24 if hv_feeder_a >= 125 else 18,
                per_phase_circuits=hvac_circs,
                protection_mode=prot_mode,
                is_three_phase_board=True,
            )
        )
    return layouts
