"""Tier 2 boundary & negative tests for F04 (solver/routing/balancer) & F06 (CAD/PDF/CV ingest)."""

from __future__ import annotations

import math
from pathlib import Path

import networkx as nx
import numpy as np
import pytest
from tests.e2e_hybrid.helpers import (
    build_cp1253_greek_dxf,
    build_large_streaming_dxf,
)

from cyelec.ingest.arch_room_geometry import strip_interior_pergola_rafters
from cyelec.ingest.blueprint_cv import mask_to_orthogonal_polygon
from cyelec.ingest.dxf_sanitize import (
    extract_clean_dxf_from_entities_section,
    has_dxf_entities_section,
    read_dxf_resilient,
    sanitize_dxf_text_file,
)
from cyelec.models.building import Point2D
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    PhaseAssignment,
    ReviewSeverity,
)
from cyelec.models.spatial import (
    ConduitSegment,
    DeviceType,
    PlacedDevice,
    RoutedCircuit,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import compute_ring_kirchhoff_metrics
from cyelec.spatial.graph_accel import EdgeSpatialGrid

pytestmark = pytest.mark.tier2


def _make_circuit_spec(
    cid: str,
    current_a: float,
    *,
    is_three_phase: bool = False,
    fixed_phase: PhaseAssignment | None = None,
) -> CircuitSpec:
    voltage = 400.0 if is_three_phase else 230.0
    load_w = (math.sqrt(3.0) if is_three_phase else 1.0) * voltage * current_a
    return CircuitSpec(
        circuit_id=cid,
        description=f"Circuit {cid}",
        category=(
            CircuitCategory.HVAC_3P if is_three_phase else CircuitCategory.SOCKET_RADIAL
        ),
        topology=CircuitTopology.RADIAL,
        connected_load_w=load_w,
        diversity_factor=1.0,
        diversified_load_w=load_w,
        power_factor=1.0,
        design_current_ib_a=current_a,
        nominal_voltage_v=voltage,
        is_three_phase=is_three_phase,
        length_m=15.0,
        fixed_phase=fixed_phase,
    )


# ---------------------------------------------------------------------------
# F04: Solver, Conduit Routing, 3-Phase Balancing & Ring Kirchhoff (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_balancer_zero_1p_circuits_returns_trivial_status() -> None:
    """Empty circuit list or 3P-only circuits yield trivial_no_1p_circuits and 0.0% imbalance."""
    empty_res = balance_three_phase_loads([])
    assert empty_res.solver_status == "trivial_no_1p_circuits"
    assert empty_res.imbalance_pct == 0.0
    assert empty_res.imbalance_a == 0.0
    assert empty_res.within_target is True
    assert empty_res.assignments == {}

    only_3p = [
        _make_circuit_spec("TP1", 25.0, is_three_phase=True),
        _make_circuit_spec("TP2", 18.5, is_three_phase=True),
    ]
    tp_res = balance_three_phase_loads(only_3p)
    assert tp_res.solver_status == "trivial_no_1p_circuits"
    assert tp_res.imbalance_pct == 0.0
    assert tp_res.within_target is True
    assert tp_res.assignments == {
        "TP1": PhaseAssignment.THREE_PHASE,
        "TP2": PhaseAssignment.THREE_PHASE,
    }
    assert tp_res.phase_currents_a["L1"] == pytest.approx(43.5, abs=1e-3)
    assert tp_res.phase_currents_a["L2"] == pytest.approx(43.5, abs=1e-3)
    assert tp_res.phase_currents_a["L3"] == pytest.approx(43.5, abs=1e-3)


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_balancer_single_heavy_1p_emits_imbalance_warning() -> None:
    """Severely unbalanced single heavy 1P circuit emits PHASE_IMBALANCE_EXCEEDS_TARGET warning."""
    specs = [
        _make_circuit_spec("HEAVY1", 40.0),
        _make_circuit_spec("LIGHT1", 2.0),
    ]
    res = balance_three_phase_loads(specs, imbalance_target_pct=10.0)
    assert res.within_target is False
    assert res.imbalance_pct > 90.0
    warn_flags = [f for f in res.flags if f.code == "PHASE_IMBALANCE_EXCEEDS_TARGET"]
    assert len(warn_flags) == 1
    assert warn_flags[0].severity == ReviewSeverity.WARNING


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_balancer_respects_pinned_fixed_phase_assignments() -> None:
    """Pinned fixed_phase circuits (L1/L2/L3) are never moved by the 3-phase balancer."""
    specs = [
        _make_circuit_spec("PIN_L1", 15.0, fixed_phase=PhaseAssignment.L1),
        _make_circuit_spec("PIN_L2", 14.0, fixed_phase=PhaseAssignment.L2),
        _make_circuit_spec("PIN_L3", 13.0, fixed_phase=PhaseAssignment.L3),
        _make_circuit_spec("PIN_L1B", 10.0, fixed_phase=PhaseAssignment.L1),
        _make_circuit_spec("FREE1", 12.0),
        _make_circuit_spec("FREE2", 11.0),
        _make_circuit_spec("FREE3", 9.0),
    ]
    res = balance_three_phase_loads(specs)
    assert res.assignments["PIN_L1"] == PhaseAssignment.L1
    assert res.assignments["PIN_L2"] == PhaseAssignment.L2
    assert res.assignments["PIN_L3"] == PhaseAssignment.L3
    assert res.assignments["PIN_L1B"] == PhaseAssignment.L1
    # Totals match exact sum of all 1P currents (84.0 A)
    assert sum(res.phase_currents_a.values()) == pytest.approx(84.0, abs=1e-2)
    assert res.max_phase_current_a - res.min_phase_current_a == pytest.approx(
        res.imbalance_a, abs=1e-2
    )


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_balancer_16_circuits_deterministic_and_balanced() -> None:
    """16 single-phase circuits (above n=12/14 boundary) balance cleanly and deterministically."""
    # Sum = 156 A -> exact 52.0 A per phase achievable
    currents = [
        18.0,
        16.0,
        15.0,
        14.0,
        12.0,
        11.0,
        10.0,
        9.0,
        8.0,
        8.0,
        7.0,
        7.0,
        6.0,
        6.0,
        5.0,
        4.0,
    ]
    specs = [_make_circuit_spec(f"C{idx:02d}", cur) for idx, cur in enumerate(currents, 1)]
    r1 = balance_three_phase_loads(specs, imbalance_target_pct=10.0)
    r2 = balance_three_phase_loads(specs, imbalance_target_pct=10.0)

    assert r1.assignments == r2.assignments
    assert r1.imbalance_pct == r2.imbalance_pct
    assert len(r1.assignments) == 16
    assert r1.within_target is True
    assert r1.imbalance_a <= 1.0
    assert sum(r1.phase_currents_a.values()) == pytest.approx(sum(currents), abs=1e-2)


def _point_to_seg_dist_sq(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> tuple[float, float, float]:
    dx = bx - ax
    dy = by - ay
    len_sq = dx * dx + dy * dy
    if len_sq == 0.0:
        return (px - ax) ** 2 + (py - ay) ** 2, ax, ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    qx = ax + t * dx
    qy = ay + t * dy
    return (px - qx) ** 2 + (py - qy) ** 2, qx, qy


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_edge_spatial_grid_oversized_edge_preserves_exact_nearest() -> None:
    """Oversized edge spanning >400 cells (1,000,000 mm) still returns exact nearest edge."""
    g = nx.Graph()
    # One massive 1,000 m horizontal trunk edge at y=0 (spans 500 cells at cell_mm=2000)
    giant_u, giant_v = (0, 0), (1_000_000, 0)
    g.add_edge(giant_u, giant_v)
    # 70 local short edges (exceeds M1 threshold E >= 64)
    for i in range(70):
        x0 = 1000 + i * 3000
        g.add_edge((x0, 4000), (x0 + 1500, 4000))

    grid = EdgeSpatialGrid(g, cell_mm=2000.0)
    queries = [
        (500_000.0, 120.0),  # directly above midpoint of oversized edge
        (999_500.0, -50.0),  # near far end of oversized edge
        (10_750.0, 3950.0),  # close to local short edge
        (100_000.0, 200.0),  # closer to oversized edge than y=4000 short edges
        (46_200.0, 4200.0),  # above a local short edge
    ]
    for qx, qy in queries:
        got_edge, got_px, got_py = grid.nearest_edge(g, qx, qy)
        assert got_edge is not None
        got_d2 = (qx - got_px) ** 2 + (qy - got_py) ** 2

        best_d2 = float("inf")
        for u, v in g.edges():
            d2, _, _ = _point_to_seg_dist_sq(qx, qy, u[0], u[1], v[0], v[1])
            if d2 < best_d2:
                best_d2 = d2
        assert got_d2 == pytest.approx(best_d2, abs=1e-3), (
            f"Query ({qx}, {qy}): grid got dist^2={got_d2}, exhaustive best={best_d2}"
        )


@pytest.mark.feature_f04
@pytest.mark.baseline_smoke
def test_t2_f04_ring_kirchhoff_distributed_vd_factor_clamped_bounds() -> None:
    """compute_ring_kirchhoff_metrics clamps distributed_vd_factor inside [0.50, 1.00]."""
    db_loc = Point2D(x_mm=0.0, y_mm=0.0)
    ring_pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=0.0),
    ]
    segs = [
        ConduitSegment(
            start_mm=ring_pts[i],
            end_mm=ring_pts[i + 1],
            length_m=10.0,
            edge_key=f"ring-bnd-{i}",
        )
        for i in range(4)
    ]
    spec = CircuitSpec(
        circuit_id="RING-1",
        description="Socket ring boundary",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=7360.0,
        diversity_factor=1.0,
        diversified_load_w=7360.0,
        power_factor=1.0,
        design_current_ib_a=32.0,
        length_m=40.0,
    )

    def _run_with_positions(coords: list[tuple[float, float]]) -> float:
        devs = [
            PlacedDevice(
                device_id=f"S{idx}",
                room_id="R1",
                device_type=DeviceType.SOCKET_TWIN,
                label=f"S{idx}",
                location_mm=Point2D(x_mm=x, y_mm=y),
                mounting_height_mm=300.0,
                circuit_id="RING-1",
            )
            for idx, (x, y) in enumerate(coords, 1)
        ]
        route = RoutedCircuit(
            circuit_id="RING-1",
            device_ids=[d.device_id for d in devs],
            segments=segs,
            horizontal_length_m=40.0,
            vertical_drops_m=2.0,
            total_routed_length_m=42.0,
        )
        metrics = compute_ring_kirchhoff_metrics(spec, db_loc, route, devs)
        return metrics.distributed_vd_factor

    # Extreme 1: all loads clustered right beside DB origin
    near_origin = _run_with_positions([(100.0, 0.0), (200.0, 0.0), (300.0, 0.0)])
    # Extreme 2: all loads concentrated right at ring midpoint (10000, 10000)
    at_midpoint = _run_with_positions([(10_000.0, 10_000.0), (10_000.0, 10_000.0)])
    # Extreme 3: zero devices on ring
    no_devices = _run_with_positions([])

    for val in (near_origin, at_midpoint, no_devices):
        assert 0.50 <= val <= 1.00, f"distributed_vd_factor out of [0.50, 1.00]: {val}"
    assert at_midpoint >= near_origin


