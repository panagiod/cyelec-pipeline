"""Unit tests for deterministic BS 7671 cable sizing, ring finals, ΔV, TT RCD, TN Zs, and CPC."""

from __future__ import annotations

import pytest

from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitOverride,
    CircuitSpec,
    CircuitTopology,
    EarthingSystem,
    ReviewSeverity,
)
from cyelec.solver.bs7671 import solve_circuit
from cyelec.standards_loader import load_standards


def test_cyprus_40c_ungrouped_ring_final_passes_on_2_5mm2() -> None:
    """At 40°C Method B ungrouped (Ca=0.87, Cg=1.0), 2.5 mm² Iz = 24 * 0.87 = 20.88 A >= 20 A."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C3",
        description="Socket Ring Final - General",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=4600.0,
        diversity_factor=0.85,
        diversified_load_w=3910.0,
        power_factor=0.95,
        design_current_ib_a=17.89,
        length_m=48.0,
        installation_method="B",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=32,
        min_cable_mm2=2.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=80.0)

    assert solved.breaker_in_a == 32
    assert solved.cable_mm2 == pytest.approx(2.5)
    assert solved.ca == pytest.approx(0.87)
    assert solved.cg == pytest.approx(1.0)
    assert solved.iz_derated_a == pytest.approx(20.88, abs=0.01)
    assert solved.required_iz_a == pytest.approx(20.0)
    assert solved.thermal_pass is True
    # Ring midpoint L/4 voltage drop: 18 * 17.89 * (48 / 4) / 1000 = 3.864 V
    assert solved.voltage_drop_v == pytest.approx(3.864, abs=0.01)
    assert solved.voltage_drop_pass is True
    assert solved.overall_pass is True
    assert solved.upsize_reasons == []


def test_cyprus_40c_grouped_ring_final_upsizes_to_4mm2() -> None:
    """At 40°C Method B grouped (N=2, Cg=0.80), 2.5 mm² Iz=16.70 A < 20 A -> upsizes to 4.0 mm²."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C3",
        description="Socket Ring Final - Kitchen (Grouped)",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=6000.0,
        diversity_factor=0.85,
        diversified_load_w=5100.0,
        power_factor=0.95,
        design_current_ib_a=23.34,
        length_m=44.0,
        installation_method="B",
        ambient_temp_c=40,
        grouping_count=2,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=32,
        min_cable_mm2=2.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=80.0)

    assert solved.cable_mm2 == pytest.approx(4.0)
    assert solved.iz_derated_a == pytest.approx(32.0 * 0.87 * 0.80, abs=0.02)
    assert solved.thermal_pass is True
    assert solved.overall_pass is True
    assert "thermal" in solved.upsize_reasons
    assert any(f.code == "RING_LEG_UPSIZED" for f in solved.flags)


def test_lighting_3pct_voltage_drop_forces_upsize() -> None:
    """Long 1.5 mm² lighting circuit exceeding 3.0% ΔV deterministically upsizes to 2.5 mm²."""
    standards = load_standards()
    # Ib = 5.0 A, L = 55 m -> on 1.5 mm²: 29 * 5 * 55 / 1000 = 7.975 V = 3.47% (> 3.0%)
    # On 2.5 mm²: 18 * 5 * 55 / 1000 = 4.95 V = 2.15% (<= 3.0%)
    spec = CircuitSpec(
        circuit_id="C1",
        description="Lighting - Long Corridor & Garden",
        category=CircuitCategory.LIGHTING,
        topology=CircuitTopology.RADIAL,
        connected_load_w=1650.0,
        diversity_factor=0.66,
        diversified_load_w=1089.0,
        power_factor=0.95,
        design_current_ib_a=5.0,
        length_m=55.0,
        installation_method="B",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=6,
        min_cable_mm2=1.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=3.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)

    assert solved.cable_mm2 == pytest.approx(2.5)
    assert solved.voltage_drop_pct == pytest.approx(2.152, abs=0.01)
    assert solved.voltage_drop_pass is True
    assert "voltage_drop" in solved.upsize_reasons
    assert any(f.code == "VD_UPSIZED" for f in solved.flags)


