"""Deterministic BS 7671 Section 701 wet-zone polygon generator clipped to room boundaries."""

from __future__ import annotations

import threading
import weakref
from typing import Literal

from shapely import intersects_xy, make_valid, prepare
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from cyelec.models.building import BuildingModel, Point2D, Room
from cyelec.models.electrical import EacProfile
from cyelec.models.spatial import RoomWetZones
from cyelec.standards_loader import StandardsBundle

ZONE_2_RADIUS_MM = 600.0

WetZoneClass = Literal["zone_0", "zone_1", "zone_2", "socket_exclusion", "outside"]
_RingList = list[list[Point2D]]
_PreparedZoneEntry = tuple[BaseGeometry, tuple[float, float, float, float]]


def _geom_to_point_rings(geom: BaseGeometry) -> list[list[Point2D]]:
    """Convert a Shapely Polygon / MultiPolygon into simplified outer Point2D rings."""
    if geom.is_empty:
        return []
    polys: list[Polygon] = []
    if isinstance(geom, Polygon):
        polys = [geom]
    elif isinstance(geom, MultiPolygon):
        polys = [p for p in geom.geoms if not p.is_empty]
    else:
        return []

    rings: list[list[Point2D]] = []
    for poly in polys:
        if poly.area < 1.0:
            continue
        simplified = poly.simplify(5.0, preserve_topology=True)
        if not isinstance(simplified, Polygon) or simplified.is_empty:
            continue
        coords = list(simplified.exterior.coords)[:-1]
        if len(coords) >= 3:
            rings.append(
                [Point2D(x_mm=round(float(x), 1), y_mm=round(float(y), 1)) for x, y in coords]
            )
    return rings


def _valid_polygon(points: list[Point2D]) -> BaseGeometry:
    """Build a topologically valid Polygon/MultiPolygon from raw CAD vertex coordinates."""
    if len(points) < 3:
        return Polygon()
    poly = Polygon([(p.x_mm, p.y_mm) for p in points])
    if poly.is_valid and not poly.is_empty:
        return poly
    fixed = make_valid(poly)
    if fixed.is_empty:
        return Polygon()
    return fixed


def _room_polygon(room: Room) -> Polygon:
    poly = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
    if poly.is_valid and not poly.is_empty:
        return poly
    fixed = poly.buffer(0.0)
    if isinstance(fixed, MultiPolygon):
        parts = [g for g in fixed.geoms if isinstance(g, Polygon) and g.area > 0.0]
        if parts:
            return max(parts, key=lambda g: g.area)
    if isinstance(fixed, Polygon) and not fixed.is_empty:
        return fixed
    return poly


WALK_IN_SHOWER_ZONE_1_RADIUS_MM = 1200.0


def _is_basinless_walk_in_shower(fixture: object) -> bool:
    """Return True when a wet fixture represents a basinless walk-in shower (Reg 701.32.3)."""
    ftype = str(getattr(fixture, "fixture_type", "")).lower()
    fid = str(getattr(fixture, "id", "")).lower()
    if ftype == "walk_in_shower":
        return True
    return ftype == "shower_tray" and any(
        tok in fid for tok in ("walk_in", "walkin", "basinless", "wetroom", "wet_room")
    )


