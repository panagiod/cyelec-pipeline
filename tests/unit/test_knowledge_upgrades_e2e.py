"""Unit & integration tests for Knowledge-DB upgrades, PDF openings, comparator & life-safety."""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf

from cyelec.eval.electrical_comparator import (
    GroundTruthElectricalPlan,
    compare_against_ground_truth,
)
from cyelec.ingest.pdf_openings import extract_pdf_doors_and_windows
from cyelec.ingest.room_classifier import is_architectural_note_or_titleblock
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.layout_dxf import export_electrical_layout_dxf
from cyelec.spatial.placing.walls import safe_room_polygon


def _rect(x0: float, y0: float, w: float, h: float) -> list[Point2D]:
    return [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x0 + w, y_mm=y0),
        Point2D(x_mm=x0 + w, y_mm=y0 + h),
        Point2D(x_mm=x0, y_mm=y0 + h),
    ]


def test_safe_room_polygon_repairs_self_intersecting_dxf_room_and_pipeline_succeeds() -> None:
    """Self-intersecting room vertices (as in messy CAD DXFs) must never crash placement."""
    # Bow-tie kink near one corner
    kinked = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=3600.0),
        Point2D(x_mm=4050.0, y_mm=3550.0),
        Point2D(x_mm=3950.0, y_mm=3650.0),
        Point2D(x_mm=0.0, y_mm=3600.0),
    ]
    repaired = safe_room_polygon(kinked)
    assert repaired.is_valid
    assert repaired.area > 12_000_000.0

    model = BuildingModel(
        project_name="Kinked Polygon Regression",
        building_type=BuildingType.APARTMENT_1BED,
        total_floor_area_m2=28.0,
        rooms=[
            Room(
                id="R1",
                raw_label="Living Room",
                normalized_type=RoomType.LIVING_ROOM,
                polygon_mm=kinked,
                area_m2=14.4,
                ceiling_height_mm=2800.0,
            ),
            Room(
                id="R2",
                raw_label="Kitchen",
                normalized_type=RoomType.KITCHEN,
                polygon_mm=_rect(4000.0, 0.0, 3500.0, 3600.0),
                area_m2=12.6,
                ceiling_height_mm=2800.0,
            ),
        ],
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=200.0, y_mm=200.0)),
    )
    p2 = run_phase2_pipeline(model)
    assert all(c.overall_pass for c in p2.design.circuits)
    assert all(lc.compliant for lc in p2.design.lumen_checks)


def test_renovation_notes_rejected_as_room_labels() -> None:
    """Contractor relocation/reinstall notes must not be mistaken for room names."""
    assert is_architectural_note_or_titleblock("AND REINSTALLED IN NEW STORAGE") is True
    assert is_architectural_note_or_titleblock("RELOCATED WASHING MACHINE") is True
    assert is_architectural_note_or_titleblock("THRESHOLD (REFER TO DOOR SCHEDULE)") is True
    assert is_architectural_note_or_titleblock("MASTER BEDROOM") is False
    assert is_architectural_note_or_titleblock("KITCHEN") is False


def test_extract_pdf_doors_and_windows_from_vector_segments() -> None:
    """Synthetic PDF door swing arc + exterior parallel glazing lines produce Door & Window."""
    room = Room(
        id="R1",
        raw_label="Bedroom",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=_rect(0.0, 0.0, 4000.0, 3500.0),
        area_m2=14.0,
        ceiling_height_mm=2800.0,
    )
    segs: list[tuple[Point2D, Point2D, float]] = []
    # Quarter-circle door swing arc (radius 900 mm centered at hinge (1200, 0)) + door leaf
    hx, hy, rad = 1200.0, 0.0, 900.0
    n_arc = 10
    for i in range(n_arc):
        a0 = (math.pi / 2.0) * (i / n_arc)
        a1 = (math.pi / 2.0) * ((i + 1) / n_arc)
        segs.append(
            (
                Point2D(x_mm=hx + rad * math.cos(a0), y_mm=hy + rad * math.sin(a0)),
                Point2D(x_mm=hx + rad * math.cos(a1), y_mm=hy + rad * math.sin(a1)),
                0.25,
            )
        )
    segs.append((Point2D(x_mm=hx, y_mm=hy), Point2D(x_mm=hx, y_mm=hy + rad), 0.35))

    # Exterior window glazing: 2 thin parallel lines along top exterior wall y=3500
    segs.append((Point2D(x_mm=1000.0, y_mm=3500.0), Point2D(x_mm=2400.0, y_mm=3500.0), 0.25))
    segs.append((Point2D(x_mm=1000.0, y_mm=3560.0), Point2D(x_mm=2400.0, y_mm=3560.0), 0.25))

    doors, windows = extract_pdf_doors_and_windows([room], segs)
    assert len(doors) >= 1
    assert 700.0 <= doors[0].width_mm <= 1100.0
    assert len(windows) >= 1
    win_span = math.hypot(
        windows[0].end.x_mm - windows[0].start.x_mm,
        windows[0].end.y_mm - windows[0].start.y_mm,
    )
    assert win_span >= 1000.0


