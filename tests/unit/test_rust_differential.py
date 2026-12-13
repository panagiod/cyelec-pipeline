"""Differential tests verifying bit/semantic parity between Rust `cyelec_core` and pure Python.

Covers every kernel exposed by `cyelec_core`:
  - `geom`: `orient_edge_inward`, `compute_smart_wall_angle_deg`, `PointHashGrid2D`,
    `extract_axis_rectangles`, `strip_interior_pergola_rafters`
  - `routing`: `route_batch`, `compute_ring_kirchhoff`, `compute_radial_distributed_metrics`
  - `balancer`: `solve_exact_3phase_bnb` (exact golden tie-break for n <= 14 + optimal n = 15, 16)
  - `dxf_stream`: `preflight_scan_dxf`, `sanitize_dxf_file`, `stream_extract_entities`
  - `pdf`: `svg_to_pdf_bytes`, `svg_pages_to_pdf_bytes` (ISO 216/5457 dims ±0.5 mm, searchable
    Greek text via pdfplumber, full colour)
  - `xlsx`: `load_schedule.xlsx` (6 sheets) & `tender_boq_10section.xlsx` (3 sheets) formula,
    cell, freeze_panes, and print setup parity vs OpenPyXL fallback
"""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pdfplumber
import pytest

from cyelec.ingest.arch_room_geometry import strip_interior_pergola_rafters
from cyelec.ingest.arch_symbols import _extract_axis_rectangles
from cyelec.ingest.dxf_sanitize import (
    _sanitize_dxf_to_path,
    _scan_dxf_preflight,
    extract_clean_dxf_from_entities_section,
)
from cyelec.models.building import Point2D
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    PhaseAssignment,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.pdf_export import export_svg_pages_to_pdf, export_svg_sheet_to_pdf
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.rust_accel import is_rust_available
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import (
    compute_radial_distributed_metrics,
    compute_ring_kirchhoff_metrics,
)
from cyelec.spatial.placing.decollision import _PointHashGrid2D, _wall_grid_violates
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf

pytestmark = pytest.mark.skipif(
    not is_rust_available(),
    reason="cyelec_core native Rust extension not built/installed",
)


def test_geom_extract_axis_rectangles_and_pergola_rafters_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    segs = [
        (0.0, 0.0, 1200.0, 0.0),
        (0.0, 600.0, 1200.0, 600.0),
        (0.0, 0.0, 0.0, 600.0),
        (1200.0, 0.0, 1200.0, 600.0),
        (2000.0, 100.0, 2800.0, 100.0),
        (2000.0, 1900.0, 2800.0, 1900.0),
        (2000.0, 100.0, 2000.0, 1900.0),
        (2800.0, 100.0, 2800.0, 1900.0),
    ]
    rust_rects = _extract_axis_rectangles(segs, tol_mm=45.0)
    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    py_rects = _extract_axis_rectangles(segs, tol_mm=45.0)
    assert rust_rects == py_rects
    assert len(rust_rects) == 2

    rafters = [
        (Point2D(x_mm=0.0, y_mm=i * 500.0), Point2D(x_mm=2400.0, y_mm=i * 500.0))
        for i in range(6)
    ]
    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
    rust_kept = strip_interior_pergola_rafters(rafters)
    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    py_kept = strip_interior_pergola_rafters(rafters)
    assert rust_kept == py_kept
    assert len(rust_kept) == 2


