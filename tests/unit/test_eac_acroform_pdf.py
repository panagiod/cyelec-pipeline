"""Unit & API tests for Issue #7: official fillable Cyprus EAC & HMY 58.18-1 AcroForm PDFs."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.models.building import BenchmarkTemplate
from cyelec.models.electrical import DesignOverrides, EacProjectMetadata, TenantBranding
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.eac_acroform import (
    export_eac_acroform_pdfs,
    render_eac_edd516_acroform_html,
    render_hmy_58_18_1_acroform_html,
)
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_fillable_eac_and_hmy_acroform_pdfs_contain_interactive_forms(tmp_path: Path) -> None:
    """Both EAC Ε-ΔΔ-516/707 and Η.Μ.Υ. 58.18-1 PDFs emit real AcroForm widgets (formtype==1)."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS)
    overrides = DesignOverrides(
        branding=TenantBranding(
            firm_name="Cyprus MEP Consultants Ltd",
            engineer_name="Nikos Papadopoulos",
            etek_reg_no="ETEK-A12345",
        ),
        eac_metadata=EacProjectMetadata(
            district="Λευκωσία / Nicosia",
            municipality="Στρόβολος",
            building_permit_no="BP-2026-441",
            owner_name="Eleni Georgiou",
            eac_premises_no="02-884122-0",
            contractor_name="A. Christou Electrical",
            contractor_hmy_reg="HMY-E-4421",
        ),
    )
    p2 = run_phase2_pipeline(bldg, overrides=overrides)

    # HTML contains Greek+English inputs, pre-filled metadata, and per-circuit site-test cells
    eac_html = render_eac_edd516_acroform_html(p2)
    assert "Ε-ΔΔ-516" in eac_html
    assert "Eleni Georgiou" in eac_html
    assert "BP-2026-441" in eac_html
    assert 'name="multi_meter_bank" value="yes" checked' in eac_html

    hmy_html = render_hmy_58_18_1_acroform_html(p2)
    assert "Η.Μ.Υ. 58.18-1" in hmy_html
    assert "r1r2_" in hmy_html
    assert "rcd5_" in hmy_html

    outs = export_eac_acroform_pdfs(p2, tmp_path)
    assert "eac_form_edd516_fillable_pdf" in outs
    assert "hmy_58_18_1_fillable_pdf" in outs

    for key, pdf_path in outs.items():
        raw = pdf_path.read_bytes()
        assert raw.startswith(b"%PDF-"), f"{key} is not a valid PDF"
        doc = pdfium.PdfDocument(raw)
        try:
            assert len(doc) >= 1
            # pypdfium2 FPDF_FORMTYPE_ACROFORM == 1
            assert doc.get_formtype() == 1, f"{key} missing interactive AcroForm dictionary"
        finally:
            doc.close()


def test_phase3_export_and_api_endpoint_emit_acroform_pdfs(tmp_path: Path) -> None:
    """export_phase3_deliverables(export_pdf=True) & direct API endpoint emit AcroForm PDFs."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    p2 = run_phase2_pipeline(bldg)
    outs = export_phase3_deliverables(p2, tmp_path / "pack", export_pdf=True)
    assert outs["eac_form_edd516_fillable_pdf"].is_file()
    assert outs["hmy_58_18_1_fillable_pdf"].is_file()

    app = create_app()
    client = TestClient(app)
    for kind in ("eac_edd516", "hmy_58_18_1"):
        resp = client.post(f"/v1/solve/benchmark/apartment_3bed/acroform/{kind}", json={})
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.content.startswith(b"%PDF-")
        doc = pdfium.PdfDocument(resp.content)
        try:
            assert doc.get_formtype() == 1
        finally:
            doc.close()
