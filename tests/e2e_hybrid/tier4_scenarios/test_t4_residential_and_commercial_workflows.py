"""Tier 4 end-user application scenarios S01-S05 (residential, villa, block, office, multifloor)."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import ezdxf
import ifcopenshell
import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    E201_BUSBAR_LABELS,
    EAC_BANNED_REGEX,
    GOLDEN_PATH,
    assert_no_pass_or_egkrito_stamps,
    assert_owasp_headers,
    assert_svg_well_formed,
    build_minimal_house_dxf,
    check_dxf_zero_audit_errors,
    compute_overrides_parity_digest,
    count_heatmap_rects,
    count_stacked_devices_lt_mm,
    extract_svg_colours,
    inspect_pdf_metrics,
    is_non_greyscale_hex,
    stage_file_via_api,
)

from cyelec.api.schemas import SolvePreviewEnvelope
from cyelec.api.staged_uploads import LocalStagedUploadStore
from cyelec.models.building import BenchmarkTemplate, BuildingModel, BuildingType, Point2D
from cyelec.models.electrical import (
    CircuitOverride,
    DesignOverrides,
    PhaseAssignment,
)
from cyelec.models.spatial import DeviceType, Phase2DesignResult
from cyelec.pipeline import resolve_containment_grouping_mode, run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.cyprus_sheets import (
    render_roof_solar_tanks_svg,
    should_render_roof_solar_sheet,
)
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.eac_pack import build_submission_zip, write_deliverables_manifest
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.ifc_export import export_electrical_ifc
from cyelec.render.label_layout import count_svg_text_bbox_overlaps, find_svg_text_bbox_overlaps
from cyelec.render.layout_dxf import (
    export_discipline_layout_dxfs,
    export_electrical_layout_dxf,
)
from cyelec.render.pdf_export import export_svg_sheet_to_pdf
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.sld import render_sld_svg
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.saas.revisions import RevisionDiff
from cyelec.saas.store import UsageSummary, WorkspaceStore
from cyelec.synth.benchmarks import generate_benchmark_dxf

pytestmark = pytest.mark.tier4

_UTC_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_STAGED_MIN_BYTES = 262_144  # 256 KiB
_EXPECTED_PSETS = frozenset(
    {
        "Pset_CyElecBoard",
        "Pset_CyElecCircuit",
        "Pset_CyElecConduit",
        "Pset_CyElecDevice",
        "Pset_CyElecSpace",
    }
)


def _norm_svg(svg: str) -> str:
    return _UTC_TS_RE.sub("2026-01-01T00:00:00Z", svg)


def _pad_dxf_over_256kib(raw: bytes, min_bytes: int = _STAGED_MIN_BYTES + 8_192) -> bytes:
    if len(raw) >= min_bytes:
        return raw
    comment = b"999\r\n" + (b"CYELEC_T4_MULTIFLOOR_PADDING_" * 4) + b"\r\n"
    reps = ((min_bytes - len(raw)) // len(comment)) + 1
    return (comment * reps) + raw


def _find_device_attrs(svg: str, device_id: str) -> dict[str, str]:
    root = assert_svg_well_formed(svg)
    for elem in root.iter():
        if elem.attrib.get("data-device-id") == device_id:
            return dict(elem.attrib)
    raise AssertionError(f"data-device-id={device_id!r} not found in SVG")


def _non_busbar_overlaps(svg: str) -> list[tuple[str, str]]:
    bad: list[tuple[str, str]] = []
    for hit in find_svg_text_bbox_overlaps(svg):
        ta, tb = hit.text_a.strip(), hit.text_b.strip()
        if ta in E201_BUSBAR_LABELS and tb in E201_BUSBAR_LABELS:
            continue
        bad.append((ta, tb))
    return bad


def _assert_heatmap_group_contract(svg: str, label: str) -> None:
    root = assert_svg_well_formed(svg)
    groups = [
        elem
        for elem in root.iter()
        if (
            elem.tag.rsplit("}", 1)[-1] == "g"
            and "lux-heatmap" in elem.attrib.get("class", "").split()
        )
    ]
    assert len(groups) >= 1, f"{label}: missing <g class='lux-heatmap'>"
    assert any(g.attrib.get("data-layer") == "heatmap" for g in groups), (
        f"{label}: missing data-layer='heatmap' attribute on .lux-heatmap group"
    )
    rect_cnt = count_heatmap_rects(svg)
    assert rect_cnt > 20, f"{label}: expected > 20 merged heatmap <rect>s, got {rect_cnt}"
    assert "500+ lx" in svg, f"{label}: missing '500+ lx' colourbar label"


def _assert_golden_circuits_exact(
    p2: Phase2DesignResult, golden_scenario: dict[str, Any], name: str
) -> None:
    actual = [
        (
            c.spec.circuit_id,
            c.spec.board_id,
            c.spec.category.value,
            c.phase.value,
            c.breaker_in_a,
            c.breaker_curve.value,
            c.cable_mm2,
            c.cpc_mm2,
            round(c.spec.length_m, 2),
            round(c.voltage_drop_pct, 2),
            c.overall_pass,
        )
        for c in p2.design.circuits
    ]
    expected = [
        (
            c["circuit_id"],
            c["board_id"],
            c["category"],
            c["phase"],
            c["breaker_in_a"],
            c["breaker_curve"],
            c["cable_mm2"],
            c["cpc_mm2"],
            c["length_m"],
            c["voltage_drop_pct"],
            c["overall_pass"],
        )
        for c in golden_scenario["circuits"]
    ]
    assert actual == expected, f"{name}: circuit table drifted from golden_baselines.json"


# ---------------------------------------------------------------------------
# S01 — apartment_3bed Full Residential Lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
@pytest.mark.feature_f02
@pytest.mark.feature_f04
@pytest.mark.feature_f05
@pytest.mark.feature_f08
@pytest.mark.feature_f09
def test_s01_apartment_3bed_full_residential_lifecycle(
    api_client: TestClient,
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """S01: GZip ?sheets=active preview -> lazy ETag/304 -> S6+S3 overrides -> PDF/XLSX/ZIP."""
    headers = {
        "X-Tenant-ID": "s01-residential",
        "Accept-Encoding": "gzip",
        "X-Forwarded-Proto": "https",
        "X-Request-ID": "s01-apt3-trace",
    }

    # 1. Compressed active-sheet preview
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={},
    )
    assert resp.status_code == 200, resp.text
    assert "gzip" in resp.headers.get("content-encoding", "").lower()
    assert_owasp_headers(resp.headers, expect_https=True, expect_api_csp=True)
    assert resp.headers.get("x-request-id") == "s01-apt3-trace"

    env = SolvePreviewEnvelope.model_validate_json(resp.content)
    body = resp.json()
    token = body.get("preview_token", "")
    assert token, "S01 requires non-empty preview_token on ?sheets=active"
    available = body.get("available_sheets", [])
    for sheet_id in ("combined", "lighting", "power", "heatmap", "elv", "sld"):
        assert sheet_id in available, f"Missing {sheet_id!r} in available_sheets={available}"
    assert len(env.result.design.building.rooms) == 11
    assert len(env.result.design.circuits) == 21
    assert_svg_well_formed(env.floorplan_svg)

    # 2. Lazy fetch of lighting, power, heatmap & SLD + ETag / 304 revalidation
    etags: dict[str, str] = {}
    for sheet_id in ("lighting", "power", "heatmap", "sld"):
        sr = api_client.get(f"/v1/preview/{token}/sheets/{sheet_id}", headers=headers)
        assert sr.status_code == 200, f"Lazy sheet {sheet_id} failed: {sr.status_code} {sr.text}"
        assert "image/svg+xml" in sr.headers.get("content-type", "").lower()
        etag = sr.headers.get("etag", "")
        assert etag, f"Missing ETag on lazy sheet {sheet_id}"
        cc = sr.headers.get("cache-control", "").lower()
        assert "private" in cc and "immutable" in cc
        assert_svg_well_formed(sr.text)
        assert_no_pass_or_egkrito_stamps(sr.text, f"S01 lazy {sheet_id}")
        vivid = {c for c in extract_svg_colours(sr.text) if is_non_greyscale_hex(c)}
        assert len(vivid) >= 3, f"S01 lazy {sheet_id} not in full colour"
        if sheet_id == "heatmap":
            _assert_heatmap_group_contract(sr.text, "S01 lazy heatmap")
        etags[sheet_id] = etag

    reval = api_client.get(
        f"/v1/preview/{token}/sheets/lighting",
        headers={**headers, "If-None-Match": etags["lighting"]},
    )
    assert reval.status_code == 304 and reval.content == b""

    # 3. Live S6 rotation-only override -> fresh token & rotated lazy SVG
    target_dev = next(
        d for d in env.result.spatial.devices if d.device_type == DeviceType.SOCKET_TWIN
    )
    new_ang = round((target_dev.wall_angle_deg + 90.0) % 360.0, 1)
    rot_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={"device_rotation_overrides_deg": {target_dev.device_id: new_ang}},
    )
    assert rot_resp.status_code == 200, rot_resp.text
    rot_token = rot_resp.json().get("preview_token", "")
    assert rot_token and rot_token != token
    rot_env = SolvePreviewEnvelope.model_validate_json(rot_resp.content)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rot_env.result.spatial.flags)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rot_env.result.design.review_flags)
    assert rot_env.result.spatial.total_conduit_m == pytest.approx(
        env.result.spatial.total_conduit_m, abs=1e-6
    )

    rot_power = api_client.get(f"/v1/preview/{rot_token}/sheets/power", headers=headers)
    assert rot_power.status_code == 200
    attrs = _find_device_attrs(rot_power.text, target_dev.device_id)
    assert float(attrs["data-wall-angle"]) == pytest.approx(new_ang, abs=0.1)
    assert attrs.get("data-rot-manual") == "1"

    # 4. Combined S3 move + S6 rotation override -> exact parity vs cold Python pipeline solve
    moved_pt = Point2D(
        x_mm=round(target_dev.location_mm.x_mm + 120.0, 1),
        y_mm=round(target_dev.location_mm.y_mm + 80.0, 1),
    )
    combined_overrides = DesignOverrides(
        moved_devices_mm={target_dev.device_id: moved_pt},
        device_rotation_overrides_deg={target_dev.device_id: new_ang},
    )
    edit_resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed",
        headers=headers,
        json=combined_overrides.model_dump(mode="json", exclude_none=True),
    )
    assert edit_resp.status_code == 200, edit_resp.text
    edit_env = SolvePreviewEnvelope.model_validate_json(edit_resp.content)
    cold_res = run_phase2_pipeline(apartment_3bed_model, overrides=combined_overrides)
    assert compute_overrides_parity_digest(edit_env.result) == (
        compute_overrides_parity_digest(cold_res)
    )
    assert _norm_svg(edit_env.floorplan_svg) == _norm_svg(
        render_floorplan_svg(cold_res, discipline="combined")
    )

    # 5. Deliverable export: E-100 PDF + XLSX schedules + manifest + ZIP_STORED verification
    svg_path = tmp_path / "E100_combined_layout.svg"
    svg_path.write_text(edit_env.floorplan_svg, encoding="utf-8")
    pdf_path, flag = export_svg_sheet_to_pdf(svg_path, tmp_path / "E100_combined_layout.pdf")
    assert flag is None and pdf_path is not None and pdf_path.is_file()
    pdf_metrics = inspect_pdf_metrics(pdf_path)
    assert pdf_metrics["page_count"] == 1
    assert pdf_metrics["page_dims_mm"][0] == pytest.approx((420.0, 297.0), abs=0.5)
    assert pdf_metrics["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000
    assert_no_pass_or_egkrito_stamps(pdf_metrics["text_all"], "S01 E-100 PDF")

    sched_xlsx = export_load_schedule_xlsx(
        edit_env.result.design,
        tmp_path / "load_schedule.xlsx",
        spatial=edit_env.result.spatial,
    )
    tender_xlsx = export_tender_boq_10section_xlsx(
        edit_env.result.design,
        tmp_path / "tender_boq_10section.xlsx",
    )
    wb_sched = openpyxl.load_workbook(sched_xlsx, data_only=False)
    try:
        assert len(wb_sched.sheetnames) == 6
        assert wb_sched["Load Schedule"].freeze_panes == "C9"
    finally:
        wb_sched.close()
    wb_tender = openpyxl.load_workbook(tender_xlsx, data_only=False)
    try:
        assert len(wb_tender.sheetnames) == 3
    finally:
        wb_tender.close()

    deliverables = {
        "e100_combined_svg": svg_path,
        "e100_combined_pdf": pdf_path,
        "xlsx": sched_xlsx,
        "tender_boq_xlsx": tender_xlsx,
    }
    manifest_path = write_deliverables_manifest(
        edit_env.result, deliverables, tmp_path / "manifest.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    zip_files = {**deliverables, "manifest_json": manifest_path}
    out_zip = build_submission_zip(zip_files, tmp_path / "s01_pack.zip")
    with zipfile.ZipFile(out_zip, "r") as zf:
        infos = {info.filename: info for info in zf.infolist()}
        assert infos["E100_combined_layout.pdf"].compress_type == zipfile.ZIP_STORED
        assert infos["load_schedule.xlsx"].compress_type == zipfile.ZIP_STORED
        assert infos["tender_boq_10section.xlsx"].compress_type == zipfile.ZIP_STORED
        assert infos["E100_combined_layout.svg"].compress_type == zipfile.ZIP_DEFLATED
        assert infos["manifest.json"].compress_type == zipfile.ZIP_DEFLATED
        for entry in manifest["files"].values():
            raw = zf.read(entry["filename"])
            assert len(raw) == entry["bytes"]
            assert hashlib.sha256(raw).hexdigest() == entry["sha256"]


# ---------------------------------------------------------------------------
# S02 — villa_2storey Multi-Floor PV & EV Workflow
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f04
@pytest.mark.feature_f07
@pytest.mark.feature_f08
@pytest.mark.feature_f11
def test_s02_villa_2storey_multifloor_pv_ev_workflow(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """S02: 2-storey villa GF/1F sheets, MDB->DB-GF/DB-1F, E-105, E-106 PV/EV, heatmap & golden."""
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["villa_2storey"]

    # 1. Exact golden parity on DXF benchmark round-trip
    dxf_path = tmp_path / "villa_2storey.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, out_dxf=dxf_path)
    p2_golden = run_phase2_pipeline(dxf_path)
    assert p2_golden.design.building.total_floor_area_m2 == pytest.approx(golden["total_area_m2"])
    assert len(p2_golden.design.building.rooms) == golden["room_count"]
    assert p2_golden.design.eac_compliance.recommended_supply_tier == golden["supply_tier"]
    assert p2_golden.design.eac_compliance.recommended_main_breaker_a == golden["main_breaker_a"]
    assert len(p2_golden.design.circuits) == golden["circuit_count"]
    assert p2_golden.design.phase_balance is not None
    assert round(p2_golden.design.phase_balance.imbalance_pct, 2) == golden["imbalance_pct"]
    assert round(p2_golden.spatial.total_conduit_m, 2) == golden["total_conduit_m"]
    assert p2_golden.design.boq is not None
    assert round(p2_golden.design.boq.subtotal_eur, 2) == golden["boq_subtotal_eur"]
    assert round(p2_golden.design.boq.grand_total_eur, 2) == golden["boq_grand_total_eur"]
    assert len(p2_golden.design.sub_mains) == len(golden["sub_mains"]) == 2
    _assert_golden_circuits_exact(p2_golden, golden, "villa_2storey")

    # 2. HTTP full preview envelope for 2-storey villa (7.5 kVA PV + 7.4 kW EV)
    resp = api_client.post(
        "/v1/solve/benchmark/villa_2storey",
        headers={"X-Tenant-ID": "s02-villa"},
        json={},
    )
    assert resp.status_code == 200, resp.text
    env = SolvePreviewEnvelope.model_validate_json(resp.content)
    res = env.result
    assert res.design.building.pv_capacity_kva == pytest.approx(7.5)
    assert res.design.building.ev_charger_kw == pytest.approx(7.4)
    assert env.floors == ["GF", "1F"]
    assert {"DB-GF", "DB-1F"} == {sm.board_id for sm in res.design.sub_mains}
    assert all(sm.parent_board_id == "MDB" for sm in res.design.sub_mains)
    assert all(sm.overall_pass for sm in res.design.sub_mains)

    # 3. Per-floor discipline sheets (GF & 1F)
    expected_disc_keys = {"combined", "lighting", "heatmap", "power", "elv"}
    assert set(env.floor_sheets.keys()) == {"GF", "1F"}
    for flr in ("GF", "1F"):
        flr_map = env.floor_sheets[flr]
        assert expected_disc_keys.issubset(flr_map.keys()), f"{flr} missing keys: {flr_map.keys()}"
        for disc, svg in flr_map.items():
            assert_svg_well_formed(svg)
            assert_no_pass_or_egkrito_stamps(svg, f"villa {flr} {disc}")
            assert EAC_BANNED_REGEX.search(svg) is None, f"EAC banned term in villa {flr} {disc}"
        assert count_svg_text_bbox_overlaps(flr_map["lighting"]) == 0
        assert count_svg_text_bbox_overlaps(flr_map["power"]) == 0
        _assert_heatmap_group_contract(flr_map["heatmap"], f"villa {flr} heatmap")

    # 4. E-105 paired L+P, E-106 roof solar sheet (PV > 0), per-board SLDs & master heatmap
    assert should_render_roof_solar_sheet(res) is True
    for label, svg in (
        ("E-105 paired_lp_svg", env.paired_lp_svg),
        ("E-106 roof_solar_svg", env.roof_solar_svg),
        ("E-101 lighting_heatmap_svg", env.lighting_heatmap_svg),
    ):
        assert svg, f"Missing {label}"
        assert_svg_well_formed(svg)
        assert_no_pass_or_egkrito_stamps(svg, label)
        assert EAC_BANNED_REGEX.search(svg) is None, f"EAC banned term in {label}"
        assert len({c for c in extract_svg_colours(svg) if is_non_greyscale_hex(c)}) >= 3

    _assert_heatmap_group_contract(env.lighting_heatmap_svg, "villa master heatmap")
    assert count_svg_text_bbox_overlaps(env.lighting_heatmap_svg) == 0
    assert {"DB-GF", "DB-1F"}.issubset(env.board_sld_svgs.keys())

    # 5. Spatial & photometric hard invariants
    assert count_stacked_devices_lt_mm(res, 100.0) == 0
    room_ids = {r.id for r in res.design.building.rooms}
    checked_ids = {lc.room_id for lc in res.design.lumen_checks}
    assert room_ids.issubset(checked_ids)
    assert checked_ids - room_ids <= {"EXT-SITE"}
    assert all(lc.compliant for lc in res.design.lumen_checks)


# ---------------------------------------------------------------------------
# S03 — apartment_block_cyprus Multi-Board 3-Phase Workflow
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f04
@pytest.mark.feature_f05
@pytest.mark.feature_f08
def test_s03_apartment_block_cyprus_multiboard_3phase_workflow(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """S03: Multi-board apartment block golden 3P balance, lazy board SLDs, E-204 & S4 override."""
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["apartment_block_cyprus"]

    # 1. Exact 0%-tolerance 3-phase balancing parity against golden_baselines.json
    dxf_path = tmp_path / "apartment_block_cyprus.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, out_dxf=dxf_path)
    p2_golden = run_phase2_pipeline(dxf_path)
    assert p2_golden.design.eac_compliance.recommended_supply_tier == golden["supply_tier"]
    assert p2_golden.design.eac_compliance.recommended_main_breaker_a == golden["main_breaker_a"]
    assert len(p2_golden.design.circuits) == golden["circuit_count"]
    assert p2_golden.design.phase_balance is not None
    assert round(p2_golden.design.phase_balance.imbalance_pct, 2) == golden["imbalance_pct"]
    assert round(p2_golden.spatial.total_conduit_m, 2) == golden["total_conduit_m"]
    _assert_golden_circuits_exact(p2_golden, golden, "apartment_block_cyprus")

    # 2. Active-sheet HTTP preview on multi-board benchmark -> available_board_slds lazy fetch
    headers = {"X-Tenant-ID": "s03-apt-block"}
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_block_cyprus",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=headers,
        json={},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    token = body.get("preview_token", "")
    assert token, "Expected preview_token on apartment_block_cyprus active preview"
    avail_boards = body.get("available_board_slds", [])
    assert {"DB-COM", "DB-1F"}.issubset(set(avail_boards)), (
        f"Expected DB-COM and DB-1F in available_board_slds, got {avail_boards}"
    )

    env = SolvePreviewEnvelope.model_validate_json(resp.content)
    res = env.result
    assert {"DB-COM", "DB-1F"}.issubset({sm.board_id for sm in res.design.sub_mains})

    for board_id in ("DB-COM", "DB-1F"):
        br = api_client.get(
            f"/v1/preview/{token}/sheets/sld",
            params={"board": board_id},
            headers=headers,
        )
        assert br.status_code == 200, f"Board SLD {board_id} lazy fetch failed: {br.text}"
        assert "image/svg+xml" in br.headers.get("content-type", "").lower()
        assert_svg_well_formed(br.text)
        assert board_id in br.text
        assert_no_pass_or_egkrito_stamps(br.text, f"S03 E-201 {board_id}")
        assert _non_busbar_overlaps(br.text) == []

    # 3. E-204 DIN-rail board elevation designs across multi-board hierarchy
    board_ids = {b.board_id for b in res.design.din_rail_boards}
    assert {"MDB", "DB-COM", "DB-1F"}.issubset(board_ids), f"DIN boards: {board_ids}"
    e204_svg = render_board_designs_svg(res)
    assert_svg_well_formed(e204_svg)
    assert_no_pass_or_egkrito_stamps(e204_svg, "S03 E-204")
    assert count_svg_text_bbox_overlaps(e204_svg) == 0
    for bid in ("MDB", "DB-COM", "DB-1F"):
        assert bid in e204_svg

    # 4. Selective S4 circuit override (pin 1P phase + bump load + 45 C ambient) & re-balance parity
    first_1p = next(c for c in res.design.circuits if not c.spec.is_three_phase)
    alt_phase = (
        PhaseAssignment.L2 if first_1p.phase == PhaseAssignment.L1 else PhaseAssignment.L1
    )
    s4_overrides = DesignOverrides(
        ambient_temp_c=45,
        circuit_overrides={
            first_1p.spec.circuit_id: CircuitOverride(
                circuit_id=first_1p.spec.circuit_id,
                phase=alt_phase,
                connected_load_w=round(first_1p.spec.connected_load_w * 1.15, 1),
            )
        },
    )
    model_warm = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, out_dxf=None)
    _ = run_phase2_pipeline(model_warm)
    res_warm = run_phase2_pipeline(model_warm, overrides=s4_overrides)
    res_cold = run_phase2_pipeline(
        generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, out_dxf=None),
        overrides=s4_overrides.model_copy(deep=True),
    )
    assert compute_overrides_parity_digest(res_warm) == compute_overrides_parity_digest(res_cold)
    overridden = next(
        c for c in res_warm.design.circuits if c.spec.circuit_id == first_1p.spec.circuit_id
    )
    assert overridden.phase == alt_phase
    assert res_warm.design.phase_balance is not None
    assert res_warm.design.phase_balance.within_target is True


# ---------------------------------------------------------------------------
# S04 — commercial_office Engineering & BIM Deliverable Workflow
# ---------------------------------------------------------------------------


@pytest.mark.feature_f04
@pytest.mark.feature_f08
@pytest.mark.feature_f10
@pytest.mark.feature_f11
def test_s04_commercial_office_engineering_and_bim_workflow(tmp_path: Path) -> None:
    """S04: 450 m2 3P commercial office w/ 15 kVA PV, tray grouping, IFC4, 4-disc DXFs & golden."""
    assert resolve_containment_grouping_mode(BuildingType.OFFICE, None) == "perforated_tray"

    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["commercial_office"]
    dxf_path = tmp_path / "commercial_office.dxf"
    in_mem_model = generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE, out_dxf=dxf_path)
    assert in_mem_model.total_floor_area_m2 == pytest.approx(450.0)
    assert in_mem_model.pv_capacity_kva == pytest.approx(15.0)
    assert in_mem_model.extra_three_phase_load_kva == pytest.approx(95.0)

    # 1. Exact golden parity on DXF benchmark solve
    p2 = run_phase2_pipeline(dxf_path)
    assert p2.design.building.total_floor_area_m2 == pytest.approx(golden["total_area_m2"])
    assert len(p2.design.building.rooms) == golden["room_count"] == 6
    assert len(p2.design.circuits) == golden["circuit_count"] == 20
    assert p2.design.phase_balance is not None
    assert round(p2.design.phase_balance.imbalance_pct, 2) == golden["imbalance_pct"]
    assert round(p2.spatial.total_conduit_m, 2) == golden["total_conduit_m"]
    assert p2.design.boq is not None
    assert round(p2.design.boq.subtotal_eur, 2) == golden["boq_subtotal_eur"]
    assert round(p2.design.boq.grand_total_eur, 2) == golden["boq_grand_total_eur"]
    assert all(c.overall_pass for c in p2.design.circuits)
    _assert_golden_circuits_exact(p2, golden, "commercial_office")

    # 2. IFC4 BIM export with all 5 Pset_CyElec* property sets & METERS length unit
    ifc_path = export_electrical_ifc(p2, tmp_path / "office_electrical.ifc")
    assert ifc_path is not None and ifc_path.is_file()
    ifc = ifcopenshell.open(str(ifc_path))
    assert ifc.schema == "IFC4"
    length_units = [
        u for u in ifc.by_type("IfcSIUnit") if getattr(u, "UnitType", None) == "LENGTHUNIT"
    ]
    assert any(u.Name == "METRE" and u.Prefix is None for u in length_units), (
        f"Expected METRE unit without prefix, got {[(u.Name, u.Prefix) for u in length_units]}"
    )
    assert len(ifc.by_type("IfcSpace")) == 6
    assert len(ifc.by_type("IfcDistributionCircuit")) == len(p2.design.circuits)
    assert len(ifc.by_type("IfcElectricDistributionBoard")) >= 1
    assert len(ifc.by_type("IfcCableCarrierSegment")) > 0
    pset_names = {ps.Name for ps in ifc.by_type("IfcPropertySet") if ps.Name}
    assert _EXPECTED_PSETS.issubset(pset_names), f"Missing Psets: {_EXPECTED_PSETS - pset_names}"

    # 3. 4-discipline R2018 DXF layout export with 0 audit errors
    dxf_out = tmp_path / "dxf_layouts"
    dxf_out.mkdir(parents=True, exist_ok=True)
    disc_outs = export_discipline_layout_dxfs(p2, dxf_out, source_dxf_path=dxf_path)
    elv_dxf = export_electrical_layout_dxf(
        p2,
        dxf_out / "E103_elv_layout.dxf",
        source_dxf_path=dxf_path,
        discipline="elv",
    )
    for label, out_p in (
        ("combined", disc_outs["layout_dxf"]),
        ("lighting", disc_outs["e101_lighting_dxf"]),
        ("power", disc_outs["e102_power_dxf"]),
        ("elv", elv_dxf),
    ):
        assert out_p.is_file() and out_p.stat().st_size > 1_000, label
        assert check_dxf_zero_audit_errors(out_p) == 0, f"Audit error in {label}"
        doc = ezdxf.readfile(str(out_p))
        assert doc.dxfversion == "AC1032", f"{label} version {doc.dxfversion} != AC1032"
        assert any(layer.dxf.name.startswith("E-") for layer in doc.layers), label

    # 4. In-memory 15 kVA PV heavy-load solve -> E-106 gated ON + SVG compliance
    p2_mem = run_phase2_pipeline(in_mem_model)
    assert should_render_roof_solar_sheet(p2_mem) is True
    sheets = {
        "E-100": render_floorplan_svg(p2_mem, discipline="combined"),
        "E-106": render_roof_solar_tanks_svg(p2_mem),
        "E-201": render_sld_svg(p2_mem.design),
        "E-203": render_selectivity_curves_svg(p2_mem.design),
        "E-204": render_board_designs_svg(p2_mem),
        "E-301": render_details_notes_svg(p2_mem),
    }
    for name, svg in sheets.items():
        assert_svg_well_formed(svg)
        assert_no_pass_or_egkrito_stamps(svg, f"S04 {name}")
        assert EAC_BANNED_REGEX.search(svg) is None, f"EAC banned term in S04 {name}"
        assert len({c for c in extract_svg_colours(svg) if is_non_greyscale_hex(c)}) >= 3
    assert 'class="cy-e301"' in sheets["E-301"]
    assert count_stacked_devices_lt_mm(p2, 100.0) == 0


# ---------------------------------------------------------------------------
# S05 — Multi-Floor Staged Upload Auto-Sync Edit & Workspace Revision Lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f03
@pytest.mark.feature_f05
@pytest.mark.feature_f11
def test_s05_multifloor_staged_autosync_edit_lifecycle(
    api_client: TestClient,
    isolated_stores: tuple[WorkspaceStore, LocalStagedUploadStore],
    tmp_path: Path,
) -> None:
    """S05: Stage 2 >=256 KiB floor DXFs -> multifloor S3/S6/S5 edits -> revisions 1->2->3."""
    store, _ = isolated_stores
    tid = "s05-autosync"
    headers = {"X-Tenant-ID": tid}

    # 1. Stage 2 separate floor DXFs (>= 256 KiB each, multi-chunk sequential)
    gf_bytes = _pad_dxf_over_256kib(
        build_minimal_house_dxf(tmp_path / "mf_gf.dxf", floor_label="GF").read_bytes()
    )
    f1_bytes = _pad_dxf_over_256kib(
        build_minimal_house_dxf(tmp_path / "mf_1f.dxf", floor_label="1F").read_bytes()
    )
    uid_gf = stage_file_via_api(
        api_client, "mf_gf.dxf", gf_bytes, headers=headers, chunk_size=140_000
    )
    uid_1f = stage_file_via_api(
        api_client, "mf_1f.dxf", f1_bytes, headers=headers, chunk_size=140_000
    )

    # 2. Initial multi-floor active preview via upload_ids_json
    base_data = {
        "upload_ids_json": json.dumps([uid_gf, uid_1f]),
        "floors_json": json.dumps(["GF", "1F"]),
        "submain_lengths_json": json.dumps({"GF": 5.0, "1F": 11.0}),
    }
    init_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "GF"},
        headers=headers,
        data=base_data,
    )
    assert init_resp.status_code == 200, init_resp.text
    init_body = init_resp.json()
    token_1 = init_body.get("preview_token", "")
    assert token_1, "Expected preview_token from multifloor active preview"
    assert init_body["floors"] == ["GF", "1F"]

    lazy_1f = api_client.get(
        f"/v1/preview/{token_1}/sheets/power", params={"floor": "1F"}, headers=headers
    )
    assert lazy_1f.status_code == 200 and assert_svg_well_formed(lazy_1f.text) is not None

    base_p2 = Phase2DesignResult.model_validate(init_body["result"])
    sock = next(d for d in base_p2.spatial.devices if d.device_type == DeviceType.SOCKET_TWIN)
    moved_xy = {
        "x_mm": round(sock.location_mm.x_mm + 110.0, 1),
        "y_mm": round(sock.location_mm.y_mm + 60.0, 1),
    }
    rot_ang = round((sock.wall_angle_deg + 90.0) % 360.0, 1)

    # 3. Auto-sync edit sequence reusing same staged upload_ids_json: S3 move -> S6 rotate -> S5 BOQ
    move_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "GF"},
        headers=headers,
        data={
            **base_data,
            "overrides_json": json.dumps({"moved_devices_mm": {sock.device_id: moved_xy}}),
        },
    )
    assert move_resp.status_code == 200, move_resp.text
    move_p2 = Phase2DesignResult.model_validate(move_resp.json()["result"])
    assert any(f.code == "DEVICE_MOVED_BY_ENGINEER" for f in move_p2.spatial.flags)

    rot_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "GF"},
        headers=headers,
        data={
            **base_data,
            "overrides_json": json.dumps(
                {
                    "moved_devices_mm": {sock.device_id: moved_xy},
                    "device_rotation_overrides_deg": {sock.device_id: rot_ang},
                }
            ),
        },
    )
    assert rot_resp.status_code == 200, rot_resp.text
    token_rot = rot_resp.json().get("preview_token", "")
    assert token_rot and token_rot != token_1
    rot_p2 = Phase2DesignResult.model_validate(rot_resp.json()["result"])
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rot_p2.spatial.flags)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rot_p2.design.review_flags)

    boq_resp = api_client.post(
        "/v1/solve/dxf/multifloor",
        params={"sheets": "active", "active_sheet": "combined", "active_floor": "GF"},
        headers=headers,
        data={
            **base_data,
            "overrides_json": json.dumps(
                {
                    "moved_devices_mm": {sock.device_id: moved_xy},
                    "device_rotation_overrides_deg": {sock.device_id: rot_ang},
                    "boq_rate_overrides": {"vat_rate": 0.05},
                }
            ),
        },
    )
    assert boq_resp.status_code == 200, boq_resp.text
    boq_p2 = Phase2DesignResult.model_validate(boq_resp.json()["result"])
    assert boq_p2.design.boq is not None and rot_p2.design.boq is not None
    assert boq_p2.design.boq.vat_rate == pytest.approx(0.05)
    assert boq_p2.design.boq.grand_total_eur < rot_p2.design.boq.grand_total_eur

    # 4. Persist workspace project revisions 1 -> 2 -> 3 with carry_forward_overrides
    proj = api_client.post(
        "/v1/projects",
        headers=headers,
        json={"name": "Strovolos 2-Storey", "description": "Staged auto-sync workflow"},
    )
    assert proj.status_code == 201, proj.text
    pid = proj.json()["project_id"]
    building_payload = base_p2.design.building.model_dump(mode="json")

    rev1 = api_client.post(
        f"/v1/projects/{pid}/revisions",
        headers=headers,
        json={
            "building": building_payload,
            "carry_forward_overrides": False,
            "notes": "Rev 1 baseline",
        },
    )
    assert rev1.status_code == 201, rev1.text

    rev2 = api_client.post(
        f"/v1/projects/{pid}/revisions",
        headers=headers,
        json={
            "building": building_payload,
            "carry_forward_overrides": True,
            "overrides": {
                "moved_devices_mm": {sock.device_id: moved_xy},
                "device_rotation_overrides_deg": {sock.device_id: rot_ang},
            },
            "notes": "Rev 2 move + rotate",
        },
    )
    assert rev2.status_code == 201, rev2.text

    rev3 = api_client.post(
        f"/v1/projects/{pid}/revisions",
        headers=headers,
        json={
            "building": building_payload,
            "carry_forward_overrides": True,
            "overrides": {"boq_rate_overrides": {"vat_rate": 0.05}},
            "notes": "Rev 3 BOQ 5% VAT carrying forward move + rotate",
        },
    )
    assert rev3.status_code == 201, rev3.text
    rev3_p2 = Phase2DesignResult.model_validate(rev3.json()["result"])
    assert rev3_p2.design.boq is not None and rev3_p2.design.boq.vat_rate == pytest.approx(0.05)
    assert any(f.code == "DEVICE_MOVED_BY_ENGINEER" for f in rev3_p2.spatial.flags)
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in rev3_p2.spatial.flags)

    # 5. Diff rev 1 -> 3, GET rev 3 preview, singular /v1/tenant/usage, & latest overrides getter
    diff_resp = api_client.get(f"/v1/projects/{pid}/diff/1/3", headers=headers)
    assert diff_resp.status_code == 200, diff_resp.text
    diff = RevisionDiff.model_validate_json(diff_resp.content)
    assert diff.rev_a == 1 and diff.rev_b == 3
    assert diff.boq_eur_delta < 0.0
    assert "DEVICE_MOVED_BY_ENGINEER" in diff.flags_added
    assert "DEVICE_ROTATED_BY_ENGINEER" in diff.flags_added

    prev_resp = api_client.get(f"/v1/projects/{pid}/revisions/3/preview", headers=headers)
    assert prev_resp.status_code == 200, prev_resp.text
    prev_env = SolvePreviewEnvelope.model_validate_json(prev_resp.content)
    attrs = _find_device_attrs(prev_env.floorplan_svg, sock.device_id)
    assert attrs.get("data-rot-manual") == "1"

    usage_resp = api_client.get("/v1/tenant/usage", headers=headers)
    assert usage_resp.status_code == 200, usage_resp.text
    usage = UsageSummary.model_validate_json(usage_resp.content)
    assert usage.total_events >= 3

    getter = getattr(store, "get_latest_revision_overrides", None)
    assert callable(getter), "WorkspaceStore must expose get_latest_revision_overrides()"
    latest_ov = getter(tid, pid)
    assert isinstance(latest_ov, DesignOverrides)
    assert latest_ov.boq_rate_overrides is not None
    assert latest_ov.boq_rate_overrides.vat_rate == pytest.approx(0.05)
    assert latest_ov.device_rotation_overrides_deg.get(sock.device_id) == pytest.approx(rot_ang)
    assert sock.device_id in latest_ov.moved_devices_mm
