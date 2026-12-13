"""Tier 1 happy-path tests for F03 (staged uploads) & F05 (incremental DesignOverrides S0-S6)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    build_minimal_house_dxf,
    compute_overrides_parity_digest,
    stage_file_via_api,
)

from cyelec.api.schemas import DxfLayersResponse, SolvePreviewEnvelope
from cyelec.models.building import Point2D, RoomType
from cyelec.models.electrical import (
    BoqRateOverrides,
    CustomDeviceSpec,
    DesignOverrides,
    EacProfile,
    EacProjectMetadata,
    EarthingSystem,
    ReviewSeverity,
)
from cyelec.pipeline import run_phase2_pipeline

pytestmark = pytest.mark.tier1

_HEX32_RE = re.compile(r"^[a-f0-9]{32}$")


def _pad_dxf_to_min_bytes(dxf_path: Path, min_bytes: int = 270_000) -> bytes:
    """Prepend valid AutoCAD group-999 ASCII comments so a DXF reaches `min_bytes`."""
    raw = dxf_path.read_bytes()
    if len(raw) >= min_bytes:
        return raw
    comment_line = b"999\nCYELEC_STAGED_UPLOAD_BENCHMARK_PADDING_LINE_0123456789ABCDEF\n"
    needed = min_bytes - len(raw)
    reps = (needed // len(comment_line)) + 1
    return (comment_line * reps) + raw


# ---------------------------------------------------------------------------
# F03 — Staged Uploads (Single & Multi-Floor upload_ids_json) (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
def test_f03_init_staged_upload_returns_local_chunked_contract(api_client: TestClient) -> None:
    """POST /v1/uploads/init returns local_chunked contract with 32-hex ID & size bounds."""
    resp = api_client.post(
        "/v1/uploads/init",
        headers={"X-Tenant-ID": "f03-init-tenant"},
        json={
            "filename": "villa_ground_floor.dxf",
            "size_bytes": 524_288,
            "content_type": "application/octet-stream",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mode"] == "local_chunked"
    assert _HEX32_RE.match(body["upload_id"]), f"Bad upload_id format: {body['upload_id']!r}"
    assert body["tenant_id"] == "f03-init-tenant"
    assert body["filename"] == "villa_ground_floor.dxf"
    assert body["chunk_size_bytes"] == 8_388_608
    assert body["max_bytes"] == 104_857_600
    assert body["method"] == "PUT"
    assert body["upload_url"] == f"/v1/uploads/{body['upload_id']}/chunk"
    assert body["expires_in_seconds"] == 900


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
def test_f03_multichunk_sequential_upload_ge_256kib(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Sequential PUT chunks >= 256 KiB track cumulative bytes_received and final complete=True."""
    dxf_path = build_minimal_house_dxf(tmp_path / "house_256k.dxf")
    payload = _pad_dxf_to_min_bytes(dxf_path, min_bytes=270_000)
    assert len(payload) >= 262_144

    headers = {"X-Tenant-ID": "f03-chunk-tenant"}
    init_resp = api_client.post(
        "/v1/uploads/init",
        headers=headers,
        json={"filename": "house_256k.dxf", "size_bytes": len(payload)},
    )
    assert init_resp.status_code == 200, init_resp.text
    upload_id = init_resp.json()["upload_id"]

    split = 140_000
    part0, part1 = payload[:split], payload[split:]

    r0 = api_client.put(
        f"/v1/uploads/{upload_id}/chunk",
        params={"chunk_index": 0},
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=part0,
    )
    assert r0.status_code == 200, r0.text
    b0 = r0.json()
    assert b0["chunk_index"] == 0
    assert b0["bytes_received"] == len(part0)
    assert b0["expected_bytes"] == len(payload)
    assert b0["complete"] is False

    r1 = api_client.put(
        f"/v1/uploads/{upload_id}/chunk",
        params={"chunk_index": 1},
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=part1,
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["chunk_index"] == 1
    assert b1["bytes_received"] == len(payload)
    assert b1["expected_bytes"] == len(payload)
    assert b1["complete"] is True


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
def test_f03_solve_staged_dxf_preview_matches_direct_multipart(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """Solving a staged DXF via upload_id matches direct multipart upload identically."""
    dxf_path = build_minimal_house_dxf(tmp_path / "house_parity.dxf")
    payload = dxf_path.read_bytes()
    headers = {"X-Tenant-ID": "f03-parity-tenant"}

    upload_id = stage_file_via_api(
        api_client,
        "house_parity.dxf",
        payload,
        headers=headers,
        chunk_size=max(4096, len(payload) // 2),
    )

    staged_resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": upload_id},
    )
    direct_resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        files={"file": ("house_parity.dxf", payload, "application/dxf")},
    )
    assert staged_resp.status_code == 200, staged_resp.text
    assert direct_resp.status_code == 200, direct_resp.text

    staged_env = SolvePreviewEnvelope.model_validate_json(staged_resp.content)
    direct_env = SolvePreviewEnvelope.model_validate_json(direct_resp.content)
    assert compute_overrides_parity_digest(staged_env.result) == compute_overrides_parity_digest(
        direct_env.result
    )
    assert staged_env.floorplan_svg == direct_env.floorplan_svg


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
def test_f03_inspect_layers_of_staged_dxf(api_client: TestClient, tmp_path: Path) -> None:
    """POST /v1/dxf/layers accepts staged upload_id and lists architectural layers."""
    dxf_path = build_minimal_house_dxf(tmp_path / "layers_check.dxf")
    headers = {"X-Tenant-ID": "f03-layers-tenant"}
    upload_id = stage_file_via_api(
        api_client,
        "layers_check.dxf",
        dxf_path.read_bytes(),
        headers=headers,
    )

    resp = api_client.post("/v1/dxf/layers", headers=headers, data={"upload_id": upload_id})
    assert resp.status_code == 200, resp.text
    parsed = DxfLayersResponse.model_validate_json(resp.content)
    assert parsed.tenant_id == "f03-layers-tenant"
    assert parsed.filename == "layers_check.dxf"
    names = {layer.layer_name for layer in parsed.layers}
    assert {"A-ROOMS", "A-WALL", "A-TEXT"}.issubset(names)
    assert all(layer.entity_count >= 1 for layer in parsed.layers if layer.layer_name in names)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f03
def test_f03_delete_staged_upload_returns_deleted_and_blocks_solve(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """DELETE /v1/uploads/{id} deletes staged payload so subsequent solve returns 404."""
    dxf_path = build_minimal_house_dxf(tmp_path / "delete_me.dxf")
    headers = {"X-Tenant-ID": "f03-delete-tenant"}
    upload_id = stage_file_via_api(
        api_client,
        "delete_me.dxf",
        dxf_path.read_bytes(),
        headers=headers,
    )

    del_resp = api_client.delete(f"/v1/uploads/{upload_id}", headers=headers)
    assert del_resp.status_code == 200, del_resp.text
    del_body = del_resp.json()
    assert del_body["upload_id"] == upload_id
    assert del_body["deleted"] is True

    solve_resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers=headers,
        data={"upload_id": upload_id},
    )
    assert solve_resp.status_code == 404


@pytest.mark.feature_f03
def test_f03_multifloor_staged_upload_via_upload_ids_json(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """POST /v1/solve/dxf/multifloor accepts upload_ids_json matching multipart GF/1F preview."""
    gf_path = build_minimal_house_dxf(tmp_path / "floor_gf.dxf", floor_label="GF")
    f1_path = build_minimal_house_dxf(tmp_path / "floor_1f.dxf", floor_label="1F")
    gf_bytes = gf_path.read_bytes()
    f1_bytes = f1_path.read_bytes()
    headers = {"X-Tenant-ID": "f03-multifloor-tenant"}

    uid_gf = stage_file_via_api(api_client, "floor_gf.dxf", gf_bytes, headers=headers)
    uid_1f = stage_file_via_api(api_client, "floor_1f.dxf", f1_bytes, headers=headers)

    staged_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        headers=headers,
        data={
            "upload_ids_json": json.dumps([uid_gf, uid_1f]),
            "floors_json": json.dumps(["GF", "1F"]),
            "submain_lengths_json": json.dumps({"GF": 5.0, "1F": 12.0}),
        },
    )
    assert staged_resp.status_code == 200, staged_resp.text

    direct_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        headers=headers,
        files=[
            ("files", ("floor_gf.dxf", gf_bytes, "application/dxf")),
            ("files", ("floor_1f.dxf", f1_bytes, "application/dxf")),
        ],
        data={
            "floors_json": json.dumps(["GF", "1F"]),
            "submain_lengths_json": json.dumps({"GF": 5.0, "1F": 12.0}),
        },
    )
    assert direct_resp.status_code == 200, direct_resp.text

    staged_env = SolvePreviewEnvelope.model_validate_json(staged_resp.content)
    direct_env = SolvePreviewEnvelope.model_validate_json(direct_resp.content)
    assert staged_env.floors == ["GF", "1F"]
    assert set(staged_env.floor_sheets.keys()) == {"GF", "1F"}
    assert compute_overrides_parity_digest(staged_env.result) == compute_overrides_parity_digest(
        direct_env.result
    )


