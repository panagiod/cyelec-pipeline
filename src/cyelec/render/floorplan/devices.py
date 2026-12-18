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
from cyelec.render.layers import resolve_device_cad_layer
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


# (label, fill, stroke, fg, width, height, anchor)
_DEVICE_BADGE_SPECS: dict[DeviceType, tuple[str, str, str, str, float, float, str | None]] = {
    DeviceType.OUTDOOR_PIR_LIGHT: ("PIR-L", "#fef3c7", "#d97706", "#92400e", 24.0, 12.0, None),
    DeviceType.EXTERIOR_FACADE_LIGHT: ("EXT-L", "#fef3c7", "#b45309", "#78350f", 25.0, 12.0, None),
    DeviceType.EXHAUST_FAN: ("EF", "#e0f2fe", "#0369a1", "#0369a1", 15.0, 11.0, None),
    DeviceType.STAIRCASE_PUSHBUTTON: ("PB-T", "#dcfce7", "#15803d", "#14532d", 22.0, 11.0, None),
    DeviceType.EXTERIOR_SOCKET_IP65: ("EXT-S", "#e0f2fe", "#0284c7", "#0c4a6e", 25.0, 11.5, None),
    DeviceType.COOKER_CONTROL_UNIT: ("CCU", "#fee2e2", "#b91c1c", "#991b1b", 20.0, 12.0, None),
    DeviceType.WATER_HEATER_DP_SWITCH: ("WH", "#ffedd5", "#c2410c", "#9a3412", 17.0, 12.0, None),
    DeviceType.HEATER_DP_SWITCH: ("HTR", "#fff7ed", "#ea580c", "#9a3412", 20.0, 12.0, None),
    DeviceType.BOILER_ISOLATOR: ("BLR", "#fef2f2", "#dc2626", "#991b1b", 20.0, 12.0, None),
    DeviceType.TOWEL_RAIL_FCU: ("TR", "#fff1f2", "#e11d48", "#9f1239", 16.0, 12.0, None),
    DeviceType.SHUTTER_SWITCH: ("SH", "#e0e7ff", "#4338ca", "#312e81", 16.0, 12.0, None),
    DeviceType.KITCHEN_FCU: ("SFCU", "#fce7f3", "#be185d", "#831843", 22.0, 12.0, None),
    DeviceType.ROOM_THERMOSTAT: ("T", "#fff7ed", "#ea580c", "#9a3412", 12.0, 11.0, None),
    DeviceType.HEAT_PUMP_OUTDOOR: ("HP-3P", "#dbeafe", "#1d4ed8", "#1e3a8a", 26.0, 13.0, None),
    DeviceType.VRV_OUTDOOR: ("VRV", "#dbeafe", "#1d4ed8", "#1e3a8a", 26.0, 13.0, None),
    DeviceType.HEAT_PUMP_HYDROBOX: ("HYDRO", "#e0f2fe", "#0284c7", "#075985", 22.0, 11.5, None),
    DeviceType.UFH_MANIFOLD: ("UFH", "#e0f2fe", "#0284c7", "#075985", 22.0, 11.5, None),
    DeviceType.VRV_INDOOR_ISOLATOR: ("FCU", "#e0f2fe", "#0284c7", "#075985", 22.0, 11.5, None),
    DeviceType.WATER_BOOSTER_PUMP: ("WP", "#cffafe", "#0891b2", "#155e75", 18.0, 12.0, None),
    DeviceType.GATE_MOTOR: ("GATE", "#f3e8ff", "#7e22ce", "#581c87", 24.0, 12.0, None),
    DeviceType.EV_WALLBOX: ("EV", "#dcfce7", "#15803d", "#14532d", 22.0, 12.0, None),
    DeviceType.EV_SUB_DB: ("DB-EV", "#dcfce7", "#15803d", "#14532d", 28.0, 13.0, None),
    DeviceType.LIFT_ISOLATOR_3P: ("Q-LIFT", "#ede9fe", "#6d28d9", "#4c1d95", 30.0, 12.5, None),
    DeviceType.CO_JET_FAN: ("CO-FAN", "#ffedd5", "#c2410c", "#7c2d12", 30.0, 12.0, None),
    DeviceType.POOL_SUB_DB: ("POOL", "#bae6fd", "#0369a1", "#0c4a6e", 24.0, 12.0, None),
    DeviceType.EAC_METER_CABINET: ("EAC-MC", "#dbeafe", "#1e40af", "#1e3a8a", 30.0, 14.0, "meter"),
    DeviceType.EARTH_PIT: ("EP", "#dcfce7", "#15803d", "#14532d", 16.0, 13.0, "earth_pit"),
    DeviceType.TELECOM_CABINET: ("9U-IT", "#dbeafe", "#1d4ed8", "#1e3a8a", 28.0, 14.0, "telecom"),
    DeviceType.DATA_RJ45: ("RJ45", "#eff6ff", "#2563eb", "#1d4ed8", 22.0, 12.0, None),
    DeviceType.TV_OUTLET: ("TV", "#f0fdf4", "#16a34a", "#166534", 16.0, 12.0, None),
    DeviceType.TV_ANTENNA_RISER: ("ANT↑", "#dcfce7", "#15803d", "#14532d", 24.0, 12.0, None),
    DeviceType.WIFI_AP: ("AP", "#e0f2fe", "#0284c7", "#0369a1", 16.0, 11.0, None),
    DeviceType.INTERCOM_OUTDOOR: ("V-OUT", "#eef2ff", "#4f46e5", "#3730a3", 26.0, 12.0, None),
    DeviceType.INTERCOM_INDOOR: ("V-MON", "#eef2ff", "#4f46e5", "#3730a3", 26.0, 12.0, None),
    DeviceType.ALARM_PANEL: ("ALM", "#fef2f2", "#dc2626", "#991b1b", 20.0, 12.0, None),
    DeviceType.ALARM_KEYPAD: ("KP", "#fef2f2", "#dc2626", "#991b1b", 20.0, 12.0, None),
    DeviceType.ALARM_PIR: ("PIR", "#fef2f2", "#dc2626", "#991b1b", 20.0, 12.0, None),
    DeviceType.ALARM_SIREN: ("SIR", "#fef2f2", "#dc2626", "#991b1b", 20.0, 12.0, None),
    DeviceType.CCTV_CAMERA: ("CAM", "#f1f5f9", "#334155", "#0f172a", 22.0, 12.0, None),
    DeviceType.SMOKE_DETECTOR: ("SD", "#fee2e2", "#dc2626", "#991b1b", 16.0, 11.0, None),
    DeviceType.HEAT_DETECTOR: ("HD", "#fee2e2", "#dc2626", "#991b1b", 16.0, 11.0, None),
    DeviceType.EMERGENCY_LUMINAIRE: ("EM", "#dcfce7", "#15803d", "#14532d", 17.0, 11.0, None),
    DeviceType.EXIT_SIGN: ("EXIT", "#16a34a", "#14532d", "#ffffff", 23.0, 11.5, None),
    DeviceType.FIRE_ALARM_PANEL: ("FACP", "#dc2626", "#7f1d1d", "#ffffff", 26.0, 12.5, None),
    DeviceType.FIRE_CALL_POINT: ("MCP", "#fee2e2", "#b91c1c", "#7f1d1d", 20.0, 11.0, None),
    DeviceType.FIRE_SOUNDER: ("SND", "#fecaca", "#dc2626", "#7f1d1d", 20.0, 11.0, None),
    DeviceType.SHAVER_SOCKET: ("SHV", "#ccfbf1", "#0f766e", "#115e59", 20.0, 11.0, None),
    DeviceType.PIR_OCCUPANCY_SENSOR: ("OCC", "#fef9c3", "#854d0e", "#713f12", 20.0, 10.5, None),
    DeviceType.KNX_KEYPAD: ("KNX", "#dcfce7", "#15803d", "#14532d", 20.0, 12.0, None),
}


