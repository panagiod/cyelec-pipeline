"""Valid-wall segment extraction, ceiling luminaire grid & uniformity fill planners."""

from __future__ import annotations

import math

import numpy as np
from shapely import contains_xy as shapely_contains_xy
from shapely import prepare as shapely_prepare
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from cyelec.models.building import (
    DoorOpening,
    Point2D,
    Room,
    WindowOpening,
)
from cyelec.models.spatial import PlacedDevice, RoomWetZones
from cyelec.solver.photometrics import (
    create_incremental_photometric_grid,
    luminaire_source_params,
)
from cyelec.spatial.placing.geom_cache import (
    DOOR_CLEARANCE_MM as DOOR_CLEARANCE_MM,
)
from cyelec.spatial.placing.geom_cache import (
    WINDOW_CLEARANCE_MM as WINDOW_CLEARANCE_MM,
)
from cyelec.spatial.placing.geom_cache import (
    PlacementGeomCache,
    ValidWallsCacheKey,
)
from cyelec.spatial.placing.geom_cache import (
    _door_forbidden_geometry as _door_forbidden_geometry,
)
from cyelec.spatial.placing.geom_cache import (
    _WallSegmentCandidate as _WallSegmentCandidate,
)
from cyelec.spatial.placing.geom_cache import (
    _window_forbidden_geometry as _window_forbidden_geometry,
)
from cyelec.spatial.placing.geom_cache import (
    safe_room_polygon as safe_room_polygon,
)

CORNER_CLEARANCE_MM = 220.0
MIN_SOCKET_SPACING_MM = 600.0


def _trim_ends(line: LineString, trim_mm: float) -> LineString | None:
    if line.length <= 2.0 * trim_mm + 50.0:
        return None
    p0 = line.interpolate(trim_mm)
    p1 = line.interpolate(line.length - trim_mm)
    return LineString([(p0.x, p0.y), (p1.x, p1.y)])


def _extract_linestrings(geom: BaseGeometry) -> list[LineString]:
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 50.0 else []
    if isinstance(geom, MultiLineString):
        return [ls for ls in geom.geoms if ls.length > 50.0]
    return []


def _too_close_to_any(
    cx: float,
    cy: float,
    coords: list[tuple[float, float]],
    min_spacing_mm: float,
    min_spacing_sq: float,
    eps: float,
) -> bool:
    """Exact squared-distance check with near-boundary ``math.hypot`` fallback."""
    if min_spacing_mm <= 0.0:
        return False
    for px, py in coords:
        dx = cx - px
        dy = cy - py
        d2 = dx * dx + dy * dy
        if d2 > min_spacing_sq + eps:
            continue
        if d2 < min_spacing_sq - eps or math.hypot(dx, dy) < min_spacing_mm:
            return True
    return False


