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


def _render_scale_bar_and_north(
    ctx: _FloorplanCanvas,
    *,
    bx: float,
    by: float,
    bw: float,
    bh: float,
) -> None:
    """Render exact true-scale metric graphic scale bar + North arrow inside right sidebar."""
    parts = ctx.parts
    lang = ctx.result.design.report_language
    is_el = lang == ReportLanguage.EL
    denom = max(1, ctx.scale_denom)
    px_per_m = (1000.0 * 3.0) / float(denom)

    parts.append(
        f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
        'rx="3" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.0" />'
    )

    # Choose clean graphic bar length that fits comfortably left of the North arrow
    max_bar_px = bw - 62.0
    bar_specs: tuple[tuple[int, tuple[int, ...], int], ...] = (
        (2, (0, 1, 2), 4),
        (5, (0, 1, 2, 5), 5),
        (10, (0, 2, 5, 10), 5),
        (20, (0, 5, 10, 20), 4),
    )
    chosen_m = 2
    chosen_ticks: tuple[int, ...] = (0, 1, 2)
    n_segs = 4
    for total_m, ticks, segs in bar_specs:
        if total_m * px_per_m <= max_bar_px:
            chosen_m, chosen_ticks, n_segs = total_m, ticks, segs
    bar_w = chosen_m * px_per_m
    if bar_w > max_bar_px and max_bar_px > 24.0:
        # Extreme fallback scale (>1:500)
        chosen_m = max(1, int(max_bar_px / px_per_m))
        chosen_ticks = (0, chosen_m)
        n_segs = 2
        bar_w = chosen_m * px_per_m

    sb_x0 = bx + 10.0
    sb_y0 = by + 23.0
    scale_hdr = (
        f"ΚΛΙΜΑΚΑ 1:{denom} ({ctx.paper_code})"
        if is_el
        else f"METRIC SCALE 1:{denom} ({ctx.paper_code})"
    )
    parts.append(
        f'  <text x="{sb_x0:.1f}" y="{by + 14.0:.1f}" class="tb-hdr">{_esc(scale_hdr)}</text>'
    )
    seg_w = bar_w / float(n_segs)
    for si in range(n_segs):
        fill = "#1b365d" if si % 2 == 0 else "#ffffff"
        parts.append(
            f'  <rect x="{sb_x0 + si * seg_w:.2f}" y="{sb_y0:.1f}" '
            f'width="{seg_w:.2f}" height="6.0" fill="{fill}" stroke="#1b365d" stroke-width="0.8" />'
        )
    for m_tick in chosen_ticks:
        tx = sb_x0 + m_tick * px_per_m
        parts.append(
            f'  <line x1="{tx:.2f}" y1="{sb_y0:.1f}" x2="{tx:.2f}" y2="{sb_y0 + 9.0:.1f}" '
            'stroke="#1b365d" stroke-width="0.8" />'
        )
        lbl = f"{m_tick}m"
        anchor = "start" if m_tick == 0 else ("end" if m_tick == chosen_m else "middle")
        parts.append(
            f'  <text x="{tx:.2f}" y="{sb_y0 + 18.0:.1f}" text-anchor="{anchor}" '
            f'class="tb-xs">{lbl}</text>'
        )

    # Crisp North Arrow on the right side of the scale box
    nx = bx + bw - 26.0
    ny = by + bh * 0.56
    parts.extend(
        [
            (
                f'  <circle cx="{nx:.1f}" cy="{ny:.1f}" r="13.5" '
                'fill="#ffffff" stroke="#1b365d" stroke-width="1.1" />'
            ),
            (
                f'  <polygon points="{nx:.1f},{ny - 10.5:.1f} {nx - 5.2:.1f},{ny + 7.5:.1f} '
                f'{nx:.1f},{ny + 3.2:.1f} {nx + 5.2:.1f},{ny + 7.5:.1f}" fill="#1b365d" />'
            ),
            (
                f'  <text x="{nx:.1f}" y="{ny - 15.5:.1f}" text-anchor="middle" '
                f'class="tb-hdr">{"Β" if is_el else "N"}</text>'
            ),
        ]
    )


