"""Wall-priority device decollision and switch-leg connectivity builder."""

from __future__ import annotations

import math

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.prepared import prep

from cyelec.models.building import (
    BuildingModel,
    Point2D,
    Room,
)
from cyelec.models.spatial import DeviceType, PlacedDevice, RoomWetZones, SwitchLeg
from cyelec.spatial.placing.walls import (
    _door_forbidden_geometry,
)
from cyelec.spatial.wet_zones import (
    is_point_in_socket_exclusion,
    is_point_in_wet_zone_0_1,
    is_point_in_wet_zone_0_1_2,
)

_ZONE_2_PERMITTED_WALL_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.MIRROR_LIGHT,
        DeviceType.SHAVER_SOCKET,
        DeviceType.TOWEL_RAIL_FCU,
    }
)

_CEILING_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.EXHAUST_FAN,
        DeviceType.SMOKE_DETECTOR,
        DeviceType.HEAT_DETECTOR,
        DeviceType.EMERGENCY_LUMINAIRE,
        DeviceType.PIR_OCCUPANCY_SENSOR,
        DeviceType.WIFI_AP,
    }
)

_EXTERIOR_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
        DeviceType.EV_WALLBOX,
        DeviceType.HEAT_PUMP_OUTDOOR,
        DeviceType.VRV_OUTDOOR,
        DeviceType.GATE_MOTOR,
        DeviceType.POOL_SUB_DB,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.EXTERIOR_FACADE_LIGHT,
        DeviceType.EXTERIOR_SOCKET_IP65,
        DeviceType.CCTV_CAMERA,
        DeviceType.ALARM_SIREN,
        DeviceType.INTERCOM_OUTDOOR,
    }
)

_PAIRED_WALL_ACCESSORIES: frozenset[frozenset[DeviceType]] = frozenset(
    {
        frozenset({DeviceType.DATA_RJ45, DeviceType.TV_OUTLET}),
        frozenset({DeviceType.TELECOM_CABINET, DeviceType.TV_ANTENNA_RISER}),
        frozenset({DeviceType.COOKER_OUTLET, DeviceType.COOKER_CONTROL_UNIT}),
        frozenset({DeviceType.WATER_HEATER_ISOLATOR, DeviceType.WATER_HEATER_DP_SWITCH}),
        frozenset({DeviceType.SWITCH, DeviceType.FAN_ISOLATOR_3P}),
    }
)


def _wall_priority(dev: PlacedDevice, *, has_telecom_override: bool) -> int:
    if dev.device_type == DeviceType.TELECOM_CABINET and has_telecom_override:
        return 0
    if dev.device_type in (
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.STAIRCASE_PUSHBUTTON,
        DeviceType.DOORBELL_PUSHBUTTON,
        DeviceType.FAN_ISOLATOR_3P,
        DeviceType.MIRROR_LIGHT,
    ):
        return 0
    if dev.device_type == DeviceType.SOCKET_TWIN:
        return 1
    if dev.device_type in (
        DeviceType.COOKER_OUTLET,
        DeviceType.OVEN_OUTLET,
        DeviceType.WATER_HEATER_ISOLATOR,
        DeviceType.HEATER_DP_SWITCH,
        DeviceType.BOILER_ISOLATOR,
        DeviceType.TOWEL_RAIL_FCU,
        DeviceType.APPLIANCE_OUTLET,
        DeviceType.SPLIT_AC,
        DeviceType.HEAT_PUMP_HYDROBOX,
        DeviceType.UFH_MANIFOLD,
        DeviceType.WATER_BOOSTER_PUMP,
        DeviceType.VRV_INDOOR_ISOLATOR,
        DeviceType.LIFT_ISOLATOR_3P,
        DeviceType.EV_SUB_DB,
        DeviceType.CO_JET_FAN,
    ):
        return 2
    return 3


def _local_wall_angle(room: Room, x_mm: float, y_mm: float) -> float:
    pts = room.polygon_mm
    n = len(pts)
    if n < 2:
        return 0.0
    pt = Point(x_mm, y_mm)
    best_d = float("inf")
    best_ang = 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        seg = LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)])
        d = float(seg.distance(pt))
        if d < best_d:
            best_d = d
            best_ang = math.degrees(math.atan2(b.y_mm - a.y_mm, b.x_mm - a.x_mm)) % 360.0
    return round(best_ang, 1)


