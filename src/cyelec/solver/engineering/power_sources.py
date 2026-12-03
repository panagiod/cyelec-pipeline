"""MV/LV Substation Transformer (11kV/0.415kV) & Standby Diesel Generator + 4P ATS solver."""

from __future__ import annotations

import math

from cyelec.models.electrical import (
    ElectricalDesignResult,
    PowerSourceEngineeringResult,
    ReviewFlag,
    ReviewSeverity,
)

_STANDARD_TX_KVA: tuple[int, ...] = (250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000)
_STANDARD_GEN_KVA: tuple[int, ...] = (
    30,
    45,
    60,
    80,
    100,
    125,
    150,
    200,
    250,
    300,
    350,
    400,
    500,
    650,
    800,
    1000,
    1250,
    1500,
    2000,
)
_STANDARD_ATS_A: tuple[int, ...] = (
    63,
    100,
    125,
    160,
    200,
    250,
    315,
    400,
    630,
    800,
    1000,
    1250,
    1600,
    2000,
    2500,
)


def _select_tier(required: float, tiers: tuple[int, ...]) -> int:
    for val in tiers:
        if float(val) >= required - 1e-6:
            return val
    return tiers[-1]


def compute_power_source_design(
    design: ElectricalDesignResult,
    *,
    mv_lv_transformer_kva: int | None = None,
    standby_generator_kva: float = 0.0,
) -> tuple[PowerSourceEngineeringResult | None, list[ReviewFlag]]:
    """Size EAC 11kV/0.415kV Dyn11 transformer (>=150 kVA) and/or Standby Generator + 4P ATS."""
    eac = design.eac_compliance
    demand_kva = eac.total_diversified_kva
    if eac.eac_meter_bank is not None:
        demand_kva = max(demand_kva, eac.eac_meter_bank.building_coincident_demand_kva)

    need_tx = mv_lv_transformer_kva is not None or eac.substation_consultation_required
    need_gen = standby_generator_kva > 0.0
    if not need_tx and not need_gen:
        return None, []

    ul_v = 415.0  # EAC 11kV / 0.415kV no-load secondary nominal voltage
    u0_v = 230.0
    flags: list[ReviewFlag] = []
    notes: list[str] = []

    tx_kva: int | None = None
    tx_uk_pct: float | None = None
    tx_ir_a: float | None = None
    tx_ik3_ka: float | None = None
    tx_incomer_spec = ""

    if need_tx:
        if mv_lv_transformer_kva is not None:
            tx_kva = mv_lv_transformer_kva
        else:
            # Standard Cyprus EAC Dyn11 transformer with >=25% future growth headroom
            tx_kva = _select_tier(demand_kva * 1.25, _STANDARD_TX_KVA)
        tx_uk_pct = 4.0 if tx_kva <= 630 else 6.0
        tx_ir_a = round((tx_kva * 1000.0) / (math.sqrt(3.0) * ul_v), 1)
        # IEC 60909: Ik3_tx = (c_max * IrT) / (uk / 100) with upstream 11kV 250 MVA grid impedance
        z_tx_ohm = (tx_uk_pct / 100.0) * ((ul_v**2) / (tx_kva * 1000.0))
        z_hv_ref_ohm = (1.1 * (ul_v**2)) / (250_000_000.0)
        z_tot = z_tx_ohm + z_hv_ref_ohm
        tx_ik3_ka = round((1.05 * ul_v) / (math.sqrt(3.0) * z_tot * 1000.0), 2)
        incomer_a = _select_tier(tx_ir_a * 1.05, _STANDARD_ATS_A)
        breaker_kind = (
            "Draw-out ACB (Micrologic LSIG)"
            if incomer_a >= 800
            else "4P MCCB (Electronic LSI)"
        )
        icu_ka = 50 if tx_ik3_ka > 36.0 else 36
        tx_incomer_spec = f"{incomer_a}A 4P {breaker_kind}, Icu={icu_ka}kA"
        notes.append(
            f"EAC 11kV/0.415kV Dyn11 {tx_kva} kVA Transformer (uk={tx_uk_pct:.1f}%, "
            f"Ir={tx_ir_a:.0f}A, Ik3={tx_ik3_ka:.1f} kA) -> {tx_incomer_spec}."
        )
        flags.append(
            ReviewFlag(
                code="MV_LV_TRANSFORMER_SIZED",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC Substation Technical Specification / IEC 60076 / IEC 60909",
                message=(
                    f"Dedicated 11kV/0.415kV Dyn11 {tx_kva} kVA transformer sized for "
                    f"{demand_kva:.1f} kVA coincident demand (uk={tx_uk_pct:.1f}%, "
                    f"LV bus Ik3_max={tx_ik3_ka:.2f} kA); confirm LV switchgear Icu >= {icu_ka} kA "
                    "and EAC substation room civil/ventilation drawings."
                ),
            )
        )

    gen_kva: float | None = None
    gen_xd_pct: float | None = None
    gen_ir_a: float | None = None
    gen_ik3_ka: float | None = None
    gen_ik1_min_a: float | None = None
    ats_rating_a: int | None = None
    ats_spec = ""

    if need_gen:
        gen_kva = float(_select_tier(standby_generator_kva, _STANDARD_GEN_KVA))
        gen_xd_pct = 15.0  # Typical brushless synchronous alternator sub-transient reactance X''d
        gen_ir_a = round((gen_kva * 1000.0) / (math.sqrt(3.0) * 400.0), 1)
        # Sub-transient 3-phase fault Ik3'' ≈ 1.05 * IrG / X''d
        gen_ik3_ka = round((1.05 * gen_ir_a) / ((gen_xd_pct / 100.0) * 1000.0), 2)
        # Sustained 1-phase fault under PMG excitation (~2.5× IrG conservatively)
        gen_ik1_min_a = round(2.5 * gen_ir_a, 1)
        ats_req_a = max(float(eac.recommended_main_breaker_a), gen_ir_a)
        ats_rating_a = _select_tier(ats_req_a, _STANDARD_ATS_A)
        ats_spec = (
            f"{ats_rating_a}A 4P Motorized Interlocked ATS (IEC 60947-6-1, Class PC, "
            "Break-Before-Make Mains/Genset)"
        )
        notes.append(
            f"Standby Diesel Generator {gen_kva:g} kVA (Prime/ESP, X''d={gen_xd_pct:.0f}%, "
            f"Ir={gen_ir_a:.0f}A, Ik3''={gen_ik3_ka:.2f} kA, sustained Ik1={gen_ik1_min_a:.0f}A) "
            f"via {ats_spec}."
        )
        flags.append(
            ReviewFlag(
                code="STANDBY_GENERATOR_ATS_SIZED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg 551.4 / Reg 551.6 / IEC 60947-6-1",
                message=(
                    f"Standby {gen_kva:g} kVA generator + {ats_rating_a}A 4P break-before-make ATS "
                    f"modelled (Ik3''={gen_ik3_ka:.2f} kA, sustained Ik1={gen_ik1_min_a:.0f} A). "
                    "Verify neutral-earth link switching (Reg 551.4.3.2.1), dedicated generator "
                    "earth electrode, and islanded earth-fault/RCD disconnection."
                ),
            )
        )
        # Check if sustained generator fault current is lower than highest circuit magnetic trip
        max_mag_a = max(
            (c.magnetic_trip_max_a or 0.0 for c in design.circuits),
            default=0.0,
        )
        if max_mag_a > gen_ik1_min_a:
            flags.append(
                ReviewFlag(
                    code="GENERATOR_LOW_FAULT_DISCONNECTION_VERIFY",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 551.4.3 / IEC 60909",
                    message=(
                        f"Sustained generator fault current ({gen_ik1_min_a:.0f} A) is below "
                        f"highest circuit magnetic trip threshold ({max_mag_a:.0f} A); confirm "
                        "30 mA RCD earth-fault protection and/or PMG excitation + electronic "
                        "low-Im trip settings on generator-backed essential circuits."
                    ),
                )
            )

    _ = u0_v
    result = PowerSourceEngineeringResult(
        has_mv_lv_transformer=need_tx,
        transformer_kva=tx_kva,
        transformer_uk_pct=tx_uk_pct,
        transformer_ir_a=tx_ir_a,
        transformer_ik3_ka=tx_ik3_ka,
        transformer_incomer_spec=tx_incomer_spec,
        has_standby_generator=need_gen,
        generator_kva=gen_kva,
        generator_xd_subtransient_pct=gen_xd_pct,
        generator_ir_a=gen_ir_a,
        generator_ik3_ka=gen_ik3_ka,
        generator_ik1_min_a=gen_ik1_min_a,
        ats_rating_a=ats_rating_a,
        ats_spec=ats_spec,
        notes=notes,
    )
    return result, flags
