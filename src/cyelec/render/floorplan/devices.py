"""SVG electrical device symbol renderer with collision-free tag placement."""

from __future__ import annotations

import math

from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.render.floorplan.canvas import _FloorplanCanvas
from cyelec.render.floorplan.symbols import (
    _ELV_TYPES,
    _LIGHTING_TYPES,
    _render_iec_switch,
    _render_iec_twin_socket,
)
from cyelec.render.i18n import localize_room_label
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines
from cyelec.render.text_fit import (
    svg_text_mask,
    wrap_text_to_width,
)


def _device_layer_name(dt: DeviceType) -> str:
    if dt in _LIGHTING_TYPES:
        return "lighting"
    if dt in _ELV_TYPES:
        return "elv"
    return "power"


def _render_placed_devices_and_tags(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
) -> None:
    """Render Layer 8: IEC 60617 / Cyprus device symbols, room labels & de-collided circuit tags."""
    building = ctx.result.design.building
    discipline = ctx.discipline
    layout = ctx.layout
    tx = ctx.tx
    ty = ctx.ty
    _badge = ctx.badge
    parts = ctx.parts
    deferred_tags = ctx.deferred_tags
    # 8. Placed Electrical Devices (Authentic IEC 60617 / Cyprus Symbols)
    for dev in active_devices:
        dx = tx(dev.location_mm.x_mm)
        dy = ty(dev.location_mm.y_mm)
        cid = dev.circuit_id or "?"
        cid_attr = dev.circuit_id or ""
        dt = dev.device_type
        s_dev = len(parts)
        if dt == DeviceType.LUMINAIRE:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="5.6" '
                'fill="#fefce8" stroke="#92400e" stroke-width="1.45" />'
            )
            parts.append(
                f'  <line x1="{dx - 3.9:.1f}" y1="{dy - 3.9:.1f}" '
                f'x2="{dx + 3.9:.1f}" y2="{dy + 3.9:.1f}" stroke="#92400e" stroke-width="1.2" />'
            )
            parts.append(
                f'  <line x1="{dx - 3.9:.1f}" y1="{dy + 3.9:.1f}" '
                f'x2="{dx + 3.9:.1f}" y2="{dy - 3.9:.1f}" stroke="#92400e" stroke-width="1.2" />'
            )
            if discipline == "lighting" and dev.switch_group:
                deferred_tags.append((dx, dy, f"{cid}({dev.switch_group})", "#78350f", cid_attr))
        elif dt == DeviceType.PENDANT_LIGHT:
            layout.register_obstacle((dx - 8.0, dy - 8.0, dx + 8.0, dy + 8.0))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="7.0" '
                'fill="#fef08a" stroke="#92400e" stroke-width="1.5" />'
            )
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="3.2" '
                'fill="#f59e0b" stroke="#78350f" stroke-width="1.0" />'
            )
            if discipline == "lighting":
                deferred_tags.append((dx, dy, "PD", "#78350f", cid_attr))
        elif dt == DeviceType.OUTDOOR_PIR_LIGHT:
            _badge(dx, dy, "PIR-L", fill="#fef3c7", stroke="#d97706", fg="#92400e", w=24.0)
        elif dt == DeviceType.GARDEN_BOLLARD:
            layout.register_obstacle((dx - 6.0, dy - 6.0, dx + 6.0, dy + 6.0))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="4.6" '
                'fill="#fde68a" stroke="#b45309" stroke-width="1.4" />'
            )
            deferred_tags.append((dx, dy, "BOL", "#92400e", cid_attr))
        elif dt == DeviceType.MIRROR_LIGHT:
            layout.register_obstacle((dx - 7.0, dy - 5.0, dx + 7.0, dy + 5.0))
            parts.append(
                f'  <rect x="{dx - 6:.1f}" y="{dy - 3.2:.1f}" width="12" height="6.4" '
                'fill="#fef08a" stroke="#a16207" stroke-width="1.35" rx="1.5" />'
            )
            deferred_tags.append((dx, dy, "ML(b)", "#92400e", cid_attr))
        elif dt == DeviceType.WALL_SCONCE:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="4.8" '
                'fill="#fde68a" stroke="#b45309" stroke-width="1.45" />'
            )
            parts.append(
                f'  <line x1="{dx - 4.8:.1f}" y1="{dy:.1f}" x2="{dx + 4.8:.1f}" y2="{dy:.1f}" '
                'stroke="#92400e" stroke-width="1.2" />'
            )
            if discipline == "lighting":
                deferred_tags.append(
                    (dx, dy, f"WS({dev.switch_group or 'b'})", "#92400e", cid_attr)
                )
        elif dt == DeviceType.EXHAUST_FAN:
            _badge(dx, dy, "EF", fill="#e0f2fe", stroke="#0369a1", fg="#0369a1", w=15.0, h=11.0)
        elif dt in (DeviceType.SWITCH, DeviceType.DIMMER_SWITCH):
            layout.register_obstacle((dx - 7.0, dy - 8.5, dx + 8.5, dy + 7.5))
            st = dev.switch_type or ("DIM" if dt == DeviceType.DIMMER_SWITCH else "1G1W")
            parts.extend(
                _render_iec_switch(
                    dx,
                    dy,
                    switch_type=st,
                    is_dimmer=(dt == DeviceType.DIMMER_SWITCH),
                )
            )
            if discipline == "lighting":
                grp = dev.switch_group or "a"
                deferred_tags.append((dx, dy, f"{st}({grp})", "#166534", cid_attr))
        elif dt == DeviceType.FAN_ISOLATOR_3P:
            layout.register_obstacle((dx - 6.0, dy - 6.0, dx + 6.0, dy + 6.0))
            parts.append(
                f'  <rect x="{dx - 4.8:.1f}" y="{dy - 4.8:.1f}" width="9.6" height="9.6" '
                'fill="#dcfce7" stroke="#166534" stroke-width="1.35" />'
            )
            parts.append(
                f'  <line x1="{dx - 3.2:.1f}" y1="{dy + 3.2:.1f}" '
                f'x2="{dx + 3.2:.1f}" y2="{dy - 3.2:.1f}" stroke="#166534" stroke-width="1.15" />'
            )
            deferred_tags.append((dx, dy, "3P-FAN", "#166534", cid_attr))
        elif dt == DeviceType.SOCKET_TWIN:
            layout.register_obstacle((dx - 7.0, dy - 7.0, dx + 7.0, dy + 7.0))
            parts.extend(_render_iec_twin_socket(dx, dy, dev.wall_angle_deg))
        elif dt == DeviceType.SPLIT_AC:
            fx, fy = _badge(dx, dy, "AC", fill="#ebf8ff", stroke="#2b6cb0", fg="#2b6cb0", w=18.0)
            deferred_tags.append((fx, fy, cid, "#1d4ed8", cid_attr))
        elif dt == DeviceType.COOKER_CONTROL_UNIT:
            _badge(dx, dy, "CCU", fill="#fee2e2", stroke="#b91c1c", fg="#991b1b", w=20.0)
        elif dt == DeviceType.WATER_HEATER_DP_SWITCH:
            _badge(dx, dy, "WH", fill="#ffedd5", stroke="#c2410c", fg="#9a3412", w=17.0)
        elif dt == DeviceType.HEATER_DP_SWITCH:
            _badge(dx, dy, "HTR", fill="#fff7ed", stroke="#ea580c", fg="#9a3412", w=20.0)
        elif dt == DeviceType.BOILER_ISOLATOR:
            _badge(dx, dy, "BLR", fill="#fef2f2", stroke="#dc2626", fg="#991b1b", w=20.0)
        elif dt == DeviceType.TOWEL_RAIL_FCU:
            _badge(dx, dy, "TR", fill="#fff1f2", stroke="#e11d48", fg="#9f1239", w=16.0)
        elif dt == DeviceType.SHUTTER_SWITCH:
            _badge(dx, dy, "SH", fill="#e0e7ff", stroke="#4338ca", fg="#312e81", w=16.0)
        elif dt == DeviceType.KITCHEN_FCU:
            _badge(dx, dy, "SFCU", fill="#fce7f3", stroke="#be185d", fg="#831843", w=22.0)
        elif dt == DeviceType.ROOM_THERMOSTAT:
            _badge(dx, dy, "T", fill="#fff7ed", stroke="#ea580c", fg="#9a3412", w=12.0, h=11.0)
        elif dt in (DeviceType.HEAT_PUMP_OUTDOOR, DeviceType.VRV_OUTDOOR):
            lbl = "HP-3P" if dt == DeviceType.HEAT_PUMP_OUTDOOR else "VRV"
            _badge(dx, dy, lbl, fill="#dbeafe", stroke="#1d4ed8", fg="#1e3a8a", w=26.0, h=13.0)
        elif dt in (
            DeviceType.HEAT_PUMP_HYDROBOX,
            DeviceType.UFH_MANIFOLD,
            DeviceType.VRV_INDOOR_ISOLATOR,
        ):
            lbl = (
                "HYDRO"
                if dt == DeviceType.HEAT_PUMP_HYDROBOX
                else ("UFH" if dt == DeviceType.UFH_MANIFOLD else "FCU")
            )
            _badge(dx, dy, lbl, fill="#e0f2fe", stroke="#0284c7", fg="#075985", w=22.0, h=11.5)
        elif dt == DeviceType.WATER_BOOSTER_PUMP:
            _badge(dx, dy, "WP", fill="#cffafe", stroke="#0891b2", fg="#155e75", w=18.0)
        elif dt == DeviceType.GATE_MOTOR:
            _badge(dx, dy, "GATE", fill="#f3e8ff", stroke="#7e22ce", fg="#581c87", w=24.0)
        elif dt == DeviceType.EV_WALLBOX:
            _badge(dx, dy, "EV", fill="#dcfce7", stroke="#15803d", fg="#14532d", w=22.0, h=12.0)
        elif dt == DeviceType.POOL_SUB_DB:
            _badge(dx, dy, "POOL", fill="#bae6fd", stroke="#0369a1", fg="#0c4a6e", w=24.0, h=12.0)
        elif dt == DeviceType.EAC_METER_CABINET:
            _badge(
                dx,
                dy,
                "EAC-MC",
                fill="#dbeafe",
                stroke="#1e40af",
                fg="#1e3a8a",
                w=30.0,
                h=14.0,
                anchor="meter",
            )
        elif dt == DeviceType.EARTH_PIT:
            _badge(
                dx,
                dy,
                "EP",
                fill="#dcfce7",
                stroke="#15803d",
                fg="#14532d",
                w=16.0,
                h=13.0,
                anchor="earth_pit",
            )
        elif dt == DeviceType.TELECOM_CABINET:
            _badge(
                dx,
                dy,
                "9U-IT",
                fill="#dbeafe",
                stroke="#1d4ed8",
                fg="#1e3a8a",
                w=28.0,
                h=14.0,
                anchor="telecom",
            )
        elif dt == DeviceType.DATA_RJ45:
            _badge(dx, dy, "RJ45", fill="#eff6ff", stroke="#2563eb", fg="#1d4ed8", w=22.0)
        elif dt == DeviceType.TV_OUTLET:
            _badge(dx, dy, "TV", fill="#f0fdf4", stroke="#16a34a", fg="#166534", w=16.0)
        elif dt == DeviceType.TV_ANTENNA_RISER:
            _badge(dx, dy, "ANT↑", fill="#dcfce7", stroke="#15803d", fg="#14532d", w=24.0)
        elif dt == DeviceType.WIFI_AP:
            _badge(dx, dy, "AP", fill="#e0f2fe", stroke="#0284c7", fg="#0369a1", w=16.0, h=11.0)
        elif dt in (DeviceType.INTERCOM_OUTDOOR, DeviceType.INTERCOM_INDOOR):
            lbl = "V-OUT" if dt == DeviceType.INTERCOM_OUTDOOR else "V-MON"
            _badge(dx, dy, lbl, fill="#eef2ff", stroke="#4f46e5", fg="#3730a3", w=26.0)
        elif dt in (
            DeviceType.ALARM_PANEL,
            DeviceType.ALARM_KEYPAD,
            DeviceType.ALARM_PIR,
            DeviceType.ALARM_SIREN,
        ):
            lbl_map = {
                DeviceType.ALARM_PANEL: "ALM",
                DeviceType.ALARM_KEYPAD: "KP",
                DeviceType.ALARM_PIR: "PIR",
                DeviceType.ALARM_SIREN: "SIR",
            }
            _badge(dx, dy, lbl_map[dt], fill="#fef2f2", stroke="#dc2626", fg="#991b1b", w=20.0)
        elif dt == DeviceType.CCTV_CAMERA:
            _badge(dx, dy, "CAM", fill="#f1f5f9", stroke="#334155", fg="#0f172a", w=22.0)
        elif dt in (DeviceType.SMOKE_DETECTOR, DeviceType.HEAT_DETECTOR):
            lbl = "SD" if dt == DeviceType.SMOKE_DETECTOR else "HD"
            _badge(dx, dy, lbl, fill="#fee2e2", stroke="#dc2626", fg="#991b1b", w=16.0, h=11.0)
        elif dt == DeviceType.EMERGENCY_LUMINAIRE:
            _badge(dx, dy, "EM", fill="#dcfce7", stroke="#15803d", fg="#14532d", w=17.0, h=11.0)
        elif dt == DeviceType.EXIT_SIGN:
            _badge(dx, dy, "EXIT", fill="#16a34a", stroke="#14532d", fg="#ffffff", w=23.0, h=11.5)
        elif dt == DeviceType.FIRE_ALARM_PANEL:
            _badge(dx, dy, "FACP", fill="#dc2626", stroke="#7f1d1d", fg="#ffffff", w=26.0, h=12.5)
        elif dt == DeviceType.FIRE_CALL_POINT:
            _badge(dx, dy, "MCP", fill="#fee2e2", stroke="#b91c1c", fg="#7f1d1d", w=20.0, h=11.0)
        elif dt == DeviceType.FIRE_SOUNDER:
            _badge(dx, dy, "SND", fill="#fecaca", stroke="#dc2626", fg="#7f1d1d", w=20.0, h=11.0)
        elif dt == DeviceType.SHAVER_SOCKET:
            _badge(dx, dy, "SHV", fill="#ccfbf1", stroke="#0f766e", fg="#115e59", w=20.0, h=11.0)
        elif dt == DeviceType.PIR_OCCUPANCY_SENSOR:
            _badge(dx, dy, "OCC", fill="#fef9c3", stroke="#854d0e", fg="#713f12", w=20.0, h=10.5)
        elif dt == DeviceType.KNX_KEYPAD:
            _badge(dx, dy, "KNX", fill="#dcfce7", stroke="#15803d", fg="#14532d", w=20.0)
        else:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <rect x="{dx - 5.5:.1f}" y="{dy - 5.5:.1f}" width="11" height="11" '
                'fill="#faf5ff" stroke="#6b46c1" stroke-width="1.5" />'
            )
            deferred_tags.append((dx, dy, cid, "#6b46c1", cid_attr))

        _tag_svg_lines(
            parts,
            s_dev,
            {
                "data-layer": _device_layer_name(dt),
                "data-device-id": dev.device_id,
                "data-device-type": dt.value,
                "data-room-id": dev.room_id,
                "data-circuit-id": cid_attr,
            },
        )

    # 8b. Place Room Bilingual Titles + Area via LabelLayoutEngine (avoiding DB1, badges & lights!)
    lang = ctx.result.design.report_language
    label_rooms = ctx.visible_rooms if ctx.visible_rooms is not None else building.rooms
    for room in label_rooms:
        c = room.centroid_mm()
        cx, cy = tx(c.x_mm), ty(c.y_mm)
        r_xs = [tx(p.x_mm) for p in room.polygon_mm]
        r_ys = [ty(p.y_mm) for p in room.polygon_mm]
        r_bbox = (min(r_xs), min(r_ys), max(r_xs), max(r_ys))
        room_px_w = max(32.0, (r_bbox[2] - r_bbox[0]) - 8.0)
        raw_lbl = localize_room_label(room.raw_label.strip(), room.normalized_type, lang)
        lbl_parts = (
            [p.strip() for p in raw_lbl.split(" / ") if p.strip()] if " / " in raw_lbl else []
        ) or [raw_lbl]
        # Full-length bilingual title: step the font down (8.2 -> 5.6 px) until each language
        # part fits one line (single-language labels: two lines); below the floor, extra
        # wrapped lines are added instead - the label is never truncated.
        line_budget = 2 if len(lbl_parts) == 1 else len(lbl_parts)
        lbl_fs = 8.2
        while True:
            lbl_lines = [
                ln for p in lbl_parts for ln in wrap_text_to_width(p, room_px_w, lbl_fs, bold=True)
            ]
            if len(lbl_lines) <= line_budget or lbl_fs <= 5.6:
                break
            lbl_fs = round(lbl_fs - 0.2, 2)
        area_txt = f"{room.area_m2:.1f} m²"
        spec_lines: list[tuple[str, float, bool]] = [(ln, lbl_fs, True) for ln in lbl_lines]
        spec_lines.append((area_txt, 7.2, False))

        blk_cx, _blk_top, line_boxes, used_callout = layout.place_multiline_block(
            cx, cy, spec_lines, room_bounds=r_bbox
        )
        s_rlbl = len(parts)
        if used_callout and math.hypot(blk_cx - cx, (line_boxes[0][1] + 5.0) - cy) > 26.0:
            # Subtle hairline callout connecting micro-room centroid to its shifted title
            parts.append(
                f'  <line x1="{cx:.1f}" y1="{cy:.1f}" '
                f'x2="{blk_cx:.1f}" y2="{line_boxes[0][3]:.1f}" '
                'stroke="#94a3b8" stroke-width="0.65" stroke-dasharray="2,2" '
                'style="pointer-events:none;" />'
            )
        for (txt_s, fs_s, is_title), lb in zip(spec_lines, line_boxes, strict=True):
            base_y = lb[1] + (lb[3] - lb[1]) * 0.80
            fs_r = round(fs_s, 1)
            parts.append(
                svg_text_mask(txt_s, blk_cx, base_y, fs_r, anchor="middle", bold=is_title, pad=1.2)
            )
            if is_title:
                parts.append(
                    f'  <text x="{blk_cx:.1f}" y="{base_y:.1f}" text-anchor="middle" '
                    f'class="room-lbl" style="font-size:{fs_r:.1f}px;">{_esc(txt_s)}</text>'
                )
            else:
                parts.append(
                    f'  <text x="{blk_cx:.1f}" y="{base_y:.1f}" text-anchor="middle" '
                    f'class="room-area">{_esc(txt_s)}</text>'
                )
        _tag_svg_lines(parts, s_rlbl, {"data-layer": "labels", "data-room-id": room.id})

    # 8c. Emit all deferred device & home-run tags via strict zero-overlap LabelLayoutEngine
    for tx0, ty0, t_str, t_col, t_cid in deferred_tags:
        placed = layout.place_point_tag(tx0, ty0, t_str, font_px=6.6, bold=True)
        s_tag = len(parts)
        if placed.needs_leader:
            parts.append(
                f'  <line x1="{placed.leader_start[0]:.1f}" y1="{placed.leader_start[1]:.1f}" '
                f'x2="{placed.leader_end[0]:.1f}" y2="{placed.leader_end[1]:.1f}" '
                'stroke="#64748b" stroke-width="0.7" style="pointer-events:none;" />'
            )
            parts.append(
                f'  <circle cx="{placed.leader_start[0]:.1f}" cy="{placed.leader_start[1]:.1f}" '
                'r="1.5" fill="#475569" style="pointer-events:none;" />'
            )
        style_attr = f' style="fill:{t_col};"' if t_col else ""
        parts.append(svg_text_mask(t_str, placed.text_x, placed.text_y, 6.6, bold=True, pad=1.0))
        parts.append(
            f'  <text x="{placed.text_x:.1f}" y="{placed.text_y:.1f}" '
            f'class="dev-tag"{style_attr}>{_esc(t_str)}</text>'
        )
        _tag_svg_lines(parts, s_tag, {"data-layer": "labels", "data-circuit-id": t_cid})
