"""18mm DIN-rail device power loss, per-phase rail grouping & module slot packing."""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import BuildingType
from cyelec.models.electrical import (
    BoardModuleSlot,
    CircuitCategory,
    DinRailRow,
    PhaseAssignment,
    SolvedCircuit,
)

_COMMERCIAL_BUILDING_TYPES: frozenset[BuildingType] = frozenset(
    {
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    }
)

_SlotKind = Literal[
    "incomer",
    "rcd_s",
    "phase_switch",
    "phase_rccb",
    "spd",
    "pv_isol",
    "feeder",
    "rcbo",
    "mcb",
    "knx",
    "ats",
    "timer",
    "dlm",
    "meter",
    "spare",
]
_SlotPhase = Literal["L1", "L2", "L3", "3P", "N/A"]


def _device_power_loss_w(kind: _SlotKind, rating_a: int | None, is_3p: bool) -> float:
    """Typical IEC 60890 / catalog power dissipation (W) at nominal load."""
    r = rating_a or 16
    if kind == "spare":
        return 0.0
    if kind == "spd":
        return 0.5
    if kind in ("meter", "timer"):
        return 2.0
    if kind == "dlm":
        return 4.0
    if kind == "knx":
        return 4.5
    if kind == "ats":
        return 6.0
    if kind == "rcd_s":
        return 3.8 if is_3p else 2.2
    if kind == "phase_switch":
        return 3.2 if r >= 80 else 2.2
    if kind == "phase_rccb":
        return 3.8 if r >= 80 else 2.8
    if kind == "incomer":
        if r >= 160:
            return 18.0
        if r >= 100:
            return 9.0
        return 4.8 if is_3p else 2.6
    if kind in ("feeder", "pv_isol"):
        if r >= 100:
            return 12.0
        if r >= 63:
            return 7.5 if is_3p else 4.2
        return 5.0 if is_3p else 2.8
    if kind == "mcb":
        if r <= 10:
            return 1.2
        if r <= 20:
            return 1.9
        return 3.0
    # Final RCBO
    if is_3p:
        return round(4.5 + 0.14 * r, 1)
    if r <= 10:
        return 1.5
    if r <= 20:
        return 2.4
    return 3.8


_DEDICATED_RCBO_CATEGORIES: frozenset[CircuitCategory] = frozenset(
    {
        CircuitCategory.EV_CHARGER,
        CircuitCategory.POOL,
        CircuitCategory.FIRE_ALARM,
        CircuitCategory.EMERGENCY_LIGHTING,
        CircuitCategory.SMOKE_DETECTION,
        CircuitCategory.UPS_SERVER,
        CircuitCategory.PV,
    }
)


def is_dedicated_rcbo_circuit(c: SolvedCircuit) -> bool:
    """Return True if a circuit must keep a dedicated RCBO even in split-phase RCCB+MCB mode."""
    if c.spec.is_three_phase or c.breaker_in_a > 63:
        return True
    if c.spec.category in _DEDICATED_RCBO_CATEGORIES:
        return True
    desc_l = c.spec.description.lower()
    return "smoke" in desc_l or "fire" in desc_l or "emergency" in desc_l


def _phase_literal(phase: PhaseAssignment) -> _SlotPhase:
    if phase == PhaseAssignment.L1:
        return "L1"
    if phase == PhaseAssignment.L2:
        return "L2"
    if phase == PhaseAssignment.L3:
        return "L3"
    return "3P"


def _board_phase_loads_a(circuits: list[SolvedCircuit]) -> dict[str, float]:
    """Sum diversified design current per phase (A) for a board's circuits."""
    acc = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
    for c in circuits:
        ib = c.spec.design_current_ib_a
        if c.phase == PhaseAssignment.THREE_PHASE:
            acc["L1"] += ib
            acc["L2"] += ib
            acc["L3"] += ib
        else:
            acc[c.phase.value] += ib
    return {k: round(v, 1) for k, v in acc.items()}


