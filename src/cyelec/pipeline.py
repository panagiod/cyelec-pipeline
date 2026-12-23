"""Stateless end-to-end Phase 1 & Phase 2 electrical engineering pipeline orchestrator."""

from __future__ import annotations

import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from cyelec import __version__
from cyelec.ingest.agent import (
    PlanVisionProvider,
    is_agent_ingest_available,
    load_agent_config_from_env,
    reconstruct_plan_agentic,
)
from cyelec.ingest.dwg_bridge import convert_dwg_to_dxf
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.ifc_ingest import ingest_ifc
from cyelec.ingest.pdf_vector_ingest import ingest_vector_pdf
from cyelec.ingest.room_classifier import RoomClassifierFallback
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DxfLayerMapping,
)
from cyelec.models.electrical import (
    CircuitOverride,
    CircuitSpec,
    DesignOverrides,
    EacProfile,
    EarthingSystem,
    ElectricalDesignResult,
    PhaseAssignment,
    PhaseBalanceResult,
    ReportLanguage,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
    RunProvenance,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.models.spatial import (
    Phase2DesignResult,
    PlacedDevice,
    SpatialLayoutResult,
)
from cyelec.pipeline_boards import (
    _COMMERCIAL_BUILDING_TYPES as _COMMERCIAL_BUILDING_TYPES,
)
from cyelec.pipeline_boards import (
    _apply_per_board_protection_modes as _apply_per_board_protection_modes,
)
from cyelec.pipeline_boards import (
    _assign_board_way_refs as _assign_board_way_refs,
)
from cyelec.pipeline_boards import (
    _balance_apartment_block_per_meter as _balance_apartment_block_per_meter,
)
from cyelec.pipeline_boards import (
    _ensure_roof_garden_subboard as _ensure_roof_garden_subboard,
)
from cyelec.pipeline_boards import (
    _evaluate_board_override_flags as _evaluate_board_override_flags,
)
from cyelec.pipeline_boards import (
    _is_commercial_hvac_circuit as _is_commercial_hvac_circuit,
)
from cyelec.pipeline_boards import (
    _patch_active_sub_boards_from_overrides as _patch_active_sub_boards_from_overrides,
)
from cyelec.pipeline_boards import (
    _requires_three_phase_supply as _requires_three_phase_supply,
)
from cyelec.pipeline_boards import (
    _resolve_commercial_functional_subboards as _resolve_commercial_functional_subboards,
)
from cyelec.pipeline_boards import (
    _solve_submains_multitier as _solve_submains_multitier,
)
from cyelec.pipeline_boards import (
    _tag_apartment_block_independent_meters as _tag_apartment_block_independent_meters,
)
from cyelec.pipeline_exports import (
    _export_eac_pack_pdf as _export_eac_pack_pdf,
)
from cyelec.pipeline_exports import (
    _export_phase3_pdfs as _export_phase3_pdfs,
)
from cyelec.pipeline_exports import (
    export_phase1_deliverables as _export_phase1_deliverables_impl,
)
from cyelec.pipeline_exports import (
    export_phase2_deliverables as _export_phase2_deliverables_impl,
)
from cyelec.pipeline_exports import (
    export_phase3_deliverables as _export_phase3_deliverables_impl,
)
from cyelec.pipeline_overrides import (
    _apply_building_overrides as _apply_building_overrides,
)
from cyelec.pipeline_overrides import (
    _apply_corridor_containment_grouping as _apply_corridor_containment_grouping,
)
from cyelec.pipeline_overrides import (
    _apply_device_overrides as _apply_device_overrides,
)
from cyelec.pipeline_overrides import (
    _apply_s1_room_type_overrides as _apply_s1_room_type_overrides,
)
from cyelec.pipeline_overrides import (
    _apply_s2_building_overrides as _apply_s2_building_overrides,
)
from cyelec.pipeline_overrides import (
    _check_wet_zone_override_violation as _check_wet_zone_override_violation,
)
from cyelec.pipeline_overrides import (
    _point_in_poly_mm as _point_in_poly_mm,
)
from cyelec.pipeline_overrides import (
    _resolve_room_id_for_point as _resolve_room_id_for_point,
)
from cyelec.pipeline_overrides import (
    resolve_containment_grouping_mode as resolve_containment_grouping_mode,
)
from cyelec.pipeline_s6 import (
    _AUTO_SPLIT_MAX_LIGHTING_M as _AUTO_SPLIT_MAX_LIGHTING_M,
)
from cyelec.pipeline_s6 import (
    _AUTO_SPLIT_MAX_RING_M as _AUTO_SPLIT_MAX_RING_M,
)
from cyelec.pipeline_s6 import (
    _PRE_ROTATION_DEV_FLAG_CODES as _PRE_ROTATION_DEV_FLAG_CODES,
)
from cyelec.pipeline_s6 import (
    _apply_s4_ambient_patch as _apply_s4_ambient_patch,
)
from cyelec.pipeline_s6 import (
    _apply_s6_device_labels as _apply_s6_device_labels,
)
from cyelec.pipeline_s6 import (
    _apply_s6_room_labels as _apply_s6_room_labels,
)
from cyelec.pipeline_s6 import (
    _apply_s6_rotations as _apply_s6_rotations,
)
from cyelec.pipeline_s6 import (
    _compute_input_sha256 as _compute_input_sha256,
)
from cyelec.pipeline_s6 import (
    _count_pre_rotation_dev_flags as _count_pre_rotation_dev_flags,
)
from cyelec.pipeline_s6 import (
    _oversized_split_candidates as _oversized_split_candidates,
)
from cyelec.pipeline_s6 import (
    _replay_s6_stage as _replay_s6_stage,
)
from cyelec.pipeline_s6 import (
    _restore_s6_building_and_sha as _restore_s6_building_and_sha,
)
from cyelec.pipeline_s6 import (
    _splice_s6_flags as _splice_s6_flags,
)
from cyelec.pipeline_s6 import (
    _strip_ephemeral_building_fields as _strip_ephemeral_building_fields,
)
from cyelec.pipeline_s6 import (
    _strip_s6_eac_metadata as _strip_s6_eac_metadata,
)
from cyelec.pipeline_s6 import (
    _strip_s6_fields_for_cache as _strip_s6_fields_for_cache,
)
from cyelec.pipeline_s6 import (
    _wet_room_missing_fixture_flags as _wet_room_missing_fixture_flags,
)
from cyelec.render.eac_forms import export_eac_application_form
from cyelec.render.layout_dxf import export_electrical_layout_dxf
from cyelec.render.pdf_export import export_svg_sheet_to_pdf
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.session_cache import (
    S0_FILE_CACHE,
    S1_CACHE,
    S2_CACHE,
    S2_GRAPH_POOL,
    S3_CACHE,
    S4_CACHE,
    S5_CACHE,
    S0FileCheckpoint,
    S1Checkpoint,
    S2Checkpoint,
    S3Checkpoint,
    S4Checkpoint,
    S5Checkpoint,
    build_stage_keys,
    canonical_layer_mapping_key,
    canonical_sha256,
    compute_file_sha256,
    deep_clone,
    get_or_convert_dwg_to_dxf,
    is_dwg_bridge_patched,
    record_s6_hit,
    resolve_dwg_converter_key,
    standards_fingerprint,
)
from cyelec.session_cache import (
    classify_dirty_stage as classify_dirty_stage,
)
from cyelec.session_cache import (
    clear_session_caches as clear_session_caches,
)
from cyelec.session_cache import (
    get_session_cache_stats as get_session_cache_stats,
)
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.boq import generate_boq
from cyelec.solver.bs7671 import _apply_circuit_override, solve_circuit
from cyelec.solver.cyprus_tags import assign_cyprus_circuit_tags, count_circuit_load_points
from cyelec.solver.eac_compliance import evaluate_eac_compliance
from cyelec.solver.fault_selectivity import evaluate_fault_and_selectivity
from cyelec.solver.grouper import generate_circuits, split_oversized_routed_circuits
from cyelec.solver.network_solver import enrich_specs_with_distributed_network
from cyelec.solver.residential_engineering import (
    compute_din_rail_layouts,
    compute_lightning_risk_iec62305,
    compute_pv_and_storage_engineering,
    compute_room_lumen_checks,
)
from cyelec.solver.submain import finalize_submain_cumulative_vd, solve_submain
from cyelec.solver.tree_overrides import (
    apply_circuit_tree_overrides,
    apply_sub_board_overrides,
    apply_switch_group_overrides,
)
from cyelec.spatial.placement import build_switch_legs, place_electrical_devices
from cyelec.spatial.router import prepare_conduit_graph_cache, route_circuits
from cyelec.spatial.wet_zones import compute_building_wet_zones
from cyelec.standards_loader import StandardsBundle, load_standards
from cyelec.text_clean import sanitize_model_utf8


def _tag_solved_circuits(
    circuits: list[SolvedCircuit],
    bound_devices: list[PlacedDevice] | None,
    circuit_overrides: dict[str, CircuitOverride] | None = None,
) -> list[SolvedCircuit]:
    pt_counts = (
        count_circuit_load_points(bound_devices, circuits) if bound_devices is not None else None
    )
    custom_tags: dict[str, str] | None = None
    if circuit_overrides:
        ct = {
            cid: ov.custom_tag.strip()
            for cid, ov in circuit_overrides.items()
            if ov.custom_tag and ov.custom_tag.strip()
        }
        if ct:
            custom_tags = ct
    if custom_tags:
        return assign_cyprus_circuit_tags(circuits, point_counts=pt_counts, custom_tags=custom_tags)
    return assign_cyprus_circuit_tags(circuits, point_counts=pt_counts)


def _maybe_generate_boq(
    result: ElectricalDesignResult,
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
    *,
    skip_boq: bool,
) -> ElectricalDesignResult:
    if skip_boq:
        return result
    boq = generate_boq(
        result,
        standards,
        rate_overrides=overrides.boq_rate_overrides if overrides is not None else None,
        tender_blank_rates=overrides.tender_boq_blank_rates if overrides is not None else False,
        pricing_mode=overrides.boq_pricing_mode if overrides is not None else "itemized",
    )
    return result.model_copy(update={"boq": boq})


def run_phase1_pipeline(
    building: BuildingModel,
    *,
    overrides: DesignOverrides | None = None,
    standards_dir: Path | None = None,
    routed_lengths_m: dict[str, float] | None = None,
    extra_flags: list[ReviewFlag] | None = None,
    precomputed_specs: list[CircuitSpec] | None = None,
    skip_boq: bool = False,
    bound_devices: list[PlacedDevice] | None = None,
) -> ElectricalDesignResult:
    """Execute stateless Phase 1 pipeline: grouping, MILP balancing, BS 7671 & EAC checks."""
    standards = load_standards(standards_dir)
    eac_rules = standards.eac_rules

    eac_profile: EacProfile = (
        overrides.eac_profile
        if (overrides is not None and overrides.eac_profile is not None)
        else eac_rules.default_profile
    )
    earthing_system: EarthingSystem = (
        overrides.earthing_system
        if (overrides is not None and overrides.earthing_system is not None)
        else eac_rules.earthing.default_system
    )
    ze_or_ra_ohm: float = (
        overrides.ze_or_ra_ohm
        if (overrides is not None and overrides.ze_or_ra_ohm is not None)
        else eac_rules.earthing.default_ze_or_ra_ohm[earthing_system]
    )
    residential_brief = (
        overrides.residential_brief
        if (overrides is not None and overrides.residential_brief is not None)
        else ResidentialSystemsBrief()
    )
    pv_kva: float = (
        overrides.pv_capacity_kva
        if (overrides is not None and overrides.pv_capacity_kva is not None)
        else building.pv_capacity_kva
    )
    ev_kw: float = (
        residential_brief.ev_charger_kw
        if residential_brief.ev_charger_kw is not None
        else building.ev_charger_kw
    )

    b_updates: dict[str, object] = {}
    if pv_kva != building.pv_capacity_kva:
        b_updates["pv_capacity_kva"] = pv_kva
    if ev_kw != building.ev_charger_kw:
        b_updates["ev_charger_kw"] = ev_kw
    effective_building = building.model_copy(update=b_updates) if b_updates else building
    tree_flags: list[ReviewFlag] = []
    if precomputed_specs is None:
        raw_specs = generate_circuits(effective_building, standards, overrides=overrides)
        effective_building, sb_flags = apply_sub_board_overrides(effective_building, overrides)
        tree_flags.extend(sb_flags)
        raw_specs, c_flags = apply_circuit_tree_overrides(
            effective_building,
            raw_specs,
            overrides,
            u0_v=eac_rules.system_nominal.u0_v,
            ul_v=eac_rules.system_nominal.ul_v,
        )
        tree_flags.extend(c_flags)
    else:
        raw_specs = precomputed_specs
    if routed_lengths_m:
        raw_specs = [
            spec.model_copy(update={"length_m": routed_lengths_m[spec.circuit_id]})
            if spec.circuit_id in routed_lengths_m
            else spec
            for spec in raw_specs
        ]

    # Pre-apply per-circuit overrides (e.g., diversity/fixed_phase/length) before MILP balancing
    circuit_overrides = overrides.circuit_overrides if overrides is not None else {}
    effective_specs = [
        _apply_circuit_override(spec, circuit_overrides.get(spec.circuit_id)) for spec in raw_specs
    ]

    # 2. Exact MILP 3-phase balancing (per independent EAC meter on apartment blocks)
    is_three_phase_supply = _requires_three_phase_supply(
        effective_building, effective_specs, standards, pv_kva
    )
    phase_balance: PhaseBalanceResult | None = None
    if is_three_phase_supply:
        if (
            effective_building.building_type == BuildingType.APARTMENT_BLOCK
            and effective_building.sub_boards
        ):
            phase_balance = _balance_apartment_block_per_meter(
                effective_building,
                effective_specs,
                imbalance_target_pct=eac_rules.supply_rules.phase_imbalance_target_pct,
                balance_fn=balance_three_phase_loads,
            )
        else:
            phase_balance = balance_three_phase_loads(
                effective_specs,
                imbalance_target_pct=eac_rules.supply_rules.phase_imbalance_target_pct,
            )

    # 2b. Solve sub-mains (multi-floor sub-boards, optional DB-ROOF, OR >100A commercial SDBs)
    effective_building = _ensure_roof_garden_subboard(
        effective_building,
        residential_brief,
        is_three_phase=is_three_phase_supply,
    )
    active_sub_boards, raw_specs, effective_specs = _resolve_commercial_functional_subboards(
        effective_building, raw_specs, effective_specs, phase_balance, overrides
    )
    effective_building, active_sub_boards = _tag_apartment_block_independent_meters(
        effective_building, active_sub_boards
    )
    board_overrides = overrides.board_overrides if overrides is not None else {}
    effective_building, active_sub_boards = _patch_active_sub_boards_from_overrides(
        effective_building, active_sub_boards, board_overrides
    )
    prelim_sub_mains: dict[str, SolvedSubMain] = {}
    cum_vd_by_board: dict[str, float] = {}
    cum_r1r2_by_board: dict[str, float] = {}
    eff_ipf_by_board: dict[str, float] = {}
    is_comm_ipf = effective_building.building_type in _COMMERCIAL_BUILDING_TYPES
    origin_ipf_ka = (
        overrides.prospective_fault_current_ka
        if (overrides is not None and overrides.prospective_fault_current_ka is not None)
        else (10.0 if is_comm_ipf else 6.0)
    )
    if active_sub_boards:
        (
            prelim_sub_mains,
            cum_vd_by_board,
            cum_r1r2_by_board,
            eff_ipf_by_board,
        ) = _solve_submains_multitier(
            active_sub_boards=active_sub_boards,
            effective_specs=effective_specs,
            standards=standards,
            earthing_system=earthing_system,
            ze_or_ra_ohm=ze_or_ra_ohm,
            origin_ipf_ka=origin_ipf_ka,
            board_overrides=board_overrides,
            solve_submain_fn=solve_submain,
        )

    # 3. BS 7671 deterministic sizing & compliance verification for each circuit
    cpc_mode = overrides.cpc_sizing_mode if overrides is not None else "standard"
    solved_circuits: list[SolvedCircuit] = []
    for raw_spec in raw_specs:
        ov = circuit_overrides.get(raw_spec.circuit_id)
        if phase_balance is not None:
            assigned_phase = phase_balance.assignments[raw_spec.circuit_id]
        else:
            assigned_phase = (
                PhaseAssignment.THREE_PHASE if raw_spec.is_three_phase else PhaseAssignment.L1
            )

        circuit_spec_for_solve = (
            raw_spec.model_copy(update={"cpc_sizing_mode": cpc_mode})
            if raw_spec.cpc_sizing_mode != cpc_mode
            else raw_spec
        )
        board_ze_ra = ze_or_ra_ohm
        board_ik3_ka = (
            origin_ipf_ka
            if active_sub_boards
            else (
                overrides.prospective_fault_current_ka
                if (overrides is not None and overrides.prospective_fault_current_ka is not None)
                else 6.0
            )
        )
        sub_m = prelim_sub_mains.get(raw_spec.board_id)
        if sub_m is not None:
            # Enforce BS 7671 cumulative ΔV across ALL upstream tiers:
            # Σ ΔV_submains + ΔV_final <= 3% (lighting) / 5% (power)
            total_sub_vd = cum_vd_by_board.get(raw_spec.board_id, sub_m.voltage_drop_pct)
            remaining_vd = max(0.5, round(raw_spec.vd_limit_pct - total_sub_vd, 2))
            circuit_spec_for_solve = circuit_spec_for_solve.model_copy(
                update={"vd_limit_pct": remaining_vd}
            )
            if earthing_system != EarthingSystem.TT:
                total_r1r2 = cum_r1r2_by_board.get(raw_spec.board_id, sub_m.r1_plus_r2_ohm)
                board_ze_ra = round(ze_or_ra_ohm + total_r1r2, 4)
            if raw_spec.board_id in eff_ipf_by_board:
                board_ik3_ka = eff_ipf_by_board[raw_spec.board_id]
            elif sub_m.downstream_ipf_ka is not None:
                board_ik3_ka = sub_m.downstream_ipf_ka

        solved = solve_circuit(
            circuit_spec_for_solve,
            standards,
            earthing_system=earthing_system,
            ze_or_ra_ohm=board_ze_ra,
            phase=assigned_phase,
            override=ov,
            origin_ik3_ka=board_ik3_ka,
        )
        solved_circuits.append(solved)

    # Finalize cumulative ΔV check per sub-board (including upstream tiers for multi-tier trees)
    solved_sub_mains: list[SolvedSubMain] = []
    for sb in active_sub_boards:
        prelim = prelim_sub_mains.get(sb.board_id)
        if prelim is None:
            continue
        board_solved = [c for c in solved_circuits if c.spec.board_id == sb.board_id]
        upstream_vd = cum_vd_by_board.get(sb.parent_board_id, 0.0)
        solved_sub_mains.append(
            finalize_submain_cumulative_vd(
                prelim, board_solved, standards, upstream_vd_pct=upstream_vd
            )
        )

    # Assign official per-board HMY 58.18-1 circuit way references (1L1, 1L2, ..., TP1)
    solved_circuits = _assign_board_way_refs(
        solved_circuits,
        is_three_phase_supply=is_three_phase_supply,
        sub_mains_by_board={sm.board_id: sm for sm in solved_sub_mains},
    )
    solved_circuits = _tag_solved_circuits(solved_circuits, bound_devices, circuit_overrides)

    # Apply chosen final-circuit protection topology (per-board override or global default)
    solved_circuits, prot_flags = _apply_per_board_protection_modes(
        solved_circuits, residential_brief, board_overrides
    )

    # 4. Cyprus EAC supply & escalation checks
    eac_compliance = evaluate_eac_compliance(
        effective_building,
        solved_circuits,
        standards,
        eac_profile=eac_profile,
        phase_balance=phase_balance,
        pv_capacity_kva_override=pv_kva,
        prospective_fault_current_ka=(
            overrides.prospective_fault_current_ka if overrides is not None else None
        ),
        min_supply_headroom_pct=(
            overrides.min_supply_headroom_pct if overrides is not None else 0.0
        ),
        min_main_breaker_a=(overrides.min_main_breaker_a if overrides is not None else None),
        earthing_system=earthing_system,
        residential_brief=residential_brief,
        sub_mains=solved_sub_mains,
    )

    # 5. Aggregate statutory ETEK Human Review Flags Register
    review_flags: list[ReviewFlag] = [
        ReviewFlag(
            code="ETEK_SIGN_OFF_REQUIRED",
            severity=ReviewSeverity.INFO,
            category="governance",
            regulation_ref="Cyprus ETEK Statutory Engineering Practice & EAC Plan Approval",
            message=(
                "Automated deterministic design output requires formal review, verification, "
                "and stamp by a licensed ETEK Electrical Engineer before EAC submission."
            ),
            requires_etek_signoff=True,
        )
    ]
    if extra_flags:
        review_flags.extend(extra_flags)
    review_flags.extend(prot_flags)
    review_flags.extend(eac_compliance.flags)
    if phase_balance is not None:
        review_flags.extend(phase_balance.flags)
    for sm in solved_sub_mains:
        review_flags.extend(sm.flags)
    for circ in solved_circuits:
        review_flags.extend(circ.flags)

    lightning_risk = None
    is_overhead_supply = bool(
        overrides is not None
        and overrides.eac_metadata is not None
        and overrides.eac_metadata.supply_connection_type == "overhead"
    )
    if residential_brief.include_site_works:
        lightning_risk, lps_flags = compute_lightning_risk_iec62305(
            effective_building,
            residential_brief,
            is_overhead_supply=is_overhead_supply,
        )
        review_flags.extend(lps_flags)

    pv_storage_design, pv_storage_flags = compute_pv_and_storage_engineering(
        effective_building.pv_capacity_kva,
        eac_compliance.supply_phases,
        residential_brief,
    )
    review_flags.extend(pv_storage_flags)

    has_blockers = any(f.severity == ReviewSeverity.BLOCKER for f in review_flags)

    provenance = RunProvenance(
        pipeline_version=__version__,
        standards_versions=standards.versions_map(),
        input_sha256=_compute_input_sha256(effective_building),
        eac_profile=eac_profile,
        earthing_system=earthing_system,
        timestamp_utc=datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        overrides_applied=overrides is not None,
    )

    report_language = overrides.report_language if overrides is not None else ReportLanguage.EN
    paper_size = overrides.paper_size if overrides is not None else "auto"
    drawing_scale = overrides.drawing_scale if overrides is not None else "auto"
    branding = overrides.branding if overrides is not None else None

    is_commercial = effective_building.building_type in (
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    )
    eff_ipf_ka = (
        overrides.prospective_fault_current_ka
        if (overrides is not None and overrides.prospective_fault_current_ka is not None)
        else (10.0 if (eac_compliance.ct_metering_required or is_commercial) else 6.0)
    )

    result = ElectricalDesignResult(
        provenance=provenance,
        building=effective_building,
        earthing_system=earthing_system,
        ze_or_ra_ohm=ze_or_ra_ohm,
        prospective_fault_current_ka=eff_ipf_ka,
        circuits=solved_circuits,
        sub_mains=solved_sub_mains,
        phase_balance=phase_balance,
        eac_compliance=eac_compliance,
        report_language=report_language,
        paper_size=paper_size,
        drawing_scale=drawing_scale,
        branding=branding,
        cad_layers=(
            sanitize_model_utf8(deep_clone(overrides.cad_layers))
            if (overrides is not None and overrides.cad_layers is not None)
            else None
        ),
        include_tt_main_rcd_s=(overrides.include_tt_main_rcd_s if overrides is not None else True),
        tt_main_rcd_ma=(overrides.tt_main_rcd_ma if overrides is not None else 100),
        circuit_tag_style=(overrides.circuit_tag_style if overrides is not None else "cyprus_lsp"),
        cpc_sizing_mode=cpc_mode,
        eac_metadata=overrides.eac_metadata if overrides is not None else None,
        residential_brief=residential_brief,
        lightning_risk=lightning_risk,
        pv_storage_design=pv_storage_design,
        review_flags=review_flags,
        has_blockers=has_blockers,
        etek_signoff_required=True,
    )
    from cyelec.solver.engineering.power_sources import compute_power_source_design

    power_source_design, ps_flags = compute_power_source_design(
        result,
        mv_lv_transformer_kva=overrides.mv_lv_transformer_kva if overrides is not None else None,
        standby_generator_kva=overrides.standby_generator_kva if overrides is not None else 0.0,
    )
    if power_source_design is not None:
        result = result.model_copy(update={"power_source_design": power_source_design})
    din_rail_boards = compute_din_rail_layouts(
        result,
        board_overrides=board_overrides or None,
    )
    board_ov_flags = _evaluate_board_override_flags(
        din_rail_boards, solved_sub_mains, eac_compliance, board_overrides
    )
    selectivity_analysis, sel_flags = evaluate_fault_and_selectivity(result)
    all_flags = [*tree_flags, *result.review_flags, *board_ov_flags, *ps_flags, *sel_flags]
    result = result.model_copy(
        update={
            "din_rail_boards": din_rail_boards,
            "selectivity_analysis": selectivity_analysis,
            "review_flags": all_flags,
            "has_blockers": any(f.severity == ReviewSeverity.BLOCKER for f in all_flags),
        }
    )
    return _maybe_generate_boq(result, standards, overrides, skip_boq=skip_boq)


_MISSING_MOD: object = object()

# Original stage-function references captured at import time for monkeypatch bypass safety.
_ORIG_INGEST_DXF = ingest_dxf
_ORIG_INGEST_IFC = ingest_ifc
_ORIG_INGEST_VECTOR_PDF = ingest_vector_pdf
_ORIG_CONVERT_DWG_TO_DXF = convert_dwg_to_dxf
_ORIG_COMPUTE_WET_ZONES = compute_building_wet_zones
_ORIG_PLACE_DEVICES = place_electrical_devices
_ORIG_GENERATE_CIRCUITS = generate_circuits
_ORIG_PREPARE_CONDUIT_CACHE = prepare_conduit_graph_cache
_ORIG_ROUTE_CIRCUITS = route_circuits
_ORIG_SPLIT_CIRCUITS = split_oversized_routed_circuits
_ORIG_APPLY_SUB_BOARDS = apply_sub_board_overrides
_ORIG_APPLY_CIRCUIT_TREE = apply_circuit_tree_overrides
_ORIG_APPLY_SWITCH_GROUPS = apply_switch_group_overrides
_ORIG_COMPUTE_LUMEN_CHECKS = compute_room_lumen_checks
_ORIG_ENRICH_NETWORK = enrich_specs_with_distributed_network
_ORIG_BUILD_SWITCH_LEGS = build_switch_legs
_ORIG_RUN_PHASE1 = run_phase1_pipeline
_ORIG_ASSIGN_CYPRUS_TAGS = assign_cyprus_circuit_tags
_ORIG_COUNT_LOAD_POINTS = count_circuit_load_points
_ORIG_EVAL_FAULT_SELECTIVITY = evaluate_fault_and_selectivity
_ORIG_EVAL_EAC_COMPLIANCE = evaluate_eac_compliance
_ORIG_COMPUTE_DIN_RAIL = compute_din_rail_layouts
_ORIG_BALANCE_THREE_PHASE = balance_three_phase_loads
_ORIG_SOLVE_CIRCUIT = solve_circuit
_ORIG_APPLY_CIRCUIT_OVERRIDE = _apply_circuit_override
_ORIG_SOLVE_SUBMAIN = solve_submain
_ORIG_FINALIZE_SUBMAIN_VD = finalize_submain_cumulative_vd
_ORIG_COMPUTE_LIGHTNING = compute_lightning_risk_iec62305
_ORIG_COMPUTE_PV_STORAGE = compute_pv_and_storage_engineering
_ORIG_GENERATE_BOQ = generate_boq


def _stage_cache_eligibility(
    *,
    use_cache: bool,
    defer_ambient: bool,
) -> tuple[bool, bool, bool, bool, bool]:
    if not use_cache:
        return (False, False, False, False, False)
    s1_ok = compute_building_wet_zones is _ORIG_COMPUTE_WET_ZONES
    s2_ok = s1_ok and place_electrical_devices is _ORIG_PLACE_DEVICES
    s3_ok = (
        s2_ok
        and defer_ambient
        and generate_circuits is _ORIG_GENERATE_CIRCUITS
        and prepare_conduit_graph_cache is _ORIG_PREPARE_CONDUIT_CACHE
        and route_circuits is _ORIG_ROUTE_CIRCUITS
        and split_oversized_routed_circuits is _ORIG_SPLIT_CIRCUITS
        and apply_sub_board_overrides is _ORIG_APPLY_SUB_BOARDS
        and apply_circuit_tree_overrides is _ORIG_APPLY_CIRCUIT_TREE
        and apply_switch_group_overrides is _ORIG_APPLY_SWITCH_GROUPS
        and compute_room_lumen_checks is _ORIG_COMPUTE_LUMEN_CHECKS
        and enrich_specs_with_distributed_network is _ORIG_ENRICH_NETWORK
        and build_switch_legs is _ORIG_BUILD_SWITCH_LEGS
    )
    s4_ok = (
        s3_ok
        and run_phase1_pipeline is _ORIG_RUN_PHASE1
        and assign_cyprus_circuit_tags is _ORIG_ASSIGN_CYPRUS_TAGS
        and count_circuit_load_points is _ORIG_COUNT_LOAD_POINTS
        and evaluate_fault_and_selectivity is _ORIG_EVAL_FAULT_SELECTIVITY
        and evaluate_eac_compliance is _ORIG_EVAL_EAC_COMPLIANCE
        and compute_din_rail_layouts is _ORIG_COMPUTE_DIN_RAIL
        and balance_three_phase_loads is _ORIG_BALANCE_THREE_PHASE
        and solve_circuit is _ORIG_SOLVE_CIRCUIT
        and _apply_circuit_override is _ORIG_APPLY_CIRCUIT_OVERRIDE
        and solve_submain is _ORIG_SOLVE_SUBMAIN
        and finalize_submain_cumulative_vd is _ORIG_FINALIZE_SUBMAIN_VD
        and compute_lightning_risk_iec62305 is _ORIG_COMPUTE_LIGHTNING
        and compute_pv_and_storage_engineering is _ORIG_COMPUTE_PV_STORAGE
    )
    s5_ok = s4_ok and generate_boq is _ORIG_GENERATE_BOQ
    return (s1_ok, s2_ok, s3_ok, s4_ok, s5_ok)


def _ingest_source_raw(
    source: Path,
    suffix: str,
    *,
    standards: StandardsBundle,
    building_type: BuildingType | None,
    project_name: str | None,
    tier2_fallback: RoomClassifierFallback | None,
    layer_mapping: DxfLayerMapping | None,
    use_dwg_cache: bool,
    dwg_sha256: str | None = None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    if suffix == ".dxf":
        return ingest_dxf(
            source,
            standards=standards,
            project_name=project_name,
            building_type=building_type,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
        )
    if suffix == ".dwg":
        with tempfile.TemporaryDirectory(prefix="cyelec_dwg_") as dwg_tmp:
            converted_dxf, dwg_flag = get_or_convert_dwg_to_dxf(
                source,
                Path(dwg_tmp),
                convert_fn=convert_dwg_to_dxf,
                dwg_sha256=dwg_sha256,
                use_cache=use_dwg_cache,
            )
            building, ingest_flags = ingest_dxf(
                converted_dxf,
                standards=standards,
                project_name=project_name or source.stem.replace("_", " ").title(),
                building_type=building_type,
                tier2_fallback=tier2_fallback,
                layer_mapping=layer_mapping,
            )
            building = building.model_copy(update={"source_file": str(source)})
            return building, [dwg_flag, *ingest_flags]
    if suffix == ".ifc":
        return ingest_ifc(
            source,
            standards=standards,
            project_name=project_name,
            building_type=building_type,
            tier2_fallback=tier2_fallback,
        )
    if suffix == ".pdf":
        return ingest_vector_pdf(
            source,
            standards=standards,
            project_name=project_name,
            building_type=building_type,
        )
    raise ValueError(
        f"Unsupported architectural input format: '{suffix}' (use .dxf / .dwg / .ifc / vector .pdf)"
    )


def _s0_cache_key_for_path(
    source: Path,
    suffix: str,
    *,
    standards: StandardsBundle,
    standards_dir: Path | None,
    building_type: BuildingType | None,
    project_name: str | None,
    tier2_fallback: RoomClassifierFallback | None,
    layer_mapping: DxfLayerMapping | None,
    use_cache: bool,
) -> tuple[str | None, str | None]:
    if not use_cache or tier2_fallback is not None:
        return None, None
    if suffix == ".ifc" and sys.modules.get("ifcopenshell", _MISSING_MOD) is None:
        return None, None
    fn_ok = (
        (suffix == ".dxf" and ingest_dxf is _ORIG_INGEST_DXF)
        or (
            suffix == ".dwg"
            and ingest_dxf is _ORIG_INGEST_DXF
            and convert_dwg_to_dxf is _ORIG_CONVERT_DWG_TO_DXF
            and not is_dwg_bridge_patched(convert_dwg_to_dxf)
        )
        or (suffix == ".ifc" and ingest_ifc is _ORIG_INGEST_IFC)
        or (suffix == ".pdf" and ingest_vector_pdf is _ORIG_INGEST_VECTOR_PDF)
    )
    if not fn_ok or not source.is_file():
        return None, None
    conv_key: str | None = None
    if suffix == ".dwg":
        conv_key = resolve_dwg_converter_key()
        if conv_key is None:
            return None, None
    try:
        file_sha = compute_file_sha256(source)
    except OSError:
        return None, None
    std_fp = standards_fingerprint(standards, standards_dir)
    bt_val = building_type.value if building_type is not None else None
    lm_key = canonical_layer_mapping_key(layer_mapping) if suffix in (".dxf", ".dwg") else None
    eff_proj = (
        project_name or source.stem.replace("_", " ").title() if suffix == ".dwg" else project_name
    )
    cache_key = canonical_sha256(
        (suffix, file_sha, conv_key, std_fp, lm_key, bt_val, eff_proj, source.name)
    )
    return cache_key, file_sha


def _ingest_with_agent(
    source: Path,
    *,
    building_type: BuildingType | None,
    project_name: str | None,
    agent_provider: PlanVisionProvider | None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    cfg = load_agent_config_from_env()
    if agent_provider is not None and cfg.mode == "off":
        cfg = cfg.model_copy(update={"mode": "opt_in"})
    res = reconstruct_plan_agentic(
        source,
        project_name=project_name,
        building_type=building_type,
        config=cfg,
        provider=agent_provider,
    )
    return res.building, res.flags


def _ingest_source_s0(
    source: Path | BuildingModel,
    *,
    standards: StandardsBundle,
    standards_dir: Path | None,
    building_type: BuildingType | None,
    project_name: str | None,
    tier2_fallback: RoomClassifierFallback | None,
    layer_mapping: DxfLayerMapping | None,
    use_cache: bool,
    ingest_mode: Literal["deterministic", "auto", "agent"] = "deterministic",
    agent_provider: PlanVisionProvider | None = None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    if not isinstance(source, Path):
        return source, []
    suffix = source.suffix.lower()
    if ingest_mode == "agent" or (
        ingest_mode == "auto" and suffix in (".png", ".jpg", ".jpeg", ".webp")
    ):
        return _ingest_with_agent(
            source,
            building_type=building_type,
            project_name=project_name,
            agent_provider=agent_provider,
        )
    if suffix not in (".dxf", ".dwg", ".ifc", ".pdf"):
        raise ValueError(
            f"Unsupported architectural input format: '{suffix}' "
            "(use .dxf / .dwg / .ifc / vector .pdf)"
        )
    cache_key, file_sha = _s0_cache_key_for_path(
        source,
        suffix,
        standards=standards,
        standards_dir=standards_dir,
        building_type=building_type,
        project_name=project_name,
        tier2_fallback=tier2_fallback,
        layer_mapping=layer_mapping,
        use_cache=use_cache,
    )
    if cache_key is not None:
        cached = S0_FILE_CACHE.get(cache_key)
        if cached is not None:
            bldg = deep_clone(cached.building).model_copy(update={"source_file": str(source)})
            flags = [f.model_copy() for f in cached.flags]
            return bldg, flags

    try:
        building, ingest_flags = _ingest_source_raw(
            source,
            suffix,
            standards=standards,
            building_type=building_type,
            project_name=project_name,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
            use_dwg_cache=use_cache,
            dwg_sha256=file_sha,
        )
    except ValueError:
        if (
            ingest_mode == "auto"
            and suffix != ".ifc"
            and (agent_provider is not None or is_agent_ingest_available())
        ):
            return _ingest_with_agent(
                source,
                building_type=building_type,
                project_name=project_name,
                agent_provider=agent_provider,
            )
        raise
    if (
        ingest_mode == "auto"
        and not building.rooms
        and suffix != ".ifc"
        and (agent_provider is not None or is_agent_ingest_available())
    ):
        return _ingest_with_agent(
            source,
            building_type=building_type,
            project_name=project_name,
            agent_provider=agent_provider,
        )
    if cache_key is not None:
        S0_FILE_CACHE.put(
            cache_key,
            S0FileCheckpoint(
                building=deep_clone(building),
                flags=tuple(f.model_copy() for f in ingest_flags),
            ),
        )
    return building, ingest_flags


def _compute_s1_stage(
    base_building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    eac_profile: EacProfile,
) -> S1Checkpoint:
    b1, room_type_flags = _apply_s1_room_type_overrides(base_building, overrides, standards)
    wet_zones = compute_building_wet_zones(b1, standards, eac_profile=eac_profile)
    wz_flags = _wet_room_missing_fixture_flags(b1, wet_zones)
    return S1Checkpoint(
        building_s1=b1,
        room_type_flags=tuple(room_type_flags),
        wet_zones=tuple(wet_zones),
        wet_zone_flags=tuple(wz_flags),
    )


def _compute_s2_stage(
    s1: S1Checkpoint,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> S2Checkpoint:
    b2, s2_ov_flags = _apply_s2_building_overrides(s1.building_s1, overrides)
    residential_brief = (
        overrides.residential_brief
        if (overrides is not None and overrides.residential_brief is not None)
        else ResidentialSystemsBrief()
    )
    placed_devices, placement_flags = place_electrical_devices(
        b2,
        list(s1.wet_zones),
        standards,
        brief=residential_brief,
        meter_override=overrides.meter_location_override_mm if overrides is not None else None,
        earth_pit_override=(
            overrides.earth_pit_location_override_mm if overrides is not None else None
        ),
        telecom_override=(
            overrides.telecom_location_override_mm if overrides is not None else None
        ),
    )
    # Preserve exact cold flag order: room-type, ceiling/DB/anchor, wet-zone, placement.
    s2_flags = (*s1.room_type_flags, *s2_ov_flags, *s1.wet_zone_flags, *placement_flags)
    return S2Checkpoint(
        building_s2=b2,
        wet_zones=s1.wet_zones,
        placed_devices=tuple(placed_devices),
        s2_flags=s2_flags,
    )


def _compute_s3_stage(
    s2: S2Checkpoint,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    *,
    s2_graph_key: str | None,
    defer_ambient: bool,
) -> S3Checkpoint:
    s3_updates: dict[str, object] = {
        "device_rotation_overrides_deg": {},
        "device_label_overrides": {},
        "room_label_overrides": {},
    }
    if defer_ambient:
        s3_updates["ambient_temp_c"] = None
    s3_overrides = overrides.model_copy(update=s3_updates) if overrides is not None else None

    placed_devices, explicit_circuit_map, dev_ov_flags = _apply_device_overrides(
        s2.building_s2, list(s2.placed_devices), s3_overrides, wet_zones=list(s2.wet_zones)
    )
    rot_flag_index = len(s2.s2_flags) + _count_pre_rotation_dev_flags(dev_ov_flags)
    flags: list[ReviewFlag] = [*s2.s2_flags, *dev_ov_flags]

    specs = generate_circuits(s2.building_s2, standards, overrides=s3_overrides)
    # Checked-out graphs are intentionally dropped (not checked back in) if routing raises.
    conduit_cache = S2_GRAPH_POOL.checkout(s2_graph_key) if s2_graph_key is not None else None
    if conduit_cache is None:
        conduit_cache = prepare_conduit_graph_cache(s2.building_s2, placed_devices)

    bound_devices, routed_circuits, routing_flags = route_circuits(
        s2.building_s2,
        specs,
        placed_devices,
        explicit_circuit_map=explicit_circuit_map or None,
        graph_cache=conduit_cache,
    )
    routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    split_candidates: set[str] = set()
    for _ in range(2):
        split_candidates.update(
            _oversized_split_candidates(s2.building_s2, specs, routed_lengths_m, s3_overrides)
        )
        specs, split_flags, did_split = split_oversized_routed_circuits(
            s2.building_s2, specs, routed_lengths_m, standards, overrides=s3_overrides
        )
        if not did_split:
            break
        flags.extend(split_flags)
        bound_devices, routed_circuits, routing_flags = route_circuits(
            s2.building_s2,
            specs,
            placed_devices,
            explicit_circuit_map=explicit_circuit_map or None,
            graph_cache=conduit_cache,
        )
        routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    b3, sb_flags = apply_sub_board_overrides(s2.building_s2, s3_overrides)
    flags.extend(sb_flags)
    specs, tree_flags = apply_circuit_tree_overrides(
        b3,
        specs,
        s3_overrides,
        u0_v=standards.eac_rules.system_nominal.u0_v,
        ul_v=standards.eac_rules.system_nominal.ul_v,
    )
    if sb_flags or tree_flags:
        flags.extend(tree_flags)
        db_moved = b3.db_anchor.location_mm != s2.building_s2.db_anchor.location_mm
        bound_devices, routed_circuits, routing_flags = route_circuits(
            b3,
            specs,
            placed_devices,
            explicit_circuit_map=explicit_circuit_map or None,
            graph_cache=None if db_moved else conduit_cache,
        )
        routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    if s2_graph_key is not None:
        S2_GRAPH_POOL.checkin(s2_graph_key, conduit_cache)  # skipped on exception by design

    flags.extend(routing_flags)
    lumen_checks, lux_flags = compute_room_lumen_checks(b3, bound_devices)
    flags.extend(lux_flags)

    # Disjoint CircuitSpec fields from _apply_corridor_containment_grouping (runs in S4).
    specs = enrich_specs_with_distributed_network(b3, specs, bound_devices, routed_circuits)
    switch_legs = build_switch_legs(bound_devices)

    frozen_candidates = frozenset(split_candidates)
    ov_keys = (
        frozenset(overrides.circuit_overrides.keys()) if overrides is not None else frozenset()
    )
    return S3Checkpoint(
        building_s3=b3,
        wet_zones=s2.wet_zones,
        specs_s3=tuple(specs),
        bound_devices=tuple(bound_devices),
        switch_legs=tuple(switch_legs),
        routed_circuits=tuple(routed_circuits),
        routed_lengths_m=routed_lengths_m,
        lumen_checks=tuple(lumen_checks),
        s3_flags=tuple(flags),
        rot_flag_index=rot_flag_index,
        split_candidates=frozen_candidates,
        protected_mask=ov_keys & frozen_candidates,
    )


def _compute_s4_stage(
    s3: S3Checkpoint,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    standards_dir: Path | None,
    *,
    defer_ambient: bool,
) -> S4Checkpoint:
    specs = _apply_s4_ambient_patch(s3.specs_s3, overrides, defer_ambient=defer_ambient)
    specs, grouping_flags = _apply_corridor_containment_grouping(
        s3.building_s3, specs, list(s3.routed_circuits), overrides, standards
    )
    s4_flags = [*s3.s3_flags, *grouping_flags]
    eff_overrides = _strip_s6_fields_for_cache(overrides)
    design = run_phase1_pipeline(
        s3.building_s3,
        overrides=eff_overrides,
        standards_dir=standards_dir,
        routed_lengths_m=dict(s3.routed_lengths_m),
        extra_flags=s4_flags,
        precomputed_specs=specs,
        skip_boq=True,
        bound_devices=list(s3.bound_devices),
    )
    design = design.model_copy(update={"lumen_checks": list(s3.lumen_checks)})
    total_conduit_m = round(sum(c.spec.length_m for c in design.circuits), 2)
    return S4Checkpoint(
        design_s4=design,
        wet_zones=s3.wet_zones,
        bound_devices=s3.bound_devices,
        switch_legs=s3.switch_legs,
        routed_circuits=s3.routed_circuits,
        s4_flags=tuple(s4_flags),
        total_conduit_m=total_conduit_m,
        rot_flag_index=s3.rot_flag_index,
    )


def _compute_s5_stage(
    s4: S4Checkpoint,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> S5Checkpoint:
    spatial = SpatialLayoutResult(
        wet_zones=list(s4.wet_zones),
        devices=list(s4.bound_devices),
        switch_legs=list(s4.switch_legs),
        routed_circuits=list(s4.routed_circuits),
        total_conduit_m=s4.total_conduit_m,
        flags=list(s4.s4_flags),
    )
    refreshed_boq = generate_boq(
        s4.design_s4,
        standards,
        spatial=spatial,
        rate_overrides=overrides.boq_rate_overrides if overrides is not None else None,
        tender_blank_rates=overrides.tender_boq_blank_rates if overrides is not None else False,
        pricing_mode=overrides.boq_pricing_mode if overrides is not None else "itemized",
    )
    design_s5 = s4.design_s4.model_copy(update={"boq": refreshed_boq})
    raw_ids = [d.device_id for d in s4.bound_devices]
    clean = sanitize_model_utf8(Phase2DesignResult(design=design_s5, spatial=spatial))
    raw_device_ids = (
        tuple(raw_ids)
        if any(
            raw_id != clean_d.device_id
            for raw_id, clean_d in zip(raw_ids, clean.spatial.devices, strict=True)
        )
        else None
    )
    return S5Checkpoint(
        design_s5=clean.design,
        spatial_s5=clean.spatial,
        rot_flag_index=s4.rot_flag_index,
        raw_device_ids=raw_device_ids,
    )


def _run_phase2_uncached(
    source: Path | BuildingModel,
    *,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    standards_dir: Path | None,
    eac_profile: EacProfile,
    building_type: BuildingType | None,
    project_name: str | None,
    tier2_fallback: RoomClassifierFallback | None,
    layer_mapping: DxfLayerMapping | None,
    extra_flags: list[ReviewFlag] | None,
    ingest_mode: Literal["deterministic", "auto", "agent"] = "deterministic",
    agent_provider: PlanVisionProvider | None = None,
) -> Phase2DesignResult:
    """Direct uncached Phase 2 execution (zero cache reads or writes)."""
    spatial_flags: list[ReviewFlag] = list(extra_flags) if extra_flags else []
    if isinstance(source, Path):
        building, ingest_flags = _ingest_source_s0(
            source,
            standards=standards,
            standards_dir=standards_dir,
            building_type=building_type,
            project_name=project_name,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
            use_cache=False,
            ingest_mode=ingest_mode,
            agent_provider=agent_provider,
        )
        spatial_flags.extend(ingest_flags)
    else:
        building = source

    building, ov_flags = _apply_building_overrides(building, overrides, standards)
    spatial_flags.extend(ov_flags)

    wet_zones = compute_building_wet_zones(building, standards, eac_profile=eac_profile)
    spatial_flags.extend(_wet_room_missing_fixture_flags(building, wet_zones))

    residential_brief = (
        overrides.residential_brief
        if (overrides is not None and overrides.residential_brief is not None)
        else ResidentialSystemsBrief()
    )
    placed_devices, placement_flags = place_electrical_devices(
        building,
        wet_zones,
        standards,
        brief=residential_brief,
        meter_override=overrides.meter_location_override_mm if overrides is not None else None,
        earth_pit_override=(
            overrides.earth_pit_location_override_mm if overrides is not None else None
        ),
        telecom_override=(
            overrides.telecom_location_override_mm if overrides is not None else None
        ),
    )
    spatial_flags.extend(placement_flags)

    placed_devices, explicit_circuit_map, dev_ov_flags = _apply_device_overrides(
        building, placed_devices, overrides, wet_zones=wet_zones
    )
    spatial_flags.extend(dev_ov_flags)

    specs = generate_circuits(building, standards, overrides=overrides)
    conduit_cache = prepare_conduit_graph_cache(building, placed_devices)
    bound_devices, routed_circuits, routing_flags = route_circuits(
        building,
        specs,
        placed_devices,
        explicit_circuit_map=explicit_circuit_map or None,
        graph_cache=conduit_cache,
    )
    routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    for _ in range(2):
        specs, split_flags, did_split = split_oversized_routed_circuits(
            building, specs, routed_lengths_m, standards, overrides=overrides
        )
        if not did_split:
            break
        spatial_flags.extend(split_flags)
        bound_devices, routed_circuits, routing_flags = route_circuits(
            building,
            specs,
            placed_devices,
            explicit_circuit_map=explicit_circuit_map or None,
            graph_cache=conduit_cache,
        )
        routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    prev_db_loc = building.db_anchor.location_mm
    building, sb_flags = apply_sub_board_overrides(building, overrides)
    spatial_flags.extend(sb_flags)
    specs, tree_flags = apply_circuit_tree_overrides(
        building,
        specs,
        overrides,
        u0_v=standards.eac_rules.system_nominal.u0_v,
        ul_v=standards.eac_rules.system_nominal.ul_v,
    )
    if sb_flags or tree_flags:
        spatial_flags.extend(tree_flags)
        db_moved = building.db_anchor.location_mm != prev_db_loc
        bound_devices, routed_circuits, routing_flags = route_circuits(
            building,
            specs,
            placed_devices,
            explicit_circuit_map=explicit_circuit_map or None,
            graph_cache=None if db_moved else conduit_cache,
        )
        routed_lengths_m = {rc.circuit_id: rc.total_routed_length_m for rc in routed_circuits}

    spatial_flags.extend(routing_flags)
    lumen_checks, lux_flags = compute_room_lumen_checks(building, bound_devices)
    spatial_flags.extend(lux_flags)

    specs, grouping_flags = _apply_corridor_containment_grouping(
        building, specs, routed_circuits, overrides, standards
    )
    spatial_flags.extend(grouping_flags)
    specs = enrich_specs_with_distributed_network(building, specs, bound_devices, routed_circuits)

    design = run_phase1_pipeline(
        building,
        overrides=overrides,
        standards_dir=standards_dir,
        routed_lengths_m=routed_lengths_m,
        extra_flags=spatial_flags,
        precomputed_specs=specs,
        skip_boq=True,
        bound_devices=bound_devices,
    )
    total_conduit_m = round(sum(c.spec.length_m for c in design.circuits), 2)
    spatial = SpatialLayoutResult(
        wet_zones=wet_zones,
        devices=bound_devices,
        switch_legs=build_switch_legs(bound_devices),
        routed_circuits=routed_circuits,
        total_conduit_m=total_conduit_m,
        flags=spatial_flags,
    )
    design = design.model_copy(update={"lumen_checks": lumen_checks})
    refreshed_boq = generate_boq(
        design,
        standards,
        spatial=spatial,
        rate_overrides=overrides.boq_rate_overrides if overrides is not None else None,
        tender_blank_rates=overrides.tender_boq_blank_rates if overrides is not None else False,
        pricing_mode=overrides.boq_pricing_mode if overrides is not None else "itemized",
    )
    design = design.model_copy(update={"boq": refreshed_boq})
    if overrides is not None:
        if overrides.device_label_overrides:
            spatial = spatial.model_copy(
                update={
                    "devices": _apply_s6_device_labels(
                        spatial.devices, overrides.device_label_overrides
                    )
                }
            )
        if overrides.room_label_overrides:
            bldg_lbl, lumen_lbl = _apply_s6_room_labels(
                design.building, list(design.lumen_checks), overrides.room_label_overrides
            )
            design = design.model_copy(update={"building": bldg_lbl, "lumen_checks": lumen_lbl})
    return sanitize_model_utf8(Phase2DesignResult(design=design, spatial=spatial))


def _resolve_s1_to_s4(
    caller_building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    standards_dir: Path | None,
    eac_profile: EacProfile,
    keys: tuple[str, str, str, str, str, frozenset[str]],
    *,
    defer_ambient: bool,
) -> S4Checkpoint:
    s1_key, s2_key, s2_graph_key, s3_base_key, s4_key, ov_keys = keys

    s4 = S4_CACHE.get(s4_key)
    if s4 is not None:
        return s4

    isolated_ov = deep_clone(overrides) if overrides is not None else None
    s3 = S3_CACHE.get(s3_base_key, ov_keys)
    if s3 is None:
        s2 = S2_CACHE.get(s2_key)
        if s2 is None:
            s1 = S1_CACHE.get(s1_key)
            if s1 is None:
                base_bldg = deep_clone(_strip_ephemeral_building_fields(caller_building))
                s1 = _compute_s1_stage(base_bldg, isolated_ov, standards, eac_profile)
                S1_CACHE.put(s1_key, s1)
            s2 = _compute_s2_stage(s1, isolated_ov, standards)
            S2_CACHE.put(s2_key, s2)
        s3 = _compute_s3_stage(
            s2,
            isolated_ov,
            standards,
            s2_graph_key=s2_graph_key,
            defer_ambient=defer_ambient,
        )
        S3_CACHE.put(s3_base_key, s3)

    s4 = _compute_s4_stage(
        s3,
        isolated_ov,
        standards,
        standards_dir,
        defer_ambient=defer_ambient,
    )
    S4_CACHE.put(s4_key, s4)
    return s4


def run_phase2_pipeline(
    source: Path | BuildingModel,
    *,
    overrides: DesignOverrides | None = None,
    standards_dir: Path | None = None,
    building_type: BuildingType | None = None,
    project_name: str | None = None,
    tier2_fallback: RoomClassifierFallback | None = None,
    layer_mapping: DxfLayerMapping | None = None,
    extra_flags: list[ReviewFlag] | None = None,
    use_cache: bool = True,
    ingest_mode: Literal["deterministic", "auto", "agent"] = "deterministic",
    agent_provider: PlanVisionProvider | None = None,
) -> Phase2DesignResult:
    """Execute Phase 2 pipeline with optional incremental S0-S6 SHA-256 session caching."""
    standards = load_standards(standards_dir)
    eac_profile: EacProfile = (
        overrides.eac_profile
        if (overrides is not None and overrides.eac_profile is not None)
        else standards.eac_rules.default_profile
    )

    if not use_cache:
        return _run_phase2_uncached(
            source,
            overrides=overrides,
            standards=standards,
            standards_dir=standards_dir,
            eac_profile=eac_profile,
            building_type=building_type,
            project_name=project_name,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
            extra_flags=extra_flags,
            ingest_mode=ingest_mode,
            agent_provider=agent_provider,
        )

    # S0: Architectural ingestion (DXF / DWG / IFC / vector PDF / optional Agentic Plan-to-CAD)
    caller_building, ingest_flags = _ingest_source_s0(
        source,
        standards=standards,
        standards_dir=standards_dir,
        building_type=building_type,
        project_name=project_name,
        tier2_fallback=tier2_fallback,
        layer_mapping=layer_mapping,
        use_cache=True,
        ingest_mode=ingest_mode,
        agent_provider=agent_provider,
    )
    prefix_flags: list[ReviewFlag] = [*(extra_flags or ()), *ingest_flags]

    amb = overrides.ambient_temp_c if overrides is not None else None
    defer_ambient = amb is None or (
        isinstance(amb, int) and not isinstance(amb, bool) and 10 <= amb <= 70
    )
    _s1_ok, _s2_ok, _s3_ok, s4_ok, s5_ok = _stage_cache_eligibility(
        use_cache=True, defer_ambient=defer_ambient
    )
    keys = build_stage_keys(caller_building, overrides, standards, standards_dir)

    # Top-down probe: S5 hit goes straight to S6 presentation/rotation replay.
    if s5_ok:
        s5_hit = S5_CACHE.get(keys.s5_key)
        if s5_hit is not None:
            record_s6_hit()
            return _replay_s6_stage(
                s5_hit.design_s5,
                s5_hit.spatial_s5,
                rot_flag_index=s5_hit.rot_flag_index,
                caller_building=caller_building,
                overrides=overrides,
                prefix_flags=prefix_flags,
                raw_device_ids=s5_hit.raw_device_ids,
            )

    # If an S4 stage function is monkeypatched, preserve exact uncached S4-S5 spy behavior.
    if not s4_ok:
        return _run_phase2_uncached(
            caller_building,
            overrides=overrides,
            standards=standards,
            standards_dir=standards_dir,
            eac_profile=eac_profile,
            building_type=building_type,
            project_name=project_name,
            tier2_fallback=tier2_fallback,
            layer_mapping=layer_mapping,
            extra_flags=prefix_flags,
        )

    s4 = _resolve_s1_to_s4(
        caller_building,
        overrides,
        standards,
        standards_dir,
        eac_profile,
        (
            keys.s1_key,
            keys.s2_key,
            keys.s2_graph_key,
            keys.s3_base_key,
            keys.s4_key,
            keys.circuit_override_keys,
        ),
        defer_ambient=defer_ambient,
    )

    if s5_ok:
        s5 = _compute_s5_stage(s4, overrides, standards)
        S5_CACHE.put(keys.s5_key, s5)
        return _replay_s6_stage(
            s5.design_s5,
            s5.spatial_s5,
            rot_flag_index=s5.rot_flag_index,
            caller_building=caller_building,
            overrides=overrides,
            prefix_flags=prefix_flags,
            raw_device_ids=s5.raw_device_ids,
        )

    # S5 bypassed (e.g. generate_boq monkeypatched): materialize full result & invoke live BOQ.
    raw_spatial = SpatialLayoutResult(
        wet_zones=list(s4.wet_zones),
        devices=list(s4.bound_devices),
        switch_legs=list(s4.switch_legs),
        routed_circuits=list(s4.routed_circuits),
        total_conduit_m=s4.total_conduit_m,
        flags=list(s4.s4_flags),
    )
    replayed = _replay_s6_stage(
        s4.design_s4,
        raw_spatial,
        rot_flag_index=s4.rot_flag_index,
        caller_building=caller_building,
        overrides=overrides,
        prefix_flags=prefix_flags,
    )
    live_boq = generate_boq(
        replayed.design,
        standards,
        spatial=replayed.spatial,
        rate_overrides=overrides.boq_rate_overrides if overrides is not None else None,
        tender_blank_rates=overrides.tender_boq_blank_rates if overrides is not None else False,
        pricing_mode=overrides.boq_pricing_mode if overrides is not None else "itemized",
    )
    return sanitize_model_utf8(
        Phase2DesignResult(
            design=replayed.design.model_copy(update={"boq": live_boq}),
            spatial=replayed.spatial,
        )
    )


def export_phase1_deliverables(
    result: ElectricalDesignResult,
    out_dir: Path,
    *,
    spatial: SpatialLayoutResult | None = None,
    include_xlsx: bool = True,
) -> dict[str, Path]:
    """Write JSON snapshot, formula-backed Excel, CSVs, Markdown, and A4-landscape HTML outputs."""
    return _export_phase1_deliverables_impl(
        result,
        out_dir,
        spatial=spatial,
        include_xlsx=include_xlsx,
        export_load_schedule_xlsx_fn=export_load_schedule_xlsx,
    )


def export_phase2_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
) -> dict[str, Path]:
    """Write all Phase 1 deliverables plus spatial_layout.json and electrical_layout.dxf."""
    return _export_phase2_deliverables_impl(
        result,
        out_dir,
        source_dxf_path=source_dxf_path,
        allowed_underlay_dir=allowed_underlay_dir,
        export_load_schedule_xlsx_fn=export_load_schedule_xlsx,
        export_electrical_layout_dxf_fn=export_electrical_layout_dxf,
    )


def export_phase3_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    run_qet_subprocess: bool = False,
    export_pdf: bool = False,
    include_per_floor_pdfs: bool = True,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
) -> dict[str, Path]:
    """Write complete Turnkey Cyprus EAC & Tender Pack: E-100..E-301 DXF/SVG/PDF + 10-sec BOQ."""
    return _export_phase3_deliverables_impl(
        result,
        out_dir,
        run_qet_subprocess=run_qet_subprocess,
        export_pdf=export_pdf,
        include_per_floor_pdfs=include_per_floor_pdfs,
        source_dxf_path=source_dxf_path,
        allowed_underlay_dir=allowed_underlay_dir,
        export_load_schedule_xlsx_fn=export_load_schedule_xlsx,
        export_electrical_layout_dxf_fn=export_electrical_layout_dxf,
        export_eac_application_form_fn=export_eac_application_form,
        export_svg_sheet_to_pdf_fn=export_svg_sheet_to_pdf,
        convert_dwg_to_dxf_fn=convert_dwg_to_dxf,
    )
