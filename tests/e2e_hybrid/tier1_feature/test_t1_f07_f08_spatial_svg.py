"""Tier 1 happy-path tests for F07 (spatial/wet zones/photometrics) & F08 (SVG sheets)."""

from __future__ import annotations

import pytest
from tests.e2e_hybrid.helpers import (
    E201_BUSBAR_LABELS,
    angular_diff_deg,
    assert_no_pass_or_egkrito_stamps,
    assert_svg_well_formed,
    count_heatmap_rects,
    extract_svg_colours,
    is_non_greyscale_hex,
)

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import DesignOverrides, EacProfile, ReportLanguage
from cyelec.models.spatial import Phase2DesignResult
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.cyprus_sheets import (
    build_board_sld_svgs,
    render_paired_lighting_power_svg,
    render_roof_solar_tanks_svg,
    should_render_roof_solar_sheet,
)
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps, find_svg_text_bbox_overlaps
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.selectivity_svg import render_selectivity_curves_svg
from cyelec.render.site_plan_dxf import render_site_plan_svg
from cyelec.render.sld import render_sld_svg
from cyelec.solver.photometrics import evaluate_room_photometrics_2d
from cyelec.spatial.placement import place_electrical_devices
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
from cyelec.spatial.wet_zones import (
    classify_point_wet_zone,
    compute_building_wet_zones,
    compute_room_wet_zones,
)
from cyelec.standards_loader import load_standards

pytestmark = pytest.mark.tier1


def _make_single_room_building(polygon: list[Point2D]) -> tuple[BuildingModel, Room]:
    room = Room(
        id="R-TEST",
        raw_label="LIVING ROOM",
        normalized_type=RoomType.LIVING_ROOM,
        floor="GF",
        polygon_mm=polygon,
        area_m2=12.0,
    )
    bldg = BuildingModel(
        project_name="Wall Angle Orientation Check",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=12.0,
        rooms=[room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=300.0, y_mm=300.0)),
    )
    return bldg, room


# ---------------------------------------------------------------------------
# F07 — Spatial Placement, Wet Zones, Decollision & 2D Photometrics (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
def test_f07_wet_zones_distinguish_17th_vs_18th_exclusion_radius(
    apartment_3bed_model: BuildingModel,
) -> None:
    """compute_building_wet_zones yields 3.0 m (17th Ed.) vs 2.5 m (18th Ed.) exclusion radii."""
    standards = load_standards()
    wz_17 = compute_building_wet_zones(
        apartment_3bed_model,
        standards,
        eac_profile=EacProfile.EAC_17TH_A3,
    )
    wz_18 = compute_building_wet_zones(
        apartment_3bed_model,
        standards,
        eac_profile=EacProfile.EAC_18TH_A2,
    )

    assert len(wz_17) >= 1
    assert len(wz_17) == len(wz_18)
    assert all(z.exclusion_radius_m == pytest.approx(3.0) for z in wz_17)
    assert all(z.exclusion_radius_m == pytest.approx(2.5) for z in wz_18)


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
def test_f07_classify_point_wet_zone_categories() -> None:
    """classify_point_wet_zone identifies zone_0, zone_2, socket_exclusion & outside."""
    bathtub = PlumbingFixture(
        id="FIX-TUB-1",
        room_id="R-BATH",
        fixture_type="bathtub",
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=750.0, y_mm=0.0),
            Point2D(x_mm=750.0, y_mm=1700.0),
            Point2D(x_mm=0.0, y_mm=1700.0),
        ],
    )
    bathroom = Room(
        id="R-BATH",
        raw_label="BATHROOM",
        normalized_type=RoomType.BATHROOM,
        floor="GF",
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=4500.0, y_mm=0.0),
            Point2D(x_mm=4500.0, y_mm=3000.0),
            Point2D(x_mm=0.0, y_mm=3000.0),
        ],
        area_m2=13.5,
        is_wet_room=True,
        fixtures=[bathtub],
    )
    wz = compute_room_wet_zones(bathroom, exclusion_radius_m=3.0)
    assert wz is not None
    assert wz.exclusion_radius_m == pytest.approx(3.0)

    assert classify_point_wet_zone(Point2D(x_mm=350.0, y_mm=850.0), wz) == "zone_0"
    assert classify_point_wet_zone(Point2D(x_mm=1050.0, y_mm=850.0), wz) == "zone_2"
    assert classify_point_wet_zone(Point2D(x_mm=2250.0, y_mm=850.0), wz) == "socket_exclusion"
    assert classify_point_wet_zone(Point2D(x_mm=4250.0, y_mm=850.0), wz) == "outside"
    assert classify_point_wet_zone(Point2D(x_mm=350.0, y_mm=850.0), None) == "outside"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
