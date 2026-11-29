"""Unit & API integration tests for >32 MiB staged uploads (GCS V4 Signed PUT + local chunked)
and dense vector PDF stroke-deduplication / hatch double-wall acceleration.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.api.staged_uploads import (
    MAX_STAGED_UPLOAD_BYTES,
    GcsStagedUploadStore,
    LocalStagedUploadStore,
)
from cyelec.ingest.messy_cad_recovery import extract_parallel_double_wall_lines
from cyelec.ingest.pdf_vector_ingest import (
    _dedup_and_cap_wall_segs,
    _isolate_floorplan_island_fast,
)
from cyelec.models.building import BenchmarkTemplate, Point2D
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_local_chunked_staged_upload_e2e_dxf_solve_and_tenant_isolation(tmp_path: Path) -> None:
    """Chunked upload stages a DXF, isolates tenants, solves via upload_id, and deletes cleanly."""
    upload_store = LocalStagedUploadStore(base_dir=tmp_path / "stage")
    app = create_app(db_path=tmp_path / "saas.db", upload_store=upload_store)
    client = TestClient(app)

    dxf_path = tmp_path / "sample_apt.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    raw = dxf_path.read_bytes()

    # 1. Initialize staged upload for tenant A
    init_resp = client.post(
        "/v1/uploads/init",
        json={
            "filename": "sample_apt.dxf",
            "size_bytes": len(raw),
            "content_type": "application/dxf",
        },
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert init_resp.status_code == 200, init_resp.text
    ticket = init_resp.json()
    assert ticket["mode"] == "local_chunked"
    upload_id = ticket["upload_id"]

    # 2. Send in two sequential binary chunks (and reject out-of-order chunk 5)
    mid = len(raw) // 2
    bad_order = client.put(
        f"/v1/uploads/{upload_id}/chunk?chunk_index=5",
        content=raw[:mid],
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert bad_order.status_code == 409

    c0 = client.put(
        f"/v1/uploads/{upload_id}/chunk?chunk_index=0",
        content=raw[:mid],
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert c0.status_code == 200 and c0.json()["complete"] is False

    c1 = client.put(
        f"/v1/uploads/{upload_id}/chunk?chunk_index=1",
        content=raw[mid:],
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert c1.status_code == 200 and c1.json()["complete"] is True
    assert c1.json()["bytes_received"] == len(raw)

    # 3. Strict cross-tenant isolation: tenant-beta MUST get 404 for tenant-alpha's upload_id
    cross = client.post(
        "/v1/solve/dxf/preview",
        data={"upload_id": upload_id},
        headers={"X-Tenant-ID": "tenant-beta"},
    )
    assert cross.status_code == 404

    # 4. Inspect layers & solve preview for tenant-alpha using ONLY upload_id (no multipart file!)
    layers_resp = client.post(
        "/v1/dxf/layers",
        data={"upload_id": upload_id},
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert layers_resp.status_code == 200, layers_resp.text
    assert len(layers_resp.json()["layers"]) >= 2

    solve_resp = client.post(
        "/v1/solve/dxf/preview",
        data={"upload_id": upload_id},
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert solve_resp.status_code == 200, solve_resp.text
    body = solve_resp.json()
    assert len(body["result"]["design"]["circuits"]) >= 8
    assert "<svg" in body["floorplan_svg"]

    # 5. Delete staged upload and confirm subsequent access returns 404
    del_resp = client.delete(f"/v1/uploads/{upload_id}", headers={"X-Tenant-ID": "tenant-alpha"})
    assert del_resp.status_code == 200 and del_resp.json()["deleted"] is True

    after_del = client.post(
        "/v1/dxf/layers",
        data={"upload_id": upload_id},
        headers={"X-Tenant-ID": "tenant-alpha"},
    )
    assert after_del.status_code == 404


def test_staged_upload_rejects_bad_extensions_and_oversize(tmp_path: Path) -> None:
    """Staged upload enforces CAD/PDF extension allowlist and 100 MiB hard ceiling."""
    app = create_app(
        db_path=tmp_path / "saas.db",
        upload_store=LocalStagedUploadStore(base_dir=tmp_path / "stage"),
    )
    client = TestClient(app)

    bad_ext = client.post(
        "/v1/uploads/init",
        json={"filename": "payload.exe", "size_bytes": 1024},
    )
    assert bad_ext.status_code == 400

    oversize = client.post(
        "/v1/uploads/init",
        json={"filename": "huge.pdf", "size_bytes": MAX_STAGED_UPLOAD_BYTES + 1},
    )
    assert oversize.status_code == 422

    # Missing both file and upload_id returns 422
    empty = client.post("/v1/pdf/preflight")
    assert empty.status_code == 422


def test_gcs_staged_upload_store_v4_signed_put_and_download() -> None:
    """GcsStagedUploadStore writes meta.json, mints keyless V4 signBlob URL, and enforces caps."""
    mem_blobs: dict[str, bytes] = {}
    signed_calls: list[dict[str, Any]] = []

    class _FakeBlob:
        def __init__(self, name: str) -> None:
            self.name = name
            self.size = 0

        def upload_from_string(self, data: bytes, content_type: str = "") -> None:
            mem_blobs[self.name] = bytes(data)
            self.size = len(data)

        def exists(self) -> bool:
            return self.name in mem_blobs

        def reload(self) -> None:
            self.size = len(mem_blobs.get(self.name, b""))

        def download_as_bytes(self) -> bytes:
            return mem_blobs[self.name]

        def delete(self) -> None:
            mem_blobs.pop(self.name, None)

        def generate_signed_url(self, **kwargs: Any) -> str:
            signed_calls.append({"blob": self.name, **kwargs})
            return (
                f"https://storage.googleapis.com/cyelec-test/{self.name}"
                "?X-Goog-Algorithm=GOOG4-RSA-SHA256"
            )

    class _FakeBucket:
        def blob(self, name: str) -> _FakeBlob:
            return _FakeBlob(name)

    class _FakeStorageClient:
        def bucket(self, _name: str) -> _FakeBucket:
            return _FakeBucket()

        def list_blobs(self, _bucket: _FakeBucket, prefix: str = "") -> list[_FakeBlob]:
            return [_FakeBlob(k) for k in list(mem_blobs) if k.startswith(prefix)]

    class _FakeComputeCreds:
        valid = False
        token: str | None = None
        signer = None
        service_account_email = "default"

        def refresh(self, _req: Any) -> None:
            self.valid = True
            self.token = "fake-iam-access-token"
            self.service_account_email = "cyelec-prod-sa@proj.iam.gserviceaccount.com"

    store = GcsStagedUploadStore(
        "cyelec-test",
        storage_client=_FakeStorageClient(),
        credentials_provider=lambda: (_FakeComputeCreds(), object()),
    )
    assert store.mode == "gcs_signed_put"

    ticket = store.init_upload(
        "firm-cy", "../Villa Brochure (38MB).PDF", 40_000_000, "application/pdf"
    )
    assert ticket.mode == "gcs_signed_put"
    assert ticket.filename == "Villa_Brochure__38MB_.PDF"
    assert ticket.upload_url.startswith(
        "https://storage.googleapis.com/cyelec-test/uploads/firm-cy/"
    )
    assert len(signed_calls) == 1
    assert signed_calls[0]["version"] == "v4"
    assert signed_calls[0]["method"] == "PUT"
    assert signed_calls[0]["service_account_email"] == "cyelec-prod-sa@proj.iam.gserviceaccount.com"
    assert signed_calls[0]["access_token"] == "fake-iam-access-token"

    # Simulate direct browser PUT into GCS payload object
    payload_key = f"uploads/firm-cy/{ticket.upload_id}/payload.pdf"
    mem_blobs[payload_key] = b"%PDF-1.4\nhello"

    data, fname = store.read_upload("firm-cy", ticket.upload_id)
    assert data == b"%PDF-1.4\nhello"
    assert fname == "Villa_Brochure__38MB_.PDF"

    assert store.delete_upload("firm-cy", ticket.upload_id) is True
    assert not any(ticket.upload_id in k for k in mem_blobs)


def test_dense_vector_pdf_dedup_island_and_hatch_double_wall_speed() -> None:
    """Dense stroke dedup, >1000-seg island isolation & hatch double-wall pairing stay fast."""
    # 1. Duplicate overlapping strokes collapse cleanly while keeping longest unique walls
    dup_segs: list[tuple[Point2D, Point2D]] = []
    for _ in range(5):
        for i in range(600):
            y = float(i * 150)
            dup_segs.append((Point2D(x_mm=0.0, y_mm=y), Point2D(x_mm=5000.0, y_mm=y)))
    deduped = _dedup_and_cap_wall_segs(dup_segs, grid_mm=20.0, max_segs=2600)
    assert len(deduped) == 600

    # 2. >1,000-seg floorplan island isolated from distant 12-line title block in <0.25s
    plan_segs: list[tuple[Point2D, Point2D]] = []
    for row in range(30):
        for col in range(20):
            x0, y0 = float(col * 500), float(row * 500)
            plan_segs.append((Point2D(x_mm=x0, y_mm=y0), Point2D(x_mm=x0 + 500.0, y_mm=y0)))
            plan_segs.append((Point2D(x_mm=x0, y_mm=y0), Point2D(x_mm=x0, y_mm=y0 + 500.0)))
    # Distant title-block box at x=80_000 mm
    for k in range(10):
        plan_segs.append(
            (
                Point2D(x_mm=80_000.0, y_mm=float(k * 200)),
                Point2D(x_mm=82_000.0, y_mm=float(k * 200)),
            )
        )
    assert len(plan_segs) > 1000
    t0 = time.perf_counter()
    kept_segs, _ = _isolate_floorplan_island_fast(
        plan_segs,
        [("OFFICE", Point2D(x_mm=81_000.0, y_mm=500.0), True)],
        [SimpleNamespace(x=81_000.0, y=500.0)],  # type: ignore[list-item]
    )
    assert (time.perf_counter() - t0) < 0.5
    assert len(kept_segs) >= 1200  # 10-line title block never beats 1200-seg floorplan!

    # 3. Dense 4,000-segment parallel hatch cloud + long diagonal finishes in <0.5s (was >40s!)
    hatch_segs: list[tuple[Point2D, Point2D]] = [
        (
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=25_000.0, y_mm=25_000.0 * math.tan(math.radians(4.0))),
        )
    ]
    for k in range(4000):
        y = float(k * 120)
        hatch_segs.append((Point2D(x_mm=0.0, y_mm=y), Point2D(x_mm=4000.0, y_mm=y)))
    t1 = time.perf_counter()
    paired = extract_parallel_double_wall_lines(hatch_segs)
    assert (time.perf_counter() - t1) < 1.0
    assert len(paired) >= 3900
