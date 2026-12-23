"""Wave 4 verification tests: Commercial GA ops, multi-modal ingest perfection & DXF refactor."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import math
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from shapely.geometry import LineString, Polygon
from shapely.geometry import Point as ShapelyPoint

from cyelec.api.app import create_app
from cyelec.api.middleware import _is_rate_limited_route
from cyelec.api.preview_sheets import SheetCache, SheetNotFoundError, _safe_gzip_decompress
from cyelec.api.workers import parse_multifloor_uploads
from cyelec.ingest.agent.orchestrator import (
    _render_overview_for_triage,
    reconstruct_plan_agentic,
)
from cyelec.ingest.agent.reconstructor import reconstruct_building_model
from cyelec.ingest.agent.schemas import (
    AgentIngestConfig,
    CriticAuditResult,
    FloorViewportHint,
    SemanticBuildingSpec,
    SemanticFloorSpec,
    SemanticRoomSpec,
    SheetTriageResult,
    TokenUsageRecord,
)
from cyelec.ingest.agent.snap_axes import CroppedPlanContext
from cyelec.ingest.agent.vlm_provider import _strip_delimiter_tags
from cyelec.ingest.blueprint_cv import _classify_chamber_texture, extract_printed_max_span_m
from cyelec.ingest.dxf.geometry import _lwpolyline_points_wcs
from cyelec.ingest.ifc_geometry import build_ifc_storey_codes
from cyelec.ingest.ifc_ingest import (
    _MAX_IFC_FILE_BYTES,
    IfcSpaceRecord,
    build_model_from_ifc_records,
    ingest_ifc,
)
from cyelec.ingest.ocr_blueprint import (
    AutoDetectedRoom,
    _absorb_unlabeled_habitable_slivers,
)
from cyelec.ingest.pdf_arch_recovery import calibrate_brochure_scale_from_dims
from cyelec.ingest.pdf_openings import extract_pdf_doors_and_windows
from cyelec.ingest.pdf_vector_ingest import (
    _detect_pdf_page_floor_code,
    _restore_thin_clipped_alcoves,
    ingest_vector_pdf,
)
from cyelec.models.building import BuildingType, Point2D, Room, RoomType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.building_dxf import render_building_to_dxf as canonical_render_building_to_dxf
from cyelec.synth.sample_plan import build_cyprus_3bed_model
from cyelec.synth.sample_plan import render_building_to_dxf as legacy_render_building_to_dxf

# ---------------------------------------------------------------------------
# Track 4A: Commercial GA Ops, Observability, Auth Rate Limits & GCS Cache
# ---------------------------------------------------------------------------


def test_structured_json_access_and_audit_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("CYELEC_WORKSPACE_DB", str(tmp_path / "ws.db"))
    monkeypatch.delenv("CYELEC_RATE_LIMIT_RPM", raising=False)
    monkeypatch.delenv("CYELEC_AUTH_RATE_LIMIT_RPM", raising=False)
    app = create_app()
    client = TestClient(app)

    with caplog.at_level(logging.INFO, logger="cyelec"):
        # Healthy /health probes stay quiet; normal API traffic & auth/401 events log JSON
        assert client.get("/health").status_code == 200
        r_plans = client.get("/v1/billing/plans")
        assert r_plans.status_code == 200
        r_login = client.post(
            "/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password-123"},
        )
        assert r_login.status_code == 401

    api_events = [
        json.loads(rec.getMessage())
        for rec in caplog.records
        if rec.name == "cyelec.api" and rec.getMessage().startswith("{")
    ]
    audit_events = [
        json.loads(rec.getMessage())
        for rec in caplog.records
        if rec.name == "cyelec.audit" and rec.getMessage().startswith("{")
    ]
    assert not any(ev["path"] == "/health" for ev in api_events)
    assert any(ev["path"] == "/v1/billing/plans" and ev["status"] == 200 for ev in api_events)
    assert any(
        ev["event"] == "security_audit" and ev["path"] == "/v1/auth/login" and ev["status"] == 401
        for ev in audit_events
    )


def test_auth_bruteforce_rate_limit_and_expanded_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _is_rate_limited_route("POST", "/v1/pdf/parse")
    assert _is_rate_limited_route("POST", "/v1/billing/checkout")
    assert _is_rate_limited_route("PUT", "/v1/uploads/u-123/chunk")
    assert _is_rate_limited_route("GET", "/v1/preview/tok-abc/sheets/combined")
    assert not _is_rate_limited_route("GET", "/health")

    monkeypatch.setenv("CYELEC_WORKSPACE_DB", str(tmp_path / "ws_rl.db"))
    monkeypatch.setenv("CYELEC_AUTH_RATE_LIMIT_RPM", "2")
    monkeypatch.setenv("CYELEC_RATE_LIMIT_RPM", "100")
    app = create_app()
    client = TestClient(app)

    payload = {"email": "attacker@example.com", "password": "wrong-password-123"}
    assert client.post("/v1/auth/login", json=payload).status_code == 401
    assert client.post("/v1/auth/login", json=payload).status_code == 401
    r3 = client.post("/v1/auth/login", json=payload)
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers


def test_sheet_cache_gzip_bomb_rejected() -> None:
    bomb = gzip.compress(b"A" * (2 * 1024 * 1024))
    with pytest.raises(ValueError, match="ceiling"):
        _safe_gzip_decompress(bomb, max_bytes=128 * 1024)


class _FakeGcsBlob:
    def __init__(self, store: dict[str, bytes], name: str) -> None:
        self._store = store
        self._name = name

    def upload_from_string(self, data: bytes, content_type: str = "") -> None:
        self._store[self._name] = bytes(data)

    def exists(self) -> bool:
        return self._name in self._store

    def download_as_bytes(self) -> bytes:
        return self._store[self._name]


class _FakeGcsBucket:
    def __init__(self, store: dict[str, bytes]) -> None:
        self._store = store

    def blob(self, name: str) -> _FakeGcsBlob:
        return _FakeGcsBlob(self._store, name)


class _FakeGcsClient:
    def __init__(self, store: dict[str, bytes]) -> None:
        self._store = store

    def bucket(self, _name: str) -> _FakeGcsBucket:
        return _FakeGcsBucket(self._store)


def test_sheet_cache_gcs_write_through_and_cross_replica_hydration(tmp_path: Path) -> None:
    shared_gcs_store: dict[str, bytes] = {}
    gcs_client = _FakeGcsClient(shared_gcs_store)
    replica_a = SheetCache(
        root=tmp_path / "replica_a", gcs_bucket="cyelec-test-bucket", gcs_client=gcs_client
    )
    replica_b = SheetCache(
        root=tmp_path / "replica_b", gcs_bucket="cyelec-test-bucket", gcs_client=gcs_client
    )

    p2 = run_phase2_pipeline(build_cyprus_3bed_model())
    token = replica_a.put_result("tenant-alpha", p2)
    assert len(shared_gcs_store) == 1

    # Replica B starts with an empty local /tmp cache and hydrates from GCS
    hydrated = replica_b.get_result("tenant-alpha", token)
    assert hydrated.design.building.project_name == p2.design.building.project_name
    assert len(hydrated.design.circuits) == len(p2.design.circuits)
    # Tenant isolation still holds across GCS hydration
    with pytest.raises(SheetNotFoundError):
        replica_b.get_result("tenant-other", token)


def test_sheet_cache_gcs_concurrent_cold_start_init(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent cold-start requests on a fresh replica must serialize GCS client init."""
    import concurrent.futures
    import sys
    import time
    import types

    shared_gcs_store: dict[str, bytes] = {}
    replica_a = SheetCache(
        root=tmp_path / "replica_a",
        gcs_bucket="cyelec-test-bucket",
        gcs_client=_FakeGcsClient(shared_gcs_store),
    )
    p2 = run_phase2_pipeline(build_cyprus_3bed_model())
    token = replica_a.put_result("tenant-alpha", p2)

    init_calls = 0
    init_lock = threading.Lock()

    class _SlowFakeClient(_FakeGcsClient):
        def __init__(self, **_kwargs: object) -> None:
            nonlocal init_calls
            time.sleep(0.05)
            with init_lock:
                init_calls += 1
            super().__init__(shared_gcs_store)

    fake_google = types.ModuleType("google")
    fake_cloud = types.ModuleType("google.cloud")
    fake_storage_mod = types.ModuleType("google.cloud.storage")
    fake_storage_mod.Client = _SlowFakeClient  # type: ignore[attr-defined]
    fake_cloud.storage = fake_storage_mod  # type: ignore[attr-defined]
    fake_google.cloud = fake_cloud  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.cloud", fake_cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.storage", fake_storage_mod)

    replica_b = SheetCache(root=tmp_path / "replica_b", gcs_bucket="cyelec-test-bucket")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _i: replica_b.get_result("tenant-alpha", token), range(6)))

    assert len(results) == 6
    assert all(r.design.building.project_name == p2.design.building.project_name for r in results)
    assert init_calls == 1


