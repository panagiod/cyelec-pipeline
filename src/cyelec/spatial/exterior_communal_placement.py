"""Module A exterior lighting/IP65 power & Module B communal/lift/parking placement."""

from __future__ import annotations

import math
from typing import Protocol

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from cyelec.models.building import BuildingModel, Point2D, Room, RoomType
from cyelec.models.electrical import ResidentialSystemsBrief
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.solver.grouping.helpers import (
    PARKING_ROOM_TYPES,
    is_apartment_block,
    is_communal_building,
    is_whole_building_exterior_scope,
)
from cyelec.spatial.placing.walls import safe_room_polygon


class _Stage5PlacementCtx(Protocol):
    building: BuildingModel
    brief: ResidentialSystemsBrief
    is_comm: bool
    is_house: bool
    minx: float
    miny: float
    maxx: float
    maxy: float
    primary_room: Room
    distinct_floors: list[str]
    new_devices: list[PlacedDevice]

    def next_id(self, prefix: str) -> str: ...
    def wall_point(self, room: Room, frac: float = 0.35) -> tuple[Point2D, float]: ...


def _extract_outer_segments(
    geom: BaseGeometry,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Extract exterior boundary segments from a Polygon or MultiPolygon union."""
    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    polys: list[BaseGeometry] = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    for part in polys:
        if not isinstance(part, Polygon) or part.is_empty:
            continue
        coords = list(part.exterior.coords)
        for i in range(len(coords) - 1):
            ax, ay = float(coords[i][0]), float(coords[i][1])
            bx, by = float(coords[i + 1][0]), float(coords[i + 1][1])
            if math.hypot(bx - ax, by - ay) >= 80.0:
                segs.append(((ax, ay), (bx, by)))
    return segs


def _snap_to_gf_outer_wall(
    gf_rooms: list[tuple[Room, Polygon]],
    gf_union: BaseGeometry,
    outer_segs: list[tuple[tuple[float, float], tuple[float, float]]],
    target_x: float,
    target_y: float,
    occupied_pts: list[tuple[float, float]],
    *,
    outward_mm: float = 155.0,
    min_sep_mm: float = 320.0,
) -> tuple[str, Point2D, float]:
    """Snap a target exterior point onto the nearest true GF exterior wall + outward offset."""
    if not outer_segs or not gf_rooms:
        rid = gf_rooms[0][0].id if gf_rooms else "R1"
        occupied_pts.append((target_x, target_y))
        return rid, Point2D(x_mm=round(target_x, 1), y_mm=round(target_y, 1)), 0.0

    tgt = Point(target_x, target_y)
    # Rank outer segments by distance to target so we can fall back to the next closest
    # segment if a tight corner is already crowded.
    ranked: list[tuple[float, tuple[float, float], tuple[float, float], float]] = []
    for a, b in outer_segs:
        ls = LineString([a, b])
        d = float(ls.distance(tgt))
        t_pos = float(ls.project(tgt))
        ranked.append((d, a, b, t_pos))
    ranked.sort(key=lambda item: item[0])

    centroid = gf_union.centroid
    best_choice: tuple[float, str, float, float, float] | None = None

    for _, (ax, ay), (bx, by), t_pos in ranked[:6]:
        seg_len = math.hypot(bx - ax, by - ay)
        if seg_len < 80.0:
            continue
        tx, ty = (bx - ax) / seg_len, (by - ay) / seg_len
        ang = math.degrees(math.atan2(ty, tx)) % 360.0

        # Pick outward unit normal (points outside gf_union).
        mid_x, mid_y = (ax + bx) * 0.5, (ay + by) * 0.5
        n1 = (-ty, tx)
        n2 = (ty, -tx)
        out1 = not gf_union.contains(Point(mid_x + n1[0] * 35.0, mid_y + n1[1] * 35.0))
        out2 = not gf_union.contains(Point(mid_x + n2[0] * 35.0, mid_y + n2[1] * 35.0))
        if out1 and not out2:
            nx, ny = n1
        elif out2 and not out1:
            nx, ny = n2
        else:
            d1 = math.hypot(mid_x + n1[0] * 100.0 - centroid.x, mid_y + n1[1] * 100.0 - centroid.y)
            d2 = math.hypot(mid_x + n2[0] * 100.0 - centroid.x, mid_y + n2[1] * 100.0 - centroid.y)
            nx, ny = n1 if d1 >= d2 else n2

        margin = min(220.0, seg_len * 0.12)
        base_t = max(margin, min(seg_len - margin, t_pos))
        for dt in (0.0, 420.0, -420.0, 840.0, -840.0, 1260.0, -1260.0):
            cand_t = max(margin, min(seg_len - margin, base_t + dt))
            wx = ax + tx * cand_t
            wy = ay + ty * cand_t
            cx = wx + nx * outward_mm
            cy = wy + ny * outward_mm
            if gf_union.contains(Point(cx, cy)):
                cx = wx + nx * 90.0
                cy = wy + ny * 90.0
            sep = (
                min(math.hypot(cx - ox, cy - oy) for ox, oy in occupied_pts)
                if occupied_pts
                else 9999.0
            )
            wall_pt = Point(wx, wy)
            owner = min(gf_rooms, key=lambda rp: float(rp[1].distance(wall_pt)))[0]
            if sep >= min_sep_mm:
                occupied_pts.append((cx, cy))
                return owner.id, Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1)), round(ang, 1)
            if best_choice is None or sep > best_choice[0]:
                best_choice = (sep, owner.id, cx, cy, ang)

    if best_choice is not None:
        _, owner_id, cx, cy, ang = best_choice
        occupied_pts.append((cx, cy))
        return owner_id, Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1)), round(ang, 1)

    fallback_id = gf_rooms[0][0].id
    occupied_pts.append((target_x, target_y))
    return fallback_id, Point2D(x_mm=round(target_x, 1), y_mm=round(target_y, 1)), 0.0


def place_exterior_and_communal_systems(ctx: _Stage5PlacementCtx) -> None:
    """Place Module A exterior lighting/IP65/EM & Module B communal/lift/parking devices."""
    building, brief = ctx.building, ctx.brief
    is_apt_block = is_apartment_block(building)
    is_communal = is_communal_building(building)
    is_whole_ext = is_whole_building_exterior_scope(building)
    is_multistorey = len(ctx.distinct_floors) >= 2

    # Anchor ground-level exterior fixtures strictly to the Ground Floor architectural envelope
    # (avoids spanning the inter-sheet gap on multi-floor side-by-side CAD plans AND snaps every
    # wall fixture cleanly onto a real exterior wall segment on L-/U-shaped footprints).
    gf_rooms = [r for r in building.rooms if r.floor.upper() == "GF"]
    if not gf_rooms and building.rooms:
        first_flr = building.rooms[0].floor
        gf_rooms = [r for r in building.rooms if r.floor == first_flr]
    gf_room_polys = [(r, safe_room_polygon(r.polygon_mm)) for r in gf_rooms]
    gf_union = unary_union([p for _, p in gf_room_polys]) if gf_room_polys else Polygon()
    outer_segs = _extract_outer_segments(gf_union)
    if not gf_union.is_empty:
        gf_minx, gf_miny, gf_maxx, gf_maxy = (float(v) for v in gf_union.bounds)
    else:
        gf_minx, gf_miny, gf_maxx, gf_maxy = ctx.minx, ctx.miny, ctx.maxx, ctx.maxy
    mid_x = (gf_minx + gf_maxx) * 0.5
    mid_y = (gf_miny + gf_maxy) * 0.5
    occupied_pts: list[tuple[float, float]] = [
        (d.location_mm.x_mm, d.location_mm.y_mm) for d in ctx.new_devices
    ]

    # Module A: Exterior Facade/Entrance/Bollard Lighting, IP65 Sockets & Final-Exit Emergency
    if brief.include_site_works and brief.include_exterior_power_lighting and is_whole_ext:
        high_out = ctx.is_comm or is_apt_block or building.total_floor_area_m2 >= 250.0
        facade_w = 22.0 if high_out else 14.0
        facade_lm = 2400 if high_out else 1450
        bollard_w = 15.0 if high_out else 12.0
        bollard_lm = 1500 if high_out else 1100

        if ctx.is_comm:
            opir_rid, opir_loc, opir_ang = _snap_to_gf_outer_wall(
                gf_room_polys, gf_union, outer_segs, mid_x, gf_miny - 140.0, occupied_pts
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("OPIR"),
                    room_id=opir_rid,
                    device_type=DeviceType.OUTDOOR_PIR_LIGHT,
                    label="IP65 Exterior Main Entrance PIR / Photocell Floodlight (H+2400)",
                    location_mm=opir_loc,
                    mounting_height_mm=2400.0,
                    wall_angle_deg=opir_ang,
                    ip_rating="IP65",
                    luminaire_wattage_w=24.0,
                    luminaire_fixture_type="IP65 LED PIR Floodlight (EN 12464-2)",
                    lumens=2600,
                    target_lux=80,
                )
            )

        facade_targets = [
            (gf_minx + (gf_maxx - gf_minx) * 0.22, gf_miny - 160.0, "Front-West Elevation"),
            (gf_minx + (gf_maxx - gf_minx) * 0.78, gf_miny - 160.0, "Front-East Elevation"),
            (mid_x, gf_maxy + 160.0, "Rear Elevation"),
        ]
        if (gf_maxy - gf_miny) >= 7500.0:
            facade_targets.append((gf_maxx + 160.0, mid_y, "East Side Elevation"))
        if high_out and (gf_maxx - gf_minx) >= 14000.0:
            facade_targets.append((gf_minx - 160.0, mid_y, "West Side Elevation"))
        for fx, fy, flbl in facade_targets:
            f_rid, f_loc, f_ang = _snap_to_gf_outer_wall(
                gf_room_polys, gf_union, outer_segs, fx, fy, occupied_pts
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("EXTL"),
                    room_id=f_rid,
                    device_type=DeviceType.EXTERIOR_FACADE_LIGHT,
                    label=f"IP65 Exterior Facade Wall Luminaire ({flbl})",
                    location_mm=f_loc,
                    mounting_height_mm=2400.0,
                    wall_angle_deg=f_ang,
                    ip_rating="IP65",
                    luminaire_wattage_w=facade_w,
                    luminaire_fixture_type="IP65 LED Architectural Facade Bulkhead (Sec. 714)",
                    lumens=facade_lm,
                    target_lux=20,
                )
            )

        ext_sock_targets = [
            (gf_minx + 1400.0, gf_miny - 160.0, "Front Exterior Service"),
            (gf_maxx - 1400.0, gf_maxy + 160.0, "Rear Terrace / Garden Service"),
        ]
        for sx, sy, slbl in ext_sock_targets:
            s_rid, s_loc, s_ang = _snap_to_gf_outer_wall(
                gf_room_polys, gf_union, outer_segs, sx, sy, occupied_pts
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("EXTS"),
                    room_id=s_rid,
                    device_type=DeviceType.EXTERIOR_SOCKET_IP65,
                    label=f"IP65 Weatherproof 13A Socket ({slbl}, 30mA RCBO)",
                    location_mm=s_loc,
                    mounting_height_mm=450.0,
                    wall_angle_deg=s_ang,
                    ip_rating="IP65",
                )
            )

        bollard_pts = [
            (gf_minx - 900.0, gf_miny - 900.0, "Front-West"),
            (mid_x, gf_miny - 1200.0, "Driveway"),
            (gf_maxx + 900.0, gf_miny - 900.0, "Front-East"),
            (mid_x, gf_maxy + 900.0, "Rear Walkway"),
        ]
        for bx, by, blbl in bollard_pts:
            occupied_pts.append((bx, by))
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("GB"),
                    room_id=ctx.primary_room.id,
                    device_type=DeviceType.GARDEN_BOLLARD,
                    label=f"IP65 LED Perimeter / Driveway Bollard ({blbl})",
                    location_mm=Point2D(x_mm=round(bx, 1), y_mm=round(by, 1)),
                    mounting_height_mm=800.0,
                    ip_rating="IP65",
                    luminaire_wattage_w=bollard_w,
                    luminaire_fixture_type="IP65 LED Bollard (EN 12464-2)",
                    lumens=bollard_lm,
                )
            )

        # BS 5266-1 Clause 5.2.8 Final-Exit Exterior Emergency Bulkhead
        if ctx.is_comm or is_communal or is_multistorey:
            em_rid, em_loc, em_ang = _snap_to_gf_outer_wall(
                gf_room_polys, gf_union, outer_segs, mid_x + 850.0, gf_miny - 160.0, occupied_pts
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("EM"),
                    room_id=em_rid,
                    device_type=DeviceType.EMERGENCY_LUMINAIRE,
                    label="Final-Exit Exterior Emergency Bulkhead IP65 (BS 5266-1 Cl. 5.2.8)",
                    location_mm=em_loc,
                    mounting_height_mm=2400.0,
                    wall_angle_deg=em_ang,
                    ip_rating="IP65",
                    luminaire_wattage_w=5.0,
                    luminaire_fixture_type="IP65 3h Exterior Emergency Bulkhead (BS 5266-1)",
                    lumens=320,
                )
            )

    # Module B: EN 81-20 Passenger Lift Isolator (once per lift core on primary floor)
    lift_rooms = [r for r in building.rooms if r.normalized_type == RoomType.LIFT_SHAFT]
    if lift_rooms:
        primary_lift = lift_rooms[0]
        l_loc, l_ang = ctx.wall_point(primary_lift, frac=0.25)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("QLIFT"),
                room_id=primary_lift.id,
                device_type=DeviceType.LIFT_ISOLATOR_3P,
                label=(
                    f"EN 81-20 Lockable 3P Lift Isolator & Fire Recall ({primary_lift.raw_label})"
                ),
                location_mm=l_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=l_ang,
                ip_rating="IP54",
            )
        )

    # Module B: Vehicular Gate / Parking Barrier / Garage Roller-Shutter Motor
    parking_rooms = [r for r in building.rooms if r.normalized_type in PARKING_ROOM_TYPES]
    if brief.include_gate_motor and (ctx.is_house or is_apt_block or bool(parking_rooms)):
        gate_host = parking_rooms[0] if parking_rooms else ctx.primary_room
        gate_loc = Point2D(x_mm=round(gf_minx + 1200.0, 1), y_mm=round(gf_miny - 1100.0, 1))
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("GATE"),
                room_id=gate_host.id,
                device_type=DeviceType.GATE_MOTOR,
                label=(
                    "Parking Barrier / Garage Roller-Shutter Motor & Beacon (IP65)"
                    if (is_apt_block or parking_rooms)
                    else "Sliding Yard Gate / Garage Motor + Photocells (IP65)"
                ),
                location_mm=gate_loc,
                mounting_height_mm=500.0,
                ip_rating="IP65",
            )
        )

    # Module B: EPBD EV-Ready Load-Managed Sub-DB (DB-EV)
    if (is_apt_block or bool(parking_rooms)) and brief.include_ev_parking_provision:
        if parking_rooms:
            ev_host_id = parking_rooms[0].id
            ev_loc, ev_ang = ctx.wall_point(parking_rooms[0], frac=0.32)
        else:
            ev_host_id, ev_loc, ev_ang = _snap_to_gf_outer_wall(
                gf_room_polys, gf_union, outer_segs, gf_minx - 240.0, gf_miny + 1500.0, occupied_pts
            )
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("DBEV"),
                room_id=ev_host_id,
                device_type=DeviceType.EV_SUB_DB,
                label="EV-Ready Load-Managed Sub-DB (DB-EV, BS 7671 Sec. 722)",
                location_mm=ev_loc,
                mounting_height_mm=1450.0,
                wall_angle_deg=ev_ang,
                ip_rating="IP65",
            )
        )

    # Module B: Underground Garage CO/NO2 Jet-Fan + Sump Pump & Residential Plant Room Booster Pump
    ug_rooms = [r for r in building.rooms if r.normalized_type == RoomType.UNDERGROUND_GARAGE]
    if ug_rooms:
        ug0 = ug_rooms[0]
        jf_loc, jf_ang = ctx.wall_point(ug0, frac=0.68)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("COFAN"),
                room_id=ug0.id,
                device_type=DeviceType.CO_JET_FAN,
                label=f"CO/NO2 Detection & Jet-Fan Smoke Extraction Isolator ({ug0.raw_label})",
                location_mm=jf_loc,
                mounting_height_mm=2200.0,
                wall_angle_deg=jf_ang,
                ip_rating="IP65",
            )
        )
        sp_loc, sp_ang = ctx.wall_point(ug0, frac=0.84)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("SUMP"),
                room_id=ug0.id,
                device_type=DeviceType.WATER_BOOSTER_PUMP,
                label=f"Basement Stormwater / Sewage Sump Pump Panel ({ug0.raw_label})",
                location_mm=sp_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=sp_ang,
                ip_rating="IP65",
            )
        )

    plant_rooms = [r for r in building.rooms if r.normalized_type == RoomType.PLANT_ROOM]
    if (not ctx.is_comm) and plant_rooms:
        pr0 = plant_rooms[0]
        wp_loc, wp_ang = ctx.wall_point(pr0, frac=0.52)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("WP"),
                room_id=pr0.id,
                device_type=DeviceType.WATER_BOOSTER_PUMP,
                label=(
                    f"Communal Duty/Standby Water Booster Pump Set ({pr0.raw_label})"
                    if is_apt_block
                    else f"Domestic Water Booster & Plant Pump Isolator ({pr0.raw_label})"
                ),
                location_mm=wp_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=wp_ang,
                ip_rating="IP55",
            )
        )
