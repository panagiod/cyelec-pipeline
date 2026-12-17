"""Floorplan SVG canvas state, room/wet-zone geometry & architectural walls/openings."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from cyelec.models.building import DoorOpening, Point2D, Room, WallSegment, WindowOpening
from cyelec.models.spatial import Phase2DesignResult, RoomWetZones
from cyelec.render.floorplan.symbols import (
    SvgDiscipline,
    _logger,
    _render_double_wall,
)
from cyelec.render.label_layout import LabelLayoutEngine, estimate_text_size
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines
from cyelec.solver.photometrics import render_lux_heatmap_svg_group


@dataclass
class _FloorplanCanvas:
    """Shared projection, label-layout, and SVG accumulator state for E-100..E-103 layers."""

    result: Phase2DesignResult
    discipline: SvgDiscipline
    show_lux_heatmap: bool
    scale: float
    minx: float
    maxy: float
    pad_left: float
    pad_top: float
    draw_w: float
    canvas_bounds: tuple[float, float, float, float]
    layout: LabelLayoutEngine
    parts: list[str]
    deferred_tags: list[tuple[float, float, str, str, str, str]] = field(default_factory=list)
    floor_filter: str | None = None
    visible_rooms: list[Room] | None = None
    visible_room_ids: set[str] | None = None
    visible_walls: list[WallSegment] | None = None
    visible_doors: list[DoorOpening] | None = None
    visible_windows: list[WindowOpening] | None = None
    visible_wet_zones: list[RoomWetZones] | None = None
    visible_underlay_lines: list[tuple[Point2D, Point2D]] | None = None
    visible_board_ids: set[str] | None = None
    paper_code: str = "A3"
    paper_w_mm: float = 420.0
    paper_h_mm: float = 297.0
    scale_denom: int = 50
    frame_x0: float = 60.0
    frame_y0: float = 30.0
    frame_x1: float = 1230.0
    frame_y1: float = 861.0
    header_bottom_y: float = 92.0
    sidebar_x0: float = 978.0
    dwg_no: str = "E-100"

    def tx(self, x_mm: float) -> float:
        return self.pad_left + (x_mm - self.minx) * self.scale

    def ty(self, y_mm: float) -> float:
        return self.pad_top + (self.maxy - y_mm) * self.scale

    def poly_points(self, pts: list[Point2D]) -> str:
        return " ".join(f"{self.tx(p.x_mm):.1f},{self.ty(p.y_mm):.1f}" for p in pts)

    def find_free_badge_center(
        self,
        bx: float,
        by: float,
        w: float,
        h: float,
    ) -> tuple[float, float, bool]:
        """Locate a collision-free badge center near (bx, by) inside the drawing canvas."""
        min_x, min_y, max_x, max_y = self.canvas_bounds

        def _box_at(px: float, py: float) -> tuple[float, float, float, float]:
            return (px - w * 0.5 - 1.2, py - h * 0.5 - 1.2, px + w * 0.5 + 1.2, py + h * 0.5 + 1.2)

        def _is_clear(px: float, py: float) -> bool:
            if px - w * 0.5 < min_x or px + w * 0.5 > max_x:
                return False
            if py - h * 0.5 < min_y or py + h * 0.5 > max_y:
                return False
            return not self.layout.has_text_collision(_box_at(px, py), pad=1.2)

        if _is_clear(bx, by):
            return bx, by, False
        angles_16 = (
            0.0,
            180.0,
            -90.0,
            90.0,
            -45.0,
            45.0,
            -135.0,
            135.0,
            -22.5,
            22.5,
            -67.5,
            67.5,
            -112.5,
            112.5,
            -157.5,
            157.5,
        )
        for r in (12.0, 20.0, 30.0, 42.0, 56.0, 72.0, 92.0, 115.0, 140.0):
            for ang in angles_16:
                ra = math.radians(ang)
                cx = bx + r * math.cos(ra)
                cy = by + r * math.sin(ra)
                if _is_clear(cx, cy):
                    return cx, cy, True
        return bx, by, False

    def badge(
        self,
        bx: float,
        by: float,
        text: str,
        *,
        fill: str,
        stroke: str,
        fg: str,
        w: float = 18.0,
        h: float = 10.5,
        anchor: str | None = None,
        font_px: float = 5.8,
        rotate_deg: float | None = None,
    ) -> tuple[float, float]:
        """Draw a collision-free rectangular text badge (with optional manual wall rotation)."""
        est_w, _ = estimate_text_size(text, font_px, bold=True)
        h_pad = 9.5 if any(ch in text for ch in "↑↓↕→←") or len(text) >= 10 else 5.0
        eff_w = max(w, est_w + h_pad)
        eff_h = max(h, font_px * 1.65)
        fx, fy, shifted = self.find_free_badge_center(bx, by, eff_w, eff_h)
        self.layout.register_badge(fx, fy, eff_w, eff_h)
        if shifted:
            self.parts.append(
                f'  <line x1="{bx:.1f}" y1="{by:.1f}" x2="{fx:.1f}" y2="{fy:.1f}" '
                'stroke="#64748b" stroke-width="0.7" style="pointer-events:none;" />'
            )
            self.parts.append(
                f'  <circle cx="{bx:.1f}" cy="{by:.1f}" r="1.8" fill="{stroke}" '
                'style="pointer-events:none;" />'
            )
        a_attr = f' data-anchor="{anchor}"' if anchor else ""
        box_rot_attr = ""
        txt_rot_attr = ""
        if rotate_deg is not None:
            svg_ang = (-rotate_deg) % 360.0
            if abs(svg_ang) > 0.05 and abs(svg_ang - 360.0) > 0.05:
                box_rot_attr = f' transform="rotate({svg_ang:.1f} {fx:.1f} {fy:.1f})"'
            # Keep text auto-upright so labels are never rendered upside down
            readable_ang = (svg_ang + 180.0) % 360.0 if 90.0 < svg_ang < 270.0 else svg_ang
            if abs(readable_ang) > 0.05 and abs(readable_ang - 360.0) > 0.05:
                txt_rot_attr = f' transform="rotate({readable_ang:.1f} {fx:.1f} {fy:.1f})"'
        self.parts.append(
            f'  <rect{a_attr}{box_rot_attr} x="{fx - eff_w / 2:.1f}" y="{fy - eff_h / 2:.1f}" '
            f'width="{eff_w:.1f}" height="{eff_h:.1f}" fill="{fill}" stroke="{stroke}" '
            'stroke-width="1.35" rx="2" />'
        )
        if rotate_deg is not None:
            # Subtle base-mount indicator tick on the wall side (shows exact 0/90/180/270 facing)
            base_y = fy + eff_h / 2
            self.parts.append(
                f'  <line{box_rot_attr} x1="{fx - eff_w * 0.36:.1f}" y1="{base_y:.1f}" '
                f'x2="{fx + eff_w * 0.36:.1f}" y2="{base_y:.1f}" '
                f'stroke="{stroke}" stroke-width="2.4" style="pointer-events:none;" />'
            )
        self.parts.append(
            f'  <text{txt_rot_attr} x="{fx:.1f}" y="{fy + font_px * 0.36:.1f}" '
            f'text-anchor="middle" class="badge-txt" style="fill:{fg};font-size:{font_px:.1f}px;'
            f'font-weight:700;pointer-events:none;">{_esc(text)}</text>'
        )
        return fx, fy


def _render_rooms_wet_zones_and_furniture(ctx: _FloorplanCanvas) -> None:
    """Render Layers 1-3: interactive room polygons, optional lux heatmap, wet zones & fixtures."""
    building = ctx.result.design.building
    spatial = ctx.result.spatial
    discipline = ctx.discipline
    show_lux_heatmap = ctx.show_lux_heatmap
    scale = ctx.scale
    tx = ctx.tx
    ty = ctx.ty
    poly_points = ctx.poly_points
    parts = ctx.parts
    rooms = ctx.visible_rooms if ctx.visible_rooms is not None else building.rooms
    underlay = (
        ctx.visible_underlay_lines
        if ctx.visible_underlay_lines is not None
        else building.arch_underlay_lines
    )
    wet_zones = ctx.visible_wet_zones if ctx.visible_wet_zones is not None else spatial.wet_zones

    # 1. Room fills (interactive polygons for Pass-2 visual room override)
    for room in rooms:
        fill = "#f1f5f9" if room.is_wet_room else ("#f0fdf4" if room.is_outdoor else "#fafbfc")
        parts.append(
            f'  <polygon class="room-poly" data-layer="rooms" data-cad-layer="rooms" '
            f'data-room-id="{_esc(room.id)}" '
            f'data-room-type="{_esc(room.normalized_type.value)}" '
            f'data-room-label="{_esc(room.raw_label)}" '
            f'data-floor="{_esc(room.floor)}" '
            f'points="{poly_points(room.polygon_mm)}" '
            f'fill="{fill}" stroke="#cbd5e1" stroke-width="0.9" />'
        )

    # 1a. Muted 1:1 Architectural CAD Detail Underlay (stair treads, tracks, fixtures, columns)
    if underlay:
        parts.append(
            '  <g data-layer="arch_underlay" data-cad-layer="arch_underlay" stroke="#94a3b8" '
            'stroke-opacity="0.48" stroke-width="0.65" stroke-linecap="round" '
            'style="pointer-events:none;">'
        )
        for p0, p1 in underlay:
            parts.append(
                f'    <line x1="{tx(p0.x_mm):.1f}" y1="{ty(p0.y_mm):.1f}" '
                f'x2="{tx(p1.x_mm):.1f}" y2="{ty(p1.y_mm):.1f}" />'
            )
        parts.append("  </g>")

    # 1b. Optional 2D Working-Plane Photometric Lux Heatmap Overlay (E-101)
    if show_lux_heatmap and discipline in ("lighting", "combined"):
        try:
            hm_svg = render_lux_heatmap_svg_group(
                building,
                spatial.devices,
                tx=tx,
                ty=ty,
                scale_px_per_mm=scale,
                room_ids=ctx.visible_room_ids,
            )
            if hm_svg:
                s0 = len(parts)
                parts.append(hm_svg)
                _tag_svg_lines(parts, s0, {"data-layer": "heatmap", "data-cad-layer": "heatmap"})
        except Exception:
            _logger.debug("Skipping photometric lux heatmap overlay on error.", exc_info=True)

    # 2. BS 7671 Section 701 Wet Zones (Power & Combined sheets)
    if discipline in ("combined", "power"):
        s0 = len(parts)
        for wz in wet_zones:
            wz_rid = f' data-room-id="{_esc(wz.room_id)}"' if wz.room_id else ""
            for ring in wz.socket_exclusion_polygons_mm:
                parts.append(
                    f'    <polygon{wz_rid} points="{poly_points(ring)}" '
                    'fill="#fbb6ce" fill-opacity="0.26" stroke="#be185d" '
                    'stroke-width="1.1" stroke-dasharray="5,3" style="pointer-events:none;" />'
                )
            for ring in wz.zone_2_polygons_mm:
                parts.append(
                    f'    <polygon{wz_rid} points="{poly_points(ring)}" '
                    'fill="#fed7aa" fill-opacity="0.45" stroke="#c2410c" '
                    'stroke-width="1" style="pointer-events:none;" />'
                )
            for ring in wz.zone_0_polygons_mm:
                parts.append(
                    f'    <polygon{wz_rid} points="{poly_points(ring)}" '
                    'fill="#fecaca" fill-opacity="0.72" stroke="#dc2626" '
                    'stroke-width="1.3" style="pointer-events:none;" />'
                )
        if len(parts) > s0:
            parts.insert(s0, '  <g data-layer="wet_zones" data-cad-layer="wet_zones">')
            parts.append("  </g>")

    # 3. Plumbing fixtures & auto-detected architectural furniture outlines
    s0 = len(parts)
    for room in rooms:
        rm_rid = f' data-room-id="{_esc(room.id)}"' if room.id else ""
        for fixt in room.fixtures:
            parts.append(
                f'    <polygon{rm_rid} points="{poly_points(fixt.polygon_mm)}" '
                'fill="#e0f2fe" fill-opacity="0.6" stroke="#0284c7" '
                'stroke-width="0.9" style="pointer-events:none;" />'
            )
        for furn in room.furniture:
            if len(furn.polygon_mm) >= 3:
                parts.append(
                    f'    <polygon{rm_rid} points="{poly_points(furn.polygon_mm)}" '
                    'fill="#f1f5f9" fill-opacity="0.5" stroke="#94a3b8" '
                    'stroke-width="0.85" stroke-dasharray="3,2" style="pointer-events:none;" />'
                )
    if len(parts) > s0:
        parts.insert(s0, '  <g data-layer="furniture" data-cad-layer="furniture">')
        parts.append("  </g>")


def _render_walls_windows_and_doors(ctx: _FloorplanCanvas) -> None:
    """Render Layer 4: double-line masonry walls, glazed windows, and door swing arcs."""
    building = ctx.result.design.building
    scale = ctx.scale
    tx = ctx.tx
    ty = ctx.ty
    parts = ctx.parts
    walls = ctx.visible_walls if ctx.visible_walls is not None else building.walls
    windows = ctx.visible_windows if ctx.visible_windows is not None else building.windows
    doors = ctx.visible_doors if ctx.visible_doors is not None else building.doors

    # 4. AutoCAD-Style Double-Line Masonry Walls, Glazed Windows, and Quarter-Circle Door Swings
    ext_thick_px = max(4.4, min(11.0, 200.0 * scale))
    int_thick_px = max(2.4, min(6.5, 100.0 * scale))
    s_walls = len(parts)
    for wall in walls:
        wx1, wy1 = tx(wall.start.x_mm), ty(wall.start.y_mm)
        wx2, wy2 = tx(wall.end.x_mm), ty(wall.end.y_mm)
        if wall.is_exterior:
            parts.extend(
                _render_double_wall(wx1, wy1, wx2, wy2, ext_thick_px, "#cbd5e1", "#1e293b")
            )
        else:
            parts.extend(
                _render_double_wall(wx1, wy1, wx2, wy2, int_thick_px, "#e2e8f0", "#475569")
            )
    if len(parts) > s_walls:
        parts.insert(s_walls, '  <g data-layer="walls" data-cad-layer="walls">')
        parts.append("  </g>")

    # Architectural double-glazed windows (clean sill break + twin glass panes)
    s_open = len(parts)
    for win in windows:
        x1, y1 = tx(win.start.x_mm), ty(win.start.y_mm)
        x2, y2 = tx(win.end.x_mm), ty(win.end.y_mm)
        parts.append(
            f'    <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#ffffff" stroke-width="{ext_thick_px + 0.8:.1f}" '
            'style="pointer-events:none;" />'
        )
        parts.append(
            f'    <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            'stroke="#0284c7" stroke-width="2.6" style="pointer-events:none;" />'
        )
        parts.append(
            f'    <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            'stroke="#e0f2fe" stroke-width="1.0" style="pointer-events:none;" />'
        )

    # Architectural doors: sill opening gap + leaf + 90-degree quarter-circle swing arc
    for door in doors:
        hx, hy = door.hinge.x_mm, door.hinge.y_mm
        closed_rad = math.radians(door.angle_deg)
        cx_mm = hx + door.width_mm * math.cos(closed_rad)
        cy_mm = hy + door.width_mm * math.sin(closed_rad)
        open_ang = door.angle_deg + (90.0 if door.swing_dir == "ccw" else -90.0)
        open_rad = math.radians(open_ang)
        lx_mm = hx + door.width_mm * math.cos(open_rad)
        ly_mm = hy + door.width_mm * math.sin(open_rad)

        shx, shy = tx(hx), ty(hy)
        scx, scy = tx(cx_mm), ty(cy_mm)
        slx, sly = tx(lx_mm), ty(ly_mm)
        r_px = max(4.0, door.width_mm * scale)
        # Clear wall across door threshold
        parts.append(
            f'    <line x1="{shx:.1f}" y1="{shy:.1f}" x2="{scx:.1f}" y2="{scy:.1f}" '
            f'stroke="#fafbfc" stroke-width="{int_thick_px + 1.4:.1f}" '
            'style="pointer-events:none;" />'
        )
        # Door leaf
        parts.append(
            f'    <line x1="{shx:.1f}" y1="{shy:.1f}" x2="{slx:.1f}" y2="{sly:.1f}" '
            'stroke="#475569" stroke-width="1.5" style="pointer-events:none;" />'
        )
        # Quarter-circle swing arc (Y flipped -> ccw in architectural becomes sweep=0 in SVG)
        svg_sweep = 0 if door.swing_dir == "ccw" else 1
        parts.append(
            f'    <path d="M {scx:.1f} {scy:.1f} A {r_px:.1f} {r_px:.1f} 0 0 {svg_sweep} '
            f'{slx:.1f} {sly:.1f}" fill="none" stroke="#94a3b8" stroke-width="0.9" '
            'stroke-dasharray="3,2" style="pointer-events:none;" />'
        )
    if len(parts) > s_open:
        parts.insert(s_open, '  <g data-layer="openings" data-cad-layer="openings">')
        parts.append("  </g>")
