"""Additional Cyprus benchmark architectural fixtures (Detached Villa PV+EV, Commercial Office)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
)
from cyelec.synth._geom import rect_area_m2 as _rect_area_m2
from cyelec.synth._geom import rect_poly as _rect_poly
from cyelec.synth.sample_plan import (
    build_cyprus_3bed_model,
    generate_cyprus_3bed_dxf,
    render_building_to_dxf,
)

__all__ = ["BenchmarkTemplate"]


def build_cyprus_villa_pv_ev_model(
    *,
    project_name: str = "Cyprus 4-Bedroom Detached Villa (216 m², 7.5 kVA PV + 7.4 kW EV)",
    pv_capacity_kva: float = 7.5,
    ev_charger_kw: float = 7.4,
) -> BuildingModel:
    """Build 216 m² detached villa with >100 m² general sockets, 7.5 kVA PV, and 7.4 kW EV."""
    # 18,000 mm x 12,000 mm = 216.00 m² exact non-overlapping layout
    master_bath_tub = PlumbingFixture(
        id="V-BATH-1",
        room_id="R6",
        fixture_type="bathtub",
        polygon_mm=_rect_poly(17_200.0, 6_800.0, 18_000.0, 8_600.0),
    )
    family_shower = PlumbingFixture(
        id="V-SHOWER-1",
        room_id="R8",
        fixture_type="shower_tray",
        polygon_mm=_rect_poly(17_000.0, 0.0, 18_000.0, 1_000.0),
    )

    rooms = [
        # Top band: y = 6,500..12,000 (h = 5,500 mm)
        Room(
            id="R1",
            raw_label="ΣΑΛΟΝΙ / Living Room",
            normalized_type=RoomType.LIVING_ROOM,
            polygon_mm=_rect_poly(0.0, 6_500.0, 8_000.0, 12_000.0),
            area_m2=_rect_area_m2(0.0, 6_500.0, 8_000.0, 12_000.0),  # 44.00 m²
        ),
        Room(
            id="R2",
            raw_label="ΚΟΥΖΙΝΑ / Kitchen",
            normalized_type=RoomType.KITCHEN,
            polygon_mm=_rect_poly(8_000.0, 6_500.0, 13_500.0, 12_000.0),
            area_m2=_rect_area_m2(8_000.0, 6_500.0, 13_500.0, 12_000.0),  # 30.25 m²
        ),
        Room(
            id="R3",
            raw_label="ΠΛΥΣΤΑΡΙΟ / Utility",
            normalized_type=RoomType.UTILITY,
            polygon_mm=_rect_poly(13_500.0, 9_500.0, 18_000.0, 12_000.0),
            area_m2=_rect_area_m2(13_500.0, 9_500.0, 18_000.0, 12_000.0),  # 11.25 m²
        ),
        Room(
            id="R6",
            raw_label="ΜΠΑΝΙΟ / Master Bathroom",
            normalized_type=RoomType.BATHROOM,
            polygon_mm=_rect_poly(13_500.0, 6_500.0, 18_000.0, 9_500.0),
            area_m2=_rect_area_m2(13_500.0, 6_500.0, 18_000.0, 9_500.0),  # 13.50 m² (4.5x3.0 m)
            is_wet_room=True,
            fixtures=[master_bath_tub],
        ),
        # Middle band: y = 4,500..6,500 (h = 2,000 mm)
        Room(
            id="R4",
            raw_label="ΒΕΡΑΝΤΑ / Pool Veranda",
            normalized_type=RoomType.VERANDA,
            polygon_mm=_rect_poly(0.0, 4_500.0, 6_000.0, 6_500.0),
            area_m2=_rect_area_m2(0.0, 4_500.0, 6_000.0, 6_500.0),  # 12.00 m²
            is_outdoor=True,
            ambient_temp_c=45,
        ),
        Room(
            id="R5",
            raw_label="ΔΙΑΔΡΟΜΟΣ / Corridor",
            normalized_type=RoomType.CORRIDOR,
            polygon_mm=_rect_poly(6_000.0, 4_500.0, 18_000.0, 6_500.0),
            area_m2=_rect_area_m2(6_000.0, 4_500.0, 18_000.0, 6_500.0),  # 24.00 m²
        ),
        # Bottom band: y = 0..4,500 (h = 4,500 mm)
        Room(
            id="R7",
            raw_label="ΚΥΡΙΟ ΥΠΝΟΔΩΜΑΤΙΟ / Master Bedroom",
            normalized_type=RoomType.MASTER_BEDROOM,
            polygon_mm=_rect_poly(0.0, 0.0, 5_000.0, 4_500.0),
            area_m2=_rect_area_m2(0.0, 0.0, 5_000.0, 4_500.0),  # 22.50 m²
        ),
        Room(
            id="R9",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 2 / Bedroom 2",
            normalized_type=RoomType.BEDROOM,
            polygon_mm=_rect_poly(5_000.0, 0.0, 8_800.0, 4_500.0),
            area_m2=_rect_area_m2(5_000.0, 0.0, 8_800.0, 4_500.0),  # 17.10 m²
        ),
        Room(
            id="R10",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 3 / Bedroom 3",
            normalized_type=RoomType.BEDROOM,
            polygon_mm=_rect_poly(8_800.0, 0.0, 12_600.0, 4_500.0),
            area_m2=_rect_area_m2(8_800.0, 0.0, 12_600.0, 4_500.0),  # 17.10 m²
        ),
        Room(
            id="R11",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 4 / Bedroom 4",
            normalized_type=RoomType.BEDROOM,
            polygon_mm=_rect_poly(12_600.0, 0.0, 16_000.0, 4_500.0),
            area_m2=_rect_area_m2(12_600.0, 0.0, 16_000.0, 4_500.0),  # 15.30 m²
        ),
        Room(
            id="R8",
            raw_label="ΝΤΟΥΣ / En-Suite",
            normalized_type=RoomType.ENSUITE,
            polygon_mm=_rect_poly(16_000.0, 0.0, 18_000.0, 4_500.0),
            area_m2=_rect_area_m2(16_000.0, 0.0, 18_000.0, 4_500.0),  # 9.00 m²
            is_wet_room=True,
            fixtures=[family_shower],
        ),
    ]

    walls = [
        WallSegment(
            id="VW-S",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=18_000.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="VW-E",
            start=Point2D(x_mm=18_000.0, y_mm=0.0),
            end=Point2D(x_mm=18_000.0, y_mm=12_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="VW-N",
            start=Point2D(x_mm=18_000.0, y_mm=12_000.0),
            end=Point2D(x_mm=0.0, y_mm=12_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="VW-W",
            start=Point2D(x_mm=0.0, y_mm=12_000.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="VW-H1",
            start=Point2D(x_mm=0.0, y_mm=6_500.0),
            end=Point2D(x_mm=18_000.0, y_mm=6_500.0),
        ),
        WallSegment(
            id="VW-H2",
            start=Point2D(x_mm=0.0, y_mm=4_500.0),
            end=Point2D(x_mm=18_000.0, y_mm=4_500.0),
        ),
    ]

    doors = [
        DoorOpening(
            id="VD-1",
            room_id="R1",
            hinge=Point2D(x_mm=6_200.0, y_mm=6_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="VD-2",
            room_id="R2",
            hinge=Point2D(x_mm=9_000.0, y_mm=6_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="VD-6",
            room_id="R6",
            hinge=Point2D(x_mm=14_000.0, y_mm=6_500.0),
            width_mm=800.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="VD-7",
            room_id="R7",
            hinge=Point2D(x_mm=3_800.0, y_mm=4_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
    ]

    windows = [
        WindowOpening(
            id="VWIN-1",
            room_id="R1",
            start=Point2D(x_mm=1_500.0, y_mm=12_000.0),
            end=Point2D(x_mm=6_000.0, y_mm=12_000.0),
        ),
        WindowOpening(
            id="VWIN-2",
            room_id="R7",
            start=Point2D(x_mm=1_200.0, y_mm=0.0),
            end=Point2D(x_mm=3_600.0, y_mm=0.0),
        ),
    ]

    return BuildingModel(
        project_name=project_name,
        building_type=BuildingType.INDEPENDENT_HOUSE,
        units="mm",
        total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 4),
        rooms=rooms,
        walls=walls,
        doors=doors,
        windows=windows,
        db_anchor=DistributionBoardAnchor(
            id="DB1",
            location_mm=Point2D(x_mm=13_000.0, y_mm=6_500.0),
        ),
        pv_capacity_kva=pv_capacity_kva,
        ev_charger_kw=ev_charger_kw,
    )


def build_cyprus_commercial_office_model(
    *,
    project_name: str = "Cyprus Commercial Office Floor (450 m², CT Metering & Substation Check)",
    extra_three_phase_load_kva: float = 95.0,
    pv_capacity_kva: float = 15.0,
) -> BuildingModel:
    """Build 450 m² commercial office triggering CT metering (>100 A/ph) & substation checks."""
    # 30,000 mm x 15,000 mm = 450.00 m²
    rooms = [
        Room(
            id="R1",
            raw_label="ΑΝΟΙΚΤΟ ΓΡΑΦΕΙΟ / Open Office West",
            normalized_type=RoomType.OPEN_OFFICE,
            polygon_mm=_rect_poly(0.0, 5_000.0, 15_000.0, 15_000.0),
            area_m2=150.0,
        ),
        Room(
            id="R2",
            raw_label="ΑΙΘΟΥΣΑ ΣΥΝΕΔΡΙΑΣΕΩΝ / Meeting & Boardroom",
            normalized_type=RoomType.MEETING_ROOM,
            polygon_mm=_rect_poly(15_000.0, 5_000.0, 24_000.0, 15_000.0),
            area_m2=90.0,
        ),
        Room(
            id="R3",
            raw_label="ΔΩΜΑΤΙΟ SERVER / IT Server Room",
            normalized_type=RoomType.SERVER_ROOM,
            polygon_mm=_rect_poly(24_000.0, 5_000.0, 26_000.0, 15_000.0),
            area_m2=20.0,
        ),
        Room(
            id="R4",
            raw_label="ΚΟΥΖΙΝΑ / Staff Kitchenette",
            normalized_type=RoomType.KITCHEN,
            polygon_mm=_rect_poly(26_000.0, 10_000.0, 30_000.0, 15_000.0),
            area_m2=20.0,
        ),
        Room(
            id="R5",
            raw_label="ΤΟΥΑΛΕΤΑ / Office WC",
            normalized_type=RoomType.WC,
            polygon_mm=_rect_poly(26_000.0, 5_000.0, 30_000.0, 10_000.0),
            area_m2=20.0,
            is_wet_room=True,
        ),
        Room(
            id="R6",
            raw_label="ΔΙΑΔΡΟΜΟΣ / Main Lobby & Corridor",
            normalized_type=RoomType.CORRIDOR,
            polygon_mm=_rect_poly(0.0, 0.0, 30_000.0, 5_000.0),
            area_m2=150.0,
        ),
    ]
    walls = [
        WallSegment(
            id="CW-S",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=30_000.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="CW-E",
            start=Point2D(x_mm=30_000.0, y_mm=0.0),
            end=Point2D(x_mm=30_000.0, y_mm=15_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="CW-N",
            start=Point2D(x_mm=30_000.0, y_mm=15_000.0),
            end=Point2D(x_mm=0.0, y_mm=15_000.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
        WallSegment(
            id="CW-W",
            start=Point2D(x_mm=0.0, y_mm=15_000.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            thickness_mm=250.0,
            is_exterior=True,
        ),
    ]
    return BuildingModel(
        project_name=project_name,
        building_type=BuildingType.OFFICE,
        units="mm",
        total_floor_area_m2=450.0,
        rooms=rooms,
        walls=walls,
        db_anchor=DistributionBoardAnchor(
            id="MDB1",
            location_mm=Point2D(x_mm=2_000.0, y_mm=5_000.0),
        ),
        pv_capacity_kva=pv_capacity_kva,
        extra_three_phase_load_kva=extra_three_phase_load_kva,
    )


def build_cyprus_2storey_villa_model(
    *,
    project_name: str = "Cyprus 2-Storey Villa (228 m², MDB -> DB-GF & DB-1F, PV + EV)",
    pv_capacity_kva: float = 7.5,
    ev_charger_kw: float = 7.4,
) -> BuildingModel:
    """Build 228 m² 2-storey Cyprus villa with Ground Floor (DB-GF) and First Floor (DB-1F)."""
    ensuite_shower = PlumbingFixture(
        id="V2-SHOWER-1",
        room_id="R8",
        fixture_type="shower_tray",
        polygon_mm=_rect_poly(20_000.0, 5_000.0, 21_000.0, 6_000.0),
    )
    family_tub = PlumbingFixture(
        id="V2-BATH-1",
        room_id="R11",
        fixture_type="bathtub",
        polygon_mm=_rect_poly(26_200.0, 5_000.0, 27_000.0, 6_800.0),
    )

    rooms = [
        # Ground Floor (GF): x = 0..12,000, y = 0..10,000 (120 m²)
        Room(
            id="R1",
            raw_label="ΣΑΛΟΝΙ / Living Room (GF)",
            normalized_type=RoomType.LIVING_ROOM,
            floor="GF",
            polygon_mm=_rect_poly(0.0, 5_000.0, 8_000.0, 10_000.0),
            area_m2=_rect_area_m2(0.0, 5_000.0, 8_000.0, 10_000.0),
        ),
        Room(
            id="R2",
            raw_label="ΚΟΥΖΙΝΑ / Kitchen (GF)",
            normalized_type=RoomType.KITCHEN,
            floor="GF",
            polygon_mm=_rect_poly(8_000.0, 5_000.0, 12_000.0, 10_000.0),
            area_m2=_rect_area_m2(8_000.0, 5_000.0, 12_000.0, 10_000.0),
        ),
        Room(
            id="R3",
            raw_label="ΠΛΥΣΤΑΡΙΟ / Utility (GF)",
            normalized_type=RoomType.UTILITY,
            floor="GF",
            polygon_mm=_rect_poly(8_000.0, 0.0, 12_000.0, 3_000.0),
            area_m2=_rect_area_m2(8_000.0, 0.0, 12_000.0, 3_000.0),
        ),
        Room(
            id="R4",
            raw_label="ΒΕΡΑΝΤΑ / Veranda (GF)",
            normalized_type=RoomType.VERANDA,
            floor="GF",
            polygon_mm=_rect_poly(0.0, 0.0, 5_000.0, 3_000.0),
            area_m2=_rect_area_m2(0.0, 0.0, 5_000.0, 3_000.0),
            is_outdoor=True,
            ambient_temp_c=45,
        ),
        Room(
            id="R5",
            raw_label="ΔΙΑΔΡΟΜΟΣ / Hallway (GF)",
            normalized_type=RoomType.CORRIDOR,
            floor="GF",
            polygon_mm=_rect_poly(0.0, 3_000.0, 12_000.0, 5_000.0),
            area_m2=_rect_area_m2(0.0, 3_000.0, 12_000.0, 5_000.0),
        ),
        Room(
            id="R6",
            raw_label="WC / Guest WC (GF)",
            normalized_type=RoomType.WC,
            floor="GF",
            polygon_mm=_rect_poly(5_000.0, 0.0, 8_000.0, 3_000.0),
            area_m2=_rect_area_m2(5_000.0, 0.0, 8_000.0, 3_000.0),
            is_wet_room=True,
        ),
        # First Floor (1F): x = 15,000..27,000, y = 0..9,000 (108 m²)
        Room(
            id="R7",
            raw_label="ΚΥΡΙΟ ΥΠΝΟΔΩΜΑΤΙΟ / Master Bedroom (1F)",
            normalized_type=RoomType.MASTER_BEDROOM,
            floor="1F",
            polygon_mm=_rect_poly(15_000.0, 5_000.0, 19_500.0, 9_000.0),
            area_m2=_rect_area_m2(15_000.0, 5_000.0, 19_500.0, 9_000.0),
        ),
        Room(
            id="R8",
            raw_label="ΝΤΟΥΣ / Master En-Suite (1F)",
            normalized_type=RoomType.ENSUITE,
            floor="1F",
            polygon_mm=_rect_poly(19_500.0, 5_000.0, 22_000.0, 9_000.0),
            area_m2=_rect_area_m2(19_500.0, 5_000.0, 22_000.0, 9_000.0),
            is_wet_room=True,
            fixtures=[ensuite_shower],
        ),
        Room(
            id="R9",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 2 / Bedroom 2 (1F)",
            normalized_type=RoomType.BEDROOM,
            floor="1F",
            polygon_mm=_rect_poly(15_000.0, 0.0, 21_000.0, 3_000.0),
            area_m2=_rect_area_m2(15_000.0, 0.0, 21_000.0, 3_000.0),
        ),
        Room(
            id="R10",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 3 / Bedroom 3 (1F)",
            normalized_type=RoomType.BEDROOM,
            floor="1F",
            polygon_mm=_rect_poly(21_000.0, 0.0, 27_000.0, 3_000.0),
            area_m2=_rect_area_m2(21_000.0, 0.0, 27_000.0, 3_000.0),
        ),
        Room(
            id="R11",
            raw_label="ΜΠΑΝΙΟ / Family Bathroom (1F)",
            normalized_type=RoomType.BATHROOM,
            floor="1F",
            polygon_mm=_rect_poly(22_000.0, 5_000.0, 27_000.0, 9_000.0),
            area_m2=_rect_area_m2(22_000.0, 5_000.0, 27_000.0, 9_000.0),
            is_wet_room=True,
            fixtures=[family_tub],
        ),
        Room(
            id="R12",
            raw_label="ΔΙΑΔΡΟΜΟΣ / Upper Landing (1F)",
            normalized_type=RoomType.CORRIDOR,
            floor="1F",
            polygon_mm=_rect_poly(15_000.0, 3_000.0, 27_000.0, 5_000.0),
            area_m2=_rect_area_m2(15_000.0, 3_000.0, 27_000.0, 5_000.0),
        ),
    ]

    walls = [
        # GF perimeter
        WallSegment(
            id="GF-S",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=12_000.0, y_mm=0.0),
            is_exterior=True,
        ),
        WallSegment(
            id="GF-E",
            start=Point2D(x_mm=12_000.0, y_mm=0.0),
            end=Point2D(x_mm=12_000.0, y_mm=10_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="GF-N",
            start=Point2D(x_mm=12_000.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=10_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="GF-W",
            start=Point2D(x_mm=0.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            is_exterior=True,
        ),
        # 1F perimeter
        WallSegment(
            id="1F-S",
            start=Point2D(x_mm=15_000.0, y_mm=0.0),
            end=Point2D(x_mm=27_000.0, y_mm=0.0),
            is_exterior=True,
        ),
        WallSegment(
            id="1F-E",
            start=Point2D(x_mm=27_000.0, y_mm=0.0),
            end=Point2D(x_mm=27_000.0, y_mm=9_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="1F-N",
            start=Point2D(x_mm=27_000.0, y_mm=9_000.0),
            end=Point2D(x_mm=15_000.0, y_mm=9_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="1F-W",
            start=Point2D(x_mm=15_000.0, y_mm=9_000.0),
            end=Point2D(x_mm=15_000.0, y_mm=0.0),
            is_exterior=True,
        ),
    ]

    sub_boards = [
        SubBoardSpec(
            board_id="DB-GF",
            floor="GF",
            parent_board_id="MDB",
            location_mm=Point2D(x_mm=1_500.0, y_mm=4_000.0),
            submain_length_m=6.0,
            is_three_phase=True,
        ),
        SubBoardSpec(
            board_id="DB-1F",
            floor="1F",
            parent_board_id="MDB",
            location_mm=Point2D(x_mm=16_500.0, y_mm=4_000.0),
            submain_length_m=18.0,
            is_three_phase=True,
        ),
    ]

    return BuildingModel(
        project_name=project_name,
        building_type=BuildingType.INDEPENDENT_HOUSE,
        units="mm",
        total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 4),
        rooms=rooms,
        walls=walls,
        db_anchor=DistributionBoardAnchor(
            id="MDB",
            location_mm=Point2D(x_mm=500.0, y_mm=4_000.0),
        ),
        sub_boards=sub_boards,
        pv_capacity_kva=pv_capacity_kva,
        ev_charger_kw=ev_charger_kw,
    )


def build_cyprus_apartment_block_model(
    *,
    project_name: str = (
        "Cyprus Multi-Unit Apartment Block (GF Pilotis + Communal + Typical 1F Flat)"
    ),
    pv_capacity_kva: float = 10.0,
    ev_charger_kw: float = 0.0,
) -> BuildingModel:
    """Build 336 m² Cyprus apartment block (GF Pilotis/Core/Plant/Meter + 1F Core & 2-Bed Flat)."""
    flat_bath_tub = PlumbingFixture(
        id="AB-BATH-1",
        room_id="R13",
        fixture_type="bathtub",
        polygon_mm=_rect_poly(32_200.0, 200.0, 33_000.0, 1_900.0),
    )

    rooms = [
        # Ground Floor (GF): x = 0..16,000, y = 0..10,500 (168.0 m²)
        Room(
            id="R1",
            raw_label="ΠΥΛΩΤΗ / Covered Parking Pilotis",
            normalized_type=RoomType.PARKING_PILOTIS,
            floor="GF",
            polygon_mm=_rect_poly(0.0, 0.0, 9_500.0, 6_500.0),
            area_m2=_rect_area_m2(0.0, 0.0, 9_500.0, 6_500.0),  # 61.75 m²
            is_outdoor=True,
            ambient_temp_c=45,
        ),
        Room(
            id="R2",
            raw_label="ΕΙΣΟΔΟΣ ΚΤΙΡΙΟΥ / Common Entrance Lobby",
            normalized_type=RoomType.COMMON_LOBBY,
            floor="GF",
            polygon_mm=_rect_poly(9_500.0, 0.0, 16_000.0, 6_500.0),
            area_m2=_rect_area_m2(9_500.0, 0.0, 16_000.0, 6_500.0),  # 42.25 m²
        ),
        Room(
            id="R3",
            raw_label="ΚΛΙΜΑΚΟΣΤΑΣΙΟ / Communal Stairwell (GF)",
            normalized_type=RoomType.STAIRWELL,
            floor="GF",
            polygon_mm=_rect_poly(9_500.0, 6_500.0, 13_000.0, 10_500.0),
            area_m2=_rect_area_m2(9_500.0, 6_500.0, 13_000.0, 10_500.0),  # 14.00 m²
        ),
        Room(
            id="R4",
            raw_label="ΑΝΕΛΚΥΣΤΗΡΑΣ / Passenger Lift Shaft (GF)",
            normalized_type=RoomType.LIFT_SHAFT,
            floor="GF",
            polygon_mm=_rect_poly(13_000.0, 6_500.0, 16_000.0, 10_500.0),
            area_m2=_rect_area_m2(13_000.0, 6_500.0, 16_000.0, 10_500.0),  # 12.00 m²
        ),
        Room(
            id="R5",
            raw_label="ΧΩΡΟΣ ΜΕΤΡΗΤΩΝ ΑΗΚ / EAC Meter Room",
            normalized_type=RoomType.METER_ROOM,
            floor="GF",
            polygon_mm=_rect_poly(0.0, 6_500.0, 4_500.0, 10_500.0),
            area_m2=_rect_area_m2(0.0, 6_500.0, 4_500.0, 10_500.0),  # 18.00 m²
        ),
        Room(
            id="R6",
            raw_label="ΜΗΧΑΝΟΣΤΑΣΙΟ / Water Booster Plant Room",
            normalized_type=RoomType.PLANT_ROOM,
            floor="GF",
            polygon_mm=_rect_poly(4_500.0, 6_500.0, 9_500.0, 10_500.0),
            area_m2=_rect_area_m2(4_500.0, 6_500.0, 9_500.0, 10_500.0),  # 20.00 m²
        ),
        # First Floor (1F): x = 20,000..36,000, y = 0..10,500 (168.0 m²)
        Room(
            id="R7",
            raw_label="ΚΛΙΜΑΚΟΣΤΑΣΙΟ / Communal Stairwell (1F)",
            normalized_type=RoomType.STAIRWELL,
            floor="1F",
            polygon_mm=_rect_poly(29_500.0, 6_500.0, 33_000.0, 10_500.0),
            area_m2=_rect_area_m2(29_500.0, 6_500.0, 33_000.0, 10_500.0),  # 14.00 m²
        ),
        Room(
            id="R8",
            raw_label="ΑΝΕΛΚΥΣΤΗΡΑΣ / Passenger Lift Shaft (1F)",
            normalized_type=RoomType.LIFT_SHAFT,
            floor="1F",
            polygon_mm=_rect_poly(33_000.0, 6_500.0, 36_000.0, 10_500.0),
            area_m2=_rect_area_m2(33_000.0, 6_500.0, 36_000.0, 10_500.0),  # 12.00 m²
        ),
        Room(
            id="R9",
            raw_label="ΠΛΑΤΥΣΚΑΛΟ / Floor Lift Lobby (1F)",
            normalized_type=RoomType.COMMON_LOBBY,
            floor="1F",
            polygon_mm=_rect_poly(29_500.0, 3_500.0, 36_000.0, 6_500.0),
            area_m2=_rect_area_m2(29_500.0, 3_500.0, 36_000.0, 6_500.0),  # 19.50 m²
        ),
        Room(
            id="R10",
            raw_label="ΣΑΛΟΚΟΥΖΙΝΑ / Flat 101 Living & Kitchen",
            normalized_type=RoomType.KITCHEN_LIVING,
            floor="1F",
            polygon_mm=_rect_poly(20_000.0, 5_500.0, 29_500.0, 10_500.0),
            area_m2=_rect_area_m2(20_000.0, 5_500.0, 29_500.0, 10_500.0),  # 47.50 m²
        ),
        Room(
            id="R11",
            raw_label="ΚΥΡΙΟ ΥΠΝΟΔΩΜΑΤΙΟ / Flat 101 Master Bedroom",
            normalized_type=RoomType.MASTER_BEDROOM,
            floor="1F",
            polygon_mm=_rect_poly(20_000.0, 0.0, 25_000.0, 5_500.0),
            area_m2=_rect_area_m2(20_000.0, 0.0, 25_000.0, 5_500.0),  # 27.50 m²
        ),
        Room(
            id="R12",
            raw_label="ΥΠΝΟΔΩΜΑΤΙΟ 2 / Flat 101 Bedroom 2",
            normalized_type=RoomType.BEDROOM,
            floor="1F",
            polygon_mm=_rect_poly(25_000.0, 0.0, 29_500.0, 5_500.0),
            area_m2=_rect_area_m2(25_000.0, 0.0, 29_500.0, 5_500.0),  # 24.75 m²
        ),
        Room(
            id="R13",
            raw_label="ΜΠΑΝΙΟ / Flat 101 Bathroom",
            normalized_type=RoomType.BATHROOM,
            floor="1F",
            polygon_mm=_rect_poly(29_500.0, 0.0, 33_000.0, 3_500.0),
            area_m2=_rect_area_m2(29_500.0, 0.0, 33_000.0, 3_500.0),  # 12.25 m²
            is_wet_room=True,
            fixtures=[flat_bath_tub],
        ),
        Room(
            id="R14",
            raw_label="ΒΕΡΑΝΤΑ / Flat 101 Veranda",
            normalized_type=RoomType.VERANDA,
            floor="1F",
            polygon_mm=_rect_poly(33_000.0, 0.0, 36_000.0, 3_500.0),
            area_m2=_rect_area_m2(33_000.0, 0.0, 36_000.0, 3_500.0),  # 10.50 m²
            is_outdoor=True,
            ambient_temp_c=45,
        ),
    ]

    walls = [
        # GF perimeter
        WallSegment(
            id="AB-GF-S",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=16_000.0, y_mm=0.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-GF-E",
            start=Point2D(x_mm=16_000.0, y_mm=0.0),
            end=Point2D(x_mm=16_000.0, y_mm=10_500.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-GF-N",
            start=Point2D(x_mm=16_000.0, y_mm=10_500.0),
            end=Point2D(x_mm=0.0, y_mm=10_500.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-GF-W",
            start=Point2D(x_mm=0.0, y_mm=10_500.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            is_exterior=True,
        ),
        # 1F perimeter
        WallSegment(
            id="AB-1F-S",
            start=Point2D(x_mm=20_000.0, y_mm=0.0),
            end=Point2D(x_mm=36_000.0, y_mm=0.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-1F-E",
            start=Point2D(x_mm=36_000.0, y_mm=0.0),
            end=Point2D(x_mm=36_000.0, y_mm=10_500.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-1F-N",
            start=Point2D(x_mm=36_000.0, y_mm=10_500.0),
            end=Point2D(x_mm=20_000.0, y_mm=10_500.0),
            is_exterior=True,
        ),
        WallSegment(
            id="AB-1F-W",
            start=Point2D(x_mm=20_000.0, y_mm=10_500.0),
            end=Point2D(x_mm=20_000.0, y_mm=0.0),
            is_exterior=True,
        ),
    ]

    doors = [
        DoorOpening(
            id="AB-D1",
            room_id="R2",
            hinge=Point2D(x_mm=12_300.0, y_mm=0.0),
            width_mm=1_100.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="AB-D2",
            room_id="R3",
            hinge=Point2D(x_mm=10_800.0, y_mm=6_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="AB-D3",
            room_id="R5",
            hinge=Point2D(x_mm=1_800.0, y_mm=6_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="AB-D4",
            room_id="R6",
            hinge=Point2D(x_mm=6_500.0, y_mm=6_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="AB-D5",
            room_id="R10",
            hinge=Point2D(x_mm=29_500.0, y_mm=5_600.0),
            width_mm=950.0,
            angle_deg=90.0,
            swing_dir="ccw",
        ),
        DoorOpening(
            id="AB-D6",
            room_id="R11",
            hinge=Point2D(x_mm=23_500.0, y_mm=5_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        DoorOpening(
            id="AB-D7",
            room_id="R12",
            hinge=Point2D(x_mm=26_800.0, y_mm=5_500.0),
            width_mm=900.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
        DoorOpening(
            id="AB-D8",
            room_id="R13",
            hinge=Point2D(x_mm=30_800.0, y_mm=3_500.0),
            width_mm=800.0,
            angle_deg=0.0,
            swing_dir="cw",
        ),
    ]

    windows = [
        WindowOpening(
            id="AB-W1",
            room_id="R10",
            start=Point2D(x_mm=22_000.0, y_mm=10_500.0),
            end=Point2D(x_mm=27_000.0, y_mm=10_500.0),
        ),
        WindowOpening(
            id="AB-W2",
            room_id="R11",
            start=Point2D(x_mm=21_200.0, y_mm=0.0),
            end=Point2D(x_mm=23_800.0, y_mm=0.0),
        ),
        WindowOpening(
            id="AB-W3",
            room_id="R12",
            start=Point2D(x_mm=26_000.0, y_mm=0.0),
            end=Point2D(x_mm=28_400.0, y_mm=0.0),
        ),
    ]

    sub_boards = [
        SubBoardSpec(
            board_id="DB-COM",
            floor="GF",
            parent_board_id="MDB",
            location_mm=Point2D(x_mm=10_200.0, y_mm=3_000.0),
            submain_length_m=10.0,
            is_three_phase=True,
        ),
        SubBoardSpec(
            board_id="DB-1F",
            floor="1F",
            parent_board_id="MDB",
            location_mm=Point2D(x_mm=29_000.0, y_mm=6_000.0),
            submain_length_m=18.0,
            is_three_phase=True,
        ),
    ]

    return BuildingModel(
        project_name=project_name,
        building_type=BuildingType.APARTMENT_BLOCK,
        units="mm",
        total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 4),
        rooms=rooms,
        walls=walls,
        doors=doors,
        windows=windows,
        db_anchor=DistributionBoardAnchor(
            id="MDB",
            location_mm=Point2D(x_mm=2_000.0, y_mm=8_500.0),
        ),
        sub_boards=sub_boards,
        pv_capacity_kva=pv_capacity_kva,
        ev_charger_kw=ev_charger_kw,
    )


def generate_benchmark_dxf(
    template: BenchmarkTemplate,
    out_dxf: Path | None = None,
) -> BuildingModel:
    """Generate any named Cyprus benchmark DXF fixture and return its ground-truth model."""
    if template == BenchmarkTemplate.APARTMENT_3BED:
        if out_dxf is not None:
            return generate_cyprus_3bed_dxf(out_dxf=out_dxf)
        return build_cyprus_3bed_model()

    if template == BenchmarkTemplate.VILLA_PV_EV:
        model = build_cyprus_villa_pv_ev_model()
    elif template == BenchmarkTemplate.VILLA_2STOREY:
        model = build_cyprus_2storey_villa_model()
    elif template == BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS:
        model = build_cyprus_apartment_block_model()
    else:
        model = build_cyprus_commercial_office_model()

    if out_dxf is not None:
        out_dxf.parent.mkdir(parents=True, exist_ok=True)
        doc = render_building_to_dxf(model)
        doc.saveas(str(out_dxf))
        sha256 = hashlib.sha256(out_dxf.read_bytes()).hexdigest()
        model = model.model_copy(update={"source_file": str(out_dxf), "source_sha256": sha256})
    return model