def test_f07_place_electrical_devices_zero_stacked_lt_100mm(
    apartment_3bed_model: BuildingModel,
) -> None:
    """place_electrical_devices places lights, switches & sockets with 0 stacks < 100 mm."""
    standards = load_standards()
    wet_zones = compute_building_wet_zones(apartment_3bed_model, standards)
    devices, flags = place_electrical_devices(apartment_3bed_model, wet_zones, standards)

    assert isinstance(flags, list)
    assert len(devices) >= 40
    type_strs = [str(d.device_type).lower() for d in devices]
    assert any("light" in t or "downlight" in t or "pendant" in t for t in type_strs)
    assert any("switch" in t for t in type_strs)
    assert any("socket" in t for t in type_strs)

    room_floor = {r.id: r.floor for r in apartment_3bed_model.rooms}
    by_floor: dict[str, list[tuple[float, float]]] = {}
    for dev in devices:
        flr = room_floor.get(dev.room_id, "GF")
        by_floor.setdefault(flr, []).append((dev.location_mm.x_mm, dev.location_mm.y_mm))

    stacked = 0
    for coords in by_floor.values():
        for i in range(len(coords)):
            xi, yi = coords[i]
            for j in range(i + 1, len(coords)):
                if (xi - coords[j][0]) ** 2 + (yi - coords[j][1]) ** 2 < 100.0**2:
                    stacked += 1
    assert stacked == 0, f"Found {stacked} stacked device pairs < 100 mm"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
def test_f07_smart_wall_angle_inward_normal_ccw_and_cw() -> None:
    """compute_smart_wall_angle_deg yields identical inward angles for CCW & CW polygons."""
    ccw_poly = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=3000.0),
        Point2D(x_mm=0.0, y_mm=3000.0),
    ]
    cw_poly = list(reversed(ccw_poly))

    b_ccw, r_ccw = _make_single_room_building(ccw_poly)
    b_cw, r_cw = _make_single_room_building(cw_poly)

    south_ccw = compute_smart_wall_angle_deg(b_ccw, r_ccw, 2000.0, 50.0)
    south_cw = compute_smart_wall_angle_deg(b_cw, r_cw, 2000.0, 50.0)
    north_ccw = compute_smart_wall_angle_deg(b_ccw, r_ccw, 2000.0, 2950.0)
    north_cw = compute_smart_wall_angle_deg(b_cw, r_cw, 2000.0, 2950.0)

    assert angular_diff_deg(south_ccw, south_cw) <= 0.1
    assert angular_diff_deg(north_ccw, north_cw) <= 0.1
    assert abs(((north_ccw - south_ccw) % 360.0) - 180.0) <= 0.1


