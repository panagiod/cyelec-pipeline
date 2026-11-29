"""Permanent regression tests for the 100-plan multi-format platform restructuring.

Covers every architectural subsystem hardened across DXF, DWG, IFC, vector PDF, scanned PDF,
multilingual room classification, and large-building spatial routing.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import numpy as np
from ezdxf.filemanagement import new as new_dxf
from shapely.geometry import Point

from cyelec.ingest.blueprint_cv import (
    detect_drawing_bounds,
    segment_blueprint_walls_and_chambers,
)
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.dxf_sanitize import (
    extract_clean_dxf_from_entities_section,
    has_dxf_entities_section,
    read_dxf_resilient,
    sanitize_dxf_text_file,
)
from cyelec.ingest.ifc_geometry import safe_ifc_by_type
from cyelec.ingest.messy_cad_recovery import extract_parallel_double_wall_lines
from cyelec.ingest.ocr_blueprint import (
    _classify_embedded_page_text,
    _is_readable_embedded_text,
    _unique_floor_code,
    classify_ocr_title_text,
)
from cyelec.ingest.pdf_preflight import inspect_pdf_document
from cyelec.ingest.pdf_vector_ingest import ingest_vector_pdf
from cyelec.ingest.room_classifier import classify_room_label
from cyelec.models.building import Point2D, RoomType
from cyelec.spatial.graph_accel import EdgeSpatialGrid, connect_components_prim_mst
from cyelec.standards_loader import load_standards


def test_edge_spatial_grid_parity_and_prim_mst_speed() -> None:
    """EdgeSpatialGrid matches brute-force projection and Prim MST connects 60 islands fast."""
    g = nx.Graph()
    for i in range(60):
        bx = (i % 10) * 4000
        by = (i // 10) * 4000
        n0 = (bx, by)
        n1 = (bx + 2500, by)
        n2 = (bx + 2500, by + 2000)
        g.add_edge(n0, n1, weight=2500.0)
        g.add_edge(n1, n2, weight=2000.0)

    def _add_bridge(
        graph: nx.Graph,
        u: tuple[int, int],
        v: tuple[int, int],
        *,
        penalty: float,
        kind: str,
    ) -> None:
        graph.add_edge(u, v, weight=math.hypot(u[0] - v[0], u[1] - v[1]) * penalty, kind=kind)

    t0 = time.perf_counter()
    connect_components_prim_mst(g, _add_bridge)
    dt_mst = time.perf_counter() - t0
    assert nx.is_connected(g)
    assert dt_mst < 0.5

    grid = EdgeSpatialGrid(g)
    queries = [(1200.0, 200.0), (14500.0, 8200.0), (22100.0, 19800.0), (0.0, 0.0)]
    for qx, qy in queries:
        best_e, px, py = grid.nearest_edge(g, qx, qy)
        assert best_e is not None
        best_d = math.hypot(qx - px, qy - py)
        brute_d = float("inf")
        for u, v in g.edges():
            dx, dy = v[0] - u[0], v[1] - u[1]
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 < 1e-9 else max(0.0, min(1.0, ((qx - u[0]) * dx + (qy - u[1]) * dy) / l2))
            bx_p, by_p = u[0] + t * dx, u[1] + t * dy
            brute_d = min(brute_d, math.hypot(qx - bx_p, qy - by_p))
        assert abs(best_d - brute_d) < 1e-4


def test_parallel_double_wall_bisect_exactness_and_speed() -> None:
    """Bisect-accelerated double-wall extractor finds paired cavities and runs fast on 1k segs."""
    segs: list[tuple[Point2D, Point2D]] = []
    # 5 genuine double-line wall cavities (200 mm separation)
    for k in range(5):
        y = float(k * 4000)
        segs.append((Point2D(x_mm=0.0, y_mm=y), Point2D(x_mm=6000.0, y_mm=y)))
        segs.append((Point2D(x_mm=0.0, y_mm=y + 200.0), Point2D(x_mm=6000.0, y_mm=y + 200.0)))
    # 1,000 unrelated spaced clutter lines (600 mm apart > max_cavity_mm)
    for k in range(1000):
        y = 30_000.0 + float(k * 600)
        segs.append((Point2D(x_mm=0.0, y_mm=y), Point2D(x_mm=1500.0, y_mm=y)))

    t0 = time.perf_counter()
    paired = extract_parallel_double_wall_lines(segs)
    elapsed = time.perf_counter() - t0
    assert len(paired) == 10
    assert elapsed < 0.5


def test_multilingual_commercial_room_classifier_and_cache_speed() -> None:
    """Classifier resolves DE/FR/TR/medical/commercial/camelCase labels fast with zero thrash."""
    rt_std = load_standards().room_templates
    cases = [
        ("Wohnzimmer_01", RoomType.LIVING_ROOM),
        ("Schlafzimmer-2", RoomType.BEDROOM),
        ("FLUR-02-1", RoomType.CORRIDOR),
        ("SalleDeBain", RoomType.BATHROOM),
        ("Banyo", RoomType.BATHROOM),
        ("Women's Room", RoomType.WC),
        ("Men's Room", RoomType.WC),
        ("Treatment Room 3", RoomType.OPEN_OFFICE),
        ("ConferenceRoomA", RoomType.MEETING_ROOM),
        ("Κουζίνα", RoomType.KITCHEN),
    ]
    for label, expected in cases:
        res = classify_room_label(label, rt_std)
        assert res.normalized_type == expected, f"{label} -> {res.normalized_type}"
        assert res.method != "unclassified_default"

    assert classify_room_label("Mystery Loft Annex", rt_std).method == "unclassified_default"
    assert classify_room_label("Παιδικο", rt_std).method == "unclassified_default"

    # Benchmark 250 calls to verify compiled regex cache eliminates re._cache thrashing
    # (took ~107 s before caching; <0.05 s uninstrumented and <0.4 s under coverage.py)
    t0 = time.perf_counter()
    for i in range(250):
        classify_room_label(f"Unknown Zone Label {i}", rt_std)
    assert (time.perf_counter() - t0) < 2.0


def test_dxf_sanitize_and_streaming_entities_recovery(tmp_path: Path) -> None:
    """Sanitizer + streaming ENTITIES extractor recover raw-newline/handle-0/truncated DXFs."""
    # 1. Missing ENTITIES check (simulates silent LibreDWG truncation after BLOCKS)
    trunc = tmp_path / "truncated.dxf"
    trunc.write_text("0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nSECTION\n2\nBLOCKS\n0\nENDSEC\n")
    assert has_dxf_entities_section(trunc) is False

    # 2. Corrupt DXF with raw unescaped newline in MTEXT, handle 0, aligned TEXT & paperspace ent
    corrupt = tmp_path / "corrupt_libredwg.dxf"
    corrupt_bytes = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n0\n8\nA-WALL\n10\n0.0\n20\n0.0\n11\n5000.0\n21\n0.0\n"
        "0\nMTEXT\n5\n0\n8\nA-TEXT\n10\n2500.0\n20\n2000.0\n"
        "1\nMASTER\nBEDROOM\n"
        "0\nTEXT\n5\n0\n8\nA-TEXT\n10\n0.0\n20\n0.0\n11\n1200.0\n21\n1400.0\n"
        "72\n1\n73\n2\n1\nKITCHEN\n"
        "0\nLINE\n5\n0\n8\nTITLE\n67\n1\n10\n0.0\n20\n0.0\n11\n99999.0\n21\n0.0\n"
        "0\nENDSEC\n"
    ).encode("cp1252")
    corrupt.write_bytes(corrupt_bytes)

    assert has_dxf_entities_section(corrupt) is True
    streamed = extract_clean_dxf_from_entities_section(corrupt)
    assert int(streamed.header.get("$INSUNITS", 0)) == 4
    ents = list(streamed.modelspace())
    # Paperspace line (67=1) must be excluded; LINE + MTEXT + TEXT preserved
    assert len(ents) == 3
    text_ent = next(e for e in ents if e.dxftype() == "TEXT")
    assert text_ent.dxf.insert.x == 1200.0 and text_ent.dxf.insert.y == 1400.0

    # 3. Sanitize in-place repairs raw newline + appends EOF and reads via read_dxf_resilient
    modified = sanitize_dxf_text_file(corrupt)
    assert modified is True
    doc, recovered, _errs = read_dxf_resilient(corrupt)
    assert recovered is True
    assert len(doc.modelspace()) >= 2


def test_dxf_false_insunits_and_decorative_block_scale_isolation(tmp_path: Path) -> None:
    """Metre DXF tagged cm ($INSUNITS=5) and inch DXF with distant furniture block auto-correct."""
    # Case A: Metre coordinates (10m x 6m) falsely saved with $INSUNITS=5 (cm)
    doc_m = new_dxf("R2018")
    doc_m.header["$INSUNITS"] = 5
    msp_m = doc_m.modelspace()
    msp_m.add_lwpolyline(
        [(0, 0), (5, 0), (5, 6), (0, 6)], close=True, dxfattribs={"layer": "A-WALL"}
    )
    msp_m.add_lwpolyline(
        [(5, 0), (10, 0), (10, 6), (5, 6)], close=True, dxfattribs={"layer": "A-WALL"}
    )
    t1 = msp_m.add_text("LIVING ROOM", dxfattribs={"layer": "A-TEXT", "insert": (0, 0)})
    t1.dxf.halign = 1
    t1.dxf.valign = 2
    t1.dxf.align_point = (2.5, 3.0)
    t2 = msp_m.add_text("BEDROOM", dxfattribs={"layer": "A-TEXT", "insert": (0, 0)})
    t2.dxf.halign = 1
    t2.dxf.valign = 2
    t2.dxf.align_point = (7.5, 3.0)
    p_m = tmp_path / "metres_as_cm.dxf"
    doc_m.saveas(p_m)

    bldg_m, flags_m = ingest_dxf(p_m)
    assert len(bldg_m.rooms) == 2
    assert 55.0 <= sum(r.area_m2 for r in bldg_m.rooms) <= 65.0
    assert {r.normalized_type for r in bldg_m.rooms} == {RoomType.LIVING_ROOM, RoomType.BEDROOM}
    assert any(f.code == "DXF_SCALE_AUTO_CORRECTED" for f in flags_m)

    # Case B: Inch coordinates (400in x 240in) falsely tagged $INSUNITS=4 (mm) + far plant block
    doc_in = new_dxf("R2018")
    doc_in.header["$INSUNITS"] = 4
    blk = doc_in.blocks.new(name="Tree - deciduous plan")
    blk.add_line((0, 0), (4000, 4000), dxfattribs={"layer": "0"})
    msp_in = doc_in.modelspace()
    msp_in.add_lwpolyline(
        [(0, 0), (200, 0), (200, 240), (0, 240)], close=True, dxfattribs={"layer": "0"}
    )
    msp_in.add_lwpolyline(
        [(200, 0), (400, 0), (400, 240), (200, 240)], close=True, dxfattribs={"layer": "0"}
    )
    msp_in.add_arc(
        (200, 100), radius=32.0, start_angle=0.0, end_angle=90.0, dxfattribs={"layer": "0"}
    )
    msp_in.add_blockref("Tree - deciduous plan", (0, 0), dxfattribs={"layer": "0"})
    msp_in.add_mtext("KITCHEN", dxfattribs={"layer": "0"}).dxf.insert = (100, 120)
    msp_in.add_mtext("BEDROOM", dxfattribs={"layer": "0"}).dxf.insert = (300, 120)
    p_in = tmp_path / "inches_with_tree.dxf"
    doc_in.saveas(p_in)

    bldg_in, flags_in = ingest_dxf(p_in)
    assert len(bldg_in.rooms) == 2
    assert 50.0 <= sum(r.area_m2 for r in bldg_in.rooms) <= 70.0
    assert any(f.code == "DXF_SCALE_AUTO_CORRECTED" for f in flags_in)


def _write_minimal_vector_pdf(path: Path) -> None:
    """Create a valid 2-page PDF 1.4: P1 floorplan with hairline walls + open ticks; P2 unknown."""
    # Page 1: 842x595 pt (A4 landscape at 1:100 -> 1 pt = 35.278 mm).
    # 34 thick open border tick marks (>= 30 so pen-weight filter runs first and yields 0 rooms)
    # + hairline 0.15 pt architectural walls forming two 5m x 6m rooms (142 pt x 170 pt each).
    stream1 = (
        "1.2 w\n"
        + "".join(f"{30 + i * 22} 25 m {30 + i * 22} 36 l S\n" for i in range(34))
        + "0.15 w\n"
        "100 180 142 170 re S\n"
        "242 180 142 170 re S\n"
        "BT /F1 12 Tf 140 260 Td (KITCHEN) Tj ET\n"
        "BT /F1 12 Tf 285 260 Td (BEDROOM) Tj ET\n"
        "BT /F1 14 Tf 100 80 Td (GROUND FLOOR PLAN 1:100) Tj ET\n"
    ).encode("ascii")

    # Page 2: Unrelated unknown vector grid (no floor plan title, no room words)
    stream2 = (
        "0.5 w\n"
        + "".join(f"{50 + i * 20} 50 m {50 + i * 20} 500 l S\n" for i in range(30))
        + "BT /F1 12 Tf 100 520 Td (STRUCTURAL GRID SCHEDULE) Tj ET\n"
    ).encode("ascii")

    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n"
        ),
        f"4 0 obj\n<< /Length {len(stream1)} >>\nstream\n".encode("ascii")
        + stream1
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            b"6 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>\nendobj\n"
        ),
        f"7 0 obj\n<< /Length {len(stream2)} >>\nstream\n".encode("ascii")
        + stream2
        + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(bytes(out))


def test_pdfium_preflight_floor_priority_and_hairline_wall_fallback(tmp_path: Path) -> None:
    """Preflight excludes unknown grid page when floor_plan exists; ingest recovers 0.15pt walls."""
    pdf_p = tmp_path / "hairline_plan.pdf"
    _write_minimal_vector_pdf(pdf_p)

    insp = inspect_pdf_document(pdf_p)
    assert insp.page_count == 2
    assert insp.vector_floor_pages == [1]

    bldg, _flags = ingest_vector_pdf(pdf_p, page_index=0)
    assert len(bldg.rooms) == 2
    assert {r.normalized_type for r in bldg.rooms} == {RoomType.KITCHEN, RoomType.BEDROOM}


def test_blueprint_cv_full_bleed_bounds_and_embedded_text_classifiers() -> None:
    """Full-bleed scans are not cropped; readable vs broken-CMap text classified cleanly."""
    # Full-bleed blueprint spanning right past 94% width with NO title block or footer line
    arr = np.full((800, 1200), 255, dtype=np.uint8)
    arr[60:68, 40:1150] = 20
    arr[612:620, 40:1150] = 20
    arr[60:620, 40:48] = 20
    arr[60:620, 1142:1150] = 20
    arr[60:620, 600:608] = 20
    _mx0, _my0, dx1, dy1 = detect_drawing_bounds(arr)
    assert dx1 > int(1200 * 0.90)
    assert dy1 > int(800 * 0.92)
    seg = segment_blueprint_walls_and_chambers(arr, mm_per_px=25.0)
    assert len(seg.chambers) == 2

    # Sheet WITH a real right title-block vertical divider at x=940 -> cropped cleanly
    arr_tb = arr.copy()
    arr_tb[20:780, 940:944] = 10
    _, _, dx1_tb, _ = detect_drawing_bounds(arr_tb)
    assert dx1_tb < 940

    # Embedded text readability & brochure classification
    assert _is_readable_embedded_text("BEDROOM 12.02 m² BATHROOM 4.91 m² KITCHEN 5.94 m²") is True
    assert _is_readable_embedded_text("\x15%('5220\x12\x15%$7+:,'(6/$%21*5$('") is False

    div = _classify_embedded_page_text("FLOOR PLANS", 21)
    assert div is not None and div[1] == "unknown"

    prose = _classify_embedded_page_text(
        "This modern luxury development offers spacious residences with panoramic views "
        "that are located just minutes from the beach and city center for your family.",
        4,
    )
    assert prose is not None and prose[1] == "unknown"

    plan = _classify_embedded_page_text(
        "BEDROOM 12.02 m² BATHROOM 4.91 m² KITCHEN 5.94 m² HALL 6.87 m²", 1
    )
    assert plan is not None and plan[1] == "floor_plan"

    # Explicit floor title beats incidental section callout
    _, role_gf, fl_gf, _ = classify_ocr_title_text("GROUND FLOOR PLAN — SECTION A-A", 2)
    assert role_gf == "floor_plan" and fl_gf == "GF"

    # Floor code deduplication
    used: set[str] = set()
    codes = [_unique_floor_code("1F", used, i) for i in range(3)]
    assert len(set(codes)) == 3


def test_safe_ifc_by_type_schema_guard() -> None:
    """safe_ifc_by_type returns empty list when IFC2x3 model lacks IFC4 entity class."""

    class _MockIfc2x3:
        def by_type(self, name: str) -> list[object]:
            if name == "IfcSanitaryTerminal":
                raise RuntimeError("Entity with name 'IfcSanitaryTerminal' not found in schema")
            return [SimpleNamespace(id=lambda: 101, Name="Wall-1")]

    mock = _MockIfc2x3()
    assert safe_ifc_by_type(mock, "IfcSanitaryTerminal") == []
    assert len(safe_ifc_by_type(mock, "IfcWall")) == 1
    assert Point(0, 0).is_valid
