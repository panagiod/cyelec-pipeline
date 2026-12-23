"""Deterministic NetworkX conduit router computing true cable lengths and trunk grouping."""

from __future__ import annotations

import heapq
import itertools
import math
from collections import Counter
from dataclasses import dataclass, field

import networkx as nx

from cyelec.models.building import BuildingModel, Point2D, Room
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.models.spatial import ConduitSegment, DeviceType, PlacedDevice, RoutedCircuit
from cyelec.spatial.graph_accel import EdgeSpatialGrid, connect_components_prim_mst

_SNAP_MM = 10.0  # Snap tolerance when merging identical graph vertices
_SNAP_INT = int(_SNAP_MM)
_EDGE_GRID_MIN_EDGES = 64
_PATH_TIE_EPS = 1e-9

_NodeXY = tuple[int, int]
RouteCacheKey = tuple[_NodeXY, bool, frozenset[_NodeXY]]

_NON_ROUTED_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
        DeviceType.TELECOM_CABINET,
        DeviceType.DATA_RJ45,
        DeviceType.TV_OUTLET,
        DeviceType.WIFI_AP,
        DeviceType.INTERCOM_OUTDOOR,
        DeviceType.INTERCOM_INDOOR,
        DeviceType.ALARM_PANEL,
        DeviceType.ALARM_PIR,
        DeviceType.ALARM_KEYPAD,
        DeviceType.ALARM_SIREN,
        DeviceType.CCTV_CAMERA,
        DeviceType.KNX_KEYPAD,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.EXTERIOR_FACADE_LIGHT,
        DeviceType.EXTERIOR_SOCKET_IP65,
        DeviceType.HEAT_PUMP_OUTDOOR,
        DeviceType.VRV_OUTDOOR,
        DeviceType.GATE_MOTOR,
        DeviceType.EV_WALLBOX,
        DeviceType.EV_SUB_DB,
        DeviceType.POOL_SUB_DB,
        DeviceType.OUTDOOR_PIR_LIGHT,
    }
)


def _node_key(pt: Point2D) -> tuple[int, int]:
    return (round(pt.x_mm / _SNAP_MM) * _SNAP_INT, round(pt.y_mm / _SNAP_MM) * _SNAP_INT)


def _node_key_xy(x_mm: float, y_mm: float) -> tuple[int, int]:
    return (round(x_mm / _SNAP_MM) * _SNAP_INT, round(y_mm / _SNAP_MM) * _SNAP_INT)


def _dist_m(a: tuple[int, int], b: tuple[int, int]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1]) / 1000.0


def _edge_id(u: tuple[int, int], v: tuple[int, int]) -> str:
    a, b = (u, v) if u <= v else (v, u)
    return f"{a[0]},{a[1]}->{b[0]},{b[1]}"


def _add_weighted_edge(
    graph: nx.Graph,
    u: tuple[int, int],
    v: tuple[int, int],
    *,
    penalty: float = 1.0,
    kind: str = "wall",
) -> None:
    if u == v:
        return
    dist = _dist_m(u, v)
    weight = dist * penalty
    if graph.has_edge(u, v):
        if weight < float(graph[u][v]["weight"]):
            graph[u][v]["weight"] = weight
            graph[u][v]["length_m"] = dist
            graph[u][v]["kind"] = kind
    else:
        graph.add_edge(u, v, weight=weight, length_m=dist, kind=kind)


def _project_point_onto_segment(
    pt: Point2D,
    a: tuple[int, int],
    b: tuple[int, int],
) -> tuple[tuple[int, int], float]:
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < 1e-6:
        return a, math.hypot(pt.x_mm - ax, pt.y_mm - ay)
    t = max(0.0, min(1.0, ((pt.x_mm - ax) * dx + (pt.y_mm - ay) * dy) / seg_len_sq))
    px = ax + t * dx
    py = ay + t * dy
    proj = _node_key_xy(px, py)
    return proj, math.hypot(pt.x_mm - px, pt.y_mm - py)


def _attach_node_to_graph_tracked(
    graph: nx.Graph,
    pt: Point2D,
    *,
    kind: str = "drop",
    edge_grid: EdgeSpatialGrid | None = None,
) -> tuple[
    _NodeXY,
    bool,
    tuple[_NodeXY, _NodeXY] | None,
    tuple[tuple[_NodeXY, _NodeXY], ...],
]:
    """Attach `pt` to the nearest graph edge and report mutation metadata.

    Returns `(node, graph_mutated, split_edge, replaced_half_edges)` where `graph_mutated`
    is `False` iff `node` already existed in `graph`, `split_edge` is the replaced `(u, v)`
    when an edge is subdivided, and `replaced_half_edges` lists `(u, best_proj)` and
    `(best_proj, v)` whenever `best_proj` pre-existed in `graph` or split weight decreased.
    """
    node = _node_key(pt)
    if node in graph:
        return node, False, None, ()

    x = pt.x_mm
    y = pt.y_mm
    best_edge: tuple[_NodeXY, _NodeXY] | None = None
    best_px = 0.0
    best_py = 0.0

    if edge_grid is not None:
        best_edge, best_px, best_py = edge_grid.nearest_edge(graph, x, y)
    else:
        best_d_sq = float("inf")
        for u, v in graph.edges():
            ax, ay = u
            bx, by = v
            # Exact AABB lower-bound rejection skips distant edges without float division
            dx_box = (ax - x) if x < ax else ((x - bx) if x > bx else 0.0)
            if ax > bx:
                dx_box = (bx - x) if x < bx else ((x - ax) if x > ax else 0.0)
            dy_box = (ay - y) if y < ay else ((y - by) if y > by else 0.0)
            if ay > by:
                dy_box = (by - y) if y < by else ((y - ay) if y > ay else 0.0)
            if dx_box * dx_box + dy_box * dy_box > best_d_sq:
                continue

            dx = bx - ax
            dy = by - ay
            seg_len_sq = dx * dx + dy * dy
            if seg_len_sq < 1e-6:
                px, py = float(ax), float(ay)
            else:
                t = ((x - ax) * dx + (y - ay) * dy) / seg_len_sq
                if t <= 0.0:
                    px, py = float(ax), float(ay)
                elif t >= 1.0:
                    px, py = float(bx), float(by)
                else:
                    px = ax + t * dx
                    py = ay + t * dy
            ddx = x - px
            ddy = y - py
            d_sq = ddx * ddx + ddy * ddy
            if d_sq < best_d_sq:
                best_d_sq = d_sq
                best_edge = (u, v)
                best_px = px
                best_py = py

    graph.add_node(node)
    if edge_grid is not None:
        edge_grid.add_node(node)

    split_edge: tuple[_NodeXY, _NodeXY] | None = None
    replaced_half_edges: tuple[tuple[_NodeXY, _NodeXY], ...] = ()
    if best_edge is not None:
        u, v = best_edge
        best_proj = _node_key_xy(best_px, best_py)
        old_data = dict(graph[u][v])
        old_kind = str(old_data.get("kind", "wall"))
        old_len = float(old_data.get("length_m", 1.0))
        old_weight = float(old_data.get("weight", old_len))
        old_pen = old_weight / max(old_len, 1e-6)
        if best_proj != u and best_proj != v:
            best_proj_existed = best_proj != node and best_proj in graph
            graph.remove_edge(u, v)
            if edge_grid is not None:
                edge_grid.remove_edge(u, v)
            _add_weighted_edge(graph, u, best_proj, penalty=old_pen, kind=old_kind)
            _add_weighted_edge(graph, best_proj, v, penalty=old_pen, kind=old_kind)
            if edge_grid is not None:
                edge_grid.add_edge(u, best_proj)
                edge_grid.add_edge(best_proj, v)
            split_edge = (u, v)
            new_w = float(graph[u][best_proj]["weight"]) + float(graph[best_proj][v]["weight"])
            if best_proj_existed or new_w < old_weight:
                replaced_half_edges = ((u, best_proj), (best_proj, v))
        if best_proj != node:
            _add_weighted_edge(graph, node, best_proj, penalty=1.0, kind=kind)
            if edge_grid is not None:
                edge_grid.add_edge(node, best_proj)
    return node, True, split_edge, replaced_half_edges


