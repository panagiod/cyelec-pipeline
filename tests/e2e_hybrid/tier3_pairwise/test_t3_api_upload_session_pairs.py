"""Tier 3 pairwise integration tests: API, lazy preview streaming, uploads, overrides & auth."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    assert_owasp_headers,
    assert_svg_well_formed,
    build_cp1253_greek_dxf,
    build_minimal_house_dxf,
    compute_overrides_parity_digest,
    stage_file_via_api,
)

from cyelec.api.schemas import SolvePreviewEnvelope
from cyelec.api.staged_uploads import LocalStagedUploadStore
from cyelec.models.electrical import DesignOverrides
from cyelec.models.spatial import DeviceType, Phase2DesignResult
from cyelec.saas.revisions import RevisionDiff
from cyelec.saas.store import WorkspaceStore

pytestmark = pytest.mark.tier3

_UTC_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_STAGED_THRESHOLD_BYTES = 262_144  # 256 KiB


def _norm_svg(svg: str) -> str:
    """Normalize per-second UTC titleblock timestamps across consecutive solves."""
    return _UTC_TS_RE.sub("2026-01-01T00:00:00Z", svg)


def _pad_ascii_dxf_bytes(raw: bytes, min_bytes: int = _STAGED_THRESHOLD_BYTES + 8_192) -> bytes:
    """Prepend valid DXF group-999 comment lines so a DXF exceeds 256 KiB without altering model."""
    if len(raw) >= min_bytes:
        return raw
    comment_pair = b"999\r\n" + (b"CYELEC_STAGED_CHUNK_PADDING_" * 4) + b"\r\n"
    needed = min_bytes - len(raw)
    reps = (needed // len(comment_pair)) + 1
    return (comment_pair * reps) + raw


def _find_svg_device_elem_attrs(svg: str, device_id: str) -> dict[str, str]:
    """Return XML attributes of the SVG element matching `data-device-id == device_id`."""
    root = assert_svg_well_formed(svg)
    for elem in root.iter():
        if elem.attrib.get("data-device-id") == device_id:
            return dict(elem.attrib)
    raise AssertionError(f"Element with data-device-id={device_id!r} not found in SVG")


def _pick_first_socket(result: Phase2DesignResult) -> tuple[str, float, float, float]:
    """Select the first placed twin socket (id, x_mm, y_mm, wall_angle_deg)."""
    for dev in result.spatial.devices:
        if dev.device_type == DeviceType.SOCKET_TWIN:
            return (
                dev.device_id,
                dev.location_mm.x_mm,
                dev.location_mm.y_mm,
                dev.wall_angle_deg,
            )
    raise AssertionError("No SOCKET_TWIN device found in solved spatial layout")


# ---------------------------------------------------------------------------
# Pair 1: F01 x F02 — GZip active preview + lazy sheet ETag/304 + OWASP
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
@pytest.mark.feature_f02
def test_t3_f01_f02_gzip_active_preview_lazy_etag_304_and_owasp_headers(
    api_client: TestClient,
) -> None:
    """GZip `?sheets=active` preview pairs with lazy SVG ETag/304 & preserved OWASP headers."""
    req_id = "t3-f01-f02-gzip-lazy-01"
    tenant_headers = {
        "X-Tenant-ID": "t3-gzip-lazy",
        "X-Forwarded-Proto": "https",
        "X-Request-ID": req_id,
        "Accept-Encoding": "gzip",
    }

    full_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "all"},
        headers=tenant_headers,
        json={},
    )
    assert full_resp.status_code == 200, full_resp.text
    assert "gzip" in full_resp.headers.get("content-encoding", "").lower()
    full_env = SolvePreviewEnvelope.model_validate_json(full_resp.content)

    active_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=tenant_headers,
        json={},
    )
    assert active_resp.status_code == 200, active_resp.text
    assert "gzip" in active_resp.headers.get("content-encoding", "").lower()
    assert_owasp_headers(active_resp.headers, expect_https=True, expect_api_csp=True)
    assert active_resp.headers.get("x-request-id") == req_id
    assert float(active_resp.headers["x-process-time-ms"]) >= 0.0

    active_data = active_resp.json()
    token = active_data.get("preview_token", "")
    assert token, "Expected non-empty preview_token on ?sheets=active preview"
    available = active_data.get("available_sheets", [])
    for sheet_id in ("combined", "lighting", "power", "elv", "sld"):
        assert sheet_id in available, f"Missing {sheet_id!r} in available_sheets={available}"

    active_env = SolvePreviewEnvelope.model_validate_json(active_resp.content)
    assert _norm_svg(active_env.floorplan_svg) == _norm_svg(full_env.floorplan_svg)
    assert len(active_resp.content) < len(full_resp.content) * 0.75

    lazy_req_id = "t3-f01-f02-lazy-fetch-02"
    lazy_headers = {
        "X-Tenant-ID": "t3-gzip-lazy",
        "X-Forwarded-Proto": "https",
        "X-Request-ID": lazy_req_id,
        "Accept-Encoding": "gzip",
    }
    lazy_resp = api_client.get(f"/v1/preview/{token}/sheets/lighting", headers=lazy_headers)
    assert lazy_resp.status_code == 200, lazy_resp.text
    assert "image/svg+xml" in lazy_resp.headers.get("content-type", "").lower()
    etag = lazy_resp.headers.get("etag", "")
    assert etag, "Lazy sheet fetch must emit ETag header"
    cc = lazy_resp.headers.get("cache-control", "").lower()
    assert "private" in cc and "immutable" in cc, f"Unexpected Cache-Control: {cc!r}"
    assert_owasp_headers(lazy_resp.headers, expect_https=True, expect_api_csp=True)
    assert lazy_resp.headers.get("x-request-id") == lazy_req_id
    assert _norm_svg(lazy_resp.text) == _norm_svg(full_env.lighting_svg)

    not_mod = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers={**lazy_headers, "If-None-Match": etag},
    )
    assert not_mod.status_code == 304, not_mod.text
    assert not_mod.content == b""
    assert_owasp_headers(not_mod.headers, expect_https=True, expect_api_csp=True)


# ---------------------------------------------------------------------------
# Pair 2: F02 x F03 — Multi-floor staged upload -> active preview -> lazy 1F
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f03
def test_t3_f02_f03_multifloor_staged_upload_active_preview_and_lazy_floor_fetch(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Multi-floor staged `upload_ids_json` streams active GF sheet & lazy-fetches 1F sheets."""
    headers = {"X-Tenant-ID": "t3-mf-lazy"}
    gf_path = build_minimal_house_dxf(tmp_path / "floor_gf.dxf", floor_label="GF")
    f1_path = build_minimal_house_dxf(tmp_path / "floor_1f.dxf", floor_label="1F")
    gf_bytes = _pad_ascii_dxf_bytes(gf_path.read_bytes())
    f1_bytes = _pad_ascii_dxf_bytes(f1_path.read_bytes())
    assert len(gf_bytes) >= _STAGED_THRESHOLD_BYTES
    assert len(f1_bytes) >= _STAGED_THRESHOLD_BYTES

    uid_gf = stage_file_via_api(
        api_client, "floor_gf.dxf", gf_bytes, headers=headers, chunk_size=140_000
    )
    uid_1f = stage_file_via_api(
        api_client, "floor_1f.dxf", f1_bytes, headers=headers, chunk_size=140_000
    )

    resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "GF"},
        headers=headers,
        data={
            "upload_ids_json": json.dumps([uid_gf, uid_1f]),
            "floors_json": json.dumps(["GF", "1F"]),
            "submain_lengths_json": json.dumps({"GF": 6.0, "1F": 12.0}),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["floors"] == ["GF", "1F"]
    token = body.get("preview_token", "")
    assert token, "Expected preview_token from multi-floor ?sheets=active preview"
    available = body.get("available_sheets", [])
    for sheet_id in ("combined", "lighting", "power", "elv", "sld"):
        assert sheet_id in available, f"Missing {sheet_id!r} in available_sheets={available}"

    gf_active_svg = body.get("floor_sheets", {}).get("GF", {}).get("combined") or body.get(
        "floorplan_svg", ""
    )
    assert_svg_well_formed(gf_active_svg)

    lazy_1f_light = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        params={"floor": "1F"},
        headers=headers,
    )
    assert lazy_1f_light.status_code == 200, lazy_1f_light.text
    assert "image/svg+xml" in lazy_1f_light.headers.get("content-type", "").lower()
    assert lazy_1f_light.headers.get("etag")
    assert_svg_well_formed(lazy_1f_light.text)
    assert "1F" in lazy_1f_light.text

    lazy_gf_power = api_client.get(
        f"/v1/preview/{token}/sheets/power",
        params={"floor": "GF"},
        headers=headers,
    )
    lazy_1f_power = api_client.get(
        f"/v1/preview/{token}/sheets/power",
        params={"floor": "1F"},
        headers=headers,
    )
    assert lazy_gf_power.status_code == 200, lazy_gf_power.text
    assert lazy_1f_power.status_code == 200, lazy_1f_power.text
    assert_svg_well_formed(lazy_gf_power.text)
    assert_svg_well_formed(lazy_1f_power.text)
    assert lazy_gf_power.text != lazy_1f_power.text


