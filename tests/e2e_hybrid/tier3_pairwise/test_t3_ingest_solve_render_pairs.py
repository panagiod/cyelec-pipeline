"""Tier 3 pairwise integration tests: ingest, solve, spatial placement, SVG render & PDF/XLSX."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from tests.e2e_hybrid.helpers import (
    E201_BUSBAR_LABELS,
    FIXTURES_DIR,
    assert_no_pass_or_egkrito_stamps,
    assert_svg_well_formed,
    build_cp1253_greek_dxf,
    compute_overrides_parity_digest,
    count_heatmap_rects,
    count_stacked_devices_lt_mm,
    extract_svg_colours,
    inspect_pdf_metrics,
    is_non_greyscale_hex,
)

from cyelec.models.building import BuildingModel, RoomType
from cyelec.models.electrical import (
    CustomDeviceSpec,
    DesignOverrides,
    EacProfile,
    EacProjectMetadata,
    EarthingSystem,
    ReportLanguage,
)
from cyelec.models.spatial import DeviceType, Phase2DesignResult
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.cyprus_sheets import build_board_sld_svgs
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps, find_svg_text_bbox_overlaps
from cyelec.render.pdf_export import export_svg_sheet_to_pdf
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.sld import render_sld_svg
from cyelec.solver.photometrics import evaluate_room_photometrics_2d
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
from cyelec.spatial.wet_zones import is_point_in_socket_exclusion

pytestmark = pytest.mark.tier3


def _non_busbar_sld_overlaps(svg: str) -> list[tuple[str, str]]:
    """Return E-201 text bbox overlap pairs excluding L1/L2/L3/N/PE busbar labels."""
    hits = find_svg_text_bbox_overlaps(svg)
    bad: list[tuple[str, str]] = []
    for hit in hits:
        ta = hit.text_a.strip()
        tb = hit.text_b.strip()
        if ta in E201_BUSBAR_LABELS and tb in E201_BUSBAR_LABELS:
            continue
        bad.append((ta, tb))
    return bad


# ---------------------------------------------------------------------------
# Pair 1: F04 x F05 — S3 custom device + S4 ambient/earthing/overhead parity
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
@pytest.mark.feature_f05
def test_t3_f04_f05_s3_custom_device_and_s4_overrides_resolve_with_parity(
    apartment_3bed_model: BuildingModel,
) -> None:
    """S3 custom device + S4 earthing/ambient/overhead overrides match cold vs warm parity."""
    living = next(
        r
        for r in apartment_3bed_model.rooms
        if r.normalized_type in (RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING)
    )
    centroid = living.centroid_mm()

    overrides = DesignOverrides(
        custom_devices=[
            CustomDeviceSpec(
                device_id="CUST-SKT-01",
                room_id=living.id,
                device_type=DeviceType.SOCKET_TWIN.value,
                x_mm=round(centroid.x_mm, 1),
                y_mm=round(centroid.y_mm, 1),
                label="ENG-SKT",
            )
        ],
        earthing_system=EarthingSystem.TN_S,
        ambient_temp_c=45,
        eac_metadata=EacProjectMetadata(supply_connection_type="overhead"),
    )

    # Warm sequence: baseline first on same model, then overridden solve
    base_res = run_phase2_pipeline(apartment_3bed_model)
    warm_res = run_phase2_pipeline(apartment_3bed_model, overrides=overrides)
    # Cold isolated solve on a fresh deep copy
    cold_res = run_phase2_pipeline(
        apartment_3bed_model.model_copy(deep=True),
        overrides=overrides.model_copy(deep=True),
    )

    assert compute_overrides_parity_digest(warm_res) == compute_overrides_parity_digest(cold_res)
    assert warm_res.design.earthing_system == EarthingSystem.TN_S
    assert warm_res.design.eac_metadata is not None
    assert warm_res.design.eac_metadata.supply_connection_type == "overhead"
    assert any(d.device_id == "CUST-SKT-01" for d in warm_res.spatial.devices)
    assert any(f.code == "DEVICE_ADDED_BY_ENGINEER" for f in warm_res.spatial.flags)
    assert warm_res.design.phase_balance is not None
    assert warm_res.design.phase_balance.within_target is True
    assert warm_res.spatial.total_conduit_m > 0.0
    # 45 C ambient temperature applies stricter ca thermal derating than 40 C default
    warm_min_ca = min(c.ca for c in warm_res.design.circuits)
    base_min_ca = min(c.ca for c in base_res.design.circuits)
    assert warm_min_ca <= base_min_ca
    assert warm_min_ca < 1.0


# ---------------------------------------------------------------------------
# Pair 2: F04 x F06 — IFC4 & DWG fixtures through full Phase 2 pipeline
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
@pytest.mark.feature_f06
def test_t3_f04_f06_ifc_and_dwg_fixtures_full_phase2_pipeline() -> None:
    """Real IFC and DWG CAD fixtures run cleanly through full solve, routing & BOQ."""
    ifc_path = FIXTURES_DIR / "cad" / "cyprus_minimal_house.ifc"
    dwg_path = FIXTURES_DIR / "cad" / "cyprus_minimal_house.dwg"
    assert ifc_path.is_file(), f"Missing fixture {ifc_path}"
    assert dwg_path.is_file(), f"Missing fixture {dwg_path}"

    ifc_res_1 = run_phase2_pipeline(ifc_path)
    ifc_res_2 = run_phase2_pipeline(ifc_path)
    assert len(ifc_res_1.design.building.rooms) >= 1
    assert len(ifc_res_1.design.circuits) >= 1
    assert ifc_res_1.spatial.total_conduit_m > 0.0
    assert ifc_res_1.design.boq is not None and ifc_res_1.design.boq.grand_total_eur > 0.0
    assert [(c.spec.circuit_id, c.phase) for c in ifc_res_1.design.circuits] == [
        (c.spec.circuit_id, c.phase) for c in ifc_res_2.design.circuits
    ]

    dwg_res = run_phase2_pipeline(dwg_path)
    assert len(dwg_res.design.building.rooms) >= 1
    assert len(dwg_res.design.circuits) >= 1
    assert dwg_res.spatial.total_conduit_m > 0.0
    assert dwg_res.design.boq is not None and dwg_res.design.boq.grand_total_eur > 0.0
    all_dwg_flag_codes = {f.code for f in dwg_res.design.review_flags} | {
        f.code for f in dwg_res.spatial.flags
    }
    assert "DWG_CONVERTED_VIA_SUBPROCESS" in all_dwg_flag_codes


# ---------------------------------------------------------------------------
# Pair 3: F04 x F07 — Wet-zone EAC profile switch (3.0 m -> 2.5 m)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f04
@pytest.mark.feature_f07
def test_t3_f04_f07_wet_zone_profile_switch_17th_to_18th_preserves_placement(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Switching EAC_17TH_A3 (3.0 m) -> EAC_18TH_A2 (2.5 m) updates wet zones & keeps 0 stacks."""
    res_17 = run_phase2_pipeline(
        apartment_3bed_model.model_copy(deep=True),
        overrides=DesignOverrides(eac_profile=EacProfile.EAC_17TH_A3),
    )
    res_18 = run_phase2_pipeline(
        apartment_3bed_model.model_copy(deep=True),
        overrides=DesignOverrides(eac_profile=EacProfile.EAC_18TH_A2),
    )

    assert res_17.design.eac_compliance.bathroom_socket_exclusion_m == pytest.approx(3.0)
    assert res_18.design.eac_compliance.bathroom_socket_exclusion_m == pytest.approx(2.5)
    assert len(res_17.spatial.wet_zones) >= 1
    assert len(res_18.spatial.wet_zones) == len(res_17.spatial.wet_zones)
    assert all(wz.exclusion_radius_m == pytest.approx(3.0) for wz in res_17.spatial.wet_zones)
    assert all(wz.exclusion_radius_m == pytest.approx(2.5) for wz in res_18.spatial.wet_zones)

    for label, res in (("EAC_17TH_A3", res_17), ("EAC_18TH_A2", res_18)):
        assert count_stacked_devices_lt_mm(res, 100.0) == 0, f"Stacked devices under {label}"
        assert all(c.overall_pass for c in res.design.circuits), f"Failing circuit under {label}"
        wz_by_room = {wz.room_id: wz for wz in res.spatial.wet_zones}
        for dev in res.spatial.devices:
            if dev.device_type == DeviceType.SOCKET_TWIN and dev.room_id in wz_by_room:
                assert not is_point_in_socket_exclusion(
                    dev.location_mm, wz_by_room[dev.room_id]
                ), f"{label}: SOCKET_TWIN {dev.device_id} placed inside bathroom exclusion zone"


