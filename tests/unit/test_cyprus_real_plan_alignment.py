"""Comprehensive unit & integration tests for Cyprus real-plan CAD & SLD alignment (full colour)."""

from __future__ import annotations

from pathlib import Path

from cyelec.api.workers import render_preview_envelope_sync
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    EarthingSystem,
    PhaseAssignment,
    ResidentialSystemsBrief,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.cyprus_sheets import (
    build_board_sld_svgs,
    render_paired_lighting_power_svg,
    render_roof_solar_tanks_svg,
    should_render_roof_solar_sheet,
)
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.render.sld import render_board_sld_svg, render_sld_svg
from cyelec.saas.revisions import carry_forward_overrides
from cyelec.solver.bs7671 import solve_circuit
from cyelec.standards_loader import load_standards
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


def _solve_apartment_cyprus(
    tmp_path: Path,
    *,
    cpc_mode: str = "standard",
    tag_style: str = "cyprus_lsp",
    rcd_ma: int = 100,
    conduit_style: str = "cyprus_clean",
    with_roof_and_appliances: bool = True,
) -> tuple[Path, object]:
    dxf_path = generate_benchmark_dxf(
        BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt3.dxf"
    )
    ov = DesignOverrides(
        circuit_tag_style=tag_style,  # type: ignore[arg-type]
        cpc_sizing_mode=cpc_mode,  # type: ignore[arg-type]
        tt_main_rcd_ma=rcd_ma,  # type: ignore[arg-type]
        earthing_system=EarthingSystem.TT,
        include_tt_main_rcd_s=True,
        residential_brief=ResidentialSystemsBrief(
            conduit_drafting_style=conduit_style,  # type: ignore[arg-type]
            include_microwave_circuit=with_roof_and_appliances,
            include_waste_disposal=with_roof_and_appliances,
            include_water_softener=with_roof_and_appliances,
            include_doorbell=with_roof_and_appliances,
            include_roof_garden_db=with_roof_and_appliances,
        ),
    )
    return dxf_path, run_phase2_pipeline(dxf_path, overrides=ov)


def test_cyprus_lsp_tags_per_board_restart_and_point_counts(tmp_path: Path) -> None:
    """Gap #1 & #5: Per-board L/S/P tags, Skoupidofagos P/WD, microwave P/MW, DB-ROOF restart."""
    _, p2 = _solve_apartment_cyprus(tmp_path, with_roof_and_appliances=True)
    design = p2.design  # type: ignore[attr-defined]
    spatial = p2.spatial  # type: ignore[attr-defined]

    # Internal circuit_ids remain sequential C1..CN for overrides & golden stability
    assert all(c.spec.circuit_id.startswith("C") for c in design.circuits)

    main_id = design.building.db_anchor.id
    main_tags = [c.cyprus_tag for c in design.circuits if c.spec.board_id == main_id]
    roof_tags = [c.cyprus_tag for c in design.circuits if c.spec.board_id == "DB-ROOF"]

    assert "L1" in main_tags
    assert "S1" in main_tags
    assert any(t.endswith("/MW") for t in main_tags), f"Expected /MW in {main_tags}"
    assert any(t.endswith("/WD") for t in main_tags), f"Expected /WD in {main_tags}"

    # DB-ROOF restarts numbering independently (L1, S1, P1/SOFT)
    assert "L1" in roof_tags
    assert "S1" in roof_tags
    assert "P1/SOFT" in roof_tags

    # DB-ROOF solved as a real sub-main with compliant circuits
    assert any(sm.board_id == "DB-ROOF" for sm in design.sub_mains)
    assert all(c.overall_pass for c in design.circuits if c.spec.board_id == "DB-ROOF")

    # Lighting & socket finals have real bound-device load point counts > 0
    l1 = next(c for c in design.circuits if c.spec.board_id == main_id and c.cyprus_tag == "L1")
    s1 = next(c for c in design.circuits if c.spec.board_id == main_id and c.cyprus_tag == "S1")
    assert l1.point_count > 0
    assert s1.point_count > 0

    # Entrance doorbell pushbutton (B) placed when enabled
    bells = [d for d in spatial.devices if d.device_type == DeviceType.DOORBELL_PUSHBUTTON]
    assert len(bells) == 1
    assert bells[0].ip_rating == "IP44"