def _make_din_row(
    row_no: int,
    mpr: int,
    cur_items: list[str],
    cur_slots: list[BoardModuleSlot],
    cur_used: int,
    *,
    rail_label: str = "",
    rail_phase: _SlotPhase = "N/A",
) -> DinRailRow:
    """Build a single DinRailRow padded with trailing spare modules up to mpr."""
    trail_spare = mpr - cur_used
    final_slots = list(cur_slots)
    if trail_spare > 0:
        final_slots.append(
            BoardModuleSlot(
                slot_start_m=cur_used + 1,
                width_m=trail_spare,
                kind="spare",
                code="SPARE",
                label=f"{trail_spare}M",
                phase="N/A",
                power_loss_w=0.0,
            )
        )
    return DinRailRow(
        row_no=row_no,
        rail_label=rail_label,
        rail_phase=rail_phase,
        modules_used=cur_used,
        modules_capacity=mpr,
        items=cur_items,
        slots=final_slots,
    )


def _pack_din_slots(
    raw_slots: list[tuple[str, BoardModuleSlot]],
    *,
    modules_per_row: int = 18,
    min_spare_ratio: float = 0.20,
    min_rows: int = 2,
    default_rail_label: str = "MAIN / 3P",
    default_rail_phase: _SlotPhase = "3P",
    strict_mpr: bool = False,
) -> tuple[list[DinRailRow], int, int, int, float]:
    """Pack DIN/MCCB device slots onto rails preserving >=min_spare_ratio spare capacity."""
    used_total = sum(sl.width_m for _, sl in raw_slots)
    req_capacity = math.ceil(used_total / max(1.0 - min_spare_ratio, 0.5))
    max_slot_w = max((sl.width_m for _, sl in raw_slots), default=1)
    mpr = max(modules_per_row, max_slot_w) if strict_mpr else modules_per_row
    if not strict_mpr and mpr == 18 and req_capacity > 72:
        mpr = 24
    num_rows = max(min_rows, math.ceil(req_capacity / float(mpr)))

    rows: list[DinRailRow] = []
    cur_items: list[str] = []
    cur_slots: list[BoardModuleSlot] = []
    cur_used = 0
    row_no = 1

    def _flush_row() -> None:
        nonlocal row_no, cur_items, cur_slots, cur_used
        rlbl = default_rail_label if row_no == 1 else "3P OUT"
        rows.append(
            _make_din_row(
                row_no,
                mpr,
                cur_items,
                cur_slots,
                cur_used,
                rail_label=rlbl,
                rail_phase=default_rail_phase,
            )
        )
        row_no += 1
        cur_items = []
        cur_slots = []
        cur_used = 0

    for item_text, sl in raw_slots:
        if cur_used + sl.width_m > mpr and cur_items:
            _flush_row()
        placed = sl.model_copy(update={"slot_start_m": cur_used + 1})
        cur_items.append(f"{item_text} ({sl.width_m}M)")
        cur_slots.append(placed)
        cur_used += sl.width_m

    if cur_items:
        _flush_row()

    spare_pct_lbl = round(min_spare_ratio * 100.0)
    spare_item_txt = (
        "SPARE RAIL (20%+ Expansion)"
        if abs(min_spare_ratio - 0.20) < 1e-6
        else f"SPARE RAIL ({spare_pct_lbl}%+ Expansion)"
    )
    while len(rows) < num_rows:
        rno = len(rows) + 1
        rows.append(
            DinRailRow(
                row_no=rno,
                rail_label="SPARE",
                rail_phase="N/A",
                modules_used=0,
                modules_capacity=mpr,
                items=[spare_item_txt],
                slots=[
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=mpr,
                        kind="spare",
                        code="SPARE",
                        label=f"SPARE RAIL ({mpr}M)",
                        phase="N/A",
                        power_loss_w=0.0,
                    )
                ],
            )
        )

    total_cap = len(rows) * mpr
    spare = max(0, total_cap - used_total)
    total_loss_w = round(sum(sl.power_loss_w for r in rows for sl in r.slots), 1)
    return rows, used_total, spare, total_cap, total_loss_w