def compute_room_wet_zones(
    room: Room,
    *,
    exclusion_radius_m: float,
) -> RoomWetZones | None:
    """Compute BS 7671 Section 701 Zone 0/1/2 and EAC socket exclusion polygons for one room."""
    wet_fixtures = [
        f for f in room.fixtures if f.fixture_type in ("bathtub", "shower_tray", "walk_in_shower")
    ]
    if not wet_fixtures:
        return None

    room_poly = _room_polygon(room)
    standard_polys: list[BaseGeometry] = []
    walk_in_polys: list[BaseGeometry] = []
    for f in wet_fixtures:
        clipped = _valid_polygon(f.polygon_mm).intersection(room_poly)
        if clipped.is_empty:
            continue
        if _is_basinless_walk_in_shower(f):
            walk_in_polys.append(clipped)
        else:
            standard_polys.append(clipped)

    all_polys = standard_polys + walk_in_polys
    if not all_polys:
        return None
    zone0_geom = unary_union(all_polys)
    # Standard bathtub/shower tray: Zone 1 overlays footprint; Zone 2 extends 600 mm horizontally.
    # Basinless walk-in shower (BS 7671 Reg 701.32.3): Zone 1 extends 1200 mm horizontally from
    # shower head/drain footprint and there is NO Zone 2 for that basinless shower.
    zone1_parts: list[BaseGeometry] = list(standard_polys)
    for wp in walk_in_polys:
        zone1_parts.append(
            wp.buffer(WALK_IN_SHOWER_ZONE_1_RADIUS_MM, quad_segs=16).intersection(room_poly)
        )
    zone1_geom = unary_union(zone1_parts)
    if standard_polys:
        std_union = unary_union(standard_polys)
        zone2_geom = (
            std_union.buffer(ZONE_2_RADIUS_MM, quad_segs=16)
            .intersection(room_poly)
            .difference(zone1_geom)
        )
    else:
        zone2_geom = Polygon()
    # EAC / BS 7671 Reg 701.512.3 socket exclusion: 2.5m (18th A2/A3) or 3.0m (17th A3) from Z1
    excl_mm = exclusion_radius_m * 1000.0
    excl_geom = zone1_geom.buffer(excl_mm, quad_segs=16).intersection(room_poly)

    return RoomWetZones(
        room_id=room.id,
        fixture_ids=[f.id for f in wet_fixtures],
        exclusion_radius_m=exclusion_radius_m,
        zone_0_polygons_mm=_geom_to_point_rings(zone0_geom),
        zone_1_polygons_mm=_geom_to_point_rings(zone1_geom),
        zone_2_polygons_mm=_geom_to_point_rings(zone2_geom),
        socket_exclusion_polygons_mm=_geom_to_point_rings(excl_geom),
    )


def compute_building_wet_zones(
    building: BuildingModel,
    standards: StandardsBundle,
    *,
    eac_profile: EacProfile | None = None,
) -> list[RoomWetZones]:
    """Compute BS 7671 Section 701 wet zones for all wet rooms in a BuildingModel."""
    active_profile = eac_profile or standards.eac_rules.default_profile
    excl_m = standards.eac_rules.profiles[active_profile].bathroom_socket_exclusion_m

    results: list[RoomWetZones] = []
    for room in building.rooms:
        wz = compute_room_wet_zones(room, exclusion_radius_m=excl_m)
        if wz is not None:
            results.append(wz)
    return results


def _rings_to_union(rings: list[list[Point2D]]) -> BaseGeometry:
    if not rings:
        return Polygon()
    valid = [_valid_polygon(ring) for ring in rings]
    non_empty = [g for g in valid if not g.is_empty]
    return unary_union(non_empty) if non_empty else Polygon()


def _snapshot_rings(rings: _RingList) -> _RingList:
    """Shallow-copy outer and inner ring lists (Point2D instances are frozen/immutable)."""
    return [list(ring) for ring in rings]


def _build_prepared_zone(rings: _RingList) -> _PreparedZoneEntry | None:
    """Union, prepare, and cache exact bounds for one wet-zone ring collection."""
    geom = _rings_to_union(rings)
    if geom.is_empty:
        return None
    prepare(geom)
    minx, miny, maxx, maxy = geom.bounds
    return geom, (float(minx), float(miny), float(maxx), float(maxy))


def _point_in_prepared_zone(
    entry: _PreparedZoneEntry | None,
    x_mm: float,
    y_mm: float,
) -> bool:
    """Exact inclusive boundary test matching ``geom.contains(pt) or geom.touches(pt)``."""
    if entry is None:
        return False
    geom, (minx, miny, maxx, maxy) = entry
    # Evaluates False for NaN / ±Inf query coordinates without emitting GEOS warnings.
    if not (minx <= x_mm <= maxx and miny <= y_mm <= maxy):
        return False
    return bool(intersects_xy(geom, x_mm, y_mm))