# ---------------------------------------------------------------------------
# F06: CAD / BIM / Vector PDF / Raster OCR Ingest Bounds (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f06
@pytest.mark.baseline_smoke
def test_t2_f06_phase2_pipeline_rejects_unsupported_extension(tmp_path: Path) -> None:
    """run_phase2_pipeline rejects unsupported extensions (.txt, .svg, .png) with ValueError."""
    for name in ("floorplan.txt", "floorplan.svg", "photo.png", "archive.zip"):
        bad_file = tmp_path / name
        bad_file.write_text("dummy content", encoding="utf-8")
        with pytest.raises(ValueError):
            run_phase2_pipeline(bad_file)


@pytest.mark.feature_f06
@pytest.mark.baseline_smoke
def test_t2_f06_sanitize_dxf_repairs_stray_newline_odd_code_and_missing_eof(
    tmp_path: Path,
) -> None:
    """sanitize_dxf_text_file repairs stray TEXT newline, dangling group code & missing 0/EOF."""
    corrupt = build_cp1253_greek_dxf(
        tmp_path / "corrupt_cp1253.dxf",
        corrupt_eof=True,
        stray_newline=True,
    )
    # Append dangling odd trailing group code line ("999" with no paired value)
    raw = corrupt.read_bytes() + b"999\r\n"
    corrupt.write_bytes(raw)

    modified = sanitize_dxf_text_file(corrupt)
    assert modified is True

    repaired_text = corrupt.read_text(encoding="utf-8", errors="strict")
    assert "ΣΑΛΟΝΙ" in repaired_text and "ΚΟΥΖΙΝΑ" in repaired_text
    assert r"ΣΗΜΕΙΩΣΗ\PΚΑΤΟΨΗΣ" in repaired_text
    stripped_lines = [ln.strip() for ln in repaired_text.splitlines() if ln.strip() != ""]
    assert stripped_lines[-2:] == ["0", "EOF"]

    # Repaired file is readable via read_dxf_resilient without crashing
    doc, _, _ = read_dxf_resilient(corrupt)
    assert len(list(doc.modelspace())) >= 10


