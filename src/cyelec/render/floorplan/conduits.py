"""SVG homerun/chained conduit arcs, switch legs, vertical risers and DB/Sub-DB callout badges."""

from __future__ import annotations

import itertools
import math

from cyelec.floors import (
    compute_stairwell_floor_links,
    floor_sort_key,
    ordered_building_floors,
    primary_floor_code,
)
from cyelec.models.building import RoomType
from cyelec.models.electrical import CircuitCategory
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.render.floorplan.canvas import _FloorplanCanvas
from cyelec.render.floorplan.symbols import (
    _chain_nearest_neighbor,
)
from cyelec.render.label_layout import estimate_text_size
from cyelec.render.layers import resolve_conduit_cad_layer
from cyelec.render.svg_utils import esc as _esc
from cyelec.render.svg_utils import tag_svg_lines as _tag_svg_lines


def _resolve_db_anchor_floor(ctx: _FloorplanCanvas) -> str:
    """Determine which building storey hosts the main distribution board anchor (DB1 / MDB)."""
    building = ctx.result.design.building
    for sb in building.sub_boards:
        if sb.board_id == building.db_anchor.id:
            return sb.floor
    all_flrs = ordered_building_floors(building)
    if len(all_flrs) <= 1:
        return all_flrs[0] if all_flrs else "GF"
    p_flr = primary_floor_code(all_flrs)
    ax, ay = building.db_anchor.location_mm.x_mm, building.db_anchor.location_mm.y_mm
    best_flr = p_flr
    best_d = float("inf")
    for r in building.rooms:
        c = r.centroid_mm()
        d = math.hypot(c.x_mm - ax, c.y_mm - ay)
        if d < best_d - 1.0 or (abs(d - best_d) <= 1.0 and r.floor == p_flr):
            best_d = d
            best_flr = r.floor
    return best_flr


def _render_elv_conduits(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
    room_floor: dict[str, str],
    board_mm_by_id: dict[str, tuple[float, float]],
    board_id_by_floor: dict[str, str],
    board_pts: dict[str, tuple[float, float]],
) -> None:
    """Render ELV smoke-detector loops, KNX bus chains, and Cat6/Wi-Fi star home-run stubs."""
    building = ctx.result.design.building
    spatial = ctx.result.spatial
    tx, ty, parts = ctx.tx, ctx.ty, ctx.parts
    s_elv = len(parts)

    smoke_by_flr: dict[str, list[PlacedDevice]] = {}
    knx_by_flr: dict[str, list[PlacedDevice]] = {}
    for d in active_devices:
        if d.device_type in (
            DeviceType.SMOKE_DETECTOR,
            DeviceType.HEAT_DETECTOR,
            DeviceType.FIRE_ALARM_PANEL,
            DeviceType.FIRE_CALL_POINT,
            DeviceType.FIRE_SOUNDER,
        ):
            smoke_by_flr.setdefault(room_floor.get(d.room_id, "GF"), []).append(d)
        elif d.device_type == DeviceType.KNX_KEYPAD:
            knx_by_flr.setdefault(room_floor.get(d.room_id, "GF"), []).append(d)

    for flr, flr_smokes in smoke_by_flr.items():
        if len(flr_smokes) < 2:
            continue
        start_mm = board_mm_by_id.get(
            board_id_by_floor.get(flr, building.db_anchor.id),
            board_mm_by_id[building.db_anchor.id],
        )
        for a_d, b_d in itertools.pairwise(_chain_nearest_neighbor(flr_smokes, start_mm)):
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
                rid_attr = (
                    f' data-room-id="{_esc(a_d.room_id)}"'
                    if a_d.room_id and a_d.room_id == b_d.room_id
                    else ""
                )
                parts.append(
                    f"  <path{rid_attr} "
                    f'd="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                    'fill="none" stroke="#dc2626" stroke-width="1.15" stroke-dasharray="5,3" '
                    'stroke-opacity="0.78" style="pointer-events:none;" />'
                )

    for flr, flr_knx in knx_by_flr.items():
        if len(flr_knx) < 2:
            continue
        start_mm = board_mm_by_id.get(
            board_id_by_floor.get(flr, building.db_anchor.id),
            board_mm_by_id[building.db_anchor.id],
        )
        for a_d, b_d in itertools.pairwise(_chain_nearest_neighbor(flr_knx, start_mm)):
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
                rid_attr = (
                    f' data-room-id="{_esc(a_d.room_id)}"'
                    if a_d.room_id and a_d.room_id == b_d.room_id
                    else ""
                )
                parts.append(
                    f"  <path{rid_attr} "
                    f'd="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                    'fill="none" stroke="#16a34a" stroke-width="1.2" stroke-dasharray="3,2" '
                    'stroke-opacity="0.82" style="pointer-events:none;" />'
                )

    rack = next((d for d in spatial.devices if d.device_type == DeviceType.TELECOM_CABINET), None)
    if rack is not None:
        rack_flr = room_floor.get(rack.room_id, "GF")
        rx, ry = tx(rack.location_mm.x_mm), ty(rack.location_mm.y_mm)
        for ep in active_devices:
            if ep.device_type in (DeviceType.DATA_RJ45, DeviceType.WIFI_AP):
                ep_flr = room_floor.get(ep.room_id, "GF")
                if ep_flr == rack_flr:
                    tgt_x, tgt_y = rx, ry
                elif ep_flr in board_id_by_floor:
                    tgt_x, tgt_y = board_pts[board_id_by_floor[ep_flr]]
                else:
                    tgt_x, tgt_y = rx, ry
                ex, ey = tx(ep.location_mm.x_mm), ty(ep.location_mm.y_mm)
                ddx, ddy = tgt_x - ex, tgt_y - ey
                dist = math.hypot(ddx, ddy)
                if dist > 20.0:
                    ux, uy = ddx / dist, ddy / dist
                    ax, ay = ex + ux * 18.0, ey + uy * 18.0
                    rid_attr = f' data-room-id="{_esc(ep.room_id)}"' if ep.room_id else ""
                    parts.append(
                        f"  <line{rid_attr} "
                        f'x1="{ex:.1f}" y1="{ey:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" '
                        'stroke="#2563eb" stroke-width="0.95" stroke-opacity="0.65" '
                        'style="pointer-events:none;" />'
                    )
    _tag_svg_lines(parts, s_elv, {"data-layer": "conduits", "data-cad-layer": "e_cond_elv"})


