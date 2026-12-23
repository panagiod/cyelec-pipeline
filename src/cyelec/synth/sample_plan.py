"""Parametric synthetic 3-bedroom Cyprus apartment R2018 DXF generator and ground-truth model."""

from __future__ import annotations

import hashlib
from pathlib import Path

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    WallSegment,
    WindowOpening,
)
from cyelec.render.building_dxf import STANDARD_LAYERS, render_building_to_dxf
from cyelec.synth._geom import rect_area_m2 as _rect_area_m2
from cyelec.synth._geom import rect_poly as _rect_poly

__all__ = [
    "STANDARD_LAYERS",
    "build_cyprus_3bed_model",
    "generate_cyprus_3bed_dxf",
    "render_building_to_dxf",
]


def build_cyprus_3bed_model(
    *,
    project_name: str = "Cyprus 3-Bedroom Apartment (120 m² Synthetic Benchmark)",
    pv_capacity_kva: float = 0.0,
) -> BuildingModel:
    """Build exact 120.0 m² (12,000 × 10,000 mm) ground-truth 3-bedroom Cyprus apartment model."""
    # Fixtures for BS 7671 Section 701 wet-zone testing
    bathtub = PlumbingFixture(
        id="FIXT-BATH-1",
        room_id="R4",
        fixture_type="bathtub",
        polygon_mm=_rect_poly(11_250.0, 6_000.0, 12_000.0, 7_700.0),  # 1700 x 750 mm
    )
    bath_basin = PlumbingFixture(
        id="FIXT-BASIN-1",
        room_id="R4",
        fixture_type="basin",
        polygon_mm=_rect_poly(9_100.0, 7_300.0, 9_700.0, 7_900.0),
    )
    bath_wc = PlumbingFixture(
        id="FIXT-WC-1",
        room_id="R4",
        fixture_type="wc",
        polygon_mm=_rect_poly(10_100.0, 7_300.0, 10_550.0, 7_950.0),
    )

    shower_tray = PlumbingFixture(
        id="FIXT-SHOWER-1",
        room_id="R8",
        fixture_type="shower_tray",
        polygon_mm=_rect_poly(4_600.0, 0.0, 5_500.0, 900.0),  # 900 x 900 mm
    )
    ensuite_basin = PlumbingFixture(
        id="FIXT-BASIN-2",
        room_id="R8",
        fixture_type="basin",
        polygon_mm=_rect_poly(4_100.0, 1_800.0, 4_600.0, 2_350.0),
    )

    guest_wc = PlumbingFixture(
        id="FIXT-WC-2",
        room_id="R9",
        fixture_type="wc",
        polygon_mm=_rect_poly(4_100.0, 2_600.0, 4_550.0, 3_200.0),
    )
    kitchen_sink = PlumbingFixture(
        id="FIXT-SINK-1",
        room_id="R2",
        fixture_type="sink",
        polygon_mm=_rect_poly(6_800.0, 9_400.0, 7_800.0, 9_950.0),
    )

    # Exact non-overlapping 12,000 mm x 10,000 mm layout = 120.00 m²
    rooms = [
        Room(
            id="R1",
            raw_label="ΣΑΛΟΝΙ / Living Room",
            normalized_type=RoomType.LIVING_ROOM,
            polygon_mm=_rect_poly(0.0, 5_500.0, 5_500.0, 10_000.0),
            area_m2=_rect_area_m2(0.0, 5_500.0, 5_500.0, 10_000.0),  # 24.75 m²
        ),
        Room(
            id="R2",
            raw_label="ΚΟΥΖΙΝΑ / Kitchen",
            normalized_type=RoomType.KITCHEN,
            polygon_mm=_rect_poly(5_500.0, 5_500.0, 9_000.0, 10_000.0),
            area_m2=_rect_area_m2(5_500.0, 5_500.0, 9_000.0, 10_000.0),  # 15.75 m²
            fixtures=[kitchen_sink],
        ),
        Room(
            id="R3",
            raw_label="ΠΛΥΣΤΑΡΙΟ / Utility",
            normalized_type=RoomType.UTILITY,
            polygon_mm=_rect_poly(9_000.0, 8_000.0, 12_000.0, 10_000.0),
            area_m2=_rect_area_m2(9_000.0, 8_000.0, 12_000.0, 10_000.0),  # 6.00 m²
        ),
        Room(
            id="R4",
            raw_label="ΜΠΑΝΙΟ / Bathroom",
            normalized_type=RoomType.BATHROOM,
            polygon_mm=_rect_poly(9_000.0, 5_500.0, 12_000.0, 8_000.0),
            area_m2=_rect_area_m2(9_000.0, 5_500.0, 12_000.0, 8_000.0),  # 7.50 m²
            is_wet_room=True,
            fixtures=[bathtub, bath_basin, bath_wc],
        ),
        Room(
            id="R5",
            raw_label="ΒΕΡΑΝΤΑ / Veranda",
            normalized_type=RoomType.VERANDA,
            polygon_mm=_rect_poly(0.0, 4_000.0, 4_000.0, 5_500.0),
            area_m2=_rect_area_m2(0.0, 4_000.0, 4_000.0, 5_500.0),  # 6.00 m²
            is_outdoor=True,
            ambient_temp_c=45,
        ),
        Room(
            id="R6",
            raw_label="ΔΙΑΔΡΟΜΟΣ / Corridor",
            normalized_type=RoomType.CORRIDOR,
            polygon_mm=_rect_poly(4_000.0, 4_000.0, 12_000.0, 5_500.0),
            area_m2=_rect_area_m2(4_000.0, 4_000.0, 12_000.0, 5_500.0),  # 12.00 m²
        ),
        Room(
            id="R7",
            raw_label="ΚΥΡΙΟ ΥΠΝΟΔΩΜΑΤΙΟ / Master Bedroom",
            normalized_type=RoomType.MASTER_BEDROOM,
            polygon_mm=_rect_poly(0.0, 0.0, 4_000.0, 4_000.0),
            area_m2=_rect_area_m2(0.0, 0.0, 4_000.0, 4_000.0),  # 16.00 m²
        ),
        Room(
            id="R8",
            raw_label="ΝΤΟΥΣ / En-Suite",
            normalized_type=RoomType.ENSUITE,
            polygon_mm=_rect_poly(4_000.0, 0.0, 5_500.0, 2_500.0),
            area_m2=_rect_area_m2(4_000.0, 0.0, 5_500.0, 2_500.0),  # 3.75 m²
            is_wet_room=True,
            fixtures=[shower_tray, ensuite_basin],
        ),
        Room(
            id="R9",
            raw_label="ΤΟΥΑΛΕΤΑ / Guest WC",
            normalized_type=RoomType.WC,
            polygon_mm=_rect_poly(4_000.0, 2_500.0, 5_500.0, 4_000.0),
            area_m2=_rect_area_m2(4_000.0, 2_500.0, 5_500.0, 4_000.0),  # 2.25 m²
            is_wet_room=True,
            fixtures=[guest_wc],
        ),
        Room(
            id="R10",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 2 / Bedroom 2",
            normalized_type=RoomType.BEDROOM,
            polygon_mm=_rect_poly(5_500.0, 0.0, 8_750.0, 4_000.0),
            area_m2=_rect_area_m2(5_500.0, 0.0, 8_750.0, 4_000.0),  # 13.00 m²
        ),
        Room(
            id="R11",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 3 / Bedroom 3",
            normalized_type=RoomType.BEDROOM,
            polygon_mm=_rect_poly(8_750.0, 0.0, 12_000.0, 4_000.0),
            area_m2=_rect_area_m2(8_750.0, 0.0, 12_000.0, 4_000.0),  # 13.00 m²
        ),
    ]

    walls = [
        # Exterior perimeter (250 mm insulated masonry)
        WallSegment(
            id="W-EXT-S",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=12_000.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="W-EXT-E",
            start=Point2D(x_mm=12_000.0, y_mm=0.0),
            end=Point2D(x_mm=12_000.0, y_mm=10_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="W-EXT-N",
            start=Point2D(x_mm=12_000.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=10_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="W-EXT-W",
            start=Point2D(x_mm=0.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        # Interior corridor & partition walls (150 mm masonry)
        WallSegment(
            id="W-INT-H1",
            start=Point2D(x_mm=0.0, y_mm=5_500.0),
            end=Point2D(x_mm=12_000.0, y_mm=5_500.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-H2",
            start=Point2D(x_mm=0.0, y_mm=4_000.0),
            end=Point2D(x_mm=12_000.0, y_mm=4_000.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-V1",
            start=Point2D(x_mm=5_500.0, y_mm=5_500.0),
            end=Point2D(x_mm=5_500.0, y_mm=10_000.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-V2",
            start=Point2D(x_mm=9_000.0, y_mm=5_500.0),
            end=Point2D(x_mm=9_000.0, y_mm=10_000.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-H3",
            start=Point2D(x_mm=9_000.0, y_mm=8_000.0),
            end=Point2D(x_mm=12_000.0, y_mm=8_000.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-V3",
            start=Point2D(x_mm=4_000.0, y_mm=0.0),
            end=Point2D(x_mm=4_000.0, y_mm=5_500.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-V4",
            start=Point2D(x_mm=5_500.0, y_mm=0.0),
            end=Point2D(x_mm=5_500.0, y_mm=4_000.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-H4",
            start=Point2D(x_mm=4_000.0, y_mm=2_500.0),
            end=Point2D(x_mm=5_500.0, y_mm=2_500.0),
            thickness_mm=150.0,
        ),
        WallSegment(
            id="W-INT-V5",
            start=Point2D(x_mm=8_750.0, y_mm=0.0),
            end=Point2D(x_mm=8_750.0, y_mm=4_000.0),
            thickness_mm=150.0,
        ),
    ]

    doors = [
        # Main entrance into corridor
        DoorOpening(
            id="D-ENT",
            room_id="R6",
            hinge=Point2D(x_mm=12_000.0, y_mm=4_250.0),
            width_mm=1_000.0,
            angle_deg=90.0,
            swing_dir="ccw",
        ),
        # Living room from corridor
        DoorOpening(
            id="D-R1",
            room_id="R1",
            hinge=Point2D(x_mm=4_200.0, y_mm=5_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        # Veranda from living room
        DoorOpening(
            id="D-R5",
            room_id="R5",
            hinge=Point2D(x_mm=1_500.0, y_mm=5_500.0),
            width_mm=1_200.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        # Kitchen from corridor
        DoorOpening(
            id="D-R2",
            room_id="R2",
            hinge=Point2D(x_mm=6_200.0, y_mm=5_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        # Utility from kitchen
        DoorOpening(
            id="D-R3",
            room_id="R3",
            hinge=Point2D(x_mm=9_000.0, y_mm=8_300.0),
            width_mm=800.0,
            angle_deg=90.0,
            swing_dir="cw",
        ),
        # Main bathroom from corridor
        DoorOpening(
            id="D-R4",
            room_id="R4",
            hinge=Point2D(x_mm=9_400.0, y_mm=5_500.0),
            width_mm=800.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        # Master bedroom from corridor (angled/end entrance at x=4000, y=4000)
        DoorOpening(
            id="D-R7",
            room_id="R7",
            hinge=Point2D(x_mm=3_100.0, y_mm=4_000.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        # En-suite from master bedroom
        DoorOpening(
            id="D-R8",
            room_id="R8",
            hinge=Point2D(x_mm=4_000.0, y_mm=1_000.0),
            width_mm=750.0,
            angle_deg=90.0,
            swing_dir="cw",
        ),
        # Guest WC from corridor
        DoorOpening(
            id="D-R9",
            room_id="R9",
            hinge=Point2D(x_mm=4_300.0, y_mm=4_000.0),
            width_mm=750.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        # Bedroom 2 from corridor
        DoorOpening(
            id="D-R10",
            room_id="R10",
            hinge=Point2D(x_mm=6_000.0, y_mm=4_000.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        # Bedroom 3 from corridor
        DoorOpening(
            id="D-R11",
            room_id="R11",
            hinge=Point2D(x_mm=9_200.0, y_mm=4_000.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
    ]

    windows = [
        WindowOpening(
            id="WIN-R1-N",
            room_id="R1",
            start=Point2D(x_mm=1_200.0, y_mm=10_000.0),
            end=Point2D(x_mm=4_200.0, y_mm=10_000.0),
        ),
        WindowOpening(
            id="WIN-R2-N",
            room_id="R2",
            start=Point2D(x_mm=6_500.0, y_mm=10_000.0),
            end=Point2D(x_mm=8_200.0, y_mm=10_000.0),
            sill_height_mm=1_100.0,
        ),
        WindowOpening(
            id="WIN-R3-E",
            room_id="R3",
            start=Point2D(x_mm=12_000.0, y_mm=8_600.0),
            end=Point2D(x_mm=12_000.0, y_mm=9_400.0),
            sill_height_mm=1_200.0,
        ),
        WindowOpening(
            id="WIN-R4-E",
            room_id="R4",
            start=Point2D(x_mm=12_000.0, y_mm=6_500.0),
            end=Point2D(x_mm=12_000.0, y_mm=7_200.0),
            sill_height_mm=1_500.0,
        ),
        WindowOpening(
            id="WIN-R7-S",
            room_id="R7",
            start=Point2D(x_mm=1_000.0, y_mm=0.0),
            end=Point2D(x_mm=3_000.0, y_mm=0.0),
        ),
        WindowOpening(
            id="WIN-R10-S",
            room_id="R10",
            start=Point2D(x_mm=6_400.0, y_mm=0.0),
            end=Point2D(x_mm=8_000.0, y_mm=0.0),
        ),
        WindowOpening(
            id="WIN-R11-S",
            room_id="R11",
            start=Point2D(x_mm=9_600.0, y_mm=0.0),
            end=Point2D(x_mm=11_200.0, y_mm=0.0),
        ),
    ]

    db_anchor = DistributionBoardAnchor(
        id="DB1",
        location_mm=Point2D(x_mm=11_200.0, y_mm=5_500.0),
        wall_id="W-INT-H1",
    )

    total_area = round(sum(r.area_m2 for r in rooms), 4)

    return BuildingModel(
        project_name=project_name,
        building_type=BuildingType.APARTMENT_3BED_PLUS,
        units="mm",
        total_floor_area_m2=total_area,
        rooms=rooms,
        walls=walls,
        doors=doors,
        windows=windows,
        db_anchor=db_anchor,
        pv_capacity_kva=pv_capacity_kva,
    )


def generate_cyprus_3bed_dxf(
    out_dxf: Path | None = None,
    *,
    project_name: str = "Cyprus 3-Bedroom Apartment (120 m² Synthetic Benchmark)",
    pv_capacity_kva: float = 0.0,
) -> BuildingModel:
    """Generate synthetic 120 m² Cyprus 3-bed apartment DXF and return its ground-truth model."""
    model = build_cyprus_3bed_model(project_name=project_name, pv_capacity_kva=pv_capacity_kva)
    doc = render_building_to_dxf(model)

    if out_dxf is not None:
        out_dxf.parent.mkdir(parents=True, exist_ok=True)
        doc.saveas(str(out_dxf))
        sha256 = hashlib.sha256(out_dxf.read_bytes()).hexdigest()
        model = model.model_copy(
            update={
                "source_file": str(out_dxf),
                "source_sha256": sha256,
            }
        )

    return model