# ---------------------------------------------------------------------------
# Pair 3: F02 x F05 — S6 rotation override -> fresh preview_token -> lazy SVG
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f05
def test_t3_f02_f05_rotation_override_active_preview_emits_fresh_token_and_rotated_svg(
    api_client: TestClient,
) -> None:
    """S6 rotation-only override mints a fresh token whose lazy SVG reflects new orientation."""
    headers = {"X-Tenant-ID": "t3-rot-lazy"}
    r1 = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    token_1 = d1.get("preview_token", "")
    assert token_1, "Initial ?sheets=active preview must return preview_token"

    p2_base = Phase2DesignResult.model_validate(d1["result"])
    dev_id, _, _, orig_ang = _pick_first_socket(p2_base)
    target_ang = round((orig_ang + 90.0) % 360.0, 1)

    r2 = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={"device_rotation_overrides_deg": {dev_id: target_ang}},
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    token_2 = d2.get("preview_token", "")
    assert token_2, "Rotated ?sheets=active preview must return preview_token"
    assert token_2 != token_1, "Rotation override must emit a fresh preview_token"

    p2_rot = Phase2DesignResult.model_validate(d2["result"])
    rot_dev = next(d for d in p2_rot.spatial.devices if d.device_id == dev_id)
    assert rot_dev.wall_angle_deg == pytest.approx(target_ang, abs=0.05)
    assert rot_dev.rotation_is_manual is True

    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in p2_rot.spatial.flags)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in p2_rot.design.review_flags)
    # Electrical solve quantities must remain invariant on S6 rotation-only update.
    assert len(p2_rot.design.circuits) == len(p2_base.design.circuits)
    assert p2_rot.spatial.total_conduit_m == pytest.approx(
        p2_base.spatial.total_conduit_m, abs=1e-6
    )

    lazy_power = api_client.get(f"/v1/preview/{token_2}/sheets/power", headers=headers)
    assert lazy_power.status_code == 200, lazy_power.text
    attrs = _find_svg_device_elem_attrs(lazy_power.text, dev_id)
    assert float(attrs["data-wall-angle"]) == pytest.approx(target_ang, abs=0.1)
    assert attrs.get("data-rot-manual") == "1"


