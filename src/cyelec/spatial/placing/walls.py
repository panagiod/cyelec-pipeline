"""Valid-wall segment extraction, ceiling luminaire grid & uniformity fill planners."""

from __future__ import annotations

import math
from dataclasses import dataclass

from shapely import make_valid
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from cyelec.models.building import (
    DoorOpening,
    Point2D,
    Room,
    WindowOpening,
)
from cyelec.models.spatial import PlacedDevice, RoomWetZones
from cyelec.solver.photometrics import evaluate_room_photometrics_2d

CORNER_CLEARANCE_MM = 220.0
DOOR_CLEARANCE_MM = 220.0
WINDOW_CLEARANCE_MM = 150.0
MIN_SOCKET_SPACING_MM = 600.0


def safe_room_polygon(pts: list[Point2D]) -> Polygon:
    """Build a topologically valid Shapely Polygon from room vertices (prevents GEOS crashes)."""
    poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
    if poly.is_valid and not poly.is_empty:
        return poly
    repaired = make_valid(poly)
    if isinstance(repaired, Polygon) and repaired.is_valid and not repaired.is_empty:
        return repaired
    if isinstance(repaired, MultiPolygon):
        parts = [g for g in repaired.geoms if isinstance(g, Polygon) and g.area > 0.0]
        if parts:
            return max(parts, key=lambda g: g.area)
    if hasattr(repaired, "geoms"):
        parts = [g for g in repaired.geoms if isinstance(g, Polygon) and g.area > 0.0]
        if parts:
            return max(parts, key=lambda g: g.area)
    buf = poly.buffer(0.0)
    if isinstance(buf, Polygon) and not buf.is_empty:
        return buf
    if isinstance(buf, MultiPolygon):
        parts = [g for g in buf.geoms if isinstance(g, Polygon) and g.area > 0.0]
        if parts:
            return max(parts, key=lambda g: g.area)
    return poly.convex_hull if isinstance(poly.convex_hull, Polygon) else poly


@dataclass(frozen=True)
class _WallSegmentCandidate:
    line: LineString
    angle_deg: float
    is_exterior: bool


def _door_forbidden_geometry(door: DoorOpening) -> BaseGeometry:
    """Build conservative 2D sweep polygon covering the door opening and 90-degree leaf arc."""
    hx, hy = door.hinge.x_mm, door.hinge.y_mm
    r = door.width_mm
    start = door.angle_deg
    sweep = 90.0 if door.swing_dir == "ccw" else -90.0
    arc_pts: list[tuple[float, float]] = [(hx, hy)]
    for step in range(13):
        ang = math.radians(start + sweep * (step / 12.0))
        arc_pts.append((hx + r * math.cos(ang), hy + r * math.sin(ang)))
    arc_pts.append((hx, hy))
    sector = Polygon(arc_pts)
    # Also cover frame clearance at hinge and latch jamb along the wall
    jamb_rad = math.radians(start)
    latch_pt = (hx + r * math.cos(jamb_rad), hy + r * math.sin(jamb_rad))
    frame_line = LineString([(hx, hy), latch_pt]).buffer(DOOR_CLEARANCE_MM)
    return unary_union([sector.buffer(60.0), frame_line])


def _window_forbidden_geometry(win: WindowOpening) -> BaseGeometry:
    return LineString([(win.start.x_mm, win.start.y_mm), (win.end.x_mm, win.end.y_mm)]).buffer(
        WINDOW_CLEARANCE_MM
    )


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