def test_multi_unit_duplex_appliances_shaver_stairwell_and_tall_shaft_bulkheads() -> None:
    """Two-unit residential plan provisions BOTH kitchens, Zone-2 shaver & 2.5m tall stair light."""
    model = BuildingModel(
        project_name="Two-Unit Duplex Test",
        building_type=BuildingType.INDEPENDENT_HOUSE,
        total_floor_area_m2=135.0,
        rooms=[
            Room(
                id="GF-R1",
                raw_label="Kitchen A",
                normalized_type=RoomType.KITCHEN,
                polygon_mm=_rect(0.0, 0.0, 4000.0, 3500.0),
                area_m2=14.0,
                ceiling_height_mm=2800.0,
                floor="GF",
            ),
            Room(
                id="GF-R2",
                raw_label="Kitchen B",
                normalized_type=RoomType.KITCHEN,
                polygon_mm=_rect(4000.0, 0.0, 4000.0, 3500.0),
                area_m2=14.0,
                ceiling_height_mm=2800.0,
                floor="GF",
            ),
            Room(
                id="GF-R3",
                raw_label="Bathroom A",
                normalized_type=RoomType.BATHROOM,
                polygon_mm=_rect(0.0, 3500.0, 2600.0, 2400.0),
                area_m2=6.24,
                ceiling_height_mm=2800.0,
                is_wet_room=True,
                floor="GF",
            ),
            Room(
                id="GF-R4",
                raw_label="Stairwell A",
                normalized_type=RoomType.STAIRWELL,
                polygon_mm=_rect(2600.0, 3500.0, 2400.0, 3200.0),
                area_m2=7.68,
                ceiling_height_mm=5600.0,
                floor="GF",
            ),
            Room(
                id="1F-R1",
                raw_label="Master Bedroom",
                normalized_type=RoomType.MASTER_BEDROOM,
                polygon_mm=_rect(0.0, 0.0, 5000.0, 4200.0),
                area_m2=21.0,
                ceiling_height_mm=2800.0,
                floor="1F",
            ),
        ],
        db_anchor=DistributionBoardAnchor(id="MDB", location_mm=Point2D(x_mm=2800.0, y_mm=3700.0)),
        sub_boards=[
            SubBoardSpec(
                board_id="DB-GF",
                floor="GF",
                submain_length_m=3.0,
                location_mm=Point2D(x_mm=3000.0, y_mm=3700.0),
            ),
            SubBoardSpec(
                board_id="DB-1F",
                floor="1F",
                submain_length_m=9.0,
                location_mm=Point2D(x_mm=500.0, y_mm=500.0),
            ),
        ],
    )
    p2 = run_phase2_pipeline(model)
    assert all(c.overall_pass for c in p2.design.circuits)
    assert all(lc.compliant for lc in p2.design.lumen_checks)

    # Both kitchens must have cooker/oven/FCU appliances
    for kid in ("GF-R1", "GF-R2"):
        k_apps = [
            d
            for d in p2.spatial.devices
            if d.room_id == kid
            and d.device_type
            in (DeviceType.COOKER_OUTLET, DeviceType.OVEN_OUTLET, DeviceType.KITCHEN_FCU)
        ]
        assert len(k_apps) >= 3, f"Kitchen {kid} under-provisioned: {k_apps}"

    # Bathroom gets Zone-2 shaver socket separated from mirror light
    shavers = [d for d in p2.spatial.devices if d.device_type == DeviceType.SHAVER_SOCKET]
    assert len(shavers) == 1

    # Double-height stairwell gets 2.5m bulkhead, 2-way switch & emergency luminaire
    stair_lums = [
        d
        for d in p2.spatial.devices
        if d.room_id == "GF-R4" and d.device_type == DeviceType.LUMINAIRE
    ]
    assert stair_lums and all(d.mounting_height_mm <= 2600.0 for d in stair_lums)
    stair_sw = [
        d for d in p2.spatial.devices if d.room_id == "GF-R4" and d.device_type == DeviceType.SWITCH
    ]
    assert len(stair_sw) >= 2 and all(s.switch_type == "1G2W" for s in stair_sw)
    stair_em = [
        d
        for d in p2.spatial.devices
        if d.room_id == "GF-R4" and d.device_type == DeviceType.EMERGENCY_LUMINAIRE
    ]
    assert len(stair_em) >= 1

    # Bedroom stays bounded (no workplace corner saturation)
    bed_lums = [
        d
        for d in p2.spatial.devices
        if d.room_id == "1F-R1" and d.device_type == DeviceType.LUMINAIRE
    ]
    assert 1 <= len(bed_lums) <= 3


