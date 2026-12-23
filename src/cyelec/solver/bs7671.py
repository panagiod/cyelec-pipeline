"""Deterministic BS 7671:2018+A2 cable sizing, voltage drop, Zs/TT RCD, and adiabatic CPC solver."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitOverride,
    CircuitSpec,
    CircuitTopology,
    EarthingSystem,
    PhaseAssignment,
    ReviewFlag,
    ReviewSeverity,
    SolvedCircuit,
)
from cyelec.solver.fault_selectivity import (
    compute_circuit_fault_currents,
    lookup_vendor_catalog_ref,
)
from cyelec.standards_loader import (
    CableEntry,
    ConductorMaterial,
    GroupingArrangement,
    InstallationMethod,
    InsulationType,
    StandardsBundle,
)


@dataclass(frozen=True)
class _CandidateEval:
    cable_mm2: float
    cpc_mm2: float
    parallel_runs: int
    effective_cg: float
    effective_derating: float
    it_a: float
    iz_a: float
    thermal_pass: bool
    mv_per_a_per_m: float
    vd_v: float
    vd_pct: float
    vd_pass: bool
    starting_vd_pct: float | None
    starting_vd_pass: bool
    ch_harmonic: float
    r1_plus_r2_ohm: float
    r2_ohm: float
    zs_ohm: float
    earth_fault_pass: bool
    tt_touch_voltage_v: float | None
    cpc_min_mm2: float
    cpc_adiabatic_pass: bool
    live_adiabatic_pass: bool
    ik1_min_a: float
    ipe_min_a: float
    mag_max_a: float
    instantaneous_trip_pass: bool

    @property
    def all_pass(self) -> bool:
        return (
            self.thermal_pass
            and self.vd_pass
            and self.starting_vd_pass
            and self.earth_fault_pass
            and self.cpc_adiabatic_pass
            and self.live_adiabatic_pass
            and self.instantaneous_trip_pass
        )


_MOTOR_START_MULTIPLIER: dict[str, float] = {
    "none": 1.0,
    "dol": 6.0,
    "soft_start": 2.5,
    "vvvf_lift": 2.5,
    "vfd_inverter": 1.5,
}
_MOTOR_START_VD_LIMIT_PCT = 10.0


def _harmonic_neutral_derating(
    harmonic_3rd_pct: float,
    *,
    is_three_phase: bool,
    design_current_ib_a: float,
) -> tuple[float, float, bool]:
    """BS 7671 App. 4 Sec. 5.5 Table 4F3A: return (ch, neutral_current_a, neutral_governs)."""
    if not is_three_phase or harmonic_3rd_pct <= 15.0:
        return 1.0, 0.0, False
    i_neutral_a = 3.0 * (harmonic_3rd_pct / 100.0) * design_current_ib_a
    if harmonic_3rd_pct <= 33.0:
        return 0.86, i_neutral_a, False
    if harmonic_3rd_pct <= 45.0:
        return 0.86, i_neutral_a, True
    return 1.0, i_neutral_a, True


# BS 7671 Appendix 5 / OSG Table 5E approximate insulated conductor cross-sectional area (mm²)
_CONDUCTOR_OUTER_AREA_MM2: dict[float, float] = {
    1.5: 9.6,
    2.5: 13.8,
    4.0: 18.8,
    6.0: 25.5,
    10.0: 40.7,
    16.0: 58.1,
    25.0: 88.2,
    35.0: 116.9,
    50.0: 162.9,
    70.0: 216.4,
    95.0: 289.5,
    120.0: 356.3,
    150.0: 441.2,
    185.0: 547.4,
    240.0: 706.9,
}


def format_cable_spec_label(
    cable_mm2: float,
    cpc_mm2: float,
    *,
    material: ConductorMaterial = "copper",
    insulation_type: InsulationType = "pvc_70c",
    parallel_runs: int = 1,
    is_three_phase: bool = False,
) -> str:
    """Format a concise BS 7671 / EAC cable specification string for schedules & drawings."""
    mat = "Al" if material == "aluminium" else "Cu"
    if insulation_type == "fp_cwz":
        ins = "FP200 CWZ"
    elif insulation_type == "xlpe_90c" or material == "aluminium":
        ins = "XLPE/SWA"
    else:
        ins = "PVC"
    core_prefix = "4C+PE " if (is_three_phase and (ins == "XLPE/SWA" or parallel_runs > 1)) else ""
    base = f"{core_prefix}{cable_mm2:g}/{cpc_mm2:g} mm² {mat} {ins}"
    if parallel_runs > 1:
        return f"{parallel_runs}×({base})"
    return base


def size_conduit_or_tray(
    cable_mm2: float,
    *,
    is_three_phase: bool,
    grouping_count: int = 1,
    grouping_arrangement: GroupingArrangement = "bunched_enclosed",
    installation_method: InstallationMethod = "B",
    insulation_type: InsulationType = "pvc_70c",
    parallel_runs: int = 1,
) -> str:
    """Size PVC conduit (20/25/32 mm), HDPE duct, fire-clips, trunking, or cable tray/ladder."""
    if installation_method == "D":
        if cable_mm2 >= 50.0 or parallel_runs > 1:
            return "Ø110mm HDPE Duct / Direct Buried SWA"
        return "Ø63mm HDPE Duct / Direct Buried SWA"
    if insulation_type == "fp_cwz" and installation_method == "C":
        return "Metal Fire-Rated Clips (Reg 521.10.202)"
    if installation_method in ("E", "F") or (
        grouping_arrangement == "perforated_tray" and grouping_count > 1
    ):
        if cable_mm2 >= 70.0 or parallel_runs > 1:
            return "Galv. Cable Ladder"
        return "Galv. Perforated Cable Tray"
    if cable_mm2 >= 25.0 or (is_three_phase and cable_mm2 >= 16.0) or parallel_runs > 1:
        return "Galv. Cable Tray"
    cores = 5 if is_three_phase else 3
    per_core = _CONDUCTOR_OUTER_AREA_MM2.get(cable_mm2, cable_mm2 * 3.2)
    total_fill_mm2 = per_core * cores * max(1, grouping_count)
    # 45% usable internal bore area of heavy-duty PVC conduit (ID 16.4 / 21.0 / 27.6 mm)
    if total_fill_mm2 <= 95.0:
        return "20mm PVC"
    if total_fill_mm2 <= 155.0:
        return "25mm PVC"
    if total_fill_mm2 <= 265.0:
        return "32mm PVC"
    if grouping_count > 1:
        return "Galv. Cable Trunking"
    return "Galv. Cable Tray"


def tabulated_current(
    entry: CableEntry,
    method: InstallationMethod,
    is_three_phase: bool,
    insulation_type: InsulationType = "pvc_70c",
) -> float:
    """Return BS 7671 Appendix 4 (Tables 4D/4E/4J) tabulated current-carrying capacity It (A)."""
    phase_tag = "3p" if is_three_phase else "1p"
    m_lower = method.lower()
    if insulation_type == "xlpe_90c":
        xlpe_val = getattr(entry, f"xlpe_method_{m_lower}_{phase_tag}_a", None)
        if isinstance(xlpe_val, (int, float)):
            return float(xlpe_val)
    pvc_val = getattr(entry, f"method_{m_lower}_{phase_tag}_a", None)
    if isinstance(pvc_val, (int, float)):
        return float(pvc_val)
    # Safe fallback to Method B if a legacy custom YAML omitted an extended method column
    return entry.method_b_3p_a if is_three_phase else entry.method_b_1p_a


_tabulated_current = tabulated_current


def _mv_per_a_per_m(entry: CableEntry, is_three_phase: bool) -> float:
    return entry.mv_per_a_per_m_3p if is_three_phase else entry.mv_per_a_per_m_1p


def _adiabatic_k(
    standards: StandardsBundle,
    *,
    material: ConductorMaterial,
    insulation_type: InsulationType,
) -> float:
    const = standards.cables.constants
    if material == "aluminium":
        return (
            const.adiabatic_k_xlpe_aluminium
            if insulation_type == "xlpe_90c"
            else const.adiabatic_k_pvc_aluminium
        )
    if insulation_type == "xlpe_90c":
        return const.adiabatic_k_xlpe_copper
    if insulation_type == "fp_cwz":
        return const.adiabatic_k_fp_cwz_copper
    return const.adiabatic_k_pvc_copper


def _resolve_derating_factors(
    spec: CircuitSpec,
    standards: StandardsBundle,
    *,
    parallel_runs: int,
) -> tuple[float, float, float, float, bool]:
    """Compute BS 7671 Ca (air or ground), Cg (incl. parallel runs), Ci, and Cs."""
    cables_std = standards.cables
    if spec.installation_method == "D":
        # Cyprus ground temperature default 25°C if caller left indoor 40°C default untouched
        g_temp = (
            spec.ground_temp_c
            if spec.ground_temp_c is not None
            else (25 if spec.ambient_temp_c == 40 else min(spec.ambient_temp_c, 45))
        )
        ca = cables_std.get_ca_ground(g_temp, spec.insulation_type)
        cs = cables_std.get_cs(spec.soil_thermal_resistivity_k_m_w)
    else:
        ca = cables_std.get_ca(spec.ambient_temp_c, spec.insulation_type)
        cs = 1.0
    effective_group = spec.grouping_count + max(0, parallel_runs - 1)
    cg, cg_exceeded = cables_std.get_cg(effective_group, arrangement=spec.grouping_arrangement)
    ci = cables_std.get_ci(spec.thermal_insulation_mm)
    return ca, cg, ci, cs, cg_exceeded


def _effective_mv_per_a_per_m(
    entry: CableEntry,
    *,
    is_three_phase: bool,
    insulation_type: InsulationType,
    power_factor: float,
    temp_70c: float,
    temp_90c: float,
    parallel_runs: int,
) -> float:
    """Compute BS 7671 Appendix 4 Sec. 6.2 mV/A/m with 90°C XLPE temp factor and AC reactance."""
    is_xlpe = insulation_type == "xlpe_90c"
    temp_mult = temp_90c if is_xlpe else temp_70c
    pf = min(1.0, max(0.1, power_factor))
    if entry.x_mohm_per_m > 0.0 and pf < 0.99:
        r_eff = entry.r20_mohm_per_m * temp_mult
        x_eff = entry.x_mohm_per_m
        sin_phi = math.sqrt(max(0.0, 1.0 - pf * pf))
        k_ph = math.sqrt(3.0) if is_three_phase else 2.0
        mv_single = k_ph * (r_eff * pf + x_eff * sin_phi)
    else:
        mv_single = _mv_per_a_per_m(entry, is_three_phase)
        if is_xlpe:
            mv_single *= temp_90c / max(temp_70c, 1e-6)
    return mv_single / float(parallel_runs)


def _evaluate_cable(
    *,
    entry: CableEntry,
    cpc_mm2: float,
    spec: CircuitSpec,
    standards: StandardsBundle,
    required_iz_a: float,
    ca: float,
    ci: float,
    cs: float,
    ch_harmonic: float,
    parallel_runs: int,
    earthing_system: EarthingSystem,
    ze_or_ra_ohm: float,
    zs_max_ohm: float,
    i2t_a2s: float,
    breaker_in_a: int,
    curve: BreakerCurve,
    origin_ik3_ka: float = 6.0,
    cap_it_at_70c: bool = False,
) -> _CandidateEval:
    cables_std = standards.cables
    eac_std = standards.eac_rules
    material = spec.conductor_material

    eff_group = spec.grouping_count + max(0, parallel_runs - 1)
    cg_eff, _ = cables_std.get_cg(eff_group, arrangement=spec.grouping_arrangement)
    effective_derating = ca * cg_eff * ci * cs * ch_harmonic

    # BS 7671 Reg 512.1.5: circuits <=63 A on standard 70°C MCB/RCBO terminals use 70°C base It
    # consistently across all installation methods A-F unless >63 A MCCB/lugs permit 90°C It.
    it_insulation: InsulationType = "pvc_70c" if cap_it_at_70c else spec.insulation_type
    it_a = _tabulated_current(entry, spec.installation_method, spec.is_three_phase, it_insulation)
    iz_a = it_a * effective_derating * parallel_runs
    thermal_pass = iz_a >= required_iz_a - 1e-9

    mv_a_m = _effective_mv_per_a_per_m(
        entry,
        is_three_phase=spec.is_three_phase,
        insulation_type=spec.insulation_type,
        power_factor=spec.power_factor,
        temp_70c=cables_std.constants.temp_resistance_multiplier_70c,
        temp_90c=cables_std.constants.temp_resistance_multiplier_90c,
        parallel_runs=parallel_runs,
    )
    if spec.electrical_path_length_m is not None:
        effective_length_m = spec.electrical_path_length_m
    else:
        effective_length_m = (
            spec.length_m / 4.0 if spec.topology == CircuitTopology.RING_FINAL else spec.length_m
        )
    vd_dist = spec.distributed_vd_factor if spec.distributed_vd_factor is not None else 1.0
    vd_v = (mv_a_m * spec.design_current_ib_a * effective_length_m * vd_dist) / 1000.0
    vd_pct = (vd_v / spec.nominal_voltage_v) * 100.0
    vd_pass = vd_pct <= spec.vd_limit_pct + 1e-9

    if spec.motor_starting_mode != "none":
        start_mult = _MOTOR_START_MULTIPLIER.get(spec.motor_starting_mode, 1.0)
        svd = vd_pct * start_mult
        starting_vd_pct: float | None = svd
        starting_vd_pass = svd <= _MOTOR_START_VD_LIMIT_PCT + 1e-9
    else:
        starting_vd_pct = None
        starting_vd_pass = True

    is_xlpe = spec.insulation_type == "xlpe_90c"
    temp_mult = (
        cables_std.constants.temp_resistance_multiplier_90c
        if is_xlpe
        else cables_std.constants.temp_resistance_multiplier_70c
    )
    r1_mohm_m = entry.r20_mohm_per_m / float(parallel_runs)
    r2_mohm_m = cables_std.get_r20_mohm_per_m(cpc_mm2, material) / float(parallel_runs)
    r1_plus_r2_ohm = ((r1_mohm_m + r2_mohm_m) * effective_length_m / 1000.0) * temp_mult
    r2_ohm = (r2_mohm_m * effective_length_m / 1000.0) * temp_mult
    zs_ohm = ze_or_ra_ohm + r1_plus_r2_ohm

    tt_touch_v: float | None = None
    if earthing_system == EarthingSystem.TT:
        if not spec.rcd_protected or spec.rcd_idn_ma is None:
            earth_fault_pass = False
        else:
            idn_a = spec.rcd_idn_ma / 1000.0
            tt_touch_v = (ze_or_ra_ohm + r2_ohm) * idn_a
            earth_fault_pass = tt_touch_v <= eac_std.earthing.tt_touch_voltage_limit_v + 1e-9
    else:
        earth_fault_pass = zs_ohm <= zs_max_ohm + 1e-9

    k_val = _adiabatic_k(standards, material=material, insulation_type=spec.insulation_type)
    # Identical parallel runs share fault current equally -> per-run S_min = sqrt(I²t) / (k * Np)
    cpc_min_mm2 = math.sqrt(i2t_a2s) / (k_val * float(parallel_runs))
    cpc_adiabatic_pass = cpc_mm2 >= cpc_min_mm2 - 1e-9
    # BS 7671 Reg 434.5.2: live phase conductor short-circuit adiabatic withstand (k²·S² >= I²t)
    live_adiabatic_pass = entry.size_mm2 >= cpc_min_mm2 - 1e-9

    x1_eff = entry.x_mohm_per_m / float(parallel_runs)
    ik1_min_a, ipe_min_a, mag_max_a, inst_pass = compute_circuit_fault_currents(
        u0_v=eac_std.system_nominal.u0_v,
        ze_or_ra_ohm=ze_or_ra_ohm,
        earthing_system=earthing_system,
        r1_mohm_m=r1_mohm_m,
        r2_mohm_m=r2_mohm_m,
        effective_length_m=effective_length_m,
        temp_mult=temp_mult,
        breaker_in_a=breaker_in_a,
        curve=curve,
        origin_ik3_ka=origin_ik3_ka,
        x1_mohm_m=x1_eff,
    )

    return _CandidateEval(
        cable_mm2=entry.size_mm2,
        cpc_mm2=cpc_mm2,
        parallel_runs=parallel_runs,
        effective_cg=cg_eff,
        effective_derating=effective_derating,
        it_a=it_a,
        iz_a=iz_a,
        thermal_pass=thermal_pass,
        mv_per_a_per_m=mv_a_m,
        vd_v=vd_v,
        vd_pct=vd_pct,
        vd_pass=vd_pass,
        starting_vd_pct=starting_vd_pct,
        starting_vd_pass=starting_vd_pass,
        ch_harmonic=ch_harmonic,
        r1_plus_r2_ohm=r1_plus_r2_ohm,
        r2_ohm=r2_ohm,
        zs_ohm=zs_ohm,
        earth_fault_pass=earth_fault_pass,
        tt_touch_voltage_v=tt_touch_v,
        cpc_min_mm2=cpc_min_mm2,
        cpc_adiabatic_pass=cpc_adiabatic_pass,
        live_adiabatic_pass=live_adiabatic_pass,
        ik1_min_a=ik1_min_a,
        ipe_min_a=ipe_min_a,
        mag_max_a=mag_max_a,
        instantaneous_trip_pass=inst_pass,
    )


def _apply_circuit_override(
    spec: CircuitSpec,
    override: CircuitOverride | None,
) -> CircuitSpec:
    if override is None:
        return spec

    updates: dict[str, object] = {}
    if override.board_id is not None:
        updates["board_id"] = override.board_id.strip()
    if override.description is not None:
        cleaned_desc = override.description.strip()
        if cleaned_desc:
            updates["description"] = cleaned_desc
            updates["description_is_custom"] = True
    if override.phase is not None:
        updates["fixed_phase"] = override.phase
    if override.breaker_curve is not None:
        updates["preferred_curve"] = override.breaker_curve
    if override.length_m is not None:
        updates["length_m"] = override.length_m
        updates["electrical_path_length_m"] = None
        updates["distributed_vd_factor"] = None
    if override.installation_method is not None:
        updates["installation_method"] = override.installation_method
    if override.insulation_type is not None:
        updates["insulation_type"] = override.insulation_type
        if override.insulation_type == "fp_cwz":
            updates["fire_resistant_cwz"] = True
    if override.conductor_material is not None:
        updates["conductor_material"] = override.conductor_material
    if override.parallel_runs is not None:
        updates["parallel_runs"] = override.parallel_runs
    if override.soil_thermal_resistivity_k_m_w is not None:
        updates["soil_thermal_resistivity_k_m_w"] = override.soil_thermal_resistivity_k_m_w
    if override.motor_starting_mode is not None:
        updates["motor_starting_mode"] = override.motor_starting_mode
    if override.harmonic_3rd_pct is not None:
        updates["harmonic_3rd_pct"] = override.harmonic_3rd_pct
    if override.grouping_count is not None:
        updates["grouping_count"] = override.grouping_count
    if override.ambient_temp_c is not None:
        updates["ambient_temp_c"] = override.ambient_temp_c
    if override.rcd_protected is not None:
        updates["rcd_protected"] = override.rcd_protected
    if override.rcd_idn_ma is not None:
        updates["rcd_idn_ma"] = override.rcd_idn_ma
    if (
        override.connected_load_w is not None
        or override.diversity_factor is not None
        or override.power_factor is not None
    ):
        conn_w = (
            override.connected_load_w
            if override.connected_load_w is not None
            else spec.connected_load_w
        )
        div_f = (
            override.diversity_factor
            if override.diversity_factor is not None
            else spec.diversity_factor
        )
        pf = override.power_factor if override.power_factor is not None else spec.power_factor
        diversified_w = round(conn_w * div_f, 2)
        denom = (
            math.sqrt(3.0) * spec.nominal_voltage_v * pf
            if spec.is_three_phase
            else spec.nominal_voltage_v * pf
        )
        updates["connected_load_w"] = conn_w
        updates["diversity_factor"] = div_f
        updates["power_factor"] = pf
        updates["diversified_load_w"] = diversified_w
        updates["design_current_ib_a"] = round(diversified_w / denom, 2)

    if not updates:
        return spec
    return spec.model_copy(update=updates)


def _scale_let_through_i2t(
    base_i2t_a2s: float,
    *,
    breaker_in_a: int,
    curve: BreakerCurve,
    origin_ik3_ka: float,
    max_mcb_rating_a: int,
) -> float:
    """Scale tabulated protective-device I²t when prospective fault current exceeds baseline."""
    is_mccb_or_fuse = curve in (BreakerCurve.MCCB, BreakerCurve.BS88) or (
        breaker_in_a > max_mcb_rating_a
    )
    baseline_ka = 10.0 if is_mccb_or_fuse else 6.0
    if origin_ik3_ka <= baseline_ka:
        return base_i2t_a2s
    ratio = float(origin_ik3_ka / baseline_ka)
    return float(round(base_i2t_a2s * (ratio**1.15), 1))


def _select_protective_device(
    eff_spec: CircuitSpec,
    standards: StandardsBundle,
    *,
    override: CircuitOverride | None,
    earthing_system: EarthingSystem,
    flags: list[ReviewFlag],
    origin_ik3_ka: float = 6.0,
) -> tuple[int, BreakerCurve, str, float, float, bool]:
    """Select protective device rating/curve/label and emit EV/HP/XLPE device flags."""
    devices_std = standards.devices
    max_mcb_a = max(devices_std.standard_ratings_a)
    curve: BreakerCurve = eff_spec.preferred_curve
    allow_mccb = (
        eff_spec.is_three_phase
        or curve in (BreakerCurve.MCCB, BreakerCurve.BS88)
        or eff_spec.design_current_ib_a > max_mcb_a
    )
    if override is not None and override.breaker_in_a is not None:
        breaker_in_a = override.breaker_in_a
    elif eff_spec.topology == CircuitTopology.RING_FINAL:
        breaker_in_a = eff_spec.min_breaker_in_a or 32
    else:
        breaker_in_a = devices_std.select_rating(
            eff_spec.design_current_ib_a,
            min_rating_a=eff_spec.min_breaker_in_a,
            allow_mccb=allow_mccb,
        )

    if breaker_in_a > max_mcb_a and curve not in (
        BreakerCurve.MCCB,
        BreakerCurve.BS88,
    ):
        curve = BreakerCurve.MCCB

    device_spec = devices_std.get_device(curve, breaker_in_a)
    zs_max_ohm = device_spec.zs_max_ohm
    i2t_a2s = _scale_let_through_i2t(
        device_spec.i2t_a2s,
        breaker_in_a=breaker_in_a,
        curve=curve,
        origin_ik3_ka=origin_ik3_ka,
        max_mcb_rating_a=max_mcb_a,
    )

    is_selective_rcd = bool(
        eff_spec.rcd_protected and eff_spec.rcd_idn_ma is not None and eff_spec.rcd_idn_ma >= 100
    )
    rcd_type_s_tag = " Type S Selective" if is_selective_rcd else ""

    if curve == BreakerCurve.BS88:
        rcd_suffix = (
            f" + {eff_spec.rcd_idn_ma}mA{rcd_type_s_tag} RCD"
            if (eff_spec.rcd_protected and eff_spec.rcd_idn_ma is not None)
            else ""
        )
        device_label = f"{breaker_in_a}A BS 88-2 gG Fuse{rcd_suffix}"
    elif curve == BreakerCurve.MCCB or breaker_in_a > max_mcb_a:
        rcd_suffix = (
            f" + {eff_spec.rcd_idn_ma}mA{rcd_type_s_tag} RCD"
            if (eff_spec.rcd_protected and eff_spec.rcd_idn_ma is not None)
            else ""
        )
        device_label = f"{breaker_in_a}A MCCB{rcd_suffix}"
    elif eff_spec.rcd_protected and eff_spec.rcd_idn_ma is not None:
        if is_selective_rcd:
            device_label = (
                f"{breaker_in_a}A Type {curve.value} MCB + "
                f"{eff_spec.rcd_idn_ma}mA Type S Selective RCD"
            )
        elif eff_spec.category == CircuitCategory.EV_CHARGER:
            device_label = (
                f"{breaker_in_a}A Type {curve.value} RCBO {eff_spec.rcd_idn_ma}mA (Type A + 6mA DC)"
            )
        elif eff_spec.category == CircuitCategory.HEAT_PUMP and eff_spec.is_three_phase:
            device_label = (
                f"{breaker_in_a}A Type {curve.value} RCBO {eff_spec.rcd_idn_ma}mA (Type F/B)"
            )
        else:
            device_label = f"{breaker_in_a}A Type {curve.value} RCBO {eff_spec.rcd_idn_ma}mA"
    else:
        device_label = f"{breaker_in_a}A Type {curve.value} MCB"

    cap_it_at_70c = eff_spec.insulation_type == "xlpe_90c" and breaker_in_a <= max_mcb_a
    if cap_it_at_70c:
        flags.append(
            ReviewFlag(
                code="XLPE_CONSERVATIVE_70C_BASE_IT",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 512.1.5 / Table 4B1",
                message=(
                    f"Circuit {eff_spec.circuit_id} uses 90°C XLPE Ca/k factors against "
                    "conservative 70°C accessory-limited base It ratings."
                ),
            )
        )

    if (
        eff_spec.category == CircuitCategory.HEAT_PUMP
        and eff_spec.is_three_phase
        and eff_spec.rcd_protected
    ):
        flags.append(
            ReviewFlag(
                code="HEAT_PUMP_RCD_TYPE_FB_REQUIRED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 531.3.3",
                message=(
                    f"3-phase inverter heat pump circuit {eff_spec.circuit_id} requires Type F "
                    "or Type B 30 mA RCD (per manufacturer frequency-converter specification)."
                ),
            )
        )

    if eff_spec.category == CircuitCategory.EV_CHARGER:
        flags.append(
            ReviewFlag(
                code="EV_RCD_TYPE_A_DC_REQUIRED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 722.531.3.101",
                message=(
                    f"EV circuit {eff_spec.circuit_id} requires Type A 30 mA RCD plus "
                    "6 mA DC RDC-DD (or Type B RCD) dedicated to the charge point."
                ),
            )
        )
        if earthing_system == EarthingSystem.TN_C_S:
            flags.append(
                ReviewFlag(
                    code="EV_PME_PEN_PROTECTION_REQUIRED",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    circuit_id=eff_spec.circuit_id,
                    regulation_ref="BS 7671 Reg 722.411.4.1",
                    message=(
                        f"EV circuit {eff_spec.circuit_id} on TN-C-S (PME) earthing requires "
                        "certified open-PEN fault detection or an isolated TT earth electrode."
                    ),
                )
            )
    return breaker_in_a, curve, device_label, zs_max_ohm, i2t_a2s, cap_it_at_70c


def _select_cable_candidate(
    eff_spec: CircuitSpec,
    standards: StandardsBundle,
    *,
    override: CircuitOverride | None,
    required_iz_a: float,
    ca: float,
    ci: float,
    cs: float,
    ch_harmonic: float,
    earthing_system: EarthingSystem,
    resolved_ze_ra: float,
    zs_max_ohm: float,
    i2t_a2s: float,
    breaker_in_a: int,
    curve: BreakerCurve,
    origin_ik3_ka: float,
    cap_it_at_70c: bool,
    flags: list[ReviewFlag],
) -> tuple[_CandidateEval, list[str]]:
    """Select smallest compliant conductor CSA (and parallel runs if required)."""
    cables_std = standards.cables
    material = eff_spec.conductor_material
    all_cables = cables_std.sorted_cables(material)
    floor_cable_mm2 = eff_spec.min_cable_mm2
    if eff_spec.topology == CircuitTopology.RING_FINAL:
        floor_cable_mm2 = max(floor_cable_mm2, cables_std.constants.ring_final_min_cable_mm2)
    if material == "aluminium" and floor_cable_mm2 < 16.0:
        floor_cable_mm2 = 16.0

    fixed_cable = override.cable_mm2 if override is not None else None
    fixed_cpc = override.cpc_mm2 if override is not None else None
    fixed_parallel = override.parallel_runs if override is not None else None

    if fixed_cable is not None:
        if material == "aluminium" and fixed_cable < 16.0:
            flags.append(
                ReviewFlag(
                    code="ALUMINIUM_MIN_16MM2_ENFORCED",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    circuit_id=eff_spec.circuit_id,
                    regulation_ref="BS 7671 Table 52.3",
                    message=(
                        f"Circuit {eff_spec.circuit_id} aluminium override ({fixed_cable:g} mm²) "
                        "raised to mandatory 16 mm² minimum per BS 7671 Table 52.3."
                    ),
                )
            )
            fixed_cable = 16.0
        candidates = [cables_std.get_cable(fixed_cable, material)]
    else:
        candidates = [c for c in all_cables if c.size_mm2 >= floor_cable_mm2 - 1e-9]
        if not candidates:
            candidates = [all_cables[-1]]

    start_runs = fixed_parallel if fixed_parallel is not None else eff_spec.parallel_runs
    run_options = (
        [start_runs]
        if (fixed_parallel is not None or fixed_cable is not None)
        else list(range(start_runs, 5))
    )

    upsize_reasons: list[str] = []
    chosen: _CandidateEval | None = None

    _cy_reduced_cpc: dict[float, tuple[float, ...]] = {
        1.5: (1.5,),
        2.5: (1.5, 2.5),
        4.0: (2.5, 4.0),
        6.0: (2.5, 4.0, 6.0),
        10.0: (4.0, 6.0, 10.0),
        16.0: (6.0, 10.0, 16.0),
    }

    for n_runs in run_options:
        run_candidates = (
            candidates
            if n_runs == start_runs
            else [c for c in candidates if c.size_mm2 >= 35.0] or candidates
        )
        for idx, entry in enumerate(run_candidates):
            if fixed_cpc is not None:
                cpc_options: tuple[float, ...] = (fixed_cpc,)
            elif eff_spec.cpc_sizing_mode == "cyprus_reduced" and material == "copper":
                cpc_options = _cy_reduced_cpc.get(entry.size_mm2, (entry.default_cpc_mm2,))
            else:
                cpc_options = (entry.default_cpc_mm2,)
            ev: _CandidateEval | None = None
            for cpc_mm2 in cpc_options:
                ev = _evaluate_cable(
                    entry=entry,
                    cpc_mm2=cpc_mm2,
                    spec=eff_spec,
                    standards=standards,
                    required_iz_a=required_iz_a,
                    ca=ca,
                    ci=ci,
                    cs=cs,
                    ch_harmonic=ch_harmonic,
                    parallel_runs=n_runs,
                    earthing_system=earthing_system,
                    ze_or_ra_ohm=resolved_ze_ra,
                    zs_max_ohm=zs_max_ohm,
                    i2t_a2s=i2t_a2s,
                    breaker_in_a=breaker_in_a,
                    curve=curve,
                    origin_ik3_ka=origin_ik3_ka,
                    cap_it_at_70c=cap_it_at_70c,
                )
                chosen = ev
                if ev.all_pass:
                    if n_runs > start_runs and "parallel_runs" not in upsize_reasons:
                        upsize_reasons.append("parallel_runs")
                    return chosen, upsize_reasons
            if ev is None:
                continue
            if idx < len(run_candidates) - 1 or n_runs < run_options[-1]:
                if not ev.thermal_pass and "thermal" not in upsize_reasons:
                    upsize_reasons.append("thermal")
                if not ev.vd_pass and "voltage_drop" not in upsize_reasons:
                    upsize_reasons.append("voltage_drop")
                if not ev.starting_vd_pass and "motor_starting_vd" not in upsize_reasons:
                    upsize_reasons.append("motor_starting_vd")
                if (
                    earthing_system != EarthingSystem.TT
                    and not ev.earth_fault_pass
                    and "zs_impedance" not in upsize_reasons
                ):
                    upsize_reasons.append("zs_impedance")
                if not ev.cpc_adiabatic_pass and "cpc_adiabatic" not in upsize_reasons:
                    upsize_reasons.append("cpc_adiabatic")
                if not ev.live_adiabatic_pass and "live_adiabatic" not in upsize_reasons:
                    upsize_reasons.append("live_adiabatic")
                if not ev.instantaneous_trip_pass and "magnetic_trip" not in upsize_reasons:
                    upsize_reasons.append("magnetic_trip")
                if (
                    earthing_system == EarthingSystem.TT
                    and ev.thermal_pass
                    and ev.vd_pass
                    and ev.starting_vd_pass
                    and ev.cpc_adiabatic_pass
                    and ev.live_adiabatic_pass
                    and ev.instantaneous_trip_pass
                    and not ev.earth_fault_pass
                ):
                    return ev, upsize_reasons

    if chosen is None:
        raise RuntimeError(f"No cable candidate available for circuit '{eff_spec.circuit_id}'.")
    return chosen, upsize_reasons


def _append_circuit_compliance_flags(
    flags: list[ReviewFlag],
    *,
    eff_spec: CircuitSpec,
    chosen: _CandidateEval,
    upsize_reasons: list[str],
    required_iz_a: float,
    ca: float,
    cg: float,
    ci: float,
    cs: float,
    ch_harmonic: float,
    neutral_governs: bool,
    i_neutral_a: float,
    earthing_system: EarthingSystem,
    resolved_ze_ra: float,
    standards: StandardsBundle,
    zs_max_ohm: float,
    curve: BreakerCurve,
    breaker_in_a: int,
    i2t_a2s: float,
) -> None:
    """Append BS 7671 thermal, VD, motor-start, harmonic, earth-fault, and adiabatic flags."""
    eac_std = standards.eac_rules
    if eff_spec.is_three_phase and eff_spec.harmonic_3rd_pct > 15.0:
        gov_txt = (
            f"neutral current governs (In={i_neutral_a:.1f} A)"
            if neutral_governs
            else "phase current governs"
        )
        flags.append(
            ReviewFlag(
                code="HARMONIC_NEUTRAL_DERATING",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Appendix 4 Section 5.5 / Table 4F3A",
                message=(
                    f"Circuit {eff_spec.circuit_id} has {eff_spec.harmonic_3rd_pct:.0f}% "
                    f"3rd-harmonic content (Ch={ch_harmonic:.2f}, {gov_txt}); "
                    "verify full-size neutral conductor."
                ),
            )
        )
    if chosen.starting_vd_pct is not None and not chosen.starting_vd_pass:
        flags.append(
            ReviewFlag(
                code="MOTOR_STARTING_VD_EXCEEDED",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Appendix 4 Section 6.4 / IEC 60364-5-52",
                message=(
                    f"Motor circuit {eff_spec.circuit_id} ({eff_spec.motor_starting_mode}) "
                    f"starting ΔV={chosen.starting_vd_pct:.2f}% exceeds 10.0% limit; "
                    "upsize feeder or fit soft-starter / VFD."
                ),
            )
        )
    elif "motor_starting_vd" in upsize_reasons and chosen.starting_vd_pct is not None:
        flags.append(
            ReviewFlag(
                code="MOTOR_STARTING_VD_UPSIZED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Appendix 4 Section 6.4",
                message=(
                    f"Motor circuit {eff_spec.circuit_id} ({eff_spec.motor_starting_mode}) "
                    f"upsized to {chosen.cable_mm2:g} mm² to hold starting ΔV="
                    f"{chosen.starting_vd_pct:.2f}% <= 10.0%."
                ),
            )
        )
    if chosen.parallel_runs > 1:
        flags.append(
            ReviewFlag(
                code="PARALLEL_CONDUCTORS_SELECTED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 523.7 / Reg 433.4",
                message=(
                    f"Circuit {eff_spec.circuit_id} uses {chosen.parallel_runs}× parallel "
                    f"{chosen.cable_mm2:g} mm² {eff_spec.conductor_material} runs "
                    f"(Iz={chosen.iz_a:.1f} A, Cg={chosen.effective_cg:.2f}); ensure equal length, "
                    "material, and symmetrical phase arrangement."
                ),
            )
        )
    if eff_spec.insulation_type == "fp_cwz" or eff_spec.fire_resistant_cwz:
        flags.append(
            ReviewFlag(
                code="FIRE_RESISTANT_CWZ_CABLE",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 6387 CWZ / BS 5839-1 / BS 7671 Reg 521.10.202",
                message=(
                    f"Circuit {eff_spec.circuit_id} specified with BS 6387 CWZ fire-resistant "
                    "cable (FP200); install with metallic fire-rated fixings "
                    "to prevent premature collapse."
                ),
            )
        )
    if upsize_reasons:
        if eff_spec.topology == CircuitTopology.RING_FINAL:
            flags.append(
                ReviewFlag(
                    code="RING_LEG_UPSIZED",
                    severity=ReviewSeverity.INFO,
                    category="bs7671",
                    circuit_id=eff_spec.circuit_id,
                    regulation_ref="BS 7671 Reg 433.1.204",
                    message=(
                        f"Ring final {eff_spec.circuit_id} upsized to {chosen.cable_mm2:g} mm² "
                        f"due to: {', '.join(upsize_reasons)} (Iz={chosen.iz_a:.2f} A)."
                    ),
                )
            )
        elif "voltage_drop" in upsize_reasons:
            flags.append(
                ReviewFlag(
                    code="VD_UPSIZED",
                    severity=ReviewSeverity.INFO,
                    category="bs7671",
                    circuit_id=eff_spec.circuit_id,
                    regulation_ref="BS 7671 Appendix 4 Section 6.4",
                    message=(
                        f"Circuit {eff_spec.circuit_id} upsized to {chosen.cable_mm2:g} mm² "
                        f"to satisfy {eff_spec.vd_limit_pct:.1f}% voltage drop limit "
                        f"(ΔV={chosen.vd_pct:.2f}%)."
                    ),
                )
            )

    if not chosen.thermal_pass:
        flags.append(
            ReviewFlag(
                code="THERMAL_CAPACITY_FAIL",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 433.1",
                message=(
                    f"Circuit {eff_spec.circuit_id} fails thermal capacity: "
                    f"Iz={chosen.iz_a:.2f} A < required {required_iz_a:.2f} A "
                    f"({chosen.parallel_runs}×{chosen.cable_mm2:g} mm², "
                    f"Ca={ca}, Cg={cg}, Ci={ci}, Cs={cs}, Ch={ch_harmonic})."
                ),
            )
        )

    if not chosen.vd_pass:
        flags.append(
            ReviewFlag(
                code="VOLTAGE_DROP_FAIL",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Appendix 4 Table 4Ab",
                message=(
                    f"Circuit {eff_spec.circuit_id} exceeds {eff_spec.vd_limit_pct:.1f}% "
                    f"voltage drop limit: ΔV={chosen.vd_pct:.2f}% ({chosen.vd_v:.2f} V)."
                ),
            )
        )

    if earthing_system == EarthingSystem.TT:
        if not eff_spec.rcd_protected or eff_spec.rcd_idn_ma is None:
            flags.append(
                ReviewFlag(
                    code="TT_MISSING_RCD",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    circuit_id=eff_spec.circuit_id,
                    regulation_ref="BS 7671 Reg 411.5.2 / 411.5.3",
                    message=(
                        f"Circuit {eff_spec.circuit_id} on TT earthing lacks mandatory RCD "
                        "protection for earth fault disconnection."
                    ),
                )
            )
        else:
            if resolved_ze_ra > eac_std.earthing.tt_electrode_stability_warning_ohm:
                flags.append(
                    ReviewFlag(
                        code="TT_ELECTRODE_UNSTABLE",
                        severity=ReviewSeverity.WARNING,
                        category="bs7671",
                        circuit_id=eff_spec.circuit_id,
                        regulation_ref="BS 7671 Reg 411.5.3 Note 2",
                        message=(
                            f"TT earth electrode resistance Ra={resolved_ze_ra:.1f} Ω exceeds "
                            f"{eac_std.earthing.tt_electrode_stability_warning_ohm:.0f} Ω "
                            "stability threshold; verify earth rod installation."
                        ),
                    )
                )
            if not chosen.earth_fault_pass and chosen.tt_touch_voltage_v is not None:
                flags.append(
                    ReviewFlag(
                        code="TT_TOUCH_VOLTAGE_EXCEEDED",
                        severity=ReviewSeverity.BLOCKER,
                        category="bs7671",
                        circuit_id=eff_spec.circuit_id,
                        regulation_ref="BS 7671 Reg 411.5.3",
                        message=(
                            f"Circuit {eff_spec.circuit_id} fails TT touch voltage limit: "
                            f"Ra·IΔn = {chosen.tt_touch_voltage_v:.2f} V > "
                            f"{eac_std.earthing.tt_touch_voltage_limit_v:.0f} V."
                        ),
                    )
                )
    elif not chosen.earth_fault_pass:
        flags.append(
            ReviewFlag(
                code="TN_ZS_EXCEEDED",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Table 41.3",
                message=(
                    f"Circuit {eff_spec.circuit_id} fails TN earth fault loop impedance: "
                    f"Zs={chosen.zs_ohm:.3f} Ω > Zs,max={zs_max_ohm:.2f} Ω "
                    f"(Type {curve.value} {breaker_in_a}A)."
                ),
            )
        )

    if not chosen.cpc_adiabatic_pass:
        flags.append(
            ReviewFlag(
                code="CPC_ADIABATIC_FAIL",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 543.1.3",
                message=(
                    f"Circuit {eff_spec.circuit_id} CPC ({chosen.cpc_mm2:g} mm²) fails adiabatic "
                    f"check: minimum required {chosen.cpc_min_mm2:.2f} mm² (I²t={i2t_a2s:.0f} A²s)."
                ),
            )
        )

    if not chosen.live_adiabatic_pass:
        flags.append(
            ReviewFlag(
                code="LIVE_CONDUCTOR_ADIABATIC_FAIL",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 434.5.2",
                message=(
                    f"Circuit {eff_spec.circuit_id} phase conductor ({chosen.cable_mm2:g} mm²) "
                    f"fails short-circuit adiabatic check: min {chosen.cpc_min_mm2:.2f} mm²."
                ),
            )
        )

    if not chosen.instantaneous_trip_pass:
        flags.append(
            ReviewFlag(
                code="MAGNETIC_TRIP_INSUFFICIENT",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Reg 434.5.2 / IEC 60909",
                message=(
                    f"Circuit {eff_spec.circuit_id} far-end minimum short-circuit current "
                    f"Ik1_min={chosen.ik1_min_a:.1f} A (Ipe_min={chosen.ipe_min_a:.1f} A) is "
                    f"below {breaker_in_a}A Type {curve.value} instantaneous magnetic trip "
                    f"threshold ({chosen.mag_max_a:.1f} A); upsize cable or lower breaker curve."
                ),
            )
        )


def solve_circuit(
    spec: CircuitSpec,
    standards: StandardsBundle,
    *,
    earthing_system: EarthingSystem = EarthingSystem.TT,
    ze_or_ra_ohm: float | None = None,
    phase: PhaseAssignment = PhaseAssignment.L1,
    override: CircuitOverride | None = None,
    origin_ik3_ka: float = 6.0,
) -> SolvedCircuit:
    """Deterministically size and verify a final circuit to BS 7671:2018+A2 and Cyprus EAC rules."""
    eff_spec = _apply_circuit_override(spec, override)
    cables_std = standards.cables
    eac_std = standards.eac_rules

    resolved_ze_ra = (
        ze_or_ra_ohm
        if ze_or_ra_ohm is not None
        else eac_std.earthing.default_ze_or_ra_ohm[earthing_system]
    )
    flags: list[ReviewFlag] = []

    ca, base_cg, ci, cs, cg_exceeded = _resolve_derating_factors(
        eff_spec, standards, parallel_runs=eff_spec.parallel_runs
    )
    ch_harmonic, i_neutral_a, neutral_governs = _harmonic_neutral_derating(
        eff_spec.harmonic_3rd_pct,
        is_three_phase=eff_spec.is_three_phase,
        design_current_ib_a=eff_spec.design_current_ib_a,
    )

    if cg_exceeded:
        flags.append(
            ReviewFlag(
                code="GROUPING_EXCEEDS_TABLE_4C1",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                circuit_id=eff_spec.circuit_id,
                regulation_ref="BS 7671 Table 4C1",
                message=(
                    f"Circuit {eff_spec.circuit_id} has {eff_spec.grouping_count} grouped circuits "
                    "(>20); clamped to Cg=0.38. Engineer verification required."
                ),
            )
        )

    breaker_in_a, curve, device_label, zs_max_ohm, i2t_a2s, cap_it_at_70c = (
        _select_protective_device(
            eff_spec,
            standards,
            override=override,
            earthing_system=earthing_system,
            flags=flags,
            origin_ik3_ka=origin_ik3_ka,
        )
    )

    if eff_spec.topology == CircuitTopology.RING_FINAL:
        required_iz_a = max(cables_std.constants.ring_final_min_iz_a, 0.67 * breaker_in_a)
        if breaker_in_a == 32:
            required_iz_a = cables_std.constants.ring_final_min_iz_a
    else:
        required_iz_a = float(breaker_in_a)

    if neutral_governs and i_neutral_a > required_iz_a:
        required_iz_a = i_neutral_a

    chosen, upsize_reasons = _select_cable_candidate(
        eff_spec,
        standards,
        override=override,
        required_iz_a=required_iz_a,
        ca=ca,
        ci=ci,
        cs=cs,
        ch_harmonic=ch_harmonic,
        earthing_system=earthing_system,
        resolved_ze_ra=resolved_ze_ra,
        zs_max_ohm=zs_max_ohm,
        i2t_a2s=i2t_a2s,
        breaker_in_a=breaker_in_a,
        curve=curve,
        origin_ik3_ka=origin_ik3_ka,
        cap_it_at_70c=cap_it_at_70c,
        flags=flags,
    )

    _append_circuit_compliance_flags(
        flags,
        eff_spec=eff_spec,
        chosen=chosen,
        upsize_reasons=upsize_reasons,
        required_iz_a=required_iz_a,
        ca=ca,
        cg=chosen.effective_cg,
        ci=ci,
        cs=cs,
        ch_harmonic=ch_harmonic,
        neutral_governs=neutral_governs,
        i_neutral_a=i_neutral_a,
        earthing_system=earthing_system,
        resolved_ze_ra=resolved_ze_ra,
        standards=standards,
        zs_max_ohm=zs_max_ohm,
        curve=curve,
        breaker_in_a=breaker_in_a,
        i2t_a2s=i2t_a2s,
    )

    earth_fault_method: Literal["TT_RCD", "TN_ZS"] = (
        "TT_RCD" if earthing_system == EarthingSystem.TT else "TN_ZS"
    )
    assigned_phase = (
        PhaseAssignment.THREE_PHASE if eff_spec.is_three_phase else (eff_spec.fixed_phase or phase)
    )
    containment = size_conduit_or_tray(
        chosen.cable_mm2,
        is_three_phase=eff_spec.is_three_phase,
        grouping_count=eff_spec.grouping_count,
        grouping_arrangement=eff_spec.grouping_arrangement,
        installation_method=eff_spec.installation_method,
        insulation_type=eff_spec.insulation_type,
        parallel_runs=chosen.parallel_runs,
    )

    material = eff_spec.conductor_material
    eff_path_m = (
        eff_spec.electrical_path_length_m
        if eff_spec.electrical_path_length_m is not None
        else (
            eff_spec.length_m / 4.0
            if eff_spec.topology == CircuitTopology.RING_FINAL
            else eff_spec.length_m
        )
    )
    ik1_min_a = chosen.ik1_min_a
    ipe_min_a = chosen.ipe_min_a
    mag_max_a = chosen.mag_max_a
    inst_pass = chosen.instantaneous_trip_pass
    fault_z_mohm = (
        round((0.95 * eac_std.system_nominal.u0_v * 1000.0) / max(ik1_min_a, 1.0), 1)
        if ik1_min_a > 0
        else None
    )
    vendor_ref = lookup_vendor_catalog_ref(
        breaker_in_a=breaker_in_a,
        curve=curve,
        rcd_protected=eff_spec.rcd_protected,
        rcd_idn_ma=eff_spec.rcd_idn_ma,
        is_three_phase=eff_spec.is_three_phase,
    )
    cable_label = format_cable_spec_label(
        chosen.cable_mm2,
        chosen.cpc_mm2,
        material=material,
        insulation_type=eff_spec.insulation_type,
        parallel_runs=chosen.parallel_runs,
        is_three_phase=eff_spec.is_three_phase,
    )

    return SolvedCircuit(
        spec=eff_spec,
        phase=assigned_phase,
        breaker_in_a=breaker_in_a,
        breaker_curve=curve,
        device_label=device_label,
        vendor_catalog_ref=vendor_ref,
        cable_mm2=chosen.cable_mm2,
        cpc_mm2=chosen.cpc_mm2,
        conductor_material=material,
        insulation_type=eff_spec.insulation_type,
        parallel_runs=chosen.parallel_runs,
        cable_spec_label=cable_label,
        electrical_path_length_m=round(eff_path_m, 2),
        worst_case_node_id=eff_spec.worst_case_node_id,
        ca=round(ca, 4),
        cg=round(chosen.effective_cg, 4),
        ci=round(ci, 4),
        cs=round(cs, 4),
        ch_harmonic=round(ch_harmonic, 3),
        neutral_sizing_governing=neutral_governs,
        effective_derating=round(chosen.effective_derating, 4),
        it_tabulated_a=round(chosen.it_a, 2),
        iz_derated_a=round(chosen.iz_a, 2),
        required_iz_a=round(required_iz_a, 2),
        thermal_pass=chosen.thermal_pass,
        mv_per_a_per_m=round(chosen.mv_per_a_per_m, 3),
        voltage_drop_v=round(chosen.vd_v, 3),
        voltage_drop_pct=round(chosen.vd_pct, 3),
        voltage_drop_pass=chosen.vd_pass,
        starting_vd_pct=(
            round(chosen.starting_vd_pct, 2) if chosen.starting_vd_pct is not None else None
        ),
        starting_vd_pass=chosen.starting_vd_pass,
        r1_plus_r2_ohm=round(chosen.r1_plus_r2_ohm, 4),
        zs_ohm=round(chosen.zs_ohm, 4),
        zs_max_ohm=round(zs_max_ohm, 3),
        earth_fault_pass=chosen.earth_fault_pass,
        earth_fault_method=earth_fault_method,
        tt_touch_voltage_v=(
            round(chosen.tt_touch_voltage_v, 3) if chosen.tt_touch_voltage_v is not None else None
        ),
        adiabatic_i2t_a2s=round(i2t_a2s, 1),
        cpc_min_mm2=round(chosen.cpc_min_mm2, 3),
        cpc_adiabatic_pass=chosen.cpc_adiabatic_pass,
        live_adiabatic_pass=chosen.live_adiabatic_pass,
        ik1_min_a=ik1_min_a,
        ipe_min_a=ipe_min_a,
        fault_z_mohm=fault_z_mohm,
        magnetic_trip_max_a=mag_max_a,
        instantaneous_trip_pass=inst_pass,
        recommended_containment=containment,
        overall_pass=chosen.all_pass,
        upsize_reasons=upsize_reasons,
        flags=flags,
    )
