"""True-scale ISO A1/A2/A3 Paper Space title blocks and viewports for DXF exports."""

from __future__ import annotations

from collections.abc import Sequence

from ezdxf.document import Drawing
from ezdxf.layouts.layout import Modelspace

from cyelec.floors import ordered_building_floors, safe_floor_slug
from cyelec.models.building import Room
from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.dxf_layout.underlay import LayoutDiscipline
from cyelec.render.text_fit import dxf_char_budget, wrap_text_chars


def _add_dxf_border_and_paper_space(
    doc: Drawing,
    msp: Modelspace,
    result: Phase2DesignResult,
    inv_scale: float,
    discipline: LayoutDiscipline,
    preserved_underlay: bool,
) -> None:
    """Add synthetic fallback border (when no architect underlay) & true-scale ISO sheets."""

    def _s(v_mm: float) -> float:
        return round(v_mm * inv_scale, 4)

    # 4. Model-space border ONLY for synthetic fallback (never overwrite real architect DXFs!)
    if not preserved_underlay:
        all_pts = [p for r in result.design.building.rooms for p in r.polygon_mm]
        if all_pts:
            minx = _s(min(p.x_mm for p in all_pts) - 800.0)
            maxx = _s(max(p.x_mm for p in all_pts) + 800.0)
            miny = _s(min(p.y_mm for p in all_pts) - 800.0)
            maxy = _s(max(p.y_mm for p in all_pts) + 800.0)
            msp.add_lwpolyline(
                [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)],
                close=True,
                dxfattribs={"layer": "E-TITLE"},
            )

    # 5. Exact True-Scale ISO Paper-Space Sheet(s) with Graphical Legend, Scale Bar & North Arrow
    all_rooms = result.design.building.rooms
    base_dwg_no = (
        "E-101"
        if discipline == "lighting"
        else ("E-102" if discipline == "power" else ("E-103" if discipline == "elv" else "E-100"))
    )
    _add_iso_paper_space_sheet(
        doc,
        result,
        rooms_subset=all_rooms,
        inv_scale=inv_scale,
        floor_tag=None,
        dwg_no=base_dwg_no,
        discipline=discipline,
    )

    # For multi-floor buildings, also create one dedicated true-scale print sheet per floor!
    distinct_floors = ordered_building_floors(result.design.building)
    if len(distinct_floors) >= 2:
        for flr in distinct_floors:
            flr_rooms = [r for r in all_rooms if r.floor == flr]
            _add_iso_paper_space_sheet(
                doc,
                result,
                rooms_subset=flr_rooms,
                inv_scale=inv_scale,
                floor_tag=flr,
                dwg_no=f"{base_dwg_no}-{safe_floor_slug(flr)}",
                discipline=discipline,
            )


def _select_true_scale_sheet(
    span_x_mm: float,
    span_y_mm: float,
    *,
    preferred_paper: str = "auto",
    preferred_scale: str = "auto",
) -> tuple[str, float, float, int, float]:
    """Select the smallest ISO A3/A2/A1 sheet and metric scale fitting at exact scale."""
    from typing import cast

    from cyelec.render.paper import DrawingScaleChoice, PaperSizeChoice, select_floorplan_sheet

    spec = select_floorplan_sheet(
        span_x_mm,
        span_y_mm,
        preferred_paper=cast(PaperSizeChoice, preferred_paper),
        preferred_scale=cast(DrawingScaleChoice, preferred_scale),
        for_dxf=True,
    )
    p = spec.paper
    return p.label, p.width_mm, p.height_mm, spec.scale_denom, p.dxf_strip_w_mm