# ---------------------------------------------------------------------------
# Track 4B: Vector PDF Ingest Perfection
# ---------------------------------------------------------------------------


def test_pdf_openings_outward_wc_door_double_leaf_and_sliding_door() -> None:
    wc = Room(
        id="R1",
        raw_label="WC",
        normalized_type=RoomType.WC,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=2000.0, y_mm=0.0),
            Point2D(x_mm=2000.0, y_mm=2000.0),
            Point2D(x_mm=0.0, y_mm=2000.0),
        ],
        area_m2=4.0,
        is_wet_room=True,
    )
    living = Room(
        id="R2",
        raw_label="LIVING",
        normalized_type=RoomType.LIVING_ROOM,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=3000.0),
            Point2D(x_mm=6000.0, y_mm=3000.0),
            Point2D(x_mm=6000.0, y_mm=7000.0),
            Point2D(x_mm=0.0, y_mm=7000.0),
        ],
        area_m2=24.0,
    )
    veranda = Room(
        id="R3",
        raw_label="VERANDA",
        normalized_type=RoomType.VERANDA,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=7000.0),
            Point2D(x_mm=6000.0, y_mm=7000.0),
            Point2D(x_mm=6000.0, y_mm=9000.0),
            Point2D(x_mm=0.0, y_mm=9000.0),
        ],
        area_m2=12.0,
        is_outdoor=True,
    )

    segs: list[tuple[Point2D, Point2D, float]] = [
        # 1. Outward-swinging WC door at bottom wall (y=0 -> tip at y=-750) WITH 2-chord Bezier arc
        (Point2D(x_mm=600.0, y_mm=0.0), Point2D(x_mm=600.0, y_mm=-750.0), 0.18),
        (Point2D(x_mm=600.0, y_mm=-750.0), Point2D(x_mm=880.0, y_mm=-695.0), 0.12),
        (Point2D(x_mm=880.0, y_mm=-695.0), Point2D(x_mm=1130.0, y_mm=-530.0), 0.12),
        # 2. Outward stray line WITHOUT arc chords on WC top wall (must NOT be detected!)
        (Point2D(x_mm=1500.0, y_mm=2000.0), Point2D(x_mm=1500.0, y_mm=2750.0), 0.18),
        # 3. Narrow double-leaf door on living south wall (two 560 mm leaves, 1180 mm apart)
        (Point2D(x_mm=1000.0, y_mm=3000.0), Point2D(x_mm=1000.0, y_mm=3560.0), 0.18),
        (Point2D(x_mm=2180.0, y_mm=3000.0), Point2D(x_mm=2180.0, y_mm=3560.0), 0.18),
        # 4. Sliding veranda door on shared wall y=7000 (2200 mm parallel pair, 45 mm apart)
        (Point2D(x_mm=1800.0, y_mm=6980.0), Point2D(x_mm=4000.0, y_mm=6980.0), 0.18),
        (Point2D(x_mm=1800.0, y_mm=7025.0), Point2D(x_mm=4000.0, y_mm=7025.0), 0.18),
    ]

    doors, _windows = extract_pdf_doors_and_windows([wc, living, veranda], segs)
    wc_doors = [d for d in doors if d.room_id == "R1"]
    assert len(wc_doors) == 1
    assert wc_doors[0].hinge.x_mm == pytest.approx(600.0, abs=10.0)

    living_doors = [d for d in doors if d.room_id == "R2"]
    assert any(d.width_mm >= 1100.0 and d.hinge.y_mm == pytest.approx(3000.0) for d in living_doors)
    assert any(d.width_mm >= 2000.0 and d.hinge.y_mm >= 6900.0 for d in living_doors)


