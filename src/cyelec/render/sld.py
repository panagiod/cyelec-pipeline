"""Deterministic Single-Line Diagram (SLD) renderer outputting print-ready A3 SVG and R2018 DXF."""

from __future__ import annotations

import math
from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf

from cyelec.models.electrical import (
    CircuitCategory,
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
    board_title_text,
    format_branding_line,
    greek_upper,
    localize_building_type,
    localize_circuit_description,
    localize_project_name,
    t,
    t_pair,
)
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines
from cyelec.render.text_fit import fit_text_lines, wrap_text_chars
from cyelec.solver.eac_compliance import eac_main_feeder_spec, iec_din_incomer_rating_a
from cyelec.solver.residential_engineering import is_spd_type12_required


def _meter_tail_spec(result: ElectricalDesignResult) -> str:
    """Return Cyprus EAC compliant meter-tail & main earth conductor spec from supply tier."""
    eac = result.eac_compliance
    _, spec = eac_main_feeder_spec(
        eac.recommended_main_breaker_a,
        eac.supply_phases,
        ct_metering=eac.ct_metering_required,
    )
    return spec


SLD_DXF_LAYERS: dict[str, int] = {
    "E-SLD-BUS": 1,  # Red main busbars
    "E-SLD-DEV": 5,  # Blue protective devices / meter / SPD
    "E-SLD-WIRE": 7,  # White/black schematic conductors
    "E-SLD-EARTH": 3,  # Green earthing / PE / TT electrode
    "E-SLD-TEXT": 2,  # Yellow labels & ratings
    "E-SLD-TITLE": 8,  # Grey border & EAC/ETEK title block
}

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
        show_main_spd = any(
            sl.kind == "spd" for row in main_din.rows for sl in row.slots
        )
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


def render_sld_svg(result: ElectricalDesignResult) -> str:
    """Render deterministic IEC 60617 / BS 7671 A3-landscape vector SVG Single-Line Diagram."""
    eac = result.eac_compliance
    lang = result.report_language
    branding_line = format_branding_line(result.branding)
    circuits = list(result.circuits)
    if result.sub_mains:
        sm_order = {sm.board_id: i for i, sm in enumerate(result.sub_mains)}
        circuits.sort(key=lambda c: sm_order.get(c.spec.board_id, len(sm_order)))
    n = max(1, len(circuits))
    sub_board_ids = {sm.board_id for sm in result.sub_mains}
    lps_req = is_spd_type12_required(result)

    # Dynamic width comfortably fitting 13+ circuits while maintaining A3 landscape aspect
    col_w = 112
    margin_x = 56
    width = max(1580, margin_x * 2 + n * col_w)
    max_tier = max(
        _submain_tier_depths(result.sub_mains, result.building.db_anchor.id).values(),
        default=0,
    )
    sub_offset_y = 118 * max_tier
    height = 1045 + sub_offset_y

    bus_x0 = margin_x + 30
    bus_x1 = width - margin_x - 30
    bus_y = 330
    cx_incomer = width // 2

    # Loss-free header: full project title + subtitle, font-fitted then wrapped (never cut)
    hdr_w = float(width - 68)
    title_txt = (
        f"{t('sld_title', lang)} — {localize_project_name(result.building.project_name, lang)}"
    )
    title_lines, title_fs = fit_text_lines(
        title_txt, hdr_w, 16.0, max_lines=1, min_font_px=11.0, bold=True
    )
    profile_el = (
        "BS 7671 18η Έκδ. A2"
        if "18th" in eac.eac_profile.value
        else "BS 7671 17η Έκδ. (Κ.Δ.Π. 168/2017)"
    )
    main_code = board_display_code(result, result.building.db_anchor.id)
    main_disp = board_display_name(result, result.building.db_anchor.id)
    main_db_txt = board_title_text(main_code, main_disp)
    sub_txt = t_pair(
        (
            f"Standard: {eac.eac_profile.value} | "
            f"Supply: {eac.recommended_supply_tier} | "
            f"Earthing: {result.earthing_system.value} "
            f"(Ze/Ra={result.ze_or_ra_ohm:.1f} Ω) | "
            f"DB: {main_db_txt}"
            f"{' | ' + branding_line if branding_line else ''}"
        ),
        (
            f"Πρότυπο: {profile_el} | "
            f"Παροχή: {eac.recommended_supply_tier} | "
            f"Γείωση: {result.earthing_system.value} "
            f"(Ze/Ra={result.ze_or_ra_ohm:.1f} Ω) | "
            f"Πίνακας: {main_db_txt}"
            f"{' | ' + branding_line if branding_line else ''}"
        ),
        lang,
    )
    sub_lines, sub_fs = fit_text_lines(sub_txt, hdr_w, 11.0, max_lines=1, min_font_px=9.0)
    title_lh = round(title_fs * 1.25, 1)
    sub_lh = round(sub_fs * 1.35, 1)
    hdr_extra = math.ceil((len(title_lines) - 1) * title_lh + (len(sub_lines) - 1) * sub_lh)
    hdr_parts: list[str] = []
    hy = 44.0
    for ln in title_lines:
        hdr_parts.append(
            f'  <text x="34" y="{hy:.1f}" class="title" style="font-size:{title_fs}px;">'
            f"{_esc(ln)}</text>"
        )
        hy += title_lh
    hy = 44.0 + (len(title_lines) - 1) * title_lh + 18.0
    for ln in sub_lines:
        hdr_parts.append(
            f'  <text x="34" y="{hy:.1f}" class="sub" style="font-size:{sub_fs}px;">'
            f"{_esc(ln)}</text>"
        )
        hy += sub_lh

    # Full circuit descriptions wrapped inside the 96 px load boxes (no ellipsis),
    # with authentic Cyprus inline load-point counts `(×N)` for lighting & socket circuits.
    desc_wrap: list[tuple[list[str], float]] = [
        fit_text_lines(
            _sld_circuit_desc(c, lang),
            88.0,
            8.2,
            max_lines=3,
            min_font_px=7.0,
        )
        for c in circuits
    ]
    max_desc_lines = max((len(dl) for dl, _ in desc_wrap), default=1)
    desc_lh = 10.4
    has_review = any(not c.overall_pass for c in circuits)
    load_box_h = math.ceil(
        14 + max_desc_lines * desc_lh + (3 + 8 + 16 + 8 if has_review else 11)
    )
    load_bottom = 660 + sub_offset_y - 16 + load_box_h
    height = max(height, load_bottom + 30 + 185)

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "__SVG_OPEN__",
        "  <style>",
        (
            '    .cy-e201 text { font-family: "Noto Sans", "DejaVu Sans", Arial, sans-serif; '
            "fill: #1a202c; }"
        ),
        "    .cy-e201 .title { font-size: 16px; font-weight: 700; fill: #1b365d; }",
        "    .cy-e201 .sub { font-size: 11px; fill: #4a5568; }",
        "    .cy-e201 .hdr { font-size: 11.5px; font-weight: 700; fill: #1b365d; }",
        "    .cy-e201 .lbl { font-size: 10px; font-weight: 600; }",
        "    .cy-e201 .sm { font-size: 9px; fill: #2d3748; }",
        "    .cy-e201 .xs { font-size: 8.2px; fill: #4a5568; }",
        "    .cy-e201 .pill { font-size: 9.5px; font-weight: 700; fill: #ffffff; }",
        "    .cy-e201 .fail { fill: #721c24; font-weight: 700; font-size: 8.5px; }",
        "  </style>",
        "__SHEET_FRAME__",
        *hdr_parts,
    ]
    if hdr_extra > 0:
        parts.append(f'  <g transform="translate(0,{hdr_extra})">')

    _render_sld_incomer(parts, result, circuits, margin_x, cx_incomer, bus_x1, bus_y, lps_req)
    _render_sld_busbar_and_submains(parts, result, circuits, bus_x0, bus_x1, bus_y, sub_board_ids)
    _render_sld_final_feeders(
        parts,
        result,
        circuits,
        bus_x0,
        bus_x1,
        bus_y,
        sub_board_ids,
        sub_offset_y,
        desc_wrap,
        max_desc_lines,
        desc_lh,
        load_box_h,
    )
    height = _render_sld_titleblock(parts, result, width, height, load_bottom)
    if hdr_extra > 0:
        parts.append("  </g>")
    parts.append("</svg>")
    svg_h = height + hdr_extra
    parts[1] = (
        '<svg xmlns="http://www.w3.org/2000/svg" class="cy-e201" '
        f'viewBox="0 0 {width} {svg_h}" width="{width}" height="{svg_h}">'
    )
    parts[parts.index("__SHEET_FRAME__")] = (
        f'  <rect x="0" y="0" width="{width}" height="{svg_h}" fill="#ffffff" />\n'
        f'  <rect x="16" y="16" width="{width - 32}" height="{svg_h - 32}" '
        'fill="none" stroke="#1b365d" stroke-width="2.2" />'
    )
    return "\n".join(parts)


