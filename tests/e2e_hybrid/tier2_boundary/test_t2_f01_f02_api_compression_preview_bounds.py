"""Tier 2 boundary & negative tests for F01 (HTTP compression/headers) & F02 (preview bounds)."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    assert_owasp_headers,
    assert_svg_well_formed,
)

from cyelec.models.building import BuildingModel

pytestmark = pytest.mark.tier2


# ---------------------------------------------------------------------------
# F01: API HTTP Compression, Direct JSON & Content Headers (6 boundary tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
@pytest.mark.baseline_smoke
def test_t2_f01_small_health_response_not_gzipped_below_threshold(
    api_client: TestClient,
) -> None:
    """Small JSON responses (< 1024 B) like GET /health are NOT gzip-compressed."""
    resp = api_client.get("/health", headers={"Accept-Encoding": "gzip, deflate"})
    assert resp.status_code == 200
    assert len(resp.content) < 1024, f"Expected /health < 1024 B, got {len(resp.content)}"
    encoding = resp.headers.get("content-encoding", "").lower()
    assert "gzip" not in encoding, f"Small payload must not be forced-gzipped: {encoding!r}"
    assert resp.json()["status"] == "ok"
    assert_owasp_headers(resp.headers, expect_api_csp=True)


@pytest.mark.feature_f01
@pytest.mark.baseline_smoke
def test_t2_f01_identity_accept_encoding_uncompressed_matches_gzip(
    api_client: TestClient,
) -> None:
    """Explicit Accept-Encoding: identity returns uncompressed JSON identical to gzip response."""
    resp_id = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers={"Accept-Encoding": "identity"},
    )
    assert resp_id.status_code == 200
    enc_id = resp_id.headers.get("content-encoding", "").strip().lower()
    assert enc_id in ("", "identity"), f"Unexpected Content-Encoding for identity: {enc_id!r}"
    assert "application/json" in resp_id.headers.get("content-type", "").lower()

    resp_gz = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers={"Accept-Encoding": "gzip"},
    )
    assert resp_gz.status_code == 200

    body_id = resp_id.json()
    body_gz = resp_gz.json()
    # Compare deterministic core payloads (normalize live UTC second stamp in title blocks)
    iso_ts_re = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
    assert body_id["tenant_id"] == body_gz["tenant_id"]
    assert body_id["floors"] == body_gz["floors"]
    assert iso_ts_re.sub("<TS>", body_id["floorplan_svg"]) == iso_ts_re.sub(
        "<TS>", body_gz["floorplan_svg"]
    )
    assert iso_ts_re.sub("<TS>", body_id["sld_svg"]) == iso_ts_re.sub(
        "<TS>", body_gz["sld_svg"]
    )
    assert body_id["result"]["design"]["circuits"] == body_gz["result"]["design"]["circuits"]
    assert (
        body_id["result"]["spatial"]["total_conduit_m"]
        == body_gz["result"]["spatial"]["total_conduit_m"]
    )


@pytest.mark.feature_f01
@pytest.mark.baseline_smoke
def test_t2_f01_extra_unknown_json_fields_rejected_422(
    api_client: TestClient,
    apartment_3bed_model: BuildingModel,
) -> None:
    """ConfigDict(extra='forbid') rejects unknown JSON fields with HTTP 422."""
    # Unknown top-level field on SolveBuildingRequest
    resp_req = api_client.post(
        "/v1/solve/building/preview",
        json={
            "building": apartment_3bed_model.model_dump(mode="json"),
            "unexpected_top_field": "forbid-me",
        },
    )
    assert resp_req.status_code == 422, f"Expected 422, got {resp_req.status_code}: {resp_req.text}"
    assert_owasp_headers(resp_req.headers, expect_api_csp=True)

    # Unknown field inside DesignOverrides on benchmark route
    resp_ovr = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        json={"ambient_temp_c": 35, "bogus_override_key": 123},
    )
    assert resp_ovr.status_code == 422, f"Expected 422, got {resp_ovr.status_code}: {resp_ovr.text}"
    assert_owasp_headers(resp_ovr.headers, expect_api_csp=True)

    # Unknown nested field inside SolveBuildingRequest.overrides
    resp_nested = api_client.post(
        "/v1/solve/building",
        json={
            "building": apartment_3bed_model.model_dump(mode="json"),
            "overrides": {"not_a_real_field": True},
        },
    )
    assert resp_nested.status_code == 422


@pytest.mark.feature_f01
@pytest.mark.baseline_smoke
def test_t2_f01_unsafe_or_overlong_request_id_replaced_with_uuid(
    api_client: TestClient,
) -> None:
    """Unsafe characters, traversal sequences, or >64-char X-Request-ID are replaced by UUIDv4."""
    bad_ids = [
        "bad id with spaces",
        "../etc/passwd",
        "req;injected=1",
        "req<script>alert(1)</script>",
        "a" * 65,
        "z" * 128,
    ]
    for bad in bad_ids:
        resp = api_client.get("/health", headers={"X-Request-ID": bad})
        assert resp.status_code == 200
        echoed = resp.headers.get("x-request-id", "")
        assert echoed != bad, f"Unsafe X-Request-ID was echoed verbatim: {bad!r}"
        assert len(echoed) <= 64
        parsed = uuid.UUID(echoed)
        assert parsed.version == 4, f"Expected fallback UUIDv4, got v{parsed.version}: {echoed!r}"

    # Boundary: exactly 64 safe characters IS accepted and echoed back
    safe_64 = "req-" + "A" * 60
    assert len(safe_64) == 64
    resp_ok = api_client.get("/health", headers={"X-Request-ID": safe_64})
    assert resp_ok.status_code == 200
    assert resp_ok.headers.get("x-request-id") == safe_64


@pytest.mark.feature_f01
@pytest.mark.baseline_smoke
def test_t2_f01_error_responses_preserve_owasp_headers_and_api_csp(
    strict_auth_env: dict[str, Any],
) -> None:
    """Early middleware 401 plus route 404 and 422 responses preserve OWASP headers & _API_CSP."""
    client: TestClient = strict_auth_env["client"]
    https_hdr = {"X-Forwarded-Proto": "https"}

    # 1. Early middleware 401 (unauthenticated request to protected route)
    r401 = client.get("/v1/standards", headers=https_hdr)
    assert r401.status_code == 401
    assert_owasp_headers(r401.headers, expect_https=True, expect_api_csp=True)

    # Register authenticated owner for route-level 404 and 422
    tenant = strict_auth_env["register_tenant"](
        "Header Guard Firm", "hdr-guard@example.com", "StrongPass!2026"
    )
    auth_https = {**tenant["headers"], **https_hdr}

    # 2. Route 404 (missing project)
    r404 = client.get("/v1/projects/nonexistent-project-id", headers=auth_https)
    assert r404.status_code == 404
    assert_owasp_headers(r404.headers, expect_https=True, expect_api_csp=True)
    assert "x-process-time-ms" in {k.lower() for k in r404.headers}

    # 3. Route 422 (unknown benchmark template)
    r422 = client.post("/v1/solve/benchmark/not_a_template", headers=auth_https)
    assert r422.status_code == 422
    assert_owasp_headers(r422.headers, expect_https=True, expect_api_csp=True)
    assert "x-process-time-ms" in {k.lower() for k in r422.headers}


@pytest.mark.feature_f01
def test_t2_f01_standards_mismatched_etag_returns_200_with_fresh_etag(
    api_client: TestClient,
) -> None:
    """GET /v1/standards with stale/mismatched If-None-Match returns 200 with fresh ETag (M4)."""
    first = api_client.get("/v1/standards")
    assert first.status_code == 200
    real_etag = first.headers.get("etag", "").strip()
    assert real_etag, "Expected non-empty ETag header on GET /v1/standards"

    stale = api_client.get(
        "/v1/standards",
        headers={"If-None-Match": '"stale-etag-that-never-matches-000"'},
    )
    assert stale.status_code == 200, (
        f"Stale If-None-Match must return 200 (not 304), got {stale.status_code}"
    )
    assert stale.headers.get("etag", "").strip() == real_etag
    assert stale.json()["pipeline_version"] == first.json()["pipeline_version"]
    assert_owasp_headers(stale.headers, expect_api_csp=True)


# ---------------------------------------------------------------------------
# F02: Preview Streaming (?sheets=active) & Lazy Sheet Fetch Bounds (7 tests)
# ---------------------------------------------------------------------------


def _issue_active_preview(
    client: TestClient,
    *,
    template: str = "apartment_3bed",
    headers: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    resp = client.post(
        f"/v1/solve/benchmark/{template}",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers or {},
    )
    assert resp.status_code == 200, f"Active preview failed ({resp.status_code}): {resp.text}"
    body: dict[str, Any] = resp.json()
    token = body.get("preview_token", "")
    assert isinstance(token, str) and len(token) >= 8, (
        f"Expected non-empty preview_token on ?sheets=active response, got {token!r}"
    )
    return token, body


@pytest.mark.feature_f02
def test_t2_f02_invalid_sheets_query_param_rejected_422(
    api_client: TestClient,
) -> None:
    """Invalid sheets=invalid query parameter on preview endpoints is rejected with 422 (M4)."""
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "invalid"},
    )
    assert resp.status_code == 422, (
        f"Expected HTTP 422 for sheets=invalid, got {resp.status_code}"
    )
    assert_owasp_headers(resp.headers, expect_api_csp=True)


@pytest.mark.feature_f02
def test_t2_f02_cross_tenant_lazy_sheet_fetch_returns_404(
    strict_auth_env: dict[str, Any],
) -> None:
    """Cross-tenant GET /v1/preview/{token}/sheets/lighting MUST return HTTP 404 (M4)."""
    client: TestClient = strict_auth_env["client"]
    alpha = strict_auth_env["register_tenant"](
        "Alpha Preview Firm", "alpha-prev@example.com", "AlphaPass!2026"
    )
    beta = strict_auth_env["register_tenant"](
        "Beta Preview Firm", "beta-prev@example.com", "BetaPass!2026"
    )

    token, _ = _issue_active_preview(client, headers=alpha["headers"])

    # Owner succeeds
    owner_resp = client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers=alpha["headers"],
    )
    assert owner_resp.status_code == 200, (
        f"Owner sheet fetch failed ({owner_resp.status_code}): {owner_resp.text}"
    )
    assert "image/svg+xml" in owner_resp.headers.get("content-type", "").lower()
    assert_svg_well_formed(owner_resp.text)

    # Other tenant gets strict 404 (never 200 or 403 leaking token existence)
    cross_resp = client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers=beta["headers"],
    )
    assert cross_resp.status_code == 404, (
        f"Cross-tenant lazy sheet must return 404, got {cross_resp.status_code}"
    )
    assert_owasp_headers(cross_resp.headers, expect_api_csp=True)


@pytest.mark.feature_f02
def test_t2_f02_unknown_forged_preview_token_returns_404(
    api_client: TestClient,
) -> None:
    """Forged/unknown preview_token returns 404 while a real token on the same route works (M4)."""
    real_token, _ = _issue_active_preview(api_client)
    ok_resp = api_client.get(f"/v1/preview/{real_token}/sheets/lighting")
    assert ok_resp.status_code == 200

    def _flip_char(ch: str) -> str:
        if ch in "0123456789":
            return "1" if ch == "0" else "0"
        if ch.islower():
            return "a" if ch != "a" else "b"
        if ch.isupper():
            return "A" if ch != "A" else "B"
        return ch

    if len(real_token) >= 10:
        same_len_forged = (
            real_token[:-9]
            + "".join(_flip_char(c) for c in real_token[-9:-1])
            + real_token[-1]
        )
    else:
        same_len_forged = "".join(_flip_char(c) for c in real_token)
    if same_len_forged == real_token:
        same_len_forged = "".join(_flip_char(c) for c in real_token)
    assert len(same_len_forged) == len(real_token) and same_len_forged != real_token

    same_len_resp = api_client.get(f"/v1/preview/{same_len_forged}/sheets/lighting")
    assert same_len_resp.status_code == 404, (
        f"Expected 404 for same-length unknown token, got {same_len_resp.status_code}"
    )
    assert_owasp_headers(same_len_resp.headers, expect_api_csp=True)

    for forged in ("0" * 32, "forged-token-does-not-exist", "f" * 64):
        if forged == real_token:
            continue
        resp = api_client.get(f"/v1/preview/{forged}/sheets/lighting")
        assert resp.status_code in (400, 404), (
            f"Unexpected status {resp.status_code} for forged token {forged!r}"
        )
        assert_owasp_headers(resp.headers, expect_api_csp=True)


@pytest.mark.feature_f02
def test_t2_f02_unknown_and_traversal_sheet_id_rejected(
    api_client: TestClient,
) -> None:
    """Unknown sheet_id and path-traversal sheet_id are rejected with 400 or 404 (M4)."""
    token, _ = _issue_active_preview(api_client)
    assert api_client.get(f"/v1/preview/{token}/sheets/lighting").status_code == 200

    for bad_sheet in (
        "nonexistent_sheet",
        "..%2F..%2Fetc%2Fpasswd",
        "../etc/passwd",
        "lighting.svg",
    ):
        resp = api_client.get(f"/v1/preview/{token}/sheets/{bad_sheet}")
        assert resp.status_code in (400, 404), (
            f"Bad sheet_id {bad_sheet!r} returned {resp.status_code}, expected 400/404"
        )
        assert "root:" not in resp.text
        assert_owasp_headers(resp.headers, expect_api_csp=True)


@pytest.mark.feature_f02
def test_t2_f02_nonexistent_floor_lazy_sheet_returns_404(
    api_client: TestClient,
) -> None:
    """Requesting a non-existent floor (?floor=99F) on a valid preview token returns 404 (M4)."""
    token, _ = _issue_active_preview(api_client, template="villa_2storey")
    valid_gf = api_client.get(
        f"/v1/preview/{token}/sheets/combined",
        params={"floor": "GF"},
    )
    assert valid_gf.status_code == 200

    missing = api_client.get(
        f"/v1/preview/{token}/sheets/combined",
        params={"floor": "99F"},
    )
    assert missing.status_code == 404, (
        f"Expected 404 for floor=99F, got {missing.status_code}: {missing.text[:200]}"
    )
    assert_owasp_headers(missing.headers, expect_api_csp=True)


@pytest.mark.feature_f02
@pytest.mark.baseline_smoke
def test_t2_f02_single_floor_apartment_has_empty_floor_sheets(
    api_client: TestClient,
) -> None:
    """Single-floor apartment_3bed returns floor_sheets == {} and floors == ['GF'] by default."""
    resp = api_client.post("/v1/solve/benchmark/apartment_3bed")
    assert resp.status_code == 200
    body = resp.json()
    assert body["floors"] == ["GF"]
    assert body["floor_sheets"] == {}
    assert_svg_well_formed(body["floorplan_svg"])
    assert_svg_well_formed(body["lighting_svg"])
    assert_svg_well_formed(body["power_svg"])
    assert_svg_well_formed(body["elv_svg"])
    assert_svg_well_formed(body["sld_svg"])


@pytest.mark.feature_f02
def test_t2_f02_lazy_sheet_mismatched_if_none_match_returns_200_full_svg(
    api_client: TestClient,
) -> None:
    """GET /v1/preview/{token}/sheets/lighting with wrong If-None-Match returns 200 + ETag (M4)."""
    token, _ = _issue_active_preview(api_client)
    first = api_client.get(f"/v1/preview/{token}/sheets/lighting")
    assert first.status_code == 200
    real_etag = first.headers.get("etag", "").strip()
    assert real_etag, "Expected ETag header on lazy sheet SVG response"

    mismatched = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers={"If-None-Match": '"wrong"'},
    )
    assert mismatched.status_code == 200, (
        f"Expected 200 on mismatched If-None-Match, got {mismatched.status_code}"
    )
    assert mismatched.headers.get("etag", "").strip() == real_etag
    assert "image/svg+xml" in mismatched.headers.get("content-type", "").lower()
    assert_svg_well_formed(mismatched.text)
    assert mismatched.text == first.text
