"""Comprehensive unit tests for Phase 1 / M1a backend performance wins (P1-B1..P1-P3)."""

from __future__ import annotations

import functools
import itertools
import math
import random
import statistics
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import networkx as nx
import openpyxl
import pytest
import yaml
from shapely.geometry import Point, Polygon
from shapely.prepared import prep

import cyelec.pipeline as pipeline_mod
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.pdf_vector_ingest import _count_distinct_labeled_rooms
from cyelec.knowledge.db import _load_yaml, load_knowledge_db
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
)
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    PhaseAssignment,
    ResidentialSystemsBrief,
)
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.solver.balancer import (
    _relative_spread,
    _solve_exact_bnb,
    balance_three_phase_loads,
)
from cyelec.solver.grouper import generate_circuits, split_oversized_routed_circuits
from cyelec.spatial.graph_accel import (
    EdgeSpatialGrid,
    _canonical_edge,
    _point_to_segment_sq,
    connect_components_prim_mst,
)
from cyelec.spatial.placement import place_electrical_devices
from cyelec.spatial.router import (
    _bidirectional_dijkstra_path,
    _build_conduit_graph_with_grid,
    _nearest_target_dijkstra,
    _route_waypoints_greedy,
    build_conduit_graph,
    prepare_conduit_graph_cache,
    route_circuits,
)
from cyelec.spatial.wet_zones import compute_building_wet_zones
from cyelec.standards_loader import load_standards, resolve_standards_dir
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf
from cyelec.synth.sample_plan import build_cyprus_3bed_model

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _brute_nearest_edge(
    graph: nx.Graph,
    x: float,
    y: float,
) -> tuple[tuple[tuple[int, int], tuple[int, int]] | None, float, float]:
    """Reference NetworkX `EdgeView.__iter__` nearest-edge scan."""
    best_edge: tuple[tuple[int, int], tuple[int, int]] | None = None
    best_d_sq = float("inf")
    best_px = 0.0
    best_py = 0.0
    for u, v in graph.edges():
        d_sq, px, py = _point_to_segment_sq(x, y, u, v)
        if d_sq < best_d_sq:
            best_d_sq = d_sq
            best_edge = (u, v)
            best_px = px
            best_py = py
    return best_edge, best_px, best_py


def _canonical_kruskal_bridges(
    graph: nx.Graph,
) -> list[tuple[tuple[int, int], tuple[int, int], float]]:
    """Reference exact Euclidean MST bridge set using canonical `(d_mm, u_c, v_c)` order."""
    comps = [sorted(c) for c in nx.connected_components(graph)]
    if len(comps) <= 1:
        return []
    node_to_c = {node: cid for cid, comp in enumerate(comps) for node in comp}
    edges: list[tuple[float, tuple[int, int], tuple[int, int], int, int]] = []
    for c1 in range(len(comps)):
        for c2 in range(c1 + 1, len(comps)):
            best: tuple[float, tuple[int, int], tuple[int, int]] | None = None
            for u in comps[c1]:
                for v in comps[c2]:
                    d = math.hypot(u[0] - v[0], u[1] - v[1])
                    uc, vc = _canonical_edge(u, v)
                    if (
                        best is None
                        or d < best[0] - 1e-9
                        or (abs(d - best[0]) <= 1e-9 and (uc, vc) < (best[1], best[2]))
                    ):
                        best = (d, uc, vc)
            if best is not None:
                edges.append((best[0], best[1], best[2], c1, c2))

    def _cmp(
        a: tuple[float, tuple[int, int], tuple[int, int], int, int],
        b: tuple[float, tuple[int, int], tuple[int, int], int, int],
    ) -> int:
        if a[0] < b[0] - 1e-9:
            return -1
        if b[0] < a[0] - 1e-9:
            return 1
        return -1 if (a[1], a[2]) < (b[1], b[2]) else (1 if (a[1], a[2]) > (b[1], b[2]) else 0)

    edges.sort(key=functools.cmp_to_key(_cmp))
    parent = list(range(len(comps)))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    out: list[tuple[tuple[int, int], tuple[int, int], float]] = []
    for d, uc, vc, _, _ in edges:
        r1 = _find(node_to_c[uc])
        r2 = _find(node_to_c[vc])
        if r1 != r2:
            parent[r2] = r1
            pen = 5.0 if (d / 1000.0) > 1.5 else 1.25
            out.append((uc, vc, pen))
    return out


def _make_spec(
    cid: str,
    ib_a: float,
    *,
    fixed_phase: PhaseAssignment | None = None,
    is_three_phase: bool = False,
) -> CircuitSpec:
    watts = ib_a * 230.0
    return CircuitSpec(
        circuit_id=cid,
        description=f"Circuit {cid}",
        category=CircuitCategory.APPLIANCE,
        topology=CircuitTopology.RADIAL,
        connected_load_w=watts,
        diversity_factor=1.0,
        diversified_load_w=watts,
        power_factor=1.0,
        design_current_ib_a=ib_a,
        length_m=15.0,
        is_three_phase=is_three_phase,
        fixed_phase=fixed_phase,
    )


def _two_pass_tol_balance_oracle(
    weights: list[float],
    fixed: list[int],
) -> tuple[list[int], float, float, float]:
    """Exact two-pass `tol`-aware 3^n oracle returning `(phases, win_sp, true_min_sp, tol)`."""
    has_fixed = any(fp in (0, 1, 2) for fp in fixed)
    total = sum(weights)
    tol = max(1e-9, 1e-12 * total)
    choices = [[fp] if fp in (0, 1, 2) else [0, 1, 2] for fp in fixed]

    feasible: list[tuple[float, int, list[int]]] = []
    true_min = float("inf")
    for comb in itertools.product(*choices):
        totals = [0.0, 0.0, 0.0]
        for i, p in enumerate(comb):
            totals[p] += weights[i]
        if not has_fixed and (totals[0] + tol < totals[1] or totals[1] + tol < totals[2]):
            continue
        sp = max(totals) - min(totals)
        if sp < true_min:
            true_min = sp
        cand = list(comb)
        tie = sum((i + 1) * (p + 1) for i, p in enumerate(cand))
        feasible.append((sp, tie, cand))

    eligible = [entry for entry in feasible if entry[0] <= true_min + tol]
    assert eligible
    win_sp, _, win_p = min(eligible, key=lambda e: (e[1], e[2]))
    return win_p, win_sp, true_min, tol


def _brute_force_balance(weights: list[float], fixed: list[int]) -> list[int]:
    """Exact 3^n brute force reference minimizing `(spread, sum((i+1)*(p+1)), p)`."""
    win_p, _, _, _ = _two_pass_tol_balance_oracle(weights, fixed)
    return win_p


def _assert_routing_identical(
    lhs: tuple[list[Any], list[Any], list[Any]],
    rhs: tuple[list[Any], list[Any], list[Any]],
) -> None:
    b1, r1, f1 = lhs
    b2, r2, f2 = rhs
    assert [d.model_dump() for d in b1] == [d.model_dump() for d in b2]
    assert [rc.model_dump() for rc in r1] == [rc.model_dump() for rc in r2]
    assert [fl.model_dump() for fl in f1] == [fl.model_dump() for fl in f2]


# ---------------------------------------------------------------------------
# P1-B2: EdgeSpatialGrid & Global cKDTree Borůvka MST
# ---------------------------------------------------------------------------


def test_edge_spatial_grid_oversized_edge_does_not_disable_fast_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    g = nx.Graph()
    with pytest.raises(ValueError, match="positive"):
        EdgeSpatialGrid(g, cell_mm=0.0)

    for i in range(100):
        g.add_edge((i * 1000, 0), ((i + 1) * 1000, 0))
    huge_u, huge_v = (0, 10000), (1_000_000, 10000)
    g.add_edge(huge_u, huge_v)

    grid = EdgeSpatialGrid(g, cell_mm=2000.0)
    assert len(grid._oversized_edges) == 1

    exhaustive_calls = 0
    orig_exhaustive = grid._nearest_edge_exhaustive

    def _spy_exhaustive(graph: nx.Graph, x: float, y: float) -> Any:
        nonlocal exhaustive_calls
        exhaustive_calls += 1
        return orig_exhaustive(graph, x, y)

    monkeypatch.setattr(grid, "_nearest_edge_exhaustive", _spy_exhaustive)

    # Local edge wins without triggering exhaustive scan despite the 1,000 m edge.
    local_res = grid.nearest_edge(g, 12340.0, 250.0)
    assert local_res == _brute_nearest_edge(g, 12340.0, 250.0)
    assert exhaustive_calls == 0

    # Oversized edge wins accurately.
    huge_res = grid.nearest_edge(g, 50500.0, 9600.0)
    assert huge_res == _brute_nearest_edge(g, 50500.0, 9600.0)
    assert huge_res[0] == (huge_u, huge_v)
    assert exhaustive_calls == 0

    # Removing the oversized edge clears `_oversized_edges`.
    grid.remove_edge(huge_u, huge_v)
    g.remove_edge(huge_u, huge_v)
    assert len(grid._oversized_edges) == 0
    # Removing a missing edge is a safe no-op.
    grid.remove_edge(huge_u, huge_v)

    # Grid with ONLY an oversized edge still resolves via fast path.
    g_only = nx.Graph()
    g_only.add_edge(huge_u, huge_v)
    grid_only = EdgeSpatialGrid(g_only, cell_mm=2000.0)
    assert grid_only.nearest_edge(g_only, 400000.0, 10100.0) == _brute_nearest_edge(
        g_only, 400000.0, 10100.0
    )

    # Removing every indexed edge removes empty buckets and resets bbox.
    for u, v in list(g.edges()):
        grid.remove_edge(u, v)
    assert grid._grid == {}
    assert grid._min_gx is None and grid._max_gx is None


def test_edge_spatial_grid_dda_coverage_and_edge_cases() -> None:
    grid = EdgeSpatialGrid(nx.Graph(), cell_mm=2000.0)
    # Zero-length self-loop ignored in add_edge; direct _cells_for_edge returns single cell.
    grid.add_edge((1000, 1000), (1000, 1000))
    assert len(grid._edge_cells) == 0
    assert grid._cells_for_edge((1000, 1000), (1000, 1000)) == [(0, 0)]

    # Oversized guards for horizontal, vertical, and diagonal edges.
    assert grid._cells_for_edge((0, 0), (900_000, 0)) == []
    assert grid._cells_for_edge((0, 0), (0, 900_000)) == []
    assert grid._cells_for_edge((0, 0), (600_000, 600_000)) == []

    # 20 m diagonal: super-cover DDA visits far fewer cells than full 11x11 = 121 AABB.
    # Exact corner diagonal (100,100)->(20100,20100) crosses 10 grid corners: 1 + 10*3 = 31 cells.
    diag_corner = grid._cells_for_edge((100, 100), (20100, 20100))
    assert len(diag_corner) == 31
    assert len(diag_corner) == len(set(diag_corner))
    # Off-corner 20 m diagonal crosses 10 vertical + 10 horizontal edges: 1 + 20 = 21 cells.
    diag_offset = grid._cells_for_edge((100, 300), (20100, 20300))
    assert len(diag_offset) == 21
    assert len(diag_offset) == len(set(diag_offset))

    rng = random.Random(2026)
    test_edges: list[tuple[tuple[int, int], tuple[int, int]]] = [
        ((0, 0), (8000, 0)),
        ((8000, 0), (0, 0)),
        ((0, 0), (0, 8000)),
        ((0, 8000), (0, 0)),
        ((0, 0), (4000, 4000)),
        ((4000, 4000), (0, 0)),
        ((0, 4000), (4000, 0)),
        ((-2000, -2000), (2000, 2000)),
        ((-2000, 2000), (-4100, 1990)),
        ((2000, 0), (1990, 4000)),
        ((0, 0), (6001, 6000)),
        ((10, 10), (20, 20)),
        ((-6000, -4000), (5000, 7000)),
    ]
    for _ in range(120):
        u = (rng.randint(-20000, 20000), rng.randint(-20000, 20000))
        v = (rng.randint(-20000, 20000), rng.randint(-20000, 20000))
        test_edges.append((u, v))

    for u, v in test_edges:
        cells = grid._cells_for_edge(u, v)
        assert len(cells) == len(set(cells)), f"Duplicate cell for {(u, v)}"
        cell_set = set(cells)
        for s in range(101):
            t = s / 100.0
            px = u[0] + t * (v[0] - u[0])
            py = u[1] + t * (v[1] - u[1])
            expected_cell = (math.floor(px / 2000.0), math.floor(py / 2000.0))
            assert expected_cell in cell_set, f"Missed {expected_cell} on {(u, v)} at t={t}"


def test_edge_spatial_grid_expanding_ring_and_tie_break_parity() -> None:
    empty_g = nx.Graph()
    empty_grid = EdgeSpatialGrid(empty_g)
    assert empty_grid.nearest_edge(empty_g, 500.0, 500.0) == (None, 0.0, 0.0)

    # Collinear overlapping wall split: exact NetworkX EdgeView.__iter__ order isomorphism.
    g = nx.Graph()
    g.add_edge((0, 5500), (11200, 5500))  # node (0, 5500) gets rank 0
    g.add_edge((2750, 5500), (5500, 5500))  # node (2750, 5500) gets rank 2
    g.add_edge((0, 0), (11200, 0))
    # Ring-boundary tie pair: edge at x=4000 inserted before edge at x=2000 -> distance 1000 tie
    # from query (3000, 1000) where (3000, 1000) is in cell (1, 0) and x=4000 is on cell (2, 0).
    g.add_edge((4000, 0), (4000, 2000))
    g.add_edge((2000, 0), (2000, 2000))
    grid = EdgeSpatialGrid(g, cell_mm=2000.0)

    # Split the first edge while registering a new node BEFORE `best_proj` (mirrors router.py).
    new_dev = (1000, 5200)
    proj = (1000, 5500)
    g.add_node(new_dev)
    grid.add_node(new_dev)
    g.remove_edge((0, 5500), (11200, 5500))
    grid.remove_edge((0, 5500), (11200, 5500))
    g.add_edge((0, 5500), proj)
    g.add_edge(proj, (11200, 5500))
    grid.add_edge((0, 5500), proj)
    grid.add_edge(proj, (11200, 5500))

    queries = [
        (5280.0, 5500.0),  # r=0 interior on-wall collinear overlap after split
        (4000.0, 5500.0),  # r=0 on exact grid line (base_margin == 0)
        (3000.0, 1000.0),  # exact ring-boundary tie between x=4000 (ring 1) & x=2000 (ring 0/1)
        (500.0, -2500.0),  # r=1
        (500.0, -6500.0),  # r=3 (6.5 m)
        (500.0, -16500.0),  # r=8 (16.5 m)
        (500.0, -80000.0),  # far query forcing cap/exhaustive fallback
    ]
    for qx, qy in queries:
        expected = _brute_nearest_edge(g, qx, qy)
        assert grid.nearest_edge(g, qx, qy) == expected
        assert grid._nearest_edge_exhaustive(g, qx, qy) == expected