def _attach_node_to_graph(
    graph: nx.Graph,
    pt: Point2D,
    *,
    kind: str = "drop",
    edge_grid: EdgeSpatialGrid | None = None,
) -> tuple[int, int]:
    """Attach a 2D point to the nearest existing graph edge (splitting it cleanly)."""
    node, _, _, _ = _attach_node_to_graph_tracked(graph, pt, kind=kind, edge_grid=edge_grid)
    return node


def _build_conduit_graph_with_grid(
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> tuple[nx.Graph, _NodeXY, dict[str, _NodeXY], EdgeSpatialGrid | None]:
    """Build deterministic conduit graph and return its synced `EdgeSpatialGrid` (if active)."""
    graph = nx.Graph()

    # 1. Room perimeter walls (preferred masonry conduit paths, penalty = 1.0)
    for room in building.rooms:
        pts = room.polygon_mm
        n = len(pts)
        room_nodes = [_node_key(p) for p in pts]
        mids = [
            _node_key_xy(
                (pts[i].x_mm + pts[(i + 1) % n].x_mm) / 2.0,
                (pts[i].y_mm + pts[(i + 1) % n].y_mm) / 2.0,
            )
            for i in range(n)
        ]
        for i in range(n):
            u = room_nodes[i]
            v = room_nodes[(i + 1) % n]
            # Add midpoint node along long edges for cleaner orthogonal transitions
            mid = mids[i]
            _add_weighted_edge(graph, u, mid, penalty=1.0, kind="wall")
            _add_weighted_edge(graph, mid, v, penalty=1.0, kind="wall")

        # Ceiling centroid connected to wall midpoints (slab conduit drops, slight penalty 1.05)
        centroid = _node_key(room.centroid_mm())
        for mid in mids:
            _add_weighted_edge(graph, centroid, mid, penalty=1.05, kind="ceiling")

    # 2. Explicit architectural walls
    for wall in building.walls:
        _add_weighted_edge(
            graph, _node_key(wall.start), _node_key(wall.end), penalty=1.0, kind="wall"
        )

    # 3. Attach DB1 and every LV powered indoor electrical device cleanly onto the routing graph
    edge_grid = (
        EdgeSpatialGrid(graph) if graph.number_of_edges() >= _EDGE_GRID_MIN_EDGES else None
    )
    db_node = _attach_node_to_graph(
        graph, building.db_anchor.location_mm, kind="db", edge_grid=edge_grid
    )
    device_nodes: dict[str, _NodeXY] = {}
    for dev in devices:
        if dev.device_type in _NON_ROUTED_TYPES:
            continue
        device_nodes[dev.device_id] = _attach_node_to_graph(
            graph, dev.location_mm, kind="device", edge_grid=edge_grid
        )

    # 4. Ensure global connectivity via exact cKDTree Euclidean MST and keep edge_grid synced
    def _add_bridge_edge(
        g: nx.Graph,
        u: _NodeXY,
        v: _NodeXY,
        *,
        penalty: float = 1.0,
        kind: str = "bridge",
    ) -> None:
        _add_weighted_edge(g, u, v, penalty=penalty, kind=kind)
        if edge_grid is not None:
            edge_grid.add_edge(u, v)

    connect_components_prim_mst(graph, _add_bridge_edge)

    return graph, db_node, device_nodes, edge_grid


def build_conduit_graph(
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> tuple[nx.Graph, tuple[int, int], dict[str, tuple[int, int]]]:
    """Build deterministic NetworkX wall + corridor + doorway conduit routing graph."""
    graph, db_node, device_nodes, _ = _build_conduit_graph_with_grid(building, devices)
    return graph, db_node, device_nodes


@dataclass(slots=True)
class _CachedCircuitRoute:
    segments: tuple[ConduitSegment, ...]
    horiz_m: float
    used_edges: frozenset[str]


@dataclass
class ConduitGraphCache:
    """Reusable conduit routing graph, spatial grid, validated segment cache & route cache.

    Precondition: callers must reuse a `ConduitGraphCache` only with identical base building
    geometry (`rooms`, `walls`, `db_anchor`) and `devices` locations; only `building.sub_boards`,
    `circuits`, `explicit_circuit_map`, and `db_mounting_height_mm` may vary across calls.

    Note on segment construction (P1-B3): on Pydantic 2.14.3 / pydantic-core 2.50.4, uncached
    pure-Python `model_construct()` is ~1.5x slower than Rust-backed `BaseModel.__init__`
    (423 ms vs 283 ms per 20k hops), whereas caching validated `Point2D` and directed
    `ConduitSegment` objects here drops 20k hops to ~17.3 ms (~16.3x faster) with full
    validation preserved.
    """

    graph: nx.Graph
    db_node: _NodeXY
    device_nodes: dict[str, _NodeXY]
    edge_grid: EdgeSpatialGrid | None
    sub_board_nodes: dict[str, _NodeXY] = field(default_factory=dict)
    attached_sub_boards: list[tuple[str, float, float]] = field(default_factory=list)
    route_cache: dict[RouteCacheKey, _CachedCircuitRoute] = field(default_factory=dict)
    prev_key_counts: Counter[RouteCacheKey] = field(default_factory=Counter)
    edge_circuit_counts: Counter[str] = field(default_factory=Counter)
    point_cache: dict[_NodeXY, Point2D] = field(default_factory=dict)
    segment_cache: dict[tuple[_NodeXY, _NodeXY], tuple[float, str, ConduitSegment]] = field(
        default_factory=dict
    )
    has_fallback_mutation: bool = False
    csr_cache: (
        tuple[list[_NodeXY], dict[_NodeXY, int], list[int], list[int], list[float]] | None
    ) = None


def _reset_route_state(cache: ConduitGraphCache) -> None:
    cache.route_cache.clear()
    cache.prev_key_counts.clear()
    cache.edge_circuit_counts.clear()
    cache.csr_cache = None


def _handle_graph_mutation(
    cache: ConduitGraphCache,
    graph_mutated: bool,
    split_edge: tuple[_NodeXY, _NodeXY] | None,
    replaced_half_edges: tuple[tuple[_NodeXY, _NodeXY], ...],
) -> None:
    """Reset route cache state whenever `cache.graph` actually gains a node or edge.

    Even an unused-edge split with equal summed weight or a degree-1 leaf attachment changes
    `_adj` dict order, heap pop timing, or `direction = 1 - direction` turn parity inside
    `_bidirectional_dijkstra_path` (exact mirror of `nx.bidirectional_dijkstra`), flipping
    tie-breaks across equal-weight alternate paths. Resetting only route state preserves
    100% parity with uncached `route_circuits(..., graph_cache=None)` while keeping `graph`,
    `edge_grid`, MST bridges, `point_cache`, and un-split `segment_cache` hoisted.
    """
    if not graph_mutated:
        return
    if split_edge is not None:
        u, v = split_edge
        cache.segment_cache.pop((u, v), None)
        cache.segment_cache.pop((v, u), None)
    for a, b in replaced_half_edges:
        cache.segment_cache.pop((a, b), None)
        cache.segment_cache.pop((b, a), None)
    _reset_route_state(cache)


def _rebuild_cache_in_place(
    cache: ConduitGraphCache,
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> None:
    graph, db_node, device_nodes, edge_grid = _build_conduit_graph_with_grid(building, devices)
    cache.graph = graph
    cache.db_node = db_node
    cache.device_nodes = device_nodes
    cache.edge_grid = edge_grid
    cache.sub_board_nodes.clear()
    cache.attached_sub_boards.clear()
    _reset_route_state(cache)
    cache.segment_cache.clear()
    cache.has_fallback_mutation = False


def _sync_sub_boards(
    cache: ConduitGraphCache,
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> None:
    current_sbs = [
        (sb.board_id, sb.location_mm.x_mm, sb.location_mm.y_mm) for sb in building.sub_boards
    ]
    n_prev = len(cache.attached_sub_boards)
    is_prefix = n_prev <= len(current_sbs) and current_sbs[:n_prev] == cache.attached_sub_boards
    if not is_prefix or cache.has_fallback_mutation:
        _rebuild_cache_in_place(cache, building, devices)
        n_prev = 0

    for sb, sb_sig in zip(building.sub_boards[n_prev:], current_sbs[n_prev:], strict=True):
        sb_node, graph_mutated, split_edge, replaced_half_edges = _attach_node_to_graph_tracked(
            cache.graph, sb.location_mm, kind="sub_board", edge_grid=cache.edge_grid
        )
        cache.sub_board_nodes[sb.board_id] = sb_node
        cache.attached_sub_boards.append(sb_sig)
        _handle_graph_mutation(cache, graph_mutated, split_edge, replaced_half_edges)


def prepare_conduit_graph_cache(
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> ConduitGraphCache:
    """Build a hoisted `ConduitGraphCache` reusable across split retries & override re-routes."""
    graph, db_node, device_nodes, edge_grid = _build_conduit_graph_with_grid(building, devices)
    cache = ConduitGraphCache(
        graph=graph,
        db_node=db_node,
        device_nodes=device_nodes,
        edge_grid=edge_grid,
    )
    _sync_sub_boards(cache, building, devices)
    return cache


_STATIC_ELV_BUS_MAP: dict[DeviceType, str] = {
    DeviceType.DATA_RJ45: "ELV-DATA",
    DeviceType.TV_OUTLET: "ELV-TV",
    DeviceType.TV_ANTENNA_RISER: "ELV-TV",
    DeviceType.WIFI_AP: "ELV-WIFI",
    DeviceType.INTERCOM_OUTDOOR: "ELV-INTERCOM",
    DeviceType.INTERCOM_INDOOR: "ELV-INTERCOM",
    DeviceType.ALARM_PANEL: "ELV-ALARM",
    DeviceType.ALARM_PIR: "ELV-ALARM",
    DeviceType.ALARM_KEYPAD: "ELV-ALARM",
    DeviceType.ALARM_SIREN: "ELV-ALARM",
    DeviceType.CCTV_CAMERA: "ELV-CCTV",
    DeviceType.EAC_METER_CABINET: "EAC-INCOMER",
    DeviceType.EARTH_PIT: "EARTHING",
}

_DIRECT_CATEGORY_MAP: dict[DeviceType, CircuitCategory] = {
    DeviceType.HEAT_PUMP_OUTDOOR: CircuitCategory.HEAT_PUMP,
    DeviceType.HEAT_PUMP_HYDROBOX: CircuitCategory.HEAT_PUMP,
    DeviceType.UFH_MANIFOLD: CircuitCategory.HEAT_PUMP,
    DeviceType.WATER_BOOSTER_PUMP: CircuitCategory.WATER_PUMP,
    DeviceType.GATE_MOTOR: CircuitCategory.GATE_GARAGE,
    DeviceType.EV_WALLBOX: CircuitCategory.EV_CHARGER,
    DeviceType.POOL_SUB_DB: CircuitCategory.POOL,
}

_LIGHTING_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.LINEAR_COVE,
        DeviceType.MIRROR_LIGHT,
        DeviceType.EXHAUST_FAN,
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.STAIRCASE_PUSHBUTTON,
        DeviceType.DOORBELL_PUSHBUTTON,
        DeviceType.FAN_ISOLATOR_3P,
        DeviceType.SHAVER_SOCKET,
        DeviceType.PIR_OCCUPANCY_SENSOR,
    }
)


class _CircuitLookup:
    """Indexed lookup maps for binding placed devices to their supplying circuits."""

    def __init__(self, circuits: list[CircuitSpec]) -> None:
        self.lighting_by_room: dict[str, str] = {}
        self.socket_by_room: dict[str, str] = {}
        self.ac_by_room: dict[str, str] = {}
        self.shutter_by_room: dict[str, str] = {}
        self.heating_by_room: dict[str, str] = {}
        self.app_by_category_room: dict[tuple[str, str], str] = {}
        self.app_by_category: dict[str, str] = {}
        self.first_by_category: dict[CircuitCategory, str] = {}
        self.garden_light_cid: str | None = None
        self.ext_socket_cid: str | None = None
        self.lift_motor_cid: str | None = None
        self.lift_pit_cid: str | None = None
        self.ev_sub_db_cid: str | None = None
        self.co_fan_cid: str | None = None
        self.appliance_circuits: list[CircuitSpec] = []

        for c in circuits:
            self.first_by_category.setdefault(c.category, c.circuit_id)
            dl = c.description.lower()
            is_ext_light = c.category == CircuitCategory.LIGHTING and any(
                tok in dl for tok in ("garden", "facade", "perimeter", "external")
            )
            if is_ext_light and self.garden_light_cid is None:
                self.garden_light_cid = c.circuit_id
            if (
                c.category == CircuitCategory.SOCKET_RADIAL
                and self.ext_socket_cid is None
                and any(tok in dl for tok in ("external", "outdoor", "veranda", "ip65"))
            ):
                self.ext_socket_cid = c.circuit_id
            if c.category == CircuitCategory.LIFT:
                if c.is_three_phase and self.lift_motor_cid is None:
                    self.lift_motor_cid = c.circuit_id
                elif ("pit" in dl or "shaft" in dl) and self.lift_pit_cid is None:
                    self.lift_pit_cid = c.circuit_id
            if (
                c.category == CircuitCategory.EV_CHARGER
                and "db-ev" in dl
                and self.ev_sub_db_cid is None
            ):
                self.ev_sub_db_cid = c.circuit_id
            if c.category == CircuitCategory.HVAC_3P and ("co/no2" in dl or "jet-fan" in dl):
                self.co_fan_cid = c.circuit_id
            self._index_rooms(c, is_ext_light=is_ext_light)
            if c.category in (
                CircuitCategory.COOKER,
                CircuitCategory.OVEN,
                CircuitCategory.APPLIANCE,
                CircuitCategory.WATER_HEATER,
            ):
                self.app_by_category.setdefault(c.category.value, c.circuit_id)
            if c.category in (
                CircuitCategory.APPLIANCE,
                CircuitCategory.UPS_SERVER,
                CircuitCategory.HVAC_3P,
                CircuitCategory.LIFT,
                CircuitCategory.SOCKET_RADIAL,
            ):
                self.appliance_circuits.append(c)

    def _index_rooms(self, c: CircuitSpec, *, is_ext_light: bool) -> None:
        for rid in c.room_ids:
            if c.category == CircuitCategory.LIGHTING and not is_ext_light:
                self.lighting_by_room[rid] = c.circuit_id
            elif c.category in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL):
                self.socket_by_room[rid] = c.circuit_id
            elif c.category == CircuitCategory.SPLIT_AC:
                self.ac_by_room[rid] = c.circuit_id
            elif c.category == CircuitCategory.SHUTTERS:
                self.shutter_by_room[rid] = c.circuit_id
            elif c.category == CircuitCategory.SPACE_HEATING:
                self.heating_by_room[rid] = c.circuit_id
            elif c.category in (
                CircuitCategory.COOKER,
                CircuitCategory.OVEN,
                CircuitCategory.APPLIANCE,
                CircuitCategory.WATER_HEATER,
            ):
                self.app_by_category_room[(c.category.value, rid)] = c.circuit_id


def _resolve_device_circuit(dev: PlacedDevice, lk: _CircuitLookup) -> str | None:
    """Resolve the supplying circuit ID or ELV bus tag for a single placed device."""
    dt = dev.device_type
    if dt in _STATIC_ELV_BUS_MAP:
        return _STATIC_ELV_BUS_MAP[dt]
    if dt in _DIRECT_CATEGORY_MAP:
        return lk.first_by_category.get(_DIRECT_CATEGORY_MAP[dt])
    if dt in _LIGHTING_DEVICE_TYPES:
        return lk.lighting_by_room.get(dev.room_id) or lk.first_by_category.get(
            CircuitCategory.LIGHTING
        )
    if dt in (DeviceType.EMERGENCY_LUMINAIRE, DeviceType.EXIT_SIGN):
        return (
            lk.first_by_category.get(CircuitCategory.EMERGENCY_LIGHTING)
            or lk.lighting_by_room.get(dev.room_id)
            or lk.first_by_category.get(CircuitCategory.LIGHTING)
        )
    if dt in (
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.EXTERIOR_FACADE_LIGHT,
    ):
        return (
            lk.garden_light_cid
            or lk.lighting_by_room.get(dev.room_id)
            or lk.first_by_category.get(CircuitCategory.LIGHTING)
            or "SITE-LIGHT"
        )
    if dt == DeviceType.EXTERIOR_SOCKET_IP65:
        return (
            lk.ext_socket_cid
            or lk.socket_by_room.get(dev.room_id)
            or lk.first_by_category.get(CircuitCategory.SOCKET_RADIAL)
            or lk.first_by_category.get(CircuitCategory.SOCKET_RING)
        )
    if dt in (DeviceType.SOCKET_TWIN, DeviceType.KITCHEN_FCU):
        if "lift pit" in dev.label.lower() and lk.lift_pit_cid is not None:
            return lk.lift_pit_cid
        return (
            lk.socket_by_room.get(dev.room_id)
            or lk.first_by_category.get(CircuitCategory.SOCKET_RING)
            or lk.first_by_category.get(CircuitCategory.SOCKET_RADIAL)
        )
    if dt in (DeviceType.SPLIT_AC, DeviceType.VRV_INDOOR_ISOLATOR):
        return lk.ac_by_room.get(dev.room_id) or lk.first_by_category.get(CircuitCategory.SPLIT_AC)
    if dt == DeviceType.SHUTTER_SWITCH:
        return lk.shutter_by_room.get(dev.room_id) or lk.first_by_category.get(
            CircuitCategory.SHUTTERS
        )
    if dt in (DeviceType.HEATER_DP_SWITCH, DeviceType.BOILER_ISOLATOR, DeviceType.TOWEL_RAIL_FCU):
        return lk.heating_by_room.get(dev.room_id) or lk.first_by_category.get(
            CircuitCategory.SPACE_HEATING
        )
    return _resolve_specialist_or_appliance_circuit(dev, lk)


def _resolve_specialist_or_appliance_circuit(dev: PlacedDevice, lk: _CircuitLookup) -> str | None:
    """Resolve plant, fire/ELV-power, KNX, cooker/oven/WH & dedicated appliance circuit binding."""
    dt = dev.device_type
    if dt == DeviceType.VRV_OUTDOOR:
        return lk.first_by_category.get(CircuitCategory.HVAC_3P) or lk.first_by_category.get(
            CircuitCategory.SPLIT_AC
        )
    if dt == DeviceType.CO_JET_FAN:
        return lk.co_fan_cid or lk.first_by_category.get(CircuitCategory.HVAC_3P)
    if dt == DeviceType.LIFT_ISOLATOR_3P:
        return lk.lift_motor_cid or lk.first_by_category.get(CircuitCategory.LIFT)
    if dt == DeviceType.ROOM_THERMOSTAT:
        return (
            lk.first_by_category.get(CircuitCategory.HEAT_PUMP)
            or lk.first_by_category.get(CircuitCategory.SPACE_HEATING)
            or lk.first_by_category.get(CircuitCategory.SPLIT_AC)
            or "HVAC-CTRL"
        )
    if dt == DeviceType.EV_SUB_DB:
        return lk.ev_sub_db_cid or lk.first_by_category.get(CircuitCategory.EV_CHARGER)
    if dt in (
        DeviceType.SMOKE_DETECTOR,
        DeviceType.HEAT_DETECTOR,
        DeviceType.FIRE_ALARM_PANEL,
        DeviceType.FIRE_CALL_POINT,
        DeviceType.FIRE_SOUNDER,
    ):
        return (
            lk.first_by_category.get(CircuitCategory.FIRE_ALARM)
            or lk.first_by_category.get(CircuitCategory.SMOKE_DETECTION)
            or "ELV-SMOKE"
        )
    if dt == DeviceType.TELECOM_CABINET:
        return lk.first_by_category.get(CircuitCategory.ELV_POWER) or "ELV-RACK"
    if dt == DeviceType.KNX_KEYPAD:
        return lk.first_by_category.get(CircuitCategory.KNX_BUS) or "KNX-BUS"
    if dt in (DeviceType.COOKER_OUTLET, DeviceType.COOKER_CONTROL_UNIT):
        return lk.app_by_category_room.get(("cooker", dev.room_id)) or lk.app_by_category.get(
            "cooker"
        )
    if dt == DeviceType.OVEN_OUTLET:
        return lk.app_by_category_room.get(("oven", dev.room_id)) or lk.app_by_category.get("oven")
    if dt in (DeviceType.WATER_HEATER_ISOLATOR, DeviceType.WATER_HEATER_DP_SWITCH):
        return lk.app_by_category_room.get(("water_heater", dev.room_id)) or lk.app_by_category.get(
            "water_heater"
        )
    if dt == DeviceType.APPLIANCE_OUTLET:
        for ac in lk.appliance_circuits:
            key_match = bool(
                dev.appliance_key and dev.appliance_key.replace("_", " ") in ac.description.lower()
            )
            word_match = any(w in ac.description.lower() for w in dev.label.lower().split()[:1])
            if dev.room_id in ac.room_ids and (key_match or word_match):
                return ac.circuit_id
        return (
            lk.app_by_category_room.get(("appliance", dev.room_id))
            or lk.app_by_category.get("appliance")
            or next(
                (ac.circuit_id for ac in lk.appliance_circuits if dev.room_id in ac.room_ids),
                None,
            )
        )
    return None


def assign_devices_to_circuits(
    circuits: list[CircuitSpec],
    devices: list[PlacedDevice],
    *,
    explicit_circuit_map: dict[str, str] | None = None,
) -> tuple[list[PlacedDevice], dict[str, list[PlacedDevice]]]:
    """Deterministically bind each placed device to its supplying CircuitSpec or ELV bus."""
    updated_devices: list[PlacedDevice] = []
    by_circuit: dict[str, list[PlacedDevice]] = {c.circuit_id: [] for c in circuits}
    lk = _CircuitLookup(circuits)

    for dev in devices:
        cid: str | None = None
        if explicit_circuit_map and dev.device_id in explicit_circuit_map:
            requested_cid = explicit_circuit_map[dev.device_id]
            if requested_cid in by_circuit:
                cid = requested_cid
        if cid is None:
            cid = _resolve_device_circuit(dev, lk)

        bound = dev.model_copy(update={"circuit_id": cid})
        updated_devices.append(bound)
        if cid is not None and cid in by_circuit:
            by_circuit[cid].append(bound)

    return updated_devices, by_circuit


def _bidirectional_dijkstra_path(
    graph: nx.Graph,
    source: _NodeXY,
    target: _NodeXY,
) -> list[_NodeXY]:
    """Direct `_adj` mirror of NetworkX 3.7 `bidirectional_dijkstra` returning `[]` if disjoint."""
    adj = graph._adj
    if source not in adj:
        raise nx.NodeNotFound(f"Source {source} is not in G")
    if target not in adj:
        raise nx.NodeNotFound(f"Target {target} is not in G")
    if source == target:
        return [source]

    dists: tuple[dict[_NodeXY, float], dict[_NodeXY, float]] = ({}, {})
    preds: tuple[dict[_NodeXY, _NodeXY | None], dict[_NodeXY, _NodeXY | None]] = (
        {source: None},
        {target: None},
    )
    fringe: tuple[list[tuple[float, int, _NodeXY]], list[tuple[float, int, _NodeXY]]] = ([], [])
    seen: tuple[dict[_NodeXY, float], dict[_NodeXY, float]] = ({source: 0.0}, {target: 0.0})
    counter = itertools.count()
    heapq.heappush(fringe[0], (0.0, next(counter), source))
    heapq.heappush(fringe[1], (0.0, next(counter), target))

    finaldist: float | None = None
    meetnode: _NodeXY | None = None
    direction = 1

    while fringe[0] and fringe[1]:
        direction = 1 - direction
        other = 1 - direction
        dist, _, v = heapq.heappop(fringe[direction])
        if v in dists[direction]:
            continue
        dists[direction][v] = dist
        if v in dists[other]:
            if meetnode is None:
                return []
            fwd: list[_NodeXY] = []
            curr: _NodeXY | None = meetnode
            while curr is not None:
                fwd.append(curr)
                curr = preds[0][curr]
            fwd.reverse()
            bwd: list[_NodeXY] = []
            curr = preds[1][meetnode]
            while curr is not None:
                bwd.append(curr)
                curr = preds[1][curr]
            return fwd + bwd

        dists_dir = dists[direction]
        seen_dir = seen[direction]
        seen_other = seen[other]
        preds_dir = preds[direction]
        fringe_dir = fringe[direction]
        for w, edata in adj[v].items():
            raw_cost = edata.get("weight", 1.0)
            if raw_cost is None:
                continue
            vw_len = dist + float(raw_cost)
            if w in dists_dir:
                if vw_len < dists_dir[w]:
                    raise ValueError("Contradictory paths found: negative weights?")
            elif w not in seen_dir or vw_len < seen_dir[w]:
                seen_dir[w] = vw_len
                heapq.heappush(fringe_dir, (vw_len, next(counter), w))
                preds_dir[w] = v
                if w in seen_other:
                    finaldist_w = vw_len + seen_other[w]
                    if finaldist is None or finaldist > finaldist_w:
                        finaldist = finaldist_w
                        meetnode = w
    return []


def _nearest_target_dijkstra(
    graph: nx.Graph,
    start: _NodeXY,
    target_set: set[_NodeXY],
) -> tuple[_NodeXY, list[_NodeXY]]:
    """Return `(nearest_target, path)` via tie-aware early-stopping Dijkstra."""
    if len(target_set) == 1:
        only = next(iter(target_set))
        if only == start:
            return only, [start]
        return only, _bidirectional_dijkstra_path(graph, start, only)

    adj = graph._adj  # Direct adjacency dict avoids NetworkX decorator/backend overhead
    dist: dict[_NodeXY, float] = {start: 0.0}
    prev: dict[_NodeXY, _NodeXY] = {}
    tied: set[_NodeXY] = set()
    heap: list[tuple[float, _NodeXY]] = [(0.0, start)]
    best_dist: float | None = None
    best_candidates: list[tuple[float, _NodeXY]] = []

    while heap:
        d, u = heapq.heappop(heap)
        if best_dist is not None and d > best_dist + 1e-12:
            break
        if d > dist.get(u, float("inf")):
            continue
        if u in target_set:
            if best_dist is None or d < best_dist:
                best_dist = d
            best_candidates.append((d, u))
            continue
        for v, edata in adj[u].items():
            nd = d + float(edata["weight"])
            old_d = dist.get(v)
            if old_d is None:
                if best_dist is not None and nd > best_dist + 1e-12:
                    continue
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))
            elif nd < old_d:
                if old_d - nd <= _PATH_TIE_EPS:
                    tied.add(v)
                else:
                    tied.discard(v)
                if best_dist is not None and nd > best_dist + 1e-12:
                    continue
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))
            elif nd - old_d <= _PATH_TIE_EPS and prev.get(v) != u:
                tied.add(v)

    if not best_candidates:
        fallback = min(target_set)
        return fallback, ([start] if fallback == start else [])

    target = min(best_candidates)[1]
    if target == start:
        return target, [start]

    path: list[_NodeXY] = []
    curr: _NodeXY | None = target
    while curr is not None:
        if curr in tied:
            return target, _bidirectional_dijkstra_path(graph, start, target)
        path.append(curr)
        curr = prev.get(curr)
    path.reverse()
    return target, path


