"""Socket, HVAC, appliance, EAC meter cabinet & site earth pit placement."""

from __future__ import annotations

import math
from collections.abc import Callable

from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from cyelec.knowledge import load_knowledge_db
from cyelec.models.building import (
    BuildingModel,
    FurnitureItem,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import ResidentialSystemsBrief, ReviewFlag, ReviewSeverity
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.solver.grouper import is_commercial_building
from cyelec.spatial.placing.walls import (
    _offset_along_wall,
    _place_points_along_candidates,
    _snap_to_room_edge,
    _WallSegmentCandidate,
    safe_room_polygon,
)
from cyelec.standards_loader import RoomTemplate


def _place_room_sockets_hvac_appliances(
    building: BuildingModel,
    room: Room,
    rt: RoomTemplate,
    valid_walls: list[_WallSegmentCandidate],
    bed_furn: FurnitureItem | None,
    active_brief: ResidentialSystemsBrief,
    emitted_appliance_keys: set[str],
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
    flags: list[ReviewFlag],
) -> None:
    """Place twin 13A sockets, split A/C isolators & dedicated appliance control switches."""
    kb = load_knowledge_db()
    is_comm = is_commercial_building(building)
    rpoly = safe_room_polygon(room.polygon_mm)
    perim_m = float(rpoly.length) / 1000.0
    target_sockets = kb.compute_room_socket_count(
        room.normalized_type, room.area_m2, perim_m, is_commercial=is_comm
    )

    # 3. Twin 13A Socket Outlets (DIN 18015-2 / Schneider EIG area+perimeter scaled; bedside snap)
    is_lift_pit_sock = room.normalized_type == RoomType.LIFT_SHAFT and target_sockets > 0
    if target_sockets > 0 and (rt.socket_group != "none" or is_lift_pit_sock):
        bed_furn_s = bed_furn
        furn_sock_pts: list[tuple[Point2D, float]] = []
        if bed_furn_s is not None and room.normalized_type in (
            RoomType.MASTER_BEDROOM,
            RoomType.BEDROOM,
        ):
            bwall, bed_ang, bed_edge = _snap_to_room_edge(room, bed_furn_s.centroid_mm)
            b_proj = float(bed_edge.project(Point(bwall.x_mm, bwall.y_mm)))
            left_pt = bed_edge.interpolate(max(220.0, b_proj - 950.0))
            right_pt = bed_edge.interpolate(min(bed_edge.length - 220.0, b_proj + 950.0))
            if left_pt.distance(right_pt) >= 500.0:
                l_p2d = Point2D(x_mm=round(float(left_pt.x), 1), y_mm=round(float(left_pt.y), 1))
                r_p2d = Point2D(x_mm=round(float(right_pt.x), 1), y_mm=round(float(right_pt.y), 1))
                furn_sock_pts.append((l_p2d, bed_ang))
                furn_sock_pts.append((r_p2d, bed_ang))

        rem_count = max(0, target_sockets - len(furn_sock_pts))
        sock_pts = furn_sock_pts + _place_points_along_candidates(valid_walls, rem_count)
        mount_h = kb.get_mounting_height_mm(
            "socket_kitchen_worktop"
            if room.normalized_type.value in ("kitchen", "utility")
            else "socket_general",
            is_commercial=is_comm,
        )
        bedside_h = kb.get_mounting_height_mm("socket_bedside", is_commercial=is_comm)
        is_harsh_ip65 = room.is_outdoor or room.normalized_type in (
            RoomType.PARKING_PILOTIS,
            RoomType.UNDERGROUND_GARAGE,
            RoomType.PLANT_ROOM,
            RoomType.LIFT_SHAFT,
        )
        sock_ip = "IP65" if is_harsh_ip65 else "IP20"
        for idx, (spt, sang) in enumerate(sock_pts, start=1):
            is_bedside = idx <= len(furn_sock_pts)
            if is_lift_pit_sock:
                sock_lbl = (
                    f"Lift Pit / Car-Top 13A Maintenance Socket IP65 (EN 81-20, {room.raw_label})"
                )
            elif room.normalized_type == RoomType.COMMON_LOBBY:
                sock_lbl = f"Cleaner's Twin 13A Socket {idx} ({room.raw_label})"
            elif is_bedside:
                sock_lbl = f"Bedside Twin 13A Socket {idx} ({room.raw_label})"
            elif is_harsh_ip65:
                sock_lbl = f"IP65 Weatherproof 13A Socket {idx} ({room.raw_label})"
            else:
                sock_lbl = f"Twin 13A Socket {idx} ({room.raw_label})"
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("S"),
                    room_id=room.id,
                    device_type=DeviceType.SOCKET_TWIN,
                    label=sock_lbl,
                    location_mm=spt,
                    mounting_height_mm=bedside_h if is_bedside else mount_h,
                    wall_angle_deg=sang,
                    ip_rating=sock_ip,
                )
            )
        if len(sock_pts) < target_sockets:
            flags.append(
                ReviewFlag(
                    code="INSUFFICIENT_VALID_WALL_FOR_SOCKETS",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Room {room.id} ({room.raw_label}) placed {len(sock_pts)}/"
                        f"{target_sockets} target sockets due to door/window/"
                        "wet-zone wall clearances."
                    ),
                )
            )

    # 4. Split A/C Unit & Isolator (respect central 3P HVAC plant on large commercial facilities)
    has_plant = any(r.normalized_type == RoomType.PLANT_ROOM for r in building.rooms)
    use_central_comm_hvac = is_comm and kb.uses_central_commercial_hvac(
        building.total_floor_area_m2, len(building.rooms), has_plant_room=has_plant
    )
    allow_split_ac = (
        (
            room.normalized_type
            in kb.circuit_rules.commercial_hvac_policy.always_split_ac_commercial_rooms
            if use_central_comm_hvac
            else True
        )
        if is_comm
        else (active_brief.hvac_mode == "split_ac")
    )
    stove_furn = next((fn for fn in room.furniture if fn.furniture_type == "stove"), None)
    counter_furn = next(
        (fn for fn in room.furniture if fn.furniture_type == "kitchen_counter"), None
    )
    fridge_furn = next((fn for fn in room.furniture if fn.furniture_type == "fridge"), None)
    sink_fixt = next((fx for fx in room.fixtures if str(fx.fixture_type) == "sink"), None)
    kitchen_anchor: Point2D | None = None
    if stove_furn is not None:
        kitchen_anchor = stove_furn.centroid_mm
    elif counter_furn is not None:
        kitchen_anchor = counter_furn.centroid_mm
    elif sink_fixt is not None and len(sink_fixt.polygon_mm) >= 3:
        sc = Polygon([(p.x_mm, p.y_mm) for p in sink_fixt.polygon_mm]).centroid
        kitchen_anchor = Point2D(x_mm=round(float(sc.x), 1), y_mm=round(float(sc.y), 1))
    elif fridge_furn is not None:
        kitchen_anchor = fridge_furn.centroid_mm

    if rt.has_split_ac and rt.ac_electrical_w > 0.0 and allow_split_ac:
        ext_walls = [c for c in valid_walls if c.is_exterior]
        ac_pool = ext_walls if ext_walls else valid_walls
        if kitchen_anchor is not None and len(ac_pool) >= 2:
            k_pt = Point(kitchen_anchor.x_mm, kitchen_anchor.y_mm)
            away_from_stove = [c for c in ac_pool if float(c.line.distance(k_pt)) >= 1600.0]
            if away_from_stove:
                ac_pool = away_from_stove
        if ac_pool:
            best_wall = max(ac_pool, key=lambda c: c.line.length)
            pt = best_wall.line.interpolate(0.5, normalized=True)
            ac_loc = Point2D(x_mm=round(float(pt.x), 1), y_mm=round(float(pt.y), 1))
            ac_ang = best_wall.angle_deg
        else:
            ac_loc = room.centroid_mm()
            ac_ang = 0.0
        devices.append(
            PlacedDevice(
                device_id=_next_dev("AC"),
                room_id=room.id,
                device_type=DeviceType.SPLIT_AC,
                label=f"20A DP Split A/C Isolator ({room.raw_label})",
                location_mm=ac_loc,
                mounting_height_mm=kb.get_mounting_height_mm("ac_isolator", is_commercial=is_comm),
                wall_angle_deg=ac_ang,
                ip_rating="IP20",
            )
        )

    _place_room_dedicated_appliances(
        building=building,
        room=room,
        rt=rt,
        rpoly=rpoly,
        valid_walls=valid_walls,
        kitchen_anchor=kitchen_anchor,
        is_comm=is_comm,
        emitted_appliance_keys=emitted_appliance_keys,
        _next_dev=_next_dev,
        devices=devices,
    )