def test_connect_components_prim_mst_global_ckdtree_parity() -> None:
    def _run(g: nx.Graph) -> list[tuple[tuple[int, int], tuple[int, int], float]]:
        recorded: list[tuple[tuple[int, int], tuple[int, int], float]] = []

        def _add(
            graph: nx.Graph,
            u: tuple[int, int],
            v: tuple[int, int],
            *,
            penalty: float = 1.0,
            kind: str = "bridge",
        ) -> None:
            graph.add_edge(u, v, penalty=penalty, kind=kind)
            uc, vc = _canonical_edge(u, v)
            recorded.append((uc, vc, penalty))

        connect_components_prim_mst(g, _add)
        return sorted(recorded)

    # Empty & single component
    assert _run(nx.Graph()) == []
    g_single = nx.Graph()
    g_single.add_edge((0, 0), (1000, 0))
    assert _run(g_single) == []

    # 2 distant dense components (direct bit-partition path, penalty 5.0 since > 1.5 m)
    g2 = nx.Graph()
    for i in range(60):
        g2.add_edge((i * 10, 0), ((i + 1) * 10, 0))
        g2.add_edge((50000 + i * 10, 0), (50000 + (i + 1) * 10, 0))
    assert _run(g2.copy()) == sorted(_canonical_kruskal_bridges(g2))
    assert _run(g2)[0][2] == 5.0

    # Equal-distance 4-node square (<= 1.5 m -> penalty 1.25; lexicographic tie-break)
    g_sq = nx.Graph()
    for pt in ((0, 0), (1000, 0), (0, 1000), (1000, 1000)):
        g_sq.add_node(pt)
    sq_bridges = _run(g_sq.copy())
    assert sq_bridges == sorted(_canonical_kruskal_bridges(g_sq))
    assert all(pen == 1.25 for _, _, pen in sq_bridges)

    # 3 components (exercises non-symmetric bit-partition when num_active == 3)
    g3 = nx.Graph()
    g3.add_node((0, 0))
    g3.add_node((1500, 0))  # exact 1.5 m boundary -> penalty 1.25
    g3.add_node((3010, 0))  # 1.51 m -> penalty 5.0
    b3 = _run(g3.copy())
    assert b3 == sorted(_canonical_kruskal_bridges(g3))
    assert [pen for _, _, pen in b3] == [1.25, 5.0]

    # 5 components with a 150-node dense island forcing pending fallback beyond k=128
    g_dense = nx.Graph()
    for i in range(150):
        g_dense.add_edge((i * 10, 0), ((i + 1) * 10, 0))
    for k in range(1, 5):
        g_dense.add_node((30000 + k * 2000, 5000 * (k % 2)))
    assert _run(g_dense.copy()) == sorted(_canonical_kruskal_bridges(g_dense))

    # 80 random islands: exact set parity + connectivity
    rng = random.Random(42)
    g80 = nx.Graph()
    for idx in range(80):
        ox = (idx % 10) * 4000 + rng.randint(0, 800) * 10
        oy = (idx // 10) * 4000 + rng.randint(0, 800) * 10
        g80.add_edge((ox, oy), (ox + 1000, oy))
        g80.add_edge((ox + 1000, oy), (ox + 1000, oy + 1000))
    expected_80 = sorted(_canonical_kruskal_bridges(g80))
    actual_80 = _run(g80)
    assert nx.is_connected(g80)
    assert actual_80 == expected_80


# ---------------------------------------------------------------------------
# P1-B1, P1-B1b, P1-B3: Router Dijkstra ties, grid sync, incremental cache
# ---------------------------------------------------------------------------


def test_nearest_target_dijkstra_returns_path_and_preserves_ties() -> None:
    g = nx.Graph()
    # Symmetric rectangle reproducing 2-ULP forward summation drift (like apartment_3bed C12)
    g.add_edge((0, 0), (0, 4000), weight=4.0)
    g.add_edge((0, 4000), (2750, 4000), weight=2.75)
    g.add_edge((2750, 4000), (5000, 4000), weight=2.25)
    g.add_edge((5000, 4000), (8750, 4000), weight=3.75 + 3.55e-15)
    g.add_edge((0, 0), (5000, 0), weight=5.0)
    g.add_edge((5000, 0), (8750, 0), weight=3.75)
    g.add_edge((8750, 0), (8750, 4000), weight=4.0)
    g.add_edge((8750, 4000), (12000, 4000), weight=3.25)
    # Isolated component for unreachable test
    g.add_node((99000, 99000))

    # start in target_set
    assert _nearest_target_dijkstra(g, (0, 0), {(0, 0)}) == ((0, 0), [(0, 0)])
    assert _nearest_target_dijkstra(g, (0, 0), {(0, 0), (8750, 4000)}) == ((0, 0), [(0, 0)])

    # Single target uses bidirectional Dijkstra matching nx.shortest_path
    t_one, p_one = _nearest_target_dijkstra(g, (0, 0), {(8750, 4000)})
    assert t_one == (8750, 4000)
    assert p_one == nx.shortest_path(g, (0, 0), (8750, 4000), weight="weight")

    # Multi-target tied rectangle resolves identically to nx.shortest_path
    t_multi, p_multi = _nearest_target_dijkstra(g, (0, 0), {(8750, 4000), (12000, 4000)})
    assert t_multi == (8750, 4000)
    assert p_multi == nx.shortest_path(g, (0, 0), (8750, 4000), weight="weight")

    # Unreachable target returns (min_target, [])
    assert _nearest_target_dijkstra(g, (0, 0), {(99000, 99000)}) == ((99000, 99000), [])
    assert _nearest_target_dijkstra(g, (0, 0), {(99000, 99000), (99990, 99000)}) == (
        (99000, 99000),
        [],
    )

    # RING_FINAL return leg included by _route_waypoints_greedy
    legs = _route_waypoints_greedy(
        g, (0, 0), frozenset({(8750, 4000), (12000, 4000)}), is_ring_final=True
    )
    assert len(legs) == 3
    assert legs[0][0] == (0, 0)
    assert legs[-1][-1] == (0, 0)

    with pytest.raises(nx.NetworkXNoPath):
        _route_waypoints_greedy(g, (0, 0), frozenset({(99000, 99000)}), is_ring_final=False)

    with pytest.raises(nx.NodeNotFound):
        _bidirectional_dijkstra_path(g, (12345, 0), (0, 0))
    with pytest.raises(nx.NodeNotFound):
        _bidirectional_dijkstra_path(g, (0, 0), (12345, 0))

    g_neg = nx.Graph()
    g_neg.add_edge((0, 0), (10, 0), weight=-1.0)
    g_neg.add_edge((10, 0), (20, 0), weight=1.0)
    with pytest.raises(ValueError, match="negative weights"):
        _bidirectional_dijkstra_path(g_neg, (0, 0), (20, 0))


def test_build_conduit_graph_signature_and_bridge_grid_sync() -> None:
    # Build two detached clusters with >= 64 edges total so EdgeSpatialGrid activates.
    rooms: list[Room] = []
    for idx in range(6):
        ox = idx * 3000.0
        rooms.append(
            Room(
                id=f"R{idx}",
                raw_label=f"Bedroom {idx}",
                normalized_type=RoomType.BEDROOM,
                floor="GF",
                polygon_mm=[
                    Point2D(x_mm=ox, y_mm=0.0),
                    Point2D(x_mm=ox + 2800.0, y_mm=0.0),
                    Point2D(x_mm=ox + 2800.0, y_mm=3000.0),
                    Point2D(x_mm=ox, y_mm=3000.0),
                ],
                area_m2=8.4,
                ceiling_height_mm=2900.0,
            )
        )
    # Far detached wing at x = 30000 creates a long bridge across (17800, 0) <-> (30000, 0)
    rooms.append(
        Room(
            id="RWING",
            raw_label="Wing Bedroom",
            normalized_type=RoomType.BEDROOM,
            floor="GF",
            polygon_mm=[
                Point2D(x_mm=30000.0, y_mm=0.0),
                Point2D(x_mm=33000.0, y_mm=0.0),
                Point2D(x_mm=33000.0, y_mm=3000.0),
                Point2D(x_mm=30000.0, y_mm=3000.0),
            ],
            area_m2=9.0,
            ceiling_height_mm=2900.0,
        )
    )
    base = build_cyprus_3bed_model()
    building = base.model_copy(
        update={
            "project_name": "BridgeSyncTest",
            "total_floor_area_m2": sum(r.area_m2 for r in rooms),
            "rooms": rooms,
            "walls": [
                WallSegment(
                    id="W1",
                    start=Point2D(x_mm=0.0, y_mm=0.0),
                    end=Point2D(x_mm=2800.0, y_mm=0.0),
                )
            ],
            "doors": [],
            "windows": [],
            "sub_boards": [],
            "db_anchor": base.db_anchor.model_copy(
                update={"id": "DB1", "location_mm": Point2D(x_mm=100.0, y_mm=100.0)}
            ),
        }
    )

    # Backward-compatible 3-tuple signature
    three = build_conduit_graph(building, [])
    assert len(three) == 3

    graph, _db_node, _dev_nodes, edge_grid = _build_conduit_graph_with_grid(building, [])
    assert edge_grid is not None
    bridge_edges = [
        _canonical_edge(u, v) for u, v, d in graph.edges(data=True) if d.get("kind") == "bridge"
    ]
    assert bridge_edges
    for key in bridge_edges:
        assert key in edge_grid._edge_cells

    # Query midpoint of the 17800..30000 bridge: grid must snap directly to the bridge edge.
    nearest, px, _py = edge_grid.nearest_edge(graph, 23900.0, 50.0)
    assert nearest is not None
    assert _canonical_edge(nearest[0], nearest[1]) in bridge_edges
    assert px == pytest.approx(23900.0)


def test_route_circuits_incremental_cache_parity_with_renumbering_and_subboards() -> None:
    std = load_standards()
    building = build_cyprus_3bed_model()
    wet_zones = compute_building_wet_zones(building, std)
    devices, _ = place_electrical_devices(building, wet_zones, std)
    specs = generate_circuits(building, std)

    cache = prepare_conduit_graph_cache(building, devices)
    res_init_cached = route_circuits(building, specs, devices, graph_cache=cache)
    res_init_fresh = route_circuits(building, specs, devices)
    _assert_routing_identical(res_init_cached, res_init_fresh)

    # Verify list isolation on RoutedCircuit.segments (mutating caller list does not poison cache)
    saved_seg_count = len(res_init_cached[1][0].segments)
    res_init_cached[1][0].segments.clear()
    res_repeat = route_circuits(building, specs, devices, graph_cache=cache)
    assert len(res_repeat[1][0].segments) == saved_seg_count

    # Simulate split + circuit renumbering (C1..CN shifted); verify cache reuse & exact parity.
    routed_len = {rc.circuit_id: rc.total_routed_length_m for rc in res_repeat[1]}
    specs_split, _, did_split = split_oversized_routed_circuits(building, specs, routed_len, std)
    if not did_split:
        # Force deterministic renumbering + duplicate key removal/addition
        specs_split = [
            s.model_copy(update={"circuit_id": f"C{i + 1}"}) for i, s in enumerate(specs[1:])
        ] + [specs[0].model_copy(update={"circuit_id": f"C{len(specs)}"})]
    cached_keys_before = set(cache.route_cache.keys())
    res_split_cached = route_circuits(building, specs_split, devices, graph_cache=cache)
    res_split_fresh = route_circuits(building, specs_split, devices)
    _assert_routing_identical(res_split_cached, res_split_fresh)
    assert len(cached_keys_before & set(cache.route_cache.keys())) >= len(specs) - 2

    # Append a custom sub-board on the midpoint of an active routed segment (edge split!).
    assert cache.edge_grid is not None
    active_seg: Any = None
    split_u: tuple[int, int] = (0, 0)
    split_v: tuple[int, int] = (0, 0)
    mid_pt = Point2D(x_mm=0.0, y_mm=0.0)
    for rc in res_split_cached[1]:
        for seg in rc.segments:
            if seg.length_m < 0.4:
                continue
            cand_u = (round(seg.start_mm.x_mm / 10.0) * 10, round(seg.start_mm.y_mm / 10.0) * 10)
            cand_v = (round(seg.end_mm.x_mm / 10.0) * 10, round(seg.end_mm.y_mm / 10.0) * 10)
            cand_mid = Point2D(
                x_mm=(seg.start_mm.x_mm + seg.end_mm.x_mm) / 2.0,
                y_mm=(seg.start_mm.y_mm + seg.end_mm.y_mm) / 2.0,
            )
            hit_edge, _, _ = cache.edge_grid.nearest_edge(cache.graph, cand_mid.x_mm, cand_mid.y_mm)
            if hit_edge is not None and _canonical_edge(*hit_edge) == _canonical_edge(
                cand_u, cand_v
            ):
                active_seg = seg
                split_u, split_v, mid_pt = cand_u, cand_v, cand_mid
                break
        if active_seg is not None:
            break
    assert active_seg is not None
    assert (split_u, split_v) in cache.segment_cache
    preserved_seg_key = next(
        k
        for k in cache.segment_cache
        if k not in ((split_u, split_v), (split_v, split_u))
    )
    preserved_seg_obj = cache.segment_cache[preserved_seg_key]
    sb_new = SubBoardSpec(
        board_id="SDB-CUSTOM",
        floor=building.rooms[0].floor,
        parent_board_id=building.db_anchor.id,
        location_mm=mid_pt,
        submain_length_m=8.0,
        is_three_phase=False,
    )
    graph_id_before = id(cache.graph)
    grid_id_before = id(cache.edge_grid)
    pt_cache_id_before = id(cache.point_cache)
    b_with_sb = building.model_copy(update={"sub_boards": [*building.sub_boards, sb_new]})
    specs_reparented = [
        s.model_copy(update={"board_id": "SDB-CUSTOM"}) if i == 0 else s
        for i, s in enumerate(specs_split)
    ]
    res_sb_add_cached = route_circuits(b_with_sb, specs_reparented, devices, graph_cache=cache)
    res_sb_add_fresh = route_circuits(b_with_sb, specs_reparented, devices)
    _assert_routing_identical(res_sb_add_cached, res_sb_add_fresh)
    assert "SDB-CUSTOM" in cache.sub_board_nodes
    # Graph, EdgeSpatialGrid, point_cache & un-split segments remain hoisted; split edge evicted.
    assert id(cache.graph) == graph_id_before
    assert id(cache.edge_grid) == grid_id_before
    assert id(cache.point_cache) == pt_cache_id_before
    assert not cache.graph.has_edge(split_u, split_v)
    assert (split_u, split_v) not in cache.segment_cache
    assert (split_v, split_u) not in cache.segment_cache
    assert cache.segment_cache[preserved_seg_key] is preserved_seg_obj

    # Appending a sub-board snapping onto an existing vertex retains 100% of route_cache entries.
    entries_before_existing = dict(cache.route_cache)
    sb_existing = SubBoardSpec(
        board_id="SDB-EXISTING",
        floor=building.rooms[0].floor,
        parent_board_id=building.db_anchor.id,
        location_mm=building.db_anchor.location_mm,
        submain_length_m=1.0,
        is_three_phase=False,
    )
    b_with_existing_sb = b_with_sb.model_copy(
        update={"sub_boards": [*b_with_sb.sub_boards, sb_existing]}
    )
    res_exist_cached = route_circuits(
        b_with_existing_sb, specs_reparented, devices, graph_cache=cache
    )
    res_exist_fresh = route_circuits(b_with_existing_sb, specs_reparented, devices)
    _assert_routing_identical(res_exist_cached, res_exist_fresh)
    assert all(
        cache.route_cache[k] is v for k, v in entries_before_existing.items()
    )

    # Delete the custom sub-board: cache must rebuild IN-PLACE retaining caller's object identity!
    cache_id = id(cache)
    res_sb_del_cached = route_circuits(building, specs_split[:-1], devices, graph_cache=cache)
    res_sb_del_fresh = route_circuits(building, specs_split[:-1], devices)
    assert id(cache) == cache_id
    assert "SDB-CUSTOM" not in cache.sub_board_nodes
    _assert_routing_identical(res_sb_del_cached, res_sb_del_fresh)

    # Zero-count edges must never remain in edge_circuit_counts.
    assert all(cnt > 0 for cnt in cache.edge_circuit_counts.values())


def _build_seven_wall_equal_branch_building(extra_rooms: list[Room] | None = None) -> BuildingModel:
    walls = [
        WallSegment(id="W1", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=0, y_mm=1000)),
        WallSegment(id="W2", start=Point2D(x_mm=0, y_mm=1000), end=Point2D(x_mm=500, y_mm=1000)),
        WallSegment(id="W3", start=Point2D(x_mm=500, y_mm=1000), end=Point2D(x_mm=4000, y_mm=1000)),
        WallSegment(id="W4", start=Point2D(x_mm=4000, y_mm=1000), end=Point2D(x_mm=4000, y_mm=0)),
        WallSegment(id="W5", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=0, y_mm=-1000)),
        WallSegment(id="W6", start=Point2D(x_mm=0, y_mm=-1000), end=Point2D(x_mm=4000, y_mm=-1000)),
        WallSegment(id="W7", start=Point2D(x_mm=4000, y_mm=-1000), end=Point2D(x_mm=4000, y_mm=0)),
    ]
    room = Room(
        id="R0",
        raw_label="R0",
        normalized_type=RoomType.BEDROOM,
        floor="GF",
        area_m2=4.0,
        polygon_mm=[
            Point2D(x_mm=20000, y_mm=20000),
            Point2D(x_mm=22000, y_mm=20000),
            Point2D(x_mm=22000, y_mm=22000),
            Point2D(x_mm=20000, y_mm=22000),
        ],
    )
    rooms = [room, *(extra_rooms or [])]
    return BuildingModel(
        project_name="SevenWallParity",
        building_type=BuildingType.APARTMENT_3BED_PLUS,
        total_floor_area_m2=4.0,
        rooms=rooms,
        walls=walls,
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=0, y_mm=0)),
    )


def _mk_socket_dev(dev_id: str, x_mm: float, y_mm: float) -> PlacedDevice:
    return PlacedDevice(
        device_id=dev_id,
        room_id="R0",
        device_type=DeviceType.SOCKET_TWIN,
        label=dev_id,
        location_mm=Point2D(x_mm=x_mm, y_mm=y_mm),
        mounting_height_mm=450.0,
    )


def _mk_radial_spec(cid: str, room_ids: list[str] | None = None) -> CircuitSpec:
    return CircuitSpec(
        circuit_id=cid,
        description=cid,
        category=CircuitCategory.SOCKET_RADIAL,
        topology=CircuitTopology.RADIAL,
        connected_load_w=1000.0,
        diversity_factor=1.0,
        diversified_load_w=1000.0,
        power_factor=1.0,
        design_current_ib_a=4.35,
        length_m=10.0,
        room_ids=room_ids if room_ids is not None else ["R0"],
        board_id="DB1",
    )


def test_route_circuits_p1_b1b_equal_weight_trunk_and_leaf_parity() -> None:
    # Finding 6B: unused equal-weight edge split must not leave stale trunk count (4 vs 1) or flag.
    b1 = _build_seven_wall_equal_branch_building()
    devs = [
        _mk_socket_dev("DE", 4000, 0),
        _mk_socket_dev("DA1", 500, 1000),
        _mk_socket_dev("DA2", 500, 1000),
        _mk_socket_dev("DA3", 500, 1000),
    ]
    specs = [_mk_radial_spec(f"C{i}") for i in range(1, 5)]
    emap = {"DE": "C1", "DA1": "C2", "DA2": "C3", "DA3": "C4"}

    cache = prepare_conduit_graph_cache(b1, devs)
    _, rc_init, fl_init = route_circuits(
        b1, specs, devs, explicit_circuit_map=emap, graph_cache=cache
    )
    assert rc_init[0].max_parallel_circuits_on_trunk == 4
    assert [f.code for f in fl_init] == ["CONDUIT_TRUNK_GROUPING_ADVISORY"]

    graph_id = id(cache.graph)
    pt_id = id(cache.point_cache)
    b2 = b1.model_copy(
        update={
            "sub_boards": [
                SubBoardSpec(
                    board_id="SB_NEW",
                    floor="GF",
                    location_mm=Point2D(x_mm=4000, y_mm=-500),
                    submain_length_m=10.0,
                )
            ]
        }
    )
    res_cached = route_circuits(b2, specs, devs, explicit_circuit_map=emap, graph_cache=cache)
    res_fresh = route_circuits(b2, specs, devs, explicit_circuit_map=emap, graph_cache=None)
    _assert_routing_identical(res_cached, res_fresh)
    assert res_cached[1][0].max_parallel_circuits_on_trunk == 1
    assert res_cached[2] == []
    assert id(cache.graph) == graph_id
    assert id(cache.point_cache) == pt_id
    assert ((4000, -1000), (4000, 0)) not in cache.segment_cache
    assert ((4000, 0), (4000, -1000)) not in cache.segment_cache

    # Finding 6C: degree-1 leaf sub-board at (-100, 0) (split_edge=None) flips bidir turn parity.
    leaf_walls = [
        WallSegment(id="L1", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=0, y_mm=1000)),
        WallSegment(id="L2", start=Point2D(x_mm=0, y_mm=1000), end=Point2D(x_mm=500, y_mm=1000)),
        WallSegment(id="L3", start=Point2D(x_mm=500, y_mm=1000), end=Point2D(x_mm=4000, y_mm=1000)),
        WallSegment(id="L4", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=0, y_mm=-1000)),
        WallSegment(id="L5", start=Point2D(x_mm=0, y_mm=-1000), end=Point2D(x_mm=3500, y_mm=-1000)),
        WallSegment(
            id="L6", start=Point2D(x_mm=3500, y_mm=-1000), end=Point2D(x_mm=4000, y_mm=-1000)
        ),
        WallSegment(id="L7", start=Point2D(x_mm=4000, y_mm=-1000), end=Point2D(x_mm=4000, y_mm=0)),
        WallSegment(id="L8", start=Point2D(x_mm=4000, y_mm=1000), end=Point2D(x_mm=4000, y_mm=0)),
    ]
    b_leaf_1 = b1.model_copy(update={"walls": leaf_walls})
    leaf_devs = [_mk_socket_dev("D1", 4000, 0)]
    leaf_specs = [_mk_radial_spec("C1")]
    leaf_emap = {"D1": "C1"}
    leaf_cache = prepare_conduit_graph_cache(b_leaf_1, leaf_devs)
    route_circuits(
        b_leaf_1, leaf_specs, leaf_devs, explicit_circuit_map=leaf_emap, graph_cache=leaf_cache
    )
    b_leaf_2 = b_leaf_1.model_copy(
        update={
            "sub_boards": [
                SubBoardSpec(
                    board_id="SB_LEAF",
                    floor="GF",
                    location_mm=Point2D(x_mm=-100, y_mm=0),
                    submain_length_m=5.0,
                )
            ]
        }
    )
    res_leaf_cached = route_circuits(
        b_leaf_2, leaf_specs, leaf_devs, explicit_circuit_map=leaf_emap, graph_cache=leaf_cache
    )
    res_leaf_fresh = route_circuits(
        b_leaf_2, leaf_specs, leaf_devs, explicit_circuit_map=leaf_emap, graph_cache=None
    )
    _assert_routing_identical(res_leaf_cached, res_leaf_fresh)
    assert [s.edge_key for s in res_leaf_cached[1][0].segments] == [
        "0,0->0,1000",
        "0,1000->500,1000",
        "500,1000->4000,1000",
        "4000,0->4000,1000",
    ]

    # Pre-existing projection node (best_proj_existed=True) evicts replaced half-edges too.
    chord_walls = [
        WallSegment(id="CH1", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=2000, y_mm=0)),
        WallSegment(id="CH2", start=Point2D(x_mm=0, y_mm=0), end=Point2D(x_mm=1000, y_mm=0)),
        WallSegment(id="CH3", start=Point2D(x_mm=1000, y_mm=0), end=Point2D(x_mm=2000, y_mm=0)),
    ]
    b_chord = b1.model_copy(update={"walls": chord_walls})
    chord_devs = [_mk_socket_dev("DC", 2000, 0)]
    chord_cache = prepare_conduit_graph_cache(b_chord, chord_devs)
    route_circuits(
        b_chord, [_mk_radial_spec("C1")], chord_devs, explicit_circuit_map={"DC": "C1"},
        graph_cache=chord_cache,
    )
    # Seed half-edge segment_cache entry and verify split at pre-existing (1000, 0) purges it.
    sentinel = (1.0, "0,0->1000,0", chord_cache.segment_cache[((0, 0), (2000, 0))][2])
    chord_cache.segment_cache[((0, 0), (1000, 0))] = sentinel
    b_chord_2 = b_chord.model_copy(
        update={
            "sub_boards": [
                SubBoardSpec(
                    board_id="SB_CHORD",
                    floor="GF",
                    location_mm=Point2D(x_mm=1000, y_mm=200),
                    submain_length_m=3.0,
                )
            ]
        }
    )
    res_ch_c = route_circuits(
        b_chord_2, [_mk_radial_spec("C1")], chord_devs, explicit_circuit_map={"DC": "C1"},
        graph_cache=chord_cache,
    )
    res_ch_f = route_circuits(
        b_chord_2, [_mk_radial_spec("C1")], chord_devs, explicit_circuit_map={"DC": "C1"},
        graph_cache=None,
    )
    _assert_routing_identical(res_ch_c, res_ch_f)
    assert chord_cache.segment_cache.get(((0, 0), (1000, 0))) is not sentinel


def test_route_circuits_p1_b1b_intracall_fallback_centroid_and_dup_key() -> None:
    # Finding 6D: < 10 mm room fallback centroid splits an unused equal-weight edge mid-call.
    # C3 shares C1's RouteCacheKey and must re-route on the post-split graph even with cache=None.
    r_tiny = Room(
        id="RTINY",
        raw_label="RTINY",
        normalized_type=RoomType.STORAGE,
        floor="GF",
        area_m2=0.01,
        polygon_mm=[
            Point2D(x_mm=3999, y_mm=-501),
            Point2D(x_mm=4001, y_mm=-501),
            Point2D(x_mm=4001, y_mm=-499),
            Point2D(x_mm=3999, y_mm=-499),
        ],
    )
    bldg = _build_seven_wall_equal_branch_building(extra_rooms=[r_tiny])
    devs = [
        _mk_socket_dev("D1", 4000, 0),
        _mk_socket_dev("D3", 4000, 0),
        _mk_socket_dev("D4", 4000, 0),
    ]
    specs = [
        _mk_radial_spec("C1"),
        _mk_radial_spec("C2", room_ids=["RTINY"]),
        _mk_radial_spec("C3"),
        _mk_radial_spec("C4"),
    ]
    emap = {"D1": "C1", "D3": "C3", "D4": "C4"}

    # Uncached call (`graph_cache=None`): C1 pre-split (y=+1000), C3/C4 post-split (y=-1000).
    res_none = route_circuits(bldg, specs, devs, explicit_circuit_map=emap, graph_cache=None)
    c1_edges = {s.edge_key for s in res_none[1][0].segments}
    c3_edges = {s.edge_key for s in res_none[1][2].segments}
    c4_edges = {s.edge_key for s in res_none[1][3].segments}
    assert "0,1000->500,1000" in c1_edges
    assert "0,-1000->4000,-1000" in c3_edges
    assert c4_edges == c3_edges

    # Cached call matches uncached identically, resets transient route state, and flags rebuild.
    cache = prepare_conduit_graph_cache(bldg, devs)
    cache_id = id(cache)
    res_cached = route_circuits(bldg, specs, devs, explicit_circuit_map=emap, graph_cache=cache)
    _assert_routing_identical(res_cached, res_none)
    assert cache.has_fallback_mutation is True
    assert cache.route_cache == {}

    # Subsequent call without fallback circuit rebuilds in-place, purging (4000, -500).
    # Also test 4 duplicate RouteCacheKeys emitting & then clearing trunk grouping advisory.
    dup_devs = [_mk_socket_dev(f"DD{i}", 4000, 0) for i in range(1, 5)]
    dup_specs = [_mk_radial_spec(f"C{i}") for i in range(1, 5)]
    dup_emap = {f"DD{i}": f"C{i}" for i in range(1, 5)}
    res_after_c = route_circuits(
        bldg, dup_specs[:3], devs, explicit_circuit_map={"D1": "C1", "D3": "C2", "D4": "C3"},
        graph_cache=cache,
    )
    res_after_f = route_circuits(
        bldg, dup_specs[:3], devs, explicit_circuit_map={"D1": "C1", "D3": "C2", "D4": "C3"},
        graph_cache=None,
    )
    assert id(cache) == cache_id
    assert cache.has_fallback_mutation is False
    assert (4000, -500) not in cache.graph
    _assert_routing_identical(res_after_c, res_after_f)

    dup_cache = prepare_conduit_graph_cache(bldg, dup_devs)
    _, rc_dup4, fl_dup4 = route_circuits(
        bldg, dup_specs, dup_devs, explicit_circuit_map=dup_emap, graph_cache=dup_cache
    )
    assert len(dup_cache.route_cache) == 1
    assert all(rc.max_parallel_circuits_on_trunk == 4 for rc in rc_dup4)
    assert [f.code for f in fl_dup4] == ["CONDUIT_TRUNK_GROUPING_ADVISORY"]
    _, rc_dup3, fl_dup3 = route_circuits(
        bldg, dup_specs[:3], dup_devs, explicit_circuit_map=dup_emap, graph_cache=dup_cache
    )
    assert all(rc.max_parallel_circuits_on_trunk == 3 for rc in rc_dup3)
    assert fl_dup3 == []