def _get_csr(
    cache: ConduitGraphCache,
) -> tuple[list[_NodeXY], dict[_NodeXY, int], list[int], list[int], list[float]]:
    """Build and cache a lexicographically ordered CSR snapshot of `cache.graph` for Rust."""
    if cache.csr_cache is not None:
        return cache.csr_cache
    adj = cache.graph._adj
    nodes = sorted(adj.keys())
    node_to_idx = {n: i for i, n in enumerate(nodes)}
    indptr: list[int] = [0]
    indices: list[int] = []
    weights: list[float] = []
    for u in nodes:
        nbrs = sorted((node_to_idx[v], float(edata["weight"])) for v, edata in adj[u].items())
        for v_idx, w in nbrs:
            indices.append(v_idx)
            weights.append(w)
        indptr.append(len(indices))
    csr = (nodes, node_to_idx, indptr, indices, weights)
    cache.csr_cache = csr
    return csr


def _route_waypoints_greedy(
    graph: nx.Graph,
    start: _NodeXY,
    targets: frozenset[_NodeXY],
    *,
    is_ring_final: bool,
    cache: ConduitGraphCache | None = None,
) -> list[list[_NodeXY]]:
    """Compute greedy nearest-neighbor waypoint leg paths (plus return leg for ring finals)."""
    from cyelec.rust_accel import get_routing

    rust_routing = get_routing() if cache is not None else None
    if rust_routing is not None and cache is not None and targets:
        nodes, node_to_idx, indptr, indices, weights = _get_csr(cache)
        n_nodes = len(nodes)
        start_idx = node_to_idx.get(start)
        if start_idx is not None and all(t in node_to_idx for t in targets):
            remaining_idxs = {node_to_idx[t] for t in targets}
            had_targets = bool(remaining_idxs)
            legs: list[list[_NodeXY]] = []
            curr_idx = start_idx
            while remaining_idxs:
                res = rust_routing.route_batch_checked(
                    n_nodes, indptr, indices, weights, [(curr_idx, sorted(remaining_idxs))]
                )
                nxt_idx, _dist, idx_path, had_tie = res[0]
                if nxt_idx is None:
                    raise nx.NetworkXNoPath(
                        f"No path from {nodes[curr_idx]} to remaining targets."
                    )
                if curr_idx != nxt_idx:
                    if had_tie:
                        leg = _bidirectional_dijkstra_path(graph, nodes[curr_idx], nodes[nxt_idx])
                    else:
                        leg = [nodes[i] for i in idx_path]
                    if not leg:
                        raise nx.NetworkXNoPath(
                            f"No path between {nodes[curr_idx]} and {nodes[nxt_idx]}."
                        )
                    legs.append(leg)
                remaining_idxs.remove(nxt_idx)
                curr_idx = nxt_idx
            if is_ring_final and had_targets and curr_idx != start_idx:
                ret = rust_routing.route_batch_checked(
                    n_nodes, indptr, indices, weights, [(curr_idx, [start_idx])]
                )
                ret_tgt, _ret_d, ret_path, ret_tie = ret[0]
                if ret_tgt is None:
                    raise nx.NetworkXNoPath(
                        f"No path between {nodes[curr_idx]} and {nodes[start_idx]}."
                    )
                ret_leg = (
                    _bidirectional_dijkstra_path(graph, nodes[curr_idx], nodes[start_idx])
                    if ret_tie
                    else [nodes[i] for i in ret_path]
                )
                if not ret_leg:
                    raise nx.NetworkXNoPath(
                        f"No path between {nodes[curr_idx]} and {nodes[start_idx]}."
                    )
                legs.append(ret_leg)
            return legs

    remaining = set(targets)
    had_targets = bool(remaining)
    legs = []
    curr = start
    while remaining:
        nxt, path = _nearest_target_dijkstra(graph, curr, remaining)
        if curr != nxt:
            if not path:
                raise nx.NetworkXNoPath(f"No path between {curr} and {nxt}.")
            legs.append(path)
        remaining.remove(nxt)
        curr = nxt
    if is_ring_final and had_targets and curr != start:
        _, return_path = _nearest_target_dijkstra(graph, curr, {start})
        if not return_path:
            raise nx.NetworkXNoPath(f"No path between {curr} and {start}.")
        legs.append(return_path)
    return legs