def compute_valid_wall_segments(
    room: Room,
    *,
    doors: list[DoorOpening],
    windows: list[WindowOpening],
    wet_zone: RoomWetZones | None,
    building_outer_ring: BaseGeometry,
    exclude_wet_zones: bool = True,
    indoor_union: BaseGeometry | None = None,
) -> list[_WallSegmentCandidate]:
    """Compute valid interior wall segments for placing wall-mounted accessories in a room.

    For outdoor rooms (verandas, covered terraces, balconies), restricts mounting segments
    strictly to edges backed by the solid masonry house facade (``indoor_union``) so sockets
    and switches are never mounted in mid-air on open railings or terrace edges.
    """
    pts = room.polygon_mm
    forbidden_parts: list[BaseGeometry] = [_door_forbidden_geometry(d) for d in doors]
    forbidden_parts.extend(_window_forbidden_geometry(w) for w in windows)
    if exclude_wet_zones and wet_zone is not None:
        for ring in wet_zone.socket_exclusion_polygons_mm:
            forbidden_parts.append(Polygon([(p.x_mm, p.y_mm) for p in ring]).buffer(20.0))
    for furn in room.furniture:
        if furn.furniture_type == "wardrobe" and len(furn.polygon_mm) >= 3:
            forbidden_parts.append(
                Polygon([(p.x_mm, p.y_mm) for p in furn.polygon_mm]).buffer(220.0)
            )

    forbidden = unary_union(forbidden_parts) if forbidden_parts else Polygon()
    facade_fence: BaseGeometry | None = None
    if room.is_outdoor and indoor_union is not None and not indoor_union.is_empty:
        facade_fence = indoor_union.buffer(340.0)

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
        is_ext = float(building_outer_ring.distance(mid)) < 60.0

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

    return candidates if candidates else fallback_outdoor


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


def _place_ceiling_luminaires(room: Room, count: int) -> list[Point2D]:
    """Place ceiling luminaires on a balanced interior grid strictly inside the room polygon."""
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

    pts: list[Point2D] = []
    for r in range(rows):
        for c in range(cols):
            if len(pts) >= count:
                break
            px = minx + w * ((c + 1) / (cols + 1))
            py = miny + h * ((r + 1) / (rows + 1))
            if poly.contains(Point(px, py)):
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
) -> tuple[list[Point2D], float, float]:
    """Greedy closed-loop BS EN 12464-1 uniformity refinement (U0 = E_min / E_avg).

    Repeatedly evaluates the true 2D working-plane grid and drops one fill downlight at the
    darkest grid point (pulled >= ``wall_inset_mm`` off the walls and >= ``min_spacing_mm`` from
    every existing fixture) until U0 meets the room target or ``max_extra`` is reached.

    Because every term of the grid model (direct + Sumpner inter-reflection) is linear in
    luminous flux, U0 is invariant to a uniform lumen rescale; fixing U0 geometrically here lets
    the caller rescale the lumen package afterwards to land E_avg on target without wasted watts.

    Returns ``(fill_points, u0_before, u0_after)``; ``fill_points`` is empty unless U0 improved.
    """

    if not ceiling_lums or max_extra <= 0 or room.area_m2 < 4.0:
        return [], 0.0, 0.0

    poly = safe_room_polygon(room.polygon_mm)
    inner: BaseGeometry = poly.buffer(-wall_inset_mm)
    if inner.is_empty or inner.area < 0.15 * poly.area:
        inner = poly.buffer(-min(300.0, wall_inset_mm))
    if inner.is_empty:
        inner = poly

    base = evaluate_room_photometrics_2d(room, ceiling_lums, grid_step_mm=250.0)
    u0_before = base.uniformity_u0
    if base.u0_compliant or base.grid_points == 0:
        return [], u0_before, u0_before

    template = ceiling_lums[0]
    trial = list(ceiling_lums)
    fills: list[Point2D] = []
    res = base
    for _ in range(max_extra):
        if res.u0_compliant or res.grid_points == 0:
            break
        order = sorted(range(len(res.lux_values)), key=lambda k: res.lux_values[k])
        placed = False
        for k in order[:80]:
            cand = Point(res.xs_mm[k], res.ys_mm[k])
            if not inner.contains(cand):
                cand = nearest_points(inner, cand)[0]
            if not poly.contains(cand):
                continue
            if any(
                math.hypot(cand.x - d.location_mm.x_mm, cand.y - d.location_mm.y_mm)
                < min_spacing_mm
                for d in trial
            ):
                continue
            new_pt = Point2D(x_mm=round(float(cand.x), 1), y_mm=round(float(cand.y), 1))
            trial.append(
                template.model_copy(
                    update={"device_id": f"_u0fill{len(fills)}", "location_mm": new_pt}
                )
            )
            fills.append(new_pt)
            placed = True
            break
        if not placed:
            break
        res = evaluate_room_photometrics_2d(room, trial, grid_step_mm=250.0)

    if not fills or res.uniformity_u0 <= u0_before + 1e-6:
        return [], u0_before, u0_before
    return fills, u0_before, res.uniformity_u0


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