@pytest.mark.feature_f06
@pytest.mark.baseline_smoke
def test_t2_f06_sanitize_dxf_leaves_binary_dxf_untouched(tmp_path: Path) -> None:
    """sanitize_dxf_text_file returns False and preserves exact bytes on AutoCAD Binary DXF."""
    binary_payload = b"AutoCAD Binary DXF\r\n\x1a\x00\x01\x02\xff\xfeBINARY_SENTINEL"
    bin_dxf = tmp_path / "binary_plan.dxf"
    bin_dxf.write_bytes(binary_payload)

    assert has_dxf_entities_section(bin_dxf) is True
    assert sanitize_dxf_text_file(bin_dxf) is False
    assert bin_dxf.read_bytes() == binary_payload


@pytest.mark.feature_f06
@pytest.mark.baseline_smoke
def test_t2_f06_truncated_missing_entities_and_corrupt_gibberish_dxf(tmp_path: Path) -> None:
    """Missing ENTITIES reports False and corrupt gibberish fails cleanly without hanging."""
    empty_file = tmp_path / "empty.dxf"
    empty_file.write_bytes(b"")
    assert has_dxf_entities_section(empty_file) is False

    truncated = tmp_path / "header_only.dxf"
    truncated.write_text(
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1027\n0\nENDSEC\n",
        encoding="utf-8",
    )
    assert has_dxf_entities_section(truncated) is False

    gibberish = tmp_path / "gibberish.dxf"
    gibberish.write_bytes(b"\x89PNG\r\n\x1a\nNOT_A_VALID_DXF_AT_ALL" * 20)
    assert has_dxf_entities_section(gibberish) is False
    with pytest.raises((ValueError, OSError, Exception)) as exc_info:
        doc, _, err_count = read_dxf_resilient(gibberish)
        # If ezdxf recover mode returns an empty recovered drawing, ensure 0 entities / error flag
        if len(list(doc.modelspace())) == 0:
            raise ValueError(f"Empty recovered drawing (errors={err_count})")
    assert exc_info.value is not None