def test_route_circuits_p1_b1b_villa_2storey_midpoint_parity(tmp_path: Path) -> None:
    # Finding 6A: real golden villa_2storey wall midpoints (8000, 5880) and (8000, 9400).
    standards = load_standards()
    dxf = tmp_path / "villa_2storey.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, out_dxf=dxf)
    bldg, _ = ingest_dxf(dxf, standards=standards)
    devs, _ = place_electrical_devices(
        bldg,
        compute_building_wet_zones(bldg, standards),
        standards,
        brief=ResidentialSystemsBrief(),
    )
    specs = generate_circuits(bldg, standards)

    for y_mm in (5880.0, 9400.0):
        cache = prepare_conduit_graph_cache(bldg, devs)
        route_circuits(bldg, specs, devs, graph_cache=cache)
        sb = SubBoardSpec(
            board_id="SB_MID",
            floor="GF",
            location_mm=Point2D(x_mm=8000.0, y_mm=y_mm),
            submain_length_m=10.0,
        )
        b2 = bldg.model_copy(update={"sub_boards": [*bldg.sub_boards, sb]})
        res_cached = route_circuits(b2, specs, devs, graph_cache=cache)
        res_fresh = route_circuits(b2, specs, devs, graph_cache=None)
        _assert_routing_identical(res_cached, res_fresh)
        c7_c = next(rc for rc in res_cached[1] if rc.circuit_id == "C7")
        c7_f = next(rc for rc in res_fresh[1] if rc.circuit_id == "C7")
        assert len(c7_c.segments) == len(c7_f.segments)
        assert cache.edge_circuit_counts == {
            e: cnt
            for e, cnt in cache.edge_circuit_counts.items()
            if cnt > 0
        }


# ---------------------------------------------------------------------------
# P1-D1: Exact Pruned BnB (n <= 14) & Sparse CSC HiGHS MILP (n > 14)
# ---------------------------------------------------------------------------