def _render_iso_title_block(
    ctx: _FloorplanCanvas,
    *,
    tx: float,
    frame_y1: float,
    tw: float,
) -> float:
    """Render BS EN ISO 7200 / Cyprus ETEK-EAC bottom-right drawing title block; returns height."""
    from cyelec.render.i18n import localize_project_name
    from cyelec.render.text_fit import fit_text_lines

    design = ctx.result.design
    eac = design.eac_compliance
    lang = design.report_language
    is_el = lang == ReportLanguage.EL
    br = design.branding
    parts = ctx.parts

    proj_name = localize_project_name(design.building.project_name, lang)
    prof_lbl = (
        (
            "BS 7671 18η Έκδ. A2"
            if "18th" in eac.eac_profile.value
            else "BS 7671 17η Έκδ. (Κ.Δ.Π. 168/2017)"
        )
        if is_el
        else (
            "BS 7671 18th Ed. A2"
            if "18th" in eac.eac_profile.value
            else "BS 7671 17th Ed. (KDP 168/2017)"
        )
    )
    firm = (
        br.firm_name
        if br and br.firm_name
        else ("Γραφείο Μελετών ΕΤΕΚ" if is_el else "ETEK Licensed Practice")
    )
    eng = (
        br.engineer_name
        if br and br.engineer_name
        else ("Υπό Έγκριση ΕΤΕΚ" if is_el else "ETEK Review Pending")
    )
    reg = br.etek_reg_no if br and br.etek_reg_no else "ETEK-E"

    supply_val = (
        f"{eac.recommended_supply_tier} · {design.earthing_system.value} "
        f"({design.ze_or_ra_ohm:.0f} Ω)"
    )
    raw_rows: list[tuple[str, str, float, int]] = [
        ("ΕΡΓΟ" if is_el else "PROJECT", proj_name, 30.0, 2),
        ("ΠΑΡΟΧΗ & ΓΕΙΩΣΗ" if is_el else "SUPPLY & EARTHING", supply_val, 24.0, 1),
        ("ΚΑΝΟΝΙΣΜΟΣ" if is_el else "STANDARD", prof_lbl, 23.0, 1),
        ("ΜΕΛΕΤΗΤΙΚΟ ΓΡΑΦΕΙΟ" if is_el else "ENGINEERING FIRM", firm, 23.0, 2),
        ("ΜΗΧΑΝΙΚΟΣ / ΕΤΕΚ" if is_el else "ENGINEER / ETEK REG.", f"{eng} ({reg})", 23.0, 2),
    ]
    fitted_rows: list[tuple[str, list[str], float, float, float]] = []
    for lbl, val, min_rh, max_ln in raw_rows:
        v_lines, v_fs = fit_text_lines(
            val, tw - 14.0, 7.4, max_lines=max_ln, min_font_px=5.8, bold=True
        )
        v_lh = round(v_fs * 1.45, 1)
        needed_rh = 18.5 + (len(v_lines) - 1) * v_lh + 5.5
        rh = max(min_rh, needed_rh)
        fitted_rows.append((lbl, v_lines, v_fs, v_lh, rh))

    hdr_h = 21.0
    bottom_h = 39.0
    th = hdr_h + sum(r[4] for r in fitted_rows) + bottom_h
    ty = frame_y1 - th

    parts.extend(
        [
            (
                f'  <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{th:.1f}" '
                'fill="#ffffff" stroke="#1b365d" stroke-width="1.4" />'
            ),
            (
                f'  <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{hdr_h:.1f}" '
                'fill="#1b365d" />'
            ),
        ]
    )

    hdr_txt = (
        f"{ctx.dwg_no} · ISO {ctx.paper_code} ({ctx.paper_w_mm:.0f}×{ctx.paper_h_mm:.0f}mm) · "
        f"1:{ctx.scale_denom}"
    )
    hdr_lines, hdr_fs = fit_text_lines(
        hdr_txt, tw - 12.0, 8.2, max_lines=1, min_font_px=6.5, bold=True
    )
    parts.append(
        f'  <text x="{tx + 6.0:.1f}" y="{ty + 14.0:.1f}" class="tb-whdr" '
        f'style="font-size:{hdr_fs:.1f}px;">{_esc(hdr_lines[0])}</text>'
    )

    cy = ty + hdr_h
    for lbl, v_lines, v_fs, v_lh, rh in fitted_rows:
        parts.append(
            f'  <line x1="{tx:.1f}" y1="{cy + rh:.1f}" x2="{tx + tw:.1f}" y2="{cy + rh:.1f}" '
            'stroke="#cbd5e1" stroke-width="0.8" />'
        )
        parts.append(
            f'  <text x="{tx + 6.0:.1f}" y="{cy + 9.0:.1f}" class="tb-lbl">{_esc(lbl)}</text>'
        )
        for li, vln in enumerate(v_lines):
            parts.append(
                f'  <text x="{tx + 6.0:.1f}" y="{cy + 18.5 + li * v_lh:.1f}" class="tb-val" '
                f'style="font-size:{v_fs:.1f}px;">{_esc(vln)}</text>'
            )
        cy += rh

    # Bottom row: SHA/Date (left) + ETEK Stamp/Signature (right)
    mid_x = tx + tw * 0.48
    parts.append(
        f'  <line x1="{mid_x:.1f}" y1="{cy:.1f}" x2="{mid_x:.1f}" y2="{ty + th:.1f}" '
        'stroke="#cbd5e1" stroke-width="0.8" />'
    )
    parts.append(
        f'  <text x="{tx + 6.0:.1f}" y="{cy + 9.5:.1f}" class="tb-lbl">'
        f"{'ΚΩΔ. ΕΛΕΓΧΟΥ / ΗΜΕΡ.' if is_el else 'REV / SHA-256'}</text>"
    )
    parts.append(
        f'  <text x="{tx + 6.0:.1f}" y="{cy + 20.0:.1f}" class="tb-xs">'
        f"{design.provenance.input_sha256[:12]}</text>"
    )
    parts.append(
        f'  <text x="{tx + 6.0:.1f}" y="{cy + 31.5:.1f}" class="tb-xs">'
        f"{design.provenance.timestamp_utc[:10]}</text>"
    )
    sign_lbl = "ΣΦΡΑΓΙΔΑ & ΥΠΟΓΡΑΦΗ ΕΤΕΚ" if is_el else "ETEK SIGN-OFF & STAMP"
    parts.append(
        f'  <text x="{mid_x + 6.0:.1f}" y="{cy + 9.5:.1f}" class="tb-lbl">{_esc(sign_lbl)}</text>'
    )
    return th