def _decollide_ceiling_devices(
    updated: list[PlacedDevice],
    rooms_by_id: dict[str, Room],
    rpoly_by_id: dict[str, Polygon],
) -> None:
    """Pass A: Separate exhaust fans, smoke/heat detectors & Wi-Fi APs from luminaires."""
    accepted_ceiling: list[tuple[float, float, str]] = []
    ceiling_indices = [i for i, d in enumerate(updated) if d.device_type in _CEILING_DEVICE_TYPES]
    ceiling_indices.sort(
        key=lambda i: (
            0 if updated[i].device_type in (DeviceType.LUMINAIRE, DeviceType.PENDANT_LIGHT) else 1,
            i,
        )
    )
    for idx in ceiling_indices:
        dev = updated[idx]
        room = rooms_by_id.get(dev.room_id)
        if room is None:
            accepted_ceiling.append((dev.location_mm.x_mm, dev.location_mm.y_mm, ""))
            continue
        flr = room.floor
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm
        same_flr = [(ax, ay) for ax, ay, af in accepted_ceiling if af == flr]

        if dev.device_type == DeviceType.LUMINAIRE or (
            dev.device_type == DeviceType.EMERGENCY_LUMINAIRE and "exterior" in dev.label.lower()
        ):
            accepted_ceiling.append((x0, y0, flr))
            continue
        if dev.device_type == DeviceType.PENDANT_LIGHT and (
            not same_flr or min(math.hypot(x0 - ax, y0 - ay) for ax, ay in same_flr) >= 150.0
        ):
            accepted_ceiling.append((x0, y0, flr))
            continue

        rpoly = rpoly_by_id[room.id]
        cent = room.centroid_mm()
        avoid_centroid = (
            dev.device_type
            in (DeviceType.SMOKE_DETECTOR, DeviceType.HEAT_DETECTOR, DeviceType.WIFI_AP)
            and room.area_m2 >= 6.0
        )

        def _ceil_min_d(cx: float, cy: float, pts: list[tuple[float, float]]) -> float:
            if not pts:
                return 9999.0
            return min(math.hypot(cx - ax, cy - ay) for ax, ay in pts)

        cur_d = _ceil_min_d(x0, y0, same_flr)
        cent_d = math.hypot(x0 - cent.x_mm, y0 - cent.y_mm)
        if cur_d < 360.0 or (avoid_centroid and cent_d < 320.0):
            inner = rpoly.buffer(-160.0)
            target_poly = inner if (not inner.is_empty and inner.area > 0.0) else rpoly
            bminx, bminy, bmaxx, bmaxy = rpoly.bounds
            candidates: list[tuple[float, float]] = [
                (bminx + 0.80 * (bmaxx - bminx), bminy + 0.80 * (bmaxy - bminy)),
                (bminx + 0.22 * (bmaxx - bminx), bminy + 0.78 * (bmaxy - bminy)),
                (bminx + 0.78 * (bmaxx - bminx), bminy + 0.22 * (bmaxy - bminy)),
                (bminx + 0.22 * (bmaxx - bminx), bminy + 0.22 * (bmaxy - bminy)),
            ]
            for rad in (400.0, 560.0, 740.0, 950.0, 1200.0):
                for deg in range(0, 360, 30):
                    ar = math.radians(deg)
                    candidates.append(
                        (cent.x_mm + rad * math.cos(ar), cent.y_mm + rad * math.sin(ar))
                    )

            best_xy = (x0, y0)
            best_score = cur_d + (min(cent_d, 400.0) * 0.25 if avoid_centroid else 0.0)
            for cx, cy in candidates:
                if not target_poly.contains(Point(cx, cy)):
                    continue
                d_peer = _ceil_min_d(cx, cy, same_flr)
                d_cent = math.hypot(cx - cent.x_mm, cy - cent.y_mm)
                score = d_peer + (min(d_cent, 420.0) * 0.25 if avoid_centroid else 0.0)
                if d_peer >= 440.0 and ((not avoid_centroid) or d_cent >= 360.0):
                    best_xy = (cx, cy)
                    break
                if score > best_score:
                    best_score = score
                    best_xy = (cx, cy)

            updated[idx] = dev.model_copy(
                update={
                    "location_mm": Point2D(x_mm=round(best_xy[0], 1), y_mm=round(best_xy[1], 1))
                }
            )
            x0, y0 = best_xy
        accepted_ceiling.append((x0, y0, flr))


