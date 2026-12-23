"""IEC 60909 complex-impedance (R + jX) fault profile, vendor selectivity tables & catalog mapping.

Computes:
1. Per-circuit minimum far-end phase-neutral fault current (Ik1_min) and phase-earth
   fault current (Ipe_min) at conductor operating temperature (70°C PVC / 90°C XLPE)
   using full complex phasor impedance Z = sqrt((R_src + R_c)^2 + (X_src + X_c)^2).
2. Per-board maximum 3-phase fault current (Ik3_max), total impedance (Z_tot mΩ), and R/X ratio
   propagated down every sub-main vs switchgear breaking capacity (Icu/Icn).
3. Real published manufacturer time-current (I-t) selectivity limits (Is in kA) loaded from
   standards/vendor_selectivity.yaml (BS 88-2 gG, Schneider ComPacT NSX / Acti9, Hager h3+ / MCN).
4. Manufacturer-equivalent reference switchgear catalog codes (Hager / Schneider Acti9 / ABB).
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from cyelec.models.electrical import (
    BoardFaultAndSelectivity,
    BreakerCurve,
    CircuitCategory,
    EarthingSystem,
    ElectricalDesignResult,
    ReviewFlag,
    ReviewSeverity,
    SelectivityAnalysisResult,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.standards_loader import load_standards, resolve_standards_dir


class VendorSelectivityTables(BaseModel):
    """Validated manufacturer discrimination matrices (Is in kA)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    bs88_gg_to_mcb_ka: dict[int, dict[int, float]] = Field(default_factory=dict)
    mccb_to_mcb_ka: dict[int, dict[int, float]] = Field(default_factory=dict)
    mcb_to_mcb_ka: dict[int, dict[int, float]] = Field(default_factory=dict)

    @staticmethod
    def _lookup_matrix(
        matrix: dict[int, dict[int, float]],
        upstream_a: int,
        downstream_a: int,
        fallback: float,
    ) -> float:
        if not matrix:
            return fallback
        up_keys = sorted(matrix)
        # Conservative: select largest tabulated upstream <= requested (or smallest if below min)
        chosen_up = up_keys[0]
        for k in up_keys:
            if k <= upstream_a:
                chosen_up = k
        row = matrix[chosen_up]
        dn_keys = sorted(row)
        # Conservative: select smallest tabulated downstream >= requested (or largest if above max)
        for d in dn_keys:
            if d >= downstream_a:
                return row[d]
        return row[dn_keys[-1]]

    def lookup_bs88_to_mcb_ka(self, fuse_a: int, downstream_in_a: int) -> float:
        """Published BS 88-2 gG HRC fuse vs IEC 60898 MCB/RCBO discrimination limit Is (kA)."""
        return self._lookup_matrix(self.bs88_gg_to_mcb_ka, fuse_a, downstream_in_a, 1.2)

    def lookup_mccb_to_mcb_ka(self, mccb_in_a: int, downstream_in_a: int) -> float:
        """Published MCCB (ComPacT NSX / Hager h3+) vs MCB/RCBO discrimination limit Is (kA)."""
        return self._lookup_matrix(self.mccb_to_mcb_ka, mccb_in_a, downstream_in_a, 0.8)

    def lookup_mcb_to_mcb_ka(self, upstream_mcb_a: int, downstream_in_a: int) -> float:
        """Published upstream MCB (<=63A) vs downstream MCB/RCBO energy selectivity Is (kA)."""
        return self._lookup_matrix(self.mcb_to_mcb_ka, upstream_mcb_a, downstream_in_a, 0.3)


@lru_cache(maxsize=4)
def _load_vendor_selectivity_cached(root_str: str) -> VendorSelectivityTables:
    path = Path(root_str) / "vendor_selectivity.yaml"
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.load(fh, Loader=loader)  # nosec B506
    return VendorSelectivityTables.model_validate(raw)


def load_vendor_selectivity(standards_dir: Path | None = None) -> VendorSelectivityTables:
    """Load and cache published vendor overcurrent selectivity tables."""
    root = resolve_standards_dir(standards_dir).resolve()
    return _load_vendor_selectivity_cached(str(root))