def test_tt_missing_rcd_emits_blocker() -> None:
    """TT earthing without RCD protection must fail earth fault check with BLOCKER flag."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C9",
        description="Unprotected Radial on TT",
        category=CircuitCategory.APPLIANCE,
        topology=CircuitTopology.RADIAL,
        connected_load_w=2200.0,
        diversity_factor=1.0,
        diversified_load_w=2200.0,
        power_factor=0.95,
        design_current_ib_a=10.07,
        length_m=15.0,
        ambient_temp_c=40,
        rcd_protected=False,
        rcd_idn_ma=None,
        vd_limit_pct=5.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=80.0)

    assert solved.earth_fault_method == "TT_RCD"
    assert solved.earth_fault_pass is False
    assert solved.overall_pass is False
    blockers = [f for f in solved.flags if f.code == "TT_MISSING_RCD"]
    assert len(blockers) == 1
    assert blockers[0].severity == ReviewSeverity.BLOCKER


def test_tt_electrode_stability_warning_and_touch_voltage_blocker() -> None:
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C10",
        description="Water Heater",
        category=CircuitCategory.WATER_HEATER,
        topology=CircuitTopology.RADIAL,
        connected_load_w=3000.0,
        diversity_factor=1.0,
        diversified_load_w=3000.0,
        power_factor=1.0,
        design_current_ib_a=13.04,
        length_m=15.0,
        ambient_temp_c=40,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    # Ra = 250 Ω > 200 Ω warning, but touch voltage ~ 7.5 V <= 50 V -> PASS with WARNING
    warn_res = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=250.0)
    assert warn_res.earth_fault_pass is True
    assert any(
        f.code == "TT_ELECTRODE_UNSTABLE" and f.severity == ReviewSeverity.WARNING
        for f in warn_res.flags
    )

    # Ra = 1800 Ω * 0.03 A = 54 V > 50 V -> BLOCKER
    fail_res = solve_circuit(
        spec, standards, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=1800.0
    )
    assert fail_res.earth_fault_pass is False
    assert any(
        f.code == "TT_TOUCH_VOLTAGE_EXCEEDED" and f.severity == ReviewSeverity.BLOCKER
        for f in fail_res.flags
    )


def test_tn_s_zs_verification_and_upsizing() -> None:
    """TN-S checks Zs <= Table 41.3 Zs_max and upsizes cable when Zs exceeds limit."""
    standards = load_standards()
    # Type C 16A has Zs_max = 1.37 Ω. With Ze = 0.80 Ω, allowed R1+R2 = 0.57 Ω.
    # For 2.5/2.5 mm² at 35 m: R1+R2 = (7.41+7.41)*35/1000 * 1.20 = 0.622 Ω -> Zs = 1.422 Ω > 1.37 Ω
    # Upsized to 4.0/4.0 mm²: R1+R2 = (4.61+4.61)*35/1000 * 1.20 = 0.387 Ω -> Zs = 1.187 Ω <= 1.37 Ω
    spec = CircuitSpec(
        circuit_id="C5",
        description="Split A/C - Remote Room",
        category=CircuitCategory.SPLIT_AC,
        topology=CircuitTopology.RADIAL,
        connected_load_w=2000.0,
        diversity_factor=0.85,
        diversified_load_w=1700.0,
        power_factor=0.90,
        design_current_ib_a=8.21,
        length_m=35.0,
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.C,
        min_breaker_in_a=16,
        min_cable_mm2=2.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TN_S, ze_or_ra_ohm=0.80)

    assert solved.earth_fault_method == "TN_ZS"
    assert solved.cable_mm2 == pytest.approx(4.0)
    assert solved.zs_max_ohm == pytest.approx(1.37)
    assert solved.zs_ohm <= solved.zs_max_ohm
    assert solved.earth_fault_pass is True
    assert "zs_impedance" in solved.upsize_reasons


def test_adiabatic_cpc_check_flags_undersized_override() -> None:
    """Reg 543.1.3: 63A Type C (I²t=78,000, k=115 -> Smin=2.43 mm²) fails with 1.5 mm² CPC."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C14",
        description="Submain Radial",
        category=CircuitCategory.OTHER,
        topology=CircuitTopology.RADIAL,
        connected_load_w=12000.0,
        diversity_factor=1.0,
        diversified_load_w=12000.0,
        power_factor=0.95,
        design_current_ib_a=54.92,
        length_m=10.0,
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.C,
        min_breaker_in_a=63,
        min_cable_mm2=16.0,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    override = CircuitOverride(circuit_id="C14", cable_mm2=16.0, cpc_mm2=1.5)
    solved = solve_circuit(
        spec,
        standards,
        earthing_system=EarthingSystem.TT,
        override=override,
    )

    assert solved.cpc_min_mm2 == pytest.approx(2.429, abs=0.01)
    assert solved.cpc_adiabatic_pass is False
    assert solved.overall_pass is False
    assert any(
        f.code == "CPC_ADIABATIC_FAIL" and f.severity == ReviewSeverity.BLOCKER
        for f in solved.flags
    )


