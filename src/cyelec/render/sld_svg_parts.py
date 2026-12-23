"""SVG component builders for Single-Line Diagram (SLD) incomer, busbars, feeders & titleblock."""

from __future__ import annotations

import math

from cyelec.models.electrical import (
    CircuitTopology,
    EarthingSystem,
    ElectricalDesignResult,
    PhaseAssignment,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.render.i18n import (
    board_display_code,
    board_display_name,
    greek_upper,
    localize_building_type,
    localize_project_name,
    t,
    t_pair,
)
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines
from cyelec.render.text_fit import fit_text_lines
from cyelec.solver.eac_compliance import eac_main_feeder_spec, iec_din_incomer_rating_a


def _meter_tail_spec(result: ElectricalDesignResult) -> str:
    """Return Cyprus EAC compliant meter-tail & main earth conductor spec from supply tier."""
    eac = result.eac_compliance
    _, spec = eac_main_feeder_spec(
        eac.recommended_main_breaker_a,
        eac.supply_phases,
        ct_metering=eac.ct_metering_required,
    )
    return spec


_PHASE_HEX: dict[PhaseAssignment, str] = {
    PhaseAssignment.L1: "#8B4513",  # BS 7671 Harmonized Brown
    PhaseAssignment.L2: "#1A202C",  # BS 7671 Harmonized Black
    PhaseAssignment.L3: "#718096",  # BS 7671 Harmonized Grey
    PhaseAssignment.THREE_PHASE: "#1B365D",  # Navy for 3P feeders
}


def _render_sld_spd_block(
    parts: list[str],
    cx_incomer: int,
    iso_y: int,
    supply_phases: int,
    lps_req: bool,
    lang: object,
) -> None:
    """Render SPD enclosure and dedicated inline backup MCB (Cyprus EAC / BS 7671 Reg 534.4)."""
    from cyelec.models.electrical import ReportLanguage

    rl = lang if isinstance(lang, ReportLanguage) else ReportLanguage.EN
    spd_x = cx_incomer - 312
    bkp_x = cx_incomer - 154
    spd_y = iso_y + 36
    spd_poles = "4P" if supply_phases == 3 else "2P"
    spd_conn = "3+1" if supply_phases == 3 else "1+1"
    spd_title = (
        t_pair("SPD TYPE 1+2 (12.5kA)", "SPD ΤΥΠΟΥ 1+2 (12.5kA)", rl)
        if lps_req
        else t_pair("SPD TYPE 2 (40kA)", "SPD ΤΥΠΟΥ 2 (40kA)", rl)
    )
    spd_sub1 = (
        f"Iimp 10/350µs · Uc=275V · {spd_conn}"
        if lps_req
        else f"In 20kA · Uc=275V · Up≤1.5kV · {spd_conn}"
    )
    spd_sub2 = (
        "16mm² Cu PE · IEC 62305-2"
        if lps_req
        else t_pair(
            "10mm² L / 6mm² E · Reg 443.4",
            "10mm² L / 6mm² E · Καν. 443.4",
            rl,
        )
    )
    parts.extend(
        [
            (
                f'  <line x1="{cx_incomer}" y1="{spd_y}" x2="{bkp_x + 48}" y2="{spd_y}" '
                'stroke="#4a5568" stroke-width="1.6" stroke-dasharray="5,3" />'
            ),
            (
                f'  <line x1="{bkp_x - 48}" y1="{spd_y}" x2="{spd_x + 88}" y2="{spd_y}" '
                'stroke="#c05621" stroke-width="1.6" />'
            ),
            (
                f'  <rect x="{bkp_x - 48}" y="{spd_y - 16}" width="96" height="32" '
                'rx="3" fill="#eff6ff" stroke="#1d4ed8" stroke-width="1.35" />'
            ),
            (
                f'  <text x="{bkp_x}" y="{spd_y - 2}" text-anchor="middle" '
                'class="xs" style="fill:#1e3a8a;font-weight:700;">'
                f"MCB C {spd_poles} 32A</text>"
            ),
            (
                f'  <text x="{bkp_x}" y="{spd_y + 10}" text-anchor="middle" '
                'class="xs" style="fill:#1e40af;font-size:7.4px;">'
                f"10kA · SPD {_esc(t_pair('Backup', 'Ασφάλ.', rl))}</text>"
            ),
            (
                f'  <rect x="{spd_x - 88}" y="{spd_y - 22}" width="176" height="44" '
                'rx="3" fill="#fffaf0" stroke="#c05621" stroke-width="1.5" />'
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y - 5}" text-anchor="middle" '
                f'class="lbl">{_esc(spd_title)}</text>'
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y + 8}" text-anchor="middle" '
                f'class="xs">{_esc(spd_sub1)}</text>'
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y + 19}" text-anchor="middle" '
                f'class="xs">{_esc(spd_sub2)}</text>'
            ),
        ]
    )