def iec60909_source_r_x_ratio(origin_ik3_ka: float) -> float:
    """Typical IEC 60909 LV source R/X ratio by prospective fault level."""
    if origin_ik3_ka >= 10.0:
        return 0.30
    if origin_ik3_ka >= 6.0:
        return 0.50
    return 0.80


def split_source_impedance_rx(
    z_ohm: float, origin_ik3_ka: float
) -> tuple[float, float]:
    """Decompose source magnitude impedance Z into (R_src, X_src) using IEC 60909 R/X."""
    rx = iec60909_source_r_x_ratio(origin_ik3_ka)
    x_src = z_ohm / math.sqrt(1.0 + rx * rx)
    r_src = x_src * rx
    return r_src, x_src


def magnetic_trip_multiplier_max(curve: BreakerCurve) -> float:
    """Upper instantaneous magnetic trip multiple per IEC 60898-1 / IEC 60947-2."""
    if curve == BreakerCurve.B:
        return 5.0
    if curve == BreakerCurve.C:
        return 10.0
    if curve == BreakerCurve.D:
        return 20.0
    if curve == BreakerCurve.MCCB:
        return 10.0
    # BS 88-2 gG HRC fuse 0.4 s disconnection factor ~8.5x In
    return 8.5


def lookup_vendor_catalog_ref(
    *,
    breaker_in_a: int,
    curve: BreakerCurve,
    rcd_protected: bool,
    rcd_idn_ma: int | None,
    is_three_phase: bool,
    min_icu_ka: float = 6.0,
) -> str:
    """Return representative Cyprus-stocked Hager / Schneider Acti9 / ABB catalog reference."""
    icu_tag = "10kA" if min_icu_ka > 6.0 else "6kA"
    if curve == BreakerCurve.BS88:
        return f"Eaton Bussmann / Lawson NIT/TIS {breaker_in_a}A gG (80kA)"
    if curve == BreakerCurve.MCCB or breaker_in_a > 63:
        poles = "3P/4P" if is_three_phase else "2P"
        return (
            f"Schneider ComPacT NSX{max(100, breaker_in_a)}F / "
            f"Hager h3+ P160 {breaker_in_a}A {poles} (36kA)"
        )
    if rcd_protected and rcd_idn_ma is not None:
        if is_three_phase:
            return (
                f"Hager ADM/CDA + MCN3{breaker_in_a:02d} / "
                f"Schneider Acti9 iC60N+Vigi 4P {breaker_in_a}A {curve.value} "
                f"{rcd_idn_ma}mA ({icu_tag})"
            )
        series = "ADA9" if min_icu_ka <= 6.0 else "AD9"
        sch_pfx = "A9D316" if curve == BreakerCurve.B else "A9D326"
        return (
            f"Hager {series}{breaker_in_a:02d}G / "
            f"Schneider Acti9 {sch_pfx}{breaker_in_a:02d} "
            f"({breaker_in_a}A {curve.value} {rcd_idn_ma}mA {icu_tag})"
        )
    poles = "3P" if is_three_phase else "1P"
    return (
        f"Hager M{'B' if curve == BreakerCurve.B else 'C'}N{1 if not is_three_phase else 3}"
        f"{breaker_in_a:02d} / Schneider Acti9 iC60N {poles} {breaker_in_a}A {curve.value} "
        f"({icu_tag})"
    )