def test_cyprus_reduced_cpc_sizing_and_adiabatic_step_up() -> None:
    """Gap #4: Reduced H07V-U CPC (2.5/1.5, 6/2.5) passes adiabatic & steps up under high Ipf."""
    stds = load_standards()
    spec_ring = CircuitSpec(
        circuit_id="C1",
        board_id="DB1",
        description="Sockets Ring Final",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        room_ids=["R1"],
        connected_load_w=4600.0,
        diversity_factor=0.6,
        diversified_load_w=2760.0,
        power_factor=0.95,
        design_current_ib_a=12.6,
        nominal_voltage_v=230.0,
        is_three_phase=False,
        length_m=32.0,
        installation_method="B",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=32,
        min_cable_mm2=2.5,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
        cpc_sizing_mode="cyprus_reduced",
    )
    solved_std = solve_circuit(
        spec_ring.model_copy(update={"cpc_sizing_mode": "standard"}),
        stds,
        earthing_system=EarthingSystem.TT,
        ze_or_ra_ohm=25.0,
        phase=PhaseAssignment.L1,
        origin_ik3_ka=6.0,
    )
    solved_red = solve_circuit(
        spec_ring,
        stds,
        earthing_system=EarthingSystem.TT,
        ze_or_ra_ohm=25.0,
        phase=PhaseAssignment.L1,
        origin_ik3_ka=6.0,
    )
    assert solved_std.cable_mm2 == 2.5 and solved_std.cpc_mm2 == 2.5
    assert solved_red.cable_mm2 == 2.5 and solved_red.cpc_mm2 == 1.5
    assert solved_red.overall_pass

    spec_cooker = CircuitSpec(
        circuit_id="C2",
        board_id="DB1",
        description="Electric Cooker 7.2kW",
        category=CircuitCategory.COOKER,
        topology=CircuitTopology.RADIAL,
        room_ids=["R1"],
        connected_load_w=7200.0,
        diversity_factor=0.65,
        diversified_load_w=4680.0,
        power_factor=1.0,
        design_current_ib_a=20.3,
        nominal_voltage_v=230.0,
        is_three_phase=False,
        length_m=15.0,
        installation_method="B",
        ambient_temp_c=40,
        grouping_count=1,
        preferred_curve=BreakerCurve.B,
        min_breaker_in_a=32,
        min_cable_mm2=6.0,
        rcd_protected=True,
        rcd_idn_ma=30,
        vd_limit_pct=5.0,
        cpc_sizing_mode="cyprus_reduced",
    )
    cooker_red = solve_circuit(
        spec_cooker,
        stds,
        earthing_system=EarthingSystem.TT,
        ze_or_ra_ohm=25.0,
        phase=PhaseAssignment.L1,
        origin_ik3_ka=6.0,
    )
    assert cooker_red.cable_mm2 == 6.0 and cooker_red.cpc_mm2 == 2.5
    assert cooker_red.overall_pass

    # Under high TN-S earth loop impedance (Zs limit), reduced 6/2.5 CPC must auto-step-up
    spec_long_tn = spec_cooker.model_copy(
        update={
            "preferred_curve": BreakerCurve.C,
            "length_m": 28.0,
        }
    )
    cooker_zs_step = solve_circuit(
        spec_long_tn,
        stds,
        earthing_system=EarthingSystem.TN_S,
        ze_or_ra_ohm=0.38,
        phase=PhaseAssignment.L1,
        origin_ik3_ka=6.0,
    )
    assert cooker_zs_step.overall_pass
    assert cooker_zs_step.cpc_adiabatic_pass
    assert cooker_zs_step.cpc_mm2 >= 4.0


def test_clean_colour_power_plan_kitchen_arcs_and_diagonal_db(tmp_path: Path) -> None:
    """Gap #2: Clean full-colour E-102 power plan, kitchen DP arcs, diagonal DB, (B) doorbell."""
    _, p2 = _solve_apartment_cyprus(tmp_path, conduit_style="cyprus_clean")
    e101 = render_floorplan_svg(p2, discipline="lighting")  # type: ignore[arg-type]
    e102 = render_floorplan_svg(p2, discipline="power")  # type: ignore[arg-type]

    # Full colour MUST be retained (never monochrome!)
    assert "#c53030" in e101  # Red diagonal DB symbol
    assert "#0284c7" in e102 or "#0369a1" in e102  # Blue power accents
    assert "#be185d" in e102  # Magenta kitchen DP grid arcs / appliance outlets

    # Cyprus functional L/S/P labels appear directly on plans
    assert "L1" in e101
    assert "S1" in e102
    assert ">B<" in e101  # Doorbell (B) circular symbol

    # IEC 60617 diagonal half-filled DB polygon rendered
    assert "<polygon " in e101 and 'fill="#c53030"' in e101

    # Compare sequential style toggle produces C1.. labels instead
    _, p2_seq = _solve_apartment_cyprus(
        tmp_path, tag_style="sequential", with_roof_and_appliances=False
    )
    e101_seq = render_floorplan_svg(p2_seq, discipline="lighting")  # type: ignore[arg-type]
    assert "C1(" in e101_seq or "C1→" in e101_seq