def _place_room_dedicated_appliances(
    *,
    building: BuildingModel,
    room: Room,
    rt: RoomTemplate,
    rpoly: Polygon,
    valid_walls: list[_WallSegmentCandidate],
    kitchen_anchor: Point2D | None,
    is_comm: bool,
    emitted_appliance_keys: set[str],
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
) -> None:
    """Place dedicated appliance outlets & paired Cyprus CCU / 20A DP control switches."""
    kb = load_knowledge_db()
    mu_pol = kb.circuit_rules.multi_unit_appliance_policy
    is_multistorey_bldg = bool(building.sub_boards) or len({r.floor for r in building.rooms}) >= 2
    min_kitchen_m2 = 2.5 if is_multistorey_bldg else mu_pol.min_distinct_kitchen_area_m2
    is_per_unit_res_room = (not is_comm) and (
        (
            room.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
            and room.area_m2 >= min_kitchen_m2
        )
        or (
            room.normalized_type == RoomType.UTILITY
            and room.area_m2 >= mu_pol.min_distinct_utility_area_m2
        )
    )
    room_apps = []
    for a in rt.dedicated_appliances:
        if (
            is_comm
            and room.normalized_type == RoomType.KITCHEN
            and a.category.value in ("cooker", "oven")
        ):
            continue
        if (
            not is_comm
            and room.normalized_type == RoomType.PLANT_ROOM
            and a.key == "plant_3p_hvac_chiller"
        ):
            continue
        if room.normalized_type == RoomType.LIFT_SHAFT:
            continue
        if is_per_unit_res_room:
            unit_limit = (
                mu_pol.max_residential_kitchen_units
                if room.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
                else mu_pol.max_residential_utility_units
            )
            scoped_prior = sum(1 for k in emitted_appliance_keys if k.startswith(f"{a.key}@"))
            prior_units = scoped_prior if scoped_prior > 0 else int(a.key in emitted_appliance_keys)
            scoped_key = f"{a.key}@{room.id}"
            if prior_units >= unit_limit or scoped_key in emitted_appliance_keys:
                continue
            room_apps.append((a, scoped_key))
        else:
            if a.key in emitted_appliance_keys:
                continue
            room_apps.append((a, a.key))

    if not room_apps:
        return

    app_walls = valid_walls
    if kitchen_anchor is not None and valid_walls and room.normalized_type in (
        RoomType.KITCHEN,
        RoomType.KITCHEN_LIVING,
    ):
        k_pt = Point(kitchen_anchor.x_mm, kitchen_anchor.y_mm)
        near_kitchen_walls = sorted(valid_walls, key=lambda c: float(c.line.distance(k_pt)))
        close_walls = [c for c in near_kitchen_walls if float(c.line.distance(k_pt)) <= 2400.0]
        if close_walls:
            app_walls = close_walls
    app_pts = _place_points_along_candidates(app_walls, len(room_apps), min_spacing_mm=420.0)
    for idx, (app, emit_key) in enumerate(room_apps):
        emitted_appliance_keys.add(emit_key)
        if (
            kitchen_anchor is not None
            and app.category.value == "cooker"
            and app_walls
            and room.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
        ):
            k_pt = Point(kitchen_anchor.x_mm, kitchen_anchor.y_mm)
            best_kw = min(app_walls, key=lambda c: float(c.line.distance(k_pt)))
            proj = float(best_kw.line.project(k_pt))
            clamped = max(140.0, min(best_kw.line.length - 140.0, proj))
            snapped_p = best_kw.line.interpolate(clamped)
            loc = Point2D(x_mm=round(float(snapped_p.x), 1), y_mm=round(float(snapped_p.y), 1))
            ang = best_kw.angle_deg
        elif idx < len(app_pts):
            loc, ang = app_pts[idx]
        else:
            loc, ang = room.centroid_mm(), 0.0

        if app.category.value == "cooker":
            dtype = DeviceType.COOKER_OUTLET
            app_height = kb.get_mounting_height_mm("cooker_outlet", is_commercial=is_comm)
        elif app.category.value == "oven":
            dtype = DeviceType.OVEN_OUTLET
            app_height = kb.get_mounting_height_mm("oven_outlet", is_commercial=is_comm)
        elif app.category.value == "water_heater":
            dtype = DeviceType.WATER_HEATER_ISOLATOR
            app_height = kb.get_mounting_height_mm("water_heater_isolator", is_commercial=is_comm)
        else:
            dtype = DeviceType.APPLIANCE_OUTLET
            app_height = kb.get_mounting_height_mm("appliance_outlet", is_commercial=is_comm)

        devices.append(
            PlacedDevice(
                device_id=_next_dev("APP"),
                room_id=room.id,
                device_type=dtype,
                label=f"{app.label} ({room.raw_label})",
                location_mm=loc,
                mounting_height_mm=app_height,
                wall_angle_deg=ang,
                ip_rating="IP20",
                appliance_key=app.key,
            )
        )

        # Pair Cyprus 45A DP Cooker Control Unit (H=+1150mm) beside cooker outlet
        if dtype == DeviceType.COOKER_OUTLET:
            ccu_loc = _offset_along_wall(loc, ang, 260.0)
            if not rpoly.buffer(160.0).contains(Point(ccu_loc.x_mm, ccu_loc.y_mm)):
                ccu_loc = _offset_along_wall(loc, ang, -260.0)
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("CCU"),
                    room_id=room.id,
                    device_type=DeviceType.COOKER_CONTROL_UNIT,
                    label=f"45A DP Cooker Control Unit ({room.raw_label})",
                    location_mm=ccu_loc,
                    mounting_height_mm=kb.get_mounting_height_mm(
                        "cooker_control_unit", is_commercial=is_comm
                    ),
                    wall_angle_deg=ang,
                    ip_rating="IP20",
                    appliance_key=app.key,
                )
            )
        # Pair Cyprus 20A DP Switch + Neon (H=+1200mm) beside solar/immersion WH outlet
        elif dtype == DeviceType.WATER_HEATER_ISOLATOR:
            dp_loc = _offset_along_wall(loc, ang, 260.0)
            if not rpoly.buffer(160.0).contains(Point(dp_loc.x_mm, dp_loc.y_mm)):
                dp_loc = _offset_along_wall(loc, ang, -260.0)
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("WHDP"),
                    room_id=room.id,
                    device_type=DeviceType.WATER_HEATER_DP_SWITCH,
                    label=f"20A DP Water Heater Switch + Neon ({room.raw_label})",
                    location_mm=dp_loc,
                    mounting_height_mm=kb.get_mounting_height_mm(
                        "water_heater_dp_switch", is_commercial=is_comm
                    ),
                    wall_angle_deg=ang,
                    ip_rating="IP20",
                    appliance_key=app.key,
                )
            )


