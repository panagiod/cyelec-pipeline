"""Spatial acceleration helpers for NetworkX conduit graph construction & Euclidean MST bridging.

Provides:
1. `EdgeSpatialGrid`: Exact O(1)-average nearest-edge lookup with super-cover 2D DDA cell
   traversal, isolated oversized-edge tracking, expanding Chebyshev ring search, and exact
   NetworkX `EdgeView.__iter__` order isomorphism under dynamic edge splits.
2. `connect_components_prim_mst`: Single global scipy cKDTree Borůvka MST (with direct
   bit-partition for <= 4 active components and exact 1e-9 tie-breaking) bridging disconnected
   room components in O(N log N) time.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Iterator
from typing import Any

import networkx as nx
import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

NodeXY = tuple[int, int]
EdgePair = tuple[NodeXY, NodeXY]
_MstEntry = tuple[float, NodeXY, NodeXY, int, int]

_MAX_EDGE_CELLS = 400
_DDA_EPS = 1e-12
_MAX_SEARCH_RING = 16
_MST_TIE_EPS = 1e-9
_SENTINEL_ORDER: tuple[int, int] = (10**12, 10**12)


def _canonical_edge(u: NodeXY, v: NodeXY) -> EdgePair:
    return (u, v) if u <= v else (v, u)


def _point_to_segment_sq(
    x: float,
    y: float,
    u: NodeXY,
    v: NodeXY,
) -> tuple[float, float, float]:
    """Return `(dist_sq, proj_x, proj_y)` from `(x, y)` to segment `u -> v`."""
    ax, ay = u
    bx, by = v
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
    return ddx * ddx + ddy * ddy, px, py


def _iter_ring_cells(gx: int, gy: int, r: int) -> Iterator[tuple[int, int]]:
    """Yield every unique cell on the Chebyshev perimeter of radius `r` around `(gx, gy)`."""
    if r == 0:
        yield (gx, gy)
        return
    y_lo = gy - r
    y_hi = gy + r
    for ix in range(gx - r, gx + r + 1):
        yield (ix, y_lo)
        yield (ix, y_hi)
    x_lo = gx - r
    x_hi = gx + r
    for iy in range(y_lo + 1, y_hi):
        yield (x_lo, iy)
        yield (x_hi, iy)


class EdgeSpatialGrid:
    """2D uniform grid spatial index over graph edges supporting exact nearest-edge queries."""

    def __init__(self, graph: nx.Graph, cell_mm: float = 2000.0) -> None:
        if cell_mm <= 0.0:
            raise ValueError("cell_mm must be positive")
        self._cell = float(cell_mm)
        self._grid: dict[tuple[int, int], set[EdgePair]] = {}
        self._edge_cells: dict[EdgePair, list[tuple[int, int]]] = {}
        self._edge_order: dict[EdgePair, tuple[int, int]] = {}
        self._edge_oriented: dict[EdgePair, EdgePair] = {}
        self._oversized_edges: set[EdgePair] = set()
        self._node_rank: dict[NodeXY, int] = {node: idx for idx, node in enumerate(graph.nodes())}
        self._next_node_rank = len(self._node_rank)
        self._seq = 0
        self._min_gx: int | None = None
        self._max_gx: int | None = None
        self._min_gy: int | None = None
        self._max_gy: int | None = None
        for u, v in graph.edges():
            self.add_edge(u, v)

    def add_node(self, node: NodeXY) -> None:
        """Record node insertion rank to match NetworkX `EdgeView.__iter__` ordering."""
        if node not in self._node_rank:
            self._node_rank[node] = self._next_node_rank
            self._next_node_rank += 1

    def _cells_for_edge(self, u: NodeXY, v: NodeXY) -> list[tuple[int, int]]:
        """Super-cover 2D grid DDA returning every grid cell intersected by segment `u -> v`."""
        c = self._cell
        ax, ay = float(u[0]), float(u[1])
        bx, by = float(v[0]), float(v[1])
        gx0 = math.floor(ax / c)
        gy0 = math.floor(ay / c)
        gx1 = math.floor(bx / c)
        gy1 = math.floor(by / c)
        dx = bx - ax
        dy = by - ay

        if dy == 0.0:
            lo, hi = (gx0, gx1) if gx0 <= gx1 else (gx1, gx0)
            if hi - lo + 1 > _MAX_EDGE_CELLS:
                return []
            return [(gx, gy0) for gx in range(lo, hi + 1)]
        if dx == 0.0:
            lo, hi = (gy0, gy1) if gy0 <= gy1 else (gy1, gy0)
            if hi - lo + 1 > _MAX_EDGE_CELLS:
                return []
            return [(gx0, gy) for gy in range(lo, hi + 1)]

        if abs(gx1 - gx0) + abs(gy1 - gy0) + 1 > _MAX_EDGE_CELLS:
            return []

        step_x = 1 if dx > 0.0 else -1
        step_y = 1 if dy > 0.0 else -1
        off_x = 1 if step_x > 0 else 0
        off_y = 1 if step_y > 0 else 0
        gx, gy = gx0, gy0
        cells: list[tuple[int, int]] = [(gx, gy)]

        while gx != gx1 or gy != gy1:
            can_x = gx != gx1
            can_y = gy != gy1
            if can_x and can_y:
                # Recompute crossing parameters directly to eliminate accumulated step drift.
                tx = ((gx + off_x) * c - ax) / dx
                ty = ((gy + off_y) * c - ay) / dy
                if abs(tx - ty) <= _DDA_EPS:
                    cells.append((gx + step_x, gy))
                    cells.append((gx, gy + step_y))
                    gx += step_x
                    gy += step_y
                    cells.append((gx, gy))
                elif tx < ty:
                    gx += step_x
                    cells.append((gx, gy))
                else:
                    gy += step_y
                    cells.append((gx, gy))
            elif can_x:
                gx += step_x
                cells.append((gx, gy))
            else:
                gy += step_y
                cells.append((gx, gy))
            if len(cells) > _MAX_EDGE_CELLS:
                return []
        return cells

    def add_edge(self, u: NodeXY, v: NodeXY) -> None:
        if u == v:
            return
        key = _canonical_edge(u, v)
        if key in self._edge_cells:
            return
        self.add_node(u)
        self.add_node(v)
        ru = self._node_rank[u]
        rv = self._node_rank[v]
        if ru <= rv:
            oriented: EdgePair = (u, v)
            owner_rank = ru
        else:
            oriented = (v, u)
            owner_rank = rv

        cells = self._cells_for_edge(u, v)
        self._edge_cells[key] = cells
        self._edge_order[key] = (owner_rank, self._seq)
        self._edge_oriented[key] = oriented
        self._seq += 1
        if not cells:
            self._oversized_edges.add(key)
            return

        c = self._cell
        cgx0 = math.floor(min(u[0], v[0]) / c)
        cgx1 = math.floor(max(u[0], v[0]) / c)
        cgy0 = math.floor(min(u[1], v[1]) / c)
        cgy1 = math.floor(max(u[1], v[1]) / c)
        if self._min_gx is None or cgx0 < self._min_gx:
            self._min_gx = cgx0
        if self._max_gx is None or cgx1 > self._max_gx:
            self._max_gx = cgx1
        if self._min_gy is None or cgy0 < self._min_gy:
            self._min_gy = cgy0
        if self._max_gy is None or cgy1 > self._max_gy:
            self._max_gy = cgy1

        for cell in cells:
            self._grid.setdefault(cell, set()).add(key)

    def remove_edge(self, u: NodeXY, v: NodeXY) -> None:
        key = _canonical_edge(u, v)
        cells = self._edge_cells.pop(key, None)
        self._edge_order.pop(key, None)
        self._edge_oriented.pop(key, None)
        if cells is None:
            return
        if not cells:
            self._oversized_edges.discard(key)
            return
        for cell in cells:
            bucket = self._grid.get(cell)
            if bucket is not None:
                bucket.discard(key)
                if not bucket:
                    del self._grid[cell]
        if not self._grid:
            self._min_gx = None
            self._max_gx = None
            self._min_gy = None
            self._max_gy = None

    def _nearest_edge_exhaustive(
        self,
        graph: nx.Graph,
        x: float,
        y: float,
    ) -> tuple[EdgePair | None, float, float]:
        """Exhaustive fallback preserving exact `(owner_rank, seq)` tie-break parity."""
        best_edge: EdgePair | None = None
        best_order = _SENTINEL_ORDER
        best_px = 0.0
        best_py = 0.0
        best_d_sq = float("inf")

        for idx, (u, v) in enumerate(graph.edges()):
            key = _canonical_edge(u, v)
            oriented = self._edge_oriented.get(key, (u, v))
            ax, ay = oriented[0]
            bx, by = oriented[1]
            dx_box = (
                ((ax - x) if x < ax else ((x - bx) if x > bx else 0.0))
                if ax <= bx
                else ((bx - x) if x < bx else ((x - ax) if x > ax else 0.0))
            )
            dy_box = (
                ((ay - y) if y < ay else ((y - by) if y > by else 0.0))
                if ay <= by
                else ((by - y) if y < by else ((y - ay) if y > ay else 0.0))
            )
            if dx_box * dx_box + dy_box * dy_box > best_d_sq:
                continue
            d_sq, px, py = _point_to_segment_sq(x, y, oriented[0], oriented[1])
            ord_e = self._edge_order.get(key, (10**12, idx))
            if d_sq < best_d_sq or (d_sq == best_d_sq and ord_e < best_order):
                best_d_sq = d_sq
                best_edge = oriented
                best_order = ord_e
                best_px = px
                best_py = py
        return best_edge, best_px, best_py

    def nearest_edge(
        self,
        graph: nx.Graph,
        x: float,
        y: float,
    ) -> tuple[EdgePair | None, float, float]:
        """Return exact nearest `(edge, proj_x, proj_y)` in `graph` to `(x, y)`."""
        best_edge: EdgePair | None = None
        best_order = _SENTINEL_ORDER
        best_px = 0.0
        best_py = 0.0
        best_d_sq = float("inf")

        # Always inspect oversized (> _MAX_EDGE_CELLS) edges directly so one long span
        # never disables the grid index for local edges.
        for key in self._oversized_edges:
            oriented = self._edge_oriented[key]
            d_sq, px, py = _point_to_segment_sq(x, y, oriented[0], oriented[1])
            ord_e = self._edge_order.get(key, _SENTINEL_ORDER)
            if d_sq < best_d_sq or (d_sq == best_d_sq and ord_e < best_order):
                best_d_sq = d_sq
                best_edge = oriented
                best_order = ord_e
                best_px = px
                best_py = py

        if (
            self._grid
            and self._min_gx is not None
            and self._max_gx is not None
            and self._min_gy is not None
            and self._max_gy is not None
        ):
            c = self._cell
            gx = math.floor(x / c)
            gy = math.floor(y / c)
            base_margin = max(
                0.0,
                min(x - gx * c, (gx + 1) * c - x, y - gy * c, (gy + 1) * c - y),
            )
            max_bbox_r = max(
                abs(gx - self._min_gx),
                abs(gx - self._max_gx),
                abs(gy - self._min_gy),
                abs(gy - self._max_gy),
            )
            ring_limit = min(max_bbox_r, _MAX_SEARCH_RING)
            max_ring_cells = max(64, 4 * len(self._edge_cells))
            scale_xy = max(abs(x), abs(y))
            seen: set[EdgePair] = set()

            for r in range(ring_limit + 1):
                for cell in _iter_ring_cells(gx, gy, r):
                    bucket = self._grid.get(cell)
                    if not bucket:
                        continue
                    for key in bucket:
                        if key in seen:
                            continue
                        seen.add(key)
                        oriented = self._edge_oriented[key]
                        d_sq, px, py = _point_to_segment_sq(x, y, oriented[0], oriented[1])
                        ord_e = self._edge_order.get(key, _SENTINEL_ORDER)
                        if d_sq < best_d_sq or (d_sq == best_d_sq and ord_e < best_order):
                            best_d_sq = d_sq
                            best_edge = oriented
                            best_order = ord_e
                            best_px = px
                            best_py = py

                if best_edge is not None:
                    if r >= max_bbox_r:
                        return best_edge, best_px, best_py
                    d_min = r * c + base_margin
                    safe_d_min = d_min - 1e-9 - 1e-12 * max(d_min, scale_xy)
                    # Strict `<` guarantees no unseen edge outside ring `r` can tie `best_order`.
                    if safe_d_min > 0.0 and best_d_sq < safe_d_min * safe_d_min:
                        return best_edge, best_px, best_py

                if r >= 1 and (2 * r + 1) ** 2 > max_ring_cells:
                    break
        elif self._oversized_edges and best_edge is not None:
            return best_edge, best_px, best_py

        return self._nearest_edge_exhaustive(graph, x, y)


def _update_slot_best(
    slot_best: dict[int, _MstEntry],
    slot: int,
    d_mm: float,
    u_c: NodeXY,
    v_c: NodeXY,
    su: int,
    sv: int,
) -> None:
    prev = slot_best.get(slot)
    if (
        prev is None
        or d_mm < prev[0] - _MST_TIE_EPS
        or (abs(d_mm - prev[0]) <= _MST_TIE_EPS and (u_c, v_c) < (prev[1], prev[2]))
    ):
        slot_best[slot] = (d_mm, u_c, v_c, su, sv)


def _compare_mst_candidates(a: _MstEntry, b: _MstEntry) -> int:
    if a[0] < b[0] - _MST_TIE_EPS:
        return -1
    if b[0] < a[0] - _MST_TIE_EPS:
        return 1
    if (a[1], a[2]) < (b[1], b[2]):
        return -1
    if (a[1], a[2]) > (b[1], b[2]):
        return 1
    return 0


def _boruvka_query_side(
    src_idx: NDArray[np.intp],
    dst_idx: NDArray[np.intp],
    all_coords: NDArray[np.float64],
    all_nodes: list[NodeXY],
    node_slot: NDArray[np.int64],
    num_active: int,
    slot_best: dict[int, _MstEntry],
    *,
    symmetric: bool,
) -> None:
    """Query `src_idx` against a `cKDTree` over `dst_idx` and resolve exact `1e-9` ties."""
    if len(src_idx) == 0 or len(dst_idx) == 0:
        return
    if symmetric and len(src_idx) < len(dst_idx):
        src_idx, dst_idx = dst_idx, src_idx

    dst_tree = cKDTree(all_coords[dst_idx])
    dists_raw, _ = dst_tree.query(all_coords[src_idx], k=1)
    dists = np.asarray(dists_raw, dtype=np.float64).reshape(-1)
    src_slots = node_slot[src_idx]

    local_min: NDArray[np.float64] = np.full(num_active, np.inf, dtype=np.float64)
    for slot, entry in slot_best.items():
        local_min[slot] = entry[0]
    np.minimum.at(local_min, src_slots, dists)

    cand_pos = np.flatnonzero(dists <= local_min[src_slots] * (1.0 + 1e-14) + _MST_TIE_EPS)
    for pos in cand_pos:
        i = int(src_idx[int(pos)])
        si = int(node_slot[i])
        md = float(local_min[si])
        radius = md * (1.0 + 1e-14) + 2.0 * _MST_TIE_EPS
        u = all_nodes[i]
        for hit in dst_tree.query_ball_point(all_coords[i], r=radius):
            j = int(dst_idx[int(hit)])
            sj = int(node_slot[j])
            v = all_nodes[j]
            d_mm = math.hypot(u[0] - v[0], u[1] - v[1])
            u_c, v_c = _canonical_edge(u, v)
            _update_slot_best(slot_best, si, d_mm, u_c, v_c, si, sj)
            if symmetric:
                _update_slot_best(slot_best, sj, d_mm, u_c, v_c, si, sj)


def _boruvka_query_bit_partition(
    query_nodes: NDArray[np.intp],
    all_coords: NDArray[np.float64],
    all_nodes: list[NodeXY],
    node_slot: NDArray[np.int64],
    num_active: int,
    slot_best: dict[int, _MstEntry],
) -> None:
    """Resolve nearest foreign neighbors via `ceil(log2(num_active))` bit-partition passes."""
    n_bits = (num_active - 1).bit_length()
    q_slots = node_slot[query_nodes]
    for bit in range(n_bits):
        all_one: NDArray[np.bool_] = ((node_slot >> bit) & 1) == 1
        dst_zero = np.flatnonzero(~all_one)
        dst_one = np.flatnonzero(all_one)
        q_one: NDArray[np.bool_] = ((q_slots >> bit) & 1) == 1
        src_zero = query_nodes[~q_one]
        src_one = query_nodes[q_one]
        if num_active == 2 and len(query_nodes) == len(all_nodes):
            _boruvka_query_side(
                src_zero,
                dst_one,
                all_coords,
                all_nodes,
                node_slot,
                num_active,
                slot_best,
                symmetric=True,
            )
            return
        _boruvka_query_side(
            src_zero,
            dst_one,
            all_coords,
            all_nodes,
            node_slot,
            num_active,
            slot_best,
            symmetric=False,
        )
        _boruvka_query_side(
            src_one,
            dst_zero,
            all_coords,
            all_nodes,
            node_slot,
            num_active,
            slot_best,
            symmetric=False,
        )


def _boruvka_query_global(
    global_tree: Any,
    all_coords: NDArray[np.float64],
    all_nodes: list[NodeXY],
    node_slot: NDArray[np.int64],
    num_active: int,
) -> dict[int, _MstEntry]:
    """Find each active component's exact minimum outgoing edge via progressive `k` queries."""
    n_nodes = len(all_nodes)
    pending: NDArray[np.intp] = np.arange(n_nodes, dtype=np.intp)
    min_d: NDArray[np.float64] = np.full(num_active, np.inf, dtype=np.float64)
    node_best_d: NDArray[np.float64] = np.full(n_nodes, np.inf, dtype=np.float64)

    for k_req in (8, 32, 128):
        if len(pending) == 0:
            break
        k = min(k_req, n_nodes)
        dists_raw, idxs_raw = global_tree.query(all_coords[pending], k=k)
        dists = np.asarray(dists_raw, dtype=np.float64).reshape(len(pending), k)
        idxs = np.asarray(idxs_raw, dtype=np.int64).reshape(len(pending), k)

        pend_slots = node_slot[pending]
        valid = idxs < n_nodes
        safe_idxs = np.where(valid, idxs, 0)
        foreign = valid & (node_slot[safe_idxs] != pend_slots[:, None])
        has_foreign = foreign.any(axis=1)

        if has_foreign.any():
            hit_rows = np.flatnonzero(has_foreign)
            first_pos = np.argmax(foreign[hit_rows], axis=1)
            hit_nodes = pending[hit_rows]
            hit_dists = dists[hit_rows, first_pos]
            np.minimum.at(min_d, node_slot[hit_nodes], hit_dists)
            node_best_d[hit_nodes] = np.minimum(node_best_d[hit_nodes], hit_dists)

        miss_rows = np.flatnonzero(~has_foreign)
        if len(miss_rows) == 0 or k == n_nodes:
            pending = np.empty(0, dtype=np.intp)
            break

        # Prune only interior nodes whose k-th neighbor already exceeds their component min_d.
        last_d = dists[miss_rows, -1]
        miss_slots = pend_slots[miss_rows]
        keep = last_d <= min_d[miss_slots] * (1.0 + 1e-14) + _MST_TIE_EPS
        pending = pending[miss_rows[keep]]

    slot_best: dict[int, _MstEntry] = {}
    cand_nodes = np.flatnonzero(
        np.isfinite(node_best_d)
        & (node_best_d <= min_d[node_slot] * (1.0 + 1e-14) + _MST_TIE_EPS)
    )
    for node_i in cand_nodes:
        i = int(node_i)
        si = int(node_slot[i])
        md = float(min_d[si])
        radius = md * (1.0 + 1e-14) + 2.0 * _MST_TIE_EPS
        u = all_nodes[i]
        for hit in global_tree.query_ball_point(all_coords[i], r=radius):
            j = int(hit)
            sj = int(node_slot[j])
            if sj == si:
                continue
            v = all_nodes[j]
            d_mm = math.hypot(u[0] - v[0], u[1] - v[1])
            u_c, v_c = _canonical_edge(u, v)
            _update_slot_best(slot_best, si, d_mm, u_c, v_c, si, sj)

    if len(pending) > 0:
        _boruvka_query_bit_partition(
            pending, all_coords, all_nodes, node_slot, num_active, slot_best
        )
    return slot_best