def _decollide_wall_devices(
    building: BuildingModel,
    updated: list[PlacedDevice],
    rooms_by_id: dict[str, Room],
    rpoly_by_id: dict[str, Polygon],
    wz_by_room: dict[str, RoomWetZones],
    *,
    telecom_override: Point2D | None,
) -> None:
    """Pass B: Stagger same-room & back-to-back partition wall devices."""
    win_parts = [
        LineString([(w.start.x_mm, w.start.y_mm), (w.end.x_mm, w.end.y_mm)]).buffer(120.0)
        for w in building.windows
    ]
    all_window_buf: BaseGeometry = unary_union(win_parts) if win_parts else Polygon()
    prep_window_buf = prep(all_window_buf) if not all_window_buf.is_empty else None
    door_parts = [_door_forbidden_geometry(d) for d in building.doors]
    all_door_buf: BaseGeometry = unary_union(door_parts) if door_parts else Polygon()
    prep_door_buf = prep(all_door_buf) if not all_door_buf.is_empty else None

    wall_indices = [
        i
        for i, d in enumerate(updated)
        if d.device_type not in _CEILING_DEVICE_TYPES
        and d.device_type not in _EXTERIOR_DEVICE_TYPES
    ]
    wall_indices.sort(
        key=lambda i: (
            _wall_priority(updated[i], has_telecom_override=telecom_override is not None),
            i,
        )
    )
    accepted_wall: list[tuple[float, float, str, DeviceType]] = []
    # Seed DB / sub-board wall footprints so switches/keypads/PIRs never sit over MDB/DB1
    db_pt = Point(building.db_anchor.location_mm.x_mm, building.db_anchor.location_mm.y_mm)
    db_flr = building.rooms[0].floor if building.rooms else "GF"
    if building.rooms:
        best_r = min(building.rooms, key=lambda r: rpoly_by_id[r.id].distance(db_pt))
        db_flr = best_r.floor
    accepted_wall.append(
        (
            building.db_anchor.location_mm.x_mm,
            building.db_anchor.location_mm.y_mm,
            db_flr,
            DeviceType.TELECOM_CABINET,
        )
    )
    for sb in building.sub_boards:
        accepted_wall.append(
            (sb.location_mm.x_mm, sb.location_mm.y_mm, sb.floor, DeviceType.TELECOM_CABINET)
        )

    def _pair_min_sep(a: DeviceType, b: DeviceType) -> float:
        pair = frozenset({a, b})
        if pair == frozenset({DeviceType.TELECOM_CABINET, DeviceType.ALARM_PANEL}):
            return 420.0
        if pair in _PAIRED_WALL_ACCESSORIES:
            return 220.0
        return 290.0

    def _violates(
        cx: float,
        cy: float,
        dt: DeviceType,
        peers: list[tuple[float, float, DeviceType]],
    ) -> bool:
        return any(math.hypot(cx - ax, cy - ay) < _pair_min_sep(dt, at) for ax, ay, at in peers)

    def _min_peer_d(
        cx: float,
        cy: float,
        peers: list[tuple[float, float, DeviceType]],
    ) -> float:
        if not peers:
            return 9999.0
        return min(math.hypot(cx - ax, cy - ay) for ax, ay, _ in peers)

    offsets = (
        340.0,
        -340.0,
        520.0,
        -520.0,
        740.0,
        -740.0,
        980.0,
        -980.0,
        1260.0,
        -1260.0,
        1580.0,
        -1580.0,
        1950.0,
        -1950.0,
        2400.0,
        -2400.0,
        2900.0,
        -2900.0,
        3500.0,
        -3500.0,
        4200.0,
        -4200.0,
        5000.0,
        -5000.0,
    )

    for idx in wall_indices:
        dev = updated[idx]
        room = rooms_by_id.get(dev.room_id)
        if room is None:
            accepted_wall.append((dev.location_mm.x_mm, dev.location_mm.y_mm, "", dev.device_type))
            continue
        flr = room.floor
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm

        # Never relocate explicitly overridden telecom rack or wet-room exterior switches/isolators
        is_locked = (
            dev.device_type == DeviceType.TELECOM_CABINET and telecom_override is not None
        ) or (
            room.is_wet_room and dev.device_type in (DeviceType.SWITCH, DeviceType.FAN_ISOLATOR_3P)
        )
        same_flr_wall = [(ax, ay, at) for ax, ay, af, at in accepted_wall if af == flr]

        if (not is_locked) and _violates(x0, y0, dev.device_type, same_flr_wall):
            rpoly = rpoly_by_id[room.id]
            boundary = rpoly.exterior
            perim = float(boundary.length)
            room_wz = wz_by_room.get(room.id)
            if perim > 400.0:
                s0 = float(boundary.project(Point(x0, y0)))
                best_xy = (x0, y0)
                best_d = _min_peer_d(x0, y0, same_flr_wall)
                found_clear = False
                for delta in offsets:
                    pt = boundary.interpolate((s0 + delta) % perim)
                    cx, cy = float(pt.x), float(pt.y)
                    cand_p2d = Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1))
                    if prep_door_buf is not None and prep_door_buf.contains(pt):
                        continue
                    if (
                        dev.device_type != DeviceType.SHUTTER_SWITCH
                        and prep_window_buf is not None
                        and prep_window_buf.contains(pt)
                    ):
                        continue
                    if dev.device_type == DeviceType.SOCKET_TWIN:
                        if is_point_in_socket_exclusion(cand_p2d, room_wz):
                            continue
                    elif dev.device_type in _ZONE_2_PERMITTED_WALL_TYPES:
                        if is_point_in_wet_zone_0_1(cand_p2d, room_wz):
                            continue
                    elif is_point_in_wet_zone_0_1_2(cand_p2d, room_wz):
                        continue
                    if not _violates(cx, cy, dev.device_type, same_flr_wall):
                        best_xy = (cx, cy)
                        found_clear = True
                        break
                    md = _min_peer_d(cx, cy, same_flr_wall)
                    if md > best_d:
                        best_d = md
                        best_xy = (cx, cy)

                if found_clear or best_d > _min_peer_d(x0, y0, same_flr_wall) + 40.0:
                    new_ang = _local_wall_angle(room, best_xy[0], best_xy[1])
                    updated[idx] = dev.model_copy(
                        update={
                            "location_mm": Point2D(
                                x_mm=round(best_xy[0], 1), y_mm=round(best_xy[1], 1)
                            ),
                            "wall_angle_deg": new_ang,
                        }
                    )
                    x0, y0 = best_xy

        accepted_wall.append((x0, y0, flr, dev.device_type))


