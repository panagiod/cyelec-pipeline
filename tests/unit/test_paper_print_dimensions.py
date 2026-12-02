"""Verification tests for BS EN ISO 216 / ISO 5457 print-ready paper dimensions and scale."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium
import pytest
from ezdxf.filemanagement import readfile as dxf_readfile

from cyelec.models.building import BenchmarkTemplate
from cyelec.models.electrical import DesignOverrides, ReportLanguage
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import find_svg_text_bbox_overlaps
from cyelec.render.paper import (
    ISO_MARGIN_BOTTOM_MM,
    ISO_MARGIN_LEFT_MM,
    ISO_MARGIN_RIGHT_MM,
    ISO_MARGIN_TOP_MM,
    PX_PER_MM,
    select_floorplan_sheet,
    select_schematic_paper,
)
from cyelec.render.pdf_export import (
    _prepare_svg_for_weasyprint,
    is_weasyprint_available,
)
from cyelec.synth.benchmarks import generate_benchmark_dxf


def _pdf_page_mm(pdf_path: Path, page_idx: int = 0) -> tuple[float, float]:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        w_pt, h_pt = doc[page_idx].get_size()
        return round(w_pt * 25.4 / 72.0, 1), round(h_pt * 25.4 / 72.0, 1)
    finally:
        doc.close()


def _pdf_page_count(pdf_path: Path) -> int:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        return len(doc)
    finally:
        doc.close()


def test_iso_paper_selection_ladder_and_explicit_locks() -> None:
    """ISO paper selector chooses A3@1:50 default, upgrades cleanly, and honors explicit locks."""
    # Typical residential floor (12m x 10m) fits ISO A3 at exact 1:50
    res_spec = select_floorplan_sheet(12_000.0, 10_000.0)
    assert res_spec.paper.code == "A3"
    assert (res_spec.paper.width_mm, res_spec.paper.height_mm) == (420.0, 297.0)
    assert res_spec.scale_denom == 50
    assert res_spec.svg_scale == pytest.approx(PX_PER_MM / 50.0, rel=1e-6)

    # Large commercial office (30m x 15m) upgrades to ISO A2 at 1:100
    comm_spec = select_floorplan_sheet(30_000.0, 15_000.0)
    assert comm_spec.paper.code == "A2"
    assert (comm_spec.paper.width_mm, comm_spec.paper.height_mm) == (594.0, 420.0)
    assert comm_spec.scale_denom == 100

    # Explicit A3 lock keeps office on ISO A3 by stepping scale to 1:200
    a3_locked = select_floorplan_sheet(30_000.0, 15_000.0, preferred_paper="A3")
    assert a3_locked.paper.code == "A3"
    assert a3_locked.scale_denom in (100, 200)

    # Explicit 1:50 lock upgrades large commercial office to ISO A1 (841x594mm)
    scale_locked = select_floorplan_sheet(30_000.0, 15_000.0, preferred_scale="1:50")
    assert scale_locked.paper.code == "A1"
    assert (scale_locked.paper.width_mm, scale_locked.paper.height_mm) == (841.0, 594.0)
    assert scale_locked.scale_denom == 50

    # Schematics: small SLD -> A3, large 28-circuit SLD -> A2, explicit A3 lock -> A3
    assert select_schematic_paper(circuit_count=12, sheet_kind="sld").code == "A3"
    assert select_schematic_paper(circuit_count=28, sheet_kind="sld").code == "A2"
    assert (
        select_schematic_paper(preferred_paper="A3", circuit_count=28, sheet_kind="sld").code
        == "A3"
    )


def test_svg_exact_true_metric_scale_and_iso_5457_elements(tmp_path: Path) -> None:
    """Floorplan SVG embeds exact ISO paper size, true metric scale, scale bar & 0 overlaps."""
    dxf_path = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt.dxf")
    for lang in (ReportLanguage.EN, ReportLanguage.EL):
        res = run_phase2_pipeline(dxf_path, overrides=DesignOverrides(report_language=lang))
        svg = render_floorplan_svg(res, discipline="lighting")
        root = ET.fromstring(svg)

        assert root.attrib["data-paper-size"] == "A3"
        assert float(root.attrib["data-paper-w-mm"]) == pytest.approx(420.0, abs=0.1)
        assert float(root.attrib["data-paper-h-mm"]) == pytest.approx(297.0, abs=0.1)
        denom = int(root.attrib["data-scale-denom"])
        assert denom == 50
        assert float(root.attrib["data-scale"]) == pytest.approx(PX_PER_MM / denom, abs=1e-5)
        assert root.attrib["viewBox"] == "0 0 1260 891"
        plan_x0 = float(root.attrib["data-plan-x0"])
        plan_y0 = float(root.attrib["data-plan-y0"])
        plan_w = float(root.attrib["data-plan-w"])
        plan_h = float(root.attrib["data-plan-h"])
        assert 60.0 < plan_x0 < 400.0
        assert 60.0 < plan_y0 < 400.0
        assert 200.0 < plan_w < 960.0
        assert 200.0 < plan_h < 780.0
        assert "ISO 5457" in svg
        assert "1:50" in svg
        assert len(find_svg_text_bbox_overlaps(svg)) == 0


def test_weasyprint_text_halo_transform_strips_paint_order() -> None:
    """WeasyPrint SVG preparation removes paint-order CSS and emits two-pass vector text halos."""
    sample_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">'
        "<style>.cy-plan .room-lbl { fill: #334155; paint-order: stroke; "
        "stroke: #ffffff; stroke-width: 2.2px; stroke-linejoin: round; }</style>"
        '<text x="50" y="50" class="room-lbl">KITCHEN</text>'
        "</svg>"
    )
    fixed = _prepare_svg_for_weasyprint(sample_svg)
    assert "paint-order" not in fixed
    # White halo clone precedes crisp dark fill foreground text
    assert fixed.count(">KITCHEN</text>") == 2
    assert 'fill="none"' in fixed
    assert 'stroke="#ffffff"' in fixed
    assert 'stroke="none"' in fixed


@pytest.mark.skipif(not is_weasyprint_available(), reason="WeasyPrint optional extra not installed")
def test_printed_pdf_exact_iso_dimensions_and_multipage_e204(tmp_path: Path) -> None:
    """PDFs export at exact ISO mm (A3/A2/A4), E-204 splits 1 board/page, text prints dark."""
    # 1. Two-storey villa (3 boards: MDB, DB-GF, DB-1F) in Greek
    v_dxf = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, tmp_path / "villa2.dxf")
    v_res = run_phase2_pipeline(v_dxf, overrides=DesignOverrides(report_language=ReportLanguage.EL))
    v_out = export_phase3_deliverables(v_res, tmp_path / "villa_pack", export_pdf=True)

    # Per-floor & combined floorplans on exact ISO A3 Landscape (420 x 297 mm)
    for key in (
        "e100_combined_pdf",
        "e100_combined_gf_pdf",
        "e101_lighting_gf_pdf",
        "e102_power_1f_pdf",
        "e103_elv_gf_pdf",
        "e104_site_pdf",
        "e203_selectivity_pdf",
        "e301_details_pdf",
    ):
        assert key in v_out, f"Missing printable PDF key: {key}"
        w_mm, h_mm = _pdf_page_mm(v_out[key])
        assert w_mm == pytest.approx(420.0, abs=0.5), f"{key} width={w_mm}"
        assert h_mm == pytest.approx(297.0, abs=0.5), f"{key} height={h_mm}"

    # E-204 outputs 1 full-width ISO A3 page per distribution board (3 pages for MDB/DB-GF/DB-1F)
    assert _pdf_page_count(v_out["e204_boards_pdf"]) == len(v_res.design.din_rail_boards)
    assert _pdf_page_count(v_out["e204_boards_pdf"]) == 3
    for pi in range(3):
        w_mm, h_mm = _pdf_page_mm(v_out["e204_boards_pdf"], pi)
        assert (w_mm, h_mm) == pytest.approx((420.0, 297.0), abs=0.5)

    # Official EAC Application Form -> ISO A4 Portrait (210 x 297 mm)
    assert _pdf_page_mm(v_out["eac_form_pdf"]) == pytest.approx((210.0, 297.0), abs=0.5)
    # Engineering Calculation Report & Submission Pack -> ISO A4 Landscape (297 x 210 mm)
    assert _pdf_page_mm(v_out["calc_report_pdf"]) == pytest.approx((297.0, 210.0), abs=0.5)
    assert _pdf_page_mm(v_out["eac_pack_pdf"]) == pytest.approx((297.0, 210.0), abs=0.5)

    # Verify rendered E-101 GF PDF has searchable Greek text AND crisp dark ink inside viewport
    # (catches any regression of the WeasyPrint white-blob text bug)
    doc = pdfium.PdfDocument(str(v_out["e101_lighting_gf_pdf"]))
    try:
        pdf_txt = doc[0].get_textpage().get_text_range()
        assert "ΣΑΛΟΝΙ" in pdf_txt and "ΚΟΥΖΙΝΑ" in pdf_txt
        img = doc[0].render(scale=2.0).to_pil().convert("L")
        # Crop central floorplan region (avoid outer frame & right sidebar)
        w, h = img.size
        crop = img.crop((int(w * 0.12), int(h * 0.18), int(w * 0.68), int(h * 0.85)))
        pixels = (
            crop.get_flattened_data()
            if hasattr(crop, "get_flattened_data")
            else crop.getdata()
        )
        dark_pixels = sum(1 for px in pixels if px < 90)
        assert dark_pixels > 4_000, f"Floorplan PDF text/lines appear blank ({dark_pixels} dark px)"
    finally:
        doc.close()

    # 2. Explicit paper_size="A3" forces even 450m² Commercial Office + large SLD onto exact A3!
    off_dxf = generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE, tmp_path / "office.dxf")
    off_res = run_phase2_pipeline(off_dxf, overrides=DesignOverrides(paper_size="A3"))
    off_out = export_phase3_deliverables(off_res, tmp_path / "office_a3_pack", export_pdf=True)
    for key in ("e100_combined_pdf", "e101_lighting_pdf", "e201_sld_pdf", "e202_riser_pdf"):
        w_mm, h_mm = _pdf_page_mm(off_out[key])
        assert w_mm == pytest.approx(420.0, abs=0.5), f"{key} failed A3 lock: {w_mm}x{h_mm}"
        assert h_mm == pytest.approx(297.0, abs=0.5), f"{key} failed A3 lock: {w_mm}x{h_mm}"


def test_dxf_iso_5457_filing_margins_and_excel_a4_fit_to_width(tmp_path: Path) -> None:
    """DXF Paper Space uses 20mm ISO 5457 left filing margin and Excel sheets fit 1 page wide."""
    dxf_path = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt.dxf")
    res = run_phase2_pipeline(dxf_path)
    out = export_phase3_deliverables(res, tmp_path / "pack")

    # DXF Paper Space page setup margins follow BS EN ISO 5457 (10, 10, 10, 20) mm
    doc = dxf_readfile(str(out["layout_dxf"]))
    psp = doc.layouts.get("EAC-A3-1-50")
    layout_dxf = psp.dxf_layout.dxf
    assert layout_dxf.paper_width == pytest.approx(420.0, abs=0.5)
    assert layout_dxf.paper_height == pytest.approx(297.0, abs=0.5)
    assert layout_dxf.top_margin == pytest.approx(ISO_MARGIN_TOP_MM, abs=0.5)
    assert layout_dxf.right_margin == pytest.approx(ISO_MARGIN_RIGHT_MM, abs=0.5)
    assert layout_dxf.bottom_margin == pytest.approx(ISO_MARGIN_BOTTOM_MM, abs=0.5)
    assert layout_dxf.left_margin == pytest.approx(ISO_MARGIN_LEFT_MM, abs=0.5)

    # Excel Tender BOQ & Load Schedule worksheets fit A4 Landscape 1-page-wide
    for xlsx_key in ("tender_boq_xlsx", "xlsx"):
        wb = openpyxl.load_workbook(out[xlsx_key])
        for ws in wb.worksheets:
            ps_pr = ws.sheet_properties.pageSetUpPr
            assert ps_pr is not None and ps_pr.fitToPage is True, f"{xlsx_key}:{ws.title}"
            assert ws.page_setup.fitToWidth == 1, f"{xlsx_key}:{ws.title}"
            assert ws.page_setup.fitToHeight == 0, f"{xlsx_key}:{ws.title}"