def _build_circuit_route_entry(
    cache: ConduitGraphCache,
    origin_node: _NodeXY,
    target_set: frozenset[_NodeXY],
    *,
    is_ring_final: bool,
) -> _CachedCircuitRoute:
    """Route one unique `(origin, is_ring_final, targets)` key reusing validated segment cache."""
    legs = _route_waypoints_greedy(
        cache.graph, origin_node, target_set, is_ring_final=is_ring_final, cache=cache
    )
    pt_cache = cache.point_cache
    seg_cache = cache.segment_cache
    segments: list[ConduitSegment] = []
    horiz_m = 0.0
    used_edges: set[str] = set()

    for path_nodes in legs:
        for u, v in itertools.pairwise(path_nodes):
            cached_seg = seg_cache.get((u, v))
            if cached_seg is None:
                seg_len = _dist_m(u, v)
                if seg_len <= 1e-6:
                    continue
                ekey = _edge_id(u, v)
                pt_u = pt_cache.get(u)
                if pt_u is None:
                    pt_u = Point2D(x_mm=float(u[0]), y_mm=float(u[1]))
                    pt_cache[u] = pt_u
                pt_v = pt_cache.get(v)
                if pt_v is None:
                    pt_v = Point2D(x_mm=float(v[0]), y_mm=float(v[1]))
                    pt_cache[v] = pt_v
                seg = ConduitSegment(
                    start_mm=pt_u,
                    end_mm=pt_v,
                    length_m=round(seg_len, 3),
                    edge_key=ekey,
                )
                cached_seg = (seg_len, ekey, seg)
                seg_cache[(u, v)] = cached_seg
            seg_len, ekey, seg = cached_seg
            used_edges.add(ekey)
            horiz_m += seg_len
            segments.append(seg)

    return _CachedCircuitRoute(
        segments=tuple(segments),
        horiz_m=round(horiz_m, 2),
        used_edges=frozenset(used_edges),
    )


