"""Tier 2 boundary & negative tests for F03 (staged uploads) & F05 (incremental overrides)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from tests.e2e_hybrid.helpers import (
    assert_owasp_headers,
    build_minimal_house_dxf,
    stage_file_via_api,
)

from cyelec.models.building import BuildingModel, Point2D
from cyelec.models.electrical import (
    CustomDeviceSpec,
    DesignOverrides,
    ReviewSeverity,
)
from cyelec.pipeline import run_phase2_pipeline

pytestmark = pytest.mark.tier2


# ---------------------------------------------------------------------------
# F03: Staged Uploads (Single & Multi-Floor upload_ids_json) Bounds (7 tests)
# ---------------------------------------------------------------------------


def _init_upload(
    client: TestClient,
    *,
    filename: str = "plan.dxf",
    size_bytes: int = 1024,
    headers: dict[str, str] | None = None,
) -> str:
    resp = client.post(
        "/v1/uploads/init",
        headers=headers or {},
        json={
            "filename": filename,
            "size_bytes": size_bytes,
            "content_type": "application/octet-stream",
        },
    )
    assert resp.status_code == 200, f"init failed ({resp.status_code}): {resp.text}"
    upload_id: str = resp.json()["upload_id"]
    return upload_id


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_out_of_order_chunk_returns_409(api_client: TestClient) -> None:
    """Uploading chunk_index=5 before 0, or skipping from 0 to 2, returns exact HTTP 409."""
    hdr = {"X-Tenant-ID": "tenant-ooo", "Content-Type": "application/octet-stream"}
    uid = _init_upload(api_client, size_bytes=30, headers={"X-Tenant-ID": "tenant-ooo"})

    # Skip straight to chunk 5 before chunk 0
    r_five = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 5},
        headers=hdr,
        content=b"0123456789",
    )
    assert r_five.status_code == 409, f"Expected 409, got {r_five.status_code}: {r_five.text}"

    # Valid chunk 0 succeeds
    r_zero = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers=hdr,
        content=b"0123456789",
    )
    assert r_zero.status_code == 200
    assert r_zero.json()["bytes_received"] == 10
    assert r_zero.json()["complete"] is False

    # Skip chunk 1 -> chunk 2 returns 409
    r_two = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 2},
        headers=hdr,
        content=b"abcdefghij",
    )
    assert r_two.status_code == 409, f"Expected 409, got {r_two.status_code}: {r_two.text}"


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_duplicate_chunk_zero_replay_returns_409(api_client: TestClient) -> None:
    """Replaying already-accepted chunk_index=0 returns HTTP 409 without doubling bytes."""
    tenant_hdr = {"X-Tenant-ID": "tenant-dup"}
    put_hdr = {**tenant_hdr, "Content-Type": "application/octet-stream"}
    uid = _init_upload(api_client, size_bytes=20, headers=tenant_hdr)

    first = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers=put_hdr,
        content=b"0123456789",
    )
    assert first.status_code == 200
    assert first.json()["bytes_received"] == 10

    replay = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers=put_hdr,
        content=b"0123456789",
    )
    assert replay.status_code == 409, f"Expected 409 on replay, got {replay.status_code}"

    # Subsequent valid chunk 1 still finishes at exact 20 bytes
    second = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 1},
        headers=put_hdr,
        content=b"abcdefghij",
    )
    assert second.status_code == 200
    assert second.json()["bytes_received"] == 20
    assert second.json()["complete"] is True


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_empty_chunk_body_and_empty_staged_solve_return_400(
    api_client: TestClient,
) -> None:
    """Empty 0-byte chunk PUT returns 400, and solving an un-chunked staged upload returns 400."""
    tenant_hdr = {"X-Tenant-ID": "tenant-empty"}
    uid = _init_upload(api_client, size_bytes=64, headers=tenant_hdr)

    empty_put = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers={**tenant_hdr, "Content-Type": "application/octet-stream"},
        content=b"",
    )
    assert empty_put.status_code == 400, (
        f"Expected 400 for 0-byte chunk, got {empty_put.status_code}: {empty_put.text}"
    )

    empty_solve = api_client.post(
        "/v1/solve/dxf/preview",
        headers=tenant_hdr,
        data={"upload_id": uid},
    )
    assert empty_solve.status_code == 400, (
        f"Expected 400 for un-chunked staged upload, got {empty_solve.status_code}: "
        f"{empty_solve.text}"
    )


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_cross_tenant_staged_upload_isolated(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Cross-tenant staged upload_id yields 404 on chunk PUT & solve, deleted=False on DELETE."""
    dxf_path = build_minimal_house_dxf(tmp_path / "alpha.dxf")
    payload = dxf_path.read_bytes()
    alpha = {"X-Tenant-ID": "tenant-stage-alpha"}
    beta = {"X-Tenant-ID": "tenant-stage-beta"}

    uid = _init_upload(api_client, filename="alpha.dxf", size_bytes=len(payload), headers=alpha)

    # Beta cannot append chunk to Alpha's upload
    beta_put = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers={**beta, "Content-Type": "application/octet-stream"},
        content=payload,
    )
    assert beta_put.status_code == 404

    # Alpha finishes staging the valid DXF
    alpha_put = api_client.put(
        f"/v1/uploads/{uid}/chunk",
        params={"chunk_index": 0},
        headers={**alpha, "Content-Type": "application/octet-stream"},
        content=payload,
    )
    assert alpha_put.status_code == 200

    # Beta cannot solve Alpha's staged upload
    beta_solve = api_client.post(
        "/v1/solve/dxf/preview",
        headers=beta,
        data={"upload_id": uid},
    )
    assert beta_solve.status_code == 404

    # Beta DELETE returns 200 with deleted=False and leaves Alpha's upload intact
    beta_del = api_client.delete(f"/v1/uploads/{uid}", headers=beta)
    assert beta_del.status_code == 200
    assert beta_del.json() == {"upload_id": uid, "deleted": False}

    # Alpha DELETE then returns deleted=True
    alpha_del = api_client.delete(f"/v1/uploads/{uid}", headers=alpha)
    assert alpha_del.status_code == 200
    assert alpha_del.json() == {"upload_id": uid, "deleted": True}


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_unsupported_extension_400_and_size_bounds_422(
    api_client: TestClient,
) -> None:
    """/v1/uploads/init rejects bad extensions (400) and size_bytes outside 1..100 MiB (422)."""
    for bad_name in ("malware.exe", "notes.txt", "drawing.svg", "archive.zip", "no_extension"):
        resp = api_client.post(
            "/v1/uploads/init",
            json={"filename": bad_name, "size_bytes": 512},
        )
        assert resp.status_code == 400, (
            f"Expected 400 for {bad_name!r}, got {resp.status_code}: {resp.text}"
        )
        assert_owasp_headers(resp.headers, expect_api_csp=True)

    for bad_size in (0, -1, 104_857_601):
        resp = api_client.post(
            "/v1/uploads/init",
            json={"filename": "valid.dxf", "size_bytes": bad_size},
        )
        assert resp.status_code == 422, (
            f"Expected 422 for size_bytes={bad_size}, got {resp.status_code}: {resp.text}"
        )

    # Extra unknown field forbidden
    resp_extra = api_client.post(
        "/v1/uploads/init",
        json={"filename": "valid.dxf", "size_bytes": 100, "extra_field": "nope"},
    )
    assert resp_extra.status_code == 422