# ---------------------------------------------------------------------------
# Pair 4: F03 x F05 — Staged chunked DXF reused across S3 & S6 vs direct
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
@pytest.mark.feature_f05
def test_t3_f03_f05_staged_chunked_dxf_reused_across_s3_and_s6_matches_direct_upload(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """One >=256 KiB chunked staged DXF reused across base, S3 move & S6 rotation matches direct."""
    headers = {"X-Tenant-ID": "t3-staged-reuse"}
    dxf_path = build_minimal_house_dxf(tmp_path / "house_staged.dxf")
    padded = _pad_ascii_dxf_bytes(dxf_path.read_bytes())
    assert len(padded) >= _STAGED_THRESHOLD_BYTES

    uid = stage_file_via_api(
        api_client, "house_staged.dxf", padded, headers=headers, chunk_size=140_000
    )

    # 1. Initial solve via staged upload_id
    base_resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": uid},
    )
    assert base_resp.status_code == 200, base_resp.text
    base_env = SolvePreviewEnvelope.model_validate_json(base_resp.content)
    dev_id, orig_x, orig_y, orig_ang = _pick_first_socket(base_env.result)

    # 2. Reuse SAME upload_id with S3 move override vs fresh direct multipart upload
    s3_overrides = {"moved_devices_mm": {dev_id: {"x_mm": orig_x + 120.0, "y_mm": orig_y + 80.0}}}
    staged_s3 = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": uid, "overrides_json": json.dumps(s3_overrides)},
    )
    direct_s3 = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        files={"file": ("house_staged.dxf", padded, "application/octet-stream")},
        data={"overrides_json": json.dumps(s3_overrides)},
    )
    assert staged_s3.status_code == 200, staged_s3.text
    assert direct_s3.status_code == 200, direct_s3.text
    env_staged_s3 = SolvePreviewEnvelope.model_validate_json(staged_s3.content)
    env_direct_s3 = SolvePreviewEnvelope.model_validate_json(direct_s3.content)
    assert compute_overrides_parity_digest(env_staged_s3.result) == (
        compute_overrides_parity_digest(env_direct_s3.result)
    )
    assert _norm_svg(env_staged_s3.floorplan_svg) == _norm_svg(env_direct_s3.floorplan_svg)
    assert any(f.code == "DEVICE_MOVED_BY_ENGINEER" for f in env_staged_s3.result.spatial.flags)

    # 3. Reuse SAME upload_id with S6 rotation override vs direct upload
    new_ang = round((orig_ang + 135.0) % 360.0, 1)
    s6_overrides = {"device_rotation_overrides_deg": {dev_id: new_ang}}
    staged_s6 = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": uid, "overrides_json": json.dumps(s6_overrides)},
    )
    direct_s6 = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        files={"file": ("house_staged.dxf", padded, "application/octet-stream")},
        data={"overrides_json": json.dumps(s6_overrides)},
    )
    assert staged_s6.status_code == 200, staged_s6.text
    assert direct_s6.status_code == 200, direct_s6.text
    env_staged_s6 = SolvePreviewEnvelope.model_validate_json(staged_s6.content)
    env_direct_s6 = SolvePreviewEnvelope.model_validate_json(direct_s6.content)
    assert compute_overrides_parity_digest(env_staged_s6.result) == (
        compute_overrides_parity_digest(env_direct_s6.result)
    )
    assert any(
        f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in env_staged_s6.result.spatial.flags
    )
    assert any(
        f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in env_staged_s6.result.design.review_flags
    )
    attrs = _find_svg_device_elem_attrs(env_staged_s6.floorplan_svg, dev_id)
    assert float(attrs["data-wall-angle"]) == pytest.approx(new_ang, abs=0.1)
    assert attrs.get("data-rot-manual") == "1"


