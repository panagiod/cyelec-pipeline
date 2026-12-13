"""Tier 2 boundary & negative tests for F11 (security/RBAC/SaaS) & F12 (Rust cyelec_core & SPA)."""

from __future__ import annotations

import importlib
import math
import re
import subprocess
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    SPA_DIR,
    angular_diff_deg,
    assert_owasp_headers,
    load_spa_manifest_bundle,
    make_fake_firestore_and_blob,
)

from cyelec.models.electrical import DesignOverrides
from cyelec.models.spatial import Phase2DesignResult
from cyelec.saas.auth import Role, create_access_token
from cyelec.saas.firestore_store import FirestoreWorkspaceStore
from cyelec.saas.store import WorkspaceStore

pytestmark = pytest.mark.tier2

_HTTP_URL_RE = re.compile(r"https?://[^\s'\"()]+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# F11: Security, RBAC, Multi-Tenant Isolation & Store Bounds (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_unauthenticated_protected_routes_return_401(
    strict_auth_env: dict[str, Any],
) -> None:
    """Under CYELEC_AUTH_REQUIRED=1, protected /v1/* endpoints reject unauthenticated calls."""
    client: TestClient = strict_auth_env["client"]
    cases: list[tuple[str, str]] = [
        ("GET", "/v1/standards"),
        ("GET", "/v1/knowledge/references"),
        ("GET", "/v1/projects"),
        ("POST", "/v1/solve/benchmark/apartment_3bed"),
    ]
    for method, path in cases:
        resp = client.request(method, path)
        assert resp.status_code == 401, (
            f"{method} {path} returned {resp.status_code}, expected 401 without credentials"
        )
        assert_owasp_headers(resp.headers, expect_api_csp=True)

    # Bogus Bearer token & bogus API key also yield 401
    r_bad_jwt = client.get(
        "/v1/standards",
        headers={"Authorization": "Bearer not.a.valid.jwt"},
    )
    assert r_bad_jwt.status_code == 401
    r_bad_key = client.get(
        "/v1/standards",
        headers={"X-API-Key": "cyelec_live_deadbeef_wrongsecret"},
    )
    assert r_bad_key.status_code == 401


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_rbac_viewer_blocked_403_and_non_owner_blocked_on_api_key(
    strict_auth_env: dict[str, Any],
) -> None:
    """VIEWER JWT blocked (403) on mutating POST /v1/projects; ENGINEER blocked on api-key issue."""
    client: TestClient = strict_auth_env["client"]
    store: WorkspaceStore = strict_auth_env["store"]

    owner = strict_auth_env["register_tenant"](
        "RBAC Firm", "rbac-owner@example.com", "OwnerPass!2026", plan="enterprise"
    )
    tid = owner["tenant_id"]

    viewer = store.create_user(
        tid, "rbac-viewer@example.com", "Firm Viewer", role=Role.VIEWER, password="ViewerPass!2026"
    )
    viewer_jwt = create_access_token(
        user_id=viewer.user_id, tenant_id=tid, email=viewer.email, role=Role.VIEWER
    )
    viewer_hdr = {"Authorization": f"Bearer {viewer_jwt}"}

    # VIEWER allowed on read-only GET /v1/projects
    r_read = client.get("/v1/projects", headers=viewer_hdr)
    assert r_read.status_code == 200

    # VIEWER blocked on mutating POST /v1/projects
    r_write = client.post("/v1/projects", headers=viewer_hdr, json={"name": "Viewer Attempt"})
    assert r_write.status_code == 403
    assert_owasp_headers(r_write.headers, expect_api_csp=True)

    # ENGINEER (non-OWNER) allowed to create project, blocked on OWNER-only API key issuance
    eng = store.create_user(
        tid, "rbac-eng@example.com", "Firm Engineer", role=Role.ENGINEER, password="EngPass!2026"
    )
    eng_jwt = create_access_token(
        user_id=eng.user_id, tenant_id=tid, email=eng.email, role=Role.ENGINEER
    )
    eng_hdr = {"Authorization": f"Bearer {eng_jwt}"}

    r_eng_proj = client.post("/v1/projects", headers=eng_hdr, json={"name": "Eng Project"})
    assert r_eng_proj.status_code == 201
    r_eng_key = client.post("/v1/tenants/me/api-key", headers=eng_hdr)
    assert r_eng_key.status_code == 403
    assert_owasp_headers(r_eng_key.headers, expect_api_csp=True)

    # VIEWER also blocked on API key issuance
    assert client.post("/v1/tenants/me/api-key", headers=viewer_hdr).status_code == 403

    # OWNER succeeds on API key issuance
    r_owner_key = client.post("/v1/tenants/me/api-key", headers=owner["headers"])
    assert r_owner_key.status_code == 200
    assert r_owner_key.json()["api_key"].startswith("cyelec_live_")


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_invalid_tenant_id_400_and_api_key_ignores_spoofed_header(
    strict_auth_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed X-Tenant-ID rejected with 400; per-tenant X-API-Key ignores spoofed header."""
    client: TestClient = strict_auth_env["client"]

    # 1. Under demo mode (no auth required), malformed X-Tenant-ID returns 400
    monkeypatch.setenv("CYELEC_AUTH_REQUIRED", "0")
    for bad_tid in ("../admin", "tenant with space", "bad/slash", "t" * 65, "a..b"):
        resp = client.get("/v1/projects", headers={"X-Tenant-ID": bad_tid})
        assert resp.status_code == 400, (
            f"Expected 400 for X-Tenant-ID={bad_tid!r}, got {resp.status_code}"
        )
        assert_owasp_headers(resp.headers, expect_api_csp=True)

    # 2. Under strict auth, valid per-tenant API key binds to alpha & ignores spoofed X-Tenant-ID
    monkeypatch.setenv("CYELEC_AUTH_REQUIRED", "1")
    alpha = strict_auth_env["register_tenant"](
        "Pin Alpha", "pin-alpha@example.com", "AlphaPass!2026"
    )
    beta = strict_auth_env["register_tenant"](
        "Pin Beta", "pin-beta@example.com", "BetaPass!2026"
    )
    alpha_key = strict_auth_env["issue_api_key"](alpha["tenant_id"])

    me_resp = client.get(
        "/v1/tenants/me",
        headers={"X-API-Key": alpha_key, "X-Tenant-ID": beta["tenant_id"]},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["tenant_id"] == alpha["tenant_id"]


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_cross_tenant_project_revision_preview_bundle_diff_return_404(
    strict_auth_env: dict[str, Any],
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """Cross-tenant GET/DELETE on project, revision, preview, bundle & diff ALL return 404."""
    client: TestClient = strict_auth_env["client"]
    store: WorkspaceStore = strict_auth_env["store"]

    alpha = strict_auth_env["register_tenant"](
        "Iso Alpha", "iso-alpha@example.com", "AlphaPass!2026"
    )
    beta = strict_auth_env["register_tenant"](
        "Iso Beta", "iso-beta@example.com", "BetaPass!2026"
    )

    proj = store.create_project(alpha["tenant_id"], "Alpha Secret Villa")
    store.save_revision(alpha["tenant_id"], proj.project_id, solved_apartment_3bed, notes="v1")
    store.save_revision(alpha["tenant_id"], proj.project_id, solved_apartment_3bed, notes="v2")
    pid = proj.project_id

    # Owner can view project & diff
    assert client.get(f"/v1/projects/{pid}", headers=alpha["headers"]).status_code == 200
    assert client.get(f"/v1/projects/{pid}/diff/1/2", headers=alpha["headers"]).status_code == 200

    # Beta gets strict 404 on every single resource endpoint
    cross_calls: list[tuple[str, str]] = [
        ("GET", f"/v1/projects/{pid}"),
        ("DELETE", f"/v1/projects/{pid}"),
        ("GET", f"/v1/projects/{pid}/revisions"),
        ("GET", f"/v1/projects/{pid}/revisions/1"),
        ("GET", f"/v1/projects/{pid}/revisions/1/preview"),
        ("GET", f"/v1/projects/{pid}/revisions/1/bundle"),
        ("GET", f"/v1/projects/{pid}/diff/1/2"),
    ]
    for method, path in cross_calls:
        resp = client.request(method, path, headers=beta["headers"])
        assert resp.status_code == 404, (
            f"Cross-tenant {method} {path} returned {resp.status_code}, expected 404"
        )
        assert_owasp_headers(resp.headers, expect_api_csp=True)

    # Confirm Alpha's project was NOT deleted by Beta's DELETE attempt
    assert client.get(f"/v1/projects/{pid}", headers=alpha["headers"]).status_code == 200


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_free_tier_quota_enforcement_returns_429_with_headers(
    strict_auth_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exceeding monthly_quota_override=1 with CYELEC_ENFORCE_QUOTAS=1 returns 429 + headers."""
    client: TestClient = strict_auth_env["client"]
    admin_hdr = strict_auth_env["admin_headers"]

    tenant = strict_auth_env["register_tenant"](
        "Quota Firm", "quota-free@example.com", "QuotaPass!2026", plan="free"
    )
    tid = tenant["tenant_id"]
    up = client.put(
        f"/v1/admin/tenants/{tid}/plan",
        headers=admin_hdr,
        json={"plan_id": "free", "subscription_status": "active", "monthly_quota_override": 1},
    )
    assert up.status_code == 200

    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "1")

    # 1st solve succeeds and consumes the 1/1 quota
    first = client.post("/v1/solve/benchmark/apartment_3bed", headers=tenant["headers"])
    assert first.status_code == 200
    assert first.headers.get("x-quota-limit") == "1"
    assert first.headers.get("x-quota-remaining") == "0"

    # 2nd solve rejected with 429 + quota headers + OWASP headers
    second = client.post("/v1/solve/benchmark/apartment_3bed", headers=tenant["headers"])
    assert second.status_code == 429, f"Expected 429 on quota exceeded, got {second.status_code}"
    assert second.headers.get("x-quota-limit") == "1"
    assert second.headers.get("x-quota-remaining") == "0"
    assert_owasp_headers(second.headers, expect_api_csp=True)