def _render_placed_devices_and_tags(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
) -> None:
    """Render Layer 8: IEC 60617 / Cyprus device symbols, room labels & de-collided circuit tags."""
    discipline = ctx.discipline
    layout = ctx.layout
    tx = ctx.tx
    ty = ctx.ty
    _badge = ctx.badge
    parts = ctx.parts
    deferred_tags = ctx.deferred_tags
    from cyelec.solver.cyprus_tags import build_circuit_tag_map

    tag_style = ctx.result.design.circuit_tag_style
    tag_map = build_circuit_tag_map(ctx.result.design.circuits, tag_style, short=False)
    short_tag_map = build_circuit_tag_map(ctx.result.design.circuits, tag_style, short=True)
    is_cyprus_clean_power = (
        discipline == "power"
        and ctx.result.design.residential_brief.conduit_drafting_style == "cyprus_clean"
    )
    tagged_socket_pts: dict[str, list[tuple[float, float]]] = {}
    _power_direct_tag_types: frozenset[DeviceType] = frozenset(
        {
            DeviceType.COOKER_CONTROL_UNIT,
            DeviceType.WATER_HEATER_DP_SWITCH,
            DeviceType.HEATER_DP_SWITCH,
            DeviceType.BOILER_ISOLATOR,
            DeviceType.TOWEL_RAIL_FCU,
            DeviceType.WATER_BOOSTER_PUMP,
            DeviceType.EV_WALLBOX,
            DeviceType.GATE_MOTOR,
            DeviceType.HEAT_PUMP_OUTDOOR,
            DeviceType.VRV_OUTDOOR,
            DeviceType.LIFT_ISOLATOR_3P,
            DeviceType.CO_JET_FAN,
        }
    )

    # 8. Placed Electrical Devices (Authentic IEC 60617 / Cyprus Symbols — Full Colour)
    for dev in active_devices:
        dx = tx(dev.location_mm.x_mm)
        dy = ty(dev.location_mm.y_mm)
        cid_raw = dev.circuit_id or "?"
        cid_attr = dev.circuit_id or ""
        cid = tag_map.get(cid_attr, cid_raw)
        cid_short = short_tag_map.get(cid_attr, cid_raw)
        dt = dev.device_type
        s_dev = len(parts)
        rot_manual_deg = dev.wall_angle_deg if dev.rotation_is_manual else None
        norm_wall_ang = dev.wall_angle_deg % 360.0
        wall_rot_attr = (
            f' transform="rotate({-norm_wall_ang:.1f} {dx:.1f} {dy:.1f})"'
            if abs(norm_wall_ang) > 0.05 and abs(norm_wall_ang - 360.0) > 0.05
            else ""
        )
        custom_lbl = dev.label.strip()[:28] if (dev.label_is_custom and dev.label.strip()) else ""
        badge_spec = _DEVICE_BADGE_SPECS.get(dt)
        if badge_spec is not None:
            b_lbl, b_fill, b_stroke, b_fg, b_w, b_h, b_anchor = badge_spec
            inline_lbl = custom_lbl if (custom_lbl and len(custom_lbl) <= 12) else b_lbl
            fx_b, fy_b = _badge(
                dx,
                dy,
                inline_lbl,
                fill=b_fill,
                stroke=b_stroke,
                fg=b_fg,
                w=b_w,
                h=b_h,
                anchor=b_anchor,
                rotate_deg=rot_manual_deg,
            )
            if custom_lbl and len(custom_lbl) > 12:
                deferred_tags.append((fx_b, fy_b, custom_lbl, b_fg, cid_attr, dev.room_id))
            elif is_cyprus_clean_power and cid_attr:
                if dt == DeviceType.EXTERIOR_SOCKET_IP65:
                    deferred_tags.append(
                        (fx_b, fy_b, f"WP {cid_short}", "#0369a1", cid_attr, dev.room_id)
                    )
                elif dt in _power_direct_tag_types:
                    deferred_tags.append((fx_b, fy_b, cid, b_fg, cid_attr, dev.room_id))
        elif dt == DeviceType.DOORBELL_PUSHBUTTON:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="5.2" '
                'fill="#fef3c7" stroke="#b45309" stroke-width="1.45" />'
            )
            parts.append(
                f'  <text x="{dx:.1f}" y="{dy + 2.4:.1f}" text-anchor="middle" '
                'style="fill:#92400e;font-size:6.8px;font-weight:700;pointer-events:none;">B</text>'
            )
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#92400e", cid_attr, dev.room_id))
            elif discipline == "lighting" and cid_attr:
                deferred_tags.append((dx, dy, cid_short, "#92400e", cid_attr, dev.room_id))
        elif dt == DeviceType.LUMINAIRE:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            lum_rot = wall_rot_attr if dev.rotation_is_manual else ""
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="5.6" '
                'fill="#fefce8" stroke="#92400e" stroke-width="1.45" />'
            )
            parts.append(
                f'  <line{lum_rot} x1="{dx - 3.9:.1f}" y1="{dy - 3.9:.1f}" '
                f'x2="{dx + 3.9:.1f}" y2="{dy + 3.9:.1f}" stroke="#92400e" stroke-width="1.2" />'
            )
            parts.append(
                f'  <line{lum_rot} x1="{dx - 3.9:.1f}" y1="{dy + 3.9:.1f}" '
                f'x2="{dx + 3.9:.1f}" y2="{dy - 3.9:.1f}" stroke="#92400e" stroke-width="1.2" />'
            )
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#78350f", cid_attr, dev.room_id))
            elif discipline == "lighting" and dev.switch_group:
                deferred_tags.append(
                    (dx, dy, f"{cid_short}({dev.switch_group})", "#78350f", cid_attr, dev.room_id)
                )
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
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#78350f", cid_attr, dev.room_id))
            elif discipline == "lighting":
                pd_tag = f"PD({dev.switch_group})" if dev.switch_group else "PD"
                deferred_tags.append((dx, dy, pd_tag, "#78350f", cid_attr, dev.room_id))
        elif dt == DeviceType.GARDEN_BOLLARD:
            layout.register_obstacle((dx - 6.0, dy - 6.0, dx + 6.0, dy + 6.0))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="4.6" '
                'fill="#fde68a" stroke="#b45309" stroke-width="1.4" />'
            )
            bol_tag = custom_lbl or (f"BOL/{cid_short}" if cid_attr else "BOL")
            deferred_tags.append((dx, dy, bol_tag, "#92400e", cid_attr, dev.room_id))
        elif dt == DeviceType.MIRROR_LIGHT:
            layout.register_obstacle((dx - 7.0, dy - 7.0, dx + 7.0, dy + 7.0))
            parts.append(
                f'  <rect{wall_rot_attr} x="{dx - 6:.1f}" y="{dy - 3.2:.1f}" '
                'width="12" height="6.4" '
                'fill="#fef08a" stroke="#a16207" stroke-width="1.35" rx="1.5" />'
            )
            parts.append(
                f'  <line{wall_rot_attr} x1="{dx - 5.2:.1f}" y1="{dy + 3.2:.1f}" '
                f'x2="{dx + 5.2:.1f}" y2="{dy + 3.2:.1f}" stroke="#92400e" stroke-width="2.0" />'
            )
            deferred_tags.append((dx, dy, custom_lbl or "ML(b)", "#92400e", cid_attr, dev.room_id))
        elif dt == DeviceType.WALL_SCONCE:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="4.8" '
                'fill="#fde68a" stroke="#b45309" stroke-width="1.45" />'
            )
            parts.append(
                f'  <line{wall_rot_attr} x1="{dx - 5.2:.1f}" y1="{dy + 4.2:.1f}" '
                f'x2="{dx + 5.2:.1f}" y2="{dy + 4.2:.1f}" stroke="#92400e" stroke-width="1.9" />'
            )
            parts.append(
                f'  <line{wall_rot_attr} x1="{dx - 3.4:.1f}" y1="{dy - 2.6:.1f}" '
                f'x2="{dx + 3.4:.1f}" y2="{dy + 2.6:.1f}" stroke="#92400e" stroke-width="1.05" />'
            )
            parts.append(
                f'  <line{wall_rot_attr} x1="{dx - 3.4:.1f}" y1="{dy + 2.6:.1f}" '
                f'x2="{dx + 3.4:.1f}" y2="{dy - 2.6:.1f}" stroke="#92400e" stroke-width="1.05" />'
            )
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#92400e", cid_attr, dev.room_id))
            elif discipline == "lighting":
                deferred_tags.append(
                    (dx, dy, f"WS({dev.switch_group or 'b'})", "#92400e", cid_attr, dev.room_id)
                )
        elif dt in (DeviceType.SWITCH, DeviceType.DIMMER_SWITCH):
            layout.register_obstacle((dx - 7.0, dy - 8.5, dx + 8.5, dy + 7.5))
            st = dev.switch_type or ("DIM" if dt == DeviceType.DIMMER_SWITCH else "1G1W")
            parts.extend(
                _render_iec_switch(
                    dx,
                    dy,
                    switch_type=st,
                    is_dimmer=(dt == DeviceType.DIMMER_SWITCH),
                    wall_angle_deg=dev.wall_angle_deg,
                )
            )
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#166534", cid_attr, dev.room_id))
            elif discipline == "lighting":
                grp = dev.switch_group or "a"
                deferred_tags.append((dx, dy, f"{st}({grp})", "#166534", cid_attr, dev.room_id))
        elif dt == DeviceType.FAN_ISOLATOR_3P:
            layout.register_obstacle((dx - 6.0, dy - 6.0, dx + 6.0, dy + 6.0))
            parts.append(
                f'  <rect{wall_rot_attr} x="{dx - 4.8:.1f}" y="{dy - 4.8:.1f}" '
                'width="9.6" height="9.6" '
                'fill="#dcfce7" stroke="#166534" stroke-width="1.35" />'
            )
            parts.append(
                f'  <line{wall_rot_attr} x1="{dx - 3.2:.1f}" y1="{dy + 3.2:.1f}" '
                f'x2="{dx + 3.2:.1f}" y2="{dy - 3.2:.1f}" stroke="#166534" stroke-width="1.15" />'
            )
            deferred_tags.append(
                (dx, dy, custom_lbl or "3P-FAN", "#166534", cid_attr, dev.room_id)
            )
        elif dt == DeviceType.SOCKET_TWIN:
            layout.register_obstacle((dx - 7.0, dy - 7.0, dx + 7.0, dy + 7.0))
            parts.extend(_render_iec_twin_socket(dx, dy, dev.wall_angle_deg))
            if custom_lbl:
                deferred_tags.append((dx, dy, custom_lbl, "#0f766e", cid_attr, dev.room_id))
            elif is_cyprus_clean_power and cid_attr:
                prev_pts = tagged_socket_pts.setdefault(cid_attr, [])
                min_gap_px = 38.0 if len(active_devices) > 85 else 24.0
                if all(math.hypot(dx - px, dy - py) >= min_gap_px for px, py in prev_pts):
                    deferred_tags.append((dx, dy, cid_short, "#0f766e", cid_attr, dev.room_id))
                    prev_pts.append((dx, dy))
        elif dt == DeviceType.SPLIT_AC:
            ac_badge_lbl = custom_lbl if (custom_lbl and len(custom_lbl) <= 12) else "AC"
            fx, fy = _badge(
                dx,
                dy,
                ac_badge_lbl,
                fill="#ebf8ff",
                stroke="#2b6cb0",
                fg="#2b6cb0",
                w=18.0,
                rotate_deg=rot_manual_deg,
            )
            if custom_lbl and len(custom_lbl) > 12:
                deferred_tags.append((fx, fy, custom_lbl, "#1d4ed8", cid_attr, dev.room_id))
            elif cid_attr and ac_badge_lbl != cid:
                deferred_tags.append((fx, fy, cid, "#1d4ed8", cid_attr, dev.room_id))
        else:
            layout.register_obstacle((dx - 6.5, dy - 6.5, dx + 6.5, dy + 6.5))
            parts.append(
                f'  <rect{wall_rot_attr} x="{dx - 5.5:.1f}" y="{dy - 5.5:.1f}" '
                'width="11" height="11" '
                'fill="#faf5ff" stroke="#6b46c1" stroke-width="1.5" />'
            )
            deferred_tags.append((dx, dy, custom_lbl or cid, "#6b46c1", cid_attr, dev.room_id))

        dev_attrs = {
            "data-layer": _device_layer_name(dt),
            "data-cad-layer": resolve_device_cad_layer(
                dt,
                device_id=dev.device_id,
                cad_layers=ctx.result.design.cad_layers,
            ),
            "data-device-id": dev.device_id,
            "data-device-type": dt.value,
            "data-room-id": dev.room_id,
            "data-circuit-id": cid_attr,
            "data-wall-angle": f"{norm_wall_ang:.1f}",
        }
        if dev.rotation_is_manual:
            dev_attrs["data-rot-manual"] = "1"
        _tag_svg_lines(parts, s_dev, dev_attrs)

    # 8b. Place Room Bilingual Titles + Area via LabelLayoutEngine (avoiding DB1, badges & lights!)
    _render_room_titles(ctx)

    # 8c. Emit all deferred device & home-run tags via strict zero-overlap LabelLayoutEngine
    _render_deferred_device_tags(ctx)