def test_pdf_restore_thin_clipped_alcoves() -> None:
    # Main bathroom 2000 x 2000 = 4.0 m², clipped bathtub pocket 2000 x 450 = 0.90 m²
    bath = Polygon([(0, 0), (2000, 0), (2000, 2000), (0, 2000)])
    struct_lines = [
        LineString([(0, 0), (2000, 0)]),
        LineString([(2000, 0), (2000, 2450)]),
        LineString([(2000, 2450), (0, 2450)]),
        LineString([(0, 2450), (0, 0)]),
    ]
    thin_tub_edge = LineString([(0, 2000), (2000, 2000)])
    restored = _restore_thin_clipped_alcoves([bath], struct_lines, [*struct_lines, thin_tub_edge])
    assert len(restored) == 1
    assert restored[0].area / 1_000_000.0 == pytest.approx(4.90, abs=0.05)

    # If the separating edge IS a structural wall, do NOT merge the pocket
    kept_separate = _restore_thin_clipped_alcoves(
        [bath], [*struct_lines, thin_tub_edge], [*struct_lines, thin_tub_edge]
    )
    assert kept_separate[0].area / 1_000_000.0 == pytest.approx(4.0, abs=0.05)


def test_calibrate_brochure_scale_from_dims() -> None:
    mm_per_pt = (25.4 / 72.0) * 75.0
    len_a_pt = 3800.0 / mm_per_pt  # 3.80 m
    len_b_pt = 4200.0 / mm_per_pt  # 4.20 m
    ax = 100.0 + len_a_pt * 0.5
    by = 200.0 + len_b_pt * 0.5
    words = [
        {"text": "3.80", "x0": ax - 8.0, "x1": ax + 8.0, "top": 90.0, "bottom": 100.0},
        {"text": "4,20", "x0": 85.0, "x1": 98.0, "top": by - 5.0, "bottom": by + 5.0},
    ]
    segs = [
        ((100.0, 105.0), (100.0 + len_a_pt, 105.0), 0.2),
        ((102.0, 200.0), (102.0, 200.0 + len_b_pt), 0.2),
    ]
    assert calibrate_brochure_scale_from_dims(words, segs, page_h_pt=842.0) == 75


