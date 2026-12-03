"""Deterministic NetworkX conduit router computing true cable lengths and trunk grouping."""

from __future__ import annotations

import heapq
import itertools
import math
from collections import Counter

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


def _attach_node_to_graph(
    graph: nx.Graph,
    pt: Point2D,
    *,
    kind: str = "drop",
    edge_grid: EdgeSpatialGrid | None = None,
) -> tuple[int, int]:
    """Attach a 2D point to the nearest existing graph edge (splitting it cleanly)."""
    node = _node_key(pt)
    if node in graph:
        return node

    x = pt.x_mm
    y = pt.y_mm
    best_edge: tuple[tuple[int, int], tuple[int, int]] | None = None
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
    if best_edge is not None:
        u, v = best_edge
        best_proj = _node_key_xy(best_px, best_py)
        old_data = dict(graph[u][v])
        old_kind = str(old_data.get("kind", "wall"))
        old_len = float(old_data.get("length_m", 1.0))
        old_pen = float(old_data.get("weight", old_len)) / max(old_len, 1e-6)
        if best_proj != u and best_proj != v:
            graph.remove_edge(u, v)
            if edge_grid is not None:
                edge_grid.remove_edge(u, v)
            _add_weighted_edge(graph, u, best_proj, penalty=old_pen, kind=old_kind)
            _add_weighted_edge(graph, best_proj, v, penalty=old_pen, kind=old_kind)
            if edge_grid is not None:
                edge_grid.add_edge(u, best_proj)
                edge_grid.add_edge(best_proj, v)
        if best_proj != node:
            _add_weighted_edge(graph, node, best_proj, penalty=1.0, kind=kind)
            if edge_grid is not None:
                edge_grid.add_edge(node, best_proj)
    return node


