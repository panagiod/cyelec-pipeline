"""Tier 2 boundary & negative tests for F07 (spatial/wet-zones/photometrics) & F08 (SVG sheets)."""

from __future__ import annotations

import math
import re
from typing import Any

import pytest
from tests.e2e_hybrid.helpers import (
    assert_no_pass_or_egkrito_stamps,
    assert_svg_well_formed,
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
from cyelec.models.electrical import DesignOverrides, ReportLanguage
from cyelec.models.spatial import DeviceType, Phase2DesignResult
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.cyprus_sheets import should_render_roof_solar_sheet
from cyelec.render.details_dxf import render_details_notes_svg
from cyelec.render.eac_forms import render_eac_application_form_html
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.sld import render_sld_svg
from cyelec.solver.photometrics import evaluate_room_photometrics_2d
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
from cyelec.spatial.wet_zones import (
    classify_point_wet_zone,
    compute_room_wet_zones,
    is_point_in_socket_exclusion,
)

pytestmark = pytest.mark.tier2


def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> list[Point2D]:
    return [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y1),
        Point2D(x_mm=x0, y_mm=y1),
    ]


# ---------------------------------------------------------------------------
# F07: Spatial Placement, Wet Zones, Smart Wall-Angle & Photometrics (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_wet_zones_returns_none_for_non_wet_rooms() -> None:
    """compute_room_wet_zones returns None for dry rooms (LIVING_ROOM, BEDROOM, OPEN_OFFICE)."""
    for rtype in (RoomType.LIVING_ROOM, RoomType.BEDROOM, RoomType.MASTER_BEDROOM):
        room = Room(
            id=f"R-{rtype.value}",
            raw_label=rtype.value.upper(),
            normalized_type=rtype,
            polygon_mm=_rect_poly(0.0, 0.0, 4000.0, 4000.0),
            area_m2=16.0,
            is_wet_room=False,
        )
        assert compute_room_wet_zones(room, exclusion_radius_m=3.0) is None
        assert compute_room_wet_zones(room, exclusion_radius_m=2.5) is None


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_classify_point_none_and_exact_zone0_boundary_covers() -> None:
    """classify_point_wet_zone(pt, None) -> 'outside'; exact zone_0 fixture edge uses covers."""
    assert classify_point_wet_zone(Point2D(x_mm=500.0, y_mm=500.0), None) == "outside"
    assert is_point_in_socket_exclusion(Point2D(x_mm=500.0, y_mm=500.0), None) is False

    bathtub = PlumbingFixture(
        id="FIX-TUB-1",
        room_id="R-BATH",
        fixture_type="bathtub",
        polygon_mm=_rect_poly(0.0, 0.0, 1700.0, 750.0),
    )
    bath = Room(
        id="R-BATH",
        raw_label="BATHROOM",
        normalized_type=RoomType.BATHROOM,
        polygon_mm=_rect_poly(0.0, 0.0, 4500.0, 3500.0),
        area_m2=15.75,
        is_wet_room=True,
        fixtures=[bathtub],
    )
    wz = compute_room_wet_zones(bath, exclusion_radius_m=3.0)
    assert wz is not None
    assert len(wz.zone_0_polygons_mm) >= 1

    # Exact interior & exact boundary point on bathtub rim (1700, 375) must NOT be "outside"
    inside_pt = Point2D(x_mm=850.0, y_mm=375.0)
    rim_pt = Point2D(x_mm=1700.0, y_mm=375.0)
    corner_pt = Point2D(x_mm=0.0, y_mm=0.0)
    assert classify_point_wet_zone(inside_pt, wz) == "zone_0"
    assert classify_point_wet_zone(rim_pt, wz) in ("zone_0", "zone_1", "zone_2")
    assert classify_point_wet_zone(corner_pt, wz) == "zone_0"
    assert is_point_in_socket_exclusion(rim_pt, wz) is True

    # Point > 3.0 m away from bathtub (e.g. x=4400, y=3400 -> distance ~3.78 m) is outside
    far_pt = Point2D(x_mm=4400.0, y_mm=3400.0)
    assert classify_point_wet_zone(far_pt, wz) == "outside"
    assert is_point_in_socket_exclusion(far_pt, wz) is False


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_no_twin_socket_inside_bathroom_wet_zone_exclusion(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """No standard 13A twin socket (SOCKET_TWIN) is placed inside 3.0 m bathroom exclusion."""
    assert solved_apartment_3bed.design.eac_compliance.bathroom_socket_exclusion_m == 3.0
    wet_by_room = {wz.room_id: wz for wz in solved_apartment_3bed.spatial.wet_zones}
    assert wet_by_room, "Expected at least one wet zone in apartment_3bed"

    violations: list[str] = []
    for dev in solved_apartment_3bed.spatial.devices:
        if dev.device_type != DeviceType.SOCKET_TWIN:
            continue
        wz = wet_by_room.get(dev.room_id)
        if wz is not None and is_point_in_socket_exclusion(dev.location_mm, wz):
            zone = classify_point_wet_zone(dev.location_mm, wz)
            violations.append(f"{dev.device_id} in {dev.room_id} ({zone})")
    assert not violations, f"Standard 13A twin socket(s) inside wet exclusion: {violations}"


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_smart_wall_angle_concave_l_room_and_exterior_facade() -> None:
    """Concave L-shaped room and exterior point (>150 mm outside) return valid wall angles."""
    l_poly = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=6000.0, y_mm=0.0),
        Point2D(x_mm=6000.0, y_mm=2500.0),
        Point2D(x_mm=2500.0, y_mm=2500.0),
        Point2D(x_mm=2500.0, y_mm=5500.0),
        Point2D(x_mm=0.0, y_mm=5500.0),
    ]
    room = Room(
        id="R-LSHAPE",
        raw_label="LIVING L-SHAPE",
        normalized_type=RoomType.LIVING_ROOM,
        polygon_mm=l_poly,
        area_m2=22.5,
    )
    bldg = BuildingModel(
        project_name="Concave L Test",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=22.5,
        rooms=[room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=300.0, y_mm=300.0)),
    )

    # Interior point near south wall (y=50) vs concave shelf wall (x=4200, y=2450)
    ang_south_in = compute_smart_wall_angle_deg(bldg, room, 3000.0, 50.0)
    ang_shelf_in = compute_smart_wall_angle_deg(bldg, room, 4200.0, 2450.0)
    # Exterior facade point 260 mm south of south wall (outside room by >150 mm)
    ang_south_out = compute_smart_wall_angle_deg(bldg, room, 3000.0, -260.0)

    for ang in (ang_south_in, ang_shelf_in, ang_south_out):
        assert math.isfinite(ang), f"Non-finite angle returned: {ang}"
        assert 0.0 <= ang < 360.0, f"Angle out of [0, 360): {ang}"

    # Opposite faces of south wall point ~180 degrees apart
    delta_in_vs_shelf = abs((ang_south_in - ang_shelf_in) % 360.0)
    assert min(delta_in_vs_shelf, 360.0 - delta_in_vs_shelf) == pytest.approx(180.0, abs=1.0)
    delta_in_vs_out = abs((ang_south_in - ang_south_out) % 360.0)
    assert min(delta_in_vs_out, 360.0 - delta_in_vs_out) == pytest.approx(180.0, abs=1.0)


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_smart_wall_angle_skips_degenerate_micro_edges() -> None:
    """Degenerate micro-edges (<20 mm) and duplicate vertices cause no ZeroDivisionError or NaN."""
    poly_with_micro = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=1999.0, y_mm=0.0),
        Point2D(x_mm=2000.0, y_mm=0.0),  # 1 mm micro-edge
        Point2D(x_mm=2000.0, y_mm=0.0),  # 0 mm duplicate vertex
        Point2D(x_mm=2004.0, y_mm=3.0),  # 5 mm diagonal micro-edge
        Point2D(x_mm=4000.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=3000.0),
        Point2D(x_mm=0.0, y_mm=3000.0),
    ]
    room = Room(
        id="R-MICRO",
        raw_label="BEDROOM",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=poly_with_micro,
        area_m2=12.0,
    )
    bldg = BuildingModel(
        project_name="Micro-Edge Room",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=12.0,
        rooms=[room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=300.0, y_mm=300.0)),
    )

    ang = compute_smart_wall_angle_deg(bldg, room, 2001.0, 20.0)
    assert math.isfinite(ang)
    assert 0.0 <= ang < 360.0

    # All-degenerate tiny room returns safe finite fallback angle
    tiny_room = Room(
        id="R-TINY",
        raw_label="STORAGE",
        normalized_type=RoomType.STORAGE,
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=5.0, y_mm=0.0),
            Point2D(x_mm=5.0, y_mm=5.0),
        ],
        area_m2=0.01,
    )
    tiny_bldg = BuildingModel(
        project_name="Tiny Room",
        building_type=BuildingType.STUDIO,
        total_floor_area_m2=0.01,
        rooms=[tiny_room],
        db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=1.0, y_mm=1.0)),
    )
    ang_tiny = compute_smart_wall_angle_deg(tiny_bldg, tiny_room, 2.0, 2.0)
    assert math.isfinite(ang_tiny)
    assert 0.0 <= ang_tiny < 360.0


