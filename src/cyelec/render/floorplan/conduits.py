"""SVG homerun/chained conduit arcs, switch legs and DB/Sub-DB callout badges."""

from __future__ import annotations

import itertools
import math

from cyelec.models.electrical import CircuitCategory
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.render.floorplan.canvas import _FloorplanCanvas
from cyelec.render.floorplan.symbols import (
    _chain_nearest_neighbor,
)
from cyelec.render.label_layout import estimate_text_size
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines


def _render_conduits_and_wiring(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
    room_floor: dict[str, str],
    board_mm_by_id: dict[str, tuple[float, float]],
    board_id_by_floor: dict[str, str],
) -> None:
    """Render Layer 5: discipline home-run arrows, switch wiring arcs & loop conduits."""
    result = ctx.result
    building = result.design.building
    spatial = result.spatial
    discipline = ctx.discipline
    tx = ctx.tx
    ty = ctx.ty
    parts = ctx.parts
    # 5. Conduit / Circuit Representation (strictly grouped PER FLOOR so zero arcs jump floor gaps)
    cat_map = {c.spec.circuit_id: c.spec.category for c in result.design.circuits}
    board_map = {c.spec.circuit_id: c.spec.board_id for c in result.design.circuits}
    board_pts: dict[str, tuple[float, float]] = {
        bid: (tx(bx_mm), ty(by_mm)) for bid, (bx_mm, by_mm) in board_mm_by_id.items()
    }
    use_homerun = result.design.residential_brief.conduit_drafting_style == "homerun_arcs"
    deferred_tags = ctx.deferred_tags

    if discipline == "elv":
        s_elv = len(parts)
        smoke_by_flr: dict[str, list[PlacedDevice]] = {}
        for d in active_devices:
            if d.device_type in (
                DeviceType.SMOKE_DETECTOR,
                DeviceType.HEAT_DETECTOR,
                DeviceType.FIRE_ALARM_PANEL,
                DeviceType.FIRE_CALL_POINT,
                DeviceType.FIRE_SOUNDER,
            ):
                smoke_by_flr.setdefault(room_floor.get(d.room_id, "GF"), []).append(d)
        for flr, flr_smokes in smoke_by_flr.items():
            if len(flr_smokes) < 2:
                continue
            start_mm = board_mm_by_id.get(
                board_id_by_floor.get(flr, building.db_anchor.id),
                board_mm_by_id[building.db_anchor.id],
            )
            chain = _chain_nearest_neighbor(flr_smokes, start_mm)
            for a_d, b_d in itertools.pairwise(chain):
                if (
                    math.hypot(
                        b_d.location_mm.x_mm - a_d.location_mm.x_mm,
                        b_d.location_mm.y_mm - a_d.location_mm.y_mm,
                    )
                    > 8500.0
                ):
                    continue
                ax, ay = tx(a_d.location_mm.x_mm), ty(a_d.location_mm.y_mm)
                bx, by = tx(b_d.location_mm.x_mm), ty(b_d.location_mm.y_mm)
                ddx, ddy = bx - ax, by - ay
                dist = math.hypot(ddx, ddy)
                if dist >= 3.0:
                    cx = (ax + bx) * 0.5 - (ddy / dist) * (0.12 * dist)
                    cy = (ay + by) * 0.5 + (ddx / dist) * (0.12 * dist)
                    parts.append(
                        f'  <path d="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                        'fill="none" stroke="#dc2626" stroke-width="1.15" stroke-dasharray="5,3" '
                        'stroke-opacity="0.78" style="pointer-events:none;" />'
                    )
        knx_by_flr: dict[str, list[PlacedDevice]] = {}
        for d in active_devices:
            if d.device_type == DeviceType.KNX_KEYPAD:
                knx_by_flr.setdefault(room_floor.get(d.room_id, "GF"), []).append(d)
        for flr, flr_knx in knx_by_flr.items():
            if len(flr_knx) < 2:
                continue
            start_mm = board_mm_by_id.get(
                board_id_by_floor.get(flr, building.db_anchor.id),
                board_mm_by_id[building.db_anchor.id],
            )
            chain = _chain_nearest_neighbor(flr_knx, start_mm)
            for a_d, b_d in itertools.pairwise(chain):
                if (
                    math.hypot(
                        b_d.location_mm.x_mm - a_d.location_mm.x_mm,
                        b_d.location_mm.y_mm - a_d.location_mm.y_mm,
                    )
                    > 8500.0
                ):
                    continue
                ax, ay = tx(a_d.location_mm.x_mm), ty(a_d.location_mm.y_mm)
                bx, by = tx(b_d.location_mm.x_mm), ty(b_d.location_mm.y_mm)
                ddx, ddy = bx - ax, by - ay
                dist = math.hypot(ddx, ddy)
                if dist >= 3.0:
                    cx = (ax + bx) * 0.5 + (ddy / dist) * (0.12 * dist)
                    cy = (ay + by) * 0.5 - (ddx / dist) * (0.12 * dist)
                    parts.append(
                        f'  <path d="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                        'fill="none" stroke="#16a34a" stroke-width="1.2" stroke-dasharray="3,2" '
                        'stroke-opacity="0.82" style="pointer-events:none;" />'
                    )
        rack = next(
            (d for d in active_devices if d.device_type == DeviceType.TELECOM_CABINET), None
        )
        if rack is not None:
            rack_flr = room_floor.get(rack.room_id, "GF")
            rx, ry = tx(rack.location_mm.x_mm), ty(rack.location_mm.y_mm)
            for ep in active_devices:
                if ep.device_type in (DeviceType.DATA_RJ45, DeviceType.WIFI_AP):
                    ep_flr = room_floor.get(ep.room_id, "GF")
                    if ep_flr == rack_flr:
                        tgt_x, tgt_y = rx, ry
                    else:
                        tgt_x, tgt_y = board_pts.get(
                            board_id_by_floor.get(ep_flr, building.db_anchor.id), (rx, ry)
                        )
                    ex, ey = tx(ep.location_mm.x_mm), ty(ep.location_mm.y_mm)
                    ddx, ddy = tgt_x - ex, tgt_y - ey
                    dist = math.hypot(ddx, ddy)
                    if dist > 20.0:
                        ux, uy = ddx / dist, ddy / dist
                        ax, ay = ex + ux * 18.0, ey + uy * 18.0
                        parts.append(
                            f'  <line x1="{ex:.1f}" y1="{ey:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" '
                            'stroke="#2563eb" stroke-width="0.95" stroke-opacity="0.65" '
                            'style="pointer-events:none;" />'
                        )
        _tag_svg_lines(parts, s_elv, {"data-layer": "conduits"})
    elif use_homerun:
        by_cid_flr: dict[tuple[str, str, bool], list[PlacedDevice]] = {}
        for dev in active_devices:
            if not dev.circuit_id or dev.circuit_id not in cat_map:
                continue
            if dev.device_type in (
                DeviceType.SWITCH,
                DeviceType.DIMMER_SWITCH,
                DeviceType.FAN_ISOLATOR_3P,
                DeviceType.EAC_METER_CABINET,
                DeviceType.EARTH_PIT,
            ):
                continue
            flr = room_floor.get(dev.room_id, "GF")
            is_ext = dev.device_type in (
                DeviceType.GARDEN_BOLLARD,
                DeviceType.OUTDOOR_PIR_LIGHT,
                DeviceType.GATE_MOTOR,
                DeviceType.POOL_SUB_DB,
                DeviceType.HEAT_PUMP_OUTDOOR,
                DeviceType.VRV_OUTDOOR,
                DeviceType.EV_WALLBOX,
            )
            by_cid_flr.setdefault((dev.circuit_id, flr, is_ext), []).append(dev)

        for (cid, flr, is_ext), c_devs in by_cid_flr.items():
            cat = cat_map.get(cid)
            is_lite = cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING)
            if discipline == "lighting" and not is_lite:
                continue
            if discipline == "power" and is_lite:
                continue
            c_stroke = (
                "#b7791f"
                if is_lite
                else (
                    "#0284c7"
                    if cat in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL)
                    else "#7c3aed"
                )
            )
            target_bid = board_id_by_floor.get(flr) or board_map.get(cid, building.db_anchor.id)
            db_mm = board_mm_by_id.get(target_bid, board_mm_by_id[building.db_anchor.id])
            db_x, db_y = board_pts.get(target_bid, board_pts[building.db_anchor.id])

            s_cid = len(parts)
            ordered = _chain_nearest_neighbor(c_devs, db_mm)
            fx, fy = tx(ordered[0].location_mm.x_mm), ty(ordered[0].location_mm.y_mm)
            ddx, ddy = db_x - fx, db_y - fy
            dist = math.hypot(ddx, ddy)
            if dist > 8.0:
                ux, uy = ddx / dist, ddy / dist
                hr_len = min(28.0, dist * 0.48)
                hx, hy = fx + ux * hr_len, fy + uy * hr_len
                px, py = -uy, ux
                b1x, b1y = hx - ux * 5.2 + px * 2.6, hy - uy * 5.2 + py * 2.6
                b2x, b2y = hx - ux * 5.2 - px * 2.6, hy - uy * 5.2 - py * 2.6
                parts.append(
                    f'  <line x1="{fx:.1f}" y1="{fy:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" '
                    f'stroke="{c_stroke}" stroke-width="1.25" style="pointer-events:none;" />'
                )
                pts_a = f"{hx:.1f},{hy:.1f} {b1x:.1f},{b1y:.1f} {b2x:.1f},{b2y:.1f}"
                parts.append(
                    f'  <polygon points="{pts_a}" fill="{c_stroke}" style="pointer-events:none;" />'
                )
                hr_target = target_bid if target_bid else building.db_anchor.id
                deferred_tags.append((hx, hy, f"{cid}→{hr_target}", c_stroke, cid))

            if not is_ext:
                for idx, (a_d, b_d) in enumerate(itertools.pairwise(ordered)):
                    d_mm = math.hypot(
                        b_d.location_mm.x_mm - a_d.location_mm.x_mm,
                        b_d.location_mm.y_mm - a_d.location_mm.y_mm,
                    )
                    if d_mm < 100.0 or d_mm > 6500.0:
                        continue
                    ax, ay = tx(a_d.location_mm.x_mm), ty(a_d.location_mm.y_mm)
                    bx, by = tx(b_d.location_mm.x_mm), ty(b_d.location_mm.y_mm)
                    ldx, ldy = bx - ax, by - ay
                    ldist = math.hypot(ldx, ldy)
                    if ldist < 4.0:
                        continue
                    bulge = (0.11 if idx % 2 == 0 else -0.11) * ldist
                    cx = (ax + bx) * 0.5 - (ldy / ldist) * bulge
                    cy = (ay + by) * 0.5 + (ldx / ldist) * bulge
                    parts.append(
                        f'  <path d="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                        f'fill="none" stroke="{c_stroke}" stroke-width="1.0" stroke-opacity="0.65" '
                        'style="pointer-events:none;" />'
                    )
            _tag_svg_lines(parts, s_cid, {"data-layer": "conduits", "data-circuit-id": cid})
    else:
        for rc in spatial.routed_circuits:
            cat = cat_map.get(rc.circuit_id)
            is_lite = cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING)
            if discipline == "lighting" and not is_lite:
                continue
            if discipline == "power" and is_lite:
                continue
            c_stroke = (
                "#b7791f"
                if is_lite
                else (
                    "#0284c7"
                    if cat in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL)
                    else "#7c3aed"
                )
            )
            s_rc = len(parts)
            for seg in rc.segments:
                parts.append(
                    f'  <line x1="{tx(seg.start_mm.x_mm):.1f}" y1="{ty(seg.start_mm.y_mm):.1f}" '
                    f'x2="{tx(seg.end_mm.x_mm):.1f}" y2="{ty(seg.end_mm.y_mm):.1f}" '
                    f'stroke="{c_stroke}" stroke-width="1.2" stroke-opacity="0.6" '
                    'style="pointer-events:none;" />'
                )
            _tag_svg_lines(
                parts, s_rc, {"data-layer": "conduits", "data-circuit-id": rc.circuit_id}
            )

    # 5b. Clean Local Chained Switch Arcs (ΣΥΡΜΑΤΩΣΕΙΣ) — NO Cross-Room Spider Webs!
    if discipline in ("combined", "lighting") and spatial.switch_legs:
        dev_by_id = {d.device_id: d for d in active_devices}
        chained_groups_done: set[tuple[str, str]] = set()
        for leg in spatial.switch_legs:
            sw_dev = dev_by_id.get(leg.switch_id)
            if sw_dev is None:
                continue
            sw_flr = room_floor.get(sw_dev.room_id, "GF")
            targets = [
                dev_by_id[tid]
                for tid in leg.target_device_ids
                if tid in dev_by_id and room_floor.get(dev_by_id[tid].room_id, "GF") == sw_flr
            ]
            if not targets:
                continue

            # Group targets by switch_group so group 'a' and group 'b' chain independently
            by_grp: dict[str, list[PlacedDevice]] = {}
            for t_d in targets:
                by_grp.setdefault(t_d.switch_group or "a", []).append(t_d)

            sw_xy = (sw_dev.location_mm.x_mm, sw_dev.location_mm.y_mm)
            sx, sy = tx(sw_xy[0]), ty(sw_xy[1])
            s_leg = len(parts)

            for grp_k, grp_targets in by_grp.items():
                grp_key = (sw_dev.room_id, grp_k)
                ordered_t = _chain_nearest_neighbor(grp_targets, sw_xy)

                # Always draw one clean arc from switch to its nearest luminaire in the group
                first_t = ordered_t[0]
                ex, ey = tx(first_t.location_mm.x_mm), ty(first_t.location_mm.y_mm)
                ddx, ddy = ex - sx, ey - sy
                dist = math.hypot(ddx, ddy)
                if dist >= 3.0:
                    bulge = 0.12 * dist
                    cx = (sx + ex) * 0.5 - (ddy / dist) * bulge
                    cy = (sy + ey) * 0.5 + (ddx / dist) * bulge
                    parts.append(
                        f'  <path d="M {sx:.1f} {sy:.1f} Q {cx:.1f} {cy:.1f} {ex:.1f} {ey:.1f}" '
                        'fill="none" stroke="#16a34a" stroke-width="1.05" '
                        'stroke-dasharray="4,2.5" stroke-opacity="0.82" '
                        'style="pointer-events:none;" />'
                    )

                # Chain remaining luminaires in this group ONCE (avoids 2-way double spider web!)
                if grp_key not in chained_groups_done:
                    chained_groups_done.add(grp_key)
                    for idx_c, (a_d, b_d) in enumerate(itertools.pairwise(ordered_t)):
                        ax, ay = tx(a_d.location_mm.x_mm), ty(a_d.location_mm.y_mm)
                        bx, by = tx(b_d.location_mm.x_mm), ty(b_d.location_mm.y_mm)
                        cdx, cdy = bx - ax, by - ay
                        cdist = math.hypot(cdx, cdy)
                        if cdist < 3.0:
                            continue
                        bulge = (0.11 if idx_c % 2 == 0 else -0.11) * cdist
                        cx = (ax + bx) * 0.5 - (cdy / cdist) * bulge
                        cy = (ay + by) * 0.5 + (cdx / cdist) * bulge
                        d_attr = f"M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}"
                        parts.append(
                            f'  <path d="{d_attr}" '
                            'fill="none" stroke="#16a34a" stroke-width="0.95" '
                            'stroke-dasharray="4,2.5" stroke-opacity="0.72" '
                            'style="pointer-events:none;" />'
                        )
            _tag_svg_lines(
                parts,
                s_leg,
                {
                    "data-layer": "conduits",
                    "data-circuit-id": leg.circuit_id or sw_dev.circuit_id or "",
                },
            )


