"""Deterministic valid-wall electrical placement orchestrator."""

from __future__ import annotations

from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from cyelec.floors import compute_stairwell_floor_links, floor_sort_key
from cyelec.models.building import (
    BuildingModel,
    Point2D,
    RoomType,
)
from cyelec.models.electrical import ResidentialSystemsBrief, ReviewFlag, ReviewSeverity
from cyelec.models.spatial import DeviceType, PlacedDevice, RoomWetZones
from cyelec.solver.grouper import is_commercial_building
from cyelec.solver.residential_engineering import size_room_luminaires
from cyelec.spatial.placing.decollision import (
    _decollide_placed_devices,
    build_switch_legs,
)
from cyelec.spatial.placing.lighting import (
    _place_room_luminaires,
    _place_room_switches,
)
from cyelec.spatial.placing.power_and_site import (
    _place_room_sockets_hvac_appliances,
    _place_site_meter_and_earth_pit,
)
from cyelec.spatial.placing.walls import (
    _place_ceiling_luminaires,
    _plan_uniformity_fill_points,
    compute_valid_wall_segments,
    safe_room_polygon,
)
from cyelec.spatial.stage5_placement import place_stage5_residential_systems
from cyelec.standards_loader import StandardsBundle


def place_electrical_devices(
    building: BuildingModel,
    wet_zones: list[RoomWetZones],
    standards: StandardsBundle,
    *,
    brief: ResidentialSystemsBrief | None = None,
    meter_override: Point2D | None = None,
    earth_pit_override: Point2D | None = None,
    telecom_override: Point2D | None = None,
) -> tuple[list[PlacedDevice], list[ReviewFlag]]:
    """Deterministically place luminaires, switches, sockets, A/C, ELV, plant & site markers."""
    active_brief = brief or ResidentialSystemsBrief()
    tmpl_std = standards.room_templates
    wz_by_room = {w.room_id: w for w in wet_zones}
    is_comm = is_commercial_building(building)

    # Exact building outer boundary via unary_union on sanitized polygons (prevents GEOS crashes)
    all_room_polys = [safe_room_polygon(r.polygon_mm) for r in building.rooms]
    outer_ring: BaseGeometry = unary_union(all_room_polys).boundary
    indoor_polys = [
        safe_room_polygon(r.polygon_mm)
        for r in building.rooms
        if not r.is_outdoor and not r.is_wet_room
    ]
    indoor_union: BaseGeometry = unary_union(indoor_polys) if indoor_polys else Polygon()

    devices: list[PlacedDevice] = []
    flags: list[ReviewFlag] = []
    counters: dict[str, int] = {
        "L": 0,
        "PD": 0,
        "WS": 0,
        "ML": 0,
        "EF": 0,
        "SW": 0,
        "DIM": 0,
        "FI": 0,
        "S": 0,
        "SHV": 0,
        "OCC": 0,
        "AC": 0,
        "APP": 0,
        "CCU": 0,
        "WHDP": 0,
        "MTR": 0,
        "EP": 0,
    }

    def _next_dev(prefix: str) -> str:
        counters[prefix] = counters.get(prefix, 0) + 1
        return f"DEV-{prefix}{counters[prefix]}"

    emitted_appliance_keys: set[str] = set()
    stair_links = compute_stairwell_floor_links(building)
    if stair_links:
        ordered_st_flrs = sorted(stair_links.keys(), key=floor_sort_key)
        chain_desc = " ↔ ".join(
            f"{flr} ({'1G-INT' if stair_links[flr].role == 'middle' else '1G2W'})"
            for flr in ordered_st_flrs
        )
        primary_bid = next(
            (sb.board_id for sb in building.sub_boards if sb.floor == "GF"),
            building.sub_boards[0].board_id if building.sub_boards else building.db_anchor.id,
        )
        flags.append(
            ReviewFlag(
                code="STAIRWELL_SHARED_CROSS_FLOOR_CIRCUIT",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Reg. 314.1 / BS 5266-1 / BS 5839-6",
                message=(
                    f"Multi-storey stairwell across {'–'.join(ordered_st_flrs)} is engineered on "
                    f"ONE shared lighting circuit from {primary_bid} (no cross-board borrowed "
                    f"neutral), linked via cross-floor switching [{chain_desc}], with BS 5266-1 "
                    "emergency lighting (EM), BS 5839-6 smoke detection (SD), and 0 tread sockets."
                ),
                requires_etek_signoff=False,
            )
        )

    all_indoor_polys = [
        safe_room_polygon(r.polygon_mm) for r in building.rooms if not r.is_outdoor
    ]
    all_indoor_union: BaseGeometry = (
        unary_union(all_indoor_polys) if all_indoor_polys else Polygon()
    )

    for room in building.rooms:
        rt = tmpl_std.rooms[room.normalized_type]
        room_wz = wz_by_room.get(room.id)
        rpoly = safe_room_polygon(room.polygon_mm)
        req_lum_count, lum_w, lum_lm, target_lux = size_room_luminaires(
            room.normalized_type,
            room.area_m2,
            room.ceiling_height_mm,
            min_points=rt.min_lighting_points,
            is_commercial=is_comm,
        )

        # Match both doors owned by this room AND outward-swinging doors touching its perimeter
        bx0, by0, bx1, by1 = rpoly.bounds
        nearby_doors = [
            d
            for d in building.doors
            if d.room_id == room.id
            or (
                bx0 - d.width_mm - 400.0 <= d.hinge.x_mm <= bx1 + d.width_mm + 400.0
                and by0 - d.width_mm - 400.0 <= d.hinge.y_mm <= by1 + d.width_mm + 400.0
            )
        ]
        room_doors = [
            d
            for d in nearby_doors
            if d.room_id == room.id
            or float(rpoly.exterior.distance(Point(d.hinge.x_mm, d.hinge.y_mm))) <= 120.0
        ]
        room_windows = [w for w in building.windows if w.room_id == room.id]

        # Valid walls strictly excluding doors, swings, windows, wardrobes, Sec. 701 wet zones,
        # and (for outdoor terraces/balconies) open railing edges not backed by house masonry.
        valid_walls = compute_valid_wall_segments(
            room,
            doors=nearby_doors,  # check all doors near this room's boundary
            windows=room_windows,
            wet_zone=room_wz,
            building_outer_ring=outer_ring,
            exclude_wet_zones=True,
            indoor_union=all_indoor_union,
        )

        room_stair_link = (
            stair_links.get(room.floor) if room.normalized_type == RoomType.STAIRWELL else None
        )
        from cyelec.solver.grouping.helpers import is_communal_building

        lighting_out = _place_room_luminaires(
            room,
            rpoly,
            room_wz,
            valid_walls,
            req_lum_count,
            lum_w,
            lum_lm,
            target_lux,
            brief,
            _next_dev,
            devices,
            flags,
            is_commercial=is_comm,
            is_communal=is_communal_building(building),
            stair_link=room_stair_link,
        )
        bed_furn = _place_room_switches(
            building,
            room,
            rpoly,
            room_doors,
            room_wz,
            valid_walls,
            indoor_union,
            lighting_out,
            _next_dev,
            devices,
            stair_link=room_stair_link,
        )
        _place_room_sockets_hvac_appliances(
            building,
            room,
            rt,
            valid_walls,
            bed_furn,
            active_brief,
            emitted_appliance_keys,
            _next_dev,
            devices,
            flags,
        )

    # Guarantee Cyprus 20A DP Water Heater Switch + Neon (Θερμοσίφωνας, H=+1200mm) in every
    # residential dwelling even when no dedicated Utility/Laundry room is present.
    if (not is_comm) and not any(
        d.device_type == DeviceType.WATER_HEATER_DP_SWITCH for d in devices
    ):
        dry_indoor = [r for r in building.rooms if not r.is_wet_room and not r.is_outdoor]
        wh_host = next(
            (
                r
                for pref in (
                    RoomType.UTILITY,
                    RoomType.CORRIDOR,
                    RoomType.KITCHEN_LIVING,
                    RoomType.KITCHEN,
                    RoomType.LIVING_ROOM,
                )
                for r in dry_indoor
                if r.normalized_type == pref
            ),
            dry_indoor[0] if dry_indoor else (building.rooms[0] if building.rooms else None),
        )
        if wh_host is not None:
            wh_poly = safe_room_polygon(wh_host.polygon_mm)
            wh_walls = compute_valid_wall_segments(
                wh_host,
                doors=[d for d in building.doors if d.room_id == wh_host.id],
                windows=[w for w in building.windows if w.room_id == wh_host.id],
                wet_zone=wz_by_room.get(wh_host.id),
                building_outer_ring=outer_ring,
                exclude_wet_zones=True,
                indoor_union=all_indoor_union,
            )
            if wh_walls:
                best_w = max(wh_walls, key=lambda c: c.line.length)
                wp = best_w.line.interpolate(0.32, normalized=True)
                wh_loc = Point2D(x_mm=round(float(wp.x), 1), y_mm=round(float(wp.y), 1))
                wh_ang = best_w.angle_deg
            else:
                wp = wh_poly.exterior.interpolate(0.32, normalized=True)
                wh_loc = Point2D(x_mm=round(float(wp.x), 1), y_mm=round(float(wp.y), 1))
                wh_ang = 0.0
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("WHDP"),
                    room_id=wh_host.id,
                    device_type=DeviceType.WATER_HEATER_DP_SWITCH,
                    label=f"20A DP Water Heater Switch + Neon ({wh_host.raw_label})",
                    location_mm=wh_loc,
                    mounting_height_mm=1200.0,
                    wall_angle_deg=wh_ang,
                    ip_rating="IP20",
                    appliance_key="solar_water_heater",
                )
            )

    _place_site_meter_and_earth_pit(
        building,
        all_room_polys,
        outer_ring,
        meter_override,
        earth_pit_override,
        _next_dev,
        devices,
        flags,
    )

    # 7. Stage 5 Residential & Commercial Systems (ELV, Security, Smoke/Heat, Shutters, Plant, Site)
    s5_devs, s5_flags = place_stage5_residential_systems(
        building,
        devices,
        active_brief,
        telecom_override=telecom_override,
    )
    devices.extend(s5_devs)
    flags.extend(s5_flags)

    # 8. Deterministic spatial de-collision pass (ceiling, wall, back-to-back & exterior)
    devices = _decollide_placed_devices(
        building,
        devices,
        wet_zones,
        meter_override=meter_override,
        earth_pit_override=earth_pit_override,
        telecom_override=telecom_override,
    )

    return devices, flags


__all__ = [
    "_place_ceiling_luminaires",
    "_plan_uniformity_fill_points",
    "build_switch_legs",
    "compute_valid_wall_segments",
    "place_electrical_devices",
]
