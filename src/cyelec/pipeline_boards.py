"""Sub-board topology, apartment-block meter balancing, protection modes & multi-tier submains.

Import DAG invariant: sits strictly below ``cyelec.pipeline``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    SubBoardSpec,
)
from cyelec.models.electrical import (
    BoardOverride,
    CircuitCategory,
    CircuitSpec,
    DesignOverrides,
    DinRailBoardLayout,
    EacComplianceResult,
    EarthingSystem,
    PhaseAssignment,
    PhaseBalanceResult,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.submain import solve_submain
from cyelec.solver.tree_overrides import apply_single_sub_board_override
from cyelec.standards_loader import StandardsBundle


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
    balance_fn: Callable[..., PhaseBalanceResult] = balance_three_phase_loads,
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
        gb = balance_fn(grp, imbalance_target_pct=imbalance_target_pct)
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
        if eff_prot == "rccb_mcb" and c.spec.rcd_protected and not is_dedicated_rcbo_circuit(c):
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
                else (sm_by_bid[brd.board_id].breaker_in_a if brd.board_id in sm_by_bid else 0)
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
    solve_submain_fn: Callable[..., SolvedSubMain] = solve_submain,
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
        prelim[bid] = solve_submain_fn(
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
            child_solved = [prelim[cid] for cid in children_by_parent.get(bid, []) if cid in prelim]
            prelim[bid] = solve_submain_fn(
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