def _outside_site_offset(
    site_union: BaseGeometry,
    ext_pt: Point,
    ux: float,
    uy: float,
    db_pt: Point,
    *,
    dist_mm: float,
    lateral_mm: float = 0.0,
) -> Point2D:
    """Place an exterior site fixture strictly outside ``site_union`` (concave-safe).

    Tries the primary outward ray first (preserving exact convex behavior); if a concave
    wing encloses that ray, tests flipped and 8-compass directions before snapping to the
    outer convex-hull boundary nearest ``db_pt``.
    """
    min_clear = max(110.0, dist_mm * 0.55)
    primary = Point(
        float(ext_pt.x) + ux * dist_mm - uy * lateral_mm,
        float(ext_pt.y) + uy * dist_mm + ux * lateral_mm,
    )
    if (not site_union.contains(primary)) and float(site_union.distance(primary)) >= min_clear:
        return Point2D(x_mm=round(float(primary.x), 1), y_mm=round(float(primary.y), 1))

    compass: list[tuple[float, float]] = [(-ux, -uy)]
    for deg in range(0, 360, 45):
        rad = math.radians(deg)
        compass.append((math.cos(rad), math.sin(rad)))
    compass.sort(key=lambda v: -(v[0] * ux + v[1] * uy))
    for dx, dy in compass:
        cand = Point(
            float(ext_pt.x) + dx * dist_mm - dy * lateral_mm,
            float(ext_pt.y) + dy * dist_mm + dx * lateral_mm,
        )
        if (not site_union.contains(cand)) and float(site_union.distance(cand)) >= min_clear:
            return Point2D(x_mm=round(float(cand.x), 1), y_mm=round(float(cand.y), 1))

    hull = site_union.convex_hull
    hull_pt = nearest_points(hull.boundary, db_pt)[0]
    hc = hull.centroid
    hdx = float(hull_pt.x) - float(hc.x)
    hdy = float(hull_pt.y) - float(hc.y)
    hnorm = max(math.hypot(hdx, hdy), 1.0)
    hux, huy = hdx / hnorm, hdy / hnorm
    return Point2D(
        x_mm=round(float(hull_pt.x) + hux * dist_mm - huy * lateral_mm, 1),
        y_mm=round(float(hull_pt.y) + huy * dist_mm + hux * lateral_mm, 1),
    )


