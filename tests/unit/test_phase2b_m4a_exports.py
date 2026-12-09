"""M4a export hardening & parallel PDF batch tests (defects #17/#18, P2-R6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from cyelec.models.electrical import TenantBranding
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render import pdf_export
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" '
    'viewBox="0 0 420 297"><rect x="10" y="10" width="100" height="50" fill="#1e88e5"/>'
    '<text x="20" y="40" font-size="8">{label}</text></svg>'
)


def _assert_text_cell(cell: Any) -> None:
    value = str(cell.value)
    assert cell.data_type == "s", f"{cell.coordinate} stored as {cell.data_type}"
    assert not value.startswith(("=", "+", "-", "@")), f"{cell.coordinate}={value!r}"


def test_defect18_xlsx_injection_guard_on_boq_eac_and_hmy_sheets(tmp_path: Path) -> None:
    """User-controlled BOQ / EAC Application / HMY 58 cells are neutralized (CWE-1236)."""
    dxf = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, tmp_path / "apt.dxf")
    design = run_phase2_pipeline(dxf).design
    assert design.boq is not None and design.circuits

    first = design.circuits[0]
    evil_circ = first.model_copy(
        update={"spec": first.spec.model_copy(update={"description": "@SUM(1+1)*cmd"})}
    )
    items = list(design.boq.items)
    items[0] = items[0].model_copy(update={"description_en": '=HYPERLINK("http://x","y")'})
    items[1] = items[1].model_copy(update={"description_en": "+cmd|' /C calc'!A0"})
    evil = design.model_copy(
        update={
            "circuits": [evil_circ, *design.circuits[1:]],
            "boq": design.boq.model_copy(update={"items": items}),
            "branding": TenantBranding(firm_name="=1+2", engineer_name="-2+3"),
        }
    )

    out = export_load_schedule_xlsx(evil, tmp_path / "ls.xlsx")
    wb = openpyxl.load_workbook(out, data_only=False)

    _assert_text_cell(wb["HMY 58 Test Schedule"]["E5"])
    boq = wb["Bill of Quantities"]
    _assert_text_cell(boq["C5"])
    _assert_text_cell(boq["C6"])
    # Generated line-total formulas must stay live formulas.
    assert str(boq["H5"].value) == "=ROUND(F5*G5,2)"
    eac = wb["EAC Application"]
    _assert_text_cell(eac["D9"])
    _assert_text_cell(eac["D10"])
    assert str(eac["D9"].value).endswith("=1+2")


def test_defect17_multiboard_e204_has_no_pass_stamp() -> None:
    """Printable multi-board E-204 selectivity note carries no PASS stamp (zero-PASS invariant)."""
    p2 = run_phase2_pipeline(generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY))
    notes = [b.selectivity_note for b in p2.design.din_rail_boards if b.selectivity_note]
    assert notes, "expected at least one selectivity note"
    assert all("PASS" not in n for n in notes)
    assert any("Time+Current Selective" in n or "VERIFY DISCRIMINATION" in n for n in notes)
    assert "PASS (Time+Current" not in render_board_designs_svg(p2)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0", 0), ("1", 1), ("3", 3), ("99", 8)],
)
def test_pdf_export_workers_env(monkeypatch: pytest.MonkeyPatch, raw: str, expected: int) -> None:
    monkeypatch.setenv("CYELEC_PDF_WORKERS", raw)
    assert pdf_export.pdf_export_workers() == expected


def test_pdf_export_workers_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CYELEC_PDF_WORKERS", raising=False)
    assert 1 <= pdf_export.pdf_export_workers() <= 2


def test_batch_uses_patched_exporter_sequentially_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller-supplied (monkeypatched) exporter forces the in-process path, order preserved."""
    monkeypatch.setenv("CYELEC_PDF_WORKERS", "4")
    calls: list[str] = []

    def fake(svg: Path, pdf: Path, *, page_size: str, add_text_halos: bool) -> tuple[Path, bool]:
        calls.append(svg.name)
        return pdf, add_text_halos

    def boom(_workers: int) -> Any:
        raise AssertionError("pool must not be used with a patched exporter")

    monkeypatch.setattr(pdf_export, "_get_pdf_pool", boom)
    jobs = [(tmp_path / f"s{i}.svg", tmp_path / f"s{i}.pdf", "A3") for i in range(5)]
    out = pdf_export.export_svg_sheets_to_pdf_batch(jobs, sheet_exporter=fake)
    assert out == [p for _s, p, _pg in jobs]
    assert calls == [f"s{i}.svg" for i in range(5)]