# ---------------------------------------------------------------------------
# F05 — Incremental Session Re-Solve & DesignOverrides S0-S6 Parity (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f05
def test_f05_s0_repeated_dxf_solve_deterministic_parity(tmp_path: Path) -> None:
    """Repeated run_phase2_pipeline(dxf_path) yields exact cold-vs-warm S0 parity."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s0_house.dxf")
    cold = run_phase2_pipeline(dxf_path, project_name="S0-Cold-Run")
    warm_1 = run_phase2_pipeline(dxf_path, project_name="S0-Warm-Run")
    warm_2 = run_phase2_pipeline(dxf_path, project_name="S0-Warm-Run")

    digest_cold = compute_overrides_parity_digest(cold)
    assert compute_overrides_parity_digest(warm_1) == digest_cold
    assert compute_overrides_parity_digest(warm_2) == digest_cold
    assert len(warm_2.design.circuits) >= 5
    assert len(warm_2.spatial.devices) >= 10


@pytest.mark.baseline_smoke
@pytest.mark.feature_f05
def test_f05_s1_room_type_and_eac_profile_override_parity(tmp_path: Path) -> None:
    """S1 overrides (room_type_overrides + eac_profile) match fresh cold solve identically."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s1_house.dxf")
    base = run_phase2_pipeline(dxf_path, project_name="S1-Base")
    bedroom = next(r for r in base.design.building.rooms if r.normalized_type == RoomType.BEDROOM)

    overrides = DesignOverrides(
        room_type_overrides={bedroom.id: RoomType.UTILITY},
        eac_profile=EacProfile.EAC_18TH_A2,
    )
    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S1-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S1-Cold-Fresh")

    assert warm.design.eac_compliance.bathroom_socket_exclusion_m == pytest.approx(2.5)
    updated_room = next(r for r in warm.design.building.rooms if r.id == bedroom.id)
    assert updated_room.normalized_type == RoomType.UTILITY
    assert compute_overrides_parity_digest(warm) == compute_overrides_parity_digest(cold)


