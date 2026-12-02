"""IEC 60617 SVG symbol primitives, double-wall renderer & discipline filters."""

from __future__ import annotations

import logging
import math
from typing import Literal

from cyelec.models.spatial import DeviceType, PlacedDevice

SvgDiscipline = Literal["combined", "lighting", "power", "elv"]

_LIGHTING_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.LINEAR_COVE,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.MIRROR_LIGHT,
        DeviceType.EXHAUST_FAN,
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.FAN_ISOLATOR_3P,
        DeviceType.EMERGENCY_LUMINAIRE,
        DeviceType.EXIT_SIGN,
        DeviceType.PIR_OCCUPANCY_SENSOR,
    }
)
_POWER_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SOCKET_TWIN,
        DeviceType.SHAVER_SOCKET,
        DeviceType.KITCHEN_FCU,
        DeviceType.SPLIT_AC,
        DeviceType.SHUTTER_SWITCH,
        DeviceType.HEAT_PUMP_OUTDOOR,
        DeviceType.HEAT_PUMP_HYDROBOX,
        DeviceType.UFH_MANIFOLD,
        DeviceType.ROOM_THERMOSTAT,
        DeviceType.VRV_OUTDOOR,
        DeviceType.VRV_INDOOR_ISOLATOR,
        DeviceType.WATER_BOOSTER_PUMP,
        DeviceType.GATE_MOTOR,
        DeviceType.EV_WALLBOX,
        DeviceType.POOL_SUB_DB,
        DeviceType.COOKER_CONTROL_UNIT,
        DeviceType.COOKER_OUTLET,
        DeviceType.OVEN_OUTLET,
        DeviceType.APPLIANCE_OUTLET,
        DeviceType.WATER_HEATER_DP_SWITCH,
        DeviceType.WATER_HEATER_ISOLATOR,
        DeviceType.HEATER_DP_SWITCH,
        DeviceType.BOILER_ISOLATOR,
        DeviceType.TOWEL_RAIL_FCU,
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
    }
)
_ELV_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.TELECOM_CABINET,
        DeviceType.DATA_RJ45,
        DeviceType.TV_OUTLET,
        DeviceType.TV_ANTENNA_RISER,
        DeviceType.WIFI_AP,
        DeviceType.INTERCOM_OUTDOOR,
        DeviceType.INTERCOM_INDOOR,
        DeviceType.ALARM_PANEL,
        DeviceType.ALARM_PIR,
        DeviceType.ALARM_KEYPAD,
        DeviceType.ALARM_SIREN,
        DeviceType.CCTV_CAMERA,
        DeviceType.SMOKE_DETECTOR,
        DeviceType.HEAT_DETECTOR,
        DeviceType.FIRE_ALARM_PANEL,
        DeviceType.FIRE_CALL_POINT,
        DeviceType.FIRE_SOUNDER,
        DeviceType.KNX_KEYPAD,
    }
)


_logger = logging.getLogger(__name__)


def _chain_nearest_neighbor(
    devs: list[PlacedDevice],
    start_xy_mm: tuple[float, float],
) -> list[PlacedDevice]:
    """Order devices by nearest-neighbor starting closest to start_xy_mm for tidy loop arcs."""
    if len(devs) <= 1:
        return list(devs)
    rem = list(devs)
    first_i = min(
        range(len(rem)),
        key=lambda i: math.hypot(
            rem[i].location_mm.x_mm - start_xy_mm[0],
            rem[i].location_mm.y_mm - start_xy_mm[1],
        ),
    )
    ordered = [rem.pop(first_i)]
    while rem:
        last = ordered[-1].location_mm
        nxt_i = min(
            range(len(rem)),
            key=lambda i: math.hypot(
                rem[i].location_mm.x_mm - last.x_mm,
                rem[i].location_mm.y_mm - last.y_mm,
            ),
        )
        ordered.append(rem.pop(nxt_i))
    return ordered