def _render_sld_incomer(
    parts: list[str],
    result: ElectricalDesignResult,
    circuits: list[SolvedCircuit],
    margin_x: int,
    cx_incomer: int,
    bus_x1: int,
    bus_y: int,
    lps_req: bool,
) -> None:
    """Render SLD Section 1: EAC incomer, meter, isolator, TT Type-S RCD, SPD, earthing & PV."""
    eac = result.eac_compliance
    lang = result.report_language
    # ------------------------------------------------------------------
    # 1. EAC Supply Incomer -> Meter -> Tails -> Isolator -> [100mA Type-S] -> Busbar
    # ------------------------------------------------------------------
    meter_y = 110
    iso_y = 190
    rcd_s_y = 260
    poles_label = "4P" if eac.supply_phases == 3 else "2P"
    incomer_a = iec_din_incomer_rating_a(eac.recommended_main_breaker_a)
    incomer_lbl = (
        t("sld_main_mccb", lang)
        if (eac.ct_metering_required or incomer_a > 100)
        else t("sld_main_isolator", lang)
    )
    supply_wire_label = "3P+N+PE 400/230V 50Hz" if eac.supply_phases == 3 else "1P+N+PE 230V 50Hz"
    tail_spec = _meter_tail_spec(result)
    show_tt_rcd_s = result.earthing_system == EarthingSystem.TT and result.include_tt_main_rcd_s
    has_pv = result.building.pv_capacity_kva > 0.0
    meter_bank = eac.eac_meter_bank
    if meter_bank is not None:
        meter_hdr = t_pair("EAC MULTI-METER BANK", "ΠΕΔΙΟ ΜΕΤΡΗΤΩΝ ΑΗΚ", lang)
        meter_sub = (
            f"M-COM {meter_bank.communal_supply_tier.split('(')[0].strip()} + "
            f"{meter_bank.flat_count}× {meter_bank.flat_supply_tier.split('(')[0].strip()}"
        )
        meter_w = 246
        incomer_lbl = t_pair("EAC BUSBAR CHAMBER", "ΖΥΓΟΣ ΑΗΚ ΜΕΤΡΗΤΩΝ", lang)
        incomer_a = meter_bank.incoming_busbar_rating_a
    else:
        meter_hdr = t("sld_meter_bi", lang) if has_pv else t("sld_meter_kwh", lang)
        meter_sub = f"{eac.recommended_supply_tier}{' · Smart' if has_pv else ''}"
        meter_w = 216 if has_pv else 168
    ct_note = " [CT METERING >100A/ph]" if eac.ct_metering_required else ""
    sub_note = (
        " [SUBSTATION CONSULTATION REQ]"
        if eac.substation_consultation_required
        else (" [SUBSTATION WARNING >=100kVA]" if eac.substation_warning else "")
    )
    tails_pfx = t_pair("MAIN FEEDER", "ΚΕΝΤΡΙΚΗ ΠΑΡΟΧΗ", lang)
    cutout_hdr = t("sld_service_cutout", lang)

    disp_kva = (
        meter_bank.building_coincident_demand_kva
        if meter_bank is not None
        else eac.total_diversified_kva
    )
    parts.extend(
        [
            # EAC service feeder line
            (
                f'  <line x1="{cx_incomer}" y1="68" x2="{cx_incomer}" y2="{meter_y - 22}" '
                'stroke="#1b365d" stroke-width="3" />'
            ),
            (
                f'  <text x="{cx_incomer + 12}" y="79" class="lbl">'
                f"{_esc(cutout_hdr)} ({_esc(supply_wire_label)})</text>"
            ),
            # kWh / Bidirectional Smart Meter or EAC Multi-Meter Bank box
            (
                f'  <rect x="{cx_incomer - meter_w // 2}" y="{meter_y - 22}" width="{meter_w}" '
                'height="44" rx="4" fill="#ebf8ff" stroke="#1b365d" stroke-width="1.8" />'
            ),
            (
                f'  <text x="{cx_incomer}" y="{meter_y - 3}" text-anchor="middle" '
                f'class="hdr">{_esc(meter_hdr)}</text>'
            ),
            (
                f'  <text x="{cx_incomer}" y="{meter_y + 13}" text-anchor="middle" class="sm">'
                f"{_esc(meter_sub)}</text>"
            ),
            (
                f'  <text x="{cx_incomer + meter_w // 2 + 10}" y="{meter_y + 3}" class="xs">'
                f"{_esc((ct_note + sub_note).strip())}</text>"
            ),
            # Meter Tails -> Main Isolator
            (
                f'  <line x1="{cx_incomer}" y1="{meter_y + 22}" x2="{cx_incomer}" '
                f'y2="{iso_y - 20}" stroke="#1b365d" stroke-width="3" />'
            ),
            (
                f'  <text x="{cx_incomer + 10}" y="{(meter_y + iso_y) // 2 + 3}" class="xs">'
                f"{_esc(tails_pfx)}: {_esc(tail_spec)}</text>"
            ),
            # Main Switch-Disconnector (IEC 60617 isolator symbol)
            (
                f'  <rect x="{cx_incomer - 86}" y="{iso_y - 20}" width="172" height="40" '
                'rx="4" fill="#f7fafc" stroke="#1b365d" stroke-width="1.8" />'
            ),
            (
                f'  <line x1="{cx_incomer - 16}" y1="{iso_y + 10}" '
                f'x2="{cx_incomer + 12}" y2="{iso_y - 10}" stroke="#1b365d" stroke-width="2.4" />'
            ),
            (
                f'  <text x="{cx_incomer + 96}" y="{iso_y - 2}" class="lbl">'
                f"{_esc(incomer_lbl)} {incomer_a}A {poles_label}</text>"
            ),
            (
                f'  <text x="{cx_incomer + 96}" y="{iso_y + 12}" class="xs">'
                f"DB: {_esc(result.building.db_anchor.id)} | "
                f"{_esc(t_pair('Div. Demand', 'Ταυτόχρονη Ισχύς', lang))}: "
                f"{disp_kva:.2f} kVA | "
                f"Ipf: {result.prospective_fault_current_ka:.1f} kA"
                + (
                    f" | Ief: {230.0 / max(result.ze_or_ra_ohm, 0.1):.1f} A"
                    if result.earthing_system == EarthingSystem.TT
                    else ""
                )
                + "</text>"
            ),
            # Main Isolator -> Busbar (passing through optional 100/300mA Type-S RCD)
            (
                f'  <line x1="{cx_incomer}" y1="{iso_y + 20}" x2="{cx_incomer}" y2="{bus_y}" '
                'stroke="#1b365d" stroke-width="3.2" />'
            ),
        ]
    )

    if show_tt_rcd_s:
        rcd_ma = (
            300
            if (result.sub_mains and result.ze_or_ra_ohm <= 166.0 and result.tt_main_rcd_ma < 300)
            else result.tt_main_rcd_ma
        )
        rcd_s_lbl = t_pair(
            f"MAIN RCD {rcd_ma}mA TYPE-S",
            f"ΚΥΡΙΟΣ ΔΔΕ {rcd_ma}mA ΤΥΠΟΥ S",
            lang,
        )
        parts.extend(
            [
                (
                    f'  <rect x="{cx_incomer - 92}" y="{rcd_s_y - 19}" width="184" height="38" '
                    'rx="4" fill="#fef3c7" stroke="#b45309" stroke-width="1.7" />'
                ),
                (
                    f'  <text x="{cx_incomer}" y="{rcd_s_y - 2}" text-anchor="middle" '
                    f'class="lbl">{_esc(rcd_s_lbl)}</text>'
                ),
                (
                    f'  <text x="{cx_incomer}" y="{rcd_s_y + 12}" text-anchor="middle" '
                    f'class="xs">{incomer_a}A {poles_label} '
                    f"{_esc(t('sld_time_delayed', lang))}</text>"
                ),
            ]
        )
    elif result.earthing_system == EarthingSystem.TT:
        parts.append(
            f'  <text x="{cx_incomer + 12}" y="{rcd_s_y}" class="xs">'
            "TT INSULATED TAIL ENTRY — ALL-RCBO NON-COMBUSTIBLE DB</text>"
        )

    main_din = next(
        (b for b in result.din_rail_boards if b.board_id == result.building.db_anchor.id),
        None,
    )
    show_main_spd = True
    if main_din is not None and main_din.board_role != "meter_bank":
        show_main_spd = any(sl.kind == "spd" for row in main_din.rows for sl in row.slots)
    if show_main_spd:
        _render_sld_spd_block(parts, cx_incomer, iso_y, eac.supply_phases, lps_req, lang)

    # Complete Earthing & Equipotential Bonding Block (MET + 16mm² MEC + 10mm² Bonding)
    earth_x = margin_x + 135
    earth_y = 185
    earth_hdr = t_pair("EARTHING & BONDING (MET)", "ΓΕΙΩΣΗ & ΓΕΦΥΡΩΣΗ (MET)", lang)
    earth_desc = (
        t_pair(
            f"TT EARTH ROD Ø16×1200mm (Ra≤{result.ze_or_ra_ohm:.0f} Ω)",
            f"ΡΑΒΔΟΣ TT Ø16×1200mm (Ra≤{result.ze_or_ra_ohm:.0f} Ω)",
            lang,
        )
        if result.earthing_system == EarthingSystem.TT
        else f"{result.earthing_system.value} EARTH (Ze={result.ze_or_ra_ohm:.2f} Ω)"
    )
    parts.extend(
        [
            (
                f'  <rect x="{earth_x - 116}" y="{earth_y - 58}" width="232" height="118" '
                'rx="4" fill="#f0fff4" stroke="#2f855a" stroke-width="1.6" />'
            ),
            (
                f'  <text x="{earth_x}" y="{earth_y - 40}" text-anchor="middle" '
                f'class="hdr">{_esc(earth_hdr)}</text>'
            ),
            (
                f'  <text x="{earth_x}" y="{earth_y - 24}" text-anchor="middle" class="sm">'
                f"{_esc(earth_desc)}</text>"
            ),
            (
                f'  <text x="{earth_x}" y="{earth_y - 10}" text-anchor="middle" class="xs">'
                f"{_esc(t('sld_mec', lang))}</text>"
            ),
            (
                f'  <text x="{earth_x}" y="{earth_y + 4}" text-anchor="middle" class="xs">'
                f"{_esc(t('sld_main_bonding', lang))}</text>"
            ),
            # Classic IEC 60617 earth symbol
            (
                f'  <line x1="{earth_x}" y1="{earth_y + 14}" x2="{earth_x}" y2="{earth_y + 30}" '
                'stroke="#2f855a" stroke-width="2" />'
            ),
            (
                f'  <line x1="{earth_x - 20}" y1="{earth_y + 30}" '
                f'x2="{earth_x + 20}" y2="{earth_y + 30}" stroke="#2f855a" stroke-width="2" />'
            ),
            (
                f'  <line x1="{earth_x - 13}" y1="{earth_y + 37}" '
                f'x2="{earth_x + 13}" y2="{earth_y + 37}" stroke="#2f855a" stroke-width="2" />'
            ),
            (
                f'  <line x1="{earth_x - 6}" y1="{earth_y + 44}" '
                f'x2="{earth_x + 6}" y2="{earth_y + 44}" stroke="#2f855a" stroke-width="2" />'
            ),
        ]
    )

    ps = result.power_source_design
    if ps is not None and (ps.has_mv_lv_transformer or ps.has_standby_generator):
        ps_x = margin_x + 135
        ps_y = 266
        ps_lines: list[str] = []
        if ps.has_mv_lv_transformer and ps.transformer_kva is not None:
            ps_lines.append(
                f"TX: 11kV/0.415kV {ps.transformer_kva}kVA (uk={ps.transformer_uk_pct:.0f}%, "
                f"Ik3={ps.transformer_ik3_ka:.1f}kA)"
            )
        if ps.has_standby_generator and ps.generator_kva is not None:
            ps_lines.append(
                f"GEN: {ps.generator_kva:g}kVA + {ps.ats_rating_a}A 4P ATS "
                f"(Ik3''={ps.generator_ik3_ka:.1f}kA)"
            )
        ps_h = 24 + len(ps_lines) * 14
        parts.append(
            f'  <rect x="{ps_x - 116}" y="{ps_y}" width="232" height="{ps_h}" '
            'rx="4" fill="#fffbeb" stroke="#b45309" stroke-width="1.5" />'
        )
        parts.append(
            f'  <text x="{ps_x}" y="{ps_y + 15}" text-anchor="middle" class="hdr" '
            'style="fill:#92400e;">MV/LV &amp; STANDBY POWER</text>'
        )
        for pi, pl in enumerate(ps_lines):
            parts.append(
                f'  <text x="{ps_x}" y="{ps_y + 30 + pi * 14}" text-anchor="middle" '
                f'class="xs">{_esc(pl)}</text>'
            )

    # Official 2026 EAC Annex 1 (PV) & Annex 2 (Storage) Hybrid PV + R1/R2 Ripple-Control Branch
    if has_pv:
        pv_x = bus_x1 - 175
        pv_kva = result.building.pv_capacity_kva
        pv_ph = "3P" if (eac.supply_phases == 3 and pv_kva > 4.2) else "1P"
        pvs = result.pv_storage_design
        if pvs is not None:
            pv_dc_line = (
                f"{pvs.module_count}×{pvs.module_wp}Wp = {pvs.array_dc_kwp:g}kWp "
                f"({pvs.strings_count}×{pvs.modules_per_string}s) · "
                f"Voc(0°C)={pvs.string_voc_cold_0c_v:.0f}V · {pvs.dc_cable_mm2:g}mm² DC"
            )
            if pvs.battery_enabled:
                eps_tag = " + EPS ATS" if pvs.eps_backup_enabled else ""
                pv_batt_line = (
                    f"BESS {pvs.battery_nominal_kwh:g}kWh LFP ({pvs.battery_bus_voltage_v}V DC, "
                    f"{pvs.battery_max_power_kw:g}kW){eps_tag} · EAC 2026 Annex 2"
                )
            else:
                pv_batt_line = (
                    f"DC SPD {pvs.inverter_max_dc_v}V + DC Load-Break · "
                    "Storage Ready (EAC 2026 Annex 1/2)"
                )
        else:
            pv_dc_line = "EN 50549-1 NS Prot. · DC SPD &amp; DC Load-Break"
            pv_batt_line = "RES Own Consumption Ready (EAC 2026 Annex 1/2)"
        parts.extend(
            [
                (
                    f'  <rect x="{pv_x - 154}" y="72" width="308" height="52" rx="4" '
                    'fill="#ecfdf5" stroke="#059669" stroke-width="1.6" />'
                ),
                (
                    f'  <text x="{pv_x}" y="89" text-anchor="middle" class="hdr">'
                    f"{_esc(t_pair('HYBRID PV INVERTER', 'ΥΒΡΙΔΙΚΟΣ ΜΕΤΑΤΡΟΠΕΑΣ Φ/Β', lang))} "
                    f"{pv_kva:g} kVA ({pv_ph})</text>"
                ),
                (
                    f'  <text x="{pv_x}" y="103" text-anchor="middle" class="xs">'
                    f"{_esc(pv_dc_line)}</text>"
                ),
                (
                    f'  <text x="{pv_x}" y="116" text-anchor="middle" class="xs">'
                    f"{_esc(pv_batt_line)}</text>"
                ),
                (
                    f'  <line x1="{pv_x}" y1="124" x2="{pv_x}" y2="144" '
                    'stroke="#059669" stroke-width="2.2" />'
                ),
                (
                    f'  <rect x="{pv_x - 154}" y="144" width="308" height="46" rx="3" '
                    'fill="#fef3c7" stroke="#d97706" stroke-width="1.4" />'
                ),
                (
                    f'  <text x="{pv_x}" y="161" text-anchor="middle" class="lbl">'
                    "EAC R1 CURTAILMENT + R2 ZERO-EXPORT RX</text>"
                ),
                (
                    f'  <text x="{pv_x}" y="174" text-anchor="middle" class="xs">'
                    "2P RCBO + 2×1.5mm²+E → Sealable Contactor Box</text>"
                ),
                (
                    f'  <text x="{pv_x}" y="185" text-anchor="middle" class="xs">'
                    "CT Direction Sensor on Main Load Feeder</text>"
                ),
                (
                    f'  <line x1="{pv_x}" y1="190" x2="{pv_x}" y2="212" '
                    'stroke="#059669" stroke-width="2.2" />'
                ),
                (
                    f'  <rect x="{pv_x - 154}" y="212" width="308" height="42" rx="3" '
                    'fill="#dbeafe" stroke="#1d4ed8" stroke-width="1.4" />'
                ),
                (
                    f'  <text x="{pv_x}" y="229" text-anchor="middle" class="lbl">'
                    "LOCKABLE AC ISOLATOR + BIDIRECTIONAL RCBO</text>"
                ),
                (
                    f'  <text x="{pv_x}" y="244" text-anchor="middle" class="xs">'
                    "Dedicated Type A/B 30mA RCBO → Busbar (EAC 2026)</text>"
                ),
                (
                    f'  <line x1="{pv_x}" y1="254" x2="{pv_x}" y2="{bus_y}" '
                    'stroke="#059669" stroke-width="2.4" />'
                ),
            ]
        )