@pytest.mark.feature_f11
@pytest.mark.baseline_smoke
def test_t2_f11_app_assets_traversal_and_missing_wasm_return_404(
    api_client: TestClient,
) -> None:
    """Path traversal under /app-assets/ and missing .wasm files return 404 without leaking."""
    # Confirm an existing asset works first (proves route is active)
    bundle = load_spa_manifest_bundle(api_client, "/")
    assert len(bundle["js_chunks"]) >= 1

    for bad_path in (
        "/app-assets/../../etc/passwd",
        "/app-assets/..%2F..%2Fetc%2Fpasswd",
        "/app-assets/nested/../../../etc/passwd",
        "/app-assets/nonexistent_module_98765.wasm",
    ):
        resp = api_client.get(bad_path)
        assert resp.status_code == 404, f"Expected 404 for {bad_path!r}, got {resp.status_code}"
        assert "root:" not in resp.text
        assert_owasp_headers(resp.headers, expect_api_csp=True)


@pytest.mark.feature_f11
def test_t2_f11_get_latest_revision_overrides_empty_and_cross_tenant_none(
    tmp_path: Path,
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """get_latest_revision_overrides returns None for empty/missing/cross-tenant projects (M4)."""
    # 1. SQLite WorkspaceStore
    sq = WorkspaceStore(db_path=tmp_path / "ovr_bounds.db")
    try:
        assert callable(getattr(sq, "get_latest_revision_overrides", None)), (
            "WorkspaceStore missing get_latest_revision_overrides()"
        )
        empty_proj = sq.create_project("tenant-a", "Zero Revisions")
        assert sq.get_latest_revision_overrides("tenant-a", empty_proj.project_id) is None
        assert sq.get_latest_revision_overrides("tenant-a", "missing-proj-id") is None

        pop_proj = sq.create_project("tenant-a", "Has Override")
        ovr = DesignOverrides(ambient_temp_c=45, notes="alpha-only")
        sq.save_revision("tenant-a", pop_proj.project_id, solved_apartment_3bed, overrides=ovr)
        assert sq.get_latest_revision_overrides("tenant-b", pop_proj.project_id) is None
        fetched = sq.get_latest_revision_overrides("tenant-a", pop_proj.project_id)
        assert fetched is not None and fetched.ambient_temp_c == 45
    finally:
        sq.close()

    # 2. Offline DI FirestoreWorkspaceStore (0 GCS blob reads!)
    fake_db, fake_blobs = make_fake_firestore_and_blob()
    fs = FirestoreWorkspaceStore(firestore_client=fake_db, blob_store=fake_blobs)
    try:
        assert callable(getattr(fs, "get_latest_revision_overrides", None)), (
            "FirestoreWorkspaceStore missing get_latest_revision_overrides()"
        )
        fs_empty = fs.create_project("tenant-a", "FS Zero Revisions")
        fs_pop = fs.create_project("tenant-a", "FS Populated")
        ovr_fs = DesignOverrides(ambient_temp_c=42, notes="fs-alpha")
        fs.save_revision("tenant-a", fs_pop.project_id, solved_apartment_3bed, overrides=ovr_fs)

        reads_before = fake_blobs.get_calls
        assert fs.get_latest_revision_overrides("tenant-a", fs_empty.project_id) is None
        assert fs.get_latest_revision_overrides("tenant-a", "missing-proj-id") is None
        assert fs.get_latest_revision_overrides("tenant-b", fs_pop.project_id) is None
        got_fs = fs.get_latest_revision_overrides("tenant-a", fs_pop.project_id)
        assert got_fs is not None and got_fs.ambient_temp_c == 42
        assert fake_blobs.get_calls == reads_before, (
            f"Expected 0 GCS blob reads, observed {fake_blobs.get_calls - reads_before}"
        )
    finally:
        fs.close()


# ---------------------------------------------------------------------------
# F12: Hybrid Rust cyelec_core & Frontend SPA / CSS Bounds (7 tests)
# ---------------------------------------------------------------------------


def _import_rust_submod(name: str) -> Any:
    core = importlib.import_module("cyelec_core")
    sub = getattr(core, name, None)
    if sub is None:
        sub = importlib.import_module(f"cyelec_core.{name}")
    return sub


@pytest.mark.feature_f12
def test_t2_f12_rust_balancer_empty_single_and_all_fixed_phases() -> None:
    """cyelec_core.balancer.solve_exact_3phase_bnb handles empty, single & all-fixed inputs (M6)."""
    bal = _import_rust_submod("balancer")
    fn = bal.solve_exact_3phase_bnb

    # 1. Empty input
    res_empty = fn([], [], 0.0)
    assert res_empty is not None
    assign_e, spread_e = res_empty
    assert list(assign_e) == []
    assert float(spread_e) == pytest.approx(0.0, abs=1e-9)

    # 2. Single unpinned circuit -> spread == circuit current
    res_one = fn([12.5], [None], 10.0)
    assert res_one is not None
    assign_1, spread_1 = res_one
    assert len(assign_1) == 1 and assign_1[0] in (0, 1, 2)
    assert float(spread_1) == pytest.approx(12.5, abs=1e-6)

    # 3. All circuits pinned to fixed phases -> exact assignment preserved, spread = 20 - 5 = 15 A
    res_fixed = fn([20.0, 5.0, 11.0], [2, 0, 1], 0.0)
    assert res_fixed is not None
    assign_f, spread_f = res_fixed
    assert list(assign_f) == [2, 0, 1]
    assert float(spread_f) == pytest.approx(15.0, abs=1e-6)


@pytest.mark.feature_f12
def test_t2_f12_rust_geom_orient_edge_inward_bankers_rounding_and_zero_edge() -> None:
    """cyelec_core.geom.orient_edge_inward uses IEEE 754 round_ties_even & safe zero edge (M6)."""
    geom = _import_rust_submod("geom")
    fn = geom.orient_edge_inward

    # Unambiguous IEEE-754 half-tenth midpoints (e.g. 10.25 -> 10.2 even, 10.75 -> 10.8 even)
    for target_deg in (0.0, 90.0, 180.0, 270.0, 45.0, 10.25, 10.75, 12.15, 33.45, 33.55):
        rad = math.radians(target_deg)
        dx = math.cos(rad) * 1000.0
        dy = math.sin(rad) * 1000.0
        # Interior point placed 500 mm to the left of directed edge (inward normal = +90 deg)
        nx_dir, ny_dir = -math.sin(rad), math.cos(rad)
        px, py = dx * 0.5 + nx_dir * 500.0, dy * 0.5 + ny_dir * 500.0
        ang = float(fn(0.0, 0.0, dx, dy, px, py))
        assert math.isfinite(ang)
        assert 0.0 <= ang < 360.0
        # Accept CPython dtoa round(x, 1) or IEEE-754 (x * 10).round_ties_even() / 10;
        # drop +180.0 so an inverted outward-facing tangent/normal is always rejected.
        raw_deg = math.degrees(math.atan2(dy, dx)) % 360.0
        allowed: set[float] = set()
        for off in (0.0, 90.0, -90.0):
            shifted = (raw_deg + off) % 360.0
            allowed.add(round(shifted, 1))
            allowed.add(round(shifted * 10.0) / 10.0)
        assert min(angular_diff_deg(ang, e) for e in allowed) <= 1e-6, (
            f"Rounding mismatch at {target_deg}: got {ang}, allowed {sorted(allowed)}"
        )

    # Zero-length degenerate edge must not panic or return NaN/Inf
    ang_zero = float(fn(500.0, 500.0, 500.0, 500.0, 800.0, 800.0))
    assert math.isfinite(ang_zero)
    assert 0.0 <= ang_zero < 360.0


@pytest.mark.feature_f12
def test_t2_f12_rust_geom_extract_axis_rectangles_edge_counts_and_cap() -> None:
    """cyelec_core.geom.extract_axis_rectangles handles <2, >250 segs & caps at <=60 rects (M6)."""
    geom = _import_rust_submod("geom")
    fn = geom.extract_axis_rectangles

    # < 2 segments -> empty
    assert list(fn([], 45.0)) == []
    assert list(fn([(0.0, 0.0, 1000.0, 0.0)], 45.0)) == []

    # > 250 qualifying horizontal bars (dx = 500 >= 120 mm) + 2 spanning verticals -> empty guard
    many_segs = [(0.0, float(i * 200), 500.0, float(i * 200)) for i in range(252)] + [
        (0.0, 0.0, 0.0, 60_000.0),
        (500.0, 0.0, 500.0, 60_000.0),
    ]
    assert list(fn(many_segs, 45.0)) == []

    # 13 qualifying horizontal bars -> C(13, 2) = 78 > 60 valid rects (h <= 3000) -> cap at 60
    grid_segs = [(0.0, float(k * 250), 1500.0, float(k * 250)) for k in range(13)] + [
        (0.0, 0.0, 0.0, 3000.0),
        (1500.0, 0.0, 1500.0, 3000.0),
    ]
    rects = list(fn(grid_segs, 45.0))
    assert len(rects) == 60, f"Expected cap of 60 rectangles, got {len(rects)}"


@pytest.mark.feature_f12
def test_t2_f12_rust_geom_strip_pergola_rafters_negative_bounds() -> None:
    """strip_interior_pergola_rafters drops nothing for <min_rafters or out-of-range spacing."""
    geom = _import_rust_submod("geom")
    fn = geom.strip_interior_pergola_rafters

    def _vertical_rafters(count: int, spacing_mm: float) -> list[tuple[float, float, float, float]]:
        return [(i * spacing_mm, 0.0, i * spacing_mm, 3000.0) for i in range(count)]

    # Positive control: 6 rafters spaced 500 mm -> drops 4 interior (or returns 2 outer beams)
    pos_in = _vertical_rafters(6, 500.0)
    pos_out = list(fn(pos_in, 4, 300.0, 900.0))
    returns_drop_indices = bool(pos_out) and all(isinstance(item, int) for item in pos_out)
    if returns_drop_indices:
        assert set(pos_out) == {1, 2, 3, 4}
    else:
        assert len(pos_out) == 2

    # Negative bounds: < min_rafters (3), spacing too tight (200 mm), spacing too wide (1200 mm)
    for label, case in (
        ("fewer_than_min", _vertical_rafters(3, 500.0)),
        ("too_tight_200mm", _vertical_rafters(6, 200.0)),
        ("too_wide_1200mm", _vertical_rafters(6, 1200.0)),
    ):
        out = list(fn(case, 4, 300.0, 900.0))
        if returns_drop_indices:
            assert out == [], f"{label}: expected empty drop list, got {out!r}"
        else:
            assert len(out) == len(case), f"{label}: expected all {len(case)} kept, got {len(out)}"


@pytest.mark.feature_f12
def test_t2_f12_rust_dxf_stream_preflight_binary_missing_entities_and_proxy_count(
    tmp_path: Path,
) -> None:
    """preflight_scan_dxf detects binary DXF, missing ENTITIES & exact ACAD_PROXY_ENTITY count."""
    dxf_stream = _import_rust_submod("dxf_stream")
    scan_fn = dxf_stream.preflight_scan_dxf

    # 1. Binary DXF
    bin_path = tmp_path / "bin.dxf"
    bin_path.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00\x00\x01\x02")
    s_bin = scan_fn(str(bin_path))
    assert s_bin["is_binary"] is True

    # 2. ASCII DXF missing ENTITIES section
    no_ent = tmp_path / "no_entities.dxf"
    no_ent.write_text("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1027\n0\nENDSEC\n0\nEOF\n")
    s_no_ent = scan_fn(str(no_ent))
    assert s_no_ent["is_binary"] is False
    assert s_no_ent["has_entities_section"] is False

    # 3. ASCII DXF with 3 ACAD_PROXY_ENTITY records
    proxy_lines = [
        "0", "SECTION", "2", "ENTITIES",
        "0", "ACAD_PROXY_ENTITY", "8", "0",
        "0", "LINE", "8", "A-WALL", "10", "0", "20", "0", "11", "100", "21", "0",
        "0", "ACAD_PROXY_ENTITY", "8", "A-PROXY",
        "0", "ACAD_PROXY_ENTITY", "8", "A-PROXY",
        "0", "ENDSEC", "0", "EOF",
    ]
    proxy_path = tmp_path / "proxies.dxf"
    proxy_path.write_text("\n".join(proxy_lines) + "\n", encoding="utf-8")
    s_proxy = scan_fn(str(proxy_path))
    assert s_proxy["is_binary"] is False
    assert s_proxy["has_entities_section"] is True
    proxy_count = s_proxy.get("proxy_entity_count", s_proxy.get("proxy_count"))
    assert proxy_count == 3, f"Expected 3 proxy entities, got {s_proxy!r}"


@pytest.mark.feature_f12
def test_t2_f12_rust_pdf_rejects_malformed_svg_and_renders_white_background() -> None:
    """cyelec_core.pdf.svg_to_pdf_bytes rejects malformed SVG cleanly & paints white background."""
    pdf_mod = _import_rust_submod("pdf")
    fn = pdf_mod.svg_to_pdf_bytes
    font_dirs = [p for p in ("/usr/share/fonts", "/usr/local/share/fonts") if Path(p).is_dir()]

    # 1. Malformed / empty SVGs raise a clean Python exception (no panic/abort)
    for bad_svg in ("", "   ", "not xml at all", "<svg><rect x='1'"):
        with pytest.raises((ValueError, RuntimeError)):
            fn(bad_svg, 297.0, 210.0, 0.0, 0.0, 0.0, 0.0, False, font_dirs)

    # 2. SVG using style="background:#ffffff" (no explicit bg rect) renders bright white page
    styled_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" '
        'style="background:#ffffff">'
        '<rect x="70" y="30" width="60" height="40" fill="#111111"/>'
        "</svg>"
    )
    raw_pdf = bytes(fn(styled_svg, 210.0, 148.0, 0.0, 0.0, 0.0, 0.0, False, font_dirs))
    assert raw_pdf.startswith(b"%PDF-")

    doc = pdfium.PdfDocument(raw_pdf)
    try:
        assert len(doc) == 1
        img = doc[0].render(scale=1.0).to_pil().convert("RGB")
        corner_px = img.getpixel((2, 2))
        assert min(corner_px) >= 245, f"Expected white background at corner, got RGB={corner_px}"
        cx, cy = img.size[0] // 2, img.size[1] // 2
        center_px = img.getpixel((cx, cy))
        assert max(center_px) <= 60, f"Expected dark rect at center, got RGB={center_px}"
    finally:
        doc.close()