# ---------------------------------------------------------------------------
# Pair 4: F06 x F07 — CP1253 Greek DXF -> wet zones, wall angle & photometrics
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f06
@pytest.mark.feature_f07
def test_t3_f06_f07_cp1253_greek_dxf_wet_zone_wall_angle_and_photometrics(
    tmp_path: Path,
) -> None:
    """CP1253 Greek DXF (ΜΠΑΝΙΟ/ΣΑΛΟΝΙ) flows into wet-zone tagging, wall angles & 2D lux."""
    dxf_path = build_cp1253_greek_dxf(tmp_path / "greek_spatial.dxf")
    res = run_phase2_pipeline(dxf_path)

    rooms_by_label = {r.raw_label: r for r in res.design.building.rooms}
    bath = next((r for lbl, r in rooms_by_label.items() if "ΜΠΑΝΙΟ" in lbl), None)
    living = next((r for lbl, r in rooms_by_label.items() if "ΣΑΛΟΝΙ" in lbl), None)
    assert bath is not None, f"Missing ΜΠΑΝΙΟ in {list(rooms_by_label)}"
    assert living is not None, f"Missing ΣΑΛΟΝΙ in {list(rooms_by_label)}"
    assert bath.normalized_type in (RoomType.BATHROOM, RoomType.ENSUITE, RoomType.WC)
    assert bath.is_wet_room is True
    assert living.normalized_type in (RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING)

    # Smart wall angle on south wall of ΣΑΛΟΝΙ points strictly inward and is normalized [0, 360)
    south_x = sum(p.x_mm for p in living.polygon_mm) / len(living.polygon_mm)
    south_y = min(p.y_mm for p in living.polygon_mm) + 40.0
    ang = compute_smart_wall_angle_deg(res.design.building, living, south_x, south_y)
    assert 0.0 <= ang < 360.0
    assert count_stacked_devices_lt_mm(res, 100.0) == 0

    # Positive 2D photometrics on ΣΑΛΟΝΙ luminaires
    living_lums = [
        d for d in res.spatial.devices if d.room_id == living.id and (d.lumens or 0) > 0
    ]
    assert len(living_lums) >= 1, "Expected >= 1 placed luminaire in ΣΑΛΟΝΙ"
    photo = evaluate_room_photometrics_2d(living, living_lums, grid_step_mm=500.0)
    assert photo.grid_points > 0
    assert photo.avg_lux > 0.0
    assert photo.max_lux >= photo.avg_lux >= photo.min_lux >= 0.0