def compute_valid_wall_segments(
    room: Room,
    *,
    doors: list[DoorOpening],
    windows: list[WindowOpening],
    wet_zone: RoomWetZones | None,
    building_outer_ring: BaseGeometry,
    exclude_wet_zones: bool = True,
    indoor_union: BaseGeometry | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> list[_WallSegmentCandidate]:
    """Compute valid interior wall segments for placing wall-mounted accessories in a room.

    For outdoor rooms (verandas, covered terraces, balconies), restricts mounting segments
    strictly to edges backed by the solid masonry house facade (``indoor_union``) so sockets
    and switches are never mounted in mid-air on open railings or terrace edges.
    """
    cache_key: ValidWallsCacheKey | None = None
    has_active_wz = bool(
        exclude_wet_zones and wet_zone is not None and wet_zone.socket_exclusion_polygons_mm
    )
    has_active_indoor = bool(
        room.is_outdoor and indoor_union is not None and not indoor_union.is_empty
    )
    if geom_cache is not None:
        cache_key = (
            id(room),
            tuple(id(d) for d in doors),
            tuple(id(w) for w in windows),
            id(wet_zone) if has_active_wz else None,
            id(building_outer_ring),
            id(indoor_union) if has_active_indoor else None,
        )
        cached = geom_cache.get_valid_walls(cache_key)
        if cached is not None:
            return list(cached)

    pts = room.polygon_mm
    if geom_cache is not None:
        forbidden_parts: list[BaseGeometry] = [geom_cache.door_forbidden_geom(d) for d in doors]
        forbidden_parts.extend(geom_cache.window_forbidden_geom(w) for w in windows)
    else:
        forbidden_parts = [_door_forbidden_geometry(d) for d in doors]
        forbidden_parts.extend(_window_forbidden_geometry(w) for w in windows)
    if has_active_wz and wet_zone is not None:
        for ring in wet_zone.socket_exclusion_polygons_mm:
            forbidden_parts.append(Polygon([(p.x_mm, p.y_mm) for p in ring]).buffer(20.0))
    for furn in room.furniture:
        if furn.furniture_type == "wardrobe" and len(furn.polygon_mm) >= 3:
            forbidden_parts.append(
                Polygon([(p.x_mm, p.y_mm) for p in furn.polygon_mm]).buffer(220.0)
            )

    forbidden = unary_union(forbidden_parts) if forbidden_parts else Polygon()
    facade_fence: BaseGeometry | None = None
    if has_active_indoor and indoor_union is not None:
        if geom_cache is not None and indoor_union is geom_cache.all_indoor_union:
            facade_fence = geom_cache.facade_fence_340
        else:
            facade_fence = indoor_union.buffer(340.0)

    use_outer_tree = geom_cache is not None and building_outer_ring is geom_cache.outer_ring
    candidates: list[_WallSegmentCandidate] = []
    fallback_outdoor: list[_WallSegmentCandidate] = []
    n = len(pts)
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        edge = LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)])
        trimmed = _trim_ends(edge, CORNER_CLEARANCE_MM)
        if trimmed is None:
            continue
        angle_deg = round(math.degrees(math.atan2(b.y_mm - a.y_mm, b.x_mm - a.x_mm)) % 360.0, 1)
        mid = trimmed.interpolate(0.5, normalized=True)
        is_ext = (
            geom_cache.is_near_outer_ring(mid, 60.0)
            if (use_outer_tree and geom_cache is not None)
            else float(building_outer_ring.distance(mid)) < 60.0
        )

        remaining = trimmed.difference(forbidden) if not forbidden.is_empty else trimmed
        for seg in _extract_linestrings(remaining):
            if seg.length < 250.0:
                continue
            if facade_fence is not None:
                backed = seg.intersection(facade_fence)
                backed_segs = [s for s in _extract_linestrings(backed) if s.length >= 250.0]
                if backed_segs:
                    for bseg in backed_segs:
                        candidates.append(
                            _WallSegmentCandidate(
                                line=bseg, angle_deg=angle_deg, is_exterior=True
                            )
                        )
                else:
                    fallback_outdoor.append(
                        _WallSegmentCandidate(line=seg, angle_deg=angle_deg, is_exterior=is_ext)
                    )
            else:
                candidates.append(
                    _WallSegmentCandidate(line=seg, angle_deg=angle_deg, is_exterior=is_ext)
                )

    result = candidates if candidates else fallback_outdoor
    if geom_cache is not None and cache_key is not None:
        keepalive: tuple[object, ...] = (
            room,
            tuple(doors),
            tuple(windows),
            wet_zone if has_active_wz else None,
            building_outer_ring,
            indoor_union if has_active_indoor else None,
        )
        geom_cache.put_valid_walls(cache_key, keepalive, tuple(result))
    return result