def _add_iso_paper_space_sheet(
    doc: Drawing,
    result: Phase2DesignResult,
    *,
    rooms_subset: Sequence[Room],
    inv_scale: float = 1.0,
    floor_tag: str | None = None,
    dwg_no: str = "E-101",
    discipline: LayoutDiscipline = "combined",
) -> None:
    """Create a true-scale ISO A3/A2/A1 Paper-Space tab with ISO 5457 20 mm left filing margin."""
    from cyelec.models.building import Room
    from cyelec.render.paper import (
        ISO_MARGIN_BOTTOM_MM,
        ISO_MARGIN_LEFT_MM,
        ISO_MARGIN_RIGHT_MM,
        ISO_MARGIN_TOP_MM,
    )

    rooms = [r for r in rooms_subset if isinstance(r, Room)]
    all_pts = [p for r in rooms for p in r.polygon_mm]
    if not all_pts:
        return

    raw_minx = min(p.x_mm for p in all_pts)
    raw_maxx = max(p.x_mm for p in all_pts)
    raw_miny = min(p.y_mm for p in all_pts)
    raw_maxy = max(p.y_mm for p in all_pts)
    span_x_mm = max(1000.0, raw_maxx - raw_minx)
    span_y_mm = max(1000.0, raw_maxy - raw_miny)

    sheet_label, sheet_w, sheet_h, scale_denom, strip_w = _select_true_scale_sheet(
        span_x_mm,
        span_y_mm,
        preferred_paper=result.design.paper_size,
        preferred_scale=result.design.drawing_scale,
    )
    size_tag = "A3" if sheet_w < 500.0 else ("A2" if sheet_w < 700.0 else "A1")
    disc_pfx = (
        "E101-LITE"
        if discipline == "lighting"
        else (
            "E102-PWR" if discipline == "power" else ("E103-ELV" if discipline == "elv" else "EAC")
        )
    )
    tab_prefix = f"{disc_pfx}-{floor_tag}" if floor_tag else disc_pfx
    tab_name = f"{tab_prefix}-{size_tag}-1-{scale_denom}"

    if tab_name in doc.layouts:
        doc.layouts.delete(tab_name)
    psp = doc.layouts.new(tab_name)
    # BS EN ISO 5457 margins: (top, right, bottom, left) = (10, 10, 10, 20) mm
    psp.page_setup(
        size=(sheet_w, sheet_h),
        margins=(ISO_MARGIN_TOP_MM, ISO_MARGIN_RIGHT_MM, ISO_MARGIN_BOTTOM_MM, ISO_MARGIN_LEFT_MM),
        units="mm",
    )

    inner_x0, inner_y0 = ISO_MARGIN_LEFT_MM, ISO_MARGIN_BOTTOM_MM
    inner_x1, inner_y1 = sheet_w - ISO_MARGIN_RIGHT_MM, sheet_h - ISO_MARGIN_TOP_MM

    # Outer paper boundary & ISO 5457 inner printable border (Paper-Space mm)
    psp.add_lwpolyline(
        [(0.0, 0.0), (sheet_w, 0.0), (sheet_w, sheet_h), (0.0, sheet_h)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    psp.add_lwpolyline(
        [
            (inner_x0, inner_y0),
            (inner_x1, inner_y0),
            (inner_x1, inner_y1),
            (inner_x0, inner_y1),
        ],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )

    # Right-side Cyprus EAC / ETEK Title Strip + Graphical IEC 60617 Legend
    strip_x0 = inner_x1 - strip_w
    psp.add_line((strip_x0, inner_y0), (strip_x0, inner_y1), dxfattribs={"layer": "E-TITLE"})

    # Graphical IEC 60617 Legend (upper right panel)
    leg_top = inner_y1 - 8.0
    psp.add_text(
        "IEC 60617 SYMBOL LEGEND", dxfattribs={"layer": "E-TITLE", "height": 3.0}
    ).set_placement((strip_x0 + 4.0, leg_top))
    psp.add_line(
        (strip_x0, leg_top - 3.0), (inner_x1, leg_top - 3.0), dxfattribs={"layer": "E-TITLE"}
    )

    if discipline == "lighting":
        sym_items = [
            ("E-LITE", "Luminaire / Pendant / PIR", "lum"),
            ("E-SWIT", "Switch 1G/2G/2W/Dim (+1.2m)", "sw"),
            ("E-SWIT", "3P Fan Isolator (+2.2m)", "appl"),
            ("E-SWIT-LEG", "Switch Control Leg (a/b)", "line"),
            ("E-COND-LITE", "Lighting Home-Run Arrow", "line"),
            ("E-TITLE", "Distribution Board (+1.6m)", "box"),
        ]
    elif discipline == "power":
        sym_items = [
            ("E-SOCK", "Twin 13A Socket / Kitchen SFCU", "sock"),
            ("E-AC", "A/C / VRV / Heat Pump / Thermo", "ac"),
            ("E-APPL", "Shutters / CCU / EV / Pump", "appl"),
            ("E-COND-PWR", "Power Loop & Home-Run", "line"),
            ("E-COND-DED", "Dedicated Heavy Feeder", "line"),
            ("E-EARTHING", "EAC-MC Meter / Earth Pit (EP)", "box"),
            ("E-WETZONE-EXCL", "EAC 2.5m/3.0m Socket Excl", "box"),
        ]
    elif discipline == "elv":
        sym_items = [
            ("E-ELV-DATA", "9U Rack / 2xCat6 / TV / Wi-Fi", "box"),
            ("E-ELV-SEC", "Video Intercom (Out / In)", "appl"),
            ("E-ELV-SEC", "Alarm Panel / PIR / Keypad", "sw"),
            ("E-ELV-SEC", "IP67 PoE CCTV Camera", "ac"),
            ("E-ELV-SMOKE", "BS 5839-6 Smoke / Heat Det", "lum"),
            ("E-KNX", "KNX Scene Keypad & Bus", "line"),
        ]
    else:
        sym_items = [
            ("E-LITE", "Luminaire / Fan / Mirror", "lum"),
            ("E-SWIT", "Switch 1G/2G/2W + Dimmer", "sw"),
            ("E-SOCK", "Twin 13A Socket (+0.45/1.15m)", "sock"),
            ("E-AC", "HVAC / A/C / Heat Pump", "ac"),
            ("E-APPL", "Shutters / CCU / EV / Plant", "appl"),
            ("E-COND-LITE", "Lighting Home-Run & Legs", "line"),
            ("E-COND-PWR", "Power Loops & Home-Runs", "line"),
            ("E-COND-DED", "Dedicated Feeder", "line"),
            ("E-EARTHING", "DB / EAC Meter / Earth Pit", "box"),
        ]
    row_step = 11.0 if size_tag == "A3" else 14.0
    for idx, (lyr, desc, kind) in enumerate(sym_items):
        cy = leg_top - 10.0 - idx * row_step
        sx = strip_x0 + 9.0
        if kind == "lum":
            psp.add_circle((sx, cy), radius=2.6, dxfattribs={"layer": lyr})
            psp.add_line((sx - 1.8, cy - 1.8), (sx + 1.8, cy + 1.8), dxfattribs={"layer": lyr})
            psp.add_line((sx - 1.8, cy + 1.8), (sx + 1.8, cy - 1.8), dxfattribs={"layer": lyr})
        elif kind == "sw":
            psp.add_circle((sx, cy), radius=1.6, dxfattribs={"layer": lyr})
            psp.add_line((sx, cy), (sx + 3.0, cy + 3.0), dxfattribs={"layer": lyr})
        elif kind == "sock":
            psp.add_arc(
                (sx, cy - 1.0),
                radius=2.4,
                start_angle=0.0,
                end_angle=180.0,
                dxfattribs={"layer": lyr},
            )
            psp.add_line((sx - 2.4, cy - 1.0), (sx + 2.4, cy - 1.0), dxfattribs={"layer": lyr})
        elif kind == "ac":
            psp.add_lwpolyline(
                [
                    (sx - 3.2, cy - 1.8),
                    (sx + 3.2, cy - 1.8),
                    (sx + 3.2, cy + 1.8),
                    (sx - 3.2, cy + 1.8),
                ],
                close=True,
                dxfattribs={"layer": lyr},
            )
            psp.add_line((sx - 3.2, cy - 1.8), (sx + 3.2, cy + 1.8), dxfattribs={"layer": lyr})
        elif kind == "appl":
            psp.add_lwpolyline(
                [
                    (sx - 2.4, cy - 2.4),
                    (sx + 2.4, cy - 2.4),
                    (sx + 2.4, cy + 2.4),
                    (sx - 2.4, cy + 2.4),
                ],
                close=True,
                dxfattribs={"layer": lyr},
            )
        elif kind == "line":
            psp.add_line((sx - 4.0, cy), (sx + 4.0, cy), dxfattribs={"layer": lyr})
        else:
            psp.add_lwpolyline(
                [
                    (sx - 3.2, cy - 2.0),
                    (sx + 3.2, cy - 2.0),
                    (sx + 3.2, cy + 2.0),
                    (sx - 3.2, cy + 2.0),
                ],
                close=True,
                dxfattribs={"layer": lyr},
            )
        psp.add_text(desc, dxfattribs={"layer": "E-TITLE", "height": 2.4}).set_placement(
            (strip_x0 + 16.0, cy - 1.1)
        )

    # Bottom-Right Cyprus EAC / ETEK Title Block inside right strip
    tb_top = inner_y0 + (98.0 if size_tag == "A3" else 132.0)

    eac = result.design.eac_compliance
    br = result.design.branding
    meta = result.design.eac_metadata
    firm = br.firm_name if br and br.firm_name else "ETEK LICENSED PRACTICE"
    eng = br.engineer_name if br and br.engineer_name else "ETEK REVIEW PENDING"
    reg = br.etek_reg_no if br and br.etek_reg_no else "ETEK-E"
    floor_lbl = f" ({floor_tag})" if floor_tag else ""
    disc_title = (
        "LIGHTING & SWITCHING"
        if discipline == "lighting"
        else (
            "POWER & MECHANICAL PLANT"
            if discipline == "power"
            else ("ELV, SECURITY & LIFE SAFETY" if discipline == "elv" else "EAC / ETEK LAYOUT")
        )
    )
    earth_txt = (
        f"EARTH: {result.design.earthing_system.value} ({result.design.ze_or_ra_ohm:.1f} OHM)"
    )
    plot_txt = (
        f"PLOT: {meta.district} {meta.sheet_plan}/{meta.plot_no}".strip()
        if meta and (meta.district or meta.plot_no)
        else "STD H+: SW=1.2m SK=0.45m KT=1.15m"
    )
    # (text, nominal height, gap-after) - every field is printed in FULL (wrapped). The
    # block keeps its classic 10 mm row rhythm when everything fits on one line each and
    # otherwise tightens / steps the text down, finally growing upward (arrow & scale bar
    # follow tb_top) - nothing is ever truncated.
    tb_fields: list[tuple[str, float, float]] = [
        (f"{disc_title}{floor_lbl}", 2.7, 9.0),
        (f"{sheet_label} | SCALE 1:{scale_denom} (METRIC)", 2.2, 10.0),
        (f"PROJ: {result.design.building.project_name}", 2.0, 10.0),
        (f"SUPPLY: {eac.recommended_supply_tier}", 2.0, 10.0),
        (earth_txt, 2.0, 10.0),
        (plot_txt, 1.9, 10.0),
        (f"FIRM: {firm}", 2.0, 10.0),
        (f"ENG: {eng}", 2.0, 9.0),
        (f"REG: {reg} | {dwg_no}", 2.0, 8.0),
        (f"SHA: {result.design.provenance.input_sha256[:16]} | SIGN-OFF", 1.8, 0.0),
    ]
    tb_text_w = strip_w - 7.0
    tb_avail = tb_top - inner_y0 - 3.0
    scale_k = 1.0
    while True:
        tb_lines = [
            (wrap_text_chars(txt, dxf_char_budget(tb_text_w, h * scale_k)), h * scale_k, gap)
            for txt, h, gap in tb_fields
        ]
        extra = sum((len(ls) - 1) * h * 1.45 for ls, h, _g in tb_lines)
        need = 9.0 + sum(g for _l, _h, g in tb_lines) + extra
        if need <= tb_avail or scale_k <= 0.75:
            break
        scale_k = round(scale_k - 0.05, 2)
    if need > tb_avail:
        tb_top += need - tb_avail
    psp.add_line((strip_x0, tb_top), (inner_x1, tb_top), dxfattribs={"layer": "E-TITLE"})
    ty = tb_top - 9.0
    for ls, h, gap in tb_lines:
        for k, seg in enumerate(ls):
            if k:
                ty -= h * 1.45
            psp.add_text(seg, dxfattribs={"layer": "E-TITLE", "height": h}).set_placement(
                (strip_x0 + 3.5, ty)
            )
        ty -= gap

    # North Arrow inside right strip above title block
    nx, ny = strip_x0 + strip_w * 0.5, tb_top + 16.0
    psp.add_circle((nx, ny), radius=6.5, dxfattribs={"layer": "E-TITLE"})
    psp.add_lwpolyline(
        [(nx, ny + 6.5), (nx - 2.8, ny - 4.5), (nx, ny - 2.0), (nx + 2.8, ny - 4.5)],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    psp.add_text("N", dxfattribs={"layer": "E-TITLE", "height": 3.2}).set_placement(
        (nx - 1.3, ny + 8.0)
    )

    # Metric Scale Bar inside right strip above North Arrow (0 .. 1m .. 2m .. 5m at EXACT 1:scale)
    sb_y0 = tb_top + 34.0
    mm_per_m = 1000.0 / float(scale_denom)
    max_m = 3 if (5.0 * mm_per_m) > (strip_w - 14.0) else 5
    bar_len = float(max_m) * mm_per_m
    sb_x0 = strip_x0 + (strip_w - bar_len) * 0.5
    psp.add_lwpolyline(
        [
            (sb_x0, sb_y0),
            (sb_x0 + bar_len, sb_y0),
            (sb_x0 + bar_len, sb_y0 + 2.8),
            (sb_x0, sb_y0 + 2.8),
        ],
        close=True,
        dxfattribs={"layer": "E-TITLE"},
    )
    ticks = (0, 1, 2, 3) if max_m == 3 else (0, 1, 2, 5)
    for m_tick in ticks:
        tx = sb_x0 + m_tick * mm_per_m
        psp.add_line((tx, sb_y0), (tx, sb_y0 + 4.2), dxfattribs={"layer": "E-TITLE"})
        psp.add_text(f"{m_tick}m", dxfattribs={"layer": "E-TITLE", "height": 2.2}).set_placement(
            (tx - 1.4, sb_y0 + 5.2)
        )
    psp.add_text(
        f"SCALE 1:{scale_denom} (METRIC)", dxfattribs={"layer": "E-TITLE", "height": 2.4}
    ).set_placement((sb_x0, sb_y0 - 4.8))

    # EXACT True-Scale DXF Paper-Space VIEWPORT (zero silent scale distortion!)
    vp_w = (strip_x0 - inner_x0) - 6.0
    vp_h = (inner_y1 - inner_y0) - 8.0
    vp_cx = inner_x0 + 3.0 + (vp_w / 2.0)
    vp_cy = inner_y0 + 4.0 + (vp_h / 2.0)
    model_cx = ((raw_minx + raw_maxx) / 2.0) * inv_scale
    model_cy = ((raw_miny + raw_maxy) / 2.0) * inv_scale
    view_height_model = (vp_h * float(scale_denom)) * inv_scale
    psp.add_viewport(
        center=(vp_cx, vp_cy),
        size=(vp_w, vp_h),
        view_center_point=(model_cx, model_cy),
        view_height=view_height_model,
        dxfattribs={"layer": "E-TITLE"},
    )
