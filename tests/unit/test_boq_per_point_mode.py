"""Tests for Issue #8: Cyprus Per-Point (τιμή ανά σημείο) vs. Itemized BOQ & Section 11 BWIC."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from cyelec.api.app import create_app
from cyelec.models.electrical import DesignOverrides
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.synth.benchmarks import generate_benchmark_dxf


def test_cyprus_per_point_mode_eliminates_final_cable_double_counting_and_adds_bwic(
    tmp_path: Path,
) -> None:
    """Per-point mode drops 1P <=6mm² PVC/20-25mm conduits, prices all-in points, and adds BWIC."""
    dxf_path = tmp_path / "apartment_3bed.dxf"
    generate_benchmark_dxf("apartment_3bed", dxf_path)

    res_default = run_phase2_pipeline(dxf_path)
    res_itemized = run_phase2_pipeline(
        dxf_path,
        overrides=DesignOverrides(boq_pricing_mode="itemized"),
    )
    res_per_point = run_phase2_pipeline(
        dxf_path,
        overrides=DesignOverrides(boq_pricing_mode="cyprus_per_point"),
    )

    assert res_default.design.boq is not None
    assert res_itemized.design.boq is not None
    assert res_per_point.design.boq is not None

    # 1. Default and explicit itemized mode produce 0.00% drift
    assert res_default.design.boq.pricing_mode == "itemized"
    assert res_itemized.design.boq.grand_total_eur == res_default.design.boq.grand_total_eur
    assert len(res_itemized.design.boq.items) == len(res_default.design.boq.items)

    # 2. Per-point mode strictly excludes final-circuit 20/25mm PVC conduits and 1P <=6mm² PVC wire
    pp_boq = res_per_point.design.boq
    assert pp_boq.pricing_mode == "cyprus_per_point"
    assert "Cyprus Per-Point" in pp_boq.rates_version

    conduit_descs = [it.description_en for it in pp_boq.items if it.category == "Conduits"]
    assert not any("20 mm PVC" in d or "25 mm PVC" in d for d in conduit_descs), conduit_descs

    cable_descs = [it.description_en for it in pp_boq.items if it.category == "Cables"]
    assert not any(
        "Cu PVC Cable (H07V-U)" in d and "3-core" in d for d in cable_descs
    ), cable_descs

    # 3. Point items use 'pt' unit with bilingual EN/EL Cyprus point copy
    pt_items = [it for it in pp_boq.items if it.unit == "pt"]
    assert len(pt_items) >= 6
    assert any("All-in Cyprus Point Rate" in it.description_en for it in pt_items)
    assert any("Τιμή ανά Σημείο Κύπρου" in it.description_el for it in pt_items)

    # 4. Section 11 Builders' Work (BWIC) items are present & priced
    bw_items = [it for it in pp_boq.items if it.category == "Builders Work"]
    assert len(bw_items) == 4
    assert sum(it.total_eur for it in bw_items) > 400.0

    # 5. Realistic Cyprus residential €/m² ballpark (excl. VAT)
    eur_per_m2 = pp_boq.subtotal_eur / max(1.0, res_per_point.design.building.total_floor_area_m2)
    assert 35.0 <= eur_per_m2 <= 180.0, f"Unexpected Cyprus per-point €/m²: {eur_per_m2:.1f}"


def test_per_point_retains_submains_and_exports_11section_tender_xlsx_and_api(
    tmp_path: Path,
) -> None:
    """Multi-storey sub-mains remain priced in per-point mode; XLSX emits Section 11 + API works."""
    dxf_path = tmp_path / "villa_2storey.dxf"
    generate_benchmark_dxf("villa_2storey", dxf_path)

    res_itemized = run_phase2_pipeline(dxf_path)
    res_pp = run_phase2_pipeline(
        dxf_path,
        overrides=DesignOverrides(boq_pricing_mode="cyprus_per_point"),
    )
    res_pp_blank = run_phase2_pipeline(
        dxf_path,
        overrides=DesignOverrides(boq_pricing_mode="cyprus_per_point", tender_boq_blank_rates=True),
    )

    assert res_pp.design.boq is not None
    assert res_pp_blank.design.boq is not None
    # Sub-main cables MUST still be present in Cables section (no omission of rising feeders!)
    assert any(it.category == "Cables" for it in res_pp.design.boq.items)
    # Blank tender mode zeros rates & totals while keeping all quantities
    assert res_pp_blank.design.boq.grand_total_eur == 0.0
    assert len(res_pp_blank.design.boq.items) == len(res_pp.design.boq.items)
    assert all(it.quantity > 0.0 for it in res_pp_blank.design.boq.items)

    # Itemized workbook stays 10 sections; Per-Point workbook expands cleanly to 11 sections
    xlsx_10 = export_tender_boq_10section_xlsx(res_itemized.design, tmp_path / "boq_10.xlsx")
    xlsx_11 = export_tender_boq_10section_xlsx(res_pp.design, tmp_path / "boq_11.xlsx")

    wb10 = load_workbook(xlsx_10, data_only=False)
    sum10_secs = [wb10["Tender Summary"].cell(row=r, column=1).value for r in range(5, 16)]
    assert "SEC 10" in sum10_secs
    assert "SEC 11" not in sum10_secs

    wb11 = load_workbook(xlsx_11, data_only=False)
    sum11_secs = [wb11["Tender Summary"].cell(row=r, column=1).value for r in range(5, 17)]
    assert "SEC 10" in sum11_secs
    assert "SEC 11" in sum11_secs
    assert "11-SECTION" in str(wb11["Tender Summary"]["A1"].value)
    assert "Cyprus Per-Point" in str(wb11["Tender Summary"]["A2"].value)

    # FastAPI endpoint honors boq_pricing_mode override
    client = TestClient(create_app())
    resp = client.post(
        "/v1/solve/benchmark/apartment_3bed",
        json={"boq_pricing_mode": "cyprus_per_point"},
    )
    assert resp.status_code == 200, resp.text
    boq_json = resp.json()["result"]["design"]["boq"]
    assert boq_json["pricing_mode"] == "cyprus_per_point"
    assert any(it["category"] == "Builders Work" for it in boq_json["items"])
