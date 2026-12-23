"""Unit & integration tests for Issue #3 engineering depth:
- IEC 60909 complex impedance (R + jX) fault propagation
- Published vendor selectivity matrices (BS 88-2 gG, ComPacT NSX / Hager h3+, Acti9/Hager MCB)
- Motor-starting voltage drop (DOL / soft-start / VVVF / VFD <= 10%)
- BS 7671 Appendix 4 Sec. 5.5 Table 4F3A 3rd-harmonic neutral derating
- MV/LV 11kV/0.415kV Substation Transformer & Standby Diesel Generator + 4P ATS
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitOverride,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    EarthingSystem,
    ReviewSeverity,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.calc_report import render_calc_report_md
from cyelec.render.sld import render_sld_svg
from cyelec.solver.bs7671 import solve_circuit
from cyelec.solver.fault_selectivity import (
    compute_circuit_fault_currents,
    load_vendor_selectivity,
)
from cyelec.standards_loader import load_standards
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


def test_complex_impedance_rx_fault_calculation_accounts_for_reactance() -> None:
    """Large feeder (150 mm² Cu, r20=0.124, x=0.074 mΩ/m) shows measurable reactance effect."""
    ik1_with_x, _, _, _ = compute_circuit_fault_currents(
        u0_v=230.0,
        ze_or_ra_ohm=0.25,
        earthing_system=EarthingSystem.TN_S,
        r1_mohm_m=0.124,
        r2_mohm_m=0.268,
        effective_length_m=80.0,
        temp_mult=1.28,
        breaker_in_a=250,
        curve=BreakerCurve.MCCB,
        origin_ik3_ka=15.0,
        x1_mohm_m=0.074,
    )
    ik1_pure_r, _, _, _ = compute_circuit_fault_currents(
        u0_v=230.0,
        ze_or_ra_ohm=0.25,
        earthing_system=EarthingSystem.TN_S,
        r1_mohm_m=0.124,
        r2_mohm_m=0.268,
        effective_length_m=80.0,
        temp_mult=1.28,
        breaker_in_a=250,
        curve=BreakerCurve.MCCB,
        origin_ik3_ka=15.0,
        x1_mohm_m=0.0,
    )
    assert ik1_with_x < ik1_pure_r
    assert ik1_with_x > 4000.0  # Realistic ~4.7-5.5 kA at 80 m of 150 mm² Cu from 15 kA bus


def test_vendor_selectivity_tables_published_values() -> None:
    """Vendor tables return published BS 88-2 gG, ComPacT/h3+ MCCB, and MCB-to-MCB limits."""
    tables = load_vendor_selectivity()
    assert tables.standards_version.startswith("CYELEC-VENDOR-SELECTIVITY")
    # 100A BS 88-2 gG fuse vs 32A RCBO -> total selectivity 10.0 kA
    assert tables.lookup_bs88_to_mcb_ka(100, 32) == pytest.approx(10.0)
    # 63A BS 88-2 gG fuse vs 32A RCBO -> 3.2 kA
    assert tables.lookup_bs88_to_mcb_ka(63, 32) == pytest.approx(3.2)
    # 160A MCCB vs 63A RCBO -> 6.0 kA; vs 32A -> 15.0 kA
    assert tables.lookup_mccb_to_mcb_ka(160, 63) == pytest.approx(6.0)
    assert tables.lookup_mccb_to_mcb_ka(160, 32) == pytest.approx(15.0)
    # 63A MCB vs 32A MCB -> realistic energy-limited 1.2 kA (not inflated)
    assert tables.lookup_mcb_to_mcb_ka(63, 32) == pytest.approx(1.2)


def test_motor_starting_vd_auto_upsizes_dol_and_passes_vfd() -> None:
    """DOL (6×) starting ΔV > 10% forces upsize; switching to VFD (1.5×) keeps smaller cable."""
    standards = load_standards()
    # 3P 11 kW pump motor, Ib ≈ 18.7A, L=45m, Method C (4mm² Iz=32*0.87=27.8A >= 25A):
    # Running ΔV on 4mm² = 9.5*18.7*45/1000/400 = 2.00%
    # Under DOL (6×): 2.00% * 6 = 12.0% > 10% -> upsizes to 6mm² (1.35% * 6 = 8.1% <= 10%)!
    spec = CircuitSpec(
        circuit_id="M1",
        description="3P Fire Booster Pump Motor (DOL)",
        category=CircuitCategory.WATER_PUMP,
        topology=CircuitTopology.RADIAL,
        connected_load_w=11000.0,
        diversity_factor=1.0,
        diversified_load_w=11000.0,
        power_factor=0.85,
        design_current_ib_a=18.68,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=45.0,
        installation_method="C",
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.D,
        min_breaker_in_a=25,
        min_cable_mm2=4.0,
        motor_starting_mode="dol",
    )
    dol = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)
    assert dol.cable_mm2 >= 6.0
    assert dol.starting_vd_pct is not None
    assert dol.starting_vd_pct <= 10.0
    assert dol.starting_vd_pass is True
    assert "motor_starting_vd" in dol.upsize_reasons
    assert any(f.code == "MOTOR_STARTING_VD_UPSIZED" for f in dol.flags)

    # Same motor with VFD inverter (1.5× soft start -> Curve C 25A, I_mag=250A <= Ik1_min):
    # 4mm² stays compliant on both magnetic trip and starting ΔV (3.0%)!
    vfd = solve_circuit(
        spec.model_copy(
            update={"motor_starting_mode": "vfd_inverter", "preferred_curve": BreakerCurve.C}
        ),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    assert vfd.cable_mm2 == pytest.approx(4.0)
    assert vfd.starting_vd_pct is not None and vfd.starting_vd_pct < 5.0

    # Forced undersized override under DOL emits MOTOR_STARTING_VD_EXCEEDED BLOCKER
    forced = solve_circuit(
        spec,
        standards,
        earthing_system=EarthingSystem.TT,
        override=CircuitOverride(circuit_id="M1", cable_mm2=4.0),
    )
    assert forced.starting_vd_pass is False
    assert forced.overall_pass is False
    assert any(
        f.code == "MOTOR_STARTING_VD_EXCEEDED" and f.severity == ReviewSeverity.BLOCKER
        for f in forced.flags
    )


def test_bs7671_table_4f3a_third_harmonic_neutral_derating() -> None:
    """BS 7671 App. 4 Sec. 5.5: 25% h3 applies Ch=0.86; 40% h3 makes neutral current govern."""
    standards = load_standards()
    base = CircuitSpec(
        circuit_id="UPS1",
        description="3P Data Centre UPS / LED Driver Feeder",
        category=CircuitCategory.UPS_SERVER,
        topology=CircuitTopology.RADIAL,
        connected_load_w=24000.0,
        diversity_factor=1.0,
        diversified_load_w=24000.0,
        power_factor=0.90,
        design_current_ib_a=38.5,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=18.0,
        installation_method="C",
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.C,
        min_breaker_in_a=40,
        min_cable_mm2=6.0,
        harmonic_3rd_pct=0.0,
    )
    clean = solve_circuit(base, standards, earthing_system=EarthingSystem.TT)
    h25 = solve_circuit(
        base.model_copy(update={"harmonic_3rd_pct": 25.0}),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    h40 = solve_circuit(
        base.model_copy(update={"harmonic_3rd_pct": 40.0}),
        standards,
        earthing_system=EarthingSystem.TT,
    )

    assert clean.ch_harmonic == pytest.approx(1.0)
    assert clean.neutral_sizing_governing is False

    assert h25.ch_harmonic == pytest.approx(0.86)
    assert h25.neutral_sizing_governing is False
    assert any(f.code == "HARMONIC_NEUTRAL_DERATING" for f in h25.flags)

    # At 40% 3rd harmonic: In = 3 * 0.40 * 38.5 = 46.2 A > 40 A breaker -> neutral governs!
    assert h40.ch_harmonic == pytest.approx(0.86)
    assert h40.neutral_sizing_governing is True
    assert h40.required_iz_a == pytest.approx(3.0 * 0.40 * 38.5, abs=0.1)
    assert h40.cable_mm2 >= h25.cable_mm2
    assert h40.overall_pass is True


def test_mv_lv_transformer_and_standby_generator_ats_pipeline_integration(tmp_path: Path) -> None:
    """Commercial office with 400 kVA MV/LV transformer & 200 kVA standby generator + 4P ATS."""
    dxf_path = tmp_path / "office_tx_gen.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE, out_dxf=dxf_path)

    overrides = DesignOverrides(
        mv_lv_transformer_kva=400,
        standby_generator_kva=200.0,
    )
    res = run_phase2_pipeline(dxf_path, overrides=overrides).design
    ps = res.power_source_design
    assert ps is not None
    assert ps.has_mv_lv_transformer is True
    assert ps.transformer_kva == 400
    assert ps.transformer_uk_pct == pytest.approx(4.0)
    assert ps.transformer_ir_a == pytest.approx(400_000.0 / (math.sqrt(3.0) * 415.0), abs=1.0)
    assert ps.transformer_ik3_ka is not None and ps.transformer_ik3_ka > 10.0

    assert ps.has_standby_generator is True
    assert ps.generator_kva == pytest.approx(200.0)
    assert ps.ats_rating_a is not None and ps.ats_rating_a >= 315
    assert "4P Motorized Interlocked ATS" in ps.ats_spec
    assert ps.generator_ik3_ka is not None and ps.generator_ik3_ka > 1.5

    # Verify selectivity analysis uses complex impedance & real vendor table version
    sel = res.selectivity_analysis
    assert sel is not None
    assert sel.vendor_table_version.startswith("CYELEC-VENDOR-SELECTIVITY")
    assert all(b.z_total_mohm is not None and b.z_total_mohm > 0 for b in sel.boards)
    assert all(b.r_x_ratio is not None and b.r_x_ratio > 0 for b in sel.boards)

    # Verify SLD, Calc Report, and BOQ include transformer & standby generator + ATS
    sld_svg = render_sld_svg(res)
    assert "MV/LV &amp; STANDBY POWER" in sld_svg
    assert "400kVA" in sld_svg
    assert "200kVA" in sld_svg

    md = render_calc_report_md(res)
    assert "3c. MV/LV Substation Transformer & Standby Generator + 4P ATS" in md
    assert res.boq is not None
    descs = " | ".join(it.description_en for it in res.boq.items)
    assert "Substation Transformer (400 kVA" in descs
    assert "Standby Sound-Attenuated Diesel Generator Set (200 kVA" in descs
    assert "Automatic Transfer Switch" in descs
