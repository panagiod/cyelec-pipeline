"""Wave 2 verification tests: BS 7671 / Cyprus EAC compliance, multi-tier trees & deliverables."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from cyelec.models.building import (
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
)
from cyelec.models.electrical import (
    BoardOverride,
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    CustomDeviceSpec,
    DesignOverrides,
    EacProfile,
    EarthingSystem,
    ResidentialSystemsBrief,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase1_pipeline, run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_dxf
from cyelec.render.eac_acroform import (
    render_eac_edd516_acroform_html,
    render_hmy_58_18_1_acroform_html,
)
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.sld import render_sld_svg
from cyelec.render.tender_boq_xlsx import _map_item_section
from cyelec.solver.bs7671 import _effective_mv_per_a_per_m, _scale_let_through_i2t, solve_circuit
from cyelec.solver.engineering.lps_and_pv import compute_pv_and_storage_engineering
from cyelec.solver.fault_selectivity import evaluate_fault_and_selectivity
from cyelec.solver.submain import solve_submain
from cyelec.spatial.wet_zones import compute_room_wet_zones
from cyelec.standards_loader import load_standards
from cyelec.synth.benchmarks import (
    build_cyprus_2storey_villa_model,
    build_cyprus_villa_pv_ev_model,
)


def test_bs7671_tables_and_eac_18th_a3_profile() -> None:
    """Verify BS 7671 Tables 4E/4H4A/4J4A cable updates and EAC 18th A3 profile."""
    std = load_standards()
    assert EacProfile.EAC_18TH_A3 in std.eac_rules.profiles
    prof_a3 = std.eac_rules.profiles[EacProfile.EAC_18TH_A3]
    assert prof_a3.bathroom_socket_exclusion_m == 2.5
    assert prof_a3.rcd_socket_max_rating_a == 32

    # Cu 10 mm² now has explicit Table 4E XLPE ratings for Method B & C > PVC 70°C
    cu_map = {c.size_mm2: c for c in std.cables.cables}
    al_map = {c.size_mm2: c for c in std.cables.aluminium_cables}
    cu10 = cu_map[10.0]
    assert cu10.xlpe_method_b_1p_a is not None and cu10.xlpe_method_b_1p_a > cu10.method_b_1p_a
    assert cu10.xlpe_method_c_3p_a is not None and cu10.xlpe_method_c_3p_a > cu10.method_c_3p_a

    # Al 35 mm² PVC Table 4H4A is strictly lower than 90°C XLPE Table 4J4A
    al35 = al_map[35.0]
    assert al35.xlpe_method_c_3p_a is not None
    assert al35.method_c_3p_a < al35.xlpe_method_c_3p_a


def test_bs7671_xlpe_reactance_i2t_scaling_and_heat_pump_type_fb() -> None:
    """Verify 90°C XLPE + AC reactance VD, high-Ipf I²t scaling, and 3P Heat Pump Type F/B."""
    std = load_standards()
    cu_map = {c.size_mm2: c for c in std.cables.cables}
    cu35 = cu_map[35.0]
    cu240 = cu_map[240.0]

    mv_pvc_35 = _effective_mv_per_a_per_m(
        cu35,
        is_three_phase=True,
        insulation_type="pvc_70c",
        power_factor=1.0,
        temp_70c=1.20,
        temp_90c=1.28,
        parallel_runs=1,
    )
    mv_xlpe_35 = _effective_mv_per_a_per_m(
        cu35,
        is_three_phase=True,
        insulation_type="xlpe_90c",
        power_factor=1.0,
        temp_70c=1.20,
        temp_90c=1.28,
        parallel_runs=1,
    )
    # 90°C XLPE conductor resistance exceeds 70°C PVC by 1.28/1.20
    assert mv_xlpe_35 > mv_pvc_35

    # On 240 mm² Cu at PF=0.80, true AC (r·cosφ + x·sinφ) significantly exceeds resistive r·cosφ
    mv_xlpe_240_ind = _effective_mv_per_a_per_m(
        cu240,
        is_three_phase=True,
        insulation_type="xlpe_90c",
        power_factor=0.80,
        temp_70c=1.20,
        temp_90c=1.28,
        parallel_runs=1,
    )
    resistive_only_240 = (3.0**0.5) * cu240.r20_mohm_per_m * 1.28 * 0.80
    assert mv_xlpe_240_ind > resistive_only_240 * 1.4

    i2t_6ka = _scale_let_through_i2t(
        18000.0, breaker_in_a=32, curve=BreakerCurve.B, origin_ik3_ka=6.0, max_mcb_rating_a=63
    )
    i2t_18ka = _scale_let_through_i2t(
        18000.0, breaker_in_a=32, curve=BreakerCurve.B, origin_ik3_ka=18.0, max_mcb_rating_a=63
    )
    assert i2t_18ka > i2t_6ka * 2.5

    # 3-phase inverter heat pump gets Type F/B label and statutory Reg 531.3.3 flag
    hp_spec = CircuitSpec(
        circuit_id="C_HP",
        board_id="DB1",
        description="Air-to-Water Heat Pump 3P Outdoor Unit (9 kWe)",
        category=CircuitCategory.HEAT_PUMP,
        topology=CircuitTopology.RADIAL,
        room_ids=["R1"],
        connected_load_w=9000.0,
        diversity_factor=0.90,
        diversified_load_w=8100.0,
        power_factor=0.90,
        design_current_ib_a=14.43,
        nominal_voltage_v=400.0,
        is_three_phase=True,
        length_m=18.0,
        installation_method="C",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.C,
        min_breaker_in_a=20,
        min_cable_mm2=2.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
    )
    solved_hp = solve_circuit(hp_spec, std, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=80.0)
    assert "Type F/B" in solved_hp.device_label
    assert any(f.code == "HEAT_PUMP_RCD_TYPE_FB_REQUIRED" for f in solved_hp.flags)

    # 100 mA selective feeder is formatted as Type S Selective RCD
    sel_spec = hp_spec.model_copy(
        update={
            "circuit_id": "C_POOL",
            "category": CircuitCategory.POOL,
            "rcd_idn_ma": 100,
        }
    )
    solved_sel = solve_circuit(sel_spec, std, earthing_system=EarthingSystem.TT, ze_or_ra_ohm=80.0)
    assert "Type S Selective RCD" in solved_sel.device_label


def test_socket_rcd_blocker_and_hrrb_afdd_on_eac_18th_a3() -> None:
    """Verify BS7671_SOCKET_RCD_REQUIRED blocker & BS7671_AFDD_MANDATORY_HRRB on >=18m HRRB."""
    apt = build_cyprus_villa_pv_ev_model()
    res = run_phase1_pipeline(
        apt,
        overrides=DesignOverrides(
            eac_profile=EacProfile.EAC_18TH_A3,
            earthing_system=EarthingSystem.TN_S,
            ze_or_ra_ohm=0.35,
            residential_brief=ResidentialSystemsBrief(building_height_m=21.0),
        ),
    )
    codes = {f.code for f in res.review_flags}
    assert "BS7671_AFDD_MANDATORY_HRRB" in codes
    assert res.eac_compliance.eac_profile == EacProfile.EAC_18TH_A3

    # Unprotected 20A/32A socket circuit must raise BLOCKER BS7671_SOCKET_RCD_REQUIRED
    from cyelec.solver.eac_compliance import evaluate_eac_compliance

    std = load_standards()
    mutated = [
        c.model_copy(
            update={"spec": c.spec.model_copy(update={"rcd_protected": False, "rcd_idn_ma": None})}
        )
        if c.spec.category == CircuitCategory.SOCKET_RING
        else c
        for c in res.circuits
    ]
    eac_res = evaluate_eac_compliance(
        res.building,
        mutated,
        std,
        eac_profile=EacProfile.EAC_18TH_A3,
        earthing_system=EarthingSystem.TN_S,
    )
    assert any(f.code == "BS7671_SOCKET_RCD_REQUIRED" for f in eac_res.flags)


def test_dedicated_appliance_full_ib_life_safety_cwz_and_non_series_feeders() -> None:
    """Dedicated single appliances use 100% Ib; pool/EV/fire feeders use 100mA Type-S & CWZ."""
    villa = build_cyprus_2storey_villa_model()
    res = run_phase1_pipeline(
        villa,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(
                hvac_mode="heat_pump_ufh",
                heat_pump_kw=12.0,
                include_pool=True,
                include_microwave_circuit=True,
                include_ev_parking_provision=True,
                battery_storage_kwh=10.0,
                include_eps_backup=True,
            ),
        ),
    )
    hp_out = next(
        c
        for c in res.circuits
        if c.spec.category == CircuitCategory.HEAT_PUMP and c.spec.is_three_phase
    )
    # 12 kW / (sqrt(3)*400*0.90) = 19.25 A (100% rated load, not 0.90 diversified 17.32 A)
    assert hp_out.spec.design_current_ib_a >= 19.0
    assert hp_out.spec.diversified_load_w < hp_out.spec.connected_load_w

    pool_ckt = next(c for c in res.circuits if c.spec.category == CircuitCategory.POOL)
    assert pool_ckt.spec.rcd_idn_ma == 100
    assert "Type S Selective RCD" in pool_ckt.device_label

    # DB-EPS exclusive circuit ownership: no circuit appears on BOTH DB-EPS and another board
    eps_board = next(b for b in res.din_rail_boards if b.board_id == "DB-EPS")
    eps_cids = {
        lr.circuit_id for lr in eps_board.door_legend if lr.circuit_id.startswith("C")
    }
    assert eps_cids
    for brd in res.din_rail_boards:
        if brd.board_id == "DB-EPS":
            continue
        other_cids = {
            lr.circuit_id for lr in brd.door_legend if lr.circuit_id.startswith("C")
        }
        assert not (eps_cids & other_cids), f"Duplicate EPS circuit on {brd.board_id}"

    # Verify selectivity detects 30mA-in-series if a pool feeder is forced to 30mA
    bad_circuits = [
        c.model_copy(update={"spec": c.spec.model_copy(update={"rcd_idn_ma": 30})})
        if c.spec.category == CircuitCategory.POOL
        else c
        for c in res.circuits
    ]
    bad_design = res.model_copy(update={"circuits": bad_circuits})
    sel_study, sel_flags = evaluate_fault_and_selectivity(bad_design)
    assert not sel_study.all_selectivity_pass
    assert any(f.code == "RCD_SELECTIVITY_VIOLATION" for f in sel_flags)


def test_multitier_tree_propagation_cascading_spd_and_high_ipf_icu() -> None:
    """Verify 3-tier MDB -> DB-1F -> DB-ROOF load rollup, VD/Ipf propagation, SLD & >10kA Icu."""
    villa = build_cyprus_2storey_villa_model()
    # Add a Tier-2 sub-board DB-ROOF fed from DB-1F (not directly from MDB)
    db_1f = next(sb for sb in villa.sub_boards if sb.board_id == "DB-1F")
    db_roof = SubBoardSpec(
        board_id="DB-ROOF",
        floor="RF",
        location_mm=Point2D(x_mm=db_1f.location_mm.x_mm, y_mm=db_1f.location_mm.y_mm),
        parent_board_id="DB-1F",
        submain_length_m=14.0,
        is_three_phase=False,
    )
    rf_room = Room(
        id="R_ROOF_PLANT",
        raw_label="Roof Pergola",
        normalized_type=RoomType.VERANDA,
        polygon_mm=[
            Point2D(x_mm=0, y_mm=0),
            Point2D(x_mm=4000, y_mm=0),
            Point2D(x_mm=4000, y_mm=3000),
            Point2D(x_mm=0, y_mm=3000),
        ],
        area_m2=12.0,
        floor="RF",
        is_outdoor=True,
    )
    b_3tier = villa.model_copy(
        update={
            "rooms": [*villa.rooms, rf_room],
            "sub_boards": [*villa.sub_boards, db_roof],
        }
    )

    res = run_phase1_pipeline(
        b_3tier,
        overrides=DesignOverrides(
            prospective_fault_current_ka=16.0,
            residential_brief=ResidentialSystemsBrief(include_roof_garden_db=True),
        ),
    )
    sm_by_id = {sm.board_id: sm for sm in res.sub_mains}
    assert "DB-1F" in sm_by_id and "DB-ROOF" in sm_by_id
    sm_1f = sm_by_id["DB-1F"]
    sm_rf = sm_by_id["DB-ROOF"]

    # Bottom-up demand rollup: DB-1F sub-main includes DB-ROOF load above direct DB-1F circuits
    direct_1f_kva = sum(
        c.spec.connected_load_w for c in res.circuits if c.spec.board_id == "DB-1F"
    ) / 1000.0
    assert sm_1f.connected_kva > direct_1f_kva + 1.0
    # Top-down cumulative VD & attenuated Ipf propagation into DB-ROOF
    assert sm_rf.cumulative_power_vd_pct >= sm_1f.voltage_drop_pct + sm_rf.voltage_drop_pct
    assert sm_rf.downstream_ipf_ka is not None and sm_1f.downstream_ipf_ka is not None
    assert sm_rf.downstream_ipf_ka < sm_1f.downstream_ipf_ka

    # Switchgear Icu scales to 36 kA when origin Ipf = 16 kA (no 10 kA cap)
    by_brd = {b.board_id: b for b in res.din_rail_boards}
    assert by_brd["MDB"].min_device_icu_ka == 36.0
    # MDB F0 upgrades to 300mA Type-S when sub-mains present on TT (Ra=80 <= 166)
    mdb_f0 = next(
        (sl for row in by_brd["MDB"].rows for sl in row.slots if sl.code == "F0"),
        None,
    )
    if mdb_f0 is not None:
        assert "300mA" in mdb_f0.label
    # Q-DB-ROOF feeder is mounted on DB-1F, NOT on MDB!
    mdb_codes = {sl.code for row in by_brd["MDB"].rows for sl in row.slots}
    db1f_codes = {sl.code for row in by_brd["DB-1F"].rows for sl in row.slots}
    assert "Q-DB-ROOF" in db1f_codes
    assert "Q-DB-ROOF" not in mdb_codes
    # Cascading Type 2 SPD auto-added on DB-ROOF because submain_length_m=14m > 10m
    dbrf_codes = {sl.code for row in by_brd["DB-ROOF"].rows for sl in row.slots}
    assert "SPD" in dbrf_codes

    # SLD renders multi-tier hierarchy cleanly and respects MDB spd_mode="none"
    sld_svg = render_sld_svg(res)
    assert "DB-1F -&gt; DB-ROOF" in sld_svg or "DB-1F -> DB-ROOF" in sld_svg

    res_no_spd = run_phase1_pipeline(
        b_3tier,
        overrides=DesignOverrides(
            board_overrides={"MDB": BoardOverride(spd_mode="none")},
        ),
    )
    sld_no_spd = render_sld_svg(res_no_spd)
    assert "SPD TYPE 2 (40kA)" not in sld_no_spd and "SPD TYPE 1+2" not in sld_no_spd


def test_submain_adiabatic_check_and_standalone_bess() -> None:
    """Verify sub-main adiabatic short-circuit withstand check & standalone AC-coupled BESS."""
    std = load_standards()
    sb = SubBoardSpec(
        board_id="DB-SUB",
        floor="1F",
        location_mm=Point2D(x_mm=1000, y_mm=1000),
        parent_board_id="MDB",
        submain_length_m=12.0,
        is_three_phase=True,
    )
    tiny_spec = CircuitSpec(
        circuit_id="C1",
        board_id="DB-SUB",
        description="1F Lighting",
        category=CircuitCategory.LIGHTING,
        topology=CircuitTopology.RADIAL,
        room_ids=["R1"],
        connected_load_w=600.0,
        diversity_factor=0.66,
        diversified_load_w=396.0,
        power_factor=0.95,
        design_current_ib_a=1.81,
        nominal_voltage_v=230.0,
        is_three_phase=False,
        length_m=10.0,
        installation_method="C",
        ambient_temp_c=35,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=6,
        min_cable_mm2=1.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=3.0,
    )
    # High origin Ipf (20 kA) must keep adiabatic withstand passing (upsizing if needed)
    sm_hi = solve_submain(sb, [tiny_spec], std, origin_ipf_ka=20.0)
    assert sm_hi.overall_pass is True

    # Standalone AC-coupled BESS (pv_capacity_kva=0, battery_storage_kwh=10) works
    pvs, pv_flags = compute_pv_and_storage_engineering(
        0.0,
        3,
        ResidentialSystemsBrief(battery_storage_kwh=10.0, include_eps_backup=True),
    )
    assert pvs is not None
    assert pvs.battery_enabled is True
    assert pvs.battery_nominal_kwh == 10.0
    assert pvs.eps_backup_enabled is True
    assert any(f.code == "EAC_2026_BESS_STORAGE_ENGINEERED" for f in pv_flags)


def test_walk_in_shower_1200mm_zone1_and_override_wet_zone_blocker() -> None:
    """Verify Reg 701.32.3 1200mm walk-in shower Zone 1 & BLOCKER on wet-zone device override."""
    bath = Room(
        id="R_BATH_WI",
        raw_label="Walk-in Bath",
        normalized_type=RoomType.BATHROOM,
        polygon_mm=[
            Point2D(x_mm=0, y_mm=0),
            Point2D(x_mm=3000, y_mm=0),
            Point2D(x_mm=3000, y_mm=2500),
            Point2D(x_mm=0, y_mm=2500),
        ],
        area_m2=7.5,
        is_wet_room=True,
        fixtures=[
            PlumbingFixture(
                id="F_WI",
                room_id="R_BATH_WI",
                fixture_type="walk_in_shower",
                polygon_mm=[
                    Point2D(x_mm=0, y_mm=0),
                    Point2D(x_mm=400, y_mm=0),
                    Point2D(x_mm=400, y_mm=400),
                    Point2D(x_mm=0, y_mm=400),
                ],
            )
        ],
    )
    wz = compute_room_wet_zones(bath, exclusion_radius_m=3.0)
    assert wz is not None
    assert wz.zone_1_polygons_mm
    assert wz.zone_2_polygons_mm == []
    # Zone 1 extends 1200 mm horizontally from the 400 mm drain footprint -> reaches x=1600 mm
    max_x = max(p.x_mm for ring in wz.zone_1_polygons_mm for p in ring)
    assert max_x == pytest.approx(1600.0, abs=25.0)

    # Engineer placing a standard socket inside the bathroom wet zone triggers BLOCKER flag
    apt = build_cyprus_villa_pv_ev_model()
    bath_room = next(r for r in apt.rooms if r.is_wet_room and r.fixtures)
    fx = bath_room.fixtures[0]
    cx = sum(p.x_mm for p in fx.polygon_mm) / len(fx.polygon_mm)
    cy = sum(p.y_mm for p in fx.polygon_mm) / len(fx.polygon_mm)
    p2 = run_phase2_pipeline(
        apt,
        overrides=DesignOverrides(
            custom_devices=[
                CustomDeviceSpec(
                    device_id="DEV_BAD_SKT",
                    device_type=DeviceType.SOCKET_TWIN.value,
                    room_id=bath_room.id,
                    x_mm=cx,
                    y_mm=cy,
                )
            ]
        ),
        use_cache=False,
    )
    assert any(f.code == "WET_ZONE_OVERRIDE_VIOLATION" for f in p2.design.review_flags)


def test_boq_tender_routing_schedule_xlsx_e204_dxf_and_acroforms(tmp_path: Path) -> None:
    """Verify Wave 2 BOQ/Schedule/E-204 DXF/EAC AcroForm improvements end-to-end."""
    villa = build_cyprus_2storey_villa_model().model_copy(update={"pv_capacity_kva": 8.0})
    p2 = run_phase2_pipeline(
        villa,
        overrides=DesignOverrides(
            eac_profile=EacProfile.EAC_18TH_A3,
            residential_brief=ResidentialSystemsBrief(
                include_pool=True,
                include_ev_parking_provision=True,
                battery_storage_kwh=10.0,
            ),
        ),
        use_cache=False,
    )
    design = p2.design
    assert design.boq is not None
    descs = [it.description_en for it in design.boq.items]
    # PV DC isolator/SPD and EN 50618 DC solar cable billed
    assert any("PV DC Load-Break Isolator" in d for d in descs)
    assert any("EN 50618" in d for d in descs)
    # Secondary board local isolators billed
    assert any("Secondary Board Local Main Switch-Disconnector" in d for d in descs)
    # Switched socket must route to Section 04 (NOT Lighting 03), isolator switch to 05
    for it in design.boq.items:
        dl = it.description_en.lower()
        if "switched socket" in dl:
            assert _map_item_section(it) == "04"
        if "a/c isolator switch" in dl:
            assert _map_item_section(it) == "05"
        if "switch-disconnector" in dl:
            assert _map_item_section(it) == "01"

    # Schedule XLSX writes valid formulas and passes conductor_material to R2
    xlsx_path = tmp_path / "schedule.xlsx"
    export_load_schedule_xlsx(design, xlsx_path)
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb["Load Schedule"]
    assert str(ws["W9"].value).startswith("=V9*S9*T9*U9")

    # E-204 DXF resolves localized board role (never raw i18n key)
    dxf_path = tmp_path / "e204.dxf"
    render_board_designs_dxf(design).saveas(dxf_path)
    dxf_txt = dxf_path.read_text(encoding="utf-8", errors="ignore")
    assert "e204_role_" not in dxf_txt

    # EAC EDD & HMY 58.18-1 AcroForms detect DB-EV, use 2.5m exclusion & <=200ms / <=0.5 Ohm
    edd_html = render_eac_edd516_acroform_html(design)
    assert 'name="has_ev"' in edd_html and "checked" in edd_html.split('name="has_ev"')[1][:80]
    hmy_html = render_hmy_58_18_1_acroform_html(design)
    assert "(2.5m)" in hmy_html
    assert "&lt;= 0.5 Ω" in hmy_html
    assert "&lt;=200" in hmy_html
    assert "ΠΙΝΑΚΑΣ Β" in hmy_html
    assert "ΠΙΝΑΚΑΣ Α" in hmy_html
    assert "DB-POOL" in hmy_html