@pytest.mark.feature_f05
def test_f05_s2_db_location_and_ceiling_override_parity(tmp_path: Path) -> None:
    """S2 overrides (db_location_override_mm + room_ceiling_overrides_mm) match cold solve."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s2_house.dxf")
    base = run_phase2_pipeline(dxf_path, project_name="S2-Base")
    living = next(
        r for r in base.design.building.rooms if r.normalized_type == RoomType.LIVING_ROOM
    )
    new_db = Point2D(x_mm=8400.0, y_mm=5250.0)
    overrides = DesignOverrides(
        db_location_override_mm=new_db,
        room_ceiling_overrides_mm={living.id: 3400.0},
    )

    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S2-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S2-Cold-Fresh")

    assert warm.design.building.db_anchor.location_mm == new_db
    living_after = next(r for r in warm.design.building.rooms if r.id == living.id)
    assert living_after.ceiling_height_mm == pytest.approx(3400.0)
    assert compute_overrides_parity_digest(warm) == compute_overrides_parity_digest(cold)
    assert warm.spatial.total_conduit_m != base.spatial.total_conduit_m


@pytest.mark.baseline_smoke
@pytest.mark.feature_f05
def test_f05_s3_move_add_delete_devices_override_parity(tmp_path: Path) -> None:
    """S3 overrides (moved, custom, deleted devices) update count, routes & flags like cold run."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s3_house.dxf")
    base = run_phase2_pipeline(dxf_path, project_name="S3-Base")
    sockets = [d for d in base.spatial.devices if "socket" in str(d.device_type).lower()]
    assert len(sockets) >= 2
    move_dev, del_dev = sockets[0], sockets[1]
    living = next(
        r for r in base.design.building.rooms if r.normalized_type == RoomType.LIVING_ROOM
    )

    moved_pt = Point2D(x_mm=move_dev.location_mm.x_mm + 250.0, y_mm=move_dev.location_mm.y_mm)
    overrides = DesignOverrides(
        moved_devices_mm={move_dev.device_id: moved_pt},
        deleted_device_ids=[del_dev.device_id],
        custom_devices=[
            CustomDeviceSpec(
                device_id="CUST-SKT-1",
                room_id=living.id,
                device_type="socket_twin",
                x_mm=1500.0,
                y_mm=200.0,
                label="EXTRA SKT",
            )
        ],
    )
    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S3-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S3-Cold-Fresh")

    dev_map = {d.device_id: d for d in warm.spatial.devices}
    assert del_dev.device_id not in dev_map
    assert "CUST-SKT-1" in dev_map
    assert dev_map[move_dev.device_id].location_mm == moved_pt
    assert len(warm.spatial.devices) == len(base.spatial.devices)

    flag_codes = {f.code for f in warm.spatial.flags}
    assert {
        "DEVICE_MOVED_BY_ENGINEER",
        "DEVICE_DELETED_BY_ENGINEER",
        "DEVICE_ADDED_BY_ENGINEER",
    }.issubset(flag_codes)
    assert compute_overrides_parity_digest(warm) == compute_overrides_parity_digest(cold)


