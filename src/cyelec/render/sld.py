"""Deterministic Single-Line Diagram (SLD) renderer outputting print-ready A3 SVG and R2018 DXF."""

from __future__ import annotations

import math
from pathlib import Path

from cyelec.models.electrical import (
    CircuitCategory,
    EarthingSystem,
    ElectricalDesignResult,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.render.i18n import (
    board_display_code,
    board_display_name,
    board_title_text,
    format_branding_line,
    localize_circuit_description,
    localize_project_name,
    t,
    t_pair,
)
from cyelec.render.sld_dxf import (
    SLD_DXF_LAYERS as SLD_DXF_LAYERS,
)
from cyelec.render.sld_dxf import (
    _add_sld_paper_space_sheet as _add_sld_paper_space_sheet,
)
from cyelec.render.sld_dxf import (
    render_sld_dxf as render_sld_dxf,
)
from cyelec.render.sld_svg_parts import (
    _PHASE_HEX as _PHASE_HEX,
)
from cyelec.render.sld_svg_parts import (
    _meter_tail_spec as _meter_tail_spec,
)
from cyelec.render.sld_svg_parts import (
    _render_sld_busbar_and_submains as _render_sld_busbar_and_submains,
)
from cyelec.render.sld_svg_parts import (
    _render_sld_final_feeders as _render_sld_final_feeders,
)
from cyelec.render.sld_svg_parts import (
    _render_sld_incomer as _render_sld_incomer,
)
from cyelec.render.sld_svg_parts import (
    _render_sld_spd_block as _render_sld_spd_block,
)
from cyelec.render.sld_svg_parts import (
    _render_sld_titleblock as _render_sld_titleblock,
)
from cyelec.render.sld_svg_parts import (
    _submain_tier_depths as _submain_tier_depths,
)
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.text_fit import fit_text_lines
from cyelec.solver.eac_compliance import iec_din_incomer_rating_a
from cyelec.solver.residential_engineering import is_spd_type12_required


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
    load_box_h = math.ceil(14 + max_desc_lines * desc_lh + (3 + 8 + 16 + 8 if has_review else 11))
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
    load_box_h = math.ceil(14 + max_desc_lines * desc_lh + (3 + 8 + 16 + 8 if has_review else 11))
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
