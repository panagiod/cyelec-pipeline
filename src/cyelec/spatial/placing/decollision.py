"""Wall-priority device decollision and switch-leg connectivity builder."""

from __future__ import annotations

import bisect
import math

from shapely import contains_xy as shapely_contains_xy
from shapely import intersects_xy as shapely_intersects_xy
from shapely import prepare as shapely_prepare
from shapely.geometry import LinearRing, LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from cyelec.models.building import (
    BuildingModel,
    Point2D,
    Room,
)
from cyelec.models.spatial import DeviceType, PlacedDevice, RoomWetZones, SwitchLeg
from cyelec.spatial.placing.geom_cache import (
    PlacementGeomCache,
    _door_forbidden_geometry,
    _window_forbidden_geometry,
    safe_room_polygon,
)
from cyelec.spatial.wet_zones import PreparedWetZone, prepare_wet_zone

_HASH_CELL_MM = 500.0
_DEFAULT_WALL_SEP_MM = 290.0
_DEFAULT_WALL_SEP_SQ = 84_100.0
_WALL_WINDOW_BUFFER_MM = 120.0  # Pass B intentionally uses 120 mm (NOT walls.py's 150 mm)
_EXTERIOR_SEP_MM = 340.0
_EXTERIOR_SEP_SQ = 115_600.0
_PENDANT_SEP_MM = 150.0
_PENDANT_SEP_SQ = 22_500.0
_MIN_WALL_EDGE_MM = 20.0
_MIN_WALL_EDGE_SQ = 400.0
_DIST_BOUNDARY_EPS = 1e-6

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

_PAIR_MIN_SEP: dict[tuple[DeviceType, DeviceType], float] = {
    (DeviceType.TELECOM_CABINET, DeviceType.ALARM_PANEL): 420.0,
    (DeviceType.ALARM_PANEL, DeviceType.TELECOM_CABINET): 420.0,
    (DeviceType.DATA_RJ45, DeviceType.TV_OUTLET): 220.0,
    (DeviceType.TV_OUTLET, DeviceType.DATA_RJ45): 220.0,
    (DeviceType.TELECOM_CABINET, DeviceType.TV_ANTENNA_RISER): 220.0,
    (DeviceType.TV_ANTENNA_RISER, DeviceType.TELECOM_CABINET): 220.0,
    (DeviceType.COOKER_OUTLET, DeviceType.COOKER_CONTROL_UNIT): 220.0,
    (DeviceType.COOKER_CONTROL_UNIT, DeviceType.COOKER_OUTLET): 220.0,
    (DeviceType.WATER_HEATER_ISOLATOR, DeviceType.WATER_HEATER_DP_SWITCH): 220.0,
    (DeviceType.WATER_HEATER_DP_SWITCH, DeviceType.WATER_HEATER_ISOLATOR): 220.0,
    (DeviceType.SWITCH, DeviceType.FAN_ISOLATOR_3P): 220.0,
    (DeviceType.FAN_ISOLATOR_3P, DeviceType.SWITCH): 220.0,
}

_PAIR_MIN_SEP_SQ: dict[tuple[DeviceType, DeviceType], float] = {
    pair: sep * sep for pair, sep in _PAIR_MIN_SEP.items()
}

_CEILING_RING_DELTAS: tuple[tuple[float, float], ...] = tuple(
    (rad * math.cos(math.radians(deg)), rad * math.sin(math.radians(deg)))
    for rad in (400.0, 560.0, 740.0, 950.0, 1200.0)
    for deg in range(0, 360, 30)
)

_WALL_DECOLLISION_OFFSETS: tuple[float, ...] = (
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

_EXTERIOR_SHIFTS: tuple[tuple[float, float], ...] = (
    (460.0, 0.0),
    (-460.0, 0.0),
    (0.0, -460.0),
    (0.0, 460.0),
    (680.0, -320.0),
    (-680.0, -320.0),
)

_INWARD_WALL_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SOCKET_TWIN,
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.MIRROR_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.FAN_ISOLATOR_3P,
    }
)

def _dist_lt(dx: float, dy: float, sep: float, sep_sq: float) -> bool:
    """Bit-exact ``math.hypot(dx, dy) < sep`` using squared distance + near-boundary guard."""
    d2 = dx * dx + dy * dy
    if d2 > sep_sq + _DIST_BOUNDARY_EPS:
        return False
    if d2 < sep_sq - _DIST_BOUNDARY_EPS:
        return True
    return math.hypot(dx, dy) < sep


def _dist_ge(dx: float, dy: float, sep: float, sep_sq: float) -> bool:
    """Bit-exact ``math.hypot(dx, dy) >= sep`` (returns False on NaN, matching IEEE-754)."""
    d2 = dx * dx + dy * dy
    if d2 > sep_sq + _DIST_BOUNDARY_EPS:
        return True
    if d2 < sep_sq - _DIST_BOUNDARY_EPS:
        return False
    return math.hypot(dx, dy) >= sep