@pytest.mark.feature_f05
def test_f05_s4_earthing_ambient_and_overhead_supply_parity(tmp_path: Path) -> None:
    """S4 overrides (earthing, ambient temp, overhead supply_connection_type) match cold solve."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s4_house.dxf")
    _ = run_phase2_pipeline(dxf_path, project_name="S4-Base")

    overrides = DesignOverrides(
        earthing_system=EarthingSystem.TN_S,
        ambient_temp_c=45,
        eac_metadata=EacProjectMetadata(supply_connection_type="overhead"),
    )
    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S4-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S4-Cold-Fresh")

    assert warm.design.earthing_system == EarthingSystem.TN_S
    assert warm.design.eac_metadata is not None
    assert warm.design.eac_metadata.supply_connection_type == "overhead"
    assert all(c.spec.ambient_temp_c >= 45 for c in warm.design.circuits)
    assert compute_overrides_parity_digest(warm) == compute_overrides_parity_digest(cold)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f05
def test_f05_s5_boq_rates_and_per_point_preserves_circuits_and_devices(tmp_path: Path) -> None:
    """S5 overrides recalculate BOQ totals while leaving circuits & spatial devices identical."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s5_house.dxf")
    base = run_phase2_pipeline(dxf_path, project_name="S5-Base")

    overrides = DesignOverrides(
        boq_pricing_mode="cyprus_per_point",
        boq_rate_overrides=BoqRateOverrides(
            cable_eur_per_m={"1.5": 4.25, "2.5": 6.10},
            vat_rate=0.19,
        ),
    )
    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S5-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S5-Cold-Fresh")

    base_d = compute_overrides_parity_digest(base)
    warm_d = compute_overrides_parity_digest(warm)
    cold_d = compute_overrides_parity_digest(cold)

    assert warm_d == cold_d
    assert warm_d["boq_pricing_mode"] == "cyprus_per_point"
    assert warm_d["boq_grand_total_eur"] is not None and warm_d["boq_grand_total_eur"] > 0.0
    assert warm_d["boq_grand_total_eur"] != base_d["boq_grand_total_eur"]
    assert warm_d["circuits"] == base_d["circuits"]
    assert warm_d["devices"] == base_d["devices"]
    assert warm_d["total_conduit_m"] == base_d["total_conduit_m"]


@pytest.mark.baseline_smoke
@pytest.mark.feature_f05
def test_f05_s6_rotation_only_updates_angle_flag_and_preserves_circuits(tmp_path: Path) -> None:
    """S6 rotation-only sets wall_angle_deg, rotation_is_manual=True & dual review flags."""
    dxf_path = build_minimal_house_dxf(tmp_path / "s6_house.dxf")
    base = run_phase2_pipeline(dxf_path, project_name="S6-Base")
    target = base.spatial.devices[0]
    desired_angle = round((target.wall_angle_deg + 90.0) % 360.0, 1)

    overrides = DesignOverrides(device_rotation_overrides_deg={target.device_id: desired_angle})
    warm = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S6-Base")
    cold = run_phase2_pipeline(dxf_path, overrides=overrides, project_name="S6-Cold-Fresh")

    rot_dev = next(d for d in warm.spatial.devices if d.device_id == target.device_id)
    assert rot_dev.wall_angle_deg == pytest.approx(desired_angle)
    assert rot_dev.rotation_is_manual is True

    spatial_rot = [f for f in warm.spatial.flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    design_rot = [f for f in warm.design.review_flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    assert len(spatial_rot) == 1
    assert len(design_rot) == 1
    for flag in (spatial_rot[0], design_rot[0]):
        assert flag.severity == ReviewSeverity.INFO
        assert flag.category == "geometry"
        assert flag.requires_etek_signoff is True
        assert target.device_id in flag.message

    base_d = compute_overrides_parity_digest(base)
    warm_d = compute_overrides_parity_digest(warm)
    assert warm_d == compute_overrides_parity_digest(cold)
    assert warm_d["circuits"] == base_d["circuits"]
    assert warm_d["boq_grand_total_eur"] == base_d["boq_grand_total_eur"]
    assert warm_d["total_conduit_m"] == base_d["total_conduit_m"]
