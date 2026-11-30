"""Unit & API tests for CyElec Workbench v2 interactive CAD overrides, SVG tags & Knowledge DB."""

from __future__ import annotations

from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.models.building import BenchmarkTemplate, Point2D
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitOverride,
    CustomDeviceSpec,
    DesignOverrides,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.sld import render_sld_svg
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_interactive_cad_device_and_ceiling_overrides() -> None:
    """Verify custom devices, moves, deletions, circuit reassignments & ceiling overrides."""
    building = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    base = run_phase2_pipeline(building)

    first_room = building.rooms[0]
    sockets = [d for d in base.spatial.devices if d.device_type.value == "socket_twin"]
    assert len(sockets) >= 2
    dev_to_delete = sockets[0]
    dev_to_move = sockets[1]
    lighting_cid = next(
        c.spec.circuit_id for c in base.design.circuits if c.spec.category.value == "lighting"
    )
    power_cid = next(
        c.spec.circuit_id
        for c in base.design.circuits
        if c.spec.category.value in ("socket_ring", "socket_radial")
    )

    centroid = first_room.centroid_mm()
    overrides = DesignOverrides(
        room_ceiling_overrides_mm={first_room.id: 3400.0},
        deleted_device_ids=[dev_to_delete.device_id],
        moved_devices_mm={
            dev_to_move.device_id: Point2D(x_mm=centroid.x_mm + 200.0, y_mm=centroid.y_mm)
        },
        custom_devices=[
            CustomDeviceSpec(
                device_id="CUST_EM_1",
                room_id="",
                device_type="emergency_luminaire",
                x_mm=centroid.x_mm,
                y_mm=centroid.y_mm,
                circuit_id=lighting_cid,
                label="Custom EM",
            ),
            CustomDeviceSpec(
                device_id="CUST_SOCK_1",
                room_id=first_room.id,
                device_type="socket_twin",
                x_mm=centroid.x_mm + 350.0,
                y_mm=centroid.y_mm,
                circuit_id=power_cid,
            ),
        ],
        device_circuit_overrides={dev_to_move.device_id: power_cid},
        circuit_overrides={
            lighting_cid: CircuitOverride(
                circuit_id=lighting_cid,
                breaker_in_a=10,
                breaker_curve=BreakerCurve.C,
                cable_mm2=2.5,
            )
        },
    )
    edited = run_phase2_pipeline(building, overrides=overrides)

    # Room ceiling height updated
    updated_room = next(r for r in edited.design.building.rooms if r.id == first_room.id)
    assert updated_room.ceiling_height_mm == 3400.0

    dev_map = {d.device_id: d for d in edited.spatial.devices}
    assert dev_to_delete.device_id not in dev_map
    assert dev_to_move.device_id in dev_map
    assert abs(dev_map[dev_to_move.device_id].location_mm.x_mm - (centroid.x_mm + 200.0)) < 1e-3
    assert dev_map[dev_to_move.device_id].circuit_id == power_cid

    assert "CUST_EM_1" in dev_map
    assert dev_map["CUST_EM_1"].room_id == first_room.id
    assert dev_map["CUST_EM_1"].circuit_id == lighting_cid
    assert "CUST_SOCK_1" in dev_map
    assert dev_map["CUST_SOCK_1"].circuit_id == power_cid

    # Circuit override honored cleanly
    solved_light = next(c for c in edited.design.circuits if c.spec.circuit_id == lighting_cid)
    assert solved_light.breaker_in_a == 10
    assert solved_light.breaker_curve == BreakerCurve.C
    assert solved_light.cable_mm2 == 2.5

    # Auditable ETEK review flags recorded
    flag_codes = {f.code for f in edited.design.review_flags}
    assert "ROOM_CEILING_OVERRIDDEN" in flag_codes
    assert "DEVICE_DELETED_BY_ENGINEER" in flag_codes
    assert "DEVICE_MOVED_BY_ENGINEER" in flag_codes
    assert "DEVICE_ADDED_BY_ENGINEER" in flag_codes
    assert "DEVICE_CIRCUIT_OVERRIDDEN" in flag_codes


def test_floorplan_and_sld_semantic_svg_layer_and_entity_tags() -> None:
    """Rendered SVGs must expose semantic data-layer, data-device-id and data-circuit-id tags."""
    building = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    result = run_phase2_pipeline(building)

    fp_svg = render_floorplan_svg(result, discipline="combined")
    for layer in (
        "rooms",
        "walls",
        "openings",
        "conduits",
        "lighting",
        "power",
        "labels",
        "legend",
    ):
        assert f'data-layer="{layer}"' in fp_svg, f"Missing data-layer={layer}"
    assert 'data-device-id="' in fp_svg
    assert 'data-device-type="' in fp_svg
    assert 'data-circuit-id="' in fp_svg
    assert 'data-board-id="' in fp_svg

    hm_svg = render_floorplan_svg(result, discipline="lighting", show_lux_heatmap=True)
    assert 'data-layer="heatmap"' in hm_svg

    sld_svg = render_sld_svg(result.design)
    first_cid = result.design.circuits[0].spec.circuit_id
    assert f'data-circuit-id="{first_cid}"' in sld_svg
    assert 'data-board-id="' in sld_svg


def test_knowledge_db_api_endpoints(tmp_path) -> None:
    """Test GET /v1/knowledge/search, /room/{room_type}, and /references routes."""
    app = create_app(db_path=tmp_path / "kb_test.db")
    client = TestClient(app)

    r_search = client.get("/v1/knowledge/search", params={"q": "bathroom shaver", "limit": 5})
    assert r_search.status_code == 200
    body = r_search.json()
    assert body["total"] >= 1
    assert len(body["hits"]) >= 1
    assert len(body["references"]) >= 1

    r_room = client.get("/v1/knowledge/room/bathroom")
    assert r_room.status_code == 200
    rb = r_room.json()
    assert rb["room_type"] == "bathroom"
    assert rb["provision"]["shaver_socket_required"] is True
    assert len(rb["references"]) >= 1

    r_missing = client.get("/v1/knowledge/room/nonexistent_room")
    assert r_missing.status_code == 404

    r_refs = client.get("/v1/knowledge/references")
    assert r_refs.status_code == 200
    assert len(r_refs.json()["references"]) >= 10