def _render_legend_sidebar(ctx: _FloorplanCanvas) -> None:
    """Render Layer 9: ISO 5457 right sidebar (legend, heights, scale bar & title block)."""
    eac = ctx.result.design.eac_compliance
    lang = ctx.result.design.report_language
    discipline = ctx.discipline
    show_lux_heatmap = ctx.show_lux_heatmap
    parts = ctx.parts

    s_leg = len(parts)
    sx0 = ctx.sidebar_x0
    sw = ctx.frame_x1 - sx0
    lx = sx0 + 8.0
    box_w = sw - 16.0
    ly = ctx.header_bottom_y + 8.0

    # Vertical ISO sidebar separator inside the frame
    parts.append(
        f'  <line x1="{sx0:.1f}" y1="{ctx.header_bottom_y:.1f}" '
        f'x2="{sx0:.1f}" y2="{ctx.frame_y1:.1f}" '
        'stroke="#1b365d" stroke-width="1.2" />'
    )

    leg_hdr, legend_items, mh_hdr, mh_lines, lux_hdr = _floorplan_legend_content(
        discipline, eac.bathroom_socket_exclusion_m, lang
    )
    row_h = 16.0
    leg_h = 26.0 + len(legend_items) * row_h + 6.0
    parts.extend(
        [
            (
                f'  <rect x="{lx:.1f}" y="{ly:.1f}" width="{box_w:.1f}" height="{leg_h:.1f}" '
                'rx="3" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.0" />'
            ),
            (f'  <text x="{lx + 9:.1f}" y="{ly + 16:.1f}" class="leg-hdr">{_esc(leg_hdr)}</text>'),
        ]
    )
    for idx, (color, label) in enumerate(legend_items):
        iy = ly + 31.0 + idx * row_h
        if color == "#c53030":
            sx, sy, sw_i, sh_i = lx + 9.0, iy - 7.5, 10.5, 8.5
            parts.append(
                f'  <rect x="{sx:.1f}" y="{sy:.1f}" width="{sw_i:.1f}" height="{sh_i:.1f}" '
                'fill="#ffffff" stroke="#c53030" stroke-width="0.9" />'
            )
            parts.append(
                f'  <polygon points="{sx:.1f},{sy + sh_i:.1f} '
                f'{sx + sw_i:.1f},{sy:.1f} {sx + sw_i:.1f},{sy + sh_i:.1f}" '
                'fill="#c53030" />'
            )
        else:
            parts.append(
                f'  <rect x="{lx + 9:.1f}" y="{iy - 7.5:.1f}" width="10.5" height="8.5" '
                f'fill="{color}" stroke="#475569" stroke-width="0.8" />'
            )
        parts.append(f'  <text x="{lx + 24:.1f}" y="{iy:.1f}" class="leg-txt">{_esc(label)}</text>')

    my = ly + leg_h + 9.0
    mh_h = 22.0 + len(mh_lines) * 14.5 + 4.0
    parts.append(
        f'  <rect x="{lx:.1f}" y="{my:.1f}" width="{box_w:.1f}" height="{mh_h:.1f}" '
        'rx="3" fill="#fffbeb" stroke="#f59e0b" stroke-width="1.0" />'
    )
    parts.append(
        f'  <text x="{lx + 9:.1f}" y="{my + 15:.1f}" class="leg-hdr">{_esc(mh_hdr)}</text>'
    )
    for idx, mline in enumerate(mh_lines):
        parts.append(
            f'  <text x="{lx + 9:.1f}" y="{my + 29.5 + idx * 14.5:.1f}" class="leg-txt">'
            f"{_esc(mline)}</text>"
        )

    # Optional Lux Heatmap color scale legend bar on E-101 when heatmap active
    if show_lux_heatmap and discipline in ("lighting", "combined"):
        s_hm_leg = len(parts)
        hy = my + mh_h + 9.0
        seg_w = (box_w - 18.0) / 5.0
        parts.extend(
            [
                (
                    f'  <rect x="{lx:.1f}" y="{hy:.1f}" width="{box_w:.1f}" height="48.0" '
                    'rx="3" fill="#f8fafc" stroke="#0284c7" stroke-width="1.0" />'
                ),
                (
                    f'  <text x="{lx + 9:.1f}" y="{hy + 14.5:.1f}" class="leg-hdr">'
                    f"{_esc(lux_hdr)}</text>"
                ),
                *[
                    f'  <rect x="{lx + 9 + i * seg_w:.1f}" y="{hy + 20:.1f}" '
                    f'width="{seg_w:.1f}" height="9.0" fill="{col}" />'
                    for i, col in enumerate(("#3b82f6", "#06b6d4", "#22c55e", "#eab308", "#ef4444"))
                ],
                f'  <text x="{lx + 9:.1f}" y="{hy + 41:.1f}" class="leg-txt">50 lx</text>',
                (
                    f'  <text x="{lx + box_w * 0.5:.1f}" y="{hy + 41:.1f}" text-anchor="middle" '
                    'class="leg-txt">200 lx</text>'
                ),
                (
                    f'  <text x="{lx + box_w - 9:.1f}" y="{hy + 41:.1f}" text-anchor="end" '
                    'class="leg-txt">500+ lx</text>'
                ),
            ]
        )
        _tag_svg_lines(parts, s_hm_leg, {"data-layer": "heatmap", "data-cad-layer": "heatmap"})

    # Bottom-Right anchored ISO 7200 / Cyprus ETEK Title Block + Metric Scale Bar & North Arrow
    tb_h = _render_iso_title_block(ctx, tx=sx0, frame_y1=ctx.frame_y1, tw=sw)
    sb_h = 56.0
    sb_y = ctx.frame_y1 - tb_h - sb_h - 8.0
    _render_scale_bar_and_north(ctx, bx=lx, by=sb_y, bw=box_w, bh=sb_h)

    _tag_svg_lines(parts, s_leg, {"data-layer": "legend", "data-cad-layer": "legend"})
