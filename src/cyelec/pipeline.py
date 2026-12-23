"""Stateless end-to-end Phase 1 & Phase 2 electrical engineering pipeline orchestrator."""

from __future__ import annotations

import hashlib
import math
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
    Point2D,
    RoomType,
    SubBoardSpec,
)
from cyelec.models.electrical import (
    BoardOverride,
    CircuitCategory,
    CircuitOverride,
    CircuitSpec,
    DesignOverrides,
    DinRailBoardLayout,
    EacComplianceResult,
    EacProfile,
    EacProjectMetadata,
    EarthingSystem,
    ElectricalDesignResult,
    PhaseAssignment,
    PhaseBalanceResult,
    ReportLanguage,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
    RoomLumenCheck,
    RunProvenance,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.models.spatial import (
    DeviceType,
    Phase2DesignResult,
    PlacedDevice,
    RoomWetZones,
    RoutedCircuit,
    SpatialLayoutResult,
)
from cyelec.render.board_designs import export_board_designs_deliverables
from cyelec.render.calc_report import export_calc_reports
from cyelec.render.cyprus_sheets import export_cyprus_sheets_deliverables
from cyelec.render.details_dxf import export_details_notes
from cyelec.render.eac_forms import export_eac_application_form
from cyelec.render.eac_pack import (
    FileDigestCache,
    render_eac_submission_pack_html,
    write_deliverables_manifest,
)
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.layout_dxf import (
    export_electrical_layout_dxf,
    export_phase3_discipline_dxfs,
)
from cyelec.render.pdf_export import (
    export_html_files_to_pdf_batch,
    export_html_to_pdf,
    export_svg_pages_to_pdf,
    export_svg_sheet_to_pdf,
    export_svg_sheets_to_pdf_batch,
)
from cyelec.render.qet_bridge import export_qet_project, render_qet_via_subprocess
from cyelec.render.riser_dxf import export_riser_and_db_deliverables
from cyelec.render.schedule_xlsx import (
    export_boq_csv,
    export_load_schedule_csv,
    export_load_schedule_xlsx,
)
from cyelec.render.selectivity_svg import export_selectivity_deliverables
from cyelec.render.site_plan_dxf import export_site_plan_deliverables
from cyelec.render.sld import export_sld_deliverables
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.session_cache import (
    ALL_KNOWN_EAC_METADATA_FIELDS,
    S0_FILE_CACHE,
    S1_CACHE,
    S2_CACHE,
    S2_GRAPH_POOL,
    S3_CACHE,
    S4_CACHE,
    S5_CACHE,
    S6_EAC_METADATA_FIELDS,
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
    apply_single_sub_board_override,
    apply_sub_board_overrides,
    apply_switch_group_overrides,
)
from cyelec.spatial.placement import build_switch_legs, place_electrical_devices
from cyelec.spatial.router import prepare_conduit_graph_cache, route_circuits
from cyelec.spatial.wet_zones import compute_building_wet_zones
from cyelec.standards_loader import StandardsBundle, load_standards
from cyelec.text_clean import clean_utf8_text, sanitize_model_utf8


def _compute_input_sha256(building: BuildingModel) -> str:
    if building.source_sha256:
        return building.source_sha256
    clean_building = sanitize_model_utf8(building)
    canonical = clean_building.model_dump_json(exclude_none=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _requires_three_phase_supply(
    building: BuildingModel,
    specs: list[CircuitSpec],
    standards: StandardsBundle,
    pv_kva: float,
) -> bool:
    sr = standards.eac_rules.supply_rules
    if building.building_type in sr.mandatory_three_phase_building_types:
        return True
    if pv_kva > sr.pv_three_phase_threshold_kva:
        return True
    total_div_kva = sum(s.diversified_load_w / (1000.0 * s.power_factor) for s in specs)
    if total_div_kva > sr.single_phase_max_kva:
        return True
    return any(s.is_three_phase for s in specs)


_COMMERCIAL_BUILDING_TYPES: frozenset[BuildingType] = frozenset(
    {
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    }
)


def _is_commercial_hvac_circuit(spec: CircuitSpec) -> bool:
    """Return True when a commercial circuit belongs on the 3P mechanical board (SDB-HVAC)."""
    return spec.category == CircuitCategory.HVAC_3P or (
        spec.is_three_phase
        and (spec.design_current_ib_a >= 25.0 or (spec.min_breaker_in_a or 0) >= 32)
    )


def _resolve_commercial_functional_subboards(
    building: BuildingModel,
    raw_specs: list[CircuitSpec],
    effective_specs: list[CircuitSpec],
    phase_balance: PhaseBalanceResult | None,
    overrides: DesignOverrides | None,
) -> tuple[list[SubBoardSpec], list[CircuitSpec], list[CircuitSpec]]:
    """Promote >100A single-floor commercial circuits onto real SDB-LP & SDB-HVAC sub-boards."""
    if building.sub_boards or building.building_type not in _COMMERCIAL_BUILDING_TYPES:
        return list(building.sub_boards), raw_specs, effective_specs
    peak_a = phase_balance.max_phase_current_a if phase_balance is not None else 0.0
    min_bkr = (
        overrides.min_main_breaker_a
        if (overrides is not None and overrides.min_main_breaker_a is not None)
        else 0
    )
    if peak_a <= 100.0 and min_bkr <= 100:
        return list(building.sub_boards), raw_specs, effective_specs

    mdb_id = building.db_anchor.id
    loc = building.db_anchor.location_mm
    has_hvac = any(_is_commercial_hvac_circuit(s) for s in effective_specs)

    def _reboard(specs: list[CircuitSpec]) -> list[CircuitSpec]:
        return [
            s.model_copy(
                update={
                    "board_id": "SDB-HVAC"
                    if (has_hvac and _is_commercial_hvac_circuit(s))
                    else "SDB-LP"
                }
            )
            for s in specs
        ]

    sub_specs: list[SubBoardSpec] = [
        SubBoardSpec(
            board_id="SDB-LP",
            floor="GF / LIGHTING & POWER",
            parent_board_id=mdb_id,
            location_mm=loc,
            submain_length_m=8.0,
            is_three_phase=True,
        )
    ]
    if has_hvac:
        sub_specs.append(
            SubBoardSpec(
                board_id="SDB-HVAC",
                floor="PLANT / 3P HVAC",
                parent_board_id=mdb_id,
                location_mm=loc,
                submain_length_m=12.0,
                is_three_phase=True,
            )
        )
    return sub_specs, _reboard(raw_specs), _reboard(effective_specs)


def _assign_board_way_refs(
    circuits: list[SolvedCircuit],
    *,
    is_three_phase_supply: bool,
    sub_mains_by_board: dict[str, SolvedSubMain],
) -> list[SolvedCircuit]:
    """Assign official Cyprus HMY 58.18-1 per-board circuit way references (1L1, 1L2, ..., TP1)."""
    ph_counts: dict[tuple[str, str], int] = {}
    tp_counts: dict[str, int] = {}
    sp_counts: dict[str, int] = {}
    out: list[SolvedCircuit] = []
    for c in circuits:
        bid = c.spec.board_id
        sm = sub_mains_by_board.get(bid)
        board_is_3p = sm.is_three_phase if sm is not None else is_three_phase_supply
        if c.spec.is_three_phase or c.phase == PhaseAssignment.THREE_PHASE:
            tp_counts[bid] = tp_counts.get(bid, 0) + 1
            way_ref = f"TP{tp_counts[bid]}"
        elif board_is_3p:
            key = (bid, c.phase.value)
            ph_counts[key] = ph_counts.get(key, 0) + 1
            way_ref = f"{ph_counts[key]}{c.phase.value}"
        else:
            sp_counts[bid] = sp_counts.get(bid, 0) + 1
            way_ref = f"{sp_counts[bid]}/L1"
        out.append(c.model_copy(update={"board_way_ref": way_ref}))
    return out


def _balance_apartment_block_per_meter(
    building: BuildingModel,
    effective_specs: list[CircuitSpec],
    *,
    imbalance_target_pct: float,
) -> PhaseBalanceResult:
    """Balance each independent EAC meter (M-COM and each flat DB) separately across L1/L2/L3."""
    com_specs = [
        s for s in effective_specs if s.board_id in ("DB-COM", "DB-EV", building.db_anchor.id)
    ]
    flat_boards = sorted(
        {
            s.board_id
            for s in effective_specs
            if s.board_id not in ("DB-COM", "DB-EV", building.db_anchor.id)
        }
    )
    merged_assign: dict[str, PhaseAssignment] = {}
    tot_a: dict[Literal["L1", "L2", "L3"], float] = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
    tot_kw: dict[Literal["L1", "L2", "L3"], float] = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
    bal_flags: list[ReviewFlag] = []
    groups = ([com_specs] if com_specs else []) + [
        [s for s in effective_specs if s.board_id == fb] for fb in flat_boards
    ]
    for grp in groups:
        if not grp:
            continue
        gb = balance_three_phase_loads(grp, imbalance_target_pct=imbalance_target_pct)
        merged_assign.update(gb.assignments)
        for ph_k in ("L1", "L2", "L3"):
            tot_a[ph_k] = round(tot_a[ph_k] + gb.phase_currents_a[ph_k], 2)
            tot_kw[ph_k] = round(tot_kw[ph_k] + gb.phase_power_kw[ph_k], 3)
        bal_flags.extend(gb.flags)
    vals = list(tot_a.values())
    max_a, min_a = max(vals), min(vals)
    mean_a = sum(vals) / 3.0 if vals else 0.0
    imb_a = round(max_a - min_a, 2)
    imb_pct = round((imb_a / mean_a) * 100.0, 2) if mean_a > 1e-6 else 0.0
    return PhaseBalanceResult(
        assignments=merged_assign,
        phase_currents_a=tot_a,
        phase_power_kw=tot_kw,
        max_phase_current_a=round(max_a, 2),
        min_phase_current_a=round(min_a, 2),
        mean_phase_current_a=round(mean_a, 2),
        imbalance_a=imb_a,
        imbalance_pct=imb_pct,
        within_target=imb_pct <= imbalance_target_pct + 1e-9,
        solver_status="optimal_per_meter_milp",
        flags=bal_flags,
    )


def _tag_apartment_block_independent_meters(
    building: BuildingModel,
    active_sub_boards: list[SubBoardSpec],
) -> tuple[BuildingModel, list[SubBoardSpec]]:
    """Assign independent EAC meter IDs (M-COM & M-101..N) to apartment block sub-boards."""
    if building.building_type != BuildingType.APARTMENT_BLOCK or not active_sub_boards:
        return building, active_sub_boards
    tagged_sbs: list[SubBoardSpec] = []
    flat_idx = 0
    for sb in active_sub_boards:
        if sb.board_id == "DB-COM":
            tagged_sbs.append(
                sb.model_copy(
                    update={
                        "independent_eac_meter": True,
                        "eac_meter_id": sb.eac_meter_id or "M-COM",
                    }
                )
            )
        elif sb.board_id in ("DB-EV", "DB-POOL", "DB-EPS", "DB-ROOF"):
            tagged_sbs.append(sb)
        else:
            flat_idx += 1
            tagged_sbs.append(
                sb.model_copy(
                    update={
                        "independent_eac_meter": True,
                        "eac_meter_id": sb.eac_meter_id or f"M-{100 + flat_idx}",
                    }
                )
            )
    return building.model_copy(update={"sub_boards": tagged_sbs}), tagged_sbs


def _ensure_roof_garden_subboard(
    building: BuildingModel,
    brief: ResidentialSystemsBrief,
    *,
    is_three_phase: bool = True,
) -> BuildingModel:
    """Attach penthouse/private roof-garden `DB-ROOF` SubBoardSpec when requested in brief."""
    if not brief.include_roof_garden_db:
        return building
    if any(sb.board_id == "DB-ROOF" for sb in building.sub_boards):
        return building
    parent_id = building.db_anchor.id
    if building.building_type == BuildingType.APARTMENT_BLOCK and building.sub_boards:
        flat_sbs = [
            sb
            for sb in building.sub_boards
            if sb.board_id not in ("DB-COM", "DB-EV", "DB-POOL", "DB-EPS", "DB-ROOF")
        ]
        if flat_sbs:
            parent_id = flat_sbs[-1].board_id
    roof_sb = SubBoardSpec(
        board_id="DB-ROOF",
        floor="RF",
        parent_board_id=parent_id,
        location_mm=building.db_anchor.location_mm,
        submain_length_m=14.0,
        is_three_phase=is_three_phase,
    )
    return building.model_copy(update={"sub_boards": [*building.sub_boards, roof_sb]})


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


def _patch_active_sub_boards_from_overrides(
    effective_building: BuildingModel,
    active_sub_boards: list[SubBoardSpec],
    board_overrides: dict[str, BoardOverride],
) -> tuple[BuildingModel, list[SubBoardSpec]]:
    """Apply engineer BoardOverride specs onto active sub-boards (cycle-safe)."""
    if not board_overrides or not active_sub_boards:
        return effective_building, active_sub_boards
    valid_parent_ids = {
        effective_building.db_anchor.id,
        *(sb.board_id for sb in active_sub_boards),
    }
    parent_map: dict[str, str | None] = {effective_building.db_anchor.id: None}
    for sb in active_sub_boards:
        parent_map[sb.board_id] = sb.parent_board_id
    patched_sub_boards: list[SubBoardSpec] = []
    for sb in active_sub_boards:
        new_sb = apply_single_sub_board_override(
            sb,
            board_overrides.get(sb.board_id),
            valid_parent_ids=valid_parent_ids,
            parent_map=parent_map,
        )
        parent_map[new_sb.board_id] = new_sb.parent_board_id
        patched_sub_boards.append(new_sb)
    if effective_building.sub_boards:
        sb_by_id = {sb.board_id: sb for sb in patched_sub_boards}
        effective_building = effective_building.model_copy(
            update={
                "sub_boards": [
                    sb_by_id.get(sb.board_id, sb) for sb in effective_building.sub_boards
                ]
            }
        )
    return effective_building, patched_sub_boards


def _apply_per_board_protection_modes(
    solved_circuits: list[SolvedCircuit],
    residential_brief: ResidentialSystemsBrief,
    board_overrides: dict[str, BoardOverride],
) -> tuple[list[SolvedCircuit], list[ReviewFlag]]:
    """Apply per-board or project-wide rccb_mcb / rcbo final-circuit protection labels."""
    prot_flags: list[ReviewFlag] = []
    any_rccb_mcb = residential_brief.final_circuit_protection == "rccb_mcb" or any(
        bov.protection_mode == "rccb_mcb" for bov in board_overrides.values()
    )
    if not any_rccb_mcb:
        return solved_circuits, prot_flags

    from cyelec.solver.residential_engineering import is_dedicated_rcbo_circuit

    updated_ckts: list[SolvedCircuit] = []
    mcb_count = 0
    for c in solved_circuits:
        b_ov = board_overrides.get(c.spec.board_id)
        eff_prot = (
            b_ov.protection_mode
            if (b_ov is not None and b_ov.protection_mode is not None)
            else residential_brief.final_circuit_protection
        )
        if (
            eff_prot == "rccb_mcb"
            and c.spec.rcd_protected
            and not is_dedicated_rcbo_circuit(c)
        ):
            mcb_count += 1
            updated_ckts.append(
                c.model_copy(
                    update={
                        "device_label": (
                            f"{c.breaker_in_a}A Type {c.breaker_curve.value} MCB "
                            f"(via F-{c.phase.value} 30mA RCCB)"
                        )
                    }
                )
            )
        else:
            updated_ckts.append(c)
    if mcb_count > 0 or residential_brief.final_circuit_protection == "rccb_mcb":
        prot_flags.append(
            ReviewFlag(
                code="EAC_SPLIT_PHASE_RCCB_MCB_MODE",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg 314.1, 531.3.2 & 536.4.202 / Cyprus EAC",
                message=(
                    f"Per-phase 2P isolators (Q-L1/L2/L3) + 2P 30 mA Type-A RCCBs "
                    f"(F-L1/F-L2/F-L3) + 1P MCB topology active ({mcb_count} final circuits on "
                    f"group RCCBs; EV, Pool, Fire, Emergency, Smoke & 3P circuits retained on "
                    f"dedicated RCBOs downstream of Q-L1/L2/L3). Verify standing earth leakage "
                    f"per RCCB <= 9 mA (0.3 x IΔn)."
                ),
            )
        )
    return updated_ckts, prot_flags


def _evaluate_board_override_flags(
    din_rail_boards: list[DinRailBoardLayout],
    solved_sub_mains: list[SolvedSubMain],
    eac_compliance: EacComplianceResult,
    board_overrides: dict[str, BoardOverride],
) -> list[ReviewFlag]:
    """Emit BS 7671 / Cyprus EAC compliance warnings for engineer board overrides."""
    if not board_overrides:
        return []
    flags: list[ReviewFlag] = []
    sm_by_bid = {sm.board_id: sm for sm in solved_sub_mains}
    for brd in din_rail_boards:
        bov = board_overrides.get(brd.board_id)
        if bov is None:
            continue
        if bov.spd_mode == "none":
            flags.append(
                ReviewFlag(
                    code="BOARD_SPD_DISABLED_WARNING",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 443.4 / Cyprus EAC",
                    message=(
                        f"Surge Protection Device (SPD) explicitly disabled on board "
                        f"{brd.board_id}; ETEK engineer must document BS 7671 Reg 443.4 "
                        "risk-assessment justification."
                    ),
                )
            )
        if bov.main_isolator_a is not None:
            req_a = (
                eac_compliance.recommended_main_breaker_a
                if brd.board_role in ("main", "meter_bank")
                else (
                    sm_by_bid[brd.board_id].breaker_in_a
                    if brd.board_id in sm_by_bid
                    else 0
                )
            )
            if req_a > 0 and bov.main_isolator_a < req_a:
                flags.append(
                    ReviewFlag(
                        code="BOARD_ISOLATOR_UNDERSIZED_WARNING",
                        severity=ReviewSeverity.WARNING,
                        category="bs7671",
                        regulation_ref="BS 7671 Reg 537.2",
                        message=(
                            f"Main isolator override on board {brd.board_id} "
                            f"({bov.main_isolator_a} A) is below upstream supply/feeder "
                            f"rating ({req_a} A)."
                        ),
                    )
                )
    return flags


def _solve_submains_multitier(
    *,
    active_sub_boards: list[SubBoardSpec],
    effective_specs: list[CircuitSpec],
    standards: StandardsBundle,
    earthing_system: EarthingSystem,
    ze_or_ra_ohm: float,
    origin_ipf_ka: float,
    board_overrides: dict[str, BoardOverride],
) -> tuple[
    dict[str, SolvedSubMain],
    dict[str, float],
    dict[str, float],
    dict[str, float],
]:
    """Topologically solve multi-tier sub-main trees (bottom-up loads, top-down VD/Zs/Ipf)."""
    sb_by_id = {sb.board_id: sb for sb in active_sub_boards}
    children_by_parent: dict[str, list[str]] = {sb.board_id: [] for sb in active_sub_boards}
    for sb in active_sub_boards:
        if sb.parent_board_id in sb_by_id and sb.parent_board_id != sb.board_id:
            children_by_parent[sb.parent_board_id].append(sb.board_id)

    # Topological depth from root (cycle-safe)
    depth_map: dict[str, int] = {}
    for sb in active_sub_boards:
        d = 1
        cur = sb.parent_board_id
        seen: set[str] = {sb.board_id}
        while cur in sb_by_id and cur not in seen:
            seen.add(cur)
            d += 1
            cur = sb_by_id[cur].parent_board_id
        depth_map[sb.board_id] = d

    # Pass 1 (Bottom-Up): leaves -> intermediate parents -> Tier-1 boards
    # Aggregates child board connected/diversified kVA and max child breaker into parent sub-mains.
    bottom_up_ids = sorted(
        sb_by_id.keys(),
        key=lambda bid: (-depth_map[bid], bid),
    )
    prelim: dict[str, SolvedSubMain] = {}
    specs_by_board: dict[str, list[CircuitSpec]] = {}
    for s in effective_specs:
        specs_by_board.setdefault(s.board_id, []).append(s)

    for bid in bottom_up_ids:
        sb = sb_by_id[bid]
        b_specs = specs_by_board.get(bid, [])
        child_solved = [prelim[cid] for cid in children_by_parent.get(bid, []) if cid in prelim]
        if not b_specs and not child_solved:
            continue
        extra_conn = round(sum(cs.connected_kva for cs in child_solved), 3)
        extra_div = round(sum(cs.diversified_kva for cs in child_solved), 3)
        min_child_in = max((cs.breaker_in_a for cs in child_solved), default=0)
        prelim[bid] = solve_submain(
            sb,
            b_specs,
            standards,
            earthing_system=earthing_system,
            ze_or_ra_ohm=ze_or_ra_ohm,
            origin_ipf_ka=origin_ipf_ka,
            board_override=board_overrides.get(bid),
            extra_connected_kva=extra_conn,
            extra_diversified_kva=extra_div,
            min_downstream_breaker_a=min_child_in,
        )

    # Pass 2 (Top-Down): propagate cumulative VD, cumulative R1+R2 (TN), and attenuated Ipf
    # from parent sub-boards into Tier-2+ child sub-boards (re-solving with attenuated Ipf).
    top_down_ids = sorted(
        prelim.keys(),
        key=lambda bid: (depth_map[bid], bid),
    )
    cum_vd: dict[str, float] = {}
    cum_r1r2: dict[str, float] = {}
    eff_ipf: dict[str, float] = {}

    for bid in top_down_ids:
        sb = sb_by_id[bid]
        parent_id = sb.parent_board_id
        if parent_id in prelim:
            parent_vd = cum_vd.get(parent_id, prelim[parent_id].voltage_drop_pct)
            parent_r1r2 = cum_r1r2.get(parent_id, prelim[parent_id].r1_plus_r2_ohm)
            parent_ipf = eff_ipf.get(
                parent_id,
                prelim[parent_id].downstream_ipf_ka or origin_ipf_ka,
            )
            child_ze = (
                round(ze_or_ra_ohm + parent_r1r2, 4)
                if earthing_system != EarthingSystem.TT
                else ze_or_ra_ohm
            )
            child_solved = [
                prelim[cid] for cid in children_by_parent.get(bid, []) if cid in prelim
            ]
            prelim[bid] = solve_submain(
                sb,
                specs_by_board.get(bid, []),
                standards,
                earthing_system=earthing_system,
                ze_or_ra_ohm=child_ze,
                origin_ipf_ka=parent_ipf,
                board_override=board_overrides.get(bid),
                extra_connected_kva=round(sum(cs.connected_kva for cs in child_solved), 3),
                extra_diversified_kva=round(sum(cs.diversified_kva for cs in child_solved), 3),
                min_downstream_breaker_a=max((cs.breaker_in_a for cs in child_solved), default=0),
            )
            cum_vd[bid] = round(parent_vd + prelim[bid].voltage_drop_pct, 2)
            cum_r1r2[bid] = round(parent_r1r2 + prelim[bid].r1_plus_r2_ohm, 4)
        else:
            cum_vd[bid] = prelim[bid].voltage_drop_pct
            cum_r1r2[bid] = prelim[bid].r1_plus_r2_ohm
        down_ipf = prelim[bid].downstream_ipf_ka
        eff_ipf[bid] = down_ipf if down_ipf is not None else origin_ipf_ka

    return prelim, cum_vd, cum_r1r2, eff_ipf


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


def _apply_s1_room_type_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply room-type reclassification overrides (invalidates S1 wet zones onward)."""
    if overrides is None or not overrides.room_type_overrides:
        return building, []
    flags: list[ReviewFlag] = []
    new_rooms = []
    for room in building.rooms:
        new_type = overrides.room_type_overrides.get(room.id)
        if new_type is not None and new_type != room.normalized_type:
            tmpl = standards.room_templates.rooms[new_type]
            new_rooms.append(
                room.model_copy(
                    update={
                        "normalized_type": new_type,
                        "is_wet_room": tmpl.is_wet_room,
                        "is_outdoor": tmpl.is_outdoor,
                    }
                )
            )
            flags.append(
                ReviewFlag(
                    code="ROOM_TYPE_OVERRIDDEN",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"Room {room.id} ('{room.raw_label}') reclassified by engineer "
                        f"override: {room.normalized_type.value} -> {new_type.value}."
                    ),
                )
            )
        else:
            new_rooms.append(room)
    return building.model_copy(update={"rooms": new_rooms}), flags


def _apply_s2_building_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply ceiling-height, DB anchor, and service-anchor overrides (invalidates S2 onward)."""
    if overrides is None:
        return building, []
    flags: list[ReviewFlag] = []
    updated = building

    if overrides.room_ceiling_overrides_mm:
        new_rooms = []
        for room in updated.rooms:
            new_h = overrides.room_ceiling_overrides_mm.get(room.id)
            if new_h is not None and 2000.0 <= new_h <= 12000.0 and new_h != room.ceiling_height_mm:
                new_rooms.append(room.model_copy(update={"ceiling_height_mm": float(new_h)}))
                flags.append(
                    ReviewFlag(
                        code="ROOM_CEILING_OVERRIDDEN",
                        severity=ReviewSeverity.INFO,
                        category="geometry",
                        message=(
                            f"Room {room.id} ('{room.raw_label}') ceiling height overridden by "
                            f"engineer: {room.ceiling_height_mm:.0f} mm -> {new_h:.0f} mm."
                        ),
                    )
                )
            else:
                new_rooms.append(room)
        updated = updated.model_copy(update={"rooms": new_rooms})

    if overrides.db_location_override_mm is not None:
        loc = overrides.db_location_override_mm
        updated = updated.model_copy(
            update={
                "db_anchor": updated.db_anchor.model_copy(
                    update={"location_mm": loc, "wall_id": None}
                )
            }
        )
        flags.append(
            ReviewFlag(
                code="DB_LOCATION_OVERRIDDEN",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Main distribution board {updated.db_anchor.id} relocated by engineer "
                    f"override to ({loc.x_mm:.0f}, {loc.y_mm:.0f} mm); all conduits re-routed."
                ),
            )
        )

    for anchor_name, loc_ov in (
        ("EAC Meter Cabinet", overrides.meter_location_override_mm),
        ("TT Earth Pit", overrides.earth_pit_location_override_mm),
        ("9U Telecom Cabinet", overrides.telecom_location_override_mm),
    ):
        if loc_ov is not None:
            flags.append(
                ReviewFlag(
                    code="ANCHOR_LOCATION_OVERRIDDEN",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    message=(
                        f"{anchor_name} relocated by engineer override to "
                        f"({loc_ov.x_mm:.0f}, {loc_ov.y_mm:.0f} mm)."
                    ),
                )
            )

    return updated, flags


def _apply_building_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply Pass-2 room-type and DB/anchor overrides before spatial & electrical solving."""
    if overrides is None:
        return building, []
    b1, f1 = _apply_s1_room_type_overrides(building, overrides, standards)
    b2, f2 = _apply_s2_building_overrides(b1, overrides)
    return b2, [*f1, *f2]


def _point_in_poly_mm(x_mm: float, y_mm: float, poly: list[Point2D]) -> bool:
    """Standard ray-casting point-in-polygon check in architectural mm coordinates."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i].x_mm, poly[i].y_mm
        xj, yj = poly[j].x_mm, poly[j].y_mm
        if ((yi > y_mm) != (yj > y_mm)) and (
            x_mm < (xj - xi) * (y_mm - yi) / ((yj - yi) or 1e-9) + xi
        ):
            inside = not inside
        j = i
    return inside


def _resolve_room_id_for_point(
    building: BuildingModel,
    preferred_room_id: str,
    x_mm: float,
    y_mm: float,
    *,
    floor_filter: str | None = None,
) -> str:
    """Resolve enclosing room ID for an engineer-placed/moved device, respecting active floor."""
    room_ids = {r.id for r in building.rooms}
    if preferred_room_id and preferred_room_id in room_ids:
        return preferred_room_id
    candidates = (
        [r for r in building.rooms if r.floor == floor_filter]
        if floor_filter
        else list(building.rooms)
    )
    if not candidates:
        candidates = list(building.rooms)
    for room in candidates:
        if _point_in_poly_mm(x_mm, y_mm, room.polygon_mm):
            return room.id
    if not candidates:
        return preferred_room_id or "R1"
    nearest = min(
        candidates,
        key=lambda r: math.hypot(r.centroid_mm().x_mm - x_mm, r.centroid_mm().y_mm - y_mm),
    )
    return nearest.id


_DEFAULT_CUSTOM_HEIGHT_MM: dict[DeviceType, float] = {
    DeviceType.LUMINAIRE: 2900.0,
    DeviceType.PENDANT_LIGHT: 2400.0,
    DeviceType.EMERGENCY_LUMINAIRE: 2900.0,
    DeviceType.EXIT_SIGN: 2300.0,
    DeviceType.SMOKE_DETECTOR: 2900.0,
    DeviceType.HEAT_DETECTOR: 2900.0,
    DeviceType.WIFI_AP: 2900.0,
    DeviceType.PIR_OCCUPANCY_SENSOR: 2900.0,
    DeviceType.SWITCH: 1200.0,
    DeviceType.DIMMER_SWITCH: 1200.0,
    DeviceType.SHUTTER_SWITCH: 1200.0,
    DeviceType.SHAVER_SOCKET: 1200.0,
    DeviceType.KNX_KEYPAD: 1200.0,
    DeviceType.FIRE_CALL_POINT: 1400.0,
    DeviceType.SOCKET_TWIN: 450.0,
    DeviceType.DATA_RJ45: 450.0,
    DeviceType.TV_OUTLET: 450.0,
    DeviceType.SPLIT_AC: 2200.0,
    DeviceType.FAN_ISOLATOR_3P: 2200.0,
    DeviceType.EXHAUST_FAN: 2400.0,
    DeviceType.MIRROR_LIGHT: 2000.0,
    DeviceType.WALL_SCONCE: 1800.0,
    DeviceType.COOKER_CONTROL_UNIT: 1150.0,
    DeviceType.WATER_HEATER_DP_SWITCH: 1200.0,
    DeviceType.KITCHEN_FCU: 1150.0,
    DeviceType.EV_WALLBOX: 1200.0,
}


_SOCKET_WET_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SOCKET_TWIN,
        DeviceType.EXTERIOR_SOCKET_IP65,
    }
)
_SWITCH_ZONE2_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.SPLIT_AC,
        DeviceType.SHUTTER_SWITCH,
        DeviceType.WATER_HEATER_DP_SWITCH,
        DeviceType.HEATER_DP_SWITCH,
        DeviceType.COOKER_CONTROL_UNIT,
        DeviceType.KITCHEN_FCU,
        DeviceType.ROOM_THERMOSTAT,
    }
)
_LUMINAIRE_ZONE1_EXCLUDED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
    }
)