def build_conduit_graph(
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> tuple[nx.Graph, tuple[int, int], dict[str, tuple[int, int]]]:
    """Build deterministic NetworkX wall + corridor + doorway conduit routing graph."""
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
    _NON_ROUTED_TYPES = frozenset(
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
    edge_grid = EdgeSpatialGrid(graph) if graph.number_of_edges() >= 1000 else None
    db_node = _attach_node_to_graph(
        graph, building.db_anchor.location_mm, kind="db", edge_grid=edge_grid
    )
    device_nodes: dict[str, tuple[int, int]] = {}
    for dev in devices:
        if dev.device_type in _NON_ROUTED_TYPES:
            continue
        device_nodes[dev.device_id] = _attach_node_to_graph(
            graph, dev.location_mm, kind="device", edge_grid=edge_grid
        )

    # 4. Ensure global connectivity via exact cKDTree Euclidean Prim MST (keeps intra-floor
    # detached rooms local before bridging across wide gaps between side-by-side floor clusters)
    connect_components_prim_mst(graph, _add_weighted_edge)

    return graph, db_node, device_nodes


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


def _nearest_target_dijkstra(
    graph: nx.Graph,
    start: tuple[int, int],
    target_set: set[tuple[int, int]],
) -> tuple[int, int]:
    """Find the exact nearest node in target_set via early-stopping Dijkstra."""
    adj = graph._adj  # Direct adjacency dict avoids NetworkX decorator/backend overhead
    dist: dict[tuple[int, int], float] = {start: 0.0}
    heap: list[tuple[float, tuple[int, int]]] = [(0.0, start)]
    best_dist: float | None = None
    best_candidates: list[tuple[float, tuple[int, int]]] = []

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
            if best_dist is not None and nd > best_dist + 1e-12:
                continue
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                heapq.heappush(heap, (nd, v))

    if best_candidates:
        return min(best_candidates)[1]
    return min(target_set)


def _order_waypoints_greedy(
    graph: nx.Graph,
    start: tuple[int, int],
    targets: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Deterministic nearest-neighbor ordering of target device nodes along graph shortest paths."""
    remaining = set(targets)
    ordered: list[tuple[int, int]] = []
    curr = start
    while remaining:
        if len(remaining) == 1:
            nxt = next(iter(remaining))
        else:
            nxt = _nearest_target_dijkstra(graph, curr, remaining)
        ordered.append(nxt)
        remaining.remove(nxt)
        curr = nxt
    return ordered


def route_circuits(
    building: BuildingModel,
    circuits: list[CircuitSpec],
    devices: list[PlacedDevice],
    *,
    db_mounting_height_mm: float = 1500.0,
    explicit_circuit_map: dict[str, str] | None = None,
) -> tuple[list[PlacedDevice], list[RoutedCircuit], list[ReviewFlag]]:
    """Route all circuits on a NetworkX conduit graph and measure true lengths & trunk sharing."""
    bound_devices, by_circuit = assign_devices_to_circuits(
        circuits, devices, explicit_circuit_map=explicit_circuit_map
    )
    graph, db_node, device_nodes = build_conduit_graph(building, bound_devices)
    sub_board_nodes: dict[str, tuple[int, int]] = {
        sb.board_id: _attach_node_to_graph(graph, sb.location_mm, kind="sub_board")
        for sb in building.sub_boards
    }
    rooms_by_id: dict[str, Room] = {r.id: r for r in building.rooms}

    circuit_edge_sets: dict[str, set[str]] = {}
    edge_circuit_counts: Counter[str] = Counter()
    raw_routes: list[tuple[str, list[str], list[ConduitSegment], float, float]] = []

    board_floor_map: dict[str, str] = {sb.board_id: sb.floor for sb in building.sub_boards}
    if building.sub_boards and building.db_anchor.id not in board_floor_map:
        board_floor_map[building.db_anchor.id] = building.sub_boards[0].floor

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
            target_nodes = [
                _attach_node_to_graph(graph, r.centroid_mm(), kind="fallback")
                for r in fallback_rooms
            ]

        ordered_targets = _order_waypoints_greedy(graph, origin_node, target_nodes)
        waypoint_seq = [origin_node, *ordered_targets]
        if spec.topology == CircuitTopology.RING_FINAL and ordered_targets:
            waypoint_seq.append(origin_node)

        segments: list[ConduitSegment] = []
        horiz_m = 0.0
        used_edges: set[str] = set()

        for src, dst in itertools.pairwise(waypoint_seq):
            if src == dst:
                continue
            path_nodes = nx.shortest_path(graph, src, dst, weight="weight")
            for u, v in itertools.pairwise(path_nodes):
                seg_len = _dist_m(u, v)
                if seg_len <= 1e-6:
                    continue
                ekey = _edge_id(u, v)
                used_edges.add(ekey)
                horiz_m += seg_len
                segments.append(
                    ConduitSegment(
                        start_mm=Point2D(x_mm=float(u[0]), y_mm=float(u[1])),
                        end_mm=Point2D(x_mm=float(v[0]), y_mm=float(v[1])),
                        length_m=round(seg_len, 3),
                        edge_key=ekey,
                    )
                )

        # Vertical riser from DB1 to slab ceiling + drops down to each wall-mounted device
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
        else:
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
                floors_above = max(1, len({r.floor for r in building.rooms}))
                vertical_m += round(floors_above * (ceiling_mm / 1000.0) + 8.5, 2)

        circuit_edge_sets[spec.circuit_id] = used_edges
        for ekey in used_edges:
            edge_circuit_counts[ekey] += 1

        raw_routes.append(
            (
                spec.circuit_id,
                [d.device_id for d in c_devs],
                segments,
                round(horiz_m, 2),
                round(vertical_m, 2),
            )
        )

    routed: list[RoutedCircuit] = []
    flags: list[ReviewFlag] = []
    high_trunk_edges = [e for e, cnt in edge_circuit_counts.items() if cnt >= 4]

    for cid, dev_ids, segs, horiz_m, vert_m in raw_routes:
        used = circuit_edge_sets.get(cid, set())
        max_par = max((edge_circuit_counts[e] for e in used), default=1)
        total_m = round(max(4.0, horiz_m + vert_m), 2)
        routed.append(
            RoutedCircuit(
                circuit_id=cid,
                device_ids=dev_ids,
                segments=segs,
                horizontal_length_m=horiz_m,
                vertical_drops_m=vert_m,
                total_routed_length_m=total_m,
                max_parallel_circuits_on_trunk=max_par,
            )
        )

    if high_trunk_edges:
        peak_shared = max(edge_circuit_counts[e] for e in high_trunk_edges)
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