@pytest.mark.feature_f03
@pytest.mark.baseline_smoke
def test_t2_f03_malformed_upload_id_rejected_400(api_client: TestClient) -> None:
    """Non-32-hex or path-traversal upload_id values are rejected with HTTP 400."""
    bad_ids = [
        "short123",
        "G" * 32,  # non-hex character
        "a" * 31,
        "a" * 33,
        "..etc..passwd",
        "deadbeef_not_hex_12345678901234",
        "deadbeef-1234-5678-90ab-cdef1234",
    ]
    for bad_id in bad_ids:
        r_put = api_client.put(
            f"/v1/uploads/{bad_id}/chunk",
            params={"chunk_index": 0},
            headers={"Content-Type": "application/octet-stream"},
            content=b"abc",
        )
        assert r_put.status_code == 400, (
            f"PUT chunk for bad id {bad_id!r} returned {r_put.status_code}, expected 400"
        )
        r_del = api_client.delete(f"/v1/uploads/{bad_id}")
        assert r_del.status_code == 400, (
            f"DELETE for bad id {bad_id!r} returned {r_del.status_code}, expected 400"
        )

    # Path traversal submitted via Form upload_id hits validator directly -> strict 400
    for traversal in ("../../etc/passwd", "../secret.dxf"):
        r_form = api_client.post(
            "/v1/solve/dxf/preview",
            data={"upload_id": traversal},
        )
        assert r_form.status_code == 400, (
            f"Form traversal upload_id={traversal!r} returned {r_form.status_code}, expected 400"
        )

    # Encoded slash traversal in path is rejected by router or validator (400/404)
    r_enc = api_client.put(
        "/v1/uploads/..%2Fetc%2Fpasswd/chunk",
        params={"chunk_index": 0},
        headers={"Content-Type": "application/octet-stream"},
        content=b"abc",
    )
    assert r_enc.status_code in (400, 404)

    # Uppercase 32-hex ID (if case-folded) must still reject missing upload with 400 or 404
    r_upper = api_client.put(
        f"/v1/uploads/{'A' * 32}/chunk",
        params={"chunk_index": 0},
        headers={"Content-Type": "application/octet-stream"},
        content=b"abc",
    )
    assert r_upper.status_code in (400, 404)