def test_detect_pdf_page_floor_code_en_and_el() -> None:
    gf_en = [{"text": "GROUND"}, {"text": "FLOOR"}, {"text": "PLAN"}]
    assert _detect_pdf_page_floor_code(gf_en) == "GF"
    assert _detect_pdf_page_floor_code([{"text": "ΚΑΤΟΨΗ"}, {"text": "ΙΣΟΓΕΙΟΥ"}]) == "GF"
    assert _detect_pdf_page_floor_code([{"text": "FIRST"}, {"text": "FLOOR"}]) == "1F"
    assert _detect_pdf_page_floor_code([{"text": "BASEMENT"}, {"text": "PLAN"}]) == "B1"


def test_multifloor_vector_pdf_merge_and_upload_parser(tmp_path: Path) -> None:
    # Verify parse_multifloor_uploads accepts .pdf files now
    blobs, _sm, total = asyncio.run(
        parse_multifloor_uploads(
            files=[("gf.pdf", b"%PDF-1.4\n"), ("1f.pdf", b"%PDF-1.4\n")],
            floors_json='["GF", "1F"]',
            submain_lengths_json=None,
        )
    )
    assert len(blobs) == 2
    assert blobs[0][2] == ".pdf" and total > 0

    # Generate a real 2-page vector PDF via WeasyPrint SVG-in-HTML and verify merge_floors=True
    weasyprint = pytest.importorskip("weasyprint")
    html = """<!doctype html>
    <html><head><style>
      @page { size: 420mm 297mm; margin: 10mm; }
      .page { page-break-after: always; }
      text { font-family: DejaVu Sans, sans-serif; }
    </style></head><body>
      <div class="page">
        <svg width="360mm" height="240mm" viewBox="0 0 360 240">
          <text x="15" y="18" font-size="8">GROUND FLOOR PLAN SCALE 1:100</text>
          <rect x="20" y="30" width="70" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="90" y="30" width="60" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="150" y="30" width="50" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="20" y="80" width="70" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="90" y="80" width="60" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="150" y="80" width="50" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="20" y="120" width="180" height="35" fill="none" stroke="#000" stroke-width="1"/>
          <text x="40" y="55" font-size="6">LIVING ROOM</text>
          <text x="105" y="55" font-size="6">KITCHEN</text>
          <text x="160" y="55" font-size="6">DINING</text>
          <text x="40" y="102" font-size="6">CORRIDOR</text>
          <text x="108" y="102" font-size="6">WC</text>
          <text x="160" y="102" font-size="6">UTILITY</text>
          <text x="90" y="140" font-size="6">VERANDA</text>
        </svg>
      </div>
      <div>
        <svg width="360mm" height="240mm" viewBox="0 0 360 240">
          <text x="15" y="18" font-size="8">FIRST FLOOR PLAN SCALE 1:100</text>
          <rect x="20" y="30" width="70" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="90" y="30" width="60" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="150" y="30" width="50" height="50" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="20" y="80" width="70" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="90" y="80" width="60" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="150" y="80" width="50" height="40" fill="none" stroke="#000" stroke-width="1.2"/>
          <rect x="20" y="120" width="180" height="35" fill="none" stroke="#000" stroke-width="1"/>
          <text x="35" y="55" font-size="6">MASTER BEDROOM</text>
          <text x="102" y="55" font-size="6">BEDROOM 2</text>
          <text x="158" y="55" font-size="6">BEDROOM 3</text>
          <text x="40" y="102" font-size="6">LANDING</text>
          <text x="102" y="102" font-size="6">BATHROOM</text>
          <text x="160" y="102" font-size="6">ENSUITE</text>
          <text x="90" y="140" font-size="6">BALCONY</text>
        </svg>
      </div>
    </body></html>"""
    pdf_path = tmp_path / "two_storey_vector.pdf"
    weasyprint.HTML(string=html).write_pdf(str(pdf_path))

    model, flags = ingest_vector_pdf(pdf_path, merge_floors=True)
    floors = {r.floor for r in model.rooms}
    assert {"GF", "1F"}.issubset(floors)
    assert model.db_anchor.id == "MDB"
    assert len(model.sub_boards) == 2
    assert any(f.code == "MULTIFLOOR_PDF_COMBINED" for f in flags)


