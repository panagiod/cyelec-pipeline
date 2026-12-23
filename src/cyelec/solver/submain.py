"""Deterministic BS 7671 sub-main feeder & cumulative voltage drop solver (MDB -> DB-GF/DB-1F)."""

from __future__ import annotations

import math

from cyelec.models.building import SubBoardSpec
from cyelec.models.electrical import (
    BoardOverride,
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    EarthingSystem,
    ReviewFlag,
    ReviewSeverity,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.solver.bs7671 import (
    _adiabatic_k,
    _effective_mv_per_a_per_m,
    _scale_let_through_i2t,
    format_cable_spec_label,
    tabulated_current,
)
from cyelec.standards_loader import CableEntry, DeviceStandards, InsulationType, StandardsBundle

_SUBMAIN_STANDARD_RATINGS_A: tuple[int, ...] = (
    16,
    20,
    25,
    32,
    40,
    50,
    63,
    80,
    100,
    125,
    160,
    200,
    250,
    315,
    400,
)


def _select_submain_rating_a(ib_a: float, *, min_rating_a: int = 32) -> int:
    target = max(ib_a, float(min_rating_a))
    for rating in _SUBMAIN_STANDARD_RATINGS_A:
        if rating >= target - 1e-9:
            return rating
    return _SUBMAIN_STANDARD_RATINGS_A[-1]


def _lookup_submain_zs_max(
    devices_std: DeviceStandards,
    curve: BreakerCurve,
    rating_a: int,
    u0: float,
) -> float:
    """Lookup BS 7671 Zs_max with safe IEC 60947-2 MCCB fallback for custom ratings."""
    try:
        return devices_std.get_device(curve, rating_a).zs_max_ohm
    except KeyError:
        mag_mult = 5.0 if curve == BreakerCurve.B else 10.0
        return round((0.95 * u0) / max(mag_mult * float(rating_a), 1.0), 3)


def _submain_cpc_mm2(phase_mm2: float, entry: CableEntry) -> float:
    """BS 7671 Table 54.7 protective conductor cross-sectional area."""
    if phase_mm2 <= 16.0:
        return phase_mm2
    if phase_mm2 <= 35.0:
        return 16.0
    return entry.default_cpc_mm2


def _tabulated_current(
    entry: CableEntry, sub_board: SubBoardSpec, *, insulation: InsulationType
) -> float:
    return tabulated_current(
        entry,
        sub_board.installation_method,
        sub_board.is_three_phase,
        insulation,
    )


def _lookup_submain_i2t(
    devices_std: DeviceStandards,
    curve: BreakerCurve,
    rating_a: int,
    origin_ipf_ka: float,
) -> float:
    """Lookup BS 7671 protective-device I²t scaled for prospective fault current."""
    max_mcb_a = max(devices_std.standard_ratings_a)
    try:
        base_i2t = devices_std.get_device(curve, rating_a).i2t_a2s
    except KeyError:
        base_i2t = float(rating_a) * float(rating_a) * 18.0
    return _scale_let_through_i2t(
        base_i2t,
        breaker_in_a=rating_a,
        curve=curve,
        origin_ik3_ka=origin_ipf_ka,
        max_mcb_rating_a=max_mcb_a,
    )


def solve_submain(
    sub_board: SubBoardSpec,
    board_specs: list[CircuitSpec],
    standards: StandardsBundle,
    *,
    earthing_system: EarthingSystem = EarthingSystem.TT,
    ze_or_ra_ohm: float | None = None,
    target_submain_vd_pct: float = 1.0,
    origin_ipf_ka: float = 10.0,
    board_override: BoardOverride | None = None,
    extra_connected_kva: float = 0.0,
    extra_diversified_kva: float = 0.0,
    min_downstream_breaker_a: int = 0,
) -> SolvedSubMain:
    """Size and verify a BS 7671 sub-main feeder (Cu/Al, Methods A–F, parallel runs, adiabatic)."""
    cables_std = standards.cables
    devices_std = standards.devices
    eac_std = standards.eac_rules

    resolved_ze_ra = (
        ze_or_ra_ohm
        if ze_or_ra_ohm is not None
        else eac_std.earthing.default_ze_or_ra_ohm[earthing_system]
    )

    connected_kva = round(
        sum(s.connected_load_w / (1000.0 * s.power_factor) for s in board_specs)
        + max(0.0, extra_connected_kva),
        2,
    )
    raw_div_kva = sum(s.diversified_load_w / (1000.0 * s.power_factor) for s in board_specs)
    ac_div_kva = sum(
        s.diversified_load_w / (1000.0 * s.power_factor)
        for s in board_specs
        if s.category == CircuitCategory.SPLIT_AC
    )
    heat_div_kva = sum(
        s.diversified_load_w / (1000.0 * s.power_factor)
        for s in board_specs
        if s.category in (CircuitCategory.SPACE_HEATING, CircuitCategory.HEAT_PUMP)
    )
    diversified_kva = round(
        max(0.0, raw_div_kva - min(ac_div_kva, heat_div_kva)) + max(0.0, extra_diversified_kva),
        2,
    )

    u0 = eac_std.system_nominal.u0_v
    ul = eac_std.system_nominal.ul_v
    v_nom = ul if sub_board.is_three_phase else u0
    ib_a = (
        (diversified_kva * 1000.0) / (math.sqrt(3.0) * ul)
        if sub_board.is_three_phase
        else (diversified_kva * 1000.0) / u0
    )
    ib_a = round(max(1.0, ib_a), 2)

    flags: list[ReviewFlag] = []

    # Preserve discrimination above 32 A socket rings and any downstream child sub-mains
    min_submain_in = 40 if any((s.min_breaker_in_a or 0) >= 32 for s in board_specs) else 32
    if min_downstream_breaker_a > 0:
        min_submain_in = max(min_submain_in, min_downstream_breaker_a)
    if board_override is not None and board_override.submain_breaker_in_a is not None:
        breaker_in_a = board_override.submain_breaker_in_a
        if breaker_in_a < ib_a - 1e-9:
            flags.append(
                ReviewFlag(
                    code="SUBMAIN_BREAKER_UNDERSIZED",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 433.1.1",
                    message=(
                        f"Engineer-overridden sub-main breaker for {sub_board.board_id} "
                        f"({breaker_in_a} A) is below diversified design current Ib={ib_a:.1f} A."
                    ),
                )
            )
    else:
        breaker_in_a = _select_submain_rating_a(ib_a, min_rating_a=min_submain_in)

    use_mccb = breaker_in_a > max(devices_std.standard_ratings_a)
    curve = (
        BreakerCurve.MCCB
        if use_mccb
        else (BreakerCurve.C if sub_board.is_three_phase else BreakerCurve.B)
    )

    if use_mccb:
        zs_max_ohm = _lookup_submain_zs_max(devices_std, BreakerCurve.MCCB, breaker_in_a, u0)
        flags.append(
            ReviewFlag(
                code="SUBMAIN_MCCB_SELECTIVITY_VERIFY",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg 536.4 / Table 41.4",
                message=(
                    f"Sub-main {sub_board.parent_board_id}->{sub_board.board_id} uses "
                    f"{breaker_in_a} A MCCB + 90°C XLPE/SWA cable (>63 A MCB range); ETEK "
                    "engineer to confirm manufacturer time-current selectivity curve."
                ),
            )
        )
    else:
        zs_max_ohm = _lookup_submain_zs_max(devices_std, curve, breaker_in_a, u0)

    # TT earthing: mandatory Type S time-delayed selective RCD upstream (Reg 536.4.1.4)
    rcd_selective_type_s = earthing_system == EarthingSystem.TT
    rcd_idn_ma: int | None = 100 if rcd_selective_type_s else None
    poles = "4P" if sub_board.is_three_phase else "2P"
    breaker_kind = "MCCB" if use_mccb else f"Type {curve.value} MCB/MCCB"
    meter_suffix = (
        f" [EAC Meter {sub_board.eac_meter_id}]"
        if (sub_board.independent_eac_meter and sub_board.eac_meter_id)
        else ""
    )
    if rcd_selective_type_s:
        device_label = (
            f"{breaker_in_a}A {poles} {breaker_kind} + "
            f"{rcd_idn_ma}mA Type S Selective RCD{meter_suffix}"
        )
    else:
        device_label = f"{breaker_in_a}A {poles} {breaker_kind}{meter_suffix}"

    material = sub_board.conductor_material
    insulation: InsulationType = (
        sub_board.insulation_type
        if sub_board.insulation_type is not None
        else (
            "xlpe_90c"
            if (use_mccb or material == "aluminium" or sub_board.installation_method == "D")
            else "pvc_70c"
        )
    )
    is_xlpe = insulation == "xlpe_90c"
    if sub_board.installation_method == "D":
        g_temp = (
            sub_board.ground_temp_c
            if sub_board.ground_temp_c is not None
            else (25 if sub_board.ambient_temp_c == 40 else min(sub_board.ambient_temp_c, 45))
        )
        ca = cables_std.get_ca_ground(g_temp, insulation)
        cs = cables_std.get_cs(sub_board.soil_thermal_resistivity_k_m_w)
    else:
        ca = cables_std.get_ca(sub_board.ambient_temp_c, insulation)
        cs = 1.0
    ci = 1.0
    temp_mult = (
        cables_std.constants.temp_resistance_multiplier_90c
        if is_xlpe
        else cables_std.constants.temp_resistance_multiplier_70c
    )
    i2t_a2s = _lookup_submain_i2t(devices_std, curve, breaker_in_a, origin_ipf_ka)
    k_adiab = _adiabatic_k(standards, material=material, insulation_type=insulation)

    # Weighted average load power factor for BS 7671 Appendix 4 AC impedance voltage drop
    tot_w = sum(s.diversified_load_w for s in board_specs)
    avg_pf = (
        sum(s.diversified_load_w * s.power_factor for s in board_specs) / tot_w
        if tot_w > 0.0
        else 0.92
    )
    avg_pf = min(1.0, max(0.75, avg_pf))

    all_cables = cables_std.sorted_cables(material)
    explicit_cable = (
        board_override.submain_cable_mm2
        if (board_override is not None and board_override.submain_cable_mm2 is not None)
        else None
    )
    if explicit_cable is not None:
        exact = [c for c in all_cables if abs(c.size_mm2 - explicit_cable) < 1e-6]
        if exact:
            candidates = exact
        else:
            ge_cands = [c for c in all_cables if c.size_mm2 >= explicit_cable - 1e-9]
            candidates = [ge_cands[0]] if ge_cands else [all_cables[-1]]
        run_options = [sub_board.parallel_runs or 1]
    else:
        min_size = 16.0 if material == "aluminium" else 6.0
        candidates = [c for c in all_cables if c.size_mm2 >= min_size - 1e-9]
        run_options = (
            [sub_board.parallel_runs] if sub_board.parallel_runs is not None else [1, 2, 3, 4]
        )

    chosen: CableEntry | None = None
    best_eval: (
        tuple[int, float, float, float, bool, float, float, float, float, bool, float, bool] | None
    ) = None
    found = False

    for n_runs in run_options:
        cg, _ = cables_std.get_cg(n_runs)
        eff_derating = ca * cg * ci * cs
        if n_runs == run_options[0]:
            run_cands = candidates
        else:
            run_cands = [c for c in candidates if c.size_mm2 >= 35.0] or candidates
        for entry in run_cands:
            it_a = _tabulated_current(entry, sub_board, insulation=insulation)
            iz_a = it_a * eff_derating * n_runs
            thermal_ok = iz_a >= breaker_in_a - 1e-9

            mv_a_m = _effective_mv_per_a_per_m(
                entry,
                is_three_phase=sub_board.is_three_phase,
                insulation_type=insulation,
                power_factor=avg_pf,
                temp_70c=cables_std.constants.temp_resistance_multiplier_70c,
                temp_90c=cables_std.constants.temp_resistance_multiplier_90c,
                parallel_runs=n_runs,
            )
            vd_v = (mv_a_m * ib_a * sub_board.submain_length_m) / 1000.0
            vd_pct = (vd_v / v_nom) * 100.0
            vd_ok = vd_pct <= target_submain_vd_pct + 1e-9

            cpc_mm2 = _submain_cpc_mm2(entry.size_mm2, entry)
            r1 = entry.r20_mohm_per_m / float(n_runs)
            r2 = cables_std.get_r20_mohm_per_m(cpc_mm2, material) / float(n_runs)
            r1_r2 = ((r1 + r2) * sub_board.submain_length_m / 1000.0) * temp_mult
            r2_ohm = (r2 * sub_board.submain_length_m / 1000.0) * temp_mult
            zs_ohm = resolved_ze_ra + r1_r2

            if earthing_system == EarthingSystem.TT:
                if rcd_idn_ma is None:
                    raise RuntimeError("TT sub-main requires a non-null selective RCD rating.")
                touch_v = (resolved_ze_ra + r2_ohm) * (rcd_idn_ma / 1000.0)
                ef_ok = touch_v <= eac_std.earthing.tt_touch_voltage_limit_v + 1e-9
            else:
                ef_ok = zs_ohm <= zs_max_ohm + 1e-9

            # BS 7671 Reg 434.5.2 & Reg 543.1.3 adiabatic phase & CPC short-circuit withstand
            min_s_mm2 = math.sqrt(i2t_a2s) / (k_adiab * float(n_runs))
            adiabatic_ok = (entry.size_mm2 >= min_s_mm2 - 1e-9) and (cpc_mm2 >= min_s_mm2 - 1e-9)

            best_eval = (
                n_runs,
                cg,
                it_a,
                iz_a,
                thermal_ok,
                vd_v,
                vd_pct,
                r1_r2,
                zs_ohm,
                ef_ok,
                min_s_mm2,
                adiabatic_ok,
            )
            chosen = entry
            if thermal_ok and vd_ok and ef_ok and adiabatic_ok:
                found = True
                break
        if found:
            break

    if chosen is None or best_eval is None:
        raise RuntimeError(f"No sub-main cable candidate evaluated for '{sub_board.board_id}'.")
    (
        parallel_runs,
        cg,
        it_a,
        iz_a,
        thermal_ok,
        vd_v,
        vd_pct,
        r1_r2,
        zs_ohm,
        ef_ok,
        min_s_mm2,
        adiabatic_ok,
    ) = best_eval
    cpc_mm2 = _submain_cpc_mm2(chosen.size_mm2, chosen)

    if explicit_cable is not None and vd_pct > target_submain_vd_pct + 1e-9:
        flags.append(
            ReviewFlag(
                code="SUBMAIN_VD_OVERRIDE_EXCEEDED",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                regulation_ref="BS 7671 Appendix 4 Table 4Ab",
                message=(
                    f"Engineer-overridden sub-main cable for {sub_board.board_id} "
                    f"({chosen.size_mm2:g} mm²) gives ΔV={vd_pct:.2f}% "
                    f"(above {target_submain_vd_pct:.1f}% sub-main target)."
                ),
            )
        )

    # IEC 60909 complex (R + jX) attenuated downstream prospective short-circuit current Ipf
    from cyelec.solver.fault_selectivity import split_source_impedance_rx

    z_origin_ohm = (1.05 * u0) / max(origin_ipf_ka * 1000.0, 1.0)
    r_origin_ohm, x_origin_ohm = split_source_impedance_rx(z_origin_ohm, origin_ipf_ka)
    r_sub_ohm = (
        (chosen.r20_mohm_per_m / float(parallel_runs)) * sub_board.submain_length_m
    ) / 1000.0
    x_sub_ohm = (
        (chosen.x_mohm_per_m / float(parallel_runs)) * sub_board.submain_length_m
    ) / 1000.0
    z_sub_total_ohm = math.hypot(r_origin_ohm + r_sub_ohm, x_origin_ohm + x_sub_ohm)
    downstream_ipf_ka = round((1.05 * u0) / max(z_sub_total_ohm * 1000.0, 1e-3), 2)

    _append_submain_review_flags(
        flags,
        sub_board=sub_board,
        material=material,
        parallel_runs=parallel_runs,
        chosen_mm2=chosen.size_mm2,
        cpc_mm2=cpc_mm2,
        breaker_in_a=breaker_in_a,
        iz_a=iz_a,
        cg=cg,
        vd_pct=vd_pct,
        thermal_ok=thermal_ok,
        ef_ok=ef_ok,
        adiabatic_ok=adiabatic_ok,
        min_s_mm2=min_s_mm2,
        i2t_a2s=i2t_a2s,
        origin_ipf_ka=origin_ipf_ka,
        downstream_ipf_ka=downstream_ipf_ka,
        earthing_system=earthing_system,
        rcd_selective_type_s=rcd_selective_type_s,
        rcd_idn_ma=rcd_idn_ma,
        resolved_ze_ra=resolved_ze_ra,
        zs_ohm=zs_ohm,
        zs_max_ohm=zs_max_ohm,
    )

    cable_label = format_cable_spec_label(
        chosen.size_mm2,
        cpc_mm2,
        material=material,
        insulation_type=insulation,
        parallel_runs=parallel_runs,
        is_three_phase=sub_board.is_three_phase,
    )

    return SolvedSubMain(
        board_id=sub_board.board_id,
        parent_board_id=sub_board.parent_board_id,
        floor=sub_board.floor,
        independent_eac_meter=sub_board.independent_eac_meter,
        eac_meter_id=sub_board.eac_meter_id,
        circuit_ids=[s.circuit_id for s in board_specs],
        connected_kva=connected_kva,
        diversified_kva=diversified_kva,
        design_current_ib_a=ib_a,
        is_three_phase=sub_board.is_three_phase,
        breaker_in_a=breaker_in_a,
        breaker_curve=curve,
        rcd_selective_type_s=rcd_selective_type_s,
        rcd_idn_ma=rcd_idn_ma,
        device_label=device_label,
        cable_mm2=chosen.size_mm2,
        cpc_mm2=cpc_mm2,
        conductor_material=material,
        insulation_type=insulation,
        parallel_runs=parallel_runs,
        cable_spec_label=cable_label,
        length_m=sub_board.submain_length_m,
        installation_method=sub_board.installation_method,
        ca=round(ca, 3),
        cg=round(cg, 3),
        ci=ci,
        cs=round(cs, 3),
        it_tabulated_a=round(it_a, 2),
        iz_derated_a=round(iz_a, 2),
        thermal_pass=thermal_ok,
        voltage_drop_v=round(vd_v, 2),
        voltage_drop_pct=round(vd_pct, 2),
        r1_plus_r2_ohm=round(r1_r2, 4),
        zs_ohm=round(zs_ohm, 4),
        zs_max_ohm=round(zs_max_ohm, 3),
        earth_fault_pass=ef_ok,
        downstream_ipf_ka=downstream_ipf_ka,
        overall_pass=thermal_ok and ef_ok and adiabatic_ok,
        flags=flags,
    )


def _append_submain_review_flags(
    flags: list[ReviewFlag],
    *,
    sub_board: SubBoardSpec,
    material: str,
    parallel_runs: int,
    chosen_mm2: float,
    cpc_mm2: float,
    breaker_in_a: int,
    iz_a: float,
    cg: float,
    vd_pct: float,
    thermal_ok: bool,
    ef_ok: bool,
    adiabatic_ok: bool,
    min_s_mm2: float,
    i2t_a2s: float,
    origin_ipf_ka: float,
    downstream_ipf_ka: float,
    earthing_system: EarthingSystem,
    rcd_selective_type_s: bool,
    rcd_idn_ma: int | None,
    resolved_ze_ra: float,
    zs_ohm: float,
    zs_max_ohm: float,
) -> None:
    """Append BS 7671 compliance and engineering review flags for a solved sub-main."""
    if parallel_runs > 1:
        flags.append(
            ReviewFlag(
                code="SUBMAIN_PARALLEL_FEEDERS",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg 523.7 / Reg 433.4",
                message=(
                    f"Sub-main {sub_board.parent_board_id}->{sub_board.board_id} sized as "
                    f"{parallel_runs}×{chosen_mm2:g} mm² {material} parallel feeders "
                    f"(Iz={iz_a:.1f} A, Cg={cg:.2f}, ΔV={vd_pct:.2f}%)."
                ),
            )
        )

    if rcd_selective_type_s:
        if ef_ok:
            flags.append(
                ReviewFlag(
                    code="SUBMAIN_TT_SELECTIVE_RCD",
                    severity=ReviewSeverity.INFO,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 536.4.1.4 & Reg 411.5.3",
                    message=(
                        f"TT sub-main {sub_board.parent_board_id}->{sub_board.board_id} "
                        f"protected by {rcd_idn_ma} mA Type S time-delayed RCD for vertical "
                        f"selectivity with downstream 30 mA final-circuit RCBOs "
                        f"(Ra={resolved_ze_ra:.1f} Ω, sub-board Ipf={downstream_ipf_ka:.2f} kA)."
                    ),
                )
            )
        else:
            flags.append(
                ReviewFlag(
                    code="SUBMAIN_TT_TOUCH_VOLTAGE_EXCEEDED",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 411.5.3",
                    message=(
                        f"TT sub-main {sub_board.board_id} fails Ra×IΔn <= 50 V at "
                        f"Ra={resolved_ze_ra:.1f} Ω with {rcd_idn_ma} mA Type S RCD; "
                        "improve earth electrode resistance."
                    ),
                )
            )

    if not thermal_ok:
        flags.append(
            ReviewFlag(
                code="SUBMAIN_THERMAL_EXCEEDS_TABLE",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Appendix 4",
                message=(
                    f"Sub-main {sub_board.board_id} ({breaker_in_a} A) exceeds max standard "
                    f"cable table size ({parallel_runs}×{chosen_mm2:g} mm², Iz={iz_a:.1f} A); "
                    "use busbar trunking or split distribution feeders."
                ),
            )
        )

    if not ef_ok and earthing_system != EarthingSystem.TT:
        flags.append(
            ReviewFlag(
                code="SUBMAIN_TN_ZS_EXCEEDED",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Reg 411.3.2",
                message=(
                    f"Sub-main {sub_board.board_id} Zs={zs_ohm:.3f} Ω exceeds "
                    f"Zs_max={zs_max_ohm:.3f} Ω."
                ),
            )
        )

    if not adiabatic_ok:
        flags.append(
            ReviewFlag(
                code="SUBMAIN_ADIABATIC_FAILED",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Reg 434.5.2 / Reg 543.1.3",
                message=(
                    f"Sub-main {sub_board.board_id} "
                    f"({chosen_mm2:g}/{cpc_mm2:g} mm² {material}) "
                    f"fails adiabatic short-circuit withstand: min S={min_s_mm2:.2f} mm² "
                    f"(I²t={i2t_a2s:.0f} A²s at Ipf={origin_ipf_ka:.1f} kA)."
                ),
            )
        )


def finalize_submain_cumulative_vd(
    sub_main: SolvedSubMain,
    board_solved_circuits: list[SolvedCircuit],
    standards: StandardsBundle,
    *,
    upstream_vd_pct: float = 0.0,
) -> SolvedSubMain:
    """Compute and verify cumulative BS 7671 voltage drop (upstream + sub-main + worst final)."""
    lim_light = standards.eac_rules.voltage_drop_limits_pct.lighting
    lim_power = standards.eac_rules.voltage_drop_limits_pct.power

    max_light = max(
        (
            c.voltage_drop_pct
            for c in board_solved_circuits
            if c.spec.category == CircuitCategory.LIGHTING
        ),
        default=0.0,
    )
    max_power = max(
        (
            c.voltage_drop_pct
            for c in board_solved_circuits
            if c.spec.category != CircuitCategory.LIGHTING
        ),
        default=0.0,
    )
    cum_light = round(upstream_vd_pct + sub_main.voltage_drop_pct + max_light, 2)
    cum_power = round(upstream_vd_pct + sub_main.voltage_drop_pct + max_power, 2)
    cum_ok = (cum_light <= lim_light + 1e-6) and (cum_power <= lim_power + 1e-6)

    extra_flags = list(sub_main.flags)
    if not cum_ok:
        extra_flags.append(
            ReviewFlag(
                code="SUBMAIN_CUMULATIVE_VD_EXCEEDED",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Appendix 4 Table 4Ab",
                message=(
                    f"Board {sub_main.board_id} cumulative ΔV exceeds BS 7671 limits: "
                    f"lighting={cum_light:.2f}% (limit {lim_light:.1f}%), "
                    f"power={cum_power:.2f}% (limit {lim_power:.1f}%)."
                ),
            )
        )

    return sub_main.model_copy(
        update={
            "max_final_lighting_vd_pct": round(max_light, 2),
            "max_final_power_vd_pct": round(max_power, 2),
            "cumulative_lighting_vd_pct": cum_light,
            "cumulative_power_vd_pct": cum_power,
            "cumulative_vd_pass": cum_ok,
            "overall_pass": sub_main.overall_pass and cum_ok,
            "flags": extra_flags,
        }
    )