def _build_per_phase_groups(
    header_slots: list[tuple[str, BoardModuleSlot]],
    board_circuits: list[SolvedCircuit],
    *,
    protection_mode: Literal["rcbo", "rccb_mcb"],
    phase_switch_in_a: int,
    is_three_phase_board: bool,
    extra_legend: dict[str, tuple[str, str, str]],
    aux_slots: list[tuple[str, BoardModuleSlot]] | None = None,
    circuit_order: list[str] | None = None,
) -> list[tuple[str, _SlotPhase, list[tuple[str, BoardModuleSlot]]]]:
    """Organize a board into authentic Cyprus per-phase rails: MAIN/3P, L1, L2, L3 (+ KNX)."""
    from cyelec.solver.eac_compliance import iec_din_incomer_rating_a

    sw_a = iec_din_incomer_rating_a(phase_switch_in_a)
    tp_circs = [c for c in board_circuits if c.spec.is_three_phase]
    sp_circs = [c for c in board_circuits if not c.spec.is_three_phase]
    order_idx = {cid: idx for idx, cid in enumerate(circuit_order)} if circuit_order else {}

    def _way_sort_key(c: SolvedCircuit) -> tuple[int, int, str]:
        ref = c.board_way_ref
        digits = "".join(ch for ch in ref if ch.isdigit())
        explicit_pos = order_idx.get(c.spec.circuit_id, 100_000)
        return (explicit_pos, int(digits) if digits else 999, c.spec.circuit_id)

    main_slots = list(header_slots) + [
        _circuit_slot(c, protection_mode=protection_mode)
        for c in sorted(tp_circs, key=_way_sort_key)
    ]
    main_lbl = "MAIN / 3P" if is_three_phase_board else "MAIN"
    main_ph: _SlotPhase = "3P" if is_three_phase_board else "L1"
    groups: list[tuple[str, _SlotPhase, list[tuple[str, BoardModuleSlot]]]] = [
        (main_lbl, main_ph, main_slots)
    ]

    if is_three_phase_board and sp_circs:
        phase_meta: tuple[tuple[_SlotPhase, str], ...] = (
            ("L1", "Brown"),
            ("L2", "Black"),
            ("L3", "Grey"),
        )
        for ph, col_name in phase_meta:
            ph_ckts = sorted(
                (c for c in sp_circs if _phase_literal(c.phase) == ph),
                key=_way_sort_key,
            )
            qcode = f"Q-{ph}"
            rail_slots: list[tuple[str, BoardModuleSlot]] = [
                (
                    f"{qcode} {sw_a}A 2P ISOL",
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=2,
                        kind="phase_switch",
                        code=qcode,
                        label=f"{sw_a}A 2P",
                        phase=ph,
                        rating_a=sw_a,
                        power_loss_w=_device_power_loss_w("phase_switch", sw_a, False),
                    ),
                )
            ]
            extra_legend[qcode] = (
                f"{sw_a}A 2P Phase {ph} Switch-Disconnector (IEC 60947-3)",
                f"Internal {ph} Busbar",
                f"Phase {ph} ({col_name}) Main Phase Isolator Switch",
            )
            if protection_mode == "rccb_mcb":
                ded_rcbos = [c for c in ph_ckts if is_dedicated_rcbo_circuit(c)]
                grp_mcbs = [c for c in ph_ckts if not is_dedicated_rcbo_circuit(c)]
                for c in ded_rcbos:
                    rail_slots.append(_circuit_slot(c, protection_mode="rcbo"))
                fcode = f"F-{ph}"
                rail_slots.append(
                    (
                        f"{fcode} {sw_a}A 2P 30mA RCCB",
                        BoardModuleSlot(
                            slot_start_m=1,
                            width_m=2,
                            kind="phase_rccb",
                            code=fcode,
                            label=f"{sw_a}A 30mA",
                            phase=ph,
                            rating_a=sw_a,
                            power_loss_w=_device_power_loss_w("phase_rccb", sw_a, False),
                        ),
                    )
                )
                extra_legend[fcode] = (
                    f"{sw_a}A 2P 30mA Type-A RCCB (IEC 61008-1)",
                    f"Internal {ph} Busbar (via {qcode})",
                    f"Phase {ph} ({col_name}) 30mA Earth-Leakage Group Switch",
                )
                for c in grp_mcbs:
                    rail_slots.append(_circuit_slot(c, protection_mode="rccb_mcb"))
            else:
                for c in ph_ckts:
                    rail_slots.append(_circuit_slot(c, protection_mode="rcbo"))
            groups.append((ph, ph, rail_slots))
    elif not is_three_phase_board and sp_circs:
        ph_ckts = sorted(sp_circs, key=_way_sort_key)
        rail_slots = []
        if protection_mode == "rccb_mcb":
            ded_rcbos = [c for c in ph_ckts if is_dedicated_rcbo_circuit(c)]
            grp_mcbs = [c for c in ph_ckts if not is_dedicated_rcbo_circuit(c)]
            for c in ded_rcbos:
                rail_slots.append(_circuit_slot(c, protection_mode="rcbo"))
            rail_slots.append(
                (
                    f"F-L1 {sw_a}A 2P 30mA RCCB",
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=2,
                        kind="phase_rccb",
                        code="F-L1",
                        label=f"{sw_a}A 30mA",
                        phase="L1",
                        rating_a=sw_a,
                        power_loss_w=_device_power_loss_w("phase_rccb", sw_a, False),
                    ),
                )
            )
            extra_legend["F-L1"] = (
                f"{sw_a}A 2P 30mA Type-A RCCB (IEC 61008-1)",
                "Internal L1 Busbar",
                "Single-Phase 30mA Earth-Leakage Group Switch",
            )
            for c in grp_mcbs:
                rail_slots.append(_circuit_slot(c, protection_mode="rccb_mcb"))
        else:
            for c in ph_ckts:
                rail_slots.append(_circuit_slot(c, protection_mode="rcbo"))
        groups.append(("L1", "L1", rail_slots))

    if aux_slots:
        groups.append(("KNX / AUX", "L1", list(aux_slots)))
    return groups