def _check_wet_zone_override_violation(
    dev: PlacedDevice,
    prepared_by_room: dict[str, object],
    *,
    action_verb: str,
) -> ReviewFlag | None:
    """Validate an engineer-moved/added device against BS 7671 Section 701 wet zones."""
    from cyelec.spatial.wet_zones import PreparedWetZone

    pwz = prepared_by_room.get(dev.room_id)
    if not isinstance(pwz, PreparedWetZone):
        return None
    zclass = pwz.classify_xy(dev.location_mm.x_mm, dev.location_mm.y_mm)
    if zclass == "outside":
        return None
    dt = dev.device_type
    if dt in _SOCKET_WET_EXCLUDED_TYPES and zclass in (
        "zone_0",
        "zone_1",
        "zone_2",
        "socket_exclusion",
    ):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Section 701 / Reg 701.512.3",
            message=(
                f"Engineer {action_verb} socket '{dev.device_id}' ({dt.value}) inside "
                f"bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; standard "
                "230V socket-outlets are prohibited inside the Section 701 exclusion zone."
            ),
            requires_etek_signoff=True,
        )
    if dt in _SWITCH_ZONE2_EXCLUDED_TYPES and zclass in ("zone_0", "zone_1", "zone_2"):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Reg 701.512.3",
            message=(
                f"Engineer {action_verb} switchgear/accessory '{dev.device_id}' ({dt.value}) "
                f"inside bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; "
                "relocate outside Zone 2 or use SELV/pull-cord."
            ),
            requires_etek_signoff=True,
        )
    if dt in _LUMINAIRE_ZONE1_EXCLUDED_TYPES and zclass in ("zone_0", "zone_1"):
        return ReviewFlag(
            code="WET_ZONE_OVERRIDE_VIOLATION",
            severity=ReviewSeverity.BLOCKER,
            category="bs7671",
            regulation_ref="BS 7671 Reg 701.512.2",
            message=(
                f"Engineer {action_verb} luminaire '{dev.device_id}' ({dt.value}) inside "
                f"bathroom {zclass.replace('_', ' ')} in room {dev.room_id}; verify IPX4/SELV "
                "Zone 1 luminaire rating or relocate outside Zone 1."
            ),
            requires_etek_signoff=True,
        )
    return None