def _render_sld_busbar_and_submains(
    parts: list[str],
    result: ElectricalDesignResult,
    circuits: list[SolvedCircuit],
    bus_x0: int,
    bus_x1: int,
    bus_y: int,
    sub_board_ids: set[str],
) -> None:
    """Render SLD Section 2: harmonized main busbar, 20% spare badge & multi-floor sub-mains."""
    eac = result.eac_compliance
    n = max(1, len(circuits))
    spare_ways = max(2, math.ceil(len(circuits) * 0.20))
    # ------------------------------------------------------------------
    # 2. Harmonized BS 7671 Main Busbar + 20% Spare Ways Badge
    # ------------------------------------------------------------------
    if eac.supply_phases == 3:
        bus_lines = [
            (bus_y - 12, "#8B4513", "L1"),
            (bus_y - 4, "#1A202C", "L2"),
            (bus_y + 4, "#718096", "L3"),
            (bus_y + 12, "#2B6CB0", "N"),
            (bus_y + 20, "#2F855A", "PE"),
        ]
    else:
        bus_lines = [
            (bus_y - 6, "#8B4513", "L1"),
            (bus_y + 4, "#2B6CB0", "N"),
            (bus_y + 14, "#2F855A", "PE"),
        ]
    for by, color, blabel in bus_lines:
        parts.append(
            f'  <line x1="{bus_x0}" y1="{by}" x2="{bus_x1}" y2="{by}" '
            f'stroke="{color}" stroke-width="2.6" />'
        )
        parts.append(
            f'  <text x="{bus_x0 - 24}" y="{by + 3}" class="xs" '
            f'style="fill:{color};">{blabel}</text>'
        )
    lang = result.report_language
    spare_lbl = t_pair(
        f"+{spare_ways} SPARE WAYS (MIN 20%)",
        f"+{spare_ways} ΕΦΕΔΡ. ΘΕΣΕΙΣ (≥20%)",
        lang,
    )
    parts.extend(
        [
            (
                f'  <rect x="{bus_x1 - 168}" y="{bus_y - 38}" width="168" height="20" rx="3" '
                'fill="#f8fafc" stroke="#64748b" stroke-width="1" stroke-dasharray="4,2" />'
            ),
            (
                f'  <text x="{bus_x1 - 84}" y="{bus_y - 25}" text-anchor="middle" class="xs">'
                f"{_esc(spare_lbl)}</text>"
            ),
        ]
    )
    is_rccb_mcb = result.residential_brief.final_circuit_protection == "rccb_mcb" or any(
        sl.kind == "phase_rccb"
        for brd in result.din_rail_boards
        for row in brd.rows
        for sl in row.slots
    )
    if eac.supply_phases == 3 or is_rccb_mcb:
        if eac.supply_phases == 3:
            ph_pill_txt = (
                t_pair(
                    "PER-PHASE Q-L1/L2/L3 + F-L1/L2/L3 (30mA RCCB) + 1P MCBs",
                    "ΑΝΑ ΦΑΣΗ: Q-L1/L2/L3 + F-L1/L2/L3 (ΔΔΕ 30mA) + 1P MCB",
                    lang,
                )
                if is_rccb_mcb
                else t_pair(
                    "PER-PHASE ISOLATORS: Q-L1/L2/L3 (2P) + 30mA RCBOs",
                    "ΔΙΑΚΟΠΤΕΣ ΦΑΣΗΣ: Q-L1/L2/L3 (2P) + RCBO 30mA",
                    lang,
                )
            )
        else:
            ph_pill_txt = t_pair(
                "GROUP RCCB: F-L1 (30mA Type-A) + 1P MCBs",
                "ΟΜΑΔΙΚΟΣ ΔΔΕ: F-L1 (30mA Τύπου A) + 1P MCB",
                lang,
            )
        ph_fill = "#fef3c7" if is_rccb_mcb else "#fef2f2"
        ph_stroke = "#d97706" if is_rccb_mcb else "#b91c1c"
        pill_w = (352 if is_rccb_mcb else 318) if eac.supply_phases == 3 else 252
        parts.extend(
            [
                (
                    f'  <rect x="{bus_x0}" y="{bus_y - 38}" width="{pill_w}" height="20" rx="3" '
                    f'fill="{ph_fill}" stroke="{ph_stroke}" stroke-width="1" />'
                ),
                (
                    f'  <text x="{bus_x0 + pill_w // 2}" y="{bus_y - 25}" text-anchor="middle" '
                    f'class="xs" style="font-weight:700;fill:#0f172a;">{_esc(ph_pill_txt)}</text>'
                ),
            ]
        )

    # ------------------------------------------------------------------
    # 2b. Optional Hierarchical Sub-Distribution Boards (MDB -> Tier 1 -> Tier 2+)
    # ------------------------------------------------------------------
    if result.sub_mains:
        span = bus_x1 - bus_x0
        step_x = span / max(1, n)
        depths = _submain_tier_depths(result.sub_mains, result.building.db_anchor.id)
        sm_by_id = {sm.board_id: sm for sm in result.sub_mains}
        # Map each sub-board to all circuit column indices in its subtree
        children_map: dict[str, list[str]] = {sm.board_id: [] for sm in result.sub_mains}
        for sm in result.sub_mains:
            if sm.parent_board_id in sm_by_id and sm.parent_board_id != sm.board_id:
                children_map[sm.parent_board_id].append(sm.board_id)

        def _subtree_indices(bid: str, visited: set[str] | None = None) -> list[int]:
            seen = set() if visited is None else visited
            if bid in seen:
                return []
            seen.add(bid)
            idxs = [i for i, c in enumerate(circuits) if c.spec.board_id == bid]
            for cid in children_map.get(bid, []):
                idxs.extend(_subtree_indices(cid, seen))
            return idxs

        ordered_sms = sorted(
            result.sub_mains, key=lambda s: (depths.get(s.board_id, 1), s.board_id)
        )
        for sm in ordered_sms:
            indices = _subtree_indices(sm.board_id)
            if not indices:
                continue
            tier = depths.get(sm.board_id, 1)
            sub_y = bus_y + 72 + (tier - 1) * 118
            parent_bus_y = (bus_y + 12) if tier == 1 else (bus_y + 72 + (tier - 2) * 118 + 34)
            sx0 = int(bus_x0 + step_x * min(indices) + 10)
            sx1 = int(bus_x0 + step_x * (max(indices) + 1) - 10)
            scx = (sx0 + sx1) // 2
            box_w = min(360, max(220, sx1 - sx0 - 12))
            sm_color = "#155724" if sm.overall_pass else "#721c24"
            sm_bg = "#f0fff4" if sm.overall_pass else "#fff5f5"
            sb_code = board_display_code(result, sm.board_id)
            sb_disp = board_display_name(result, sm.board_id)
            sb_lbl = f"{sb_code} — {sb_disp}" if (sb_disp and sb_disp != sb_code) else sb_code
            parent_code = board_display_code(result, sm.parent_board_id)
            sm_hdr = (
                f"EAC METER {sm.eac_meter_id} -> {sb_lbl} ({sm.floor}) — {sm.breaker_in_a}A"
                if (sm.independent_eac_meter and sm.eac_meter_id)
                else f"{parent_code} -> {sb_lbl} ({sm.floor}) — {sm.breaker_in_a}A"
            )
            parts.extend(
                [
                    (
                        f'  <line x1="{scx}" y1="{parent_bus_y}" x2="{scx}" y2="{sub_y - 26}" '
                        'stroke="#1b365d" stroke-width="2.4" />'
                    ),
                    f'  <g data-board-id="{_esc(sm.board_id)}" style="cursor:pointer;">',
                    (
                        f'  <rect x="{scx - box_w // 2}" y="{sub_y - 26}" width="{box_w}" '
                        f'height="44" rx="4" fill="{sm_bg}" '
                        f'stroke="{sm_color}" stroke-width="1.5" />'
                    ),
                    (
                        f'  <text x="{scx}" y="{sub_y - 9}" text-anchor="middle" class="hdr">'
                        f"{_esc(sm_hdr)}"
                        f"{' + 100mA Type S' if sm.rcd_selective_type_s else ''}</text>"
                    ),
                    (
                        f'  <text x="{scx}" y="{sub_y + 8}" text-anchor="middle" class="sm">'
                        f"{f'{sm.parallel_runs}×' if sm.parallel_runs > 1 else ''}"
                        f"{sm.cable_mm2:g}/{sm.cpc_mm2:g}mm² "
                        f"{'Al' if sm.conductor_material == 'aluminium' else 'Cu'}"
                        f"{' XLPE' if sm.insulation_type == 'xlpe_90c' else ''}, "
                        f"M{sm.installation_method} {sm.length_m:.1f}m | "
                        f"Sub ΔV {sm.voltage_drop_pct:.2f}% | "
                        f"Cumul L/P: {sm.cumulative_lighting_vd_pct:.2f}%/"
                        f"{sm.cumulative_power_vd_pct:.2f}%</text>"
                    ),
                    "  </g>",
                    (
                        f'  <line x1="{scx}" y1="{sub_y + 18}" x2="{scx}" y2="{sub_y + 34}" '
                        'stroke="#1b365d" stroke-width="2.2" />'
                    ),
                    (
                        f'  <line x1="{sx0}" y1="{sub_y + 34}" x2="{sx1}" y2="{sub_y + 34}" '
                        'stroke="#1b365d" stroke-width="2.8" />'
                    ),
                ]
            )
        # Optional Direct MDB Feeders header (for circuits connected straight to MDB)
        direct_indices = [i for i, c in enumerate(circuits) if c.spec.board_id not in sub_board_ids]
        if direct_indices:
            tier1_sub_y = bus_y + 72
            dx0 = int(bus_x0 + step_x * min(direct_indices) + 10)
            dx1 = int(bus_x0 + step_x * (max(direct_indices) + 1) - 10)
            dcx = (dx0 + dx1) // 2
            d_w = min(280, max(160, dx1 - dx0 - 10))
            parts.extend(
                [
                    (
                        f'  <rect x="{dcx - d_w // 2}" y="{tier1_sub_y - 14}" width="{d_w}" '
                        'height="24" rx="4" fill="#edf2f7" stroke="#4a5568" stroke-width="1.2" '
                        'stroke-dasharray="4,2" />'
                    ),
                    (
                        f'  <text x="{dcx}" y="{tier1_sub_y + 2}" text-anchor="middle" class="sm">'
                        f"DIRECT {_esc(result.building.db_anchor.id)} OUTGOING FEEDERS</text>"
                    ),
                ]
            )


