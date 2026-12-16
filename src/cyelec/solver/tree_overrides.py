"""Editable distribution tree overrides: custom sub-boards, circuits & switch groups."""

from __future__ import annotations

import math

from cyelec.models.building import BuildingModel, Point2D, SubBoardSpec
from cyelec.models.electrical import (
    BoardOverride,
    CircuitSpec,
    DesignOverrides,
    PhaseAssignment,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.models.spatial import PlacedDevice


def _would_create_board_cycle(
    board_id: str,
    candidate_parent: str,
    parent_map: dict[str, str | None],
) -> bool:
    """Return True if assigning candidate_parent -> board_id creates a parent cycle."""
    if candidate_parent == board_id:
        return True
    cur: str | None = candidate_parent
    visited: set[str] = {board_id}
    while cur is not None:
        if cur in visited:
            return True
        visited.add(cur)
        cur = parent_map.get(cur)
    return False


def apply_single_sub_board_override(
    sb: SubBoardSpec,
    ov: BoardOverride | None,
    *,
    valid_parent_ids: set[str] | None = None,
    parent_map: dict[str, str | None] | None = None,
) -> SubBoardSpec:
    """Apply BoardOverride structural/feeder fields onto a single SubBoardSpec."""
    if ov is None:
        return sb
    updates: dict[str, object] = {}
    if ov.floor is not None and ov.floor.strip() and ov.floor.strip() != sb.floor:
        updates["floor"] = ov.floor.strip()
    if ov.parent_board_id is not None:
        cand = ov.parent_board_id.strip()
        if (
            cand
            and cand != sb.parent_board_id
            and (valid_parent_ids is None or cand in valid_parent_ids)
            and not _would_create_board_cycle(sb.board_id, cand, parent_map or {})
        ):
            updates["parent_board_id"] = cand
    if ov.location_mm is not None and ov.location_mm != sb.location_mm:
        updates["location_mm"] = ov.location_mm
    if ov.submain_length_m is not None and ov.submain_length_m != sb.submain_length_m:
        updates["submain_length_m"] = ov.submain_length_m
    if ov.is_three_phase is not None and ov.is_three_phase != sb.is_three_phase:
        updates["is_three_phase"] = ov.is_three_phase
    if ov.installation_method is not None and ov.installation_method != sb.installation_method:
        updates["installation_method"] = ov.installation_method
    if ov.conductor_material is not None and ov.conductor_material != sb.conductor_material:
        updates["conductor_material"] = ov.conductor_material
    if ov.insulation_type is not None and ov.insulation_type != sb.insulation_type:
        updates["insulation_type"] = ov.insulation_type
    return sb.model_copy(update=updates) if updates else sb


def apply_sub_board_overrides(
    building: BuildingModel,
    overrides: DesignOverrides | None,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Apply engineer-added, deleted, and modified boards onto the building hierarchy."""
    if overrides is None or (
        not overrides.custom_sub_boards
        and not overrides.deleted_sub_board_ids
        and not overrides.board_overrides
    ):
        return building, []

    flags: list[ReviewFlag] = []
    deleted_ids = {bid.strip() for bid in overrides.deleted_sub_board_ids if bid.strip()}
    kept: list[SubBoardSpec] = []
    removed_ids: list[str] = []
    for sb in building.sub_boards:
        if sb.board_id in deleted_ids:
            removed_ids.append(sb.board_id)
        else:
            kept.append(sb)

    existing_ids = {building.db_anchor.id, *(sb.board_id for sb in kept)}
    added_ids: list[str] = []
    for idx, c_sb in enumerate(overrides.custom_sub_boards, start=1):
        bid = c_sb.board_id.strip()
        if not bid or bid in existing_ids:
            continue
        parent = c_sb.parent_board_id.strip()
        if parent not in existing_ids:
            parent = building.db_anchor.id

        # Position new sub-board near matching floor rooms or offset cleanly from main DB
        floor_rooms = [r for r in building.rooms if r.floor == c_sb.floor]
        if floor_rooms:
            c = floor_rooms[0].centroid_mm()
            loc = Point2D(x_mm=round(c.x_mm + 250.0 * idx, 1), y_mm=round(c.y_mm, 1))
        else:
            base = building.db_anchor.location_mm
            loc = Point2D(x_mm=round(base.x_mm + 450.0 * idx, 1), y_mm=round(base.y_mm, 1))

        kept.append(
            SubBoardSpec(
                board_id=bid,
                floor=c_sb.floor,
                parent_board_id=parent,
                location_mm=loc,
                submain_length_m=c_sb.submain_length_m,
                is_three_phase=c_sb.is_three_phase,
                installation_method=c_sb.installation_method,
                conductor_material=c_sb.conductor_material,
                ambient_temp_c=c_sb.ambient_temp_c,
                independent_eac_meter=c_sb.independent_eac_meter,
                eac_meter_id=c_sb.eac_meter_id,
            )
        )
        existing_ids.add(bid)
        added_ids.append(bid)

    db_anchor = building.db_anchor
    overridden_ids: list[str] = []
    if overrides.board_overrides:
        main_ov = overrides.board_overrides.get(db_anchor.id)
        if main_ov is not None:
            overridden_ids.append(db_anchor.id)
            if main_ov.location_mm is not None and main_ov.location_mm != db_anchor.location_mm:
                db_anchor = db_anchor.model_copy(update={"location_mm": main_ov.location_mm})

        parent_map: dict[str, str | None] = {db_anchor.id: None}
        for sb in kept:
            parent_map[sb.board_id] = sb.parent_board_id

        updated_kept: list[SubBoardSpec] = []
        for sb in kept:
            sb_ov = overrides.board_overrides.get(sb.board_id)
            if sb_ov is not None:
                new_sb = apply_single_sub_board_override(
                    sb,
                    sb_ov,
                    valid_parent_ids=existing_ids,
                    parent_map=parent_map,
                )
                parent_map[new_sb.board_id] = new_sb.parent_board_id
                updated_kept.append(new_sb)
                overridden_ids.append(sb.board_id)
            else:
                updated_kept.append(sb)
        kept = updated_kept

        # Also note overrides targeting auto-generated secondary boards (e.g. DB-POOL, SDB-LP)
        known_structural = {db_anchor.id, *(sb.board_id for sb in kept)}
        for bid in overrides.board_overrides:
            if bid not in known_structural and bid not in overridden_ids:
                overridden_ids.append(bid)

    if removed_ids:
        flags.append(
            ReviewFlag(
                code="SUBBOARD_DELETED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer removed {len(removed_ids)} sub-board(s) from distribution tree: "
                    f"{', '.join(removed_ids)}."
                ),
                requires_etek_signoff=False,
            )
        )
    if added_ids:
        flags.append(
            ReviewFlag(
                code="CUSTOM_SUBBOARD_ADDED",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer added {len(added_ids)} custom sub-board(s) to distribution tree: "
                    f"{', '.join(added_ids)}."
                ),
                requires_etek_signoff=False,
            )
        )
    if overridden_ids:
        flags.append(
            ReviewFlag(
                code="BOARD_OVERRIDDEN_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer customized {len(overridden_ids)} distribution board(s): "
                    f"{', '.join(overridden_ids[:8])}{'…' if len(overridden_ids) > 8 else ''}."
                ),
                requires_etek_signoff=False,
            )
        )

    b_updates: dict[str, object] = {}
    if kept != building.sub_boards:
        b_updates["sub_boards"] = kept
    if db_anchor != building.db_anchor:
        b_updates["db_anchor"] = db_anchor

    if not b_updates and not flags:
        return building, []
    updated_building = building.model_copy(update=b_updates) if b_updates else building
    return updated_building, flags


def apply_circuit_tree_overrides(
    building: BuildingModel,
    raw_specs: list[CircuitSpec],
    overrides: DesignOverrides | None,
    *,
    u0_v: float,
    ul_v: float,
) -> tuple[list[CircuitSpec], list[ReviewFlag]]:
    """Apply deleted circuits, board re-parenting, and custom circuits onto raw_specs."""
    if overrides is None:
        return raw_specs, []

    deleted_cids = {cid.strip() for cid in overrides.deleted_circuit_ids if cid.strip()}
    deleted_boards = {bid.strip() for bid in overrides.deleted_sub_board_ids if bid.strip()}
    has_board_reassignment = any(
        ov.board_id is not None for ov in overrides.circuit_overrides.values()
    )
    if (
        not deleted_cids
        and not deleted_boards
        and not overrides.custom_circuits
        and not has_board_reassignment
    ):
        return raw_specs, []

    flags: list[ReviewFlag] = []
    valid_boards = {building.db_anchor.id, *(sb.board_id for sb in building.sub_boards)}
    fallback_board = (
        building.sub_boards[0].board_id
        if (building.sub_boards and building.db_anchor.id == "MDB")
        else building.db_anchor.id
    )

    out: list[CircuitSpec] = []
    removed_cids: list[str] = []
    for spec in raw_specs:
        if spec.circuit_id in deleted_cids:
            removed_cids.append(spec.circuit_id)
            continue
        ov = overrides.circuit_overrides.get(spec.circuit_id)
        target_bid = (
            ov.board_id.strip()
            if (ov is not None and ov.board_id is not None and ov.board_id.strip())
            else spec.board_id
        )
        if target_bid in deleted_boards or target_bid not in valid_boards:
            target_bid = fallback_board
        eff_spec = (
            spec.model_copy(update={"board_id": target_bid})
            if target_bid != spec.board_id
            else spec
        )
        out.append(eff_spec)

    existing_cids = {s.circuit_id for s in out}
    added_cids: list[str] = []
    for c_spec in overrides.custom_circuits:
        cid = c_spec.circuit_id.strip()
        if not cid:
            continue
        if cid in existing_cids:
            suffix = 1
            while f"{cid}_{suffix}" in existing_cids:
                suffix += 1
            cid = f"{cid}_{suffix}"
        existing_cids.add(cid)

        bid = c_spec.board_id.strip()
        if bid not in valid_boards:
            bid = fallback_board

        div_w = round(c_spec.connected_load_w * c_spec.diversity_factor, 2)
        nom_v = ul_v if c_spec.is_three_phase else u0_v
        denom = (
            math.sqrt(3.0) * nom_v * c_spec.power_factor
            if c_spec.is_three_phase
            else nom_v * c_spec.power_factor
        )
        ib_a = max(0.1, round(div_w / denom, 2))
        fixed_ph = (
            PhaseAssignment.THREE_PHASE if c_spec.is_three_phase else c_spec.fixed_phase
        )
        out.append(
            CircuitSpec(
                circuit_id=cid,
                board_id=bid,
                description=c_spec.description.strip(),
                category=c_spec.category,
                topology=c_spec.topology,
                room_ids=list(c_spec.room_ids),
                connected_load_w=c_spec.connected_load_w,
                diversity_factor=c_spec.diversity_factor,
                diversified_load_w=div_w,
                power_factor=c_spec.power_factor,
                design_current_ib_a=ib_a,
                nominal_voltage_v=nom_v,
                is_three_phase=c_spec.is_three_phase,
                length_m=c_spec.length_m,
                installation_method=c_spec.installation_method,
                insulation_type=c_spec.insulation_type,
                conductor_material=c_spec.conductor_material,
                parallel_runs=c_spec.parallel_runs,
                fire_resistant_cwz=(c_spec.insulation_type == "fp_cwz"),
                motor_starting_mode=c_spec.motor_starting_mode,
                harmonic_3rd_pct=c_spec.harmonic_3rd_pct,
                ambient_temp_c=overrides.ambient_temp_c or 40,
                preferred_curve=c_spec.preferred_curve,
                min_breaker_in_a=c_spec.min_breaker_in_a,
                min_cable_mm2=c_spec.min_cable_mm2,
                rcd_protected=c_spec.rcd_protected,
                rcd_idn_ma=c_spec.rcd_idn_ma,
                vd_limit_pct=c_spec.vd_limit_pct,
                fixed_phase=fixed_ph,
            )
        )
        added_cids.append(cid)

    # Guard against emptying the entire installation if user deleted every circuit without adding
    if not out and raw_specs:
        out = [raw_specs[0]]

    if removed_cids:
        flags.append(
            ReviewFlag(
                code="CIRCUIT_DELETED_BY_ENGINEER",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                message=(
                    f"Engineer removed {len(removed_cids)} circuit(s) from distribution tree: "
                    f"{', '.join(removed_cids[:8])}{'…' if len(removed_cids) > 8 else ''}."
                ),
                requires_etek_signoff=False,
            )
        )
    if added_cids:
        flags.append(
            ReviewFlag(
                code="CUSTOM_CIRCUIT_ADDED",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                message=(
                    f"Engineer added {len(added_cids)} custom circuit(s) to distribution tree: "
                    f"{', '.join(added_cids[:8])}{'…' if len(added_cids) > 8 else ''}."
                ),
                requires_etek_signoff=False,
            )
        )
    return out, flags


def apply_switch_group_overrides(
    devices: list[PlacedDevice],
    overrides: DesignOverrides | None,
) -> tuple[list[PlacedDevice], list[ReviewFlag]]:
    """Apply per-device switch group overrides (a/b/c/a,b/a,b,c) from CAD Workbench."""
    if overrides is None or not overrides.switch_group_overrides:
        return devices, []

    sw_map = {
        k.strip(): v.strip()
        for k, v in overrides.switch_group_overrides.items()
        if v.strip()
    }
    if not sw_map:
        return devices, []

    updated: list[PlacedDevice] = []
    changed_ids: list[str] = []
    for dev in devices:
        new_grp = sw_map.get(dev.device_id)
        if new_grp is not None and new_grp != dev.switch_group:
            updated.append(dev.model_copy(update={"switch_group": new_grp}))
            changed_ids.append(dev.device_id)
        else:
            updated.append(dev)

    flags: list[ReviewFlag] = []
    if changed_ids:
        flags.append(
            ReviewFlag(
                code="SWITCH_GROUP_OVERRIDDEN",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=(
                    f"Engineer updated switch group on {len(changed_ids)} lighting device(s): "
                    f"{', '.join(changed_ids[:8])}{'…' if len(changed_ids) > 8 else ''}."
                ),
                requires_etek_signoff=False,
            )
        )
    return updated, flags