def _compute_vertical_drops_m(
    spec: CircuitSpec,
    same_floor_devs: list[PlacedDevice],
    off_floor_count: int,
    rooms_by_id: dict[str, Room],
    floor_count: int,
    db_mounting_height_mm: float,
) -> float:
    """Compute vertical riser from DB to ceiling/screed plus drops to each wall-mounted device."""
    ceiling_mm = (
        rooms_by_id[spec.room_ids[0]].ceiling_height_mm
        if spec.room_ids and spec.room_ids[0] in rooms_by_id
        else 2900.0
    )
    if spec.topology == CircuitTopology.RING_FINAL:
        # Cyprus masonry ring final: 2 legs drop from DB to floor screed + rise/return stub
        # at each socket box from floor screed (typically +450 mm -> 0.90 m per twin socket).
        vertical_m = 2.0 * max(0.8, db_mounting_height_mm / 1000.0)
        if off_floor_count > 0:
            vertical_m += 3.5 + 1.5 * min(off_floor_count, 4)
        for dev in same_floor_devs:
            stub_h = min(max(0.3, dev.mounting_height_mm / 1000.0), 1.2)
            vertical_m += 2.0 * stub_h
        return round(vertical_m, 2)

    riser_count = 1
    vertical_m = riser_count * max(0.5, (ceiling_mm - db_mounting_height_mm) / 1000.0)
    if off_floor_count > 0:
        vertical_m += 3.5 + 1.5 * min(off_floor_count, 4)
    for dev in same_floor_devs:
        if dev.device_type in (
            DeviceType.LUMINAIRE,
            DeviceType.PENDANT_LIGHT,
            DeviceType.SMOKE_DETECTOR,
            DeviceType.HEAT_DETECTOR,
            DeviceType.WIFI_AP,
        ):
            vertical_m += 0.25  # Ceiling rose tail
        else:
            drop_m = max(0.3, (ceiling_mm - dev.mounting_height_mm) / 1000.0)
            vertical_m += drop_m
    # Cyprus rooftop solar water heater immersion tank sits on roof slab (~13-16 m run)
    if spec.category == CircuitCategory.WATER_HEATER:
        vertical_m += round(floor_count * (ceiling_mm / 1000.0) + 8.5, 2)
    return round(vertical_m, 2)