def _submain_tier_depths(
    sub_mains: list[SolvedSubMain],
    root_board_id: str,
) -> dict[str, int]:
    """Compute 1-based tree depth of every sub-main (1=child of MDB, 2=grandchild, etc.)."""
    by_id = {sm.board_id: sm for sm in sub_mains}
    depths: dict[str, int] = {}
    for sm in sub_mains:
        d = 1
        cur = sm.parent_board_id
        seen: set[str] = {sm.board_id}
        while cur in by_id and cur != root_board_id and cur not in seen:
            seen.add(cur)
            d += 1
            cur = by_id[cur].parent_board_id
        depths[sm.board_id] = d
    return depths


def _render_sld_final_feeders(
    parts: list[str],
    result: ElectricalDesignResult,
    circuits: list[SolvedCircuit],
    bus_x0: int,
    bus_x1: int,
    bus_y: int,
    sub_board_ids: set[str],
    sub_offset_y: int,
    desc_wrap: list[tuple[list[str], float]],
    max_desc_lines: int,
    desc_lh: float,
    load_box_h: int,
) -> None:
    """Render SLD Section 3: final circuit columns, devices, cable specs, ΔV & review flags."""
    eac = result.eac_compliance
    lang = result.report_language
    n = max(1, len(circuits))
    # ------------------------------------------------------------------
    # 3. Final Circuit Feeders (MCB/RCBO, Cable Spec, Length, Ib, ΔV)
    # ------------------------------------------------------------------
    span = bus_x1 - bus_x0
    step_x = span / max(1, n)
    dev_y = 435 + sub_offset_y
    cable_y = 540 + sub_offset_y
    load_y = 660 + sub_offset_y
    depths = _submain_tier_depths(result.sub_mains, result.building.db_anchor.id)
    pill_y = (bus_y + sub_offset_y - 4) if result.sub_mains else (bus_y + 34)

    for idx, circ in enumerate(circuits):
        s = circ.spec
        cx = int(bus_x0 + step_x * (idx + 0.5))
        p_color = _PHASE_HEX.get(circ.phase, "#1b365d")
        if result.sub_mains and s.board_id in sub_board_ids:
            tier = depths.get(s.board_id, 1)
            bus_tap_y = bus_y + 72 + (tier - 1) * 118 + 34
        else:
            bus_tap_y = (
                bus_y - 12
                if circ.phase == PhaseAssignment.L1
                else (
                    bus_y - 4
                    if circ.phase == PhaseAssignment.L2
                    else (bus_y + 4 if circ.phase == PhaseAssignment.L3 else bus_y)
                )
            )
            if eac.supply_phases == 1:
                bus_tap_y = bus_y - 6

        topo_tag = (
            t_pair("RING", "ΔΑΚΤ.", lang)
            if s.topology == CircuitTopology.RING_FINAL
            else t_pair("RAD", "ΑΚΤ.", lang)
        )
        rcd_tag = (
            f"{s.rcd_idn_ma}mA"
            if (s.rcd_protected and s.rcd_idn_ma)
            else t_pair("NO RCD", "ΧΩΡΙΣ ΔΔΕ", lang)
        )
        is_grp_mcb = "MCB" in circ.device_label and "RCBO" not in circ.device_label
        rcbo_poles = "4P" if s.is_three_phase else "2P"
        dev_sub_txt = (
            f"MCB (F-{circ.phase.value})"
            if is_grp_mcb
            else (
                f"RCBO {rcbo_poles} {rcd_tag} A"
                if s.rcd_protected
                else t_pair("MCB (No RCD)", "MCB (Χωρίς ΔΔΕ)", lang)
            )
        )
        from cyelec.solver.cyprus_tags import circuit_display_tag

        disp_tag = circuit_display_tag(circ, result.circuit_tag_style, short=False)
        pill_txt = f"{circ.board_way_ref}·{disp_tag}" if circ.board_way_ref else disp_tag
        pill_fs = 7.4 if len(pill_txt) > 12 else (8.2 if len(pill_txt) > 9 else 9.2)
        cable_main_txt = (
            f"Ring 2×({circ.cable_mm2:g}/{circ.cpc_mm2:g}) mm²"
            if s.topology == CircuitTopology.RING_FINAL
            else (
                f"{f'{circ.parallel_runs}×' if circ.parallel_runs > 1 else ''}"
                f"{circ.cable_mm2:g}/{circ.cpc_mm2:g} mm² "
                f"{'Al' if circ.conductor_material == 'aluminium' else 'Cu'}"
            )
        )
        dev_box_fill = "#eff6ff" if is_grp_mcb else "#f8fafc"
        dev_box_stroke = "#2563eb" if is_grp_mcb else "#1b365d"
        type_lbl = t_pair("Type", "Τύπου", lang)
        meth_lbl = t_pair("Meth.", "Μέθ.", lang)
        div_lbl = t_pair("div", "ταυτ.", lang)
        desc_lines, desc_fs = desc_wrap[idx]
        kw_y = load_y - 2 + max_desc_lines * desc_lh + 1
        badge_y = kw_y + 8
        review_badge = (
            [
                (
                    f'  <rect x="{cx - 31}" y="{badge_y:.1f}" width="62" height="16" '
                    'rx="3" fill="#f8d7da" />'
                ),
                (
                    f'  <text x="{cx}" y="{badge_y + 11:.1f}" text-anchor="middle" '
                    f'class="fail">{_esc(t_pair("REVIEW", "ΕΛΕΓΧΟΣ", lang))}</text>'
                ),
            ]
            if not circ.overall_pass
            else []
        )

        s_circ = len(parts)
        parts.extend(
            [
                # Tap dot on busbar
                f'  <circle cx="{cx}" cy="{bus_tap_y}" r="4" fill="{p_color}" />',
                # Vertical drop from busbar to protective device
                (
                    f'  <line x1="{cx}" y1="{bus_tap_y}" x2="{cx}" y2="{dev_y - 26}" '
                    f'stroke="{p_color}" stroke-width="2" />'
                ),
                # Circuit Way Ref + Cyprus L/S/P Tag pill (HMY 58.18-1 Αρ./Φάση)
                (
                    f'  <rect x="{cx - 46}" y="{pill_y}" width="92" height="20" '
                    f'rx="3" fill="{p_color}" />'
                ),
                (
                    f'  <text x="{cx}" y="{pill_y + 13}" text-anchor="middle" '
                    f'class="pill" style="font-size:{pill_fs}px;">{_esc(pill_txt)}</text>'
                ),
                # IEC 60617 MCB/RCBO symbol box
                (
                    f'  <rect x="{cx - 44}" y="{dev_y - 26}" width="88" height="58" '
                    f'rx="3" fill="{dev_box_fill}" stroke="{dev_box_stroke}" stroke-width="1.4" />'
                ),
                (
                    f'  <text x="{cx}" y="{dev_y - 9}" text-anchor="middle" class="lbl">'
                    f"{circ.breaker_in_a}A {type_lbl} {circ.breaker_curve.value}</text>"
                ),
                (
                    f'  <text x="{cx}" y="{dev_y + 6}" text-anchor="middle" class="xs">'
                    f"{_esc(dev_sub_txt)}</text>"
                ),
                (
                    f'  <text x="{cx}" y="{dev_y + 21}" text-anchor="middle" class="xs">'
                    f"{_esc(topo_tag)} | Ib={s.design_current_ib_a:.1f}A</text>"
                ),
                # Drop wire to cable spec + load box
                (
                    f'  <line x1="{cx}" y1="{dev_y + 32}" x2="{cx}" y2="{load_y - 16}" '
                    f'stroke="{p_color}" stroke-width="1.8" />'
                ),
                # Ring return loop indicator for ring_final circuits
                *(
                    [
                        (
                            f'  <path d="M {cx + 6} {dev_y + 32} L {cx + 14} {dev_y + 32} '
                            f'L {cx + 14} {load_y - 16} L {cx + 6} {load_y - 16}" '
                            f'fill="none" stroke="{p_color}" stroke-width="1.2" '
                            'stroke-dasharray="3,2" />'
                        )
                    ]
                    if s.topology == CircuitTopology.RING_FINAL
                    else []
                ),
                # Cable & BS 7671 data callout box
                (
                    f'  <rect x="{cx - 46}" y="{cable_y - 24}" width="92" height="72" '
                    'rx="3" fill="#ffffff" stroke="#cbd5e0" stroke-width="1" />'
                ),
                (
                    f'  <text x="{cx}" y="{cable_y - 8}" text-anchor="middle" '
                    'class="sm" style="font-size:8.2px;">'
                    f"{_esc(cable_main_txt)}</text>"
                ),
                (
                    f'  <text x="{cx}" y="{cable_y + 6}" text-anchor="middle" class="xs">'
                    f"{'FP200' if circ.insulation_type == 'fp_cwz' else 'XLPE' if circ.insulation_type == 'xlpe_90c' else 'PVC'} "  # noqa: E501
                    f"{meth_lbl}{s.installation_method} {s.ambient_temp_c}°C</text>"
                ),
                (
                    f'  <text x="{cx}" y="{cable_y + 20}" text-anchor="middle" class="xs">'
                    f"L={s.length_m:.1f}m | Iz={circ.iz_derated_a:.1f}A</text>"
                ),
                (
                    f'  <text x="{cx}" y="{cable_y + 34}" text-anchor="middle" class="xs">'
                    f"ΔV={circ.voltage_drop_pct:.2f}% (≤{s.vd_limit_pct:.0f}%)</text>"
                ),
                # Load terminal block (full wrapped description; flag only if review needed)
                (
                    f'  <rect x="{cx - 48}" y="{load_y - 16}" width="96" height="{load_box_h}" '
                    'rx="4" fill="#edf2f7" stroke="#4a5568" stroke-width="1.2" />'
                ),
                *(
                    f'  <text x="{cx}" y="{load_y - 2 + li * desc_lh:.1f}" text-anchor="middle" '
                    f'class="xs" style="font-size:{desc_fs}px;">{_esc(dl)}</text>'
                    for li, dl in enumerate(desc_lines)
                ),
                (
                    f'  <text x="{cx}" y="{kw_y:.1f}" text-anchor="middle" class="xs">'
                    f"{s.diversified_load_w / 1000.0:.2f} kW ({div_lbl})</text>"
                ),
                *review_badge,
            ]
        )
        _tag_svg_lines(
            parts, s_circ, {"data-circuit-id": s.circuit_id, "data-board-id": s.board_id}
        )