def _apply_device_overrides(
    building: BuildingModel,
    placed_devices: list[PlacedDevice],
    overrides: DesignOverrides | None,
    *,
    wet_zones: list[RoomWetZones] | None = None,
) -> tuple[list[PlacedDevice], dict[str, str], list[ReviewFlag]]:
    """Apply interactive CAD device delete, move, add & circuit reassignment overrides."""
    if overrides is None:
        return placed_devices, {}, []

    from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
    from cyelec.spatial.wet_zones import prepare_wet_zone

    flags: list[ReviewFlag] = []
    explicit_circuit_map: dict[str, str] = dict(overrides.device_circuit_overrides)
    rotation_map = overrides.device_rotation_overrides_deg
    deleted_set = set(overrides.deleted_device_ids)
    moved_map = overrides.moved_devices_mm
    rooms_by_id = {r.id: r for r in building.rooms}
    prepared_wz_by_room: dict[str, object] = (
        {wz.room_id: prepare_wet_zone(wz) for wz in wet_zones} if wet_zones else {}
    )

    out: list[PlacedDevice] = []
    removed_ids: list[str] = []
    moved_ids: list[str] = []
    rotated_ids: list[str] = []

    for dev in placed_devices:
        if dev.device_id in deleted_set:
            removed_ids.append(dev.device_id)
            continue
        has_rot_ovr = dev.device_id in rotation_map
        if dev.device_id in moved_map:
            new_pt = moved_map[dev.device_id]
            orig_room = rooms_by_id.get(dev.room_id)
            orig_floor = orig_room.floor if orig_room is not None else None
            new_rid = _resolve_room_id_for_point(
                building, "", new_pt.x_mm, new_pt.y_mm, floor_filter=orig_floor
            )
            new_room = rooms_by_id.get(new_rid)
            if has_rot_ovr:
                new_ang = round(float(rotation_map[dev.device_id]) % 360.0, 1)
                rotated_ids.append(dev.device_id)
            else:
                new_ang = compute_smart_wall_angle_deg(
                    building, new_room, new_pt.x_mm, new_pt.y_mm, floor_filter=orig_floor
                )
            moved_dev = dev.model_copy(
                update={
                    "location_mm": new_pt,
                    "room_id": new_rid,
                    "wall_angle_deg": new_ang,
                    "rotation_is_manual": has_rot_ovr,
                }
            )
            out.append(moved_dev)
            moved_ids.append(dev.device_id)
            wz_flag = _check_wet_zone_override_violation(
                moved_dev, prepared_wz_by_room, action_verb="moved"
            )
            if wz_flag is not None:
                flags.append(wz_flag)
        elif has_rot_ovr:
            new_ang = round(float(rotation_map[dev.device_id]) % 360.0, 1)
            out.append(
                dev.model_copy(update={"wall_angle_deg": new_ang, "rotation_is_manual": True})
            )
            rotated_ids.append(dev.device_id)
        else:
            out.append(dev)

    if removed_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_DELETED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer removed {len(removed_ids)} auto-placed device(s) in CAD Workbench: "
                    f"{', '.join(removed_ids[:8])}{'…' if len(removed_ids) > 8 else ''}."
                ),
            )
        )
    if moved_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_MOVED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer relocated {len(moved_ids)} device(s) on plan; conduits & lengths "
                    f"re-routed ({', '.join(moved_ids[:8])}{'…' if len(moved_ids) > 8 else ''})."
                ),
            )
        )

    existing_ids = {d.device_id for d in out}
    added_ids: list[str] = []
    for spec in overrides.custom_devices:
        try:
            dt = DeviceType(spec.device_type)
        except ValueError:
            flags.append(
                ReviewFlag(
                    code="CUSTOM_DEVICE_TYPE_INVALID",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Ignored custom device '{spec.device_id}': unknown device_type "
                        f"'{spec.device_type}'."
                    ),
                )
            )
            continue
        rid = _resolve_room_id_for_point(
            building, spec.room_id, spec.x_mm, spec.y_mm, floor_filter=spec.floor
        )
        room = rooms_by_id.get(rid)
        is_wet = bool(room and room.is_wet_room)
        is_ext = bool(room and room.is_outdoor)
        ip = "IP65" if is_ext else ("IP44" if is_wet else "IP20")
        mh = (
            spec.mounting_height_mm
            if spec.mounting_height_mm is not None
            else _DEFAULT_CUSTOM_HEIGHT_MM.get(dt, 1200.0)
        )
        dev_id = spec.device_id
        if dev_id in existing_ids:
            dev_id = f"{dev_id}_c{len(added_ids) + 1}"
        existing_ids.add(dev_id)

        if dev_id in rotation_map:
            wall_ang = round(float(rotation_map[dev_id]) % 360.0, 1)
            rot_manual = True
            rotated_ids.append(dev_id)
        elif spec.wall_angle_deg is not None:
            wall_ang = round(float(spec.wall_angle_deg) % 360.0, 1)
            rot_manual = True
        else:
            wall_ang = compute_smart_wall_angle_deg(
                building, room, spec.x_mm, spec.y_mm, floor_filter=spec.floor
            )
            rot_manual = False

        is_light = dt in (
            DeviceType.LUMINAIRE,
            DeviceType.PENDANT_LIGHT,
            DeviceType.WALL_SCONCE,
            DeviceType.MIRROR_LIGHT,
        )
        default_lbl = dt.value.replace("_", " ").title()
        clean_spec_lbl = spec.label.strip()[:48] if spec.label else ""
        has_custom_lbl = bool(clean_spec_lbl and clean_spec_lbl.lower() != default_lbl.lower())
        placed = PlacedDevice(
            device_id=dev_id,
            room_id=rid,
            device_type=dt,
            label=clean_spec_lbl or default_lbl,
            label_is_custom=has_custom_lbl,
            location_mm=Point2D(x_mm=spec.x_mm, y_mm=spec.y_mm),
            mounting_height_mm=mh,
            wall_angle_deg=wall_ang,
            rotation_is_manual=rot_manual,
            ip_rating=ip,
            luminaire_wattage_w=12.0 if is_light else None,
            luminaire_fixture_type="LED Downlight (Engineer Added)" if is_light else None,
            lumens=1100 if is_light else None,
        )
        out.append(placed)
        added_ids.append(dev_id)
        wz_flag = _check_wet_zone_override_violation(
            placed, prepared_wz_by_room, action_verb="placed"
        )
        if wz_flag is not None:
            flags.append(wz_flag)
        if spec.circuit_id:
            explicit_circuit_map[dev_id] = spec.circuit_id

    if rotated_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_ROTATED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer manually oriented {len(rotated_ids)} symbol(s) on plan "
                    f"({', '.join(rotated_ids[:8])}{'…' if len(rotated_ids) > 8 else ''})."
                ),
            )
        )

    if added_ids:
        flags.append(
            ReviewFlag(
                code="DEVICE_ADDED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer added {len(added_ids)} custom device(s) via CAD symbol palette: "
                    f"{', '.join(added_ids[:8])}{'…' if len(added_ids) > 8 else ''}."
                ),
            )
        )
    if explicit_circuit_map:
        flags.append(
            ReviewFlag(
                code="DEVICE_CIRCUIT_OVERRIDDEN",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer assigned explicit circuit binding(s) for "
                    f"{len(explicit_circuit_map)} device(s)."
                ),
            )
        )

    out, sw_flags = apply_switch_group_overrides(out, overrides)
    flags.extend(sw_flags)
    return out, explicit_circuit_map, flags