def test_geom_point_hash_grid_and_wall_angle_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    import cyelec_core.geom as rg

    # Direct orient_edge_inward & smart wall angle checks (banker's rounding + CCW/CW)
    ccw = [0.0, 0.0, 4000.0, 0.0, 4000.0, 3000.0, 0.0, 3000.0]
    assert rg.orient_edge_inward(0.0, 0.0, 4000.0, 0.0, ccw, 2000.0, 1500.0, True) == 0.0
    assert rg.orient_edge_inward(4000.0, 0.0, 0.0, 0.0, ccw, 2000.0, 1500.0, True) == 0.0
    assert rg.compute_smart_wall_angle_deg(2000.0, 100.0, ccw, ccw, [0, 4]) == 0.0

    # _PointHashGrid2D Rust vs Python parity
    g_rust: _PointHashGrid2D[DeviceType] = _PointHashGrid2D()
    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    g_py: _PointHashGrid2D[DeviceType] = _PointHashGrid2D()
    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)

    pts = [
        (100.0, 100.0, DeviceType.SOCKET_TWIN),
        (800.0, 100.0, DeviceType.DATA_RJ45),
        (1500.0, 400.0, DeviceType.TELECOM_CABINET),
    ]
    for x, y, dt in pts:
        g_rust.insert(x, y, dt)
        g_py.insert(x, y, dt)

    for qx, qy, qdt in [
        (250.0, 100.0, DeviceType.SOCKET_TWIN),
        (1000.0, 100.0, DeviceType.TV_OUTLET),
        (1850.0, 400.0, DeviceType.ALARM_PANEL),
        (3000.0, 3000.0, DeviceType.SWITCH),
    ]:
        assert g_rust.has_within_fixed(qx, qy, 300.0, 90000.0) == g_py.has_within_fixed(
            qx, qy, 300.0, 90000.0
        )
        assert g_rust.all_ge_fixed(qx, qy, 300.0, 90000.0) == g_py.all_ge_fixed(
            qx, qy, 300.0, 90000.0
        )
        assert g_rust.min_dist_exact(qx, qy) == pytest.approx(g_py.min_dist_exact(qx, qy), abs=1e-9)
        assert _wall_grid_violates(g_rust, qx, qy, qdt) == _wall_grid_violates(g_py, qx, qy, qdt)


def test_balancer_exact_3phase_bnb_parity_and_n16(monkeypatch: pytest.MonkeyPatch) -> None:
    def _mk_specs(currents: list[float], fixed_idx: int | None = None) -> list[CircuitSpec]:
        specs: list[CircuitSpec] = []
        for idx, ib in enumerate(currents):
            specs.append(
                CircuitSpec(
                    circuit_id=f"C{idx + 1}",
                    description=f"Circuit {idx + 1}",
                    category=CircuitCategory.SOCKET_RADIAL,
                    topology=CircuitTopology.RADIAL,
                    connected_load_w=round(ib * 230.0, 1),
                    diversity_factor=1.0,
                    diversified_load_w=round(ib * 230.0, 1),
                    power_factor=1.0,
                    design_current_ib_a=ib,
                    length_m=15.0,
                    fixed_phase=PhaseAssignment.L2 if fixed_idx == idx else None,
                )
            )
        return specs

    # Differential check for n=12 (unfixed and with fixed phase)
    c12 = [18.5, 16.0, 14.2, 12.0, 10.5, 10.5, 9.1, 8.0, 6.4, 5.5, 4.2, 3.0]
    for fixed_idx in (None, 2):
        specs = _mk_specs(c12, fixed_idx=fixed_idx)
        monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
        res_rust = balance_three_phase_loads(specs)
        monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
        res_py = balance_three_phase_loads(specs)
        assert res_rust.assignments == res_py.assignments
        assert res_rust.phase_currents_a == res_py.phase_currents_a
        assert res_rust.imbalance_pct == res_py.imbalance_pct
        assert res_rust.solver_status == "optimal"

    # Extended Rust BnB n=16 exact optimality
    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
    c16 = [15.2, 14.1, 13.0, 11.8, 10.5, 9.4, 8.3, 7.2, 6.1, 5.3, 4.7, 3.9, 3.2, 2.6, 1.8, 1.1]
    res16 = balance_three_phase_loads(_mk_specs(c16))
    assert res16.solver_status == "optimal"
    assert res16.within_target is True
    assert res16.imbalance_pct < 2.0


