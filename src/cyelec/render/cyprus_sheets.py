"""Cyprus consultant A3 full-colour composite sheets: E-105 Paired L+P & E-106 Roof Solar/Garden.

Aligned with real Cyprus consulting practice while strictly retaining full colour coding:
- E-105: Side-by-side ISO A3 landscape Lighting (E-101) + Power (E-102) paired plan.
- E-106: Roof Plan showing shared per-flat solar thermal panels & water tanks
  (ΗΛΙΑΚΑ ΠΛΑΙΣΙΑ & ΝΤΕΠΟΖΙΤΑ ΝΕΡΟΥ tagged P/WH/101 · P/PP/101…), RES Own Consumption
  PV array, stairwell/lift bulkhead, and optional private Roof Garden sub-DB (DB-ROOF)
  BBQ counter layout (IP65 W/P S1 sockets, L1 pergola lighting, P1/SOFT softener).
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from cyelec.models.building import BuildingType
from cyelec.models.electrical import ElectricalDesignResult, ReportLanguage
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.i18n import (
    format_branding_line,
    localize_project_name,
    t_pair,
)
from cyelec.render.pdf_export import export_svg_pages_to_pdf, export_svg_sheet_to_pdf
from cyelec.render.sld import render_board_sld_svg
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.text_fit import fit_text_lines
from cyelec.solver.cyprus_tags import build_circuit_tag_map

_SVG_TAG_RE = re.compile(r"<svg\b([^>]*)>(.*)</svg>", re.DOTALL)
_STYLE_TAG_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.DOTALL)
_VIEWBOX_RE = re.compile(r'viewBox="([^"]+)"')
_ATTR_NUM_RE = {
    k: re.compile(rf'{k}="([^"]+)"')
    for k in ("data-plan-x0", "data-plan-y0", "data-plan-w", "data-plan-h")
}
_ID_ATTR_RE = re.compile(r'\bid="([^"]+)"')
_URL_REF_RE = re.compile(r"url\(#([^)]+)\)")
_HREF_REF_RE = re.compile(r'(href|xlink:href)="#([^"]+)"')
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def safe_board_slug(board_id: str) -> str:
    """Return filesystem-safe board identifier (e.g. `DB-ROOF` -> `DB-ROOF`)."""
    cleaned = _SAFE_SLUG_RE.sub("_", board_id.strip()).strip("_")
    return cleaned or "DB"


def _extract_plan_viewbox(attrs: str) -> str:
    """Return tight architectural plan viewBox from `data-plan-*` attributes when present."""
    vals: list[float] = []
    for k in ("data-plan-x0", "data-plan-y0", "data-plan-w", "data-plan-h"):
        m = _ATTR_NUM_RE[k].search(attrs)
        if m is None:
            vb_m = _VIEWBOX_RE.search(attrs)
            return vb_m.group(1) if vb_m else "0 0 1260 891"
        vals.append(float(m.group(1)))
    px0, py0, pw, ph = vals
    pad = 22.0
    return (
        f"{max(0.0, px0 - pad):.1f} {max(0.0, py0 - pad):.1f} "
        f"{pw + pad * 2:.1f} {ph + pad * 2:.1f}"
    )


def _embed_svg_panel(
    raw_svg: str,
    *,
    prefix: str,
    x: float,
    y: float,
    width: float,
    height: float,
) -> tuple[str, str]:
    """Return `(extracted_css, nested_svg)` with scoped IDs and tight architectural viewBox."""
    m = _SVG_TAG_RE.search(raw_svg)
    if m is None:
        return "", ""
    attrs, inner = m.group(1), m.group(2)
    viewbox = _extract_plan_viewbox(attrs)

    css_chunks: list[str] = []

    def _grab_style(sm: re.Match[str]) -> str:
        css_chunks.append(sm.group(1))
        return ""

    inner = _STYLE_TAG_RE.sub(_grab_style, inner)
    # Drop clipped-out outer sheet chrome (legend sidebar, header title & ISO note)
    # so WeasyPrint does not lay out invisible Pango text runs inside E-105 PDF export.
    inner = "\n".join(
        ln
        for ln in inner.splitlines()
        if 'data-layer="legend"' not in ln
        and 'class="fp-title"' not in ln
        and 'class="fp-sub"' not in ln
        and 'class="iso-note"' not in ln
    )

    # Namespace all element IDs and references so side-by-side clipPaths/markers never collide
    inner = _ID_ATTR_RE.sub(lambda mm: f'id="{prefix}{mm.group(1)}"', inner)
    inner = _URL_REF_RE.sub(lambda mm: f"url(#{prefix}{mm.group(1)})", inner)
    inner = _HREF_REF_RE.sub(lambda mm: f'{mm.group(1)}="#{prefix}{mm.group(2)}"', inner)

    vb_parts = viewbox.split()
    if len(vb_parts) == 4:
        clip_id = f"{prefix}plan-clip"
        inner_wrapped = (
            f'    <defs><clipPath id="{clip_id}">'
            f'<rect x="{vb_parts[0]}" y="{vb_parts[1]}" '
            f'width="{vb_parts[2]}" height="{vb_parts[3]}" />'
            "</clipPath></defs>\n"
            f'    <g clip-path="url(#{clip_id})">\n{inner}\n    </g>'
        )
    else:
        inner_wrapped = inner

    nested = (
        f'  <svg class="cy-plan" x="{x:.1f}" y="{y:.1f}" '
        f'width="{width:.1f}" height="{height:.1f}" '
        f'viewBox="{_esc(viewbox)}" preserveAspectRatio="xMidYMid meet" '
        'overflow="hidden">\n'
        f"{inner_wrapped}\n"
        "  </svg>"
    )
    return "\n".join(css_chunks), nested


def render_paired_lighting_power_svg(
    result: Phase2DesignResult,
    *,
    floor: str | None = None,
    lighting_svg: str | None = None,
    power_svg: str | None = None,
) -> str:
    """Render full-colour ISO A3 landscape side-by-side Lighting (E-101) & Power (E-102) sheet."""
    design = result.design
    lang = design.report_language
    eac = design.eac_compliance
    is_el = lang == ReportLanguage.EL
    proj = localize_project_name(design.building.project_name, lang)
    branding_line = format_branding_line(design.branding)

    l_svg = (
        lighting_svg
        if lighting_svg is not None
        else render_floorplan_svg(result, discipline="lighting", floor=floor)
    )
    p_svg = (
        power_svg
        if power_svg is not None
        else render_floorplan_svg(result, discipline="power", floor=floor)
    )

    w, h = 1587, 1122
    flr_sfx = f" ({floor})" if floor else ""
    sheet_title = t_pair(
        f"E-105 PAIRED LIGHTING & POWER PLAN{flr_sfx} — {proj}",
        f"E-105 ΣΥΝΔΥΑΣΜΕΝΟ ΣΧΕΔΙΟ ΦΩΤΙΣΜΟΥ & ΙΣΧΥΟΣ{flr_sfx} — {proj}",
        lang,
    )
    t_lines, t_fs = fit_text_lines(
        sheet_title, 1180.0, 15.0, max_lines=1, min_font_px=10.5, bold=True
    )
    tag_lbl_en = "Cyprus L/S/P" if design.circuit_tag_style == "cyprus_lsp" else "Sequential"
    tag_lbl_el = "Κύπρου L/S/P" if design.circuit_tag_style == "cyprus_lsp" else "Αύξουσα"
    sub_txt = t_pair(
        f"Standard: {eac.eac_profile.value} | Supply: {eac.recommended_supply_tier} | "
        f"Earthing: {design.earthing_system.value} ({design.ze_or_ra_ohm:.1f} Ω) | "
        f"Tagging: {tag_lbl_en}",
        f"Πρότυπο: {eac.eac_profile.value} | Παροχή: {eac.recommended_supply_tier} | "
        f"Γείωση: {design.earthing_system.value} ({design.ze_or_ra_ohm:.1f} Ω) | "
        f"Σήμανση: {tag_lbl_el}",
        lang,
    )
    if branding_line:
        sub_txt = f"{sub_txt} | {branding_line}"
    s_lines, s_fs = fit_text_lines(sub_txt, 1460.0, 9.6, max_lines=1, min_font_px=7.8)

    left_lbl = (
        f"E-101 · ΚΑΤΟΨΗ ΦΩΤΙΣΜΟΥ{flr_sfx}" if is_el else f"E-101 · LIGHTING LAYOUT{flr_sfx}"
    )
    right_lbl = f"E-102 · ΚΑΤΟΨΗ ΙΣΧΥΟΣ{flr_sfx}" if is_el else f"E-102 · POWER LAYOUT{flr_sfx}"
    left_hint = t_pair(
        "Circuits: L1..Ln · IEC ⊗ · (a/b) Switch Arcs",
        "Κυκλώματα: L1..Ln · IEC ⊗ · Τόξα (a/b)",
        lang,
    )
    right_hint = t_pair(
        "Circuits: S1..Sn · P1/.. · DP Grid Arcs",
        "Κυκλώματα: S1..Sn · P1/.. · Τόξα Κουζίνας",
        lang,
    )
    pair_sub = t_pair(
        "Lighting & Power Paired A3 (Full Colour)",
        "Διπλή Κάτοψη Φωτισμού & Ισχύος A3 (Έγχρωμη)",
        lang,
    )
    site_note = t_pair(
        "Verify cable routes on site. See E-201 SLD.",
        "Επιβεβαιώστε οδεύσεις επί τόπου. Βλ. E-201.",
        lang,
    )

    panel_y, panel_h, panel_w = 104.0, 918.0, 755.0
    left_x, right_x = 28.0, 804.0
    tb_y, tb_h = 1034.0, 66.0

    firm = (
        design.branding.firm_name
        if (design.branding and design.branding.firm_name)
        else t_pair("CyElec Consulting Studio", "Γραφείο Μελετών CyElec", lang)
    )
    eng = (
        design.branding.engineer_name
        if (design.branding and design.branding.engineer_name)
        else t_pair("ETEK Registered Electrical Engineer", "Εγγ. Ηλεκτρολόγος Μηχανικός ΕΤΕΚ", lang)
    )
    drw_no = f"E-105-{floor}" if floor else "E-105"

    l_css, l_nested = _embed_svg_panel(
        l_svg,
        prefix="lp-l-",
        x=left_x + 2,
        y=panel_y + 2,
        width=panel_w - 4,
        height=panel_h - 4,
    )
    _, p_nested = _embed_svg_panel(
        p_svg,
        prefix="lp-r-",
        x=right_x + 2,
        y=panel_y + 2,
        width=panel_w - 4,
        height=panel_h - 4,
    )

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" class="cy-e105" '
            f'viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
        ),
        "  <style>",
        (
            "    .cy-e105 > text, .cy-e105 > g.e105-chrome text "
            '{ font-family: "Noto Sans", "DejaVu Sans", Arial, sans-serif; }'
        ),
        l_css,
        "  </style>",
        f'  <rect x="0" y="0" width="{w}" height="{h}" fill="#ffffff" />',
        f'  <rect x="14" y="14" width="{w - 28}" height="{h - 28}" '
        'fill="none" stroke="#1b365d" stroke-width="2.2" />',
        '  <g class="e105-chrome">',
        f'    <rect x="15" y="15" width="{w - 30}" height="56" fill="#f8fafc" />',
        (
            f'    <line x1="15" y1="71" x2="{w - 15}" y2="71" '
            'stroke="#1b365d" stroke-width="1.5" />'
        ),
        (
            f'    <text x="30" y="40" font-size="{t_fs}" font-weight="700" '
            f'fill="#1b365d">{_esc(t_lines[0])}</text>'
        ),
        (
            f'    <text x="30" y="58" font-size="{s_fs}" fill="#475569">'
            f"{_esc(s_lines[0])}</text>"
        ),
        '    <rect x="1400" y="25" width="156" height="36" rx="4" fill="#1b365d" />',
        (
            '    <text x="1478" y="42" text-anchor="middle" font-size="11.5" '
            f'font-weight="700" fill="#ffffff">{_esc(drw_no)} · ISO A3</text>'
        ),
        (
            '    <text x="1478" y="55" text-anchor="middle" font-size="8.2" fill="#cbd5e1">'
            f"{_esc(t_pair('SIDE-BY-SIDE PAIR', 'ΔΙΠΛΗ ΠΡΟΒΟΛΗ', lang))}</text>"
        ),
        # Panel banner headers (colour-coded: warm amber Lighting, sky blue Power)
        (
            f'    <rect x="{left_x:.1f}" y="79" width="{panel_w:.1f}" height="24" rx="3" '
            'fill="#fef3c7" stroke="#b45309" stroke-width="1.2" />'
        ),
        (
            f'    <text x="{left_x + 14:.1f}" y="95" font-size="10.5" font-weight="700" '
            f'fill="#92400e">{_esc(left_lbl)}</text>'
        ),
        (
            f'    <text x="{left_x + panel_w - 12:.1f}" y="95" text-anchor="end" '
            f'font-size="8.5" fill="#92400e">{_esc(left_hint)}</text>'
        ),
        (
            f'    <rect x="{right_x:.1f}" y="79" width="{panel_w:.1f}" height="24" rx="3" '
            'fill="#e0f2fe" stroke="#0369a1" stroke-width="1.2" />'
        ),
        (
            f'    <text x="{right_x + 14:.1f}" y="95" font-size="10.5" font-weight="700" '
            f'fill="#0c4a6e">{_esc(right_lbl)}</text>'
        ),
        (
            f'    <text x="{right_x + panel_w - 12:.1f}" y="95" text-anchor="end" '
            f'font-size="8.5" fill="#0c4a6e">{_esc(right_hint)}</text>'
        ),
        (
            f'    <rect x="{left_x:.1f}" y="{panel_y:.1f}" width="{panel_w:.1f}" '
            f'height="{panel_h:.1f}" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.2" />'
        ),
        (
            f'    <rect x="{right_x:.1f}" y="{panel_y:.1f}" width="{panel_w:.1f}" '
            f'height="{panel_h:.1f}" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.2" />'
        ),
        (
            '    <line x1="793.5" y1="79" x2="793.5" y2="1024" '
            'stroke="#94a3b8" stroke-width="1.0" stroke-dasharray="6,4" />'
        ),
        "  </g>",
        l_nested,
        p_nested,
        '  <g class="e105-chrome">',
        (
            f'    <rect x="28" y="{tb_y:.1f}" width="{w - 56}" height="{tb_h:.1f}" '
            'fill="#f8fafc" stroke="#1b365d" stroke-width="1.5" />'
        ),
        *[
            f'    <line x1="{vx}" y1="{tb_y:.1f}" x2="{vx}" y2="{tb_y + tb_h:.1f}" '
            'stroke="#1b365d" stroke-width="1.1" />'
            for vx in (460, 940, 1280)
        ],
        (
            f'    <text x="42" y="{tb_y + 20:.1f}" font-size="8.0" font-weight="700" '
            'fill="#64748b">'
            f"{_esc(t_pair('CONSULTING PRACTICE', 'ΜΕΛΕΤΗΤΙΚΟ ΓΡΑΦΕΙΟ', lang))}</text>"
        ),
        (
            f'    <text x="42" y="{tb_y + 38:.1f}" font-size="11.0" font-weight="700" '
            f'fill="#1b365d">{_esc(firm[:44])}</text>'
        ),
        (
            f'    <text x="42" y="{tb_y + 54:.1f}" font-size="8.6" fill="#334155">'
            f"{_esc(eng[:52])}</text>"
        ),
        (
            f'    <text x="474" y="{tb_y + 20:.1f}" font-size="8.0" font-weight="700" '
            'fill="#64748b">'
            f"{_esc(t_pair('PROJECT / DRAWING TITLE', 'ΕΡΓΟ / ΤΙΤΛΟΣ ΣΧΕΔΙΟΥ', lang))}</text>"
        ),
        (
            f'    <text x="474" y="{tb_y + 38:.1f}" font-size="10.8" font-weight="700" '
            f'fill="#0f172a">{_esc(proj[:50])}</text>'
        ),
        (
            f'    <text x="474" y="{tb_y + 54:.1f}" font-size="8.6" fill="#334155">'
            f"{_esc(pair_sub)}</text>"
        ),
        (
            f'    <text x="954" y="{tb_y + 20:.1f}" font-size="8.0" font-weight="700" '
            'fill="#64748b">'
            f"{_esc(t_pair('COMPLIANCE & NOTES', 'ΚΑΝΟΝΙΣΜΟΙ & ΣΗΜΕΙΩΣΕΙΣ', lang))}</text>"
        ),
        (
            f'    <text x="954" y="{tb_y + 37:.1f}" font-size="8.6" fill="#1e293b">'
            "BS 7671 · EAC Cyprus (Κ.Δ.Π. 168/2017)</text>"
        ),
        (
            f'    <text x="954" y="{tb_y + 53:.1f}" font-size="8.2" fill="#475569">'
            f"{_esc(site_note)}</text>"
        ),
        (
            f'    <text x="1296" y="{tb_y + 20:.1f}" font-size="8.0" font-weight="700" '
            'fill="#64748b">'
            f"{_esc(t_pair('SHEET / PAPER / REV', 'ΣΧΕΔΙΟ / ΧΑΡΤΙ / ΑΝΑΘ.', lang))}</text>"
        ),
        (
            f'    <text x="1296" y="{tb_y + 41:.1f}" font-size="14.0" font-weight="700" '
            f'fill="#1b365d">{_esc(drw_no)}</text>'
        ),
        (
            f'    <text x="1420" y="{tb_y + 39:.1f}" font-size="9.2" font-weight="600" '
            'fill="#334155">A3 (420×297)</text>'
        ),
        (
            f'    <text x="1296" y="{tb_y + 55:.1f}" font-size="8.0" fill="#475569">'
            "REV 0 · FOR ETEK SIGN-OFF</text>"
        ),
        "  </g>",
        "</svg>",
    ]
    return "\n".join(parts)


def should_render_roof_solar_sheet(result: Phase2DesignResult) -> bool:
    """Return True when the building warrants an E-106 Roof Solar Tanks / Roof Garden sheet."""
    b = result.design.building
    brief = result.design.residential_brief
    return (
        b.building_type == BuildingType.APARTMENT_BLOCK
        or brief.include_roof_garden_db
        or b.pv_capacity_kva > 0.0
    )


def _derive_flat_unit_codes(design: ElectricalDesignResult) -> list[str]:
    """Derive realistic Cyprus flat unit numbers (101, 102, 201...) for roof tank allocation."""
    b = design.building
    if b.building_type != BuildingType.APARTMENT_BLOCK:
        return ["101"]
    mb = design.eac_compliance.eac_meter_bank
    flat_count = mb.flat_count if mb is not None else max(3, len(b.sub_boards))
    n_flats = max(1, min(16, flat_count))
    per_floor = 2 if n_flats <= 6 else (3 if n_flats <= 9 else 4)
    return [f"{1 + idx // per_floor}0{1 + idx % per_floor}" for idx in range(n_flats)]


def _render_roof_pv_zone(
    parts: list[str],
    *,
    pv_x0: float,
    pv_y0: float,
    pv_w: float,
    pv_h: float,
    pv_kva: float,
    lang: ReportLanguage,
) -> None:
    """Render full-colour PV array (RES Own Consumption) zone on E-106 roof slab."""
    has_pv = pv_kva > 0.0
    pv_fill = "#eff6ff" if has_pv else "#f8fafc"
    pv_stroke = "#1d4ed8" if has_pv else "#94a3b8"
    dash = "" if has_pv else ' stroke-dasharray="7,4"'
    hdr_col = "#1e3a8a" if has_pv else "#475569"
    pv_hdr = t_pair(
        "PHOTOVOLTAIC ARRAY ZONE — RES OWN CONSUMPTION (EAC)",
        "ΖΩΝΗ ΦΩΤΟΒΟΛΤΑΪΚΩΝ — ΑΠΕ ΓΙΑ ΙΔΙΑ ΚΑΤΑΝΑΛΩΣΗ (ΑΗΚ)",
        lang,
    )
    parts.extend(
        [
            (
                f'  <rect x="{pv_x0:.1f}" y="{pv_y0:.1f}" width="{pv_w:.1f}" '
                f'height="{pv_h:.1f}" rx="5" fill="{pv_fill}" stroke="{pv_stroke}" '
                f'stroke-width="1.6"{dash} />'
            ),
            (
                f'  <text x="{pv_x0 + 14:.1f}" y="{pv_y0 + 20:.1f}" font-size="9.8" '
                f'font-weight="700" fill="{hdr_col}">{_esc(pv_hdr)}</text>'
            ),
        ]
    )
    n_panels = max(6, min(24, math.ceil(pv_kva / 0.45))) if has_pv else 8
    pv_rows = 2 if n_panels > 8 else 1
    pv_cols = math.ceil(n_panels / pv_rows)
    gap_x, gap_y = 10.0, 18.0
    mod_w = min(72.0, (pv_w - 130.0 - (pv_cols - 1) * gap_x) / max(1, pv_cols))
    mod_h = 62.0 if pv_rows == 2 else 110.0
    p_col = "#1d4ed8" if has_pv else "#cbd5e1"
    p_str = "#1e3a8a" if has_pv else "#64748b"
    p_op = "0.82" if has_pv else "0.35"
    for pi in range(n_panels):
        rr, cc = pi // pv_cols, pi % pv_cols
        mx = pv_x0 + 18.0 + cc * (mod_w + gap_x)
        my = pv_y0 + 36.0 + rr * (mod_h + gap_y)
        parts.extend(
            [
                (
                    f'  <rect x="{mx:.1f}" y="{my:.1f}" width="{mod_w:.1f}" '
                    f'height="{mod_h:.1f}" fill="{p_col}" fill-opacity="{p_op}" '
                    f'stroke="{p_str}" stroke-width="1.1" />'
                ),
                (
                    f'  <line x1="{mx + mod_w * 0.5:.1f}" y1="{my:.1f}" '
                    f'x2="{mx + mod_w * 0.5:.1f}" y2="{my + mod_h:.1f}" '
                    'stroke="#bfdbfe" stroke-width="0.55" />'
                ),
                (
                    f'  <line x1="{mx:.1f}" y1="{my + mod_h * 0.5:.1f}" '
                    f'x2="{mx + mod_w:.1f}" y2="{my + mod_h * 0.5:.1f}" '
                    'stroke="#bfdbfe" stroke-width="0.55" />'
                ),
            ]
        )
    inv_x, inv_y = pv_x0 + pv_w - 94.0, pv_y0 + 62.0
    cap_txt = f"{pv_kva:.1f} kWp" if has_pv else "FUTURE"
    parts.extend(
        [
            (
                f'  <rect x="{inv_x:.1f}" y="{inv_y:.1f}" width="78" height="44" rx="3" '
                'fill="#dbeafe" stroke="#1e40af" stroke-width="1.3" />'
            ),
            (
                f'  <text x="{inv_x + 39:.1f}" y="{inv_y + 19:.1f}" text-anchor="middle" '
                'font-size="8.0" font-weight="700" fill="#1e3a8a">DC ISOLATOR</text>'
            ),
            (
                f'  <text x="{inv_x + 39:.1f}" y="{inv_y + 32:.1f}" text-anchor="middle" '
                'font-size="7.2" fill="#1e40af">IP65 · 1000V DC</text>'
            ),
            (
                f'  <text x="{inv_x + 39:.1f}" y="{inv_y + 62:.1f}" text-anchor="middle" '
                f'font-size="7.8" font-weight="700" fill="#1e3a8a">{cap_txt}</text>'
            ),
            (
                f'  <text x="{inv_x + 39:.1f}" y="{inv_y + 74:.1f}" text-anchor="middle" '
                f'font-size="7.0" fill="#334155">{n_panels}×450Wp</text>'
            ),
        ]
    )


def _render_roof_garden_zone(
    parts: list[str],
    *,
    rg_x0: float,
    rg_y0: float,
    rg_w: float,
    rg_h: float,
    parent_db: str,
    has_softener: bool,
    lang: ReportLanguage,
) -> None:
    """Render full-colour Private Penthouse Roof Garden (DB-ROOF) BBQ & Pergola zone."""
    rg_hdr = t_pair(
        "PRIVATE ROOF GARDEN — DB-ROOF (IP65)",
        "ΙΔΙΩΤΙΚΟ ROOF GARDEN — DB-ROOF (IP65)",
        lang,
    )
    rg_sub = t_pair(
        "Pergola Lighting (L1), BBQ Ring (S1 W/P) & Optional Softener",
        "Φωτισμός Πέργκολας (L1), Ρευματοδότες BBQ (S1 W/P) & Αποσκληρυντής",
        lang,
    )
    fed_txt = t_pair(
        f"Fed from {parent_db} · 63A Isolator + T2 SPD",
        f"Από {parent_db} · Απομ. 63A + SPD T2",
        lang,
    )
    terr_txt = t_pair("OPEN ROOF TERRACE", "ΥΠΑΙΘΡΙΑ ΒΕΡΑΝΤΑ", lang)
    parts.extend(
        [
            (
                f'  <rect x="{rg_x0:.1f}" y="{rg_y0:.1f}" width="{rg_w:.1f}" '
                f'height="{rg_h:.1f}" rx="5" fill="#ecfdf5" stroke="#0f766e" '
                'stroke-width="1.8" />'
            ),
            (
                f'  <text x="{rg_x0 + 14:.1f}" y="{rg_y0 + 22:.1f}" font-size="10.0" '
                f'font-weight="700" fill="#115e59">{_esc(rg_hdr)}</text>'
            ),
            (
                f'  <text x="{rg_x0 + 14:.1f}" y="{rg_y0 + 36:.1f}" font-size="8.0" '
                f'fill="#0f766e">{_esc(rg_sub)}</text>'
            ),
            (
                f'  <rect x="{rg_x0 + 22:.1f}" y="{rg_y0 + 54:.1f}" '
                f'width="{rg_w - 44:.1f}" height="290" fill="#fef9c3" fill-opacity="0.55" '
                'stroke="#a16207" stroke-width="1.2" stroke-dasharray="6,4" />'
            ),
            *[
                f'  <line x1="{rg_x0 + 22:.1f}" y1="{rg_y0 + 78 + i * 26:.1f}" '
                f'x2="{rg_x0 + rg_w - 22:.1f}" y2="{rg_y0 + 78 + i * 26:.1f}" '
                'stroke="#ca8a04" stroke-opacity="0.28" stroke-width="1.0" />'
                for i in range(10)
            ],
            # BBQ & Sink Countertop
            (
                f'  <rect x="{rg_x0 + rg_w - 86:.1f}" y="{rg_y0 + 82:.1f}" '
                'width="54" height="224" fill="#e2e8f0" stroke="#334155" stroke-width="1.5" />'
            ),
            (
                f'  <text x="{rg_x0 + rg_w - 59:.1f}" y="{rg_y0 + 196:.1f}" '
                'text-anchor="middle" font-size="8.2" font-weight="700" fill="#1e293b">BBQ</text>'
            ),
            (
                f'  <text x="{rg_x0 + rg_w - 59:.1f}" y="{rg_y0 + 208:.1f}" '
                'text-anchor="middle" font-size="7.0" fill="#475569">COUNTER</text>'
            ),
        ]
    )
    # IP65 Waterproof W/P S1 twin sockets along BBQ counter & perimeter
    wp_pts = (
        (rg_x0 + rg_w - 86, rg_y0 + 115, rg_x0 + rg_w - 95, rg_y0 + 118, "end"),
        (rg_x0 + rg_w - 86, rg_y0 + 185, rg_x0 + rg_w - 95, rg_y0 + 188, "end"),
        (rg_x0 + rg_w - 86, rg_y0 + 260, rg_x0 + rg_w - 95, rg_y0 + 263, "end"),
        (rg_x0 + 36, rg_y0 + 280, rg_x0 + 48, rg_y0 + 283, "start"),
    )
    for sx, sy, tx, ty, ta in wp_pts:
        parts.append(
            f'  <circle cx="{sx:.1f}" cy="{sy:.1f}" r="6.5" fill="#ccfbf1" '
            'stroke="#0284c7" stroke-width="1.4" />'
        )
        parts.append(
            f'  <text x="{tx:.1f}" y="{ty:.1f}" text-anchor="{ta}" '
            'font-size="7.6" font-weight="700" fill="#0369a1">W/P S1</text>'
        )
    # Pergola L1 IP65 downlights (IEC crossed circles)
    for lx, ly in (
        (rg_x0 + 108, rg_y0 + 145),
        (rg_x0 + 215, rg_y0 + 145),
        (rg_x0 + 162, rg_y0 + 245),
    ):
        parts.extend(
            [
                (
                    f'  <circle cx="{lx:.1f}" cy="{ly:.1f}" r="9.5" fill="#fef08a" '
                    'stroke="#b45309" stroke-width="1.4" />'
                ),
                (
                    f'  <line x1="{lx - 6.5:.1f}" y1="{ly - 6.5:.1f}" '
                    f'x2="{lx + 6.5:.1f}" y2="{ly + 6.5:.1f}" '
                    'stroke="#b45309" stroke-width="1.1" />'
                ),
                (
                    f'  <line x1="{lx + 6.5:.1f}" y1="{ly - 6.5:.1f}" '
                    f'x2="{lx - 6.5:.1f}" y2="{ly + 6.5:.1f}" '
                    'stroke="#b45309" stroke-width="1.1" />'
                ),
                (
                    f'  <text x="{lx:.1f}" y="{ly + 20:.1f}" text-anchor="middle" '
                    'font-size="7.4" font-weight="700" fill="#92400e">L1(a)</text>'
                ),
            ]
        )
    # Curved green switch arcs + WP switch + diagonal half-filled teal DB-ROOF emblem
    arcs = (
        (rg_x0 + 46, rg_y0 + 165, rg_x0 + 74, rg_y0 + 125, rg_x0 + 100, rg_y0 + 142),
        (rg_x0 + 116, rg_y0 + 140, rg_x0 + 162, rg_y0 + 108, rg_x0 + 207, rg_y0 + 140),
        (rg_x0 + 210, rg_y0 + 153, rg_x0 + 200, rg_y0 + 208, rg_x0 + 170, rg_y0 + 239),
    )
    for x0, y0, qx, qy, x1, y1 in arcs:
        parts.append(
            f'  <path d="M {x0:.1f},{y0:.1f} Q {qx:.1f},{qy:.1f} {x1:.1f},{y1:.1f}" '
            'fill="none" stroke="#16a34a" stroke-width="1.2" stroke-dasharray="4,2" />'
        )
    sp_cx, sp_cy = rg_x0 + 318.0, rg_y0 + 462.0
    parts.extend(
        [
            (
                f'  <circle cx="{rg_x0 + 42:.1f}" cy="{rg_y0 + 168:.1f}" r="5.5" '
                'fill="#bbf7d0" stroke="#15803d" stroke-width="1.3" />'
            ),
            (
                f'  <text x="{rg_x0 + 42:.1f}" y="{rg_y0 + 185:.1f}" text-anchor="middle" '
                'font-size="7.2" font-weight="700" fill="#15803d">WP (a)</text>'
            ),
            (
                f'  <rect x="{rg_x0 + 34:.1f}" y="{rg_y0 + 372:.1f}" width="36" height="22" '
                'fill="#ffffff" stroke="#0f766e" stroke-width="1.8" />'
            ),
            (
                f'  <polygon points="{rg_x0 + 34:.1f},{rg_y0 + 394:.1f} '
                f'{rg_x0 + 70:.1f},{rg_y0 + 372:.1f} '
                f'{rg_x0 + 70:.1f},{rg_y0 + 394:.1f}" fill="#0f766e" />'
            ),
            (
                f'  <text x="{rg_x0 + 80:.1f}" y="{rg_y0 + 383:.1f}" font-size="9.5" '
                'font-weight="700" fill="#0f766e">DB-ROOF (IP65)</text>'
            ),
            (
                f'  <text x="{rg_x0 + 80:.1f}" y="{rg_y0 + 396:.1f}" font-size="7.4" '
                f'fill="#334155">{_esc(fed_txt)}</text>'
            ),
            (
                f'  <rect x="{rg_x0 + 26:.1f}" y="{rg_y0 + 424:.1f}" width="174" '
                'height="86" rx="4" fill="#d1fae5" stroke="#059669" stroke-width="1.1" />'
            ),
            (
                f'  <text x="{rg_x0 + 113:.1f}" y="{rg_y0 + 464:.1f}" text-anchor="middle" '
                f'font-size="8.6" font-weight="700" fill="#065f46">{_esc(terr_txt)}</text>'
            ),
            (
                f'  <text x="{rg_x0 + 113:.1f}" y="{rg_y0 + 478:.1f}" text-anchor="middle" '
                'font-size="7.2" fill="#047857">IP65 Wall Washers / L1</text>'
            ),
            (
                f'  <circle cx="{sp_cx:.1f}" cy="{sp_cy:.1f}" r="42" '
                'fill="#e2e8f0" stroke="#334155" stroke-width="1.6" />'
            ),
            f'  <circle cx="{sp_cx:.1f}" cy="{sp_cy:.1f}" r="6" fill="#334155" />',
            *[
                f'  <line x1="{sp_cx:.1f}" y1="{sp_cy:.1f}" '
                f'x2="{sp_cx + 42 * math.cos(math.radians(deg)):.1f}" '
                f'y2="{sp_cy + 42 * math.sin(math.radians(deg)):.1f}" '
                'stroke="#64748b" stroke-width="0.9" />'
                for deg in range(0, 360, 30)
            ],
            (
                f'  <text x="{sp_cx:.1f}" y="{rg_y0 + 518:.1f}" text-anchor="middle" '
                'font-size="7.8" font-weight="700" fill="#1e293b">PRIVATE STAIR · DOWN</text>'
            ),
        ]
    )
    if has_softener:
        soft_lbl = t_pair("Water Softener (10A RCBO)", "Αποσκληρυντής (10A RCBO)", lang)
        parts.extend(
            [
                (
                    f'  <rect x="{rg_x0 + 240:.1f}" y="{rg_y0 + 364:.1f}" width="142" '
                    'height="38" rx="4" fill="#f3e8ff" stroke="#7c3aed" stroke-width="1.4" />'
                ),
                (
                    f'  <text x="{rg_x0 + 311:.1f}" y="{rg_y0 + 381:.1f}" text-anchor="middle" '
                    'font-size="8.0" font-weight="700" fill="#5b21b6">P1/SOFT · IP65</text>'
                ),
                (
                    f'  <text x="{rg_x0 + 311:.1f}" y="{rg_y0 + 394:.1f}" text-anchor="middle" '
                    f'font-size="6.9" fill="#6d28d9">{_esc(soft_lbl)}</text>'
                ),
            ]
        )


def _render_roof_sidebar(
    parts: list[str],
    *,
    design: ElectricalDesignResult,
    sx0: float,
    sw: float,
    h: int,
    flat_codes: list[str],
    wh_tag: str,
    pp_tag: str,
    is_block: bool,
    has_roof_garden: bool,
    has_softener: bool,
    proj: str,
) -> None:
    """Render E-106 right sidebar: roof circuit allocation table, colour legend & title block."""
    lang = design.report_language
    sched_hdr = t_pair(
        "ROOF CIRCUIT ALLOCATION SCHEDULE",
        "ΠΙΝΑΚΑΣ ΚΑΤΑΝΟΜΗΣ ΓΡΑΜΜΩΝ ΔΩΜΑΤΟΣ",
        lang,
    )
    parts.extend(
        [
            (
                f'  <line x1="{sx0 - 12:.1f}" y1="73" x2="{sx0 - 12:.1f}" y2="{h - 14}" '
                'stroke="#0f766e" stroke-width="1.3" />'
            ),
            f'  <rect x="{sx0:.1f}" y="94" width="{sw:.1f}" height="24" rx="3" fill="#0f766e" />',
            (
                f'  <text x="{sx0 + 10:.1f}" y="110" font-size="9.5" font-weight="700" '
                f'fill="#ffffff">{_esc(sched_hdr)}</text>'
            ),
            (
                f'  <rect x="{sx0:.1f}" y="118" width="{sw:.1f}" height="19" '
                'fill="#e2e8f0" stroke="#94a3b8" stroke-width="0.8" />'
            ),
            (
                f'  <text x="{sx0 + 8:.1f}" y="131" font-size="7.6" font-weight="700" '
                f'fill="#1e293b">{_esc(t_pair("UNIT", "ΜΟΝΑΔΑ", lang))}</text>'
            ),
            (
                f'  <text x="{sx0 + 78:.1f}" y="131" font-size="7.6" font-weight="700" '
                f'fill="#1e293b">{_esc(t_pair("IMMERSION (3kW)", "ΘΕΡΜΟΣ. (3kW)", lang))}</text>'
            ),
            (
                f'  <text x="{sx0 + 198:.1f}" y="131" font-size="7.6" font-weight="700" '
                f'fill="#1e293b">{_esc(t_pair("PRESSURE PUMP", "ΠΙΕΣΤΙΚΟ", lang))}</text>'
            ),
            (
                f'  <text x="{sx0 + 305:.1f}" y="131" font-size="7.6" font-weight="700" '
                'fill="#1e293b">ISOLATOR</text>'
            ),
        ]
    )
    row_y, row_h = 137.0, 19.0
    for ri, fcode in enumerate(flat_codes[:16]):
        bg = "#ffffff" if ri % 2 == 0 else "#f8fafc"
        wh_lbl = f"{wh_tag}/{fcode}" if is_block else wh_tag
        pp_lbl = f"{pp_tag}/{fcode}" if is_block else pp_tag
        unit_txt = f"Flat {fcode}" if is_block else "Main"
        parts.extend(
            [
                (
                    f'  <rect x="{sx0:.1f}" y="{row_y:.1f}" width="{sw:.1f}" '
                    f'height="{row_h:.1f}" fill="{bg}" stroke="#cbd5e1" stroke-width="0.6" />'
                ),
                (
                    f'  <text x="{sx0 + 8:.1f}" y="{row_y + 13:.1f}" font-size="7.8" '
                    f'font-weight="700" fill="#0f172a">{_esc(unit_txt)}</text>'
                ),
                (
                    f'  <text x="{sx0 + 78:.1f}" y="{row_y + 13:.1f}" font-size="7.6" '
                    f'fill="#be185d" font-weight="600">{_esc(wh_lbl)} (20A)</text>'
                ),
                (
                    f'  <text x="{sx0 + 198:.1f}" y="{row_y + 13:.1f}" font-size="7.6" '
                    f'fill="#0369a1" font-weight="600">{_esc(pp_lbl)} (16A)</text>'
                ),
                (
                    f'  <text x="{sx0 + 305:.1f}" y="{row_y + 13:.1f}" font-size="7.2" '
                    'fill="#334155">20A DP IP65</text>'
                ),
            ]
        )
        row_y += row_h

    leg_y = max(row_y + 18.0, 480.0)
    if has_roof_garden:
        line3 = (
            "• P1/SOFT — Water Softener Supply (10A RCBO 30mA A)"
            if has_softener
            else "• Spare Ways — 2× Modular RCBO Spare Capacity"
        )
        parts.extend(
            [
                (
                    f'  <rect x="{sx0:.1f}" y="{leg_y:.1f}" width="{sw:.1f}" height="92" '
                    'rx="4" fill="#ecfdf5" stroke="#0f766e" stroke-width="1.2" />'
                ),
                (
                    f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 18:.1f}" font-size="8.8" '
                    'font-weight="700" fill="#115e59">'
                    "DB-ROOF FINAL CIRCUITS (SEE E-201-DB-ROOF)</text>"
                ),
                (
                    f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 36:.1f}" font-size="7.9" '
                    'fill="#0f172a">'
                    "• S1 — IP65 BBQ &amp; Terrace Sockets Ring (32A RCBO 30mA A)</text>"
                ),
                (
                    f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 52:.1f}" font-size="7.9" '
                    'fill="#0f172a">'
                    "• L1 — IP65 Pergola &amp; Terrace Lighting (6A RCBO 30mA A)</text>"
                ),
                (
                    f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 68:.1f}" font-size="7.9" '
                    f'fill="#0f172a">{_esc(line3)}</text>'
                ),
                (
                    f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 83:.1f}" font-size="7.3" '
                    'fill="#0f766e">'
                    "All exterior accessories IP65 UV-stabilised · BS 7671 Sec. 522</text>"
                ),
            ]
        )
        leg_y += 108.0

    leg_entries = [
        (
            "#1d4ed8",
            t_pair(
                "PV Module 450Wp (RES Own Consumption)",
                "Φ/Β Πλαίσιο 450Wp (ΑΠΕ Ιδία Καταν.)",
                lang,
            ),
        ),
        (
            "#0284c7",
            t_pair("Solar Thermal Collector Panel (30° S)", "Ηλιακός Συλλέκτης (30° Ν)", lang),
        ),
        (
            "#f59e0b",
            t_pair(
                "Hot-Water Cylinder 200L (3kW Element)",
                "Κύλινδρος Ζεστού Νερού 200L (3kW)",
                lang,
            ),
        ),
        ("#99f6e4", t_pair("Cold-Water Storage Tank 1000L", "Ντεπόζιτο Κρύου Νερού 1000L", lang)),
        (
            "#0f766e",
            t_pair("DB-ROOF Sub-Board (IEC Diagonal IP65)", "Υποπίνακας DB-ROOF (IEC IP65)", lang),
        ),
        (
            "#ea580c",
            t_pair("LPS / Parapet Equipotential Ring (IEC 62305)", "Δακτύλιος Αλεξικέραυνου", lang),
        ),
        (
            "#fee2e2",
            t_pair("Vertical Electrical / Solar Riser Shaft", "Κατακόρυφο Φρεάτιο Ανωδών", lang),
        ),
    ]
    lh_box = 28.0 + len(leg_entries) * 19.0
    leg_hdr = t_pair("ROOF LEGEND (FULL COLOUR)", "ΥΠΟΜΝΗΜΑ ΔΩΜΑΤΟΣ", lang)
    parts.extend(
        [
            (
                f'  <rect x="{sx0:.1f}" y="{leg_y:.1f}" width="{sw:.1f}" '
                f'height="{lh_box:.1f}" rx="4" fill="#f8fafc" stroke="#cbd5e1" '
                'stroke-width="1.1" />'
            ),
            (
                f'  <text x="{sx0 + 10:.1f}" y="{leg_y + 17:.1f}" font-size="8.8" '
                f'font-weight="700" fill="#1b365d">{_esc(leg_hdr)}</text>'
            ),
        ]
    )
    for li, (col, lbl) in enumerate(leg_entries):
        yy = leg_y + 34.0 + li * 19.0
        parts.append(
            f'  <rect x="{sx0 + 10:.1f}" y="{yy - 8.5:.1f}" width="13" height="10" '
            f'fill="{col}" stroke="#334155" stroke-width="0.7" />'
        )
        parts.append(
            f'  <text x="{sx0 + 29:.1f}" y="{yy:.1f}" font-size="7.8" '
            f'fill="#1e293b">{_esc(lbl)}</text>'
        )

    tb_y, tb_h = 928.0, 166.0
    firm = (
        design.branding.firm_name
        if (design.branding and design.branding.firm_name)
        else t_pair("CyElec Consulting Studio", "Γραφείο Μελετών CyElec", lang)
    )
    parts.extend(
        [
            (
                f'  <rect x="{sx0:.1f}" y="{tb_y:.1f}" width="{sw:.1f}" height="{tb_h:.1f}" '
                'fill="#f8fafc" stroke="#0f766e" stroke-width="1.6" />'
            ),
            (
                f'  <rect x="{sx0:.1f}" y="{tb_y:.1f}" width="{sw:.1f}" height="28" '
                'fill="#0f766e" />'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 18:.1f}" font-size="10.2" '
                'font-weight="700" fill="#ffffff">CYPRUS ROOF SERVICES · E-106</text>'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 48:.1f}" font-size="8.0" '
                f'font-weight="700" fill="#64748b">{_esc(t_pair("PROJECT", "ΕΡΓΟ", lang))}</text>'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 63:.1f}" font-size="10.2" '
                f'font-weight="700" fill="#0f172a">{_esc(proj[:38])}</text>'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 82:.1f}" font-size="8.4" '
                f'fill="#334155">{_esc(firm[:42])}</text>'
            ),
            (
                f'  <line x1="{sx0:.1f}" y1="{tb_y + 94:.1f}" x2="{sx0 + sw:.1f}" '
                f'y2="{tb_y + 94:.1f}" stroke="#cbd5e1" stroke-width="1.0" />'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 111:.1f}" font-size="7.7" '
                'fill="#334155">• All roof conduits UV-stabilised heavy-gauge PVC / NYY-J.</text>'
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 125:.1f}" font-size="7.7" '
                'fill="#334155">'
                "• Lockable IP65 20A DP isolator adjacent to each solar heater.</text>"
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 139:.1f}" font-size="7.7" '
                'fill="#334155">'
                "• Schematic roof allocation — confirm tank positions with arch.</text>"
            ),
            (
                f'  <text x="{sx0 + 12:.1f}" y="{tb_y + 157:.1f}" font-size="8.0" '
                'font-weight="700" fill="#0f766e">SCALE: NTS (SCHEMATIC) · A3 · REV 0</text>'
            ),
        ]
    )


def render_roof_solar_tanks_svg(result: Phase2DesignResult) -> str:
    """Render full-colour ISO A3 landscape Cyprus Roof Plan (E-106): Solar Tanks, PV & DB-ROOF."""
    design = result.design
    b = design.building
    brief = design.residential_brief
    lang = design.report_language
    is_el = lang == ReportLanguage.EL
    proj = localize_project_name(b.project_name, lang)
    branding_line = format_branding_line(design.branding)

    tag_map = build_circuit_tag_map(design.circuits, design.circuit_tag_style)
    wh_tag = next(
        (
            tag_map[c.spec.circuit_id]
            for c in design.circuits
            if c.spec.category.value == "water_heater"
        ),
        "P/WH",
    )
    pp_tag = next(
        (
            tag_map[c.spec.circuit_id]
            for c in design.circuits
            if c.spec.category.value == "water_pump"
            and "softener" not in c.spec.description.lower()
            and not c.cyprus_tag.endswith("/SOFT")
        ),
        "P/PP",
    )
    roof_ckts = [c for c in design.circuits if c.spec.board_id == "DB-ROOF"]
    has_roof_garden = brief.include_roof_garden_db or bool(roof_ckts)
    has_softener = brief.include_water_softener or any(
        "softener" in c.spec.description.lower() for c in roof_ckts
    )
    is_block = b.building_type == BuildingType.APARTMENT_BLOCK
    flat_codes = _derive_flat_unit_codes(design)

    w, h = 1587, 1122
    title_txt = t_pair(
        f"E-106 ROOF SERVICES — SOLAR WATER TANKS, PV & ROOF GARDEN — {proj}",
        f"E-106 ΚΑΤΟΨΗ ΔΩΜΑΤΟΣ — ΗΛΙΑΚΑ, ΝΤΕΠΟΖΙΤΑ, Φ/Β & ROOF GARDEN — {proj}",
        lang,
    )
    t_lines, t_fs = fit_text_lines(
        title_txt, 1180.0, 14.8, max_lines=1, min_font_px=10.5, bold=True
    )
    pv_desc = (
        t_pair(
            f"PV RES Own Consumption: {b.pv_capacity_kva:.1f} kWp",
            f"Φ/Β ΑΠΕ Ιδία Κατανάλωση: {b.pv_capacity_kva:.1f} kWp",
            lang,
        )
        if b.pv_capacity_kva > 0.0
        else t_pair(
            "PV Provision: Spare 32mm PVC Conduit",
            "Πρόνοια Φ/Β: Εφεδρικός Σωλήνας Ø32mm",
            lang,
        )
    )
    sub_txt = (
        f"{pv_desc} | "
        f"{t_pair('Units', 'Διαμερίσματα', lang)}: {len(flat_codes)} | "
        f"{t_pair('Solar Feeds', 'Γραμμές Ηλιακών', lang)}: {wh_tag} / {pp_tag}"
        + (" | Sub-DB: DB-ROOF (IP65)" if has_roof_garden else "")
        + (f" | {branding_line}" if branding_line else "")
    )
    s_lines, s_fs = fit_text_lines(sub_txt, 1460.0, 9.6, max_lines=1, min_font_px=7.8)

    rx0, ry0, rw, rh = 58.0, 128.0, 1080.0, 860.0
    slab_lbl = t_pair(
        "ROOF LEVEL (+RF) — INSULATED FLAT SLAB & PARAPET WALL (250mm)",
        "ΕΠΙΠΕΔΟ ΔΩΜΑΤΟΣ (+RF) — ΜΟΝΩΜΕΝΗ ΠΛΑΚΑ & ΣΤΗΘΑΙΟ (250mm)",
        lang,
    )
    south_lbl = t_pair(
        "SOUTH ORIENTATION (30° TILT FOR SOLAR / PV)",
        "ΝΟΤΙΟΣ ΠΡΟΣΑΝΑΤΟΛΙΣΜΟΣ (ΚΛΙΣΗ 30° ΗΛΙΑΚΩΝ / Φ/Β)",
        lang,
    )
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" class="cy-e106" '
            f'viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
        ),
        "  <style>",
        '    .cy-e106 text { font-family: "Noto Sans", "DejaVu Sans", Arial, sans-serif; }',
        "  </style>",
        f'  <rect x="0" y="0" width="{w}" height="{h}" fill="#ffffff" />',
        (
            f'  <rect x="14" y="14" width="{w - 28}" height="{h - 28}" '
            'fill="none" stroke="#0f766e" stroke-width="2.2" />'
        ),
        f'  <rect x="15" y="15" width="{w - 30}" height="58" fill="#f0fdfa" />',
        (
            f'  <line x1="15" y1="73" x2="{w - 15}" y2="73" '
            'stroke="#0f766e" stroke-width="1.6" />'
        ),
        (
            f'  <text x="30" y="40" font-size="{t_fs}" font-weight="700" '
            f'fill="#134e4a">{_esc(t_lines[0])}</text>'
        ),
        f'  <text x="30" y="59" font-size="{s_fs}" fill="#334155">{_esc(s_lines[0])}</text>',
        '  <rect x="1396" y="25" width="160" height="37" rx="4" fill="#0f766e" />',
        (
            '  <text x="1476" y="42" text-anchor="middle" font-size="11.5" '
            'font-weight="700" fill="#ffffff">E-106 · ISO A3</text>'
        ),
        (
            '  <text x="1476" y="56" text-anchor="middle" font-size="8.0" fill="#ccfbf1">'
            f"{_esc(t_pair('ROOF / SOLAR PLAN', 'ΚΑΤΟΨΗ ΔΩΜΑΤΟΣ', lang))}</text>"
        ),
        (
            f'  <text x="{rx0:.0f}" y="112" font-size="10.2" font-weight="700" '
            f'fill="#1b365d">{_esc(slab_lbl)}</text>'
        ),
        (
            f'  <text x="{rx0 + rw:.0f}" y="112" text-anchor="end" font-size="9.0" '
            f'font-weight="600" fill="#0369a1">{_esc(south_lbl)}</text>'
        ),
        (
            f'  <rect x="{rx0 - 10:.1f}" y="{ry0 - 10:.1f}" width="{rw + 20:.1f}" '
            f'height="{rh + 20:.1f}" rx="4" fill="#cbd5e1" stroke="#334155" '
            'stroke-width="2.2" />'
        ),
        (
            f'  <rect x="{rx0:.1f}" y="{ry0:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            'fill="#f1f5f9" stroke="#475569" stroke-width="1.3" />'
        ),
        (
            f'  <rect x="{rx0 + 6:.1f}" y="{ry0 + 6:.1f}" width="{rw - 12:.1f}" '
            f'height="{rh - 12:.1f}" fill="none" stroke="#ea580c" stroke-width="1.4" '
            'stroke-dasharray="10,6" />'
        ),
        (
            f'  <text x="{rx0 + 18:.1f}" y="{ry0 + rh - 10:.1f}" font-size="7.8" '
            'fill="#c2410c" font-weight="600">'
            "LPS / MET PARAPET RING PROVISION (Cu 25×3mm / Rd 8mm · IEC 62305-3)</text>"
        ),
    ]

    # Top-left: Stairwell bulkhead, riser shaft & lift machine overrun
    cx0, cy0 = rx0 + 28.0, ry0 + 26.0
    parts.extend(
        [
            (
                f'  <rect x="{cx0:.1f}" y="{cy0:.1f}" width="230.0" height="185.0" '
                'fill="#e2e8f0" stroke="#334155" stroke-width="2.0" />'
            ),
            *[
                f'  <line x1="{cx0 + 14:.1f}" y1="{cy0 + 22 + i * 14:.1f}" '
                f'x2="{cx0 + 112:.1f}" y2="{cy0 + 22 + i * 14:.1f}" '
                'stroke="#64748b" stroke-width="1.0" />'
                for i in range(9)
            ],
            (
                f'  <line x1="{cx0 + 63:.1f}" y1="{cy0 + 30:.1f}" '
                f'x2="{cx0 + 63:.1f}" y2="{cy0 + 132:.1f}" '
                'stroke="#1b365d" stroke-width="1.6" />'
            ),
            (
                f'  <polygon points="{cx0 + 63:.1f},{cy0 + 138:.1f} '
                f'{cx0 + 57:.1f},{cy0 + 126:.1f} '
                f'{cx0 + 69:.1f},{cy0 + 126:.1f}" fill="#1b365d" />'
            ),
            (
                f'  <text x="{cx0 + 63:.1f}" y="{cy0 + 158:.1f}" text-anchor="middle" '
                'font-size="8.6" font-weight="700" fill="#1b365d">DOWN</text>'
            ),
            (
                f'  <text x="{cx0 + 63:.1f}" y="{cy0 + 172:.1f}" text-anchor="middle" '
                f'font-size="7.6" fill="#475569">'
                f"{_esc(t_pair('STAIRCASE', 'ΚΛΙΜΑΚΟΣΤΑΣΙΟ', lang))}</text>"
            ),
            (
                f'  <rect x="{cx0 + 126:.1f}" y="{cy0 + 118:.1f}" width="88" height="52" '
                'fill="#fee2e2" stroke="#b91c1c" stroke-width="1.4" />'
            ),
            (
                f'  <text x="{cx0 + 170:.1f}" y="{cy0 + 141:.1f}" text-anchor="middle" '
                'font-size="8.2" font-weight="700" fill="#991b1b">RISER SHAFT</text>'
            ),
            (
                f'  <text x="{cx0 + 170:.1f}" y="{cy0 + 155:.1f}" text-anchor="middle" '
                'font-size="7.2" fill="#7f1d1d">P/WH · P/PP · DC</text>'
            ),
        ]
    )
    if is_block:
        parts.extend(
            [
                (
                    f'  <rect x="{cx0 + 126:.1f}" y="{cy0 + 16:.1f}" width="88" height="86" '
                    'fill="#cbd5e1" stroke="#1e293b" stroke-width="1.6" />'
                ),
                (
                    f'  <line x1="{cx0 + 126:.1f}" y1="{cy0 + 16:.1f}" '
                    f'x2="{cx0 + 214:.1f}" y2="{cy0 + 102:.1f}" '
                    'stroke="#475569" stroke-width="0.9" />'
                ),
                (
                    f'  <line x1="{cx0 + 214:.1f}" y1="{cy0 + 16:.1f}" '
                    f'x2="{cx0 + 126:.1f}" y2="{cy0 + 102:.1f}" '
                    'stroke="#475569" stroke-width="0.9" />'
                ),
                (
                    f'  <text x="{cx0 + 170:.1f}" y="{cy0 + 56:.1f}" text-anchor="middle" '
                    'font-size="8.4" font-weight="700" fill="#0f172a">LIFT</text>'
                ),
                (
                    f'  <text x="{cx0 + 170:.1f}" y="{cy0 + 69:.1f}" text-anchor="middle" '
                    'font-size="7.2" fill="#334155">OVERRUN</text>'
                ),
            ]
        )

    _render_roof_pv_zone(
        parts,
        pv_x0=rx0 + 292.0,
        pv_y0=ry0 + 26.0,
        pv_w=754.0,
        pv_h=215.0,
        pv_kva=b.pv_capacity_kva,
        lang=lang,
    )

    # Middle zone: Per-Flat Solar Panels & Water Tanks (ΗΛΙΑΚΑ ΠΛΑΙΣΙΑ & ΝΤΕΠΟΖΙΤΑ ΝΕΡΟΥ)
    sol_x0, sol_y0 = rx0 + 28.0, ry0 + 266.0
    sol_w = 578.0 if has_roof_garden else 1018.0
    sol_h = 540.0
    sol_hdr = t_pair(
        "SOLAR WATER HEATERS & TANKS (ΗΛΙΑΚΑ ΠΛΑΙΣΙΑ & ΝΤΕΠΟΖΙΤΑ ΝΕΡΟΥ)",
        "ΗΛΙΑΚΑ ΠΛΑΙΣΙΑ & ΝΤΕΠΟΖΙΤΑ ΝΕΡΟΥ (ΑΝΑ ΔΙΑΜΕΡΙΣΜΑ)",
        lang,
    )
    sol_sub = t_pair(
        "Per unit: 2× Solar Collector + 200L Cylinder (IP65 20A) + 1000L Tank + Pressure Pump",
        "Ανά μονάδα: 2× Συλλέκτες + Κύλινδρος 200L (IP65 20A) + Ντεπόζιτο 1000L + Πιεστικό",
        lang,
    )
    parts.extend(
        [
            (
                f'  <rect x="{sol_x0:.1f}" y="{sol_y0:.1f}" width="{sol_w:.1f}" '
                f'height="{sol_h:.1f}" rx="5" fill="#fffbeb" stroke="#d97706" '
                'stroke-width="1.6" />'
            ),
            (
                f'  <text x="{sol_x0 + 14:.1f}" y="{sol_y0 + 22:.1f}" font-size="9.6" '
                f'font-weight="700" fill="#92400e">{_esc(sol_hdr)}</text>'
            ),
            (
                f'  <text x="{sol_x0 + 14:.1f}" y="{sol_y0 + 36:.1f}" font-size="7.8" '
                f'fill="#78350f">{_esc(sol_sub)}</text>'
            ),
        ]
    )
    n_u = len(flat_codes)
    u_cols = 1 if n_u == 1 else (2 if (has_roof_garden or n_u <= 4) else (3 if n_u <= 9 else 4))
    u_rows = math.ceil(n_u / u_cols)
    uw = min(240.0, (sol_w - 36.0 - (u_cols - 1) * 14.0) / u_cols)
    uh = min(145.0, (sol_h - 68.0 - (u_rows - 1) * 14.0) / max(1, u_rows))

    for ui, fcode in enumerate(flat_codes):
        rr, cc = ui // u_cols, ui % u_cols
        ux = sol_x0 + 18.0 + cc * (uw + 14.0)
        uy = sol_y0 + 50.0 + rr * (uh + 14.0)
        wh_lbl = f"{wh_tag}/{fcode}" if is_block else wh_tag
        pp_lbl = f"{pp_tag}/{fcode}" if is_block else pp_tag
        unit_hdr = (
            t_pair(f"FLAT {fcode}", f"ΔΙΑΜ. {fcode}", lang)
            if is_block
            else t_pair("MAIN UNIT", "ΚΥΡΙΑ ΜΟΝΑΔΑ", lang)
        )
        tk_cx = ux + uw * 0.24
        tk_cy = uy + 26.0 + (uh - 52.0) * 0.5
        tk_r = min(22.0, (uh - 54.0) * 0.44)
        col_h = max(20.0, uh - 74.0)
        parts.extend(
            [
                (
                    f'  <rect x="{ux:.1f}" y="{uy:.1f}" width="{uw:.1f}" height="{uh:.1f}" '
                    'rx="4" fill="#ffffff" stroke="#b45309" stroke-width="1.2" />'
                ),
                (
                    f'  <rect x="{ux:.1f}" y="{uy:.1f}" width="{uw:.1f}" height="19" '
                    'rx="3" fill="#fde68a" />'
                ),
                (
                    f'  <text x="{ux + 8:.1f}" y="{uy + 13:.1f}" font-size="8.4" '
                    f'font-weight="700" fill="#78350f">{_esc(unit_hdr)}</text>'
                ),
                (
                    f'  <circle cx="{tk_cx:.1f}" cy="{tk_cy:.1f}" r="{tk_r:.1f}" '
                    'fill="#99f6e4" stroke="#0f766e" stroke-width="1.4" />'
                ),
                (
                    f'  <text x="{tk_cx:.1f}" y="{tk_cy + 3:.1f}" text-anchor="middle" '
                    'font-size="7.0" font-weight="700" fill="#134e4a">1000L</text>'
                ),
                (
                    f'  <rect x="{ux + uw * 0.46:.1f}" y="{uy + 27:.1f}" '
                    f'width="{uw * 0.46:.1f}" height="14" rx="6" fill="#f59e0b" '
                    'stroke="#92400e" stroke-width="1.1" />'
                ),
                (
                    f'  <rect x="{ux + uw * 0.46:.1f}" y="{uy + 44:.1f}" '
                    f'width="{uw * 0.21:.1f}" height="{col_h:.1f}" fill="#0284c7" '
                    'fill-opacity="0.82" stroke="#075985" stroke-width="1.0" />'
                ),
                (
                    f'  <rect x="{ux + uw * 0.71:.1f}" y="{uy + 44:.1f}" '
                    f'width="{uw * 0.21:.1f}" height="{col_h:.1f}" fill="#0284c7" '
                    'fill-opacity="0.82" stroke="#075985" stroke-width="1.0" />'
                ),
                (
                    f'  <text x="{ux + uw * 0.5:.1f}" y="{uy + uh - 13:.1f}" '
                    'text-anchor="middle" font-size="7.6" font-weight="700" '
                    f'fill="#be185d">{_esc(wh_lbl)} · {_esc(pp_lbl)}</text>'
                ),
                (
                    f'  <text x="{ux + uw * 0.5:.1f}" y="{uy + uh - 4:.1f}" '
                    'text-anchor="middle" font-size="6.6" fill="#475569">'
                    "IP65 ISO · 3G2.5 NYY / PVC</text>"
                ),
            ]
        )

    if has_roof_garden:
        _render_roof_garden_zone(
            parts,
            rg_x0=sol_x0 + sol_w + 22.0,
            rg_y0=sol_y0,
            rg_w=418.0,
            rg_h=540.0,
            parent_db=b.db_anchor.id,
            has_softener=has_softener,
            lang=lang,
        )

    # North arrow bottom-right of roof slab
    nx, ny = rx0 + rw - 42.0, ry0 + rh - 44.0
    parts.extend(
        [
            (
                f'  <circle cx="{nx:.1f}" cy="{ny:.1f}" r="18" '
                'fill="#ffffff" stroke="#0f766e" stroke-width="1.4" />'
            ),
            (
                f'  <polygon points="{nx:.1f},{ny - 14:.1f} {nx - 7:.1f},{ny + 10:.1f} '
                f'{nx:.1f},{ny + 4:.1f} {nx + 7:.1f},{ny + 10:.1f}" fill="#0f766e" />'
            ),
            (
                f'  <text x="{nx:.1f}" y="{ny - 21:.1f}" text-anchor="middle" '
                f'font-size="9.0" font-weight="700" fill="#0f766e">'
                f"{'Β' if is_el else 'N'}</text>"
            ),
        ]
    )

    _render_roof_sidebar(
        parts,
        design=design,
        sx0=1170.0,
        sw=385.0,
        h=h,
        flat_codes=flat_codes,
        wh_tag=wh_tag,
        pp_tag=pp_tag,
        is_block=is_block,
        has_roof_garden=has_roof_garden,
        has_softener=has_softener,
        proj=proj,
    )
    parts.append("</svg>")
    return "\n".join(parts)


def build_board_sld_svgs(result: ElectricalDesignResult) -> dict[str, str]:
    """Build dedicated full-colour per-board SLD SVGs when the building has >= 1 sub-board."""
    if not result.sub_mains:
        return {}
    main_id = result.building.db_anchor.id
    out: dict[str, str] = {}
    if any((c.spec.board_id or main_id) == main_id for c in result.circuits):
        out[main_id] = render_board_sld_svg(result, main_id)
    for sm in result.sub_mains:
        if any(c.spec.board_id == sm.board_id for c in result.circuits):
            out[sm.board_id] = render_board_sld_svg(result, sm.board_id)
    return out


def export_cyprus_sheets_deliverables(
    result: Phase2DesignResult,
    out_dir: Path,
    *,
    export_pdf: bool = True,
    lighting_svg: str | None = None,
    power_svg: str | None = None,
) -> dict[str, Path]:
    """Write E-105 paired L+P sheet, optional E-106 roof solar plan, and per-board E-201 SLDs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}

    e105_svg = out_dir / "E105_lighting_power_pair.svg"
    e105_svg.write_text(
        render_paired_lighting_power_svg(result, lighting_svg=lighting_svg, power_svg=power_svg),
        encoding="utf-8",
    )
    outputs["e105_paired_lp_svg"] = e105_svg
    if export_pdf:
        pdf_p, _ = export_svg_sheet_to_pdf(
            e105_svg,
            out_dir / "E105_lighting_power_pair.pdf",
            page_size="A3 landscape",
            add_text_halos=False,
        )
        if pdf_p is not None:
            outputs["e105_paired_lp_pdf"] = pdf_p

    if should_render_roof_solar_sheet(result):
        e106_svg = out_dir / "E106_roof_solar_tanks.svg"
        e106_svg.write_text(render_roof_solar_tanks_svg(result), encoding="utf-8")
        outputs["e106_roof_solar_svg"] = e106_svg
        if export_pdf:
            pdf_p, _ = export_svg_sheet_to_pdf(
                e106_svg, out_dir / "E106_roof_solar_tanks.pdf", page_size="A3 landscape"
            )
            if pdf_p is not None:
                outputs["e106_roof_solar_pdf"] = pdf_p

    board_svgs = build_board_sld_svgs(result.design)
    for bid, b_svg in board_svgs.items():
        slug = safe_board_slug(bid)
        slug_l = slug.lower().replace("-", "_")
        svg_path = out_dir / f"E201_SLD_{slug}.svg"
        svg_path.write_text(b_svg, encoding="utf-8")
        outputs[f"e201_sld_{slug_l}_svg"] = svg_path
    if export_pdf and board_svgs:
        pdf_p, _ = export_svg_pages_to_pdf(
            list(board_svgs.values()),
            out_dir / "E201_per_board_SLDs.pdf",
            page_size="A3 landscape",
        )
        if pdf_p is not None:
            outputs["e201_per_board_slds_pdf"] = pdf_p

    return outputs