def test_commercial_life_safety_devices_render_svg_dxf_and_comparator(tmp_path: Path) -> None:
    """Commercial plan places EM/EXIT/FACP/MCP/SND/PIR, audits 0 DXF errors & scores high parity."""
    model = BuildingModel(
        project_name="Commercial Life Safety Office",
        building_type=BuildingType.OFFICE,
        total_floor_area_m2=280.0,
        rooms=[
            Room(
                id="R1",
                raw_label="Open Office",
                normalized_type=RoomType.OPEN_OFFICE,
                polygon_mm=_rect(0.0, 0.0, 14000.0, 12000.0),
                area_m2=168.0,
                ceiling_height_mm=3000.0,
            ),
            Room(
                id="R2",
                raw_label="Main Corridor",
                normalized_type=RoomType.CORRIDOR,
                polygon_mm=_rect(0.0, 12000.0, 14000.0, 2500.0),
                area_m2=35.0,
                ceiling_height_mm=3000.0,
            ),
            Room(
                id="R3",
                raw_label="Stairwell",
                normalized_type=RoomType.STAIRWELL,
                polygon_mm=_rect(14000.0, 12000.0, 3500.0, 4500.0),
                area_m2=15.75,
                ceiling_height_mm=3000.0,
            ),
            Room(
                id="R4",
                raw_label="WC",
                normalized_type=RoomType.WC,
                polygon_mm=_rect(14000.0, 8000.0, 3500.0, 4000.0),
                area_m2=14.0,
                ceiling_height_mm=2800.0,
                is_wet_room=True,
            ),
            Room(
                id="R5",
                raw_label="Elevator Shaft",
                normalized_type=RoomType.LIFT_SHAFT,
                polygon_mm=_rect(14000.0, 4000.0, 2200.0, 2200.0),
                area_m2=4.84,
                ceiling_height_mm=9000.0,
            ),
        ],
        db_anchor=DistributionBoardAnchor(
            id="MDB1", location_mm=Point2D(x_mm=1000.0, y_mm=13000.0)
        ),
    )
    p2 = run_phase2_pipeline(model)
    assert all(c.overall_pass for c in p2.design.circuits)
    assert all(lc.compliant for lc in p2.design.lumen_checks)

    types = {d.device_type for d in p2.spatial.devices}
    for required in (
        DeviceType.EMERGENCY_LUMINAIRE,
        DeviceType.EXIT_SIGN,
        DeviceType.FIRE_ALARM_PANEL,
        DeviceType.FIRE_CALL_POINT,
        DeviceType.FIRE_SOUNDER,
        DeviceType.PIR_OCCUPANCY_SENSOR,
        DeviceType.WIFI_AP,
    ):
        assert required in types, f"Missing commercial device {required.value}"

    # Multi-AP Wi-Fi (>120 m² floor must get >=2 APs)
    wifi_aps = [d for d in p2.spatial.devices if d.device_type == DeviceType.WIFI_AP]
    assert len(wifi_aps) >= 2

    # All 4 discipline SVGs + DXF with 0 ezdxf audit errors
    for disc in ("combined", "lighting", "power", "elv"):
        svg = render_floorplan_svg(p2, discipline=disc)
        assert "<svg" in svg
    dxf_out = tmp_path / "commercial_life_safety.dxf"
    export_electrical_layout_dxf(p2, dxf_out)
    assert len(ezdxf.readfile(str(dxf_out)).audit().errors) == 0

    # Comparator verification
    gt = GroundTruthElectricalPlan(
        project_id="comm_unit",
        project_name="Commercial Office Reference",
        source_standard="BS 7671 / BS 5266 / BS 5839",
        is_commercial=True,
        expected_floors=1,
        expected_rooms=5,
        expected_stairwells=1,
        expected_boards=1,
        actual_luminaires=25,
        actual_switches=6,
        actual_sockets=15,
        actual_emergency_units=4,
        actual_fire_devices=5,
        expected_multi_unit_kitchens=0,
    )
    rep = compare_against_ground_truth(p2, gt)
    assert rep.failed_circuits == 0
    assert rep.lumen_non_compliant_rooms == 0
    assert rep.has_emergency_lighting is True
    assert rep.has_fire_alarm_devices is True
    assert rep.engineering_parity_score_pct >= 80.0
