"""Tier 4 end-user application scenarios S06-S10 (48-room stress, messy DXF, ZIP, SaaS, Rust)."""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import ifcopenshell
import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    EAC_BANNED_REGEX,
    angular_diff_deg,
    assert_no_pass_or_egkrito_stamps,
    assert_svg_well_formed,
    build_cp1253_greek_dxf,
    build_large_streaming_dxf,
    build_minimal_house_dxf,
    build_stress_48_room_4storey_model,
    check_dxf_zero_audit_errors,
    count_stacked_devices_lt_mm,
    inspect_pdf_metrics,
    load_spa_manifest_bundle,
    make_fake_firestore_and_blob,
    stage_file_via_api,
)

from cyelec.api.schemas import SolvePreviewEnvelope
from cyelec.ingest.arch_room_geometry import strip_interior_pergola_rafters
from cyelec.ingest.dxf_sanitize import (
    extract_clean_dxf_from_entities_section,
    has_dxf_entities_section,
    read_dxf_resilient,
    sanitize_dxf_text_file,
)
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import (
    BoqRateOverrides,
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ReportLanguage,
)
from cyelec.models.spatial import (
    ConduitSegment,
    DeviceType,
    Phase2DesignResult,
    PlacedDevice,
    RoutedCircuit,
)
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.eac_pack import build_submission_zip
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.ifc_export import export_electrical_ifc
from cyelec.render.layout_dxf import export_electrical_layout_dxf
from cyelec.render.pdf_export import export_svg_sheet_to_pdf
from cyelec.render.sld import export_sld_deliverables
from cyelec.saas.firestore_store import FirestoreWorkspaceStore
from cyelec.saas.store import WorkspaceStore
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import compute_ring_kirchhoff_metrics
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg

pytestmark = pytest.mark.tier4

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_EXTERNAL_ORIGIN_RE = re.compile(r"""(?:src|href)\s*=\s*["']https?://""", re.IGNORECASE)
_CSS_EXTERNAL_URL_RE = re.compile(r"""url\(\s*["']?https?://""", re.IGNORECASE)
_ISO_SHEETS_MM: tuple[tuple[float, float], ...] = (
    (297.0, 210.0),
    (210.0, 297.0),
    (420.0, 297.0),
    (297.0, 420.0),
    (594.0, 420.0),
    (420.0, 594.0),
    (841.0, 594.0),
    (594.0, 841.0),
)
_EXPECTED_PSETS = frozenset(
    {
        "Pset_CyElecBoard",
        "Pset_CyElecCircuit",
        "Pset_CyElecConduit",
        "Pset_CyElecDevice",
        "Pset_CyElecSpace",
    }
)


def _extract_directive(csp: str, name: str) -> str:
    for part in csp.split(";"):
        stripped = part.strip()
        if stripped.lower().startswith(name.lower()):
            return stripped
    return ""


def _is_iso_216_dim(w_mm: float, h_mm: float, tol_mm: float = 0.5) -> bool:
    return any(
        abs(w_mm - iw) <= tol_mm and abs(h_mm - ih) <= tol_mm for iw, ih in _ISO_SHEETS_MM
    )


def _cli_cmd(*args: str) -> list[str]:
    exe = shutil.which("cyelec")
    if exe:
        return [exe, *args]
    return [sys.executable, "-m", "cyelec.cli", *args]


# ---------------------------------------------------------------------------
# S06 — stress_48_room_4storey Commercial Workflow
# ---------------------------------------------------------------------------


