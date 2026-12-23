"""IEC 61439 enclosure catalog, circuit slots, door schedules, thermal & board finalization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from cyelec.models.electrical import (
    BoardCircuitLegendRow,
    BoardModuleSlot,
    BoardOverride,
    DinRailBoardLayout,
    DinRailRow,
    ElectricalDesignResult,
    ResidentialSystemsBrief,
    SolvedCircuit,
)
from cyelec.solver.engineering.din_packing import (
    _board_phase_loads_a,
    _build_per_phase_groups,
    _circuit_slot,
    _pack_din_slots,
    _pack_per_phase_din_slots,
    _SlotPhase,
)

_IP_OVERRIDE_MAP: dict[str, str] = {
    "IP40": "IP40 / IK07",
    "IP41": "IP41 / IK08",
    "IP55": "IP55 / IK08",
    "IP65": "IP65 / IK09",
}

_MOUNTING_LABEL_MAP: dict[str, str] = {
    "flush": "Flush-Mounted",
    "surface": "Surface-Mounted",
    "floor_standing": "Floor-Standing",
}


def _sort_circuits_by_order(
    circuits: list[SolvedCircuit],
    circuit_order: list[str],
) -> list[SolvedCircuit]:
    """Return circuits ordered by explicit circuit_order list, preserving order for unlisted IDs."""
    if not circuit_order:
        return circuits
    rank = {cid: idx for idx, cid in enumerate(circuit_order)}
    return [
        c
        for _, c in sorted(
            enumerate(circuits),
            key=lambda pair: (rank.get(pair[1].spec.circuit_id, 100_000), pair[0]),
        )
    ]


def _resolve_board_spd(
    ov: BoardOverride | None,
    *,
    default_present: bool,
    default_t12: bool,
) -> tuple[bool, str, str]:
    """Resolve (include_spd, spd_txt, spd_lbl) respecting BoardOverride.spd_mode."""
    mode = ov.spd_mode if ov is not None else None
    if mode == "none":
        return False, "", ""
    if mode == "type_1_2":
        return True, "SPD TYPE 1+2 50kA", "T1+2 50kA"
    if mode == "type_2":
        return True, "SPD TYPE 2 40kA", "T2 40kA"
    if not default_present:
        return False, "", ""
    if default_t12:
        return True, "SPD TYPE 1+2 50kA", "T1+2 50kA"
    return True, "SPD TYPE 2 40kA", "T2 40kA"


def _enclosure_catalog_spec(
    n_rows: int,
    mpr: int,
    spare_pct: float,
    busbar_req_a: int,
    *,
    is_panelboard_61439_2: bool = False,
    is_commercial: bool = False,
    is_outdoor_ip65: bool = False,
    per_phase_layout: bool = False,
    protection_mode: Literal["rcbo", "rccb_mcb"] = "rcbo",
    ip_override: Literal["IP40", "IP41", "IP55", "IP65"] | None = None,
    mounting_override: Literal["flush", "surface", "floor_standing"] | None = None,
) -> tuple[str, str, float, str, str, int, str]:
    """Return (enclosure_spec, dims_mm, max_diss_w, ip_rating, std_ref, busbar_a, term_bars)."""
    cap = n_rows * mpr
    mount_sfx = f", {_MOUNTING_LABEL_MAP[mounting_override]}" if mounting_override else ""

    if is_outdoor_ip65:
        busbar_a = max(63, busbar_req_a) if busbar_req_a > 63 else 63
        dims = "310 x 440 x 155 mm" if cap <= 24 else "380 x 560 x 170 mm"
        max_diss = 48.0 if cap <= 24 else 72.0
        ip = _IP_OVERRIDE_MAP[ip_override] if ip_override else "IP65 / IK08"
        ip_short = ip_override or "IP65/IK08"
        std_ref = "IEC 61439-3 / BS 7671 Sec. 702 (Outdoor Pool Plant)"
        enc = (
            f"Weatherproof UV-Stabilized GRP/Polycarbonate Enclosure{mount_sfx}, "
            f"{n_rows}x{mpr}M ({cap}M total, {spare_pct:.0f}% spare), {ip_short}"
        )
        bars = (
            f"{busbar_a}A 3P+N Comb Busbar + Brass N/PE Bars + BS 7671 Sec. 702 "
            "Supplementary Equipotential Bonding Bar (6mm² Cu)"
        )
        return enc, dims, max_diss, ip, std_ref, busbar_a, bars

    if is_panelboard_61439_2:
        busbar_a = (
            630
            if busbar_req_a > 400
            else (400 if busbar_req_a > 250 else 250)
        )
        dims = "800 x 1200 x 250 mm" if busbar_a <= 250 else "800 x 1600 x 300 mm"
        max_diss = 260.0 if busbar_a <= 250 else 360.0
        ip = _IP_OVERRIDE_MAP[ip_override] if ip_override else "IP41 / IK09"
        ip_short = ip_override or "IP41"
        std_ref = "IEC 61439-2 Form 2b MCCB Panelboard"
        enc = (
            f"Powder-Coated Steel MCCB Panelboard{mount_sfx} "
            f"(IEC 61439-2 Form 2b, {busbar_a}A Cu Busbars), "
            f"{n_rows}x{mpr}M ({cap}M equiv, {spare_pct:.0f}% spare), {ip_short}"
        )
        bars = (
            f"{busbar_a}A Tin-Plated 3P+N Copper Busbar Stack (Icw 25kA/1s) + "
            f"Full-Rated Cu Neutral & Earth Bars"
        )
        return enc, dims, max_diss, ip, std_ref, busbar_a, bars

    busbar_a = (
        630
        if busbar_req_a > 400
        else (
            400
            if busbar_req_a > 250
            else (
                250
                if busbar_req_a > 160
                else (160 if busbar_req_a > 125 else (125 if busbar_req_a > 80 else 100))
            )
        )
    )
    if mpr <= 12:
        dims_map12 = {
            1: ("310 x 260 x 120 mm", 36.0),
            2: ("310 x 380 x 120 mm", 48.0),
            3: ("310 x 510 x 120 mm", 66.0),
            4: ("310 x 640 x 120 mm", 84.0),
            5: ("310 x 770 x 120 mm", 102.0),
        }
        dims, max_diss = dims_map12.get(
            n_rows, (f"310 x {130 + n_rows * 130} x 120 mm", round(24.0 + n_rows * 18.0, 1))
        )
    elif mpr <= 18:
        dims_map = {
            1: ("420 x 260 x 120 mm", 42.0),
            2: ("420 x 380 x 120 mm", 62.0),
            3: ("420 x 520 x 120 mm", 86.0),
            4: ("420 x 660 x 120 mm", 112.0),
            5: ("420 x 800 x 120 mm", 138.0),
        }
        dims, max_diss = dims_map.get(
            n_rows, (f"420 x {160 + n_rows * 130} x 120 mm", 155.0)
        )
    else:
        dims_map24 = {
            1: ("540 x 280 x 140 mm", 60.0),
            2: ("540 x 420 x 140 mm", 90.0),
            3: ("540 x 560 x 140 mm", 122.0),
            4: ("540 x 700 x 140 mm", 155.0),
            5: ("540 x 850 x 140 mm", 190.0),
            6: ("540 x 990 x 140 mm", 225.0),
        }
        dims, max_diss = dims_map24.get(
            n_rows, (f"540 x {160 + n_rows * 140} x 140 mm", 240.0)
        )

    if is_commercial:
        ip = _IP_OVERRIDE_MAP[ip_override] if ip_override else "IP40 / IK08"
        ip_short = ip_override or "IP40"
        std_ref = "IEC 61439-3 Commercial Steel Distribution Board"
        mount_desc = (
            _MOUNTING_LABEL_MAP[mounting_override] if mounting_override else "Flush/Surface"
        )
        enc = (
            f"Commercial Steel {mount_desc} Distribution Board (IEC 61439-3), "
            f"{n_rows}x{mpr}M ({cap}M total, {spare_pct:.0f}% spare), {ip_short}"
        )
    else:
        ip = _IP_OVERRIDE_MAP[ip_override] if ip_override else "IP40 / IK07"
        ip_short = ip_override or "IP40"
        std_ref = "IEC 61439-3 / BS 7671 Reg 421.1.201"
        enc = (
            f"Non-Combustible Steel Enclosure{mount_sfx} (Reg 421.1.201), "
            f"{n_rows}x{mpr}M ({cap}M total, {spare_pct:.0f}% spare), {ip_short}"
        )
    ways = max(12, cap // 2)
    if per_phase_layout and protection_mode == "rccb_mcb":
        bars = (
            f"{busbar_a}A 3P+N Distribution Block + 3× Phase-Grouped 1P Comb Busbars "
            f"(Q-L1/L2/L3 Isolators + F-L1/L2/L3 30mA RCCB) + 3× Split Neutral & {ways}-Way PE Bars"
        )
    elif per_phase_layout:
        bars = (
            f"{busbar_a}A 3P+N Distribution Block + 3× Dedicated L1/L2/L3 1P+N Comb Busbars "
            f"(Q-L1/L2/L3 Phase Isolators) + {ways}-Way Brass N/PE Bars"
        )
    else:
        bars = (
            f"{busbar_a}A Insulated 3P+N Fork/Pin Comb Busbars + "
            f"{ways}-Way Brass Neutral & Earth Terminal Bars"
        )
    return enc, dims, max_diss, ip, std_ref, busbar_a, bars


def _build_door_legend(
    rows: list[DinRailRow],
    circuits_by_id: dict[str, SolvedCircuit],
    extra_entries: dict[str, tuple[str, str, str]],
) -> list[BoardCircuitLegendRow]:
    """Generate BS 7671 Reg 514.9.1 Inside-Door Circuit Directory for every active way."""
    legend: list[BoardCircuitLegendRow] = []
    way = 1
    for row in rows:
        for sl in row.slots:
            if sl.kind == "spare":
                continue
            way_ref = ""
            display_tag: str | None = None
            desc_is_custom = False
            if sl.circuit_id and sl.circuit_id in circuits_by_id:
                c = circuits_by_id[sl.circuit_id]
                if sl.kind == "mcb":
                    dev_spec = (
                        f"{c.breaker_in_a}A {c.breaker_curve.value} MCB "
                        f"(via F-{c.phase.value} 30mA RCCB)"
                    )
                else:
                    rcd_tag = f" / {c.spec.rcd_idn_ma}mA" if c.spec.rcd_protected else ""
                    dev_spec = f"{c.breaker_in_a}A {c.breaker_curve.value} RCBO{rcd_tag}"
                mat_lbl = "Al" if c.conductor_material == "aluminium" else "Cu"
                ins_lbl = (
                    " FP200"
                    if c.insulation_type == "fp_cwz"
                    else (" XLPE" if c.insulation_type == "xlpe_90c" else "")
                )
                run_pfx = f"{c.parallel_runs}×" if c.parallel_runs > 1 else ""
                cable_spec = f"{run_pfx}{c.cable_mm2:g}/{c.cpc_mm2:g} mm² {mat_lbl}{ins_lbl}"
                desc = c.spec.description
                way_ref = c.board_way_ref
                display_tag = c.custom_tag or None
                desc_is_custom = c.spec.description_is_custom
            elif sl.code in extra_entries:
                dev_spec, cable_spec, desc = extra_entries[sl.code]
            else:
                dev_spec = sl.label
                cable_spec = "Internal Busbar"
                desc = sl.code
            legend.append(
                BoardCircuitLegendRow(
                    way_no=way,
                    rail_no=row.row_no,
                    circuit_id=sl.circuit_id or sl.code,
                    display_tag=display_tag,
                    way_ref=way_ref,
                    phase=sl.phase,
                    device_spec=dev_spec,
                    cable_spec=cable_spec,
                    description=desc,
                    description_is_custom=desc_is_custom,
                )
            )
            way += 1
    return legend


def _meter_tails_spec(main_in_a: int, is_3p: bool) -> str:
    from cyelec.solver.eac_compliance import eac_main_feeder_spec

    _, spec = eac_main_feeder_spec(
        main_in_a,
        3 if is_3p else 1,
        ct_metering=main_in_a > 100,
    )
    return spec


def _finalize_board(
    *,
    board_id: str,
    floor: str,
    board_role: Literal[
        "main",
        "meter_bank",
        "secondary_floor",
        "secondary_pool",
        "secondary_eps",
        "secondary_ev",
        "secondary_functional",
    ],
    parent_board_id: str | None,
    raw_slots: list[tuple[str, BoardModuleSlot]],
    circuits: list[SolvedCircuit],
    extra_legend: dict[str, tuple[str, str, str]],
    incoming_supply_spec: str,
    incoming_ipf_ka: float,
    min_device_icu_ka: float,
    selectivity_pass: bool,
    selectivity_note: str,
    busbar_req_a: int,
    is_panelboard_61439_2: bool = False,
    is_commercial: bool = False,
    is_outdoor_ip65: bool = False,
    modules_per_row: int = 18,
    min_rows: int = 2,
    per_phase_circuits: list[SolvedCircuit] | None = None,
    aux_slots: list[tuple[str, BoardModuleSlot]] | None = None,
    protection_mode: Literal["rcbo", "rccb_mcb"] = "rcbo",
    is_three_phase_board: bool = True,
    eac_meter_id: str | None = None,
    board_override: BoardOverride | None = None,
) -> DinRailBoardLayout:
    legend_copy = dict(extra_legend)

    eff_floor = (
        board_override.floor.strip()
        if (board_override is not None and board_override.floor and board_override.floor.strip())
        else floor
    )
    eff_short_label = (
        board_override.short_label.strip()
        if (
            board_override is not None
            and board_override.short_label
            and board_override.short_label.strip()
        )
        else None
    )
    eff_display_name = (
        board_override.display_name.strip()
        if (
            board_override is not None
            and board_override.display_name
            and board_override.display_name.strip()
        )
        else None
    )
    eff_mpr = (
        board_override.modules_per_row
        if (board_override is not None and board_override.modules_per_row is not None)
        else modules_per_row
    )
    strict_mpr = bool(board_override is not None and board_override.modules_per_row is not None)
    eff_min_rows = (
        board_override.min_rows
        if (board_override is not None and board_override.min_rows is not None)
        else min_rows
    )
    eff_min_spare_ratio = (
        board_override.min_spare_pct / 100.0
        if (board_override is not None and board_override.min_spare_pct is not None)
        else 0.20
    )
    eff_prot = (
        board_override.protection_mode
        if (board_override is not None and board_override.protection_mode is not None)
        else protection_mode
    )
    eff_ip_ov = board_override.ip_rating if board_override is not None else None
    eff_mount_ov = board_override.mounting if board_override is not None else None
    eff_order = list(board_override.circuit_order) if board_override is not None else []

    eff_circuits = _sort_circuits_by_order(circuits, eff_order) if eff_order else circuits
    eff_per_phase = (
        _sort_circuits_by_order(per_phase_circuits, eff_order)
        if (per_phase_circuits is not None and eff_order)
        else per_phase_circuits
    )

    use_per_phase = bool(
        eff_per_phase
        and not is_panelboard_61439_2
        and not is_outdoor_ip65
        and any(not c.spec.is_three_phase for c in eff_per_phase)
    )
    if use_per_phase and eff_per_phase is not None:
        groups = _build_per_phase_groups(
            raw_slots,
            eff_per_phase,
            protection_mode=eff_prot,
            phase_switch_in_a=busbar_req_a,
            is_three_phase_board=is_three_phase_board,
            extra_legend=legend_copy,
            aux_slots=aux_slots,
            circuit_order=eff_order or None,
        )
        rows, used, spare, cap, loss_w = _pack_per_phase_din_slots(
            groups,
            modules_per_row=eff_mpr,
            min_spare_ratio=eff_min_spare_ratio,
            min_rows=eff_min_rows,
            strict_mpr=strict_mpr,
        )
    else:
        combined_slots = list(raw_slots)
        if eff_per_phase:
            for c in eff_per_phase:
                combined_slots.append(_circuit_slot(c, protection_mode=eff_prot))
        if aux_slots:
            combined_slots.extend(aux_slots)
        rows, used, spare, cap, loss_w = _pack_din_slots(
            combined_slots,
            modules_per_row=eff_mpr,
            min_spare_ratio=eff_min_spare_ratio,
            min_rows=eff_min_rows,
            default_rail_label="MAIN / 3P" if is_three_phase_board else "MAIN",
            default_rail_phase="3P" if is_three_phase_board else "L1",
            strict_mpr=strict_mpr,
        )
        groups = []

    mpr = rows[0].modules_capacity if rows else eff_mpr
    spare_pct = round(100.0 * spare / max(cap, 1), 1)
    enc, dims, max_diss, ip, std_ref, busbar_a, bars = _enclosure_catalog_spec(
        len(rows),
        mpr,
        spare_pct,
        busbar_req_a,
        is_panelboard_61439_2=is_panelboard_61439_2,
        is_commercial=is_commercial,
        is_outdoor_ip65=is_outdoor_ip65,
        per_phase_layout=use_per_phase and is_three_phase_board,
        protection_mode=eff_prot,
        ip_override=eff_ip_ov,
        mounting_override=eff_mount_ov,
    )
    # Bump enclosure size by 1 spare rail if IEC 60890 thermal budget exceeded
    if loss_w > max_diss and not is_panelboard_61439_2:
        retry_mpr = mpr if strict_mpr else max(mpr, 24)
        if use_per_phase and groups:
            rows, used, spare, cap, loss_w = _pack_per_phase_din_slots(
                groups,
                modules_per_row=retry_mpr,
                min_spare_ratio=eff_min_spare_ratio,
                min_rows=len(rows) + 1,
                strict_mpr=strict_mpr,
            )
        else:
            combined_retry = list(raw_slots)
            if eff_per_phase:
                for c in eff_per_phase:
                    combined_retry.append(_circuit_slot(c, protection_mode=eff_prot))
            if aux_slots:
                combined_retry.extend(aux_slots)
            rows, used, spare, cap, loss_w = _pack_din_slots(
                combined_retry,
                modules_per_row=retry_mpr,
                min_spare_ratio=eff_min_spare_ratio,
                min_rows=len(rows) + 1,
                strict_mpr=strict_mpr,
            )
        mpr = rows[0].modules_capacity
        spare_pct = round(100.0 * spare / max(cap, 1), 1)
        enc, dims, max_diss, ip, std_ref, busbar_a, bars = _enclosure_catalog_spec(
            len(rows),
            mpr,
            spare_pct,
            busbar_req_a,
            is_panelboard_61439_2=is_panelboard_61439_2,
            is_commercial=is_commercial,
            is_outdoor_ip65=is_outdoor_ip65,
            per_phase_layout=use_per_phase and is_three_phase_board,
            protection_mode=eff_prot,
            ip_override=eff_ip_ov,
            mounting_override=eff_mount_ov,
        )

    if board_role == "meter_bank":
        ip_short_mb = eff_ip_ov or "IP41"
        mount_mb = f", {_MOUNTING_LABEL_MAP[eff_mount_ov]}" if eff_mount_ov else ""
        std_ref = "Cyprus EAC Central Multi-Meter Bank & Busbar Chamber (IEC 61439-2)"
        enc = (
            f"EAC Sealable Central Multi-Unit Metering Panel & {busbar_a}A Cu Busbar Chamber"
            f"{mount_mb} (IEC 61439-2 Form 2b, {len(rows)}×{mpr}M equiv, {spare_pct:.0f}% spare), "
            f"{ip_short_mb}"
        )
    elif board_role == "secondary_eps":
        std_ref = f"{std_ref} / EAC 2026 Storage EPS"
    elif board_role == "secondary_ev":
        std_ref = "IEC 61439-3 / BS 7671 Sec. 722 & EU EPBD EV-Ready"
        bars = (
            f"{busbar_a}A 3P+N Comb Busbar + Brass N/PE Bars + "
            "BS 7671 Sec. 722 Protective Earth & DLM CT Terminal Block"
        )
    c_by_id = {c.spec.circuit_id: c for c in eff_circuits}
    door_legend = _build_door_legend(rows, c_by_id, legend_copy)
    return DinRailBoardLayout(
        board_id=board_id,
        short_label=eff_short_label,
        display_name=eff_display_name,
        floor=eff_floor,
        board_role=board_role,
        parent_board_id=parent_board_id,
        eac_meter_id=eac_meter_id,
        standard_ref=std_ref,
        ip_rating=ip,
        busbar_rating_a=busbar_a,
        incoming_supply_spec=incoming_supply_spec,
        enclosure_dims_mm=dims,
        terminal_bars_spec=bars,
        power_dissipation_w=loss_w,
        max_enclosure_dissipation_w=max_diss,
        thermal_pass=loss_w <= max_diss + 1e-9,
        phase_loads_a=_board_phase_loads_a(eff_circuits),
        total_modules_used=used,
        spare_modules=spare,
        total_modules_capacity=cap,
        spare_pct=spare_pct,
        enclosure_spec=enc,
        rows=rows,
        door_legend=door_legend,
        incoming_ipf_ka=round(incoming_ipf_ka, 2),
        min_device_icu_ka=min_device_icu_ka,
        selectivity_pass=selectivity_pass,
        selectivity_note=selectivity_note,
    )


def is_spd_type12_required(design: ElectricalDesignResult) -> bool:
    """Return True when SPD Type 1+2 is mandatory (IEC 62305 LPS or EAC HMY 58.18-1 overhead)."""
    lps_req = bool(design.lightning_risk is not None and design.lightning_risk.lps_required)
    is_overhead = bool(
        design.eac_metadata is not None and design.eac_metadata.supply_connection_type == "overhead"
    )
    return lps_req or is_overhead


def _min_icu_for_ipf_ka(ipf_ka: float, *, ct_metering: bool = False) -> float:
    """Return required IEC 60898 / 60947-2 switchgear breaking capacity Icu (kA) for Ipf."""
    if ipf_ka > 15.0:
        return 36.0
    if ipf_ka > 10.0:
        return 15.0
    if ipf_ka > 6.0 or ct_metering:
        return 10.0
    return 6.0


def _pv_ac_feeder_spec(pv_kva: float, is_3p: bool) -> tuple[int, str]:
    """Size PV bidirectional AC RCBO/isolator rating (A) & Cu cable spec from inverter kVA."""
    import math

    use_3p = is_3p and pv_kva > 4.2
    i_pv = (pv_kva * 1000.0) / (math.sqrt(3.0) * 400.0) if use_3p else (pv_kva * 1000.0) / 230.0
    req_a = i_pv * 1.25
    rating_a = next((r for r in (16, 20, 25, 32, 40, 50, 63, 80, 100, 125) if r >= req_a), 125)
    if rating_a <= 25:
        cable = "4/4 mm² Cu"
    elif rating_a <= 32:
        cable = "6/6 mm² Cu"
    elif rating_a <= 50:
        cable = "10/10 mm² Cu"
    elif rating_a <= 63:
        cable = "16/16 mm² Cu"
    elif rating_a <= 80:
        cable = "25/16 mm² Cu"
    else:
        cable = "35/16 mm² Cu"
    return rating_a, cable


@dataclass(frozen=True)
class _DinBoardContext:
    """Shared supply and fault context for IEC 61439 main & secondary board builders."""

    design: ElectricalDesignResult
    is_3p: bool
    brief: ResidentialSystemsBrief
    ipf_origin: float
    min_icu: float
    is_commercial: bool
    supply_in: int
    main_in: int
    spd_txt: str
    spd_lbl: str
    incomer_ph: _SlotPhase
    poles_lbl: str
    w_main: int
    spd_t12_default: bool = False
    board_overrides: dict[str, BoardOverride] = field(default_factory=dict)
    eps_circuit_ids: frozenset[str] = field(default_factory=frozenset)
