"""Wave 3 tests: wired Rust kernels, parallel Phase 3 exports, shared DXF underlay & warm OCR."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

import ezdxf
import pytest
from PIL import Image, ImageDraw

from cyelec.ingest.ocr_blueprint import _SandboxedTesseractPool, is_ocr_available
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.layout_dxf import export_phase3_discipline_dxfs
from cyelec.render.pdf_export import (
    export_html_files_to_pdf_batch,
    is_weasyprint_available,
)
from cyelec.rust_accel import get_geom, get_routing, is_rust_available
from cyelec.spatial.placing.decollision import (
    _orient_edge_inward,
    compute_smart_wall_angle_deg,
)
from cyelec.synth.sample_plan import generate_cyprus_3bed_dxf


def test_rust_geom_extract_wall_cavities_multi() -> None:
    """Rust shared-EDT cavity extractor finds both rooms across a doorway gap."""
    geom = get_geom()
    if geom is None:
        pytest.skip("cyelec_core Rust wheel not installed")

    # Two adjacent 4m x 4m rooms separated by a dividing wall with an 800mm doorway gap
    segs = [
        (0.0, 0.0, 8000.0, 0.0),
        (8000.0, 0.0, 8000.0, 4000.0),
        (8000.0, 4000.0, 0.0, 4000.0),
        (0.0, 4000.0, 0.0, 0.0),
        (4000.0, 0.0, 4000.0, 1600.0),
        (4000.0, 2400.0, 4000.0, 4000.0),
    ]
    res = geom.extract_wall_cavities_multi(
        segs,
        [160.0, 480.0],
        65.0,
        150000.0,
        1.2,
        650.0,
        0.12,
        35.0,
    )
    assert res is not None
    assert len(res) == 2
    # Tight pass (160mm) sees 1 merged open polygon; bridged pass (480mm) splits across
    # the 800mm doorway into 2 rooms.
    assert len(res[0]) >= 1
    assert len(res[1]) == 2


def test_rust_orient_and_smart_wall_angle_exact_parity() -> None:
    """Rust orient_edge_inward & compute_smart_wall_angle_deg match Python fallback identically."""
    if not is_rust_available():
        pytest.skip("cyelec_core Rust wheel not installed")

    from shapely.geometry import Polygon

    from cyelec.synth.sample_plan import build_cyprus_3bed_model

    building = build_cyprus_3bed_model()
    room = building.rooms[0]
    room_poly = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
    minx, miny, maxx, maxy = room_poly.bounds
    probes = [
        ((minx + maxx) * 0.5, miny + 50.0),
        (maxx - 50.0, (miny + maxy) * 0.5),
        ((minx + maxx) * 0.5, maxy - 50.0),
        (minx + 50.0, (miny + maxy) * 0.5),
        (maxx - 120.0, maxy - 120.0),
        ((minx + maxx) * 0.5, (miny + maxy) * 0.5),
    ]

    for x, y in probes:
        rust_ang = compute_smart_wall_angle_deg(building, room, x, y)
        with mock.patch.dict(os.environ, {"CYELEC_DISABLE_RUST": "1"}):
            py_ang = compute_smart_wall_angle_deg(building, room, x, y)
        assert rust_ang == pytest.approx(py_ang, abs=1e-6), f"mismatch at ({x}, {y})"

    # Edge inward helper parity
    cx, cy = (minx + maxx) * 0.5, (miny + maxy) * 0.5
    rust_edge = _orient_edge_inward(minx, miny, maxx, miny, room_poly, cx, cy)
    with mock.patch.dict(os.environ, {"CYELEC_DISABLE_RUST": "1"}):
        py_edge = _orient_edge_inward(minx, miny, maxx, miny, room_poly, cx, cy)
    assert rust_edge == pytest.approx(py_edge, abs=1e-6)


def test_rust_route_batch_checked_reports_equal_weight_ties() -> None:
    """route_batch_checked flags equal-distance rectangle ties accurately."""
    routing = get_routing()
    if routing is None:
        pytest.skip("cyelec_core Rust wheel not installed")

    # 4-node diamond: 0 -> 1 -> 3 (len 2) AND 0 -> 2 -> 3 (len 2)
    indptr = [0, 2, 4, 6, 8]
    indices = [1, 2, 0, 3, 0, 3, 1, 2]
    weights = [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
    res = routing.route_batch_checked(4, indptr, indices, weights, [(0, [3]), (0, [1])])
    assert len(res) == 2
    target0, dist0, path0, tied0 = res[0]
    assert target0 == 3
    assert dist0 == pytest.approx(2.0)
    assert path0[0] == 0 and path0[-1] == 3
    assert tied0 is True

    target1, dist1, path1, tied1 = res[1]
    assert target1 == 1
    assert dist1 == pytest.approx(1.0)
    assert path1 == [0, 1]
    assert tied1 is False


def test_shared_underlay_phase3_discipline_dxfs_are_audit_clean(tmp_path: Path) -> None:
    """export_phase3_discipline_dxfs writes 4 audit-clean DXFs sharing one parsed underlay."""
    dxf_path = tmp_path / "sample.dxf"
    generate_cyprus_3bed_dxf(dxf_path)
    result = run_phase2_pipeline(dxf_path)
    out_dir = tmp_path / "phase3_dxfs"
    outs = export_phase3_discipline_dxfs(result, out_dir, source_dxf_path=dxf_path)
    expected_keys = {
        "layout_dxf",
        "e101_lighting_dxf",
        "e102_power_dxf",
        "e103_elv_dxf",
    }
    assert set(outs.keys()) == expected_keys
    for key, p in outs.items():
        assert p.is_file() and p.stat().st_size > 1000, f"missing/empty {key}"
        doc = ezdxf.readfile(str(p))
        auditor = doc.audit()
        assert len(auditor.errors) == 0, f"{key} had DXF audit errors: {auditor.errors}"


def test_parallel_html_pdf_batch_export(tmp_path: Path) -> None:
    """export_html_files_to_pdf_batch renders multiple independent HTML sheets to valid PDFs."""
    if not is_weasyprint_available():
        pytest.skip("WeasyPrint not available")
    jobs: list[tuple[Path, Path, bool]] = []
    for idx in range(2):
        html_p = tmp_path / f"doc_{idx}.html"
        pdf_p = tmp_path / f"doc_{idx}.pdf"
        html_p.write_text(
            f"<!doctype html><html><body><h1>CyElec Wave 3 Doc {idx}</h1></body></html>",
            encoding="utf-8",
        )
        jobs.append((html_p, pdf_p, False))
    out_paths = export_html_files_to_pdf_batch(jobs)
    assert len(out_paths) == 2
    for p in out_paths:
        assert p is not None and p.is_file()
        assert p.read_bytes().startswith(b"%PDF-")


def test_warm_sandboxed_tesseract_pool_lifecycle() -> None:
    """Warm sandboxed libtesseract worker reads TSV text across multiple crops and exits cleanly."""
    if not is_ocr_available():
        pytest.skip("Tesseract OCR not installed")

    img = Image.new("L", (320, 120), 255)
    draw = ImageDraw.Draw(img)
    draw.text((24, 42), "KITCHEN 12.5m2", fill=0)

    pool = _SandboxedTesseractPool(max_workers=1)
    try:
        out1 = pool.ocr_tsv(img, psm="11")
        out2 = pool.ocr_tsv(img, psm="11")
    finally:
        pool.close()

    if out1 is not None:
        assert out1.startswith("level\tpage_num\t")
        assert out2 is not None and out2.startswith("level\tpage_num\t")
    assert all(not w.alive for w in pool._all)