class PreparedWetZone:
    """Thread-safe prepared geometry wrapper for fast BS 7671 Sec. 701 point classification.

    Zones are built from immutable copied snapshots either eagerly (``eager=True``, default for
    :func:`prepare_wet_zone`) or lazily per zone (``eager=False``, preserving exact baseline
    short-circuit semantics on unreached zones). Priority is strictly
    ``"zone_0"`` -> ``"zone_2"`` -> ``"socket_exclusion"`` -> ``"outside"``
    (``zone_1_polygons_mm`` is intentionally never inspected, matching baseline).
    """

    __slots__ = (
        "_excl",
        "_excl_ready",
        "_excl_rings",
        "_lock",
        "_z0",
        "_z0_ready",
        "_z0_rings",
        "_z2",
        "_z2_ready",
        "_z2_rings",
    )

    def __init__(
        self,
        zone_0_rings: _RingList,
        zone_2_rings: _RingList,
        socket_exclusion_rings: _RingList,
        *,
        eager: bool = True,
        _already_snapshotted: bool = False,
    ) -> None:
        self._lock = threading.Lock()
        if _already_snapshotted:
            self._z0_rings = zone_0_rings
            self._z2_rings = zone_2_rings
            self._excl_rings = socket_exclusion_rings
        else:
            self._z0_rings = _snapshot_rings(zone_0_rings)
            self._z2_rings = _snapshot_rings(zone_2_rings)
            self._excl_rings = _snapshot_rings(socket_exclusion_rings)
        self._z0: _PreparedZoneEntry | None = None
        self._z2: _PreparedZoneEntry | None = None
        self._excl: _PreparedZoneEntry | None = None
        self._z0_ready = False
        self._z2_ready = False
        self._excl_ready = False
        if eager:
            self.ensure_all_prepared()

    @classmethod
    def from_room_wet_zones(
        cls,
        wet_zone: RoomWetZones,
        *,
        eager: bool = True,
    ) -> PreparedWetZone:
        """Build a :class:`PreparedWetZone` snapshot from a :class:`RoomWetZones` model."""
        return cls(
            wet_zone.zone_0_polygons_mm,
            wet_zone.zone_2_polygons_mm,
            wet_zone.socket_exclusion_polygons_mm,
            eager=eager,
        )

    def ensure_all_prepared(self) -> None:
        """Eagerly build and prepare Zone 0, Zone 2, and socket-exclusion geometries."""
        self._get_z0()
        self._get_z2()
        self._get_excl()

    def _get_z0(self) -> _PreparedZoneEntry | None:
        if self._z0_ready:
            return self._z0
        with self._lock:
            if not self._z0_ready:
                self._z0 = _build_prepared_zone(self._z0_rings)
                self._z0_ready = True
            return self._z0

    def _get_z2(self) -> _PreparedZoneEntry | None:
        if self._z2_ready:
            return self._z2
        with self._lock:
            if not self._z2_ready:
                self._z2 = _build_prepared_zone(self._z2_rings)
                self._z2_ready = True
            return self._z2

    def _get_excl(self) -> _PreparedZoneEntry | None:
        if self._excl_ready:
            return self._excl
        with self._lock:
            if not self._excl_ready:
                self._excl = _build_prepared_zone(self._excl_rings)
                self._excl_ready = True
            return self._excl

    def classify_xy(self, x_mm: float, y_mm: float) -> WetZoneClass:
        """Classify ``(x_mm, y_mm)`` with exact inclusive boundary & priority semantics."""
        if _point_in_prepared_zone(self._get_z0(), x_mm, y_mm):
            return "zone_0"
        if _point_in_prepared_zone(self._get_z2(), x_mm, y_mm):
            return "zone_2"
        if _point_in_prepared_zone(self._get_excl(), x_mm, y_mm):
            return "socket_exclusion"
        return "outside"

    def classify(self, point: Point2D) -> WetZoneClass:
        """Classify a :class:`Point2D` relative to the prepared wet zones."""
        return self.classify_xy(point.x_mm, point.y_mm)

    def is_in_zone_0_1_xy(self, x_mm: float, y_mm: float) -> bool:
        """Return True if ``(x_mm, y_mm)`` lies inside or on Zone 0 / Zone 1."""
        return _point_in_prepared_zone(self._get_z0(), x_mm, y_mm)

    def is_in_zone_0_1_2_xy(self, x_mm: float, y_mm: float) -> bool:
        """Return True if ``(x_mm, y_mm)`` lies inside or on Zone 0, Zone 1, or Zone 2."""
        return _point_in_prepared_zone(self._get_z0(), x_mm, y_mm) or _point_in_prepared_zone(
            self._get_z2(), x_mm, y_mm
        )

    def is_in_socket_exclusion_xy(self, x_mm: float, y_mm: float) -> bool:
        """Return True if ``(x_mm, y_mm)`` lies inside or on Zone 0/1/2 or socket exclusion."""
        return self.classify_xy(x_mm, y_mm) != "outside"


_CacheSlot = tuple[weakref.ref[RoomWetZones], _RingList, _RingList, _RingList, PreparedWetZone]