def test_method_a_insulated_wall_upsizes_vs_method_b() -> None:
    """Method A (conduit in insulated wall) has lower It than Method B, forcing 4.0 mm²."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C15",
        description="Socket Ring Final - Insulated Timber/Drywall (Method A)",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=4600.0,
        diversity_factor=0.85,
        diversified_load_w=3910.0,
        power_factor=0.95,
        design_current_ib_a=17.89,
        length_m=40.0,
        installation_method="A",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=32,
        min_cable_mm2=2.5,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)
    # 2.5mm² Method A It=19.5A * 0.87 = 16.97A < 20A -> upsizes to 4.0mm² (26 * 0.87 = 22.62A)
    assert solved.cable_mm2 == pytest.approx(4.0)
    assert solved.iz_derated_a == pytest.approx(26.0 * 0.87, abs=0.02)
    assert solved.overall_pass is True


def test_method_d_buried_swa_cyprus_soil_cs_and_hdpe_duct() -> None:
    """Method D uses Table 4B2 ground Ca (25°C -> 0.96) & Table 4B3 dry soil Cs (3.0 -> 0.90)."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C16",
        description="Buried Garden / Pool Feeder (Method D)",
        category=CircuitCategory.POOL,
        topology=CircuitTopology.RADIAL,
        connected_load_w=28000.0,
        diversity_factor=1.0,
        diversified_load_w=28000.0,
        power_factor=0.9,
        design_current_ib_a=44.9,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=30.0,
        installation_method="D",
        insulation_type="xlpe_90c",
        soil_thermal_resistivity_k_m_w=3.0,
        ground_temp_c=25,
        preferred_curve=BreakerCurve.C,
        min_breaker_in_a=50,
        min_cable_mm2=6.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)
    assert solved.ca == pytest.approx(0.96, abs=0.005)
    assert solved.cs == pytest.approx(0.90, abs=0.005)
    assert "HDPE Duct" in solved.recommended_containment
    assert solved.overall_pass is True
    # Verify drier soil (Cs=0.90) requires >= size than moist soil (Cs=1.10)
    moist = solve_circuit(
        spec.model_copy(update={"soil_thermal_resistivity_k_m_w": 1.5}),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    assert moist.cs == pytest.approx(1.10, abs=0.005)
    assert solved.cable_mm2 >= moist.cable_mm2


def test_methods_e_and_f_cable_tray_and_ladder_higher_ampacity() -> None:
    """Methods E/F on perforated tray/ladder yield higher It and tray/ladder containment."""
    standards = load_standards()
    base = CircuitSpec(
        circuit_id="C17",
        description="3P Plant Feeder on Cable Tray",
        category=CircuitCategory.HVAC_3P,
        topology=CircuitTopology.RADIAL,
        connected_load_w=45000.0,
        diversity_factor=1.0,
        diversified_load_w=45000.0,
        power_factor=0.9,
        design_current_ib_a=72.2,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=20.0,
        installation_method="E",
        insulation_type="xlpe_90c",
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.MCCB,
        min_breaker_in_a=80,
        min_cable_mm2=10.0,
    )
    solved_e = solve_circuit(base, standards, earthing_system=EarthingSystem.TT)
    solved_f = solve_circuit(
        base.model_copy(update={"installation_method": "F"}),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    solved_b = solve_circuit(
        base.model_copy(update={"installation_method": "B"}),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    assert solved_e.overall_pass is True
    assert solved_f.overall_pass is True
    assert solved_e.cable_mm2 <= solved_b.cable_mm2
    assert any(
        tag in solved_e.recommended_containment for tag in ("Cable Tray", "Cable Ladder")
    )


def test_aluminium_xlpe_swa_enforces_16mm2_floor_and_k94_adiabatic() -> None:
    """BS 7671 Table 52.3 enforces >=16 mm² Al, uses k=94 XLPE, and formats Al XLPE/SWA."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C18",
        description="Main Aluminium Underground Feeder",
        category=CircuitCategory.OTHER,
        topology=CircuitTopology.RADIAL,
        connected_load_w=80000.0,
        diversity_factor=1.0,
        diversified_load_w=80000.0,
        power_factor=0.92,
        design_current_ib_a=125.5,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=45.0,
        installation_method="D",
        insulation_type="xlpe_90c",
        conductor_material="aluminium",
        ground_temp_c=25,
        soil_thermal_resistivity_k_m_w=2.5,
        preferred_curve=BreakerCurve.MCCB,
        min_breaker_in_a=160,
        min_cable_mm2=10.0,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)
    assert solved.conductor_material == "aluminium"
    assert solved.cable_mm2 >= 16.0
    assert "Al XLPE/SWA" in solved.cable_spec_label
    assert solved.overall_pass is True
    # Copper comparison: Al must pick >= copper CSA due to lower conductivity
    cu_solved = solve_circuit(
        spec.model_copy(update={"conductor_material": "copper"}),
        standards,
        earthing_system=EarthingSystem.TT,
    )
    assert solved.cable_mm2 >= cu_solved.cable_mm2


def test_bs6387_fp200_cwz_fire_resistant_circuit() -> None:
    """BS 6387 CWZ fire-resistant cable sets flag, label, and metal fire-rated clips."""
    standards = load_standards()
    spec = CircuitSpec(
        circuit_id="C19",
        description="Fire Alarm Panel & Detection Loop",
        category=CircuitCategory.FIRE_ALARM,
        topology=CircuitTopology.RADIAL,
        connected_load_w=350.0,
        diversity_factor=1.0,
        diversified_load_w=350.0,
        power_factor=0.95,
        design_current_ib_a=1.6,
        length_m=28.0,
        installation_method="C",
        insulation_type="fp_cwz",
        fire_resistant_cwz=True,
        ambient_temp_c=40,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=6,
        min_cable_mm2=1.5,
    )
    solved = solve_circuit(spec, standards, earthing_system=EarthingSystem.TT)
    assert solved.insulation_type == "fp_cwz"
    assert "FP200 CWZ" in solved.cable_spec_label
    assert "Metal Fire-Rated Clips" in solved.recommended_containment
    assert any(f.code == "FIRE_RESISTANT_CWZ_CABLE" for f in solved.flags)
    assert solved.overall_pass is True


def test_parallel_conductors_auto_selected_for_high_current_submain() -> None:
    """A 400A 3P sub-main in Cyprus 40°C Method B automatically scales to parallel XLPE feeders."""
    from cyelec.models.building import Point2D, SubBoardSpec
    from cyelec.solver.submain import solve_submain

    standards = load_standards()
    heavy_spec = CircuitSpec(
        circuit_id="C1",
        board_id="DB-PLANT",
        description="Central Chiller Plant",
        category=CircuitCategory.HVAC_3P,
        topology=CircuitTopology.RADIAL,
        connected_load_w=230000.0,
        diversity_factor=1.0,
        diversified_load_w=230000.0,
        power_factor=0.92,
        design_current_ib_a=360.9,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=25.0,
        installation_method="E",
        insulation_type="xlpe_90c",
        preferred_curve=BreakerCurve.MCCB,
        min_breaker_in_a=400,
        min_cable_mm2=50.0,
    )
    sb = SubBoardSpec(
        board_id="DB-PLANT",
        floor="GF",
        parent_board_id="MDB",
        location_mm=Point2D(x_mm=1000.0, y_mm=1000.0),
        submain_length_m=35.0,
        is_three_phase=True,
        installation_method="B",
        conductor_material="aluminium",
        ambient_temp_c=40,
    )
    sm = solve_submain(sb, [heavy_spec], standards, earthing_system=EarthingSystem.TT)
    assert sm.breaker_in_a == 400
    assert sm.parallel_runs >= 2
    assert sm.conductor_material == "aluminium"
    assert sm.thermal_pass is True
    assert sm.overall_pass is True
    assert f"{sm.parallel_runs}×(" in sm.cable_spec_label
    assert any(f.code == "SUBMAIN_PARALLEL_FEEDERS" for f in sm.flags)