@pytest.mark.feature_f07
@pytest.mark.baseline_smoke
def test_t2_f07_photometrics_zero_luminaires_yields_zero_lux_no_crash() -> None:
    """evaluate_room_photometrics_2d with no luminaires returns 0 lux & u0_compliant=False."""
    room = Room(
        id="R-DARK",
        raw_label="DARK OFFICE",
        normalized_type=RoomType.OPEN_OFFICE,
        polygon_mm=_rect_poly(0.0, 0.0, 4000.0, 4000.0),
        area_m2=16.0,
        ceiling_height_mm=2900.0,
    )
    res = evaluate_room_photometrics_2d(room, [])
    assert res.room_id == "R-DARK"
    assert res.avg_lux == 0.0
    assert res.min_lux == 0.0
    assert res.max_lux == 0.0
    assert res.uniformity_u0 == 0.0
    assert res.u0_compliant is False


# ---------------------------------------------------------------------------
# F08: SVG Drawing Sheets, Tag Safety & Invariant Bounds (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_e106_roof_solar_gated_off_for_plain_apartment(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-106 roof solar sheet is gated OFF on plain 0 kVA PV apartment without roof-garden DB."""
    assert solved_apartment_3bed.design.building.pv_capacity_kva == 0.0
    assert should_render_roof_solar_sheet(solved_apartment_3bed) is False


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_failing_circuit_retains_review_and_elegxos_without_pass(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """Failing circuit (overall_pass=False) shows REVIEW (EN) & ΕΛΕΓΧΟΣ (EL) without PASS."""
    for lang, expected_stamp in (
        (ReportLanguage.EN, "REVIEW"),
        (ReportLanguage.EL, "ΕΛΕΓΧΟΣ"),
    ):
        design_copy = solved_apartment_3bed.design.model_copy(deep=True)
        design_copy.report_language = lang
        assert len(design_copy.circuits) >= 1
        design_copy.circuits[0].overall_pass = False
        design_copy.circuits[0].voltage_drop_pass = False

        svg = render_sld_svg(design_copy)
        assert_svg_well_formed(svg)
        assert expected_stamp in svg, (
            f"Expected {expected_stamp!r} warning stamp on E-201 ({lang}) for failing circuit"
        )
        assert_no_pass_or_egkrito_stamps(svg, f"E-201 failing ({lang})")


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_svgs_neutralize_script_and_injection_in_labels_and_project_name(
    apartment_3bed_model: BuildingModel,
) -> None:
    """Malicious HTML/SVG tags in project_name & room labels are escaped in rendered SVGs."""
    payload = '<script>alert(1)</script><img src=x onerror=alert(2)>'
    poisoned = apartment_3bed_model.model_copy(deep=True)
    poisoned.project_name = f"Proj {payload}"
    poisoned.rooms[0].raw_label = f"LIVING {payload}"

    solved = run_phase2_pipeline(poisoned, overrides=DesignOverrides(notes=payload))
    svgs: list[tuple[str, str]] = [
        ("combined", render_floorplan_svg(solved, discipline="combined")),
        ("lighting", render_floorplan_svg(solved, discipline="lighting")),
        ("sld", render_sld_svg(solved.design)),
        ("riser", render_riser_and_db_svg(solved)),
        ("details", render_details_notes_svg(solved)),
    ]
    unsafe_uri_re = re.compile(r"javascript\s*:|<image[^>]+href\s*=\s*[\"']https?:", re.IGNORECASE)
    for name, svg in svgs:
        root = assert_svg_well_formed(svg)
        local_tags = {el.tag.split("}")[-1].lower() for el in root.iter()}
        assert "script" not in local_tags, f"Unescaped <script> element in {name} SVG"
        assert "foreignobject" not in local_tags, f"<foreignObject> element in {name} SVG"
        assert "img" not in local_tags, f"Unescaped <img> element in {name} SVG"
        assert unsafe_uri_re.search(svg) is None, f"Unsafe URI found in {name} SVG"


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_svgs_use_clean_vector_tag_subset_without_forbidden_tags(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """Floorplan & schematic SVGs emit zero <filter>/<foreignObject>/<marker>/gradient/<image>."""
    forbidden = frozenset(
        {
            "filter",
            "foreignObject",
            "marker",
            "linearGradient",
            "radialGradient",
            "image",
            "script",
        }
    )
    sheets: dict[str, str] = {
        "E-100 combined": render_floorplan_svg(solved_apartment_3bed, discipline="combined"),
        "E-101 lighting": render_floorplan_svg(solved_apartment_3bed, discipline="lighting"),
        "E-102 power": render_floorplan_svg(solved_apartment_3bed, discipline="power"),
        "E-103 elv": render_floorplan_svg(solved_apartment_3bed, discipline="elv"),
        "E-201 sld": render_sld_svg(solved_apartment_3bed.design),
        "E-202 riser": render_riser_and_db_svg(solved_apartment_3bed),
        "E-301 details": render_details_notes_svg(solved_apartment_3bed),
    }
    for name, svg in sheets.items():
        root = assert_svg_well_formed(svg)
        found = {el.tag.split("}")[-1] for el in root.iter()} & forbidden
        assert not found, f"Forbidden SVG tag(s) in {name}: {sorted(found)}"


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_e301_scoped_css_class_and_eac_html_no_literal_none(
    solved_apartment_3bed: Phase2DesignResult,
) -> None:
    """E-301 details SVG retains root class='cy-e301' and EAC form HTML has zero '>None<' cells."""
    details_svg = render_details_notes_svg(solved_apartment_3bed)
    root = assert_svg_well_formed(details_svg)
    root_classes = root.attrib.get("class", "").split()
    assert "cy-e301" in root_classes, f"Expected root class 'cy-e301', got {root_classes!r}"

    eac_html = render_eac_application_form_html(solved_apartment_3bed)
    assert isinstance(eac_html, str) and len(eac_html) > 500
    assert ">None<" not in eac_html, "Found literal '>None<' cell in eac_application_form.html"
    assert_no_pass_or_egkrito_stamps(eac_html, "eac_application_form.html")


@pytest.mark.feature_f08
@pytest.mark.baseline_smoke
def test_t2_f08_missing_floor_render_on_single_floor_apartment_well_formed(
    solved_apartment_3bed: Any,
) -> None:
    """Calling render_floorplan_svg(..., floor='1F') on GF-only plan yields valid SVG, no crash."""
    svg = render_floorplan_svg(solved_apartment_3bed, discipline="combined", floor="1F")
    root = assert_svg_well_formed(svg)
    assert "viewBox" in root.attrib
    assert len(svg) > 200