def _place_site_meter_and_earth_pit(
    building: BuildingModel,
    all_room_polys: list[Polygon],
    outer_ring: BaseGeometry,
    meter_override: Point2D | None,
    earth_pit_override: Point2D | None,
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
    flags: list[ReviewFlag],
) -> None:
    """Place EAC Meter Cabinet & TT Earth Inspection Pit site markers on exterior boundary."""
    # 6. EAC Meter Cabinet & TT Earth Inspection Pit Site Markers on exterior wall nearest DB
    if building.rooms:
        distinct_flrs = {r.floor for r in building.rooms}
        if building.sub_boards or len(distinct_flrs) >= 2:
            from cyelec.floors import ordered_building_floors, primary_floor_code

            if building.sub_boards:
                primary_floor = next(
                    (sb.floor for sb in building.sub_boards if sb.floor == "GF"),
                    building.sub_boards[0].floor,
                )
            else:
                primary_floor = primary_floor_code(ordered_building_floors(building))
            primary_rooms = [
                r for r in building.rooms if r.floor == primary_floor
            ] or building.rooms
            primary_polys = [safe_room_polygon(r.polygon_mm) for r in primary_rooms]
            site_union = unary_union(primary_polys)
            site_outer = site_union.boundary
            site_centroid = site_union.centroid
            ref_room_id = primary_rooms[0].id
        else:
            site_union = unary_union(all_room_polys)
            site_outer = outer_ring
            site_centroid = site_union.centroid
            ref_room_id = building.rooms[0].id

        db_pt = Point(building.db_anchor.location_mm.x_mm, building.db_anchor.location_mm.y_mm)
        ext_pt = nearest_points(site_outer, db_pt)[0]
        out_dx = float(ext_pt.x) - float(site_centroid.x)
        out_dy = float(ext_pt.y) - float(site_centroid.y)
        out_norm = max(math.hypot(out_dx, out_dy), 1.0)
        ux, uy = out_dx / out_norm, out_dy / out_norm
        mtr_loc = (
            Point2D(x_mm=round(meter_override.x_mm, 1), y_mm=round(meter_override.y_mm, 1))
            if meter_override is not None
            else _outside_site_offset(
                site_union, ext_pt, ux, uy, db_pt, dist_mm=180.0, lateral_mm=0.0
            )
        )
        pit_loc = (
            Point2D(x_mm=round(earth_pit_override.x_mm, 1), y_mm=round(earth_pit_override.y_mm, 1))
            if earth_pit_override is not None
            else _outside_site_offset(
                site_union, ext_pt, ux, uy, db_pt, dist_mm=700.0, lateral_mm=350.0
            )
        )
        devices.append(
            PlacedDevice(
                device_id=_next_dev("MTR"),
                room_id=ref_room_id,
                device_type=DeviceType.EAC_METER_CABINET,
                label="EAC Meter Cabinet (Verify Boundary on Site Plan)",
                location_mm=mtr_loc,
                mounting_height_mm=1500.0,
                ip_rating="IP65",
            )
        )
        devices.append(
            PlacedDevice(
                device_id=_next_dev("EP"),
                room_id=ref_room_id,
                device_type=DeviceType.EARTH_PIT,
                label="TT Earth Pit (Cu Rod Ø16x1200mm)",
                location_mm=pit_loc,
                mounting_height_mm=0.0,
                ip_rating="IP68",
            )
        )
        flags.append(
            ReviewFlag(
                code="EAC_METER_AND_EARTH_PIT_SITE_VERIFY",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="Cyprus EAC Metering & TT Earthing Requirements",
                message=(
                    "EAC Meter Cabinet and TT Earth Inspection Pit markers are placed adjacent to "
                    "the nearest exterior wall; confirm exact plot-boundary coordinates on the "
                    "official Land Registry cadastral site plan."
                ),
                requires_etek_signoff=True,
            )
        )