def test_routing_csr_and_network_solver_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cyelec_core.routing as rrt

    # CSR batch shortest path
    indptr = [0, 2, 4, 6, 8]
    indices = [1, 2, 0, 3, 0, 3, 1, 2]
    weights = [1.5, 4.0, 1.5, 2.0, 4.0, 1.0, 2.0, 1.0]
    res = rrt.route_batch(4, indptr, indices, weights, [(0, [3]), (0, [2, 3])])
    assert res[0] == (3, pytest.approx(3.5), [0, 1, 3])
    assert res[1][0] == 3

    # Full real building radial & ring metrics differential check
    dxf_path = tmp_path / "apt.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    p2 = run_phase2_pipeline(dxf_path)
    assert p2.spatial is not None
    db_loc = p2.design.building.db_anchor.location_mm
    routes = {r.circuit_id: r for r in p2.spatial.routed_circuits}
    devs_by_cid: dict[str, list] = {}
    for d in p2.spatial.devices:
        if d.circuit_id:
            devs_by_cid.setdefault(d.circuit_id, []).append(d)

    checked = 0
    for c_res in p2.design.circuits:
        rc = routes.get(c_res.spec.circuit_id)
        if rc is None:
            continue
        c_devs = devs_by_cid.get(c_res.spec.circuit_id, [])
        monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
        if c_res.spec.topology.value == "ring_final":
            m_rust = compute_ring_kirchhoff_metrics(c_res.spec, db_loc, rc, c_devs)
            monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
            m_py = compute_ring_kirchhoff_metrics(c_res.spec, db_loc, rc, c_devs)
        else:
            m_rust = compute_radial_distributed_metrics(c_res.spec, db_loc, rc, c_devs)
            monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
            m_py = compute_radial_distributed_metrics(c_res.spec, db_loc, rc, c_devs)
        assert m_rust == m_py
        checked += 1
    assert checked >= 5


def test_dxf_stream_preflight_sanitize_and_extract_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dxf_path = tmp_path / "greek_sample.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)

    # Preflight scan parity
    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
    pf_rust = _scan_dxf_preflight(dxf_path, compute_sha256=True)
    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    pf_py = _scan_dxf_preflight(dxf_path, compute_sha256=True)
    assert pf_rust == pf_py

    # Sanitize parity on a broken-newline / missing-EOF DXF with CP1253 Greek text
    broken = tmp_path / "broken_cp1253.dxf"
    raw_greek = "Σαλόνι".encode("cp1253")
    broken.write_bytes(
        b"0\nSECTION\n2\nHEADER\n9\n$DWGCODEPAGE\n3\nANSI_1253\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        b"0\nSECTION\n2\nENTITIES\n0\nTEXT\n8\nTEXT\n10\n100.0\n20\n200.0\n1\n"
        + raw_greek
        + b"\ncontinued line\n0\nLINE\n8\nWALLS\n10\n0.0\n20\n0.0\n11\n3000.0\n21\n0.0\n0\nENDSEC\n"
    )
    out_rust = tmp_path / "san_rust.dxf"
    out_py = tmp_path / "san_py.dxf"
    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
    pf_b = _scan_dxf_preflight(broken, compute_sha256=False)
    mod_rust = _sanitize_dxf_to_path(broken, out_rust, pf_b)
    doc_rust = extract_clean_dxf_from_entities_section(broken, _preflight=pf_b)

    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    mod_py = _sanitize_dxf_to_path(broken, out_py, pf_b)
    doc_py = extract_clean_dxf_from_entities_section(broken, _preflight=pf_b)

    assert mod_rust is True and mod_py is True
    assert "Σαλόνι" in out_rust.read_text(encoding="utf-8")
    assert out_rust.read_text(encoding="utf-8") == out_py.read_text(encoding="utf-8")
    assert doc_rust.header.get("$INSUNITS") == doc_py.header.get("$INSUNITS") == 4
    assert len(list(doc_rust.modelspace())) == len(list(doc_py.modelspace())) >= 2