def test_balancer_bnb_exact_parity_vs_brute_force() -> None:
    rng = random.Random(20261206)
    phase_idx = {PhaseAssignment.L1: 0, PhaseAssignment.L2: 1, PhaseAssignment.L3: 2}
    phase_enums = (PhaseAssignment.L1, PhaseAssignment.L2, PhaseAssignment.L3)

    for case in range(100):
        n = rng.randint(1, 7)
        mode = case % 4
        if mode == 0:
            weights = [round(rng.uniform(0.5, 25.0), 2) for _ in range(n)]
        elif mode == 1:
            pool = [round(rng.uniform(2.0, 15.0), 1) for _ in range(max(1, n // 2))]
            weights = [rng.choice(pool) for _ in range(n)]
        elif mode == 2:
            weights = [round(10.0 + rng.uniform(0.01, 0.15), 2) for _ in range(n)]
        else:
            weights = [10.0] * n

        use_fixed = (case % 3) == 0
        fixed = [
            rng.choice([0, 1, 2]) if (use_fixed and rng.random() < 0.35) else -1 for _ in range(n)
        ]
        specs = [
            _make_spec(f"C{i + 1}", w, fixed_phase=phase_enums[fp] if fp >= 0 else None)
            for i, (w, fp) in enumerate(zip(weights, fixed, strict=True))
        ]
        if case % 5 == 0:
            specs.append(_make_spec("TP1", round(rng.uniform(10.0, 120.0), 2), is_three_phase=True))

        res = balance_three_phase_loads(specs)
        assert res.solver_status == "optimal"
        actual = [phase_idx[res.assignments[f"C{i + 1}"]] for i in range(n)]
        expected = _brute_force_balance(weights, fixed)
        assert actual == expected, f"Mismatch on case {case}: w={weights}, fixed={fixed}"


def test_balancer_bnb_near_equal_tol_frontier_and_seed_invariance() -> None:
    # Regression for Finding F-01: two-sided tol window on near-equal 10.0 + k*1e-10 inputs.
    phase_idx = {PhaseAssignment.L1: 0, PhaseAssignment.L2: 1, PhaseAssignment.L3: 2}
    phase_enums = (PhaseAssignment.L1, PhaseAssignment.L2, PhaseAssignment.L3)
    rng = random.Random(20261206)

    cases: list[tuple[str, list[float], list[int]]] = [
        ("near_eq_asc_e1e-10_n7", [10.0 + i * 1e-10 for i in range(7)], [-1] * 7),
        ("near_eq_asc_e1e-10_n8", [10.0 + i * 1e-10 for i in range(8)], [-1] * 8),
        ("near_eq_asc_e5e-10_n7", [10.0 + i * 5e-10 for i in range(7)], [-1] * 7),
        ("near_eq_asc_e5e-10_n8", [10.0 + i * 5e-10 for i in range(8)], [-1] * 8),
        (
            "near_eq_rand_30",
            [
                10.0 + 2e-10,
                10.0 + 1e-10,
                10.0 + 3e-10,
                10.0 + 7e-10,
                10.0 + 7e-10,
                10.0 + 2e-10,
                10.0 + 3e-10,
            ],
            [-1] * 7,
        ),
        ("scale_10_1p24e10_n7", [10.0 + i * 1.24e-10 for i in range(7)], [-1] * 7),
        ("big_scale_1e4_n7", [10000.0 + i * 1e-8 for i in range(7)], [-1] * 7),
        (
            "near_eq_fixed_n7",
            [10.0 + i * 1e-10 for i in range(7)],
            [2, -1, -1, 0, -1, -1, -1],
        ),
    ]
    for idx in range(20):
        n = rng.randint(5, 7)
        eps = rng.choice([1e-10, 2e-10, 5e-10, 1e-9])
        ws = [10.0 + rng.randint(0, 8) * eps for _ in range(n)]
        cases.append((f"rand_near_eq_{idx}", ws, [-1] * n))

    for name, weights, fixed in cases:
        exp_p, exp_sp, true_min_sp, tol = _two_pass_tol_balance_oracle(weights, fixed)
        seed = [fp if fp in (0, 1, 2) else (i % 3) for i, fp in enumerate(fixed)]
        got_p, ret_sp = _solve_exact_bnb(weights, fixed, seed)
        actual_sp = _relative_spread(got_p, weights)
        assert ret_sp == actual_sp, f"{name}: ret_sp={ret_sp} != actual_sp={actual_sp}"
        assert actual_sp <= true_min_sp + tol, f"{name}: excess={actual_sp - true_min_sp}"
        assert got_p == exp_p, f"{name}: got={got_p} expected={exp_p}"
        assert ret_sp == exp_sp, f"{name}: ret_sp={ret_sp} expected={exp_sp}"

        specs = [
            _make_spec(f"C{i + 1}", w, fixed_phase=phase_enums[fp] if fp >= 0 else None)
            for i, (w, fp) in enumerate(zip(weights, fixed, strict=True))
        ]
        res = balance_three_phase_loads(specs)
        assert res.solver_status == "optimal"
        pub_p = [phase_idx[res.assignments[f"C{i + 1}"]] for i in range(len(weights))]
        assert pub_p == exp_p, f"{name} public API mismatch: {pub_p} != {exp_p}"

    # Seed invariance across diverse valid lpt_chosen initializations.
    seed_cases = [
        [10.000000001, 10.000000002, 10.000000002, 10.0000000005, 10.0],
        [10.0 + 1e-9, 10.0, 10.0 + 1e-9, 10.0 + 1e-9, 10.0 + 1e-9, 10.0 + 2e-9, 10.0 + 1e-9],
        [10.0, 10.0 + 2e-10, 10.0 + 6e-10, 10.0, 10.0 + 6e-10, 10.0 + 2e-10, 10.0],
        [10.0 + i * 1e-10 for i in range(7)],
    ]
    for ws in seed_cases:
        n = len(ws)
        fixed = [-1] * n
        exp_p, exp_sp, _, _ = _two_pass_tol_balance_oracle(ws, fixed)
        seeds = [
            [0] * n,
            [i % 3 for i in range(n)],
            [(2 - i) % 3 for i in range(n)],
            *[[rng.randint(0, 2) for _ in range(n)] for _ in range(12)],
        ]
        outcomes = {
            (tuple(p), sp)
            for s in seeds
            for p, sp in [_solve_exact_bnb(ws, fixed, s)]
        }
        assert outcomes == {(tuple(exp_p), exp_sp)}, f"Seed variance for {ws}: {outcomes}"


def test_balancer_bnb_edge_cases() -> None:
    # n == 0 (3P only)
    res_0 = balance_three_phase_loads([_make_spec("TP1", 20.0, is_three_phase=True)])
    assert res_0.solver_status == "trivial_no_1p_circuits"
    assert res_0.imbalance_a == 0.0

    # n == 1 and n == 2
    res_1 = balance_three_phase_loads([_make_spec("C1", 15.5)])
    assert res_1.solver_status == "optimal"
    assert res_1.assignments["C1"] == PhaseAssignment.L1

    res_2 = balance_three_phase_loads([_make_spec("C1", 10.0), _make_spec("C2", 6.0)])
    assert res_2.solver_status == "optimal"
    assert res_2.assignments == {"C1": PhaseAssignment.L1, "C2": PhaseAssignment.L2}

    # All fixed (m == 0)
    res_fixed = balance_three_phase_loads(
        [
            _make_spec("C1", 12.0, fixed_phase=PhaseAssignment.L3),
            _make_spec("C2", 8.0, fixed_phase=PhaseAssignment.L2),
        ]
    )
    assert res_fixed.solver_status == "optimal"
    assert res_fixed.assignments == {"C1": PhaseAssignment.L3, "C2": PhaseAssignment.L2}

    # fixed_phase=THREE_PHASE on a 1P circuit is treated as unassigned/free
    res_tp_free = balance_three_phase_loads(
        [
            _make_spec("C1", 10.0, fixed_phase=PhaseAssignment.THREE_PHASE),
            _make_spec("C2", 10.0),
            _make_spec("C3", 10.0),
        ]
    )
    assert res_tp_free.solver_status == "optimal"
    assert res_tp_free.imbalance_a == 0.0
    assert res_tp_free.assignments["C1"] != PhaseAssignment.THREE_PHASE

    # Fixed circuit sharing exact weight with free circuits must never move
    res_shared = balance_three_phase_loads(
        [
            _make_spec("C1", 10.0, fixed_phase=PhaseAssignment.L2),
            _make_spec("C2", 10.0),
            _make_spec("C3", 10.0),
            _make_spec("C4", 10.0),
        ]
    )
    assert res_shared.solver_status == "optimal"
    assert res_shared.assignments["C1"] == PhaseAssignment.L2
    assert res_shared.imbalance_a == pytest.approx(10.0)

    # Large 3P base current (500 A) avoids floating-point cancellation inside BnB
    res_big_base = balance_three_phase_loads(
        [
            _make_spec("TP", 500.0, is_three_phase=True),
            _make_spec("C1", 10.01),
            _make_spec("C2", 10.02),
            _make_spec("C3", 10.03),
            _make_spec("C4", 10.03),
            _make_spec("C5", 10.02),
            _make_spec("C6", 10.01),
        ]
    )
    assert res_big_base.solver_status == "optimal"
    assert res_big_base.imbalance_a == pytest.approx(0.0)

    # Identical weights (same_prev + eq_groups rearrangement inequality)
    assert (
        balance_three_phase_loads([_make_spec(f"C{i}", 10.0) for i in range(12)]).imbalance_a == 0.0
    )
    assert (
        balance_three_phase_loads([_make_spec(f"C{i}", 10.0) for i in range(14)]).imbalance_a
        == pytest.approx(10.0)
    )

    # Tightly clustered n=14 (exercises _cardinality_bound_feasible pruning)
    hard_14 = [_make_spec(f"C{i + 1}", round(10.01 + 0.01 * i, 2)) for i in range(14)]
    res_hard = balance_three_phase_loads(hard_14)
    assert res_hard.solver_status == "optimal"
    assert res_hard.imbalance_a == pytest.approx(9.78, abs=0.01)


def test_balancer_bnb_apartment_block_meters_and_12ckt_latency() -> None:
    phase_idx = {PhaseAssignment.L1: 0, PhaseAssignment.L2: 1, PhaseAssignment.L3: 2}

    db_com_w = [1.65, 1.24, 1.17, 17.89, 3.84, 3.66, 1.6, 0.68, 1.37, 1.14, 0.55, 1.28, 2.33, 1.33]
    db_com_specs = [_make_spec(f"C{i + 1}", w) for i, w in enumerate(db_com_w)] + [
        _make_spec("TP", 59.01, is_three_phase=True)
    ]
    res_com = balance_three_phase_loads(db_com_specs)
    assert res_com.solver_status == "optimal"
    assert res_com.imbalance_a == pytest.approx(6.97)
    assert [phase_idx[res_com.assignments[f"C{i + 1}"]] for i in range(14)] == [
        1,
        1,
        1,
        0,
        2,
        2,
        2,
        2,
        1,
        2,
        1,
        1,
        1,
        1,
    ]

    db_1f_w = [
        1.48, 1.47, 23.34, 17.89, 3.84, 9.03, 4.93, 4.93, 0.65, 13.7, 16.13, 13.04, 8.56, 13.04,
    ]
    res_1f = balance_three_phase_loads([_make_spec(f"C{i + 1}", w) for i, w in enumerate(db_1f_w)])
    assert res_1f.solver_status == "optimal"
    assert res_1f.imbalance_a == pytest.approx(0.12)

    flat_12_w = [1.48, 1.47, 23.34, 17.89, 3.84, 9.03, 4.93, 4.93, 13.7, 16.13, 13.04, 8.56]
    flat_12_specs = [_make_spec(f"C{i + 1}", w) for i, w in enumerate(flat_12_w)]
    # Warm-up + 7 timed runs (CI-safe margin < 25 ms; warm target < 5 ms recorded in handoff)
    res_12 = balance_three_phase_loads(flat_12_specs)
    assert res_12.solver_status == "optimal"
    assert res_12.imbalance_a == pytest.approx(0.07)
    samples_ms = []
    for _ in range(7):
        t0 = time.perf_counter()
        balance_three_phase_loads(flat_12_specs)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    assert statistics.median(samples_ms) < 25.0


def test_balancer_sparse_milp_large_n_no_warning() -> None:
    skewed_w = [45.0] + [round(1.0 + 0.3 * i, 2) for i in range(15)]
    specs_free = [_make_spec(f"C{i + 1}", w) for i, w in enumerate(skewed_w)]
    specs_fixed = [
        _make_spec("C1", skewed_w[0], fixed_phase=PhaseAssignment.L2),
        *[_make_spec(f"C{i + 1}", w) for i, w in enumerate(skewed_w[1:], start=1)],
    ]

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res_free = balance_three_phase_loads(specs_free)
        res_fixed = balance_three_phase_loads(specs_fixed)

    runtime_warns = [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert runtime_warns == []
    assert res_free.solver_status in ("optimal", "optimal_fast_partition")
    assert res_free.imbalance_a == pytest.approx(21.80, abs=0.02)
    assert res_fixed.assignments["C1"] == PhaseAssignment.L2
    assert res_fixed.imbalance_a == pytest.approx(21.80, abs=0.02)

    # n > 14 well-balanced board stays on deterministic LPT fast path.
    fast_specs = [_make_spec(f"C{i + 1}", 6.0) for i in range(21)]
    res_fast = balance_three_phase_loads(fast_specs)
    assert res_fast.solver_status == "optimal_fast_partition"
    assert res_fast.imbalance_a == 0.0


# ---------------------------------------------------------------------------
# P1-E5: _count_distinct_labeled_rooms hoisted prep(p.buffer(180.0)) + bbox
# ---------------------------------------------------------------------------


def test_pdf_count_distinct_labeled_rooms_parity_and_single_buffer() -> None:
    def _naive(polys: list[Polygon], pts: list[Point]) -> int:
        if not polys or not pts:
            return 0
        return sum(1 for p in polys if any(prep(p.buffer(180.0)).contains(pt) for pt in pts))

    rect = Polygon([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
    degen_zero_area = Polygon([(5000, 5000), (5000, 5000), (5000, 5000)])
    bowtie = Polygon([(9000, 0), (9100, 100), (9100, 0), (9000, 100), (9000, 0)])
    far_rect = Polygon([(50000, 50000), (51000, 50000), (51000, 51000), (50000, 51000)])
    empty_poly = Polygon()

    # Empty & boundary semantics
    assert _count_distinct_labeled_rooms([], [Point(500, 500)]) == 0
    assert _count_distinct_labeled_rooms([rect], []) == 0
    assert _count_distinct_labeled_rooms([rect], [Point()]) == 0
    assert _count_distinct_labeled_rooms([rect], [Point(1180.0, 500.0)]) == 0
    assert _count_distinct_labeled_rooms([rect], [Point(1179.999, 500.0)]) == 1
    assert _count_distinct_labeled_rooms([degen_zero_area], [Point(5000.0, 5000.0)]) == 1

    # Self-intersecting bowtie: exact parity for both winding-excluded & interior point
    assert _count_distinct_labeled_rooms([bowtie], [Point(9050, 50)]) == _naive(
        [bowtie], [Point(9050, 50)]
    )
    polys = [rect, degen_zero_area, bowtie, far_rect, empty_poly]
    pts = [
        Point(),
        Point(200, 200),
        Point(800, 800),  # second point in same room -> counted once
        Point(5050, 5050),  # inside degenerate zero-area 180 mm disk
        Point(9090, 50),  # inside self-intersecting bowtie buffer
        Point(20000, 20000),  # hits nothing
    ]
    assert _count_distinct_labeled_rooms(polys, pts) == _naive(polys, pts) == 3

    # Verify buffer() is called at most once per nearby polygon and 0x for far polygons.
    buffer_calls: dict[str, int] = {"near": 0, "far": 0}

    class _SpyPoly:
        def __init__(self, inner: Polygon, tag: str) -> None:
            self._inner = inner
            self._tag = tag

        @property
        def is_empty(self) -> bool:
            return bool(self._inner.is_empty)

        @property
        def bounds(self) -> tuple[float, float, float, float]:
            b = self._inner.bounds
            return (float(b[0]), float(b[1]), float(b[2]), float(b[3]))

        def buffer(self, dist: float) -> Polygon:
            buffer_calls[self._tag] += 1
            return self._inner.buffer(dist)

    near_spy: Any = _SpyPoly(rect, "near")
    far_spy: Any = _SpyPoly(far_rect, "far")
    many_pts = [Point(100 + i * 5, 500) for i in range(25)]
    assert _count_distinct_labeled_rooms([near_spy, far_spy], many_pts) == 1
    assert buffer_calls == {"near": 1, "far": 0}


# ---------------------------------------------------------------------------
# P1-K1: Knowledge DB CSafeLoader & thread-safe lazy FTS5 + close()
# ---------------------------------------------------------------------------


def test_knowledge_db_csafeloader_parity_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kdb_dir = resolve_standards_dir() / "knowledge_db"
    yaml_files = sorted(kdb_dir.glob("*.yaml"))
    assert len(yaml_files) == 5

    for path in yaml_files:
        expected = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert _load_yaml(path) == expected

    # Fallback to SafeLoader when CSafeLoader is absent
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    sample = yaml_files[0]
    assert _load_yaml(sample) == yaml.safe_load(sample.read_text(encoding="utf-8"))

    # Error paths
    with pytest.raises(FileNotFoundError):
        _load_yaml(tmp_path / "missing.yaml")
    bad_yaml = tmp_path / "list.yaml"
    bad_yaml.write_text("- item1\n- item2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        _load_yaml(bad_yaml)


def test_knowledge_db_lazy_fts_threadsafe_and_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    load_knowledge_db.cache_clear()
    kb = load_knowledge_db()
    try:
        assert kb._fts_conn is None

        # Non-search helpers and empty/punctuation queries do not initialize SQLite FTS5.
        prov = kb.get_room_provision(RoomType.BEDROOM)
        assert prov.target_lux > 0
        assert (
            kb.compute_room_socket_count(RoomType.BEDROOM, 12.0, 14.0, is_commercial=False) >= 1
        )
        assert kb.search("   !? a ") == []
        assert kb._fts_conn is None

        # close() before initialization is a safe no-op.
        kb.close()
        assert kb._fts_conn is None

        # Concurrent search burst builds _build_fts_index exactly once.
        build_count = 0
        orig_build = kb._build_fts_index

        def _spy_build() -> Any:
            nonlocal build_count
            build_count += 1
            return orig_build()

        monkeypatch.setattr(kb, "_build_fts_index", _spy_build)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: kb.search("BS 5266 emergency"), range(16)))

        assert build_count == 1
        assert kb._fts_conn is not None
        assert all(len(hits) >= 1 for hits in results)

        # Idempotent close() clears connection, and subsequent search lazily rebuilds it.
        kb.close()
        assert kb._fts_conn is None
        kb.close()
        assert kb._fts_conn is None
        rebuilt_hits = kb.search("BS 5266 emergency")
        assert len(rebuilt_hits) >= 1
        assert build_count == 2
        assert kb._fts_conn is not None
    finally:
        kb.close()
        load_knowledge_db.cache_clear()


# ---------------------------------------------------------------------------
# P1-P1, P1-P2, P1-P3: Pipeline BOQ, Cyprus tags & load_schedule.xlsx dedup
# ---------------------------------------------------------------------------


def test_pipeline_skip_boq_and_single_pass_boq_in_phase2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    building = build_cyprus_3bed_model()
    boq_calls: list[bool] = []
    orig_generate_boq = pipeline_mod.generate_boq

    def _spy_boq(*args: Any, **kwargs: Any) -> Any:
        boq_calls.append(kwargs.get("spatial") is not None)
        return orig_generate_boq(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "generate_boq", _spy_boq)

    p1_skip = pipeline_mod.run_phase1_pipeline(building, skip_boq=True)
    assert p1_skip.boq is None
    assert boq_calls == []

    p1_full = pipeline_mod.run_phase1_pipeline(building)
    assert p1_full.boq is not None
    assert boq_calls == [False]

    boq_calls.clear()
    p2 = pipeline_mod.run_phase2_pipeline(building)
    assert p2.design.boq is not None
    assert boq_calls == [True]


def test_pipeline_single_pass_cyprus_tags_in_phase2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    building = build_cyprus_3bed_model()
    tag_calls: list[dict[str, int] | None] = []
    orig_tag = pipeline_mod.assign_cyprus_circuit_tags

    def _spy_tag(circuits: Any, *, point_counts: dict[str, int] | None = None) -> Any:
        tag_calls.append(point_counts)
        return orig_tag(circuits, point_counts=point_counts)

    monkeypatch.setattr(pipeline_mod, "assign_cyprus_circuit_tags", _spy_tag)

    # Standalone Phase 1 assigns tags once with point_counts=None (point_count == 0).
    p1 = pipeline_mod.run_phase1_pipeline(building)
    assert len(tag_calls) == 1
    assert tag_calls[0] is None
    assert all(c.cyprus_tag != "" and c.point_count == 0 for c in p1.circuits)

    # Phase 2 calls assign_cyprus_circuit_tags ONCE with populated point_counts.
    tag_calls.clear()
    p2 = pipeline_mod.run_phase2_pipeline(building)
    assert len(tag_calls) == 1
    assert tag_calls[0] is not None
    assert any(c.point_count > 0 for c in p2.design.circuits)
    assert all(c.cyprus_tag != "" and c.cyprus_short_tag != "" for c in p2.design.circuits)

    # Under rccb_mcb protection mode, device_label model_copy preserves tags & point_count.
    tag_calls.clear()
    ov = DesignOverrides(
        residential_brief=ResidentialSystemsBrief(final_circuit_protection="rccb_mcb")
    )
    p2_rccb = pipeline_mod.run_phase2_pipeline(building, overrides=ov)
    assert len(tag_calls) == 1
    assert tag_calls[0] is not None
    assert [(c.cyprus_tag, c.cyprus_short_tag, c.point_count) for c in p2_rccb.design.circuits] == [
        (c.cyprus_tag, c.cyprus_short_tag, c.point_count) for c in p2.design.circuits
    ]


def test_pipeline_single_write_load_schedule_xlsx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    building = build_cyprus_3bed_model()
    p2 = pipeline_mod.run_phase2_pipeline(building)

    xlsx_calls: list[Any] = []
    orig_xlsx = pipeline_mod.export_load_schedule_xlsx

    def _spy_xlsx(result: Any, path: Path, *, spatial: Any = None) -> Any:
        xlsx_calls.append(spatial)
        return orig_xlsx(result, path, spatial=spatial)

    monkeypatch.setattr(pipeline_mod, "export_load_schedule_xlsx", _spy_xlsx)

    p2_dir = tmp_path / "p2"
    outputs_p2 = pipeline_mod.export_phase2_deliverables(p2, p2_dir)
    assert len(xlsx_calls) == 1
    assert xlsx_calls[0] is p2.spatial
    assert list(outputs_p2.keys()) == [
        "json",
        "xlsx",
        "csv",
        "boq_csv",
        "md",
        "html",
        "spatial_json",
        "layout_dxf",
    ]
    wb = openpyxl.load_workbook(outputs_p2["xlsx"], read_only=True)
    try:
        assert len(wb.sheetnames) >= 6
    finally:
        wb.close()

    # Standalone Phase 1 export with include_xlsx=False omits "xlsx" and does not write file.
    xlsx_calls.clear()
    p1_no_xlsx_dir = tmp_path / "p1_no_xlsx"
    outputs_no_xlsx = pipeline_mod.export_phase1_deliverables(
        p2.design, p1_no_xlsx_dir, include_xlsx=False
    )
    assert xlsx_calls == []
    assert "xlsx" not in outputs_no_xlsx
    assert list(outputs_no_xlsx.keys()) == ["json", "csv", "boq_csv", "md", "html"]
    assert not (p1_no_xlsx_dir / "load_schedule.xlsx").exists()

    # Standalone Phase 1 export default writes load_schedule.xlsx with spatial=None.
    p1_dir = tmp_path / "p1_default"
    outputs_p1 = pipeline_mod.export_phase1_deliverables(p2.design, p1_dir)
    assert len(xlsx_calls) == 1
    assert xlsx_calls[0] is None
    assert list(outputs_p1.keys()) == ["json", "xlsx", "csv", "boq_csv", "md", "html"]
    assert outputs_p1["xlsx"].is_file()


# =============================================================================
# Phase 1 / M1b backend performance wins (P1-R1, P1-R2, P1-R4, P1-R5, P1-R6)
# =============================================================================


async def _raw_asgi_request(
    asgi_app: Any,
    method: str,
    path: str,
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    """Invoke an ASGI app directly and return ``(status, lower_headers, raw_wire_body)``."""
    import anyio

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    sent_body = False
    done_event = anyio.Event()

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        await done_event.wait()
        return {"type": "http.disconnect"}

    status = 0
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        msg_type = message["type"]
        if msg_type == "http.response.start":
            status = int(message["status"])
            for k, v in message.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif msg_type == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                done_event.set()

    await asgi_app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


def test_p1_r1_gzip_middleware_order_threshold_and_compression(tmp_path: Path) -> None:
    """P1-R1: GZipMiddleware is INNER to security middleware and honors minimum_size=1024."""
    import gzip

    import anyio
    from fastapi import Response
    from fastapi.testclient import TestClient

    from cyelec.api.app import create_app

    app_py = Path(__file__).resolve().parents[2] / "src" / "cyelec" / "api" / "app.py"
    assert len(app_py.read_text(encoding="utf-8").splitlines()) <= 250

    api = create_app(db_path=tmp_path / "gzip_order.db")
    assert [m.cls.__name__ for m in api.user_middleware] == [
        "SecurityObservabilityMiddleware",
        "GZipMiddleware",
    ]

    payload_1023 = b"a" * 1023
    payload_1024 = b"a" * 1024

    @api.get("/_test/exact_1023")
    def _exact_1023() -> Response:
        return Response(content=payload_1023, media_type="text/plain")

    @api.get("/_test/exact_1024")
    def _exact_1024() -> Response:
        return Response(content=payload_1024, media_type="text/plain")

    client = TestClient(api)
    r_health = client.get("/health", headers={"Accept-Encoding": "gzip"})
    assert r_health.status_code == 200
    assert len(r_health.content) < 1024
    assert "content-encoding" not in r_health.headers
    assert "vary" not in r_health.headers

    r_std = client.get("/v1/standards", headers={"Accept-Encoding": "gzip"})
    assert r_std.status_code == 200
    assert len(r_std.content) < 1024
    assert "content-encoding" not in r_std.headers

    async def _run_raw_checks() -> None:
        st_1023, hdr_1023, wire_1023 = await _raw_asgi_request(
            api, "GET", "/_test/exact_1023", headers=[(b"accept-encoding", b"gzip")]
        )
        assert st_1023 == 200
        assert "content-encoding" not in hdr_1023
        assert hdr_1023["content-length"] == "1023"
        assert wire_1023 == payload_1023

        st_1024, hdr_1024, wire_1024 = await _raw_asgi_request(
            api, "GET", "/_test/exact_1024", headers=[(b"accept-encoding", b"gzip")]
        )
        assert st_1024 == 200
        assert hdr_1024["content-encoding"] == "gzip"
        assert "accept-encoding" in hdr_1024.get("vary", "").lower()
        assert int(hdr_1024["content-length"]) == len(wire_1024)
        assert gzip.decompress(wire_1024) == payload_1024

        st_id, hdr_id, wire_id = await _raw_asgi_request(
            api, "GET", "/_test/exact_1024", headers=[(b"accept-encoding", b"identity")]
        )
        assert st_id == 200
        assert "content-encoding" not in hdr_id
        assert "accept-encoding" in hdr_id.get("vary", "").lower()
        assert int(hdr_id["content-length"]) == len(wire_id) == 1024

        st_h, hdr_h, wire_h = await _raw_asgi_request(
            api, "GET", "/health", headers=[(b"accept-encoding", b"gzip")]
        )
        assert st_h == 200
        assert "content-encoding" not in hdr_h
        assert int(hdr_h["content-length"]) == len(wire_h)

        st_bgz, hdr_bgz, wire_bgz = await _raw_asgi_request(
            api,
            "POST",
            "/v1/solve/benchmark/apartment_3bed",
            headers=[(b"accept-encoding", b"gzip")],
        )
        st_bid, hdr_bid, wire_bid = await _raw_asgi_request(
            api,
            "POST",
            "/v1/solve/benchmark/apartment_3bed",
            headers=[(b"accept-encoding", b"identity")],
        )
        assert st_bgz == 200 and st_bid == 200
        assert hdr_bgz["content-encoding"] == "gzip"
        assert "accept-encoding" in hdr_bgz.get("vary", "").lower()
        assert int(hdr_bgz["content-length"]) == len(wire_bgz)
        assert "content-encoding" not in hdr_bid
        assert "accept-encoding" in hdr_bid.get("vary", "").lower()
        assert int(hdr_bid["content-length"]) == len(wire_bid)
        assert len(wire_bgz) * 5 < len(wire_bid)
        dec_bgz = gzip.decompress(wire_bgz)
        # Two separate solves carry distinct provenance.timestamp_utc (also embedded in sld_svg
        # and as YYYY-MM-DD in floorplan legends) if a UTC second or midnight boundary ticks over.
        import json as _json

        ts_gz = (
            _json.loads(dec_bgz.decode("utf-8"))["result"]["design"]["provenance"][
                "timestamp_utc"
            ].encode("utf-8")
        )
        ts_id = (
            _json.loads(wire_bid.decode("utf-8"))["result"]["design"]["provenance"][
                "timestamp_utc"
            ].encode("utf-8")
        )
        assert (
            dec_bgz.replace(ts_gz, b"FIXED_TS").replace(ts_gz[:10], b"FIXED_DATE")
            == wire_bid.replace(ts_id, b"FIXED_TS").replace(ts_id[:10], b"FIXED_DATE")
        )

        # Fixed large payload (>= 128 KiB, also exercises Starlette threadpool gzip offload)
        # gives 100% deterministic byte-for-byte gzip vs identity wire parity.
        fixed_bytes = wire_bid

        @api.get("/_test/fixed_large_preview")
        def _fixed_large_preview() -> Response:
            return Response(content=fixed_bytes, media_type="application/json")

        st_fgz, hdr_fgz, wire_fgz = await _raw_asgi_request(
            api, "GET", "/_test/fixed_large_preview", headers=[(b"accept-encoding", b"gzip")]
        )
        st_fid, hdr_fid, wire_fid = await _raw_asgi_request(
            api, "GET", "/_test/fixed_large_preview", headers=[(b"accept-encoding", b"identity")]
        )
        assert st_fgz == 200 and st_fid == 200
        assert hdr_fgz["content-encoding"] == "gzip"
        assert int(hdr_fgz["content-length"]) == len(wire_fgz)
        assert int(hdr_fid["content-length"]) == len(wire_fid) == len(fixed_bytes)
        assert gzip.decompress(wire_fgz) == wire_fid == fixed_bytes

    anyio.run(_run_raw_checks)


def test_p1_r1_security_headers_preserved_across_statuses_and_zip_excluded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R1: Security headers stay intact on 2xx/4xx/5xx responses and ZIPs are not gzipped."""
    import anyio
    from fastapi import HTTPException, Response
    from fastapi.testclient import TestClient

    from cyelec.api import workers as workers_mod
    from cyelec.api.app import create_app
    from cyelec.api.workers import _API_CSP, _HTML_CSP

    api = create_app(db_path=tmp_path / "sec_hdrs.db")

    @api.get("/_test/forbid")
    def _forbid() -> Response:
        raise HTTPException(status_code=403, detail="forbidden")

    @api.get("/_test/boom")
    def _boom() -> Response:
        raise RuntimeError("synthetic server error")

    @api.get("/_test/zip_blob")
    def _zip_blob() -> Response:
        return Response(content=b"PK\x03\x04" + b"Z" * 4096, media_type="application/zip")

    def _assert_sec(hdrs: Any, *, expected_csp: str) -> None:
        assert hdrs["x-frame-options"] == "DENY"
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["referrer-policy"] == "no-referrer"
        assert "strict-transport-security" in hdrs
        assert "permissions-policy" in hdrs
        assert "x-request-id" in hdrs
        assert hdrs["content-security-policy"] == expected_csp

    https_gz = {"Accept-Encoding": "gzip", "X-Forwarded-Proto": "https"}
    client = TestClient(api, raise_server_exceptions=False)

    # Compressed 200 HTML (_HTML_CSP uses 'wasm-unsafe-eval', never 'unsafe-eval')
    r_html = client.get("/", headers=https_gz)
    assert r_html.status_code == 200
    assert r_html.headers.get("content-encoding") == "gzip"
    assert "script-src 'self' 'wasm-unsafe-eval';" in _HTML_CSP
    assert " 'unsafe-eval'" not in _HTML_CSP
    _assert_sec(r_html.headers, expected_csp=_HTML_CSP)

    # Compressed 200 JSON preview + quota headers
    r_prev = client.post("/v1/solve/benchmark/apartment_3bed", headers=https_gz)
    assert r_prev.status_code == 200
    assert r_prev.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in r_prev.headers.get("vary", "").lower()
    _assert_sec(r_prev.headers, expected_csp=_API_CSP)
    assert "x-quota-limit" in r_prev.headers
    assert "x-quota-used" in r_prev.headers
    assert "x-quota-remaining" in r_prev.headers

    # Uncompressed 200 JSON
    r_health = client.get("/health", headers=https_gz)
    assert r_health.status_code == 200
    assert "content-encoding" not in r_health.headers
    _assert_sec(r_health.headers, expected_csp=_API_CSP)

    # 403, 404, 405, 422, 500
    for r_err, expected_code in (
        (client.get("/_test/forbid", headers=https_gz), 403),
        (client.get("/v1/nonexistent_route_check", headers=https_gz), 404),
        (client.head("/health", headers=https_gz), 405),
        (client.post("/v1/solve/building", json={}, headers=https_gz), 422),
        (client.get("/_test/boom", headers=https_gz), 500),
    ):
        assert r_err.status_code == expected_code
        assert "content-encoding" not in r_err.headers
        _assert_sec(r_err.headers, expected_csp=_API_CSP)

    # Early 401 when API key is configured
    monkeypatch.setenv("CYELEC_API_KEY", "test-secret-key-m1b")
    r_401 = client.get("/v1/standards", headers=https_gz)
    assert r_401.status_code == 401
    assert "content-encoding" not in r_401.headers
    _assert_sec(r_401.headers, expected_csp=_API_CSP)
    monkeypatch.delenv("CYELEC_API_KEY")

    # 429 rate-limit response
    monkeypatch.setenv("CYELEC_RATE_LIMIT_RPM", "1")
    rl_api = create_app(db_path=tmp_path / "sec_rl.db")
    rl_client = TestClient(rl_api)
    rl_hdrs = {**https_gz, "X-Forwarded-For": "198.51.100.7"}
    assert rl_client.post("/v1/solve/building", json={}, headers=rl_hdrs).status_code == 422
    r_429 = rl_client.post("/v1/solve/building", json={}, headers=rl_hdrs)
    assert r_429.status_code == 429
    assert r_429.headers.get("retry-after") == "60"
    assert "content-encoding" not in r_429.headers
    _assert_sec(r_429.headers, expected_csp=_API_CSP)
    monkeypatch.delenv("CYELEC_RATE_LIMIT_RPM")

    # ZIP responses excluded from gzip with exact wire Content-Length
    monkeypatch.setattr(workers_mod, "is_weasyprint_available", lambda: False)

    async def _check_zip() -> None:
        st_z, hdr_z, wire_z = await _raw_asgi_request(
            api,
            "GET",
            "/_test/zip_blob",
            headers=[(b"accept-encoding", b"gzip"), (b"x-forwarded-proto", b"https")],
        )
        assert st_z == 200
        assert "content-encoding" not in hdr_z
        assert int(hdr_z["content-length"]) == len(wire_z) == 4100
        _assert_sec(hdr_z, expected_csp=_API_CSP)

        st_b, hdr_b, wire_b = await _raw_asgi_request(
            api,
            "POST",
            "/v1/solve/benchmark/apartment_3bed/bundle",
            headers=[(b"accept-encoding", b"gzip"), (b"x-forwarded-proto", b"https")],
        )
        assert st_b == 200
        assert hdr_b["content-type"] == "application/zip"
        assert "content-encoding" not in hdr_b
        assert int(hdr_b["content-length"]) == len(wire_b)
        assert wire_b[:4] == b"PK\x03\x04"
        _assert_sec(hdr_b, expected_csp=_API_CSP)

    anyio.run(_check_zip)


def test_p1_r2_direct_json_serialization_all_routes_openapi_and_telemetry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R2: Direct TypeAdapter.dump_json serialization, 0 throwaway calls, 201 & OpenAPI."""
    import ast

    import anyio
    import ezdxf
    from fastapi.testclient import TestClient
    from pydantic import BaseModel, TypeAdapter
    from starlette.requests import Request as StarletteRequest

    from cyelec.api.app import create_app
    from cyelec.api.schemas import SolvePreviewEnvelope, SolveResponseEnvelope
    from cyelec.api.workers import (
        render_preview_envelope_sync,
        request_payload_bytes,
        serialize_model_json_bytes,
    )
    from cyelec.models.building import BenchmarkTemplate
    from cyelec.saas.store import RevisionRecord
    from cyelec.synth.benchmarks import generate_benchmark_dxf

    repo_root = Path(__file__).resolve().parents[2]
    for rel in ("src/cyelec/api/routes/solve.py", "src/cyelec/api/routes/workspace.py"):
        tree = ast.parse((repo_root / rel).read_text(encoding="utf-8"))
        dump_calls = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "model_dump_json"
        ]
        assert dump_calls == [], f"Unexpected model_dump_json() calls in {rel}: {dump_calls}"

    # request_payload_bytes rejects non-ASCII Unicode digits and malformed values
    def _fake_req(cl: str | None) -> StarletteRequest:
        hdrs = [] if cl is None else [(b"content-length", cl.encode("latin-1"))]
        return StarletteRequest({"type": "http", "headers": hdrs})

    assert request_payload_bytes(_fake_req("4096"), 99) == 4096
    assert request_payload_bytes(_fake_req(" 0 "), 99) == 0
    assert request_payload_bytes(_fake_req(None), 99) == 99
    assert request_payload_bytes(_fake_req(""), 99) == 99
    assert request_payload_bytes(_fake_req("-12"), 99) == 99
    assert request_payload_bytes(_fake_req("²"), 99) == 99
    assert request_payload_bytes(_fake_req("12abc"), 99) == 99

    # serialize_model_json_bytes byte parity + model_rebuild(force=True) invalidation
    class _DynSer(BaseModel):
        value: int

    assert serialize_model_json_bytes(_DynSer(value=7)) == b'{"value":7}'
    _DynSer.model_fields["value"].annotation = str
    _DynSer.model_rebuild(force=True)
    assert serialize_model_json_bytes(_DynSer(value="ok")) == b'{"value":"ok"}'

    building = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    p2 = pipeline_mod.run_phase2_pipeline(building)
    sync_env = render_preview_envelope_sync("t_parity", p2)
    assert isinstance(sync_env, SolvePreviewEnvelope)
    assert serialize_model_json_bytes(sync_env) == sync_env.model_dump_json(by_alias=True).encode(
        "utf-8"
    )
    resp_env = SolveResponseEnvelope(tenant_id="t_parity", result=p2)
    assert serialize_model_json_bytes(resp_env) == resp_env.model_dump_json(by_alias=True).encode(
        "utf-8"
    )

    api = create_app(db_path=tmp_path / "p1r2.db")
    spec = api.openapi()
    preview_paths = [
        ("/v1/solve/building/preview", "post", "200", "SolvePreviewEnvelope"),
        ("/v1/solve/benchmark/{template}", "post", "200", "SolvePreviewEnvelope"),
        ("/v1/solve/dxf/preview", "post", "200", "SolvePreviewEnvelope"),
        ("/v1/solve/dxf/multifloor", "post", "200", "SolvePreviewEnvelope"),
        (
            "/v1/projects/{project_id}/revisions/{revision_number}/preview",
            "get",
            "200",
            "SolvePreviewEnvelope",
        ),
        ("/v1/solve/building", "post", "200", "SolveResponseEnvelope"),
        ("/v1/projects/{project_id}/revisions", "post", "201", "RevisionRecord"),
    ]
    for path, method, code, schema_name in preview_paths:
        ref = spec["paths"][path][method]["responses"][code]["content"]["application/json"][
            "schema"
        ]["$ref"]
        assert ref == f"#/components/schemas/{schema_name}"

    # Minimal valid DXF for single-floor and multi-floor uploads
    dxf_path = tmp_path / "mini.dxf"
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (5000, 0), (5000, 4000), (0, 4000)],
        close=True,
        dxfattribs={"layer": "A-ROOM"},
    )
    msp.add_text("LIVING", dxfattribs={"layer": "A-TEXT", "insert": (2500, 2000)})
    doc.saveas(dxf_path)
    dxf_bytes = dxf_path.read_bytes()

    # Spy on TypeAdapter.dump_json to confirm exact single serialization on every route
    dump_count = 0
    orig_dump_json = TypeAdapter.dump_json

    def _spy_dump_json(self: TypeAdapter[Any], instance: Any, **kwargs: Any) -> bytes:
        nonlocal dump_count
        dump_count += 1
        return orig_dump_json(self, instance, **kwargs)

    monkeypatch.setattr(TypeAdapter, "dump_json", _spy_dump_json)
    client = TestClient(api)
    tenant = {"X-Tenant-ID": "tenant-r2"}
    req_body = f'{{"building": {building.model_dump_json()}}}'.encode()

    # 1. POST /v1/solve/building (also without Content-Length via raw ASGI -> fallback > 0)
    async def _chunked_solve_building() -> tuple[int, dict[str, str], bytes]:
        return await _raw_asgi_request(
            api,
            "POST",
            "/v1/solve/building",
            headers=[
                (b"content-type", b"application/json"),
                (b"x-tenant-id", b"tenant-chunked"),
            ],
            body=req_body,
        )

    dump_count = 0
    st_cb, hdr_cb, wire_cb = anyio.run(_chunked_solve_building)
    assert st_cb == 200
    assert hdr_cb["content-type"] == "application/json"
    assert dump_count == 1
    assert SolveResponseEnvelope.model_validate_json(wire_cb).tenant_id == "tenant-chunked"
    usage_chunked = client.get("/v1/tenant/usage", headers={"X-Tenant-ID": "tenant-chunked"}).json()
    assert usage_chunked["total_payload_bytes"] == len(wire_cb)

    # 2. POST /v1/solve/building/preview
    dump_count = 0
    r_bp = client.post(
        "/v1/solve/building/preview",
        content=req_body,
        headers={**tenant, "Content-Type": "application/json"},
    )
    assert r_bp.status_code == 200
    assert r_bp.headers["content-type"] == "application/json"
    assert dump_count == 1
    assert SolvePreviewEnvelope.model_validate_json(r_bp.content).floorplan_svg

    # 3. POST /v1/solve/benchmark/{template}
    dump_count = 0
    r_bench = client.post("/v1/solve/benchmark/apartment_3bed", headers=tenant)
    assert r_bench.status_code == 200
    assert r_bench.headers["content-type"] == "application/json"
    assert dump_count == 1
    assert SolvePreviewEnvelope.model_validate_json(r_bench.content).sld_svg

    # 4. POST /v1/solve/dxf/preview
    dump_count = 0
    r_dxf = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("mini.dxf", dxf_bytes, "application/octet-stream")},
        headers=tenant,
    )
    assert r_dxf.status_code == 200
    assert r_dxf.headers["content-type"] == "application/json"
    assert dump_count == 1
    assert SolvePreviewEnvelope.model_validate_json(r_dxf.content).floorplan_svg

    # 5. POST /v1/solve/dxf/multifloor
    dump_count = 0
    r_mf = client.post(
        "/v1/solve/dxf/multifloor",
        files=[
            ("files", ("GF.dxf", dxf_bytes, "application/octet-stream")),
            ("files", ("1F.dxf", dxf_bytes, "application/octet-stream")),
        ],
        headers=tenant,
    )
    assert r_mf.status_code == 200
    assert r_mf.headers["content-type"] == "application/json"
    assert dump_count == 1
    assert len(SolvePreviewEnvelope.model_validate_json(r_mf.content).floors) >= 2

    # 6. POST /v1/projects/{project_id}/revisions (MUST be 201!)
    proj_id = client.post("/v1/projects", json={"name": "R2 Proj"}, headers=tenant).json()[
        "project_id"
    ]
    dump_count = 0
    r_rev = client.post(
        f"/v1/projects/{proj_id}/revisions",
        json={"benchmark_template": "apartment_3bed", "notes": "rev1"},
        headers=tenant,
    )
    assert r_rev.status_code == 201
    assert r_rev.headers["content-type"] == "application/json"
    assert dump_count == 1
    parsed_rev = RevisionRecord.model_validate_json(r_rev.content)
    assert parsed_rev.summary.revision_number == 1
    assert r_rev.content == parsed_rev.model_dump_json(by_alias=True).encode("utf-8")

    # 7. GET /v1/projects/{project_id}/revisions/{revision_number}/preview
    dump_count = 0
    r_rp = client.get(f"/v1/projects/{proj_id}/revisions/1/preview", headers=tenant)
    assert r_rp.status_code == 200
    assert r_rp.headers["content-type"] == "application/json"
    assert dump_count == 1
    assert SolvePreviewEnvelope.model_validate_json(r_rp.content).floorplan_svg


def test_p1_r4_clean_utf8_text_parity_and_identity() -> None:
    """P1-R4: clean_utf8_text matches exact Unicode/XML/CP1253/CP1252 semantics with identity."""
    import re

    from cyelec.text_clean import clean_utf8_text

    ctrl_re = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

    # Exhaustive BMP sweep (65,536 codepoints) + key astral scalars
    for cp in (*range(0x10000), 0x10000, 0x1F600, 0x1F480, 0x10FFFF):
        ch = chr(cp)
        out = clean_utf8_text(ch)
        if 0xD800 <= cp <= 0xDFFF:
            if 0xDC80 <= cp <= 0xDCFF:
                expected = bytes([cp - 0xDC00]).decode("cp1252", errors="replace")
                assert out == expected, hex(cp)
            else:
                assert out == "", hex(cp)
        elif ctrl_re.match(ch):
            assert out == "", hex(cp)
        else:
            assert out is ch, hex(cp)

    # Clean strings preserve exact object identity and never touch codepage
    for clean_s in (
        "",
        "ASCII OK\t\n\r",
        "\x7f\x80\x85\x9f\ufeff\ufffd\ufffe\uffff",
        "ΣΑΛΟΝΙ / ρευματοδότες Ω",
        "😀💀\U0010ffff",
    ):
        assert clean_utf8_text(clean_s, codepage="nonexistent_codec_xyz") is clean_s

    # Non-ASCII with control char only strips controls without touching codepage
    assert clean_utf8_text("ΣΑΛΟΝΙ\x00\x0b\x1f", codepage="nonexistent_codec_xyz") == "ΣΑΛΟΝΙ"

    # Control char BEFORE surrogate must still trigger full 4-step recovery
    cp1253_word = "ΚΟΥΖΙΝΑ".encode("cp1253").decode("utf-8", errors="surrogateescape")
    assert clean_utf8_text("\x00abc\ud800def") == "abcdef"
    assert clean_utf8_text("\x01\ud83d\ude00\x02") == "😀"
    assert clean_utf8_text("\x00" + cp1253_word + "\x1f") == "ΚΟΥΖΙΝΑ"

    # Step 1 (UTF-16 surrogate pair) MUST execute before Step 2 (surrogateescape 0xDC80..0xDCFF)
    assert clean_utf8_text("\ud83d\udc80") == "💀"
    assert clean_utf8_text("\ud800\ud83d\ude00") == "😀"

    # Multi-byte UTF-8 surrogateescape, CP1252 fallback, explicit CP1253, and lone surrogates
    assert clean_utf8_text("\udce2\udc82\udcac") == "€"
    assert clean_utf8_text("\udc80\udcff") == "€ÿ"
    assert clean_utf8_text("\udcd8", codepage="cp1253") == "Ψ"
    assert clean_utf8_text("\ud800\udc00") == "\U00010000"
    assert clean_utf8_text("\udc00\udc7f\udd00\udfff\ud800") == ""


def test_p1_r4_has_str_fields_soundness_matrix_and_gc_recovery() -> None:
    """P1-R4: has_str_fields & _resolve_plan are sound on cycles, extras, rebuilds & subclasses."""
    import dataclasses
    import enum
    import gc
    import typing
    import weakref
    from collections.abc import Mapping, Sequence
    from datetime import date, datetime, timedelta
    from datetime import time as dt_time
    from decimal import Decimal
    from typing import Annotated, Generic, Literal, NamedTuple, TypedDict, TypeVar
    from uuid import UUID

    from pydantic import (
        AfterValidator,
        BaseModel,
        ConfigDict,
        Field,
        PlainValidator,
        RootModel,
        SkipValidation,
        field_validator,
        model_validator,
    )

    from cyelec.models.spatial import ConduitSegment
    from cyelec.text_clean import _resolve_plan, has_str_fields, sanitize_model_utf8

    assert has_str_fields(Point2D) is False
    assert has_str_fields(ConduitSegment) is True
    assert _resolve_plan(ConduitSegment)[0] == ("edge_key",)
    assert "arch_underlay_lines" not in _resolve_plan(BuildingModel)[0]

    class _PureIntEnum(enum.IntEnum):
        ONE = 1

    class _MyStrEnum(enum.StrEnum):
        A = "a"

    class _PlainIntEnum(enum.Enum):
        ONE = 1

    TBox = TypeVar("TBox")

    class _Box(BaseModel, Generic[TBox]):
        item: TBox

    class _PureScalars(BaseModel):
        i: int = Field(ge=0)
        f: float
        b: bool
        n: None = None
        by: bytes
        cx: complex
        dec: Decimal
        uid: UUID
        d: date
        dt: datetime
        tm: dt_time
        td: timedelta
        ie: _PureIntEnum
        lit: Literal[1, True, None]
        li: list[int]
        si: set[int]
        fsi: frozenset[int]
        dif: dict[int, float]
        tup: tuple[int, float]
        vtup: tuple[int, ...]
        opt: int | None = None
        pt: Point2D

    class _PureByteArray(BaseModel):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        ba: bytearray

    class _RootInt(RootModel[int]):
        pass

    class _RootStr(RootModel[str]):
        pass

    assert has_str_fields(_PureScalars) is False
    assert has_str_fields(_PureByteArray) is False
    assert has_str_fields(_RootInt) is False
    assert has_str_fields(_Box[int]) is False
    assert has_str_fields(_RootStr) is True
    assert has_str_fields(_Box) is True
    assert has_str_fields(_Box[str]) is True
    assert has_str_fields(BaseModel) is True

    @dataclasses.dataclass
    class _DC:
        x: int

    class _NT(NamedTuple):
        x: int

    class _TD(TypedDict):
        x: int

    conservative_models: list[type[BaseModel]] = [
        type("_MStr", (BaseModel,), {"__annotations__": {"x": str}}),
        type("_MStrEnum", (BaseModel,), {"__annotations__": {"x": _MyStrEnum}}),
        type("_MEnum", (BaseModel,), {"__annotations__": {"x": _PlainIntEnum}}),
        type("_MLitStr", (BaseModel,), {"__annotations__": {"x": Literal["a"]}}),
        type("_MAny", (BaseModel,), {"__annotations__": {"x": Any}}),
        type("_MObj", (BaseModel,), {"__annotations__": {"x": object}}),
        type("_MBareList", (BaseModel,), {"__annotations__": {"x": list}}),
        type("_MBareDict", (BaseModel,), {"__annotations__": {"x": dict}}),
        type("_MBareTuple", (BaseModel,), {"__annotations__": {"x": tuple}}),
        type("_MLegacyTuple", (BaseModel,), {"__annotations__": {"x": typing.Tuple}}),  # noqa: UP006
        type("_MEmptyTuple", (BaseModel,), {"__annotations__": {"x": tuple[()]}}),
        type("_MLegacyList", (BaseModel,), {"__annotations__": {"x": typing.List}}),  # noqa: UP006
        type("_MLegacyDict", (BaseModel,), {"__annotations__": {"x": typing.Dict}}),  # noqa: UP006
        type("_MSeq", (BaseModel,), {"__annotations__": {"x": Sequence[int]}}),
        type("_MMap", (BaseModel,), {"__annotations__": {"x": Mapping[int, int]}}),
        type("_MPath", (BaseModel,), {"__annotations__": {"x": Path}}),
        type("_MDC", (BaseModel,), {"__annotations__": {"x": _DC}}),
        type("_MNT", (BaseModel,), {"__annotations__": {"x": _NT}}),
        type("_MTD", (BaseModel,), {"__annotations__": {"x": _TD}}),
        type("_MDictStrKey", (BaseModel,), {"__annotations__": {"x": dict[str, int]}}),
        type("_MSetStr", (BaseModel,), {"__annotations__": {"x": set[str]}}),
        type("_MUnionStr", (BaseModel,), {"__annotations__": {"x": int | str}}),
        type("_MSkipVal", (BaseModel,), {"__annotations__": {"x": SkipValidation[int]}}),
        type(
            "_MAfterVal",
            (BaseModel,),
            {"__annotations__": {"x": Annotated[int, AfterValidator(lambda v: v)]}},
        ),
        type(
            "_MPlainVal",
            (BaseModel,),
            {"__annotations__": {"x": Annotated[int, PlainValidator(lambda v: v)]}},
        ),
    ]
    for mcls in conservative_models:
        assert has_str_fields(mcls) is True, mcls.__name__

    class _WithFieldVal(BaseModel):
        x: int

        @field_validator("x", mode="after")
        @classmethod
        def _v(cls, v: int) -> int:
            return v

    class _WithModelVal(BaseModel):
        @model_validator(mode="after")
        def _mv(self) -> _WithModelVal:
            return self

    assert has_str_fields(_WithFieldVal) is True
    assert has_str_fields(_WithModelVal) is True

    # Self-recursive & mutual cycles (no cache poisoning regardless of query order)
    class _SelfNum(BaseModel):
        x: int
        nxt: _SelfNum | None = None

    class _SelfStr(BaseModel):
        nxt: _SelfStr | None = None
        name: str = ""

    _SelfNum.model_rebuild(_types_namespace={"_SelfNum": _SelfNum})
    _SelfStr.model_rebuild(_types_namespace={"_SelfStr": _SelfStr})
    assert has_str_fields(_SelfNum) is False
    assert has_str_fields(_SelfStr) is True
    assert "nxt" in _resolve_plan(_SelfStr)[0]
    cleaned_self = sanitize_model_utf8(_SelfStr(nxt=_SelfStr(name="x\x00"), name="y\ud800"))
    assert cleaned_self.name == "y"
    assert cleaned_self.nxt is not None and cleaned_self.nxt.name == "x"

    class _MutA(BaseModel):
        b: Any = None
        name: str = ""

    class _MutB(BaseModel):
        a: _MutA | None = None

    _MutA.model_fields["b"].annotation = _MutB | None
    _MutA.model_rebuild(force=True, _types_namespace={"_MutB": _MutB})
    _MutB.model_rebuild(force=True, _types_namespace={"_MutA": _MutA})
    # Query _MutB BEFORE _MutA to prove zero mutual-recursion poisoning
    assert has_str_fields(_MutB) is True
    assert has_str_fields(_MutA) is True
    cleaned_mb = sanitize_model_utf8(_MutB(a=_MutA(name="bad\x00")))
    assert cleaned_mb.a is not None and cleaned_mb.a.name == "bad"

    class _NumA(BaseModel):
        b: Any = None
        x: float = 0.0

    class _NumB(BaseModel):
        a: _NumA | None = None
        y: int = 0

    _NumA.model_fields["b"].annotation = _NumB | None
    _NumA.model_rebuild(force=True, _types_namespace={"_NumB": _NumB})
    _NumB.model_rebuild(force=True, _types_namespace={"_NumA": _NumA})
    assert has_str_fields(_NumA) is False
    assert has_str_fields(_NumB) is False

    # Incomplete forward-ref model flips True -> False once rebuilt to numeric target
    _IncompleteFwd = type("_IncompleteFwd", (BaseModel,), {"__annotations__": {"ref": "_Deferred"}})
    assert not _IncompleteFwd.__pydantic_complete__
    assert has_str_fields(_IncompleteFwd) is True

    class _Deferred(BaseModel):
        n: int

    _IncompleteFwd.model_rebuild(_types_namespace={"_Deferred": _Deferred})
    assert has_str_fields(_IncompleteFwd) is False

    # Incomplete model + model_rebuild(force=True) direct and nested invalidation
    class _Inner(BaseModel):
        v: int

    class _Outer(BaseModel):
        inner: _Inner

    assert has_str_fields(_Outer) is False
    _Inner.model_fields["v"].annotation = str
    _Inner.model_rebuild(force=True)
    assert has_str_fields(_Inner) is True
    assert has_str_fields(_Outer) is True
    cleaned_outer = sanitize_model_utf8(_Outer.model_construct(inner=_Inner(v="z\x00")))
    assert cleaned_outer.inner.v == "z"

    # Missing annotation (annotation is None) stays conservative
    class _NoAnn(BaseModel):
        x: int = 1

    _NoAnn.model_fields["x"].annotation = None
    assert has_str_fields(_NoAnn) is True

    # extra="allow": zero-copy clean, dirty value, dirty key rename & collision, no caller mutation
    class _ExtraModel(BaseModel):
        model_config = ConfigDict(extra="allow")
        x: int = 1

    assert has_str_fields(_ExtraModel) is True
    clean_ex = _ExtraModel(x=1, note="ok")
    assert sanitize_model_utf8(clean_ex) is clean_ex

    dirty_ex_val = _ExtraModel(x=1, note="hi\x00")
    fixed_ex_val = sanitize_model_utf8(dirty_ex_val)
    assert fixed_ex_val is not dirty_ex_val
    assert fixed_ex_val.model_extra == {"note": "hi"}
    assert dirty_ex_val.model_extra == {"note": "hi\x00"}

    dirty_ex_key = _ExtraModel.model_validate({"x": 1, "k\x00": "v\ud800"})
    fixed_ex_key = sanitize_model_utf8(dirty_ex_key)
    assert fixed_ex_key.model_extra == {"k": "v"}
    assert "k\x00" not in fixed_ex_key.model_fields_set
    assert "k" in fixed_ex_key.model_fields_set
    assert dirty_ex_key.model_extra == {"k\x00": "v\ud800"}

    dirty_ex_col = _ExtraModel.model_validate({"x": 1, "k": "v1", "k\x00": "v2"})
    fixed_ex_col = sanitize_model_utf8(dirty_ex_col)
    assert fixed_ex_col.model_extra == {"k": "v2"}
    assert "k\x00" not in fixed_ex_col.model_fields_set
    assert "k" in fixed_ex_col.model_fields_set
    assert dirty_ex_col.model_extra == {"k": "v1", "k\x00": "v2"}

    # Dynamic post-cache subclass + full GC recovery (zero strong-ref leak)
    class _BasePt(BaseModel):
        x: float
        y: float

    class _WrapPt(BaseModel):
        pt: _BasePt
        pts: list[_BasePt] = Field(default_factory=list)

    assert has_str_fields(_BasePt) is False
    assert has_str_fields(_WrapPt) is False

    def _exercise_dynamic_subclass() -> weakref.ref[type[BaseModel]]:
        class _LabeledPt(_BasePt):
            label: str

        assert has_str_fields(_BasePt) is True
        assert has_str_fields(_WrapPt) is True
        exact_pt = _BasePt(x=1.0, y=2.0)
        assert sanitize_model_utf8(exact_pt) is exact_pt

        wrapped = _WrapPt(
            pt=_LabeledPt(x=1.0, y=2.0, label="a\x00"),
            pts=[_LabeledPt(x=3.0, y=4.0, label="b\ud800")],
        )
        cleaned_w = sanitize_model_utf8(wrapped)
        assert isinstance(cleaned_w.pt, _LabeledPt) and cleaned_w.pt.label == "a"
        assert isinstance(cleaned_w.pts[0], _LabeledPt) and cleaned_w.pts[0].label == "b"
        return weakref.ref(_LabeledPt)

    sub_ref = _exercise_dynamic_subclass()
    gc.collect()
    assert sub_ref() is None
    assert _BasePt.__subclasses__() == []
    assert has_str_fields(_BasePt) is False
    assert has_str_fields(_WrapPt) is False

    # Thread-safety check across 8 concurrent threads
    def _worker(_: int) -> bool:
        return (
            not has_str_fields(_PureScalars)
            and has_str_fields(BuildingModel)
            and sanitize_model_utf8(clean_ex) is clean_ex
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(_worker, range(32)))


def test_p1_r4_lazy_containers_skip_fields_and_solve_dxf_preview_single_walk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R4: Lazy container copy, dict key collisions, top-level skip_fields & 1x DXF walk."""
    import enum

    import ezdxf
    from fastapi.testclient import TestClient
    from pydantic import BaseModel

    from cyelec.api import workers as workers_mod
    from cyelec.api.app import create_app
    from cyelec.text_clean import sanitize_model_utf8

    class _Tag(enum.StrEnum):
        MAIN = "main"

    class _Child(BaseModel):
        result: str

    class _Container(BaseModel):
        result: _Child
        items: list[str]
        pair: tuple[str, str]
        mapping: dict[str, int]
        tag: _Tag = _Tag.MAIN
        nested: _Child

    clean_c = _Container(
        result=_Child(result="ok"),
        items=["a", "b"],
        pair=("x", "y"),
        mapping={"k1": 1, "k2": 2},
        nested=_Child(result="ok2"),
    )
    assert sanitize_model_utf8(clean_c) is clean_c
    assert sanitize_model_utf8(clean_c).items is clean_c.items
    assert sanitize_model_utf8(clean_c).pair is clean_c.pair
    assert sanitize_model_utf8(clean_c).mapping is clean_c.mapping

    # Dict key collision order & overwrite parity + StrEnum identity
    dirty_c = _Container(
        result=_Child(result="skip_me\x00"),
        items=["ok", "mid\x00", "end"],
        pair=("ok", "bad\ud800"),
        mapping={"b": 1, "a\x00": 2, "c": 3},
        nested=_Child(result="clean_me\x00"),
    )
    skipped = sanitize_model_utf8(dirty_c, skip_fields=frozenset({"result"}))
    assert skipped.result.result == "skip_me\x00"  # top-level skipped
    assert skipped.nested.result == "clean_me"  # nested 'result' STILL sanitized!
    assert skipped.items == ["ok", "mid", "end"]
    assert skipped.pair == ("ok", "bad")
    assert list(skipped.mapping.items()) == [("b", 1), ("a", 2), ("c", 3)]
    assert isinstance(skipped.tag, _Tag)
    assert dirty_c.items == ["ok", "mid\x00", "end"]

    col1 = sanitize_model_utf8(
        _Container(
            result=_Child(result=""),
            items=[],
            pair=("", ""),
            mapping={"a": 1, "a\x00": 2},
            nested=_Child(result=""),
        )
    )
    col2 = sanitize_model_utf8(
        _Container(
            result=_Child(result=""),
            items=[],
            pair=("", ""),
            mapping={"a\x00": 1, "a": 2},
            nested=_Child(result=""),
        )
    )
    assert col1.mapping == {"a": 2}
    assert col2.mapping == {"a": 2}

    # Spy on workers.sanitize_model_utf8 on /v1/solve/dxf/preview vs DB revision preview
    calls: list[tuple[str, Any]] = []
    orig_san = workers_mod.sanitize_model_utf8

    def _spy_san(model: Any, *, skip_fields: Any = None) -> Any:
        calls.append((type(model).__name__, skip_fields))
        return orig_san(model, skip_fields=skip_fields)

    orig_site = workers_mod.render_site_plan_svg

    def _dirty_site(p2: Any) -> str:
        return orig_site(p2) + "\x00\ud800"

    monkeypatch.setattr(workers_mod, "sanitize_model_utf8", _spy_san)
    monkeypatch.setattr(workers_mod, "render_site_plan_svg", _dirty_site)

    dxf_path = tmp_path / "single_walk.dxf"
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (5000, 0), (5000, 4000), (0, 4000)],
        close=True,
        dxfattribs={"layer": "A-ROOM"},
    )
    msp.add_text("LIVING", dxfattribs={"layer": "A-TEXT", "insert": (2500, 2000)})
    doc.saveas(dxf_path)

    api = create_app(db_path=tmp_path / "single_walk.db")
    client = TestClient(api)
    r_prev = client.post(
        "/v1/solve/dxf/preview",
        files={"file": ("single_walk.dxf", dxf_path.read_bytes(), "application/octet-stream")},
    )
    assert r_prev.status_code == 200
    assert calls == [("SolvePreviewEnvelope", frozenset({"result"}))]
    site_svg = r_prev.json()["site_svg"]
    assert "\x00" not in site_svg and "\ud800" not in site_svg

    # DB-loaded revision preview MUST keep result_already_sanitized=False (skip_fields=None)
    calls.clear()
    pid = client.post("/v1/projects", json={"name": "DBRev"}).json()["project_id"]
    assert (
        client.post(
            f"/v1/projects/{pid}/revisions",
            json={"benchmark_template": "apartment_3bed"},
        ).status_code
        == 201
    )
    assert client.get(f"/v1/projects/{pid}/revisions/1/preview").status_code == 200
    assert calls == [("SolvePreviewEnvelope", None)]


def test_p1_r5_streaming_sha256_digest_cache_and_stale_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R5: Streaming file_digest SHA-256, 1x hashing in Phase 3 & stale-entry invalidation."""
    import hashlib
    import json
    import os

    from cyelec.models.building import BenchmarkTemplate
    from cyelec.render import eac_pack
    from cyelec.synth.benchmarks import generate_benchmark_dxf

    # Streaming compute_file_sha256 parity across 0 B, small, >512 KiB, symlink, errors
    fd_calls = 0
    orig_file_digest = hashlib.file_digest

    def _spy_file_digest(*args: Any, **kwargs: Any) -> Any:
        nonlocal fd_calls
        fd_calls += 1
        return orig_file_digest(*args, **kwargs)

    monkeypatch.setattr(hashlib, "file_digest", _spy_file_digest)
    f_empty = tmp_path / "empty.bin"
    f_empty.write_bytes(b"")
    f_big = tmp_path / "big.bin"
    big_data = (b"CYELEC-SHA256-CHUNK-" * 31000)  # ~620 KiB (> 2 x 256 KiB)
    f_big.write_bytes(big_data)
    f_link = tmp_path / "big_link.bin"
    f_link.symlink_to(f_big)

    assert eac_pack.compute_file_sha256(f_empty) == hashlib.sha256(b"").hexdigest()
    assert eac_pack.compute_file_sha256(f_big) == hashlib.sha256(big_data).hexdigest()
    assert eac_pack.compute_file_sha256(f_link) == hashlib.sha256(big_data).hexdigest()
    assert fd_calls == 3

    with pytest.raises(FileNotFoundError):
        eac_pack.compute_file_sha256(tmp_path / "does_not_exist.bin")
    with pytest.raises(IsADirectoryError):
        eac_pack.compute_file_sha256(tmp_path)

    # Single-pass hashing across export_phase3_deliverables + byte-identical manifest.json
    hash_counts: dict[Path, int] = {}
    orig_compute = eac_pack.compute_file_sha256

    def _counting_sha(path: Path) -> str:
        resolved = path.resolve()
        hash_counts[resolved] = hash_counts.get(resolved, 0) + 1
        return orig_compute(path)

    monkeypatch.setattr(eac_pack, "compute_file_sha256", _counting_sha)
    p2 = pipeline_mod.run_phase2_pipeline(generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED))
    out_dir = tmp_path / "phase3_pack"
    outputs = pipeline_mod.export_phase3_deliverables(p2, out_dir, export_pdf=False)
    manifest_cached_bytes = outputs["manifest_json"].read_bytes()
    manifest_data = json.loads(manifest_cached_bytes.decode("utf-8"))
    assert list(manifest_data.keys()) == [
        "project_name",
        "pipeline_version",
        "timestamp_utc",
        "input_sha256",
        "standards_versions",
        "eac_profile",
        "earthing_system",
        "supply_tier",
        "has_blockers",
        "etek_signoff_required",
        "files",
    ]
    assert list(manifest_data["files"].keys()) == sorted(manifest_data["files"].keys())
    for key, meta in manifest_data["files"].items():
        assert list(meta.keys()) == ["filename", "bytes", "sha256"]
        assert hash_counts[outputs[key].resolve()] == 1, f"{key} hashed > 1x"

    # Uncached write_deliverables_manifest matches cached bytes verbatim
    deliv_without_manifest = {k: v for k, v in outputs.items() if k != "manifest_json"}
    uncached_path = tmp_path / "manifest_uncached.json"
    eac_pack.write_deliverables_manifest(p2, deliv_without_manifest, uncached_path)
    assert uncached_path.read_bytes() == manifest_cached_bytes

    # Stale-entry safety matrix
    cache: eac_pack.FileDigestCache = {}
    hash_counts.clear()
    target = tmp_path / "artifact.svg"
    target.write_bytes(b"AAAA")
    m_out = tmp_path / "stale_manifest.json"

    def _run_manifest(items: dict[str, Path]) -> dict[str, Any]:
        eac_pack.write_deliverables_manifest(p2, items, m_out, digest_cache=cache)
        return json.loads(m_out.read_text(encoding="utf-8"))["files"]

    # Initial hash + cache hit + relative-vs-absolute path reuse
    f1 = _run_manifest({"a": target})
    assert f1["a"]["sha256"] == hashlib.sha256(b"AAAA").hexdigest()
    rel_target = Path(os.path.relpath(target, Path.cwd()))
    f2 = _run_manifest({"a": rel_target})
    assert f2["a"]["sha256"] == f1["a"]["sha256"]
    assert hash_counts[target.resolve()] == 1
    assert len(cache) == 1

    # Different size overwrite
    target.write_bytes(b"AAAAAA")
    assert _run_manifest({"a": target})["a"]["sha256"] == hashlib.sha256(b"AAAAAA").hexdigest()
    assert len(cache) == 1

    # Equal-size overwrite + os.utime() backdate (caught via ctime_ns on POSIX!)
    prev_st = target.stat()
    target.write_bytes(b"BBBBBB")
    os.utime(target, ns=(prev_st.st_atime_ns, prev_st.st_mtime_ns))
    assert _run_manifest({"a": target})["a"]["sha256"] == hashlib.sha256(b"BBBBBB").hexdigest()
    assert len(cache) == 1

    # Equal-size atomic os.replace() (caught via ino)
    prev_st2 = target.stat()
    tmp_swap = tmp_path / "swap.svg"
    tmp_swap.write_bytes(b"CCCCCC")
    os.utime(tmp_swap, ns=(prev_st2.st_atime_ns, prev_st2.st_mtime_ns))
    os.replace(tmp_swap, target)
    assert _run_manifest({"a": target})["a"]["sha256"] == hashlib.sha256(b"CCCCCC").hexdigest()
    assert len(cache) == 1

    # Symlink retarget preserves symlink basename ("alias.svg")
    sym_a = tmp_path / "real_a.svg"
    sym_b = tmp_path / "real_b.svg"
    sym_a.write_bytes(b"1111")
    sym_b.write_bytes(b"2222")
    alias = tmp_path / "alias.svg"
    alias.symlink_to(sym_a)
    fa = _run_manifest({"sym": alias})
    assert fa["sym"]["filename"] == "alias.svg"
    assert fa["sym"]["sha256"] == hashlib.sha256(b"1111").hexdigest()
    alias.unlink()
    alias.symlink_to(sym_b)
    fb = _run_manifest({"sym": alias})
    assert fb["sym"]["filename"] == "alias.svg"
    assert fb["sym"]["sha256"] == hashlib.sha256(b"2222").hexdigest()

    # Deleted file skipped cleanly
    target.unlink()
    assert "a" not in _run_manifest({"a": target})

    # PermissionError propagates (not swallowed like ENOENT)
    orig_stat = Path.stat

    def _deny_stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if self.name == "forbidden.svg":
            raise PermissionError(13, "Permission denied", str(self))
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _deny_stat)
    with pytest.raises(PermissionError):
        eac_pack.write_deliverables_manifest(
            p2, {"bad": tmp_path / "forbidden.svg"}, m_out, digest_cache=cache
        )


