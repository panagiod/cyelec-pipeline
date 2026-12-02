"""AutoCAD-grade deterministic vector SVG renderer for E-100..E-103 electrical floorplans."""

from __future__ import annotations

import math

from cyelec.floors import (
    floor_display_name,
    ordered_building_floors,
    primary_floor_code,
    safe_floor_slug,
)
from cyelec.models.building import BuildingModel, Point2D, Room
from cyelec.models.spatial import Phase2DesignResult, PlacedDevice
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
from cyelec.render.i18n import localize_project_name, t, t_pair
from cyelec.render.label_layout import LabelLayoutEngine
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.text_fit import (
    fit_text_lines,
    hoist_svg_text_to_top,
    wrap_text_to_width,
)


def _dist_to_bbox(px: float, py: float, bbox: tuple[float, float, float, float]) -> float:
    """Euclidean distance from point (px, py) to axis-aligned bounding box (0 if inside)."""
    x0, y0, x1, y1 = bbox
    dx = (x0 - px) if px < x0 else ((px - x1) if px > x1 else 0.0)
    dy = (y0 - py) if py < y0 else ((py - y1) if py > y1 else 0.0)
    return math.hypot(dx, dy)


def _compute_floor_bboxes(rooms: list[Room]) -> dict[str, tuple[float, float, float, float]]:
    """Compute (minx, miny, maxx, maxy) mm bounding box for each distinct floor."""
    by_flr: dict[str, list[Point2D]] = {}
    for r in rooms:
        by_flr.setdefault(r.floor, []).extend(r.polygon_mm)
    return {
        flr: (
            min(p.x_mm for p in pts),
            min(p.y_mm for p in pts),
            max(p.x_mm for p in pts),
            max(p.y_mm for p in pts),
        )
        for flr, pts in by_flr.items()
        if pts
    }


def _nearest_floor_for_point(
    px: float,
    py: float,
    flr_bboxes: dict[str, tuple[float, float, float, float]],
    primary_flr: str,
) -> str:
    """Assign a 2D point to the nearest floor bbox, breaking ties toward primary_flr."""
    best_flr = primary_flr
    best_d = float("inf")
    for flr, bbox in flr_bboxes.items():
        d = _dist_to_bbox(px, py, bbox)
        if d < best_d - 1e-3 or (abs(d - best_d) <= 1e-3 and flr == primary_flr):
            best_d = d
            best_flr = flr
    return best_flr


def _segment_belongs_to_floor(
    p0: Point2D,
    p1: Point2D,
    target_floor: str,
    flr_bboxes: dict[str, tuple[float, float, float, float]],
) -> bool:
    """Return True if a wall or CAD underlay line belongs spatially to target_floor."""
    target_bbox = flr_bboxes.get(target_floor)
    if target_bbox is None:
        return True
    mx = (p0.x_mm + p1.x_mm) * 0.5
    my = (p0.y_mm + p1.y_mm) * 0.5
    d_self = _dist_to_bbox(mx, my, target_bbox)
    if d_self > 1500.0:
        return False
    other_d = min(
        (_dist_to_bbox(mx, my, bb) for flr, bb in flr_bboxes.items() if flr != target_floor),
        default=float("inf"),
    )
    return d_self <= other_d + 1e-3


def _resolve_visible_boards(
    building: BuildingModel,
    target_floor: str,
    flr_bboxes: dict[str, tuple[float, float, float, float]],
    primary_flr: str,
) -> set[str]:
    """Return IDs of distribution boards (MDB / DB1 / Sub-DB) physically located on target_floor."""
    vis: set[str] = set()
    db_in_sub = False
    for sb in building.sub_boards:
        if sb.board_id == building.db_anchor.id:
            db_in_sub = True
        if sb.floor == target_floor:
            vis.add(sb.board_id)
    if not db_in_sub:
        anchor_flr = _nearest_floor_for_point(
            building.db_anchor.location_mm.x_mm,
            building.db_anchor.location_mm.y_mm,
            flr_bboxes,
            primary_flr,
        )
        if anchor_flr == target_floor:
            vis.add(building.db_anchor.id)
    return vis