def test_batch_falls_back_to_sequential_on_pool_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CYELEC_PDF_WORKERS", "2")
    monkeypatch.setattr(pdf_export, "is_weasyprint_available", lambda: True)

    def broken_pool(_workers: int) -> Any:
        raise OSError("no processes available")

    seen: list[str] = []

    def seq(svg: Path, pdf: Path, *, page_size: str, add_text_halos: bool) -> tuple[Path, bool]:
        seen.append(svg.name)
        return pdf, False

    original = pdf_export._PARALLEL_SAFE_HOOKS["export_svg_sheet_to_pdf"]
    monkeypatch.setattr(pdf_export, "_get_pdf_pool", broken_pool)
    monkeypatch.setitem(pdf_export._PARALLEL_SAFE_HOOKS, "export_svg_sheet_to_pdf", seq)
    monkeypatch.setattr(pdf_export, "export_svg_sheet_to_pdf", seq)
    jobs = [(tmp_path / f"f{i}.svg", tmp_path / f"f{i}.pdf", "A3") for i in range(3)]
    out = pdf_export.export_svg_sheets_to_pdf_batch(jobs, sheet_exporter=seq)
    assert out == [p for _s, p, _pg in jobs]
    assert seen == ["f0.svg", "f1.svg", "f2.svg"]
    assert original is not seq


def test_batch_parallel_matches_sequential_page_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real spawn-pool rendering produces the same PDFs (page count/size) as sequential."""
    if not pdf_export.is_weasyprint_available():
        pytest.skip("WeasyPrint not installed")
    import pypdfium2 as pdfium

    jobs_par, jobs_seq = [], []
    for i in range(3):
        svg = tmp_path / f"sheet{i}.svg"
        svg.write_text(_SVG.format(label=f"Sheet {i}"), encoding="utf-8")
        jobs_par.append((svg, tmp_path / f"par{i}.pdf", "A3"))
        jobs_seq.append((svg, tmp_path / f"seq{i}.pdf", "A3"))

    monkeypatch.setenv("CYELEC_PDF_WORKERS", "2")
    try:
        par = pdf_export.export_svg_sheets_to_pdf_batch(jobs_par)
    finally:
        pdf_export._reset_pdf_pool()
    monkeypatch.setenv("CYELEC_PDF_WORKERS", "1")
    seq = pdf_export.export_svg_sheets_to_pdf_batch(jobs_seq)

    assert par == [p for _s, p, _pg in jobs_par]
    assert seq == [p for _s, p, _pg in jobs_seq]
    for a, b in zip(par, seq, strict=True):
        assert a is not None and b is not None
        da, db = pdfium.PdfDocument(str(a)), pdfium.PdfDocument(str(b))
        assert len(da) == len(db) == 1
        assert da[0].get_size() == pytest.approx(db[0].get_size())


def test_p2r3_batched_ifc_export_contract(tmp_path: Path) -> None:
    """Batched IFC4 writer keeps the spatial/placement/pset contract and IFC4 cardinalities."""
    ifcopenshell = pytest.importorskip("ifcopenshell")
    import ifcopenshell.util.element as uel

    from cyelec.render.ifc_export import export_electrical_ifc, is_ifc_export_available

    assert is_ifc_export_available()
    p2 = run_phase2_pipeline(generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY))
    out = export_electrical_ifc(p2, tmp_path / "model.ifc")
    assert out is not None
    f = ifcopenshell.open(str(out))

    storeys = f.by_type("IfcBuildingStorey")
    rels = f.by_type("IfcRelContainedInSpatialStructure")
    assert len(rels) == len({r.RelatingStructure.id() for r in rels}) <= len(storeys)
    expected_psets = {
        "IfcSpace": "Pset_CyElecSpace",
        "IfcElectricDistributionBoard": "Pset_CyElecBoard",
        "IfcCableCarrierSegment": "Pset_CyElecConduit",
    }
    seen_reps: set[int] = set()
    for prod in f.by_type("IfcProduct"):
        if prod.is_a("IfcSpatialStructureElement"):
            continue
        parent = uel.get_container(prod) or uel.get_aggregate(prod)
        assert parent is not None and parent.is_a("IfcBuildingStorey"), prod
        assert prod.ObjectPlacement.PlacementRelTo == parent.ObjectPlacement
        assert len(prod.GlobalId) == 22
        reps = prod.Representation.Representations
        assert (
            len(reps) == 1 and reps[0].id() not in seen_reps
        )  # IFC4 OfProductRepresentation [0:1]
        seen_reps.add(reps[0].id())
        psets = uel.get_psets(prod)
        want = expected_psets.get(prod.is_a(), "Pset_CyElecDevice")
        if prod.is_a("IfcElectricDistributionBoard"):
            # DBs carry Pset_CyElecBoard; EAC meter cabinets are devices (Pset_CyElecDevice).
            assert {"Pset_CyElecBoard", "Pset_CyElecDevice"} & set(psets), list(psets)
            continue
        assert want in psets, (prod.is_a(), list(psets))
    circuits = f.by_type("IfcDistributionCircuit")
    assert len(circuits) == len(p2.design.circuits)
    for c in circuits:
        props = {
            p.Name: p.NominalValue.is_a()
            for rel in c.IsDefinedBy
            for p in rel.RelatingPropertyDefinition.HasProperties
        }
        assert props["Compliant"] == "IfcBoolean"
        assert props["BreakerInA"] == "IfcInteger"
        assert props["CableMm2"] == "IfcReal"
        assert props["CircuitId"] == "IfcLabel"
    assert len({e.GlobalId for e in f.by_type("IfcRoot")}) == len(f.by_type("IfcRoot"))