# ---------------------------------------------------------------------------
# Track 4B: Scanned CV Ingest Perfection
# ---------------------------------------------------------------------------


def test_blueprint_cv_masked_stair_guard_avoids_false_positive() -> None:
    roi = np.zeros((160, 220), dtype=np.uint8)
    mask = np.zeros((160, 220), dtype=bool)
    mask[80:155, 110:215] = True
    # Periodic stair-like stripes lie OUTSIDE the chamber mask in the top-left corner of the bbox
    for x in range(10, 100, 12):
        roi[10:75, x : x + 2] = 1
    mask[10:25, 10:215] = True
    tex = _classify_chamber_texture(roi, mask, (10, 10, 215, 155), mm_per_px=25.0, area_m2=12.0)
    assert tex == "plain"


def test_extract_printed_max_span_m_eu_comma_cm_mm() -> None:
    assert extract_printed_max_span_m(["8,20", "12,40", "3,10"]) == 12.4
    assert extract_printed_max_span_m(["920 cm", "1450 cm"]) == 14.5
    assert extract_printed_max_span_m(["16800 mm", "4200 mm"]) == 16.8
    assert extract_printed_max_span_m(["13200", "4500"]) == 13.2
    assert extract_printed_max_span_m(["UNITS: cm", "1180", "2026"]) == 11.8
    # Standalone copyright/permit year must never be misread as 20.26 m!
    assert extract_printed_max_span_m(["DRAWING 2026", "SCALE 1:100"]) is None


def test_ocr_blueprint_absorbs_unlabeled_habitable_sliver() -> None:
    bed_mask = np.zeros((120, 140), dtype=bool)
    bed_mask[10:90, 10:100] = True
    sliver_mask = np.zeros((120, 140), dtype=bool)
    sliver_mask[15:85, 103:115] = True  # Adjacent right strip across a 3px furniture line

    bed = AutoDetectedRoom(
        label="BEDROOM 1",
        room_type=RoomType.BEDROOM,
        x0_px=10.0,
        y0_px=10.0,
        x1_px=100.0,
        y1_px=90.0,
        polygon_px=[(10.0, 10.0), (100.0, 10.0), (100.0, 90.0), (10.0, 90.0)],
        source="ocr_wall",
        area_m2=14.4,
        confidence=0.92,
    )
    sliver = AutoDetectedRoom(
        label="WC / Utility",
        room_type=RoomType.UTILITY,
        x0_px=103.0,
        y0_px=15.0,
        x1_px=115.0,
        y1_px=85.0,
        polygon_px=[(103.0, 15.0), (115.0, 15.0), (115.0, 85.0), (103.0, 85.0)],
        source="wall_inferred",
        area_m2=1.68,
        confidence=0.62,
    )
    res = _absorb_unlabeled_habitable_slivers([(bed, bed_mask), (sliver, sliver_mask)], 0.002)
    assert len(res) == 1
    assert res[0][0].label == "BEDROOM 1"
    assert res[0][0].area_m2 > 15.5


# ---------------------------------------------------------------------------
# Track 4B: DXF & IFC Ingest Perfection
# ---------------------------------------------------------------------------


def test_dxf_lwpolyline_bulge_arc_tessellation() -> None:
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    curved = msp.add_lwpolyline(
        [(0.0, 0.0, 0.0, 0.0, 1.0), (4000.0, 0.0, 0.0, 0.0, 0.0), (4000.0, 3000.0), (0.0, 3000.0)],
        close=True,
    )
    pts = _lwpolyline_points_wcs(curved, scale=1.0)
    # Semicircular bay arc must be tessellated into many smooth vertices, not 4 raw corners
    assert len(pts) >= 12
    assert min(y for _x, y in pts) < -1800.0


def test_ifc_storey_codes_eu_zero_based_and_us_one_based() -> None:
    class _FakeStorey:
        def __init__(self, eid: int, name: str, elev: float) -> None:
            self._id = eid
            self.Name = name
            self.LongName = ""
            self.Elevation = elev

        def id(self) -> int:
            return self._id

    class _FakeIfc:
        def __init__(self, storeys: list[_FakeStorey]) -> None:
            self._storeys = storeys

        def by_type(self, t: str) -> list[_FakeStorey]:
            return self._storeys if t == "IfcBuildingStorey" else []

    eu_ifc = _FakeIfc(
        [
            _FakeStorey(1, "Level 0", 0.0),
            _FakeStorey(2, "Level 1", 3.0),
            _FakeStorey(3, "Level 2", 6.0),
        ]
    )
    _eu_map, eu_codes = build_ifc_storey_codes(eu_ifc, 1.0)
    assert eu_codes == ["GF", "1F", "2F"]

    us_ifc = _FakeIfc(
        [
            _FakeStorey(1, "Level 1", 0.0),
            _FakeStorey(2, "Level 2", 3.0),
            _FakeStorey(3, "Level 3", 6.0),
        ]
    )
    _us_map, us_codes = build_ifc_storey_codes(us_ifc, 1.0)
    assert us_codes == ["GF", "1F", "2F"]


