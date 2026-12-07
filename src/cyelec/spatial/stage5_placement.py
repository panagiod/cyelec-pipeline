"""Stage 5 deterministic placement: Cyprus plant, ELV, security, smoke, KNX & site works."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from cyelec.knowledge import load_knowledge_db
from cyelec.models.building import BuildingModel, BuildingType, Point2D, Room, RoomType
from cyelec.models.electrical import ResidentialSystemsBrief, ReviewFlag, ReviewSeverity
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.solver.grouper import is_commercial_building
from cyelec.spatial.placing.geom_cache import PlacementGeomCache
from cyelec.spatial.placing.walls import (
    _place_ceiling_luminaires,
    _WallSegmentCandidate,
    compute_valid_wall_segments,
    safe_room_polygon,
)

_HABITABLE_SHUTTER_TYPES: frozenset[RoomType] = frozenset(
    {
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN_LIVING,
        RoomType.MASTER_BEDROOM,
        RoomType.BEDROOM,
        RoomType.KITCHEN,
    }
)

_DATA_TV_TYPES: frozenset[RoomType] = frozenset(
    {
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN_LIVING,
        RoomType.MASTER_BEDROOM,
        RoomType.BEDROOM,
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
        RoomType.RETAIL_FLOOR,
        RoomType.SERVER_ROOM,
    }
)

_THERMOSTAT_TYPES: frozenset[RoomType] = frozenset(
    {
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN_LIVING,
        RoomType.MASTER_BEDROOM,
        RoomType.BEDROOM,
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
    }
)


def _wall_point_and_angle(room: Room, frac: float = 0.35) -> tuple[Point2D, float]:
    """Return a clean interior perimeter point and wall tangent angle along a room polygon."""
    pts = room.polygon_mm
    n = len(pts)
    if n < 2:
        return room.centroid_mm(), 0.0
    # Pick longest edge for stable placement
    best_i = max(
        range(n),
        key=lambda i: math.hypot(
            pts[(i + 1) % n].x_mm - pts[i].x_mm,
            pts[(i + 1) % n].y_mm - pts[i].y_mm,
        ),
    )
    p0, p1 = pts[best_i], pts[(best_i + 1) % n]
    x = p0.x_mm + (p1.x_mm - p0.x_mm) * frac
    y = p0.y_mm + (p1.y_mm - p0.y_mm) * frac
    ang = math.degrees(math.atan2(p1.y_mm - p0.y_mm, p1.x_mm - p0.x_mm)) % 360.0
    return Point2D(x_mm=round(x, 1), y_mm=round(y, 1)), round(ang, 1)


def _snap_to_nearest_wall(
    room: Room,
    target: Point2D,
    *,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[Point2D, float]:
    """Project a furniture centroid onto the nearest room wall edge."""
    exterior = (
        geom_cache.room_exterior(room)
        if geom_cache is not None
        else safe_room_polygon(room.polygon_mm).exterior
    )
    proj = nearest_points(exterior, Point(target.x_mm, target.y_mm))[0]
    pts = room.polygon_mm
    n = len(pts)
    best_ang = 0.0
    best_d = float("inf")
    for i in range(n):
        p0, p1 = pts[i], pts[(i + 1) % n]
        mid_x, mid_y = (p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5
        d = math.hypot(mid_x - float(proj.x), mid_y - float(proj.y))
        if d < best_d:
            best_d = d
            best_ang = math.degrees(math.atan2(p1.y_mm - p0.y_mm, p1.x_mm - p0.x_mm)) % 360.0
    return Point2D(x_mm=round(float(proj.x), 1), y_mm=round(float(proj.y), 1)), round(best_ang, 1)


def _interior_offset_point(
    room: Room,
    dx_mm: float,
    dy_mm: float,
    *,
    geom_cache: PlacementGeomCache | None = None,
) -> Point2D:
    """Return a quadrant-offset ceiling point clear of centered room text."""
    rpoly = (
        geom_cache.room_polygon(room)
        if geom_cache is not None
        else safe_room_polygon(room.polygon_mm)
    )
    c = room.centroid_mm()
    minx, miny, maxx, maxy = rpoly.bounds
    sx = max(abs(dx_mm), min((maxx - minx) * 0.25, 2200.0))
    sy = max(abs(dy_mm), min((maxy - miny) * 0.26, 1600.0))
    eff_dx = math.copysign(sx, dx_mm) if dx_mm != 0.0 else 0.0
    eff_dy = math.copysign(sy, dy_mm) if dy_mm != 0.0 else 0.0
    inner = (
        geom_cache.room_inset(room, 180.0) if geom_cache is not None else rpoly.buffer(-180.0)
    )
    target_poly = inner if (not inner.is_empty and inner.area > 0.0) else rpoly
    for scale in (1.0, 0.78, 0.56, 0.36):
        cand = Point(c.x_mm + eff_dx * scale, c.y_mm + eff_dy * scale)
        if target_poly.contains(cand):
            return Point2D(x_mm=round(float(cand.x), 1), y_mm=round(float(cand.y), 1))
    rp = rpoly.representative_point()
    return Point2D(x_mm=round(float(rp.x), 1), y_mm=round(float(rp.y), 1))


def _primary_floor_envelope(
    building: BuildingModel,
    *,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[BaseGeometry, tuple[float, float, float, float], Room]:
    """Return the primary (GF) floor union polygon, its bounding box, and reference room."""
    if geom_cache is not None:
        return geom_cache.primary_floor_envelope()
    if building.sub_boards:
        pfloor = next(
            (sb.floor for sb in building.sub_boards if sb.floor == "GF"),
            building.sub_boards[0].floor,
        )
        prooms = [r for r in building.rooms if r.floor == pfloor] or building.rooms
    elif len({r.floor for r in building.rooms}) >= 2:
        from cyelec.floors import ordered_building_floors, primary_floor_code

        pfloor = primary_floor_code(ordered_building_floors(building))
        prooms = [r for r in building.rooms if r.floor == pfloor] or building.rooms
    else:
        prooms = building.rooms
    polys = [safe_room_polygon(r.polygon_mm) for r in prooms]
    union_geom = unary_union(polys)
    raw_bounds = union_geom.bounds
    bounds: tuple[float, float, float, float] = (
        float(raw_bounds[0]),
        float(raw_bounds[1]),
        float(raw_bounds[2]),
        float(raw_bounds[3]),
    )
    return union_geom, bounds, prooms[0]


@dataclass
class _Stage5Context:
    """Shared geometry and accumulation context for Stage 5 device placement helpers."""

    building: BuildingModel
    brief: ResidentialSystemsBrief
    is_comm: bool
    is_house: bool
    minx: float
    miny: float
    maxx: float
    maxy: float
    primary_room: Room
    utility_room: Room
    distinct_floors: list[str]
    existing_devices: list[PlacedDevice] = field(default_factory=list)
    new_devices: list[PlacedDevice] = field(default_factory=list)
    flags: list[ReviewFlag] = field(default_factory=list)
    seq: dict[str, int] = field(default_factory=dict)
    _valid_walls_cache: dict[str, list[_WallSegmentCandidate]] = field(default_factory=dict)
    _outer_ring: BaseGeometry | None = None
    _indoor_union: BaseGeometry | None = None
    geom_cache: PlacementGeomCache | None = None

    def next_id(self, prefix: str) -> str:
        self.seq[prefix] = self.seq.get(prefix, 0) + 1
        return f"DEV-{prefix}{self.seq[prefix]}"

    def rooms_on_floor(self, flr: str) -> tuple[Room, ...]:
        """Return rooms on ``flr`` in exact ``building.rooms`` order."""
        if self.geom_cache is not None:
            return self.geom_cache.rooms_by_floor(flr)
        return tuple(r for r in self.building.rooms if r.floor == flr)

    def room_polygon(self, room: Room) -> Polygon:
        """Return cached sanitized polygon for ``room``."""
        if self.geom_cache is not None:
            return self.geom_cache.room_polygon(room)
        return safe_room_polygon(room.polygon_mm)

    def valid_walls(self, room: Room) -> list[_WallSegmentCandidate]:
        """Return cached solid wall segments for ``room`` excluding doors, windows & railings."""
        cached = self._valid_walls_cache.get(room.id)
        if cached is not None:
            return cached
        gc = self.geom_cache
        if gc is not None:
            segs = compute_valid_wall_segments(
                room,
                doors=list(gc.nearby_doors(room)),
                windows=list(gc.room_windows(room.id)),
                wet_zone=None,
                building_outer_ring=gc.outer_ring,
                exclude_wet_zones=False,
                indoor_union=gc.all_indoor_union,
                geom_cache=gc,
            )
            self._valid_walls_cache[room.id] = segs
            return segs
        if self._outer_ring is None:
            all_polys = [safe_room_polygon(r.polygon_mm) for r in self.building.rooms]
            self._outer_ring = unary_union(all_polys).boundary if all_polys else Polygon()
            in_polys = [
                safe_room_polygon(r.polygon_mm) for r in self.building.rooms if not r.is_outdoor
            ]
            self._indoor_union = unary_union(in_polys) if in_polys else Polygon()
        rpoly = safe_room_polygon(room.polygon_mm)
        bx0, by0, bx1, by1 = rpoly.bounds
        near_doors = [
            d
            for d in self.building.doors
            if d.room_id == room.id
            or (
                bx0 - d.width_mm - 400.0 <= d.hinge.x_mm <= bx1 + d.width_mm + 400.0
                and by0 - d.width_mm - 400.0 <= d.hinge.y_mm <= by1 + d.width_mm + 400.0
            )
        ]
        room_wins = [w for w in self.building.windows if w.room_id == room.id]
        segs = compute_valid_wall_segments(
            room,
            doors=near_doors,
            windows=room_wins,
            wet_zone=None,
            building_outer_ring=self._outer_ring,
            exclude_wet_zones=False,
            indoor_union=self._indoor_union,
        )
        self._valid_walls_cache[room.id] = segs
        return segs

    def wall_point(
        self, room: Room, frac: float = 0.35, *, prefer_interior: bool = False
    ) -> tuple[Point2D, float]:
        """Pick a clean wall point strictly on a solid wall segment (never on glazing/doors)."""
        segs = self.valid_walls(room)
        if segs:
            pool = [c for c in segs if not c.is_exterior and c.line.length >= 800.0]
            active = pool if (prefer_interior and pool) else segs
            ordered = sorted(active, key=lambda c: c.line.length, reverse=True)
            best = ordered[0]
            pt = best.line.interpolate(max(0.08, min(0.92, frac)), normalized=True)
            return (
                Point2D(x_mm=round(float(pt.x), 1), y_mm=round(float(pt.y), 1)),
                best.angle_deg,
            )
        return _wall_point_and_angle(room, frac=frac)

    def snap_wall(
        self, room: Room, target: Point2D, *, prefer_interior: bool = False
    ) -> tuple[Point2D, float]:
        """Project a target onto the nearest valid solid wall segment of ``room``."""
        segs = self.valid_walls(room)
        if segs:
            pool = [c for c in segs if not c.is_exterior and c.line.length >= 600.0]
            active = pool if (prefer_interior and pool) else segs
            tpt = Point(target.x_mm, target.y_mm)
            best = min(active, key=lambda c: float(c.line.distance(tpt)))
            proj = best.line.interpolate(best.line.project(tpt))
            return (
                Point2D(x_mm=round(float(proj.x), 1), y_mm=round(float(proj.y), 1)),
                best.angle_deg,
            )
        return _snap_to_nearest_wall(room, target, geom_cache=self.geom_cache)


def _place_residential_entry_shutters_kitchen(ctx: _Stage5Context) -> None:
    """Place residential outdoor entry PIR, motorized shutters, and per-unit kitchen 13A FCUs."""
    building, brief = ctx.building, ctx.brief
    kb = load_knowledge_db()
    pir_ext_loc = Point2D(
        x_mm=round((ctx.minx + ctx.maxx) * 0.5, 1), y_mm=round(ctx.miny - 140.0, 1)
    )
    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("OPIR"),
            room_id=ctx.primary_room.id,
            device_type=DeviceType.OUTDOOR_PIR_LIGHT,
            label="IP65 Outdoor PIR Entry Floodlight (H+2400)",
            location_mm=pir_ext_loc,
            mounting_height_mm=2400.0,
            ip_rating="IP65",
            luminaire_wattage_w=20.0,
            luminaire_fixture_type="IP65 LED PIR Floodlight",
            lumens=2100,
            target_lux=80,
        )
    )

    if brief.include_electric_shutters:
        win_by_room: dict[str, list[Point2D]] = {}
        for w in building.windows:
            mid = Point2D(
                x_mm=round((w.start.x_mm + w.end.x_mm) * 0.5, 1),
                y_mm=round((w.start.y_mm + w.end.y_mm) * 0.5, 1),
            )
            win_by_room.setdefault(w.room_id, []).append(mid)
        for room in building.rooms:
            if room.normalized_type not in _HABITABLE_SHUTTER_TYPES:
                continue
            w_pts = win_by_room.get(room.id)
            if w_pts:
                sh_pt, sh_ang = ctx.snap_wall(room, w_pts[0])
            else:
                sh_pt, sh_ang = ctx.wall_point(room, frac=0.72)
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("SH"),
                    room_id=room.id,
                    device_type=DeviceType.SHUTTER_SWITCH,
                    label=f"Motorized Shutter Switch ({room.raw_label})",
                    location_mm=sh_pt,
                    mounting_height_mm=1200.0,
                    wall_angle_deg=sh_ang,
                    ip_rating="IP20",
                )
            )

    if brief.include_kitchen_fcus:
        mu_pol = kb.circuit_rules.multi_unit_appliance_policy
        is_multistorey_bldg = (
            bool(building.sub_boards) or len({r.floor for r in building.rooms}) >= 2
        )
        min_kitchen_m2 = 2.5 if is_multistorey_bldg else mu_pol.min_distinct_kitchen_area_m2
        kitchens = [
            r
            for r in building.rooms
            if r.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
            and r.area_m2 >= min_kitchen_m2
        ][: mu_pol.max_residential_kitchen_units]
        if not kitchens:
            fallback_k = next(
                (
                    r
                    for r in building.rooms
                    if r.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
                ),
                None,
            )
            if fallback_k is not None:
                kitchens = [fallback_k]

        kitchen_appl_by_room: dict[str, PlacedDevice] = {}
        if kitchens:
            for d in ctx.existing_devices:
                if d.device_type in (
                    DeviceType.COOKER_CONTROL_UNIT,
                    DeviceType.APPLIANCE_OUTLET,
                ):
                    kitchen_appl_by_room.setdefault(d.room_id, d)

        for kitchen in kitchens:
            fridge_furn = next(
                (fn for fn in kitchen.furniture if fn.furniture_type == "fridge"), None
            )
            stove_furn = next(
                (fn for fn in kitchen.furniture if fn.furniture_type == "stove"), None
            )
            counter_furn = next(
                (fn for fn in kitchen.furniture if fn.furniture_type == "kitchen_counter"),
                None,
            )
            # Fall back to already-placed cooker / oven / dishwasher wall anchor in open-plan rooms
            kitchen_appl = kitchen_appl_by_room.get(kitchen.id)
            anchor_pt = (
                stove_furn.centroid_mm
                if stove_furn
                else (
                    counter_furn.centroid_mm
                    if counter_furn
                    else (kitchen_appl.location_mm if kitchen_appl else None)
                )
            )
            # Identify the primary solid kitchen wall (preferring interior solid walls over glazing)
            k_segs = ctx.valid_walls(kitchen)
            int_k_segs = [c for c in k_segs if not c.is_exterior and c.line.length >= 900.0]
            k_pool = int_k_segs if int_k_segs else k_segs
            kitchen_wall = (
                min(
                    k_pool,
                    key=lambda c: float(c.line.distance(Point(anchor_pt.x_mm, anchor_pt.y_mm))),
                )
                if (k_pool and anchor_pt is not None)
                else (max(k_pool, key=lambda c: c.line.length) if k_pool else None)
            )

            fcu_specs = [
                (
                    "Extractor Hood 13A FCU",
                    2100.0,
                    stove_furn.centroid_mm
                    if stove_furn
                    else (counter_furn.centroid_mm if counter_furn else None),
                    0.22,
                ),
                (
                    "Fridge-Freezer 13A FCU",
                    450.0,
                    fridge_furn.centroid_mm if fridge_furn else None,
                    0.48,
                ),
                (
                    "Built-in Microwave 13A FCU",
                    1150.0,
                    counter_furn.centroid_mm if counter_furn else None,
                    0.76,
                ),
            ]
            for fcu_lbl, fcu_h, snap_pt, frac in fcu_specs:
                if snap_pt is not None:
                    loc, ang = ctx.snap_wall(kitchen, snap_pt, prefer_interior=True)
                elif kitchen_wall is not None:
                    wpt = kitchen_wall.line.interpolate(max(0.12, min(0.88, frac)), normalized=True)
                    loc = Point2D(x_mm=round(float(wpt.x), 1), y_mm=round(float(wpt.y), 1))
                    ang = kitchen_wall.angle_deg
                else:
                    loc, ang = ctx.wall_point(kitchen, frac=frac, prefer_interior=True)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("FCU"),
                        room_id=kitchen.id,
                        device_type=DeviceType.KITCHEN_FCU,
                        label=f"{fcu_lbl} ({kitchen.raw_label})",
                        location_mm=loc,
                        mounting_height_mm=fcu_h,
                        wall_angle_deg=ang,
                        ip_rating="IP20",
                    )
                )


def _place_residential_hvac_and_plant(ctx: _Stage5Context) -> None:
    """Place central HVAC (Heat Pump/UFH or VRV), water pumps, gate motor, EV & pool sub-DB."""
    building, brief = ctx.building, ctx.brief
    if brief.hvac_mode == "heat_pump_ufh":
        hp_out_loc = Point2D(x_mm=round(ctx.maxx + 550.0, 1), y_mm=round(ctx.miny + 1200.0, 1))
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("HP"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.HEAT_PUMP_OUTDOOR,
                label=f"3P Air-to-Water Heat Pump Outdoor ({brief.heat_pump_kw:g} kWe)",
                location_mm=hp_out_loc,
                mounting_height_mm=400.0,
                ip_rating="IP65",
            )
        )
        hb_loc, hb_ang = ctx.wall_point(ctx.utility_room, frac=0.30)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("HB"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.HEAT_PUMP_HYDROBOX,
                label=f"Heat Pump Hydrobox & Buffer ({ctx.utility_room.raw_label})",
                location_mm=hb_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=hb_ang,
                ip_rating="IP20",
            )
        )
        for flr in ctx.distinct_floors:
            flr_rooms = ctx.rooms_on_floor(flr)
            flr_host = next(
                (
                    r
                    for r in flr_rooms
                    if r.normalized_type in (RoomType.CORRIDOR, RoomType.UTILITY, RoomType.STORAGE)
                ),
                flr_rooms[0],
            )
            mf_loc, mf_ang = ctx.wall_point(flr_host, frac=0.62)
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("UFH"),
                    room_id=flr_host.id,
                    device_type=DeviceType.UFH_MANIFOLD,
                    label=f"UFH Manifold Wiring Centre ({flr})",
                    location_mm=mf_loc,
                    mounting_height_mm=600.0,
                    wall_angle_deg=mf_ang,
                    ip_rating="IP20",
                )
            )
        for room in building.rooms:
            if room.normalized_type in _THERMOSTAT_TYPES:
                th_loc, th_ang = ctx.wall_point(room, frac=0.18)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("TH"),
                        room_id=room.id,
                        device_type=DeviceType.ROOM_THERMOSTAT,
                        label=f"UFH Room Thermostat ({room.raw_label})",
                        location_mm=th_loc,
                        mounting_height_mm=1500.0,
                        wall_angle_deg=th_ang,
                        ip_rating="IP20",
                    )
                )
    elif brief.hvac_mode == "vrv":
        vrv_out_loc = Point2D(x_mm=round(ctx.maxx + 550.0, 1), y_mm=round(ctx.maxy - 1200.0, 1))
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("VRV"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.VRV_OUTDOOR,
                label=f"3P VRV/VRF Outdoor Unit ({brief.vrv_outdoor_kw:g} kWe)",
                location_mm=vrv_out_loc,
                mounting_height_mm=400.0,
                ip_rating="IP65",
            )
        )
        for room in building.rooms:
            if room.normalized_type in _THERMOSTAT_TYPES:
                iso_loc, iso_ang = ctx.wall_point(room, frac=0.82)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("FCUI"),
                        room_id=room.id,
                        device_type=DeviceType.VRV_INDOOR_ISOLATOR,
                        label=f"VRV Indoor FCU Isolator ({room.raw_label})",
                        location_mm=iso_loc,
                        mounting_height_mm=2400.0,
                        wall_angle_deg=iso_ang,
                        ip_rating="IP20",
                    )
                )
                th_loc, th_ang = ctx.wall_point(room, frac=0.18)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("TH"),
                        room_id=room.id,
                        device_type=DeviceType.ROOM_THERMOSTAT,
                        label=f"VRV Wall Controller ({room.raw_label})",
                        location_mm=th_loc,
                        mounting_height_mm=1500.0,
                        wall_angle_deg=th_ang,
                        ip_rating="IP20",
                    )
                )

    if brief.include_water_pumps and not any(
        r.normalized_type == RoomType.PLANT_ROOM for r in building.rooms
    ):
        wp_loc, wp_ang = ctx.wall_point(ctx.utility_room, frac=0.80)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("WP"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.WATER_BOOSTER_PUMP,
                label="Water Pressure Booster & Hot-Water Recirc. Isolator",
                location_mm=wp_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=wp_ang,
                ip_rating="IP55",
            )
        )

    effective_ev_kw = (
        brief.ev_charger_kw if brief.ev_charger_kw is not None else building.ev_charger_kw
    )
    has_ev_sub_db_scope = brief.include_ev_parking_provision and (
        building.building_type == BuildingType.APARTMENT_BLOCK
        or any(
            r.normalized_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
            for r in building.rooms
        )
    )
    if effective_ev_kw > 0.0 and not (has_ev_sub_db_scope and brief.ev_charger_kw is None):
        ev_loc = Point2D(x_mm=round(ctx.minx - 240.0, 1), y_mm=round(ctx.miny + 1500.0, 1))
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("EV"),
                room_id=ctx.primary_room.id,
                device_type=DeviceType.EV_WALLBOX,
                label=f"EV Mode 3 Wallbox {effective_ev_kw:g}kW (BS 7671 Sec. 722)",
                location_mm=ev_loc,
                mounting_height_mm=1300.0,
                ip_rating="IP65",
            )
        )

    if brief.include_pool:
        pool_loc = Point2D(x_mm=round(ctx.maxx + 1200.0, 1), y_mm=round(ctx.maxy - 800.0, 1))
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("POOL"),
                room_id=ctx.primary_room.id,
                device_type=DeviceType.POOL_SUB_DB,
                label="Pool Sub-DB & SELV 12V Transformer (BS 7671 Sec. 702)",
                location_mm=pool_loc,
                mounting_height_mm=1500.0,
                ip_rating="IP65",
            )
        )
        ctx.flags.append(
            ReviewFlag(
                code="BS7671_SECTION_702_SWIMMING_POOL",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671 Section 702",
                message=(
                    "Swimming pool feeder & IP65 Pool Sub-DB included; verify Zone 0/1/2 "
                    "clearances, SELV <=12V AC underwater lighting, and supplementary "
                    "equipotential bonding on final landscape plan."
                ),
                requires_etek_signoff=True,
            )
        )

    # Cyprus Space Heating Provision (Θέρμανση: 20A DP Electric Heater Switches or Central Boiler)
    if (
        (not ctx.is_comm)
        and brief.heating_provision == "electric_heaters"
        and brief.hvac_mode != "heat_pump_ufh"
    ):
        for room in building.rooms:
            if (
                room.normalized_type
                in (
                    RoomType.LIVING_ROOM,
                    RoomType.KITCHEN_LIVING,
                    RoomType.MASTER_BEDROOM,
                    RoomType.BEDROOM,
                    RoomType.OPEN_OFFICE,
                )
                and not room.is_outdoor
            ):
                htr_loc, htr_ang = ctx.wall_point(room, frac=0.68)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("HTR"),
                        room_id=room.id,
                        device_type=DeviceType.HEATER_DP_SWITCH,
                        label=f"20A DP Space Heater Switch + Neon ({room.raw_label})",
                        location_mm=htr_loc,
                        mounting_height_mm=450.0,
                        wall_angle_deg=htr_ang,
                        ip_rating="IP20",
                    )
                )
    elif (not ctx.is_comm) and brief.heating_provision == "central_boiler":
        blr_loc, blr_ang = ctx.wall_point(ctx.utility_room, frac=0.64)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("BLR"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.BOILER_ISOLATOR,
                label=f"20A DP Central Heating Boiler Isolator ({ctx.utility_room.raw_label})",
                location_mm=blr_loc,
                mounting_height_mm=1400.0,
                wall_angle_deg=blr_ang,
                ip_rating="IP20",
            )
        )
        if brief.hvac_mode == "split_ac":
            for room in building.rooms:
                if room.normalized_type in (
                    RoomType.LIVING_ROOM,
                    RoomType.KITCHEN_LIVING,
                    RoomType.MASTER_BEDROOM,
                ):
                    th_loc, th_ang = ctx.wall_point(room, frac=0.22)
                    ctx.new_devices.append(
                        PlacedDevice(
                            device_id=ctx.next_id("TH"),
                            room_id=room.id,
                            device_type=DeviceType.ROOM_THERMOSTAT,
                            label=f"Heating Room Thermostat ({room.raw_label})",
                            location_mm=th_loc,
                            mounting_height_mm=1500.0,
                            wall_angle_deg=th_ang,
                            ip_rating="IP20",
                        )
                    )

    if (not ctx.is_comm) and brief.include_bathroom_towel_rails:
        for room in building.rooms:
            if room.normalized_type not in (RoomType.BATHROOM, RoomType.ENSUITE):
                continue
            # Pick wall point farthest from bathtub/shower (strictly outside Sec. 701 Zone 2)
            wet_fixts = [
                Polygon([(p.x_mm, p.y_mm) for p in fx.polygon_mm])
                for fx in room.fixtures
                if str(fx.fixture_type) in ("bathtub", "shower_tray") and len(fx.polygon_mm) >= 3
            ]
            best_tr: tuple[Point2D, float] = ctx.wall_point(room, frac=0.35)
            if wet_fixts:
                best_d = -1.0
                for frac in (0.12, 0.25, 0.38, 0.52, 0.65, 0.78, 0.90):
                    cand_loc, cand_ang = ctx.wall_point(room, frac=frac)
                    cp = Point(cand_loc.x_mm, cand_loc.y_mm)
                    d_wet = min(float(fp.distance(cp)) for fp in wet_fixts)
                    if d_wet > best_d:
                        best_d = d_wet
                        best_tr = (cand_loc, cand_ang)
            tr_loc, tr_ang = best_tr
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("TR"),
                    room_id=room.id,
                    device_type=DeviceType.TOWEL_RAIL_FCU,
                    label=f"13A SFCU Heated Towel Rail ({room.raw_label}, Outside Zone 2)",
                    location_mm=tr_loc,
                    mounting_height_mm=1200.0,
                    wall_angle_deg=tr_ang,
                    ip_rating="IP44",
                )
            )


def _place_elv_and_security_systems(
    ctx: _Stage5Context,
    telecom_override: Point2D | None,
) -> None:
    """Place ELV telecom cabinet, Cat6/TV outlets, Wi-Fi APs, intercom, intruder alarm & CCTV."""
    building = ctx.building
    if telecom_override is not None:
        rack_loc = Point2D(
            x_mm=round(telecom_override.x_mm, 1), y_mm=round(telecom_override.y_mm, 1)
        )
        rack_ang = 0.0
    else:
        rack_loc, rack_ang = ctx.wall_point(ctx.utility_room, frac=0.42)

    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("RACK"),
            room_id=ctx.utility_room.id,
            device_type=DeviceType.TELECOM_CABINET,
            label=(
                "12U/18U Structured Cabling Rack (Cat6A Patch / Fiber ONT / PoE Switch)"
                if ctx.is_comm
                else "9U Telecom Cabinet (Cat6 Patch / TV-SAT Multiswitch / Cyta Fiber ONT)"
            ),
            location_mm=rack_loc,
            mounting_height_mm=1800.0,
            wall_angle_deg=rack_ang,
            ip_rating="IP20",
        )
    )

    if ctx.brief.include_tv_sat_antenna and not ctx.is_comm:
        rad = math.radians(rack_ang)
        ant_loc = Point2D(
            x_mm=round(rack_loc.x_mm + 340.0 * math.cos(rad), 1),
            y_mm=round(rack_loc.y_mm + 340.0 * math.sin(rad), 1),
        )
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("ANT"),
                room_id=ctx.utility_room.id,
                device_type=DeviceType.TV_ANTENNA_RISER,
                label="Roof TV/SAT Antenna Mast Coax Riser (2xØ25mm ↑ROOF + 10mm² Bond)",
                location_mm=ant_loc,
                mounting_height_mm=1800.0,
                wall_angle_deg=rack_ang,
                ip_rating="IP20",
            )
        )

    for room in building.rooms:
        tv_furn = next((fn for fn in room.furniture if fn.furniture_type == "tv"), None)
        if room.normalized_type not in _DATA_TV_TYPES and tv_furn is None:
            continue
        if tv_furn is not None:
            d_loc, d_ang = ctx.snap_wall(room, tv_furn.centroid_mm)
        else:
            d_loc, d_ang = ctx.wall_point(room, frac=0.55)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("DATA"),
                room_id=room.id,
                device_type=DeviceType.DATA_RJ45,
                label=f"2x Cat6 RJ45 Data Outlet ({room.raw_label})",
                location_mm=d_loc,
                mounting_height_mm=450.0,
                wall_angle_deg=d_ang,
                ip_rating="IP20",
            )
        )
        if (not ctx.is_comm) or tv_furn is not None:
            rad = math.radians(d_ang)
            tv_loc = Point2D(
                x_mm=round(d_loc.x_mm + 260.0 * math.cos(rad), 1),
                y_mm=round(d_loc.y_mm + 260.0 * math.sin(rad), 1),
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("TV"),
                    room_id=room.id,
                    device_type=DeviceType.TV_OUTLET,
                    label=f"TV / SAT Coax Outlet ({room.raw_label})",
                    location_mm=tv_loc,
                    mounting_height_mm=450.0,
                    wall_angle_deg=d_ang,
                    ip_rating="IP20",
                )
            )

    kb = load_knowledge_db()
    for flr in ctx.distinct_floors:
        flr_rooms = list(ctx.rooms_on_floor(flr))
        flr_indoor_dry = [r for r in flr_rooms if not r.is_outdoor and not r.is_wet_room]
        flr_indoor = [r for r in flr_rooms if not r.is_outdoor]
        flr_area_m2 = sum(r.area_m2 for r in flr_indoor)
        n_aps = kb.compute_wifi_ap_count(flr_area_m2)
        pref_ap_rooms = (
            [
                r
                for r in flr_indoor_dry
                if r.normalized_type
                in (
                    RoomType.OPEN_OFFICE,
                    RoomType.RETAIL_FLOOR,
                    RoomType.CORRIDOR,
                    RoomType.LIVING_ROOM,
                    RoomType.KITCHEN_LIVING,
                    RoomType.MEETING_ROOM,
                )
            ]
            or [
                r
                for r in flr_indoor_dry
                if r.normalized_type
                in (
                    RoomType.MASTER_BEDROOM,
                    RoomType.BEDROOM,
                    RoomType.OPEN_OFFICE,
                    RoomType.UTILITY,
                )
            ]
            or flr_indoor_dry
            or flr_indoor
            or flr_rooms
        )
        # Rank candidate rooms by area descending so APs spread across major indoor coverage zones
        ordered_ap_rooms = sorted(pref_ap_rooms, key=lambda r: r.area_m2, reverse=True)
        for ap_idx in range(n_aps):
            ap_room = ordered_ap_rooms[ap_idx % len(ordered_ap_rooms)]
            sign_x = 1.0 if ap_idx % 2 == 0 else -1.0
            sign_y = -1.0 if (ap_idx // 2) % 2 == 0 else 1.0
            ap_loc = _interior_offset_point(
                ap_room, sign_x * 460.0, sign_y * 380.0, geom_cache=ctx.geom_cache
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("WIFI"),
                    room_id=ap_room.id,
                    device_type=DeviceType.WIFI_AP,
                    label=f"Ceiling PoE Wi-Fi 6 Access Point ({flr}-{ap_idx + 1})",
                    location_mm=ap_loc,
                    mounting_height_mm=ap_room.ceiling_height_mm,
                    ip_rating="IP20",
                )
            )

    ic_out_loc = Point2D(
        x_mm=round((ctx.minx + ctx.maxx) * 0.5 - 650.0, 1), y_mm=round(ctx.miny - 200.0, 1)
    )
    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("ICOUT"),
            room_id=ctx.primary_room.id,
            device_type=DeviceType.INTERCOM_OUTDOOR,
            label=(
                "IP65 Access Control / Video Intercom Entry Reader"
                if ctx.is_comm
                else "IP65 Video Intercom Outdoor Station + Electric Strike"
            ),
            location_mm=ic_out_loc,
            mounting_height_mm=1500.0,
            ip_rating="IP65",
        )
    )
    for flr in ctx.distinct_floors:
        flr_rooms = list(ctx.rooms_on_floor(flr))
        flr_indoor_dry = [r for r in flr_rooms if not r.is_outdoor and not r.is_wet_room]
        ic_room = next(
            (
                r
                for r in flr_indoor_dry
                if r.normalized_type
                in (
                    RoomType.CORRIDOR,
                    RoomType.OPEN_OFFICE,
                    RoomType.RETAIL_FLOOR,
                    RoomType.LIVING_ROOM,
                    RoomType.KITCHEN_LIVING,
                )
            ),
            flr_indoor_dry[0] if flr_indoor_dry else flr_rooms[0],
        )
        ic_loc, ic_ang = ctx.wall_point(ic_room, frac=0.24)
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("ICIN"),
                room_id=ic_room.id,
                device_type=DeviceType.INTERCOM_INDOOR,
                label=(
                    f"Access / Intercom Reception Console ({flr})"
                    if ctx.is_comm
                    else f"Video Intercom Indoor Monitor ({flr})"
                ),
                location_mm=ic_loc,
                mounting_height_mm=1500.0,
                wall_angle_deg=ic_ang,
                ip_rating="IP20",
            )
        )

    r_rad = math.radians(rack_ang)
    alm_cand = Point2D(
        x_mm=round(rack_loc.x_mm + 680.0 * math.cos(r_rad), 1),
        y_mm=round(rack_loc.y_mm + 680.0 * math.sin(r_rad), 1),
    )
    alm_loc, alm_ang = ctx.snap_wall(ctx.utility_room, alm_cand)
    if math.hypot(alm_loc.x_mm - rack_loc.x_mm, alm_loc.y_mm - rack_loc.y_mm) < 420.0:
        alm_loc, alm_ang = ctx.wall_point(ctx.utility_room, frac=0.78)
    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("ALMP"),
            room_id=ctx.utility_room.id,
            device_type=DeviceType.ALARM_PANEL,
            label="Intruder Alarm Control Panel (EN 50131 Grade 2)",
            location_mm=alm_loc,
            mounting_height_mm=1600.0,
            wall_angle_deg=alm_ang,
            ip_rating="IP20",
        )
    )
    kp_loc, kp_ang = ctx.wall_point(ctx.primary_room, frac=0.14)
    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("KP"),
            room_id=ctx.primary_room.id,
            device_type=DeviceType.ALARM_KEYPAD,
            label="Intruder Alarm Entry Keypad (H+1400)",
            location_mm=kp_loc,
            mounting_height_mm=1400.0,
            wall_angle_deg=kp_ang,
            ip_rating="IP20",
        )
    )
    for room in building.rooms:
        if room.normalized_type in (
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN_LIVING,
            RoomType.CORRIDOR,
            RoomType.MASTER_BEDROOM,
            RoomType.OPEN_OFFICE,
            RoomType.MEETING_ROOM,
            RoomType.RETAIL_FLOOR,
            RoomType.SERVER_ROOM,
        ):
            p_pt = room.polygon_mm[0]
            c = room.centroid_mm()
            pir_loc = Point2D(
                x_mm=round(p_pt.x_mm + 0.15 * (c.x_mm - p_pt.x_mm), 1),
                y_mm=round(p_pt.y_mm + 0.15 * (c.y_mm - p_pt.y_mm), 1),
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("PIR"),
                    room_id=room.id,
                    device_type=DeviceType.ALARM_PIR,
                    label=f"Intruder Alarm Dual-Tech PIR ({room.raw_label})",
                    location_mm=pir_loc,
                    mounting_height_mm=2200.0,
                    ip_rating="IP20",
                )
            )
    siren_loc = Point2D(x_mm=round(ctx.maxx - 800.0, 1), y_mm=round(ctx.miny - 200.0, 1))
    ctx.new_devices.append(
        PlacedDevice(
            device_id=ctx.next_id("SIR"),
            room_id=ctx.primary_room.id,
            device_type=DeviceType.ALARM_SIREN,
            label="External Piezo Alarm Siren + Strobe (IP65 H+3000)",
            location_mm=siren_loc,
            mounting_height_mm=3000.0,
            ip_rating="IP65",
        )
    )

    cam_corners = (
        [
            (ctx.minx - 180.0, ctx.miny - 180.0, 225.0, "SW Corner"),
            (ctx.maxx + 180.0, ctx.miny - 180.0, 315.0, "SE Corner"),
            (ctx.maxx + 180.0, ctx.maxy + 180.0, 45.0, "NE Corner"),
            (ctx.minx - 180.0, ctx.maxy + 180.0, 135.0, "NW Corner"),
        ]
        if (ctx.is_house or ctx.is_comm)
        else [
            (ctx.minx - 180.0, ctx.miny - 180.0, 225.0, "Front Entry"),
            (ctx.maxx + 180.0, ctx.maxy + 180.0, 45.0, "Rear Balcony"),
        ]
    )
    for cx, cy, c_ang, corner_lbl in cam_corners:
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("CAM"),
                room_id=ctx.primary_room.id,
                device_type=DeviceType.CCTV_CAMERA,
                label=f"IP67 4MP PoE CCTV Camera ({corner_lbl}, H+2800)",
                location_mm=Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1)),
                mounting_height_mm=2800.0,
                wall_angle_deg=c_ang,
                ip_rating="IP67",
            )
        )


def _place_fire_knx_and_garden_systems(ctx: _Stage5Context) -> None:
    """Place BS 5839 fire alarm, BS 5266 emergency lighting, KNX keypads & garden bollards."""
    building, brief = ctx.building, ctx.brief
    kb = load_knowledge_db()
    is_multistorey = len(ctx.distinct_floors) >= 2

    # 1. BS 5839-1 / BS 5839-6 Fire Detection (multi-detector grid spacing in large rooms)
    if brief.include_smoke_detectors:
        for room in building.rooms:
            det_kind, det_cnt = kb.compute_fire_detector_plan(room.normalized_type, room.area_m2)
            if det_kind == "none" or det_cnt <= 0:
                continue
            det_pts = (
                [_interior_offset_point(room, -460.0, 380.0, geom_cache=ctx.geom_cache)]
                if det_cnt == 1
                else _place_ceiling_luminaires(room, det_cnt, geom_cache=ctx.geom_cache)
            )
            det_rpoly = ctx.room_polygon(room) if det_cnt > 1 else None
            for idx, base_loc in enumerate(det_pts, start=1):
                det_loc = base_loc
                # Offset multi-grid detectors slightly off luminaire centres (>=300 mm clearance)
                if det_rpoly is not None:
                    cand = Point(base_loc.x_mm + 360.0, base_loc.y_mm - 320.0)
                    if det_rpoly.contains(cand):
                        det_loc = Point2D(
                            x_mm=round(float(cand.x), 1), y_mm=round(float(cand.y), 1)
                        )
                sfx = f" #{idx}" if det_cnt > 1 else ""
                if det_kind == "heat":
                    ctx.new_devices.append(
                        PlacedDevice(
                            device_id=ctx.next_id("HD"),
                            room_id=room.id,
                            device_type=DeviceType.HEAT_DETECTOR,
                            label=(
                                f"Fire Alarm Rate-of-Rise Heat Detector{sfx} ({room.raw_label})"
                                if ctx.is_comm
                                else f"Interlinked Heat Detector Grade D1{sfx} ({room.raw_label})"
                            ),
                            location_mm=det_loc,
                            mounting_height_mm=room.ceiling_height_mm,
                            ip_rating="IP20",
                        )
                    )
                else:
                    ctx.new_devices.append(
                        PlacedDevice(
                            device_id=ctx.next_id("SD"),
                            room_id=room.id,
                            device_type=DeviceType.SMOKE_DETECTOR,
                            label=(
                                f"Fire Alarm Optical Smoke Detector{sfx} ({room.raw_label})"
                                if ctx.is_comm
                                else (
                                    f"Interlinked Optical Smoke Detector Grade D1{sfx} "
                                    f"({room.raw_label})"
                                )
                            ),
                            location_mm=det_loc,
                            mounting_height_mm=room.ceiling_height_mm,
                            ip_rating="IP20",
                        )
                    )

        # Commercial & Apartment-Block BS 5839-1 Grade A field equipment: FACP at primary entrance,
        # MCPs at exits/stairwells/lobbies (+1400 mm AFFL), and sounder/beacons along escape routes.
        from cyelec.solver.grouping.helpers import is_apartment_block

        is_apt_block = is_apartment_block(building)
        has_lift_shaft = any(r.normalized_type == RoomType.LIFT_SHAFT for r in building.rooms)
        has_ug_garage = any(
            r.normalized_type == RoomType.UNDERGROUND_GARAGE for r in building.rooms
        )
        needs_grade_a_fire = ctx.is_comm or is_apt_block or has_lift_shaft or has_ug_garage

        if needs_grade_a_fire:
            facp_room = next(
                (
                    r
                    for r in ctx.rooms_on_floor(ctx.distinct_floors[0])
                    if r.normalized_type
                    in (RoomType.COMMON_LOBBY, RoomType.CORRIDOR, RoomType.OPEN_OFFICE)
                ),
                ctx.primary_room,
            )
            facp_loc, facp_ang = ctx.wall_point(facp_room, frac=0.18)
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("FACP"),
                    room_id=facp_room.id,
                    device_type=DeviceType.FIRE_ALARM_PANEL,
                    label=(
                        "Communal Fire Alarm Panel & Lift Fire Recall (BS 5839-1 Grade A)"
                        if (is_apt_block or (not ctx.is_comm and has_lift_shaft))
                        else "Addressable Fire Alarm Control Panel (BS 5839-1 Grade A)"
                    ),
                    location_mm=facp_loc,
                    mounting_height_mm=kb.get_mounting_height_mm(
                        "fire_alarm_panel", is_commercial=True
                    ),
                    wall_angle_deg=facp_ang,
                    ip_rating="IP30",
                )
            )
            mcp_h = kb.get_mounting_height_mm("fire_call_point", is_commercial=True)
            snd_h = kb.get_mounting_height_mm("fire_sounder", is_commercial=True)
            for flr in ctx.distinct_floors:
                flr_rooms = list(ctx.rooms_on_floor(flr))
                stairs = [r for r in flr_rooms if r.normalized_type == RoomType.STAIRWELL]
                lobbies = [r for r in flr_rooms if r.normalized_type == RoomType.COMMON_LOBBY]
                garages = [
                    r
                    for r in flr_rooms
                    if r.normalized_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
                ]
                corrs = sorted(
                    [r for r in flr_rooms if r.normalized_type == RoomType.CORRIDOR],
                    key=lambda r: r.area_m2,
                    reverse=True,
                )
                mcp_hosts = stairs[:4] + lobbies[:2] + garages[:2] + corrs[:2]
                if not mcp_hosts and flr_rooms:
                    mcp_hosts = [max(flr_rooms, key=lambda r: r.area_m2)]
                for m_room in mcp_hosts:
                    mcp_loc, mcp_ang = ctx.wall_point(m_room, frac=0.82)
                    ctx.new_devices.append(
                        PlacedDevice(
                            device_id=ctx.next_id("MCP"),
                            room_id=m_room.id,
                            device_type=DeviceType.FIRE_CALL_POINT,
                            label=f"Manual Fire Call Point MCP ({m_room.raw_label})",
                            location_mm=mcp_loc,
                            mounting_height_mm=mcp_h,
                            wall_angle_deg=mcp_ang,
                            ip_rating="IP65"
                            if m_room.normalized_type
                            in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
                            else "IP24",
                        )
                    )
                snd_hosts = (
                    lobbies[:2]
                    + garages[:2]
                    + corrs[:3]
                    + [
                        r
                        for r in flr_rooms
                        if r.normalized_type
                        in (RoomType.OPEN_OFFICE, RoomType.RETAIL_FLOOR, RoomType.WAREHOUSE)
                        and r.area_m2 >= 45.0
                    ][:4]
                )
                if not snd_hosts and mcp_hosts:
                    snd_hosts = mcp_hosts[:1]
                for s_room in snd_hosts:
                    snd_loc, snd_ang = ctx.wall_point(s_room, frac=0.42)
                    ctx.new_devices.append(
                        PlacedDevice(
                            device_id=ctx.next_id("SND"),
                            room_id=s_room.id,
                            device_type=DeviceType.FIRE_SOUNDER,
                            label=f"Fire Alarm Sounder / Beacon ({s_room.raw_label})",
                            location_mm=snd_loc,
                            mounting_height_mm=snd_h,
                            wall_angle_deg=snd_ang,
                            ip_rating="IP65"
                            if s_room.normalized_type
                            in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
                            else "IP21",
                        )
                    )

    # 2. BS 5266-1 / EN 1838 Emergency Escape Luminaires & Illuminated Exit Signs
    from cyelec.solver.grouping.helpers import is_communal_building as _is_comm_bldg

    is_communal_em = _is_comm_bldg(building)
    em_w = kb.circuit_rules.life_safety_circuits.emergency_watts_per_luminaire
    ex_w = kb.circuit_rules.life_safety_circuits.exit_sign_watts_per_unit
    exit_h = kb.get_mounting_height_mm("exit_sign", is_commercial=ctx.is_comm or is_communal_em)
    for room in building.rooms:
        needs_em, em_cnt, needs_exit = kb.requires_emergency_lighting(
            room.normalized_type,
            room.area_m2,
            is_commercial=ctx.is_comm,
            is_multistorey=is_multistorey,
            is_communal=is_communal_em,
        )
        if not needs_em:
            continue
        em_pts = (
            [_interior_offset_point(room, 340.0, 340.0, geom_cache=ctx.geom_cache)]
            if em_cnt == 1
            else _place_ceiling_luminaires(room, em_cnt, geom_cache=ctx.geom_cache)
        )
        em_rpoly = ctx.room_polygon(room) if em_cnt > 1 else None
        for idx, base_em_loc in enumerate(em_pts, start=1):
            em_loc = base_em_loc
            if em_rpoly is not None:
                cand = Point(base_em_loc.x_mm - 340.0, base_em_loc.y_mm + 300.0)
                if em_rpoly.contains(cand):
                    em_loc = Point2D(x_mm=round(float(cand.x), 1), y_mm=round(float(cand.y), 1))
            sfx = f" #{idx}" if em_cnt > 1 else ""
            em_ip = (
                "IP65"
                if (
                    room.is_wet_room
                    or room.is_outdoor
                    or room.normalized_type
                    in (
                        RoomType.PARKING_PILOTIS,
                        RoomType.UNDERGROUND_GARAGE,
                        RoomType.LIFT_SHAFT,
                    )
                )
                else "IP40"
            )
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("EM"),
                    room_id=room.id,
                    device_type=DeviceType.EMERGENCY_LUMINAIRE,
                    label=f"3h Self-Contained Emergency Luminaire{sfx} ({room.raw_label})",
                    location_mm=em_loc,
                    mounting_height_mm=room.ceiling_height_mm,
                    ip_rating=em_ip,
                    luminaire_wattage_w=em_w,
                    luminaire_fixture_type="3h Self-Contained LED Emergency (BS 5266-1)",
                    lumens=320,
                )
            )
        if needs_exit:
            ex_loc, ex_ang = ctx.wall_point(room, frac=0.62)
            ctx.new_devices.append(
                PlacedDevice(
                    device_id=ctx.next_id("EXIT"),
                    room_id=room.id,
                    device_type=DeviceType.EXIT_SIGN,
                    label=f"Illuminated Emergency Exit Sign ({room.raw_label})",
                    location_mm=ex_loc,
                    mounting_height_mm=exit_h,
                    wall_angle_deg=ex_ang,
                    ip_rating="IP65"
                    if room.normalized_type
                    in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
                    else "IP40",
                    luminaire_wattage_w=ex_w,
                    luminaire_fixture_type="Illuminated LED Exit Sign (IEC 60598-2-22)",
                )
            )

    if (not ctx.is_comm) and brief.include_knx:
        for room in building.rooms:
            if room.normalized_type in _HABITABLE_SHUTTER_TYPES:
                k_loc, k_ang = ctx.wall_point(room, frac=0.28)
                ctx.new_devices.append(
                    PlacedDevice(
                        device_id=ctx.next_id("KNX"),
                        room_id=room.id,
                        device_type=DeviceType.KNX_KEYPAD,
                        label=f"KNX 4-Fold Scene/Dim/Blind Keypad ({room.raw_label})",
                        location_mm=k_loc,
                        mounting_height_mm=1200.0,
                        wall_angle_deg=k_ang,
                        ip_rating="IP20",
                    )
                )


def place_stage5_residential_systems(
    building: BuildingModel,
    existing_devices: list[PlacedDevice],
    brief: ResidentialSystemsBrief,
    *,
    telecom_override: Point2D | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[list[PlacedDevice], list[ReviewFlag]]:
    """Place Stage 5 Cyprus plant, ELV/security, smoke/heat, KNX, exterior & communal devices."""
    from cyelec.spatial.exterior_communal_placement import place_exterior_and_communal_systems

    if not building.rooms:
        return [], []

    active_cache = geom_cache if geom_cache is not None else PlacementGeomCache(building)
    is_comm = is_commercial_building(building)
    is_house = building.building_type == BuildingType.INDEPENDENT_HOUSE
    primary_union, (minx, miny, maxx, maxy), primary_room = _primary_floor_envelope(
        building, geom_cache=active_cache
    )
    dry_indoor = [r for r in building.rooms if not r.is_wet_room and not r.is_outdoor]
    preferred_tech_types = (
        (
            RoomType.SERVER_ROOM,
            RoomType.PLANT_ROOM,
            RoomType.METER_ROOM,
            RoomType.UTILITY,
            RoomType.CORRIDOR,
        )
        if is_comm
        else (
            RoomType.UTILITY,
            RoomType.PLANT_ROOM,
            RoomType.METER_ROOM,
            RoomType.COMMON_LOBBY,
            RoomType.CORRIDOR,
            RoomType.STORAGE,
        )
    )
    utility_room = next(
        (r for t in preferred_tech_types for r in dry_indoor if r.normalized_type == t),
        dry_indoor[0] if dry_indoor else primary_room,
    )
    ctx = _Stage5Context(
        building=building,
        brief=brief,
        is_comm=is_comm,
        is_house=is_house,
        minx=minx,
        miny=miny,
        maxx=maxx,
        maxy=maxy,
        primary_room=primary_room,
        utility_room=utility_room,
        distinct_floors=list(dict.fromkeys(r.floor for r in building.rooms)),
        existing_devices=existing_devices,
        geom_cache=active_cache,
    )

    if not is_comm:
        _place_residential_entry_shutters_kitchen(ctx)
        _place_residential_hvac_and_plant(ctx)
    if brief.include_elv:
        _place_elv_and_security_systems(ctx, telecom_override)
    _place_fire_knx_and_garden_systems(ctx)
    place_exterior_and_communal_systems(ctx)

    if brief.include_doorbell and not is_comm:
        entry_room = next(
            (
                r
                for r in building.rooms
                if r.normalized_type
                in (RoomType.CORRIDOR, RoomType.COMMON_LOBBY, RoomType.LIVING_ROOM)
            ),
            primary_room,
        )
        owned_entry_doors = active_cache.owned_doors(entry_room.id)
        entry_door = owned_entry_doors[0] if owned_entry_doors else None
        if entry_door is not None:
            ang_r = math.radians(entry_door.angle_deg)
            bx = entry_door.hinge.x_mm - math.cos(ang_r) * 180.0
            by = entry_door.hinge.y_mm - math.sin(ang_r) * 180.0
            db_pt = Point2D(x_mm=round(bx, 1), y_mm=round(by, 1))
            db_ang = entry_door.angle_deg
        else:
            c_ent = entry_room.centroid_mm()
            db_pt = Point2D(x_mm=round(c_ent.x_mm, 1), y_mm=round(c_ent.y_mm, 1))
            db_ang = 0.0
        ctx.new_devices.append(
            PlacedDevice(
                device_id=ctx.next_id("BELL"),
                device_type=DeviceType.DOORBELL_PUSHBUTTON,
                room_id=entry_room.id,
                location_mm=db_pt,
                mounting_height_mm=1200,
                wall_angle_deg=db_ang,
                ip_rating="IP44",
                label="B",
            )
        )

    _ = primary_union  # kept for future boundary-clipped refinement
    return ctx.new_devices, ctx.flags
