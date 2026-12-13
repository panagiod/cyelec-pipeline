"""Tier 1 happy-path tests for F04 (solver/routing/balancer/KB) & F06 (CAD/BIM/PDF ingest)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import ezdxf
import networkx as nx
import numpy as np
import pytest
from tests.e2e_hybrid.helpers import (
    FIXTURES_DIR,
    GOLDEN_PATH,
    build_cp1253_greek_dxf,
    build_minimal_house_dxf,
    build_minimal_vector_pdf,
)

from cyelec.ingest.blueprint_cv import mask_to_orthogonal_polygon
from cyelec.ingest.dwg_bridge import convert_dwg_to_dxf
from cyelec.ingest.dxf_ingest import ingest_dxf, ingest_multi_floor_dxf
from cyelec.ingest.ifc_ingest import ingest_ifc
from cyelec.ingest.pdf_vector_ingest import ingest_vector_pdf
from cyelec.knowledge.db import load_knowledge_db
from cyelec.knowledge.models import KnowledgeSearchHit
from cyelec.models.building import BenchmarkTemplate, Point2D, RoomType
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
)
from cyelec.models.spatial import ConduitSegment, DeviceType, PlacedDevice, RoutedCircuit
from cyelec.pipeline import run_phase2_pipeline
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import compute_ring_kirchhoff_metrics
from cyelec.spatial.graph_accel import EdgeSpatialGrid
from cyelec.spatial.router import build_conduit_graph, route_circuits
from cyelec.synth.benchmarks import generate_benchmark_dxf

pytestmark = pytest.mark.tier1

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _make_1p_spec(cid: str, current_a: float) -> CircuitSpec:
    watts = current_a * 230.0
    return CircuitSpec(
        circuit_id=cid,
        description=f"Load {cid}",
        category=CircuitCategory.APPLIANCE,
        topology=CircuitTopology.RADIAL,
        connected_load_w=watts,
        diversity_factor=1.0,
        diversified_load_w=watts,
        power_factor=1.0,
        design_current_ib_a=current_a,
        length_m=18.0,
    )


def _point_to_segment_dist_and_proj(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> tuple[float, float, float]:
    dx, dy = bx - ax, by - ay
    len_sq = dx * dx + dy * dy
    if len_sq == 0.0:
        return math.hypot(px - ax, py - ay), ax, ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    qx, qy = ax + t * dx, ay + t * dy
    return math.hypot(px - qx, py - qy), qx, qy


# ---------------------------------------------------------------------------
# F04 — Electrical Solve, Conduit Routing, 3-Phase Balancing & Kirchhoff (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_apartment_3bed_exact_golden_baseline_parity(tmp_path: Path) -> None:
    """apartment_3bed solve reproduces exact 0%-tolerance golden_baselines.json snapshot."""
    golden_all = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    expected = golden_all["apartment_3bed"]

    dxf_path = tmp_path / "apt3_golden.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    p2 = run_phase2_pipeline(dxf_path)
    design = p2.design

    assert round(design.building.total_floor_area_m2, 2) == expected["total_area_m2"]
    assert len(design.building.rooms) == expected["room_count"]
    assert design.eac_compliance.recommended_supply_tier == expected["supply_tier"]
    assert design.eac_compliance.recommended_main_breaker_a == expected["main_breaker_a"]
    assert round(design.eac_compliance.total_diversified_kva, 2) == expected["diversified_kva"]
    assert round(design.eac_compliance.total_connected_kva, 2) == expected["connected_kva"]
    assert design.phase_balance is not None
    assert round(design.phase_balance.imbalance_pct, 2) == expected["imbalance_pct"]
    assert round(p2.spatial.total_conduit_m, 2) == expected["total_conduit_m"]
    assert len(design.circuits) == expected["circuit_count"]
    assert len(p2.spatial.devices) == expected["device_count"]
    assert design.boq is not None
    assert round(design.boq.subtotal_eur, 2) == expected["boq_subtotal_eur"]
    assert round(design.boq.grand_total_eur, 2) == expected["boq_grand_total_eur"]

    actual_ckts = [
        {
            "circuit_id": c.spec.circuit_id,
            "board_id": c.spec.board_id,
            "category": str(c.spec.category),
            "phase": str(c.phase),
            "breaker_in_a": c.breaker_in_a,
            "breaker_curve": str(c.breaker_curve),
            "cable_mm2": c.cable_mm2,
            "cpc_mm2": c.cpc_mm2,
            "length_m": round(c.spec.length_m, 2),
            "voltage_drop_pct": round(c.voltage_drop_pct, 2),
            "overall_pass": c.overall_pass,
        }
        for c in design.circuits
    ]
    assert actual_ckts == expected["circuits"]


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_balance_three_phase_5_circuit_exact_optimal() -> None:
    """5-circuit [10, 6, 6, 5, 5] balances optimally to (11, 11, 10) with spread <= 1.0 A."""
    specs = [_make_1p_spec(f"C{i + 1}", val) for i, val in enumerate((10.0, 6.0, 6.0, 5.0, 5.0))]
    res = balance_three_phase_loads(specs)

    assert res.solver_status == "optimal"
    assert res.imbalance_a <= 1.0 + 1e-9
    assert sorted(res.phase_currents_a.values(), reverse=True) == pytest.approx([11.0, 11.0, 10.0])
    assert res.within_target is True
    assert set(res.assignments.keys()) == {"C1", "C2", "C3", "C4", "C5"}


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_balance_three_phase_12_circuit_flat_optimal_and_canonical() -> None:
    """12-circuit flat DB achieves exact zero-spread partition and canonical L1 >= L2 >= L3."""
    currents = (16.0, 14.0, 13.0, 12.0, 11.0, 10.0, 9.0, 8.0, 7.0, 6.0, 5.0, 3.0)
    specs = [_make_1p_spec(f"F{i + 1}", val) for i, val in enumerate(currents)]
    res = balance_three_phase_loads(specs)

    assert res.solver_status in {"optimal", "optimal_fast_partition"}
    assert res.imbalance_a == pytest.approx(0.0, abs=1e-6)
    assert res.imbalance_pct == pytest.approx(0.0, abs=1e-6)
    assert res.phase_currents_a["L1"] >= res.phase_currents_a["L2"] >= res.phase_currents_a["L3"]
    assert sum(res.phase_currents_a.values()) == pytest.approx(sum(currents))
    assert res.within_target is True


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_edge_spatial_grid_matches_brute_force_euclidean() -> None:
    """EdgeSpatialGrid (>= 64 edges) returns identical nearest edge & projection as brute force."""
    graph: nx.Graph = nx.Graph()
    cols, rows, step = 8, 6, 1500
    for r in range(rows):
        for c in range(cols):
            u = (c * step, r * step)
            if c + 1 < cols:
                graph.add_edge(u, ((c + 1) * step, r * step))
            if r + 1 < rows:
                graph.add_edge(u, (c * step, (r + 1) * step))
    assert graph.number_of_edges() == 82  # >= 64 edges threshold

    grid = EdgeSpatialGrid(graph, cell_mm=2000.0)
    queries = [
        (float(x), float(y))
        for x in (-400, 310, 2240, 5120, 9800)
        for y in (-250, 710, 3100, 5990, 8200)
    ]
    for qx, qy in queries:
        got_edge, got_px, got_py = grid.nearest_edge(graph, qx, qy)
        assert got_edge is not None
        got_dist = math.hypot(qx - got_px, qy - got_py)

        best_dist = float("inf")
        best_proj = (0.0, 0.0)
        for u, v in graph.edges():
            d, px, py = _point_to_segment_dist_and_proj(qx, qy, u[0], u[1], v[0], v[1])
            if d < best_dist:
                best_dist = d
                best_proj = (px, py)

        assert got_dist == pytest.approx(best_dist, abs=1e-6)
        # Verify returned projection actually lies on the returned edge at the minimal distance
        eu, ev = got_edge
        edge_dist, ex, ey = _point_to_segment_dist_and_proj(qx, qy, eu[0], eu[1], ev[0], ev[1])
        assert edge_dist == pytest.approx(best_dist, abs=1e-6)
        assert (got_px, got_py) == pytest.approx((ex, ey), abs=1e-6)
        assert math.hypot(qx - best_proj[0], qy - best_proj[1]) == pytest.approx(got_dist, abs=1e-6)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_conduit_graph_and_route_circuits_deterministic(
    solved_apartment_3bed,
) -> None:
    """build_conduit_graph + route_circuits yield positive, connected & deterministic lengths."""
    building = solved_apartment_3bed.design.building
    specs = [c.spec.model_copy(deep=True) for c in solved_apartment_3bed.design.circuits]
    devices = [d.model_copy(deep=True) for d in solved_apartment_3bed.spatial.devices]

    graph, db_node, dev_nodes = build_conduit_graph(building, devices)
    assert graph.number_of_nodes() > 0
    assert graph.number_of_edges() > 0
    assert db_node in graph
    assert len(dev_nodes) >= len(devices) // 2
    assert all(node in graph for node in dev_nodes.values())
    assert nx.is_connected(graph)

    _, routes_a, route_flags = route_circuits(building, specs, devices)
    _, routes_b, _ = route_circuits(building, specs, devices)

    assert len(routes_a) == len(specs)
    assert {r.circuit_id for r in routes_a} == {s.circuit_id for s in specs}
    assert all(r.total_routed_length_m > 0.0 for r in routes_a)
    assert sum(len(r.segments) for r in routes_a) > 0
    assert not any("DISCONNECTED" in f.code for f in route_flags)
    summary_a = [(r.circuit_id, round(r.total_routed_length_m, 4)) for r in routes_a]
    summary_b = [(r.circuit_id, round(r.total_routed_length_m, 4)) for r in routes_b]
    assert summary_a == summary_b


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_ring_kirchhoff_metrics_bounds_and_symmetry() -> None:
    """compute_ring_kirchhoff_metrics stays within [0.50, 1.00] with symmetric load relief."""
    db_loc = Point2D(x_mm=0.0, y_mm=0.0)
    # 10 m x 10 m square ring = 40 m loop
    corners = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=0.0),
    ]
    segments = [
        ConduitSegment(
            start_mm=corners[i],
            end_mm=corners[i + 1],
            length_m=10.0,
            edge_key=f"ring-e{i}",
        )
        for i in range(4)
    ]
    ring_spec = CircuitSpec(
        circuit_id="RING-1",
        description="Socket Ring Final",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=7360.0,
        diversity_factor=1.0,
        diversified_load_w=7360.0,
        power_factor=1.0,
        design_current_ib_a=32.0,
        length_m=40.0,
    )

    def _socket(did: str, x: float, y: float) -> PlacedDevice:
        return PlacedDevice(
            device_id=did,
            room_id="R1",
            device_type=DeviceType.SOCKET_TWIN,
            label=did,
            location_mm=Point2D(x_mm=x, y_mm=y),
            mounting_height_mm=300.0,
            circuit_id="RING-1",
        )

    # Single load at exact ring midpoint (20 m around 40 m loop)
    mid_dev = [_socket("S-MID", 10_000.0, 10_000.0)]
    mid_route = RoutedCircuit(
        circuit_id="RING-1",
        device_ids=["S-MID"],
        segments=segments,
        horizontal_length_m=40.0,
        vertical_drops_m=2.0,
        total_routed_length_m=42.0,
    )
    mid_metrics = compute_ring_kirchhoff_metrics(ring_spec, db_loc, mid_route, mid_dev)

    # 8 evenly spaced loads around the perimeter (every 5 m)
    ring_coords = [
        (5_000.0, 0.0),
        (10_000.0, 0.0),
        (10_000.0, 5_000.0),
        (10_000.0, 10_000.0),
        (5_000.0, 10_000.0),
        (0.0, 10_000.0),
        (0.0, 5_000.0),
        (2_500.0, 0.0),
    ]
    dist_devs = [_socket(f"S{i + 1}", x, y) for i, (x, y) in enumerate(ring_coords)]
    dist_route = RoutedCircuit(
        circuit_id="RING-1",
        device_ids=[d.device_id for d in dist_devs],
        segments=segments,
        horizontal_length_m=40.0,
        vertical_drops_m=8.0,
        total_routed_length_m=48.0,
    )
    dist_metrics = compute_ring_kirchhoff_metrics(ring_spec, db_loc, dist_route, dist_devs)

    assert 0.50 <= mid_metrics.distributed_vd_factor <= 1.00
    assert 0.50 <= dist_metrics.distributed_vd_factor <= 1.00
    assert dist_metrics.distributed_vd_factor < mid_metrics.distributed_vd_factor
    assert dist_metrics.total_material_length_m > 0.0
    assert dist_metrics.electrical_path_length_m > 0.0


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
def test_f04_knowledge_db_loads_and_searches_bathroom() -> None:
    """load_knowledge_db() loads YAML rules & search('bathroom') returns referenced hits."""
    kdb = load_knowledge_db()
    assert len(kdb.references_by_id) >= 5
    hits = kdb.search("bathroom", limit=8)
    assert len(hits) >= 1
    assert all(isinstance(h, KnowledgeSearchHit) for h in hits)
    assert all(h.title and h.snippet for h in hits)
    referenced_ids = [rid for h in hits for rid in h.ref_ids]
    assert len(referenced_ids) >= 1
    assert all(rid in kdb.references_by_id for rid in referenced_ids)


# ---------------------------------------------------------------------------
# F06 — CAD / BIM / Vector PDF / Raster OCR Ingest & Resilience (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_ingest_dxf_clean_benchmark_rooms_and_types(tmp_path: Path) -> None:
    """ingest_dxf extracts all rooms with positive areas & valid RoomType from benchmark DXF."""
    dxf_path = tmp_path / "clean_apt.dxf"
    expected_model = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)

    model, flags = ingest_dxf(dxf_path)
    assert len(model.rooms) == len(expected_model.rooms)
    assert model.total_floor_area_m2 == pytest.approx(expected_model.total_floor_area_m2, rel=0.01)
    for room in model.rooms:
        assert room.area_m2 > 0.0
        assert isinstance(room.normalized_type, RoomType)
        assert len(room.polygon_mm) >= 3
    assert isinstance(flags, list)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_ingest_dxf_cp1253_greek_decodes_cleanly(tmp_path: Path) -> None:
    """ingest_dxf decodes legacy AC1015 ANSI_1253 Greek labels cleanly with zero surrogates."""
    dxf_path = build_cp1253_greek_dxf(tmp_path / "legacy_cp1253.dxf")
    model, _ = ingest_dxf(dxf_path)

    raw_labels = " | ".join(r.raw_label for r in model.rooms)
    assert _SURROGATE_RE.search(raw_labels) is None, "Decoded Greek labels contain lone surrogates"
    raw_labels.encode("utf-8", errors="strict")

    for expected_word in ("ΣΑΛΟΝΙ", "ΚΟΥΖΙΝΑ", "ΥΠΝΟΔΩΜΑΤΙΟ", "ΜΠΑΝΙΟ"):
        assert expected_word in raw_labels, f"Missing {expected_word!r} in {raw_labels!r}"

    types = {r.normalized_type for r in model.rooms}
    assert {RoomType.LIVING_ROOM, RoomType.KITCHEN, RoomType.BEDROOM, RoomType.BATHROOM}.issubset(
        types
    )


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_ingest_multi_floor_dxf_merges_gf_and_1f(tmp_path: Path) -> None:
    """ingest_multi_floor_dxf merges 2 floor DXFs with distinct GF/1F labels & sub-boards."""
    gf_path = build_minimal_house_dxf(tmp_path / "mf_gf.dxf", floor_label="GF")
    f1_path = build_minimal_house_dxf(tmp_path / "mf_1f.dxf", floor_label="1F")

    model, _ = ingest_multi_floor_dxf(
        [("GF", gf_path), ("1F", f1_path)],
        submain_lengths_m={"GF": 5.0, "1F": 11.5},
    )
    floors_seen = {r.floor for r in model.rooms}
    assert floors_seen == {"GF", "1F"}
    assert len(model.rooms) >= 10
    sub_floors = {sb.floor for sb in model.sub_boards}
    assert {"GF", "1F"}.issubset(sub_floors)
    assert model.total_floor_area_m2 > 120.0


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_ingest_ifc_minimal_house_fixture() -> None:
    """ingest_ifc parses tests/fixtures/cad/cyprus_minimal_house.ifc into valid BuildingModel."""
    ifc_path = FIXTURES_DIR / "cad" / "cyprus_minimal_house.ifc"
    assert ifc_path.is_file(), f"Missing fixture: {ifc_path}"

    model, flags = ingest_ifc(ifc_path)
    assert len(model.rooms) >= 1
    assert model.total_floor_area_m2 > 0.0
    assert all(r.area_m2 > 0.0 and len(r.polygon_mm) >= 3 for r in model.rooms)
    assert isinstance(flags, list)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_convert_dwg_to_dxf_fixture_emits_flag(tmp_path: Path) -> None:
    """convert_dwg_to_dxf converts cyprus_minimal_house.dwg into readable DXF + review flag."""
    dwg_path = FIXTURES_DIR / "cad" / "cyprus_minimal_house.dwg"
    assert dwg_path.is_file(), f"Missing fixture: {dwg_path}"

    out_dxf, flag = convert_dwg_to_dxf(dwg_path, tmp_path)
    assert out_dxf.is_file()
    assert out_dxf.suffix.lower() == ".dxf"
    assert out_dxf.stat().st_size > 100
    assert flag.code == "DWG_CONVERTED_VIA_SUBPROCESS"

    doc = ezdxf.readfile(str(out_dxf))
    assert len(list(doc.modelspace())) >= 1


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
def test_f06_ingest_vector_pdf_and_mask_to_orthogonal_polygon(tmp_path: Path) -> None:
    """ingest_vector_pdf & mask_to_orthogonal_polygon extract valid orthogonal room geometry."""
    pdf_path = build_minimal_vector_pdf(tmp_path / "floorplan_vec.pdf", with_greek=False)
    model, flags = ingest_vector_pdf(pdf_path)
    assert len(model.rooms) >= 2
    assert model.total_floor_area_m2 > 10.0
    assert all(len(r.polygon_mm) >= 3 and r.area_m2 > 0.0 for r in model.rooms)
    assert isinstance(flags, list)

    mask = np.zeros((160, 200), dtype=np.uint8)
    mask[30:130, 40:160] = 1
    poly = mask_to_orthogonal_polygon(mask, step=4)
    assert len(poly) >= 4
    xs = [pt[0] for pt in poly]
    ys = [pt[1] for pt in poly]
    assert (max(xs) - min(xs)) >= 100.0
    assert (max(ys) - min(ys)) >= 80.0