@pytest.mark.feature_f12
def test_t2_f12_spa_css_pruned_reduced_motion_no_external_urls_and_js_syntax(
    api_client: TestClient,
) -> None:
    """Built SPA CSS drops dead .menu-dropdown, has reduced-motion, no http URLs; JS valid (M5)."""
    bundle = load_spa_manifest_bundle(api_client, "/")
    all_css: str = bundle["all_css"]
    js_chunks: dict[str, str] = bundle["js_chunks"]

    # Dead .menu-dropdown class pruned in M5 (P2-F13)
    assert re.search(r"\.menu-dropdown\b", all_css) is None, (
        "Dead '.menu-dropdown' CSS rule must be pruned from built SPA CSS"
    )

    # Motion accessibility media query preserved (P2-F13)
    assert re.search(r"prefers-reduced-motion\s*:\s*reduce", all_css) is not None, (
        "Missing @media (prefers-reduced-motion: reduce) in built SPA CSS"
    )

    # Zero external http(s):// font/image/stylesheet URLs in CSS (ignore XML SVG namespace URI)
    external_urls = [
        url
        for url in _HTTP_URL_RE.findall(all_css)
        if not url.lower().startswith("http://www.w3.org/2000/svg")
    ]
    assert not external_urls, f"External http(s) URL(s) in built SPA CSS: {external_urls[:5]}"

    # Every .js chunk referenced in .vite/manifest.json passes Node ESM syntax check
    assert len(js_chunks) >= 1
    for rel in sorted(js_chunks.keys()):
        disk_path = SPA_DIR / rel.lstrip("/")
        assert disk_path.is_file(), f"Missing manifest JS chunk on disk: {disk_path}"
        proc = subprocess.run(
            ["node", "--input-type=module", "--check"],
            input=disk_path.read_bytes(),
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert proc.returncode == 0, (
            f"Node ESM syntax check failed for {rel}: {proc.stderr.decode('utf-8', 'replace')}"
        )
