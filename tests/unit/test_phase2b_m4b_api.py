"""M4b API/SaaS performance contracts (P2-R1, P2-R2, P2-R4, P2-R7, P2-R8, P2-R9)."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.api.preview_sheets import (
    SheetCache,
    SheetNotFoundError,
    sheet_cache_key,
    svg_etag,
)
from cyelec.models.electrical import BoqRateOverrides, DesignOverrides
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.dxf_layout.routes import OccupiedBoxIndex, _boxes_overlap
from cyelec.saas.store import WorkspaceStore
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CYELEC_DB_PATH", str(tmp_path / "ws.db"))
    monkeypatch.setenv("CYELEC_SHEET_CACHE_DIR", str(tmp_path / "sheets"))
    monkeypatch.delenv("CYELEC_API_KEY", raising=False)
    monkeypatch.delenv("CYELEC_AUTH_REQUIRED", raising=False)
    return TestClient(create_app())


def test_p2r4_occupied_box_index_matches_linear_scan() -> None:
    """Spatial-hash ``collides`` == historical linear ``any()`` for random + huge boxes."""
    rng = random.Random(1234)
    stored: list[tuple[float, float, float, float]] = []
    for _ in range(300):
        x, y = rng.uniform(0, 20000), rng.uniform(0, 20000)
        w, h = rng.uniform(50, 900), rng.uniform(30, 400)
        stored.append((x, y, x + w, y + h))
    stored.append((-5000.0, -5000.0, 40000.0, -4000.0))  # spans >64 cells -> _large list
    idx = OccupiedBoxIndex(1000.0, stored[:150])
    for b in stored[150:]:
        idx.append(b)
    assert list(idx) == stored
    for _ in range(800):
        x, y = rng.uniform(-6000, 21000), rng.uniform(-6000, 21000)
        q = (x, y, x + rng.uniform(10, 1200), y + rng.uniform(10, 600))
        pad = rng.choice([0.0, 25.0, 150.0])
        linear = any(_boxes_overlap(q, ob, pad=pad) for ob in stored)
        assert idx.collides(q, pad) is linear


def test_p2r1_sheet_cache_key_rejects_traversal_and_cache_is_tenant_scoped(
    tmp_path: Path,
) -> None:
    assert sheet_cache_key("power", None, None, None) == "power"
    assert sheet_cache_key("combined", "GF", None, None) == "combined__f-GF"
    for bad in ("../etc", "POWER", "a", "x" * 40):
        with pytest.raises(SheetNotFoundError):
            sheet_cache_key(bad, None, None, None)
    with pytest.raises(SheetNotFoundError):
        sheet_cache_key("combined", "../../x", None, None)

    dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "a.dxf")
    p2 = run_phase2_pipeline(dxf)
    cache = SheetCache(tmp_path / "c", max_bytes=10 * 1024 * 1024)
    token = cache.put_result("tenant-a", p2)
    assert cache.get_result("tenant-a", token).design.provenance.input_sha256 == (
        p2.design.provenance.input_sha256
    )
    with pytest.raises(SheetNotFoundError):
        cache.get_result("tenant-b", token)
    with pytest.raises(SheetNotFoundError):
        cache.get_result("tenant-a", "short")
    cache.put_sheet("tenant-a", token, "power", "<svg/>")
    assert cache.get_sheet("tenant-a", token, "power") == "<svg/>"
    assert cache.get_sheet("tenant-b", token, "power") is None
    assert svg_etag("<svg/>") == svg_etag("<svg/>") != svg_etag("<svg></svg>")


def test_p2r1_sheet_cache_evicts_oldest_tokens_within_budget(tmp_path: Path) -> None:
    dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "a.dxf")
    p2 = run_phase2_pipeline(dxf)
    probe = SheetCache(tmp_path / "probe")
    tok = probe.put_result("t", p2)
    one = sum(f.stat().st_size for f in probe.root.rglob("*") if f.is_file())
    assert one > 0 and tok
    cache = SheetCache(tmp_path / "bounded", max_bytes=int(one * 2.5))
    tokens = [cache.put_result("t", p2) for _ in range(5)]
    total = sum(f.stat().st_size for f in cache.root.rglob("*") if f.is_file())
    assert total <= int(one * 2.5)
    with pytest.raises(SheetNotFoundError):
        cache.get_result("t", tokens[0])
    assert cache.get_result("t", tokens[-1]) is not None


def test_p2r1_active_preview_and_lazy_sheet_roundtrip(client: TestClient) -> None:
    hdr = {"X-Tenant-ID": "m4b-lazy"}
    resp = client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "power"},
        headers=hdr,
        json={},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["power_svg"].startswith("<") and body["lighting_svg"] == ""
    assert body["preview_token"] and "sld" in body["available_sheets"]
    url = f"/v1/preview/{body['preview_token']}/sheets/sld"
    first = client.get(url, headers=hdr)
    assert first.status_code == 200 and first.headers["content-type"].startswith("image/svg")
    assert "immutable" in first.headers["cache-control"]
    again = client.get(url, headers={**hdr, "If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["x-content-type-options"] == "nosniff"
    assert client.get(url, headers={"X-Tenant-ID": "other"}).status_code == 404
    bad = client.get(f"/v1/preview/{body['preview_token']}/sheets/nope", headers=hdr)
    assert bad.status_code == 404
    assert (
        client.post(
            "/v1/solve/benchmark/apartment_3bed", params={"sheets": "bogus"}, json={}
        ).status_code
        == 422
    )


def test_p2r9_standards_etag_304_and_security_headers(client: TestClient) -> None:
    first = client.get("/v1/standards")
    assert first.status_code == 200
    etag = first.headers["etag"]
    assert "max-age" in first.headers["cache-control"]
    assert json.loads(first.content)["pipeline_version"]
    second = client.get("/v1/standards", headers={"If-None-Match": etag})
    assert second.status_code == 304 and second.content == b""
    assert second.headers["x-frame-options"] == "DENY"
    third = client.get("/v1/standards", headers={"If-None-Match": '"stale"'})
    assert third.status_code == 200 and third.headers["etag"] == etag


def test_p2r2_multifloor_upload_ids_json_validation(client: TestClient) -> None:
    hdr = {"X-Tenant-ID": "m4b-mf"}
    too_many = client.post(
        "/v1/solve/dxf/multifloor",
        headers=hdr,
        data={"upload_ids_json": json.dumps(["a" * 32] * 13)},
    )
    assert too_many.status_code == 400
    not_list = client.post(
        "/v1/solve/dxf/multifloor", headers=hdr, data={"upload_ids_json": '{"a": 1}'}
    )
    assert not_list.status_code == 422
    missing = client.post(
        "/v1/solve/dxf/multifloor",
        headers=hdr,
        data={"upload_ids_json": json.dumps(["0" * 32])},
    )
    assert missing.status_code == 404
    neither = client.post("/v1/solve/dxf/multifloor", headers=hdr, data={})
    assert neither.status_code == 400


def test_p2r8_sqlite_latest_overrides_project_listing_and_pragmas(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "s.db")
    try:
        sync = store._conn.execute("PRAGMA synchronous").fetchone()[0]
        assert int(sync) == 1  # NORMAL
        assert int(store._conn.execute("PRAGMA temp_store").fetchone()[0]) == 2  # MEMORY
        proj = store.create_project("t1", "P")
        assert store.get_latest_revision_overrides("t1", proj.project_id) is None
        dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "a.dxf")
        p2 = run_phase2_pipeline(dxf)
        ov = DesignOverrides(boq_rate_overrides=BoqRateOverrides(vat_rate=0.05))
        rec = store.save_revision("t1", proj.project_id, p2, overrides=ov, notes="r1")
        assert rec.summary.revision_number == 1 and rec.overrides == ov
        reread = store.get_revision("t1", proj.project_id, 1)
        assert reread is not None and rec.summary == reread.summary
        store.save_revision("t1", proj.project_id, p2, overrides=None)
        assert store.get_latest_revision_overrides("t1", proj.project_id) is None
        store.save_revision("t1", proj.project_id, p2, overrides=ov)
        latest = store.get_latest_revision_overrides("t1", proj.project_id)
        assert latest is not None and latest.boq_rate_overrides is not None
        assert store.get_latest_revision_overrides("t2", proj.project_id) is None
        listed = store.list_projects("t1")
        assert [p.revision_count for p in listed] == [3]
        assert listed[0].latest_boq_eur == pytest.approx(rec.summary.boq_grand_total_eur)
        assert store.get_project("t1", proj.project_id) == listed[0]
    finally:
        store.close()


def test_p2r10_cli_serve_workers_flag_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    from typer.testing import CliRunner

    from cyelec.cli import app as cli_app

    calls: list[dict[str, object]] = []
    fake_uvicorn = types.ModuleType("uvicorn")
    monkeypatch.setattr(
        fake_uvicorn,
        "run",
        lambda target, **kw: calls.append({"target": target, **kw}),
        raising=False,
    )
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", fake_uvicorn)
    monkeypatch.setenv("CYELEC_WORKERS", "3")

    runner = CliRunner()
    res_env = runner.invoke(cli_app, ["serve", "--port", "9001"])
    assert res_env.exit_code == 0, res_env.output
    assert calls[-1]["workers"] == 3 and calls[-1]["port"] == 9001

    res_cli = runner.invoke(cli_app, ["serve", "--workers", "2"])
    assert res_cli.exit_code == 0, res_cli.output
    assert calls[-1]["workers"] == 2


def test_p2r1_saved_revision_active_preview_and_lazy_fetch(client: TestClient) -> None:
    hdr = {"X-Tenant-ID": "m4b-rev"}
    proj = client.post("/v1/projects", headers=hdr, json={"name": "RevProj"}).json()
    rev = client.post(
        f"/v1/projects/{proj['project_id']}/revisions",
        headers=hdr,
        json={"benchmark_template": "apartment_3bed"},
    )
    assert rev.status_code == 201
    prev = client.get(
        f"/v1/projects/{proj['project_id']}/revisions/1/preview",
        headers=hdr,
        params={"sheets": "active", "active_sheet": "sld"},
    )
    assert prev.status_code == 200
    body = prev.json()
    assert body["preview_token"]
    assert "<svg" in body["sld_svg"]
    assert body["floorplan_svg"] == ""
    lazy = client.get(f"/v1/preview/{body['preview_token']}/sheets/combined", headers=hdr)
    assert lazy.status_code == 200 and "<svg" in lazy.text


def test_p2r6_pack_pdf_merges_sheets_and_honors_include_per_floor_pdfs(tmp_path: Path) -> None:
    import pypdfium2 as pdfium

    from cyelec.pipeline import export_phase3_deliverables
    from cyelec.render.pdf_export import is_weasyprint_available

    if not is_weasyprint_available():
        pytest.skip("WeasyPrint not available")
    dxf = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, tmp_path / "villa.dxf")
    p2 = run_phase2_pipeline(dxf)
    outputs = export_phase3_deliverables(
        p2, tmp_path / "pack", export_pdf=True, include_per_floor_pdfs=False
    )
    assert "eac_pack_pdf" in outputs
    assert "e100_combined_pdf" in outputs
    assert not any(
        k != "e100_combined_pdf" and k.startswith("e100_combined_") and k.endswith("_pdf")
        for k in outputs
    )
    doc = pdfium.PdfDocument(str(outputs["eac_pack_pdf"]))
    try:
        assert len(doc) >= 3
        w_pt, h_pt = doc[0].get_size()
        assert (w_pt * 25.4 / 72.0, h_pt * 25.4 / 72.0) == pytest.approx((297.0, 210.0), abs=0.6)
    finally:
        doc.close()