# ---------------------------------------------------------------------------
# Pair 5: F03 x F06 — Staged chunked CP1253 Greek DXF -> clean UTF-8 preview
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
@pytest.mark.feature_f06
def test_t3_f03_f06_staged_cp1253_greek_dxf_chunked_solves_clean_utf8(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """CP1253 Greek DXF padded >=256 KiB across 2 chunks solves to clean UTF-8 Greek labels."""
    headers = {"X-Tenant-ID": "t3-cp1253-staged"}
    cp_path = build_cp1253_greek_dxf(tmp_path / "greek_cp1253.dxf")
    raw_cp1253 = cp_path.read_bytes()
    # Pad using ASCII group-999 comments AFTER the first chunk boundary stays inside raw CP1253
    # (prepending ASCII comments keeps CP1253 Greek bytes intact in chunk 2).
    padded_cp1253 = _pad_ascii_dxf_bytes(raw_cp1253)
    assert len(padded_cp1253) >= _STAGED_THRESHOLD_BYTES

    # Verify the raw staged bytes truly are CP1253 (not UTF-8) before staging.
    with pytest.raises(UnicodeDecodeError):
        padded_cp1253.decode("utf-8", errors="strict")

    uid = stage_file_via_api(
        api_client,
        "greek_cp1253.dxf",
        padded_cp1253,
        headers=headers,
        chunk_size=140_000,
    )

    resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": uid},
    )
    assert resp.status_code == 200, resp.text
    decoded = resp.content.decode("utf-8", errors="strict")
    assert _SURROGATE_RE.search(decoded) is None, "Surrogate codepoint leaked into JSON response"

    env = SolvePreviewEnvelope.model_validate_json(resp.content)
    room_labels = {r.raw_label for r in env.result.design.building.rooms}
    assert any("ΣΑΛΟΝΙ" in lbl for lbl in room_labels), f"Missing ΣΑΛΟΝΙ in {room_labels}"
    assert any("ΚΟΥΖΙΝΑ" in lbl for lbl in room_labels), f"Missing ΚΟΥΖΙΝΑ in {room_labels}"
    assert_svg_well_formed(env.floorplan_svg)
    assert "ΣΑΛΟΝΙ" in env.floorplan_svg and "ΚΟΥΖΙΝΑ" in env.floorplan_svg
    assert len(env.result.design.circuits) >= 1
    assert env.result.spatial.total_conduit_m > 0.0