def test_p1_r5_build_submission_zip_compression_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R5: .pdf/.xlsx use ZIP_STORED (case-insensitive); others use ZIP_DEFLATED level 2."""
    import zipfile

    from cyelec.render.eac_pack import build_submission_zip

    payloads = {
        "k_pdf": ("sheet.pdf", b"%PDF-1.7 " + b"A" * 2048),
        "k_pdf_upper": ("SHEET_UP.PDF", b"%PDF-1.7 " + b"B" * 2048),
        "k_xlsx": ("schedule.xlsx", b"PK\x03\x04" + b"C" * 2048),
        "k_xlsx_mix": ("Schedule.Xlsx", b"PK\x03\x04" + b"D" * 2048),
        "k_empty_pdf": ("empty.pdf", b""),
        "k_svg": ("plan.svg", b"<svg>" + b"X" * 2048 + b"</svg>"),
        "k_dxf": ("plan.dxf", b"0\nSECTION\n" * 200),
        "k_json": ("manifest.json", b'{"k":"' + b"J" * 2048 + b'"}'),
        "k_html": ("cover.html", b"<html>" + b"H" * 2048 + b"</html>"),
        "k_csv": ("boq.csv", b"col1,col2\n" * 200),
        "k_ifc": ("model.ifc", b"ISO-10303-21;\n" * 200),
        "k_qet": ("proj.qet", b"<project>" + b"Q" * 512 + b"</project>"),
        "k_noext": ("README", b"CyElec EAC pack\n" * 100),
        "k_empty_svg": ("empty.svg", b""),
    }
    files: dict[str, Path] = {"k_missing": tmp_path / "absent.svg"}
    for key, (fname, data) in payloads.items():
        p = tmp_path / fname
        p.write_bytes(data)
        files[key] = p

    recorded_writes: list[tuple[str, int | None, int | None]] = []
    orig_write = zipfile.ZipFile.write

    def _spy_write(
        self: zipfile.ZipFile,
        filename: Any,
        arcname: Any = None,
        compress_type: int | None = None,
        compresslevel: int | None = None,
    ) -> None:
        recorded_writes.append((str(arcname), compress_type, compresslevel))
        orig_write(
            self,
            filename,
            arcname=arcname,
            compress_type=compress_type,
            compresslevel=compresslevel,
        )

    monkeypatch.setattr(zipfile.ZipFile, "write", _spy_write)
    out_zip = tmp_path / "out" / "pack.zip"
    build_submission_zip(files, out_zip)

    stored_names = {"sheet.pdf", "SHEET_UP.PDF", "schedule.xlsx", "Schedule.Xlsx", "empty.pdf"}
    expected_order = [payloads[k][0] for k in sorted(payloads.keys())]
    assert [name for name, _, _ in recorded_writes] == expected_order

    for name, ctype, clevel in recorded_writes:
        if name in stored_names:
            assert ctype == zipfile.ZIP_STORED, name
            assert clevel is None, name
        else:
            assert ctype == zipfile.ZIP_DEFLATED, name
            assert clevel == 2, name

    with zipfile.ZipFile(out_zip, "r") as zf:
        assert zf.namelist() == expected_order
        for fname, data in payloads.values():
            info = zf.getinfo(fname)
            if fname in stored_names:
                assert info.compress_type == zipfile.ZIP_STORED
                assert info.compress_size == info.file_size == len(data)
            else:
                assert info.compress_type == zipfile.ZIP_DEFLATED
                if data:
                    assert info.compress_size < info.file_size
            assert zf.read(fname) == data


def test_p1_r6_pyproject_dependencies_and_standard_uvicorn_runtime() -> None:
    """P1-R6: drawsvg/jinja2 removed, weasyprint kept, uvicorn[standard] + uvloop/httptools."""
    import importlib.util
    import tomllib

    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data["project"]
    opt = project["optional-dependencies"]

    all_deps: list[str] = list(project["dependencies"])
    for extra_deps in opt.values():
        all_deps.extend(extra_deps)

    lowered = [dep.lower() for dep in all_deps]
    assert not any("drawsvg" in dep for dep in lowered)
    assert not any("jinja2" in dep for dep in lowered)
    assert any(dep.startswith("weasyprint") for dep in opt["render"])
    assert any(dep.startswith("uvicorn[standard]") for dep in opt["api"])

    assert importlib.util.find_spec("drawsvg") is None
    assert importlib.util.find_spec("jinja2") is None
    import httptools
    import uvloop

    assert hasattr(uvloop, "new_event_loop")
    assert hasattr(httptools, "HttpRequestParser")


def test_p1_r4_structural_fingerprint_abc_rebuild_and_revert() -> None:
    """P1-R4 Iter 2: structural fingerprint beats id() reuse, reverts sticky-True, guards schema."""
    import enum
    import gc
    import weakref
    from decimal import Decimal
    from typing import Annotated, ForwardRef, Literal, Union

    from annotated_types import Gt
    from pydantic import AfterValidator, BaseModel

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    # 1. A -> B -> C (list[int] -> list[bool] -> list[str]) with GC across 300 cycles.
    class _AbcModel(BaseModel):
        xs: list[int]

    for cycle in range(300):
        _AbcModel.model_fields["xs"].annotation = list[int]
        _AbcModel.model_rebuild(force=True)
        assert has_str_fields(_AbcModel) is False

        _AbcModel.model_fields["xs"].annotation = list[bool]
        _AbcModel.model_rebuild(force=True)
        gc.collect() if cycle % 10 == 0 else gc.collect(0)

        _AbcModel.model_fields["xs"].annotation = list[str]
        _AbcModel.model_rebuild(force=True)
        gc.collect(0)

        assert has_str_fields(_AbcModel) is True
        dirty = _AbcModel(xs=["pwned\x00\udc80"])
        cleaned = sanitize_model_utf8(dirty)
        assert cleaned is not dirty
        assert cleaned.xs == ["pwned€"]

    # 2. Metadata swap: safe Gt(0) -> unsafe AfterValidator -> safe Gt(0).
    class _MetaSwap(BaseModel):
        n: Annotated[int, Gt(0)] = 1

    assert has_str_fields(_MetaSwap) is False
    _MetaSwap.model_fields["n"].metadata = [AfterValidator(lambda v: v)]
    _MetaSwap.model_rebuild(force=True)
    assert has_str_fields(_MetaSwap) is True
    _MetaSwap.model_fields["n"].metadata = [Gt(0)]
    _MetaSwap.model_rebuild(force=True)
    assert has_str_fields(_MetaSwap) is False

    # 3. Direct self-invalidation (query before rebuild in both directions).
    class _SelfInv(BaseModel):
        v: int = 1

    assert has_str_fields(_SelfInv) is False
    _SelfInv.model_fields["v"].annotation = str
    _SelfInv.model_rebuild(force=True)
    assert has_str_fields(_SelfInv) is True
    assert sanitize_model_utf8(_SelfInv(v="a\x00b")).v == "ab"
    _SelfInv.model_fields["v"].annotation = int
    _SelfInv.model_rebuild(force=True)
    assert has_str_fields(_SelfInv) is False

    # 4. Nested 1-hop & 2-hop int -> str -> int revert WITHOUT rebuilding parent/grandparent.
    class _ChildR(BaseModel):
        x: int = 0

    class _ParentR(BaseModel):
        c: _ChildR

    class _GrandR(BaseModel):
        p: _ParentR

    assert has_str_fields(_ParentR) is False
    assert has_str_fields(_GrandR) is False

    _ChildR.model_fields["x"].annotation = str
    _ChildR.model_rebuild(force=True)
    assert has_str_fields(_ParentR) is True
    assert has_str_fields(_GrandR) is True
    cleaned_g = sanitize_model_utf8(_GrandR(p=_ParentR(c=_ChildR(x="hi\x00"))))
    assert cleaned_g.p.c.x == "hi"

    _ChildR.model_fields["x"].annotation = int
    _ChildR.model_rebuild(force=True)
    assert has_str_fields(_ParentR) is False
    assert has_str_fields(_GrandR) is False

    # 5. Reflexivity (NaN/sNaN/complex/ForwardRef/Union/Literal[1] vs True) & dynamic GC.
    def _make_dynamic_models() -> tuple[
        weakref.ref[type[Any]],
        weakref.ref[type[Any]],
        weakref.ref[type[Any]],
        Any,
        Any,
    ]:
        class _DynEnum(enum.IntEnum):
            ONE = 1

        class _DynLeaf(BaseModel):
            n: int = 1

        class _DynModel(BaseModel):
            a: float = 0.0
            b: Literal[1] = 1
            c: Literal[True] = True
            d: _DynEnum = _DynEnum.ONE
            e: Union[int, float, None] = None  # noqa: UP007
            f: int | None = None
            g: _DynLeaf = _DynLeaf()

        _DynModel.model_rebuild(
            _types_namespace={
                "_DynEnum": _DynEnum,
                "_DynLeaf": _DynLeaf,
                "Literal": Literal,
                "Union": Union,
            }
        )
        _DynModel.model_fields["a"].annotation = Literal.__getitem__(float("nan"))
        assert _DynModel.__pydantic_complete__ is True
        fp1 = text_clean._model_fingerprint(_DynModel)
        fp2 = text_clean._model_fingerprint(_DynModel)
        assert fp1 == fp2
        assert has_str_fields(_DynModel) is False
        assert has_str_fields(_DynModel) is False  # warm cache hit with NaN literal reflexivity
        lit_enum_sig = text_clean._literal_arg_signature(_DynEnum.ONE)
        assert lit_enum_sig == text_clean._literal_arg_signature(_DynEnum.ONE)
        assert text_clean._ann_signature(Literal[1], set()) != text_clean._ann_signature(
            Literal[True], set()
        )
        c_nan = complex(float("nan"), 1.0)
        assert text_clean._literal_arg_signature(c_nan) == text_clean._literal_arg_signature(c_nan)
        for dec_str in ("NaN", "sNaN"):
            d_nan = Decimal(dec_str)
            assert text_clean._literal_arg_signature(d_nan) == text_clean._literal_arg_signature(
                d_nan
            )
        fwd_a = ForwardRef("Alpha", module="mod_a")
        fwd_b = ForwardRef("Beta", module="mod_a")
        assert text_clean._ann_signature(fwd_a, set()) == text_clean._ann_signature(fwd_a, set())
        assert text_clean._ann_signature(fwd_a, set()) != text_clean._ann_signature(fwd_b, set())
        return (
            weakref.ref(_DynModel),
            weakref.ref(_DynLeaf),
            weakref.ref(_DynEnum),
            fp1,
            lit_enum_sig,
        )

    # Even while the fingerprint & literal signature tuples remain strongly referenced,
    # dynamic BaseModel/IntEnum classes must be garbage-collected with zero retention.
    ref_model, ref_leaf, ref_enum, held_fp, held_lit_sig = _make_dynamic_models()
    gc.collect()
    assert ref_model() is None
    assert ref_leaf() is None
    assert ref_enum() is None
    assert held_fp is not None and held_lit_sig is not None

    # Also verify Literal[IntEnum.MEMBER] field classification & reflexivity.
    class _LitEnum(enum.IntEnum):
        ONE = 1

    class _LitEnumModel(BaseModel):
        k: Literal[_LitEnum.ONE] = _LitEnum.ONE

    assert has_str_fields(_LitEnumModel) is False
    assert text_clean._model_fingerprint(_LitEnumModel) == text_clean._model_fingerprint(
        _LitEnumModel
    )

    # 6. Custom __get_pydantic_core_schema__ override stays conservatively True (direct & nested).
    class _CustomSchemaModel(BaseModel):
        x: int = 1

        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return handler(source)

    class _WrapCustomSchema(BaseModel):
        inner: _CustomSchemaModel

    assert has_str_fields(_CustomSchemaModel) is True
    assert has_str_fields(_WrapCustomSchema) is True
    dirty_cs = _CustomSchemaModel.model_construct(x="sneaky\x00")
    assert sanitize_model_utf8(dirty_cs).x == "sneaky"
    dirty_wrap = _WrapCustomSchema.model_construct(inner=dirty_cs)
    assert sanitize_model_utf8(dirty_wrap).inner.x == "sneaky"

    # 7. Deep generic nesting beyond _MAX_ANN_DEPTH stays conservative without RecursionError.
    deep_ann: Any = int
    for _ in range(70):
        deep_ann = list[deep_ann]

    class _DeepModel(BaseModel):
        v: int = 1

    _DeepModel.model_fields["v"].annotation = deep_ann
    assert text_clean._model_fingerprint(_DeepModel) == text_clean._model_fingerprint(_DeepModel)
    assert has_str_fields(_DeepModel) is True


def test_p1_r4_extra_allow_declared_field_and_alias_collision() -> None:
    """P1-R4 Iter 2: extra='allow' drops sanitized keys shadowing declared fields or aliases."""
    import json

    from pydantic import BaseModel, ConfigDict, Field

    from cyelec.text_clean import sanitize_model_utf8

    def _assert_unique_json_keys(raw_json: str) -> dict[str, Any]:
        pairs: list[tuple[str, Any]] = []

        def _hook(items: list[tuple[str, Any]]) -> dict[str, Any]:
            pairs.extend(items)
            keys = [k for k, _ in items]
            assert len(keys) == len(set(keys)), f"duplicate JSON keys: {keys}"
            return dict(items)

        return json.loads(raw_json, object_pairs_hook=_hook)

    class _ExtraIntM(BaseModel):
        model_config = ConfigDict(extra="allow")
        x: int = 42

    # Clean non-colliding extra returns exact identity (zero-copy).
    clean = _ExtraIntM(x=42, other="clean")
    assert sanitize_model_utf8(clean) is clean

    # Explicit declared x + colliding extra "x\x00" + non-colliding dirty extra "other\x00".
    m_exp = _ExtraIntM(**{"x": 42, "x\x00": "not_an_int", "other\x00": "ok\x01"})
    c_exp = sanitize_model_utf8(m_exp)
    assert c_exp is not m_exp
    assert c_exp.x == 42
    assert c_exp.model_extra == {"other": "ok"}
    assert "x" not in c_exp.model_extra
    assert c_exp.model_dump() == {"x": 42, "other": "ok"}
    assert _assert_unique_json_keys(c_exp.model_dump_json()) == {"x": 42, "other": "ok"}
    rt_exp = _ExtraIntM.model_validate_json(c_exp.model_dump_json())
    assert rt_exp.x == 42
    assert rt_exp.model_extra == {"other": "ok"}
    assert c_exp.model_fields_set == {"x", "other"}
    # Caller instance remains completely untouched.
    assert m_exp.model_extra == {"x\x00": "not_an_int", "other\x00": "ok\x01"}
    assert m_exp.model_fields_set == {"x", "x\x00", "other\x00"}

    # Explicit declared x + ONLY colliding extra key -> empty model_extra, valid JSON round-trip.
    m_only = _ExtraIntM(**{"x": 42, "x\x00": "not_an_int"})
    c_only = sanitize_model_utf8(m_only)
    assert c_only.x == 42
    assert c_only.model_extra == {}
    assert c_only.model_dump() == {"x": 42}
    assert c_only.model_dump_json() == '{"x":42}'
    assert _ExtraIntM.model_validate_json(c_only.model_dump_json()).x == 42
    assert c_only.model_fields_set == {"x"}

    # Unset defaulted declared x + colliding extra key -> "x" NOT spuriously added to fields_set.
    m_def = _ExtraIntM(**{"x\x00": "not_an_int"})
    c_def = sanitize_model_utf8(m_def)
    assert c_def.x == 42
    assert c_def.model_extra == {}
    assert c_def.model_dump() == {"x": 42}
    assert c_def.model_dump_json() == '{"x":42}'
    assert _ExtraIntM.model_validate_json(c_def.model_dump_json()).x == 42
    assert "x" not in c_def.model_fields_set
    assert c_def.model_fields_set == set()

    # model_construct with same key in both declared fields_set and __pydantic_extra__.
    m_ctor = _ExtraIntM.model_construct(_fields_set={"x"}, x=99)
    object.__setattr__(m_ctor, "__pydantic_extra__", {"x": "shadow"})
    c_ctor = sanitize_model_utf8(m_ctor)
    assert c_ctor.x == 99
    assert c_ctor.model_extra == {}
    assert c_ctor.model_fields_set == {"x"}

    # Frozen extra="allow" model handles collision without ValidationError or caller mutation.
    class _FrozenExtraM(BaseModel):
        model_config = ConfigDict(extra="allow", frozen=True)
        x: int = 7

    m_frz = _FrozenExtraM(**{"x": 7, "x\x00": "bad", "note\x00": "hi\x02"})
    c_frz = sanitize_model_utf8(m_frz)
    assert c_frz.x == 7
    assert c_frz.model_extra == {"note": "hi"}
    assert c_frz.model_fields_set == {"x", "note"}
    assert m_frz.model_extra == {"x\x00": "bad", "note\x00": "hi\x02"}

    # Aliased declared fields (alias + serialization_alias) dropped without duplicate JSON keys.
    class _AliasedExtraM(BaseModel):
        model_config = ConfigDict(extra="allow")
        x: int = Field(default=10, alias="wireX")
        y: int = Field(default=20, serialization_alias="serY")

    clean_alias = _AliasedExtraM(wireX=10, keep="ok")
    assert sanitize_model_utf8(clean_alias) is clean_alias

    m_alias = _AliasedExtraM(
        **{
            "wireX": 10,
            "wireX\x00": "bad_alias",
            "x\x00": "bad_name",
            "serY\x00": "bad_ser",
            "keep\x00": "good\x03",
        }
    )
    c_alias = sanitize_model_utf8(m_alias)
    assert c_alias.x == 10
    assert c_alias.y == 20
    assert c_alias.model_extra == {"keep": "good"}
    assert _assert_unique_json_keys(c_alias.model_dump_json()) == {
        "x": 10,
        "y": 20,
        "keep": "good",
    }
    assert _assert_unique_json_keys(c_alias.model_dump_json(by_alias=True)) == {
        "wireX": 10,
        "serY": 20,
        "keep": "good",
    }
    rt_alias = _AliasedExtraM.model_validate_json(c_alias.model_dump_json(by_alias=True))
    assert rt_alias.x == 10
    assert rt_alias.y == 20
    # serialization_alias ("serY") is output-only in Pydantic validation; dirty "bad_ser" was
    # dropped so only the declared field's serialized int value (20) appears on round-trip.
    assert rt_alias.model_extra == {"serY": 20, "keep": "good"}
    assert c_alias.model_fields_set == {"x", "keep"}

    class _WireAliasOnlyM(BaseModel):
        model_config = ConfigDict(extra="allow")
        x: int = Field(default=10, alias="wireX")

    m_wire = _WireAliasOnlyM(**{"wireX": 10, "wireX\x00": "not_an_int", "keep\x00": "ok\x04"})
    c_wire = sanitize_model_utf8(m_wire)
    assert c_wire.model_extra == {"keep": "ok"}
    rt_wire = _WireAliasOnlyM.model_validate_json(c_wire.model_dump_json(by_alias=True))
    assert rt_wire.x == 10
    assert rt_wire.model_extra == {"keep": "ok"}

    # Extra-vs-extra key collision preserves last-write-wins semantics.
    m_col1 = _ExtraIntM(**{"tag\x00": "first", "tag": "second"})
    c_col1 = sanitize_model_utf8(m_col1)
    assert c_col1.model_extra == {"tag": "second"}
    assert c_col1.model_fields_set == {"tag"}

    m_col2 = _ExtraIntM(**{"tag": "first", "tag\x00": "second"})
    c_col2 = sanitize_model_utf8(m_col2)
    assert c_col2.model_extra == {"tag": "second"}
    assert c_col2.model_fields_set == {"tag"}


def test_p1_r4_resolve_plan_toctou_mid_scan_rebuild_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-R4 Iter 2: mid-scan model_rebuild (self, nested dep, continuous) never poisons cache."""
    from pydantic import BaseModel

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    orig_field_check = text_clean._field_may_contain_str

    # 1. Self model rebuilt int -> str mid-scan during _resolve_plan.
    class _ToctouM(BaseModel):
        x: int = 1

    fired_self = False

    def _hook_self(root_ann: Any, root_meta: Any, deps_out: Any) -> tuple[bool, bool, bool]:
        nonlocal fired_self
        res = orig_field_check(root_ann, root_meta, deps_out)
        if not fired_self and root_ann is int:
            fired_self = True
            _ToctouM.model_fields["x"].annotation = str
            _ToctouM.model_rebuild(force=True)
        return res

    monkeypatch.setattr(text_clean, "_field_may_contain_str", _hook_self)
    assert has_str_fields(_ToctouM) is True
    assert fired_self is True
    monkeypatch.setattr(text_clean, "_field_may_contain_str", orig_field_check)
    # Subsequent cached read must stay True and sanitize strings.
    assert has_str_fields(_ToctouM) is True
    assert sanitize_model_utf8(_ToctouM(x="poisoned\x00")).x == "poisoned"

    # 2. Nested dependency model rebuilt int -> str mid-scan while resolving Parent.
    class _ChildT(BaseModel):
        x: int = 1

    class _ParentT(BaseModel):
        c: _ChildT

    fired_dep = False

    def _hook_dep(root_ann: Any, root_meta: Any, deps_out: Any) -> tuple[bool, bool, bool]:
        nonlocal fired_dep
        res = orig_field_check(root_ann, root_meta, deps_out)
        if not fired_dep and root_ann is _ChildT:
            fired_dep = True
            _ChildT.model_fields["x"].annotation = str
            _ChildT.model_rebuild(force=True)
        return res

    monkeypatch.setattr(text_clean, "_field_may_contain_str", _hook_dep)
    assert has_str_fields(_ParentT) is True
    assert fired_dep is True
    monkeypatch.setattr(text_clean, "_field_may_contain_str", orig_field_check)
    assert has_str_fields(_ParentT) is True
    assert sanitize_model_utf8(_ParentT(c=_ChildT(x="dirty\x00"))).c.x == "dirty"

    # 3. Continuous rebuild race across all retries falls back conservatively without caching.
    class _RaceM(BaseModel):
        x: int = 1

    race_count = 0

    def _hook_always_race(root_ann: Any, root_meta: Any, deps_out: Any) -> tuple[bool, bool, bool]:
        nonlocal race_count
        res = orig_field_check(root_ann, root_meta, deps_out)
        race_count += 1
        next_type: Any = float if race_count % 2 == 1 else int
        _RaceM.model_fields["x"].annotation = next_type
        _RaceM.model_rebuild(force=True)
        return res

    monkeypatch.setattr(text_clean, "_field_may_contain_str", _hook_always_race)
    assert has_str_fields(_RaceM) is True
    assert race_count == text_clean._MAX_RESOLVE_RETRIES
    assert _RaceM not in text_clean._MODEL_PLAN_CACHE