def resolve_containment_grouping_mode(
    building_type: BuildingType,
    overrides: DesignOverrides | None,
) -> Literal["separate_conduits", "perforated_tray", "enclosed_trunking"]:
    """Resolve effective BS 7671 Table 4C1 main containment grouping mode.

    When mode is 'auto':
    - Commercial/non-residential buildings default to 'perforated_tray'
      (Table 4C1 Item 4, single layer on perforated cable tray, Method E).
    - Residential buildings default to 'separate_conduits'
      (chased Cyprus masonry/slab PVC conduits >= 2xD spacing, Cg = 1.00).
    - Legacy callers setting `apply_corridor_grouping=True` resolve to
      'enclosed_trunking' (Table 4C1 Item 1, Cg = 0.57 for 6 loaded circuits).
    """
    if overrides is not None:
        if overrides.containment_grouping_mode != "auto":
            return overrides.containment_grouping_mode
        if overrides.apply_corridor_grouping:
            return "enclosed_trunking"
    if building_type in _COMMERCIAL_BUILDING_TYPES:
        return "perforated_tray"
    return "separate_conduits"


def _apply_corridor_containment_grouping(
    building: BuildingModel,
    specs: list[CircuitSpec],
    routed_circuits: list[RoutedCircuit],
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
) -> tuple[list[CircuitSpec], list[ReviewFlag]]:
    """Apply BS 7671 Table 4C1 grouping (conduits / Item 4 tray / Item 1 trunking)."""
    flags: list[ReviewFlag] = []
    trunk_counts = {rc.circuit_id: rc.max_parallel_circuits_on_trunk for rc in routed_circuits}
    peak_corridor = max(trunk_counts.values(), default=1)
    mode = resolve_containment_grouping_mode(building.building_type, overrides)
    explicit_ov = overrides.circuit_overrides if overrides is not None else {}

    if mode == "perforated_tray" and peak_corridor > 1:
        updated_specs: list[CircuitSpec] = []
        affected = 0
        for sp in specs:
            par = trunk_counts.get(sp.circuit_id, 1)
            ov = explicit_ov.get(sp.circuit_id)
            has_manual_cg = ov is not None and ov.grouping_count is not None
            has_manual_method = ov is not None and ov.installation_method is not None
            if par > 1 and sp.installation_method != "D":
                updates: dict[str, object] = {}
                if not has_manual_cg:
                    # BS 7671 Table 4C1 Item 4 (perforated tray) asymptotes at Cg=0.72 (>=8 ckts)
                    updates["grouping_count"] = min(par, 9)
                    updates["grouping_arrangement"] = "perforated_tray"
                if (
                    not has_manual_method
                    and sp.installation_method == "B"
                    and not sp.fire_resistant_cwz
                ):
                    # BS 7671 Table 4A2 Item 31: multicore on perforated tray = Method E
                    updates["installation_method"] = "E"
                if updates:
                    updated_specs.append(sp.model_copy(update=updates))
                    affected += 1
                    continue
            updated_specs.append(sp)
        ref_cg, _ = standards.cables.get_cg(min(peak_corridor, 9), arrangement="perforated_tray")
        flags.append(
            ReviewFlag(
                code="CORRIDOR_CG_GROUPING_APPLIED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 Item 4 (Perforated Cable Tray Cg)",
                message=(
                    f"Perforated cable tray mode active (BS 7671 Table 4C1 Item 4, Method E): "
                    f"applied single-layer tray Cg={ref_cg:.2f} derating to {affected} co-routed "
                    f"circuit(s) (peak corridor density: {peak_corridor})."
                ),
            )
        )
        return updated_specs, flags

    if mode == "enclosed_trunking" and peak_corridor > 1:
        updated_specs = []
        affected = 0
        for sp in specs:
            par = trunk_counts.get(sp.circuit_id, 1)
            ov = explicit_ov.get(sp.circuit_id)
            has_manual_cg = ov is not None and ov.grouping_count is not None
            if par > 1 and not has_manual_cg and sp.installation_method != "D":
                # Practical enclosed trunking bundle: up to 6 loaded circuits (Item 1, Cg=0.57)
                eff_grp = min(par, 6)
                updated_specs.append(
                    sp.model_copy(
                        update={
                            "grouping_count": eff_grp,
                            "grouping_arrangement": "bunched_enclosed",
                        }
                    )
                )
                affected += 1
            else:
                updated_specs.append(sp)
        ref_cg, _ = standards.cables.get_cg(min(peak_corridor, 6), arrangement="bunched_enclosed")
        flags.append(
            ReviewFlag(
                code="CORRIDOR_CG_GROUPING_APPLIED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 Item 1 (Enclosed Trunking Cg)",
                message=(
                    f"Enclosed trunking/bundled conduit mode active (BS 7671 Table 4C1 Item 1): "
                    f"applied Cg={ref_cg:.2f} derating to {affected} co-routed circuit(s) "
                    f"(peak corridor density: {peak_corridor})."
                ),
            )
        )
        return updated_specs, flags

    if peak_corridor >= 4:
        tray_cg, _ = standards.cables.get_cg(min(peak_corridor, 9), arrangement="perforated_tray")
        trunk_cg, _ = standards.cables.get_cg(min(peak_corridor, 6), arrangement="bunched_enclosed")
        flags.append(
            ReviewFlag(
                code="CONDUIT_CORRIDOR_GROUPING_CHECK",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                regulation_ref="BS 7671 Table 4C1 (Grouping Factor Cg)",
                message=(
                    f"Peak {peak_corridor} circuits share a main corridor/DB departure route. "
                    "Separate recessed Cyprus masonry PVC conduits (>=2xD spacing) retain Cg=1.00; "
                    f"if routed on a shared perforated cable tray "
                    f"(Table 4C1 Item 4, Cg={tray_cg:.2f}) "
                    f"or enclosed trunking (Item 1, Cg={trunk_cg:.2f}), select the matching "
                    "'Main Containment & Grouping' mode in Standards & Supply."
                ),
                requires_etek_signoff=True,
            )
        )
    return specs, flags