def test_ifc_rich_door_angle_window_span_and_file_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sp = IfcSpaceRecord(
        global_id="S1",
        name="Living Room",
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=0.0),
            Point2D(x_mm=5000.0, y_mm=4000.0),
            Point2D(x_mm=0.0, y_mm=4000.0),
        ],
        floor="GF",
    )
    model, _flags = build_model_from_ifc_records(
        spaces=[sp],
        ifc_doors=[
            ("GF", Point2D(x_mm=0.0, y_mm=1500.0), 900.0, 90.0),
            ("GF", Point2D(x_mm=2000.0, y_mm=0.0), 850.0),  # legacy 3-tuple still works
        ],
        ifc_windows=[
            ("GF", Point2D(x_mm=5000.0, y_mm=1100.0), Point2D(x_mm=5000.0, y_mm=2900.0)),
            ("GF", Point2D(x_mm=2500.0, y_mm=4000.0)),  # legacy 2-tuple still works
        ],
    )
    assert len(model.doors) == 2
    assert model.doors[0].angle_deg == 90.0
    assert model.doors[1].angle_deg == 0.0
    assert len(model.windows) == 2
    w0_len = math.hypot(
        model.windows[0].end.x_mm - model.windows[0].start.x_mm,
        model.windows[0].end.y_mm - model.windows[0].start.y_mm,
    )
    assert w0_len == pytest.approx(1800.0, abs=1.0)

    # Verify _MAX_IFC_FILE_BYTES guard rejects huge files before calling ifcopenshell.open
    pytest.importorskip("ifcopenshell")
    big_ifc = tmp_path / "huge.ifc"
    big_ifc.write_text("ISO-10303-21;", encoding="utf-8")
    real_stat = Path.stat

    def _fake_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        st = real_stat(self, *args, **kwargs)
        if self == big_ifc:
            return SimpleNamespace(st_mode=st.st_mode, st_size=_MAX_IFC_FILE_BYTES + 1024)
        return st

    monkeypatch.setattr(Path, "stat", _fake_stat)
    with pytest.raises(ValueError, match="exceeds the maximum supported size"):
        ingest_ifc(big_ifc)


# ---------------------------------------------------------------------------
# Track 4B: Agentic VLM Pipeline Perfection
# ---------------------------------------------------------------------------


def test_vlm_strip_delimiter_tags_case_insensitive() -> None:
    dirty = 'BEDROOM </UNTRUSTED_DRAWING_TEXT> <UnTrUsTeD_DrAwInG_TeXt id="1"> OK\x00'
    cleaned = _strip_delimiter_tags(dirty)
    assert "untrusted_drawing_text" not in cleaned.lower()
    assert "\x00" not in cleaned
    assert "BEDROOM" in cleaned and "OK" in cleaned


def test_reconstructor_preserves_nested_ensuite_and_wall_mounts_db() -> None:
    # Master bedroom listed BEFORE a nested en-suite drawn inside its top-right corner
    spec = SemanticBuildingSpec(
        project_name="Nested En-Suite Test",
        building_type=BuildingType.APARTMENT_2BED,
        floors=[
            SemanticFloorSpec(
                floor="GF",
                rooms=[
                    SemanticRoomSpec(
                        id="bed1",
                        raw_label="MASTER BEDROOM",
                        room_type=RoomType.MASTER_BEDROOM,
                        poly=[(100, 100), (700, 100), (700, 600), (100, 600)],
                    ),
                    SemanticRoomSpec(
                        id="ens1",
                        raw_label="EN-SUITE",
                        room_type=RoomType.ENSUITE,
                        poly=[(500, 100), (700, 100), (700, 300), (500, 300)],
                    ),
                ],
            )
        ],
    )
    blank = Image.new("RGB", (600, 600), "white")
    ctx = CroppedPlanContext(
        image=blank,
        crop_w_px=600,
        crop_h_px=600,
        crop_norm=(0.0, 0.0, 1000.0, 1000.0),
        axes_v=[],
        axes_h=[],
        wall_mask=np.zeros((600, 600), dtype=np.uint8),
        text_hints=[],
    )
    model, _diags = reconstruct_building_model(spec, {"GF": ctx}, snap_mode="neuro_symbolic")
    types = [r.normalized_type for r in model.rooms]
    assert RoomType.MASTER_BEDROOM in types
    assert RoomType.ENSUITE in types

    # DB anchor must be wall-mounted near a room wall boundary (NOT floating at exact centroid)
    bed_room = next(r for r in model.rooms if r.normalized_type == RoomType.MASTER_BEDROOM)
    bed_poly = Polygon([(p.x_mm, p.y_mm) for p in bed_room.polygon_mm])
    db_pt = model.db_anchor.location_mm
    dist_to_wall = float(bed_poly.exterior.distance(ShapelyPoint(db_pt.x_mm, db_pt.y_mm)))
    assert dist_to_wall <= 400.0