# ---------------------------------------------------------------------------
# Pair 5: F07 x F08 — 2D photometrics heatmap SVG contract (M4 target)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f07
@pytest.mark.feature_f08
def test_t3_f07_f08_photometrics_heatmap_svg_merged_rects_colour_and_zero_overlaps(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-101 heatmap has data-layer='heatmap', >20 merged rects, '500+ lx', colour & 0 overlaps."""
    svg = render_floorplan_svg(
        solved_apartment_3bed,
        discipline="lighting",
        show_lux_heatmap=True,
    )
    root = assert_svg_well_formed(svg)

    heatmap_groups = [
        elem
        for elem in root.iter()
        if elem.tag.endswith("g") and "lux-heatmap" in elem.attrib.get("class", "").split()
    ]
    assert len(heatmap_groups) >= 1, "Missing <g class='lux-heatmap'> in E-101 heatmap SVG"
    assert any(g.attrib.get("data-layer") == "heatmap" for g in heatmap_groups), (
        "Expected data-layer='heatmap' on <g class='lux-heatmap'> (PROJECT.md Contract #5)"
    )

    rect_count = count_heatmap_rects(svg)
    assert rect_count > 20, f"Expected > 20 merged heatmap <rect> elements, got {rect_count}"
    assert "500+ lx" in svg, "Missing '500+ lx' colourbar scale label in heatmap SVG"

    vivid_colours = {c for c in extract_svg_colours(svg) if is_non_greyscale_hex(c)}
    assert len(vivid_colours) >= 4, f"Heatmap SVG lacks full colour palette: {vivid_colours}"
    assert_no_pass_or_egkrito_stamps(svg, "E-101 lighting heatmap SVG")
    assert count_svg_text_bbox_overlaps(svg) == 0


# ---------------------------------------------------------------------------
# Pair 6: F04 x F08 — Multi-board villa sub-mains -> E-201 master/board & E-204
# ---------------------------------------------------------------------------


# Non-smoke: strictly catches pre-existing baseline d79ea90 PASS stamp defect in
# src/cyelec/solver/engineering/multifloor_boards.py:348 on multi-board E-204 SVG.
@pytest.mark.feature_f04
@pytest.mark.feature_f08
def test_t3_f04_f08_villa_multiboard_submains_sld_and_e204_zero_overlaps(
    solved_villa_2storey: Phase2DesignResult,
) -> None:
    """Villa sub-mains (MDB -> DB-GF, DB-1F) render across E-201 & E-204 with 0 text overlaps."""
    design = solved_villa_2storey.design
    submain_ids = {sm.board_id for sm in design.sub_mains}
    assert {"DB-GF", "DB-1F"}.issubset(submain_ids), f"Unexpected sub_mains: {submain_ids}"

    master_sld = render_sld_svg(design)
    assert_svg_well_formed(master_sld)
    assert_no_pass_or_egkrito_stamps(master_sld, "villa E-201 master SLD")
    assert "DB-GF" in master_sld and "DB-1F" in master_sld
    assert len({c for c in extract_svg_colours(master_sld) if is_non_greyscale_hex(c)}) >= 3
    assert _non_busbar_sld_overlaps(master_sld) == []

    board_slds = build_board_sld_svgs(design)
    assert {"DB-GF", "DB-1F"}.issubset(board_slds.keys()), f"Board SLDs: {list(board_slds)}"
    for board_id, b_svg in board_slds.items():
        assert_svg_well_formed(b_svg)
        assert_no_pass_or_egkrito_stamps(b_svg, f"E-201_{board_id}")
        assert board_id in b_svg
        board_ckts = [c for c in design.circuits if c.spec.board_id == board_id]
        assert len(board_ckts) >= 1
        for ckt in board_ckts:
            tag = ckt.cyprus_short_tag or ckt.cyprus_tag or ckt.spec.circuit_id
            assert tag in b_svg or ckt.spec.circuit_id in b_svg, (
                f"Circuit {ckt.spec.circuit_id} ({tag}) missing from {board_id} SLD"
            )
        assert _non_busbar_sld_overlaps(b_svg) == []

    e204_svg = render_board_designs_svg(solved_villa_2storey)
    assert_svg_well_formed(e204_svg)
    assert_no_pass_or_egkrito_stamps(e204_svg, "villa E-204 board designs")
    assert "DB-GF" in e204_svg and "DB-1F" in e204_svg
    assert count_svg_text_bbox_overlaps(e204_svg) == 0


# ---------------------------------------------------------------------------
# Pair 7: F08 x F09 — Greek floorplan SVG -> vector PDF ISO dims & ink
# ---------------------------------------------------------------------------


@pytest.mark.feature_f08
@pytest.mark.feature_f09
def test_t3_f08_f09_greek_floorplan_svg_to_vector_pdf_contract(
    apartment_3bed_model: BuildingModel,
    tmp_path: Path,
) -> None:
    """Greek ReportLanguage.EL E-100 SVG exports to searchable ISO PDF with dark ink & 0 stamps."""
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    svg_el = render_floorplan_svg(p2_el, discipline="combined")
    root = assert_svg_well_formed(svg_el)
    assert_no_pass_or_egkrito_stamps(svg_el, "E-100 EL SVG")

    expected_w = float(root.attrib.get("data-paper-w-mm", "420.0"))
    expected_h = float(root.attrib.get("data-paper-h-mm", "297.0"))

    svg_path = tmp_path / "e100_el.svg"
    pdf_path = tmp_path / "e100_el.pdf"
    svg_path.write_text(svg_el, encoding="utf-8")

    out_pdf, flag = export_svg_sheet_to_pdf(svg_path, pdf_path)
    assert flag is None, f"Unexpected PDF export flag: {flag}"
    assert out_pdf is not None and out_pdf.is_file()

    metrics = inspect_pdf_metrics(out_pdf)
    assert metrics["page_count"] == 1
    w_mm, h_mm = metrics["page_dims_mm"][0]
    assert w_mm == pytest.approx(expected_w, abs=0.5)
    assert h_mm == pytest.approx(expected_h, abs=0.5)
    assert "ΣΑΛΟΝΙ" in metrics["text_all"]
    assert "ΚΟΥΖΙΝΑ" in metrics["text_all"]
    assert_no_pass_or_egkrito_stamps(metrics["text_all"], "E-100 EL PDF text")
    dark_px = metrics["count_central_dark_pixels"](page_index=0, threshold=90)
    assert dark_px > 4_000, f"Greek floorplan PDF appears blank ({dark_px} dark pixels)"


# ---------------------------------------------------------------------------
# Pair 8: F07 x F09 — Spatial luminaires & switching -> load_schedule.xlsx
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
@pytest.mark.feature_f09
def test_t3_f07_f09_luminaire_layout_flows_into_load_schedule_xlsx(
    solved_apartment_3bed: Phase2DesignResult,
    tmp_path: Path,
) -> None:
    """Spatial luminaire counts, rooms & switching flow accurately into load_schedule.xlsx."""
    out_xlsx = export_load_schedule_xlsx(
        solved_apartment_3bed.design,
        tmp_path / "load_schedule.xlsx",
        spatial=solved_apartment_3bed.spatial,
    )
    assert out_xlsx.is_file()

    spatial_lums = [d for d in solved_apartment_3bed.spatial.devices if (d.lumens or 0) > 0]
    assert len(spatial_lums) >= 5
    room_labels = {r.raw_label for r in solved_apartment_3bed.design.building.rooms}

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    try:
        assert "Luminaire & Switching" in wb.sheetnames
        ws = wb["Luminaire & Switching"]
        non_empty_rows = [
            [cell for cell in row if cell is not None and str(cell).strip() != ""]
            for row in ws.iter_rows(values_only=True)
        ]
        non_empty_rows = [r for r in non_empty_rows if r]
        assert len(non_empty_rows) >= len(solved_apartment_3bed.design.building.rooms)

        sheet_text = " ".join(str(cell) for r in non_empty_rows for cell in r)
        # Room labels and positive numeric lumen/lux entries from spatial layout must appear
        matched_rooms = [lbl for lbl in room_labels if lbl in sheet_text]
        assert len(matched_rooms) >= max(3, len(room_labels) // 2), (
            f"Expected room labels on Luminaire & Switching sheet; matched {matched_rooms}"
        )
        numeric_vals = [
            float(cell)
            for r in non_empty_rows
            for cell in r
            if isinstance(cell, (int, float)) and not isinstance(cell, bool)
        ]
        # Verify at least one luminaire lumen rating and one room target lux appear
        sample_lumens = {int(d.lumens) for d in spatial_lums if d.lumens is not None}
        assert any(round(v) in sample_lumens for v in numeric_vals), (
            f"No placed luminaire lumen rating from {sorted(sample_lumens)} found in worksheet"
        )
        target_lux_set = {
            int(lc.target_lux) for lc in solved_apartment_3bed.design.lumen_checks
        }
        assert any(round(v) in target_lux_set for v in numeric_vals), (
            f"No target lux value from {sorted(target_lux_set)} found in worksheet"
        )
    finally:
        wb.close()