_MISSING_MOD: object = object()
_PRE_ROTATION_DEV_FLAG_CODES: frozenset[str] = frozenset(
    {
        "DEVICE_DELETED_BY_ENGINEER",
        "DEVICE_MOVED_BY_ENGINEER",
        "CUSTOM_DEVICE_TYPE_INVALID",
    }
)
_AUTO_SPLIT_MAX_LIGHTING_M = 95.0
_AUTO_SPLIT_MAX_RING_M = 120.0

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


_EPHEMERAL_BLDG_FIELDS_SET: frozenset[str] = frozenset(
    {"source_file", "source_sha256", "floor_underlays", "arch_underlay_lines"}
)
_DEFAULT_EAC_METADATA = EacProjectMetadata()


def _strip_ephemeral_building_fields(building: BuildingModel) -> BuildingModel:
    stripped = building.model_copy(
        update={
            "source_file": None,
            "source_sha256": None,
            "floor_underlays": [],
            "arch_underlay_lines": [],
        }
    )
    object.__setattr__(
        stripped,
        "__pydantic_fields_set__",
        building.__pydantic_fields_set__ - _EPHEMERAL_BLDG_FIELDS_SET,
    )
    return stripped


def _wet_room_missing_fixture_flags(
    building: BuildingModel,
    wet_zones: list[RoomWetZones],
) -> list[ReviewFlag]:
    wz_room_ids = {w.room_id for w in wet_zones}
    return [
        ReviewFlag(
            code="WET_ROOM_NO_FIXTURE_GEOMETRY",
            severity=ReviewSeverity.WARNING,
            category="bs7671",
            regulation_ref="BS 7671 Section 701",
            message=(
                f"Wet room {room.id} ('{room.raw_label}') has no bathtub/shower fixture "
                "polygon in the source CAD; Section 701 Zone 0/1/2 boundaries could not "
                "be verified automatically — confirm fixture & IP44/socket clearances."
            ),
        )
        for room in building.rooms
        if room.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE)
        and room.id not in wz_room_ids
    ]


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


def _oversized_split_candidates(
    building: BuildingModel,
    specs: list[CircuitSpec],
    routed_lengths_m: dict[str, float],
    overrides: DesignOverrides | None,
) -> frozenset[str]:
    """Identify circuits eligible for auto-split ignoring ``circuit_overrides`` protection."""
    base_protected: set[str] = set()
    if overrides is not None:
        base_protected.update(c.circuit_id.strip() for c in overrides.custom_circuits)
        base_protected.update(cid.strip() for cid in overrides.deleted_circuit_ids)
    room_ids = {r.id for r in building.rooms}
    candidates: set[str] = set()
    for spec in specs:
        if spec.circuit_id in base_protected:
            continue
        actual_len = routed_lengths_m.get(spec.circuit_id, spec.length_m)
        if sum(1 for rid in spec.room_ids if rid in room_ids) < 2:
            continue
        if (
            spec.category == CircuitCategory.LIGHTING and actual_len > _AUTO_SPLIT_MAX_LIGHTING_M
        ) or (spec.category == CircuitCategory.SOCKET_RING and actual_len > _AUTO_SPLIT_MAX_RING_M):
            candidates.add(spec.circuit_id)
    return frozenset(candidates)


def _count_pre_rotation_dev_flags(dev_ov_flags: list[ReviewFlag]) -> int:
    count = 0
    for flag in dev_ov_flags:
        if flag.code in _PRE_ROTATION_DEV_FLAG_CODES:
            count += 1
        else:
            break
    return count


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


def _strip_s6_eac_metadata(meta: EacProjectMetadata | None) -> EacProjectMetadata | None:
    if meta is None:
        return None
    unknown_fields = set(type(meta).model_fields.keys()) - ALL_KNOWN_EAC_METADATA_FIELDS
    if not unknown_fields and not meta.model_extra:
        return (
            EacProjectMetadata(supply_connection_type="overhead")
            if meta.supply_connection_type == "overhead"
            else None
        )
    blank_s6 = {f: getattr(_DEFAULT_EAC_METADATA, f) for f in S6_EAC_METADATA_FIELDS}
    return meta.model_copy(update=blank_s6)


def _strip_s6_fields_for_cache(overrides: DesignOverrides | None) -> DesignOverrides | None:
    """Strip tenant branding/PII and display-only S6 fields before caching S4/S5 checkpoints."""
    if overrides is None:
        return None
    min_meta = _strip_s6_eac_metadata(overrides.eac_metadata)
    return overrides.model_copy(
        update={
            "room_label_overrides": {},
            "device_label_overrides": {},
            "device_rotation_overrides_deg": {},
            "report_language": ReportLanguage.EN,
            "paper_size": "auto",
            "drawing_scale": "auto",
            "branding": None,
            "cad_layers": None,
            "notes": None,
            "eac_metadata": min_meta,
        }
    )


def _apply_s4_ambient_patch(
    specs: tuple[CircuitSpec, ...],
    overrides: DesignOverrides | None,
    *,
    defer_ambient: bool,
) -> list[CircuitSpec]:
    if not defer_ambient or overrides is None or overrides.ambient_temp_c is None:
        return list(specs)
    amb = overrides.ambient_temp_c
    return [
        sp.model_copy(update={"ambient_temp_c": amb}) if sp.ambient_temp_c != amb else sp
        for sp in specs
    ]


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


def _apply_s6_rotations(
    devices: list[PlacedDevice],
    rotation_map: dict[str, float],
    *,
    raw_device_ids: tuple[str, ...] | None = None,
) -> tuple[list[PlacedDevice], ReviewFlag | None]:
    if not rotation_map:
        return devices, None
    out_devices: list[PlacedDevice] = []
    rotated_ids: list[str] = []
    for idx, dev in enumerate(devices):
        match_id = raw_device_ids[idx] if raw_device_ids is not None else dev.device_id
        if match_id in rotation_map:
            new_ang = round(float(rotation_map[match_id]) % 360.0, 1)
            out_devices.append(
                dev.model_copy(update={"wall_angle_deg": new_ang, "rotation_is_manual": True})
            )
            rotated_ids.append(match_id)
        else:
            out_devices.append(dev)
    if not rotated_ids:
        return out_devices, None
    rot_flag = ReviewFlag(
        code="DEVICE_ROTATED_BY_ENGINEER",
        severity=ReviewSeverity.INFO,
        category="geometry",
        message=(
            f"Engineer manually oriented {len(rotated_ids)} symbol(s) on plan "
            f"({', '.join(rotated_ids[:8])}{'…' if len(rotated_ids) > 8 else ''})."
        ),
    )
    return out_devices, rot_flag


def _apply_s6_device_labels(
    devices: list[PlacedDevice],
    label_map: dict[str, str],
    *,
    raw_device_ids: tuple[str, ...] | None = None,
) -> list[PlacedDevice]:
    if not label_map:
        return devices
    out_devices: list[PlacedDevice] = []
    for idx, dev in enumerate(devices):
        match_id = raw_device_ids[idx] if raw_device_ids is not None else dev.device_id
        raw_lbl = label_map.get(match_id) or label_map.get(dev.device_id)
        clean_lbl = clean_utf8_text(raw_lbl).strip()[:48] if raw_lbl else ""
        if clean_lbl:
            out_devices.append(
                dev.model_copy(update={"label": clean_lbl, "label_is_custom": True})
            )
        else:
            out_devices.append(dev)
    return out_devices


