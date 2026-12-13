"""Tier 1 happy-path tests for F09 (PDF/AcroForm/XLSX/ZIP) & F10 (IFC4 BIM & R2018 DXF)."""

from __future__ import annotations

import csv
import hashlib
import json
import zipfile
from pathlib import Path

import ezdxf
import ifcopenshell
import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    build_minimal_house_dxf,
    check_dxf_zero_audit_errors,
    inspect_pdf_metrics,
)

from cyelec.models.building import BenchmarkTemplate, BuildingModel
from cyelec.models.electrical import DesignOverrides, ReportLanguage
from cyelec.models.spatial import Phase2DesignResult
from cyelec.pipeline import export_phase1_deliverables, run_phase2_pipeline
from cyelec.render.eac_acroform import export_eac_acroform_pdfs
from cyelec.render.eac_pack import build_submission_zip, write_deliverables_manifest
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.ifc_export import export_electrical_ifc
from cyelec.render.layout_dxf import (
    export_discipline_layout_dxfs,
    export_electrical_layout_dxf,
)
from cyelec.render.pdf_export import export_svg_sheet_to_pdf
from cyelec.render.schedule_xlsx import (
    _safe_xlsx_text,
    export_boq_csv,
    export_load_schedule_csv,
    export_load_schedule_xlsx,
)
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.synth.benchmarks import generate_benchmark_dxf

pytestmark = pytest.mark.tier1


def _collect_formulas(wb: openpyxl.Workbook) -> list[str]:
    formulas: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for val in row:
                if isinstance(val, str) and val.startswith("="):
                    formulas.append(val)
    return formulas


