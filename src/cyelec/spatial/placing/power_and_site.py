"""Socket, HVAC, appliance, EAC meter cabinet & site earth pit placement."""

from __future__ import annotations

import math
from collections.abc import Callable

from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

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
    # 3. Twin 13A Socket Outlets (furniture-aware bedside snapping; never in wet-zone excl.)
    if rt.socket_count_default > 0 and rt.socket_group != "none":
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

        rem_count = max(0, rt.socket_count_default - len(furn_sock_pts))
        sock_pts = furn_sock_pts + _place_points_along_candidates(valid_walls, rem_count)
        mount_h = 1150.0 if room.normalized_type.value in ("kitchen", "utility") else 450.0
        sock_ip = "IP65" if room.is_outdoor else "IP20"
        for idx, (spt, sang) in enumerate(sock_pts, start=1):
            is_bedside = idx <= len(furn_sock_pts)
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("S"),
                    room_id=room.id,
                    device_type=DeviceType.SOCKET_TWIN,
                    label=(
                        f"Bedside Twin 13A Socket {idx} ({room.raw_label})"
                        if is_bedside
                        else f"Twin 13A Socket {idx} ({room.raw_label})"
                    ),
                    location_mm=spt,
                    mounting_height_mm=650.0 if is_bedside else mount_h,
                    wall_angle_deg=sang,
                    ip_rating=sock_ip,
                )
            )
        if len(sock_pts) < rt.socket_count_default:
            flags.append(
                ReviewFlag(
                    code="INSUFFICIENT_VALID_WALL_FOR_SOCKETS",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Room {room.id} ({room.raw_label}) placed {len(sock_pts)}/"
                        f"{rt.socket_count_default} default sockets due to door/window/"
                        "wet-zone wall clearances."
                    ),
                )
            )

    # 4. Split A/C Unit & Isolator (only when commercial OR residential hvac_mode == split_ac)
    if (
        rt.has_split_ac
        and rt.ac_electrical_w > 0.0
        and (is_commercial_building(building) or active_brief.hvac_mode == "split_ac")
    ):
        ext_walls = [c for c in valid_walls if c.is_exterior]
        ac_pool = ext_walls if ext_walls else valid_walls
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
                mounting_height_mm=2200.0,
                wall_angle_deg=ac_ang,
                ip_rating="IP20",
            )
        )

    # 5. Dedicated Appliance Outlets + Cyprus Control Switches (45A CCU, 20A DP WH)
    is_comm = is_commercial_building(building)
    room_apps = [
        a
        for a in rt.dedicated_appliances
        if a.key not in emitted_appliance_keys
        and not (
            is_comm
            and room.normalized_type == RoomType.KITCHEN
            and a.category.value in ("cooker", "oven")
        )
    ]
    if room_apps:
        app_pts = _place_points_along_candidates(valid_walls, len(room_apps), min_spacing_mm=450.0)
        for idx, app in enumerate(room_apps):
            emitted_appliance_keys.add(app.key)
            if idx < len(app_pts):
                loc, ang = app_pts[idx]
            else:
                loc, ang = room.centroid_mm(), 0.0

            if app.category.value == "cooker":
                dtype = DeviceType.COOKER_OUTLET
                app_height = 450.0
            elif app.category.value == "oven":
                dtype = DeviceType.OVEN_OUTLET
                app_height = 450.0
            elif app.category.value == "water_heater":
                dtype = DeviceType.WATER_HEATER_ISOLATOR
                app_height = 1600.0
            else:
                dtype = DeviceType.APPLIANCE_OUTLET
                app_height = 450.0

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
                devices.append(
                    PlacedDevice(
                        device_id=_next_dev("CCU"),
                        room_id=room.id,
                        device_type=DeviceType.COOKER_CONTROL_UNIT,
                        label=f"45A DP Cooker Control Unit ({room.raw_label})",
                        location_mm=ccu_loc,
                        mounting_height_mm=1150.0,
                        wall_angle_deg=ang,
                        ip_rating="IP20",
                        appliance_key=app.key,
                    )
                )
            # Pair Cyprus 20A DP Switch + Neon (H=+1200mm) beside solar/immersion WH outlet
            elif dtype == DeviceType.WATER_HEATER_ISOLATOR:
                dp_loc = _offset_along_wall(loc, ang, 260.0)
                devices.append(
                    PlacedDevice(
                        device_id=_next_dev("WHDP"),
                        room_id=room.id,
                        device_type=DeviceType.WATER_HEATER_DP_SWITCH,
                        label=f"20A DP Water Heater Switch + Neon ({room.raw_label})",
                        location_mm=dp_loc,
                        mounting_height_mm=1200.0,
                        wall_angle_deg=ang,
                        ip_rating="IP20",
                        appliance_key=app.key,
                    )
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
        if building.sub_boards:
            primary_floor = next(
                (sb.floor for sb in building.sub_boards if sb.floor == "GF"),
                building.sub_boards[0].floor,
            )
            primary_rooms = [
                r for r in building.rooms if r.floor == primary_floor
            ] or building.rooms
            primary_polys = [
                Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]) for r in primary_rooms
            ]
            site_union = unary_union(primary_polys)
            site_outer = site_union.boundary
            site_centroid = site_union.centroid
            ref_room_id = primary_rooms[0].id
        else:
            site_outer = outer_ring
            site_centroid = unary_union(all_room_polys).centroid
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
            else Point2D(
                x_mm=round(float(ext_pt.x) + ux * 180.0, 1),
                y_mm=round(float(ext_pt.y) + uy * 180.0, 1),
            )
        )
        pit_loc = (
            Point2D(x_mm=round(earth_pit_override.x_mm, 1), y_mm=round(earth_pit_override.y_mm, 1))
            if earth_pit_override is not None
            else Point2D(
                x_mm=round(float(ext_pt.x) + ux * 700.0 - uy * 350.0, 1),
                y_mm=round(float(ext_pt.y) + uy * 700.0 + ux * 350.0, 1),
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