def route_circuits(
    building: BuildingModel,
    circuits: list[CircuitSpec],
    devices: list[PlacedDevice],
    *,
    db_mounting_height_mm: float = 1500.0,
    explicit_circuit_map: dict[str, str] | None = None,
    graph_cache: ConduitGraphCache | None = None,
) -> tuple[list[PlacedDevice], list[RoutedCircuit], list[ReviewFlag]]:
    """Route all circuits on a NetworkX conduit graph and measure true lengths & trunk sharing."""
    bound_devices, by_circuit = assign_devices_to_circuits(
        circuits, devices, explicit_circuit_map=explicit_circuit_map
    )
    if graph_cache is None:
        cache = prepare_conduit_graph_cache(building, bound_devices)
    else:
        cache = graph_cache
        _sync_sub_boards(cache, building, bound_devices)

    graph = cache.graph
    db_node = cache.db_node
    device_nodes = cache.device_nodes
    sub_board_nodes = cache.sub_board_nodes
    rooms_by_id: dict[str, Room] = {r.id: r for r in building.rooms}
    floor_count = max(1, len({r.floor for r in building.rooms}))

    board_floor_map: dict[str, str] = {sb.board_id: sb.floor for sb in building.sub_boards}
    if building.sub_boards and building.db_anchor.id not in board_floor_map:
        board_floor_map[building.db_anchor.id] = building.sub_boards[0].floor

    new_key_counts: Counter[RouteCacheKey] = Counter()
    raw_routes: list[tuple[str, list[str], _CachedCircuitRoute, float]] = []
    fallback_mutated = False

    for spec in circuits:
        origin_node = sub_board_nodes.get(spec.board_id, db_node)
        c_devs = by_circuit.get(spec.circuit_id, [])
        board_floor = board_floor_map.get(spec.board_id)
        if board_floor is not None:
            same_floor_devs = [
                d
                for d in c_devs
                if d.room_id not in rooms_by_id or rooms_by_id[d.room_id].floor == board_floor
            ]
            off_floor_count = len(c_devs) - len(same_floor_devs)
        else:
            same_floor_devs = c_devs
            off_floor_count = 0

        target_nodes = [
            device_nodes[d.device_id] for d in same_floor_devs if d.device_id in device_nodes
        ]
        if not target_nodes:
            # Fallback to target room centroid on the same floor if no explicit devices bound
            fallback_rooms = [
                rooms_by_id[rid]
                for rid in spec.room_ids
                if rid in rooms_by_id
                and (board_floor is None or rooms_by_id[rid].floor == board_floor)
            ]
            target_nodes = []
            for room in fallback_rooms:
                centroid_pt = room.centroid_mm()
                fb_node, graph_mutated, split_edge, replaced_half_edges = (
                    _attach_node_to_graph_tracked(
                        graph, centroid_pt, kind="fallback", edge_grid=cache.edge_grid
                    )
                )
                target_nodes.append(fb_node)
                if graph_mutated:
                    fallback_mutated = True
                    cache.has_fallback_mutation = True
                    _handle_graph_mutation(cache, True, split_edge, replaced_half_edges)

        is_ring_final = spec.topology == CircuitTopology.RING_FINAL
        target_set = frozenset(target_nodes)
        route_key: RouteCacheKey = (origin_node, is_ring_final, target_set)
        entry = cache.route_cache.get(route_key)
        if entry is None:
            entry = _build_circuit_route_entry(
                cache, origin_node, target_set, is_ring_final=is_ring_final
            )
            cache.route_cache[route_key] = entry
        new_key_counts[route_key] += 1

        vert_m = _compute_vertical_drops_m(
            spec,
            same_floor_devs,
            off_floor_count,
            rooms_by_id,
            floor_count,
            db_mounting_height_mm,
        )
        raw_routes.append((spec.circuit_id, [d.device_id for d in c_devs], entry, vert_m))

    if fallback_mutated:
        active_counts: Counter[str] = Counter()
        for _, _, entry, _ in raw_routes:
            for ekey in entry.used_edges:
                active_counts[ekey] += 1
        _reset_route_state(cache)
    else:
        for key in set(cache.prev_key_counts) | set(new_key_counts):
            delta = new_key_counts.get(key, 0) - cache.prev_key_counts.get(key, 0)
            if delta == 0:
                continue
            cached_entry = cache.route_cache[key]
            for ekey in cached_entry.used_edges:
                updated = cache.edge_circuit_counts[ekey] + delta
                if updated <= 0:
                    cache.edge_circuit_counts.pop(ekey, None)
                else:
                    cache.edge_circuit_counts[ekey] = updated
        cache.prev_key_counts = new_key_counts
        active_counts = cache.edge_circuit_counts

    routed: list[RoutedCircuit] = []
    flags: list[ReviewFlag] = []
    high_trunk_edges = [e for e, cnt in active_counts.items() if cnt >= 4]

    for cid, dev_ids, entry, vert_m in raw_routes:
        max_par = max((active_counts[e] for e in entry.used_edges), default=1)
        total_m = round(max(4.0, entry.horiz_m + vert_m), 2)
        routed.append(
            RoutedCircuit(
                circuit_id=cid,
                device_ids=dev_ids,
                segments=list(entry.segments),
                horizontal_length_m=entry.horiz_m,
                vertical_drops_m=vert_m,
                total_routed_length_m=total_m,
                max_parallel_circuits_on_trunk=max_par,
            )
        )

    if high_trunk_edges:
        peak_shared = max(active_counts[e] for e in high_trunk_edges)
        flags.append(
            ReviewFlag(
                code="CONDUIT_TRUNK_GROUPING_ADVISORY",
                severity=ReviewSeverity.INFO,
                category="geometry",
                regulation_ref="BS 7671 Table 4C1 (Grouping Factor Cg)",
                message=(
                    f"Up to {peak_shared} circuits share {len(high_trunk_edges)} main corridor/DB "
                    "conduit trunk edge(s). Ensure conduits are spaced >= 2x diameter in masonry/"
                    "slab or apply explicit Cg overrides via DesignOverrides."
                ),
            )
        )

    return bound_devices, routed, flags