@pytest.mark.baseline_smoke
@pytest.mark.feature_f07
def test_f07_evaluate_room_photometrics_2d_metrics(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """evaluate_room_photometrics_2d returns positive lux, bounded U0 & valid grid points."""
    living = next(
        r
        for r in solved_apartment_3bed.design.building.rooms
        if r.normalized_type in {RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING}
    )
    room_lums = [
        d
        for d in solved_apartment_3bed.spatial.devices
        if d.room_id == living.id and d.lumens is not None and d.lumens > 0
    ]
    assert len(room_lums) >= 1

    grid = evaluate_room_photometrics_2d(living, room_lums)
    assert grid.room_id == living.id
    assert grid.grid_points >= 16
    assert grid.avg_lux > 0.0
    assert grid.min_lux >= 0.0
    assert grid.max_lux >= grid.avg_lux
    assert 0.0 <= grid.uniformity_u0 <= 1.0
    assert len(grid.lux_values) == grid.grid_points


@pytest.mark.feature_f07
def test_f07_heatmap_svg_group_has_data_layer_and_over_20_rects(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-101 heatmap emits <g class='lux-heatmap' data-layer='heatmap'> with >20 rects & scale."""
    svg = render_floorplan_svg(
        solved_apartment_3bed,
        discipline="lighting",
        show_lux_heatmap=True,
    )
    root = assert_svg_well_formed(svg)
    heatmap_groups = [
        el
        for el in root.iter()
        if el.tag.endswith("g") and "lux-heatmap" in el.attrib.get("class", "").split()
    ]
    assert len(heatmap_groups) >= 1, "Missing <g class='lux-heatmap'> group"
    assert any(g.attrib.get("data-layer") == "heatmap" for g in heatmap_groups), (
        "Expected data-layer='heatmap' attribute on <g class='lux-heatmap'>"
    )
    assert count_heatmap_rects(svg) > 20
    assert "500+ lx" in svg


# ---------------------------------------------------------------------------
# F08 — SVG Drawing Sheets, Full Colour, Zero Overlap & Zero Stamp (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_floorplan_five_discipline_svgs_well_formed_with_paper_meta(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """All 5 floorplan discipline SVGs are valid XML with cy-plan class & ISO paper attributes."""
    variants = (
        ("combined", False),
        ("lighting", False),
        ("lighting", True),
        ("power", False),
        ("elv", False),
    )
    for discipline, show_hm in variants:
        svg = render_floorplan_svg(
            solved_apartment_3bed,
            discipline=discipline,
            show_lux_heatmap=show_hm,
        )
        root = assert_svg_well_formed(svg)
        assert "cy-plan" in root.attrib.get("class", ""), f"Missing cy-plan on {discipline}"
        assert float(root.attrib["data-paper-w-mm"]) == pytest.approx(420.0, abs=0.5)
        assert float(root.attrib["data-paper-h-mm"]) == pytest.approx(297.0, abs=0.5)
        assert root.attrib.get("viewBox")


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_schematic_and_detail_nine_svgs_well_formed(
    solved_villa_2storey: Phase2DesignResult,
) -> None:
    """All 9 schematic/detail SVG sheet variants render as well-formed SVG XML."""
    assert should_render_roof_solar_sheet(solved_villa_2storey) is True
    board_slds = build_board_sld_svgs(solved_villa_2storey.design)
    assert len(board_slds) >= 2
    first_board_svg = next(iter(board_slds.values()))

    sheets = {
        "E-104_site": render_site_plan_svg(solved_villa_2storey),
        "E-105_paired_lp": render_paired_lighting_power_svg(solved_villa_2storey),
        "E-106_roof_solar": render_roof_solar_tanks_svg(solved_villa_2storey),
        "E-201_master_sld": render_sld_svg(solved_villa_2storey.design),
        "E-201_board_sld": first_board_svg,
        "E-202_riser": render_riser_and_db_svg(solved_villa_2storey),
        "E-203_selectivity": render_selectivity_curves_svg(solved_villa_2storey.design),
        "E-204_boards": render_board_designs_svg(solved_villa_2storey),
        "E-301_details": render_details_notes_svg(solved_villa_2storey),
    }
    assert len(sheets) == 9
    for label, svg in sheets.items():
        root = assert_svg_well_formed(svg)
        assert root.attrib.get("viewBox"), f"Missing viewBox on {label}"
        assert len(svg) > 500, f"Unexpectedly small SVG for {label}"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_full_colour_preserved_on_floorplan_drawings(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-100, E-101, and E-102 preserve full colour incl. red #c53030 lighting accent."""
    e100 = render_floorplan_svg(solved_apartment_3bed, discipline="combined")
    e101 = render_floorplan_svg(solved_apartment_3bed, discipline="lighting")
    e102 = render_floorplan_svg(solved_apartment_3bed, discipline="power")

    c100 = {c for c in extract_svg_colours(e100) if is_non_greyscale_hex(c)}
    c101 = {c for c in extract_svg_colours(e101) if is_non_greyscale_hex(c)}
    c102 = {c for c in extract_svg_colours(e102) if is_non_greyscale_hex(c)}

    assert len(c100) >= 4, f"Combined E-100 lost full colour: {sorted(c100)}"
    assert len(c101) >= 2, f"Lighting E-101 lost full colour: {sorted(c101)}"
    assert len(c102) >= 2, f"Power E-102 lost full colour: {sorted(c102)}"
    assert "#c53030" in extract_svg_colours(e101), "Missing #c53030 red lighting accent on E-101"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_zero_svg_text_bbox_overlaps_on_e101_e102_e103(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-101 lighting, E-102 power & E-103 ELV SVGs have zero text bbox overlaps."""
    for discipline in ("lighting", "power", "elv"):
        svg = render_floorplan_svg(solved_apartment_3bed, discipline=discipline)
        overlaps = count_svg_text_bbox_overlaps(svg)
        assert overlaps == 0, f"Found {overlaps} text bbox overlaps on {discipline}"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_zero_svg_text_bbox_overlaps_on_e201_sld_excl_busbars(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-201 master SLD has zero text bbox overlaps excluding busbar labels L1/L2/L3/N/PE."""
    sld = render_sld_svg(solved_apartment_3bed.design)
    hits = [
        h
        for h in find_svg_text_bbox_overlaps(sld)
        if not ({h.text_a, h.text_b} <= E201_BUSBAR_LABELS)
    ]
    assert hits == [], f"Unexpected E-201 SLD text overlaps: {hits}"


@pytest.mark.feature_f08
def test_f08_non_text_layers_grouped_and_hoisted_text_retains_data_layer(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """Non-text floorplan layers wrap in <g data-layer='...'>; hoisted <text> keeps data-layer."""
    svg = render_floorplan_svg(solved_apartment_3bed, discipline="combined")
    root = assert_svg_well_formed(svg)

    non_text_groups = [
        el
        for el in root.iter()
        if el.tag.endswith("g") and el.attrib.get("data-layer")
    ]
    group_layers = {g.attrib["data-layer"] for g in non_text_groups}
    assert len(group_layers) >= 2, (
        f"Expected >= 2 non-text <g data-layer='...'> groups, found: {sorted(group_layers)}"
    )
    # Non-text layer groups should hold vector geometry primitives
    shape_tags = ("path", "line", "rect", "circle", "polyline", "polygon", "ellipse")
    groups_with_shapes = sum(
        1
        for g in non_text_groups
        if any(child.tag.endswith(shape_tags) for child in g.iter())
    )
    assert groups_with_shapes >= 2

    # Hoisted direct-child <text> elements must retain individual data-layer attributes
    hoisted_texts = [el for el in list(root) if el.tag.endswith("text")]
    assert len(hoisted_texts) >= 1, "Expected hoisted top-level <text> elements"
    tagged_hoisted = [t for t in hoisted_texts if t.attrib.get("data-layer")]
    assert len(tagged_hoisted) >= 1, "Hoisted <text> elements lost data-layer attributes"


@pytest.mark.baseline_smoke
@pytest.mark.feature_f08
def test_f08_greek_el_floorplan_and_sld_nomenclature_and_no_stamps(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Greek (EL) E-102 power & E-201 SLD emit official EAC 2026 terms and zero status stamps."""
    p2_el = run_phase2_pipeline(
        apartment_3bed_model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    power_el = render_floorplan_svg(p2_el, discipline="power")
    sld_el = render_sld_svg(p2_el.design)

    assert "Ρευματοδότης" in power_el
    assert "ΜΟΝΟΓΡΑΜΜΙΚΟ ΔΙΑΓΡΑΜΜΑ" in sld_el
    assert "Πρίζ" not in power_el and "πρίζ" not in power_el
    assert_no_pass_or_egkrito_stamps(power_el, "E-102 power (EL)")
    assert_no_pass_or_egkrito_stamps(sld_el, "E-201 SLD (EL)")