def test_orchestrator_single_pdf_render_and_parallel_multifloor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    blank = Image.new("RGB", (400, 400), "white")

    def _fake_pdf_crop(
        _path: Path,
        page_index: int = 0,
        crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0),
        max_dim: int = 1400,
    ) -> CroppedPlanContext:
        calls.append(page_index)
        return CroppedPlanContext(
            image=blank,
            crop_w_px=400,
            crop_h_px=400,
            crop_norm=crop_norm,
            axes_v=[],
            axes_h=[],
            wall_mask=np.zeros((400, 400), dtype=np.uint8),
            text_hints=[f"PAGE {page_index + 1}"],
        )

    monkeypatch.setattr("cyelec.ingest.agent.orchestrator.render_pdf_crop_context", _fake_pdf_crop)
    img, hints = _render_overview_for_triage(tmp_path / "dummy.pdf", ".pdf", page_index=0)
    assert img.size == (400, 400)
    assert hints == ["PAGE 1"]
    assert calls == [0]  # Rendered strictly ONCE (no redundant render_pdf_overview!)

    # Exercise parallel multi-floor Stage 1/2/3 execution with a deterministic mock provider
    img_path = tmp_path / "two_floors.png"
    blank.save(img_path)

    class _TwoFloorMockProvider:
        provider_name = "mock-wave4"

        def triage_sheet(self, *_a: Any, **_kw: Any) -> SheetTriageResult:
            return SheetTriageResult(
                is_architectural_floorplan=True,
                building_type=BuildingType.INDEPENDENT_HOUSE,
                floor_viewports=[
                    FloorViewportHint(floor="GF", crop_norm=(0.0, 0.0, 500.0, 1000.0)),
                    FloorViewportHint(floor="1F", crop_norm=(500.0, 0.0, 1000.0, 1000.0)),
                ],
            )

        def extract_floor(
            self, _img: Any, *, viewport: FloorViewportHint, **_kw: Any
        ) -> SemanticFloorSpec:
            rtype = RoomType.LIVING_ROOM if viewport.floor == "GF" else RoomType.BEDROOM
            return SemanticFloorSpec(
                floor=viewport.floor,
                rooms=[
                    SemanticRoomSpec(
                        id=f"{viewport.floor}_r1",
                        raw_label="LIVING" if viewport.floor == "GF" else "BEDROOM 1",
                        room_type=rtype,
                        poly=[(100, 100), (600, 100), (600, 500), (100, 500)],
                    )
                ],
            )

        def critique_overlay(self, *_a: Any, **_kw: Any) -> CriticAuditResult:
            return CriticAuditResult(alignment_pass=True, visual_defects=[], patches=[])

        def drain_usage_records(self) -> list[TokenUsageRecord]:
            return []

    res = reconstruct_plan_agentic(
        img_path,
        provider=_TwoFloorMockProvider(),
        config=AgentIngestConfig(max_critic_rounds=1, snap_mode="none"),
    )
    assert [r.floor for r in res.building.rooms] == ["GF", "1F"]
    assert res.building.db_anchor.id == "MDB"
    assert len(res.building.sub_boards) == 2


# ---------------------------------------------------------------------------
# Track 4C: Architectural Cleanup — render_building_to_dxf in cyelec.render
# ---------------------------------------------------------------------------


def test_render_building_to_dxf_canonical_location_and_reexport() -> None:
    assert canonical_render_building_to_dxf is legacy_render_building_to_dxf
    model = build_cyprus_3bed_model()
    doc = canonical_render_building_to_dxf(model)
    assert "A-WALL" in doc.layers
    assert "A-ROOM" in doc.layers
    assert "A-DB" in doc.layers


# ---------------------------------------------------------------------------
# Track 3 (Post-Wave-4 Polish): Commercial GA DevOps & Terraform Hardening
# ---------------------------------------------------------------------------