def test_p1_r4_int_enum_custom_core_schema_and_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-R4 Iter 3 (F1 / P3-3): IntEnum custom schema hooks and base descriptor fallback."""
    import enum
    from typing import Literal

    from pydantic import BaseModel
    from pydantic_core import core_schema

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    class _PureIE(enum.IntEnum):
        A = 1

    class _PureLitM(BaseModel):
        x: Literal[_PureIE.A] = _PureIE.A

    assert has_str_fields(_PureLitM) is False

    # 1. Direct @classmethod __get_pydantic_core_schema__ on IntEnum.
    class _DirectCSIE(enum.IntEnum):
        A = 1

        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return core_schema.str_schema()

    class _DirectM(BaseModel):
        x: _DirectCSIE

    m_dir = _DirectM(x="pwned\x00\udc80")  # type: ignore[arg-type]
    assert has_str_fields(_DirectM) is True
    out_dir = sanitize_model_utf8(m_dir)
    assert out_dir is not m_dir
    assert out_dir.x == "pwned€"

    # Literal[CustomCSIntEnum.A] stays conservative True.
    class _CustomLitM(BaseModel):
        x: Literal[_DirectCSIE.A] = _DirectCSIE.A

    assert has_str_fields(_CustomLitM) is True

    # 2. Inherited mixin providing __get_pydantic_core_schema__.
    class _StrSchemaMixin:
        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return core_schema.str_schema()

    class _MixinCSIE(_StrSchemaMixin, enum.IntEnum):
        A = 1

    class _MixinM(BaseModel):
        x: _MixinCSIE

    assert has_str_fields(_MixinM) is True
    assert sanitize_model_utf8(_MixinM(x="mixin\x00\udc80")).x == "mixin€"  # type: ignore[arg-type]

    # 3. @staticmethod __get_pydantic_core_schema__.
    class _StaticCSIE(enum.IntEnum):
        A = 1

        @staticmethod
        def __get_pydantic_core_schema__(source: Any, handler: Any) -> Any:
            return core_schema.str_schema()

    class _StaticM(BaseModel):
        x: _StaticCSIE

    assert has_str_fields(_StaticM) is True
    assert sanitize_model_utf8(_StaticM(x="stat\x00\udc80")).x == "stat€"  # type: ignore[arg-type]

    # 4. Metaclass data descriptor (callable and raising) are treated conservatively as True.
    class _MetaPropCSMeta(enum.EnumType):
        @property
        def __get_pydantic_core_schema__(cls) -> Any:
            return lambda source, handler: core_schema.str_schema()

    class _MetaPropCSIE(enum.IntEnum, metaclass=_MetaPropCSMeta):
        A = 1

    class _MetaPropM(BaseModel):
        x: _MetaPropCSIE

    assert has_str_fields(_MetaPropM) is True
    assert sanitize_model_utf8(_MetaPropM(x="meta\x00\udc80")).x == "meta€"  # type: ignore[arg-type]

    class _RaisingCSMeta(enum.EnumType):
        @property
        def __get_pydantic_core_schema__(cls) -> Any:
            raise RuntimeError("boom core schema")

    class _RaisingCSIE(enum.IntEnum, metaclass=_RaisingCSMeta):
        A = 1

    assert text_clean._int_enum_has_custom_core_schema(_RaisingCSIE) is True
    assert text_clean._is_pure_int_enum(_RaisingCSIE) is False

    # 5. Deprecated Pydantic v1 __get_validators__ hook on IntEnum.
    class _V1ValIE(enum.IntEnum):
        A = 1

        @classmethod
        def __get_validators__(cls) -> Any:
            def _to_str(val: Any, _info: Any) -> str:
                return str(val)

            yield _to_str

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")

        class _V1M(BaseModel):
            x: _V1ValIE

    assert has_str_fields(_V1M) is True
    assert sanitize_model_utf8(_V1M(x="v1\x00\udc80")).x == "v1€"  # type: ignore[arg-type]

    # 6. Dynamic attach/detach invalidates cached fingerprint immediately and across rebuild.
    class _DynCSIE(enum.IntEnum):
        A = 1

    class _DynM(BaseModel):
        x: _DynCSIE

    assert has_str_fields(_DynM) is False
    fp_before = text_clean._model_fingerprint(_DynM)

    _DynCSIE.__get_pydantic_core_schema__ = classmethod(  # type: ignore[attr-defined]
        lambda cls, source, handler: core_schema.str_schema()
    )
    fp_after = text_clean._model_fingerprint(_DynM)
    assert fp_after != fp_before
    # Invalidates cached plan even before model_rebuild(force=True).
    assert has_str_fields(_DynM) is True
    _DynM.model_rebuild(force=True)
    assert has_str_fields(_DynM) is True
    assert sanitize_model_utf8(_DynM(x="dyn\x00\udc80")).x == "dyn€"  # type: ignore[arg-type]

    delattr(_DynCSIE, "__get_pydantic_core_schema__")
    _DynM.model_rebuild(force=True)
    assert text_clean._model_fingerprint(_DynM) == fp_before
    assert has_str_fields(_DynM) is False

    # 7. P3-3: _BASE_GET_PYDANTIC_CORE_SCHEMA is None -> conservative True on BaseModel.
    class _SimpleIntM(BaseModel):
        n: int = 1

    assert has_str_fields(_SimpleIntM) is False
    monkeypatch.setattr(text_clean, "_BASE_GET_PYDANTIC_CORE_SCHEMA", None)
    assert text_clean._model_has_custom_core_schema(_SimpleIntM) is True
    assert has_str_fields(_SimpleIntM) is True
    monkeypatch.undo()
    assert has_str_fields(_SimpleIntM) is False

    base_meta: Any = type(BaseModel)
    arm_cs_raise = False

    class _RaisingModelCSMeta(base_meta):  # type: ignore[misc,valid-type]
        @property
        def __get_pydantic_core_schema__(cls) -> Any:
            if arm_cs_raise:
                raise RuntimeError("boom model core schema")
            return BaseModel.__get_pydantic_core_schema__

    class _RaisingModelCS(BaseModel, metaclass=_RaisingModelCSMeta):
        n: int = 1

    arm_cs_raise = True
    assert text_clean._model_has_custom_core_schema(_RaisingModelCS) is True


def test_p1_r4_extra_allow_validation_alias_and_computed_field() -> None:
    """P1-R4 Iter 3 (F2): extra='allow' reserves validation_alias variants and computed fields."""
    import json

    from pydantic import (
        AliasChoices,
        AliasGenerator,
        AliasPath,
        BaseModel,
        ConfigDict,
        Field,
        computed_field,
    )

    from cyelec.text_clean import sanitize_model_utf8

    def _parse_unique_json(raw_json: str) -> dict[str, Any]:
        def _hook(items: list[tuple[str, Any]]) -> dict[str, Any]:
            keys = [k for k, _ in items]
            assert len(keys) == len(set(keys)), f"duplicate JSON keys: {keys}"
            return dict(items)

        parsed: dict[str, Any] = json.loads(raw_json, object_pairs_hook=_hook)
        return parsed

    # 1. validation_alias="valZ" with default populate_by_name=False.
    class _MVal(BaseModel):
        model_config = ConfigDict(extra="allow")
        z: int = Field(default=1, validation_alias="valZ")

    clean_val = _MVal(valZ=42, ok="clean")
    assert sanitize_model_utf8(clean_val) is clean_val

    bad_str = _MVal(valZ=42, **{"valZ\x00": "not_an_int", "keep\x00": "hi\x01"})
    c_bad = sanitize_model_utf8(bad_str)
    assert c_bad.z == 42
    assert c_bad.model_extra == {"keep": "hi"}
    assert _parse_unique_json(c_bad.model_dump_json()) == {"z": 42, "keep": "hi"}
    rt_bad = _MVal.model_validate_json(c_bad.model_dump_json())
    assert rt_bad.z == 1
    assert rt_bad.model_extra == {"z": 42, "keep": "hi"}

    hijack = _MVal(valZ=42, **{"valZ\x00": 9999})
    c_hijack = sanitize_model_utf8(hijack)
    assert c_hijack.z == 42
    assert c_hijack.model_extra == {}
    rt_hijack = _MVal.model_validate_json(c_hijack.model_dump_json())
    assert rt_hijack.z != 9999

    # 2. validation_alias="valZ" with populate_by_name=True (no silent z=42 -> 9999 hijack).
    class _MValPop(BaseModel):
        model_config = ConfigDict(extra="allow", populate_by_name=True)
        z: int = Field(default=1, validation_alias="valZ")

    clean_pop = _MValPop(valZ=42, ok="clean")
    assert sanitize_model_utf8(clean_pop) is clean_pop

    pop_hijack = _MValPop(valZ=42, **{"valZ\x00": 9999})
    c_pop_hijack = sanitize_model_utf8(pop_hijack)
    assert c_pop_hijack.z == 42
    assert c_pop_hijack.model_extra == {}
    assert c_pop_hijack.model_fields_set == {"z"}
    rt_pop = _MValPop.model_validate_json(c_pop_hijack.model_dump_json())
    assert rt_pop.z == 42
    assert rt_pop.model_extra == {}

    pop_bad = _MValPop(valZ=42, **{"valZ\x00": "not_an_int"})
    c_pop_bad = sanitize_model_utf8(pop_bad)
    assert _MValPop.model_validate_json(c_pop_bad.model_dump_json()).z == 42

    # 3. ConfigDict(alias_generator=AliasGenerator(validation_alias=...)).
    class _MAG(BaseModel):
        model_config = ConfigDict(
            extra="allow",
            populate_by_name=True,
            alias_generator=AliasGenerator(validation_alias=lambda n: f"in_{n}"),
        )
        count: int = 10

    m_ag = _MAG(in_count=7, **{"in_count\x00": "not_an_int", "note\x00": "ok\x02"})
    c_ag = sanitize_model_utf8(m_ag)
    assert c_ag.count == 7
    assert c_ag.model_extra == {"note": "ok"}
    rt_ag = _MAG.model_validate_json(c_ag.model_dump_json())
    assert rt_ag.count == 7
    assert rt_ag.model_extra == {"note": "ok"}

    # 4. AliasChoices (combining str branches and AliasPath).
    class _MChoices(BaseModel):
        model_config = ConfigDict(extra="allow", populate_by_name=True)
        z: int = Field(
            default=1,
            validation_alias=AliasChoices("alt1", "alt2", AliasPath("alt_nested", 0)),
        )

    clean_ch = _MChoices(alt1=42, ok="clean")
    assert sanitize_model_utf8(clean_ch) is clean_ch

    m_ch = _MChoices(
        alt1=42,
        **{
            "alt1\x00": 9999,
            "alt2\x00": "not_an_int",
            "alt_nested\x00": ["not_an_int"],
            "keep\x00": "good\x03",
        },
    )
    c_ch = sanitize_model_utf8(m_ch)
    assert c_ch.z == 42
    assert c_ch.model_extra == {"keep": "good"}
    rt_ch = _MChoices.model_validate_json(c_ch.model_dump_json())
    assert rt_ch.z == 42
    assert rt_ch.model_extra == {"keep": "good"}

    # 5. AliasPath alone.
    class _MPath(BaseModel):
        model_config = ConfigDict(extra="allow", populate_by_name=True)
        z: int = Field(default=1, validation_alias=AliasPath("nested", 0))

    m_path = _MPath(nested=[42], **{"nested\x00": ["not_an_int"], "keep\x00": "yes\x04"})
    c_path = sanitize_model_utf8(m_path)
    assert c_path.z == 42
    assert c_path.model_extra == {"keep": "yes"}
    rt_path = _MPath.model_validate_json(c_path.model_dump_json())
    assert rt_path.z == 42
    assert rt_path.model_extra == {"keep": "yes"}

    # 6. @computed_field name, explicit alias, and generated alias (no duplicate JSON keys).
    class _MComp(BaseModel):
        model_config = ConfigDict(extra="allow")
        x: int = 21

        @computed_field  # type: ignore[prop-decorator]
        @property
        def total(self) -> int:
            return self.x * 2

        @computed_field(alias="wireTotal")  # type: ignore[prop-decorator]
        @property
        def aliased_total(self) -> int:
            return self.x * 3

    clean_comp = _MComp(x=21, safe="clean")
    assert sanitize_model_utf8(clean_comp) is clean_comp

    m_comp = _MComp(
        x=21,
        **{
            "total\x00": "evil_total",
            "wireTotal\x00": "evil_wire",
            "aliased_total\x00": "evil_name",
            "keep\x00": "ok\x05",
        },
    )
    c_comp = sanitize_model_utf8(m_comp)
    assert c_comp.model_extra == {"keep": "ok"}
    assert c_comp.model_fields_set == {"x", "keep"}
    assert _parse_unique_json(c_comp.model_dump_json()) == {
        "x": 21,
        "keep": "ok",
        "total": 42,
        "aliased_total": 63,
    }
    assert _parse_unique_json(c_comp.model_dump_json(by_alias=True)) == {
        "x": 21,
        "keep": "ok",
        "total": 42,
        "wireTotal": 63,
    }
    rt_comp = _MComp.model_validate_json(c_comp.model_dump_json())
    assert rt_comp.x == 21
    assert rt_comp.total == 42
    assert rt_comp.aliased_total == 63

    class _MCompAG(BaseModel):
        model_config = ConfigDict(
            extra="allow",
            alias_generator=AliasGenerator(serialization_alias=lambda n: f"ser_{n}"),
        )
        x: int = 5

        @computed_field  # type: ignore[prop-decorator]
        @property
        def doubled(self) -> int:
            return self.x * 2

    m_cag = _MCompAG(x=5, **{"ser_doubled\x00": "evil", "doubled\x00": "evil2", "ok\x00": "v\x06"})
    c_cag = sanitize_model_utf8(m_cag)
    assert c_cag.model_extra == {"ok": "v"}
    assert _parse_unique_json(c_cag.model_dump_json(by_alias=True)) == {
        "ser_x": 5,
        "ok": "v",
        "ser_doubled": 10,
    }


def test_p1_r4_hostile_metaclasses_and_identity_weak_cache() -> None:
    """P1-R4 Iter 3 (F3): hostile __eq__/__hash__/__bool__ never crash, leak, or bypass."""
    import enum
    import gc
    import threading
    import types
    import typing
    import weakref
    from typing import Literal

    from pydantic import BaseModel, ConfigDict
    from pydantic_core import core_schema

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    # 1. Literal[RaisingEnum.A] does not invoke EnumType.__eq__ or __hash__.
    arm_enum = False

    class _RaisingEnumMeta(enum.EnumType):
        def __eq__(cls, other: object) -> bool:
            if arm_enum:
                raise RuntimeError("boom enum eq")
            return cls is other

        def __hash__(cls) -> int:
            if arm_enum:
                raise TypeError("boom enum hash")
            return object.__hash__(cls)

    class _RaisingEnum(enum.Enum, metaclass=_RaisingEnumMeta):
        A = "hello\x00"

    class _MRE(BaseModel):
        x: Literal[_RaisingEnum.A] = _RaisingEnum.A

    assert _MRE.__pydantic_complete__ is True
    arm_enum = True
    try:
        m_re = _MRE()
        assert has_str_fields(_MRE) is True
        assert sanitize_model_utf8(m_re) is m_re
        assert text_clean._model_fingerprint(_MRE) == text_clean._model_fingerprint(_MRE)
    finally:
        arm_enum = False

    # 2. Literal[AlwaysTrueEnum.A] retains NO strong reference in fingerprint tuples.
    class _AlwaysTrueEnumMeta(enum.EnumType):
        def __eq__(cls, other: object) -> bool:
            return True

        def __hash__(cls) -> int:
            return hash(int)

    def _build_ate_fp() -> tuple[weakref.ref[Any], Any]:
        from typing import Literal as _LocalLiteral

        class _ATE(enum.Enum, metaclass=_AlwaysTrueEnumMeta):
            A = "hello"

        class _MATE(BaseModel):
            x: _LocalLiteral[_ATE.A] = _ATE.A

        assert _MATE.__pydantic_complete__ is True
        return weakref.ref(_ATE), text_clean._model_fingerprint(_MATE)

    ate_ref, held_ate_fp = _build_ate_fp()
    for cleanup in getattr(typing, "_cleanups", ()):
        cleanup()
    gc.collect()
    assert ate_ref() is None
    assert held_ate_fp[4][0][1][0] == "literal"
    assert held_ate_fp[4][0][1][1][0][0] == "lit_unsafe"

    # 3. Literal[RaisingIntEnum.A] with hostile __eq__/__hash__/__bool__.
    arm_ie = False

    class _RaisingIEMeta(enum.EnumType):
        def __eq__(cls, other: object) -> bool:
            if arm_ie:
                raise RuntimeError("boom ie eq")
            return cls is other

        def __hash__(cls) -> int:
            if arm_ie:
                raise TypeError("boom ie hash")
            return object.__hash__(cls)

        def __bool__(cls) -> bool:
            if arm_ie:
                raise RuntimeError("boom ie bool")
            return True

    class _RaisingIE(enum.IntEnum, metaclass=_RaisingIEMeta):
        A = 7

    class _MRIE(BaseModel):
        x: Literal[_RaisingIE.A] = _RaisingIE.A

    assert _MRIE.__pydantic_complete__ is True
    arm_ie = True
    try:
        m_rie = _MRIE()
        assert has_str_fields(_MRIE) is False
        assert sanitize_model_utf8(m_rie) is m_rie
    finally:
        arm_ie = False
        for cleanup in getattr(typing, "_cleanups", ()):
            cleanup()

    # 4. UnhashableBox[int] & EvilBox[int] (hash collision with list + raising __eq__).
    class _UnhashableMeta(type):
        __hash__ = None  # type: ignore[assignment]

    class _UnhashableBox(metaclass=_UnhashableMeta):
        __class_getitem__ = classmethod(types.GenericAlias)

    class _MU(BaseModel):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        x: _UnhashableBox[int]  # type: ignore[type-arg]

    u_inst = _UnhashableBox()
    m_u = _MU(x=u_inst)
    assert has_str_fields(_MU) is True
    assert sanitize_model_utf8(m_u) is m_u

    arm_evil = False

    class _EvilHashListMeta(type):
        def __hash__(cls) -> int:
            return hash(list)

        def __eq__(cls, other: object) -> bool:
            if arm_evil:
                raise RuntimeError("boom evil box eq")
            return cls is other

    class _EvilBox(metaclass=_EvilHashListMeta):
        __class_getitem__ = classmethod(types.GenericAlias)

    class _MEvil(BaseModel):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        x: _EvilBox[int]  # type: ignore[type-arg]

    arm_evil = True
    assert text_clean._ann_signature(_EvilBox[int], set()) == text_clean._ann_signature(  # type: ignore[type-arg]
        _EvilBox[int], set()  # type: ignore[type-arg]
    )
    assert has_str_fields(_MEvil) is True
    m_ev = _MEvil(x=_EvilBox())
    assert sanitize_model_utf8(m_ev) is m_ev

    # 5. SpoofListStr[int] (AlwaysTrue + hash(list) + core_schema list[str]) cannot bypass.
    class _SpoofListMeta(type):
        def __hash__(cls) -> int:
            return hash(list)

        def __eq__(cls, other: object) -> bool:
            return True

    class _SpoofListStr(metaclass=_SpoofListMeta):
        __class_getitem__ = classmethod(types.GenericAlias)

        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return core_schema.list_schema(core_schema.str_schema())

    class _MSS(BaseModel):
        x: _SpoofListStr[int]  # type: ignore[type-arg]

    assert has_str_fields(_MSS) is True
    m_ss = _MSS(x=["pwned\x00\udc80"])
    out_ss = sanitize_model_utf8(m_ss)
    assert out_ss is not m_ss
    assert out_ss.x == ["pwned€"]

    # 6. AlwaysTrueModelMeta: seen_models, plans, fp_cache, deps, and cache stay disjoint.
    base_meta: Any = type(BaseModel)
    arm_at = False

    class _AlwaysTrueModelMeta(base_meta):  # type: ignore[misc,valid-type]
        def __eq__(cls, other: object) -> bool:
            return True if arm_at else cls is other

        def __hash__(cls) -> int:
            return 1337 if arm_at else object.__hash__(cls)

    class _ATInt(BaseModel, metaclass=_AlwaysTrueModelMeta):
        x: int = 1

    class _ATStr(BaseModel, metaclass=_AlwaysTrueModelMeta):
        s: str = "ok"

    class _PairRev(BaseModel):
        pair: tuple[_ATStr, _ATInt]

    class _AnyWrap(BaseModel):
        a: Any
        b: Any

    class _TypedWrap(BaseModel):
        a: _ATInt
        b: _ATStr

    arm_at = True
    assert has_str_fields(_ATInt) is False
    assert has_str_fields(_ATStr) is True
    assert _ATInt in text_clean._MODEL_PLAN_CACHE
    assert _ATStr in text_clean._MODEL_PLAN_CACHE
    assert text_clean._MODEL_PLAN_CACHE[_ATInt].plan != text_clean._MODEL_PLAN_CACHE[_ATStr].plan

    assert has_str_fields(_PairRev) is True
    pr = _PairRev(pair=(_ATStr(s="pwned\x00\udc80"), _ATInt(x=1)))
    assert sanitize_model_utf8(pr).pair[0].s == "pwned€"

    aw = _AnyWrap(a=_ATInt(x=1), b=_ATStr(s="pwned\x00\udc80"))
    assert sanitize_model_utf8(aw).b.s == "pwned€"

    assert has_str_fields(_TypedWrap) is True
    tw = _TypedWrap(a=_ATInt(x=1), b=_ATStr(s="typed\x00\udc80"))
    assert sanitize_model_utf8(tw).b.s == "typed€"

    # 7. AlwaysFalseModelMeta, RaisingEqModelMeta, UnhashableModelMeta, RaisingBoolModelMeta.
    class _AlwaysFalseModelMeta(base_meta):  # type: ignore[misc,valid-type]
        def __eq__(cls, other: object) -> bool:
            return False

        def __hash__(cls) -> int:
            return 77

    class _AFM(BaseModel, metaclass=_AlwaysFalseModelMeta):
        x: int = 1

    assert has_str_fields(_AFM) is False
    assert _AFM in text_clean._MODEL_PLAN_CACHE
    assert text_clean._MODEL_PLAN_CACHE.get(_AFM) is not None

    arm_rm = False

    class _RaisingModelMeta(base_meta):  # type: ignore[misc,valid-type]
        def __eq__(cls, other: object) -> bool:
            if arm_rm:
                raise RuntimeError("boom model eq")
            return cls is other

        def __hash__(cls) -> int:
            if arm_rm:
                raise TypeError("boom model hash")
            return object.__hash__(cls)

        def __bool__(cls) -> bool:
            if arm_rm:
                raise RuntimeError("boom model bool")
            return True

    class _RM(BaseModel, metaclass=_RaisingModelMeta):
        x: int = 1

    arm_rm = True
    m_rm = _RM(x=5)
    assert has_str_fields(_RM) is False
    assert sanitize_model_utf8(m_rm) is m_rm
    assert _RM in text_clean._MODEL_PLAN_CACHE
    assert text_clean._MODEL_PLAN_CACHE[_RM].plan == ((), False)
    popped = text_clean._MODEL_PLAN_CACHE.pop(_RM)
    assert popped.plan == ((), False)
    assert _RM not in text_clean._MODEL_PLAN_CACHE
    assert text_clean._MODEL_PLAN_CACHE.pop(_RM, None) is None

    # Direct UnhashableModelMeta (__hash__ = None at class creation time).
    class _UnhashableModelMeta(base_meta):  # type: ignore[misc,valid-type]
        __hash__ = None

    class _UM(BaseModel, metaclass=_UnhashableModelMeta):
        x: int = 1

    with pytest.raises(TypeError):
        hash(_UM)
    m_um = _UM(x=9)
    assert has_str_fields(_UM) is False
    assert _UM in text_clean._MODEL_PLAN_CACHE
    assert sanitize_model_utf8(m_um) is m_um

    # 8. Isolated _IdentityWeakModelCache: GC eviction, overwrite ref reuse, reused-id non-eviction.
    iso_lock = threading.RLock()
    iso_cache = text_clean._IdentityWeakModelCache(iso_lock)
    dummy_entry = text_clean._CachedModelPlan(
        plan=((), False),
        fingerprint=(True, None, False, False, ()),
        deps=(),
    )

    class _TempA(BaseModel):
        x: int = 1

    iso_cache[_TempA] = dummy_entry
    first_ref = iso_cache._entries[id(_TempA)][0]
    iso_cache[_TempA] = dummy_entry
    assert iso_cache._entries[id(_TempA)][0] is first_ref
    assert len(iso_cache) == 1

    # Simulate stale callback firing after another live class overwrote the same id slot.
    def _make_evict_pair() -> tuple[int, weakref.ref[Any]]:
        class _OldDyn(BaseModel):
            x: int = 1

        iso_cache[_OldDyn] = dummy_entry
        old_id = id(_OldDyn)
        old_ref = iso_cache._entries[old_id][0]
        # Replace slot under same key with a live ref before _OldDyn is GC'd.
        iso_cache._entries[old_id] = (weakref.ref(_TempA), dummy_entry)
        return old_id, old_ref

    reused_id, old_weak = _make_evict_pair()
    with iso_lock:
        # Running gc.collect() while holding the same RLock verifies zero deadlock in _evict.
        gc.collect()
    assert old_weak() is None
    assert reused_id in iso_cache._entries
    assert iso_cache._entries[reused_id][0]() is _TempA

    # Normal dynamic model GC auto-evicts from _entries.
    def _insert_ephemeral() -> tuple[int, weakref.ref[Any]]:
        class _Eph(BaseModel):
            x: int = 1

        iso_cache[_Eph] = dummy_entry
        return id(_Eph), weakref.ref(_Eph)

    eph_id, eph_ref = _insert_ephemeral()
    gc.collect()
    assert eph_ref() is None
    assert eph_id not in iso_cache._entries

    iso_cache.clear()
    assert len(iso_cache) == 0
    with pytest.raises(KeyError):
        _ = iso_cache[_TempA]
    with pytest.raises(KeyError):
        iso_cache.pop(_TempA)


def test_p1_r4_int_enum_raising_value_and_spoofed_meta() -> None:
    """P1-R4 Iter 3 (F4a/F4b): int.__int__ avoids IntEnum.value; exact class identity for meta."""
    import enum
    from typing import Annotated, Literal

    from annotated_types import Ge, Gt, Interval, Le, Len, Lt, MaxLen, MinLen, MultipleOf
    from pydantic import BaseModel
    from pydantic.types import AllowInfNan, Strict
    from pydantic_core import core_schema

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    # F4a: IntEnum overriding both @property def value and def __int__ to raise.
    class _RaisingValIE(enum.IntEnum):
        A = 1

        @property
        def value(self) -> int:
            raise RuntimeError("boom in IntEnum.value")

        def __int__(self) -> int:
            raise RuntimeError("boom in IntEnum.__int__")

    class _MRV(BaseModel):
        x: Literal[_RaisingValIE.A] = _RaisingValIE.A

    lit_sig = text_clean._literal_arg_signature(_RaisingValIE.A)
    assert lit_sig[0] == "lit_ie"
    assert lit_sig[2] == 1 and type(lit_sig[2]) is int
    assert has_str_fields(_MRV) is False
    m_rv = _MRV()
    assert sanitize_model_utf8(m_rv) is m_rv

    # F4b: All 11 pinned metadata classes (incl. _ProtocolMeta Interval & Len) are safe.
    for real_item in (
        Gt(0),
        Ge(0),
        Lt(10),
        Le(10),
        Interval(gt=0, lt=10),
        MultipleOf(2),
        MinLen(1),
        MaxLen(5),
        Len(1, 5),
        Strict(),
        AllowInfNan(False),
    ):
        assert text_clean._is_safe_meta_item(real_item) is True

    # Spoofed Gt subclass matching __module__="annotated_types" and __name__="Gt" is rejected.
    class _SpoofGt(Gt):
        @classmethod
        def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
            return core_schema.str_schema()

    _SpoofGt.__module__ = "annotated_types"
    _SpoofGt.__name__ = "Gt"
    _SpoofGt.__qualname__ = "Gt"

    spoof_inst = _SpoofGt(0)
    assert text_clean._is_safe_meta_item(spoof_inst) is False

    class _SpoofMetaM(BaseModel):
        x: Annotated[int, Gt(0)]

    assert has_str_fields(_SpoofMetaM) is False
    fp_real = text_clean._model_fingerprint(_SpoofMetaM)

    _SpoofMetaM.model_fields["x"].metadata = [spoof_inst]
    _SpoofMetaM.model_rebuild(force=True)
    assert text_clean._model_fingerprint(_SpoofMetaM) != fp_real
    assert has_str_fields(_SpoofMetaM) is True
    out_sp = sanitize_model_utf8(_SpoofMetaM(x="pwned\x00\udc80"))  # type: ignore[arg-type]
    assert out_sp.x == "pwned€"


def test_p1_r4_fp_cache_monotonicity_and_dep_merge_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-R4 Iter 3 (P3-4): fp_cache merges deps_map on miss; 2-field dep conflict retries."""
    from pydantic import BaseModel

    import cyelec.text_clean as text_clean
    from cyelec.text_clean import has_str_fields, sanitize_model_utf8

    # 1. Call-local fp_cache monotonicity across mid-call dependency rebuild (Rev 2 P3-4).
    class _FCChild(BaseModel):
        x: int = 1

    class _FCParentA(BaseModel):
        c: _FCChild

    class _FCParentB(BaseModel):
        c: _FCChild

    # Warm global cache for _FCChild and _FCParentA only (leave _FCParentB uncached).
    assert has_str_fields(_FCChild) is False
    assert has_str_fields(_FCParentA) is False
    assert _FCParentB not in text_clean._MODEL_PLAN_CACHE

    fp_cache: text_clean._FpCache = {}
    assert text_clean._resolve_plan(_FCParentA, fp_cache) == ((), False)
    fp_v1 = fp_cache[id(_FCChild)][1]

    # Rebuild _FCChild int -> str mid-call without touching _MODEL_PLAN_CACHE[_FCChild].
    _FCChild.model_fields["x"].annotation = str
    _FCChild.model_rebuild(force=True)

    # Resolving uncached _FCParentB recomputes live and MUST refresh fp_cache[id(_FCChild)].
    assert text_clean._resolve_plan(_FCParentB, fp_cache) == (("c",), False)
    fp_v2 = fp_cache[id(_FCChild)][1]
    assert fp_v2 != fp_v1

    # Re-resolving _FCChild with the same fp_cache now observes fp_v2 and invalidates stale plan.
    assert text_clean._resolve_plan(_FCChild, fp_cache) == (("x",), False)

    # End-to-end sanitize_model_utf8 with rebuild triggered between parent_a and parent_b.
    class _E2EChild(BaseModel):
        x: int = 1

    class _E2EParentA(BaseModel):
        c: _E2EChild

    class _E2EParentB(BaseModel):
        c: _E2EChild

    class _E2EHolder(BaseModel):
        a: Any
        b: Any

    assert has_str_fields(_E2EChild) is False
    assert has_str_fields(_E2EParentA) is False
    pa = _E2EParentA(c=_E2EChild(x=1))
    pb_dirty = _E2EParentB.model_construct(c=_E2EChild.model_construct(x="late\x00\udc80"))
    orig_resolve = text_clean._resolve_plan
    rebuilt_e2e = False

    def _hook_resolve(cls: type[BaseModel], cache: Any = None) -> tuple[tuple[str, ...], bool]:
        nonlocal rebuilt_e2e
        if cls is _E2EParentB and not rebuilt_e2e:
            rebuilt_e2e = True
            _E2EChild.model_fields["x"].annotation = str
            _E2EChild.model_rebuild(force=True)
        return orig_resolve(cls, cache)

    monkeypatch.setattr(text_clean, "_resolve_plan", _hook_resolve)
    out_holder = sanitize_model_utf8(_E2EHolder(a=pa, b=pb_dirty))
    monkeypatch.undo()
    assert rebuilt_e2e is True
    assert out_holder.b.c.x == "late€"

    # 2. Two-field mid-scan dependency rebuild triggers _merge_dep_fingerprints conflict retry.
    class _DepC(BaseModel):
        x: int = 1

    class _TwoFieldParent(BaseModel):
        a: _DepC
        b: _DepC

    orig_field_check = text_clean._field_may_contain_str
    field_calls = 0
    saw_field_raced = False

    def _hook_two_field(root_ann: Any, root_meta: Any, deps_out: Any) -> tuple[bool, bool, bool]:
        nonlocal field_calls, saw_field_raced
        field_calls += 1
        if field_calls == 2:
            _DepC.model_fields["x"].annotation = str
            _DepC.model_rebuild(force=True)
        res = orig_field_check(root_ann, root_meta, deps_out)
        if res[2]:
            saw_field_raced = True
        return res

    monkeypatch.setattr(text_clean, "_field_may_contain_str", _hook_two_field)
    assert has_str_fields(_TwoFieldParent) is True
    monkeypatch.undo()
    assert saw_field_raced is True
    out_two = sanitize_model_utf8(
        _TwoFieldParent(a=_DepC(x="a\x00\udc80"), b=_DepC(x="b\x00\udc80"))  # type: ignore[arg-type]
    )
    assert out_two.a.x == "a€"
    assert out_two.b.x == "b€"