def _decollide_exterior_devices(
    updated: list[PlacedDevice],
    *,
    meter_override: Point2D | None,
    earth_pit_override: Point2D | None,
) -> None:
    """Pass C: Prevent overlapping exterior site markers."""
    ext_indices = [i for i, d in enumerate(updated) if d.device_type in _EXTERIOR_DEVICE_TYPES]
    accepted_ext: list[tuple[float, float]] = []
    for idx in ext_indices:
        dev = updated[idx]
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm
        locked_ext = (
            dev.device_type == DeviceType.EAC_METER_CABINET and meter_override is not None
        ) or (dev.device_type == DeviceType.EARTH_PIT and earth_pit_override is not None)
        ext_close = any(math.hypot(x0 - ax, y0 - ay) < 340.0 for ax, ay in accepted_ext)
        if (not locked_ext) and ext_close:
            for dx, dy in (
                (460.0, 0.0),
                (-460.0, 0.0),
                (0.0, -460.0),
                (0.0, 460.0),
                (680.0, -320.0),
                (-680.0, -320.0),
            ):
                cx, cy = x0 + dx, y0 + dy
                if all(math.hypot(cx - ax, cy - ay) >= 340.0 for ax, ay in accepted_ext):
                    updated[idx] = dev.model_copy(
                        update={"location_mm": Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1))}
                    )
                    x0, y0 = cx, cy
                    break
        accepted_ext.append((x0, y0))


def _decollide_placed_devices(
    building: BuildingModel,
    devices: list[PlacedDevice],
    wet_zones: list[RoomWetZones],
    *,
    meter_override: Point2D | None = None,
    earth_pit_override: Point2D | None = None,
    telecom_override: Point2D | None = None,
) -> list[PlacedDevice]:
    """Deterministically separate colliding ceiling, wall & exterior devices while keeping rules."""
    if not devices or not building.rooms:
        return devices

    from cyelec.spatial.placing.walls import safe_room_polygon

    rooms_by_id = {r.id: r for r in building.rooms}
    rpoly_by_id = {r.id: safe_room_polygon(r.polygon_mm) for r in building.rooms}
    wz_by_room = {w.room_id: w for w in wet_zones}
    updated: list[PlacedDevice] = list(devices)

    _decollide_ceiling_devices(updated, rooms_by_id, rpoly_by_id)
    _decollide_wall_devices(
        building,
        updated,
        rooms_by_id,
        rpoly_by_id,
        wz_by_room,
        telecom_override=telecom_override,
    )
    _decollide_exterior_devices(
        updated,
        meter_override=meter_override,
        earth_pit_override=earth_pit_override,
    )
    return updated


def build_switch_legs(devices: list[PlacedDevice]) -> list[SwitchLeg]:
    """Build deterministic SwitchLeg control links from circuit-bound switches & fan isolators."""
    legs: list[SwitchLeg] = []
    for dev in devices:
        if dev.device_type not in (
            DeviceType.SWITCH,
            DeviceType.DIMMER_SWITCH,
            DeviceType.FAN_ISOLATOR_3P,
        ):
            continue
        if not dev.controlled_device_ids:
            continue
        st = dev.switch_type or "1G1W"
        legs.append(
            SwitchLeg(
                switch_id=dev.device_id,
                room_id=dev.room_id,
                group_label=dev.switch_group or "a",
                switch_type=st,
                is_two_way=("2W" in st or "INT" in st),
                target_device_ids=list(dev.controlled_device_ids),
                circuit_id=dev.circuit_id,
            )
        )
    return legs