def _render_double_wall(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    thickness_px: float,
    fill_color: str,
    edge_color: str,
) -> list[str]:
    """Render an architectural double-line masonry wall band with crisp outer edges."""
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 0.8:
        return []
    nx, ny = (-dy / length) * (thickness_px * 0.5), (dx / length) * (thickness_px * 0.5)
    p1 = (x1 + nx, y1 + ny)
    p2 = (x2 + nx, y2 + ny)
    p3 = (x2 - nx, y2 - ny)
    p4 = (x1 - nx, y1 - ny)
    pts = (
        f"{p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f} "
        f"{p3[0]:.1f},{p3[1]:.1f} {p4[0]:.1f},{p4[1]:.1f}"
    )
    return [
        (
            f'  <polygon points="{pts}" fill="{fill_color}" stroke="{edge_color}" '
            'stroke-width="0.95" stroke-linejoin="miter" style="pointer-events:none;" />'
        )
    ]


def _render_iec_switch(
    dx: float,
    dy: float,
    *,
    switch_type: str,
    is_dimmer: bool,
) -> list[str]:
    """Render authentic IEC 60617 / Cyprus switch symbol (1G1W, 2G1W, 1G2W αλέ-ρετούρ, Dimmer)."""
    stroke = "#15803d"
    fill = "#d9f99d" if is_dimmer else "#ffffff"
    out: list[str] = [
        f'  <circle cx="{dx:.1f}" cy="{dy:.1f}" r="3.4" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="1.45" />'
    ]
    st_up = switch_type.upper()
    if "INT" in st_up:
        # IEC 60617 Intermediate (1G-INT / cross-switch): 4 diagonal opposing stems + ticks
        for sx_d, sy_d in ((1.0, -1.0), (-1.0, 1.0), (-1.0, -1.0), (1.0, 1.0)):
            x1, y1 = dx + sx_d * 2.2, dy + sy_d * 2.4
            x2, y2 = dx + sx_d * 6.8, dy + sy_d * 7.4
            out.append(
                f'  <line x1="{x1:.1f}" y1="{y1:.1f}" '
                f'x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="1.3" />'
            )
            # Short perpendicular tick at tip
            tx_p, ty_p = -sy_d * 1.8, sx_d * 1.8
            out.append(
                f'  <line x1="{x2 - tx_p:.1f}" y1="{y2 - ty_p:.1f}" '
                f'x2="{x2 + tx_p:.1f}" y2="{y2 + ty_p:.1f}" stroke="{stroke}" stroke-width="1.2" />'
            )
    elif "2W" in st_up:
        # Authentic IEC 60617 2-way (αλέ-ρετούρ): opposing angled actuator stems with ticks
        out.append(
            f'  <line x1="{dx + 2.2:.1f}" y1="{dy - 2.6:.1f}" '
            f'x2="{dx + 7.2:.1f}" y2="{dy - 8.2:.1f}" stroke="{stroke}" stroke-width="1.35" />'
        )
        out.append(
            f'  <line x1="{dx + 5.2:.1f}" y1="{dy - 9.2:.1f}" '
            f'x2="{dx + 8.6:.1f}" y2="{dy - 6.8:.1f}" stroke="{stroke}" stroke-width="1.3" />'
        )
        out.append(
            f'  <line x1="{dx - 2.2:.1f}" y1="{dy + 2.6:.1f}" '
            f'x2="{dx - 7.2:.1f}" y2="{dy + 8.2:.1f}" stroke="{stroke}" stroke-width="1.35" />'
        )
        out.append(
            f'  <line x1="{dx - 5.2:.1f}" y1="{dy + 9.2:.1f}" '
            f'x2="{dx - 8.6:.1f}" y2="{dy + 6.8:.1f}" stroke="{stroke}" stroke-width="1.3" />'
        )
    elif "2G" in st_up:
        # 2-Gang switch: angled stem with twin parallel ticks
        out.append(
            f'  <line x1="{dx + 2.2:.1f}" y1="{dy - 2.6:.1f}" '
            f'x2="{dx + 7.8:.1f}" y2="{dy - 8.8:.1f}" stroke="{stroke}" stroke-width="1.35" />'
        )
        out.append(
            f'  <line x1="{dx + 4.4:.1f}" y1="{dy - 7.2:.1f}" '
            f'x2="{dx + 7.4:.1f}" y2="{dy - 4.8:.1f}" stroke="{stroke}" stroke-width="1.25" />'
        )
        out.append(
            f'  <line x1="{dx + 6.0:.1f}" y1="{dy - 9.2:.1f}" '
            f'x2="{dx + 9.0:.1f}" y2="{dy - 6.8:.1f}" stroke="{stroke}" stroke-width="1.25" />'
        )
    else:
        # 1G1W standard IEC switch: single angled stem + tick
        out.append(
            f'  <line x1="{dx + 2.2:.1f}" y1="{dy - 2.6:.1f}" '
            f'x2="{dx + 7.6:.1f}" y2="{dy - 8.4:.1f}" stroke="{stroke}" stroke-width="1.35" />'
        )
        out.append(
            f'  <line x1="{dx + 5.6:.1f}" y1="{dy - 9.4:.1f}" '
            f'x2="{dx + 8.8:.1f}" y2="{dy - 7.0:.1f}" stroke="{stroke}" stroke-width="1.3" />'
        )
    if is_dimmer:
        # Diagonal arrow across stem denoting rotary/LED dimmer
        out.append(
            f'  <line x1="{dx - 4.5:.1f}" y1="{dy + 3.5:.1f}" '
            f'x2="{dx + 5.5:.1f}" y2="{dy - 4.5:.1f}" stroke="#166534" stroke-width="1.15" />'
        )
    return out