def _pack_per_phase_din_slots(
    groups: list[tuple[str, _SlotPhase, list[tuple[str, BoardModuleSlot]]]],
    *,
    modules_per_row: int = 18,
    min_spare_ratio: float = 0.20,
    min_rows: int = 2,
    strict_mpr: bool = False,
) -> tuple[list[DinRailRow], int, int, int, float]:
    """Pack logical per-phase groups so L1, L2, L3 each start cleanly on their own DIN rail."""
    used_total = sum(sl.width_m for _, _, g_slots in groups for _, sl in g_slots)
    max_group_m = max(
        (sum(sl.width_m for _, sl in g_slots) for _, _, g_slots in groups),
        default=12,
    )
    max_slot_w = max(
        (sl.width_m for _, _, g_slots in groups for _, sl in g_slots),
        default=1,
    )
    mpr = max(modules_per_row, max_slot_w) if strict_mpr else modules_per_row
    if not strict_mpr and mpr < 24 and max_group_m > 16:
        mpr = 24

    def _layout_at_width(width_mpr: int) -> list[DinRailRow]:
        out_rows: list[DinRailRow] = []
        rno = 1
        for g_lbl, g_ph, g_slots in groups:
            if not g_slots:
                out_rows.append(
                    _make_din_row(
                        rno,
                        width_mpr,
                        [f"SPARE ({g_lbl})"],
                        [],
                        0,
                        rail_label=g_lbl,
                        rail_phase=g_ph,
                    )
                )
                rno += 1
                continue
            cur_items: list[str] = []
            cur_slots: list[BoardModuleSlot] = []
            cur_used = 0
            sub_idx = 0
            for item_text, sl in g_slots:
                if cur_used + sl.width_m > width_mpr and cur_items:
                    lbl = g_lbl if sub_idx == 0 else f"{g_lbl}+"
                    out_rows.append(
                        _make_din_row(
                            rno,
                            width_mpr,
                            cur_items,
                            cur_slots,
                            cur_used,
                            rail_label=lbl,
                            rail_phase=g_ph,
                        )
                    )
                    rno += 1
                    sub_idx += 1
                    cur_items = []
                    cur_slots = []
                    cur_used = 0
                placed = sl.model_copy(update={"slot_start_m": cur_used + 1})
                cur_items.append(f"{item_text} ({sl.width_m}M)")
                cur_slots.append(placed)
                cur_used += sl.width_m
            if cur_items:
                lbl = g_lbl if sub_idx == 0 else f"{g_lbl}+"
                out_rows.append(
                    _make_din_row(
                        rno,
                        width_mpr,
                        cur_items,
                        cur_slots,
                        cur_used,
                        rail_label=lbl,
                        rail_phase=g_ph,
                    )
                )
                rno += 1
        return out_rows

    rows = _layout_at_width(mpr)
    # If spare ratio is below target, first widen 18M -> 24M unless width was explicitly pinned
    if (
        not strict_mpr
        and mpr == 18
        and (len(rows) * mpr - used_total) / max(len(rows) * mpr, 1) < min_spare_ratio
    ):
        mpr = 24
        rows = _layout_at_width(mpr)

    req_capacity = math.ceil(used_total / max(1.0 - min_spare_ratio, 0.5))
    target_rows = max(min_rows, len(rows), math.ceil(req_capacity / float(mpr)))
    spare_pct_lbl = round(min_spare_ratio * 100.0)
    spare_item_txt = (
        "SPARE RAIL (20%+ Expansion)"
        if abs(min_spare_ratio - 0.20) < 1e-6
        else f"SPARE RAIL ({spare_pct_lbl}%+ Expansion)"
    )
    while len(rows) < target_rows:
        rno = len(rows) + 1
        rows.append(
            DinRailRow(
                row_no=rno,
                rail_label="SPARE",
                rail_phase="N/A",
                modules_used=0,
                modules_capacity=mpr,
                items=[spare_item_txt],
                slots=[
                    BoardModuleSlot(
                        slot_start_m=1,
                        width_m=mpr,
                        kind="spare",
                        code="SPARE",
                        label=f"SPARE RAIL ({mpr}M)",
                        phase="N/A",
                        power_loss_w=0.0,
                    )
                ],
            )
        )

    total_cap = len(rows) * mpr
    spare = max(0, total_cap - used_total)
    total_loss_w = round(sum(sl.power_loss_w for r in rows for sl in r.slots), 1)
    return rows, used_total, spare, total_cap, total_loss_w


