"""Backend & API tests for Issue #6: full editable distribution tree overrides."""

from __future__ import annotations

from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.models.building import BenchmarkTemplate
from cyelec.models.electrical import (
    BreakerCurve,
    CircuitCategory,
    CircuitOverride,
    CircuitTopology,
    CustomCircuitSpec,
    CustomSubBoardSpec,
    DesignOverrides,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_custom_subboard_custom_circuits_and_circuit_edits() -> None:
    """Adding SDB-SPA + custom 3P loads + editing method/material/board solves end-to-end."""
    building = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    base = run_phase2_pipeline(building)
    victim_cid = base.design.circuits[-1].spec.circuit_id
    edited_cid = base.design.circuits[0].spec.circuit_id

    overrides = DesignOverrides(
        custom_sub_boards=[
            CustomSubBoardSpec(
                board_id="SDB-SPA",
                floor="GF",
                parent_board_id="DB1",
                submain_length_m=18.0,
                is_three_phase=True,
                installation_method="D",
                conductor_material="copper",
            )
        ],
        custom_circuits=[
            CustomCircuitSpec(
                circuit_id="C-SPA",
                board_id="SDB-SPA",
                description="Outdoor Hydro-Spa / Jacuzzi 3P Heater & Pump",
                category=CircuitCategory.OTHER,
                topology=CircuitTopology.RADIAL,
                connected_load_w=7200.0,
                diversity_factor=1.0,
                power_factor=0.90,
                is_three_phase=True,
                length_m=24.0,
                installation_method="D",
                insulation_type="xlpe_90c",
                conductor_material="copper",
                motor_starting_mode="soft_start",
                preferred_curve=BreakerCurve.C,
                rcd_protected=True,
                rcd_idn_ma=30,
            ),
            CustomCircuitSpec(
                circuit_id="C-UPS",
                board_id="DB1",
                description="Home Server Rack Online UPS 3P",
                category=CircuitCategory.OTHER,
                topology=CircuitTopology.RADIAL,
                connected_load_w=4500.0,
                is_three_phase=True,
                length_m=16.0,
                installation_method="E",
                insulation_type="xlpe_90c",
                harmonic_3rd_pct=25.0,
                preferred_curve=BreakerCurve.C,
            ),
        ],
        deleted_circuit_ids=[victim_cid],
        circuit_overrides={
            edited_cid: CircuitOverride(
                circuit_id=edited_cid,
                board_id="SDB-SPA",
                description="Renamed Spa Zone Lighting",
                connected_load_w=1200.0,
                installation_method="C",
                insulation_type="fp_cwz",
            )
        },
    )
    res = run_phase2_pipeline(building, overrides=overrides)
    cids = {c.spec.circuit_id for c in res.design.circuits}
    assert "C-SPA" in cids
    assert "C-UPS" in cids
    assert victim_cid not in cids

    spa = next(c for c in res.design.circuits if c.spec.circuit_id == "C-SPA")
    assert spa.spec.board_id == "SDB-SPA"
    assert spa.overall_pass is True
    assert spa.insulation_type == "xlpe_90c"
    assert spa.starting_vd_pct is not None and spa.starting_vd_pass is True

    ups = next(c for c in res.design.circuits if c.spec.circuit_id == "C-UPS")
    assert ups.ch_harmonic < 1.0  # 25% 3rd harmonic derating active

    edited = next(c for c in res.design.circuits if c.spec.circuit_id == edited_cid)
    assert edited.spec.board_id == "SDB-SPA"
    assert edited.spec.description == "Renamed Spa Zone Lighting"
    assert edited.insulation_type == "fp_cwz"

    # Sub-main & DIN-rail board layout generated for custom SDB-SPA
    sm_ids = {sm.board_id for sm in res.design.sub_mains}
    assert "SDB-SPA" in sm_ids
    din_ids = {b.board_id for b in res.design.din_rail_boards}
    assert "SDB-SPA" in din_ids

    flag_codes = {f.code for f in res.design.review_flags}
    assert "CUSTOM_SUBBOARD_ADDED" in flag_codes
    assert "CUSTOM_CIRCUIT_ADDED" in flag_codes
    assert "CIRCUIT_DELETED_BY_ENGINEER" in flag_codes


def test_delete_subboard_reparents_circuits_and_switch_group_override() -> None:
    """Deleting a floor sub-board re-parents circuits cleanly; switch group override updates SVG."""
    building = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY)
    base = run_phase2_pipeline(building)
    first_lum = next(d for d in base.spatial.devices if d.device_type == DeviceType.LUMINAIRE)

    overrides = DesignOverrides(
        deleted_sub_board_ids=["DB-1F"],
        switch_group_overrides={first_lum.device_id: "c"},
    )
    res = run_phase2_pipeline(building, overrides=overrides)
    assert all(sb.board_id != "DB-1F" for sb in res.design.building.sub_boards)
    assert all(c.spec.board_id != "DB-1F" for c in res.design.circuits)

    updated_lum = next(d for d in res.spatial.devices if d.device_id == first_lum.device_id)
    assert updated_lum.switch_group == "c"
    svg_e101 = render_floorplan_svg(res, discipline="lighting")
    assert "(c)" in svg_e101


def test_api_benchmark_preview_accepts_editable_tree_overrides() -> None:
    """POST /v1/solve/benchmark/preview accepts custom_sub_boards & custom_circuits JSON."""
    app = create_app()
    client = TestClient(app)
    resp = client.post(
        "/v1/solve/benchmark/apartment_3bed",
        json={
            "custom_sub_boards": [
                {
                    "board_id": "SDB-ANNEX",
                    "floor": "GF",
                    "parent_board_id": "DB1",
                    "submain_length_m": 15.0,
                    "is_three_phase": False,
                    "installation_method": "C",
                    "conductor_material": "copper",
                }
            ],
            "custom_circuits": [
                {
                    "circuit_id": "C-WORK",
                    "board_id": "SDB-ANNEX",
                    "description": "Garden Studio Dedicated Power",
                    "category": "other",
                    "topology": "radial",
                    "connected_load_w": 3200.0,
                    "length_m": 18.0,
                    "installation_method": "C",
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    cids = {c["spec"]["circuit_id"] for c in payload["result"]["design"]["circuits"]}
    assert "C-WORK" in cids
    assert "SDB-ANNEX" in payload["sld_svg"]