def _extract_ring_arc_pts(
    ring_coords: list[tuple[float, float]],
    ring_dists: list[float],
    ring_len: float,
    s0: float,
    s1: float,
    *,
    forward: bool,
) -> list[tuple[float, float]]:
    """Return ordered ring vertices strictly between distances s0 and s1 along a closed ring."""
    verts: list[tuple[float, float]] = []
    if forward:
        if s1 >= s0:
            for pt, d in zip(ring_coords, ring_dists, strict=True):
                if s0 + 40.0 < d < s1 - 40.0:
                    verts.append(pt)
        else:
            for pt, d in zip(ring_coords, ring_dists, strict=True):
                if d > s0 + 40.0:
                    verts.append(pt)
            for pt, d in zip(ring_coords, ring_dists, strict=True):
                if d < s1 - 40.0:
                    verts.append(pt)
    else:
        if s0 >= s1:
            for pt, d in reversed(list(zip(ring_coords, ring_dists, strict=True))):
                if s1 + 40.0 < d < s0 - 40.0:
                    verts.append(pt)
        else:
            for pt, d in reversed(list(zip(ring_coords, ring_dists, strict=True))):
                if d < s0 - 40.0:
                    verts.append(pt)
            for pt, d in reversed(list(zip(ring_coords, ring_dists, strict=True))):
                if d > s1 + 40.0:
                    verts.append(pt)
    return verts


def _room_wall_perimeter_trace(
    room_poly: object,
    a_mm: tuple[float, float],
    b_mm: tuple[float, float],
    wet_excl: object | None,
) -> list[tuple[float, float]] | None:
    """Build an inset wall-hugging polyline between two wall devices inside the same room.

    Never crosses room interiors or BS 7671 Section 701 wet zones; returns None if neither
    perimeter direction stays clear within 12 m.
    """
    from shapely.geometry import LineString, Point, Polygon

    if not isinstance(room_poly, Polygon) or room_poly.is_empty:
        return None
    inset = room_poly.buffer(-85.0, quad_segs=1, join_style="mitre")
    ring = (
        inset.exterior if isinstance(inset, Polygon) and not inset.is_empty else room_poly.exterior
    )
    ring_len = float(ring.length)
    if ring_len < 400.0:
        return None

    coords = [(float(x), float(y)) for x, y in list(ring.coords)[:-1]]
    if len(coords) < 3:
        return None
    cum_dists: list[float] = [0.0]
    for i in range(1, len(coords)):
        cum_dists.append(
            cum_dists[-1]
            + math.hypot(coords[i][0] - coords[i - 1][0], coords[i][1] - coords[i - 1][1])
        )

    sa = float(ring.project(Point(a_mm)))
    sb = float(ring.project(Point(b_mm)))
    pa = ring.interpolate(sa)
    pb = ring.interpolate(sb)
    d_fwd = (sb - sa) % ring_len
    d_bwd = (sa - sb) % ring_len

    order = (True, False) if d_fwd <= d_bwd else (False, True)
    for is_fwd in order:
        walk_len = d_fwd if is_fwd else d_bwd
        if walk_len < 120.0 or walk_len > 12_500.0:
            continue
        mid_verts = _extract_ring_arc_pts(coords, cum_dists, ring_len, sa, sb, forward=is_fwd)
        pts: list[tuple[float, float]] = [
            a_mm,
            (float(pa.x), float(pa.y)),
            *mid_verts,
            (float(pb.x), float(pb.y)),
            b_mm,
        ]
        ls = LineString(pts)
        if wet_excl is not None and ls.intersects(wet_excl):
            continue
        return pts
    return None