# ---------------------------------------------------------------------------
# Pair 6: F02 x F11 — Strict-auth tenant isolation on preview_token lazy route
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f11
def test_t3_f02_f11_strict_auth_preview_token_tenant_isolation_and_401(
    strict_auth_env: dict[str, Any],
) -> None:
    """Under strict auth, preview_token grants 200 to owner, 404 to other tenant, 401 anon."""
    client: TestClient = strict_auth_env["client"]
    register = strict_auth_env["register_tenant"]
    issue_api_key = strict_auth_env["issue_api_key"]

    firm_a = register("Alpha Eng", "alpha-t3-f02@cyelec.test", "AlphaPass!2026")
    firm_b = register("Beta Eng", "beta-t3-f02@cyelec.test", "BetaPass!2026")
    firm_b_key = issue_api_key(firm_b["tenant_id"])

    init = client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=firm_a["headers"],
        json={},
    )
    assert init.status_code == 200, init.text
    token = init.json().get("preview_token", "")
    assert token, "Expected preview_token for owning tenant"

    # Non-vacuous positive check: owning tenant fetches valid lazy sheet -> 200
    own_resp = client.get(f"/v1/preview/{token}/sheets/power", headers=firm_a["headers"])
    assert own_resp.status_code == 200, own_resp.text
    assert "image/svg+xml" in own_resp.headers.get("content-type", "").lower()
    assert_svg_well_formed(own_resp.text)

    # Cross-tenant Bearer JWT -> 404
    b_jwt_resp = client.get(f"/v1/preview/{token}/sheets/power", headers=firm_b["headers"])
    assert b_jwt_resp.status_code == 404, b_jwt_resp.text

    # Cross-tenant API key (even with spoofed X-Tenant-ID pointing to Firm A) -> 404
    b_key_resp = client.get(
        f"/v1/preview/{token}/sheets/power",
        headers={"X-API-Key": firm_b_key, "X-Tenant-ID": firm_a["tenant_id"]},
    )
    assert b_key_resp.status_code == 404, b_key_resp.text

    # Unauthenticated request -> 401
    anon_resp = client.get(f"/v1/preview/{token}/sheets/power")
    assert anon_resp.status_code == 401, anon_resp.text