@pytest.mark.feature_f06
def test_t2_f06_large_streaming_dxf_bypasses_inplace_sanitize_and_extracts(
    tmp_path: Path,
) -> None:
    """ASCII DXF > 14 MB bypasses in-place sanitize (returns False) and extracts entities."""
    big_path = build_large_streaming_dxf(tmp_path / "huge_plan.dxf", target_bytes=14_150_000)
    orig_size = big_path.stat().st_size
    assert orig_size > 14_000_000

    assert has_dxf_entities_section(big_path) is True
    assert sanitize_dxf_text_file(big_path) is False
    assert big_path.stat().st_size == orig_size

    doc = extract_clean_dxf_from_entities_section(big_path)
    msp_entities = list(doc.modelspace())
    poly_count = sum(1 for e in msp_entities if e.dxftype() == "LWPOLYLINE")
    text_vals = {e.dxf.text for e in msp_entities if e.dxftype() == "TEXT"}
    assert poly_count >= 4
    assert {"LIVING ROOM", "KITCHEN", "BEDROOM", "BATHROOM"}.issubset(text_vals)


@pytest.mark.feature_f06
@pytest.mark.baseline_smoke
def test_t2_f06_empty_mask_polygon_and_pergola_rafter_stripping_bounds() -> None:
    """All-zero mask yields [] and strip_interior_pergola_rafters keeps outer beams only."""
    empty_mask = np.zeros((64, 64), dtype=np.uint8)
    assert mask_to_orthogonal_polygon(empty_mask) == []

    # 6 parallel vertical pergola rafters spaced 400 mm apart (0, 400, 800, 1200, 1600, 2000)
    rafters = [
        (Point2D(x_mm=float(x), y_mm=0.0), Point2D(x_mm=float(x), y_mm=3200.0))
        for x in (0, 400, 800, 1200, 1600, 2000)
    ]
    # Add an unrelated orthogonal room wall that must also be preserved
    cross_wall = (Point2D(x_mm=0.0, y_mm=5000.0), Point2D(x_mm=4000.0, y_mm=5000.0))
    kept = strip_interior_pergola_rafters([*rafters, cross_wall])

    assert rafters[0] in kept, "First outer pergola beam must be preserved"
    assert rafters[-1] in kept, "Last outer pergola beam must be preserved"
    assert cross_wall in kept, "Unrelated wall segment must be preserved"
    for interior in rafters[1:-1]:
        assert interior not in kept, f"Interior rafter {interior} should have been stripped"

    # Boundary: only 3 rafters (< min_rafters=4) must NOT strip anything
    three_rafters = rafters[:3]
    assert len(strip_interior_pergola_rafters(three_rafters, min_rafters=4)) == 3