def _render_homerun_conduits(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
    room_floor: dict[str, str],
    board_mm_by_id: dict[str, tuple[float, float]],
    board_id_by_floor: dict[str, str],
    board_pts: dict[str, tuple[float, float]],
    cat_map: dict[str, CircuitCategory],
    board_map: dict[str, str],
    board_floor_by_id: dict[str, str],
) -> None:
    """Render strictly room-fenced conduits, wall-perimeter socket loops & clean home-run arrows."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union

    building = ctx.result.design.building
    spatial = ctx.result.spatial
    discipline = ctx.discipline
    tx, ty, parts = ctx.tx, ctx.ty, ctx.parts
    deferred_tags = ctx.deferred_tags

    room_poly_by_id: dict[str, Polygon] = {}
    for rm in building.rooms:
        if len(rm.polygon_mm) >= 3:
            rp = Polygon([(p.x_mm, p.y_mm) for p in rm.polygon_mm])
            if rp.is_valid and not rp.is_empty:
                room_poly_by_id[rm.id] = rp

    wet_excl_by_room: dict[str, object] = {}
    for wz in spatial.wet_zones:
        wparts = [
            Polygon([(p.x_mm, p.y_mm) for p in ring])
            for ring in (wz.zone_0_polygons_mm + wz.zone_2_polygons_mm)
            if len(ring) >= 3
        ]
        if wparts:
            wet_excl_by_room[wz.room_id] = unary_union(wparts)

    # Group strictly by (circuit_id, room_id, is_ext) so NO chord ever crosses a wall between rooms
    by_cid_room: dict[tuple[str, str, bool], list[PlacedDevice]] = {}
    for dev in active_devices:
        if not dev.circuit_id or dev.circuit_id not in cat_map:
            continue
        if dev.device_type in (
            DeviceType.SWITCH,
            DeviceType.DIMMER_SWITCH,
            DeviceType.STAIRCASE_PUSHBUTTON,
            DeviceType.DOORBELL_PUSHBUTTON,
            DeviceType.FAN_ISOLATOR_3P,
            DeviceType.EAC_METER_CABINET,
            DeviceType.EARTH_PIT,
        ):
            continue
        is_ext = dev.device_type in (
            DeviceType.GARDEN_BOLLARD,
            DeviceType.OUTDOOR_PIR_LIGHT,
            DeviceType.EXTERIOR_FACADE_LIGHT,
            DeviceType.EXTERIOR_SOCKET_IP65,
            DeviceType.GATE_MOTOR,
            DeviceType.POOL_SUB_DB,
            DeviceType.HEAT_PUMP_OUTDOOR,
            DeviceType.VRV_OUTDOOR,
            DeviceType.EV_WALLBOX,
        )
        by_cid_room.setdefault((dev.circuit_id, dev.room_id, is_ext), []).append(dev)

    from cyelec.solver.cyprus_tags import build_circuit_tag_map

    short_tag_map = build_circuit_tag_map(
        ctx.result.design.circuits, ctx.result.design.circuit_tag_style, short=True
    )
    is_clean_power = (
        discipline == "power"
        and ctx.result.design.residential_brief.conduit_drafting_style == "cyprus_clean"
    )

    # Identify the primary (closest-to-DB) room per (cid, floor, is_ext) for full home-run badge
    primary_room_for_cid_flr: dict[tuple[str, str, bool], str] = {}
    best_dist_for_cid_flr: dict[tuple[str, str, bool], float] = {}
    for (cid, rid, is_ext), r_devs in by_cid_room.items():
        flr = room_floor.get(rid, "GF")
        true_bid = board_map.get(cid, building.db_anchor.id)
        true_bid_floor = board_floor_by_id.get(true_bid)
        if true_bid in board_mm_by_id and (true_bid_floor is None or true_bid_floor == flr):
            local_bid = true_bid
        else:
            local_bid = board_id_by_floor.get(flr) or true_bid
        db_mm = board_mm_by_id.get(local_bid, board_mm_by_id[building.db_anchor.id])
        d_min = min(
            math.hypot(d.location_mm.x_mm - db_mm[0], d.location_mm.y_mm - db_mm[1]) for d in r_devs
        )
        k_cf = (cid, flr, is_ext)
        if d_min < best_dist_for_cid_flr.get(k_cf, float("inf")):
            best_dist_for_cid_flr[k_cf] = d_min
            primary_room_for_cid_flr[k_cf] = rid

    for (cid, rid, is_ext), c_devs in by_cid_room.items():
        cat = cat_map.get(cid)
        is_lite = cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING)
        if (discipline == "lighting" and not is_lite) or (discipline == "power" and is_lite):
            continue
        disp_cid = short_tag_map.get(cid, cid)
        is_wall_loop = cat in (
            CircuitCategory.SOCKET_RING,
            CircuitCategory.SOCKET_RADIAL,
            CircuitCategory.SPACE_HEATING,
        )
        c_stroke = (
            "#b7791f"
            if is_lite
            else (
                "#0284c7"
                if cat in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL)
                else ("#ea580c" if cat == CircuitCategory.SPACE_HEATING else "#7c3aed")
            )
        )
        flr = room_floor.get(rid, "GF")
        true_bid = board_map.get(cid, building.db_anchor.id)
        true_bid_floor = board_floor_by_id.get(true_bid)
        is_cross_floor_feed = true_bid_floor is not None and true_bid_floor != flr

        if true_bid in board_mm_by_id and not is_cross_floor_feed:
            local_bid = true_bid
        else:
            local_bid = board_id_by_floor.get(flr) or true_bid
        db_mm = board_mm_by_id.get(local_bid, board_mm_by_id[building.db_anchor.id])
        db_x, db_y = board_pts.get(local_bid, board_pts[building.db_anchor.id])

        s_cid = len(parts)
        rpoly = room_poly_by_id.get(rid)
        if is_wall_loop and rpoly is not None and len(c_devs) >= 2:
            # Order same-room wall devices sequentially around the room's own perimeter
            ring = rpoly.exterior
            proj_pairs = sorted(
                [
                    (float(ring.project(Point(d.location_mm.x_mm, d.location_mm.y_mm))), d)
                    for d in c_devs
                ],
                key=lambda item: item[0],
            )
            ring_devs = [d for _s, d in proj_pairs]
            start_i = min(
                range(len(ring_devs)),
                key=lambda i: math.hypot(
                    ring_devs[i].location_mm.x_mm - db_mm[0],
                    ring_devs[i].location_mm.y_mm - db_mm[1],
                ),
            )
            ordered = ring_devs[start_i:] + ring_devs[:start_i]
        else:
            ordered = _chain_nearest_neighbor(c_devs, db_mm)

        fx, fy = tx(ordered[0].location_mm.x_mm), ty(ordered[0].location_mm.y_mm)
        is_primary_room = primary_room_for_cid_flr.get((cid, flr, is_ext)) == rid
        # Cyprus Clean Power mode: direct S1/P-tags replace noisy socket conduit loops on E-102
        if is_clean_power:
            continue
        show_hr = is_primary_room or discipline in ("lighting", "power")

        if show_hr:
            if is_cross_floor_feed and true_bid_floor is not None:
                goes_down = floor_sort_key(true_bid_floor) < floor_sort_key(flr)
                ux, uy = (0.0, 1.0) if goes_down else (0.0, -1.0)
                hx, hy = fx + ux * 22.0, fy + uy * 22.0
                px, py = -uy, ux
                b1x, b1y = hx - ux * 5.2 + px * 2.6, hy - uy * 5.2 + py * 2.6
                b2x, b2y = hx - ux * 5.2 - px * 2.6, hy - uy * 5.2 - py * 2.6
                parts.append(
                    f'  <line x1="{fx:.1f}" y1="{fy:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" '
                    f'stroke="{c_stroke}" stroke-width="1.25" stroke-dasharray="3,2" '
                    'style="pointer-events:none;" />'
                )
                pts_a = f"{hx:.1f},{hy:.1f} {b1x:.1f},{b1y:.1f} {b2x:.1f},{b2y:.1f}"
                parts.append(
                    f'  <polygon points="{pts_a}" fill="{c_stroke}" style="pointer-events:none;" />'
                )
                from cyelec.render.i18n import board_display_code

                arrow = "↓" if goes_down else "↑"
                true_bid_disp = board_display_code(ctx.result.design, true_bid)
                tag_txt = (
                    f"{disp_cid}{arrow}{true_bid_disp}" if is_primary_room else f"{disp_cid}{arrow}"
                )
                deferred_tags.append((hx, hy, tag_txt, c_stroke, cid, rid))
            else:
                ddx, ddy = db_x - fx, db_y - fy
                dist = math.hypot(ddx, ddy)
                if dist > 8.0:
                    from cyelec.render.i18n import board_display_code

                    ux, uy = ddx / dist, ddy / dist
                    hr_len = min(24.0 if is_primary_room else 18.0, dist * 0.45)
                    hx, hy = fx + ux * hr_len, fy + uy * hr_len
                    px, py = -uy, ux
                    b1x, b1y = hx - ux * 5.0 + px * 2.5, hy - uy * 5.0 + py * 2.5
                    b2x, b2y = hx - ux * 5.0 - px * 2.5, hy - uy * 5.0 - py * 2.5
                    parts.append(
                        f'  <line x1="{fx:.1f}" y1="{fy:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" '
                        f'stroke="{c_stroke}" stroke-width="1.2" style="pointer-events:none;" />'
                    )
                    pts_a = f"{hx:.1f},{hy:.1f} {b1x:.1f},{b1y:.1f} {b2x:.1f},{b2y:.1f}"
                    parts.append(
                        f'  <polygon points="{pts_a}" fill="{c_stroke}" '
                        'style="pointer-events:none;" />'
                    )
                    hr_target = true_bid or local_bid or building.db_anchor.id
                    hr_target_disp = board_display_code(ctx.result.design, hr_target)
                    tag_txt = (
                        f"{disp_cid}→{hr_target_disp}" if is_primary_room else f"{disp_cid}→"
                    )
                    deferred_tags.append((hx, hy, tag_txt, c_stroke, cid, rid))

        if (not is_ext) and len(ordered) >= 2:
            # On E-100 Combined, avoid duplicating luminaire chains shown by green switch legs
            if discipline == "combined" and is_lite:
                _tag_svg_lines(
                    parts,
                    s_cid,
                    {
                        "data-layer": "conduits",
                        "data-cad-layer": resolve_conduit_cad_layer(cat),
                        "data-circuit-id": cid,
                        "data-room-id": rid,
                    },
                )
                continue
            wet_excl = wet_excl_by_room.get(rid)
            for idx, (a_d, b_d) in enumerate(itertools.pairwise(ordered)):
                a_xy = (a_d.location_mm.x_mm, a_d.location_mm.y_mm)
                b_xy = (b_d.location_mm.x_mm, b_d.location_mm.y_mm)
                d_mm = math.hypot(b_xy[0] - a_xy[0], b_xy[1] - a_xy[1])
                if d_mm < 100.0 or d_mm > 9000.0:
                    continue
                if is_wall_loop and rpoly is not None:
                    trace = _room_wall_perimeter_trace(rpoly, a_xy, b_xy, wet_excl)
                    if trace:
                        poly_s = " ".join(f"{tx(px):.1f},{ty(py):.1f}" for px, py in trace)
                        parts.append(
                            f'  <polyline points="{poly_s}" fill="none" stroke="{c_stroke}" '
                            'stroke-width="1.05" stroke-opacity="0.72" stroke-linejoin="round" '
                            'style="pointer-events:none;" />'
                        )
                    continue
                if d_mm > 6500.0:
                    continue
                ax, ay = tx(a_xy[0]), ty(a_xy[1])
                bx, by = tx(b_xy[0]), ty(b_xy[1])
                ldx, ldy = bx - ax, by - ay
                ldist = math.hypot(ldx, ldy)
                if ldist < 4.0:
                    continue
                bulge = (0.10 if idx % 2 == 0 else -0.10) * ldist
                cx = (ax + bx) * 0.5 - (ldy / ldist) * bulge
                cy = (ay + by) * 0.5 + (ldx / ldist) * bulge
                parts.append(
                    f'  <path d="M {ax:.1f} {ay:.1f} Q {cx:.1f} {cy:.1f} {bx:.1f} {by:.1f}" '
                    f'fill="none" stroke="{c_stroke}" stroke-width="1.0" stroke-opacity="0.65" '
                    'style="pointer-events:none;" />'
                )
        _tag_svg_lines(
            parts,
            s_cid,
            {
                "data-layer": "conduits",
                "data-cad-layer": resolve_conduit_cad_layer(cat),
                "data-circuit-id": cid,
                "data-room-id": rid,
            },
        )


def _render_switch_legs(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
    room_floor: dict[str, str],
) -> None:
    """Render local chained dashed green switch-to-luminaire control arcs."""
    spatial = ctx.result.spatial
    if ctx.discipline not in ("combined", "lighting") or not spatial.switch_legs:
        return
    tx, ty, parts = ctx.tx, ctx.ty, ctx.parts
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
        by_grp: dict[str, list[PlacedDevice]] = {}
        for t_d in targets:
            by_grp.setdefault(t_d.switch_group or "a", []).append(t_d)

        sw_xy = (sw_dev.location_mm.x_mm, sw_dev.location_mm.y_mm)
        sx, sy = tx(sw_xy[0]), ty(sw_xy[1])
        s_leg = len(parts)
        for grp_k, grp_targets in by_grp.items():
            grp_key = (sw_dev.room_id, grp_k)
            ordered_t = _chain_nearest_neighbor(grp_targets, sw_xy)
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
                "data-cad-layer": "e_cond_lighting",
                "data-circuit-id": leg.circuit_id or sw_dev.circuit_id or "",
                "data-room-id": sw_dev.room_id,
            },
        )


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
    tx, ty, parts = ctx.tx, ctx.ty, ctx.parts

    cat_map = {c.spec.circuit_id: c.spec.category for c in result.design.circuits}
    board_map = {c.spec.circuit_id: c.spec.board_id for c in result.design.circuits}
    board_floor_by_id: dict[str, str] = {sb.board_id: sb.floor for sb in building.sub_boards}
    if building.db_anchor.id not in board_floor_by_id:
        board_floor_by_id[building.db_anchor.id] = _resolve_db_anchor_floor(ctx)
    board_pts: dict[str, tuple[float, float]] = {
        bid: (tx(bx_mm), ty(by_mm)) for bid, (bx_mm, by_mm) in board_mm_by_id.items()
    }
    use_homerun = result.design.residential_brief.conduit_drafting_style in (
        "cyprus_clean",
        "homerun_arcs",
    )

    if discipline == "elv":
        _render_elv_conduits(
            ctx, active_devices, room_floor, board_mm_by_id, board_id_by_floor, board_pts
        )
    elif use_homerun:
        _render_homerun_conduits(
            ctx,
            active_devices,
            room_floor,
            board_mm_by_id,
            board_id_by_floor,
            board_pts,
            cat_map,
            board_map,
            board_floor_by_id,
        )
    else:
        active_cids = {d.circuit_id for d in active_devices if d.circuit_id}
        for rc in spatial.routed_circuits:
            if ctx.floor_filter is not None and rc.circuit_id not in active_cids:
                continue
            cat = cat_map.get(rc.circuit_id)
            is_lite = cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING)
            if (discipline == "lighting" and not is_lite) or (discipline == "power" and is_lite):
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
                parts,
                s_rc,
                {
                    "data-layer": "conduits",
                    "data-cad-layer": resolve_conduit_cad_layer(cat),
                    "data-circuit-id": rc.circuit_id,
                },
            )

    _render_switch_legs(ctx, active_devices, room_floor)
    _render_kitchen_dp_grid_arcs(ctx, active_devices)


def _render_kitchen_dp_grid_arcs(
    ctx: _FloorplanCanvas,
    active_devices: list[PlacedDevice],
) -> None:
    """Render curved colour Cyprus DP switch-grid arcs to built-in kitchen appliance outlets."""
    if ctx.discipline not in ("power", "combined"):
        return
    tx, ty, parts = ctx.tx, ctx.ty, ctx.parts
    kitchen_room_ids = {
        r.id
        for r in ctx.result.design.building.rooms
        if r.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
    }
    if not kitchen_room_ids:
        return

    for k_rid in sorted(kitchen_room_ids):
        grid_fcus = [
            d
            for d in active_devices
            if d.room_id == k_rid and d.device_type == DeviceType.KITCHEN_FCU
        ]
        appl_outlets = [
            d
            for d in active_devices
            if d.room_id == k_rid
            and d.device_type
            in (
                DeviceType.OVEN_OUTLET,
                DeviceType.APPLIANCE_OUTLET,
                DeviceType.COOKER_OUTLET,
            )
        ]
        if not grid_fcus or not appl_outlets:
            continue
        # Connect each appliance outlet cleanly to the nearest DP switch-grid FCU via Bézier arc
        s_arc = len(parts)
        for idx, outlet in enumerate(appl_outlets):
            ox_mm, oy_mm = outlet.location_mm.x_mm, outlet.location_mm.y_mm
            nearest_fcu = min(
                grid_fcus,
                key=lambda f: math.hypot(f.location_mm.x_mm - ox_mm, f.location_mm.y_mm - oy_mm),
            )
            dist_mm = math.hypot(
                nearest_fcu.location_mm.x_mm - ox_mm,
                nearest_fcu.location_mm.y_mm - oy_mm,
            )
            if dist_mm < 150.0 or dist_mm > 6500.0:
                continue
            sx, sy = tx(nearest_fcu.location_mm.x_mm), ty(nearest_fcu.location_mm.y_mm)
            ex, ey = tx(ox_mm), ty(oy_mm)
            adx, ady = ex - sx, ey - sy
            adist = math.hypot(adx, ady)
            if adist < 6.0:
                continue
            bulge = (0.18 if idx % 2 == 0 else -0.18) * adist
            cx = (sx + ex) * 0.5 - (ady / adist) * bulge
            cy = (sy + ey) * 0.5 + (adx / adist) * bulge
            parts.append(
                f'  <path d="M {sx:.1f} {sy:.1f} Q {cx:.1f} {cy:.1f} {ex:.1f} {ey:.1f}" '
                'fill="none" stroke="#be185d" stroke-width="1.05" stroke-opacity="0.78" '
                'stroke-dasharray="4,2" style="pointer-events:none;" />'
            )
            parts.append(
                f'  <circle cx="{ex:.1f}" cy="{ey:.1f}" r="1.8" '
                'fill="#be185d" style="pointer-events:none;" />'
            )
        if len(parts) > s_arc:
            _tag_svg_lines(
                parts,
                s_arc,
                {
                    "data-layer": "conduits",
                    "data-cad-layer": "e_cond_hvac_appl",
                    "data-kitchen-grid": "true",
                    "data-room-id": k_rid,
                },
            )


def _iec_diagonal_db_symbol(
    cx: float,
    cy: float,
    label: str,
    *,
    fill: str,
    stroke: str,
    font_px: float,
    extra_attrs: str,
) -> tuple[float, list[str]]:
    """Return (total_width, svg_lines) for colour IEC 60617 diagonal half-filled DB badge."""
    icon_w = 13.0
    txt_w = max(24.0, estimate_text_size(label, font_px, bold=True)[0] + 8.0)
    tot_w = icon_w + txt_w
    x0 = cx - tot_w / 2.0
    y0 = cy - 8.0
    ix1 = x0 + icon_w
    tri_pts = f"{x0:.1f},{y0:.1f} {ix1:.1f},{y0:.1f} {x0:.1f},{y0 + 16:.1f}"
    lines = [
        (
            f'  <rect class="txt-mask db-badge" {extra_attrs} '
            f'x="{x0:.1f}" y="{y0:.1f}" width="{tot_w:.1f}" height="16" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5" rx="2" />'
        ),
        # Classic Cyprus / IEC 60617 diagonal half-filled DB emblem (left compartment)
        (
            f'  <rect class="txt-mask" x="{x0:.1f}" y="{y0:.1f}" width="{icon_w:.1f}" height="16" '
            f'fill="#ffffff" stroke="{stroke}" stroke-width="1.2" '
            'style="pointer-events:none;" />'
        ),
        (
            f'  <polygon class="txt-mask" points="{tri_pts}" fill="{fill}" '
            'style="pointer-events:none;" />'
        ),
        (
            f'  <line class="txt-mask" x1="{x0:.1f}" y1="{y0 + 16:.1f}" '
            f'x2="{ix1:.1f}" y2="{y0:.1f}" '
            f'stroke="{stroke}" stroke-width="1.0" style="pointer-events:none;" />'
        ),
        (
            f'  <text x="{ix1 + txt_w / 2.0:.1f}" y="{cy + 2.9:.1f}" text-anchor="middle" '
            f'style="fill:#ffffff;font-size:{font_px:.1f}px;font-weight:700;pointer-events:none;">'
            f"{_esc(label)}</text>"
        ),
    ]
    return tot_w, lines


def _render_db_and_subboard_badges(ctx: _FloorplanCanvas) -> None:
    """Render Layer 7: Main DB / MDB, Sub-DB badges & vertical inter-floor riser callouts."""
    from cyelec.render.i18n import board_display_code, board_display_name

    design = ctx.result.design
    building = design.building
    layout = ctx.layout
    tx = ctx.tx
    ty = ctx.ty
    _find_free_badge_center = ctx.find_free_badge_center
    parts = ctx.parts
    visible_bids = ctx.visible_board_ids
    all_floors = ordered_building_floors(building)
    is_multifloor = len(all_floors) >= 2
    mdb_floor = _resolve_db_anchor_floor(ctx)
    main_code = board_display_code(design, building.db_anchor.id)
    main_disp = board_display_name(design, building.db_anchor.id)

    # 7. Distribution Board Anchor (DB1 / MDB) & Sub-Boards (IEC 60617 diagonal colour emblem)
    if visible_bids is None or building.db_anchor.id in visible_bids:
        dbx = tx(building.db_anchor.location_mm.x_mm)
        dby = ty(building.db_anchor.location_mm.y_mm)
        db_w, db_lines = _iec_diagonal_db_symbol(
            dbx,
            dby,
            main_code,
            fill="#c53030",
            stroke="#742a2a",
            font_px=7.8,
            extra_attrs='data-db="true" data-anchor="db"',
        )
        layout.register_badge(dbx, dby, db_w, 16.0)
        s_db = len(parts)
        parts.extend(db_lines)
        if main_disp and main_disp != main_code:
            ctx.deferred_tags.append((dbx, dby + 11.0, main_disp[:28], "#9b2c2c", "", ""))
        _tag_svg_lines(
            parts,
            s_db,
            {
                "data-layer": "power",
                "data-cad-layer": "e_boards",
                "data-board-id": building.db_anchor.id,
            },
        )

        # Multi-storey vertical sub-main riser reference at MDB (pointing to E-202)
        if (
            is_multifloor
            and building.sub_boards
            and ctx.floor_filter is not None
            and ctx.discipline in ("combined", "power")
        ):
            other_sbs = sorted(
                [sb for sb in building.sub_boards if sb.floor != mdb_floor],
                key=lambda s: floor_sort_key(s.floor),
            )
            if other_sbs:
                has_up = any(floor_sort_key(s.floor) > floor_sort_key(mdb_floor) for s in other_sbs)
                has_dn = any(floor_sort_key(s.floor) < floor_sort_key(mdb_floor) for s in other_sbs)
                arrow = "↕" if (has_up and has_dn) else ("↑" if has_up else "↓")
                tgts = "/".join(board_display_code(design, s.board_id) for s in other_sbs[:2])
                s_rm = len(parts)
                ctx.badge(
                    dbx,
                    dby + 18.0,
                    f"{arrow} RISER→{tgts} (E-202)",
                    fill="#fff7ed",
                    stroke="#c2410c",
                    fg="#9a3412",
                    w=62.0,
                    h=10.5,
                    font_px=5.3,
                )
                _tag_svg_lines(
                    parts,
                    s_rm,
                    {
                        "data-layer": "power",
                        "data-cad-layer": "e_boards",
                        "data-riser": "submain",
                        "data-board-id": building.db_anchor.id,
                    },
                )

    for sb in building.sub_boards:
        if visible_bids is not None and sb.board_id not in visible_bids:
            continue
        sbx = tx(sb.location_mm.x_mm)
        sby = ty(sb.location_mm.y_mm)
        sb_code = board_display_code(design, sb.board_id)
        sb_disp = board_display_name(design, sb.board_id)
        est_w = 13.0 + max(24.0, estimate_text_size(sb_code, 7.2, bold=True)[0] + 8.0)
        fx, fy, shifted = _find_free_badge_center(sbx, sby, est_w, 16.0)
        is_roof_or_pool = sb.board_id.upper() in ("DB-ROOF", "DB-POOL")
        sb_fill = "#0f766e" if is_roof_or_pool else "#dd6b20"
        sb_stroke = "#115e59" if is_roof_or_pool else "#7b341e"
        sb_w, sb_lines = _iec_diagonal_db_symbol(
            fx,
            fy,
            sb_code,
            fill=sb_fill,
            stroke=sb_stroke,
            font_px=7.2,
            extra_attrs=f'data-sub-board="{_esc(sb.board_id)}"',
        )
        layout.register_badge(fx, fy, sb_w, 16.0)
        s_sb = len(parts)
        if shifted:
            parts.append(
                f'  <line x1="{sbx:.1f}" y1="{sby:.1f}" x2="{fx:.1f}" y2="{fy:.1f}" '
                f'stroke="{sb_stroke}" stroke-width="0.75" style="pointer-events:none;" />'
            )
        parts.extend(sb_lines)
        if sb_disp and sb_disp != sb_code:
            ctx.deferred_tags.append((fx, fy + 11.0, sb_disp[:28], sb_stroke, "", ""))
        _tag_svg_lines(
            parts,
            s_sb,
            {"data-layer": "power", "data-cad-layer": "e_boards", "data-board-id": sb.board_id},
        )

        if (
            is_multifloor
            and sb.floor != mdb_floor
            and ctx.floor_filter is not None
            and ctx.discipline in ("combined", "power")
        ):
            arrow = "↓" if floor_sort_key(mdb_floor) < floor_sort_key(sb.floor) else "↑"
            s_rs = len(parts)
            ctx.badge(
                fx,
                fy - 16.0,
                f"{arrow} SUB-MAIN←{main_code} (E-202)",
                fill="#fff7ed",
                stroke="#c2410c",
                fg="#9a3412",
                w=66.0,
                h=10.5,
                font_px=5.3,
            )
            _tag_svg_lines(
                parts,
                s_rs,
                {
                    "data-layer": "power",
                    "data-cad-layer": "e_boards",
                    "data-riser": "submain",
                    "data-board-id": sb.board_id,
                },
            )

    # 7b. Cross-Floor Stairwell Vertical Strapper Callouts (BS 7671 Reg. 314.1)
    if ctx.discipline in ("combined", "lighting"):
        stair_links = compute_stairwell_floor_links(building)
        if stair_links:
            vis_rooms = ctx.visible_rooms if ctx.visible_rooms is not None else building.rooms
            stair_cid_by_room: dict[str, str] = {}
            for c in ctx.result.design.circuits:
                if c.spec.category == CircuitCategory.LIGHTING:
                    for rid in c.spec.room_ids:
                        stair_cid_by_room[rid] = c.spec.circuit_id
            for room in vis_rooms:
                if room.normalized_type != RoomType.STAIRWELL or room.floor not in stair_links:
                    continue
                link = stair_links[room.floor]
                cid_str = stair_cid_by_room.get(room.id, "")
                cid_sfx = f" ({cid_str})" if cid_str else ""
                if link.role == "bottom" and link.next_floor:
                    txt = f"↑ STRAP→{link.next_floor}{cid_sfx}"
                elif link.role == "top" and link.prev_floor:
                    txt = f"↓ STRAP←{link.prev_floor}{cid_sfx}"
                else:
                    txt = f"↕ STRAP {link.prev_floor}/{link.next_floor}{cid_sfx}"
                c_pt = room.centroid_mm()
                bx, by = tx(c_pt.x_mm), ty(c_pt.y_mm) + 14.0
                s_st = len(parts)
                ctx.badge(
                    bx,
                    by,
                    txt,
                    fill="#ecfdf5",
                    stroke="#047857",
                    fg="#065f46",
                    w=54.0,
                    h=11.0,
                    font_px=5.4,
                )
                _tag_svg_lines(
                    parts,
                    s_st,
                    {
                        "data-layer": "conduits",
                        "data-cad-layer": "e_cond_lighting",
                        "data-riser": "stairwell",
                        "data-circuit-id": cid_str,
                        "data-room-id": room.id,
                    },
                )