def _point_to_segment_sq(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    """Return squared Euclidean distance from ``(px, py)`` to segment ``[(ax, ay), (bx, by)]``."""
    vx = bx - ax
    vy = by - ay
    rx = px - ax
    ry = py - ay
    len_sq = vx * vx + vy * vy
    if len_sq == 0.0:
        return rx * rx + ry * ry
    t = (rx * vx + ry * vy) / len_sq
    if t <= 0.0:
        dx = rx
        dy = ry
    elif t >= 1.0:
        dx = px - bx
        dy = py - by
    else:
        dx = rx - t * vx
        dy = ry - t * vy
    return dx * dx + dy * dy


def _bbox_dist_sq(
    px: float,
    py: float,
    minx: float,
    miny: float,
    maxx: float,
    maxy: float,
) -> float:
    """Return squared Euclidean distance from ``(px, py)`` to axis-aligned bounding box."""
    dx = minx - px if px < minx else (px - maxx if px > maxx else 0.0)
    dy = miny - py if py < miny else (py - maxy if py > maxy else 0.0)
    return dx * dx + dy * dy


_DT_TO_TAG: dict[DeviceType, int] = {dt: i + 1 for i, dt in enumerate(DeviceType)}
_PAIR_SEPS_BY_TAG: dict[int, list[tuple[int, float, float]]] = {}
for (_dt_a, _dt_b), _sep_mm in _PAIR_MIN_SEP.items():
    _PAIR_SEPS_BY_TAG.setdefault(_DT_TO_TAG[_dt_a], []).append(
        (_DT_TO_TAG[_dt_b], _sep_mm, _sep_mm * _sep_mm)
    )
_MAX_WALL_PAIR_SEP_MM = max((*_PAIR_MIN_SEP.values(), _DEFAULT_WALL_SEP_MM))


class _PointHashGrid2D[T]:
    """500 mm 2D uniform spatial hash grid with non-finite overflow & exact fallback."""

    __slots__ = ("_all", "_cell_mm", "_cells", "_overflow", "_rust")

    def __init__(self, cell_mm: float = _HASH_CELL_MM) -> None:
        from cyelec.rust_accel import get_geom

        self._cell_mm = cell_mm
        rust_geom = get_geom()
        self._rust = rust_geom.PointHashGrid2D(cell_mm) if rust_geom is not None else None
        self._cells: dict[tuple[int, int], list[tuple[float, float, T]]] = {}
        self._overflow: list[tuple[float, float, T]] = []
        self._all: list[tuple[float, float, T]] = []

    def __bool__(self) -> bool:
        if self._rust is not None:
            return bool(self._rust)
        return bool(self._all)

    def insert(self, x: float, y: float, payload: T) -> None:
        if self._rust is not None:
            tag = _DT_TO_TAG[payload] if isinstance(payload, DeviceType) else 0
            self._rust.insert(x, y, tag)
        item = (x, y, payload)
        self._all.append(item)
        if math.isfinite(x) and math.isfinite(y):
            key = (math.floor(x / self._cell_mm), math.floor(y / self._cell_mm))
            bucket = self._cells.get(key)
            if bucket is None:
                self._cells[key] = [item]
            else:
                bucket.append(item)
        else:
            self._overflow.append(item)

    def has_within_fixed(self, x: float, y: float, sep: float, sep_sq: float) -> bool:
        """Return True iff any inserted point satisfies ``math.hypot(x - ax, y - ay) < sep``."""
        if self._rust is not None:
            return bool(self._rust.has_within_fixed(x, y, sep, sep_sq))
        if not self._all:
            return False
        if not (math.isfinite(x) and math.isfinite(y)):
            return any(math.hypot(x - ax, y - ay) < sep for ax, ay, _ in self._all)
        gx = math.floor(x / self._cell_mm)
        gy = math.floor(y / self._cell_mm)
        cells = self._cells
        for cx in (gx - 1, gx, gx + 1):
            for cy in (gy - 1, gy, gy + 1):
                bucket = cells.get((cx, cy))
                if bucket is None:
                    continue
                for ax, ay, _ in bucket:
                    if _dist_lt(x - ax, y - ay, sep, sep_sq):
                        return True
        return any(math.hypot(x - ax, y - ay) < sep for ax, ay, _ in self._overflow)

    def all_ge_fixed(self, x: float, y: float, sep: float, sep_sq: float) -> bool:
        """Return True iff every inserted point satisfies ``math.hypot(x - ax, y - ay) >= sep``."""
        if self._rust is not None:
            return bool(self._rust.all_ge_fixed(x, y, sep, sep_sq))
        if not self._all:
            return True
        if not (math.isfinite(x) and math.isfinite(y)):
            return all(math.hypot(x - ax, y - ay) >= sep for ax, ay, _ in self._all)
        for ax, ay, _ in self._overflow:
            if not (math.hypot(x - ax, y - ay) >= sep):
                return False
        gx = math.floor(x / self._cell_mm)
        gy = math.floor(y / self._cell_mm)
        cells = self._cells
        for cx in (gx - 1, gx, gx + 1):
            for cy in (gy - 1, gy, gy + 1):
                bucket = cells.get((cx, cy))
                if bucket is None:
                    continue
                for ax, ay, _ in bucket:
                    if not _dist_ge(x - ax, y - ay, sep, sep_sq):
                        return False
        return True

    def min_dist_exact(self, x: float, y: float) -> float:
        """Exact ``min(math.hypot(x - ax, y - ay))`` with full-list fallback beyond ``cell_mm``."""
        if self._rust is not None:
            if not self._rust:
                return 9999.0
            return float(self._rust.min_dist_exact(x, y))
        if not self._all:
            return 9999.0
        if self._overflow or not (math.isfinite(x) and math.isfinite(y)):
            return min(math.hypot(x - ax, y - ay) for ax, ay, _ in self._all)
        gx = math.floor(x / self._cell_mm)
        gy = math.floor(y / self._cell_mm)
        cells = self._cells
        best_d = float("inf")
        for cx in (gx - 1, gx, gx + 1):
            for cy in (gy - 1, gy, gy + 1):
                bucket = cells.get((cx, cy))
                if bucket is None:
                    continue
                for ax, ay, _ in bucket:
                    d = math.hypot(x - ax, y - ay)
                    if d < best_d:
                        best_d = d
        if best_d <= self._cell_mm:
            return best_d
        return min(math.hypot(x - ax, y - ay) for ax, ay, _ in self._all)


def _wall_grid_violates(
    grid: _PointHashGrid2D[DeviceType],
    x: float,
    y: float,
    dt: DeviceType,
) -> bool:
    """Return True if ``(x, y, dt)`` violates pairwise wall minimum separation in ``grid``."""
    if not grid:
        return False
    if grid._rust is not None:
        tag = _DT_TO_TAG[dt]
        return bool(
            grid._rust.has_within_tagged(
                x,
                y,
                tag,
                _DEFAULT_WALL_SEP_MM,
                _DEFAULT_WALL_SEP_SQ,
                _MAX_WALL_PAIR_SEP_MM,
                _PAIR_SEPS_BY_TAG.get(tag, []),
            )
        )
    if not (math.isfinite(x) and math.isfinite(y)):
        return any(
            math.hypot(x - ax, y - ay) < _PAIR_MIN_SEP.get((dt, at), _DEFAULT_WALL_SEP_MM)
            for ax, ay, at in grid._all
        )
    gx = math.floor(x / grid._cell_mm)
    gy = math.floor(y / grid._cell_mm)
    cells = grid._cells
    for cx in (gx - 1, gx, gx + 1):
        for cy in (gy - 1, gy, gy + 1):
            bucket = cells.get((cx, cy))
            if bucket is None:
                continue
            for ax, ay, at in bucket:
                pair = (dt, at)
                sep_sq = _PAIR_MIN_SEP_SQ.get(pair, _DEFAULT_WALL_SEP_SQ)
                dx = x - ax
                dy = y - ay
                d2 = dx * dx + dy * dy
                if d2 > sep_sq + _DIST_BOUNDARY_EPS:
                    continue
                if d2 < sep_sq - _DIST_BOUNDARY_EPS:
                    return True
                if math.hypot(dx, dy) < _PAIR_MIN_SEP.get(pair, _DEFAULT_WALL_SEP_MM):
                    return True
    for ax, ay, at in grid._overflow:
        if math.hypot(x - ax, y - ay) < _PAIR_MIN_SEP.get((dt, at), _DEFAULT_WALL_SEP_MM):
            return True
    return False


class _ExteriorRingHelper:
    """Analytical ``LinearRing.project`` / ``interpolate`` helper avoiding per-offset GEOS calls."""

    __slots__ = (
        "_cum_ends",
        "_exterior",
        "_first_xy",
        "_has_nonfinite_len_sq",
        "_segs",
        "perim",
    )

    def __init__(self, poly: Polygon) -> None:
        if poly.is_empty or poly.exterior.is_empty:
            self._exterior: LinearRing | None = None
            self._segs: tuple[
                tuple[float, float, float, float, float, float, float, float, float], ...
            ] = ()
            self._cum_ends: list[float] = []
            self._first_xy = (0.0, 0.0)
            self._has_nonfinite_len_sq = False
            self.perim = 0.0
            return
        ext = poly.exterior
        coords = list(ext.coords)
        if not coords:
            self._exterior = None
            self._segs = ()
            self._cum_ends = []
            self._first_xy = (0.0, 0.0)
            self._has_nonfinite_len_sq = False
            self.perim = 0.0
            return
        self._exterior = ext
        self._first_xy = (float(coords[0][0]), float(coords[0][1]))
        segs: list[tuple[float, float, float, float, float, float, float, float, float]] = []
        cum_ends: list[float] = []
        cum = 0.0
        has_nonfinite_len_sq = False
        for i in range(len(coords) - 1):
            ax, ay = float(coords[i][0]), float(coords[i][1])
            bx, by = float(coords[i + 1][0]), float(coords[i + 1][1])
            vx = bx - ax
            vy = by - ay
            seg_len = math.hypot(vx, vy)
            if seg_len == 0.0:
                continue
            len_sq = vx * vx + vy * vy
            if not math.isfinite(len_sq):
                has_nonfinite_len_sq = True
            cum_start = cum
            cum += seg_len
            segs.append((ax, ay, bx, by, vx, vy, len_sq, seg_len, cum_start))
            cum_ends.append(cum)
        self._segs = tuple(segs)
        self._cum_ends = cum_ends
        self._has_nonfinite_len_sq = has_nonfinite_len_sq
        self.perim = cum

    def project(self, x: float, y: float) -> float:
        """Project ``(x, y)`` onto ring with GEOS fallback on near-ties and non-finite inputs."""
        ext = self._exterior
        if ext is None:
            return 0.0
        if (
            not (math.isfinite(x) and math.isfinite(y))
            or self._has_nonfinite_len_sq
            or not self._segs
        ):
            return float(ext.project(Point(x, y)))
        best_d2 = math.inf
        second_d2 = math.inf
        best_s = 0.0
        for ax, ay, bx, by, vx, vy, len_sq, seg_len, cum_start in self._segs:
            px = x - ax
            py = y - ay
            if len_sq == 0.0:
                dx = px
                dy = py
                cand_s = cum_start
            else:
                t = (px * vx + py * vy) / len_sq
                if not math.isfinite(t):
                    return float(ext.project(Point(x, y)))
                if t <= 0.0:
                    dx = px
                    dy = py
                    cand_s = cum_start
                elif t >= 1.0:
                    dx = x - bx
                    dy = y - by
                    cand_s = cum_start + seg_len
                else:
                    dx = px - t * vx
                    dy = py - t * vy
                    cand_s = cum_start + t * seg_len
            d2 = dx * dx + dy * dy
            if not math.isfinite(d2):
                return float(ext.project(Point(x, y)))
            if d2 < best_d2:
                second_d2 = best_d2
                best_d2 = d2
                best_s = cand_s
            elif d2 < second_d2:
                second_d2 = d2
        if math.isfinite(second_d2) and second_d2 - best_d2 <= 1e-9 * max(1.0, best_d2):
            return float(ext.project(Point(x, y)))
        return best_s

    def interpolate(self, dist: float) -> tuple[float, float]:
        """Interpolate wrapped arc-length ``dist % perim`` guarding IEEE-754 wrap == perim."""
        if not self._segs or self.perim <= 0.0:
            return self._first_xy
        s = dist % self.perim
        if s <= 0.0 or s >= self.perim:
            return self._first_xy
        idx = bisect.bisect_right(self._cum_ends, s)
        if idx >= len(self._segs):
            idx = len(self._segs) - 1
        ax, ay, _bx, _by, vx, vy, _len_sq, seg_len, cum_start = self._segs[idx]
        frac = (s - cum_start) / seg_len
        return ax + frac * vx, ay + frac * vy


class _RawRoomAngleGeom:
    """Per-call cached RAW ``Polygon(room.polygon_mm)``, vertex-mean centroid & >=20 mm edges."""

    __slots__ = ("bbox", "cen_x", "cen_y", "edges", "is_empty", "is_valid", "poly", "poly_xy")

    def __init__(self, room: Room) -> None:
        pts = room.polygon_mm
        n = len(pts)
        cen = room.centroid_mm()
        self.cen_x = cen.x_mm
        self.cen_y = cen.y_mm
        if n >= 3:
            poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
            is_valid = bool(poly.is_valid)
            is_empty = bool(poly.is_empty)
            if is_valid and not is_empty:
                shapely_prepare(poly)
            raw_b = poly.bounds if not is_empty else (0.0, 0.0, 0.0, 0.0)
            self.poly: Polygon | None = poly
            self.is_valid = is_valid
            self.is_empty = is_empty
            self.bbox: tuple[float, float, float, float] = (
                float(raw_b[0]),
                float(raw_b[1]),
                float(raw_b[2]),
                float(raw_b[3]),
            )
            self.poly_xy: list[float] = (
                [c for p in pts for c in (p.x_mm, p.y_mm)] if (is_valid and not is_empty) else []
            )
        else:
            self.poly = None
            self.is_valid = False
            self.is_empty = True
            self.bbox = (0.0, 0.0, 0.0, 0.0)
            self.poly_xy = []

        edges: list[tuple[float, float, float, float]] = []
        if n >= 2:
            for i in range(n):
                a, b = pts[i], pts[(i + 1) % n]
                if _dist_lt(
                    b.x_mm - a.x_mm, b.y_mm - a.y_mm, _MIN_WALL_EDGE_MM, _MIN_WALL_EDGE_SQ
                ):
                    continue
                edges.append((a.x_mm, a.y_mm, b.x_mm, b.y_mm))
        self.edges: tuple[tuple[float, float, float, float], ...] = tuple(edges)


def _get_raw_angle_geom(
    room: Room,
    cache: dict[int, _RawRoomAngleGeom],
) -> _RawRoomAngleGeom:
    rid = id(room)
    cached = cache.get(rid)
    if cached is None:
        cached = _RawRoomAngleGeom(room)
        cache[rid] = cached
    return cached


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


def _orient_edge_inward(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    poly: Polygon | None,
    ref_x: float,
    ref_y: float,
    *,
    face_inward: bool = True,
    poly_valid_nonempty: bool | None = None,
    poly_xy: list[float] | None = None,
) -> float:
    """Return tangent angle (deg in [0, 360)) whose left normal (-sin, cos) faces room interior."""
    from cyelec.rust_accel import get_geom

    rust_geom = get_geom()
    if rust_geom is not None:
        can_probe = (
            poly_valid_nonempty
            if poly_valid_nonempty is not None
            else (poly is not None and poly.is_valid and not poly.is_empty)
        )
        flat_xy: list[float] = []
        if can_probe:
            if poly_xy is not None:
                flat_xy = poly_xy
            elif poly is not None:
                flat_xy = [c for x, y in poly.exterior.coords[:-1] for c in (float(x), float(y))]
        return float(
            rust_geom.orient_edge_inward(
                ax, ay, bx, by, flat_xy, ref_x, ref_y, face_inward
            )
        )

    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy)
    if length < 1e-3:
        return 0.0
    tx_u, ty_u = dx / length, dy / length
    # Left normal in Y-up architectural coords (matches DXF CYELEC_SOCKET_13A & SVG symbols)
    nx_l, ny_l = -ty_u, tx_u
    mx, my = (ax + bx) * 0.5, (ay + by) * 0.5
    ang = math.degrees(math.atan2(dy, dx)) % 360.0

    can_probe = (
        poly_valid_nonempty
        if poly_valid_nonempty is not None
        else (poly is not None and poly.is_valid and not poly.is_empty)
    )
    if can_probe and poly is not None:
        probe_d = min(120.0, max(25.0, length * 0.1))
        # Strict interior test matches poly.contains(Point) on narrow 120 mm corridors & notches
        in_left = bool(shapely_contains_xy(poly, mx + nx_l * probe_d, my + ny_l * probe_d))
        in_right = bool(shapely_contains_xy(poly, mx - nx_l * probe_d, my - ny_l * probe_d))
        if in_left != in_right:
            want_left = in_left if face_inward else in_right
            return round((ang if want_left else (ang + 180.0)) % 360.0, 1)

    # Fallback: dot product toward/away from room centroid (dot == 0.0 -> want_left=True in both)
    dot = (ref_x - mx) * nx_l + (ref_y - my) * ny_l
    want_left = dot >= 0.0 if face_inward else dot <= 0.0
    return round((ang if want_left else (ang + 180.0)) % 360.0, 1)


