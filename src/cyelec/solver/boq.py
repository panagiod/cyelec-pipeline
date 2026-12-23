"""Deterministic Cyprus Electrical Bill of Quantities (BOQ) generator in EUR + 19% VAT."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from typing import Literal

from cyelec.models.building import BuildingType
from cyelec.models.electrical import (
    BoqItem,
    BoqRateOverrides,
    BoqSummary,
    CircuitCategory,
    EarthingSystem,
    ElectricalDesignResult,
)
from cyelec.models.spatial import DeviceType, SpatialLayoutResult
from cyelec.solver.boq_per_point import add_boq_builders_work, add_boq_per_point_schedule
from cyelec.solver.eac_compliance import iec_din_incomer_rating_a, is_armoured_swa_circuit
from cyelec.solver.grouping.helpers import is_whole_building_exterior_scope
from cyelec.solver.residential_engineering import is_spd_type12_required
from cyelec.standards_loader import CyprusBoqRates, StandardsBundle

_AddBoqItem = Callable[[str, str, str, str, float, float], None]


def _merge_boq_rates(
    base: CyprusBoqRates,
    overrides: BoqRateOverrides | None,
) -> tuple[CyprusBoqRates, bool]:
    """Merge per-tenant or per-project custom EUR rates onto the base Cyprus BOQ table."""
    if overrides is None:
        return base, False
    has_any = bool(
        overrides.cable_eur_per_m
        or overrides.conduit_eur_per_m
        or overrides.switchgear_eur
        or overrides.accessories_eur
        or overrides.vat_rate is not None
    )
    if not has_any:
        return base, False

    cables = dict(base.cable_eur_per_m)
    for k, v in overrides.cable_eur_per_m.items():
        try:
            norm_k = f"{float(k):.1f}"
        except ValueError:
            norm_k = k
        cables[norm_k] = v

    conduits = {**base.conduit_eur_per_m, **overrides.conduit_eur_per_m}
    switchgear = {**base.switchgear_eur, **overrides.switchgear_eur}
    accessories = {**base.accessories_eur, **overrides.accessories_eur}
    vat_rate = overrides.vat_rate if overrides.vat_rate is not None else base.vat_rate

    merged = base.model_copy(
        update={
            "cable_eur_per_m": cables,
            "conduit_eur_per_m": conduits,
            "switchgear_eur": switchgear,
            "accessories_eur": accessories,
            "vat_rate": vat_rate,
        }
    )
    return merged, True


def _add_boq_cables_and_containment(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
    *,
    sub_mains_only: bool = False,
) -> None:
    """Append BOQ Sections 1-2: Cu/Al/FP-CWZ cables, PVC/HDPE conduits & galvanized cable tray."""
    cable_m: dict[tuple[float, bool, bool, str, str], float] = defaultdict(float)
    conduit_20_m = 0.0
    conduit_25_m = 0.0
    conduit_32_m = 0.0
    conduit_hdpe_m = 0.0
    cable_tray_m = 0.0
    cable_trunking_m = 0.0

    for circ in design.circuits:
        s = circ.spec
        is_swa = is_armoured_swa_circuit(s.category, s.description, circ.cable_mm2) or (
            circ.conductor_material == "aluminium"
        )
        if sub_mains_only:
            # Cyprus Per-Point mode: 1-phase <= 6mm² PVC final wiring & 20/25mm conduits
            # are already bundled inside the all-in per-point rate — only price heavy/specialist
            # feeders (>=10mm², 3-phase, SWA armoured, Al, or BS 6387 FP-CWZ fire-resistant).
            is_heavy_or_specialist = (
                s.is_three_phase
                or circ.cable_mm2 >= 10.0
                or is_swa
                or circ.insulation_type == "fp_cwz"
            )
            if not is_heavy_or_specialist:
                continue
        key = (
            circ.cable_mm2,
            s.is_three_phase,
            is_swa,
            circ.conductor_material,
            circ.insulation_type,
        )
        cable_m[key] += s.length_m * max(1, circ.parallel_runs) * rates.wastage_factor
        if "HDPE" in circ.recommended_containment:
            conduit_hdpe_m += s.length_m * max(1, circ.parallel_runs)
        elif not sub_mains_only and circ.recommended_containment == "20mm PVC":
            conduit_20_m += s.length_m
        elif not sub_mains_only and circ.recommended_containment == "25mm PVC":
            conduit_25_m += s.length_m
        elif circ.recommended_containment == "32mm PVC" or sub_mains_only:
            conduit_32_m += s.length_m
        elif s.grouping_count > 1 and "Trunking" in circ.recommended_containment:
            # Grouped corridor circuits share one physical trunking spine (~40% of run)
            # and branch to room accessories in individual 20/25mm PVC drops (~60%).
            cable_trunking_m += (s.length_m * 0.40) / float(s.grouping_count)
            if circ.cable_mm2 <= 1.5 and not s.is_three_phase:
                conduit_20_m += s.length_m * 0.60
            else:
                conduit_25_m += s.length_m * 0.60
        elif s.grouping_count > 1 and (
            "Tray" in circ.recommended_containment or "Ladder" in circ.recommended_containment
        ):
            # Grouped corridor circuits share one physical perforated cable tray (~40% of run)
            # and branch to ceiling/wall accessories in individual 20/25mm PVC drops (~60%).
            cable_tray_m += (s.length_m * 0.40) / float(s.grouping_count)
            if circ.cable_mm2 <= 1.5 and not s.is_three_phase:
                conduit_20_m += s.length_m * 0.60
            else:
                conduit_25_m += s.length_m * 0.60
        elif "Trunking" in circ.recommended_containment:
            cable_trunking_m += s.length_m
        else:
            cable_tray_m += s.length_m

    for sm in design.sub_mains:
        is_swa_sm = sm.cable_mm2 >= 16.0 or sm.conductor_material == "aluminium"
        key = (
            sm.cable_mm2,
            sm.is_three_phase,
            is_swa_sm,
            sm.conductor_material,
            sm.insulation_type,
        )
        cable_m[key] += sm.length_m * max(1, sm.parallel_runs) * rates.wastage_factor
        if sm.installation_method == "D":
            conduit_hdpe_m += sm.length_m * max(1, sm.parallel_runs)
        elif (
            sm.installation_method in ("E", "F")
            or sm.cable_mm2 >= 25.0
            or (sm.is_three_phase and sm.cable_mm2 >= 16.0)
            or sm.parallel_runs > 1
        ):
            cable_tray_m += sm.length_m
        elif sub_mains_only:
            conduit_32_m += sm.length_m
        else:
            conduit_25_m += sm.length_m

    for (size_mm2, is_3p, is_swa, material, ins_type), length_m in sorted(cable_m.items()):
        base_rate = rates.get_cable_rate(size_mm2)
        if material == "aluminium":
            base_rate = round(base_rate * 0.62, 2)
        elif ins_type == "fp_cwz":
            base_rate = round(base_rate * 1.45, 2)
        elif is_swa:
            base_rate = round(base_rate * 1.25, 2)
        unit_rate = round(base_rate * rates.three_phase_cable_multiplier, 2) if is_3p else base_rate
        cores = "5-core (3P+N+PE)" if is_3p else "3-core (L+N+PE)"
        cores_el = "5-αγωγο (3Φ+N+PE)" if is_3p else "3-αγωγο (L+N+PE)"
        if material == "aluminium":
            insul_en = "Al XLPE/SWA Armoured Cable"
            insul_el = "Καλώδιο Αλουμινίου XLPE/SWA"
        elif ins_type == "fp_cwz":
            insul_en = "BS 6387 CWZ Fire-Resistant Cu Cable (FP200)"
            insul_el = "Πυράντοχο Καλώδιο Χαλκού BS 6387 CWZ (FP200)"
        elif is_swa:
            insul_en = "Cu XLPE/SWA Cable"
            insul_el = "Καλώδιο Χαλκού XLPE/SWA"
        else:
            insul_en = "Cu PVC Cable (H07V-U)"
            insul_el = "Καλώδιο Χαλκού PVC (H07V-U)"
        _add(
            "Cables",
            f"{insul_en} {size_mm2:g} mm² {cores}, incl. 10% termination wastage",
            f"{insul_el} {size_mm2:g} mm² {cores_el} (+10% φύρα)",
            "m",
            length_m,
            unit_rate,
        )

    # ------------------------------------------------------------------
    # 2. PVC Conduits, Buried HDPE Ducts & Galvanized Cable Tray (BS 7671 45% fill sizing)
    # ------------------------------------------------------------------
    _add(
        "Conduits",
        "Heavy-duty 20 mm PVC Conduit in masonry/slab (Method B), incl. bends & boxes",
        "Σωλήνας PVC Φ20 βαρέως τύπου εντοιχισμένος (Μέθοδος B)",
        "m",
        conduit_20_m,
        rates.conduit_eur_per_m["20mm"],
    )
    _add(
        "Conduits",
        "Heavy-duty 25 mm PVC Conduit for power/sub-mains (Method B)",
        "Σωλήνας PVC Φ25 βαρέως τύπου για ισχύ/υποπίνακες (Μέθοδος B)",
        "m",
        conduit_25_m,
        rates.conduit_eur_per_m["25mm"],
    )
    _add(
        "Conduits",
        "Heavy-duty 32 mm PVC Conduit for grouped/heavy power circuits (Method B)",
        "Σωλήνας PVC Φ32 βαρέως τύπου για ομαδοποιημένα/ισχυρά κυκλώματα",
        "m",
        conduit_32_m,
        rates.conduit_eur_per_m.get("32mm", 5.40),
    )
    if conduit_hdpe_m > 0.0:
        _add(
            "Conduits",
            "Underground Corrugated HDPE Duct (Ø63–110 mm, Method D) incl. warning tape & sand bed",
            "Υπόγειος Διπλού Τοιχώματος Σωλήνας HDPE (Ø63–110 mm, Μέθοδος D) με ταινία σήμανσης",
            "m",
            conduit_hdpe_m,
            rates.conduit_eur_per_m.get("hdpe_duct", 11.50),
        )
    _add(
        "Conduits",
        "Perforated Galvanized Steel Cable Tray (150–300 mm) for heavy feeders/sub-mains",
        "Διάτρητη Γαλβανισμένη Σχάρα Καλωδίων (150–300 mm) για κύριες παροχές",
        "m",
        cable_tray_m,
        rates.conduit_eur_per_m.get("cable_tray", 24.00),
    )
    if cable_trunking_m > 0.0:
        _add(
            "Conduits",
            "Galvanized Steel Enclosed Cable Trunking (100×50–150×50 mm, Method B) "
            "incl. lid & bends",
            "Γαλβανισμένο Μεταλλικό Κανάλι Καλωδίων (100×50–150×50 mm, Μέθοδος B) με καπάκι",
            "m",
            cable_trunking_m,
            rates.conduit_eur_per_m.get("cable_trunking", 22.00),
        )


def _resolve_main_board_boq_meta(
    design: ElectricalDesignResult,
) -> tuple[str, str, str, int, bool, bool]:
    """Derive main board IP, EN/EL mounting, incomer rating, and SPD flags from DIN layouts."""
    eac = design.eac_compliance
    main_board = next(
        (b for b in design.din_rail_boards if b.board_id == design.building.db_anchor.id),
        None,
    )
    main_ip_short = (
        main_board.ip_rating.split("/")[0].strip()
        if (main_board is not None and main_board.ip_rating)
        else "IP40"
    )
    if main_board is not None and "Surface-Mounted" in main_board.enclosure_spec:
        mount_en, mount_el = "surface-mounted", "επίτοιχος"
    elif main_board is not None and "Floor-Standing" in main_board.enclosure_spec:
        mount_en, mount_el = "floor-standing", "επιδαπέδιος"
    else:
        mount_en, mount_el = "flush-mounted", "εντοιχισμένος"
    q0_slot = (
        next(
            (sl for r in main_board.rows for sl in r.slots if sl.kind == "incomer"),
            None,
        )
        if main_board is not None
        else None
    )
    incomer_a = (
        q0_slot.rating_a
        if (q0_slot is not None and q0_slot.rating_a is not None)
        else iec_din_incomer_rating_a(eac.recommended_main_breaker_a)
    )
    main_spd_slot = (
        next(
            (sl for r in main_board.rows for sl in r.slots if sl.kind == "spd"),
            None,
        )
        if main_board is not None
        else None
    )
    has_main_spd = True if main_board is None else (main_spd_slot is not None)
    needs_lps_spd = (
        "1+2" in main_spd_slot.label
        if main_spd_slot is not None
        else is_spd_type12_required(design)
    )
    return main_ip_short, mount_en, mount_el, incomer_a, has_main_spd, needs_lps_spd


def _add_boq_boards_and_switchgear(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
) -> None:
    """Append BOQ Section 3: distribution boards, isolators, MCCBs, RCBOs & SPDs."""
    eac = design.eac_compliance
    sw = rates.switchgear_eur
    is_3p_supply = eac.supply_phases == 3
    main_ip_short, mount_en, mount_el, incomer_a, has_main_spd, needs_lps_spd = (
        _resolve_main_board_boq_meta(design)
    )
    _add(
        "Switchgear",
        f"Main Distribution Board ({design.building.db_anchor.id}) — "
        f"{'3-Phase' if is_3p_supply else '1-Phase'} {mount_en} {main_ip_short} enclosure",
        f"Κύριος Πίνακας Διανομής ({design.building.db_anchor.id}) — "
        f"{'Τριφασικός' if is_3p_supply else 'Μονοφασικός'} {mount_el} {main_ip_short}",
        "no.",
        1,
        sw["main_board_3p"] if is_3p_supply else sw["main_board_1p"],
    )
    if design.sub_mains:
        _add(
            "Switchgear",
            "Secondary Sub-Distribution Board Enclosure (flush/surface 3-Phase IP40)",
            "Υποπίνακας Διανομής (εντοιχισμένος/επίτοιχος τριφασικός IP40)",
            "no.",
            len(design.sub_mains),
            sw["sub_board_3p"],
        )

    _add(
        "Switchgear",
        f"Main Switch-Disconnector {incomer_a} A ({'4P' if is_3p_supply else '2P'}, IEC 60947-3)",
        (
            f"Γενικός Διακόπτης Απομόνωσης {incomer_a} A "
            f"({'4P' if is_3p_supply else '2P'}, IEC 60947-3)"
        ),
        "no.",
        1,
        sw["main_isolator_4p"] if is_3p_supply else sw["main_isolator_2p"],
    )
    # Bill secondary board local main isolators & cascading SPDs (skipping main, meter_bank, and
    # DB-EV which is billed as a turnkey kit below)
    sec_isol_4p = 0
    sec_isol_2p = 0
    sec_spd_3p = 0
    sec_spd_1p = 0
    for brd in design.din_rail_boards:
        if brd.board_role in ("main", "meter_bank", "secondary_ev"):
            continue
        for row in brd.rows:
            for sl in row.slots:
                if sl.kind == "incomer":
                    if sl.phase == "3P" or sl.width_m >= 4:
                        sec_isol_4p += 1
                    else:
                        sec_isol_2p += 1
                elif sl.kind == "spd":
                    if sl.phase == "3P" or sl.width_m >= 4:
                        sec_spd_3p += 1
                    else:
                        sec_spd_1p += 1
    if sec_isol_4p > 0:
        _add(
            "Switchgear",
            "Secondary Board Local Main Switch-Disconnector 4P (IEC 60947-3)",
            "Τοπικός Διακόπτης Απομόνωσης Υποπίνακα 4P (IEC 60947-3)",
            "no.",
            sec_isol_4p,
            sw["main_isolator_4p"],
        )
    if sec_isol_2p > 0:
        _add(
            "Switchgear",
            "Secondary Board Local Main Switch-Disconnector 2P (IEC 60947-3)",
            "Τοπικός Διακόπτης Απομόνωσης Υποπίνακα 2P (IEC 60947-3)",
            "no.",
            sec_isol_2p,
            sw["main_isolator_2p"],
        )
    if has_main_spd and needs_lps_spd:
        _add(
            "Switchgear",
            f"Combined Surge Protection Device (SPD Type 1+2, 12.5 kA 10/350µs, "
            f"{'3P+N' if is_3p_supply else '1P+N'}) per IEC 62305 & BS 7671 Sec. 443",
            f"Συνδυασμένη Συσκευή Προστασίας από Υπέρταση (SPD Τύπου 1+2, 12.5 kA, "
            f"{'3P+N' if is_3p_supply else '1P+N'})",
            "no.",
            1,
            round((sw["spd_type2_3p"] if is_3p_supply else sw["spd_type2_1p"]) * 2.2, 2),
        )
    elif has_main_spd:
        _add(
            "Switchgear",
            f"Surge Protection Device (SPD Type 2, {'3P+N' if is_3p_supply else '1P+N'}) "
            "per BS 7671 Section 443",
            f"Συσκευή Προστασίας από Υπέρταση (SPD Τύπου 2, {'3P+N' if is_3p_supply else '1P+N'})",
            "no.",
            1,
            sw["spd_type2_3p"] if is_3p_supply else sw["spd_type2_1p"],
        )
    if sec_spd_3p > 0:
        _add(
            "Switchgear",
            "Secondary Board Cascading SPD Type 2 (3P+N, BS 7671 Reg 534.4.7)",
            "Τοπικό SPD Τύπου 2 Υποπίνακα (3P+N, Καν. 534.4.7)",
            "no.",
            sec_spd_3p,
            sw["spd_type2_3p"],
        )
    if sec_spd_1p > 0:
        _add(
            "Switchgear",
            "Secondary Board Cascading SPD Type 2 (1P+N, BS 7671 Reg 534.4.7)",
            "Τοπικό SPD Τύπου 2 Υποπίνακα (1P+N, Καν. 534.4.7)",
            "no.",
            sec_spd_1p,
            sw["spd_type2_1p"],
        )

    if eac.ct_metering_required:
        _add(
            "Switchgear",
            "EAC CT Metering Cabinet & Current Transformer Set (>100 A/phase)",
            "Ερμάριο Μετρητή ΑΗΚ με Μετασχηματιστές Έντασης CT (>100 A/φάση)",
            "no.",
            1,
            sw["ct_metering_enclosure"],
        )

    ps = design.power_source_design
    if ps is not None:
        if ps.has_mv_lv_transformer and ps.transformer_kva is not None:
            tx_rate = round(14500.0 + ps.transformer_kva * 28.0, 2)
            _add(
                "Switchgear",
                f"EAC 11kV/0.415kV Dyn11 Substation Transformer ({ps.transformer_kva} kVA, "
                f"uk={ps.transformer_uk_pct:.1f}%) + {ps.transformer_incomer_spec}",
                f"Υποσταθμός Μετασχηματιστή ΑΗΚ 11kV/0.415kV ({ps.transformer_kva} kVA) "
                f"+ {ps.transformer_incomer_spec}",
                "no.",
                1,
                tx_rate,
            )
        if ps.has_standby_generator and ps.generator_kva is not None:
            gen_rate = round(9500.0 + ps.generator_kva * 195.0, 2)
            ats_rate = round(1400.0 + (ps.ats_rating_a or 100) * 9.5, 2)
            _add(
                "Switchgear",
                f"Standby Sound-Attenuated Diesel Generator Set ({ps.generator_kva:g} kVA, "
                f"400V 3P, Prime/ESP) incl. fuel bund & exhaust",
                f"Εφεδρικό Ηλεκτροπαραγωγό Ζεύγος Diesel ({ps.generator_kva:g} kVA, "
                f"400V 3Φ, ηχομονωμένο)",
                "no.",
                1,
                gen_rate,
            )
            _add(
                "Switchgear",
                f"Automatic Transfer Switch ({ps.ats_spec})",
                f"Αυτόματος Μεταγωγικός Διακόπτης 4P ({ps.ats_rating_a}A ATS, IEC 60947-6-1)",
                "no.",
                1,
                ats_rate,
            )

    # Per-phase switches (Q-L1/L2/L3) and per-phase 30mA Type-A RCCBs (F-L1/L2/L3)
    phase_sw_qty = sum(
        1
        for brd in design.din_rail_boards
        for row in brd.rows
        for sl in row.slots
        if sl.kind == "phase_switch"
    )
    phase_rccb_qty = sum(
        1
        for brd in design.din_rail_boards
        for row in brd.rows
        for sl in row.slots
        if sl.kind == "phase_rccb"
    )
    if phase_sw_qty > 0:
        _add(
            "Switchgear",
            "Per-Phase Group Switch-Disconnector 2P (Q-L1/L2/L3, IEC 60947-3)",
            "Διπολικός Διακόπτης Απομόνωσης Φάσης 2P (Q-L1/L2/L3, IEC 60947-3)",
            "no.",
            phase_sw_qty,
            sw.get("phase_isolator_2p", 32.0),
        )
    if phase_rccb_qty > 0:
        _add(
            "Switchgear",
            "Per-Phase Group RCCB 2P 30 mA Type A (F-L1/L2/L3, IEC 61008-1)",
            "Διπολικός ΔΔΕ Φάσης 2P 30 mA Τύπου A (F-L1/L2/L3, IEC 61008-1)",
            "no.",
            phase_rccb_qty,
            sw.get("rccb_30ma_2p", 58.0),
        )

    # Final circuit protective devices
    rcbo_1p = 0
    rcbo_3p = 0
    rcbo_ev = 0
    mcb_1p = 0
    mcb_3p = 0
    mccb_100 = 0
    mccb_250 = 0
    mccb_400 = 0
    for circ in design.circuits:
        s = circ.spec
        is_group_mcb = "MCB" in circ.device_label and "RCBO" not in circ.device_label
        if circ.breaker_in_a > 63:
            if circ.breaker_in_a <= 125:
                mccb_100 += 1
            elif circ.breaker_in_a <= 250:
                mccb_250 += 1
            else:
                mccb_400 += 1
        elif s.category == CircuitCategory.EV_CHARGER:
            rcbo_ev += 1
        elif is_group_mcb or not s.rcd_protected:
            if s.is_three_phase:
                mcb_3p += 1
            else:
                mcb_1p += 1
        elif s.is_three_phase:
            rcbo_3p += 1
        else:
            rcbo_1p += 1

    for sm in design.sub_mains:
        if sm.breaker_in_a > 63:
            if sm.breaker_in_a <= 125:
                mccb_100 += 1
            elif sm.breaker_in_a <= 250:
                mccb_250 += 1
            else:
                mccb_400 += 1
        elif sm.is_three_phase:
            mcb_3p += 1
        else:
            mcb_1p += 1

    _add(
        "Switchgear",
        "RCBO 1P+N 30 mA Type A (BS EN 61009, 6 kA) final circuit breaker",
        "Αυτόματος Διακόπτης Διαρροής RCBO 1P+N 30 mA Τύπου A (6 kA)",
        "no.",
        rcbo_1p,
        sw["rcbo_30ma_1p"],
    )
    _add(
        "Switchgear",
        "RCBO 3P+N 30 mA Type A (BS EN 61009, 10 kA) 3-phase breaker",
        "Τριφασικός RCBO 3P+N 30 mA Τύπου A (10 kA)",
        "no.",
        rcbo_3p,
        sw["rcbo_30ma_3p"],
    )
    _add(
        "Switchgear",
        "EV Charger RCBO Type A + 6 mA DC RDC-DD (BS 7671 Section 722)",
        "Διακόπτης Φορτιστή EV RCBO Τύπου A + 6 mA DC (Τμήμα 722)",
        "no.",
        rcbo_ev,
        sw["rcbo_ev_type_a_dc"],
    )
    _add(
        "Switchgear",
        "MCB 1P (BS EN 60898, 6 kA)",
        "Μικροαυτόματος Διακόπτης MCB 1P (6 kA)",
        "no.",
        mcb_1p,
        sw["mcb_1p"],
    )
    _add(
        "Switchgear",
        "MCB 3P (BS EN 60898, 10 kA)",
        "Τριφασικός Μικροαυτόματος MCB 3P (10 kA)",
        "no.",
        mcb_3p,
        sw["mcb_3p"],
    )
    _add(
        "Switchgear",
        "MCCB 3P/4P 80–125 A (BS EN 60947-2, 25–36 kA)",
        "Διακόπτης Ισχύος MCCB 3P/4P 80–125 A (25–36 kA)",
        "no.",
        mccb_100,
        sw.get("mccb_3p_100a", 245.0),
    )
    _add(
        "Switchgear",
        "MCCB 3P/4P 160–250 A (BS EN 60947-2, 36 kA)",
        "Διακόπτης Ισχύος MCCB 3P/4P 160–250 A (36 kA)",
        "no.",
        mccb_250,
        sw.get("mccb_3p_250a", 460.0),
    )
    _add(
        "Switchgear",
        "MCCB 3P/4P 315–400 A (BS EN 60947-2, 50 kA)",
        "Διακόπτης Ισχύος MCCB 3P/4P 315–400 A (50 kA)",
        "no.",
        mccb_400,
        sw.get("mccb_3p_400a", 780.0),
    )

    _add_boq_auxiliary_switchgear(_add, design, sw, is_3p_supply=is_3p_supply)


def _add_boq_auxiliary_switchgear(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    sw: dict[str, float],
    *,
    is_3p_supply: bool,
) -> None:
    """Add selective Type-S RCDs, DIN timers, multi-unit meter bank & EV DLM switchgear."""
    type_s_4p = sum(1 for sm in design.sub_mains if sm.rcd_selective_type_s and sm.is_three_phase)
    type_s_2p = sum(
        1 for sm in design.sub_mains if sm.rcd_selective_type_s and not sm.is_three_phase
    )
    if (
        design.earthing_system == EarthingSystem.TT
        and design.include_tt_main_rcd_s
        and not design.sub_mains
    ):
        if is_3p_supply:
            type_s_4p += 1
        else:
            type_s_2p += 1
    _add(
        "Switchgear",
        "Time-Delayed Selective RCD 4P 100 mA Type S (BS 7671 Reg 536.4.1.4)",
        "Επιλεκτικός ΔΔΕ Χρονοκαθυστέρησης 4P 100 mA Τύπου S",
        "no.",
        type_s_4p,
        sw["rcd_type_s_100ma_4p"],
    )
    _add(
        "Switchgear",
        "Time-Delayed Selective RCD 2P 100 mA Type S (BS 7671 Reg 536.4.1.4)",
        "Επιλεκτικός ΔΔΕ Χρονοκαθυστέρησης 2P 100 mA Τύπου S",
        "no.",
        type_s_2p,
        sw["rcd_type_s_100ma_2p"],
    )

    has_astro_timer = any(
        sl.code == "TWL" for brd in design.din_rail_boards for row in brd.rows for sl in row.slots
    )
    if has_astro_timer:
        _add(
            "Switchgear",
            "2M DIN Astronomical Timeclock & Twilight Photocell Relay (BS 7671 Sec. 714)",
            "Αστρονομικός Χρονοδιακόπτης & Φωτοκύτταρο Ράγας DIN 2M (Τμ. 714)",
            "no.",
            1,
            sw.get("photocell_astro_timer_din", 115.0),
        )
    has_stair_timer = any(
        sl.code == "KT1" for brd in design.din_rail_boards for row in brd.rows for sl in row.slots
    )
    if has_stair_timer:
        _add(
            "Switchgear",
            "1M DIN Communal Staircase Time-Lag Relay (0.5–10 min + Pre-Off Warning)",
            "Χρονοδιακόπτης Κλιμακοστασίου Ράγας DIN 1M (με Προειδοποίηση Σβησίματος)",
            "no.",
            1,
            sw.get("staircase_timer_din", 85.0),
        )
    if design.building.building_type == BuildingType.APARTMENT_BLOCK:
        n_meters = max(2, design.residential_brief.apartment_count) + 1
        _add(
            "Switchgear",
            (
                f"EAC Central Multi-Unit Meter Bank Enclosure & Isolators "
                f"({design.residential_brief.apartment_count}x Flats "
                f"{design.residential_brief.apartment_supply_tier} + 1x Landlord M-COM)"
            ),
            (
                f"Κεντρικός Πίνακας Μετρητών ΑΗΚ Πολυκατοικίας "
                f"({design.residential_brief.apartment_count}× Διαμερίσματα "
                f"{design.residential_brief.apartment_supply_tier} + 1× Κοινόχρηστος M-COM)"
            ),
            "way",
            n_meters,
            sw.get("eac_central_meter_bank_per_unit", 320.0),
        )
    ev_sub_board = next(
        (bd for bd in design.din_rail_boards if bd.board_role == "secondary_ev"),
        None,
    )
    if ev_sub_board is not None:
        _add(
            "Switchgear",
            (
                "IP65/IK08 EV Parking Sub-DB (DB-EV), Dynamic Load Manager (DLM), "
                "3x CT Clamps & Type 2 SPD (EU EPBD / BS 7671 Sec. 722)"
            ),
            (
                "Υποπίνακας Φόρτισης EV Στάθμευσης IP65 (DB-EV), Ελεγκτής Δυναμικής "
                "Διαχείρισης (DLM), 3× CT & SPD (ΕΕ EPBD / Τμ. 722)"
            ),
            "set",
            1,
            sw.get("ev_sub_db_dlm_kit", 1450.0),
        )


def _add_boq_accessories_and_points(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
    standards: StandardsBundle,
    spatial: SpatialLayoutResult | None,
) -> None:
    """Append BOQ Section 4: wiring accessories, switches, sockets & final points."""
    acc = rates.accessories_eur
    if spatial is not None and spatial.devices:
        dev_counts = Counter(d.device_type for d in spatial.devices)
        n_lum = dev_counts[DeviceType.LUMINAIRE]
        n_mirror = dev_counts[DeviceType.MIRROR_LIGHT]
        n_fan = dev_counts[DeviceType.EXHAUST_FAN]
        n_sw = dev_counts[DeviceType.SWITCH]
        n_sock = dev_counts[DeviceType.SOCKET_TWIN]
        n_ac = dev_counts[DeviceType.SPLIT_AC]
        n_ccu = dev_counts[DeviceType.COOKER_CONTROL_UNIT]
        n_wh_dp = dev_counts[DeviceType.WATER_HEATER_DP_SWITCH]
        n_appl = (
            dev_counts[DeviceType.COOKER_OUTLET]
            + dev_counts[DeviceType.OVEN_OUTLET]
            + dev_counts[DeviceType.APPLIANCE_OUTLET]
            + dev_counts[DeviceType.WATER_HEATER_ISOLATOR]
        )
    else:
        n_lum = max(2, len(design.building.rooms) * 2)
        n_wet = sum(1 for r in design.building.rooms if r.is_wet_room)
        n_mirror = n_wet
        n_fan = n_wet
        n_sw = len(design.building.rooms)
        n_sock = sum(
            standards.room_templates.rooms[r.normalized_type].socket_count_default
            for r in design.building.rooms
        )
        n_ac = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.SPLIT_AC)
        n_ccu = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.COOKER)
        n_wh_dp = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.WATER_HEATER)
        n_appl = sum(
            1
            for c in design.circuits
            if c.spec.category
            in (
                CircuitCategory.COOKER,
                CircuitCategory.OVEN,
                CircuitCategory.APPLIANCE,
                CircuitCategory.WATER_HEATER,
            )
        )

    _add(
        "Accessories",
        "Ceiling Luminaire Point (pendant / LED rose & wiring)",
        "Φωτιστικό Σημείο Οροφής",
        "no.",
        n_lum,
        acc["luminaire_point"],
    )
    _add(
        "Accessories",
        "IP44 Bathroom Vanity Mirror Light Point (Zone 2 compliant, H=+2000 mm)",
        "Φωτιστικό Καθρέφτη Μπάνιου IP44 (Ζώνη 2, H=+2000 mm)",
        "no.",
        n_mirror,
        acc.get("mirror_light_ip44", 48.0),
    )
    _add(
        "Accessories",
        "Bathroom Exhaust Fan (IP44) + 3-Pole Fan Isolator Switch (H=+2200 mm)",
        "Ανεμιστήρας Μπάνιου IP44 + Τριπολικός Διακόπτης Απομόνωσης",
        "set",
        n_fan,
        acc.get("exhaust_fan_isolator_set", 78.0),
    )
    _add(
        "Accessories",
        "10 A Lighting Switch (1G1W / 2G1W / 1G2W flush-mounted BS EN 60669)",
        "Διακόπτης Φωτισμού 10 A (Απλός / Διπλός / Διπλής Κατεύθυνσης 2-Way)",
        "no.",
        n_sw,
        acc["light_switch"],
    )
    _add(
        "Accessories",
        "Twin 13 A Switched Socket-Outlet (BS 1363 — Cyprus standard)",
        "Διπλός Ρευματοδότης 13 A με Διακόπτη (BS 1363 — Πρότυπο Κύπρου)",
        "no.",
        n_sock,
        acc["twin_13a_socket"],
    )
    _add(
        "Accessories",
        "20 A Double-Pole A/C Isolator Switch with Neon Indicator",
        "Διπολικός Διακόπτης Κλιματιστικού 20 A με Ενδεικτικό",
        "no.",
        n_ac,
        acc["ac_isolator_20a"],
    )
    _add(
        "Accessories",
        "45 A Double-Pole Cooker Control Unit with Neon (H=+1150 mm)",
        "Διπολικός Διακόπτης Κουζίνας 45 A με Ενδεικτικό",
        "no.",
        n_ccu,
        acc.get("cooker_control_unit_45a", 46.0),
    )
    _add(
        "Accessories",
        "20 A Double-Pole Water Heater Switch with Neon (H=+1200 mm)",
        "Διπολικός Διακόπτης Θερμοσίφωνα 20 A με Ενδεικτικό",
        "no.",
        n_wh_dp,
        acc.get("water_heater_dp_switch_20a", 32.0),
    )
    _add(
        "Accessories",
        "Dedicated Fixed Appliance / Cooker Connection Outlet (20–45 A)",
        "Σημείο Σύνδεσης Ανεξάρτητης Συσκευής / Κουζίνας (20–45 A)",
        "no.",
        n_appl,
        acc["appliance_outlet_45a"],
    )

    n_emg_circ = sum(
        1 for c in design.circuits if c.spec.category == CircuitCategory.EMERGENCY_LIGHTING
    )
    placed_emg = (
        dev_counts[DeviceType.EMERGENCY_LUMINAIRE]
        if (spatial is not None and spatial.devices)
        else 0
    )
    if n_emg_circ > 0 and placed_emg == 0:
        n_emg_pts = max(4, len(design.building.rooms))
        _add(
            "Accessories",
            "BS 5266 Self-Contained 3h LED Emergency Exit / Bulkhead Luminaire",
            "Φωτιστικό Ασφαλείας LED 3 ωρών (BS 5266 / EN 1838)",
            "no.",
            n_emg_pts,
            acc.get("emergency_luminaire", 115.0),
        )

    n_fa_circ = sum(1 for c in design.circuits if c.spec.category == CircuitCategory.FIRE_ALARM)
    if n_fa_circ > 0:
        _add(
            "Accessories",
            "BS 5839 Fire Alarm Panel Lockable Red Fused Connection Unit (3 A)",
            "Ασφαλειοδιακόπτης Πυρανίχνευσης (BS 5839, κλειδωμένος, κόκκινος)",
            "no.",
            n_fa_circ,
            acc.get("fire_alarm_spur", 95.0),
        )


def _add_boq_earthing_pv_ev(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
) -> None:
    """Append BOQ Section 5: earthing, main bonding, PV AC/DC kit, BESS & EV equipment."""
    acc = rates.accessories_eur
    if design.earthing_system == EarthingSystem.TT:
        _add(
            "Earthing",
            "TT Earth Electrode Kit (copper-clad rod, inspection pit, 16 mm² earthing conductor)",
            "Σύστημα Γείωσης TT (ράβδος χαλκού, φρεάτιο γείωσης, αγωγός 16 mm²)",
            "set",
            1,
            acc["tt_earth_rod_kit"],
        )
    _add(
        "Earthing",
        "Main Protective Equipotential Bonding (10 mm² Cu to Water, Gas & MET Clamps)",
        "Κύρια Ισοδυναμική Γεφύρωση (10 mm² Cu σε Ύδρευση, Αέριο & MET)",
        "set",
        1,
        acc.get("main_equipotential_bonding_10mm", 120.0),
    )

    pvs = design.pv_storage_design
    if design.building.pv_capacity_kva > 0.0:
        _add(
            "Specialist",
            (
                "PV AC Lockable Rotary Isolator, Generation Meter Enclosure & Labeling "
                "(EAC 2026 RES Own Consumption)"
            ),
            (
                "Περιστροφικός Απομονωτής AC Φ/Β, Ερμάριο Μετρητή Παραγωγής & Σήμανση "
                "(ΑΗΚ 2026 — ΑΠΕ για Ιδία Κατανάλωση)"
            ),
            "set",
            1,
            acc.get("pv_ac_isolator_meter_kit", 240.0),
        )
        if pvs is not None and pvs.strings_count > 0:
            _add(
                "Specialist",
                f"PV DC Load-Break Isolator & DC SPD Box ({pvs.dc_isolator_spec} + "
                f"{pvs.dc_spd_spec})",
                f"Κυτίο DC Φ/Β με Απομονωτή Φορτίου & DC SPD ({pvs.strings_count}× στοιχειοσειρές)",
                "set",
                pvs.strings_count,
                acc.get("pv_dc_isolator_spd_kit", 195.0),
            )
            dc_cable_total_m = round(pvs.strings_count * 2.0 * pvs.dc_run_length_m * 1.1, 1)
            _add(
                "Cables",
                f"EN 50618 H1Z2Z2-K {pvs.dc_cable_mm2:g} mm² Solar PV DC Cable "
                f"(2-pole × {pvs.strings_count} strings, incl. 10% wastage)",
                f"Ηλιακό Καλώδιο DC Φ/Β EN 50618 {pvs.dc_cable_mm2:g} mm² "
                f"({pvs.strings_count}× στοιχειοσειρές, +10% φύρα)",
                "m",
                dc_cable_total_m,
                acc.get("pv_dc_solar_cable_per_m", 2.40),
            )
    if pvs is not None and pvs.battery_enabled:
        _add(
            "Specialist",
            (
                f"Battery Energy Storage System {pvs.battery_nominal_kwh:g} kWh LiFePO4 "
                f"({pvs.battery_bus_voltage_v}V DC) + {pvs.battery_dc_breaker_spec} & DC Cables"
            ),
            (
                f"Σύστημα Αποθήκευσης Ενέργειας (BESS) {pvs.battery_nominal_kwh:g} kWh "
                f"LiFePO4 ({pvs.battery_bus_voltage_v}V DC) με Προστασία DC"
            ),
            "kWh",
            pvs.battery_nominal_kwh,
            acc.get("bess_lfp_per_kwh", 420.0),
        )
        if pvs.eps_backup_enabled:
            _add(
                "Specialist",
                (
                    "EPS Automatic Transfer Switch (ATS) & Critical-Load "
                    "Backup Sub-Busbar (EAC 2026 Annex 2)"
                ),
                (
                    "Αυτόματος Μεταγωγέας Εφεδρικής Τροφοδοσίας (EPS / ATS) "
                    "& Υποζυγός Κρίσιμων Φορτίων (ΑΗΚ 2026 Παρ. 2)"
                ),
                "no.",
                1,
                acc.get("eps_backup_ats_kit", 680.0),
            )

    effective_ev_kw = (
        design.residential_brief.ev_charger_kw
        if design.residential_brief.ev_charger_kw is not None
        else design.building.ev_charger_kw
    )
    if effective_ev_kw > 0.0:
        is_22kw = effective_ev_kw > 7.4
        _add(
            "Specialist",
            f"Mode 3 Wallbox EV Charger ({effective_ev_kw:g} kW) supply & install",
            (f"Επιτοίχιος Φορτιστής Ηλεκτρικού Οχήματος Mode 3 ({effective_ev_kw:g} kW)"),
            "no.",
            1,
            acc["ev_charger_22kw"] if is_22kw else acc["ev_charger_7kw"],
        )


def _add_boq_stage5_lighting_and_plant(
    _add: _AddBoqItem,
    acc: dict[str, float],
    dev_counts: Counter[DeviceType],
    *,
    per_point_mode: bool = False,
) -> None:
    """Append Stage-5 specialty lighting, exterior IP65 power, shutters, HVAC & lift/plant BOQ."""
    if not per_point_mode:
        _add(
            "Lighting",
            "LED Rotary Dimmer Switch (Trailing-Edge 250W, H=+1200 mm)",
            "Ρυθμιστής Έντασης LED (Dimmer 250W, H=+1200 mm)",
            "no.",
            dev_counts[DeviceType.DIMMER_SWITCH],
            acc.get("dimmer_switch", 48.0),
        )
        _add(
            "Lighting",
            "Dining / Feature Pendant Luminaire Point (3000K)",
            "Φωτιστικό Κρεμαστό Τραπεζαρίας (3000K)",
            "no.",
            dev_counts[DeviceType.PENDANT_LIGHT],
            acc.get("pendant_light_point", 55.0),
        )
        _add(
            "Lighting",
            "Decorative LED Wall Sconce Point (8-10W, 3000K, H=+1600-1800 mm)",
            "Φωτιστικό Τοίχου LED (Απλίκα 8-10W, 3000K, H=+1600-1800 mm)",
            "no.",
            dev_counts[DeviceType.WALL_SCONCE],
            acc.get("wall_sconce_point", 46.0),
        )
        _add(
            "Lighting",
            "IP65 Outdoor LED PIR Security / Entry Floodlight (20W)",
            "Εξωτερικός Προβολέας LED IP65 με Αισθητήρα Κίνησης PIR",
            "no.",
            dev_counts[DeviceType.OUTDOOR_PIR_LIGHT],
            acc.get("outdoor_pir_light_ip65", 68.0),
        )
        _add(
            "Lighting",
            "IP65 Architectural Exterior Facade / Perimeter LED Luminaire (BS 7671 Sec. 714)",
            "Εξωτερικό Φωτιστικό Όψης / Περιμέτρου LED IP65 (BS 7671 Τμ. 714)",
            "no.",
            dev_counts[DeviceType.EXTERIOR_FACADE_LIGHT],
            acc.get("exterior_facade_light_ip65", 74.0),
        )
    _add(
        "Lighting",
        "Illuminated Communal Staircase Timer Push-Button (H=+1200 mm)",
        "Φωτιζόμενο Μπουτόν Χρονοδιακόπτη Κλιμακοστασίου (H=+1200 mm)",
        "no.",
        dev_counts[DeviceType.STAIRCASE_PUSHBUTTON],
        acc.get("staircase_pushbutton_illuminated", 26.0),
    )
    if not per_point_mode:
        _add(
            "Accessories",
            "IP65 Weatherproof 13 A Twin Exterior Socket Outlet (30 mA RCBO, H=+600 mm)",
            "Εξωτερικός Στεγανός Διπλός Ρευματοδότης 13 A IP65 (30 mA RCBO)",
            "no.",
            dev_counts[DeviceType.EXTERIOR_SOCKET_IP65],
            acc.get("exterior_socket_ip65", 46.0),
        )
        _add(
            "Mechanical & Plant",
            "Motorized Window Shutter Double-Pole Up/Down Switch & Conduit (H=+1200 mm)",
            "Διακόπτης Ηλεκτρικού Ρολού (Πάνω/Κάτω) με Σωλήνωση",
            "no.",
            dev_counts[DeviceType.SHUTTER_SWITCH],
            acc.get("shutter_switch_dp", 34.0),
        )
        _add(
            "Mechanical & Plant",
            "13 A Switched Fused Connection Unit — SFCU (Kitchen Hood / Fridge / Microwave)",
            (
                "Ασφαλειοδιακόπτης 13 A με Διακόπτη SFCU "
                "(Απορροφητήρας / Ψυγείο / Φούρνος Μικροκυμάτων)"
            ),
            "no.",
            dev_counts[DeviceType.KITCHEN_FCU],
            acc.get("kitchen_fcu_13a", 32.0),
        )
        _add(
            "Mechanical & Plant",
            "Room Heating/Cooling Thermostat Point & Control Conduit (H=+1500 mm)",
            "Θερμοστάτης Χώρου (Θέρμανση / Ενδοδαπέδια / VRV) με Σωλήνωση Ελέγχου",
            "no.",
            dev_counts[DeviceType.ROOM_THERMOSTAT],
            acc.get("room_thermostat_point", 58.0),
        )
        _add(
            "Mechanical & Plant",
            "20 A Double-Pole Space Heater Switch with Neon Indicator & Flex Outlet (H=+450 mm)",
            "Διακόπτης Θέρμανσης 20 A Διπολικός με Ενδεικτική Λυχνία & Έξοδο (H=+450 mm)",
            "no.",
            dev_counts[DeviceType.HEATER_DP_SWITCH],
            acc.get("heater_dp_switch_20a", 42.0),
        )
        _add(
            "Mechanical & Plant",
            "13 A SFCU Bathroom Heated Towel Rail Point (IP44, Outside BS 7671 Sec. 701 Zone 2)",
            "Παροχή Θερμαινόμενης Πετσετοκρεμάστρας Λουτρού 13 A SFCU (Εκτός Ζώνης 2)",
            "no.",
            dev_counts[DeviceType.TOWEL_RAIL_FCU],
            acc.get("towel_rail_fcu_13a", 46.0),
        )
    if dev_counts[DeviceType.BOILER_ISOLATOR] > 0:
        _add(
            "Mechanical & Plant",
            "20 A DP Central Heating Boiler Isolator, Circulation Pump & Timeclock Kit",
            "Απομονωτής Λέβητα Κεντρικής Θέρμανσης 20 A DP, Κυκλοφορητής & Χρονοδιακόπτης",
            "set",
            dev_counts[DeviceType.BOILER_ISOLATOR],
            acc.get("boiler_isolator_20a_kit", 95.0),
        )
    if dev_counts[DeviceType.HEAT_PUMP_OUTDOOR] > 0:
        _add(
            "Mechanical & Plant",
            "3-Phase IP65 Rotary Isolator & Hydrobox/UFH Manifold Power Connection Kit",
            "Τριφασικός Απομονωτής IP65 Αντλίας Θερμότητας & Σύνδεση Ενδοδαπέδιας",
            "set",
            1,
            acc.get("heat_pump_3p_isolator_kit", 185.0),
        )
    if dev_counts[DeviceType.VRV_OUTDOOR] > 0:
        _add(
            "Mechanical & Plant",
            "3-Phase IP65 VRV/VRF Outdoor Isolator & Indoor FCU Isolation Kit",
            "Τριφασικός Απομονωτής IP65 Εξωτερικής Μονάδας VRV & Εσωτερικών Μονάδων FCU",
            "set",
            1,
            acc.get("vrv_3p_isolator_kit", 195.0),
        )
    if dev_counts[DeviceType.WATER_BOOSTER_PUMP] > 0:
        _add(
            "Mechanical & Plant",
            "Water Pressure Booster & Hot-Water Recirculation Pump IP55 Isolator Kit",
            "Απομονωτής IP55 Πιεστικού Νερού & Κυκλοφορητή Ζεστού Νερού",
            "set",
            dev_counts[DeviceType.WATER_BOOSTER_PUMP],
            acc.get("water_pump_isolator_kit", 72.0),
        )
    if dev_counts[DeviceType.LIFT_ISOLATOR_3P] > 0:
        _add(
            "Mechanical & Plant",
            (
                "EN 81-20 Passenger Lift Lockable 3P Motor Isolator (Q-LIFT), "
                "Independent Shaft/Car Isolators & Pit IP65 13A Socket Kit"
            ),
            (
                "Ασφαλιζόμενος Τριπολικός Απομονωτής Ανελκυστήρα (Q-LIFT, EN 81-20), "
                "Ανεξάρτητοι Απομονωτές Φρεατίου/Θαλάμου & Ρευματοδότης Πυθμένα IP65"
            ),
            "set",
            dev_counts[DeviceType.LIFT_ISOLATOR_3P],
            acc.get("lift_3p_lockable_isolator_kit", 210.0),
        )
    if dev_counts[DeviceType.CO_JET_FAN] > 0:
        _add(
            "Mechanical & Plant",
            "Underground Garage CO/NO2 Sensor, Control Panel & Extraction Jet-Fan Supply Kit",
            "Σύστημα Ανίχνευσης CO/NO2, Πίνακας Ελέγχου & Παροχή Jet-Fan Υπόγειου Γκαράζ",
            "set",
            dev_counts[DeviceType.CO_JET_FAN],
            acc.get("co_jet_fan_control_kit", 480.0),
        )
    if dev_counts[DeviceType.GATE_MOTOR] > 0:
        _add(
            "Mechanical & Plant",
            "Sliding Yard Gate / Garage Motor IP65 Isolator, Safety Photocells & Beacon Wiring",
            "Ηλεκτρική Παροχή Αυλόπορτας / Γκαραζόπορτας με Φωτοκύτταρα Ασφαλείας",
            "set",
            1,
            acc.get("gate_motor_supply_kit", 110.0),
        )
    if dev_counts[DeviceType.POOL_SUB_DB] > 0:
        _add(
            "Mechanical & Plant",
            "Swimming Pool IP65 Sub-DB, 30mA RCBOs & SELV 12V Transformer (BS 7671 Sec. 702)",
            "Υποπίνακας Πισίνας IP65, 30mA RCBO & Μετασχηματιστής SELV 12V (Τμ. 702)",
            "set",
            1,
            acc.get("pool_sub_db_sec702_kit", 680.0),
        )


def _add_boq_stage5_elv_site_and_knx(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    acc: dict[str, float],
    dev_counts: Counter[DeviceType],
    *,
    per_point_mode: bool = False,
) -> None:
    """Append Stage-5 ELV, fire/emergency, external site works, earthing/LPS & KNX BOQ lines."""
    brief = design.residential_brief
    if dev_counts[DeviceType.TELECOM_CABINET] > 0:
        _add(
            "ELV & Security",
            "9U Wall-Mounted Telecom Rack, 24-Port Cat6 Patch Panel & Cyta Fiber ONT Provision",
            (
                "Επιτοίχιο Ερμάριο Τηλεπικοινωνιών 9U, Patch Panel 24-Port Cat6 "
                "& Πρόνοια Οπτικής Ίνας"
            ),
            "set",
            1,
            acc.get("telecom_cabinet_9u_patch", 390.0),
        )
    if dev_counts[DeviceType.TV_ANTENNA_RISER] > 0:
        _add(
            "ELV & Security",
            (
                "Roof TV/SAT Antenna Mast (UHF + Satellite), 2xØ25mm Coax Riser, "
                "TV/SAT Multiswitch & 10mm² Mast Bonding"
            ),
            (
                "Ιστός Κεραίας TV/SAT Δώματος (UHF + Δορυφορική), 2xØ25mm Άνοδος, "
                "Multiswitch & Γείωση 10mm²"
            ),
            "set",
            dev_counts[DeviceType.TV_ANTENNA_RISER],
            acc.get("tv_sat_roof_antenna_kit", 240.0),
        )
    if not per_point_mode:
        _add(
            "ELV & Security",
            "Dual Cat6 UTP RJ45 Data Outlet incl. Cable Run to Telecom Rack (H=+450 mm)",
            "Διπλός Ρευματοδότης Δεδομένων Cat6 RJ45 με Καλωδίωση στο Ερμάριο Τηλεπικοινωνιών",
            "no.",
            dev_counts[DeviceType.DATA_RJ45],
            acc.get("cat6_dual_rj45_point", 68.0),
        )
        _add(
            "ELV & Security",
            "TV / Satellite RG6 Coaxial Outlet incl. Star Cable to Rack",
            "Ρευματοδότης Τηλεόρασης / Δορυφορικής RG6 με Καλωδίωση",
            "no.",
            dev_counts[DeviceType.TV_OUTLET],
            acc.get("tv_coax_point", 42.0),
        )
    _add(
        "ELV & Security",
        "Ceiling PoE Wi-Fi 6 Access Point Cat6A Drop & Conduit",
        "Σημείο Οροφής PoE Wi-Fi 6 Access Point (Cat6A)",
        "no.",
        dev_counts[DeviceType.WIFI_AP],
        acc.get("wifi_poe_ap_drop", 55.0),
    )
    if dev_counts[DeviceType.INTERCOM_OUTDOOR] > 0:
        _add(
            "ELV & Security",
            "IP Video Intercom System (IP65 Outdoor Gate Unit, 1x Monitor & Electric Strike)",
            "Σύστημα Θυροτηλεόρασης IP (Εξωτερική Μονάδα IP65, 1x Οθόνη & Ηλεκτρική Κλειδαριά)",
            "set",
            1,
            acc.get("video_intercom_kit_outdoor_indoor", 440.0),
        )
        extra_mon = max(0, dev_counts[DeviceType.INTERCOM_INDOOR] - 1)
        _add(
            "ELV & Security",
            "Additional Floor Video Intercom Indoor Monitor (7-inch Touch)",
            "Επιπρόσθετη Εσωτερική Οθόνη Θυροτηλεόρασης Ορόφου",
            "no.",
            extra_mon,
            acc.get("video_intercom_extra_monitor", 165.0),
        )
    if dev_counts[DeviceType.ALARM_PANEL] > 0:
        _add(
            "ELV & Security",
            "EN 50131 Grade 2 Intruder Alarm Control Panel, Entry Keypad & External Siren",
            "Κεντρικός Πίνακας Συναγερμού Grade 2, Πληκτρολόγιο & Εξωτερική Σειρήνα",
            "set",
            1,
            acc.get("intruder_alarm_panel_keypad_siren", 520.0),
        )
    _add(
        "ELV & Security",
        "Intruder Alarm Dual-Tech PIR Motion Detector & Magnetic Contact Wiring",
        "Αισθητήρας Κίνησης Συναγερμού Dual-Tech PIR & Μαγνητική Επαφή",
        "no.",
        dev_counts[DeviceType.ALARM_PIR],
        acc.get("intruder_alarm_pir_point", 58.0),
    )
    _add(
        "ELV & Security",
        "IP67 4MP Exterior PoE CCTV Camera Point & Cat6 Drop to NVR (H=+2800 mm)",
        "Σημείο Εξωτερικής Κάμερας CCTV IP67 PoE με Καλωδίωση Cat6",
        "no.",
        dev_counts[DeviceType.CCTV_CAMERA],
        acc.get("cctv_poe_camera_point", 145.0),
    )
    if not per_point_mode:
        n_smoke_heat = dev_counts[DeviceType.SMOKE_DETECTOR] + dev_counts[DeviceType.HEAT_DETECTOR]
        _add(
            "ELV & Security",
            "BS 5839-6 Grade D1 Interlinked Optical Smoke / Kitchen Heat Detector (230V+Bat)",
            "Διασυνδεδεμένος Ανιχνευτής Καπνού / Θερμότητας (BS 5839-6 Grade D1)",
            "no.",
            n_smoke_heat,
            acc.get("smoke_heat_detector_grade_d1", 52.0),
        )
    if dev_counts[DeviceType.FIRE_ALARM_PANEL] > 0:
        _add(
            "ELV & Security",
            "BS 5839-1 Addressable Fire Alarm Control Panel (FACP) + 24V Standby Battery",
            "Διευθυνσιοδοτούμενος Πίνακας Πυρανίχνευσης (BS 5839-1 FACP) με Μπαταρίες",
            "no.",
            dev_counts[DeviceType.FIRE_ALARM_PANEL],
            acc.get("fire_alarm_panel_facp", 680.0),
        )
    if dev_counts[DeviceType.FIRE_CALL_POINT] > 0:
        _add(
            "ELV & Security",
            "BS 5839-1 Manual Fire Alarm Break-Glass Call Point (MCP, H=+1400 mm AFFL)",
            "Κομβίο Συναγερμού Πυρκαγιάς MCP (BS 5839-1, H=+1400 mm)",
            "no.",
            dev_counts[DeviceType.FIRE_CALL_POINT],
            acc.get("fire_call_point_mcp", 48.0),
        )
    if dev_counts[DeviceType.FIRE_SOUNDER] > 0:
        _add(
            "ELV & Security",
            "BS 5839-1 Electronic Fire Alarm Sounder / Visual Beacon (>=65 dB(A))",
            "Ηχητική Σειρήνα / Οπτικός Φάρος Πυρανίχνευσης (BS 5839-1)",
            "no.",
            dev_counts[DeviceType.FIRE_SOUNDER],
            acc.get("fire_sounder_beacon", 62.0),
        )
    if dev_counts[DeviceType.EMERGENCY_LUMINAIRE] > 0:
        _add(
            "Accessories",
            "BS 5266-1 / EN 1838 3h Self-Contained LED Emergency Escape Luminaire",
            "Φωτιστικό Ασφαλείας LED Αυτονομίας 3 Ωρών (BS 5266-1 / EN 1838)",
            "no.",
            dev_counts[DeviceType.EMERGENCY_LUMINAIRE],
            acc.get("emergency_luminaire_3h", 68.0),
        )
    if dev_counts[DeviceType.EXIT_SIGN] > 0:
        _add(
            "Accessories",
            "IEC 60598-2-22 Illuminated Emergency Exit Sign (3h Maintained LED)",
            "Φωτιζόμενη Πινακίδα Εξόδου Κινδύνου EXIT 3h LED (IEC 60598-2-22)",
            "no.",
            dev_counts[DeviceType.EXIT_SIGN],
            acc.get("emergency_exit_sign_3h", 78.0),
        )
    if dev_counts[DeviceType.SHAVER_SOCKET] > 0:
        _add(
            "Accessories",
            "BS EN 61558-2-5 Dual-Voltage Isolating Bathroom Shaver Supply Unit (Zone 2)",
            "Ρευματοδότης Ξυριστικής Μηχανής με Μετ/στή Απομόνωσης (Ζώνη 2 IP44)",
            "no.",
            dev_counts[DeviceType.SHAVER_SOCKET],
            acc.get("shaver_socket_zone2", 54.0),
        )
    if dev_counts[DeviceType.PIR_OCCUPANCY_SENSOR] > 0:
        _add(
            "Accessories",
            "Ceiling-Mounted 360° PIR Lighting Occupancy Sensor (EN 12464 Energy Control)",
            "Αισθητήρας Παρουσίας PIR Οροφής 360° Ελέγχου Φωτισμού",
            "no.",
            dev_counts[DeviceType.PIR_OCCUPANCY_SENSOR],
            acc.get("pir_occupancy_sensor", 46.0),
        )
    if dev_counts[DeviceType.GARDEN_BOLLARD] > 0:
        _add(
            "Site Works",
            "IP65 Exterior LED Garden / Driveway Bollard & SWA Underground Connection",
            "Εξωτερικό Φωτιστικό Κήπου Bollard IP65 με Υπόγεια Παροχή",
            "no.",
            dev_counts[DeviceType.GARDEN_BOLLARD],
            acc.get("garden_bollard_ip65_point", 95.0),
        )
    if dev_counts[DeviceType.EV_SUB_DB] > 0:
        n_ev_bays = max(
            2,
            min(
                brief.apartment_count
                if design.building.building_type == BuildingType.APARTMENT_BLOCK
                else 4,
                16,
            ),
        )
        _add(
            "Site Works",
            (
                "EU EPBD EV-Ready Parking Bay Pre-Wiring Duct (Ø32mm HDPE + Draw Wire "
                "& Junction Box per Bay from DB-EV)"
            ),
            (
                "Πρόνοια Υποδομής Φόρτισης EV Θέσης Στάθμευσης (Σωλήνα Ø32mm HDPE, "
                "Οδηγός & Κουτί από DB-EV ανά Θέση, ΕΕ EPBD)"
            ),
            "bay",
            n_ev_bays,
            acc.get("ev_bay_prewiring_duct_per_bay", 140.0),
        )
    if brief.include_site_works and is_whole_building_exterior_scope(design.building):
        trench_m = round(max(6.0, brief.street_setback_m + 3.0), 1)
        _add(
            "Site Works",
            "Underground EAC Supply Trench (2xØ110mm HDPE Ducts, Sand Bed & Warning Tape)",
            "Υπόγεια Εκσκαφή & Σωλήνες Παροχής ΑΗΚ (2xØ110mm HDPE με Ταινία Σήμανσης)",
            "m",
            trench_m,
            acc.get("underground_trench_eac_duct_per_m", 48.0),
        )
        _add(
            "Site Works",
            "Underground Telecom / Cyta Fiber Entry Ducts (2xØ32mm HDPE + Draw Pit)",
            "Υπόγειοι Σωλήνες Τηλεπικοινωνιών / Cyta (2xØ32mm HDPE & Φρεάτιο)",
            "m",
            trench_m,
            acc.get("underground_telecom_duct_per_m", 18.0),
        )
    if brief.earthing_electrode_type == "foundation_ring" and brief.include_site_works:
        _add(
            "Earthing",
            "Foundation / Ring Earth Electrode (30x3.5mm Cu/Galv Tape, Clamps & Test Links)",
            "Θεμελιακή / Δακτυλιοειδής Γείωση (Ταινία 30x3.5mm, Σφιγκτήρες & Σημεία Ελέγχου)",
            "set",
            1,
            acc.get("foundation_ring_earthing_kit", 420.0),
        )
    if design.lightning_risk is not None and design.lightning_risk.lps_required:
        _add(
            "Earthing",
            ("IEC 62305 External Lightning Protection System (Class IV Air Term, Down Conductors)"),
            "Σύστημα Εξωτερικής Αντικεραυνικής Προστασίας (IEC 62305 Κατηγορία IV)",
            "set",
            1,
            acc.get("lps_class4_external_kit", 2450.0),
        )
    if brief.include_knx:
        _add(
            "KNX Automation",
            "KNX Bus Power Supply 640mA (DIN-Rail) & IP/DALI Interface Gateway",
            "Τροφοδοτικό KNX 640mA (Ράγας DIN) & Πύλη IP/DALI",
            "set",
            1,
            acc.get("knx_psu_640ma_din", 240.0),
        )
        _add(
            "KNX Automation",
            "KNX 8-Channel Switching / Dimming / Shutter DIN-Rail Actuator",
            "Ενεργοποιητής KNX 8 Καναλιών (Φωτισμός / Ρολά / Dimming)",
            "no.",
            2,
            acc.get("knx_actuator_8ch_din", 340.0),
        )
        _add(
            "KNX Automation",
            "KNX 4-Fold Tactile Scene / Temperature Keypad incl. EIB Bus Cable",
            "Πληκτρολόγιο Σκηνών KNX 4-Πλήκτρων με Καλώδιο EIB Bus",
            "no.",
            dev_counts[DeviceType.KNX_KEYPAD],
            acc.get("knx_scene_keypad", 145.0),
        )


def _add_boq_stage5_and_commissioning(
    _add: _AddBoqItem,
    design: ElectricalDesignResult,
    rates: CyprusBoqRates,
    spatial: SpatialLayoutResult | None,
    *,
    per_point_mode: bool = False,
) -> None:
    """Append BOQ Section 6 & 10: Stage-5 residential/commercial systems & testing."""
    acc = rates.accessories_eur
    if spatial is not None:
        dev_counts = Counter(d.device_type for d in spatial.devices)
        _add_boq_stage5_lighting_and_plant(
            _add,
            acc,
            dev_counts,
            per_point_mode=per_point_mode,
        )
        _add_boq_stage5_elv_site_and_knx(
            _add,
            design,
            acc,
            dev_counts,
            per_point_mode=per_point_mode,
        )

    # Section 10: Testing, Commissioning, HMY 58 Certification & As-Built Drawings
    _add(
        "Testing & Commissioning",
        (
            "BS 7671 Initial Verification, Form HMY 58 Certification, "
            "EAC Inspection & As-Built Drawings"
        ),
        "Αρχικός Έλεγχος BS 7671, Πιστοποιητικό Η.Μ.Υ. 58, Επιθεώρηση ΑΗΚ & Σχέδια As-Built",
        "item",
        1,
        acc.get("testing_commissioning_hmy58_asbuilt", 450.0),
    )


def generate_boq(
    design: ElectricalDesignResult,
    standards: StandardsBundle,
    *,
    spatial: SpatialLayoutResult | None = None,
    rate_overrides: BoqRateOverrides | None = None,
    tender_blank_rates: bool = False,
    pricing_mode: Literal["itemized", "cyprus_per_point"] = "itemized",
) -> BoqSummary:
    """Compute an itemized or Cyprus per-point electrical BOQ (EUR + VAT) with tender support."""
    rates, custom_applied = _merge_boq_rates(standards.boq_rates, rate_overrides)
    items: list[BoqItem] = []
    seq = 1

    def _add(
        category: str,
        desc_en: str,
        desc_el: str,
        unit: str,
        qty: float,
        unit_rate: float,
    ) -> None:
        nonlocal seq
        q = round(qty, 2)
        if q <= 0.0:
            return
        eff_rate = 0.0 if tender_blank_rates else round(unit_rate, 2)
        total = 0.0 if tender_blank_rates else round(q * eff_rate, 2)
        items.append(
            BoqItem(
                item_no=f"BOQ-{seq:02d}",
                category=category,
                description_en=desc_en,
                description_el=desc_el,
                unit=unit,
                quantity=q,
                unit_rate_eur=eff_rate,
                total_eur=total,
            )
        )
        seq += 1

    is_per_point = pricing_mode == "cyprus_per_point"
    _add_boq_cables_and_containment(_add, design, rates, sub_mains_only=is_per_point)
    _add_boq_boards_and_switchgear(_add, design, rates)
    if is_per_point:
        total_points = add_boq_per_point_schedule(_add, design, rates, standards, spatial)
    else:
        total_points = 0
        _add_boq_accessories_and_points(_add, design, rates, standards, spatial)
    _add_boq_earthing_pv_ev(_add, design, rates)
    _add_boq_stage5_and_commissioning(_add, design, rates, spatial, per_point_mode=is_per_point)
    if is_per_point:
        add_boq_builders_work(_add, design, rates, total_points)

    subtotal = 0.0 if tender_blank_rates else round(sum(item.total_eur for item in items), 2)
    vat_eur = 0.0 if tender_blank_rates else round(subtotal * rates.vat_rate, 2)
    grand_total = 0.0 if tender_blank_rates else round(subtotal + vat_eur, 2)

    rates_ver = rates.standards_version
    if is_per_point:
        rates_ver = f"{rates_ver} (Cyprus Per-Point / Ανά Σημείο)"
    if tender_blank_rates:
        rates_ver = f"{rates_ver} (Tender Unpriced)"
    elif custom_applied:
        rates_ver = f"{rates_ver} (+tenant custom rates)"

    return BoqSummary(
        currency=rates.currency,
        vat_rate=rates.vat_rate,
        rates_version=rates_ver,
        pricing_mode=pricing_mode,
        is_tender_blank_rates=tender_blank_rates,
        items=items,
        subtotal_eur=subtotal,
        vat_eur=vat_eur,
        grand_total_eur=grand_total,
    )