def test_sld_cyprus_hardware_and_per_board_sld_sheets(tmp_path: Path) -> None:
    """Gap #3: SPD backup MCB, 300mA Type S RCD, TT Ief, RCBO 2P 30mA A, (xN) & DB-ROOF SLD."""
    _, p2 = _solve_apartment_cyprus(
        tmp_path, cpc_mode="cyprus_reduced", rcd_ma=300, with_roof_and_appliances=True
    )
    design = p2.design  # type: ignore[attr-defined]
    master_sld = render_sld_svg(design)

    assert "MCB C " in master_sld and "32A" in master_sld  # Dedicated inline SPD backup MCB
    assert "10mm² L / 6mm² E" in master_sld
    assert "300mA TYPE-S" in master_sld
    assert "Ief:" in master_sld
    assert "RCBO 2P" in master_sld and "30mA A" in master_sld
    assert "(×" in master_sld  # Inline point counts on L/S load boxes
    assert "Ring 2×(2.5/1.5)" in master_sld  # Reduced CPC ring format

    # Dedicated per-board SLD sheets
    board_svgs = build_board_sld_svgs(design)
    assert design.building.db_anchor.id in board_svgs
    assert "DB-ROOF" in board_svgs

    roof_sld = render_board_sld_svg(design, "DB-ROOF")
    assert "DB-ROOF" in roof_sld
    assert "P1/SOFT" in roof_sld
    assert "#0f766e" in roof_sld  # Full-colour teal accent retained!
    assert "MCB C " in roof_sld  # Local T2 SPD backup MCB
    assert "SUB-DB EARTH BAR" in roof_sld


def test_e105_paired_sheet_and_e106_apartment_block_roof_plan(tmp_path: Path) -> None:
    """Gap #2 & #5: Full-colour E-105 paired A3 and E-106 apartment-block solar tank roof plan."""
    dxf_block = generate_benchmark_dxf(
        BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, tmp_path / "block.dxf"
    )
    ov = DesignOverrides(
        pv_capacity_kva=7.5,
        residential_brief=ResidentialSystemsBrief(
            include_roof_garden_db=True,
            include_water_softener=True,
        ),
    )
    p2_block = run_phase2_pipeline(dxf_block, overrides=ov)

    # DB-ROOF must NOT pollute apartment block independent flat meter bank counting
    mb = p2_block.design.eac_compliance.eac_meter_bank
    assert mb is not None
    assert all(e.target_board_id != "DB-ROOF" for e in mb.entries)

    assert should_render_roof_solar_sheet(p2_block)
    e105 = render_paired_lighting_power_svg(p2_block)
    e106 = render_roof_solar_tanks_svg(p2_block)

    assert "E-105" in e105
    assert "E-101 · LIGHTING LAYOUT" in e105
    assert "E-102 · POWER LAYOUT" in e105
    assert 'id="lp-l-' in e105 and 'id="lp-r-' in e105  # Scoped SVG IDs prevent collisions
    assert "#fef3c7" in e105 and "#e0f2fe" in e105  # Full colour retained

    assert "E-106" in e106
    assert "ΗΛΙΑΚΑ ΠΛΑΙΣΙΑ" in e106
    assert "FLAT 101" in e106
    assert "DB-ROOF (IP65)" in e106
    assert "W/P S1" in e106
    assert "P1/SOFT" in e106
    assert "P1/SOFT/101" not in e106
    assert "/PP/101" in e106
    assert "RES OWN CONSUMPTION" in e106
    # Strict EAC 2026 naming compliance (never Net-Meter / Net-Billing)
    assert "net-meter" not in e106.lower()
    assert "net-billing" not in e106.lower()

    # Zero text bbox overlaps on E-106
    assert count_svg_text_bbox_overlaps(e106) == 0

    # Preview envelope exposes all new preview SVG fields
    env = render_preview_envelope_sync("tenant_test", p2_block)
    assert env.paired_lp_svg.startswith("<?xml")
    assert env.roof_solar_svg.startswith("<?xml")
    assert "DB-ROOF" in env.board_sld_svgs

    # Phase 3 export writes E105, E106, and per-board E201_SLD_*.svg
    out_dir = tmp_path / "pack"
    outs = export_phase3_deliverables(p2_block, out_dir, export_pdf=False)
    assert outs["e105_paired_lp_svg"].is_file()
    assert outs["e106_roof_solar_svg"].is_file()
    assert outs["e201_sld_db_roof_svg"].is_file()


def test_carry_forward_overrides_preserves_cyprus_fields() -> None:
    """Revision carry-forward preserves circuit_tag_style, cpc_sizing_mode, and tt_main_rcd_ma."""
    prev = DesignOverrides(
        circuit_tag_style="sequential",
        cpc_sizing_mode="cyprus_reduced",
        tt_main_rcd_ma=300,
    )
    carried = carry_forward_overrides(prev, DesignOverrides())
    assert carried is not None
    assert carried.circuit_tag_style == "sequential"
    assert carried.cpc_sizing_mode == "cyprus_reduced"
    assert carried.tt_main_rcd_ma == 300