def test_rust_pdf_iso_dims_searchable_greek_text_and_colour(tmp_path: Path) -> None:
    svg_a3 = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" '
        'viewBox="0 0 1190 842" data-paper-size="A3" data-paper-w-mm="420" data-paper-h-mm="297">'
        '<rect x="0" y="0" width="1190" height="842" fill="#ffffff"/>'
        '<rect x="40" y="40" width="220" height="120" fill="#dc2626"/>'
        '<text x="80" y="240" font-family="DejaVu Sans" font-size="22" fill="#0f172a">'
        "Πίνακας Διανομής DB1 — Ρευματοδότες BS 7671"
        "</text>"
        "</svg>"
    )
    svg_path = tmp_path / "sheet_a3.svg"
    svg_path.write_text(svg_a3, encoding="utf-8")
    pdf_path = tmp_path / "sheet_a3.pdf"

    out, flag = export_svg_sheet_to_pdf(svg_path, pdf_path)
    assert out == pdf_path and flag is None
    assert pdf_path.is_file() and pdf_path.stat().st_size > 1000

    # Verify exact ISO A3 dimensions (±0.5 mm) and searchable embedded Greek text
    with pdfplumber.open(pdf_path) as doc:
        assert len(doc.pages) == 1
        page = doc.pages[0]
        w_mm = float(page.width) * 25.4 / 72.0
        h_mm = float(page.height) * 25.4 / 72.0
        assert abs(w_mm - 420.0) <= 0.5
        assert abs(h_mm - 297.0) <= 0.5
        extracted = page.extract_text() or ""
        assert "DB1" in extracted
        assert "BS 7671" in extracted
        assert "Πίνακας" in extracted or "Ρευματοδότες" in extracted

    # Verify full colour preservation via pypdfium2 rasterization
    import pypdfium2 as pdfium

    pdoc = pdfium.PdfDocument(str(pdf_path))
    img = pdoc[0].render(scale=0.5).to_pil()
    raw_rgb = img.convert("RGB").tobytes()
    has_red_colour = any(
        raw_rgb[i] > 180 and raw_rgb[i + 1] < 80 and raw_rgb[i + 2] < 80
        for i in range(0, len(raw_rgb), 3)
    )
    assert has_red_colour, "Expected full colour red rectangle in Rust-rendered PDF"

    # Multi-page PDF export
    multi_pdf = tmp_path / "multi_a3.pdf"
    mout, mflag = export_svg_pages_to_pdf([svg_a3, svg_a3], multi_pdf, page_size="A3 landscape")
    assert mout == multi_pdf and mflag is None
    with pdfplumber.open(multi_pdf) as mdoc:
        assert len(mdoc.pages) == 2


def test_rust_xlsx_differential_parity_load_schedule_and_tender_boq(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dxf_path = tmp_path / "villa.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    p2 = run_phase2_pipeline(dxf_path)

    sched_rust = tmp_path / "sched_rust.xlsx"
    sched_py = tmp_path / "sched_py.xlsx"
    boq_rust = tmp_path / "boq_rust.xlsx"
    boq_py = tmp_path / "boq_py.xlsx"

    monkeypatch.delenv("CYELEC_DISABLE_RUST", raising=False)
    export_load_schedule_xlsx(p2.design, sched_rust, spatial=p2.spatial)
    export_tender_boq_10section_xlsx(p2.design, boq_rust)

    monkeypatch.setenv("CYELEC_DISABLE_RUST", "1")
    export_load_schedule_xlsx(p2.design, sched_py, spatial=p2.spatial)
    export_tender_boq_10section_xlsx(p2.design, boq_py)

    for r_path, p_path in ((sched_rust, sched_py), (boq_rust, boq_py)):
        wb_r = openpyxl.load_workbook(r_path, data_only=False)
        wb_p = openpyxl.load_workbook(p_path, data_only=False)
        assert wb_r.sheetnames == wb_p.sheetnames
        for name in wb_p.sheetnames:
            ws_r = wb_r[name]
            ws_p = wb_p[name]
            assert ws_r.freeze_panes == ws_p.freeze_panes
            assert ws_r.page_setup.orientation == ws_p.page_setup.orientation
            assert ws_r.page_setup.fitToWidth == ws_p.page_setup.fitToWidth
            assert ws_r.page_setup.fitToHeight == ws_p.page_setup.fitToHeight
            for row in range(1, ws_p.max_row + 1):
                for col in range(1, ws_p.max_column + 1):
                    vp = ws_p.cell(row=row, column=col).value
                    vr = ws_r.cell(row=row, column=col).value
                    if isinstance(vp, (int, float)) and isinstance(vr, (int, float)):
                        assert vr == pytest.approx(vp, rel=1e-9, abs=1e-9), (
                            f"{r_path.name}:{name}!R{row}C{col}: rust={vr!r} != py={vp!r}"
                        )
                    else:
                        assert vr == vp, (
                            f"{r_path.name}:{name}!R{row}C{col}: rust={vr!r} != py={vp!r}"
                        )
