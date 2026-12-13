"""Tier 2 boundary & negative tests for F09 (PDF/XLSX/manifest) & F10 (IFC4 BIM & DXF layout)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import ezdxf
import ifcopenshell
import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    assert_owasp_headers,
    check_dxf_zero_audit_errors,
)

from cyelec.models.building import BuildingModel, Point2D
from cyelec.models.spatial import ConduitSegment, Phase2DesignResult
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.eac_pack import write_deliverables_manifest
from cyelec.render.ifc_export import export_electrical_ifc
from cyelec.render.layout_dxf import export_electrical_layout_dxf
from cyelec.render.pdf_export import _validate_safe_pdf_url, export_svg_pages_to_pdf
from cyelec.render.schedule_xlsx import (
    _safe_csv_cell,
    _safe_xlsx_text,
    export_load_schedule_xlsx,
)
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx

pytestmark = pytest.mark.tier2


# ---------------------------------------------------------------------------
# F09: Vector PDF, Manifest & XLSX/CSV Export Security Bounds (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_xlsx_and_csv_formula_injection_guard_asymmetry() -> None:
    """_safe_xlsx_text quotes all 6 formula prefixes incl. '-5.2'; _safe_csv_cell allows floats."""
    for prefix in ("=", "+", "-", "@", "\t", "\r"):
        sample = f"{prefix}CMD('calc')"
        guarded = _safe_xlsx_text(sample)
        assert guarded == f"'{sample}", f"Expected leading quote for prefix {prefix!r}: {guarded!r}"

    # Documented asymmetry on negative numeric text
    assert _safe_xlsx_text("-5.2") == "'-5.2"
    assert _safe_xlsx_text("+3.14") == "'+3.14"
    assert _safe_csv_cell("-5.2") == "-5.2"
    assert _safe_csv_cell("+3.14") == "+3.14"

    # Non-numeric dangerous strings MUST still be quoted in CSV
    for dangerous in ("=CMD()", "+SUM(1,2)", "@foo", "-1+1", "\t=1", "\r=2"):
        assert _safe_csv_cell(dangerous) == f"'{dangerous}"

    # Safe plain strings & non-string values pass through untouched
    assert _safe_xlsx_text("") == ""
    assert _safe_xlsx_text("Living Room") == "Living Room"
    assert _safe_csv_cell("") == ""
    assert _safe_csv_cell(42.5) == 42.5


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_malicious_project_name_neutralized_in_exported_xlsx(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Formula-injection project_name is neutralized in load_schedule & tender_boq workbooks."""
    evil_name = '=HYPERLINK("http://evil.invalid","click")'
    design_copy = solved_apartment_3bed.design.model_copy(deep=True)
    design_copy.building.project_name = evil_name

    sched_path = export_load_schedule_xlsx(
        design_copy,
        tmp_path / "load_schedule.xlsx",
        spatial=solved_apartment_3bed.spatial,
    )
    boq_path = export_tender_boq_10section_xlsx(
        design_copy,
        tmp_path / "tender_boq_10section.xlsx",
    )

    for wb_path in (sched_path, boq_path):
        wb = openpyxl.load_workbook(wb_path, data_only=False)
        seen = 0
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    for cell in row:
                        if isinstance(cell, str) and "HYPERLINK" in cell:
                            seen += 1
                            assert not cell.startswith("="), (
                                f"Unescaped formula injection in {wb_path.name}!{ws.title}: "
                                f"{cell!r}"
                            )
        finally:
            wb.close()
        assert seen >= 1, f"Expected >= 1 HYPERLINK project_name cell in {wb_path.name}"


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_validate_safe_pdf_url_rejects_untrusted_and_oversized_uris() -> None:
    """_validate_safe_pdf_url rejects external, file://, relative, svg & >512 KiB PNG data URIs."""
    oversized_b64 = base64.b64encode(b"\x89PNG" + b"A" * (520 * 1024)).decode("ascii")
    bad_urls = [
        "http://example.com/logo.png",
        "https://cdn.example.com/font.woff2",
        "file:///etc/passwd",
        "../secret.png",
        "/etc/hostname",
        "data:image/svg+xml;base64,PHN2Zz48c2NyaXB0Lz48L3N2Zz4=",
        "data:text/html;base64,PGh0bWw+",
        f"data:image/png;base64,{oversized_b64}",
        "javascript:alert(1)",
        "",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError):
            _validate_safe_pdf_url(url)

    # Small valid PNG base64 URI is accepted
    tiny_png = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
    assert _validate_safe_pdf_url(tiny_png) == tiny_png


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_export_svg_pages_to_pdf_empty_list_returns_none_tuple(tmp_path: Path) -> None:
    """export_svg_pages_to_pdf([]) returns exact (None, None) without creating a file."""
    out_pdf = tmp_path / "should_not_exist.pdf"
    result_path, flag = export_svg_pages_to_pdf([], out_pdf)
    assert result_path is None
    assert flag is None
    assert not out_pdf.exists()


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_manifest_skips_missing_paths_and_excludes_self(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """write_deliverables_manifest skips non-existent files and never self-lists manifest_json."""
    real_file = tmp_path / "real_artifact.txt"
    real_file.write_text("cyelec-deterministic-artifact", encoding="utf-8")
    missing_file = tmp_path / "does_not_exist.pdf"
    subdir = tmp_path / "not_a_file_dir"
    subdir.mkdir()
    manifest_path = tmp_path / "manifest.json"

    deliverables = {
        "real": real_file,
        "missing": missing_file,
        "dir_entry": subdir,
    }
    written = write_deliverables_manifest(solved_apartment_3bed, deliverables, manifest_path)
    assert written == manifest_path
    assert manifest_path.is_file()

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_map = payload["files"]
    assert list(files_map.keys()) == ["real"]
    assert "missing" not in files_map
    assert "dir_entry" not in files_map
    assert "manifest_json" not in files_map
    assert files_map["real"]["filename"] == "real_artifact.txt"
    assert files_map["real"]["bytes"] == real_file.stat().st_size
    assert len(files_map["real"]["sha256"]) == 64


@pytest.mark.feature_f09
@pytest.mark.baseline_smoke
def test_t2_f09_tender_boq_blank_rate_sheet_has_empty_rates_and_if_formulas(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Contractor Tender (Blank) sheet leaves unit rates blank and guards totals with =IF(...)."""
    boq_path = export_tender_boq_10section_xlsx(
        solved_apartment_3bed.design,
        tmp_path / "tender_boq_10section.xlsx",
    )
    wb = openpyxl.load_workbook(boq_path, data_only=False)
    try:
        assert "Contractor Tender (Blank)" in wb.sheetnames
        ws = wb["Contractor Tender (Blank)"]
        if_formula_rows = 0
        non_empty_rate_cells: list[tuple[int, object]] = []
        for r_idx in range(1, ws.max_row + 1):
            row_vals = [ws.cell(r_idx, c).value for c in range(1, ws.max_column + 1)]
            # Detect line-item rows containing guarded =IF(...) formula in total column
            for c_idx, val in enumerate(row_vals, 1):
                if isinstance(val, str) and val.upper().startswith("=IF("):
                    if_formula_rows += 1
                    rate_val = ws.cell(r_idx, c_idx - 1).value if c_idx > 1 else None
                    if rate_val not in (None, ""):
                        non_empty_rate_cells.append((r_idx, rate_val))
                    break
        assert if_formula_rows >= 5, (
            f"Expected >=5 guarded =IF(...) total rows on blank sheet, got {if_formula_rows}"
        )
        assert not non_empty_rate_cells, (
            f"Blank-rate contractor sheet had pre-filled rate cells: {non_empty_rate_cells[:5]}"
        )
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# F10: IFC4 BIM & 4-Discipline R2018 DXF Layout Bounds (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_layout_dxf_allowed_underlay_dir_blocks_outside_traversal(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_electrical_layout_dxf never leaks an underlay DXF outside allowed_underlay_dir."""
    allowed_dir = tmp_path / "allowed"
    secret_dir = tmp_path / "outside_secret"
    allowed_dir.mkdir()
    secret_dir.mkdir()

    secret_dxf = secret_dir / "secret_underlay.dxf"
    doc = ezdxf.new("R2018")
    doc.layers.add("SECRET_LEAK_LAYER")
    msp = doc.modelspace()
    msp.add_text("SECRET_TOKEN_XYZ_999", dxfattribs={"layer": "SECRET_LEAK_LAYER"})
    doc.saveas(str(secret_dxf))

    traversal_path = allowed_dir / ".." / "outside_secret" / "secret_underlay.dxf"
    out_dxf = tmp_path / "exported_layout.dxf"

    try:
        produced = export_electrical_layout_dxf(
            solved_apartment_3bed,
            out_dxf,
            source_dxf_path=traversal_path,
            allowed_underlay_dir=allowed_dir,
        )
    except (ValueError, PermissionError):
        # Explicit rejection of traversal path is valid; no output file may remain
        assert not out_dxf.exists()
        return

    # If it fell back to clean R2018 export, verify zero leakage from outside_secret
    assert produced.is_file()
    assert check_dxf_zero_audit_errors(produced) == 0
    out_doc = ezdxf.readfile(str(produced))
    assert "SECRET_LEAK_LAYER" not in out_doc.layers
    raw_text = produced.read_text(encoding="utf-8", errors="ignore")
    assert "SECRET_TOKEN_XYZ_999" not in raw_text


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_layout_dxf_missing_source_dxf_produces_clean_r2018_zero_audit(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Missing source_dxf_path produces a valid clean R2018 DXF with 0 audit errors."""
    missing = tmp_path / "missing_underlay_12345.dxf"
    out_dxf = tmp_path / "clean_fallback.dxf"
    produced = export_electrical_layout_dxf(
        solved_apartment_3bed,
        out_dxf,
        source_dxf_path=missing,
    )
    assert produced == out_dxf and out_dxf.is_file()
    assert check_dxf_zero_audit_errors(out_dxf) == 0
    doc = ezdxf.readfile(str(out_dxf))
    assert doc.dxfversion == "AC1032"  # AutoCAD R2018
    assert len(list(doc.modelspace())) > 20


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_villa_2storey_ifc4_distinct_storeys_increasing_elevation(
    solved_villa_2storey: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Multi-storey villa_2storey IFC4 emits distinct storeys with GF elevation < 1F elevation."""
    ifc_path = export_electrical_ifc(solved_villa_2storey, tmp_path / "villa_2storey.ifc")
    assert ifc_path is not None and ifc_path.is_file()

    model = ifcopenshell.open(str(ifc_path))
    assert model.schema == "IFC4"
    storeys = model.by_type("IfcBuildingStorey")
    assert len(storeys) == 2, f"Expected 2 storeys (GF, 1F), got {len(storeys)}"

    by_name = {str(s.Name): float(s.Elevation) for s in storeys}
    assert len(by_name) == 2
    sorted_elevs = sorted(by_name.values())
    assert sorted_elevs[0] < sorted_elevs[1], f"Storey elevations must increase: {by_name}"
    if "GF" in by_name and "1F" in by_name:
        assert by_name["GF"] < by_name["1F"]


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_short_conduit_hop_under_50mm_no_degenerate_ifc_crash(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Ultra-short (<0.05 m) and zero-length conduit hops do not crash IFC4 export."""
    copy_res = solved_apartment_3bed.model_copy(deep=True)
    assert copy_res.spatial.routed_circuits
    first_rc = copy_res.spatial.routed_circuits[0]
    first_rc.segments.extend(
        [
            ConduitSegment(
                start_mm=Point2D(x_mm=1000.0, y_mm=1000.0),
                end_mm=Point2D(x_mm=1000.0, y_mm=1000.0),
                length_m=0.0,
                edge_key="degen-zero-hop",
            ),
            ConduitSegment(
                start_mm=Point2D(x_mm=1000.0, y_mm=1000.0),
                end_mm=Point2D(x_mm=1020.0, y_mm=1000.0),
                length_m=0.02,
                edge_key="micro-20mm-hop",
            ),
        ]
    )
    ifc_path = export_electrical_ifc(copy_res, tmp_path / "micro_hops.ifc")
    assert ifc_path is not None and ifc_path.is_file()
    model = ifcopenshell.open(str(ifc_path))
    assert model.schema == "IFC4"
    assert len(model.by_type("IfcCableCarrierSegment")) >= 1


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_ifc4_export_valid_utf8_step_with_greek_room_labels(
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """export_electrical_ifc emits valid UTF-8 STEP file for Greek room labels (ΣΑΛΟΝΙ/ΚΟΥΖΙΝΑ)."""
    greek_model = apartment_3bed_model.model_copy(deep=True)
    greek_model.project_name = "Διαμέρισμα Λευκωσίας"
    greek_model.rooms[0].raw_label = "ΣΑΛΟΝΙ"
    if len(greek_model.rooms) > 1:
        greek_model.rooms[1].raw_label = "ΚΟΥΖΙΝΑ"

    solved = run_phase2_pipeline(greek_model)
    ifc_path = export_electrical_ifc(solved, tmp_path / "greek_model.ifc")
    assert ifc_path is not None and ifc_path.is_file()

    step_text = ifc_path.read_text(encoding="utf-8", errors="strict")
    assert "ISO-10303-21;" in step_text
    assert "END-ISO-10303-21;" in step_text

    model = ifcopenshell.open(str(ifc_path))
    spaces = model.by_type("IfcSpace")
    assert len(spaces) == len(greek_model.rooms)
    labels = " ".join(f"{s.Name or ''} {s.LongName or ''}" for s in spaces)
    assert "ΣΑΛΟΝΙ" in labels
    if len(greek_model.rooms) > 1:
        assert "ΚΟΥΖΙΝΑ" in labels


@pytest.mark.feature_f10
@pytest.mark.baseline_smoke
def test_t2_f10_unknown_benchmark_template_ifc_route_returns_422(
    api_client: TestClient,
) -> None:
    """POST /v1/solve/benchmark/does_not_exist/ifc rejects unknown template with HTTP 422."""
    resp = api_client.post("/v1/solve/benchmark/does_not_exist/ifc")
    assert resp.status_code == 422, f"Expected 422, got {resp.status_code}: {resp.text}"
    assert_owasp_headers(resp.headers, expect_api_csp=True)