def _format_per_floor_sheet_title(base_title: str, floor: str, floor_human: str) -> str:
    """Insert ISO/ETEK floor code into sheet header (e.g. 'E-101-GF ... — Ground Floor')."""
    slug = safe_floor_slug(floor)
    parts = base_title.split(" ", 1)
    if len(parts) == 2 and parts[0].startswith("E-"):
        return f"{parts[0]}-{slug} {parts[1]} — {floor_human}"
    return f"{base_title} — {floor_human}"


def render_floorplan_svg(
    result: Phase2DesignResult,
    *,
    discipline: SvgDiscipline = "combined",
    show_lux_heatmap: bool = False,
    floor: str | None = None,
) -> str:
    """Render AutoCAD-grade architectural floorplan + discipline electrical overlay as SVG.

    When ``floor`` is specified (e.g. ``"GF"``, ``"1F"``, ``"B1"``), renders a dedicated full-scale
    ISO/ETEK electrical plan strictly scoped to that storey with zero cross-floor bleed-through.
    """
    building = result.design.building
    spatial = result.spatial
    eac = result.design.eac_compliance
    lang = result.design.report_language

    room_floor: dict[str, str] = {r.id: r.floor for r in building.rooms}
    all_floors = ordered_building_floors(building)
    primary_flr = primary_floor_code(all_floors)
    flr_bboxes = _compute_floor_bboxes(building.rooms)

    # Resolve floor-scoped vs full-building geometry collections
    active_floor: str | None = None
    visible_rooms: list[Room] = building.rooms
    visible_room_ids: set[str] | None = None
    visible_walls = None
    visible_doors = None
    visible_windows = None
    visible_wet_zones = None
    visible_underlay_lines = None
    visible_board_ids: set[str] | None = None

    if floor is not None:
        matched_rooms = [r for r in building.rooms if r.floor == floor]
        if matched_rooms:
            active_floor = floor
            visible_rooms = matched_rooms
            visible_room_ids = {r.id for r in visible_rooms}
            visible_wet_zones = [wz for wz in spatial.wet_zones if wz.room_id in visible_room_ids]
            visible_doors = [d for d in building.doors if d.room_id in visible_room_ids]
            visible_windows = [w for w in building.windows if w.room_id in visible_room_ids]
            visible_walls = [
                w
                for w in building.walls
                if _segment_belongs_to_floor(w.start, w.end, active_floor, flr_bboxes)
            ]
            visible_underlay_lines = [
                (p0, p1)
                for p0, p1 in building.arch_underlay_lines
                if _segment_belongs_to_floor(p0, p1, active_floor, flr_bboxes)
            ]
            visible_board_ids = _resolve_visible_boards(
                building, active_floor, flr_bboxes, primary_flr
            )

    all_pts = [p for r in visible_rooms for p in r.polygon_mm]
    if not all_pts:
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200"></svg>'

    minx = min(p.x_mm for p in all_pts)
    maxx = max(p.x_mm for p in all_pts)
    miny = min(p.y_mm for p in all_pts)
    maxy = max(p.y_mm for p in all_pts)

    # Plot-perimeter site works (garden bollards, sliding yard gate, remote pool sub-DB) are
    # documented on Sheet E-104 (Site Works & Trenching) where the plot fence and driveway live,
    # keeping E-100..E-103 tightly framed on the architectural building envelope.
    from cyelec.models.spatial import DeviceType

    plot_site_only_types = {
        DeviceType.GARDEN_BOLLARD,
        DeviceType.GATE_MOTOR,
        DeviceType.POOL_SUB_DB,
    }

    if discipline == "lighting":
        disc_devices = [
            d
            for d in spatial.devices
            if d.device_type in _LIGHTING_TYPES and d.device_type not in plot_site_only_types
        ]
    elif discipline == "power":
        disc_devices = [
            d
            for d in spatial.devices
            if d.device_type in _POWER_TYPES and d.device_type not in plot_site_only_types
        ]
    elif discipline == "elv":
        disc_devices = [d for d in spatial.devices if d.device_type in _ELV_TYPES]
    else:
        disc_devices = [
            d
            for d in spatial.devices
            if d.device_type in (_LIGHTING_TYPES | _POWER_TYPES)
            and d.device_type not in plot_site_only_types
        ]

    if active_floor is not None and visible_room_ids is not None:
        active_devices: list[PlacedDevice] = []
        for dev in disc_devices:
            if dev.room_id in room_floor:
                if dev.room_id in visible_room_ids:
                    active_devices.append(dev)
            else:
                dev_flr = _nearest_floor_for_point(
                    dev.location_mm.x_mm,
                    dev.location_mm.y_mm,
                    flr_bboxes,
                    primary_flr,
                )
                if dev_flr == active_floor:
                    active_devices.append(dev)
    else:
        active_devices = disc_devices

    # Expand bounds so exterior devices (Meter, Earth Pit, CCTV, Gate, EV, Pool) fit cleanly
    for dev in active_devices:
        minx = min(minx, dev.location_mm.x_mm - 350.0)
        maxx = max(maxx, dev.location_mm.x_mm + 350.0)
        miny = min(miny, dev.location_mm.y_mm - 350.0)
        maxy = max(maxy, dev.location_mm.y_mm + 350.0)

    if visible_board_ids is not None:
        if building.db_anchor.id in visible_board_ids:
            minx = min(minx, building.db_anchor.location_mm.x_mm - 350.0)
            maxx = max(maxx, building.db_anchor.location_mm.x_mm + 350.0)
            miny = min(miny, building.db_anchor.location_mm.y_mm - 350.0)
            maxy = max(maxy, building.db_anchor.location_mm.y_mm + 350.0)
        for sb in building.sub_boards:
            if sb.board_id in visible_board_ids:
                minx = min(minx, sb.location_mm.x_mm - 350.0)
                maxx = max(maxx, sb.location_mm.x_mm + 350.0)
                miny = min(miny, sb.location_mm.y_mm - 350.0)
                maxy = max(maxy, sb.location_mm.y_mm + 350.0)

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
    if active_floor is not None:
        floor_human = floor_display_name(active_floor, lang)
        sheet_title = _format_per_floor_sheet_title(sheet_title, active_floor, floor_human)
    # Full-length title band: wrap (never truncate) the title + project name and subtitle.
    title_max_w = svg_w - pad_left - 24.0
    title_lines, title_fs = fit_text_lines(
        f"{sheet_title} — {localize_project_name(building.project_name, lang)}",
        title_max_w,
        13.5,
        max_lines=2,
        min_font_px=11.0,
        bold=True,
    )
    profile_el = (
        "BS 7671 18η Έκδ. A2"
        if "18th" in eac.eac_profile.value
        else "BS 7671 17η Έκδ. (Κ.Δ.Π. 168/2017)"
    )
    if active_floor is not None:
        flr_area_m2 = sum(r.area_m2 for r in visible_rooms)
        tot_area_m2 = building.total_floor_area_m2
        sub_txt = t_pair(
            (
                f"Floor Area: {flr_area_m2:.1f} m² (Building: {tot_area_m2:.1f} m²) | "
                f"Rooms: {len(visible_rooms)} | "
                f"Profile: {eac.eac_profile.value} "
                f"(Bath excl: {eac.bathroom_socket_exclusion_m:.1f} m) | "
                f"Floor Points: {len(active_devices)}"
            ),
            (
                f"Εμβαδόν Ορόφου: {flr_area_m2:.1f} m² (Σύνολο: {tot_area_m2:.1f} m²) | "
                f"Χώροι: {len(visible_rooms)} | "
                f"Πρότυπο: {profile_el} "
                f"(Αποκλ. λουτρού: {eac.bathroom_socket_exclusion_m:.1f} m) | "
                f"Σημεία Ορόφου: {len(active_devices)}"
            ),
            lang,
        )
    else:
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
                f"Πρότυπο: {profile_el} "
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

    floor_attr = f' data-floor="{_esc(active_floor)}"' if active_floor is not None else ""
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" class="cy-plan"{floor_attr} '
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
        floor_filter=active_floor,
        visible_rooms=visible_rooms if active_floor is not None else None,
        visible_room_ids=visible_room_ids,
        visible_walls=visible_walls,
        visible_doors=visible_doors,
        visible_windows=visible_windows,
        visible_wet_zones=visible_wet_zones,
        visible_underlay_lines=visible_underlay_lines,
        visible_board_ids=visible_board_ids,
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