def compute_circuit_fault_currents(
    *,
    u0_v: float,
    ze_or_ra_ohm: float,
    earthing_system: EarthingSystem,
    r1_mohm_m: float,
    r2_mohm_m: float,
    effective_length_m: float,
    temp_mult: float,
    breaker_in_a: int,
    curve: BreakerCurve,
    origin_ik3_ka: float = 6.0,
    x1_mohm_m: float = 0.0,
) -> tuple[float, float, float, bool]:
    """Compute IEC 60909 complex (R + jX) far-end Ik1_min (L-N), Ipe_min, I_mag_max, trip pass."""
    # Source loop impedance (L-N) decomposed into R_src + j X_src (IEC 60909 Table 1)
    z_src_ln_ohm = (1.05 * u0_v) / max(origin_ik3_ka * 1000.0, 500.0)
    r_src_ln, x_src_ln = split_source_impedance_rx(z_src_ln_ohm, origin_ik3_ka)

    # Phase + neutral resistance at operating temperature + 50 Hz AC reactance (L & N)
    r_ln_ohm = (2.0 * r1_mohm_m * effective_length_m / 1000.0) * temp_mult
    x_ln_ohm = (2.0 * x1_mohm_m * effective_length_m) / 1000.0
    z_ln_total = max(0.02, math.hypot(r_src_ln + r_ln_ohm, x_src_ln + x_ln_ohm))
    ik1_min_a = round((0.95 * u0_v) / z_ln_total, 1)

    r_lpe_ohm = ((r1_mohm_m + r2_mohm_m) * effective_length_m / 1000.0) * temp_mult
    x_lpe_ohm = (2.0 * x1_mohm_m * effective_length_m) / 1000.0
    z_pe_total = max(0.02, math.hypot(ze_or_ra_ohm + r_lpe_ohm, x_lpe_ohm))
    ipe_min_a = round((0.95 * u0_v) / z_pe_total, 1)

    i_mag_max_a = round(float(breaker_in_a) * magnetic_trip_multiplier_max(curve), 1)
    # On TT systems, earth faults are cleared by 30mA RCD; L-N short circuits must trip magnetically
    if earthing_system == EarthingSystem.TT:
        inst_pass = ik1_min_a >= i_mag_max_a - 1e-6
    else:
        inst_pass = (ik1_min_a >= i_mag_max_a - 1e-6) and (ipe_min_a >= i_mag_max_a - 1e-6)

    return ik1_min_a, ipe_min_a, i_mag_max_a, inst_pass


def _estimate_fuse_mcb_discrimination_ka(fuse_a: int, downstream_in_a: int) -> float:
    """Published BS 88-2 gG fuse vs IEC 60898 MCB/RCBO discrimination limit Is (kA)."""
    return load_vendor_selectivity().lookup_bs88_to_mcb_ka(fuse_a, downstream_in_a)


def _estimate_mccb_mcb_discrimination_ka(
    upstream_in_a: int,
    downstream_in_a: int,
    *,
    upstream_curve: BreakerCurve = BreakerCurve.MCCB,
) -> float:
    """Published upstream MCCB or MCB vs downstream MCB/RCBO selectivity limit Is (kA)."""
    tables = load_vendor_selectivity()
    if upstream_curve == BreakerCurve.BS88:
        return tables.lookup_bs88_to_mcb_ka(upstream_in_a, downstream_in_a)
    if upstream_curve == BreakerCurve.MCCB or upstream_in_a > 63:
        return tables.lookup_mccb_to_mcb_ka(upstream_in_a, downstream_in_a)
    return tables.lookup_mcb_to_mcb_ka(upstream_in_a, downstream_in_a)