# ---------------------------------------------------------------------------
# Pair 7: F03 x F11 — Strict-auth tenant isolation on staged uploads lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
@pytest.mark.feature_f11
def test_t3_f03_f11_strict_auth_staged_upload_cross_tenant_isolation(
    strict_auth_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Under strict auth, tenant B cannot append, inspect, solve, or delete tenant A's upload."""
    client: TestClient = strict_auth_env["client"]
    register = strict_auth_env["register_tenant"]
    issue_api_key = strict_auth_env["issue_api_key"]

    firm_a = register("Nicosia MEP", "owner-a-t3-f03@cyelec.test", "NicosiaPass!2026")
    firm_b = register("Limassol MEP", "owner-b-t3-f03@cyelec.test", "LimassolPass!2026")
    firm_b_key = issue_api_key(firm_b["tenant_id"])

    payload = build_minimal_house_dxf(tmp_path / "private_plan.dxf").read_bytes()
    mid = len(payload) // 2
    part0, part1 = payload[:mid], payload[mid:]

    init = client.post(
        "/v1/uploads/init",
        headers=firm_a["headers"],
        json={
            "filename": "private_plan.dxf",
            "size_bytes": len(payload),
            "content_type": "application/octet-stream",
        },
    )
    assert init.status_code == 200, init.text
    uid = init.json()["upload_id"]

    p0 = client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers={**firm_a["headers"], "Content-Type": "application/octet-stream"},
        content=part0,
    )
    assert p0.status_code == 200 and p0.json()["complete"] is False

    # Tenant B cannot append chunk 1 -> 404
    b_chunk = client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 1},
        headers={**firm_b["headers"], "Content-Type": "application/octet-stream"},
        content=part1,
    )
    assert b_chunk.status_code == 404, b_chunk.text

    # Tenant A finishes uploading
    p1 = client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 1},
        headers={**firm_a["headers"], "Content-Type": "application/octet-stream"},
        content=part1,
    )
    assert p1.status_code == 200 and p1.json()["complete"] is True

    spoofed_b_headers = {"X-API-Key": firm_b_key, "X-Tenant-ID": firm_a["tenant_id"]}
    # Tenant B cannot inspect layers -> 404
    assert (
        client.post(
            "/v1/dxf/layers", headers=firm_b["headers"], data={"upload_id": uid}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/v1/dxf/layers", headers=spoofed_b_headers, data={"upload_id": uid}
        ).status_code
        == 404
    )
    # Tenant B cannot solve -> 404
    assert (
        client.post(
            "/v1/solve/dxf/preview", headers=firm_b["headers"], data={"upload_id": uid}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/v1/solve/dxf/preview", headers=spoofed_b_headers, data={"upload_id": uid}
        ).status_code
        == 404
    )
    # Tenant B delete attempt reports deleted=False and preserves file
    b_del = client.delete(f"/v1/uploads/{uid}", headers=firm_b["headers"])
    assert b_del.status_code == 200, b_del.text
    assert b_del.json()["deleted"] is False

    # Tenant A still owns & can inspect, solve, and delete the staged file
    a_layers = client.post("/v1/dxf/layers", headers=firm_a["headers"], data={"upload_id": uid})
    assert a_layers.status_code == 200 and len(a_layers.json()["layers"]) >= 3
    a_solve = client.post(
        "/v1/solve/dxf/preview", headers=firm_a["headers"], data={"upload_id": uid}
    )
    assert a_solve.status_code == 200, a_solve.text
    a_del = client.delete(f"/v1/uploads/{uid}", headers=firm_a["headers"])
    assert a_del.status_code == 200 and a_del.json()["deleted"] is True


# ---------------------------------------------------------------------------
# Pair 8: F05 x F11 — Workspace revision persistence, carry-forward & diff
# ---------------------------------------------------------------------------


