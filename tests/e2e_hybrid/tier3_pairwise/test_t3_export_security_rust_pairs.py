"""Tier 3 pairwise integration tests: IFC4/DXF export, security/EAC invariants & Hybrid Rust."""

from __future__ import annotations

import csv
import importlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import ezdxf
import ifcopenshell
import ifcopenshell.util.element as ifc_elem
import openpyxl
import pytest
from fastapi.testclient import TestClient
from tests.e2e_hybrid.helpers import (
    EAC_BANNED_REGEX,
    GOLDEN_PATH,
    assert_no_pass_or_egkrito_stamps,
    assert_svg_well_formed,
    build_cp1253_greek_dxf,
    build_minimal_house_dxf,
    check_dxf_zero_audit_errors,
    inspect_pdf_metrics,
    load_spa_manifest_bundle,
)

from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.models.building import BenchmarkTemplate, BuildingModel, Point2D
from cyelec.models.electrical import (
    CircuitCategory,
    CircuitSpec,
    CircuitTopology,
    DesignOverrides,
    ReportLanguage,
    TenantBranding,
)
from cyelec.models.spatial import (
    ConduitSegment,
    DeviceType,
    Phase2DesignResult,
    PlacedDevice,
    RoutedCircuit,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.cyprus_sheets import render_paired_lighting_power_svg
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.eac_acroform import (
    render_eac_edd516_acroform_html,
    render_hmy_58_18_1_acroform_html,
)
from cyelec.render.eac_pack import build_submission_zip, render_eac_submission_pack_html
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.ifc_export import export_electrical_ifc
from cyelec.render.layout_dxf import (
    export_discipline_layout_dxfs,
    export_electrical_layout_dxf,
)
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.schedule_xlsx import (
    export_boq_csv,
    export_load_schedule_csv,
    export_load_schedule_xlsx,
)
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.site_plan_dxf import render_site_plan_svg
from cyelec.render.sld import render_sld_svg
from cyelec.render.tender_boq_xlsx import export_tender_boq_10section_xlsx
from cyelec.solver.balancer import balance_three_phase_loads
from cyelec.solver.network_solver import compute_ring_kirchhoff_metrics
from cyelec.synth.benchmarks import generate_benchmark_dxf

pytestmark = pytest.mark.tier3

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_EXTERNAL_ORIGIN_RE = re.compile(r"""(?:src|href)\s*=\s*["']https?://""", re.IGNORECASE)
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


def _parse_numeric_prop(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d+(?:\.\d+)?", value)
        if m:
            return float(m.group(0))
    return None


def _all_workbook_string_cells(wb_path: Path) -> list[str]:
    wb = openpyxl.load_workbook(wb_path, data_only=False)
    try:
        vals: list[str] = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                for cell in row:
                    if isinstance(cell, str):
                        vals.append(cell)
        return vals
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Pair 1: F04 x F10 — Solved circuits, sub-boards & conduits -> IFC4 BIM
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
@pytest.mark.feature_f10
def test_t3_f04_f10_solved_circuits_subboards_and_conduits_to_ifc4(
    solved_villa_2storey: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Solved circuits, sub-boards & conduits export consistently to IFC4 with 5 Psets."""
    out_ifc = export_electrical_ifc(solved_villa_2storey, tmp_path / "villa.ifc")
    assert out_ifc is not None and out_ifc.is_file()

    ifc = ifcopenshell.open(str(out_ifc))
    assert ifc.schema == "IFC4"

    design = solved_villa_2storey.design
    ifc_circuits = ifc.by_type("IfcDistributionCircuit")
    assert len(ifc_circuits) == len(design.circuits)

    ifc_boards = ifc.by_type("IfcElectricDistributionBoard")
    assert len(ifc_boards) >= 3, f"Expected MDB + DB-GF + DB-1F, got {len(ifc_boards)}"
    assert len(ifc.by_type("IfcCableCarrierSegment")) > 0

    pset_names = {ps.Name for ps in ifc.by_type("IfcPropertySet") if ps.Name}
    assert _EXPECTED_PSETS.issubset(pset_names), (
        f"Missing custom Psets: {_EXPECTED_PSETS - pset_names}"
    )

    # Cross-check Pset_CyElecCircuit breaker & cable properties against solved circuits
    expected_breakers = {c.spec.circuit_id: float(c.breaker_in_a) for c in design.circuits}
    expected_cables = {c.spec.circuit_id: float(c.cable_mm2) for c in design.circuits}
    matched_circuits = 0
    for c_ent in ifc_circuits:
        psets = ifc_elem.get_psets(c_ent)
        cp = psets.get("Pset_CyElecCircuit", {})
        assert cp, f"IfcDistributionCircuit {c_ent.Name!r} missing Pset_CyElecCircuit"
        cid = str(cp.get("CircuitId") or cp.get("circuit_id") or c_ent.Name or "")
        # Locate circuit ID token (e.g. "C1")
        matched_id = next((k for k in expected_breakers if k == cid or cid.startswith(f"{k} ")), "")
        if matched_id:
            matched_circuits += 1
            breaker_vals = [
                _parse_numeric_prop(v)
                for k, v in cp.items()
                if "breaker" in k.lower() or "rating" in k.lower()
            ]
            cable_vals = [
                _parse_numeric_prop(v)
                for k, v in cp.items()
                if "cable" in k.lower() and "cpc" not in k.lower()
            ]
            assert any(
                bv is not None and abs(bv - expected_breakers[matched_id]) < 0.01
                for bv in breaker_vals
            ), f"Breaker mismatch on {matched_id}: {cp}"
            assert any(
                cv is not None and abs(cv - expected_cables[matched_id]) < 0.01
                for cv in cable_vals
            ), f"Cable mm2 mismatch on {matched_id}: {cp}"
    assert matched_circuits == len(design.circuits), (
        f"Matched {matched_circuits}/{len(design.circuits)} IFC circuits to solved specs"
    )


# ---------------------------------------------------------------------------
# Pair 2: F06 x F10 — Ingested DXF -> 4 discipline R2018 DXFs (0 audit errors)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
@pytest.mark.feature_f10
def test_t3_f06_f10_ingested_dxf_produces_four_discipline_r2018_dxfs_zero_audit_errors(
    tmp_path: Path,
) -> None:
    """Clean ingested DXF exports 4 discipline R2018 DXFs with underlay, E-* layers & 0 errors."""
    src_dxf = build_minimal_house_dxf(tmp_path / "arch_source.dxf")
    res = run_phase2_pipeline(src_dxf)

    out_dir = tmp_path / "dxfs"
    out_dir.mkdir(parents=True, exist_ok=True)
    outs = export_discipline_layout_dxfs(res, out_dir, source_dxf_path=src_dxf)
    elv_path = export_electrical_layout_dxf(
        res,
        out_dir / "E103_elv_layout.dxf",
        source_dxf_path=src_dxf,
        discipline="elv",
    )
    all_four = {
        "combined": outs["layout_dxf"],
        "lighting": outs["e101_lighting_dxf"],
        "power": outs["e102_power_dxf"],
        "elv": elv_path,
    }

    for disc, path in all_four.items():
        assert path.is_file() and path.stat().st_size > 1_000, f"Missing {disc} DXF"
        assert check_dxf_zero_audit_errors(path) == 0, f"Audit errors in {disc} DXF"
        doc = ezdxf.readfile(str(path))
        assert doc.dxfversion == "AC1032", f"{disc} DXF version {doc.dxfversion} != R2018 (AC1032)"
        layers = {layer.dxf.name for layer in doc.layers}
        assert any(name.startswith("E-") for name in layers), (
            f"{disc} DXF missing E-* electrical layers: {sorted(layers)[:12]}"
        )
        assert any(name in ("A-WALL", "A-ROOMS", "A-DOOR") for name in layers), (
            f"{disc} DXF did not preserve architectural underlay layers"
        )


# ---------------------------------------------------------------------------
# Pair 3: F08 x F11 — Greek EL SVGs: EAC 2026 banned terms, 0 stamps, XSS
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
@pytest.mark.feature_f11
def test_t3_f08_f11_greek_svgs_eac_2026_banned_terms_no_stamps_and_xss_escape(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Greek E-100..E-301 SVGs contain zero EAC banned terms, zero stamps & escaped HTML."""
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(
            report_language=ReportLanguage.EL,
            notes='<script>alert("xss")</script> & Σημείωση ΕΤΕΚ',
            branding=TenantBranding(
                firm_name='<script>evil()</script> Κύπρος Ηλεκτρολογικά',
                engineer_name="Νίκος <img onerror=1>",
            ),
        ),
    )

    svgs: dict[str, str] = {
        "E-100": render_floorplan_svg(p2_el, discipline="combined"),
        "E-101": render_floorplan_svg(p2_el, discipline="lighting"),
        "E-101-lux": render_floorplan_svg(p2_el, discipline="lighting", show_lux_heatmap=True),
        "E-102": render_floorplan_svg(p2_el, discipline="power"),
        "E-103": render_floorplan_svg(p2_el, discipline="elv"),
        "E-104": render_site_plan_svg(p2_el),
        "E-105": render_paired_lighting_power_svg(p2_el),
        "E-201": render_sld_svg(p2_el.design),
        "E-202": render_riser_and_db_svg(p2_el),
        "E-203": render_selectivity_curves_svg(p2_el.design),
        "E-204": render_board_designs_svg(p2_el),
        "E-301": render_details_notes_svg(p2_el),
    }

    for sheet_name, svg in svgs.items():
        assert_svg_well_formed(svg)
        banned_hit = EAC_BANNED_REGEX.search(svg)
        assert banned_hit is None, (
            f"Forbidden EAC 2026 term {banned_hit.group(0)!r} in {sheet_name}"
        )
        assert_no_pass_or_egkrito_stamps(svg, sheet_name)
        assert "<script" not in svg.lower(), f"Unescaped <script> tag in {sheet_name}"
        assert "<img " not in svg.lower(), f"Unescaped <img> tag in {sheet_name}"


# ---------------------------------------------------------------------------
# Pair 4: F09 x F11 — Formula injection & HTML XSS neutralized across exports
# ---------------------------------------------------------------------------


# Non-smoke: strictly catches pre-existing baseline d79ea90 CWE-1236 unescaped formula
# cells in load_schedule.xlsx (HMY 58 Test Schedule, Bill of Quantities, EAC Application).
@pytest.mark.feature_f09
@pytest.mark.feature_f11
def test_t3_f09_f11_formula_injection_and_html_xss_neutralized_across_exports(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Formula triggers (=,+,@) & <script> payloads are neutralized in XLSX, CSV & HTML forms."""
    p2_inj = solved_apartment_3bed.model_copy(deep=True)
    cmd_payload = "=CMD|' /C calc'!A0"
    plus_payload = "+SUM(1,2)"
    at_payload = "@evil(1)"
    xss_payload = "<script>alert('pwn')</script>"

    p2_inj.design.building.project_name = f"{cmd_payload} {xss_payload}"
    p2_inj.design.branding = TenantBranding(
        firm_name=f"{plus_payload} {xss_payload}",
        engineer_name=at_payload,
    )
    p2_inj.design.circuits[0].spec.description = cmd_payload
    assert p2_inj.design.boq is not None and len(p2_inj.design.boq.items) >= 2
    p2_inj.design.boq.items[0].description_en = plus_payload
    p2_inj.design.boq.items[1].description_en = at_payload

    sched_xlsx = export_load_schedule_xlsx(
        p2_inj.design, tmp_path / "load_schedule.xlsx", spatial=p2_inj.spatial
    )
    tender_xlsx = export_tender_boq_10section_xlsx(
        p2_inj.design, tmp_path / "tender_boq_10section.xlsx"
    )
    sched_csv = export_load_schedule_csv(p2_inj.design, tmp_path / "load_schedule.csv")
    boq_csv = export_boq_csv(p2_inj.design, tmp_path / "boq.csv")

    for wb_path in (sched_xlsx, tender_xlsx):
        cells = _all_workbook_string_cells(wb_path)
        for dangerous in ("=CMD|", "+SUM(1,2)", "@evil("):
            raw_unprefixed = [c for c in cells if c.startswith(dangerous)]
            assert raw_unprefixed == [], (
                f"Unescaped formula injection in {wb_path.name}: {raw_unprefixed}"
            )
    sched_cells = _all_workbook_string_cells(sched_xlsx)
    assert any(c.startswith("'=CMD|") for c in sched_cells)
    assert any(c.startswith("'+SUM(1,2)") for c in sched_cells)
    assert any(c.startswith("'@evil(") for c in sched_cells)

    with sched_csv.open(encoding="utf-8", newline="") as fh:
        sched_rows = list(csv.reader(fh))
    assert any(cell.startswith("'=CMD|") for cell in sched_rows[1])
    assert not any(cell.startswith("=CMD|") for row in sched_rows for cell in row)

    with boq_csv.open(encoding="utf-8", newline="") as fh:
        boq_rows = list(csv.reader(fh))
    flat_boq = [cell for row in boq_rows for cell in row]
    assert any(cell.startswith("'+SUM(1,2)") for cell in flat_boq)
    assert any(cell.startswith("'@evil(") for cell in flat_boq)
    assert not any(cell.startswith(("+SUM(1,2)", "@evil(")) for cell in flat_boq)

    sld_svg = render_sld_svg(p2_inj.design)
    pack_html = render_eac_submission_pack_html(
        p2_inj,
        sld_svg=sld_svg,
        deliverables={"xlsx": sched_xlsx, "tender_boq_xlsx": tender_xlsx},
    )
    edd_html = render_eac_edd516_acroform_html(p2_inj)
    hmy_html = render_hmy_58_18_1_acroform_html(p2_inj)
    for label, html_doc in (
        ("eac_submission_pack.html", pack_html),
        ("EAC_EDD516_acroform", edd_html),
        ("HMY_58_18_1_acroform", hmy_html),
    ):
        assert "<script>" not in html_doc.lower(), f"Unescaped <script> in {label}"
        assert_no_pass_or_egkrito_stamps(html_doc, label)


# ---------------------------------------------------------------------------
# Pair 5: F04 x F12 — Rust routing + balancer parity on apartment_block_cyprus
# ---------------------------------------------------------------------------


@pytest.mark.feature_f04
@pytest.mark.feature_f12
def test_t3_f04_f12_rust_routing_and_balancer_parity_on_apartment_block(
    tmp_path: Path,
) -> None:
    """cyelec_core.routing & balancer match apartment_block_cyprus golden baseline (0% drift)."""
    core = importlib.import_module("cyelec_core")
    routing = getattr(core, "routing", None) or importlib.import_module("cyelec_core.routing")
    balancer = getattr(core, "balancer", None) or importlib.import_module("cyelec_core.balancer")

    assert callable(getattr(routing, "route_batch", None))
    assert callable(getattr(routing, "compute_ring_kirchhoff", None))
    assert callable(getattr(routing, "compute_radial_distributed_metrics", None))
    assert callable(getattr(balancer, "solve_exact_3phase_bnb", None))

    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["apartment_block_cyprus"]
    dxf_path = tmp_path / "apartment_block_cyprus.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, out_dxf=dxf_path)
    p2 = run_phase2_pipeline(dxf_path)

    assert p2.design.phase_balance is not None
    assert round(p2.design.phase_balance.imbalance_pct, 2) == golden["imbalance_pct"]
    assert round(p2.spatial.total_conduit_m, 2) == golden["total_conduit_m"]
    assert len(p2.design.circuits) == golden["circuit_count"]

    actual_ckts = [
        (
            c.spec.circuit_id,
            c.phase.value,
            round(c.spec.length_m, 2),
            round(c.voltage_drop_pct, 2),
        )
        for c in p2.design.circuits
    ]
    expected_ckts = [
        (c["circuit_id"], c["phase"], c["length_m"], c["voltage_drop_pct"])
        for c in golden["circuits"]
    ]
    assert actual_ckts == expected_ckts, "apartment_block_cyprus drifted from golden baseline"

    # Differential exact BnB parity on a 12-circuit 1P subset of apartment_block_cyprus
    one_phase = [c.spec for c in p2.design.circuits if not c.spec.is_three_phase][:12]
    assert len(one_phase) == 12
    py_bal = balance_three_phase_loads(one_phase)
    currents = [float(s.design_current_ib_a) for s in one_phase]
    fixed = [
        {"L1": 0, "L2": 1, "L3": 2}.get(s.fixed_phase.value) if s.fixed_phase else None
        for s in one_phase
    ]
    rs_bal = balancer.solve_exact_3phase_bnb(currents, fixed, 0.0)
    assert rs_bal is not None
    rs_assign, rs_spread = rs_bal
    assert len(rs_assign) == 12
    assert float(rs_spread) == pytest.approx(py_bal.imbalance_a, abs=1e-6)

    # Differential Kirchhoff ring parity using real benchmark ring circuit (or synthetic 4-seg ring)
    ring_spec = next(
        (c.spec for c in p2.design.circuits if c.spec.topology == CircuitTopology.RING_FINAL),
        None,
    )
    if ring_spec is not None:
        route = next(r for r in p2.spatial.routed_circuits if r.circuit_id == ring_spec.circuit_id)
        ring_devs = [d for d in p2.spatial.devices if d.circuit_id == ring_spec.circuit_id]
        db_loc = p2.design.building.db_anchor.location_mm
    else:
        db_loc = Point2D(x_mm=0.0, y_mm=0.0)
        pts = [
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=8_000.0, y_mm=0.0),
            Point2D(x_mm=8_000.0, y_mm=8_000.0),
            Point2D(x_mm=0.0, y_mm=8_000.0),
            Point2D(x_mm=0.0, y_mm=0.0),
        ]
        segs = [
            ConduitSegment(start_mm=pts[i], end_mm=pts[i + 1], length_m=8.0, edge_key=f"e{i}")
            for i in range(4)
        ]
        ring_devs = [
            PlacedDevice(
                device_id=f"S{i}",
                room_id="R1",
                device_type=DeviceType.SOCKET_TWIN,
                label=f"S{i}",
                location_mm=p,
                mounting_height_mm=300.0,
                circuit_id="RING-1",
            )
            for i, p in enumerate(pts[1:4], 1)
        ]
        ring_spec = CircuitSpec(
            circuit_id="RING-1",
            description="Ring parity",
            category=CircuitCategory.SOCKET_RING,
            topology=CircuitTopology.RING_FINAL,
            connected_load_w=7360.0,
            diversity_factor=1.0,
            diversified_load_w=7360.0,
            power_factor=1.0,
            design_current_ib_a=32.0,
            length_m=32.0,
        )
        route = RoutedCircuit(
            circuit_id="RING-1",
            device_ids=[d.device_id for d in ring_devs],
            segments=segs,
            horizontal_length_m=32.0,
            vertical_drops_m=2.0,
            total_routed_length_m=34.0,
        )

    py_ring = compute_ring_kirchhoff_metrics(ring_spec, db_loc, route, ring_devs)
    seg_tuples = [
        (s.start_mm.x_mm, s.start_mm.y_mm, s.end_mm.x_mm, s.end_mm.y_mm) for s in route.segments
    ]
    dev_tuples = [(d.device_id, d.location_mm.x_mm, d.location_mm.y_mm) for d in ring_devs]
    rs_out = routing.compute_ring_kirchhoff(
        seg_tuples,
        dev_tuples,
        db_loc.x_mm,
        db_loc.y_mm,
        route.total_routed_length_m,
    )
    if isinstance(rs_out, dict):
        rs_factor = float(rs_out["distributed_vd_factor"])
    elif isinstance(rs_out, tuple):
        nums = [float(x) for x in rs_out if isinstance(x, (int, float))]
        assert nums, f"Unexpected tuple returned by compute_ring_kirchhoff: {rs_out!r}"
        rs_factor = min(nums, key=lambda v: abs(v - py_ring.distributed_vd_factor))
    else:
        rs_factor = float(getattr(rs_out, "distributed_vd_factor", rs_out))
    assert rs_factor == pytest.approx(py_ring.distributed_vd_factor, abs=1e-3)


# ---------------------------------------------------------------------------
# Pair 6: F06 x F12 — Rust dxf_stream matches Python ingest on CP1253 Greek
# ---------------------------------------------------------------------------


@pytest.mark.feature_f06
@pytest.mark.feature_f12
def test_t3_f06_f12_rust_dxf_stream_matches_python_ingest_on_cp1253_greek(
    tmp_path: Path,
) -> None:
    """cyelec_core.dxf_stream scan/sanitize/extract matches Python ingest_dxf on CP1253 DXF."""
    core = importlib.import_module("cyelec_core")
    dxf_stream = getattr(core, "dxf_stream", None) or importlib.import_module(
        "cyelec_core.dxf_stream"
    )

    src_cp1253 = build_cp1253_greek_dxf(tmp_path / "cp1253_src.dxf", corrupt_eof=True)
    py_copy = tmp_path / "cp1253_py.dxf"
    py_copy.write_bytes(src_cp1253.read_bytes())

    scan = dxf_stream.preflight_scan_dxf(str(src_cp1253))
    assert isinstance(scan, dict) and len(scan) >= 2

    insunits, ents = dxf_stream.stream_extract_entities(str(src_cp1253))
    assert insunits in (4, None)
    # 4 room LWPOLYLINEs + 16 A-WALL LINEs + 4 room TEXTs + 1 DB TEXT = 25 entities
    assert isinstance(ents, list) and len(ents) >= 20

    sanitized_path = tmp_path / "cp1253_rust_sanitized.dxf"
    modified = dxf_stream.sanitize_dxf_file(str(src_cp1253), str(sanitized_path))
    assert modified is True
    utf8_text = sanitized_path.read_text(encoding="utf-8", errors="strict")
    assert _SURROGATE_RE.search(utf8_text) is None
    for lbl in ("ΣΑΛΟΝΙ", "ΚΟΥΖΙΝΑ", "ΥΠΝΟΔΩΜΑΤΙΟ", "ΜΠΑΝΙΟ"):
        assert lbl in utf8_text, f"Missing Greek label {lbl!r} after Rust sanitization"
    assert "EOF" in utf8_text[-32:]

    py_model, _ = ingest_dxf(py_copy)
    rs_model, _ = ingest_dxf(sanitized_path)
    assert len(rs_model.rooms) == len(py_model.rooms) == 4
    assert sorted(r.raw_label for r in rs_model.rooms) == sorted(
        r.raw_label for r in py_model.rooms
    )
    assert sorted(r.normalized_type for r in rs_model.rooms) == sorted(
        r.normalized_type for r in py_model.rooms
    )


# ---------------------------------------------------------------------------
# Pair 7: F09 x F12 — Rust svg_to_pdf_bytes bilingual + ZIP_STORED packaging
# ---------------------------------------------------------------------------


@pytest.mark.feature_f09
@pytest.mark.feature_f12
def test_t3_f09_f12_rust_svg_to_pdf_bilingual_and_zip_stored(
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """cyelec_core.pdf renders bilingual E-100 & E-201 PDFs & ZIP packs .pdf/.xlsx ZIP_STORED."""
    core = importlib.import_module("cyelec_core")
    pdf_mod = getattr(core, "pdf", None) or importlib.import_module("cyelec_core.pdf")
    assert callable(getattr(pdf_mod, "svg_to_pdf_bytes", None))

    p2_bi = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.BILINGUAL),
    )
    e100_svg = render_floorplan_svg(p2_bi, discipline="combined")
    e201_svg = render_sld_svg(p2_bi.design)
    font_dirs = [p for p in ("/usr/share/fonts", "/usr/local/share/fonts") if Path(p).is_dir()]

    e100_pdf_bytes = bytes(
        pdf_mod.svg_to_pdf_bytes(e100_svg, 420.0, 297.0, 0.0, 0.0, 0.0, 0.0, True, font_dirs)
    )
    e201_pdf_bytes = bytes(
        pdf_mod.svg_to_pdf_bytes(e201_svg, 420.0, 297.0, 0.0, 0.0, 0.0, 0.0, True, font_dirs)
    )

    m100 = inspect_pdf_metrics(e100_pdf_bytes)
    assert m100["page_count"] == 1
    assert m100["page_dims_mm"][0] == pytest.approx((420.0, 297.0), abs=0.5)
    assert "ΣΑΛΟΝΙ" in m100["text_all"]
    assert m100["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000
    assert_no_pass_or_egkrito_stamps(m100["text_all"], "Rust E-100 bilingual PDF")

    m201 = inspect_pdf_metrics(e201_pdf_bytes)
    assert m201["page_count"] == 1
    assert m201["page_dims_mm"][0] == pytest.approx((420.0, 297.0), abs=0.5)
    assert m201["count_central_dark_pixels"](page_index=0, threshold=90) > 4_000
    assert_no_pass_or_egkrito_stamps(m201["text_all"], "Rust E-201 bilingual PDF")

    e100_pdf_path = tmp_path / "E100_combined_layout.pdf"
    e201_pdf_path = tmp_path / "E201_single_line_diagram.pdf"
    e100_svg_path = tmp_path / "E100_combined_layout.svg"
    e100_pdf_path.write_bytes(e100_pdf_bytes)
    e201_pdf_path.write_bytes(e201_pdf_bytes)
    e100_svg_path.write_text(e100_svg, encoding="utf-8")
    xlsx_path = export_load_schedule_xlsx(
        p2_bi.design, tmp_path / "load_schedule.xlsx", spatial=p2_bi.spatial
    )

    zip_path = build_submission_zip(
        {
            "e100_pdf": e100_pdf_path,
            "e201_pdf": e201_pdf_path,
            "xlsx": xlsx_path,
            "e100_svg": e100_svg_path,
        },
        tmp_path / "pack.zip",
    )
    with zipfile.ZipFile(zip_path, "r") as zf:
        by_name = {info.filename: info.compress_type for info in zf.infolist()}
        assert by_name["E100_combined_layout.pdf"] == zipfile.ZIP_STORED
        assert by_name["E201_single_line_diagram.pdf"] == zipfile.ZIP_STORED
        assert by_name["load_schedule.xlsx"] == zipfile.ZIP_STORED
        assert by_name["E100_combined_layout.svg"] == zipfile.ZIP_DEFLATED


# ---------------------------------------------------------------------------
# Pair 8: F11 x F12 — Strict CSP + same-origin .wasm MIME + SPA EAC terms
# ---------------------------------------------------------------------------


@pytest.mark.feature_f11
@pytest.mark.feature_f12
def test_t3_f11_f12_strict_csp_wasm_mime_immutable_and_spa_banned_terms(
    api_client: TestClient,
) -> None:
    """Strict CSP allows same-origin .wasm (application/wasm, immutable) & clean EAC JS chunks."""
    for route in ("/", "/el"):
        bundle = load_spa_manifest_bundle(api_client, route)
        headers = {k.lower(): v for k, v in bundle["headers"].items()}
        csp = headers.get("content-security-policy", "")
        assert "script-src 'self' 'wasm-unsafe-eval';" in csp, (
            f"{route}: expected 'wasm-unsafe-eval' in CSP, got: {csp!r}"
        )
        assert " 'unsafe-eval'" not in csp, f"{route}: forbidden JS 'unsafe-eval' in CSP"
        script_src = _extract_directive(csp, "script-src")
        assert "'unsafe-inline'" not in script_src, f"{route}: forbidden inline script in CSP"
        for directive_name in ("script-src", "style-src", "font-src"):
            directive = _extract_directive(csp, directive_name)
            assert "http://" not in directive and "https://" not in directive, (
                f"{route}: external origin in {directive_name}: {directive!r}"
            )
        for tag_match in re.finditer(r"<(?:script|link)\b[^>]+>", bundle["html"], re.IGNORECASE):
            assert _EXTERNAL_ORIGIN_RE.search(tag_match.group(0)) is None

    wasm_assets: dict[str, tuple[str, bytes]] = bundle["wasm_assets"]
    assert len(wasm_assets) >= 1, "Expected >= 1 same-origin .wasm asset under /app-assets/"
    for rel, (content_type, raw) in wasm_assets.items():
        assert rel.startswith("app-assets/") and rel.endswith(".wasm"), rel
        assert "application/wasm" in content_type.lower(), f"{rel}: wrong MIME {content_type!r}"
        assert raw.startswith(b"\x00asm"), f"{rel}: invalid WASM magic header"
        direct = api_client.get("/" + rel.lstrip("/"))
        assert direct.status_code == 200
        assert "immutable" in direct.headers.get("cache-control", "").lower()

    for chunk_name, js_text in bundle["js_chunks"].items():
        hit = EAC_BANNED_REGEX.search(js_text)
        assert hit is None, (
            f"Forbidden EAC 2026 term {hit.group(0)!r} in SPA chunk {chunk_name}"
        )