@pytest.mark.feature_f04
@pytest.mark.feature_f07
@pytest.mark.feature_f08
@pytest.mark.feature_f10
def test_s06_stress_48_room_4storey_commercial_workflow(tmp_path: Path) -> None:
    """S06: 48-room 4-storey 720 m2 office -> solve, 0 stacks, 100% lumen, IFC4 & 0 DXF errors."""
    model = build_stress_48_room_4storey_model()
    assert len(model.rooms) == 48
    assert model.total_floor_area_m2 == pytest.approx(720.0)
    assert [sb.board_id for sb in model.sub_boards] == ["DB-GF", "DB-1F", "DB-2F", "DB-3F"]

    res = run_phase2_pipeline(model)
    design = res.design
    assert len(design.building.rooms) == 48
    assert {sm.board_id for sm in design.sub_mains} == {"DB-GF", "DB-1F", "DB-2F", "DB-3F"}
    assert len(design.circuits) >= 20
    assert res.spatial.total_conduit_m > 0.0
    assert design.phase_balance is not None and math.isfinite(design.phase_balance.imbalance_pct)
    assert design.boq is not None and design.boq.grand_total_eur > 0.0

    # Zero stacked devices < 100 mm across all 4 storeys & 100% lumen compliance
    assert count_stacked_devices_lt_mm(res, 100.0) == 0
    room_ids = {r.id for r in design.building.rooms}
    checked_ids = {lc.room_id for lc in design.lumen_checks}
    assert len(room_ids) == 48
    assert room_ids.issubset(checked_ids)
    assert checked_ids - room_ids <= {"EXT-SITE"}
    non_compliant = [lc.room_id for lc in design.lumen_checks if not lc.compliant]
    assert non_compliant == [], f"Non-compliant lumen rooms: {non_compliant}"

    # IFC4 BIM export with 48 IfcSpace entities, 4 storeys & all 5 Pset_CyElec*
    ifc_path = export_electrical_ifc(res, tmp_path / "stress_48room.ifc")
    assert ifc_path is not None and ifc_path.is_file()
    ifc = ifcopenshell.open(str(ifc_path))
    assert ifc.schema == "IFC4"
    assert len(ifc.by_type("IfcSpace")) == 48
    assert len(ifc.by_type("IfcBuildingStorey")) == 4
    assert len(ifc.by_type("IfcDistributionCircuit")) == len(design.circuits)
    assert len(ifc.by_type("IfcElectricDistributionBoard")) >= 5
    pset_names = {ps.Name for ps in ifc.by_type("IfcPropertySet") if ps.Name}
    assert _EXPECTED_PSETS.issubset(pset_names), f"Missing Psets: {_EXPECTED_PSETS - pset_names}"

    # Combined layout DXF & SLD DXF -> 0 audit errors
    layout_dxf = export_electrical_layout_dxf(res, tmp_path / "stress_combined.dxf")
    sld_svg_path, sld_dxf_path = export_sld_deliverables(
        design, tmp_path / "stress_sld.svg", tmp_path / "stress_sld.dxf"
    )
    assert check_dxf_zero_audit_errors(layout_dxf) == 0
    assert check_dxf_zero_audit_errors(sld_dxf_path) == 0
    sld_svg = sld_svg_path.read_text(encoding="utf-8")
    assert_svg_well_formed(sld_svg)
    assert_no_pass_or_egkrito_stamps(sld_svg, "S06 48-room E-201 SLD")


