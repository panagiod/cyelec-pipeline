"""Discipline-aware IEC 60617 floorplan legend sidebar renderer."""

from __future__ import annotations

from cyelec.models.electrical import ReportLanguage
from cyelec.render.floorplan.canvas import _FloorplanCanvas
from cyelec.render.floorplan.symbols import (
    SvgDiscipline,
)
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines


def _floorplan_legend_content(
    discipline: SvgDiscipline,
    bath_excl_m: float,
    lang: ReportLanguage,
) -> tuple[str, list[tuple[str, str]], str, list[str], str]:
    """Return localized (legend_hdr, legend_items, mh_hdr, mh_lines, lux_hdr)."""
    is_el = lang == ReportLanguage.EL
    if discipline == "lighting":
        leg_hdr = "ΥΠΟΜΝΗΜΑ (ΦΩΤΙΣΜΟΣ)" if is_el else "LEGEND (LIGHTING)"
        items = (
            [
                ("#c53030", "Πίνακας Διανομής (DB / MDB)"),
                ("#fefce8", "Φωτιστικό IEC ⊗ (IP20/44/65)"),
                ("#fef08a", "Κρεμαστό / Φωτ. Καθρέφτη IP44"),
                ("#fef3c7", "Εξωτερικό PIR / Κολωνάκι IP65"),
                ("#e0f2fe", "Εξαεριστήρας Λουτρού (+2.4m)"),
                ("#bbf7d0", "Διακόπτης IEC 1G/2G/2-Way"),
                ("#dcfce7", "Απομονωτής Εξαερ. 3P (+2.2m)"),
                ("#16a34a", "Φωτ. Ασφαλείας EM / EXIT (BS 5266)"),
                ("#16a34a", "Τόξο Ελέγχου Διακόπτη (a / b)"),
                ("#b7791f", "Κύκλωμα & Βέλος Προς Πίνακα"),
            ]
            if is_el
            else [
                ("#c53030", "DB / MDB Distribution Board"),
                ("#fefce8", "IEC Luminaire ⊗ (IP20/44/65)"),
                ("#fef08a", "Dining Pendant / IP44 Mirror"),
                ("#fef3c7", "IP65 Outdoor PIR / Bollard / OCC"),
                ("#e0f2fe", "Bathroom Exhaust Fan (+2.4m)"),
                ("#bbf7d0", "IEC Switch 1G1W/2G1W/1G2W"),
                ("#dcfce7", "3P Fan Isolator (+2.2m)"),
                ("#16a34a", "BS 5266 Emergency EM / EXIT"),
                ("#16a34a", "Chained Switch Arc (a / b)"),
                ("#b7791f", "Lighting Home-Run & Loops"),
            ]
        )
    elif discipline == "power":
        leg_hdr = "ΥΠΟΜΝΗΜΑ (ΙΣΧΥΣ)" if is_el else "LEGEND (POWER)"
        items = (
            [
                ("#c53030", "Πίνακας Διανομής (DB / MDB)"),
                ("#ccfbf1", "Ρευματοδότης 13A / SHV Λουτρού"),
                ("#ebf8ff", "Κλιματισμός (A/C / HP / VRV / FCU)"),
                ("#e0e7ff", "Διακόπτης Ρολών (+1.2m)"),
                ("#fce7f3", "SFCU Κουζίνας / CCU 45A / Θερμ."),
                ("#fff7ed", "Θέρμανση HTR / Λέβητας BLR / TR"),
                ("#cffafe", "Αντλίες / Αυλόπορτα / EV / Πισίνα"),
                ("#dbeafe", "Ερμάριο Μετρητή ΑΗΚ (EAC-MC)"),
                ("#dcfce7", "Φρεάτιο Γείωσης (EP)"),
                ("#0284c7", "Κύκλωμα Ισχύος & Προς Πίνακα"),
                ("#7c3aed", "Ανεξάρτητες Γραμμές Ισχύος"),
                ("#fbb6ce", f"Αποκλ. Ρευματοδ. Λουτρού ({bath_excl_m:.1f} m)"),
            ]
            if is_el
            else [
                ("#c53030", "DB / MDB Distribution Board"),
                ("#ccfbf1", "IEC Twin 13A Socket / SHV Zone 2"),
                ("#ebf8ff", "HVAC (Split A/C / HP / VRV / FCU)"),
                ("#e0e7ff", "Electric Shutter Switch (+1.2m)"),
                ("#fce7f3", "Kitchen SFCU / 45A CCU / WH DP"),
                ("#fff7ed", "Heating HTR 20A / Boiler BLR / TR"),
                ("#cffafe", "Water Pumps / Gate / EV / Pool"),
                ("#dbeafe", "EAC Meter Cabinet (EAC-MC)"),
                ("#dcfce7", "Earth Pit (EP)"),
                ("#0284c7", "Power Home-Run & Loops"),
                ("#7c3aed", "Dedicated Heavy Circuits"),
                ("#fbb6ce", f"EAC Socket Excl ({bath_excl_m:.1f} m)"),
            ]
        )
    elif discipline == "elv":
        leg_hdr = "ΥΠΟΜΝΗΜΑ (ΑΣΘΕΝΗ)" if is_el else "LEGEND (ELV)"
        items = (
            [
                ("#dbeafe", "Ερμάριο Τηλεπικοιν. 9U (Cyta)"),
                ("#eff6ff", "Έξοδος Δεδομένων 2xCat6 (+0.45m)"),
                ("#f0fdf4", "Έξοδος TV / SAT (+0.45m)"),
                ("#dcfce7", "Άνοδος Κεραίας TV/SAT Δώματος (ANT↑)"),
                ("#e0f2fe", "Wi-Fi 6 AP Οροφής (PoE)"),
                ("#eef2ff", "Θυροτηλεόραση Εξωτ. / Οθόνη"),
                ("#fef2f2", "Συναγερμός EN 50131 / PIR"),
                ("#f1f5f9", "Κάμερα CCTV IP67 PoE (+2.8m)"),
                ("#fee2e2", "Πυρανίχνευση BS 5839 (SD/HD/MCP)"),
                ("#dcfce7", "Πληκτρολόγιο KNX (Προαιρ.)"),
            ]
            if is_el
            else [
                ("#dbeafe", "9U Telecom Rack (Cyta Fiber)"),
                ("#eff6ff", "2xCat6 RJ45 Data (+0.45m)"),
                ("#f0fdf4", "TV / SAT Coax Outlet (+0.45m)"),
                ("#dcfce7", "Roof TV/SAT Antenna Riser (ANT↑)"),
                ("#e0f2fe", "Ceiling PoE Wi-Fi 6 AP"),
                ("#eef2ff", "Video Intercom Out / Monitor"),
                ("#fef2f2", "EN 50131 Alarm / Keypad / PIR"),
                ("#f1f5f9", "IP67 PoE CCTV Camera (+2.8m)"),
                ("#fee2e2", "BS 5839 Fire (SD/HD/FACP/MCP)"),
                ("#dcfce7", "KNX Smart Bus Keypad (Opt.)"),
            ]
        )
    else:
        leg_hdr = "ΥΠΟΜΝΗΜΑ (ΣΥΝΔΥΑΣΜΕΝΟ)" if is_el else "LEGEND (COMBINED)"
        items = (
            [
                ("#c53030", "Πίνακας Διανομής (DB / MDB)"),
                ("#fefce8", "Φωτιστικά IEC / EM / EXIT / OCC"),
                ("#bbf7d0", "Διακόπτες IEC / Dimmer / 3P Fan"),
                ("#ccfbf1", "Ρευματοδότες 13A / SHV (+0.45m)"),
                ("#ebf8ff", "HVAC / Ρολά / SFCU / Αντλίες"),
                ("#dbeafe", "Ερμάριο ΑΗΚ (EAC-MC) / 9U Rack"),
                ("#fee2e2", "Πυρανίχνευση BS 5839 / Συναγ./CCTV"),
                ("#dcfce7", "Φρεάτιο Γείωσης (EP) / EV / KNX"),
                ("#0284c7", "Γραμμές & Βέλη Προς Πίνακα"),
                ("#fecaca", "Ζώνες Λουτρού 0 / 1 (Τμ. 701)"),
                ("#fbb6ce", f"Αποκλ. Ρευματοδ. Λουτρού ({bath_excl_m:.1f} m)"),
            ]
            if is_el
            else [
                ("#c53030", "DB1 / MDB Distribution Board"),
                ("#fefce8", "IEC Luminaires / EM / EXIT / OCC"),
                ("#bbf7d0", "IEC Switches / Dimmers / 3P Fan"),
                ("#ccfbf1", "IEC Twin 13A / Shaver SHV"),
                ("#ebf8ff", "HVAC / Shutters / SFCU / Pumps"),
                ("#dbeafe", "EAC-MC Meter / 9U Telecom Rack"),
                ("#fee2e2", "BS 5839 Fire (SD/MCP) / Alarm"),
                ("#dcfce7", "Earth Pit (EP) / EV / KNX"),
                ("#0284c7", "Cyprus Home-Run & Loop Arcs"),
                ("#fecaca", "Sec 701 Zone 0 / Zone 1"),
                ("#fbb6ce", f"EAC Socket Excl ({bath_excl_m:.1f} m)"),
            ]
        )

    mh_hdr = "ΥΨΗ ΤΟΠΟΘΕΤΗΣΗΣ (ΑΠΟ ΔΑΠΕΔΟ)" if is_el else "MOUNTING HEIGHTS (FFL)"
    if discipline == "elv":
        mh_lines = (
            [
                "Δεδομένα RJ45 / TV: +450 (TV +1200)",
                "Κομβίο MCP / Πληκτρ.: +1400 mm",
                "PIR: +2400 | Κάμερα CCTV: +2800 mm",
                "Ανιχνευτές SD/HD & Wi-Fi: Οροφή",
                "Πίνακας FACP +1500 | 9U: +1600 mm",
            ]
            if is_el
            else [
                "Data RJ45 / TV: +450 mm (TV +1200)",
                "Fire MCP / Keypad: +1400 mm (FFL)",
                "Alarm PIR: +2400 | CCTV: +2800 mm",
                "Smoke/Heat & Wi-Fi AP: Ceiling",
                "FACP: +1500 | 9U Rack: +1600 mm",
            ]
        )
    else:
        mh_lines = (
            [
                "Ρευματοδότες: +450 (Κουζ. +1150)",
                "Διακόπτες / SHV / Ρολά: +1200 (Κρεβ. +750)",
                "Απομον. A/C & Εξαερ. 3P: +2200 mm",
                "CCU: +1150 | Θερμ. / MCP: +1200/1400",
                "Πίνακας DB: +1600 | Καθρέφτης: +2000",
            ]
            if is_el
            else [
                "Sockets: +450 mm (Kitchen +1150)",
                "Switches/SHV/Shutters: +1200 (Bed +750)",
                "A/C & 3P Fan Isol: +2200 | EXIT: +2300",
                "CCU: +1150 | WH DP: +1200 | MCP: +1400",
                "DB Top: +1600 | Mirror: +2000",
            ]
        )
    lux_hdr = "ΦΩΤΟΜΕΤΡΙΚΗ ΚΛΙΜΑΚΑ LUX (2D)" if is_el else "2D PHOTOMETRIC LUX SCALE"
    return leg_hdr, items, mh_hdr, mh_lines, lux_hdr