def _apply_s6_room_labels(
    building: BuildingModel,
    lumen_checks: list[RoomLumenCheck],
    room_label_map: dict[str, str],
) -> tuple[BuildingModel, list[RoomLumenCheck]]:
    if not room_label_map:
        return building, lumen_checks
    clean_map: dict[str, str] = {}
    for rid, raw_lbl in room_label_map.items():
        cleaned = clean_utf8_text(raw_lbl).strip()[:64]
        if cleaned:
            clean_map[rid] = cleaned
    if not clean_map:
        return building, lumen_checks

    new_rooms = [
        r.model_copy(update={"raw_label": clean_map[r.id], "label_is_custom": True})
        if r.id in clean_map
        else r
        for r in building.rooms
    ]
    new_bldg = building.model_copy(update={"rooms": new_rooms})
    new_lumen = [
        lc.model_copy(update={"room_label": clean_map[lc.room_id]})
        if lc.room_id in clean_map
        else lc
        for lc in lumen_checks
    ]
    return new_bldg, new_lumen


def _splice_s6_flags(
    base_spatial_flags: list[ReviewFlag],
    base_review_flags: list[ReviewFlag],
    *,
    prefix_flags: list[ReviewFlag],
    rot_flag: ReviewFlag | None,
    rot_idx: int,
) -> tuple[list[ReviewFlag], list[ReviewFlag]]:
    sp_prefix = [sanitize_model_utf8(f.model_copy()) for f in prefix_flags]
    rv_prefix = [f.model_copy() for f in sp_prefix]
    if rot_flag is not None:
        clean_rot = sanitize_model_utf8(rot_flag)
        spliced_spatial = [
            *sp_prefix,
            *base_spatial_flags[:rot_idx],
            clean_rot,
            *base_spatial_flags[rot_idx:],
        ]
        spliced_review = [
            base_review_flags[0],
            *rv_prefix,
            *base_review_flags[1 : 1 + rot_idx],
            clean_rot.model_copy(),
            *base_review_flags[1 + rot_idx :],
        ]
    else:
        spliced_spatial = [*sp_prefix, *base_spatial_flags]
        spliced_review = [base_review_flags[0], *rv_prefix, *base_review_flags[1:]]
    return spliced_spatial, spliced_review


def _restore_s6_building_and_sha(
    cached_building: BuildingModel,
    cached_input_sha256: str,
    caller_building: BuildingModel,
) -> tuple[BuildingModel, str]:
    raw_src_file = caller_building.source_file
    raw_src_sha = caller_building.source_sha256
    has_underlays = bool(caller_building.floor_underlays)
    has_arch_lines = bool(caller_building.arch_underlay_lines)

    restored = cached_building.model_copy(
        update={
            "source_file": raw_src_file,
            "source_sha256": raw_src_sha,
            "floor_underlays": deep_clone(caller_building.floor_underlays),
            "arch_underlay_lines": list(caller_building.arch_underlay_lines),
        }
    )
    restored_fields = (cached_building.__pydantic_fields_set__ - _EPHEMERAL_BLDG_FIELDS_SET) | (
        caller_building.__pydantic_fields_set__ & _EPHEMERAL_BLDG_FIELDS_SET
    )
    object.__setattr__(restored, "__pydantic_fields_set__", restored_fields)
    if raw_src_sha:
        input_sha = raw_src_sha
    elif raw_src_sha is None and raw_src_file is None and not has_underlays and not has_arch_lines:
        input_sha = cached_input_sha256
    else:
        input_sha = _compute_input_sha256(restored)

    if raw_src_file is not None or raw_src_sha is not None or has_underlays:
        restored = sanitize_model_utf8(restored)
    return restored, input_sha