def _edge_is_strictly_closer(
    x_mm: float,
    y_mm: float,
    edge: tuple[float, float, float, float],
    best_edge: tuple[float, float, float, float] | None,
    d2: float,
    best_d2: float,
    pt_box: list[Point],
) -> bool:
    """Compare segment distance analytically with GEOS tie-break on near-equidistant corners."""
    if best_edge is None:
        return d2 < best_d2
    tol = 1e-9 * max(1.0, best_d2)
    if d2 < best_d2 - tol:
        return True
    if d2 > best_d2 + tol:
        return False
    if not pt_box:
        pt_box.append(Point(x_mm, y_mm))
    pt = pt_box[0]
    d_cur = float(LineString([(edge[0], edge[1]), (edge[2], edge[3])]).distance(pt))
    d_prev = float(
        LineString([(best_edge[0], best_edge[1]), (best_edge[2], best_edge[3])]).distance(pt)
    )
    return d_cur < d_prev


def _local_wall_angle_from_geom(rg: _RawRoomAngleGeom, x_mm: float, y_mm: float) -> float:
    if not rg.edges:
        return 0.0
    best_d2 = float("inf")
    best_edge: tuple[float, float, float, float] | None = None
    pt_box: list[Point] = []
    for edge in rg.edges:
        ax, ay, bx, by = edge
        d2 = _point_to_segment_sq(x_mm, y_mm, ax, ay, bx, by)
        if _edge_is_strictly_closer(x_mm, y_mm, edge, best_edge, d2, best_d2, pt_box):
            best_d2 = d2
            best_edge = edge
    if best_edge is None:
        return 0.0
    return _orient_edge_inward(
        *best_edge,
        rg.poly,
        rg.cen_x,
        rg.cen_y,
        face_inward=True,
        poly_valid_nonempty=(rg.is_valid and not rg.is_empty),
        poly_xy=rg.poly_xy,
    )


