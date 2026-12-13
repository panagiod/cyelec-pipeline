"""Tier 1 happy-path tests for F01 (API HTTP compression/JSON/headers) & F02 (lazy preview)."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    assert_owasp_headers,
    assert_svg_well_formed,
    count_heatmap_rects,
    normalize_svg_utc_timestamps,
)

from cyelec.api.schemas import HealthResponse, SolvePreviewEnvelope, SolveResponseEnvelope
from cyelec.models.building import BuildingModel

pytestmark = pytest.mark.tier1

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


# ---------------------------------------------------------------------------
# F01 — API HTTP Compression, Direct JSON & Content Headers (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
def test_f01_gzip_compression_on_benchmark_preview(api_client: TestClient) -> None:
    """POST /v1/solve/benchmark/apartment_3bed returns gzip-compressed valid JSON (>1 KiB)."""
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers={"Accept-Encoding": "gzip"},
        json={},
    )
    assert resp.status_code == 200, resp.text
    encoding = resp.headers.get("content-encoding", "").lower()
    assert "gzip" in encoding, f"Expected gzip content-encoding, got {encoding!r}"
    assert "application/json" in resp.headers.get("content-type", "").lower()
    # httpx transparently decompresses resp.content; ensure payload exceeded 1024 B threshold.
    assert len(resp.content) > 1024
    if "content-length" in resp.headers:
        assert int(resp.headers["content-length"]) < len(resp.content)

    env = SolvePreviewEnvelope.model_validate(resp.json())
    assert env.result.design.building.total_floor_area_m2 == pytest.approx(120.0)
    assert len(env.result.design.circuits) >= 15


@pytest.mark.baseline_smoke
@pytest.mark.feature_f01
def test_f01_direct_json_preview_envelope_schema_fidelity(api_client: TestClient) -> None:
    """Direct application/json preview strictly satisfies SolvePreviewEnvelope (extra='forbid')."""
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers={"X-Tenant-ID": "f01-schema-check"},
        json={},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("content-type", "").startswith("application/json")
    raw_text = resp.content.decode("utf-8", errors="strict")
    assert _SURROGATE_RE.search(raw_text) is None, "Preview JSON contains lone UTF-16 surrogates"

    env = SolvePreviewEnvelope.model_validate_json(resp.content)
    assert env.tenant_id == "f01-schema-check"
    assert env.result.design.eac_compliance.recommended_main_breaker_a >= 30
    assert env.result.spatial.total_conduit_m > 0.0
    assert_svg_well_formed(env.floorplan_svg)
    assert_svg_well_formed(env.sld_svg)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f01
def test_f01_solve_building_returns_envelope_with_security_headers(
    api_client: TestClient,
    apartment_3bed_model: BuildingModel,
) -> None:
    """POST /v1/solve/building validates request, solves deterministically & emits API headers."""
    payload = {"building": apartment_3bed_model.model_dump(mode="json")}
    resp = api_client.post(
        "/v1/solve/building",
        headers={"X-Tenant-ID": "f01-bldg-tenant", "X-Request-ID": "req-f01-bldg-01"},
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    assert_owasp_headers(resp.headers, expect_api_csp=True)
    assert resp.headers["x-request-id"] == "req-f01-bldg-01"
    assert float(resp.headers["x-process-time-ms"]) >= 0.0

    env = SolveResponseEnvelope.model_validate_json(resp.content)
    assert env.tenant_id == "f01-bldg-tenant"
    assert len(env.result.design.building.rooms) == len(apartment_3bed_model.rooms)
    assert env.result.design.building.source_file is None
    assert env.result.design.boq is not None and env.result.design.boq.grand_total_eur > 0.0


@pytest.mark.feature_f01
def test_f01_standards_endpoint_etag_and_304(api_client: TestClient) -> None:
    """GET /v1/standards emits ETag + Cache-Control and answers 304 Not Modified on match."""
    first = api_client.get("/v1/standards")
    assert first.status_code == 200, first.text
    etag = first.headers.get("etag", "")
    cache_ctrl = first.headers.get("cache-control", "")
    assert etag, "GET /v1/standards must emit a non-empty ETag header"
    assert cache_ctrl, "GET /v1/standards must emit a Cache-Control header"

    body = first.json()
    assert "pipeline_version" in body
    assert "versions" in body and isinstance(body["versions"], dict)
    assert "eac_profiles" in body

    second = api_client.get("/v1/standards", headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.content == b""
    assert_owasp_headers(second.headers, expect_api_csp=True)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f01
def test_f01_health_endpoint_compact_json_and_capabilities(api_client: TestClient) -> None:
    """GET /health returns compact HealthResponse JSON with status='ok' & capability booleans."""
    resp = api_client.get("/health")
    assert resp.status_code == 200, resp.text
    assert_owasp_headers(resp.headers, expect_api_csp=True)
    assert len(resp.content) < 4096

    health = HealthResponse.model_validate_json(resp.content)
    assert health.status == "ok"
    assert health.pipeline_version
    assert isinstance(health.standards_versions, dict) and len(health.standards_versions) >= 1
    for flag in (
        health.ifc_available,
        health.dwg_available,
        health.ocr_available,
        health.pdf_export_available,
        health.auth_required,
    ):
        assert isinstance(flag, bool)
    assert health.store_backend == "sqlite"


@pytest.mark.feature_f01
def test_f01_request_id_echo_timing_and_owasp_headers_on_gzip(api_client: TestClient) -> None:
    """Compressed preview responses preserve echoed X-Request-ID, timing & all OWASP headers."""
    req_id = "cyelec-f01-gzip-trace-42"
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers={
            "Accept-Encoding": "gzip",
            "X-Request-ID": req_id,
            "X-Forwarded-Proto": "https",
        },
        json={},
    )
    assert resp.status_code == 200, resp.text
    assert "gzip" in resp.headers.get("content-encoding", "").lower()
    assert_owasp_headers(resp.headers, expect_https=True, expect_api_csp=True)
    assert resp.headers.get("x-request-id") == req_id
    proc_ms = float(resp.headers["x-process-time-ms"])
    assert proc_ms >= 0.0
    assert resp.headers.get("x-plan-tier")


# ---------------------------------------------------------------------------
# F02 — Preview Streaming (?sheets=active), Lazy Sheet Fetch & Parity (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f02
def test_f02_default_sheets_omitted_returns_full_svg_bundle(api_client: TestClient) -> None:
    """Omitting `sheets` keeps full backward-compatible SVG fields on single-floor apartment."""
    resp = api_client.post("/v1/solve/benchmark/apartment_3bed", json={})
    assert resp.status_code == 200, resp.text
    env = SolvePreviewEnvelope.model_validate_json(resp.content)

    for field_name in ("floorplan_svg", "sld_svg", "lighting_svg", "power_svg", "elv_svg"):
        svg = getattr(env, field_name)
        assert svg, f"Expected non-empty {field_name} when sheets param is omitted"
        assert_svg_well_formed(svg)

    assert env.floor_sheets == {}
    assert env.site_svg and env.riser_svg and env.boards_svg and env.details_svg


@pytest.mark.feature_f02
def test_f02_active_sheet_combined_populates_token_and_shrinks_payload(
    api_client: TestClient,
) -> None:
    """?sheets=active&active_sheet=combined returns token, sheet list & smaller JSON payload."""
    full_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "all"},
        headers={"X-Tenant-ID": "f02-shrink"},
        json={},
    )
    active_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers={"X-Tenant-ID": "f02-shrink"},
        json={},
    )
    assert full_resp.status_code == 200, full_resp.text
    assert active_resp.status_code == 200, active_resp.text

    active_data = active_resp.json()
    assert active_data.get("preview_token"), "preview_token must be populated for sheets=active"
    available = active_data.get("available_sheets", [])
    assert isinstance(available, list) and len(available) >= 5
    for expected_id in ("combined", "lighting", "power", "elv", "sld"):
        assert expected_id in available, f"Missing {expected_id!r} in available_sheets={available}"

    assert_svg_well_formed(active_data["floorplan_svg"])
    assert normalize_svg_utc_timestamps(
        active_data["floorplan_svg"]
    ) == normalize_svg_utc_timestamps(full_resp.json()["floorplan_svg"])
    assert len(active_resp.content) < len(full_resp.content) * 0.75


@pytest.mark.feature_f02
def test_f02_active_sheet_lighting_with_split_sld_includes_both(api_client: TestClient) -> None:
    """?sheets=active&active_sheet=lighting&split_sld=true includes both lighting & SLD SVGs."""
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "lighting", "split_sld": "true"},
        headers={"X-Tenant-ID": "f02-split"},
        json={},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("preview_token")
    assert_svg_well_formed(body["lighting_svg"])
    assert_svg_well_formed(body["sld_svg"])
    # Non-requested heavy discipline sheets should be omitted/empty in active mode.
    assert body["power_svg"] == ""
    assert body["elv_svg"] == ""


@pytest.mark.feature_f02
def test_f02_lazy_sheet_fetch_returns_immutable_svg_with_etag(api_client: TestClient) -> None:
    """GET /v1/preview/{token}/sheets/{sheet_id} serves SVG with ETag & private immutable cache."""
    headers = {"X-Tenant-ID": "f02-lazy-svg"}
    init = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={},
    )
    assert init.status_code == 200, init.text
    token = init.json().get("preview_token", "")
    assert token, "Missing preview_token"

    sheet_resp = api_client.get(f"/v1/preview/{token}/sheets/power", headers=headers)
    assert sheet_resp.status_code == 200, sheet_resp.text
    assert "image/svg+xml" in sheet_resp.headers.get("content-type", "").lower()
    assert sheet_resp.headers.get("etag"), "Lazy sheet response must include ETag"
    cc = sheet_resp.headers.get("cache-control", "").lower()
    assert "private" in cc and "immutable" in cc, f"Unexpected Cache-Control: {cc!r}"
    assert_svg_well_formed(sheet_resp.text)


@pytest.mark.feature_f02
def test_f02_lazy_sheet_fetch_returns_304_on_matching_etag(api_client: TestClient) -> None:
    """GET /v1/preview/{token}/sheets/{sheet_id} returns 304 when If-None-Match matches ETag."""
    headers = {"X-Tenant-ID": "f02-etag-304"}
    init = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={},
    )
    assert init.status_code == 200, init.text
    token = init.json().get("preview_token", "")
    assert token

    first = api_client.get(f"/v1/preview/{token}/sheets/lighting", headers=headers)
    assert first.status_code == 200, first.text
    etag = first.headers["etag"]
    assert etag

    second = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers={**headers, "If-None-Match": etag},
    )
    assert second.status_code == 304
    assert second.content == b""


@pytest.mark.feature_f02
def test_f02_multifloor_active_sheet_lazy_gf_matches_all(api_client: TestClient) -> None:
    """Multi-floor villa_2storey active preview supports lazy ?floor=GF matching sheets=all."""
    headers = {"X-Tenant-ID": "f02-villa-flr"}
    full = api_client.post(
        "/v1/solve/benchmark/villa_2storey",
        params={"sheets": "all"},
        headers=headers,
        json={},
    )
    active = api_client.post(
        "/v1/solve/benchmark/villa_2storey",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "1F"},
        headers=headers,
        json={},
    )
    assert full.status_code == 200, full.text
    assert active.status_code == 200, active.text

    active_body = active.json()
    assert active_body["floors"] == ["GF", "1F"]
    token = active_body.get("preview_token", "")
    assert token

    gf_resp = api_client.get(
        f"/v1/preview/{token}/sheets/combined",
        params={"floor": "GF"},
        headers=headers,
    )
    assert gf_resp.status_code == 200, gf_resp.text
    assert_svg_well_formed(gf_resp.text)
    assert normalize_svg_utc_timestamps(gf_resp.text) == normalize_svg_utc_timestamps(
        full.json()["floor_sheets"]["GF"]["combined"]
    )


@pytest.mark.feature_f02
def test_f02_lazy_sheet_heatmap_overlay_paired_lp_and_board_slds_parity(
    api_client: TestClient,
) -> None:
    """Lazy fetch supports overlay=heatmap, paired_lp & available_board_slds matching full pack."""
    headers = {"X-Tenant-ID": "f02-villa-overlays"}
    full = api_client.post(
        "/v1/solve/benchmark/villa_2storey",
        params={"sheets": "all"},
        headers=headers,
        json={},
    )
    active = api_client.post(
        "/v1/solve/benchmark/villa_2storey",
        params={"sheets": "active", "active_sheet": "lighting"},
        headers=headers,
        json={},
    )
    assert full.status_code == 200 and active.status_code == 200

    full_body = full.json()
    active_body = active.json()
    token = active_body.get("preview_token", "")
    assert token

    # 1. Heatmap overlay fetch
    hm_resp = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        params={"overlay": "heatmap"},
        headers=headers,
    )
    assert hm_resp.status_code == 200, hm_resp.text
    assert count_heatmap_rects(hm_resp.text) > 20
    assert "500+ lx" in hm_resp.text

    # 2. Paired lighting + power sheet parity
    pair_resp = api_client.get(f"/v1/preview/{token}/sheets/paired_lp", headers=headers)
    assert pair_resp.status_code == 200, pair_resp.text
    assert_svg_well_formed(pair_resp.text)
    assert normalize_svg_utc_timestamps(pair_resp.text) == normalize_svg_utc_timestamps(
        full_body["paired_lp_svg"]
    )

    # 3. Per-board SLD availability & parity
    avail_boards = active_body.get("available_board_slds", [])
    expected_boards = sorted(full_body["board_sld_svgs"].keys())
    assert len(expected_boards) >= 2
    assert sorted(avail_boards) == expected_boards

    first_board = expected_boards[0]
    bsld_resp = api_client.get(
        f"/v1/preview/{token}/sheets/sld",
        params={"board": first_board},
        headers=headers,
    )
    assert bsld_resp.status_code == 200, bsld_resp.text
    assert_svg_well_formed(bsld_resp.text)
    assert normalize_svg_utc_timestamps(bsld_resp.text) == normalize_svg_utc_timestamps(
        full_body["board_sld_svgs"][first_board]
    )