_POINT_COUNT_CATS: frozenset[CircuitCategory] = frozenset(
    {
        CircuitCategory.LIGHTING,
        CircuitCategory.EMERGENCY_LIGHTING,
        CircuitCategory.SOCKET_RING,
        CircuitCategory.SOCKET_RADIAL,
    }
)


def _sld_circuit_desc(c: SolvedCircuit, lang: object) -> str:
    """Localized SLD load description with inline Cyprus `(×N)` point count for L/S finals."""
    from cyelec.models.electrical import ReportLanguage

    rl = lang if isinstance(lang, ReportLanguage) else ReportLanguage.EN
    base = localize_circuit_description(
        c.spec.description, rl, is_custom=c.spec.description_is_custom
    )
    if c.point_count > 0 and c.spec.category in _POINT_COUNT_CATS:
        return f"{base} (×{c.point_count})"
    return base


def _render_subboard_incomer(
    parts: list[str],
    result: ElectricalDesignResult,
    sm: SolvedSubMain,
    margin_x: int,
    cx_incomer: int,
    bus_y: int,
) -> None:
    """Render full-colour upstream feeder, local isolator, and T2 SPD for a sub-board SLD sheet."""
    lang = result.report_language
    accent = "#0f766e" if sm.board_id in ("DB-ROOF", "DB-POOL") else "#c05621"
    tint = "#f0fdfa" if sm.board_id in ("DB-ROOF", "DB-POOL") else "#fffaf0"
    poles = "4P" if sm.is_three_phase else "2P"
    conn = "3+1" if sm.is_three_phase else "1+1"
    wire_lbl = "3P+N+PE 400/230V 50Hz" if sm.is_three_phase else "1P+N+PE 230V 50Hz"
    iso_a = iec_din_incomer_rating_a(max(sm.breaker_in_a, 63))
    mat = "Al" if sm.conductor_material == "aluminium" else "Cu"
    cores = "5C" if sm.is_three_phase else "3C"
    cable_txt = (
        sm.cable_spec_label
        if sm.cable_spec_label
        else f"{cores}×{sm.cable_mm2:g}/{sm.cpc_mm2:g}mm² {mat} ({sm.length_m:g}m)"
    )
    ipf_ka = (
        sm.downstream_ipf_ka
        if sm.downstream_ipf_ka is not None
        else result.prospective_fault_current_ka
    )
    ief_txt = (
        f" | Ief: {230.0 / max(result.ze_or_ra_ohm, 0.1):.1f} A"
        if result.earthing_system == EarthingSystem.TT
        else ""
    )
    up_y = 112
    iso_y = 200
    spd_y = 258
    spd_x = cx_incomer - 310
    bkp_x = cx_incomer - 152
    parent_code = board_display_code(result, sm.parent_board_id)
    fed_hdr = (
        t_pair(
            f"EAC METER {sm.eac_meter_id} · RISER",
            f"ΜΕΤΡΗΤΗΣ ΑΗΚ {sm.eac_meter_id} · ΠΑΡΟΧΗ",
            lang,
        )
        if sm.independent_eac_meter and sm.eac_meter_id
        else t_pair(
            f"FED FROM {parent_code}",
            f"ΤΡΟΦΟΔΟΣΙΑ ΑΠΟ {parent_code}",
            lang,
        )
    )
    iso_lbl = t_pair("LOCAL ISOLATOR", "ΤΟΠΙΚΟΣ ΑΠΟΜΟΝΩΤΗΣ", lang)
    parts.extend(
        [
            (
                f'  <line x1="{cx_incomer}" y1="68" x2="{cx_incomer}" y2="{up_y - 24}" '
                f'stroke="{accent}" stroke-width="3" />'
            ),
            (
                f'  <text x="{cx_incomer + 12}" y="79" class="lbl" style="fill:{accent};">'
                f"{_esc(t_pair('SUB-MAIN FEEDER', 'ΥΠΟΠΑΡΟΧΗ ΠΙΝΑΚΑ', lang))} "
                f"({_esc(wire_lbl)})</text>"
            ),
            (
                f'  <rect x="{cx_incomer - 134}" y="{up_y - 24}" width="268" height="48" '
                f'rx="5" fill="{tint}" stroke="{accent}" stroke-width="1.9" />'
            ),
            (
                f'  <text x="{cx_incomer}" y="{up_y - 5}" text-anchor="middle" '
                f'class="hdr" style="fill:{accent};">{_esc(fed_hdr)}</text>'
            ),
            (
                f'  <text x="{cx_incomer}" y="{up_y + 11}" text-anchor="middle" class="sm">'
                f"{sm.breaker_in_a}A Type {sm.breaker_curve.value} {poles} "
                f"· ΔV={sm.voltage_drop_pct:.2f}%</text>"
            ),
            (
                f'  <line x1="{cx_incomer}" y1="{up_y + 24}" x2="{cx_incomer}" '
                f'y2="{iso_y - 20}" stroke="{accent}" stroke-width="3" />'
            ),
            (
                f'  <text x="{cx_incomer + 12}" y="{(up_y + iso_y) // 2 + 4}" class="xs">'
                f"{_esc(cable_txt)} · Method {sm.installation_method}</text>"
            ),
            (
                f'  <rect x="{cx_incomer - 88}" y="{iso_y - 20}" width="176" height="40" '
                f'rx="4" fill="#f7fafc" stroke="{accent}" stroke-width="1.8" />'
            ),
            (
                f'  <line x1="{cx_incomer - 16}" y1="{iso_y + 10}" '
                f'x2="{cx_incomer + 12}" y2="{iso_y - 10}" stroke="{accent}" stroke-width="2.4" />'
            ),
            (
                f'  <text x="{cx_incomer + 98}" y="{iso_y - 2}" class="lbl">'
                f"{_esc(iso_lbl)} {iso_a}A {poles}</text>"
            ),
            (
                f'  <text x="{cx_incomer + 98}" y="{iso_y + 12}" class="xs">'
                f"DB: {_esc(board_display_code(result, sm.board_id))} ({_esc(sm.floor)}) | "
                f"Div: {sm.diversified_kva:.2f} kVA | Ipf: {ipf_ka:.1f} kA{ief_txt}</text>"
            ),
            (
                f'  <line x1="{cx_incomer}" y1="{iso_y + 20}" x2="{cx_incomer}" '
                f'y2="{bus_y}" stroke="{accent}" stroke-width="3.2" />'
            ),
            # Local Type 2 SPD + dedicated inline backup MCB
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
                f"MCB C {poles} 32A</text>"
            ),
            (
                f'  <text x="{bkp_x}" y="{spd_y + 10}" text-anchor="middle" '
                'class="xs" style="fill:#1e40af;font-size:7.4px;">'
                f"10kA · SPD {_esc(t_pair('Backup', 'Ασφάλ.', lang))}</text>"
            ),
            (
                f'  <rect x="{spd_x - 88}" y="{spd_y - 21}" width="176" height="42" '
                'rx="3" fill="#fffaf0" stroke="#c05621" stroke-width="1.5" />'
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y - 4}" text-anchor="middle" class="lbl">'
                f"{_esc(t_pair('SPD TYPE 2 (40kA)', 'SPD ΤΥΠΟΥ 2 (40kA)', lang))}</text>"
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y + 8}" text-anchor="middle" class="xs">'
                f"In 20kA · Up≤1.5kV · Conn: {conn}</text>"
            ),
            (
                f'  <text x="{spd_x}" y="{spd_y + 18}" text-anchor="middle" class="xs">'
                "10mm² L / 6mm² E · Reg 534.4</text>"
            ),
            # Local PE Earthing Bar callout box (green)
            (
                f'  <rect x="{margin_x + 20}" y="138" width="228" height="86" '
                'rx="4" fill="#f0fff4" stroke="#2f855a" stroke-width="1.6" />'
            ),
            (
                f'  <text x="{margin_x + 134}" y="158" text-anchor="middle" '
                'class="lbl" style="fill:#22543d;">'
                f"{_esc(t_pair('SUB-DB EARTH BAR (PE)', 'ΜΠΑΡΑ ΓΕΙΩΣΗΣ (PE)', lang))}</text>"
            ),
            (
                f'  <text x="{margin_x + 134}" y="175" text-anchor="middle" class="xs">'
                f"CPC {sm.cpc_mm2:g} mm² {mat} ← "
                f"{_esc(board_display_code(result, sm.parent_board_id))} MET</text>"
            ),
            (
                f'  <text x="{margin_x + 134}" y="191" text-anchor="middle" class="xs">'
                f"{result.earthing_system.value} · Ze/Ra={result.ze_or_ra_ohm:.1f} Ω</text>"
            ),
            (
                f'  <text x="{margin_x + 134}" y="207" text-anchor="middle" class="xs">'
                "IEC 61439-3 · IP40/IP65 Metal Encl.</text>"
            ),
        ]
    )


