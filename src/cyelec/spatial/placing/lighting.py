"""Per-room luminaire and light-switch placement (door-side, bedside & wet zones)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from shapely.geometry import LinearRing, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points

from cyelec.floors import StairwellFloorLink
from cyelec.knowledge import load_knowledge_db
from cyelec.models.building import (
    BuildingModel,
    DoorOpening,
    FurnitureItem,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import ResidentialSystemsBrief, ReviewFlag, ReviewSeverity
from cyelec.models.spatial import DeviceType, PlacedDevice, RoomWetZones
from cyelec.solver.photometrics import evaluate_room_photometrics_2d
from cyelec.spatial.placing.geom_cache import PlacementGeomCache
from cyelec.spatial.placing.walls import (
    _extract_linestrings,
    _has_separated_doors,
    _offset_along_wall,
    _place_ceiling_luminaires,
    _plan_uniformity_fill_points,
    _snap_to_room_edge,
    _WallSegmentCandidate,
    safe_room_polygon,
)
from cyelec.spatial.wet_zones import PreparedWetZone, classify_point_wet_zone


def _resolve_room_poly(
    room: Room,
    rpoly: Polygon | None,
    geom_cache: PlacementGeomCache | None,
) -> Polygon:
    if rpoly is not None:
        return rpoly
    if geom_cache is not None:
        return geom_cache.room_polygon(room)
    return safe_room_polygon(room.polygon_mm)


def _resolve_room_exterior(
    room: Room,
    rpoly: Polygon,
    geom_cache: PlacementGeomCache | None,
) -> LinearRing:
    if geom_cache is not None:
        return geom_cache.room_exterior(room)
    return rpoly.exterior


def _resolve_prepared_wz(
    room_id: str,
    prepared_wz: PreparedWetZone | None,
    geom_cache: PlacementGeomCache | None,
) -> PreparedWetZone | None:
    if prepared_wz is not None:
        return prepared_wz
    return geom_cache.prepared_wet_zone(room_id) if geom_cache is not None else None


def _resolve_dry_indoor_contains(
    indoor_union: BaseGeometry,
    pt: Point,
    geom_cache: PlacementGeomCache | None,
) -> bool:
    if geom_cache is not None and indoor_union is geom_cache.dry_indoor_union:
        return bool(geom_cache.dry_indoor_prepared.contains(pt))
    return bool(indoor_union.contains(pt))


def _resolve_dry_indoor_buf_80(
    indoor_union: BaseGeometry,
    geom_cache: PlacementGeomCache | None,
) -> BaseGeometry:
    if geom_cache is not None and indoor_union is geom_cache.dry_indoor_union:
        return geom_cache.dry_indoor_buf_80
    return indoor_union.buffer(80.0)


def _resolve_photo_poly(
    room: Room,
    geom_cache: PlacementGeomCache | None,
) -> Polygon | None:
    return geom_cache.raw_valid_room_polygon(room) if geom_cache is not None else None


def _resolve_is_communal(building: BuildingModel, is_communal: bool | None) -> bool:
    if is_communal is not None:
        return is_communal
    from cyelec.solver.grouping.helpers import is_communal_building

    return is_communal_building(building)


def _rescale_room_luminaires(
    devices: list[PlacedDevice],
    room_lum_indices: list[int],
    room_lum_id_set: set[str],
    new_lm: int,
    new_w: float,
) -> None:
    for idx_d in room_lum_indices:
        dev = devices[idx_d]
        if dev.device_id in room_lum_id_set:
            devices[idx_d] = dev.model_copy(
                update={"lumens": new_lm, "luminaire_wattage_w": new_w}
            )


def _place_room_switch(
    room: Room,
    room_doors: list[DoorOpening],
    valid_walls: list[_WallSegmentCandidate],
    wet_zone: RoomWetZones | None,
    *,
    indoor_union: BaseGeometry | None = None,
    rpoly: Polygon | None = None,
    prepared_wz: PreparedWetZone | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[Point2D, float]:
    """Place light switch on latch side of entry door (outside wet rooms; indoors for verandas)."""
    poly = _resolve_room_poly(room, rpoly, geom_cache)
    boundary = _resolve_room_exterior(room, poly, geom_cache)
    active_pwz = _resolve_prepared_wz(room.id, prepared_wz, geom_cache)

    if room_doors:
        door = room_doors[0]
        hx, hy = door.hinge.x_mm, door.hinge.y_mm
        rad = math.radians(door.angle_deg)
        # Latch side sits 180 mm past door width along the wall line
        dist = door.width_mm + 180.0
        sx = hx + dist * math.cos(rad)
        sy = hy + dist * math.sin(rad)

        # For wet rooms & outdoor verandas with a doorway, offset 120 mm into the indoor side
        if room.is_wet_room or room.is_outdoor:

            def _pick_indoor_side(pt_a: Point, pt_b: Point) -> Point:
                if indoor_union is not None and not indoor_union.is_empty:
                    a_in = _resolve_dry_indoor_contains(indoor_union, pt_a, geom_cache)
                    b_in = _resolve_dry_indoor_contains(indoor_union, pt_b, geom_cache)
                    if a_in and not b_in:
                        return pt_a
                    if b_in and not a_in:
                        return pt_b
                    return (
                        pt_a
                        if float(indoor_union.distance(pt_a)) <= float(indoor_union.distance(pt_b))
                        else pt_b
                    )
                return pt_a if not poly.contains(pt_a) else pt_b

            nx, ny = -math.sin(rad), math.cos(rad)
            chosen = _pick_indoor_side(
                Point(sx + 120.0 * nx, sy + 120.0 * ny),
                Point(sx - 120.0 * nx, sy - 120.0 * ny),
            )
            if float(boundary.distance(chosen)) <= 320.0:
                return (
                    Point2D(x_mm=round(float(chosen.x), 1), y_mm=round(float(chosen.y), 1)),
                    round(door.angle_deg % 360.0, 1),
                )
            # Misaligned door angle overshot the room wall: anchor along actual room boundary near
            # the door hinge and step 120 mm strictly into the dry indoor corridor/room!
            perim = float(boundary.length)
            if perim > 400.0:
                s0 = float(boundary.project(Point(hx, hy)))
                p_prev = boundary.interpolate((s0 - 60.0) % perim)
                p_next = boundary.interpolate((s0 + 60.0) % perim)
                wall_ang = (
                    math.degrees(math.atan2(p_next.y - p_prev.y, p_next.x - p_prev.x)) % 360.0
                )
                w_rad = math.radians(wall_ang)
                wnx, wny = -math.sin(w_rad), math.cos(w_rad)
                anchor = boundary.interpolate((s0 + 180.0) % perim)
                snapped = _pick_indoor_side(
                    Point(anchor.x + 120.0 * wnx, anchor.y + 120.0 * wny),
                    Point(anchor.x - 120.0 * wnx, anchor.y - 120.0 * wny),
                )
                return (
                    Point2D(x_mm=round(float(snapped.x), 1), y_mm=round(float(snapped.y), 1)),
                    round(wall_ang, 1),
                )

        # Guard against corner overshoot: latch-side switch must remain on the room boundary
        cand_shapely = Point(sx, sy)
        cand_pt = Point2D(x_mm=round(sx, 1), y_mm=round(sy, 1))
        if (
            float(boundary.distance(cand_shapely)) <= 120.0
            and classify_point_wet_zone(cand_pt, wet_zone, prepared=active_pwz) == "outside"
        ):
            return cand_pt, round(door.angle_deg % 360.0, 1)

    # For outdoor verandas without a hinged door symbol (e.g. sliding terrace doors),
    # anchor the switch strictly indoors on the shared wall with the adjacent indoor room!
    if room.is_outdoor and indoor_union is not None and not indoor_union.is_empty:
        shared = boundary.intersection(_resolve_dry_indoor_buf_80(indoor_union, geom_cache))
        shared_lines = _extract_linestrings(shared)
        if shared_lines:
            best_seg = max(shared_lines, key=lambda ls: ls.length)
            c0 = best_seg.coords[0]
            c1 = best_seg.coords[-1]
            seg_ang = round(math.degrees(math.atan2(c1[1] - c0[1], c1[0] - c0[0])) % 360.0, 1)
            mid = best_seg.interpolate(0.35, normalized=True)
            rad = math.radians(seg_ang)
            nx, ny = -math.sin(rad), math.cos(rad)
            cand_a = Point(mid.x + 140.0 * nx, mid.y + 140.0 * ny)
            cand_b = Point(mid.x - 140.0 * nx, mid.y - 140.0 * ny)
            chosen = (
                cand_a
                if float(indoor_union.distance(cand_a)) <= float(indoor_union.distance(cand_b))
                else cand_b
            )
            return (
                Point2D(x_mm=round(float(chosen.x), 1), y_mm=round(float(chosen.y), 1)),
                seg_ang,
            )

    if valid_walls:
        # Prefer interior partition walls over exterior window/railing walls when no door is matched
        interior_walls = [w for w in valid_walls if not w.is_exterior]
        chosen_wall = interior_walls[0] if interior_walls else valid_walls[0]
        pt = chosen_wall.line.interpolate(0.18, normalized=True)
        return (
            Point2D(x_mm=round(float(pt.x), 1), y_mm=round(float(pt.y), 1)),
            chosen_wall.angle_deg,
        )

    c = room.centroid_mm()
    return c, 0.0


@dataclass(frozen=True)
class _RoomLightingOutcome:
    """Intermediate per-room luminaire & wet-accessory IDs consumed by switch placement."""

    is_large_split: bool
    room_lum_ids: list[str]
    room_lum_group_a: list[str]
    mirror_id: str | None
    fan_id: str | None
    has_group_c: bool = False


def _place_wet_room_accessories(
    room: Room,
    rpoly: Polygon,
    room_wz: RoomWetZones | None,
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
    *,
    is_commercial: bool = False,
    prepared_wz: PreparedWetZone | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[str, str]:
    """Place IP44 vanity mirror light, exhaust fan & BS EN 61558-2-5 shaver supply unit."""
    kb = load_knowledge_db()
    active_pwz = _resolve_prepared_wz(room.id, prepared_wz, geom_cache)
    exterior = _resolve_room_exterior(room, rpoly, geom_cache)
    # Mirror light near washbasin if present, else room boundary outside Zone 0/1
    basins = [f for f in room.fixtures if str(f.fixture_type) == "basin"]
    if basins:
        bpt = Polygon([(p.x_mm, p.y_mm) for p in basins[0].polygon_mm]).centroid
        wall_pt = nearest_points(exterior, bpt)[0]
        ml_loc = Point2D(x_mm=round(float(wall_pt.x), 1), y_mm=round(float(wall_pt.y), 1))
    else:
        wp = exterior.interpolate(0.25, normalized=True)
        ml_loc = Point2D(x_mm=round(float(wp.x), 1), y_mm=round(float(wp.y), 1))
        if classify_point_wet_zone(ml_loc, room_wz, prepared=active_pwz) in ("zone_0", "zone_1"):
            for frac in (0.75, 0.50, 0.05, 0.15, 0.35, 0.65, 0.85, 0.95):
                cand_w = exterior.interpolate(frac, normalized=True)
                cand_p = Point2D(x_mm=round(float(cand_w.x), 1), y_mm=round(float(cand_w.y), 1))
                if classify_point_wet_zone(cand_p, room_wz, prepared=active_pwz) not in (
                    "zone_0",
                    "zone_1",
                ):
                    ml_loc = cand_p
                    break
    mirror_id = _next_dev("ML")
    devices.append(
        PlacedDevice(
            device_id=mirror_id,
            room_id=room.id,
            device_type=DeviceType.MIRROR_LIGHT,
            label=f"IP44 Vanity Mirror Light ({room.raw_label})",
            location_mm=ml_loc,
            mounting_height_mm=2000.0,
            ip_rating="IP44",
            switch_group="b",
            luminaire_wattage_w=10.0,
            target_lux=200,
        )
    )

    # Exhaust fan inside wet room near exterior wall (or upper corner)
    minx, miny, maxx, maxy = rpoly.bounds
    fan_cand = Point(minx + 0.80 * (maxx - minx), miny + 0.80 * (maxy - miny))
    if not rpoly.contains(fan_cand):
        fan_cand = rpoly.representative_point()
    fan_id = _next_dev("EF")
    devices.append(
        PlacedDevice(
            device_id=fan_id,
            room_id=room.id,
            device_type=DeviceType.EXHAUST_FAN,
            label=f"Bathroom Exhaust Fan ({room.raw_label})",
            location_mm=Point2D(x_mm=round(float(fan_cand.x), 1), y_mm=round(float(fan_cand.y), 1)),
            mounting_height_mm=2400.0,
            ip_rating="IP44",
            switch_group="a",
            luminaire_wattage_w=20.0,
        )
    )

    # BS 7671 Section 701 / Schneider EIG p.544: isolating shaver supply unit in Zone 2/outside
    if kb.requires_shaver_socket(room.normalized_type, is_commercial=is_commercial):
        perim_len = max(float(exterior.length), 1.0)
        ml_proj = float(exterior.project(Point(ml_loc.x_mm, ml_loc.y_mm)))
        shv_p2d: Point2D | None = None
        for delta in (320.0, -320.0, 640.0, -640.0):
            sp = exterior.interpolate((ml_proj + delta) % perim_len)
            cand_shv = Point2D(x_mm=round(float(sp.x), 1), y_mm=round(float(sp.y), 1))
            if classify_point_wet_zone(cand_shv, room_wz, prepared=active_pwz) not in (
                "zone_0",
                "zone_1",
            ):
                shv_p2d = cand_shv
                break
        if shv_p2d is None:
            for frac in (0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.92):
                sp = exterior.interpolate(frac, normalized=True)
                cand_shv = Point2D(x_mm=round(float(sp.x), 1), y_mm=round(float(sp.y), 1))
                if classify_point_wet_zone(cand_shv, room_wz, prepared=active_pwz) not in (
                    "zone_0",
                    "zone_1",
                ):
                    shv_p2d = cand_shv
                    break
        if shv_p2d is not None:
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("SHV"),
                    room_id=room.id,
                    device_type=DeviceType.SHAVER_SOCKET,
                    label=f"BS EN 61558-2-5 Shaver Supply Unit ({room.raw_label})",
                    location_mm=shv_p2d,
                    mounting_height_mm=kb.get_mounting_height_mm(
                        "shaver_socket_zone2", is_commercial=is_commercial
                    ),
                    ip_rating="IP44",
                )
            )
    return mirror_id, fan_id


def _place_room_luminaires(
    room: Room,
    rpoly: Polygon,
    room_wz: RoomWetZones | None,
    valid_walls: list[_WallSegmentCandidate],
    req_lum_count: int,
    lum_w: float,
    lum_lm: int,
    target_lux: int,
    brief: ResidentialSystemsBrief | None,
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
    flags: list[ReviewFlag],
    *,
    is_commercial: bool = False,
    is_communal: bool = False,
    stair_link: StairwellFloorLink | None = None,
    prepared_wz: PreparedWetZone | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> _RoomLightingOutcome:
    """Place ceiling luminaires, uniformity fills, pendants, sconces, mirror lights & fans."""
    kb = load_knowledge_db()
    active_pwz = _resolve_prepared_wz(room.id, prepared_wz, geom_cache)
    # 1. Ceiling Luminaires (+ Lumen Method sizing, fixture types & dining pendant snapping)
    lum_pts = _place_ceiling_luminaires(room, req_lum_count, rpoly=rpoly, geom_cache=geom_cache)
    is_large_split = (
        room.area_m2 >= 22.0
        and len(lum_pts) >= 2
        and room.normalized_type
        in (
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN_LIVING,
            RoomType.OPEN_OFFICE,
            RoomType.RETAIL_FLOOR,
        )
    )
    room_lum_ids: list[str] = []
    room_lum_id_set: set[str] = set()
    room_lum_indices: list[int] = []
    room_lum_group_a: list[str] = []
    room_lum_group_b: list[str] = []
    split_idx = max(1, len(lum_pts) // 2)

    for idx, lpt in enumerate(lum_pts, start=1):
        zone = classify_point_wet_zone(lpt, room_wz, prepared=active_pwz)
        if room.normalized_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE):
            ip = "IP65"
            fix_type = "IP65/IK08 Vapour-Proof LED Batten (EN 12464-2)"
        elif room.is_outdoor:
            ip = "IP65"
            fix_type = "IP65 LED Outdoor Bulkhead"
        elif zone in ("zone_0", "zone_1", "zone_2") or room.is_wet_room:
            ip = "IP44"
            fix_type = "IP44 Recessed LED Downlight"
        elif room.normalized_type in (RoomType.OPEN_OFFICE, RoomType.RETAIL_FLOOR):
            ip = "IP20"
            fix_type = "600x600 LED Panel (UGR<19)"
        elif room.normalized_type in (RoomType.KITCHEN, RoomType.UTILITY):
            ip = "IP20"
            fix_type = "4000K Recessed LED Downlight"
        elif (
            room.normalized_type in (RoomType.STAIRWELL, RoomType.LIFT_SHAFT)
            and room.ceiling_height_mm > 3600.0
        ):
            ip = "IP65" if room.normalized_type == RoomType.LIFT_SHAFT else "IP44"
            fix_type = (
                "Wall-Mounted IP65 Lift Shaft Bulkhead (EN 81-20)"
                if room.normalized_type == RoomType.LIFT_SHAFT
                else "Wall-Mounted LED Stairwell Bulkhead"
            )
        else:
            ip = "IP20"
            fix_type = "3000K Recessed LED Downlight"

        lum_mount_h = (
            2500.0
            if (
                room.normalized_type in (RoomType.STAIRWELL, RoomType.LIFT_SHAFT)
                and room.ceiling_height_mm > 3600.0
            )
            else room.ceiling_height_mm
        )
        grp = (
            "s"
            if stair_link is not None
            else ("b" if (is_large_split and idx > split_idx) else "a")
        )
        lid = _next_dev("L")
        room_lum_ids.append(lid)
        room_lum_id_set.add(lid)
        room_lum_indices.append(len(devices))
        if grp == "b":
            room_lum_group_b.append(lid)
        else:
            room_lum_group_a.append(lid)

        devices.append(
            PlacedDevice(
                device_id=lid,
                room_id=room.id,
                device_type=DeviceType.LUMINAIRE,
                label=f"Luminaire {idx} ({room.raw_label})",
                location_mm=lpt,
                mounting_height_mm=lum_mount_h,
                ip_rating=ip,
                switch_group=grp,
                luminaire_wattage_w=lum_w,
                luminaire_fixture_type=fix_type,
                lumens=lum_lm,
                target_lux=target_lux,
            )
        )

    # Closed-loop BS EN 12464-1 uniformity refinement: strictly scoped to workplace/task zones
    # per EN 12464-1 Scope Clause 1, plus non-convex L-shaped residential open-plan rooms
    # (solidity < 0.82, >= 25 m²) whose perpendicular wing would otherwise remain dark.
    room_ceils = [devices[i] for i in room_lum_indices]
    n_u0_fills = 0
    hull_area = float(rpoly.convex_hull.area) if not rpoly.is_empty else 0.0
    is_l_shaped_open_plan = (
        room.area_m2 >= 25.0
        and room.normalized_type in (RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING)
        and hull_area > 0.0
        and (float(rpoly.area) / hull_area) < 0.82
    )
    if room_ceils and (
        kb.should_apply_u0_fill(room.normalized_type, is_commercial=is_commercial)
        or is_l_shaped_open_plan
    ):
        max_fill = min(8, max(3 if is_l_shaped_open_plan else 2, len(room_ceils) // 2))
        fill_pts, u0_before, u0_after = _plan_uniformity_fill_points(
            room,
            room_ceils,
            max_extra=max_fill,
            rpoly=rpoly,
            geom_cache=geom_cache,
        )
        for fpt in fill_pts:
            n_u0_fills += 1
            f_zone = classify_point_wet_zone(fpt, room_wz, prepared=active_pwz)
            f_tmpl = room_ceils[0]
            f_ip = f_tmpl.ip_rating
            f_type = f_tmpl.luminaire_fixture_type
            if not room.is_outdoor and (
                f_zone in ("zone_0", "zone_1", "zone_2") or room.is_wet_room
            ):
                f_ip, f_type = "IP44", "IP44 Recessed LED Downlight"
            nearest = min(
                room_ceils,
                key=lambda d: math.hypot(
                    d.location_mm.x_mm - fpt.x_mm, d.location_mm.y_mm - fpt.y_mm
                ),
            )
            f_grp = nearest.switch_group or "a"
            fid = _next_dev("L")
            room_lum_ids.append(fid)
            room_lum_id_set.add(fid)
            room_lum_indices.append(len(devices))
            (room_lum_group_b if f_grp == "b" else room_lum_group_a).append(fid)
            devices.append(
                PlacedDevice(
                    device_id=fid,
                    room_id=room.id,
                    device_type=DeviceType.LUMINAIRE,
                    label=f"Luminaire {len(lum_pts) + n_u0_fills} ({room.raw_label})",
                    location_mm=fpt,
                    mounting_height_mm=room.ceiling_height_mm,
                    ip_rating=f_ip,
                    switch_group=f_grp,
                    luminaire_wattage_w=lum_w,
                    luminaire_fixture_type=f_type,
                    lumens=lum_lm,
                    target_lux=target_lux,
                )
            )
        if n_u0_fills:
            flags.append(
                ReviewFlag(
                    code="PHOTOMETRIC_UNIFORMITY_FILL_ADDED",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    regulation_ref="BS EN 12464-1 (Illuminance Uniformity U0 = Emin/Eavg)",
                    message=(
                        f"Room '{room.raw_label}' ({room.area_m2:.1f} m²): added "
                        f"{n_u0_fills} fill downlight(s) at darkest 2D grid points; "
                        f"ceiling-only U0 {u0_before:.2f} -> {u0_after:.2f} "
                        "(lumen package re-calibrated to target E_avg)."
                    ),
                    requires_etek_signoff=False,
                )
            )

    # Closed-loop 2D working-plane photometric calibration (DIALux-style):
    # verify the placed ceiling luminaires achieve target_lux under true 2D point-by-point
    # inverse-square cosine-cubed + cavity inter-reflection physics, stepping up fixture
    # lumen package cleanly (105 lm/W LED) if direct geometry under-illuminates the plane.
    room_ceils = [devices[i] for i in room_lum_indices]
    if room_ceils:
        grid_chk = evaluate_room_photometrics_2d(
            room,
            room_ceils,
            grid_step_mm=350.0,
            compute_ugr=False,
            room_poly=_resolve_photo_poly(room, geom_cache),
        )
        scale_req = 1.0
        if 0.0 < grid_chk.avg_lux < target_lux * 0.98:
            scale_req = min(5.5, (target_lux * 1.04) / grid_chk.avg_lux)
        elif n_u0_fills and grid_chk.avg_lux > target_lux * 1.10:
            # Fill fixtures raised E_avg; trim the per-fixture package back to target
            # (never below 300 lm) so uniformity is fixed without wasted circuit load.
            scale_req = max(300.0 / lum_lm, (target_lux * 1.04) / grid_chk.avg_lux)
        if abs(scale_req - 1.0) > 1e-6:
            new_lm = int(math.ceil((lum_lm * scale_req) / 50.0) * 50)
            new_w = round(new_lm / 105.0, 1)
            _rescale_room_luminaires(devices, room_lum_indices, room_lum_id_set, new_lm, new_w)

    # Furniture-aware Feature Pendant snapped over detected dining table
    dining_furn = next((fn for fn in room.furniture if fn.furniture_type == "dining_table"), None)
    if dining_furn is not None:
        pid = _next_dev("PD")
        room_lum_ids.append(pid)
        room_lum_group_b.append(pid)
        devices.append(
            PlacedDevice(
                device_id=pid,
                room_id=room.id,
                device_type=DeviceType.PENDANT_LIGHT,
                label=f"Dining Feature Pendant ({room.raw_label})",
                location_mm=dining_furn.centroid_mm,
                mounting_height_mm=room.ceiling_height_mm,
                ip_rating="IP20",
                switch_group="b",
                luminaire_wattage_w=18.0,
                luminaire_fixture_type="3000K Feature Pendant",
                lumens=1900,
                target_lux=target_lux,
            )
        )

    has_group_c = False
    # Opt-in Cyprus decorative wall sconces (φωτιστικά τοίχου) for bedrooms & living/dining
    if (
        brief is not None
        and brief.include_decorative_wall_sconces
        and not room.is_wet_room
        and not room.is_outdoor
    ):
        sconce_grp = "c" if room_lum_group_b else "b"
        bed_for_ws = next((fn for fn in room.furniture if fn.furniture_type == "bed"), None)
        if room.normalized_type in (RoomType.MASTER_BEDROOM, RoomType.BEDROOM):
            ws_pts: list[tuple[Point2D, float]] = []
            if bed_for_ws is not None:
                b_pt, b_ang, _ = _snap_to_room_edge(room, bed_for_ws.centroid_mm)
                for sign in (-1.0, 1.0):
                    raw_ws = _offset_along_wall(b_pt, b_ang, sign * 750.0)
                    s_pt, s_ang, _ = _snap_to_room_edge(room, raw_ws)
                    ws_pts.append((s_pt, s_ang))
            elif valid_walls:
                best_w = max(valid_walls, key=lambda c: c.line.length)
                if best_w.line.length >= 1600.0:
                    for frac in (0.32, 0.68):
                        p = best_w.line.interpolate(frac, normalized=True)
                        ws_pts.append(
                            (
                                Point2D(x_mm=round(float(p.x), 1), y_mm=round(float(p.y), 1)),
                                best_w.angle_deg,
                            )
                        )
            for ws_idx, (ws_pt, ws_ang) in enumerate(ws_pts, start=1):
                ws_id = _next_dev("WS")
                room_lum_ids.append(ws_id)
                if sconce_grp == "c":
                    has_group_c = True
                else:
                    room_lum_group_b.append(ws_id)
                devices.append(
                    PlacedDevice(
                        device_id=ws_id,
                        room_id=room.id,
                        device_type=DeviceType.WALL_SCONCE,
                        label=f"Decorative Wall Sconce {ws_idx} ({room.raw_label})",
                        location_mm=ws_pt,
                        mounting_height_mm=1600.0,
                        wall_angle_deg=ws_ang,
                        ip_rating="IP20",
                        switch_group=sconce_grp,
                        luminaire_wattage_w=8.0,
                        luminaire_fixture_type="3000K Decorative Wall Sconce",
                        lumens=700,
                        target_lux=target_lux,
                    )
                )
        elif (
            room.normalized_type in (RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING) and valid_walls
        ):
            best_w = max(valid_walls, key=lambda c: c.line.length)
            if best_w.line.length >= 1800.0:
                for ws_idx, frac in enumerate((0.30, 0.70), start=1):
                    p = best_w.line.interpolate(frac, normalized=True)
                    ws_id = _next_dev("WS")
                    room_lum_ids.append(ws_id)
                    if sconce_grp == "c":
                        has_group_c = True
                    else:
                        room_lum_group_b.append(ws_id)
                    devices.append(
                        PlacedDevice(
                            device_id=ws_id,
                            room_id=room.id,
                            device_type=DeviceType.WALL_SCONCE,
                            label=f"Decorative Wall Sconce {ws_idx} ({room.raw_label})",
                            location_mm=Point2D(
                                x_mm=round(float(p.x), 1), y_mm=round(float(p.y), 1)
                            ),
                            mounting_height_mm=1800.0,
                            wall_angle_deg=best_w.angle_deg,
                            ip_rating="IP20",
                            switch_group=sconce_grp,
                            luminaire_wattage_w=10.0,
                            luminaire_fixture_type="3000K Decorative Wall Sconce",
                            lumens=900,
                            target_lux=target_lux,
                        )
                    )

    # 1b. Wet-room Cyprus accessories: IP44 Vanity Mirror Light + Exhaust Fan + Shaver Supply Unit
    mirror_id: str | None = None
    fan_id: str | None = None
    if room.is_wet_room:
        mirror_id, fan_id = _place_wet_room_accessories(
            room,
            rpoly,
            room_wz,
            _next_dev,
            devices,
            is_commercial=is_commercial,
            prepared_wz=active_pwz,
            geom_cache=geom_cache,
        )

    # EN 12464 / Part L ceiling PIR occupancy sensor (commercial WCs/corridors, parking, communal)
    if kb.requires_pir_occupancy(
        room.normalized_type, is_commercial=is_commercial, is_communal=is_communal
    ):
        occ_pt = rpoly.representative_point()
        minx, miny, maxx, maxy = rpoly.bounds
        cand_occ = Point(float(occ_pt.x) + min(350.0, (maxx - minx) * 0.16), float(occ_pt.y))
        final_occ = cand_occ if rpoly.contains(cand_occ) else occ_pt
        occ_ip = (
            "IP65"
            if room.normalized_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
            else ("IP44" if room.is_wet_room else "IP20")
        )
        devices.append(
            PlacedDevice(
                device_id=_next_dev("OCC"),
                room_id=room.id,
                device_type=DeviceType.PIR_OCCUPANCY_SENSOR,
                label=f"Ceiling PIR Occupancy Sensor ({room.raw_label})",
                location_mm=Point2D(
                    x_mm=round(float(final_occ.x), 1), y_mm=round(float(final_occ.y), 1)
                ),
                mounting_height_mm=room.ceiling_height_mm,
                ip_rating=occ_ip,
            )
        )

    return _RoomLightingOutcome(
        is_large_split=is_large_split,
        room_lum_ids=room_lum_ids,
        room_lum_group_a=room_lum_group_a,
        mirror_id=mirror_id,
        fan_id=fan_id,
        has_group_c=has_group_c,
    )


def _place_room_switches(
    building: BuildingModel,
    room: Room,
    rpoly: Polygon,
    room_doors: list[DoorOpening],
    room_wz: RoomWetZones | None,
    valid_walls: list[_WallSegmentCandidate],
    indoor_union: BaseGeometry,
    lighting: _RoomLightingOutcome,
    _next_dev: Callable[[str], str],
    devices: list[PlacedDevice],
    *,
    stair_link: StairwellFloorLink | None = None,
    is_communal: bool | None = None,
    prepared_wz: PreparedWetZone | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> FurnitureItem | None:
    """Place 1G1W / 2G1W / 1G2W / 1G-INT room switches, bedside 2-way & 3P fan isolators."""
    is_large_split = lighting.is_large_split
    room_lum_ids = lighting.room_lum_ids
    room_lum_group_a = lighting.room_lum_group_a
    mirror_id = lighting.mirror_id
    fan_id = lighting.fan_id
    # 2. Room Light Switch(es) with deterministic 1G1W / 2G1W / 1G2W / 1G-INT
    sw_pt, sw_ang = _place_room_switch(
        room,
        room_doors,
        valid_walls,
        room_wz,
        indoor_union=indoor_union,
        rpoly=rpoly,
        prepared_wz=prepared_wz,
        geom_cache=geom_cache,
    )
    sw_pt_sh = Point(sw_pt.x_mm, sw_pt.y_mm)
    sw_is_indoors = (
        not indoor_union.is_empty
        and float(indoor_union.distance(sw_pt_sh)) <= 180.0
    )
    sw_ip = (
        "IP20"
        if (room.is_outdoor and (room_doors or sw_is_indoors))
        else ("IP65" if room.is_outdoor else "IP20")
    )

    bed_furn = next((fn for fn in room.furniture if fn.furniture_type == "bed"), None)
    is_master_bed = room.normalized_type == RoomType.MASTER_BEDROOM or (
        room.normalized_type == RoomType.BEDROOM
        and any(tok in room.raw_label.lower() for tok in ("master", "κυριο", "κύριο", "main"))
    )
    # Cyprus MOEC practice: bedrooms with beds (or master bedrooms) get 2-way αλέ-ρετούρ
    is_two_way_bedroom = is_master_bed or (
        room.normalized_type == RoomType.BEDROOM and bed_furn is not None
    )
    rminx, rminy, rmaxx, rmaxy = rpoly.bounds
    room_span_mm = max(rmaxx - rminx, rmaxy - rminy)
    is_two_way_circulation = room.normalized_type == RoomType.STAIRWELL or (
        room.normalized_type == RoomType.CORRIDOR
        and (room_span_mm >= 3500.0 or len(room_doors) >= 2)
    )
    is_two_way_multi_entry = room.normalized_type in (
        RoomType.KITCHEN,
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN_LIVING,
    ) and _has_separated_doors(room_doors, min_sep_mm=1800.0)

    is_communal_stair_timer = _resolve_is_communal(
        building, is_communal
    ) and room.normalized_type in (
        RoomType.STAIRWELL,
        RoomType.COMMON_LOBBY,
    )
    if is_communal_stair_timer:
        devices.append(
            PlacedDevice(
                device_id=_next_dev("PBT"),
                room_id=room.id,
                device_type=DeviceType.STAIRCASE_PUSHBUTTON,
                label=f"Illuminated Staircase Timer Push-Button ({room.raw_label})",
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating="IP20",
                switch_type="PB-T",
                switch_group="s" if stair_link is not None else "a",
                controlled_device_ids=list(room_lum_ids),
            )
        )
        return bed_furn

    if stair_link is not None and room.normalized_type == RoomType.STAIRWELL:
        # Cross-floor linked stairwell switching (BS 7671 Reg. 314.1):
        # Bottom & top landings receive 1G2W (2-way αλέ-ρετούρ); middle landings receive 1G-INT.
        if stair_link.role == "middle":
            sw_type = "1G-INT"
            sw_lbl = (
                f"1G-INT Stair Mid Landing ({room.raw_label}) — "
                f"Strapper ↓{stair_link.prev_floor} / ↑{stair_link.next_floor}"
            )
        elif stair_link.role == "bottom":
            sw_type = "1G2W"
            sw_lbl = (
                f"1G2W Stair Bottom Landing ({room.raw_label}) — Strapper ↑{stair_link.next_floor}"
            )
        else:
            sw_type = "1G2W"
            sw_lbl = (
                f"1G2W Stair Top Landing ({room.raw_label}) — Strapper ↓{stair_link.prev_floor}"
            )
        devices.append(
            PlacedDevice(
                device_id=_next_dev("SW"),
                room_id=room.id,
                device_type=DeviceType.SWITCH,
                label=sw_lbl,
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating=sw_ip,
                switch_group="s",
                switch_type=sw_type,
                controlled_device_ids=room_lum_ids,
            )
        )
        return bed_furn

    if room.is_wet_room:
        ctrl_ids = (
            room_lum_group_a + ([fan_id] if fan_id else []) + ([mirror_id] if mirror_id else [])
        )
        devices.append(
            PlacedDevice(
                device_id=_next_dev("SW"),
                room_id=room.id,
                device_type=DeviceType.SWITCH,
                label=f"2G1W Light/Mirror Switch ({room.raw_label})",
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating=sw_ip,
                switch_group="a,b",
                switch_type="2G1W",
                controlled_device_ids=ctrl_ids,
            )
        )
        # 3-Pole Fan Isolator outside wet room beside switch at H=+2200mm (clear of DB1)
        if fan_id is not None:
            db_loc = building.db_anchor.location_mm
            fi_pos = _offset_along_wall(sw_pt, sw_ang, 320.0)
            fi_neg = _offset_along_wall(sw_pt, sw_ang, -320.0)
            p_pos = Point(fi_pos.x_mm, fi_pos.y_mm)
            p_neg = Point(fi_neg.x_mm, fi_neg.y_mm)
            pos_ok = (not rpoly.contains(p_pos)) and float(rpoly.exterior.distance(p_pos)) <= 420.0
            neg_ok = (not rpoly.contains(p_neg)) and float(rpoly.exterior.distance(p_neg)) <= 420.0
            d_pos = math.hypot(fi_pos.x_mm - db_loc.x_mm, fi_pos.y_mm - db_loc.y_mm)
            d_neg = math.hypot(fi_neg.x_mm - db_loc.x_mm, fi_neg.y_mm - db_loc.y_mm)
            if pos_ok and neg_ok:
                fi_cand = fi_pos if d_pos >= d_neg else fi_neg
            elif pos_ok:
                fi_cand = fi_pos
            elif neg_ok:
                fi_cand = fi_neg
            else:
                pos_out = not rpoly.contains(p_pos)
                neg_out = not rpoly.contains(p_neg)
                if pos_out and neg_out:
                    fi_cand = (
                        fi_pos
                        if float(rpoly.exterior.distance(p_pos))
                        <= float(rpoly.exterior.distance(p_neg))
                        else fi_neg
                    )
                else:
                    fi_cand = fi_pos if pos_out else fi_neg
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("FI"),
                    room_id=room.id,
                    device_type=DeviceType.FAN_ISOLATOR_3P,
                    label=f"3-Pole Fan Isolator ({room.raw_label})",
                    location_mm=fi_cand,
                    mounting_height_mm=2200.0,
                    wall_angle_deg=sw_ang,
                    ip_rating="IP20",
                    switch_group="a",
                    switch_type="3P-ISOL",
                    controlled_device_ids=[fan_id],
                )
            )
    elif is_large_split:
        is_dimmable_living = room.normalized_type in (
            RoomType.LIVING_ROOM,
            RoomType.KITCHEN_LIVING,
        )
        need_far_sw = room.area_m2 >= 30.0 or len(room_doors) >= 3 or is_two_way_multi_entry
        has_far_sw = need_far_sw and (len(room_doors) >= 2 or bool(valid_walls))
        gangs = "3G" if lighting.has_group_c else "2G"
        ways = "2W" if has_far_sw else "1W"
        prim_sw_type = f"{gangs}{ways}"
        prim_sw_grp = "a,b,c" if lighting.has_group_c else "a,b"
        devices.append(
            PlacedDevice(
                device_id=_next_dev("DIM" if is_dimmable_living else "SW"),
                room_id=room.id,
                device_type=(DeviceType.DIMMER_SWITCH if is_dimmable_living else DeviceType.SWITCH),
                label=(
                    f"{prim_sw_type} LED Dimmer/Zone Switch ({room.raw_label})"
                    if is_dimmable_living
                    else f"{prim_sw_type} Zone Switch ({room.raw_label})"
                ),
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating=sw_ip,
                switch_group=prim_sw_grp,
                switch_type=prim_sw_type,
                controlled_device_ids=room_lum_ids,
            )
        )
        # Add secondary 2-way (αλέ-ρετούρ) switch in large/multi-entry open rooms
        if has_far_sw:
            if len(room_doors) >= 2:
                far_door = max(
                    room_doors[1:],
                    key=lambda d: math.hypot(d.hinge.x_mm - sw_pt.x_mm, d.hinge.y_mm - sw_pt.y_mm),
                )
                far_loc, far_ang = _place_room_switch(
                    room,
                    [far_door],
                    valid_walls,
                    room_wz,
                    indoor_union=indoor_union,
                    rpoly=rpoly,
                    prepared_wz=prepared_wz,
                    geom_cache=geom_cache,
                )
            else:
                interior_cands = [c for c in valid_walls if not c.is_exterior]
                pool = interior_cands if interior_cands else valid_walls
                far_cand = max(
                    pool,
                    key=lambda c: sw_pt_sh.distance(c.line.interpolate(0.5, normalized=True)),
                )
                far_pt = far_cand.line.interpolate(0.5, normalized=True)
                far_loc = Point2D(x_mm=round(float(far_pt.x), 1), y_mm=round(float(far_pt.y), 1))
                far_ang = far_cand.angle_deg
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("SW"),
                    room_id=room.id,
                    device_type=DeviceType.SWITCH,
                    label=f"1G2W Secondary 2-Way Switch ({room.raw_label})",
                    location_mm=far_loc,
                    mounting_height_mm=1200.0,
                    wall_angle_deg=far_ang,
                    ip_rating=sw_ip,
                    switch_group="a",
                    switch_type="1G2W",
                    controlled_device_ids=room_lum_group_a or room_lum_ids,
                )
            )
    elif is_two_way_circulation or is_two_way_bedroom or is_two_way_multi_entry:
        # Primary 2-way (αλέ-ρετούρ) switch at room entry door
        devices.append(
            PlacedDevice(
                device_id=_next_dev("SW"),
                room_id=room.id,
                device_type=DeviceType.SWITCH,
                label=f"1G2W Entry Switch ({room.raw_label})",
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating=sw_ip,
                switch_group="a",
                switch_type="1G2W",
                controlled_device_ids=room_lum_ids,
            )
        )
        # Secondary 2-way switch snapped to bed headboard wall, second doorway, or interior wall
        if is_two_way_bedroom and bed_furn is not None:
            # Snap to nearest valid solid wall segment beside the bed (never over a window!)
            bed_pt_sh = Point(bed_furn.centroid_mm.x_mm, bed_furn.centroid_mm.y_mm)
            if valid_walls:
                best_vw = min(valid_walls, key=lambda c: float(c.line.distance(bed_pt_sh)))
                proj_pt = best_vw.line.interpolate(best_vw.line.project(bed_pt_sh))
                sw2_loc = Point2D(x_mm=round(float(proj_pt.x), 1), y_mm=round(float(proj_pt.y), 1))
                sw2_ang = best_vw.angle_deg
            else:
                b_loc, b_ang, _bed_edge = _snap_to_room_edge(room, bed_furn.centroid_mm)
                sw2_loc = b_loc
                sw2_ang = b_ang
        elif is_two_way_multi_entry and len(room_doors) >= 2:
            far_door = max(
                room_doors[1:],
                key=lambda d: math.hypot(d.hinge.x_mm - sw_pt.x_mm, d.hinge.y_mm - sw_pt.y_mm),
            )
            sw2_loc, sw2_ang = _place_room_switch(
                room,
                [far_door],
                valid_walls,
                room_wz,
                indoor_union=indoor_union,
                rpoly=rpoly,
                prepared_wz=prepared_wz,
                geom_cache=geom_cache,
            )
        elif valid_walls:
            if is_two_way_bedroom:
                # Prefer solid interior headboard wall over distant exterior window walls
                int_walls = [c for c in valid_walls if not c.is_exterior and c.line.length >= 900.0]
                pool = int_walls if int_walls else valid_walls
                bed_wall = max(pool, key=lambda c: c.line.length)
                bed_pt = bed_wall.line.interpolate(0.45, normalized=True)
                sw2_loc = Point2D(x_mm=round(float(bed_pt.x), 1), y_mm=round(float(bed_pt.y), 1))
                sw2_ang = bed_wall.angle_deg
            else:
                far_cand = max(
                    valid_walls,
                    key=lambda c: sw_pt_sh.distance(c.line.interpolate(0.5, normalized=True)),
                )
                far_pt = far_cand.line.interpolate(0.5, normalized=True)
                sw2_loc = Point2D(x_mm=round(float(far_pt.x), 1), y_mm=round(float(far_pt.y), 1))
                sw2_ang = far_cand.angle_deg
        else:
            sw2_loc = _offset_along_wall(sw_pt, sw_ang, 1200.0)
            sw2_ang = sw_ang
        devices.append(
            PlacedDevice(
                device_id=_next_dev("SW"),
                room_id=room.id,
                device_type=DeviceType.SWITCH,
                label=(
                    f"1G2W Bedside Switch ({room.raw_label})"
                    if is_two_way_bedroom
                    else f"1G2W Far-End Switch ({room.raw_label})"
                ),
                location_mm=sw2_loc,
                mounting_height_mm=750.0 if is_two_way_bedroom else 1200.0,
                wall_angle_deg=sw2_ang,
                ip_rating=sw_ip,
                switch_group="a",
                switch_type="1G2W",
                controlled_device_ids=room_lum_ids,
            )
        )
        if is_two_way_circulation and len(room_doors) >= 3 and len(valid_walls) >= 2:
            mid_cand = valid_walls[len(valid_walls) // 2]
            mid_pt = mid_cand.line.interpolate(0.5, normalized=True)
            devices.append(
                PlacedDevice(
                    device_id=_next_dev("SW"),
                    room_id=room.id,
                    device_type=DeviceType.SWITCH,
                    label=f"1G-INT 3-Way Intermediate Switch ({room.raw_label})",
                    location_mm=Point2D(
                        x_mm=round(float(mid_pt.x), 1), y_mm=round(float(mid_pt.y), 1)
                    ),
                    mounting_height_mm=1200.0,
                    wall_angle_deg=mid_cand.angle_deg,
                    ip_rating=sw_ip,
                    switch_group="a",
                    switch_type="1G-INT",
                    controlled_device_ids=room_lum_ids,
                )
            )
    else:
        use_dimmer = room.normalized_type == RoomType.LIVING_ROOM
        devices.append(
            PlacedDevice(
                device_id=_next_dev("DIM" if use_dimmer else "SW"),
                room_id=room.id,
                device_type=DeviceType.DIMMER_SWITCH if use_dimmer else DeviceType.SWITCH,
                label=(
                    f"1G-DIM LED Dimmer Switch ({room.raw_label})"
                    if use_dimmer
                    else f"1G1W Light Switch ({room.raw_label})"
                ),
                location_mm=sw_pt,
                mounting_height_mm=1200.0,
                wall_angle_deg=sw_ang,
                ip_rating=sw_ip,
                switch_group="a",
                switch_type="1G-DIM" if use_dimmer else "1G1W",
                controlled_device_ids=room_lum_ids,
            )
        )

    return bed_furn