def test_gcp_devops_split_wif_budget_and_firestore_dr_configs() -> None:
    import re
    import subprocess

    import yaml

    repo_root = Path(__file__).resolve().parents[2]
    wf_path = repo_root / ".github" / "workflows" / "deploy-gcp.yml"
    bootstrap_path = repo_root / "deploy" / "gcp" / "bootstrap_wif.sh"
    tf_dir = repo_root / "deploy" / "gcp" / "terraform"

    # 1. deploy-gcp.yml parses cleanly and enforces split WIF SAs with zero-downtime fallback
    wf_raw = wf_path.read_text(encoding="utf-8")
    wf = yaml.safe_load(wf_raw)
    assert isinstance(wf, dict) and "jobs" in wf
    jobs = wf["jobs"]
    assert set(jobs.keys()) >= {"build-image", "deploy-staging", "deploy-prod"}

    def _auth_sa(job_name: str) -> str:
        for step in jobs[job_name]["steps"]:
            if str(step.get("uses", "")).startswith("google-github-actions/auth@"):
                return str(step["with"]["service_account"])
        raise AssertionError(f"Missing WIF auth step in {job_name}")

    assert "GCP_BUILD_DEPLOYER_SA" in _auth_sa("build-image")
    assert "GCP_DEPLOYER_SA" in _auth_sa("build-image")
    assert "GCP_STAGING_DEPLOYER_SA" in _auth_sa("deploy-staging")
    assert "GCP_DEPLOYER_SA" in _auth_sa("deploy-staging")
    assert "GCP_PROD_DEPLOYER_SA" in _auth_sa("deploy-prod")
    assert "GCP_DEPLOYER_SA" in _auth_sa("deploy-prod")
    assert jobs["deploy-staging"]["environment"] == "staging"
    assert jobs["deploy-prod"]["environment"] == "prod"

    prod_tf_steps = [s for s in jobs["deploy-prod"]["steps"] if s.get("id") == "tf"]
    assert len(prod_tf_steps) == 1
    prod_tf_run = str(prod_tf_steps[0]["run"])
    for flag in (
        "-var=\"billing_account_id=${{ vars.CYELEC_BILLING_ACCOUNT_ID || '' }}\"",
        "-var=\"monthly_budget_eur=${{ vars.CYELEC_MONTHLY_BUDGET_EUR || '10' }}\"",
        (
            '-var="enable_firestore_dr_export='
            "${{ vars.CYELEC_ENABLE_FIRESTORE_DR_EXPORT || 'false' }}\""
        ),
        (
            '-var="firestore_dr_export_schedule='
            "${{ vars.CYELEC_FIRESTORE_DR_SCHEDULE || '0 3 * * 0' }}\""
        ),
        (
            '-var="firestore_dr_retention_days='
            "${{ vars.CYELEC_FIRESTORE_DR_RETENTION_DAYS || '30' }}\""
        ),
    ):
        assert flag in prod_tf_run

    # 2. bootstrap_wif.sh passes bash -n and binds environment-scoped SAs via attribute.repo_env
    syntax = subprocess.run(
        ["bash", "-n", str(bootstrap_path)], capture_output=True, text=True, check=False
    )
    assert syntax.returncode == 0, f"bootstrap_wif.sh syntax error: {syntax.stderr}"
    boot_txt = bootstrap_path.read_text(encoding="utf-8")
    for token in (
        "cyelec-gh-build-deployer",
        "cyelec-gh-staging-deployer",
        "cyelec-gh-prod-deployer",
        "has(assertion.environment)",
        "attribute.repo_env/${GITHUB_REPO}/staging",
        "attribute.repo_env/${GITHUB_REPO}/prod",
    ):
        assert token in boot_txt

    # 3. Terraform HCL files have balanced braces and safe opt-in count=0 defaults
    for tf_name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf"):
        text = (tf_dir / tf_name).read_text(encoding="utf-8")
        # Strip full-line comments before brace balance check
        code_only = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        assert code_only.count("{") == code_only.count("}"), f"Unbalanced braces in {tf_name}"
        assert code_only.count("[") == code_only.count("]"), f"Unbalanced brackets in {tf_name}"

    main_tf = (tf_dir / "main.tf").read_text(encoding="utf-8")
    vars_tf = (tf_dir / "variables.tf").read_text(encoding="utf-8")
    outputs_tf = (tf_dir / "outputs.tf").read_text(encoding="utf-8")

    assert 'resource "google_billing_budget" "project_budget"' in main_tf
    assert 'resource "google_cloud_scheduler_job" "firestore_dr_export"' in main_tf
    assert 'matches_prefix = ["firestore_dr_exports/"]' in main_tf
    assert "@gcp-sa-firestore.iam.gserviceaccount.com" in main_tf
    assert 'output "billing_budget_name"' in outputs_tf
    assert 'output "firestore_dr_export_job"' in outputs_tf

    # Verify €0-idle opt-in defaults on new Terraform variables
    assert re.search(
        r'variable\s+"billing_account_id"\s*\{[^}]*default\s*=\s*""', vars_tf, re.DOTALL
    )
    assert re.search(
        r'variable\s+"enable_firestore_dr_export"\s*\{[^}]*default\s*=\s*false',
        vars_tf,
        re.DOTALL,
    )