def _render_room_titles(ctx: _FloorplanCanvas) -> None:
    """Render room titles and area captions via collision-free LabelLayoutEngine."""
    building = ctx.result.design.building
    layout = ctx.layout
    tx = ctx.tx
    ty = ctx.ty
    parts = ctx.parts
    lang = ctx.result.design.report_language
    label_rooms = ctx.visible_rooms if ctx.visible_rooms is not None else building.rooms
    for room in label_rooms:
        c = room.centroid_mm()
        cx, cy = tx(c.x_mm), ty(c.y_mm)
        r_xs = [tx(p.x_mm) for p in room.polygon_mm]
        r_ys = [ty(p.y_mm) for p in room.polygon_mm]
        r_bbox = (min(r_xs), min(r_ys), max(r_xs), max(r_ys))
        room_px_w = max(32.0, (r_bbox[2] - r_bbox[0]) - 8.0)
        raw_lbl = localize_room_label(
            room.raw_label.strip(),
            room.normalized_type,
            lang,
            is_custom=room.label_is_custom,
        )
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
        _tag_svg_lines(
            parts,
            s_rlbl,
            {"data-layer": "labels", "data-cad-layer": "labels_rooms", "data-room-id": room.id},
        )


def _render_deferred_device_tags(ctx: _FloorplanCanvas) -> None:
    """Emit all deferred device and home-run tags via strict zero-overlap LabelLayoutEngine."""
    layout = ctx.layout
    parts = ctx.parts
    for tx0, ty0, t_str, t_col, t_cid, t_rid in ctx.deferred_tags:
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
        tag_attrs: dict[str, str] = {
            "data-layer": "labels",
            "data-cad-layer": "labels_circuits",
            "data-circuit-id": t_cid,
        }
        if t_rid:
            tag_attrs["data-room-id"] = t_rid
        _tag_svg_lines(parts, s_tag, tag_attrs)