@pytest.mark.feature_f05
@pytest.mark.feature_f11
def test_t3_f05_f11_workspace_revision_carry_forward_diff_and_latest_overrides(
    api_client: TestClient,
    isolated_stores: tuple[WorkspaceStore, LocalStagedUploadStore],
) -> None:
    """Revisions persist S5 BOQ + S6 rotation overrides, carry forward, diff & expose getter."""
    store, _ = isolated_stores
    tid = "t3-rev-overrides"
    headers = {"X-Tenant-ID": tid}

    proj_resp = api_client.post(
        "/v1/projects",
        headers=headers,
        json={"name": "Engomi Apartment", "description": "Carry-forward integration test"},
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = proj_resp.json()["project_id"]

    # Rev 1: clean baseline
    rev1_resp = api_client.post(
        f"/v1/projects/{project_id}/revisions",
        headers=headers,
        json={
            "benchmark_template": "apartment_3bed",
            "carry_forward_overrides": False,
            "notes": "Rev 1 baseline",
        },
    )
    assert rev1_resp.status_code == 201, rev1_resp.text
    rev1_p2 = Phase2DesignResult.model_validate(rev1_resp.json()["result"])
    dev_id, _, _, orig_ang = _pick_first_socket(rev1_p2)
    target_ang = round((orig_ang + 90.0) % 360.0, 1)

    # Rev 2: apply S5 BOQ rate override (5% reduced Cyprus residential VAT) + S6 symbol rotation
    rev2_resp = api_client.post(
        f"/v1/projects/{project_id}/revisions",
        headers=headers,
        json={
            "benchmark_template": "apartment_3bed",
            "carry_forward_overrides": True,
            "overrides": {
                "boq_rate_overrides": {"vat_rate": 0.05},
                "device_rotation_overrides_deg": {dev_id: target_ang},
            },
            "notes": "Rev 2 BOQ VAT + rotated socket",
        },
    )
    assert rev2_resp.status_code == 201, rev2_resp.text
    rev2_data = rev2_resp.json()
    assert rev2_data["summary"]["revision_number"] == 2
    rev2_p2 = Phase2DesignResult.model_validate(rev2_data["result"])
    assert rev2_p2.design.boq is not None and rev2_p2.design.boq.vat_rate == pytest.approx(0.05)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rev2_p2.spatial.flags)

    # GET /v1/projects/{id}/diff/1/2 captures BOQ & rotation flag deltas
    diff_resp = api_client.get(f"/v1/projects/{project_id}/diff/1/2", headers=headers)
    assert diff_resp.status_code == 200, diff_resp.text
    diff = RevisionDiff.model_validate_json(diff_resp.content)
    assert diff.rev_a == 1 and diff.rev_b == 2
    assert diff.boq_eur_delta < 0.0, f"Expected reduced VAT BOQ delta < 0, got {diff.boq_eur_delta}"
    assert "DEVICE_ROTATED_BY_ENGINEER" in diff.flags_added

    # M4 WorkspaceStoreProtocol.get_latest_revision_overrides returns exact rev 2 overrides
    latest_getter = getattr(store, "get_latest_revision_overrides", None)
    assert callable(latest_getter), "WorkspaceStore must implement get_latest_revision_overrides()"
    latest_rev2 = latest_getter(tid, project_id)
    assert isinstance(latest_rev2, DesignOverrides)
    assert latest_rev2.boq_rate_overrides is not None
    assert latest_rev2.boq_rate_overrides.vat_rate == pytest.approx(0.05)
    assert latest_rev2.device_rotation_overrides_deg.get(dev_id) == pytest.approx(target_ang)

    # Rev 3 with overrides=None & carry_forward_overrides=True inherits rev 2 overrides cleanly
    rev3_resp = api_client.post(
        f"/v1/projects/{project_id}/revisions",
        headers=headers,
        json={
            "benchmark_template": "apartment_3bed",
            "carry_forward_overrides": True,
            "notes": "Rev 3 inherited",
        },
    )
    assert rev3_resp.status_code == 201, rev3_resp.text
    rev3_p2 = Phase2DesignResult.model_validate(rev3_resp.json()["result"])
    assert rev3_p2.design.boq is not None and rev3_p2.design.boq.vat_rate == pytest.approx(0.05)
    rot_dev = next(d for d in rev3_p2.spatial.devices if d.device_id == dev_id)
    assert rot_dev.rotation_is_manual is True
    assert rot_dev.wall_angle_deg == pytest.approx(target_ang, abs=0.05)

    # GET revision 2 preview (GET verb) renders manual rotation marker on SVG
    prev_resp = api_client.get(
        f"/v1/projects/{project_id}/revisions/2/preview",
        headers=headers,
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev_env = SolvePreviewEnvelope.model_validate_json(prev_resp.content)
    attrs = _find_svg_device_elem_attrs(prev_env.floorplan_svg, dev_id)
    assert attrs.get("data-rot-manual") == "1"
    assert float(attrs["data-wall-angle"]) == pytest.approx(target_ang, abs=0.1)