def _circuit_slot(
    c: SolvedCircuit,
    *,
    protection_mode: Literal["rcbo", "rccb_mcb"] = "rcbo",
) -> tuple[str, BoardModuleSlot]:
    use_mcb = (
        protection_mode == "rccb_mcb" and c.spec.rcd_protected and not is_dedicated_rcbo_circuit(c)
    )
    ph = _phase_literal(c.phase)
    slot_code = c.custom_tag or c.spec.circuit_id
    if use_mcb:
        item = f"{slot_code} {c.breaker_in_a}A {c.breaker_curve.value} MCB"
        slot = BoardModuleSlot(
            slot_start_m=1,
            width_m=1,
            kind="mcb",
            code=slot_code,
            label=f"{c.breaker_in_a}A {c.breaker_curve.value}",
            phase=ph,
            circuit_id=c.spec.circuit_id,
            rating_a=c.breaker_in_a,
            power_loss_w=_device_power_loss_w("mcb", c.breaker_in_a, False),
        )
        return item, slot
    w = 4 if c.spec.is_three_phase else 2
    item = f"{slot_code} {c.breaker_in_a}A {c.breaker_curve.value} RCBO"
    slot = BoardModuleSlot(
        slot_start_m=1,
        width_m=w,
        kind="rcbo",
        code=slot_code,
        label=f"{c.breaker_in_a}A {c.breaker_curve.value}",
        phase=ph,
        circuit_id=c.spec.circuit_id,
        rating_a=c.breaker_in_a,
        power_loss_w=_device_power_loss_w("rcbo", c.breaker_in_a, c.spec.is_three_phase),
    )
    return item, slot