def _local_wall_angle(
    room: Room,
    x_mm: float,
    y_mm: float,
    *,
    raw_cache: dict[int, _RawRoomAngleGeom] | None = None,
) -> float:
    if len(room.polygon_mm) < 2:
        return 0.0
    rg = _get_raw_angle_geom(room, raw_cache) if raw_cache is not None else _RawRoomAngleGeom(room)
    return _local_wall_angle_from_geom(rg, x_mm, y_mm)


def compute_smart_wall_angle_deg(
    building: BuildingModel,
    room: Room | None,
    x_mm: float,
    y_mm: float,
    *,
    floor_filter: str | None = None,
) -> float:
    """Auto-orient a placed/moved symbol perpendicular to its nearest wall facing into the room.

    Handles both CCW and CW room polygons, plus exterior devices placed outside all rooms
    (which are oriented facing outward away from the nearest facade wall).
    """
    from cyelec.rust_accel import get_geom

    rust_geom = get_geom()
    if rust_geom is not None:
        host_xy: list[float] | None = (
            [c for p in room.polygon_mm for c in (p.x_mm, p.y_mm)]
            if (room is not None and len(room.polygon_mm) >= 3)
            else None
        )
        cands = [
            r for r in building.rooms if floor_filter is None or r.floor == floor_filter
        ] or building.rooms
        rooms_xy: list[float] = []
        room_offsets: list[int] = [0]
        for r in cands:
            if len(r.polygon_mm) < 3:
                continue
            for p in r.polygon_mm:
                rooms_xy.append(p.x_mm)
                rooms_xy.append(p.y_mm)
            room_offsets.append(len(rooms_xy) // 2)
        return float(
            rust_geom.compute_smart_wall_angle_deg(x_mm, y_mm, host_xy, rooms_xy, room_offsets)
        )

    raw_cache: dict[int, _RawRoomAngleGeom] = {}
    pt_box: list[Point] = []
    if room is not None and len(room.polygon_mm) >= 3:
        hrg = _get_raw_angle_geom(room, raw_cache)
        if hrg.is_valid and not hrg.is_empty and hrg.poly is not None:
            minx, miny, maxx, maxy = hrg.bbox
            if minx <= x_mm <= maxx and miny <= y_mm <= maxy and shapely_intersects_xy(
                hrg.poly, x_mm, y_mm
            ):
                return _local_wall_angle_from_geom(hrg, x_mm, y_mm)
            # Full polygon distance includes < 20 mm micro-edges (e.g. 5x5 mm room)
            if _bbox_dist_sq(x_mm, y_mm, minx, miny, maxx, maxy) <= 180.0 * 180.0 + 1.0:
                pt_box.append(Point(x_mm, y_mm))
                if hrg.poly.distance(pt_box[0]) <= 180.0:
                    return _local_wall_angle_from_geom(hrg, x_mm, y_mm)

    candidates = [
        r for r in building.rooms if floor_filter is None or r.floor == floor_filter
    ] or building.rooms
    best_d2 = float("inf")
    best_rg: _RawRoomAngleGeom | None = None
    best_edge: tuple[float, float, float, float] | None = None

    for r in candidates:
        if len(r.polygon_mm) < 3:
            continue
        rg = _get_raw_angle_geom(r, raw_cache)
        minx, miny, maxx, maxy = rg.bbox
        if (
            rg.is_valid
            and not rg.is_empty
            and rg.poly is not None
            and minx <= x_mm <= maxx
            and miny <= y_mm <= maxy
            and shapely_intersects_xy(rg.poly, x_mm, y_mm)
        ):
            return _local_wall_angle_from_geom(rg, x_mm, y_mm)
        if not rg.edges:
            continue
        if (
            not rg.is_empty
            and math.isfinite(best_d2)
            and _bbox_dist_sq(x_mm, y_mm, minx, miny, maxx, maxy)
            > best_d2 + 1e-6 * max(1.0, best_d2)
        ):
            continue
        for edge in rg.edges:
            ax, ay, bx, by = edge
            d2 = _point_to_segment_sq(x_mm, y_mm, ax, ay, bx, by)
            if _edge_is_strictly_closer(x_mm, y_mm, edge, best_edge, d2, best_d2, pt_box):
                best_d2 = d2
                best_rg = rg
                best_edge = edge

    if best_edge is not None and best_rg is not None:
        if abs(best_d2 - 22_500.0) <= 1e-4:
            if not pt_box:
                pt_box.append(Point(x_mm, y_mm))
            best_d = float(
                LineString([(best_edge[0], best_edge[1]), (best_edge[2], best_edge[3])]).distance(
                    pt_box[0]
                )
            )
            face_inward = best_d <= 150.0
        else:
            face_inward = best_d2 <= 22_500.0
        # Exterior point strictly outside every room polygon faces outward away from the building
        return _orient_edge_inward(
            *best_edge,
            best_rg.poly,
            best_rg.cen_x,
            best_rg.cen_y,
            face_inward=face_inward,
            poly_valid_nonempty=(best_rg.is_valid and not best_rg.is_empty),
        )
    return 0.0


def _decollide_ceiling_devices(
    updated: list[PlacedDevice],
    rooms_by_id: dict[str, Room],
    rpoly_by_id: dict[str, Polygon],
    *,
    geom_cache: PlacementGeomCache | None = None,
) -> None:
    """Pass A: Separate exhaust fans, smoke/heat detectors & Wi-Fi APs from luminaires."""
    grids_by_floor: dict[str, _PointHashGrid2D[None]] = {}
    target_poly_cache: dict[str, tuple[BaseGeometry, tuple[float, float, float, float]]] = {}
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
            grid = grids_by_floor.get("")
            if grid is None:
                grid = _PointHashGrid2D()
                grids_by_floor[""] = grid
            grid.insert(dev.location_mm.x_mm, dev.location_mm.y_mm, None)
            continue
        flr = room.floor
        grid = grids_by_floor.get(flr)
        if grid is None:
            grid = _PointHashGrid2D()
            grids_by_floor[flr] = grid
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm

        if dev.device_type == DeviceType.LUMINAIRE or (
            dev.device_type == DeviceType.EMERGENCY_LUMINAIRE and "exterior" in dev.label.lower()
        ):
            grid.insert(x0, y0, None)
            continue
        if dev.device_type == DeviceType.PENDANT_LIGHT and grid.all_ge_fixed(
            x0, y0, _PENDANT_SEP_MM, _PENDANT_SEP_SQ
        ):
            grid.insert(x0, y0, None)
            continue

        rpoly = rpoly_by_id[room.id]
        cent = room.centroid_mm()
        avoid_centroid = (
            dev.device_type
            in (DeviceType.SMOKE_DETECTOR, DeviceType.HEAT_DETECTOR, DeviceType.WIFI_AP)
            and room.area_m2 >= 6.0
        )

        cur_d = grid.min_dist_exact(x0, y0)
        cent_d = math.hypot(x0 - cent.x_mm, y0 - cent.y_mm)
        if cur_d < 360.0 or (avoid_centroid and cent_d < 320.0):
            cached_tp = target_poly_cache.get(room.id)
            if cached_tp is None:
                inner = (
                    geom_cache.room_inset(room, 160.0)
                    if (geom_cache is not None and geom_cache.room_polygon(room) is rpoly)
                    else rpoly.buffer(-160.0)
                )
                target_poly: BaseGeometry = (
                    inner if (not inner.is_empty and inner.area > 0.0) else rpoly
                )
                shapely_prepare(target_poly)
                tb = target_poly.bounds if not target_poly.is_empty else (0.0, 0.0, 0.0, 0.0)
                cached_tp = (target_poly, (float(tb[0]), float(tb[1]), float(tb[2]), float(tb[3])))
                target_poly_cache[room.id] = cached_tp
            target_poly, (tminx, tminy, tmaxx, tmaxy) = cached_tp

            bminx, bminy, bmaxx, bmaxy = rpoly.bounds
            bw = bmaxx - bminx
            bh = bmaxy - bminy
            candidates: list[tuple[float, float]] = [
                (bminx + 0.80 * bw, bminy + 0.80 * bh),
                (bminx + 0.22 * bw, bminy + 0.78 * bh),
                (bminx + 0.78 * bw, bminy + 0.22 * bh),
                (bminx + 0.22 * bw, bminy + 0.22 * bh),
            ]
            cx_c, cy_c = cent.x_mm, cent.y_mm
            candidates.extend((cx_c + dx, cy_c + dy) for dx, dy in _CEILING_RING_DELTAS)

            best_xy = (x0, y0)
            # Initial cap is 400.0 mm vs candidate cap 420.0 mm (preserved from baseline)
            best_score = cur_d + (min(cent_d, 400.0) * 0.25 if avoid_centroid else 0.0)
            for cx, cy in candidates:
                if not (
                    tminx <= cx <= tmaxx
                    and tminy <= cy <= tmaxy
                    and shapely_contains_xy(target_poly, cx, cy)
                ):
                    continue
                d_peer = grid.min_dist_exact(cx, cy)
                d_cent = math.hypot(cx - cx_c, cy - cy_c)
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
        # Insert UNROUNDED coordinates into grid (matches baseline accepted_ceiling)
        grid.insert(x0, y0, None)


def _prepare_buffer_union(
    parts: list[BaseGeometry],
) -> tuple[BaseGeometry, tuple[float, float, float, float]] | None:
    if not parts:
        return None
    union = unary_union(parts)
    if union.is_empty:
        return None
    shapely_prepare(union)
    b = union.bounds
    return union, (float(b[0]), float(b[1]), float(b[2]), float(b[3]))


def _point_strictly_inside_buf(
    entry: tuple[BaseGeometry, tuple[float, float, float, float]] | None,
    x: float,
    y: float,
) -> bool:
    if entry is None:
        return False
    geom, (minx, miny, maxx, maxy) = entry
    return bool(minx <= x <= maxx and miny <= y <= maxy and shapely_contains_xy(geom, x, y))


def _is_wall_wet_zone_blocked(
    dt: DeviceType,
    rx: float,
    ry: float,
    pwz: PreparedWetZone | None,
) -> bool:
    if pwz is None:
        return False
    zone = pwz.classify_xy(rx, ry)
    if dt == DeviceType.SOCKET_TWIN:
        return zone != "outside"
    if dt in _ZONE_2_PERMITTED_WALL_TYPES:
        return zone in ("zone_0", "zone_1")
    return zone in ("zone_0", "zone_1", "zone_2")


def _decollide_wall_devices(
    building: BuildingModel,
    updated: list[PlacedDevice],
    rooms_by_id: dict[str, Room],
    rpoly_by_id: dict[str, Polygon],
    wz_by_room: dict[str, RoomWetZones],
    *,
    telecom_override: Point2D | None,
    geom_cache: PlacementGeomCache | None = None,
    raw_geom_cache: dict[int, _RawRoomAngleGeom] | None = None,
) -> None:
    """Pass B: Stagger same-room & back-to-back partition wall devices."""
    if geom_cache is not None:
        win_parts = [
            geom_cache.window_forbidden_geom(w, clearance_mm=_WALL_WINDOW_BUFFER_MM)
            for w in building.windows
        ]
        door_parts = [geom_cache.door_forbidden_geom(d) for d in building.doors]
    else:
        win_parts = [
            _window_forbidden_geometry(w, clearance_mm=_WALL_WINDOW_BUFFER_MM)
            for w in building.windows
        ]
        door_parts = [_door_forbidden_geometry(d) for d in building.doors]

    win_entry = _prepare_buffer_union(win_parts)
    door_entry = _prepare_buffer_union(door_parts)

    wall_indices = [
        i
        for i, d in enumerate(updated)
        if d.device_type not in _CEILING_DEVICE_TYPES
        and d.device_type not in _EXTERIOR_DEVICE_TYPES
    ]
    has_tel_override = telecom_override is not None
    wall_indices.sort(
        key=lambda i: (_wall_priority(updated[i], has_telecom_override=has_tel_override), i)
    )

    grids_by_floor: dict[str, _PointHashGrid2D[DeviceType]] = {}

    def _floor_grid(flr: str) -> _PointHashGrid2D[DeviceType]:
        g = grids_by_floor.get(flr)
        if g is None:
            g = _PointHashGrid2D()
            grids_by_floor[flr] = g
        return g

    # Seed DB / sub-board wall footprints so switches/keypads/PIRs never sit over MDB/DB1
    db_loc = building.db_anchor.location_mm
    db_pt = Point(db_loc.x_mm, db_loc.y_mm)
    db_flr = building.rooms[0].floor if building.rooms else "GF"
    if building.rooms:
        if geom_cache is not None and all(
            rpoly_by_id.get(r.id) is geom_cache.room_polygon(r) for r in building.rooms
        ):
            nearest_idx = geom_cache.nearest_room_index(db_pt)
            best_r = building.rooms[nearest_idx if nearest_idx is not None else 0]
        else:
            best_r = min(building.rooms, key=lambda r: rpoly_by_id[r.id].distance(db_pt))
        db_flr = best_r.floor
    _floor_grid(db_flr).insert(db_loc.x_mm, db_loc.y_mm, DeviceType.TELECOM_CABINET)
    for sb in building.sub_boards:
        _floor_grid(sb.floor).insert(
            sb.location_mm.x_mm, sb.location_mm.y_mm, DeviceType.TELECOM_CABINET
        )

    angle_cache = raw_geom_cache if raw_geom_cache is not None else {}
    ring_cache: dict[str, _ExteriorRingHelper] = {}
    pwz_local: dict[int, PreparedWetZone] = {}

    for idx in wall_indices:
        dev = updated[idx]
        dt = dev.device_type
        room = rooms_by_id.get(dev.room_id)
        if room is None:
            _floor_grid("").insert(dev.location_mm.x_mm, dev.location_mm.y_mm, dt)
            continue
        flr = room.floor
        grid = _floor_grid(flr)
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm

        # Never relocate explicitly overridden telecom rack or wet-room exterior switches/isolators
        is_locked = (dt == DeviceType.TELECOM_CABINET and has_tel_override) or (
            room.is_wet_room and dt in (DeviceType.SWITCH, DeviceType.FAN_ISOLATOR_3P)
        )

        if (not is_locked) and _wall_grid_violates(grid, x0, y0, dt):
            ring = ring_cache.get(room.id)
            if ring is None:
                ring = _ExteriorRingHelper(rpoly_by_id[room.id])
                ring_cache[room.id] = ring
            if ring.perim > 400.0:
                room_wz = wz_by_room.get(room.id)
                room_pwz: PreparedWetZone | None = None
                if room_wz is not None:
                    wz_id = id(room_wz)
                    room_pwz = pwz_local.get(wz_id)
                    if room_pwz is None:
                        room_pwz = prepare_wet_zone(room_wz, eager=False)
                        pwz_local[wz_id] = room_pwz

                s0 = ring.project(x0, y0)
                best_xy = (x0, y0)
                orig_d = grid.min_dist_exact(x0, y0)
                best_d = orig_d
                found_clear = False
                check_window = dt != DeviceType.SHUTTER_SWITCH and win_entry is not None
                for delta in _WALL_DECOLLISION_OFFSETS:
                    cx, cy = ring.interpolate(s0 + delta)
                    # Door/window checks use UNROUNDED (cx, cy) with strict interior .contains
                    if _point_strictly_inside_buf(door_entry, cx, cy):
                        continue
                    if check_window and _point_strictly_inside_buf(win_entry, cx, cy):
                        continue
                    # Wet-zone check uses ROUNDED (round(cx, 1), round(cy, 1))
                    if room_pwz is not None and _is_wall_wet_zone_blocked(
                        dt, round(cx, 1), round(cy, 1), room_pwz
                    ):
                        continue
                    if not _wall_grid_violates(grid, cx, cy, dt):
                        best_xy = (cx, cy)
                        found_clear = True
                        break
                    md = grid.min_dist_exact(cx, cy)
                    if md > best_d:
                        best_d = md
                        best_xy = (cx, cy)

                if found_clear or best_d > orig_d + 40.0:
                    new_ang = _local_wall_angle(
                        room, best_xy[0], best_xy[1], raw_cache=angle_cache
                    )
                    updated[idx] = dev.model_copy(
                        update={
                            "location_mm": Point2D(
                                x_mm=round(best_xy[0], 1), y_mm=round(best_xy[1], 1)
                            ),
                            "wall_angle_deg": new_ang,
                        }
                    )
                    x0, y0 = best_xy

        # Insert UNROUNDED (x0, y0, dt) into floor grid (matches baseline accepted_wall)
        grid.insert(x0, y0, dt)


def _decollide_exterior_devices(
    updated: list[PlacedDevice],
    *,
    meter_override: Point2D | None,
    earth_pit_override: Point2D | None,
) -> None:
    """Pass C: Prevent overlapping exterior site markers (building-wide, NOT floor-partitioned)."""
    ext_indices = [i for i, d in enumerate(updated) if d.device_type in _EXTERIOR_DEVICE_TYPES]
    ext_grid: _PointHashGrid2D[None] = _PointHashGrid2D()
    for idx in ext_indices:
        dev = updated[idx]
        x0, y0 = dev.location_mm.x_mm, dev.location_mm.y_mm
        locked_ext = (
            dev.device_type == DeviceType.EAC_METER_CABINET and meter_override is not None
        ) or (dev.device_type == DeviceType.EARTH_PIT and earth_pit_override is not None)
        ext_close = ext_grid.has_within_fixed(x0, y0, _EXTERIOR_SEP_MM, _EXTERIOR_SEP_SQ)
        if (not locked_ext) and ext_close:
            for dx, dy in _EXTERIOR_SHIFTS:
                cx, cy = x0 + dx, y0 + dy
                if ext_grid.all_ge_fixed(cx, cy, _EXTERIOR_SEP_MM, _EXTERIOR_SEP_SQ):
                    updated[idx] = dev.model_copy(
                        update={"location_mm": Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1))}
                    )
                    x0, y0 = cx, cy
                    break
        ext_grid.insert(x0, y0, None)