def _replay_s6_stage(
    design_base: ElectricalDesignResult,
    spatial_base: SpatialLayoutResult,
    *,
    rot_flag_index: int,
    caller_building: BuildingModel,
    overrides: DesignOverrides | None,
    prefix_flags: list[ReviewFlag],
    raw_device_ids: tuple[str, ...] | None = None,
) -> Phase2DesignResult:
    design = deep_clone(design_base)
    spatial = deep_clone(spatial_base)

    rotation_map = overrides.device_rotation_overrides_deg if overrides is not None else {}
    updated_devices, rot_flag = _apply_s6_rotations(
        spatial.devices, rotation_map, raw_device_ids=raw_device_ids
    )
    dev_label_map = overrides.device_label_overrides if overrides is not None else {}
    updated_devices = _apply_s6_device_labels(
        updated_devices, dev_label_map, raw_device_ids=raw_device_ids
    )
    spliced_spatial_flags, spliced_review_flags = _splice_s6_flags(
        spatial.flags,
        design.review_flags,
        prefix_flags=prefix_flags,
        rot_flag=rot_flag,
        rot_idx=rot_flag_index,
    )
    spatial = spatial.model_copy(
        update={"devices": updated_devices, "flags": spliced_spatial_flags}
    )

    restored_bldg, raw_input_sha = _restore_s6_building_and_sha(
        design.building, design.provenance.input_sha256, caller_building
    )
    room_label_map = overrides.room_label_overrides if overrides is not None else {}
    restored_bldg, updated_lumen = _apply_s6_room_labels(
        restored_bldg, list(design.lumen_checks), room_label_map
    )
    provenance = sanitize_model_utf8(
        design.provenance.model_copy(
            update={
                "input_sha256": raw_input_sha,
                "overrides_applied": overrides is not None,
                "timestamp_utc": datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
    )
    branding = (
        sanitize_model_utf8(deep_clone(overrides.branding))
        if (overrides is not None and overrides.branding is not None)
        else None
    )
    cad_layers = (
        sanitize_model_utf8(deep_clone(overrides.cad_layers))
        if (overrides is not None and overrides.cad_layers is not None)
        else None
    )
    eac_metadata = (
        sanitize_model_utf8(deep_clone(overrides.eac_metadata))
        if (overrides is not None and overrides.eac_metadata is not None)
        else None
    )
    design = design.model_copy(
        update={
            "building": restored_bldg,
            "lumen_checks": updated_lumen,
            "provenance": provenance,
            "report_language": (
                overrides.report_language if overrides is not None else ReportLanguage.EN
            ),
            "paper_size": overrides.paper_size if overrides is not None else "auto",
            "drawing_scale": overrides.drawing_scale if overrides is not None else "auto",
            "branding": branding,
            "cad_layers": cad_layers,
            "eac_metadata": eac_metadata,
            "review_flags": spliced_review_flags,
            "has_blockers": any(f.severity == ReviewSeverity.BLOCKER for f in spliced_review_flags),
        }
    )
    return Phase2DesignResult(design=design, spatial=spatial)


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
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "design_result.json"
    csv_path = out_dir / "load_schedule.csv"
    boq_csv_path = out_dir / "boq.csv"
    md_path = out_dir / "calc_report.md"
    html_path = out_dir / "calc_report.html"

    json_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    outputs: dict[str, Path] = {"json": json_path}
    if include_xlsx:
        xlsx_path = out_dir / "load_schedule.xlsx"
        export_load_schedule_xlsx(result, xlsx_path, spatial=spatial)
        outputs["xlsx"] = xlsx_path
    export_load_schedule_csv(result, csv_path)
    export_boq_csv(result, boq_csv_path)
    export_calc_reports(result, md_path, html_path)

    outputs["csv"] = csv_path
    outputs["boq_csv"] = boq_csv_path
    outputs["md"] = md_path
    outputs["html"] = html_path
    return outputs


def export_phase2_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    source_dxf_path: Path | None = None,
    allowed_underlay_dir: Path | None = None,
) -> dict[str, Path]:
    """Write all Phase 1 deliverables plus spatial_layout.json and electrical_layout.dxf."""
    outputs = export_phase1_deliverables(result.design, out_dir, spatial=result.spatial)

    spatial_json = out_dir / "spatial_layout.json"
    layout_dxf = out_dir / "electrical_layout.dxf"

    spatial_json.write_text(result.spatial.model_dump_json(indent=2), encoding="utf-8")
    export_electrical_layout_dxf(
        result,
        layout_dxf,
        source_dxf_path=source_dxf_path,
        allowed_underlay_dir=allowed_underlay_dir,
    )

    outputs["spatial_json"] = spatial_json
    outputs["layout_dxf"] = layout_dxf
    return outputs


def _export_eac_pack_pdf(
    result: Phase2DesignResult,
    out_dir: Path,
    pack_html_path: Path,
    outputs: dict[str, Path],
    digest_cache: FileDigestCache,
) -> Path | None:
    """Build ``eac_submission_pack.pdf`` by merging rendered E-100/E-201 PDFs when possible."""
    out_pdf = out_dir / "eac_submission_pack.pdf"
    e100_pdf = outputs.get("e100_combined_pdf")
    e201_pdf = outputs.get("e201_sld_pdf")
    if e100_pdf is not None and e201_pdf is not None and e100_pdf.is_file() and e201_pdf.is_file():
        import importlib

        try:
            pdfium = importlib.import_module("pypdfium2")
        except Exception:
            pdfium = None
        if pdfium is not None:
            cover_html = out_dir / "_eac_pack_cover.html"
            cover_pdf = out_dir / "_eac_pack_cover.pdf"
            try:
                cover_html.write_text(
                    render_eac_submission_pack_html(
                        result,
                        sld_svg="",
                        floorplan_svg=None,
                        deliverables=outputs,
                        digest_cache=digest_cache,
                        include_inline_svgs=False,
                    ),
                    encoding="utf-8",
                )
                rendered_cover, _ = export_html_to_pdf(cover_html, cover_pdf)
                if rendered_cover is not None and rendered_cover.is_file():
                    from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

                    with PDFIUM_LOCK:
                        merged = pdfium.PdfDocument(str(rendered_cover))
                        try:
                            for sheet_pdf in (e100_pdf, e201_pdf):
                                src_doc = pdfium.PdfDocument(str(sheet_pdf))
                                try:
                                    merged.import_pages(src_doc)
                                finally:
                                    src_doc.close()
                            merged.save(str(out_pdf))
                        finally:
                            merged.close()
                    return out_pdf
            finally:
                cover_html.unlink(missing_ok=True)
                cover_pdf.unlink(missing_ok=True)
    pack_pdf, _ = export_html_to_pdf(pack_html_path, out_pdf)
    return pack_pdf


_ORIG_EXPORT_ELECTRICAL_LAYOUT_DXF = export_electrical_layout_dxf
_ORIG_EXPORT_EAC_APPLICATION_FORM = export_eac_application_form


def _export_phase3_pdfs(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    outputs: dict[str, Path],
    pack_html_path: Path,
    digest_cache: FileDigestCache,
    include_per_floor_pdfs: bool,
    distinct_floors: list[str],
    per_floor_pdf_targets: list[tuple[str, Path, str]],
) -> None:
    """Render all Phase 3 SVG sheets (Rust batch) and HTML/AcroForm PDFs (parallel pool)."""
    from cyelec.floors import safe_floor_slug
    from cyelec.render.eac_acroform import (
        render_eac_edd516_acroform_html,
        render_hmy_58_18_1_acroform_html,
    )
    from cyelec.render.paper import select_schematic_paper

    per_floor_e100_pdfs: list[tuple[str, Path, str]] = []
    if include_per_floor_pdfs and len(distinct_floors) >= 2:
        for flr in distinct_floors:
            slug = safe_floor_slug(flr)
            slug_l = slug.lower()
            flr_e100_key = f"e100_combined_{slug_l}_svg"
            if flr_e100_key in outputs:
                per_floor_e100_pdfs.append(
                    (
                        f"e100_combined_{slug_l}_pdf",
                        outputs[flr_e100_key],
                        f"E100_combined_{slug}.pdf",
                    )
                )

    pref_paper = result.design.paper_size
    sld_paper = select_schematic_paper(
        preferred_paper=pref_paper,
        circuit_count=len(result.design.circuits),
        board_count=max(1, len(result.design.din_rail_boards)),
        sheet_kind="sld",
    )
    riser_paper = select_schematic_paper(
        preferred_paper=pref_paper,
        board_count=max(1, len(result.design.din_rail_boards)),
        sheet_kind="riser",
    )
    site_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="site")
    det_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="details")
    sel_paper = select_schematic_paper(preferred_paper=pref_paper, sheet_kind="selectivity")

    active_per_floor_targets = per_floor_pdf_targets if include_per_floor_pdfs else []
    pdf_targets: list[tuple[str, Path, str, str, bool]] = [
        (
            "e100_combined_pdf",
            outputs["floorplan_svg"],
            "E100_combined_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e101_lighting_pdf",
            outputs["e101_lighting_svg"],
            "E101_lighting_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e101_lighting_heatmap_pdf",
            outputs["e101_lighting_heatmap_svg"],
            "E101_lighting_heatmap.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e102_power_pdf",
            outputs["e102_power_svg"],
            "E102_power_layout.pdf",
            "A3 landscape",
            True,
        ),
        (
            "e103_elv_pdf",
            outputs["e103_elv_svg"],
            "E103_elv_layout.pdf",
            "A3 landscape",
            True,
        ),
        *[(k, p, n, "A3 landscape", True) for k, p, n in per_floor_e100_pdfs],
        *[(k, p, n, "A3 landscape", True) for k, p, n in active_per_floor_targets],
        (
            "e104_site_pdf",
            outputs["e104_site_svg"],
            "E104_site_earthing_plan.pdf",
            f"{site_paper.code} landscape",
            True,
        ),
        (
            "e201_sld_pdf",
            outputs["e201_sld_svg"],
            "E201_single_line_diagram.pdf",
            f"{sld_paper.code} landscape",
            True,
        ),
        (
            "e202_riser_pdf",
            outputs["e202_riser_svg"],
            "E202_riser_and_db_layout.pdf",
            f"{riser_paper.code} landscape",
            True,
        ),
        (
            "e301_details_pdf",
            outputs["e301_details_svg"],
            "E301_details_notes.pdf",
            f"{det_paper.code} landscape",
            True,
        ),
    ]
    if "e105_paired_lp_svg" in outputs and "e105_paired_lp_pdf" not in outputs:
        pdf_targets.append(
            (
                "e105_paired_lp_pdf",
                outputs["e105_paired_lp_svg"],
                "E105_lighting_power_pair.pdf",
                "A3 landscape",
                False,
            )
        )
    if "e106_roof_solar_svg" in outputs and "e106_roof_solar_pdf" not in outputs:
        pdf_targets.append(
            (
                "e106_roof_solar_pdf",
                outputs["e106_roof_solar_svg"],
                "E106_roof_solar_tanks.pdf",
                "A3 landscape",
                True,
            )
        )
    if "e203_selectivity_svg" in outputs and "e203_selectivity_pdf" not in outputs:
        pdf_targets.append(
            (
                "e203_selectivity_pdf",
                outputs["e203_selectivity_svg"],
                "E203_selectivity_curves.pdf",
                f"{sel_paper.code} landscape",
                True,
            )
        )

    # 1. Unified Rust GIL-released ThreadPool batch for all SVG drawing sheets
    pdf_results = export_svg_sheets_to_pdf_batch(
        [
            (src_svg, out_dir / out_name, pg_size, halo)
            for _k, src_svg, out_name, pg_size, halo in pdf_targets
        ],
        sheet_exporter=export_svg_sheet_to_pdf,
    )
    for (key, _src, _name, _pg, _halo), pdf_p in zip(pdf_targets, pdf_results, strict=True):
        if pdf_p is not None:
            outputs[key] = pdf_p

    # Multi-page per-board E-201 SLD PDF (in-process Rust svg_pages_to_pdf_bytes)
    per_board_svgs = [
        p.read_text(encoding="utf-8")
        for k, p in sorted(outputs.items())
        if k.startswith("e201_sld_") and k.endswith("_svg") and k != "e201_sld_svg"
    ]
    if per_board_svgs and "e201_per_board_slds_pdf" not in outputs:
        pb_pdf, _ = export_svg_pages_to_pdf(
            per_board_svgs,
            out_dir / "E201_per_board_SLDs.pdf",
            page_size="A3 landscape",
        )
        if pb_pdf is not None:
            outputs["e201_per_board_slds_pdf"] = pb_pdf

    # 2. Parallel WeasyPrint HTML & Fillable AcroForm PDF compilation (spawned process pool)
    temp_htmls: list[Path] = []
    html_jobs: list[tuple[str, Path, Path, bool]] = [
        ("calc_report_pdf", outputs["html"], out_dir / "calc_report.pdf", False),
    ]
    if "eac_form_html" in outputs and "eac_form_pdf" not in outputs:
        html_jobs.append(
            ("eac_form_pdf", outputs["eac_form_html"], out_dir / "eac_application_form.pdf", False)
        )

    edd_tmp = out_dir / "_tmp_eac_edd516_acroform.html"
    edd_tmp.write_text(render_eac_edd516_acroform_html(result), encoding="utf-8")
    temp_htmls.append(edd_tmp)
    html_jobs.append(
        (
            "eac_form_edd516_fillable_pdf",
            edd_tmp,
            out_dir / "EAC_Form_EDD516_EDD707_Fillable.pdf",
            True,
        )
    )

    hmy_tmp = out_dir / "_tmp_hmy_58_18_1_acroform.html"
    hmy_tmp.write_text(render_hmy_58_18_1_acroform_html(result), encoding="utf-8")
    temp_htmls.append(hmy_tmp)
    html_jobs.append(
        (
            "hmy_58_18_1_fillable_pdf",
            hmy_tmp,
            out_dir / "HMY_58_18_1_Certificate_Fillable.pdf",
            True,
        )
    )

    # Pre-compile EAC pack cover HTML in the same parallel WeasyPrint batch when merging
    e100_pdf = outputs.get("e100_combined_pdf")
    e201_pdf = outputs.get("e201_sld_pdf")
    can_merge_cover = (
        e100_pdf is not None and e201_pdf is not None and e100_pdf.is_file() and e201_pdf.is_file()
    )
    cover_html = out_dir / "_eac_pack_cover.html"
    cover_pdf = out_dir / "_eac_pack_cover.pdf"
    if can_merge_cover:
        cover_html.write_text(
            render_eac_submission_pack_html(
                result,
                sld_svg="",
                floorplan_svg=None,
                deliverables=outputs,
                digest_cache=digest_cache,
                include_inline_svgs=False,
            ),
            encoding="utf-8",
        )
        temp_htmls.append(cover_html)
        html_jobs.append(("_cover", cover_html, cover_pdf, False))

    try:
        html_results = export_html_files_to_pdf_batch(
            [(h, p, forms) for _k, h, p, forms in html_jobs],
            html_exporter=export_html_to_pdf,
        )
        rendered_cover: Path | None = None
        for (key, _h, _p, _forms), pdf_out in zip(html_jobs, html_results, strict=True):
            if key == "_cover":
                rendered_cover = pdf_out
            elif pdf_out is not None:
                outputs[key] = pdf_out

        # Merge cover + E-100 + E-201 into eac_submission_pack.pdf (or fall back cleanly)
        pack_pdf: Path | None = None
        if can_merge_cover and rendered_cover is not None and rendered_cover.is_file():
            import importlib

            try:
                pdfium = importlib.import_module("pypdfium2")
            except Exception:
                pdfium = None
            if pdfium is not None and e100_pdf is not None and e201_pdf is not None:
                from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK

                out_pack_pdf = out_dir / "eac_submission_pack.pdf"
                with PDFIUM_LOCK:
                    merged = pdfium.PdfDocument(str(rendered_cover))
                    try:
                        for sheet_pdf in (e100_pdf, e201_pdf):
                            src_doc = pdfium.PdfDocument(str(sheet_pdf))
                            try:
                                merged.import_pages(src_doc)
                            finally:
                                src_doc.close()
                        merged.save(str(out_pack_pdf))
                    finally:
                        merged.close()
                pack_pdf = out_pack_pdf
        if pack_pdf is None:
            pack_pdf = _export_eac_pack_pdf(result, out_dir, pack_html_path, outputs, digest_cache)
        if pack_pdf is not None:
            outputs["eac_pack_pdf"] = pack_pdf
    finally:
        for tmp in temp_htmls:
            tmp.unlink(missing_ok=True)
        cover_pdf.unlink(missing_ok=True)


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
    export_disc_dxf = export_electrical_layout_dxf
    # If the source was a real .dwg file on disk and no pre-converted DXF path was supplied,
    # convert it once inside a scoped temp directory so E-100..E-103 keep the real underlay.
    dwg_ctx: tempfile.TemporaryDirectory[str] | None = None
    resolved_dxf = source_dxf_path
    eff_allowed_dir = allowed_underlay_dir
    if resolved_dxf is None:
        raw_src = result.design.building.source_file
        if raw_src and "," not in raw_src:
            src_p = Path(raw_src)
            allowed_dwg = True
            if allowed_underlay_dir is not None:
                try:
                    allowed_dwg = src_p.resolve().is_relative_to(allowed_underlay_dir.resolve())
                except OSError:
                    allowed_dwg = False
            if allowed_dwg and src_p.is_file() and src_p.suffix.lower() == ".dwg":
                try:
                    dwg_ctx = tempfile.TemporaryDirectory(prefix="cyelec_dwg_underlay_")
                    resolved_dxf, _ = get_or_convert_dwg_to_dxf(
                        src_p,
                        Path(dwg_ctx.name),
                        convert_fn=convert_dwg_to_dxf,
                    )
                    eff_allowed_dir = Path(dwg_ctx.name)
                except Exception:
                    if dwg_ctx is not None:
                        dwg_ctx.cleanup()
                        dwg_ctx = None
                    resolved_dxf = None

    try:
        if export_disc_dxf is _ORIG_EXPORT_ELECTRICAL_LAYOUT_DXF:
            # Parse the architectural DXF underlay ONCE across all 4 discipline DXFs
            outputs = export_phase1_deliverables(result.design, out_dir, spatial=result.spatial)
            spatial_json = out_dir / "spatial_layout.json"
            spatial_json.write_text(result.spatial.model_dump_json(indent=2), encoding="utf-8")
            outputs["spatial_json"] = spatial_json
            outputs.update(
                export_phase3_discipline_dxfs(
                    result,
                    out_dir,
                    source_dxf_path=resolved_dxf,
                    allowed_underlay_dir=eff_allowed_dir,
                )
            )
        else:
            outputs = export_phase2_deliverables(
                result,
                out_dir,
                source_dxf_path=resolved_dxf,
                allowed_underlay_dir=eff_allowed_dir,
            )
            e101_dxf = export_disc_dxf(
                result,
                out_dir / "E101_lighting_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="lighting",
                allowed_underlay_dir=eff_allowed_dir,
            )
            e102_dxf = export_disc_dxf(
                result,
                out_dir / "E102_power_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="power",
                allowed_underlay_dir=eff_allowed_dir,
            )
            e103_dxf = export_disc_dxf(
                result,
                out_dir / "E103_elv_layout.dxf",
                source_dxf_path=resolved_dxf,
                discipline="elv",
                allowed_underlay_dir=eff_allowed_dir,
            )
            outputs["e101_lighting_dxf"] = e101_dxf
            outputs["e102_power_dxf"] = e102_dxf
            outputs["e103_elv_dxf"] = e103_dxf

        # Defer EAC form HTML->PDF to parallel WeasyPrint batch when unpatched
        defer_eac_pdf = export_pdf and (
            export_eac_application_form is _ORIG_EXPORT_EAC_APPLICATION_FORM
        )
        eac_form_outputs = export_eac_application_form(
            result, out_dir, export_pdf=(export_pdf and not defer_eac_pdf)
        )
        outputs.update(eac_form_outputs)
    finally:
        if dwg_ctx is not None:
            dwg_ctx.cleanup()

    # Vector SVG Sheets: E-101 Lighting (+ 2D Lux Heatmap), E-102 Power, E-103 ELV, E-100 Combined
    e101_svg_path = out_dir / "E101_lighting_layout.svg"
    e101_svg_path.write_text(
        render_floorplan_svg(result, discipline="lighting", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e101_lighting_svg"] = e101_svg_path

    e101_hm_path = out_dir / "E101_lighting_heatmap.svg"
    e101_hm_path.write_text(
        render_floorplan_svg(
            result, discipline="lighting", show_lux_heatmap=True, apply_export_layers=True
        ),
        encoding="utf-8",
    )
    outputs["e101_lighting_heatmap_svg"] = e101_hm_path

    e102_svg_path = out_dir / "E102_power_layout.svg"
    e102_svg_path.write_text(
        render_floorplan_svg(result, discipline="power", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e102_power_svg"] = e102_svg_path

    e103_svg_path = out_dir / "E103_elv_layout.svg"
    e103_svg_path.write_text(
        render_floorplan_svg(result, discipline="elv", apply_export_layers=True),
        encoding="utf-8",
    )
    outputs["e103_elv_svg"] = e103_svg_path

    floorplan_svg_path = out_dir / "floorplan_overlay.svg"
    floorplan_svg_text = render_floorplan_svg(
        result, discipline="combined", apply_export_layers=True
    )
    floorplan_svg_path.write_text(floorplan_svg_text, encoding="utf-8")
    outputs["floorplan_svg"] = floorplan_svg_path

    # Dedicated Per-Floor Electrical Plans (ISO 128 / ETEK: E-100-GF, E-101-1F, etc.)
    from cyelec.floors import ordered_building_floors, safe_floor_slug

    distinct_floors = ordered_building_floors(result.design.building)
    per_floor_pdf_targets: list[tuple[str, Path, str]] = []
    if len(distinct_floors) >= 2:
        for flr in distinct_floors:
            slug = safe_floor_slug(flr)
            slug_l = slug.lower()
            flr_e100 = out_dir / f"E100_combined_{slug}.svg"
            flr_e100.write_text(
                render_floorplan_svg(
                    result, discipline="combined", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e100_combined_{slug_l}_svg"] = flr_e100

            flr_e101 = out_dir / f"E101_lighting_{slug}.svg"
            flr_e101.write_text(
                render_floorplan_svg(
                    result, discipline="lighting", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e101_lighting_{slug_l}_svg"] = flr_e101

            flr_e101_hm = out_dir / f"E101_lighting_heatmap_{slug}.svg"
            flr_e101_hm.write_text(
                render_floorplan_svg(
                    result,
                    discipline="lighting",
                    show_lux_heatmap=True,
                    floor=flr,
                    apply_export_layers=True,
                ),
                encoding="utf-8",
            )
            outputs[f"e101_lighting_heatmap_{slug_l}_svg"] = flr_e101_hm

            flr_e102 = out_dir / f"E102_power_{slug}.svg"
            flr_e102.write_text(
                render_floorplan_svg(
                    result, discipline="power", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e102_power_{slug_l}_svg"] = flr_e102

            flr_e103 = out_dir / f"E103_elv_{slug}.svg"
            flr_e103.write_text(
                render_floorplan_svg(
                    result, discipline="elv", floor=flr, apply_export_layers=True
                ),
                encoding="utf-8",
            )
            outputs[f"e103_elv_{slug_l}_svg"] = flr_e103

            per_floor_pdf_targets.extend(
                [
                    (f"e101_lighting_{slug_l}_pdf", flr_e101, f"E101_lighting_{slug}.pdf"),
                    (
                        f"e101_lighting_heatmap_{slug_l}_pdf",
                        flr_e101_hm,
                        f"E101_lighting_heatmap_{slug}.pdf",
                    ),
                    (f"e102_power_{slug_l}_pdf", flr_e102, f"E102_power_{slug}.pdf"),
                    (f"e103_elv_{slug_l}_pdf", flr_e103, f"E103_elv_{slug}.pdf"),
                ]
            )

    # E-104 Site Works, Underground Trenching, Earthing & IEC 62305-2 LPS
    site_out = export_site_plan_deliverables(result, out_dir)
    outputs.update(site_out)

    # E-201 Single-Line Diagram (plus backward-compatible single_line_diagram.* copies)
    sld_svg_path = out_dir / "single_line_diagram.svg"
    sld_dxf_path = out_dir / "single_line_diagram.dxf"
    e201_svg_path = out_dir / "E201_single_line_diagram.svg"
    e201_dxf_path = out_dir / "E201_single_line_diagram.dxf"
    qet_path = out_dir / "single_line_diagram.qet"

    export_sld_deliverables(result.design, sld_svg_path, sld_dxf_path)
    e201_svg_path.write_bytes(sld_svg_path.read_bytes())
    e201_dxf_path.write_bytes(sld_dxf_path.read_bytes())
    export_qet_project(result.design, qet_path)

    outputs["sld_svg"] = sld_svg_path
    outputs["sld_dxf"] = sld_dxf_path
    outputs["e201_sld_svg"] = e201_svg_path
    outputs["e201_sld_dxf"] = e201_dxf_path
    outputs["sld_qet"] = qet_path

    # E-105 Paired Side-by-Side L+P A3, E-106 Roof Solar Tanks/Garden, & Per-Board E-201 SLDs
    # Defer individual SVG->PDF passes into unified Rust SVG batch inside _export_phase3_pdfs
    cyprus_out = export_cyprus_sheets_deliverables(
        result,
        out_dir,
        export_pdf=False,
        lighting_svg=e101_svg_path.read_text(encoding="utf-8"),
        power_svg=e102_svg_path.read_text(encoding="utf-8"),
    )
    outputs.update(cyprus_out)

    # E-202 Vertical Riser Diagram & Physical 18mm DIN-Rail DB Elevation + Selectivity
    riser_out = export_riser_and_db_deliverables(result, out_dir)
    outputs.update(riser_out)

    # E-203 Log-Log Time-Current (I-t) Selectivity & IEC 60909 Coordination Sheet
    sel_out = export_selectivity_deliverables(result, out_dir, export_pdf=False)
    outputs.update(sel_out)

    # E-204 Main & Secondary Distribution Board Front Elevations, IEC 61439 Specs & Door Schedules
    boards_out = export_board_designs_deliverables(result, out_dir, export_pdf=export_pdf)
    outputs.update(boards_out)

    # E-301 Construction Details, Earthing/Meter/Wet-Zone Sections & General Notes
    details_out = export_details_notes(result, out_dir)
    outputs.update(details_out)

    # Full 10/11-Section Cyprus Tender BOQ (Summary + Engineer Priced Estimate + Blank Contractor)
    tender_boq_path = out_dir / "tender_boq_10section.xlsx"
    export_tender_boq_10section_xlsx(result.design, tender_boq_path)
    outputs["tender_boq_xlsx"] = tender_boq_path

    # Two-way IFC4 3D Electrical BIM Export (Revit / ArchiCAD / BIMcollab)
    from cyelec.render.ifc_export import export_electrical_ifc

    ifc_path = export_electrical_ifc(result, out_dir / "electrical_model.ifc")
    if ifc_path is not None:
        outputs["electrical_ifc"] = ifc_path

    if run_qet_subprocess:
        qet_status = render_qet_via_subprocess(qet_path, out_dir / "qet_render", fmt="svg")
        if qet_status.rendered_output_path is not None:
            outputs["qet_rendered_svg"] = qet_status.rendered_output_path

    digest_cache: FileDigestCache = {}
    pack_html_path = out_dir / "eac_submission_pack.html"
    pack_html_path.write_text(
        render_eac_submission_pack_html(
            result,
            sld_svg=sld_svg_path.read_text(encoding="utf-8"),
            floorplan_svg=floorplan_svg_text,
            deliverables=outputs,
            digest_cache=digest_cache,
        ),
        encoding="utf-8",
    )
    outputs["eac_pack_html"] = pack_html_path

    if export_pdf:
        _export_phase3_pdfs(
            result,
            out_dir,
            outputs=outputs,
            pack_html_path=pack_html_path,
            digest_cache=digest_cache,
            include_per_floor_pdfs=include_per_floor_pdfs,
            distinct_floors=distinct_floors,
            per_floor_pdf_targets=per_floor_pdf_targets,
        )

    manifest_path = out_dir / "manifest.json"
    write_deliverables_manifest(result, outputs, manifest_path, digest_cache=digest_cache)
    outputs["manifest_json"] = manifest_path
    return outputs
