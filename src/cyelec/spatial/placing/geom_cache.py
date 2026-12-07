"""Pure-leaf request-scoped geometry cache & STRtree spatial indices for placement (P2-B6).

Strictly request-scoped: created fresh inside :func:`place_electrical_devices` (or standalone
:func:`place_stage5_residential_systems`) and discarded on return so mutable Pydantic models
can never leak stale state across calls. Imports only ``floors``, ``models``, and ``wet_zones``
to keep the module import graph strictly acyclic.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from shapely import make_valid
from shapely.geometry import (
    GeometryCollection,
    LinearRing,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.prepared import PreparedGeometry, prep
from shapely.strtree import STRtree

from cyelec.floors import ordered_building_floors, primary_floor_code
from cyelec.models.building import (
    BuildingModel,
    DoorOpening,
    Point2D,
    Room,
    WindowOpening,
)
from cyelec.models.spatial import RoomWetZones
from cyelec.spatial.wet_zones import PreparedWetZone, prepare_wet_zone

DOOR_CLEARANCE_MM = 220.0
WINDOW_CLEARANCE_MM = 150.0

ValidWallsCacheKey = tuple[
    int,
    tuple[int, ...],
    tuple[int, ...],
    int | None,
    int,
    int | None,
]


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


def _window_forbidden_geometry(
    win: WindowOpening,
    clearance_mm: float = WINDOW_CLEARANCE_MM,
) -> BaseGeometry:
    """Build buffered 2D window glazing exclusion polygon with explicit clearance (mm)."""
    return LineString([(win.start.x_mm, win.start.y_mm), (win.end.x_mm, win.end.y_mm)]).buffer(
        clearance_mm
    )


def _safe_boundary(geom: BaseGeometry) -> BaseGeometry:
    """Return ``geom.boundary`` guarded against empty & ``GeometryCollection`` (``None``)."""
    if geom.is_empty:
        return Polygon()
    boundary = geom.boundary
    return Polygon() if boundary is None else boundary


def _extract_boundary_primitives(geom: BaseGeometry, out: list[BaseGeometry]) -> None:
    """Decompose a boundary geometry into 2-point ``LineString`` segments and ``Point``s."""
    if geom.is_empty:
        return
    if isinstance(geom, (LinearRing, LineString)):
        coords = list(geom.coords)
        for i in range(len(coords) - 1):
            out.append(LineString([coords[i], coords[i + 1]]))
    elif isinstance(geom, MultiLineString):
        for ls in geom.geoms:
            _extract_boundary_primitives(ls, out)
    elif isinstance(geom, Point):
        out.append(geom)
    elif isinstance(geom, MultiPoint):
        for pt in geom.geoms:
            if not pt.is_empty:
                out.append(pt)
    elif isinstance(geom, GeometryCollection):
        for sub in geom.geoms:
            _extract_boundary_primitives(sub, out)


class PlacementGeomCache:
    """Request-scoped spatial geometry & STRtree index cache for one placement invocation.

    Holds zero global mutable state. Distinguishes strictly between:
    - ``dry_indoor_union``: ``not r.is_outdoor and not r.is_wet_room`` (switch indoor placement)
    - ``all_indoor_union``: ``not r.is_outdoor`` (veranda masonry facade backing)
    """

    def __init__(
        self,
        building: BuildingModel,
        wet_zones: Sequence[RoomWetZones] = (),
    ) -> None:
        self.building = building
        self._rooms_obj_ids: frozenset[int] = frozenset(id(r) for r in building.rooms)
        self._rpoly_by_obj_id: dict[int, Polygon] = {}
        self._raw_valid_by_obj_id: dict[int, bool] = {}
        self._rexterior_by_obj_id: dict[int, LinearRing] = {}
        self._rprep_by_obj_id: dict[int, PreparedGeometry] = {}
        self._rinset_by_key: dict[tuple[int, float], BaseGeometry] = {}

        self._all_room_polys: list[Polygon] | None = None
        self._all_rooms_union: BaseGeometry | None = None
        self._outer_ring: BaseGeometry | None = None
        self._outer_ring_prims: list[BaseGeometry] | None = None
        self._outer_ring_tree: STRtree | None = None

        self._dry_indoor_union: BaseGeometry | None = None
        self._dry_indoor_prepared: PreparedGeometry | None = None
        self._dry_indoor_buf_80: BaseGeometry | None = None

        self._all_indoor_union: BaseGeometry | None = None
        self._facade_fence_340: BaseGeometry | None = None

        self._primary_floor_env: (
            tuple[BaseGeometry, tuple[float, float, float, float], Room] | None
        ) = None
        self._rooms_by_floor: dict[str, tuple[Room, ...]] | None = None
        self._room_tree: STRtree | None = None

        self._owned_doors_by_room: dict[str, tuple[DoorOpening, ...]] | None = None
        self._owned_door_indices_by_room: dict[str, tuple[int, ...]] | None = None
        self._door_tree: STRtree | None = None
        self._door_nonfinite_indices: tuple[int, ...] = ()
        self._nearby_doors_by_obj_id: dict[int, tuple[DoorOpening, ...]] = {}

        self._windows_by_room: dict[str, tuple[WindowOpening, ...]] | None = None
        self._door_forbidden: dict[tuple[float, float, float, float, str], BaseGeometry] = {}
        self._window_forbidden: dict[tuple[float, float, float, float, float], BaseGeometry] = {}

        self._wz_by_room: dict[str, RoomWetZones] = {w.room_id: w for w in wet_zones}
        self._prepared_wz_by_room: dict[str, PreparedWetZone] = {}
        self._valid_walls_cache: dict[
            ValidWallsCacheKey,
            tuple[tuple[object, ...], tuple[_WallSegmentCandidate, ...]],
        ] = {}

    def room_polygon(self, room: Room) -> Polygon:
        """Return cached :func:`safe_room_polygon` for ``room`` (safe fallback for ad-hoc rooms)."""
        rid = id(room)
        cached = self._rpoly_by_obj_id.get(rid)
        if cached is not None:
            return cached
        raw = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
        if raw.is_valid and not raw.is_empty:
            poly = raw
            raw_ok = True
        else:
            poly = safe_room_polygon(room.polygon_mm)
            raw_ok = False
        if rid in self._rooms_obj_ids:
            self._rpoly_by_obj_id[rid] = poly
            self._raw_valid_by_obj_id[rid] = raw_ok
        return poly

    def raw_valid_room_polygon(self, room: Room) -> Polygon | None:
        """Return cached room polygon ONLY if its raw vertices formed a valid non-empty Polygon."""
        rid = id(room)
        if rid not in self._rooms_obj_ids:
            raw = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
            return raw if (raw.is_valid and not raw.is_empty) else None
        poly = self.room_polygon(room)
        return poly if self._raw_valid_by_obj_id.get(rid, False) else None

    def room_exterior(self, room: Room) -> LinearRing:
        """Return cached ``room_polygon(room).exterior``."""
        rid = id(room)
        cached = self._rexterior_by_obj_id.get(rid)
        if cached is not None:
            return cached
        ext = self.room_polygon(room).exterior
        if rid in self._rooms_obj_ids:
            self._rexterior_by_obj_id[rid] = ext
        return ext

    def room_prepared(self, room: Room) -> PreparedGeometry:
        """Return cached ``shapely.prepared.prep(room_polygon(room))``."""
        rid = id(room)
        cached = self._rprep_by_obj_id.get(rid)
        if cached is not None:
            return cached
        prepared = prep(self.room_polygon(room))
        if rid in self._rooms_obj_ids:
            self._rprep_by_obj_id[rid] = prepared
        return prepared

    def room_inset(self, room: Room, inset_mm: float) -> BaseGeometry:
        """Return cached ``room_polygon(room).buffer(-inset_mm)``."""
        rid = id(room)
        if math.isnan(inset_mm) or rid not in self._rooms_obj_ids:
            return self.room_polygon(room).buffer(-inset_mm)
        key = (rid, inset_mm)
        cached = self._rinset_by_key.get(key)
        if cached is not None:
            return cached
        geom = self.room_polygon(room).buffer(-inset_mm)
        self._rinset_by_key[key] = geom
        return geom

    def _ensure_all_room_polys(self) -> list[Polygon]:
        if self._all_room_polys is None:
            self._all_room_polys = [self.room_polygon(r) for r in self.building.rooms]
        return self._all_room_polys

    def all_room_polygons(self) -> list[Polygon]:
        """Return a shallow list copy of sanitized polygons in ``building.rooms`` order."""
        return list(self._ensure_all_room_polys())

    @property
    def all_rooms_union(self) -> BaseGeometry:
        """Union of all rooms in ``building.rooms`` (or empty ``Polygon()``)."""
        if self._all_rooms_union is None:
            polys = self._ensure_all_room_polys()
            self._all_rooms_union = unary_union(polys) if polys else Polygon()
        return self._all_rooms_union

    @property
    def outer_ring(self) -> BaseGeometry:
        """Outer boundary of ``all_rooms_union`` guarded against empty/GeometryCollection."""
        if self._outer_ring is None:
            self._outer_ring = _safe_boundary(self.all_rooms_union)
        return self._outer_ring

    def is_near_outer_ring(self, pt: Point, threshold_mm: float = 60.0) -> bool:
        """Exact Euclidean ``outer_ring.distance(pt) < threshold_mm`` accelerated via STRtree."""
        if self._outer_ring_prims is None:
            prims: list[BaseGeometry] = []
            _extract_boundary_primitives(self.outer_ring, prims)
            self._outer_ring_prims = prims
            self._outer_ring_tree = STRtree(prims)
        prims = self._outer_ring_prims
        tree = self._outer_ring_tree
        if not prims or tree is None or pt.is_empty:
            return False
        mx, my = float(pt.x), float(pt.y)
        if not (math.isfinite(mx) and math.isfinite(my) and math.isfinite(threshold_mm)):
            return float(self.outer_ring.distance(pt)) < threshold_mm
        if threshold_mm <= 0.0:
            return False
        pad = threshold_mm + 1e-3
        hits = tree.query(box(mx - pad, my - pad, mx + pad, my + pad))
        if len(hits) == 0:
            return False
        return any(
            float(prims[idx].distance(pt)) < threshold_mm
            for idx in sorted(int(i) for i in hits)
        )

    @property
    def dry_indoor_union(self) -> BaseGeometry:
        """Union of dry indoor rooms (``not r.is_outdoor and not r.is_wet_room``)."""
        if self._dry_indoor_union is None:
            polys = [
                self.room_polygon(r)
                for r in self.building.rooms
                if not r.is_outdoor and not r.is_wet_room
            ]
            self._dry_indoor_union = unary_union(polys) if polys else Polygon()
        return self._dry_indoor_union

    @property
    def dry_indoor_prepared(self) -> PreparedGeometry:
        """Prepared geometry for :attr:`dry_indoor_union`."""
        if self._dry_indoor_prepared is None:
            self._dry_indoor_prepared = prep(self.dry_indoor_union)
        return self._dry_indoor_prepared

    @property
    def dry_indoor_buf_80(self) -> BaseGeometry:
        """Cached ``dry_indoor_union.buffer(80.0)`` for doorless veranda switch anchoring."""
        if self._dry_indoor_buf_80 is None:
            self._dry_indoor_buf_80 = self.dry_indoor_union.buffer(80.0)
        return self._dry_indoor_buf_80

    @property
    def all_indoor_union(self) -> BaseGeometry:
        """Union of all indoor rooms including wet rooms (``not r.is_outdoor``)."""
        if self._all_indoor_union is None:
            polys = [self.room_polygon(r) for r in self.building.rooms if not r.is_outdoor]
            self._all_indoor_union = unary_union(polys) if polys else Polygon()
        return self._all_indoor_union

    @property
    def facade_fence_340(self) -> BaseGeometry:
        """Cached ``all_indoor_union.buffer(340.0)`` for backing outdoor veranda wall edges."""
        if self._facade_fence_340 is None:
            self._facade_fence_340 = self.all_indoor_union.buffer(340.0)
        return self._facade_fence_340

    def primary_floor_envelope(
        self,
    ) -> tuple[BaseGeometry, tuple[float, float, float, float], Room]:
        """Return cached ``(union_geom, bounds, reference_room)`` for the primary (GF) floor.

        Reuses :attr:`all_rooms_union` on single-floor buildings and preserves exact
        ``unary_union(polys).bounds`` (so zero-area collinear rooms are excluded just as baseline).
        """
        if self._primary_floor_env is not None:
            return self._primary_floor_env
        bldg = self.building
        if bldg.sub_boards:
            pfloor = next(
                (sb.floor for sb in bldg.sub_boards if sb.floor == "GF"),
                bldg.sub_boards[0].floor,
            )
            prooms = list(self.rooms_by_floor(pfloor)) or bldg.rooms
        elif len(self._ensure_rooms_by_floor()) >= 2:
            pfloor = primary_floor_code(ordered_building_floors(bldg))
            prooms = list(self.rooms_by_floor(pfloor)) or bldg.rooms
        else:
            prooms = bldg.rooms
        if len(prooms) == len(bldg.rooms):
            union_geom = self.all_rooms_union
        else:
            union_geom = unary_union([self.room_polygon(r) for r in prooms])
        raw_bounds = union_geom.bounds
        bounds: tuple[float, float, float, float] = (
            float(raw_bounds[0]),
            float(raw_bounds[1]),
            float(raw_bounds[2]),
            float(raw_bounds[3]),
        )
        self._primary_floor_env = (union_geom, bounds, prooms[0])
        return self._primary_floor_env

    def _ensure_rooms_by_floor(self) -> dict[str, tuple[Room, ...]]:
        if self._rooms_by_floor is None:
            grouped: dict[str, list[Room]] = {}
            for room in self.building.rooms:
                grouped.setdefault(room.floor, []).append(room)
            self._rooms_by_floor = {flr: tuple(rs) for flr, rs in grouped.items()}
        return self._rooms_by_floor

    def rooms_by_floor(self, floor: str) -> tuple[Room, ...]:
        """Return rooms on ``floor`` in exact ``building.rooms`` insertion order."""
        return self._ensure_rooms_by_floor().get(floor, ())

    @property
    def room_tree(self) -> STRtree:
        """Lazy ``STRtree`` over sanitized polygons in ``building.rooms`` order."""
        if self._room_tree is None:
            self._room_tree = STRtree(self._ensure_all_room_polys())
        return self._room_tree

    def query_room_indices(self, geom: BaseGeometry) -> list[int]:
        """Return sorted ascending ``building.rooms`` indices whose bbox intersects ``geom``."""
        if not self.building.rooms:
            return []
        hits = self.room_tree.query(geom)
        return sorted(int(i) for i in hits)

    def nearest_room_index(self, geom: BaseGeometry) -> int | None:
        """Return lowest ``building.rooms`` index nearest to ``geom`` (exact first-index tie)."""
        if not self.building.rooms:
            return None
        matches = self.room_tree.query_nearest(geom, all_matches=True)
        if len(matches) == 0:
            return 0
        return min(int(i) for i in matches)

    def _ensure_owned_doors(self) -> None:
        if self._owned_doors_by_room is not None:
            return
        by_room: dict[str, list[DoorOpening]] = {}
        idx_by_room: dict[str, list[int]] = {}
        for i, door in enumerate(self.building.doors):
            by_room.setdefault(door.room_id, []).append(door)
            idx_by_room.setdefault(door.room_id, []).append(i)
        self._owned_doors_by_room = {rid: tuple(ds) for rid, ds in by_room.items()}
        self._owned_door_indices_by_room = {rid: tuple(idxs) for rid, idxs in idx_by_room.items()}

    def owned_doors(self, room_id: str) -> tuple[DoorOpening, ...]:
        """Return doors strictly owned by ``room_id`` in exact ``building.doors`` order."""
        self._ensure_owned_doors()
        assert_map = self._owned_doors_by_room
        return assert_map.get(room_id, ()) if assert_map is not None else ()

    def _ensure_door_tree(self) -> STRtree:
        if self._door_tree is not None:
            return self._door_tree
        self._ensure_owned_doors()
        boxes: list[BaseGeometry] = []
        nonfinite: list[int] = []
        for i, d in enumerate(self.building.doors):
            hx, hy, w = d.hinge.x_mm, d.hinge.y_mm, d.width_mm
            if math.isfinite(hx) and math.isfinite(hy) and math.isfinite(w):
                pad = max(0.0, w) + 400.0 + 1e-6
                boxes.append(box(hx - pad, hy - pad, hx + pad, hy + pad))
            else:
                boxes.append(Polygon())
                nonfinite.append(i)
        self._door_nonfinite_indices = tuple(nonfinite)
        self._door_tree = STRtree(boxes)
        return self._door_tree

    def nearby_doors(self, room: Room) -> tuple[DoorOpening, ...]:
        """Return doors owned by ``room`` or within ``width_mm + 400.0`` of its polygon bbox."""
        rid = id(room)
        cached = self._nearby_doors_by_obj_id.get(rid)
        if cached is not None:
            return cached
        doors = self.building.doors
        if not doors:
            res: tuple[DoorOpening, ...] = ()
            if rid in self._rooms_obj_ids:
                self._nearby_doors_by_obj_id[rid] = res
            return res
        rpoly = self.room_polygon(room)
        if rpoly.is_empty:
            res = self.owned_doors(room.id)
            if rid in self._rooms_obj_ids:
                self._nearby_doors_by_obj_id[rid] = res
            return res
        bx0, by0, bx1, by1 = rpoly.bounds
        if not (
            math.isfinite(bx0) and math.isfinite(by0) and math.isfinite(bx1) and math.isfinite(by1)
        ):
            res = tuple(
                d
                for d in doors
                if d.room_id == room.id
                or (
                    bx0 - d.width_mm - 400.0 <= d.hinge.x_mm <= bx1 + d.width_mm + 400.0
                    and by0 - d.width_mm - 400.0 <= d.hinge.y_mm <= by1 + d.width_mm + 400.0
                )
            )
            if rid in self._rooms_obj_ids:
                self._nearby_doors_by_obj_id[rid] = res
            return res

        tree = self._ensure_door_tree()
        raw_hits = tree.query(box(bx0, by0, bx1, by1))
        idx_set: set[int] = {int(i) for i in raw_hits}
        owned_idx_map = self._owned_door_indices_by_room
        if owned_idx_map is not None:
            idx_set.update(owned_idx_map.get(room.id, ()))
        if self._door_nonfinite_indices:
            idx_set.update(self._door_nonfinite_indices)
        matched: list[DoorOpening] = []
        for idx in sorted(idx_set):
            d = doors[idx]
            if d.room_id == room.id or (
                bx0 - d.width_mm - 400.0 <= d.hinge.x_mm <= bx1 + d.width_mm + 400.0
                and by0 - d.width_mm - 400.0 <= d.hinge.y_mm <= by1 + d.width_mm + 400.0
            ):
                matched.append(d)
        res = tuple(matched)
        if rid in self._rooms_obj_ids:
            self._nearby_doors_by_obj_id[rid] = res
        return res

    def room_windows(self, room_id: str) -> tuple[WindowOpening, ...]:
        """Return windows belonging to ``room_id`` in exact ``building.windows`` order."""
        if self._windows_by_room is None:
            grouped: dict[str, list[WindowOpening]] = {}
            for win in self.building.windows:
                grouped.setdefault(win.room_id, []).append(win)
            self._windows_by_room = {rid: tuple(ws) for rid, ws in grouped.items()}
        return self._windows_by_room.get(room_id, ())

    def door_forbidden_geom(self, door: DoorOpening) -> BaseGeometry:
        """Return cached door sweep + frame clearance geometry (NaN-safe value-tuple key)."""
        hx, hy, w, ang = door.hinge.x_mm, door.hinge.y_mm, door.width_mm, door.angle_deg
        if math.isnan(hx) or math.isnan(hy) or math.isnan(w) or math.isnan(ang):
            return _door_forbidden_geometry(door)
        key = (hx, hy, w, ang, door.swing_dir)
        cached = self._door_forbidden.get(key)
        if cached is not None:
            return cached
        geom = _door_forbidden_geometry(door)
        self._door_forbidden[key] = geom
        return geom

    def window_forbidden_geom(
        self,
        win: WindowOpening,
        clearance_mm: float = WINDOW_CLEARANCE_MM,
    ) -> BaseGeometry:
        """Return cached window exclusion buffer keyed including ``clearance_mm`` (NaN-safe)."""
        sx, sy = win.start.x_mm, win.start.y_mm
        ex, ey = win.end.x_mm, win.end.y_mm
        if (
            math.isnan(sx)
            or math.isnan(sy)
            or math.isnan(ex)
            or math.isnan(ey)
            or math.isnan(clearance_mm)
        ):
            return _window_forbidden_geometry(win, clearance_mm)
        key = (sx, sy, ex, ey, clearance_mm)
        cached = self._window_forbidden.get(key)
        if cached is not None:
            return cached
        geom = _window_forbidden_geometry(win, clearance_mm)
        self._window_forbidden[key] = geom
        return geom

    def prepared_wet_zone(self, room_id: str) -> PreparedWetZone | None:
        """Return cached :class:`PreparedWetZone` for ``room_id`` (or ``None`` if dry)."""
        cached = self._prepared_wz_by_room.get(room_id)
        if cached is not None:
            return cached
        wz = self._wz_by_room.get(room_id)
        if wz is None:
            return None
        pwz = prepare_wet_zone(wz, eager=False)
        self._prepared_wz_by_room[room_id] = pwz
        return pwz

    def get_valid_walls(
        self,
        key: ValidWallsCacheKey,
    ) -> tuple[_WallSegmentCandidate, ...] | None:
        """Lookup cached immutable valid-wall segments tuple by exact normalized key."""
        entry = self._valid_walls_cache.get(key)
        return entry[1] if entry is not None else None

    def put_valid_walls(
        self,
        key: ValidWallsCacheKey,
        keepalive_refs: tuple[object, ...],
        segments: tuple[_WallSegmentCandidate, ...],
    ) -> None:
        """Store immutable valid-wall segments while pinning key objects for cache lifetime."""
        self._valid_walls_cache[key] = (keepalive_refs, segments)