def _render_sld_titleblock(
    parts: list[str],
    result: ElectricalDesignResult,
    width: int,
    height: int,
    load_bottom: int,
) -> int:
    """Render SLD Section 4: statutory EAC/ETEK title & sign-off block; return final height."""
    eac = result.eac_compliance
    prov = result.provenance
    lang = result.report_language
    # ------------------------------------------------------------------
    # 4. EAC / ETEK Statutory Plan-Approval Title Block (bottom strip)
    # ------------------------------------------------------------------
    tb_w = width - 64
    sign_w = 472
    sign_x = width - sign_w
    imb_txt = (
        f"L1={result.phase_balance.phase_currents_a['L1']:.1f}A / "
        f"L2={result.phase_balance.phase_currents_a['L2']:.1f}A / "
        f"L3={result.phase_balance.phase_currents_a['L3']:.1f}A "
        f"({t_pair('Imbalance', 'Ασυμμετρία', lang)} {result.phase_balance.imbalance_pct:.2f}%)"
        if result.phase_balance is not None
        else (
            f"{t_pair('Single-Phase Peak', 'Μονοφασική Αιχμή', lang)}: "
            f"{eac.max_phase_demand_a:.1f}A"
        )
    )
    blocker_txt = (
        t_pair("BLOCKERS PRESENT", "ΚΡΙΣΙΜΑ ΣΦΑΛΜΑΤΑ", lang)
        if result.has_blockers
        else t_pair("0 BLOCKERS", "0 ΚΡΙΣΙΜΑ ΣΦΑΛΜΑΤΑ", lang)
    )
    std_summary = ", ".join(f"{k}={v}" for k, v in sorted(prov.standards_versions.items()))

    eng_val = (
        result.branding.engineer_name
        if (result.branding and result.branding.engineer_name)
        else "______________________________"
    )
    etek_val = (
        result.branding.etek_reg_no
        if (result.branding and result.branding.etek_reg_no)
        else "__________________"
    )
    # Loss-free stacked title-block rows: every row is font-fitted then word-wrapped to its
    # pane width, and the block (and sheet) grow instead of clipping any statutory text.
    left_w = float(sign_x - 48 - 16)
    right_w = float(sign_w - 32)
    prov_lbl = t_pair("Provenance", "Προέλευση", lang)
    left_rows: list[tuple[str, str, float, float, bool]] = [
        (
            t_pair(
                "CYPRUS EAC PLAN-APPROVAL SINGLE-LINE DIAGRAM — DESIGN SUMMARY",
                "ΜΟΝΟΓΡΑΜΜΙΚΟ ΔΙΑΓΡΑΜΜΑ ΥΠΟΒΟΛΗΣ ΑΗΚ — ΣΥΝΟΨΗ ΜΕΛΕΤΗΣ",
                lang,
            ),
            "hdr",
            11.5,
            24.0,
            True,
        ),
        (
            f"{t_pair('Project', 'Έργο', lang)}: "
            f"{localize_project_name(result.building.project_name, lang)} | "
            f"{t_pair('Type', 'Τύπος', lang)}: "
            f"{localize_building_type(result.building.building_type.value, lang)} | "
            f"{t_pair('Area', 'Εμβαδόν', lang)}: {result.building.total_floor_area_m2:.2f} m²",
            "sm",
            9.0,
            22.0,
            False,
        ),
        (
            f"{t_pair('EAC Supply Tier', 'Παροχή ΑΗΚ', lang)}: {eac.recommended_supply_tier} | "
            f"{t_pair('Connected', 'Εγκατεστ.', lang)}: {eac.total_connected_kva:.2f} kVA | "
            f"{t_pair('Diversified', 'Ταυτόχρ.', lang)}: {eac.total_diversified_kva:.2f} kVA | "
            f"{t_pair('PV', 'Φ/Β', lang)}: {result.building.pv_capacity_kva:.2f} kVA",
            "sm",
            9.0,
            20.0,
            False,
        ),
        (f"{t_pair('Load Balance', 'Ισορροπία Φάσεων', lang)}: {imb_txt}", "sm", 9.0, 20.0, False),
        (
            f"{prov_lbl}: cyelec-pipeline v{prov.pipeline_version} | "
            f"SHA-256: {prov.input_sha256[:16]} | "
            f"UTC: {prov.timestamp_utc} | {t_pair('Status', 'Κατάσταση', lang)}: {blocker_txt}",
            "xs",
            8.2,
            22.0,
            False,
        ),
        (f"{t_pair('Standards', 'Πρότυπα', lang)}: {std_summary}", "xs", 8.2, 20.0, False),
    ]
    right_rows: list[tuple[str, str, float, float, bool]] = [
        (greek_upper(t("etek_signoff", lang)), "hdr", 11.5, 24.0, True),
        (
            f"{t_pair('Licensed Engineer', 'Αδειούχος Μηχανικός', lang)}: {eng_val}",
            "sm",
            9.0,
            28.0,
            False,
        ),
        (
            f"{t_pair('ETEK Reg. No.', 'Αρ. Μητρώου ΕΤΕΚ', lang)}: {etek_val}  "
            f"{t_pair('Date', 'Ημερ.', lang)}: ____________",
            "sm",
            9.0,
            28.0,
            False,
        ),
        (
            t_pair("Signature & Official Stamp:", "Υπογραφή & Επίσημη Σφραγίδα:", lang),
            "sm",
            9.0,
            34.0,
            False,
        ),
    ]

    def _stack(
        rows: list[tuple[str, str, float, float, bool]], pane_w: float, x: float
    ) -> tuple[list[tuple[float, str]], float]:
        """Return [(y_offset, svg_text_attrs_and_body)] relative to tb_y + used height."""
        out: list[tuple[float, str]] = []
        y = 0.0
        for txt, cls, fs0, gap, bold in rows:
            lines, fs = fit_text_lines(
                txt, pane_w, fs0, max_lines=1, min_font_px=max(7.0, fs0 - 2.0), bold=bold
            )
            y += gap
            lh = round(fs * 1.3, 1)
            for li, ln in enumerate(lines):
                yy = y + li * lh
                out.append(
                    (yy, f'x="{x:.0f}" class="{cls}" style="font-size:{fs}px;">{_esc(ln)}</text>')
                )
            y += (len(lines) - 1) * lh
        return out, y

    left_items, left_used = _stack(left_rows, left_w, 48.0)
    right_items, right_used = _stack(right_rows, right_w, float(sign_x + 16))
    tb_h = math.ceil(max(152.0, left_used + 24.0, right_used + 24.0))
    height = max(height, load_bottom + 30 + tb_h + 33)
    tb_y = height - 33 - tb_h
    parts.extend(
        [
            (
                f'  <rect x="32" y="{tb_y}" width="{tb_w}" height="{tb_h}" '
                'fill="#f8fafc" stroke="#1b365d" stroke-width="1.8" />'
            ),
            (
                f'  <line x1="{sign_x}" y1="{tb_y}" x2="{sign_x}" '
                f'y2="{tb_y + tb_h}" stroke="#1b365d" stroke-width="1.4" />'
            ),
        ]
    )
    for yy, frag in (*left_items, *right_items):
        parts.append(f'  <text y="{tb_y + yy:.1f}" {frag}')
    return height