@pytest.mark.feature_f03
def test_t2_f03_multifloor_upload_ids_json_negative_bounds(
    strict_auth_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """Multi-floor upload_ids_json rejects >12 files (400), .pdf ext (400), cross-tenant (404),
    and mismatched floors_json length (422) (M4 target).
    """
    client: TestClient = strict_auth_env["client"]
    alpha = strict_auth_env["register_tenant"](
        "MF Alpha Firm", "mf-alpha@example.com", "AlphaPass!2026"
    )
    beta = strict_auth_env["register_tenant"](
        "MF Beta Firm", "mf-beta@example.com", "BetaPass!2026"
    )

    dxf_bytes = build_minimal_house_dxf(tmp_path / "gf.dxf", floor_label="GF").read_bytes()
    uid_gf = stage_file_via_api(client, "gf.dxf", dxf_bytes, headers=alpha["headers"])
    uid_1f = stage_file_via_api(client, "1f.dxf", dxf_bytes, headers=alpha["headers"])

    # Positive sanity: 2 valid staged DXFs succeed (proves upload_ids_json is implemented)
    ok = client.post(
        "/v1/solve/dxf/multifloor",
        headers=alpha["headers"],
        data={
            "upload_ids_json": json.dumps([uid_gf, uid_1f]),
            "floors_json": json.dumps(["GF", "1F"]),
        },
    )
    assert ok.status_code == 200, f"Valid multifloor upload_ids_json failed: {ok.status_code}"

    # 1. > 12 files rejected with 400
    r_too_many = client.post(
        "/v1/solve/dxf/multifloor",
        headers=alpha["headers"],
        data={"upload_ids_json": json.dumps([uid_gf] * 13)},
    )
    assert r_too_many.status_code == 400, f"Expected 400 for 13 files, got {r_too_many.status_code}"

    # 2. Disallowed .pdf extension rejected with 400 on multifloor (.dxf/.dwg only)
    uid_pdf = stage_file_via_api(
        client, "floor.pdf", b"%PDF-1.4\n%%EOF\n", headers=alpha["headers"]
    )
    r_pdf = client.post(
        "/v1/solve/dxf/multifloor",
        headers=alpha["headers"],
        data={"upload_ids_json": json.dumps([uid_gf, uid_pdf])},
    )
    assert r_pdf.status_code == 400, f"Expected 400 for .pdf ext, got {r_pdf.status_code}"

    # 3. Cross-tenant staged upload_id rejected with 404
    r_cross = client.post(
        "/v1/solve/dxf/multifloor",
        headers=beta["headers"],
        data={"upload_ids_json": json.dumps([uid_gf])},
    )
    assert r_cross.status_code == 404, f"Expected 404 cross-tenant, got {r_cross.status_code}"

    # 4. Mismatched floors_json length rejected with 422
    r_mismatch = client.post(
        "/v1/solve/dxf/multifloor",
        headers=alpha["headers"],
        data={
            "upload_ids_json": json.dumps([uid_gf, uid_1f]),
            "floors_json": json.dumps(["GF"]),
        },
    )
    assert r_mismatch.status_code == 422, (
        f"Expected 422 for mismatched floors_json, got {r_mismatch.status_code}"
    )


# ---------------------------------------------------------------------------
# F05: Incremental Re-Solve & DesignOverrides Dirty-Stage Bounds (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_rotation_angle_normalization_wraps_and_rounds(
    apartment_3bed_model: BuildingModel,
    solved_apartment_3bed: Any,
) -> None:
    """device_rotation_overrides_deg wraps negative/-45->315, >=360/450->90, and rounds to 1 dp."""
    devs = solved_apartment_3bed.spatial.devices
    assert len(devs) >= 3
    d0, d1, d2 = devs[0].device_id, devs[1].device_id, devs[2].device_id

    overrides = DesignOverrides(
        device_rotation_overrides_deg={
            d0: -45.0,
            d1: 450.0,
            d2: 123.46,
        }
    )
    res = run_phase2_pipeline(apartment_3bed_model, overrides=overrides)
    by_id = {d.device_id: d for d in res.spatial.devices}

    assert by_id[d0].wall_angle_deg == 315.0
    assert by_id[d0].rotation_is_manual is True
    assert by_id[d1].wall_angle_deg == 90.0
    assert by_id[d1].rotation_is_manual is True
    assert by_id[d2].wall_angle_deg == 123.5
    assert by_id[d2].rotation_is_manual is True


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_rotating_over_eight_devices_uses_unicode_ellipsis(
    apartment_3bed_model: BuildingModel,
    solved_apartment_3bed: Any,
) -> None:
    """Rotating 9 (>8) devices emits DEVICE_ROTATED_BY_ENGINEER with Unicode ellipsis U+2026."""
    ids = [d.device_id for d in solved_apartment_3bed.spatial.devices[:9]]
    assert len(ids) == 9
    rot_map = {dev_id: float((idx * 30) % 360) for idx, dev_id in enumerate(ids)}

    res = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(device_rotation_overrides_deg=rot_map),
    )

    spatial_flags = [f for f in res.spatial.flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    review_flags = [f for f in res.design.review_flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    assert len(spatial_flags) == 1
    assert len(review_flags) == 1

    for flag in (spatial_flags[0], review_flags[0]):
        assert flag.severity == ReviewSeverity.INFO
        assert flag.category == "geometry"
        assert flag.requires_etek_signoff is True
        assert "9 symbol(s)" in flag.message
        assert "\u2026" in flag.message, f"Expected Unicode ellipsis U+2026 in {flag.message!r}"
        assert "..." not in flag.message, f"Must use U+2026, not ASCII '...': {flag.message!r}"
        assert ids[8] not in flag.message, "9th device ID should be truncated after 8th"


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_custom_device_wall_angle_manual_without_rotated_flag(
    apartment_3bed_model: BuildingModel,
) -> None:
    """CustomDeviceSpec.wall_angle_deg sets rotation_is_manual=True without rotated flag."""
    room = apartment_3bed_model.rooms[0]
    centroid = room.centroid_mm()
    custom = CustomDeviceSpec(
        device_id="CUST-ROT-1",
        room_id=room.id,
        device_type="socket_twin",
        x_mm=centroid.x_mm,
        y_mm=centroid.y_mm,
        wall_angle_deg=135.0,
    )
    res = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(custom_devices=[custom]),
    )
    by_id = {d.device_id: d for d in res.spatial.devices}
    assert "CUST-ROT-1" in by_id
    placed = by_id["CUST-ROT-1"]
    assert placed.wall_angle_deg == 135.0
    assert placed.rotation_is_manual is True

    assert not any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in res.spatial.flags)
    assert not any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in res.design.review_flags)
    assert any(f.code == "DEVICE_ADDED_BY_ENGINEER" for f in res.spatial.flags)


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_invalid_custom_device_type_emits_warning_without_crash(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Unknown CustomDeviceSpec.device_type does not crash and emits WARNING flag."""
    room = apartment_3bed_model.rooms[0]
    centroid = room.centroid_mm()
    bad_custom = CustomDeviceSpec(
        device_id="CUST-BAD-1",
        room_id=room.id,
        device_type="flux_capacitor_9000",
        x_mm=centroid.x_mm,
        y_mm=centroid.y_mm,
    )
    res = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(custom_devices=[bad_custom]),
    )
    assert "CUST-BAD-1" not in {d.device_id for d in res.spatial.devices}
    warn_flags = [
        f
        for f in (*res.spatial.flags, *res.design.review_flags)
        if f.code == "CUSTOM_DEVICE_TYPE_INVALID"
    ]
    assert warn_flags, "Expected CUSTOM_DEVICE_TYPE_INVALID warning flag"
    assert all(f.severity == ReviewSeverity.WARNING for f in warn_flags)


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_deleting_previously_rotated_device_leaves_no_dangling_record(
    apartment_3bed_model: BuildingModel,
    solved_apartment_3bed: Any,
) -> None:
    """Deleting a device that also had a rotation override removes it cleanly with no crash."""
    target_id = solved_apartment_3bed.spatial.devices[0].device_id
    res = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(
            deleted_device_ids=[target_id],
            device_rotation_overrides_deg={target_id: 180.0},
        ),
    )
    remaining_ids = {d.device_id for d in res.spatial.devices}
    assert target_id not in remaining_ids
    assert any(f.code == "DEVICE_DELETED_BY_ENGINEER" for f in res.spatial.flags)
    # Deleted device must not be reported as rotated
    for flag in (*res.spatial.flags, *res.design.review_flags):
        if flag.code == "DEVICE_ROTATED_BY_ENGINEER":
            assert target_id not in flag.message
    # Deleted device must not remain referenced in routed circuits
    for rc in res.spatial.routed_circuits:
        assert target_id not in rc.device_ids


@pytest.mark.feature_f05
@pytest.mark.baseline_smoke
def test_t2_f05_out_of_range_design_overrides_rejected_by_pydantic() -> None:
    """Out-of-range DesignOverrides parameters raise Pydantic ValidationError."""
    invalid_kwargs: list[dict[str, Any]] = [
        {"ambient_temp_c": 5},
        {"ambient_temp_c": 80},
        {"min_supply_headroom_pct": 99.0},
        {"min_supply_headroom_pct": -0.5},
        {"pv_capacity_kva": -1.0},
        {"ze_or_ra_ohm": 0.0},
        {"ze_or_ra_ohm": -0.2},
        {"prospective_fault_current_ka": 0.0},
        {"min_main_breaker_a": 16},
        {"min_main_breaker_a": 630},
        {"tt_main_rcd_ma": 30},
        {"unknown_extra_override": Point2D(x_mm=0.0, y_mm=0.0)},
    ]
    for kwargs in invalid_kwargs:
        with pytest.raises(ValidationError):
            DesignOverrides(**kwargs)