def render_board_sld_svg(result: ElectricalDesignResult, board_id: str) -> str:
    """Render a dedicated full-colour A3 single-board SLD sheet (Cyprus consultant convention)."""
    lang = result.report_language
    eac = result.eac_compliance
    branding_line = format_branding_line(result.branding)
    main_id = result.building.db_anchor.id
    sm_map = {sm.board_id: sm for sm in result.sub_mains}
    sm = sm_map.get(board_id)

    board_circuits = [c for c in result.circuits if (c.spec.board_id or main_id) == board_id]
    if not board_circuits:
        return render_sld_svg(result)

    scoped = result.model_copy(
        update={
            "circuits": board_circuits,
            "sub_mains": [],
        }
    )
    if sm is None and board_id == main_id:
        # Main board sheet: render standard incomer with only main-board final circuits
        svg_txt = render_sld_svg(scoped)
        if result.sub_mains:
            note = ", ".join(
                f"{board_display_code(result, s.board_id)} ({s.breaker_in_a}A)"
                for s in result.sub_mains
            )
            lbl = t_pair(
                f"Outgoing Sub-Mains (see dedicated board SLDs): {note}",
                f"Εξερχόμενες Υποπαροχές (βλ. επιμέρους διαγράμματα): {note}",
                lang,
            )
            badge = (
                '  <rect x="34" y="72" width="520" height="22" rx="3" '
                'fill="#fff7ed" stroke="#dd6b20" stroke-width="1.1" />\n'
                '  <text x="44" y="86.5" class="xs" style="fill:#9c4221;font-weight:600;">'
                f"{_esc(lbl)}</text>\n</svg>"
            )
            return svg_txt.replace("</svg>", badge, 1)
        return svg_txt

    # Dedicated sub-board sheet (e.g., DB-1F, DB-ROOF, DB-101, DB-COM)
    if sm is None:
        return render_sld_svg(scoped)

    n = max(1, len(board_circuits))
    col_w = 128 if n <= 8 else 112
    margin_x = 56
    width = max(1280, margin_x * 2 + max(n, 6) * col_w)
    bus_x0 = margin_x + 30
    bus_x1 = width - margin_x - 30
    bus_y = 330
    cx_incomer = width // 2

    hdr_w = float(width - 68)
    sb_code = board_display_code(result, board_id)
    sb_disp = board_display_name(result, board_id)
    sb_title = board_title_text(sb_code, sb_disp, sm.floor)
    parent_code = board_display_code(result, sm.parent_board_id)
    title_txt = t_pair(
        f"SINGLE-LINE DIAGRAM — {sb_title} — "
        f"{localize_project_name(result.building.project_name, lang)}",
        f"ΜΟΝΟΓΡΑΜΜΙΚΟ ΔΙΑΓΡΑΜΜΑ — {sb_title} — "
        f"{localize_project_name(result.building.project_name, lang)}",
        lang,
    )
    title_lines, title_fs = fit_text_lines(
        title_txt, hdr_w, 16.0, max_lines=1, min_font_px=11.0, bold=True
    )
    sub_txt = t_pair(
        f"Board: {board_title_text(sb_code, sb_disp)} | Parent: {parent_code} | "
        f"Sub-Main: {sm.breaker_in_a}A · {sm.cable_mm2:g}/{sm.cpc_mm2:g}mm² ({sm.length_m:g}m) | "
        f"Earthing: {result.earthing_system.value} ({result.ze_or_ra_ohm:.1f} Ω) | "
        f"Standard: {eac.eac_profile.value}"
        f"{' | ' + branding_line if branding_line else ''}",
        f"Πίνακας: {board_title_text(sb_code, sb_disp)} | Τροφοδοσία: {parent_code} | "
        f"Υποπαροχή: {sm.breaker_in_a}A · {sm.cable_mm2:g}/{sm.cpc_mm2:g}mm² ({sm.length_m:g}m) | "
        f"Γείωση: {result.earthing_system.value} ({result.ze_or_ra_ohm:.1f} Ω)"
        f"{' | ' + branding_line if branding_line else ''}",
        lang,
    )
    sub_lines, sub_fs = fit_text_lines(sub_txt, hdr_w, 11.0, max_lines=1, min_font_px=8.8)

    desc_wrap: list[tuple[list[str], float]] = [
        fit_text_lines(
            _sld_circuit_desc(c, lang),
            88.0,
            8.2,
            max_lines=3,
            min_font_px=7.0,
        )
        for c in board_circuits
    ]
    max_desc_lines = max((len(dl) for dl, _ in desc_wrap), default=1)
    desc_lh = 10.4
    has_review = any(not c.overall_pass for c in board_circuits)
    load_box_h = math.ceil(
        14 + max_desc_lines * desc_lh + (3 + 8 + 16 + 8 if has_review else 11)
    )
    load_bottom = 660 - 16 + load_box_h
    height = max(1000, load_bottom + 30 + 185)
    frame_stroke = "#0f766e" if board_id in ("DB-ROOF", "DB-POOL") else "#1b365d"

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "__SVG_OPEN__",
        "  <style>",
        (
            '    .cy-e201 text { font-family: "Noto Sans", "DejaVu Sans", Arial, sans-serif; '
            "fill: #1a202c; }"
        ),
        f"    .cy-e201 .title {{ font-size: 16px; font-weight: 700; fill: {frame_stroke}; }}",
        "    .cy-e201 .sub { font-size: 11px; fill: #4a5568; }",
        "    .cy-e201 .hdr { font-size: 11.5px; font-weight: 700; fill: #1b365d; }",
        "    .cy-e201 .lbl { font-size: 10px; font-weight: 600; }",
        "    .cy-e201 .sm { font-size: 9px; fill: #2d3748; }",
        "    .cy-e201 .xs { font-size: 8.2px; fill: #4a5568; }",
        "    .cy-e201 .pill { font-size: 9.5px; font-weight: 700; fill: #ffffff; }",
        "    .cy-e201 .fail { fill: #721c24; font-weight: 700; font-size: 8.5px; }",
        "  </style>",
        "__SHEET_FRAME__",
        (
            f'  <text x="34" y="44.0" class="title" style="font-size:{title_fs}px;">'
            f"{_esc(title_lines[0])}</text>"
        ),
        (
            f'  <text x="34" y="62.0" class="sub" style="font-size:{sub_fs}px;">'
            f"{_esc(sub_lines[0])}</text>"
        ),
    ]
    _render_subboard_incomer(parts, result, sm, margin_x, cx_incomer, bus_y)
    _render_sld_busbar_and_submains(parts, scoped, board_circuits, bus_x0, bus_x1, bus_y, set())
    _render_sld_final_feeders(
        parts,
        scoped,
        board_circuits,
        bus_x0,
        bus_x1,
        bus_y,
        set(),
        0,
        desc_wrap,
        max_desc_lines,
        desc_lh,
        load_box_h,
    )
    height = _render_sld_titleblock(parts, scoped, width, height, load_bottom)
    parts.append("</svg>")
    parts[1] = (
        '<svg xmlns="http://www.w3.org/2000/svg" class="cy-e201" '
        f'viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
    )
    parts[parts.index("__SHEET_FRAME__")] = (
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff" />\n'
        f'  <rect x="16" y="16" width="{width - 32}" height="{height - 32}" '
        f'fill="none" stroke="{frame_stroke}" stroke-width="2.2" />'
    )
    return "\n".join(parts)


