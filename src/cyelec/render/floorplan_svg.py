"""AutoCAD-grade deterministic vector SVG renderer for E-100..E-103 electrical floorplans."""

from __future__ import annotations

import math

from cyelec.models.spatial import Phase2DesignResult
from cyelec.render.floorplan.canvas import (
    _FloorplanCanvas,
    _render_rooms_wet_zones_and_furniture,
    _render_walls_windows_and_doors,
)
from cyelec.render.floorplan.conduits import (
    _render_conduits_and_wiring,
    _render_db_and_subboard_badges,
)
from cyelec.render.floorplan.devices import _render_placed_devices_and_tags
from cyelec.render.floorplan.legend import _render_legend_sidebar
from cyelec.render.floorplan.symbols import _ELV_TYPES, _LIGHTING_TYPES, _POWER_TYPES, SvgDiscipline
from cyelec.render.i18n import t, t_pair
from cyelec.render.label_layout import LabelLayoutEngine
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.text_fit import (
    fit_text_lines,
    hoist_svg_text_to_top,
    wrap_text_to_width,
)


def render_floorplan_svg(
    result: Phase2DesignResult,
    *,
    discipline: SvgDiscipline = "combined",
    show_lux_heatmap: bool = False,
) -> str:
    """Render AutoCAD-grade architectural floorplan + discipline electrical overlay as SVG."""
    building = result.design.building
    spatial = result.spatial
    eac = result.design.eac_compliance
    lang = result.design.report_language

    all_pts = [p for r in building.rooms for p in r.polygon_mm]
    if not all_pts:
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200"></svg>'

    minx = min(p.x_mm for p in all_pts)
    maxx = max(p.x_mm for p in all_pts)
    miny = min(p.y_mm for p in all_pts)
    maxy = max(p.y_mm for p in all_pts)

    if discipline == "lighting":
        active_devices = [d for d in spatial.devices if d.device_type in _LIGHTING_TYPES]
    elif discipline == "power":
        active_devices = [d for d in spatial.devices if d.device_type in _POWER_TYPES]
    elif discipline == "elv":
        active_devices = [d for d in spatial.devices if d.device_type in _ELV_TYPES]
    else:
        active_devices = [
            d for d in spatial.devices if d.device_type in (_LIGHTING_TYPES | _POWER_TYPES)
        ]

    # Expand bounds so exterior devices (Meter, Earth Pit, CCTV, Gate, EV, Pool) fit cleanly
    for dev in active_devices:
        minx = min(minx, dev.location_mm.x_mm - 350.0)
        maxx = max(maxx, dev.location_mm.x_mm + 350.0)
        miny = min(miny, dev.location_mm.y_mm - 350.0)
        maxy = max(maxy, dev.location_mm.y_mm + 350.0)

    span_x = max(1000.0, maxx - minx)
    span_y = max(1000.0, maxy - miny)

    # Map architectural mm -> SVG pixels (flipping Y axis so north is up)
    pad_left = 60.0
    pad_right = 258.0  # Legend + Mounting Heights sidebar
    pad_bottom = 52.0
    draw_w = 900.0
    svg_w = math.ceil(pad_left + draw_w + pad_right)

    sheet_key = (
        "sheet_e101"
        if discipline == "lighting"
        else (
            "sheet_e102"
            if discipline == "power"
            else ("sheet_e103" if discipline == "elv" else "sheet_e100")
        )
    )
    sheet_title = t(sheet_key, lang)
    # Full-length title band: wrap (never truncate) the title + project name and subtitle.
    title_max_w = svg_w - pad_left - 24.0
    title_lines, title_fs = fit_text_lines(
        f"{sheet_title} — {building.project_name}",
        title_max_w,
        13.5,
        max_lines=2,
        min_font_px=11.0,
        bold=True,
    )
    sub_txt = t_pair(
        (
            f"Area: {building.total_floor_area_m2:.1f} m² | "
            f"Profile: {eac.eac_profile.value} "
            f"(Bath excl: {eac.bathroom_socket_exclusion_m:.1f} m) | "
            f"Points: {len(active_devices)} | "
            f"Total Conduit: {spatial.total_conduit_m:.1f} m"
        ),
        (
            f"Εμβαδόν: {building.total_floor_area_m2:.1f} m² | "
            f"Πρότυπο: {eac.eac_profile.value} "
            f"(Αποκλ. λουτρού: {eac.bathroom_socket_exclusion_m:.1f} m) | "
            f"Σημεία: {len(active_devices)} | "
            f"Σωλήνωση: {spatial.total_conduit_m:.1f} m"
        ),
        lang,
    )
    sub_lines = wrap_text_to_width(sub_txt, title_max_w, 9.8)
    title_lh = title_fs * 1.2
    sub_y0 = 26.0 + (len(title_lines) - 1) * title_lh + 16.0
    hdr_extra = (len(title_lines) - 1) * title_lh + (len(sub_lines) - 1) * 12.5
    pad_top = 64.0 + math.ceil(hdr_extra)

    scale = draw_w / span_x
    draw_h = max(480.0, span_y * scale)
    svg_h = math.ceil(pad_top + draw_h + pad_bottom)

    # Layout engine strictly bounded to the drawing canvas (excluding title band & legend sidebar)
    canvas_bounds = (
        10.0,
        pad_top - 10.0,
        pad_left + draw_w + 8.0,
        svg_h - 10.0,
    )
    layout = LabelLayoutEngine(canvas_bounds)

    room_floor: dict[str, str] = {r.id: r.floor for r in building.rooms}
    board_mm_by_id: dict[str, tuple[float, float]] = {
        building.db_anchor.id: (
            building.db_anchor.location_mm.x_mm,
            building.db_anchor.location_mm.y_mm,
        )
    }
    board_id_by_floor: dict[str, str] = {}
    for sb in building.sub_boards:
        board_mm_by_id[sb.board_id] = (sb.location_mm.x_mm, sb.location_mm.y_mm)
        board_id_by_floor[sb.floor] = sb.board_id

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan" '
            f'viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}" '
            f'data-minx="{minx:.2f}" data-maxy="{maxy:.2f}" '
            f'data-scale="{scale:.6f}" data-pad-left="{pad_left:.2f}" '
            f'data-pad-top="{pad_top:.2f}">'
        ),
        "  <style>",
        (
            '    .cy-plan text { font-family: "DejaVu Sans", "Noto Sans", Arial, sans-serif; '
            "fill: #1a202c; }"
        ),
        "    .cy-plan .fp-title { font-size: 13.5px; font-weight: 700; fill: #0f2942; }",
        "    .cy-plan .fp-sub { font-size: 9.8px; fill: #475569; }",
        "    .cy-plan .room-poly { cursor: pointer; transition: fill-opacity 0.12s; }",
        "    .cy-plan .room-poly:hover { stroke: #1b365d; stroke-width: 2; }",
        "    .cy-plan [data-device-id] { cursor: pointer; }",
        "    .cy-plan [data-board-id] { cursor: pointer; }",
        (
            "    .cy-plan .room-lbl { font-weight: 600; fill: #334155; pointer-events: none; "
            "paint-order: stroke; stroke: #ffffff; stroke-width: 2.2px; stroke-linejoin: round; }"
        ),
        (
            "    .cy-plan .room-area { font-size: 7.2px; fill: #64748b; pointer-events: none; "
            "paint-order: stroke; stroke: #ffffff; stroke-width: 2.0px; stroke-linejoin: round; }"
        ),
        (
            "    .cy-plan .dev-tag { font-size: 6.6px; font-weight: 700; fill: #0f172a; "
            "paint-order: stroke; stroke: #ffffff; stroke-width: 2.6px; stroke-linejoin: round; }"
        ),
        "    .cy-plan .leg-hdr { font-size: 9.6px; font-weight: 700; fill: #0f2942; }",
        "    .cy-plan .leg-txt { font-size: 8.2px; fill: #1e293b; }",
        "  </style>",
        f'  <rect x="0" y="0" width="{svg_w}" height="{svg_h}" fill="#ffffff" />',
        # Crisp drafting frame border
        (
            f'  <rect x="6" y="6" width="{svg_w - 12}" height="{svg_h - 12}" '
            'fill="none" stroke="#cbd5e1" stroke-width="1.0" />'
        ),
    ]
    for i, t_line in enumerate(title_lines):
        fs_attr = f' style="font-size:{title_fs:.1f}px;"' if title_fs != 13.5 else ""
        parts.append(
            f'  <text x="{pad_left:.0f}" y="{26.0 + i * title_lh:.1f}" class="fp-title"{fs_attr}>'
            f"{_esc(t_line)}</text>"
        )
    for i, s_line in enumerate(sub_lines):
        parts.append(
            f'  <text x="{pad_left:.0f}" y="{sub_y0 + i * 12.5:.1f}" class="fp-sub">'
            f"{_esc(s_line)}</text>"
        )

    ctx = _FloorplanCanvas(
        result=result,
        discipline=discipline,
        show_lux_heatmap=show_lux_heatmap,
        scale=scale,
        minx=minx,
        maxy=maxy,
        pad_left=pad_left,
        pad_top=pad_top,
        draw_w=draw_w,
        canvas_bounds=canvas_bounds,
        layout=layout,
        parts=parts,
    )
    _render_rooms_wet_zones_and_furniture(ctx)
    _render_walls_windows_and_doors(ctx)
    _render_conduits_and_wiring(ctx, active_devices, room_floor, board_mm_by_id, board_id_by_floor)
    _render_db_and_subboard_badges(ctx)
    _render_placed_devices_and_tags(ctx, active_devices)
    _render_legend_sidebar(ctx)

    parts.append("</svg>")
    # Labels last: no wire, symbol, heatmap cell or fill can ever be painted over text.
    return hoist_svg_text_to_top("\n".join(parts))


__all__ = ["SvgDiscipline", "render_floorplan_svg"]