# ---------------------------------------------------------------------------
# F09 — Vector PDF, Fillable AcroForm, Submission Pack & XLSX (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f09
def test_f09_load_schedule_xlsx_six_sheets_formulas_and_print_setup(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_load_schedule_xlsx writes exact 6 sheets, C9 freeze, live formulas & fitToPage."""
    out_xlsx = export_load_schedule_xlsx(
        solved_apartment_3bed.design,
        tmp_path / "load_schedule.xlsx",
        spatial=solved_apartment_3bed.spatial,
    )
    assert out_xlsx.is_file() and out_xlsx.stat().st_size > 5_000

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    try:
        assert wb.sheetnames == [
            "Load Schedule",
            "EAC & Review Flags",
            "Bill of Quantities",
            "EAC Application",
            "HMY 58 Test Schedule",
            "Luminaire & Switching",
        ]
        assert wb["Load Schedule"].freeze_panes == "C9"
        for ws in wb.worksheets:
            assert ws.sheet_properties.pageSetUpPr.fitToPage is True, ws.title
            assert ws.page_setup.fitToWidth == 1, ws.title
            assert ws.page_setup.fitToHeight == 0, ws.title

        formulas = _collect_formulas(wb)
        assert any(f.startswith("=ROUND(") or "ROUND(" in f for f in formulas)
        assert any("SUM(" in f for f in formulas)
    finally:
        wb.close()


@pytest.mark.baseline_smoke
@pytest.mark.feature_f09
def test_f09_tender_boq_10section_xlsx_three_sheets_cross_formulas(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_tender_boq_10section_xlsx writes exact 3 sheets with cross-sheet formulas."""
    out_xlsx = export_tender_boq_10section_xlsx(
        solved_apartment_3bed.design,
        tmp_path / "tender_boq_10section.xlsx",
    )
    assert out_xlsx.is_file() and out_xlsx.stat().st_size > 4_000

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    try:
        assert wb.sheetnames == [
            "Tender Summary",
            "Engineer Estimate (Priced)",
            "Contractor Tender (Blank)",
        ]
        for ws in wb.worksheets:
            assert ws.sheet_properties.pageSetUpPr.fitToPage is True, ws.title
            assert ws.page_setup.fitToWidth == 1, ws.title
            assert ws.page_setup.fitToHeight == 0, ws.title

        formulas = _collect_formulas(wb)
        assert any("!" in f for f in formulas), "Expected cross-sheet formulas in Tender Summary"
        assert any("SUM(" in f for f in formulas)
    finally:
        wb.close()


@pytest.mark.baseline_smoke
@pytest.mark.feature_f09
def test_f09_safe_xlsx_text_and_csv_formula_sanitization(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """_safe_xlsx_text & CSV exporters neutralize leading =+-@\\t\\r formula triggers."""
    for prefix in ("=", "+", "-", "@", "\t", "\r"):
        raw = f"{prefix}CMD|' /C calc'!A0"
        sanitized = _safe_xlsx_text(raw)
        assert sanitized == f"'{raw}", f"Failed to neutralize prefix {prefix!r}"
    assert _safe_xlsx_text("Normal label 123") == "Normal label 123"
    assert _safe_xlsx_text("") == ""

    # Clone design with injected spreadsheet-formula text in a circuit description & BOQ item
    design_copy = solved_apartment_3bed.design.model_copy(deep=True)
    design_copy.circuits[0].spec.description = "=HYPERLINK(\"http://evil\",\"click\")"
    assert design_copy.boq is not None and len(design_copy.boq.items) >= 1
    design_copy.boq.items[0].description_en = "@SUM(1+1)*cmd"

    boq_csv = export_boq_csv(design_copy, tmp_path / "boq.csv")
    with boq_csv.open(encoding="utf-8", newline="") as fh:
        boq_rows = list(csv.reader(fh))
    assert boq_rows[0] == [
        "Item No.",
        "Category",
        "Description (EN)",
        "Description (EL)",
        "Unit",
        "Quantity",
        "Unit Rate (EUR)",
        "Total (EUR)",
    ]
    assert boq_rows[1][2].startswith("'@SUM(")

    sched_csv = export_load_schedule_csv(design_copy, tmp_path / "load_schedule.csv")
    with sched_csv.open(encoding="utf-8", newline="") as fh:
        sched_rows = list(csv.reader(fh))
    assert len(sched_rows[0]) == 40
    assert any(cell.startswith("'=HYPERLINK(") for cell in sched_rows[1])


@pytest.mark.feature_f09
def test_f09_svg_sheet_to_pdf_iso_dims_searchable_greek_and_dark_ink(
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """E-100 Greek SVG -> PDF has exact ISO A3 dims (±0.5 mm), searchable Greek & dark ink."""
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    svg_path = tmp_path / "e100_el.svg"
    svg_path.write_text(render_floorplan_svg(p2_el, discipline="combined"), encoding="utf-8")

    pdf_path, flag = export_svg_sheet_to_pdf(svg_path, tmp_path / "e100_el.pdf")
    assert flag is None, f"Unexpected PDF export flag: {flag}"
    assert pdf_path is not None and pdf_path.is_file()

    metrics = inspect_pdf_metrics(pdf_path)
    assert metrics["page_count"] == 1
    w_mm, h_mm = metrics["page_dims_mm"][0]
    assert w_mm == pytest.approx(420.0, abs=0.5)
    assert h_mm == pytest.approx(297.0, abs=0.5)
    assert "ΣΑΛΟΝΙ" in metrics["text_all"]
    assert "ΚΟΥΖΙΝΑ" in metrics["text_all"]
    dark_px = metrics["count_central_dark_pixels"](page_index=0, threshold=90)
    assert dark_px > 4_000, f"Floorplan PDF appears blank ({dark_px} dark px)"


@pytest.mark.feature_f09
def test_f09_eac_acroform_pdfs_interactive_formtype_1(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_eac_acroform_pdfs emits both official fillable PDFs with formtype == 1."""
    outs = export_eac_acroform_pdfs(solved_apartment_3bed, tmp_path)
    expected = {
        "eac_form_edd516_fillable_pdf": "EAC_Form_EDD516_EDD707_Fillable.pdf",
        "hmy_58_18_1_fillable_pdf": "HMY_58_18_1_Certificate_Fillable.pdf",
    }
    for key, filename in expected.items():
        assert key in outs, f"Missing AcroForm key {key!r}"
        path = outs[key]
        assert path.name == filename
        assert path.is_file() and path.stat().st_size > 1_000
        metrics = inspect_pdf_metrics(path)
        assert metrics["page_count"] >= 1
        assert metrics["form_type"] == 1, f"{filename} missing AcroForm dictionary"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f09
def test_f09_deliverables_manifest_sha256_and_byte_counts(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """write_deliverables_manifest writes accurate SHA-256 hashes & byte sizes for all files."""
    outs = export_phase1_deliverables(solved_apartment_3bed.design, tmp_path / "p1")
    manifest_path = write_deliverables_manifest(
        solved_apartment_3bed,
        outs,
        tmp_path / "p1" / "manifest.json",
    )
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["project_name"] == solved_apartment_3bed.design.building.project_name
    assert manifest["pipeline_version"]
    assert "files" in manifest and set(manifest["files"].keys()) == set(outs.keys())
    for key, file_path in outs.items():
        entry = manifest["files"][key]
        raw = file_path.read_bytes()
        assert entry["filename"] == file_path.name
        assert entry["bytes"] == len(raw)
        assert entry["sha256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.feature_f09
def test_f09_submission_zip_stored_for_pdf_xlsx_deflated_for_text(tmp_path: Path) -> None:
    """build_submission_zip uses ZIP_STORED for .pdf/.xlsx and ZIP_DEFLATED for .svg/.dxf/.json."""
    files = {
        "sheet_pdf": tmp_path / "E100_combined_layout.pdf",
        "sched_xlsx": tmp_path / "load_schedule.xlsx",
        "sheet_svg": tmp_path / "E100_combined_layout.svg",
        "layout_dxf": tmp_path / "electrical_layout.dxf",
        "manifest_json": tmp_path / "manifest.json",
    }
    payloads = {
        "sheet_pdf": b"%PDF-1.4\n" + (b"0123456789ABCDEF" * 256) + b"\n%%EOF\n",
        "sched_xlsx": b"PK\x03\x04" + (b"XLSXDATA" * 256),
        "sheet_svg": (
            '<svg xmlns="http://www.w3.org/2000/svg">' + ("<rect width='1' height='1'/>" * 200)
            + "</svg>"
        ).encode("utf-8"),
        "layout_dxf": ("0\nSECTION\n2\nENTITIES\n" + ("0\nLINE\n8\nE-PWR\n" * 200)
                       + "0\nENDSEC\n0\nEOF\n").encode("ascii"),
        "manifest_json": json.dumps({"files": {f"k{i}": i for i in range(100)}}).encode("utf-8"),
    }
    for key, path in files.items():
        path.write_bytes(payloads[key])

    out_zip = build_submission_zip(files, tmp_path / "eac_submission_pack.zip")
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        infos = {info.filename: info for info in zf.infolist()}
        assert set(infos.keys()) == {p.name for p in files.values()}
        assert infos["E100_combined_layout.pdf"].compress_type == zipfile.ZIP_STORED
        assert infos["load_schedule.xlsx"].compress_type == zipfile.ZIP_STORED
        assert infos["E100_combined_layout.svg"].compress_type == zipfile.ZIP_DEFLATED
        assert infos["electrical_layout.dxf"].compress_type == zipfile.ZIP_DEFLATED
        assert infos["manifest.json"].compress_type == zipfile.ZIP_DEFLATED
        for key, path in files.items():
            assert zf.read(path.name) == payloads[key]


# ---------------------------------------------------------------------------
# F10 — IFC4 BIM & 4-Discipline R2018 DXF Layout Exports (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f10
def test_f10_ifc4_export_valid_schema_meters_and_space_count(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_electrical_ifc writes valid IFC4 model in METERS with exact IfcSpace count."""
    out_ifc = export_electrical_ifc(solved_apartment_3bed, tmp_path / "electrical_model.ifc")
    assert out_ifc is not None and out_ifc.is_file()
    assert out_ifc.stat().st_size > 10_000

    ifc = ifcopenshell.open(str(out_ifc))
    assert ifc.schema == "IFC4"
    si_length_units = [
        u for u in ifc.by_type("IfcSIUnit") if getattr(u, "UnitType", None) == "LENGTHUNIT"
    ]
    assert any(u.Name == "METRE" and u.Prefix is None for u in si_length_units)
    assert len(ifc.by_type("IfcSpace")) == len(solved_apartment_3bed.design.building.rooms)
    assert len(ifc.by_type("IfcElectricDistributionBoard")) >= 1
    assert len(ifc.by_type("IfcDistributionCircuit")) == len(solved_apartment_3bed.design.circuits)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f10
def test_f10_ifc4_export_attaches_five_custom_psets(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """IFC4 model attaches all 5 custom Pset_CyElec* property sets with non-empty properties."""
    out_ifc = export_electrical_ifc(solved_apartment_3bed, tmp_path / "psets_model.ifc")
    assert out_ifc is not None and out_ifc.is_file()

    ifc = ifcopenshell.open(str(out_ifc))
    psets = ifc.by_type("IfcPropertySet")
    pset_names = {ps.Name for ps in psets}
    expected = {
        "Pset_CyElecSpace",
        "Pset_CyElecBoard",
        "Pset_CyElecCircuit",
        "Pset_CyElecDevice",
        "Pset_CyElecConduit",
    }
    assert expected.issubset(pset_names), f"Missing Psets: {sorted(expected - pset_names)}"
    for name in expected:
        matching = [ps for ps in psets if ps.Name == name]
        assert any(len(ps.HasProperties) >= 1 for ps in matching), f"Empty Pset {name}"


@pytest.mark.feature_f10
def test_f10_api_benchmark_ifc_endpoint_returns_step_ifc4(api_client: TestClient) -> None:
    """POST /v1/solve/benchmark/apartment_3bed/ifc returns application/x-step IFC4 payload."""
    resp = api_client.post(
        "/v1/solve/benchmark/apartment_3bed/ifc",
        headers={"X-Tenant-ID": "f10-ifc-tenant"},
        json={},
    )
    assert resp.status_code == 200, resp.text
    assert "application/x-step" in resp.headers.get("content-type", "").lower()
    assert resp.headers.get("x-tenant-id") == "f10-ifc-tenant"
    assert len(resp.content) > 10_000
    head = resp.content[:1024].decode("utf-8", errors="replace")
    assert "ISO-10303-21;" in head
    assert "FILE_SCHEMA(('IFC4'))" in head


@pytest.mark.baseline_smoke
@pytest.mark.feature_f10
def test_f10_export_electrical_layout_dxf_four_disciplines_zero_audit_errors(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """export_electrical_layout_dxf writes valid R2018 DXFs for all 4 disciplines (0 errors)."""
    for discipline in ("combined", "lighting", "power", "elv"):
        out_path = export_electrical_layout_dxf(
            solved_apartment_3bed,
            tmp_path / f"layout_{discipline}.dxf",
            discipline=discipline,
        )
        assert out_path.is_file() and out_path.stat().st_size > 2_000
        doc = ezdxf.readfile(str(out_path))
        assert doc.dxfversion == "AC1032", f"Expected R2018 (AC1032) for {discipline}"
        assert check_dxf_zero_audit_errors(out_path) == 0, f"Audit errors in {discipline}"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f10
def test_f10_export_discipline_layout_dxfs_three_files_with_underlay(tmp_path: Path) -> None:
    """export_discipline_layout_dxfs writes 3 expected files preserving underlay & 0 errors."""
    src_dxf = build_minimal_house_dxf(tmp_path / "underlay_src.dxf")
    p2 = run_phase2_pipeline(src_dxf)

    outs = export_discipline_layout_dxfs(p2, tmp_path / "dxfs", source_dxf_path=src_dxf)
    assert set(outs.keys()) == {"e101_lighting_dxf", "e102_power_dxf", "layout_dxf"}
    for key, path in outs.items():
        assert path.is_file(), f"Missing {key}: {path}"
        assert check_dxf_zero_audit_errors(path) == 0, f"DXF audit errors in {key}"
        doc = ezdxf.readfile(str(path))
        layers = {ent.dxf.layer for ent in doc.modelspace()}
        assert any(layer.startswith("A-") for layer in layers), (
            f"Underlay architectural layers missing in {key}: {sorted(layers)}"
        )


@pytest.mark.baseline_smoke
@pytest.mark.feature_f10
def test_f10_electrical_layout_dxf_places_e_layers_and_text_annotations(tmp_path: Path) -> None:
    """Exported electrical layout DXF populates E-* discipline layers & text annotations."""
    src_dxf = tmp_path / "apt3_src.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=src_dxf)
    p2 = run_phase2_pipeline(src_dxf)

    out_dxf = export_electrical_layout_dxf(
        p2,
        tmp_path / "apt3_combined.dxf",
        source_dxf_path=src_dxf,
        discipline="combined",
    )
    assert check_dxf_zero_audit_errors(out_dxf) == 0

    doc = ezdxf.readfile(str(out_dxf))
    msp = doc.modelspace()
    e_layers = {ent.dxf.layer for ent in msp if ent.dxf.layer.startswith("E-")}
    assert len(e_layers) >= 3, f"Expected >= 3 E-* discipline layers, got {sorted(e_layers)}"

    text_entities = [ent for ent in msp if ent.dxftype() in {"TEXT", "MTEXT"}]
    assert len(text_entities) >= 10
    e_text = [ent for ent in text_entities if ent.dxf.layer.startswith("E-")]
    assert len(e_text) >= 1