def render_sld_dxf(result: ElectricalDesignResult) -> Drawing:
    """Render deterministic R2018 CAD DXF Single-Line Diagram on standardized E-SLD-* layers."""
    doc = new_dxf("R2018", setup=True)
    doc.header["$INSUNITS"] = 4  # Millimeters
    doc.header["$MEASUREMENT"] = 1

    for layer_name, color_idx in SLD_DXF_LAYERS.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color_idx)

    msp = doc.modelspace()
    eac = result.eac_compliance
    circuits = list(result.circuits)
    if result.sub_mains:
        sm_order = {sm.board_id: i for i, sm in enumerate(result.sub_mains)}
        circuits.sort(key=lambda c: sm_order.get(c.spec.board_id, len(sm_order)))
    n = max(1, len(circuits))
    sub_board_ids = {sm.board_id for sm in result.sub_mains}
    lps_req = is_spd_type12_required(result)

    col_w = 2400.0
    margin = 1200.0
    sheet_w = max(32_000.0, 2.0 * margin + n * col_w)
    sub_shift = 2800.0 if result.sub_mains else 0.0
    sheet_h = 21_000.0 + sub_shift

    branding_line = format_branding_line(result.branding)
    # Drawing border & title strip
    msp.add_lwpolyline(
        [(0, 0), (sheet_w, 0), (sheet_w, sheet_h), (0, sheet_h)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )
    msp.add_line((0, 3200.0), (sheet_w, 3200.0), dxfattribs={"layer": "E-SLD-TITLE"})
    msp.add_text(
        f"SINGLE-LINE DIAGRAM — {result.building.project_name} ({eac.recommended_supply_tier})",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 360.0},
    ).set_placement((600.0, 2350.0))
    msp.add_text(
        (
            f"PROFILE: {eac.eac_profile.value} | EARTHING: {result.earthing_system.value} "
            f"(Ze/Ra={result.ze_or_ra_ohm:.1f} OHM) | "
            f"ETEK SIGN-OFF REQUIRED | SHA256: {result.provenance.input_sha256[:16]}"
        ),
        dxfattribs={"layer": "E-SLD-TEXT", "height": 220.0},
    ).set_placement((600.0, 1450.0))
    if branding_line:
        msp.add_text(
            f"PRACTICE / ETEK: {branding_line}",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
        ).set_placement((600.0, 650.0))

    # Main busbar (y = 14_500 + sub_shift mm)
    bus_x0 = margin
    bus_x1 = sheet_w - margin
    bus_y = 14_500.0 + sub_shift
    cx_inc = sheet_w / 2.0

    msp.add_line((bus_x0, bus_y), (bus_x1, bus_y), dxfattribs={"layer": "E-SLD-BUS"})
    msp.add_line(
        (bus_x0, bus_y - 250.0),
        (bus_x1, bus_y - 250.0),
        dxfattribs={"layer": "E-SLD-BUS"},
    )

    # EAC Meter, Meter Tails, Main Isolator, optional 100mA Type-S RCD, SPD & PV branch
    tail_spec = _meter_tail_spec(result)
    show_tt_rcd_s = result.earthing_system == EarthingSystem.TT and result.include_tt_main_rcd_s
    spare_ways = max(2, math.ceil(len(circuits) * 0.2))

    msp.add_line(
        (cx_inc, bus_y + 5300.0), (cx_inc, bus_y + 4250.0), dxfattribs={"layer": "E-SLD-WIRE"}
    )
    msp.add_lwpolyline(
        [
            (cx_inc - 1600.0, bus_y + 3250.0),
            (cx_inc + 1600.0, bus_y + 3250.0),
            (cx_inc + 1600.0, bus_y + 4250.0),
            (cx_inc - 1600.0, bus_y + 4250.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    msp.add_text(
        f"EAC METER {eac.recommended_supply_tier}",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
    ).set_placement((cx_inc - 1450.0, bus_y + 3650.0))
    msp.add_line(
        (cx_inc, bus_y + 3250.0), (cx_inc, bus_y + 2450.0), dxfattribs={"layer": "E-SLD-WIRE"}
    )
    msp.add_text(
        f"TAILS: {tail_spec}",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 175.0},
    ).set_placement((cx_inc + 220.0, bus_y + 2780.0))

    # Main Isolator box
    msp.add_lwpolyline(
        [
            (cx_inc - 1600.0, bus_y + 1550.0),
            (cx_inc + 1600.0, bus_y + 1550.0),
            (cx_inc + 1600.0, bus_y + 2450.0),
            (cx_inc - 1600.0, bus_y + 2450.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    dxf_incomer_a = iec_din_incomer_rating_a(eac.recommended_main_breaker_a)
    dxf_inc_lbl = (
        f"MAIN MCCB {dxf_incomer_a}A"
        if (eac.ct_metering_required or dxf_incomer_a > 100)
        else f"MAIN ISOLATOR {dxf_incomer_a}A"
    )
    msp.add_text(
        dxf_inc_lbl,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
    ).set_placement((cx_inc - 1450.0, bus_y + 1900.0))
    msp.add_line((cx_inc, bus_y + 1550.0), (cx_inc, bus_y), dxfattribs={"layer": "E-SLD-WIRE"})

    # Optional 100mA Type-S Time-Delayed Main RCD on TT installations
    if show_tt_rcd_s:
        msp.add_lwpolyline(
            [
                (cx_inc - 1800.0, bus_y + 380.0),
                (cx_inc + 1800.0, bus_y + 380.0),
                (cx_inc + 1800.0, bus_y + 1200.0),
                (cx_inc - 1800.0, bus_y + 1200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        msp.add_text(
            f"MAIN RCD 100mA TYPE-S ({dxf_incomer_a}A)",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
        ).set_placement((cx_inc - 1650.0, bus_y + 700.0))

    # Surge Protection Device (Type 1+2 if LPS required, else Type 2 40kA) branched off incomer
    spd_x, spd_y = cx_inc - 4200.0, bus_y + 900.0
    msp.add_line((cx_inc, spd_y), (spd_x + 1600.0, spd_y), dxfattribs={"layer": "E-SLD-WIRE"})
    msp.add_lwpolyline(
        [
            (spd_x - 1600.0, spd_y - 480.0),
            (spd_x + 1600.0, spd_y - 480.0),
            (spd_x + 1600.0, spd_y + 480.0),
            (spd_x - 1600.0, spd_y + 480.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    spd_dxf_l1 = "SPD TYPE 1+2 (12.5kA 10/350)" if lps_req else "SPD TYPE 2 (40kA) + 32A MCB"
    spd_dxf_l2 = "In 20kA Up<=1.5kV Uc=275V HMY 58.18-1"
    msp.add_text(
        spd_dxf_l1,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 170.0},
    ).set_placement((spd_x - 1480.0, spd_y + 60.0))
    msp.add_text(
        spd_dxf_l2,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 150.0},
    ).set_placement((spd_x - 1480.0, spd_y - 260.0))

    # Complete Earthing & Equipotential Bonding Block on left
    ex, ey = margin + 1600.0, bus_y + 2300.0
    msp.add_line((ex, ey + 600.0), (ex, ey), dxfattribs={"layer": "E-SLD-EARTH"})
    msp.add_line((ex - 450.0, ey), (ex + 450.0, ey), dxfattribs={"layer": "E-SLD-EARTH"})
    msp.add_line(
        (ex - 300.0, ey - 200.0), (ex + 300.0, ey - 200.0), dxfattribs={"layer": "E-SLD-EARTH"}
    )
    msp.add_line(
        (ex - 150.0, ey - 400.0), (ex + 150.0, ey - 400.0), dxfattribs={"layer": "E-SLD-EARTH"}
    )
    msp.add_text(
        f"{result.earthing_system.value} MET ({result.ze_or_ra_ohm:.1f} OHM)",
        dxfattribs={"layer": "E-SLD-EARTH", "height": 200.0},
    ).set_placement((ex - 1200.0, ey + 900.0))
    msp.add_text(
        "16mm2 Cu MEC + 10mm2 WATER/GAS BOND",
        dxfattribs={"layer": "E-SLD-EARTH", "height": 165.0},
    ).set_placement((ex - 1200.0, ey + 600.0))

    # Official 2026 EAC Annex 1 (PV) & Annex 2 (Storage) Hybrid PV + R1/R2 Curtailment Branch
    if result.building.pv_capacity_kva > 0.0:
        pv_x = bus_x1 - 2400.0
        pv_kva = result.building.pv_capacity_kva
        pvs_dxf = result.pv_storage_design
        msp.add_lwpolyline(
            [
                (pv_x - 1900.0, bus_y + 3200.0),
                (pv_x + 1900.0, bus_y + 3200.0),
                (pv_x + 1900.0, bus_y + 4300.0),
                (pv_x - 1900.0, bus_y + 4300.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-EARTH"},
        )
        msp.add_text(
            f"HYBRID PV {pv_kva:g} kVA (EN 50549-1 / EAC 2026 ANNEX 1-2)",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 145.0},
        ).set_placement((pv_x - 1780.0, bus_y + 3920.0))
        if pvs_dxf is not None:
            msp.add_text(
                (
                    f"{pvs_dxf.module_count}x{pvs_dxf.module_wp}Wp="
                    f"{pvs_dxf.array_dc_kwp:g}kWp ({pvs_dxf.strings_count}x"
                    f"{pvs_dxf.modules_per_string}s) Voc0={pvs_dxf.string_voc_cold_0c_v:.0f}V"
                ),
                dxfattribs={"layer": "E-SLD-TEXT", "height": 125.0},
            ).set_placement((pv_x - 1780.0, bus_y + 3620.0))
            if pvs_dxf.battery_enabled:
                msp.add_text(
                    (
                        f"BESS {pvs_dxf.battery_nominal_kwh:g}kWh LFP "
                        f"({pvs_dxf.battery_bus_voltage_v}V DC, {pvs_dxf.battery_max_power_kw:g}kW)"
                        + (" + EPS ATS" if pvs_dxf.eps_backup_enabled else "")
                    ),
                    dxfattribs={"layer": "E-SLD-TEXT", "height": 125.0},
                ).set_placement((pv_x - 1780.0, bus_y + 3340.0))
        msp.add_line(
            (pv_x, bus_y + 3200.0), (pv_x, bus_y + 2200.0), dxfattribs={"layer": "E-SLD-EARTH"}
        )
        msp.add_lwpolyline(
            [
                (pv_x - 1800.0, bus_y + 1300.0),
                (pv_x + 1800.0, bus_y + 1300.0),
                (pv_x + 1800.0, bus_y + 2200.0),
                (pv_x - 1800.0, bus_y + 2200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        msp.add_text(
            "EAC R1/R2 RX + AC ISOLATOR + BIDIR RCBO",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 150.0},
        ).set_placement((pv_x - 1680.0, bus_y + 1680.0))
        msp.add_line((pv_x, bus_y + 1300.0), (pv_x, bus_y), dxfattribs={"layer": "E-SLD-EARTH"})

    # 20% Spare Ways annotation at right end of main busbar
    msp.add_text(
        f"+{spare_ways} SPARE WAYS (20%)",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 185.0},
    ).set_placement((bus_x1 - 2900.0, bus_y + 260.0))

    step_x = (bus_x1 - bus_x0) / max(1, n)
    sub_bus_y = bus_y - 2600.0

    # Optional Hierarchical Sub-Distribution Boards (MDB -> DB-GF / DB-1F, contiguous spans)
    if result.sub_mains:
        sub_box_top = bus_y - 700.0
        sub_box_bot = bus_y - 2000.0
        for sm in result.sub_mains:
            indices = [i for i, c in enumerate(circuits) if c.spec.board_id == sm.board_id]
            if not indices:
                continue
            sx0 = bus_x0 + step_x * min(indices) + 200.0
            sx1 = bus_x0 + step_x * (max(indices) + 1) - 200.0
            scx = (sx0 + sx1) / 2.0
            half_w = min(3200.0, max(2100.0, (sx1 - sx0) * 0.45))
            msp.add_line(
                (scx, bus_y - 250.0), (scx, sub_box_top), dxfattribs={"layer": "E-SLD-WIRE"}
            )
            msp.add_lwpolyline(
                [
                    (scx - half_w, sub_box_bot),
                    (scx + half_w, sub_box_bot),
                    (scx + half_w, sub_box_top),
                    (scx - half_w, sub_box_top),
                ],
                close=True,
                dxfattribs={"layer": "E-SLD-DEV"},
            )
            rcd_s = " + 100mA TYPE S" if sm.rcd_selective_type_s else ""
            p_code = board_display_code(result, sm.parent_board_id)
            b_code = board_display_code(result, sm.board_id)
            msp.add_text(
                f"{p_code}->{b_code} ({sm.floor}) {sm.breaker_in_a}A{rcd_s}",
                dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
            ).set_placement((scx - half_w + 180.0, sub_box_top - 480.0))
            msp.add_text(
                (
                    f"{sm.cable_mm2:g}/{sm.cpc_mm2:g}mm2 L={sm.length_m:.0f}m "
                    f"dV={sm.voltage_drop_pct:.2f}% "
                    f"CumL/P={sm.cumulative_lighting_vd_pct:.1f}/{sm.cumulative_power_vd_pct:.1f}%"
                ),
                dxfattribs={"layer": "E-SLD-TEXT", "height": 160.0},
            ).set_placement((scx - half_w + 180.0, sub_box_bot + 260.0))
            msp.add_line((scx, sub_box_bot), (scx, sub_bus_y), dxfattribs={"layer": "E-SLD-WIRE"})
            msp.add_line((sx0, sub_bus_y), (sx1, sub_bus_y), dxfattribs={"layer": "E-SLD-BUS"})

    # Final circuits
    for idx, circ in enumerate(circuits):
        s = circ.spec
        cx = bus_x0 + step_x * (idx + 0.5)
        # Drop wire from sub-board busbar (for sub-board circuits) or main MDB busbar (direct)
        c_tap_y = sub_bus_y if (result.sub_mains and s.board_id in sub_board_ids) else bus_y
        msp.add_line((cx, c_tap_y), (cx, 12_200.0), dxfattribs={"layer": "E-SLD-WIRE"})
        # Breaker rectangle
        msp.add_lwpolyline(
            [
                (cx - 750.0, 10_800.0),
                (cx + 750.0, 10_800.0),
                (cx + 750.0, 12_200.0),
                (cx - 750.0, 12_200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        c_tag = circ.custom_tag or s.circuit_id
        msp.add_text(
            f"{c_tag} ({circ.phase.value})",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 220.0},
        ).set_placement((cx - 620.0, 11_750.0))
        msp.add_text(
            f"{circ.breaker_in_a}A {circ.breaker_curve.value}",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
        ).set_placement((cx - 620.0, 11_200.0))
        # Feeder wire to load
        msp.add_line((cx, 10_800.0), (cx, 6_200.0), dxfattribs={"layer": "E-SLD-WIRE"})
        # Cable & status annotations
        msp.add_text(
            f"{circ.cable_mm2:g}/{circ.cpc_mm2:g}mm2 L={s.length_m:.0f}m",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
        ).set_placement((cx - 820.0, 8_600.0))
        msp.add_text(
            f"Ib={s.design_current_ib_a:.1f}A dV={circ.voltage_drop_pct:.1f}%",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
        ).set_placement((cx - 820.0, 7_900.0))
        # Full circuit description, word-wrapped onto stacked TEXT lines (never truncated)
        for li, d_ln in enumerate(wrap_text_chars(s.description, 16)):
            msp.add_text(
                d_ln,
                dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
            ).set_placement((cx - 820.0, 5_500.0 - li * 250.0))

    _add_sld_paper_space_sheet(doc, result, sheet_w=sheet_w, sheet_h=sheet_h)
    return doc


def _add_sld_paper_space_sheet(
    doc: Drawing,
    result: ElectricalDesignResult,
    *,
    sheet_w: float,
    sheet_h: float,
) -> None:
    """Create a print-ready ISO A3/A2/A1 Paper-Space layout tab for single_line_diagram.dxf."""
    from cyelec.render.paper import (
        ISO_MARGIN_BOTTOM_MM,
        ISO_MARGIN_LEFT_MM,
        ISO_MARGIN_RIGHT_MM,
        ISO_MARGIN_TOP_MM,
        select_schematic_paper,
    )

    paper = select_schematic_paper(
        preferred_paper=result.paper_size,
        circuit_count=len(result.circuits),
        board_count=max(1, len(result.din_rail_boards)),
        sheet_kind="sld",
    )
    paper_w, paper_h = paper.width_mm, paper.height_mm
    tab_name = f"EAC-SLD-{paper.code}"

    if tab_name in doc.layouts:
        doc.layouts.delete(tab_name)
    psp = doc.layouts.new(tab_name)
    psp.page_setup(
        size=(paper_w, paper_h),
        margins=(ISO_MARGIN_TOP_MM, ISO_MARGIN_RIGHT_MM, ISO_MARGIN_BOTTOM_MM, ISO_MARGIN_LEFT_MM),
        units="mm",
    )

    ix0, iy0 = ISO_MARGIN_LEFT_MM, ISO_MARGIN_BOTTOM_MM
    ix1, iy1 = paper_w - ISO_MARGIN_RIGHT_MM, paper_h - ISO_MARGIN_TOP_MM
    psp.add_lwpolyline(
        [(0.0, 0.0), (paper_w, 0.0), (paper_w, paper_h), (0.0, paper_h)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )
    psp.add_lwpolyline(
        [(ix0, iy0), (ix1, iy0), (ix1, iy1), (ix0, iy1)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )

    eac = result.eac_compliance
    br = result.branding
    firm = br.firm_name if br and br.firm_name else "ETEK LICENSED PRACTICE"
    eng = br.engineer_name if br and br.engineer_name else "ETEK REVIEW PENDING"
    reg = br.etek_reg_no if br and br.etek_reg_no else "ETEK-E"
    # Full-length title-block rows word-wrapped to the paper width; strip grows to fit.
    avail_mm = (ix1 - ix0) - 10.0
    tb_rows: list[tuple[str, float]] = [
        (f"SINGLE-LINE DIAGRAM ({tab_name}) — {result.building.project_name}", 3.4),
        (
            f"SUPPLY: {eac.recommended_supply_tier} | "
            f"EARTH: {result.earthing_system.value} ({result.ze_or_ra_ohm:.1f} OHM) | "
            f"FIRM: {firm} | ENG: {eng} ({reg}) | DWG E-201",
            2.4,
        ),
        (f"ETEK SIGN-OFF REQUIRED | SHA256: {result.provenance.input_sha256[:20]}", 2.1),
    ]
    tb_lines: list[tuple[str, float]] = [
        (ln, h)
        for txt, h in tb_rows
        for ln in wrap_text_chars(txt, max(20, int(avail_mm / (h * 0.62))))
    ]
    tb_h = max(26.0, 4.0 + sum(h * 1.75 for _, h in tb_lines) + 2.0)
    psp.add_line((ix0, iy0 + tb_h), (ix1, iy0 + tb_h), dxfattribs={"layer": "E-SLD-TITLE"})
    ty_mm = iy0 + tb_h - 2.0
    for ln, h in tb_lines:
        ty_mm -= h * 1.75  # top-down baselines with 0.75*h leading
        psp.add_text(ln, dxfattribs={"layer": "E-SLD-TEXT", "height": h}).set_placement(
            (ix0 + 5.0, ty_mm)
        )

    vp_w = (ix1 - ix0) - 8.0
    vp_h = (iy1 - (iy0 + tb_h)) - 8.0
    vp_cx = (ix0 + ix1) / 2.0
    vp_cy = (iy0 + tb_h) + 4.0 + (vp_h / 2.0)
    # Fit full SLD width & height comfortably inside the paper-space viewport
    vh_for_h = sheet_h * 1.06
    vh_for_w = (sheet_w * 1.06) * (vp_h / max(1.0, vp_w))
    psp.add_viewport(
        center=(vp_cx, vp_cy),
        size=(vp_w, vp_h),
        view_center_point=(sheet_w / 2.0, sheet_h / 2.0),
        view_height=max(vh_for_h, vh_for_w),
        dxfattribs={"layer": "E-SLD-TITLE"},
    )


def export_sld_deliverables(
    result: ElectricalDesignResult,
    out_svg: Path,
    out_dxf: Path,
) -> tuple[Path, Path]:
    """Write deterministic Single-Line Diagram SVG and R2018 DXF deliverables."""
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_dxf.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(render_sld_svg(result), encoding="utf-8")
    doc = render_sld_dxf(result)
    doc.saveas(str(out_dxf))
    return out_svg, out_dxf