def connect_components_prim_mst(
    graph: nx.Graph,
    add_bridge_edge: Callable[..., Any],
) -> None:
    """Connect all disconnected graph components using exact Euclidean MST via global cKDTree."""
    components = [sorted(c) for c in nx.connected_components(graph)]
    n_comps = len(components)
    if n_comps <= 1:
        return

    all_nodes: list[NodeXY] = []
    comp_ids: list[int] = []
    for cid, comp in enumerate(components):
        all_nodes.extend(comp)
        comp_ids.extend([cid] * len(comp))

    all_coords: NDArray[np.float64] = np.array(all_nodes, dtype=np.float64)
    node_comp: NDArray[np.int64] = np.array(comp_ids, dtype=np.int64)
    parent = list(range(n_comps))
    dsu_rank = [0] * n_comps

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> bool:
        ra = _find(a)
        rb = _find(b)
        if ra == rb:
            return False
        if dsu_rank[ra] < dsu_rank[rb]:
            parent[ra] = rb
        elif dsu_rank[ra] > dsu_rank[rb]:
            parent[rb] = ra
        else:
            parent[rb] = ra
            dsu_rank[ra] += 1
        return True

    global_tree: Any = cKDTree(all_coords) if n_comps > 4 else None
    all_indices: NDArray[np.intp] = np.arange(len(all_nodes), dtype=np.intp)

    while True:
        active_roots = sorted({_find(c) for c in range(n_comps)})
        num_active = len(active_roots)
        if num_active <= 1:
            break
        root_to_slot = {root: slot for slot, root in enumerate(active_roots)}
        comp_slot: NDArray[np.int64] = np.array(
            [root_to_slot[_find(c)] for c in range(n_comps)], dtype=np.int64
        )
        node_slot: NDArray[np.int64] = comp_slot[node_comp]

        if num_active <= 4:
            slot_best: dict[int, _MstEntry] = {}
            _boruvka_query_bit_partition(
                all_indices, all_coords, all_nodes, node_slot, num_active, slot_best
            )
        else:
            if global_tree is None:
                global_tree = cKDTree(all_coords)
            slot_best = _boruvka_query_global(
                global_tree, all_coords, all_nodes, node_slot, num_active
            )

        round_edges = sorted(slot_best.values(), key=functools.cmp_to_key(_compare_mst_candidates))
        merges = 0
        for d_mm, u_c, v_c, su, sv in round_edges:
            if _union(active_roots[su], active_roots[sv]):
                bridge_pen = 5.0 if (d_mm / 1000.0) > 1.5 else 1.25
                add_bridge_edge(graph, u_c, v_c, penalty=bridge_pen, kind="bridge")
                merges += 1
        if merges == 0:
            break
