"""Offline integration tests for /v1/ingest/agent/* API routes, SSE streaming & capabilities."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from cyelec.api.app import create_app
from cyelec.ingest.agent import (
    CriticAuditResult,
    DailyBudgetExceededError,
    DimCalibrationSpec,
    FloorViewportHint,
    SemanticFixtureSpec,
    SemanticFloorSpec,
    SemanticRoomSpec,
    SheetTriageResult,
    TokenUsageRecord,
    estimate_call_cost_usd,
)
from cyelec.models.building import BuildingType, RoomType


def _sample_plan_png_bytes() -> bytes:
    im = Image.new("RGB", (900, 700), "white")
    dr = ImageDraw.Draw(im)
    dr.rectangle([90, 90, 810, 610], outline=(15, 15, 15), width=10)
    dr.line([(480, 90), (480, 610)], fill=(15, 15, 15), width=8)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class _ApiStubProvider:
    provider_name = "stub_api_vlm"

    def __init__(self, *, raise_budget: bool = False) -> None:
        self.raise_budget = raise_budget
        self._usage: list[TokenUsageRecord] = []

    def triage_sheet(
        self,
        overview_grid_img: Image.Image,
        *,
        page_index: int,
        filename: str,
        text_hints: list[str],
        model_override: str | None = None,
    ) -> SheetTriageResult:
        if self.raise_budget:
            raise DailyBudgetExceededError("Daily budget cap reached.")
        model = model_override or "gemini-2.5-flash"
        self._usage.append(
            TokenUsageRecord(
                stage="triage",
                model=model,
                input_tokens=1000,
                output_tokens=100,
                est_usd=estimate_call_cost_usd(model, 1000, 100),
            )
        )
        return SheetTriageResult(
            is_architectural_floorplan=True,
            building_type=BuildingType.INDEPENDENT_HOUSE,
            rejected_views=[],
            floor_viewports=[FloorViewportHint(floor="GF", page_index=page_index)],
        )

    def extract_floor(
        self,
        cropped_grid_img: Image.Image,
        *,
        viewport: FloorViewportHint,
        text_hints: list[str],
        model_override: str | None = None,
    ) -> SemanticFloorSpec:
        model = model_override or "gemini-2.5-flash"
        self._usage.append(
            TokenUsageRecord(
                stage="extract:GF",
                model=model,
                input_tokens=3000,
                output_tokens=600,
                est_usd=estimate_call_cost_usd(model, 3000, 600),
            )
        )
        return SemanticFloorSpec(
            floor=viewport.floor,
            page_index=viewport.page_index,
            calibrations=[
                DimCalibrationSpec(label="W", meters=8.0, x1=100.0, y1=100.0, x2=900.0, y2=100.0),
            ],
            rooms=[
                SemanticRoomSpec(
                    id="R1",
                    raw_label="LIVING / KITCHEN",
                    room_type=RoomType.KITCHEN_LIVING,
                    poly=[(100.0, 128.0), (533.0, 128.0), (533.0, 871.0), (100.0, 871.0)],
                ),
                SemanticRoomSpec(
                    id="R2",
                    raw_label="BATHROOM",
                    room_type=RoomType.BATHROOM,
                    poly=[(533.0, 128.0), (900.0, 128.0), (900.0, 871.0), (533.0, 871.0)],
                ),
            ],
            fixtures=[
                SemanticFixtureSpec(
                    room_id="R2", fixture_type="shower_tray", box=(720.0, 200.0, 860.0, 380.0)
                )
            ],
        )

    def critique_overlay(
        self,
        original_grid_img: Image.Image,
        overlay_grid_img: Image.Image,
        *,
        floor_spec: SemanticFloorSpec,
        wall_alignment_pct: float,
        scale_residual_pct: float,
        model_override: str | None = None,
    ) -> CriticAuditResult:
        return CriticAuditResult(alignment_pass=True, visual_defects=[], patches=[])

    def drain_usage_records(self) -> list[TokenUsageRecord]:
        out = list(self._usage)
        self._usage.clear()
        return out


def test_agent_disabled_by_default_in_health_and_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CYELEC_AGENT_INGEST", raising=False)
    app = create_app(db_path=tmp_path / "disabled.db")
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["agent_ingest_available"] is False
    assert body["agent_ingest_mode"] == "off"

    r = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("plan.png", _sample_plan_png_bytes(), "image/png")},
    )
    assert r.status_code == 503


def test_agent_reconstruct_stream_patch_and_downstream_solve(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "agent.db", agent_provider=_ApiStubProvider())
    client = TestClient(app)
    png_bytes = _sample_plan_png_bytes()

    # 1. /health and HTML workbench bootstrap report agent capability available
    h = client.get("/health").json()
    assert h["agent_ingest_available"] is True
    html = client.get("/").text
    assert '"agentIngestAvailable":true' in html

    # 2. Unsupported file format returns HTTP 400; malformed page_indices returns 422
    bad_ext = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("notes.docx", b"not a plan", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    bad_pages = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("plan.png", png_bytes, "image/png")},
        data={"page_indices_json": "[-1]"},
    )
    assert bad_pages.status_code == 422

    # 3. Synchronous POST /v1/ingest/agent/reconstruct succeeds with overlays + DXF
    resp = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("cyprus_apt.png", png_bytes, "image/png")},
        data={"project_name": "Nicosia Flat 201"},
        headers={"X-Tenant-ID": "firm_alpha"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["building"]["project_name"] == "Nicosia Flat 201"
    assert len(data["building"]["rooms"]) == 2
    assert len(data["overlays"]) == 1
    assert data["overlays"][0]["overlay_data_url"].startswith("data:image/jpeg;base64,")
    assert data["overlays"][0]["clean_cad_data_url"].startswith("data:image/jpeg;base64,")
    assert "EOF" in data["recreated_dxf_text"]

    # 4. SSE streaming POST /v1/ingest/agent/reconstruct/stream emits progress + complete events
    sse = client.post(
        "/v1/ingest/agent/reconstruct/stream",
        files={"file": ("cyprus_apt.png", png_bytes, "image/png")},
        headers={"X-Tenant-ID": "firm_alpha"},
    )
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers["content-type"]
    raw_sse = sse.text
    assert "event: progress" in raw_sse
    assert "event: complete" in raw_sse
    complete_line = [
        ln.removeprefix("data: ")
        for block in raw_sse.strip().split("\n\n")
        if "event: complete" in block
        for ln in block.splitlines()
        if ln.startswith("data: ")
    ][0]
    streamed_result = json.loads(complete_line)
    assert len(streamed_result["building"]["rooms"]) == 2

    # 5. Deterministic zero-token POST /v1/ingest/agent/patch reclassifies room cleanly
    patch_resp = client.post(
        "/v1/ingest/agent/patch",
        files={"file": ("cyprus_apt.png", png_bytes, "image/png")},
        data={
            "semantic_spec_json": json.dumps(data["semantic_spec"]),
            "patches_json": json.dumps(
                [
                    {
                        "op": "reclassify_room",
                        "floor": "GF",
                        "room_id": "R1",
                        "room_type": "living_room",
                        "raw_label": "OPEN LIVING",
                    }
                ]
            ),
        },
        headers={"X-Tenant-ID": "firm_alpha"},
    )
    assert patch_resp.status_code == 200
    patched = patch_resp.json()
    assert patched["provenance"]["est_cost_usd"] == 0.0
    assert any(r["raw_label"] == "OPEN LIVING" for r in patched["building"]["rooms"])

    # 6. Hand-off into CyElec's deterministic BS 7671 / EAC electrical solver works end-to-end
    solve_resp = client.post(
        "/v1/solve/building/preview",
        json={"building": patched["building"]},
        headers={"X-Tenant-ID": "firm_alpha"},
    )
    assert solve_resp.status_code == 200
    solved = solve_resp.json()
    assert len(solved["result"]["design"]["circuits"]) >= 4
    assert "<svg" in solved["floorplan_svg"]


def test_agent_daily_budget_exceeded_returns_429(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "budget.db",
        agent_provider=_ApiStubProvider(raise_budget=True),
    )
    client = TestClient(app)
    r = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("plan.png", _sample_plan_png_bytes(), "image/png")},
    )
    assert r.status_code == 429


def test_agent_hourly_rate_limit_auth_lock_and_monthly_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _sample_plan_png_bytes()

    # 1. Per-caller hourly limit (CYELEC_AGENT_MAX_RPH=2) blocks 3rd AI call with 429 + Retry-After,
    #    while zero-cost /v1/ingest/agent/patch still succeeds.
    monkeypatch.setenv("CYELEC_AGENT_MAX_RPH", "2")
    app = create_app(db_path=tmp_path / "rph.db", agent_provider=_ApiStubProvider())
    client = TestClient(app)

    r1 = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("p1.png", png_bytes, "image/png")},
        headers={"X-Tenant-ID": "firm_rph"},
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("p2.png", png_bytes, "image/png")},
        headers={"X-Tenant-ID": "firm_rph"},
    )
    assert r2.status_code == 200
    r3 = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("p3.png", png_bytes, "image/png")},
        headers={"X-Tenant-ID": "firm_rph"},
    )
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

    # Deterministic zero-cost patch route is NOT blocked by CYELEC_AGENT_MAX_RPH
    patch_ok = client.post(
        "/v1/ingest/agent/patch",
        files={"file": ("p1.png", png_bytes, "image/png")},
        data={
            "semantic_spec_json": json.dumps(r1.json()["semantic_spec"]),
            "patches_json": "[]",
        },
        headers={"X-Tenant-ID": "firm_rph"},
    )
    assert patch_ok.status_code == 200

    # 2. Optional CYELEC_AGENT_REQUIRE_AUTH=1 blocks unauthenticated AI calls with 401
    monkeypatch.delenv("CYELEC_AGENT_MAX_RPH", raising=False)
    monkeypatch.setenv("CYELEC_AGENT_REQUIRE_AUTH", "1")
    unauth = client.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("p4.png", png_bytes, "image/png")},
    )
    assert unauth.status_code == 401
    monkeypatch.delenv("CYELEC_AGENT_REQUIRE_AUTH", raising=False)

    # 3. Exhausted monthly tenant solve quota blocks paid AI calls with 429
    monkeypatch.setenv("CYELEC_ENFORCE_QUOTAS", "1")
    from cyelec.saas.store import WorkspaceStore

    store = WorkspaceStore(db_path=tmp_path / "quota.db")
    store.get_or_create_tenant("firm_capped")
    store.update_tenant_billing("firm_capped", monthly_quota_override=1)
    store.increment_monthly_solve_count("firm_capped")
    app_q = create_app(store=store, agent_provider=_ApiStubProvider())
    client_q = TestClient(app_q)
    blocked = client_q.post(
        "/v1/ingest/agent/reconstruct",
        files={"file": ("p5.png", png_bytes, "image/png")},
        headers={"X-Tenant-ID": "firm_capped"},
    )
    assert blocked.status_code == 429
    assert "Monthly solve quota exceeded" in blocked.json()["detail"]