def _render_legend_sidebar(ctx: _FloorplanCanvas) -> None:
    """Render Layer 9: discipline symbol legend, mounting heights & photometric lux scale."""
    eac = ctx.result.design.eac_compliance
    lang = ctx.result.design.report_language
    discipline = ctx.discipline
    show_lux_heatmap = ctx.show_lux_heatmap
    pad_left = ctx.pad_left
    pad_top = ctx.pad_top
    draw_w = ctx.draw_w
    parts = ctx.parts
    # 9. Legend + Standard Mounting Heights Sidebar
    s_leg = len(parts)
    lx = pad_left + draw_w + 22.0
    ly = pad_top
    leg_hdr, legend_items, mh_hdr, mh_lines, lux_hdr = _floorplan_legend_content(
        discipline, eac.bathroom_socket_exclusion_m, lang
    )
    leg_h = 34 + len(legend_items) * 19 + 8
    parts.extend(
        [
            (
                f'  <rect x="{lx:.0f}" y="{ly:.0f}" width="222" height="{leg_h}" '
                'rx="4" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.1" />'
            ),
            (f'  <text x="{lx + 10:.0f}" y="{ly + 19:.0f}" class="leg-hdr">{_esc(leg_hdr)}</text>'),
        ]
    )
    for idx, (color, label) in enumerate(legend_items):
        iy = ly + 36 + idx * 19
        parts.append(
            f'  <rect x="{lx + 10:.0f}" y="{iy - 8:.0f}" width="11" height="9" '
            f'fill="{color}" stroke="#475569" stroke-width="0.8" />'
        )
        parts.append(f'  <text x="{lx + 26:.0f}" y="{iy:.0f}" class="leg-txt">{_esc(label)}</text>')

    my = ly + leg_h + 12
    parts.append(
        f'  <rect x="{lx:.0f}" y="{my:.0f}" width="222" height="{26 + len(mh_lines) * 16}" '
        'rx="4" fill="#fffbeb" stroke="#f59e0b" stroke-width="1.05" />'
    )
    parts.append(
        f'  <text x="{lx + 10:.0f}" y="{my + 17:.0f}" class="leg-hdr">{_esc(mh_hdr)}</text>'
    )
    for idx, mline in enumerate(mh_lines):
        parts.append(
            f'  <text x="{lx + 10:.0f}" y="{my + 33 + idx * 16:.0f}" class="leg-txt">'
            f"{_esc(mline)}</text>"
        )

    # Optional Lux Heatmap color scale legend bar on E-101 when heatmap active
    if show_lux_heatmap and discipline in ("lighting", "combined"):
        s_hm_leg = len(parts)
        hy = my + 26 + len(mh_lines) * 16 + 12
        parts.extend(
            [
                (
                    f'  <rect x="{lx:.0f}" y="{hy:.0f}" width="222" height="54" '
                    'rx="4" fill="#f8fafc" stroke="#0284c7" stroke-width="1.05" />'
                ),
                (
                    f'  <text x="{lx + 10:.0f}" y="{hy + 16:.0f}" class="leg-hdr">'
                    f"{_esc(lux_hdr)}</text>"
                ),
                *[
                    f'  <rect x="{lx + 10 + i * 40:.0f}" y="{hy + 23:.0f}" '
                    f'width="40" height="10" fill="{col}" />'
                    for i, col in enumerate(("#3b82f6", "#06b6d4", "#22c55e", "#eab308", "#ef4444"))
                ],
                f'  <text x="{lx + 10:.0f}" y="{hy + 45:.0f}" class="leg-txt">50 lx</text>',
                f'  <text x="{lx + 84:.0f}" y="{hy + 45:.0f}" class="leg-txt">200 lx</text>',
                f'  <text x="{lx + 168:.0f}" y="{hy + 45:.0f}" class="leg-txt">500+ lx</text>',
            ]
        )
        _tag_svg_lines(parts, s_hm_leg, {"data-layer": "heatmap"})
    _tag_svg_lines(parts, s_leg, {"data-layer": "legend"})