def _poly_covers_xy(
    entry: tuple[Polygon, tuple[float, float, float, float]] | None,
    x: float,
    y: float,
) -> bool:
    if entry is None:
        return False
    poly, (minx, miny, maxx, maxy) = entry
    return bool(minx <= x <= maxx and miny <= y <= maxy and shapely_intersects_xy(poly, x, y))


def _decollide_placed_devices(
    building: BuildingModel,
    devices: list[PlacedDevice],
    wet_zones: list[RoomWetZones],
    *,
    meter_override: Point2D | None = None,
    earth_pit_override: Point2D | None = None,
    telecom_override: Point2D | None = None,
    geom_cache: PlacementGeomCache | None = None,
) -> list[PlacedDevice]:
    """Deterministically separate colliding ceiling, wall & exterior devices while keeping rules."""
    if not devices or not building.rooms:
        return devices

    rooms_by_id = {r.id: r for r in building.rooms}
    if geom_cache is not None:
        rpoly_by_id = {r.id: geom_cache.room_polygon(r) for r in building.rooms}
    else:
        rpoly_by_id = {r.id: safe_room_polygon(r.polygon_mm) for r in building.rooms}
    wz_by_room = {w.room_id: w for w in wet_zones}
    updated: list[PlacedDevice] = list(devices)
    raw_geom_cache: dict[int, _RawRoomAngleGeom] = {}

    _decollide_ceiling_devices(updated, rooms_by_id, rpoly_by_id, geom_cache=geom_cache)
    _decollide_wall_devices(
        building,
        updated,
        rooms_by_id,
        rpoly_by_id,
        wz_by_room,
        telecom_override=telecom_override,
        geom_cache=geom_cache,
        raw_geom_cache=raw_geom_cache,
    )
    _decollide_exterior_devices(
        updated,
        meter_override=meter_override,
        earth_pit_override=earth_pit_override,
    )

    # Pass D: Normalize auto-placed interior wall symbols so left normal faces inward into host room
    valid_entries_by_id: dict[str, tuple[Polygon, tuple[float, float, float, float]]] = {}
    valid_all: list[tuple[Room, tuple[Polygon, tuple[float, float, float, float]]]] = []
    valid_by_floor: dict[
        str, list[tuple[Room, tuple[Polygon, tuple[float, float, float, float]]]]
    ] = {}
    for cid, cpoly in rpoly_by_id.items():
        if cpoly.is_valid and not cpoly.is_empty:
            shapely_prepare(cpoly)
            cb = cpoly.bounds
            entry = (cpoly, (float(cb[0]), float(cb[1]), float(cb[2]), float(cb[3])))
            valid_entries_by_id[cid] = entry
            cr = rooms_by_id.get(cid)
            if cr is not None:
                item = (cr, entry)
                valid_all.append(item)
                valid_by_floor.setdefault(cr.floor, []).append(item)

    unique_room_ids = len(rpoly_by_id) == len(building.rooms)
    use_room_tree = geom_cache is not None and unique_room_ids

    for idx, dev in enumerate(updated):
        if dev.rotation_is_manual or dev.device_type not in _INWARD_WALL_TYPES:
            continue
        x, y = dev.location_mm.x_mm, dev.location_mm.y_mm
        room = rooms_by_id.get(dev.room_id)
        host_entry = valid_entries_by_id.get(dev.room_id)
        # Section 701 bathroom switches/fan isolators sit outside the wet room in corridor/bedroom:
        # orient them into the room where the user physically stands!
        phys_room = room
        covered = _poly_covers_xy(host_entry, x, y)
        pt: Point | None = None
        if not covered:
            floor_match = room.floor if room is not None else None
            if use_room_tree and geom_cache is not None:
                pt = Point(x, y)
                for r_idx in geom_cache.query_room_indices(pt):
                    cand_r = building.rooms[r_idx]
                    if floor_match is not None and cand_r.floor != floor_match:
                        continue
                    if _poly_covers_xy(valid_entries_by_id.get(cand_r.id), x, y):
                        phys_room = cand_r
                        covered = True
                        break
            else:
                pool = valid_by_floor.get(floor_match, []) if floor_match is not None else valid_all
                for cand_r, cand_entry in pool:
                    if _poly_covers_xy(cand_entry, x, y):
                        phys_room = cand_r
                        covered = True
                        break
        if phys_room is None or len(phys_room.polygon_mm) < 3:
            continue
        if not covered:
            phys_poly = rpoly_by_id.get(phys_room.id)
            if phys_poly is None or not phys_poly.is_valid:
                continue
            if pt is None:
                pt = Point(x, y)
            if phys_poly.distance(pt) > 250.0:
                continue
        inward_ang = _local_wall_angle(phys_room, x, y, raw_cache=raw_geom_cache)
        if abs((inward_ang - dev.wall_angle_deg + 180.0) % 360.0 - 180.0) > 1.0:
            updated[idx] = dev.model_copy(update={"wall_angle_deg": inward_ang})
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
