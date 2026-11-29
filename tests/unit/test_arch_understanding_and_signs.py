"""Comprehensive unit & integration tests for architectural sign recognition & spatial reasoning."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from ezdxf.filemanagement import new as new_dxf
from shapely.geometry import Polygon

from cyelec.ingest.arch_symbols import (
    classify_arch_block_or_element,
    detect_room_vector_signs,
)
from cyelec.ingest.arch_understanding import (
    enhance_rooms_with_arch_understanding,
    infer_building_context,
)
from cyelec.ingest.blueprint_cv import (
    _has_lift_diagonal_cross,
    _has_periodic_stair_treads,
)
from cyelec.ingest.dxf.geometry import _infer_building_type
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.dxf_sanitize import _repair_latin1_gbk_text
from cyelec.ingest.ifc_ingest import IfcSpaceRecord, build_model_from_ifc_records
from cyelec.ingest.room_classifier import (
    classify_room_label,
    clean_room_label,
    is_architectural_note_or_titleblock,
    is_non_habitable_void_label,
    repair_split_kerning,
)
from cyelec.models.building import (
    BuildingType,
    DoorOpening,
    Point2D,
    Room,
    RoomType,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag
from cyelec.standards_loader import load_standards


def _rect_segs(x0: float, y0: float, x1: float, y1: float) -> list[tuple[Point2D, Point2D]]:
    p00 = Point2D(x_mm=x0, y_mm=y0)
    p10 = Point2D(x_mm=x1, y_mm=y0)
    p11 = Point2D(x_mm=x1, y_mm=y1)
    p01 = Point2D(x_mm=x0, y_mm=y1)
    return [(p00, p10), (p10, p11), (p11, p01), (p01, p00)]


def _make_room(
    rid: str,
    lbl: str,
    rtype: RoomType,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    floor: str = "GF",
) -> tuple[Room, Polygon]:
    pts = [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y1),
        Point2D(x_mm=x0, y_mm=y1),
    ]
    poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
    std = load_standards()
    rt = std.room_templates.rooms[rtype]
    rm = Room(
        id=rid,
        raw_label=lbl,
        normalized_type=rtype,
        polygon_mm=pts,
        area_m2=round(poly.area / 1_000_000.0, 2),
        is_wet_room=rt.is_wet_room,
        is_outdoor=rt.is_outdoor,
        floor=floor,
    )
    return rm, poly


# ---------------------------------------------------------------------------
# 1. Pure geometric architectural sign detectors (arch_symbols.py)
# ---------------------------------------------------------------------------


def test_vector_sign_stair_treads_and_lift_shaft_x() -> None:
    stair_poly = Polygon([(0, 0), (2600, 0), (2600, 4000), (0, 4000)])
    treads = [
        (Point2D(x_mm=200, y_mm=400 + i * 280), Point2D(x_mm=1400, y_mm=400 + i * 280))
        for i in range(9)
    ]
    signs = detect_room_vector_signs(stair_poly, lines=treads)
    assert any(s.sign_type == "stair_treads" and s.room_vote == RoomType.STAIRWELL for s in signs)

    lift_poly = Polygon([(0, 0), (2000, 0), (2000, 2200), (0, 2200)])
    diags = [
        (Point2D(x_mm=120, y_mm=120), Point2D(x_mm=1880, y_mm=2080)),
        (Point2D(x_mm=120, y_mm=2080), Point2D(x_mm=1880, y_mm=120)),
    ]
    lift_signs = detect_room_vector_signs(lift_poly, lines=diags)
    assert any(
        s.sign_type == "lift_shaft_x" and s.room_vote == RoomType.LIFT_SHAFT for s in lift_signs
    )


def test_vector_sign_kitchen_hob_and_counter() -> None:
    kit_poly = Polygon([(0, 0), (3600, 0), (3600, 3200), (0, 3200)])
    # 4 burner circles clustered in a 600x550 mm cooktop + perimeter 600mm worktop counter
    burners = [
        (Point2D(x_mm=600, y_mm=2750), 85.0),
        (Point2D(x_mm=920, y_mm=2750), 95.0),
        (Point2D(x_mm=600, y_mm=3000), 75.0),
        (Point2D(x_mm=920, y_mm=3000), 105.0),
    ]
    counter_segs = _rect_segs(100, 2550, 3400, 3150)
    signs = detect_room_vector_signs(kit_poly, lines=counter_segs, circles=burners)
    types = {s.sign_type for s in signs}
    assert "kitchen_hob" in types
    assert "kitchen_counter" in types


def test_vector_sign_bed_pillows_and_wet_fixtures() -> None:
    bed_poly = Polygon([(0, 0), (4000, 0), (4000, 3800), (0, 3800)])
    # Queen bed 1600x2000 with two 600x400 pillows inside headboard end
    bed_segs = (
        _rect_segs(400, 1400, 2000, 3400)
        + _rect_segs(500, 2900, 1100, 3300)
        + _rect_segs(1300, 2900, 1900, 3300)
    )
    bed_signs = detect_room_vector_signs(bed_poly, lines=bed_segs)
    assert any(s.sign_type == "bed_pillows" and s.room_vote == RoomType.BEDROOM for s in bed_signs)

    bath_poly = Polygon([(0, 0), (2600, 0), (2600, 2400), (0, 2400)])
    # Bathtub outer 1700x750 + inner contour 1450x550 + shower tray 900x900 with crossing X
    tub_segs = (
        _rect_segs(100, 1550, 1800, 2300)
        + _rect_segs(220, 1650, 1670, 2200)
        + _rect_segs(1600, 100, 2500, 1000)
        + [
            (Point2D(x_mm=1620, y_mm=120), Point2D(x_mm=2480, y_mm=980)),
            (Point2D(x_mm=1620, y_mm=980), Point2D(x_mm=2480, y_mm=120)),
        ]
    )
    bath_signs = detect_room_vector_signs(bath_poly, lines=tub_segs)
    bath_types = {s.sign_type for s in bath_signs}
    assert "bathtub_symbol" in bath_types
    assert "shower_tray_x" in bath_types


def test_vector_sign_office_desk_grid_and_conference_table() -> None:
    off_poly = Polygon([(0, 0), (8000, 0), (8000, 6000), (0, 6000)])
    desk_segs: list[tuple[Point2D, Point2D]] = []
    for col in range(2):
        for row in range(2):
            x0 = 800 + col * 2400
            y0 = 800 + row * 1800
            desk_segs.extend(_rect_segs(x0, y0, x0 + 1400, y0 + 750))
    off_signs = detect_room_vector_signs(off_poly, lines=desk_segs)
    assert any(
        s.sign_type == "office_desk_array" and s.room_vote == RoomType.OPEN_OFFICE
        for s in off_signs
    )

    meet_poly = Polygon([(0, 0), (6000, 0), (6000, 4500), (0, 4500)])
    # 3000x1200 conference table + 6 chairs along top & bottom edges
    meet_segs = _rect_segs(1500, 1650, 4500, 2850)
    for cx in (1800, 2750, 3700):
        meet_segs.extend(_rect_segs(cx, 1050, cx + 500, 1550))
        meet_segs.extend(_rect_segs(cx, 2950, cx + 500, 3450))
    meet_signs = detect_room_vector_signs(meet_poly, lines=meet_segs)
    assert any(
        s.sign_type == "conference_table" and s.room_vote == RoomType.MEETING_ROOM
        for s in meet_signs
    )


# ---------------------------------------------------------------------------
# 2. International CAD block & BIM family classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected_room"),
    [
        ("Bed - Queen", RoomType.BEDROOM),
        ("DOUBLEBED", RoomType.BEDROOM),
        ("Bath Tub", RoomType.BATHROOM),
        ("bathtub-5ft6", RoomType.BATHROOM),
        ("M_Toilet Partition", RoomType.WC),
        ("M_Grab Bars", RoomType.WC),
        ("M_Elevator-Hydraulic", RoomType.LIFT_SHAFT),
        ("Elev Dr Ctr Open", RoomType.LIFT_SHAFT),
        ("gas", RoomType.KITCHEN),
        ("Schreibtisch_160", RoomType.OPEN_OFFICE),
        ("Chair - Desk", RoomType.OPEN_OFFICE),
        ("Treppe_OG", RoomType.STAIRWELL),
        ("Overhead-Sectional", RoomType.WAREHOUSE),
        ("Server Rack 42U", RoomType.SERVER_ROOM),
    ],
)
def test_classify_arch_block_or_element_international(name: str, expected_room: RoomType) -> None:
    sign = classify_arch_block_or_element(name, Point2D(x_mm=1000.0, y_mm=1000.0))
    assert sign is not None
    assert sign.room_vote == expected_room


# ---------------------------------------------------------------------------
# 3. Room classifier: de-kerning, voids, spec notes, CJK, GB18030 repair
# ---------------------------------------------------------------------------


def test_room_classifier_dekerning_voids_notes_cjk_and_invariants() -> None:
    std = load_standards().room_templates

    assert repair_split_kerning("Off ice Conf iguration").lower() == "office configuration"
    assert classify_room_label("Off ice 2", std).normalized_type == RoomType.OPEN_OFFICE
    assert classify_room_label("BEDROOM 4625X2800", std).normalized_type == RoomType.BEDROOM
    assert classify_room_label("LIVING + DINING", std).normalized_type == RoomType.LIVING_ROOM
    assert classify_room_label("BATH cum WC", std).normalized_type == RoomType.BATHROOM
    assert classify_room_label("UP", std).normalized_type == RoomType.STAIRWELL
    assert classify_room_label("DN", std).normalized_type == RoomType.STAIRWELL
    assert classify_room_label("CBCT", std).normalized_type == RoomType.OPEN_OFFICE
    assert classify_room_label("Elevater shaft 1", std).normalized_type == RoomType.LIFT_SHAFT

    # CJK room labels
    assert classify_room_label("电梯", std).normalized_type == RoomType.LIFT_SHAFT
    assert classify_room_label("机房", std).normalized_type == RoomType.PLANT_ROOM
    assert classify_room_label("卫生间", std).normalized_type == RoomType.WC
    assert classify_room_label("厨房", std).normalized_type == RoomType.KITCHEN

    # Non-habitable voids & construction spec notes
    for void_lbl in ("O.T.S.", "OPEN TO BELOW", "ROOF 2R02", "LUFTRAUM", "ΦΩΤΑΓΩΓΟΣ"):
        assert is_non_habitable_void_label(void_lbl), void_lbl
    for note_lbl in (
        "SUPERSTRUCTURE BRICKWORK IN CEMENT MORTAR 1:5",
        "ALL DISCREPANCIES TO BE REPORTED BACK TO OUR OFFICE",
        "ALL DIMENSIONS ARE IN MILLIMETRES",
        "D01",
    ):
        assert is_architectural_note_or_titleblock(note_lbl), note_lbl

    # Trailing (inferred) stripped cleanly for round-trip DXF fidelity
    assert clean_room_label("Kitchen / Living (inferred)") == "Kitchen / Living"
    assert (
        classify_room_label("Kitchen / Living (inferred)", std).normalized_type
        == RoomType.KITCHEN_LIVING
    )

    # Strict invariants preserved
    assert classify_room_label("Mystery Loft Annex", std).method == "unclassified_default"
    assert classify_room_label("Παιδικο", std).method == "unclassified_default"


def test_dxf_sanitize_repairs_gb18030_mojibake_without_hurting_european_utf8() -> None:
    mojibake_lift = "电梯".encode("gb18030").decode("latin-1")
    mojibake_plant = "机房".encode("gb18030").decode("latin-1")
    sample = f"1\n{mojibake_lift}\n1\n{mojibake_plant}\n1\nBüro Café Κουζίνα\n"
    fixed = _repair_latin1_gbk_text(sample)
    assert "电梯" in fixed
    assert "机房" in fixed
    assert "Büro Café Κουζίνα" in fixed


# ---------------------------------------------------------------------------
# 4. Context-aware spatial understanding & building type inference
# ---------------------------------------------------------------------------


def test_non_residential_context_never_guesses_bedroom() -> None:
    std = load_standards()
    r1, p1 = _make_room("R1", "Room 1", RoomType.STORAGE, 0, 0, 6000, 4500)
    r2, p2 = _make_room("R2", "Room 2", RoomType.STORAGE, 6000, 0, 10000, 4500)
    flags: list[ReviewFlag] = []
    ctx = enhance_rooms_with_arch_understanding(
        rooms=[r1, r2],
        room_polys={"R1": p1, "R2": p2},
        doors=[],
        windows=[],
        signs_by_room={},
        locked_room_ids=set(),
        std=std,
        flags=flags,
        source_hint="ie_restaurant_gf_b1",
    )
    assert ctx == "hospitality_food"
    assert all(r.normalized_type != RoomType.BEDROOM for r in (r1, r2))
    assert r1.normalized_type == RoomType.RETAIL_FLOOR


def test_topology_infers_corridor_ensuite_and_respects_locked_rooms() -> None:
    std = load_standards()
    bed1, p_b1 = _make_room("R1", "Master Bedroom", RoomType.MASTER_BEDROOM, 0, 4000, 4500, 8000)
    ens, p_ens = _make_room("R2", "Unnamed Room 2", RoomType.STORAGE, 0, 2000, 2200, 4000)
    hub, p_hub = _make_room("R3", "Unnamed Room 3", RoomType.STORAGE, 2200, 2000, 4500, 4000)
    bed2, p_b2 = _make_room("R4", "Bedroom 2", RoomType.BEDROOM, 4500, 2000, 8000, 6000)
    kit, p_kit = _make_room("R5", "Kitchen", RoomType.KITCHEN, 2200, 0, 6000, 2000)
    rooms = [bed1, ens, hub, bed2, kit]
    polys = {"R1": p_b1, "R2": p_ens, "R3": p_hub, "R4": p_b2, "R5": p_kit}
    doors = [
        DoorOpening(
            id="D1", room_id="R2", hinge=Point2D(x_mm=1000, y_mm=4000), width_mm=800, angle_deg=0.0
        ),
        DoorOpening(
            id="D2", room_id="R3", hinge=Point2D(x_mm=3200, y_mm=4000), width_mm=900, angle_deg=0.0
        ),
        DoorOpening(
            id="D3", room_id="R3", hinge=Point2D(x_mm=4500, y_mm=3000), width_mm=900, angle_deg=90.0
        ),
        DoorOpening(
            id="D4", room_id="R3", hinge=Point2D(x_mm=3200, y_mm=2000), width_mm=900, angle_deg=0.0
        ),
    ]
    windows = [
        WindowOpening(
            id="W1",
            room_id="R1",
            start=Point2D(x_mm=1300, y_mm=8000),
            end=Point2D(x_mm=2700, y_mm=8000),
        )
    ]
    flags: list[ReviewFlag] = []
    ctx = enhance_rooms_with_arch_understanding(
        rooms=rooms,
        room_polys=polys,
        doors=doors,
        windows=windows,
        signs_by_room={},
        locked_room_ids={"R1", "R4", "R5"},
        std=std,
        flags=flags,
        source_hint="villa_floorplan",
    )
    assert ctx == "residential"
    assert hub.normalized_type == RoomType.CORRIDOR
    assert ens.normalized_type == RoomType.ENSUITE
    assert ens.is_wet_room is True
    # Locked rooms untouched
    assert bed1.raw_label == "Master Bedroom"
    assert bed2.raw_label == "Bedroom 2"
    assert kit.raw_label == "Kitchen"
    assert any(f.code == "CORRIDOR_INFERRED_FROM_DOORS" for f in flags)


def test_infer_building_type_prefers_office_over_ancillary_plant_room() -> None:
    rooms = [
        _make_room(f"O{i}", f"Office {i}", RoomType.OPEN_OFFICE, 0, 0, 5000, 5000)[0]
        for i in range(10)
    ]
    rooms.append(_make_room("P1", "Plant Room", RoomType.PLANT_ROOM, 0, 0, 3000, 3000)[0])
    assert _infer_building_type(rooms) == BuildingType.OFFICE

    ws_rooms = [
        _make_room(f"W{i}", f"Wood Shop {i}", RoomType.WAREHOUSE, 0, 0, 8000, 6000)[0]
        for i in range(3)
    ]
    ws_rooms.append(_make_room("O1", "Office", RoomType.OPEN_OFFICE, 0, 0, 4000, 4000)[0])
    assert _infer_building_type(ws_rooms) == BuildingType.WORKSHOP


# ---------------------------------------------------------------------------
# 5. End-to-end DXF with INSERT line-only blocks, ATTRIB tag & double-wall slivers
# ---------------------------------------------------------------------------


def test_dxf_ingest_reads_line_only_insert_blocks_attrib_and_filters_wall_slivers(
    tmp_path: Path,
) -> None:
    dxf_path = tmp_path / "arch_blocks_unlabelled.dxf"
    doc = new_dxf("R2018")
    doc.header["$INSUNITS"] = 4
    for lay in ("A-WALL", "A-FURN", "A-SANITARY", "A-ANNO"):
        doc.layers.add(lay)

    # Line-only furniture & sanitary blocks (previously dropped when closed-poly only)
    b_bed = doc.blocks.new("Bed - Queen")
    b_bed.add_line((0, 0), (1600, 0))
    b_bed.add_line((1600, 0), (1600, 2000))
    b_bed.add_line((1600, 2000), (0, 2000))
    b_bed.add_line((0, 2000), (0, 0))

    b_tub = doc.blocks.new("Bath Tub")
    b_tub.add_line((0, 0), (1700, 0))
    b_tub.add_line((1700, 0), (1700, 750))
    b_tub.add_line((1700, 750), (0, 750))
    b_tub.add_line((0, 750), (0, 0))

    b_wc = doc.blocks.new("Toilet")
    b_wc.add_circle((200, 300), 180)

    b_roomtag = doc.blocks.new("RM_TAG")
    b_roomtag.add_attdef("ROOM_NAME", insert=(0, 0))

    msp = doc.modelspace()
    wall_attr = {"layer": "A-WALL"}
    # Room 1: Unlabelled bedroom with line-only Bed - Queen INSERT
    msp.add_lwpolyline(
        [(0, 0), (4000, 0), (4000, 3800), (0, 3800)], close=True, dxfattribs=wall_attr
    )
    msp.add_blockref("Bed - Queen", (800, 800), dxfattribs={"layer": "A-FURN"})

    # Room 2: Unlabelled bathroom with line-only Bath Tub & Toilet INSERTs
    msp.add_lwpolyline(
        [(4000, 0), (6500, 0), (6500, 3800), (4000, 3800)], close=True, dxfattribs=wall_attr
    )
    msp.add_blockref("Bath Tub", (4300, 2600), dxfattribs={"layer": "A-SANITARY"})
    msp.add_blockref("Toilet", (4500, 600), dxfattribs={"layer": "A-SANITARY"})

    # Room 3: Kitchen labelled ONLY via block ATTRIB (no MTEXT/TEXT!)
    msp.add_lwpolyline(
        [(6500, 0), (10200, 0), (10200, 3800), (6500, 3800)], close=True, dxfattribs=wall_attr
    )
    ref = msp.add_blockref("RM_TAG", (8200, 1900), dxfattribs={"layer": "A-ANNO"})
    ref.add_attrib("ROOM_NAME", "KITCHEN", insert=(8200, 1900))

    # Fake hollow wall-cavity sliver (220 mm thick x 10 m long -> 2.2 m2 area, must be rejected!)
    msp.add_lwpolyline(
        [(0, -220), (10200, -220), (10200, 0), (0, 0)], close=True, dxfattribs=wall_attr
    )

    doc.saveas(dxf_path)
    model, _flags = ingest_dxf(dxf_path)

    # Sliver excluded -> exactly 3 real architectural rooms
    assert len(model.rooms) == 3
    by_type = {r.normalized_type for r in model.rooms}
    assert RoomType.BEDROOM in by_type or RoomType.MASTER_BEDROOM in by_type
    assert RoomType.BATHROOM in by_type
    assert RoomType.KITCHEN in by_type
    bath = next(r for r in model.rooms if r.normalized_type == RoomType.BATHROOM)
    assert bath.is_wet_room is True


# ---------------------------------------------------------------------------
# 6. End-to-end IFC semantic enrichment & non-habitable void exclusion
# ---------------------------------------------------------------------------


def test_ifc_semantic_elements_classify_unlabelled_spaces_and_exclude_voids() -> None:
    def _sq(x0: float, y0: float, x1: float, y1: float) -> list[Point2D]:
        return [
            Point2D(x_mm=x0, y_mm=y0),
            Point2D(x_mm=x1, y_mm=y0),
            Point2D(x_mm=x1, y_mm=y1),
            Point2D(x_mm=x0, y_mm=y1),
        ]

    spaces = [
        IfcSpaceRecord(
            global_id="G1", name="Space 101", floor="GF", polygon_mm=_sq(0, 0, 2400, 2400)
        ),
        IfcSpaceRecord(
            global_id="G2", name="Space 102", floor="GF", polygon_mm=_sq(2400, 0, 5200, 2400)
        ),
        IfcSpaceRecord(
            global_id="G3", name="Space 103", floor="GF", polygon_mm=_sq(5200, 0, 11000, 5000)
        ),
        IfcSpaceRecord(
            global_id="G4", name="OPEN TO BELOW", floor="GF", polygon_mm=_sq(0, 5000, 4000, 8000)
        ),
    ]
    lift_sign = classify_arch_block_or_element(
        "M_Elevator-Hydraulic", Point2D(x_mm=1200.0, y_mm=1200.0)
    )
    wc_sign = classify_arch_block_or_element(
        "M_Toilet Partition", Point2D(x_mm=3600.0, y_mm=1200.0)
    )
    desk_sign = classify_arch_block_or_element("M_Desk_1600x800", Point2D(x_mm=7500.0, y_mm=2500.0))
    assert lift_sign is not None and wc_sign is not None and desk_sign is not None

    model, flags = build_model_from_ifc_records(
        spaces=spaces,
        element_signs=[("GF", lift_sign), ("GF", wc_sign), ("GF", desk_sign)],
        project_name="BIM Semantic Office",
    )
    # OPEN TO BELOW excluded -> 3 rooms
    assert len(model.rooms) == 3
    assert any(f.code == "IFC_NON_HABITABLE_SPACES_EXCLUDED" for f in flags)
    types = {r.normalized_type for r in model.rooms}
    assert types == {RoomType.LIFT_SHAFT, RoomType.WC, RoomType.OPEN_OFFICE}
    assert model.building_type == BuildingType.OFFICE


# ---------------------------------------------------------------------------
# 7. Raster blueprint CV sign detectors (lift X & periodic stair treads)
# ---------------------------------------------------------------------------


def test_raster_blueprint_cv_detects_lift_x_and_periodic_stair_treads() -> None:
    # 120x120 binary ink mask (0.0=background, 1.0=ink) with crossing X diagonals
    lift_img = np.zeros((120, 120), dtype=np.float32)
    for i in range(6, 114):
        lift_img[max(0, i - 1) : min(120, i + 2), max(0, i - 1) : min(120, i + 2)] = 1.0
        j = 119 - i
        lift_img[max(0, i - 1) : min(120, i + 2), max(0, j - 1) : min(120, j + 2)] = 1.0
    assert _has_lift_diagonal_cross(lift_img, area_m2=4.5) is True

    # Plain empty box must NOT trigger lift X
    blank = np.zeros((120, 120), dtype=np.float32)
    assert _has_lift_diagonal_cross(blank, area_m2=4.5) is False

    # 160x100 binary ink crop at 25 mm/px with 9 horizontal stair treads spaced 11 px (275 mm) apart
    stair_img = np.zeros((160, 100), dtype=np.float32)
    for k in range(9):
        y = 18 + k * 11
        stair_img[y : y + 2, 12:88] = 1.0
    assert _has_periodic_stair_treads(stair_img, mm_per_px=25.0) is True
    assert _has_periodic_stair_treads(blank, mm_per_px=25.0) is False


def test_infer_building_context_helper() -> None:
    r1, _ = _make_room("R1", "Surgery 1", RoomType.OPEN_OFFICE, 0, 0, 4000, 4000)
    assert (
        infer_building_context([r1], {"R1"}, {}, source_hint="uk_anglian_dental")
        == "clinical_medical"
    )
    r2, _ = _make_room("R2", "Classroom 1", RoomType.OPEN_OFFICE, 0, 0, 7000, 7000)
    assert infer_building_context([r2], {"R2"}, {}, source_hint="primary_school") == "educational"
    r3, _ = _make_room("R3", "Wood Shop", RoomType.WAREHOUSE, 0, 0, 9000, 7000)
    assert (
        infer_building_context([r3], {"R3"}, {}, source_hint="makerspace") == "industrial_workshop"
    )


def test_vector_sign_wc_and_dining_table() -> None:
    wc_poly = Polygon([(0, 0), (1600, 0), (1600, 1800), (0, 1800)])
    # Cistern 450x180 + circular bowl r=190 mm immediately adjacent
    wc_segs = _rect_segs(550, 1580, 1000, 1760)
    wc_circles = [(Point2D(x_mm=775, y_mm=1380), 190.0)]
    wc_signs = detect_room_vector_signs(wc_poly, lines=wc_segs, circles=wc_circles)
    assert any(s.sign_type == "wc_symbol" and s.room_vote == RoomType.WC for s in wc_signs)

    din_poly = Polygon([(0, 0), (4800, 0), (4800, 4000), (0, 4000)])
    # 1800x950 dining table + 4 chairs around perimeter
    din_segs = (
        _rect_segs(1500, 1500, 3300, 2450)
        + _rect_segs(1700, 980, 2150, 1430)
        + _rect_segs(2650, 980, 3100, 1430)
        + _rect_segs(1700, 2520, 2150, 2970)
        + _rect_segs(2650, 2520, 3100, 2970)
    )
    din_signs = detect_room_vector_signs(din_poly, lines=din_segs)
    assert any(
        s.sign_type == "dining_table" and s.room_vote == RoomType.LIVING_ROOM for s in din_signs
    )


def test_topology_and_sign_fusion_across_commercial_workshop_and_residential_floors() -> None:
    std = load_standards()

    # A. Open-plan Kitchen + Living sign fusion + veranda + basement utility + wet-stack WC
    kl, p_kl = _make_room("R1", "Unnamed Room 1", RoomType.STORAGE, 0, 2000, 8000, 6500)
    ver, p_ver = _make_room("R2", "Unnamed Room 2", RoomType.STORAGE, 0, 0, 6000, 1800)
    wc, p_wc = _make_room("R3", "Unnamed Room 3", RoomType.STORAGE, 8000, 4500, 9600, 6500)
    bed, p_bed = _make_room("R4", "Unnamed Room 4", RoomType.STORAGE, 8000, 2000, 12000, 4500)
    bsm, p_bsm = _make_room("R5", "Unnamed Room 5", RoomType.STORAGE, 0, 0, 3000, 3200, floor="B1")
    bsm_cor, p_bcor = _make_room(
        "R6", "Unnamed Room 6", RoomType.STORAGE, 3000, 0, 4600, 4800, floor="B1"
    )
    s_hob = classify_arch_block_or_element("gas", Point2D(x_mm=1500, y_mm=5000))
    s_sofa = classify_arch_block_or_element("sofa", Point2D(x_mm=6000, y_mm=4000))
    assert s_hob is not None and s_sofa is not None
    flags: list[ReviewFlag] = []
    enhance_rooms_with_arch_understanding(
        rooms=[kl, ver, wc, bed, bsm, bsm_cor],
        room_polys={"R1": p_kl, "R2": p_ver, "R3": p_wc, "R4": p_bed, "R5": p_bsm, "R6": p_bcor},
        doors=[],
        windows=[],
        signs_by_room={"R1": [s_hob, s_sofa]},
        locked_room_ids=set(),
        std=std,
        flags=flags,
        source_hint="residential_house",
    )
    assert kl.normalized_type == RoomType.KITCHEN_LIVING
    assert ver.normalized_type == RoomType.VERANDA
    assert wc.normalized_type == RoomType.WC
    assert bed.normalized_type in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM)
    assert bsm.normalized_type == RoomType.UTILITY

    # B. Industrial workshop: large bay -> WAREHOUSE, smaller ancillary -> OPEN_OFFICE
    bay, p_bay = _make_room("W1", "Unnamed Room 1", RoomType.STORAGE, 0, 0, 8000, 6000)
    anc, p_anc = _make_room("W2", "Unnamed Room 2", RoomType.STORAGE, 8000, 0, 11000, 3500)
    enhance_rooms_with_arch_understanding(
        rooms=[bay, anc],
        room_polys={"W1": p_bay, "W2": p_anc},
        doors=[],
        windows=[],
        signs_by_room={},
        locked_room_ids=set(),
        std=std,
        flags=[],
        source_hint="makerspace_workshop",
    )
    assert bay.normalized_type == RoomType.WAREHOUSE
    assert anc.normalized_type == RoomType.OPEN_OFFICE

    # C. Commercial office with interior core meeting room (3 neighbors, ext<=0.18) + corridor
    o1, po1 = _make_room("O1", "Unnamed 1", RoomType.STORAGE, 0, 7000, 14800, 11000)
    o2, po2 = _make_room("O2", "Unnamed 2", RoomType.STORAGE, 0, 0, 14800, 3500)
    core, pcore = _make_room("O4", "Unnamed 4", RoomType.STORAGE, 1000, 3500, 9000, 7000)
    cor, pcor = _make_room("O5", "Unnamed 5", RoomType.STORAGE, 9000, 3500, 10800, 7000)
    o6, po6 = _make_room("O6", "Unnamed 6", RoomType.STORAGE, 10800, 3500, 14800, 7000)
    enhance_rooms_with_arch_understanding(
        rooms=[o1, o2, core, cor, o6],
        room_polys={"O1": po1, "O2": po2, "O4": pcore, "O5": pcor, "O6": po6},
        doors=[],
        windows=[],
        signs_by_room={},
        locked_room_ids=set(),
        std=std,
        flags=[],
        source_hint="commercial_office_tower",
    )
    assert o1.normalized_type == RoomType.OPEN_OFFICE
    assert cor.normalized_type == RoomType.CORRIDOR
    assert core.normalized_type == RoomType.MEETING_ROOM


def test_extra_doc_texts_infers_educational_context_without_filename() -> None:
    """Drawing-wide institutional notes ('Classroom', 'Wildlife Lab') prevent fake bedrooms."""
    std = load_standards()
    r1, p1 = _make_room("S1", "Unnamed Room 1", RoomType.STORAGE, 0, 0, 7000, 6000)
    r2, p2 = _make_room("S2", "Unnamed Room 2", RoomType.STORAGE, 7000, 0, 12000, 6000)
    r3, p3 = _make_room("S3", "Unnamed Room 3", RoomType.STORAGE, 12000, 0, 14000, 3000)
    ctx = enhance_rooms_with_arch_understanding(
        rooms=[r1, r2, r3],
        room_polys={"S1": p1, "S2": p2, "S3": p3},
        doors=[],
        windows=[],
        signs_by_room={},
        locked_room_ids=set(),
        std=std,
        flags=[],
        source_hint="plan",
        extra_doc_texts=["Classroom", "Wildlife\nLab", "Toilets"],
    )
    assert ctx == "educational"
    assert all(
        r.normalized_type not in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM) for r in (r1, r2, r3)
    )


def test_safe_upload_stem_preserves_project_name_and_blocks_traversal() -> None:
    """API upload temp stems preserve architectural names while blocking path traversal."""
    from cyelec.api.workers import _safe_upload_stem

    assert _safe_upload_stem("dxf_primary_school.dxf") == "dxf_primary_school"
    assert _safe_upload_stem("C:\\Plans\\Dental Clinic (GF).pdf") == "Dental_Clinic_GF"
    assert _safe_upload_stem("../../etc/passwd.dxf") == "passwd"
    assert _safe_upload_stem("..hidden..name.dxf") == "plan"
    assert _safe_upload_stem(None) == "plan"
