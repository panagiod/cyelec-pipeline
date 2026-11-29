"""Shared circuit grouping helpers: commercial classification, run lengths & chunking."""

from __future__ import annotations

import itertools

from cyelec.models.building import BuildingModel, BuildingType, Point2D, Room, RoomType
from cyelec.models.electrical import (
    DesignOverrides,
)
from cyelec.standards_loader import StandardsBundle

_RESIDENTIAL_BUILDING_TYPES = frozenset(
    {
        BuildingType.STUDIO,
        BuildingType.APARTMENT_1BED,
        BuildingType.APARTMENT_2BED,
        BuildingType.APARTMENT_3BED_PLUS,
        BuildingType.INDEPENDENT_HOUSE,
    }
)
_COMMERCIAL_BUILDING_TYPES = frozenset(
    {
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    }
)
_COMMERCIAL_ROOM_TYPES = frozenset(
    {
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
        RoomType.SERVER_ROOM,
        RoomType.RETAIL_FLOOR,
        RoomType.WAREHOUSE,
        RoomType.PLANT_ROOM,
        RoomType.STAIRWELL,
        RoomType.LIFT_SHAFT,
    }
)


def is_commercial_building(building: BuildingModel) -> bool:
    """Return True when building type or room types indicate commercial/industrial MEP scope."""
    if building.building_type in _COMMERCIAL_BUILDING_TYPES:
        return True
    if building.building_type in _RESIDENTIAL_BUILDING_TYPES:
        return False
    return any(r.normalized_type in _COMMERCIAL_ROOM_TYPES for r in building.rooms)


def _manhattan_m(a: Point2D, b: Point2D) -> float:
    return (abs(a.x_mm - b.x_mm) + abs(a.y_mm - b.y_mm)) / 1000.0


def _estimate_radial_length_m(
    db: Point2D,
    rooms: list[Room],
    vertical_drop_m: float,
) -> float:
    """Deterministic Manhattan route estimate from DB1 through target room centroids."""
    if not rooms:
        return round(max(10.0, vertical_drop_m * 2.0), 1)
    ordered = sorted(rooms, key=lambda r: _manhattan_m(db, r.centroid_mm()))
    total = _manhattan_m(db, ordered[0].centroid_mm())
    for prev, nxt in itertools.pairwise(ordered):
        total += _manhattan_m(prev.centroid_mm(), nxt.centroid_mm())
    total += vertical_drop_m * max(1, min(len(ordered), 3))
    return round(max(8.0, total), 1)


def _estimate_ring_length_m(
    db: Point2D,
    rooms: list[Room],
    vertical_drop_m: float,
) -> float:
    """Deterministic closed Manhattan loop length estimate for a 32 A ring final."""
    if not rooms:
        return 30.0
    ordered = sorted(rooms, key=lambda r: (r.centroid_mm().x_mm, r.centroid_mm().y_mm))
    loop = _manhattan_m(db, ordered[0].centroid_mm())
    for prev, nxt in itertools.pairwise(ordered):
        loop += _manhattan_m(prev.centroid_mm(), nxt.centroid_mm())
    loop += _manhattan_m(ordered[-1].centroid_mm(), db)
    # Add perimeter socket drop allowance per served room
    loop += 2.0 * len(ordered) + vertical_drop_m
    return round(max(24.0, loop), 1)


def _chunk_by_max_area(rooms: list[Room], max_area_m2: float) -> list[list[Room]]:
    """Greedily partition rooms into deterministic chunks each with total area <= max_area_m2."""
    chunks: list[list[Room]] = []
    current: list[Room] = []
    current_area = 0.0
    for room in rooms:
        if current and current_area + room.area_m2 > max_area_m2 + 1e-6:
            chunks.append(current)
            current = [room]
            current_area = room.area_m2
        else:
            current.append(room)
            current_area += room.area_m2
    if current:
        chunks.append(current)
    return chunks


def _chunk_by_max_watts(
    rooms: list[Room],
    watts_by_room: dict[str, float],
    max_w: float,
) -> list[list[Room]]:
    chunks: list[list[Room]] = []
    current: list[Room] = []
    current_w = 0.0
    for room in rooms:
        rw = watts_by_room[room.id]
        if current and current_w + rw > max_w + 1e-6:
            chunks.append(current)
            current = [room]
            current_w = rw
        else:
            current.append(room)
            current_w += rw
    if current:
        chunks.append(current)
    return chunks


def _resolve_ambient_c(
    rooms: list[Room],
    standards: StandardsBundle,
    overrides: DesignOverrides | None,
) -> int:
    if overrides is not None and overrides.ambient_temp_c is not None:
        return overrides.ambient_temp_c
    if rooms and all(r.is_outdoor for r in rooms):
        return standards.eac_rules.ambient_defaults_c.roof_outdoor_c
    explicit = [r.ambient_temp_c for r in rooms if r.ambient_temp_c is not None]
    if explicit:
        return max(explicit)
    return standards.eac_rules.ambient_defaults_c.indoor_conduit_c


def _alloc_cid(next_id: list[int]) -> str:
    cid = f"C{next_id[0]}"
    next_id[0] += 1
    return cid