def evaluate_fault_and_selectivity(
    design: ElectricalDesignResult,
) -> tuple[SelectivityAnalysisResult, list[ReviewFlag]]:
    """Compute installation-wide IEC 60909 R+jX fault profile & vendor I-t selectivity."""
    tables = load_vendor_selectivity()
    cables_std = load_standards().cables
    eac = design.eac_compliance
    u0_v = 230.0

    # If a dedicated MV/LV transformer is sized, use its LV busbar Ik3_max when higher
    origin_ik3_ka = max(1.0, design.prospective_fault_current_ka)
    if (
        design.power_source_design is not None
        and design.power_source_design.has_mv_lv_transformer
        and design.power_source_design.transformer_ik3_ka is not None
    ):
        origin_ik3_ka = max(origin_ik3_ka, design.power_source_design.transformer_ik3_ka)

    # Single-phase minimum fault at origin (IEC 60909 c_min=0.95 / typical Z0/Z1 ratio)
    origin_ik1_ka = round(origin_ik3_ka * 0.72, 2)
    z_origin_ohm = (1.05 * u0_v) / max(origin_ik3_ka * 1000.0, 500.0)
    r_origin_ohm, x_origin_ohm = split_source_impedance_rx(z_origin_ohm, origin_ik3_ka)

    from cyelec.solver.eac_compliance import eac_cutout_fuse_rating_a

    eac_fuse_a = eac_cutout_fuse_rating_a(eac.recommended_main_breaker_a)

    if origin_ik3_ka > 15.0:
        min_icu_ka = 36.0
    elif origin_ik3_ka > 10.0:
        min_icu_ka = 15.0
    elif origin_ik3_ka > 6.0 or eac.ct_metering_required:
        min_icu_ka = 10.0
    else:
        min_icu_ka = 6.0
    by_board: dict[str, list[SolvedCircuit]] = {}
    for c in design.circuits:
        by_board.setdefault(c.spec.board_id, []).append(c)

    sub_by_id = {sm.board_id: sm for sm in design.sub_mains}
    board_ids = [design.building.db_anchor.id, *[sb.board_id for sb in design.building.sub_boards]]
    for bid in by_board:
        if bid not in board_ids:
            board_ids.append(bid)

    boards: list[BoardFaultAndSelectivity] = []
    flags: list[ReviewFlag] = []

    # Determine effective main incomer TT selective RCD rating (300mA S when sub-mains present
    # and Ra <= 166 Ohm, else design.tt_main_rcd_ma)
    main_rcd_ma: int | None = None
    if design.earthing_system == EarthingSystem.TT and design.include_tt_main_rcd_s:
        main_rcd_ma = (
            300
            if (design.sub_mains and design.ze_or_ra_ohm <= 166.0 and design.tt_main_rcd_ma < 300)
            else design.tt_main_rcd_ma
        )

    # Check if secondary sub-DB feeders (DB-POOL, DB-EV) mistakenly use instantaneous 30mA
    # upstream of their own local 30mA RCBOs.
    series_30ma_feeders: dict[str, list[str]] = {}
    for c in design.circuits:
        s = c.spec
        is_sub_feeder = (
            (s.category == CircuitCategory.POOL and design.residential_brief.include_pool)
            or (
                s.category == CircuitCategory.EV_CHARGER
                and "sub-db" in s.description.lower()
            )
        )
        if is_sub_feeder and s.rcd_protected and (s.rcd_idn_ma or 0) <= 30:
            series_30ma_feeders.setdefault(s.board_id, []).append(s.circuit_id)

    for bid in board_ids:
        b_ckts = by_board.get(bid, [])
        sm = sub_by_id.get(bid)
        max_ckt = max(b_ckts, key=lambda c: c.breaker_in_a) if b_ckts else None
        max_in = max_ckt.breaker_in_a if max_ckt is not None else 32
        max_dev_lbl = max_ckt.device_label if max_ckt is not None else "32A Type B RCBO 30mA"

        if sm is None:
            ik3_ka = round(origin_ik3_ka, 2)
            ik1_ka = origin_ik1_ka
            z_tot_mohm = round(z_origin_ohm * 1000.0, 2)
            rx_val = round(r_origin_ohm / max(x_origin_ohm, 1e-6), 2)
            up_lbl = f"EAC Service Cut-Out {eac_fuse_a}A BS 88-2 gG Fuse"
            disc_is_ka = _estimate_fuse_mcb_discrimination_ka(eac_fuse_a, max_in)
            vendor_ref = (
                f"BS 88-2 gG {eac_fuse_a}A -> Hager/Acti9 {max_in}A RCBO ({min_icu_ka:g}kA)"
            )
            parent_id = None
        else:
            # Walk ancestor chain so multi-tier sub-boards (e.g. MDB -> DB-1F -> DB-ROOF)
            # accumulate true upstream impedance
            r_chain = 0.0
            x_chain = 0.0
            cur_sm: SolvedSubMain | None = sm
            seen_ids: set[str] = set()
            while cur_sm is not None and cur_sm.board_id not in seen_ids:
                seen_ids.add(cur_sm.board_id)
                mat = cur_sm.conductor_material
                runs = float(max(1, cur_sm.parallel_runs))
                r20 = cables_std.get_r20_mohm_per_m(cur_sm.cable_mm2, mat) / runs
                x50 = cables_std.get_x_mohm_per_m(cur_sm.cable_mm2, mat) / runs
                r_chain += (r20 * cur_sm.length_m) / 1000.0
                x_chain += (x50 * cur_sm.length_m) / 1000.0
                cur_sm = sub_by_id.get(cur_sm.parent_board_id)
            r_tot = r_origin_ohm + r_chain
            x_tot = x_origin_ohm + x_chain
            z_tot_ohm = math.hypot(r_tot, x_tot)
            z_tot_mohm = round(z_tot_ohm * 1000.0, 2)
            rx_val = round(r_tot / max(x_tot, 1e-6), 2)
            # Propagated complex 3-phase symmetrical fault current (IEC 60909)
            ik3_calc = round((1.05 * u0_v) / max(z_tot_ohm * 1000.0, 1e-3), 2)
            ik3_ka = (
                round(sm.downstream_ipf_ka, 2) if sm.downstream_ipf_ka is not None else ik3_calc
            )
            z_ln_sub = math.hypot(r_origin_ohm + 2.0 * r_chain * 1.2, x_origin_ohm + 2.0 * x_chain)
            ik1_ka = round((0.95 * u0_v) / max(z_ln_sub * 1000.0, 1e-3), 2)
            up_lbl = f"{sm.parent_board_id} {sm.device_label}"
            disc_is_ka = _estimate_mccb_mcb_discrimination_ka(
                sm.breaker_in_a, max_in, upstream_curve=sm.breaker_curve
            )
            up_fam = (
                f"ComPacT NSX / Hager h3+ {sm.breaker_in_a}A MCCB"
                if (sm.breaker_curve == BreakerCurve.MCCB or sm.breaker_in_a > 63)
                else f"Hager/Acti9 {sm.breaker_in_a}A Type {sm.breaker_curve.value}"
            )
            vendor_ref = f"{up_fam} -> Acti9/Hager {max_in}A RCBO ({min_icu_ka:g}kA)"
            parent_id = sm.parent_board_id

        # Real BS 7671 Reg 536.4.1.4 vertical RCD selectivity check per board
        board_rcd_sel_pass = True
        rcd_fail_reason = ""
        bad_feeders = series_30ma_feeders.get(bid, [])
        if bad_feeders:
            board_rcd_sel_pass = False
            rcd_fail_reason = (
                f"Instantaneous 30mA RCD on sub-DB feeder(s) {', '.join(bad_feeders)} "
                "in series with downstream 30mA RCBOs."
            )
        elif sm is not None and sm.rcd_selective_type_s:
            min_down_idn = min(
                (c.spec.rcd_idn_ma for c in b_ckts if c.spec.rcd_protected and c.spec.rcd_idn_ma),
                default=30,
            )
            if 3 * min_down_idn > 100:
                board_rcd_sel_pass = False
                rcd_fail_reason = (
                    f"Sub-main 100mA Type-S RCD lacks 3:1 selectivity against downstream "
                    f"{min_down_idn}mA RCD (BS 7671 Reg 536.4.1.4)."
                )
            elif (
                parent_id == design.building.db_anchor.id
                and main_rcd_ma is not None
                and main_rcd_ma < 300
                and not sm.independent_eac_meter
            ):
                board_rcd_sel_pass = False
                rcd_fail_reason = (
                    f"Upstream MDB {main_rcd_ma}mA Type-S RCD lacks 3:1 selectivity over "
                    f"{bid} 100mA Type-S sub-main RCD; upgrade MDB F0 to 300mA Type-S."
                )

        icu_pass = min_icu_ka >= ik3_ka - 1e-6
        sel_type: Literal["total", "partial", "check_required"]
        if disc_is_ka >= ik3_ka - 1e-6:
            sel_type = "total"
            note = (
                f"Total discrimination up to Ik3={ik3_ka:.2f} kA "
                f"(Vendor Is={disc_is_ka:.1f} kA >= Ik3, Z={z_tot_mohm:.1f} mΩ, R/X={rx_val:.2f})."
            )
        elif disc_is_ka >= ik1_ka * 0.5:
            sel_type = "partial"
            note = (
                f"Partial selectivity up to Vendor Is={disc_is_ka:.1f} kA "
                f"(Ik3={ik3_ka:.2f} kA, Z={z_tot_mohm:.1f} mΩ; full overload discrimination)."
            )
        else:
            sel_type = "check_required"
            note = (
                f"Energy-limited MCB-to-MCB discrimination Is={disc_is_ka:.1f} kA vs "
                f"Ik3={ik3_ka:.2f} kA (Z={z_tot_mohm:.1f} mΩ); upgrade sub-main to selective "
                "MCCB or BS 88-2 gG switch-fuse for full discrimination."
            )
        if not board_rcd_sel_pass and rcd_fail_reason:
            note = f"{note} RCD selectivity issue: {rcd_fail_reason}"

        if not icu_pass:
            flags.append(
                ReviewFlag(
                    code="BOARD_BREAKING_CAPACITY_EXCEEDED",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 434.5.1 / IEC 60947-2",
                    message=(
                        f"Board {bid} prospective fault current Ik3={ik3_ka:.2f} kA exceeds "
                        f"specified switchgear breaking capacity Icu={min_icu_ka:g} kA."
                    ),
                    requires_etek_signoff=True,
                )
            )
        if sel_type == "check_required":
            flags.append(
                ReviewFlag(
                    code="BOARD_SELECTIVITY_CHECK_REQUIRED",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 536.4.1 / IEC 60947-2 Annex A",
                    message=(
                        f"Board {bid} upstream/downstream discrimination limit "
                        f"Is={disc_is_ka:.1f} kA is below Ik3={ik3_ka:.2f} kA; verify "
                        "manufacturer cascading/selectivity tables or upgrade to selective MCCB."
                    ),
                    requires_etek_signoff=True,
                )
            )
        if not board_rcd_sel_pass:
            flags.append(
                ReviewFlag(
                    code="RCD_SELECTIVITY_VIOLATION",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    regulation_ref="BS 7671 Reg 536.4.1.4 / IEC 61008-1",
                    message=f"Board {bid}: {rcd_fail_reason}",
                    requires_etek_signoff=True,
                )
            )

        boards.append(
            BoardFaultAndSelectivity(
                board_id=bid,
                parent_board_id=parent_id,
                upstream_device_label=up_lbl,
                downstream_max_device_label=max_dev_lbl,
                ik3_max_ka=ik3_ka,
                ik1_min_ka=ik1_ka,
                z_total_mohm=z_tot_mohm,
                r_x_ratio=rx_val,
                device_icu_ka=min_icu_ka,
                breaking_capacity_pass=icu_pass,
                discrimination_limit_is_ka=round(disc_is_ka, 2),
                selectivity_type=sel_type,
                rcd_selectivity_pass=board_rcd_sel_pass,
                vendor_coordination_ref=vendor_ref,
                note=note,
            )
        )

    all_icu = all(b.breaking_capacity_pass for b in boards)
    all_inst = all(c.instantaneous_trip_pass for c in design.circuits)
    all_sel = all(
        b.selectivity_type in ("total", "partial") and b.rcd_selectivity_pass for b in boards
    )

    for c in design.circuits:
        if not c.instantaneous_trip_pass:
            flags.append(
                ReviewFlag(
                    code="IEC60909_INSTANTANEOUS_TRIP_FAIL",
                    severity=ReviewSeverity.WARNING,
                    category="bs7671",
                    circuit_id=c.spec.circuit_id,
                    regulation_ref="IEC 60909 / BS 7671 Reg 434.5",
                    message=(
                        f"Circuit {c.spec.circuit_id} far-end minimum short-circuit current "
                        f"Ik1_min={c.ik1_min_a} A is below magnetic trip threshold "
                        f"{c.magnetic_trip_max_a} A ({c.device_label}). Upsize cable or change "
                        "to Type B curve."
                    ),
                    requires_etek_signoff=True,
                )
            )

    summary = SelectivityAnalysisResult(
        origin_ik3_max_ka=round(origin_ik3_ka, 2),
        origin_ik1_min_ka=origin_ik1_ka,
        eac_main_fuse_a=eac_fuse_a,
        vendor_table_version=tables.standards_version,
        boards=boards,
        all_breaking_capacity_pass=all_icu,
        all_instantaneous_trip_pass=all_inst,
        all_selectivity_pass=all_sel,
    )
    return summary, flags