def _render_db_and_subboard_badges(ctx: _FloorplanCanvas) -> None:
    """Render Layer 7: Main DB / MDB and secondary sub-board clickable badges."""
    building = ctx.result.design.building
    layout = ctx.layout
    tx = ctx.tx
    ty = ctx.ty
    _find_free_badge_center = ctx.find_free_badge_center
    parts = ctx.parts
    # 7. Distribution Board Anchor (DB1 / MDB) & Sub-Boards
    dbx = tx(building.db_anchor.location_mm.x_mm)
    dby = ty(building.db_anchor.location_mm.y_mm)
    db_w = max(28.0, estimate_text_size(building.db_anchor.id, 8.0, bold=True)[0] + 8.0)
    layout.register_badge(dbx, dby, db_w, 16.0)
    s_db = len(parts)
    parts.extend(
        [
            (
                f'  <rect class="txt-mask db-badge" data-db="true" data-anchor="db" '
                f'x="{dbx - db_w / 2:.1f}" y="{dby - 8:.1f}" '
                f'width="{db_w:.1f}" height="16" fill="#c53030" stroke="#742a2a" '
                'stroke-width="1.5" rx="2" />'
            ),
            (
                f'  <text x="{dbx:.1f}" y="{dby + 3:.1f}" text-anchor="middle" '
                'style="fill:#ffffff;font-size:8.0px;font-weight:700;pointer-events:none;">'
                f"{_esc(building.db_anchor.id)}</text>"
            ),
        ]
    )
    _tag_svg_lines(parts, s_db, {"data-layer": "power", "data-board-id": building.db_anchor.id})
    for sb in building.sub_boards:
        sbx = tx(sb.location_mm.x_mm)
        sby = ty(sb.location_mm.y_mm)
        sb_w = max(36.0, estimate_text_size(sb.board_id, 7.2, bold=True)[0] + 8.0)
        fx, fy, shifted = _find_free_badge_center(sbx, sby, sb_w, 16.0)
        layout.register_badge(fx, fy, sb_w, 16.0)
        s_sb = len(parts)
        if shifted:
            parts.append(
                f'  <line x1="{sbx:.1f}" y1="{sby:.1f}" x2="{fx:.1f}" y2="{fy:.1f}" '
                'stroke="#7b341e" stroke-width="0.75" style="pointer-events:none;" />'
            )
        parts.extend(
            [
                (
                    f'  <rect class="txt-mask db-badge" data-sub-board="{_esc(sb.board_id)}" '
                    f'x="{fx - sb_w / 2:.1f}" y="{fy - 8:.1f}" width="{sb_w:.1f}" height="16" '
                    'fill="#dd6b20" stroke="#7b341e" stroke-width="1.5" rx="2" />'
                ),
                (
                    f'  <text x="{fx:.1f}" y="{fy + 2.8:.1f}" text-anchor="middle" '
                    'style="fill:#ffffff;font-size:7.2px;font-weight:700;pointer-events:none;">'
                    f"{_esc(sb.board_id)}</text>"
                ),
            ]
        )
        _tag_svg_lines(parts, s_sb, {"data-layer": "power", "data-board-id": sb.board_id})