class _IdentityWeakWetZoneCache:
    """Thread-safe, leak-free, mutation-safe weak cache keyed by ``id(wet_zone)``.

    ``RoomWetZones`` is mutable and unhashable (cannot use ``WeakKeyDictionary``). Each entry
    stores copied outer/inner ring list snapshots (exploiting CPython's ``list == list``
    pointer-identity fast path) and checks ``slot[0] is dead_ref`` on GC eviction so a recycled
    ``id()`` is never falsely removed.
    """

    __slots__ = ("_entries", "_lock")

    def __init__(self) -> None:
        self._entries: dict[int, _CacheSlot] = {}
        self._lock = threading.RLock()

    def get_or_create(self, wet_zone: RoomWetZones, *, eager: bool = False) -> PreparedWetZone:
        wz_id = id(wet_zone)
        with self._lock:
            slot = self._entries.get(wz_id)
            if (
                slot is not None
                and slot[0]() is wet_zone
                and wet_zone.zone_0_polygons_mm == slot[1]
                and wet_zone.zone_2_polygons_mm == slot[2]
                and wet_zone.socket_exclusion_polygons_mm == slot[3]
            ):
                pwz = slot[4]
                if not eager:
                    return pwz
            else:
                pwz = None
                snap_z0 = _snapshot_rings(wet_zone.zone_0_polygons_mm)
                snap_z2 = _snapshot_rings(wet_zone.zone_2_polygons_mm)
                snap_excl = _snapshot_rings(wet_zone.socket_exclusion_polygons_mm)

        if pwz is not None:
            pwz.ensure_all_prepared()
            return pwz

        built = PreparedWetZone(
            snap_z0,
            snap_z2,
            snap_excl,
            eager=eager,
            _already_snapshotted=True,
        )
        entries = self._entries
        lock = self._lock
        with lock:
            # Skip storing if wet_zone mutated concurrently while building outside the lock.
            if not (
                wet_zone.zone_0_polygons_mm == snap_z0
                and wet_zone.zone_2_polygons_mm == snap_z2
                and wet_zone.socket_exclusion_polygons_mm == snap_excl
            ):
                return built
            existing = entries.get(wz_id)
            if existing is not None and existing[0]() is wet_zone:
                entries[wz_id] = (existing[0], snap_z0, snap_z2, snap_excl, built)
                return built

            def _evict(dead_ref: weakref.ref[RoomWetZones]) -> None:
                with lock:
                    cur = entries.get(wz_id)
                    if cur is not None and cur[0] is dead_ref:
                        del entries[wz_id]

            ref = weakref.ref(wet_zone, _evict)
            entries[wz_id] = (ref, snap_z0, snap_z2, snap_excl, built)
            return built

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


_WET_ZONE_CACHE = _IdentityWeakWetZoneCache()


def prepare_wet_zone(wet_zone: RoomWetZones, *, eager: bool = True) -> PreparedWetZone:
    """Return a cached :class:`PreparedWetZone` for ``wet_zone`` (eagerly prepared by default)."""
    return _WET_ZONE_CACHE.get_or_create(wet_zone, eager=eager)


def clear_wet_zone_cache() -> None:
    """Evict all entries from the module-level weak :class:`PreparedWetZone` cache."""
    _WET_ZONE_CACHE.clear()


def classify_point_wet_zone(
    point: Point2D,
    wet_zone: RoomWetZones | None,
    *,
    prepared: PreparedWetZone | None = None,
) -> WetZoneClass:
    """Classify a 2D point relative to a room's BS 7671 Section 701 wet zones."""
    if wet_zone is None:
        return "outside"
    active = prepared if prepared is not None else _WET_ZONE_CACHE.get_or_create(wet_zone)
    return active.classify_xy(point.x_mm, point.y_mm)


def is_point_in_wet_zone_0_1(
    point: Point2D,
    wet_zone: RoomWetZones | None,
    *,
    prepared: PreparedWetZone | None = None,
) -> bool:
    """Return True if a point falls inside BS 7671 Section 701 Zone 0 or Zone 1."""
    return classify_point_wet_zone(point, wet_zone, prepared=prepared) in ("zone_0", "zone_1")


def is_point_in_wet_zone_0_1_2(
    point: Point2D,
    wet_zone: RoomWetZones | None,
    *,
    prepared: PreparedWetZone | None = None,
) -> bool:
    """Return True if a point falls inside BS 7671 Section 701 Zone 0, Zone 1, or Zone 2."""
    return classify_point_wet_zone(point, wet_zone, prepared=prepared) in (
        "zone_0",
        "zone_1",
        "zone_2",
    )


def is_point_in_socket_exclusion(
    point: Point2D,
    wet_zone: RoomWetZones | None,
    *,
    prepared: PreparedWetZone | None = None,
) -> bool:
    """Return True if a point falls inside Zone 0/1/2 or the EAC socket exclusion region."""
    return classify_point_wet_zone(point, wet_zone, prepared=prepared) != "outside"