def _render_iec_twin_socket(dx: float, dy: float, wall_angle_deg: float) -> list[str]:
    """Render authentic IEC 60617 / Cyprus twin 13A BS 1363 socket symbol oriented to wall."""
    # Map architectural wall angle (Y-up) into SVG screen angle (Y-down)
    rad = math.radians(-wall_angle_deg)
    # Normal unit vector pointing off wall
    nx, ny = -math.sin(rad), math.cos(rad)
    tx_u, ty_u = math.cos(rad), math.sin(rad)
    stroke = "#0f766e"
    # Base tick + stem + semicircular arc + twin bars (2x13A)
    r = 4.2
    cx, cy = dx + nx * 4.5, dy + ny * 4.5
    p_l = (cx - tx_u * r, cy - ty_u * r)
    p_r = (cx + tx_u * r, cy + ty_u * r)
    stem_end = (dx + nx * 9.5, dy + ny * 9.5)
    b1_a = (dx + nx * 6.8 - tx_u * 2.5, dy + ny * 6.8 - ty_u * 2.5)
    b1_b = (dx + nx * 6.8 + tx_u * 2.5, dy + ny * 6.8 + ty_u * 2.5)
    b2_a = (dx + nx * 8.9 - tx_u * 2.5, dy + ny * 8.9 - ty_u * 2.5)
    b2_b = (dx + nx * 8.9 + tx_u * 2.5, dy + ny * 8.9 + ty_u * 2.5)
    return [
        (
            f'  <path d="M {p_l[0]:.1f} {p_l[1]:.1f} A {r:.1f} {r:.1f} 0 0 1 '
            f'{p_r[0]:.1f} {p_r[1]:.1f}" fill="#ccfbf1" fill-opacity="0.7" '
            f'stroke="{stroke}" stroke-width="1.45" />'
        ),
        (
            f'  <line x1="{dx:.1f}" y1="{dy:.1f}" x2="{stem_end[0]:.1f}" '
            f'y2="{stem_end[1]:.1f}" stroke="{stroke}" stroke-width="1.35" />'
        ),
        (
            f'  <line x1="{b1_a[0]:.1f}" y1="{b1_a[1]:.1f}" x2="{b1_b[0]:.1f}" '
            f'y2="{b1_b[1]:.1f}" stroke="{stroke}" stroke-width="1.25" />'
        ),
        (
            f'  <line x1="{b2_a[0]:.1f}" y1="{b2_a[1]:.1f}" x2="{b2_b[0]:.1f}" '
            f'y2="{b2_b[1]:.1f}" stroke="{stroke}" stroke-width="1.25" />'
        ),
    ]