def _place_points_along_candidates(
    candidates: list[_WallSegmentCandidate],
    count: int,
    *,
    min_spacing_mm: float = MIN_SOCKET_SPACING_MM,
) -> list[tuple[Point2D, float]]:
    """Deterministically distribute up to `count` points evenly across valid wall segments."""
    if count <= 0 or not candidates:
        return []

    total_len = sum(c.line.length for c in candidates)
    if total_len < 200.0:
        return []

    # Allocate slots proportionally by segment length while enforcing min spacing
    ordered = sorted(candidates, key=lambda c: c.line.length, reverse=True)
    max_per_seg = [max(1, int(c.line.length // min_spacing_mm)) for c in ordered]
    alloc = [0] * len(ordered)
    remaining = min(count, sum(max_per_seg))

    # Round-robin proportional allocation favoring longer walls first
    while remaining > 0:
        progressed = False
        for i in range(len(ordered)):
            if remaining <= 0:
                break
            if alloc[i] < max_per_seg[i]:
                alloc[i] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break

    placed: list[tuple[Point2D, float]] = []
    for seg_cand, k in zip(ordered, alloc, strict=False):
        if k <= 0:
            continue
        for j in range(k):
            frac = (j + 1) / (k + 1)
            pt = seg_cand.line.interpolate(frac, normalized=True)
            placed.append(
                (
                    Point2D(x_mm=round(float(pt.x), 1), y_mm=round(float(pt.y), 1)),
                    seg_cand.angle_deg,
                )
            )
    return placed


def _place_ceiling_luminaires(
    room: Room,
    count: int,
    *,
    rpoly: Polygon | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> list[Point2D]:
    """Place ceiling luminaires on a balanced interior grid strictly inside the room polygon."""
    if rpoly is not None:
        poly = rpoly
    elif geom_cache is not None:
        poly = geom_cache.room_polygon(room)
    else:
        poly = safe_room_polygon(room.polygon_mm)
    if count <= 1:
        c = poly.representative_point()
        return [Point2D(x_mm=round(float(c.x), 1), y_mm=round(float(c.y), 1))]

    minx, miny, maxx, maxy = poly.bounds
    w = max(maxx - minx, 1.0)
    h = max(maxy - miny, 1.0)
    if count <= 3:
        cols = count if w >= h else 1
        rows = 1 if w >= h else count
    else:
        aspect = w / h
        cols = max(2, min(count, round(math.sqrt(count * aspect))))
        rows = math.ceil(count / cols)
        while cols * rows < count:
            rows += 1

    shapely_prepare(poly)
    pts: list[Point2D] = []
    for r in range(rows):
        for c in range(cols):
            if len(pts) >= count:
                break
            px = minx + w * ((c + 1) / (cols + 1))
            py = miny + h * ((r + 1) / (rows + 1))
            if shapely_contains_xy(poly, px, py):
                pts.append(Point2D(x_mm=round(px, 1), y_mm=round(py, 1)))
    if not pts:
        rp = poly.representative_point()
        pts.append(Point2D(x_mm=round(float(rp.x), 1), y_mm=round(float(rp.y), 1)))
    return pts


def _plan_uniformity_fill_points(
    room: Room,
    ceiling_lums: list[PlacedDevice],
    *,
    max_extra: int,
    wall_inset_mm: float = 600.0,
    min_spacing_mm: float = 900.0,
    rpoly: Polygon | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> tuple[list[Point2D], float, float]:
    """Greedy closed-loop BS EN 12464-1 uniformity refinement (U0 = E_min / E_avg).

    Builds the room evaluation polygon, inset buffer, and 2D working-plane grid once, then
    incrementally superposes each added fill downlight at the darkest grid point (pulled >=
    ``wall_inset_mm`` off the walls and >= ``min_spacing_mm`` from every existing fixture) until
    U0 meets the room target or ``max_extra`` is reached.

    Because every term of the grid model (direct + Sumpner inter-reflection) is linear in
    luminous flux, U0 is invariant to a uniform lumen rescale; fixing U0 geometrically here lets
    the caller rescale the lumen package afterwards to land E_avg on target without wasted watts.

    Returns ``(fill_points, u0_before, u0_after)``; ``fill_points`` is empty unless U0 improved.
    """
    if not ceiling_lums or max_extra <= 0 or room.area_m2 < 4.0:
        return [], 0.0, 0.0

    if rpoly is not None:
        poly = rpoly
    elif geom_cache is not None:
        poly = geom_cache.room_polygon(room)
    else:
        poly = safe_room_polygon(room.polygon_mm)

    inner: BaseGeometry = poly.buffer(-wall_inset_mm)
    if inner.is_empty or inner.area < 0.15 * poly.area:
        inner = poly.buffer(-min(300.0, wall_inset_mm))
    if inner.is_empty:
        inner = poly
    shapely_prepare(poly)
    shapely_prepare(inner)

    photo_poly = geom_cache.raw_valid_room_polygon(room) if geom_cache is not None else None
    state = create_incremental_photometric_grid(
        room,
        ceiling_lums,
        grid_step_mm=250.0,
        room_poly=photo_poly,
    )
    e_total, _avg, _min, _max, u0, u0_ok, _e_ind = state.snapshot_stats()
    u0_before = u0
    if u0_ok or state.grid_points == 0:
        return [], u0_before, u0_before

    tmpl_phi_m, tmpl_h_m, tmpl_n_exp = luminaire_source_params(
        room, ceiling_lums[0], state.working_plane_m, state.maintenance_factor
    )
    trial_coords: list[tuple[float, float]] = [
        (d.location_mm.x_mm, d.location_mm.y_mm) for d in ceiling_lums
    ]
    min_spacing_sq = min_spacing_mm * min_spacing_mm
    spacing_eps = max(1e-6, 1e-9 * min_spacing_sq) if math.isfinite(min_spacing_sq) else 1e-6
    px_arr = state.px
    py_arr = state.py
    fills: list[Point2D] = []

    for _ in range(max_extra):
        if u0_ok or state.grid_points == 0:
            break
        # Stable sort preserves lowest grid-index tie-breaking on symmetric rooms
        order = np.argsort(e_total, kind="stable")[:80]
        placed = False
        for k_np in order:
            k = int(k_np)
            cx = float(px_arr[k])
            cy = float(py_arr[k])
            if not shapely_contains_xy(inner, cx, cy):
                snapped = nearest_points(inner, Point(cx, cy))[0]
                cx, cy = float(snapped.x), float(snapped.y)
            if not shapely_contains_xy(poly, cx, cy):
                continue
            if _too_close_to_any(cx, cy, trial_coords, min_spacing_mm, min_spacing_sq, spacing_eps):
                continue
            new_pt = Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1))
            trial_coords.append((new_pt.x_mm, new_pt.y_mm))
            fills.append(new_pt)
            state.add_point_source(
                new_pt.x_mm,
                new_pt.y_mm,
                phi_m=tmpl_phi_m,
                h_m=tmpl_h_m,
                beam_exponent_n=tmpl_n_exp,
            )
            placed = True
            break
        if not placed:
            break
        e_total, _avg, _min, _max, u0, u0_ok, _e_ind = state.snapshot_stats()

    if not fills or u0 <= u0_before + 1e-6:
        return [], u0_before, u0_before
    return fills, u0_before, u0


def _snap_to_room_edge(
    room: Room,
    target: Point2D,
    *,
    inset_margin_mm: float = 200.0,
) -> tuple[Point2D, float, LineString]:
    """Project a point onto the closest room polygon edge and return (point, edge_angle, edge)."""
    pts = room.polygon_mm
    n = len(pts)
    tp = Point(target.x_mm, target.y_mm)
    best_dist = float("inf")
    best_edge = LineString([(pts[0].x_mm, pts[0].y_mm), (pts[1 % n].x_mm, pts[1 % n].y_mm)])
    best_ang = 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        edge = LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)])
        if edge.length < 50.0:
            continue
        d = float(edge.distance(tp))
        if d < best_dist:
            best_dist = d
            best_edge = edge
            best_ang = round(math.degrees(math.atan2(b.y_mm - a.y_mm, b.x_mm - a.x_mm)) % 360.0, 1)
    proj_d = float(best_edge.project(tp))
    lo_d = min(inset_margin_mm, best_edge.length * 0.45)
    hi_d = max(best_edge.length - inset_margin_mm, best_edge.length * 0.55)
    clamped_d = min(max(proj_d, lo_d), hi_d)
    snapped = best_edge.interpolate(clamped_d)
    pt = Point2D(x_mm=round(float(snapped.x), 1), y_mm=round(float(snapped.y), 1))
    return pt, best_ang, best_edge


def _has_separated_doors(room_doors: list[DoorOpening], min_sep_mm: float = 1800.0) -> bool:
    """Return True when a room has >= 2 doorways separated by at least min_sep_mm."""
    for i, d1 in enumerate(room_doors):
        for d2 in room_doors[i + 1 :]:
            dist_mm = math.hypot(d1.hinge.x_mm - d2.hinge.x_mm, d1.hinge.y_mm - d2.hinge.y_mm)
            if dist_mm >= min_sep_mm:
                return True
    return False


def _offset_along_wall(pt: Point2D, angle_deg: float, delta_mm: float) -> Point2D:
    rad = math.radians(angle_deg)
    return Point2D(
        x_mm=round(pt.x_mm + delta_mm * math.cos(rad), 1),
        y_mm=round(pt.y_mm + delta_mm * math.sin(rad), 1),
    )
