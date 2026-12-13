"""Shared pytest configuration and isolated fixtures for `tests/e2e_hybrid/`."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.api.staged_uploads import LocalStagedUploadStore
from cyelec.models.building import BenchmarkTemplate, BuildingModel
from cyelec.models.spatial import Phase2DesignResult
from cyelec.pipeline import run_phase2_pipeline
from cyelec.saas.store import WorkspaceStore
from cyelec.synth.benchmarks import generate_benchmark_dxf

_FIXED_JWT_SECRET = "e2e-hybrid-deterministic-jwt-secret-key-2026-cyelec"
_FIXED_ADMIN_KEY = "e2e-hybrid-admin-key-2026-cyelec"

_FEATURE_DESCRIPTIONS: dict[str, str] = {
    "feature_f01": "F01: API HTTP compression, direct JSON & content headers",
    "feature_f02": "F02: Preview streaming (?sheets=active) & lazy sheet fetch",
    "feature_f03": "F03: Staged uploads (single & multi-floor upload_ids_json)",
    "feature_f04": "F04: Electrical solve, routing, 3-phase balancing & ring Kirchhoff",
    "feature_f05": "F05: Incremental session re-solve & DesignOverrides S0-S6 parity",
    "feature_f06": "F06: CAD/BIM/vector PDF/raster OCR ingest & messy DXF resilience",
    "feature_f07": "F07: Spatial placement, wet zones, decollision & 2D photometrics",
    "feature_f08": "F08: SVG drawing sheets, full colour, zero overlap & zero stamp",
    "feature_f09": "F09: Vector PDF, fillable AcroForm, submission pack & XLSX exports",
    "feature_f10": "F10: IFC4 BIM & 4-discipline R2018 DXF layout exports",
    "feature_f11": "F11: Security, multi-tenant SaaS stores, CSP & EAC 2026 invariants",
    "feature_f12": "F12: Hybrid Rust cyelec_core PyO3 & frontend SPA / WASM contracts",
}


_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def pytest_configure(config: pytest.Config) -> None:
    """Register opaque-box E2E markers dynamically without editing pyproject.toml."""
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)
    config.addinivalue_line("markers", "tier1: Tier 1 fast happy-path feature tests")
    config.addinivalue_line("markers", "tier2: Tier 2 boundary, negative & error-guard tests")
    config.addinivalue_line("markers", "tier3: Tier 3 cross-feature pairwise integration tests")
    config.addinivalue_line("markers", "tier4: Tier 4 end-user application scenario workflows")
    config.addinivalue_line(
        "markers",
        "baseline_smoke: Fast subset covering contracts already implemented on baseline d79ea90",
    )
    for marker_name, description in _FEATURE_DESCRIPTIONS.items():
        config.addinivalue_line("markers", f"{marker_name}: {description}")


@pytest.fixture
def isolated_stores(tmp_path: Path) -> Iterator[tuple[WorkspaceStore, LocalStagedUploadStore]]:
    """Provide isolated per-test SQLite WorkspaceStore and LocalStagedUploadStore."""
    store = WorkspaceStore(db_path=tmp_path / "saas.db")
    upload_store = LocalStagedUploadStore(base_dir=tmp_path / "stage")
    try:
        yield store, upload_store
    finally:
        store.close()


@pytest.fixture
def api_client(
    isolated_stores: tuple[WorkspaceStore, LocalStagedUploadStore],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """Provide a FastAPI TestClient wired to isolated stores with permissive demo defaults."""
    store, upload_store = isolated_stores
    monkeypatch.setenv("CYELEC_AUTH_REQUIRED", "0")
    monkeypatch.setenv("CYELEC_API_KEY", "")
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    monkeypatch.setenv("CYELEC_RATE_LIMIT_RPM", "0")
    monkeypatch.setenv("CYELEC_DEMO_LOCK_TENANT_MUTATIONS", "0")
    monkeypatch.delenv("CYELEC_GCS_BUCKET", raising=False)
    monkeypatch.delenv("CYELEC_DISABLE_OPENAPI", raising=False)

    app = create_app(store=store, upload_store=upload_store)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def strict_auth_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[dict[str, Any]]:
    """Provide an isolated strict-auth TestClient plus tenant registration & API-key helpers."""
    monkeypatch.setenv("CYELEC_AUTH_REQUIRED", "1")
    monkeypatch.setenv("CYELEC_JWT_SECRET", _FIXED_JWT_SECRET)
    monkeypatch.setenv("CYELEC_ADMIN_KEY", _FIXED_ADMIN_KEY)
    monkeypatch.setenv("CYELEC_API_KEY", "")
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "0")
    monkeypatch.setenv("CYELEC_RATE_LIMIT_RPM", "0")
    monkeypatch.setenv("CYELEC_DEMO_LOCK_TENANT_MUTATIONS", "0")
    monkeypatch.setenv("CYELEC_DISABLE_SELF_REGISTER", "0")
    monkeypatch.setenv("CYELEC_PILOT_INVITE_CODE", "")
    monkeypatch.delenv("CYELEC_GCS_BUCKET", raising=False)

    store = WorkspaceStore(db_path=tmp_path / "strict_saas.db")
    upload_store = LocalStagedUploadStore(base_dir=tmp_path / "strict_stage")
    admin_headers = {"X-Admin-Key": _FIXED_ADMIN_KEY}

    app = create_app(store=store, upload_store=upload_store)
    try:
        with TestClient(app) as client:

            def register_tenant(
                firm: str,
                email: str,
                password: str,
                plan: str = "enterprise",
            ) -> dict[str, Any]:
                resp = client.post(
                    "/v1/auth/register",
                    json={
                        "firm_name": firm,
                        "email": email,
                        "password": password,
                        "display_name": f"{firm} Owner",
                    },
                )
                assert resp.status_code == 201, f"Register failed ({resp.status_code}): {resp.text}"
                body = resp.json()
                tenant_id: str = body["tenant"]["tenant_id"]
                if plan != "free":
                    up = client.put(
                        f"/v1/admin/tenants/{tenant_id}/plan",
                        headers=admin_headers,
                        json={"plan_id": plan, "subscription_status": "active"},
                    )
                    assert up.status_code == 200, f"Plan upgrade failed: {up.text}"
                    body["tenant"] = up.json()
                token: str = body["access_token"]
                return {
                    "tenant_id": tenant_id,
                    "access_token": token,
                    "headers": {"Authorization": f"Bearer {token}"},
                    "user": body["user"],
                    "tenant": body["tenant"],
                    "quota": body["quota"],
                }

            def issue_api_key(tenant_id: str) -> str:
                resp = client.post(
                    f"/v1/admin/tenants/{tenant_id}/api-key",
                    headers=admin_headers,
                )
                assert resp.status_code == 200, f"API key issue failed: {resp.text}"
                api_key: str = resp.json()["api_key"]
                return api_key

            yield {
                "client": client,
                "store": store,
                "upload_store": upload_store,
                "admin_headers": admin_headers,
                "register_tenant": register_tenant,
                "issue_api_key": issue_api_key,
            }
    finally:
        store.close()


@pytest.fixture
def apartment_3bed_model() -> BuildingModel:
    """Return a fresh in-memory 3-bedroom Cyprus apartment BuildingModel."""
    return generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=None)


@pytest.fixture
def villa_2storey_model() -> BuildingModel:
    """Return a fresh in-memory 2-storey Cyprus villa BuildingModel."""
    return generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, out_dxf=None)


@pytest.fixture(scope="module")
def solved_apartment_3bed() -> Phase2DesignResult:
    """Read-only module-scoped Phase 2 result for apartment_3bed.

    Tests MUST treat this object as strictly immutable.
    """
    model = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=None)
    return run_phase2_pipeline(model)


@pytest.fixture(scope="module")
def solved_villa_2storey() -> Phase2DesignResult:
    """Read-only module-scoped Phase 2 result for villa_2storey.

    Tests MUST treat this object as strictly immutable.
    """
    model = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, out_dxf=None)
    return run_phase2_pipeline(model)