# ---------------------------------------------------------------------------
# S07 — Messy CP1253 Greek & Large (> 14 MB) Streaming DXF Workflow
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
@pytest.mark.feature_f06
@pytest.mark.feature_f08
@pytest.mark.feature_f09
def test_s07_messy_cp1253_greek_and_large_streaming_dxf_workflow(
    api_client: TestClient,
    tmp_path: Path,
) -> None:
    """S07: Corrupt CP1253 Greek DXF (newline + missing EOF) & >14 MB streaming DXF workflow."""
    # Part A: Corrupt CP1253 Greek DXF
    messy_src = build_cp1253_greek_dxf(
        tmp_path / "messy_greek_orig.dxf", corrupt_eof=True, stray_newline=True
    )
    messy_raw = messy_src.read_bytes()
    with pytest.raises(UnicodeDecodeError):
        messy_raw.decode("utf-8", errors="strict")

    san_copy = tmp_path / "messy_greek_sanitize_copy.dxf"
    san_copy.write_bytes(messy_raw)
    assert sanitize_dxf_text_file(san_copy) is True
    repaired_text = san_copy.read_text(encoding="utf-8", errors="strict")
    assert _SURROGATE_RE.search(repaired_text) is None
    assert "ΣΑΛΟΝΙ" in repaired_text and "ΚΟΥΖΙΝΑ" in repaired_text
    assert "EOF" in repaired_text[-32:]
    doc_rec, _, _ = read_dxf_resilient(san_copy)
    assert len(list(doc_rec.modelspace())) >= 10

    # End-to-end Phase 2 solve directly from un-sanitized corrupt CP1253 copy
    pipe_copy = tmp_path / "messy_greek_pipeline.dxf"
    pipe_copy.write_bytes(messy_raw)
    p2_greek = run_phase2_pipeline(
        pipe_copy, overrides=DesignOverrides(report_language=ReportLanguage.EL)
    )
    greek_labels = {r.raw_label for r in p2_greek.design.building.rooms}
    assert any("ΣΑΛΟΝΙ" in lbl for lbl in greek_labels)
    assert any("ΚΟΥΖΙΝΑ" in lbl for lbl in greek_labels)
    assert len(p2_greek.design.circuits) >= 1

    # HTTP multipart preview on raw corrupt CP1253 bytes yields clean UTF-8
    http_resp = api_client.post(
        "/v1/solve/dxf/preview",
        headers={"X-Tenant-ID": "s07-messy"},
        files={"file": ("messy_greek.dxf", messy_raw, "application/octet-stream")},
        data={"overrides_json": json.dumps({"report_language": "el"})},
    )
    assert http_resp.status_code == 200, http_resp.text
    raw_json = http_resp.content.decode("utf-8", errors="strict")
    assert _SURROGATE_RE.search(raw_json) is None
    env = SolvePreviewEnvelope.model_validate_json(http_resp.content)
    assert "ΣΑΛΟΝΙ" in env.floorplan_svg and "ΚΟΥΖΙΝΑ" in env.floorplan_svg

    # Searchable Greek vector PDF export
    svg_path = tmp_path / "s07_greek_e100.svg"
    svg_path.write_text(env.floorplan_svg, encoding="utf-8")
    root = assert_svg_well_formed(env.floorplan_svg)
    exp_w = float(root.attrib.get("data-paper-w-mm", "420.0"))
    exp_h = float(root.attrib.get("data-paper-h-mm", "297.0"))
    pdf_path, flag = export_svg_sheet_to_pdf(svg_path, tmp_path / "s07_greek_e100.pdf")
    assert flag is None and pdf_path is not None and pdf_path.is_file()
    metrics = inspect_pdf_metrics(pdf_path)
    assert metrics["page_count"] == 1
    assert metrics["page_dims_mm"][0] == pytest.approx((exp_w, exp_h), abs=0.5)
    assert "ΣΑΛΟΝΙ" in metrics["text_all"] and "ΚΟΥΖΙΝΑ" in metrics["text_all"]
    assert metrics["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000
    assert_no_pass_or_egkrito_stamps(metrics["text_all"], "S07 Greek E-100 PDF")

    # Part B: Large > 14 MB ASCII DXF via streaming bypass & entity extraction
    giant_path = build_large_streaming_dxf(tmp_path / "giant_plan.dxf", target_bytes=14_200_000)
    orig_size = giant_path.stat().st_size
    assert orig_size > 14_000_000
    assert has_dxf_entities_section(giant_path) is True
    assert sanitize_dxf_text_file(giant_path) is False
    assert giant_path.stat().st_size == orig_size

    stream_doc = extract_clean_dxf_from_entities_section(giant_path)
    assert len(list(stream_doc.modelspace())) >= 8

    p2_giant = run_phase2_pipeline(giant_path)
    assert len(p2_giant.design.building.rooms) >= 4
    assert len(p2_giant.design.circuits) >= 1
    assert p2_giant.spatial.total_conduit_m > 0.0
    assert p2_giant.design.boq is not None and p2_giant.design.boq.grand_total_eur > 0.0


# ---------------------------------------------------------------------------
# S08 — Complete EAC 2026 Submission Pack ZIP & Statutory Verification
# ---------------------------------------------------------------------------


@pytest.mark.feature_f08
@pytest.mark.feature_f09
@pytest.mark.feature_f10
@pytest.mark.feature_f11
def test_s08_complete_eac_2026_submission_pack_zip_workflow(
    villa_2storey_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """S08: Full 2-storey villa EAC 2026 submission ZIP, manifest SHA-256, PDFs, AcroForms, XLSX."""
    p2_el = run_phase2_pipeline(
        villa_2storey_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    pack_dir = tmp_path / "pack"
    outputs = export_phase3_deliverables(p2_el, pack_dir, export_pdf=True)
    assert len(outputs) >= 40, f"Expected >= 40 pack deliverables, got {len(outputs)}"

    out_zip = build_submission_zip(outputs, tmp_path / "eac_submission_pack.zip")
    assert out_zip.is_file() and out_zip.stat().st_size > 50_000

    with zipfile.ZipFile(out_zip, "r") as zf:
        infos = {info.filename: info for info in zf.infolist()}
        pdf_names = sorted(name for name in infos if name.endswith(".pdf"))
        assert len(pdf_names) >= 18, f"Expected >= 18 PDFs in ZIP, got {len(pdf_names)}"

        # Per-floor GF/1F SVGs and PDFs present
        for flr in ("GF", "1F"):
            assert f"E100_combined_{flr}.svg" in infos
            assert f"E100_combined_{flr}.pdf" in infos

        # Compression rules: ZIP_STORED for .pdf/.xlsx; ZIP_DEFLATED for text/CAD/BIM formats
        for name, info in infos.items():
            lower = name.lower()
            if lower.endswith((".pdf", ".xlsx")):
                assert info.compress_type == zipfile.ZIP_STORED, (
                    f"{name} must use ZIP_STORED, got {info.compress_type}"
                )
            elif lower.endswith((".svg", ".dxf", ".json", ".html", ".csv", ".md", ".ifc")):
                assert info.compress_type == zipfile.ZIP_DEFLATED, (
                    f"{name} must use ZIP_DEFLATED, got {info.compress_type}"
                )

        # manifest.json SHA-256 & byte-size check for EVERY listed file
        assert "manifest.json" in infos
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        manifest_files: dict[str, dict[str, Any]] = manifest["files"]
        assert "manifest_json" not in manifest_files
        assert len(manifest_files) == len(outputs) - 1
        for key, entry in manifest_files.items():
            fname = entry["filename"]
            assert fname in infos, f"Manifest entry {key} ({fname}) missing from ZIP"
            blob = zf.read(fname)
            assert len(blob) == entry["bytes"], f"Size mismatch for {fname}"
            assert hashlib.sha256(blob).hexdigest() == entry["sha256"], (
                f"SHA-256 mismatch for {fname}"
            )

        # ISO 216/5457 dims + searchable Greek + dark pixels on E-100 combined & GF PDFs
        e100_root = assert_svg_well_formed(zf.read("floorplan_overlay.svg").decode("utf-8"))
        exp_w = float(e100_root.attrib.get("data-paper-w-mm", "420.0"))
        exp_h = float(e100_root.attrib.get("data-paper-h-mm", "297.0"))
        assert _is_iso_216_dim(exp_w, exp_h), f"Non-ISO paper size {(exp_w, exp_h)}"

        e100_metrics = inspect_pdf_metrics(zf.read("E100_combined_layout.pdf"))
        assert e100_metrics["page_count"] == 1
        assert e100_metrics["page_dims_mm"][0] == pytest.approx((exp_w, exp_h), abs=0.5)
        assert "ΣΑΛΟΝΙ" in e100_metrics["text_all"]
        assert "ΚΟΥΖΙΝΑ" in e100_metrics["text_all"]
        assert e100_metrics["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000
        assert_no_pass_or_egkrito_stamps(e100_metrics["text_all"], "E100_combined_layout.pdf")

        # Spot-check ISO 216 dims on SLD, riser & board drawing PDFs
        for drawing_pdf in (
            "E201_single_line_diagram.pdf",
            "E202_riser_and_db_layout.pdf",
            "E204_board_designs.pdf",
            "E301_details_notes.pdf",
        ):
            dm = inspect_pdf_metrics(zf.read(drawing_pdf))
            assert dm["page_count"] >= 1
            for pw, ph in dm["page_dims_mm"]:
                assert _is_iso_216_dim(pw, ph), f"{drawing_pdf} non-ISO dim {(pw, ph)}"
            assert_no_pass_or_egkrito_stamps(dm["text_all"], drawing_pdf)

        # Fillable statutory AcroForms (formtype == 1) & zero PASS/ΕΓΚΡΙΤΟ
        for acro_name in (
            "EAC_Form_EDD516_EDD707_Fillable.pdf",
            "HMY_58_18_1_Certificate_Fillable.pdf",
        ):
            assert acro_name in infos, f"Missing {acro_name}"
            am = inspect_pdf_metrics(zf.read(acro_name))
            assert am["page_count"] >= 1
            assert am["form_type"] == 1, f"{acro_name} is not an interactive AcroForm"
            assert_no_pass_or_egkrito_stamps(am["text_all"], acro_name)

        # Zero PASS/ΕΓΚΡΙΤΟ & zero EAC 2026 banned terms across all SVG & statutory HTML entries
        for name in sorted(infos):
            if name.endswith(".svg") or name in (
                "eac_application_form.html",
                "eac_submission_pack.html",
            ):
                txt = zf.read(name).decode("utf-8", errors="strict")
                assert_no_pass_or_egkrito_stamps(txt, name)
                hit = EAC_BANNED_REGEX.search(txt)
                assert hit is None, f"Forbidden EAC term {hit.group(0)!r} in {name}"

    # XLSX workbook structure & fitToPage(1, 0)
    wb_sched = openpyxl.load_workbook(outputs["xlsx"], data_only=False)
    try:
        assert wb_sched.sheetnames == [
            "Load Schedule",
            "EAC & Review Flags",
            "Bill of Quantities",
            "EAC Application",
            "HMY 58 Test Schedule",
            "Luminaire & Switching",
        ]
        assert wb_sched["Load Schedule"].freeze_panes == "C9"
        for ws in wb_sched.worksheets:
            assert ws.sheet_properties.pageSetUpPr.fitToPage is True
            assert ws.page_setup.fitToWidth == 1
            assert ws.page_setup.fitToHeight == 0
    finally:
        wb_sched.close()

    wb_tender = openpyxl.load_workbook(outputs["tender_boq_xlsx"], data_only=False)
    try:
        assert wb_tender.sheetnames == [
            "Tender Summary",
            "Engineer Estimate (Priced)",
            "Contractor Tender (Blank)",
        ]
        for ws in wb_tender.worksheets:
            assert ws.sheet_properties.pageSetUpPr.fitToPage is True
            assert ws.page_setup.fitToWidth == 1
            assert ws.page_setup.fitToHeight == 0
    finally:
        wb_tender.close()

    assert check_dxf_zero_audit_errors(outputs["layout_dxf"]) == 0
    assert check_dxf_zero_audit_errors(outputs["e201_sld_dxf"]) == 0


# ---------------------------------------------------------------------------
# S09 — Multi-Tenant SaaS Workspace Isolation, RBAC & GDPR Lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.feature_f02
@pytest.mark.feature_f03
@pytest.mark.feature_f05
@pytest.mark.feature_f11
def test_s09_multitenant_saas_isolation_and_rbac_lifecycle(
    strict_auth_env: dict[str, Any],
    tmp_path: Path,
) -> None:
    """S09: Strict-auth 2 firms, VIEWER/ENGINEER/OWNER RBAC, 404 isolation, Firestore & GDPR."""
    client: TestClient = strict_auth_env["client"]
    sqlite_store: WorkspaceStore = strict_auth_env["store"]
    register = strict_auth_env["register_tenant"]
    issue_api_key = strict_auth_env["issue_api_key"]

    # 1. Register 2 isolated firms (enterprise plan for multi-seat team RBAC) + API keys
    firm_a = register("Paphos Consult", "owner-a-s09@cyelec.test", "OwnerAPass!2026")
    firm_b = register("Larnaca Consult", "owner-b-s09@cyelec.test", "OwnerBPass!2026")
    key_a = issue_api_key(firm_a["tenant_id"])
    key_b = issue_api_key(firm_b["tenant_id"])
    assert firm_a["tenant_id"] != firm_b["tenant_id"]

    # 2. Team RBAC: VIEWER blocked (403) on mutations; ENGINEER allowed project, blocked owner ops
    add_viewer = client.post(
        "/v1/team/members",
        headers=firm_a["headers"],
        json={
            "email": "viewer-a-s09@cyelec.test",
            "display_name": "Viewer A",
            "password": "ViewerPass!2026",
            "role": "viewer",
        },
    )
    assert add_viewer.status_code == 201, add_viewer.text
    add_eng = client.post(
        "/v1/team/members",
        headers=firm_a["headers"],
        json={
            "email": "eng-a-s09@cyelec.test",
            "display_name": "Engineer A",
            "password": "EngineerPass!2026",
            "role": "engineer",
        },
    )
    assert add_eng.status_code == 201, add_eng.text

    viewer_login = client.post(
        "/v1/auth/login",
        json={"email": "viewer-a-s09@cyelec.test", "password": "ViewerPass!2026"},
    )
    assert viewer_login.status_code == 200
    viewer_hdr = {"Authorization": f"Bearer {viewer_login.json()['access_token']}"}

    eng_login = client.post(
        "/v1/auth/login",
        json={"email": "eng-a-s09@cyelec.test", "password": "EngineerPass!2026"},
    )
    assert eng_login.status_code == 200
    eng_hdr = {"Authorization": f"Bearer {eng_login.json()['access_token']}"}

    assert client.get("/v1/projects", headers=viewer_hdr).status_code == 200
    assert (
        client.post("/v1/projects", headers=viewer_hdr, json={"name": "Blocked"}).status_code
        == 403
    )
    assert (
        client.post("/v1/solve/benchmark/apartment_3bed", headers=viewer_hdr, json={}).status_code
        == 403
    )
    assert client.post("/v1/tenants/me/api-key", headers=viewer_hdr).status_code == 403
    assert client.delete("/v1/tenants/me", headers=viewer_hdr).status_code == 403

    assert client.post("/v1/tenants/me/api-key", headers=eng_hdr).status_code == 403
    assert client.delete("/v1/tenants/me", headers=eng_hdr).status_code == 403

    # 3. Firm A creates project + rev 1 & rev 2 (with overrides), staged DXF, & active preview token
    proj_resp = client.post(
        "/v1/projects",
        headers=eng_hdr,
        json={"name": "Ayia Napa Villa", "description": "Tenant A confidential"},
    )
    assert proj_resp.status_code == 201, proj_resp.text
    pid = proj_resp.json()["project_id"]

    r1 = client.post(
        f"/v1/projects/{pid}/revisions",
        headers=firm_a["headers"],
        json={"benchmark_template": "apartment_3bed", "notes": "v1"},
    )
    assert r1.status_code == 201, r1.text
    r1_p2 = Phase2DesignResult.model_validate(r1.json()["result"])
    dev_id = r1_p2.spatial.devices[0].device_id
    ov_rev2 = DesignOverrides(
        boq_rate_overrides=BoqRateOverrides(vat_rate=0.05),
        device_rotation_overrides_deg={dev_id: 90.0},
    )
    r2 = client.post(
        f"/v1/projects/{pid}/revisions",
        headers=firm_a["headers"],
        json={
            "benchmark_template": "apartment_3bed",
            "overrides": ov_rev2.model_dump(mode="json", exclude_none=True),
            "notes": "v2",
        },
    )
    assert r2.status_code == 201, r2.text

    dxf_bytes = build_minimal_house_dxf(tmp_path / "firm_a.dxf").read_bytes()
    uid = stage_file_via_api(client, "firm_a.dxf", dxf_bytes, headers=firm_a["headers"])

    prev = client.post(
        "/v1/solve/benchmark/apartment_3bed",
        params={"sheets": "active", "active_sheet": "combined"},
        headers=firm_a["headers"],
        json={},
    )
    assert prev.status_code == 200, prev.text
    token = prev.json().get("preview_token", "")
    assert token, "Expected preview_token for owning tenant A"

    # Non-vacuous positive checks for Firm A first
    assert (
        client.get(f"/v1/preview/{token}/sheets/lighting", headers=firm_a["headers"]).status_code
        == 200
    )
    assert client.get(f"/v1/projects/{pid}", headers=firm_a["headers"]).status_code == 200

    # Cross-tenant isolation: Firm B JWT & spoofed API key receive 404 everywhere
    spoof_b = {"X-API-Key": key_b, "X-Tenant-ID": firm_a["tenant_id"]}
    for b_hdr in (firm_b["headers"], spoof_b):
        assert client.get(f"/v1/projects/{pid}", headers=b_hdr).status_code == 404
        assert client.get(f"/v1/projects/{pid}/revisions/1", headers=b_hdr).status_code == 404
        assert (
            client.get(f"/v1/projects/{pid}/revisions/1/preview", headers=b_hdr).status_code
            == 404
        )
        assert client.get(f"/v1/projects/{pid}/diff/1/2", headers=b_hdr).status_code == 404
        assert (
            client.post("/v1/solve/dxf/preview", headers=b_hdr, data={"upload_id": uid}).status_code
            == 404
        )
        assert client.get(f"/v1/preview/{token}/sheets/lighting", headers=b_hdr).status_code == 404
    del_attempt = client.delete(f"/v1/uploads/{uid}", headers=firm_b["headers"])
    assert del_attempt.status_code == 200 and del_attempt.json()["deleted"] is False

    # 4. get_latest_revision_overrides() on SQLite & offline DI Firestore (0 GCS RPCs)
    sql_getter = getattr(sqlite_store, "get_latest_revision_overrides", None)
    assert callable(sql_getter), "WorkspaceStore missing get_latest_revision_overrides()"
    got_sql = sql_getter(firm_a["tenant_id"], pid)
    assert isinstance(got_sql, DesignOverrides)
    assert got_sql.boq_rate_overrides is not None
    assert got_sql.boq_rate_overrides.vat_rate == pytest.approx(0.05)
    assert got_sql.device_rotation_overrides_deg.get(dev_id) == pytest.approx(90.0)
    assert sql_getter(firm_b["tenant_id"], pid) is None

    fake_db, fake_blobs = make_fake_firestore_and_blob()
    fs_store = FirestoreWorkspaceStore(firestore_client=fake_db, blob_store=fake_blobs)
    try:
        fs_getter = getattr(fs_store, "get_latest_revision_overrides", None)
        assert callable(fs_getter), (
            "FirestoreWorkspaceStore missing get_latest_revision_overrides()"
        )
        fs_proj = fs_store.create_project(firm_a["tenant_id"], "FS Project")
        fs_store.save_revision(firm_a["tenant_id"], fs_proj.project_id, r1_p2, overrides=ov_rev2)
        fake_blobs.get_calls = 0
        got_fs = fs_getter(firm_a["tenant_id"], fs_proj.project_id)
        assert fake_blobs.get_calls == 0, (
            "Expected 0 GCS blob reads in get_latest_revision_overrides, "
            f"got {fake_blobs.get_calls}"
        )
        assert isinstance(got_fs, DesignOverrides)
        assert got_fs.device_rotation_overrides_deg.get(dev_id) == pytest.approx(90.0)
        assert fs_getter(firm_b["tenant_id"], fs_proj.project_id) is None
    finally:
        fs_store.close()

    # 5. GDPR Art. 20 export excludes secrets; Art. 17 cascade delete removes only Firm A
    gdpr_exp = client.get("/v1/tenants/me/export", headers=firm_a["headers"])
    assert gdpr_exp.status_code == 200, gdpr_exp.text
    exp_text = gdpr_exp.text
    assert "Ayia Napa Villa" in exp_text
    assert key_a not in exp_text
    assert "password_hash" not in exp_text
    assert "api_key_hash" not in exp_text

    gdpr_del = client.delete("/v1/tenants/me", headers=firm_a["headers"])
    assert gdpr_del.status_code == 200, gdpr_del.text
    assert gdpr_del.json()["deleted"] is True

    assert client.get("/v1/auth/me", headers=firm_a["headers"]).status_code == 401
    assert client.get("/v1/auth/me", headers={"X-API-Key": key_a}).status_code == 401
    assert client.get("/v1/auth/me", headers=firm_b["headers"]).status_code == 200


# ---------------------------------------------------------------------------
# S10 — Hybrid Rust cyelec_core + Multi-Chunk SPA + WASM Deployment Contract
# ---------------------------------------------------------------------------


@pytest.mark.feature_f01
@pytest.mark.feature_f04
@pytest.mark.feature_f06
@pytest.mark.feature_f09
@pytest.mark.feature_f11
@pytest.mark.feature_f12
def test_s10_hybrid_rust_spa_and_wasm_deployment_workflow(
    api_client: TestClient,
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """S10: 6 cyelec_core PyO3 submodules parity, multi-chunk SPA, WASM, CSP & CLI contracts."""
    # 1. Import all 6 cyelec_core PyO3 submodules
    core = importlib.import_module("cyelec_core")
    submods: dict[str, Any] = {}
    for name in ("geom", "routing", "balancer", "dxf_stream", "pdf", "xlsx"):
        mod = getattr(core, name, None) or importlib.import_module(f"cyelec_core.{name}")
        assert mod is not None, f"Missing cyelec_core.{name}"
        submods[name] = mod

    # 2. Differential parity across Rust kernels vs pure-Python fallbacks
    geom = submods["geom"]
    rect_pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=5000.0, y_mm=0.0),
        Point2D(x_mm=5000.0, y_mm=3500.0),
        Point2D(x_mm=0.0, y_mm=3500.0),
    ]
    room = Room(
        id="RM1",
        raw_label="ROOM",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=rect_pts,
        area_m2=17.5,
    )
    bldg = BuildingModel(
        project_name="S10 Geom",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=17.5,
        rooms=[room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=250.0, y_mm=250.0)),
    )
    py_ang = compute_smart_wall_angle_deg(bldg, room, 2500.0, 40.0)
    rs_ang = float(geom.orient_edge_inward(0.0, 0.0, 5000.0, 0.0, 2500.0, 1750.0))
    assert angular_diff_deg(rs_ang, py_ang) <= 0.1
    assert (
        len(
            geom.extract_axis_rectangles(
                [
                    (0.0, 0.0, 1200.0, 0.0),
                    (1200.0, 0.0, 1200.0, 800.0),
                    (1200.0, 800.0, 0.0, 800.0),
                    (0.0, 800.0, 0.0, 0.0),
                ],
                45.0,
            )
        )
        == 1
    )
    rafter_py = [
        (Point2D(x_mm=float(x), y_mm=0.0), Point2D(x_mm=float(x), y_mm=3000.0))
        for x in (0, 500, 1000, 1500, 2000, 2500)
    ]
    rafter_rs = [(a.x_mm, a.y_mm, b.x_mm, b.y_mm) for a, b in rafter_py]
    py_kept = strip_interior_pergola_rafters(rafter_py)
    assert len(py_kept) == 2
    rs_list = list(geom.strip_interior_pergola_rafters(rafter_rs, 4, 300.0, 900.0))
    if rs_list and all(isinstance(item, int) and not isinstance(item, bool) for item in rs_list):
        assert len(rs_list) == 4 and set(rs_list) == {1, 2, 3, 4}
    else:
        assert len(rs_list) == len(py_kept) == 2

    # Balancer parity on apartment_3bed 12-circuit 1P subset
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    one_p = [c.spec for c in p2_el.design.circuits if not c.spec.is_three_phase][:12]
    py_bal = balance_three_phase_loads(one_p)
    rs_bal = submods["balancer"].solve_exact_3phase_bnb(
        [float(s.design_current_ib_a) for s in one_p],
        [None] * len(one_p),
        0.0,
    )
    assert rs_bal is not None
    _, rs_spread = rs_bal
    assert float(rs_spread) == pytest.approx(py_bal.imbalance_a, abs=1e-6)

    # Routing Kirchhoff parity
    routing = submods["routing"]
    assert callable(getattr(routing, "route_batch", None))
    assert callable(getattr(routing, "compute_radial_distributed_metrics", None))
    r_pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=0.0),
        Point2D(x_mm=10_000.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=10_000.0),
        Point2D(x_mm=0.0, y_mm=0.0),
    ]
    r_segs = [
        ConduitSegment(start_mm=r_pts[i], end_mm=r_pts[i + 1], length_m=10.0, edge_key=f"s10-{i}")
        for i in range(4)
    ]
    r_devs = [
        PlacedDevice(
            device_id=f"S{i}",
            room_id="R1",
            device_type=DeviceType.SOCKET_TWIN,
            label=f"S{i}",
            location_mm=p,
            mounting_height_mm=300.0,
            circuit_id="R1",
        )
        for i, p in enumerate(r_pts[1:4], 1)
    ]
    r_spec = CircuitSpec(
        circuit_id="R1",
        description="Ring",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        connected_load_w=7360.0,
        diversity_factor=1.0,
        diversified_load_w=7360.0,
        power_factor=1.0,
        design_current_ib_a=32.0,
        length_m=40.0,
    )
    r_route = RoutedCircuit(
        circuit_id="R1",
        device_ids=[d.device_id for d in r_devs],
        segments=r_segs,
        horizontal_length_m=40.0,
        vertical_drops_m=3.0,
        total_routed_length_m=43.0,
    )
    py_ring = compute_ring_kirchhoff_metrics(r_spec, r_pts[0], r_route, r_devs)
    rs_ring = routing.compute_ring_kirchhoff(
        [(s.start_mm.x_mm, s.start_mm.y_mm, s.end_mm.x_mm, s.end_mm.y_mm) for s in r_segs],
        [(d.device_id, d.location_mm.x_mm, d.location_mm.y_mm) for d in r_devs],
        0.0,
        0.0,
        43.0,
    )
    if isinstance(rs_ring, dict):
        rs_factor = float(rs_ring["distributed_vd_factor"])
    elif isinstance(rs_ring, tuple):
        nums = [float(x) for x in rs_ring if isinstance(x, (int, float))]
        assert nums
        rs_factor = min(nums, key=lambda v: abs(v - py_ring.distributed_vd_factor))
    else:
        rs_factor = float(getattr(rs_ring, "distributed_vd_factor", rs_ring))
    assert rs_factor == pytest.approx(py_ring.distributed_vd_factor, abs=1e-3)

    # DXF streaming sanitizer & extractor parity on CP1253 Greek DXF
    cp_dxf = build_cp1253_greek_dxf(tmp_path / "s10_cp1253.dxf", corrupt_eof=True)
    dxf_stream = submods["dxf_stream"]
    assert isinstance(dxf_stream.preflight_scan_dxf(str(cp_dxf)), dict)
    _, ents = dxf_stream.stream_extract_entities(str(cp_dxf))
    assert len(ents) >= 20
    san_out = tmp_path / "s10_sanitized.dxf"
    dxf_stream.sanitize_dxf_file(str(cp_dxf), str(san_out))
    assert "ΣΑΛΟΝΙ" in san_out.read_text(encoding="utf-8", errors="strict")

    # PDF searchable Greek rendering & XLSX exporter callable check
    svg_el = render_floorplan_svg(p2_el, discipline="combined")
    font_dirs = [p for p in ("/usr/share/fonts", "/usr/local/share/fonts") if Path(p).is_dir()]
    pdf_bytes = bytes(
        submods["pdf"].svg_to_pdf_bytes(
            svg_el, 420.0, 297.0, 0.0, 0.0, 0.0, 0.0, True, font_dirs
        )
    )
    pm = inspect_pdf_metrics(pdf_bytes)
    assert pm["page_count"] == 1
    assert pm["page_dims_mm"][0] == pytest.approx((420.0, 297.0), abs=0.5)
    assert "ΣΑΛΟΝΙ" in pm["text_all"]
    assert pm["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000

    xlsx_mod = submods["xlsx"]
    assert callable(getattr(xlsx_mod, "write_workbook_xlsx", None)) or callable(
        getattr(xlsx_mod, "write_load_schedule_xlsx", None)
    )

    # 3. SPA routes (/ and /el): strict CSP, multi-chunk manifest JS, valid ESM, WASM & CSS
    bundle_en = load_spa_manifest_bundle(api_client, "/")
    bundle_el = load_spa_manifest_bundle(api_client, "/el")
    assert bundle_el["config"].get("uiLang") == "el"

    for route, bundle in (("/", bundle_en), ("/el", bundle_el)):
        hdrs = {k.lower(): v for k, v in bundle["headers"].items()}
        csp = hdrs.get("content-security-policy", "")
        assert "script-src 'self' 'wasm-unsafe-eval';" in csp, f"{route}: {csp!r}"
        assert " 'unsafe-eval'" not in csp
        assert "'unsafe-inline'" not in _extract_directive(csp, "script-src")
        for d_name in ("script-src", "style-src", "font-src"):
            d_val = _extract_directive(csp, d_name)
            assert "http://" not in d_val and "https://" not in d_val
        for tag in re.finditer(r"<(?:script|link)\b[^>]+>", bundle["html"], re.IGNORECASE):
            assert _EXTERNAL_ORIGIN_RE.search(tag.group(0)) is None

    js_chunks: dict[str, str] = bundle_en["js_chunks"]
    assert len(js_chunks) >= 2, f"Expected >= 2 JS chunks, got {sorted(js_chunks)}"
    for rel, js_text in js_chunks.items():
        hit = EAC_BANNED_REGEX.search(js_text)
        assert hit is None, f"Banned EAC term {hit.group(0)!r} in {rel}"
        chk = subprocess.run(
            ["node", "--input-type=module", "--check"],
            input=js_text,
            text=True,
            capture_output=True,
            check=False,
        )
        assert chk.returncode == 0, f"ESM syntax check failed for {rel}: {chk.stderr}"

    all_css: str = bundle_en["all_css"]
    assert ".menu-dropdown" not in all_css, "Dead .menu-dropdown CSS should be pruned (M5 P2-F13)"
    assert "prefers-reduced-motion" in all_css
    assert _CSS_EXTERNAL_URL_RE.search(all_css) is None

    wasm_assets: dict[str, tuple[str, bytes]] = bundle_en["wasm_assets"]
    assert len(wasm_assets) >= 1, "Expected >= 1 .wasm bundle in /app-assets/"
    for rel, (ctype, raw) in wasm_assets.items():
        assert "application/wasm" in ctype.lower(), f"{rel}: {ctype!r}"
        assert raw.startswith(b"\x00asm"), f"{rel}: missing WASM magic header"

    # Preserved UI/CAD markers (d79ea90 ribbon, 2abc24e orientation/sync, bc4568d 10-tool CAD)
    all_js: str = bundle_en["all_js"]
    for marker in (
        "cadRibbonDeck",
        "topMenu_",
        "btnAidAutoSync",
        "inspBtnRotCw",
        "device_rotation_overrides_deg",
        "cadToolStrip",
        "cadToolMeasure",
        "cursorCoordsReadout",
    ):
        assert marker in all_js, f"Missing preserved UI marker {marker!r}"

    # 4. CLI deployment contracts (cyelec serve --workers & cyelec budget-gate --port)
    serve_help = subprocess.run(
        _cli_cmd("serve", "--help"), capture_output=True, text=True, check=False
    )
    assert serve_help.returncode == 0, serve_help.stderr
    assert "--workers" in serve_help.stdout

    gate_help = subprocess.run(
        _cli_cmd("budget-gate", "--help"), capture_output=True, text=True, check=False
    )
    assert gate_help.returncode == 0, gate_help.stderr
    assert "--port" in gate_help.stdout
