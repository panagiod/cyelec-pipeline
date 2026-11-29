"""Comprehensive unit & integration tests for architectural room geometry & stair reasoning."""

from __future__ import annotations

from pathlib import Path

from ezdxf.filemanagement import new as new_dxf
from shapely.geometry import Polygon

from cyelec.ingest.arch_room_geometry import (
    _strip_detached_viewport_box,
    bridge_architectural_openings,
    detect_pdf_titleblock_clip_box,
    filter_non_room_polygons,
    integrate_detected_stairwells,
    strip_sheet_frame_and_titleblock_lines,
)
from cyelec.ingest.dxf.layers import _is_stair_layer
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.plan_splitter import split_side_by_side_plans
from cyelec.models.building import Point2D, Room, RoomType
from cyelec.standards_loader import load_standards


def _rect_segs(x0: float, y0: float, x1: float, y1: float) -> list[tuple[Point2D, Point2D]]:
    p00 = Point2D(x_mm=x0, y_mm=y0)
    p10 = Point2D(x_mm=x1, y_mm=y0)
    p11 = Point2D(x_mm=x1, y_mm=y1)
    p01 = Point2D(x_mm=x0, y_mm=y1)
    return [(p00, p10), (p10, p11), (p11, p01), (p01, p00)]


def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> Polygon:
    return Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def _make_room(
    rid: str,
    label: str,
    rtype: RoomType,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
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
    room = Room(
        id=rid,
        raw_label=label,
        normalized_type=rtype,
        polygon_mm=pts,
        area_m2=round(poly.area / 1_000_000.0, 2),
        ceiling_height_mm=2900.0,
        is_wet_room=rt.is_wet_room,
        is_outdoor=rt.is_outdoor,
        floor="GF",
    )
    return room, poly


def test_stair_layer_classification_multilingual() -> None:
    """Explicit stair layers in EN/EL/DE/FR/ES/IT/TR are recognized."""
    for layer in ("Stairs", "5.STAIRS", "A-STAIR", "ΣΚΑΛΑ", "ΚΛΙΜΑΚΟΣΤΑΣΙΟ", "TREPPEN", "ESCALIER"):
        assert _is_stair_layer(layer) is True
    for layer in ("A-WALL", "A-DOOR", "A-FURN", "0", "Text"):
        assert _is_stair_layer(layer) is False


def test_strip_nested_sheet_borders_and_detached_viewport_frame() -> None:
    """Nested CAD sheet borders, bottom titleblocks & detached viewport boxes are stripped."""
    # Real 10 m x 8 m double-walled apartment inside x=5000..15000, y=5000..13000
    apt_outer = _rect_segs(5000.0, 5000.0, 15000.0, 13000.0)
    apt_inner = _rect_segs(5200.0, 5200.0, 14800.0, 12800.0)
    # Interior dividing wall
    apt_part = [
        (Point2D(x_mm=10000.0, y_mm=5200.0), Point2D(x_mm=10000.0, y_mm=12800.0)),
        (Point2D(x_mm=10150.0, y_mm=5200.0), Point2D(x_mm=10150.0, y_mm=12800.0)),
        (Point2D(x_mm=5200.0, y_mm=9000.0), Point2D(x_mm=10000.0, y_mm=9000.0)),
        (Point2D(x_mm=5200.0, y_mm=9150.0), Point2D(x_mm=10000.0, y_mm=9150.0)),
    ]
    # Innermost 3rd viewport frame (shares top edge y=13000, 1.1 m empty air on L/R/B!)
    viewport_3 = [
        (Point2D(x_mm=3900.0, y_mm=13000.0), Point2D(x_mm=16100.0, y_mm=13000.0)),
        (Point2D(x_mm=3900.0, y_mm=3800.0), Point2D(x_mm=16100.0, y_mm=3800.0)),
        (Point2D(x_mm=3900.0, y_mm=3800.0), Point2D(x_mm=3900.0, y_mm=13000.0)),
        (Point2D(x_mm=16100.0, y_mm=3800.0), Point2D(x_mm=16100.0, y_mm=13000.0)),
    ]
    # Two outer concentric CAD sheet frames + bottom titleblock dividers
    frame_2 = _rect_segs(1500.0, 1800.0, 18500.0, 14500.0)
    frame_1 = _rect_segs(500.0, 200.0, 19500.0, 15500.0)
    tb_grid = [
        (Point2D(x_mm=500.0, y_mm=1000.0), Point2D(x_mm=19500.0, y_mm=1000.0)),
        (Point2D(x_mm=14000.0, y_mm=200.0), Point2D(x_mm=14000.0, y_mm=1800.0)),
    ]

    all_lines = apt_outer + apt_inner + apt_part + viewport_3 + frame_2 + frame_1 + tb_grid
    cleaned = strip_sheet_frame_and_titleblock_lines(all_lines)
    xs = [c for a, b in cleaned for c in (a.x_mm, b.x_mm)]
    ys = [c for a, b in cleaned for c in (a.y_mm, b.y_mm)]
    # Outer frames, titleblock, and detached viewport margins must all be gone!
    assert min(xs) >= 4900.0
    assert max(xs) <= 15100.0
    assert min(ys) >= 4900.0
    assert max(ys) <= 13100.0

    # Pure real building with NO outer sheet borders must stay 100% intact
    pure_apt = apt_outer + apt_inner + apt_part
    assert len(strip_sheet_frame_and_titleblock_lines(pure_apt)) == len(pure_apt)
    assert len(_strip_detached_viewport_box(pure_apt)) == len(pure_apt)


def test_detect_pdf_titleblock_clip_box_right_column() -> None:
    """Right-hand CAD titleblock column separated by full-height vertical rule is clipped."""
    # Plan sits in x=2000..15000, y=1000..22000; titleblock column sits in x=18000..26000
    segs: list[tuple[Point2D, Point2D, float]] = [
        (a, b, 0.5) for a, b in _rect_segs(2000.0, 1000.0, 15000.0, 22000.0)
    ]
    for y in range(2500, 22000, 1000):
        segs.append(
            (Point2D(x_mm=2000.0, y_mm=float(y)), Point2D(x_mm=15000.0, y_mm=float(y)), 0.3)
        )
    for x in range(3500, 15000, 1500):
        segs.append(
            (Point2D(x_mm=float(x), y_mm=1000.0), Point2D(x_mm=float(x), y_mm=22000.0), 0.3)
        )
    # Titleblock vertical separator & rows on right
    segs.append((Point2D(x_mm=18000.0, y_mm=500.0), Point2D(x_mm=18000.0, y_mm=22500.0), 0.5))
    segs.append((Point2D(x_mm=26000.0, y_mm=500.0), Point2D(x_mm=26000.0, y_mm=22500.0), 0.5))
    for y in range(2000, 22000, 2000):
        segs.append(
            (Point2D(x_mm=18000.0, y_mm=float(y)), Point2D(x_mm=26000.0, y_mm=float(y)), 0.2)
        )

    labels = [
        ("LIVING ROOM", Point2D(x_mm=6000.0, y_mm=8000.0), True),
        ("BEDROOM", Point2D(x_mm=6000.0, y_mm=14000.0), True),
        ("KITCHEN", Point2D(x_mm=13000.0, y_mm=10000.0), True),
        ("DRAWING NO", Point2D(x_mm=21000.0, y_mm=4000.0), False),
        ("CLIENT", Point2D(x_mm=21000.0, y_mm=8000.0), False),
        ("SCALE", Point2D(x_mm=21000.0, y_mm=12000.0), False),
    ]
    clip = detect_pdf_titleblock_clip_box(segs, labels)
    assert clip is not None
    _cx0, _cy0, cx1, _cy1 = clip
    assert 14800.0 <= cx1 <= 18000.0


def test_bridge_architectural_openings_colinear_and_t_jamb_and_obstacle() -> None:
    """Bridges colinear & perpendicular T-jamb doorways (<=1400 mm), skips blocked spans."""
    walls = [
        # Colinear doorway gap: x=2000 -> x=3000 (1000 mm gap) at y=0
        (Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=2000.0, y_mm=0.0)),
        (Point2D(x_mm=3000.0, y_mm=0.0), Point2D(x_mm=6000.0, y_mm=0.0)),
        # Perpendicular T-jamb gap: horiz ends at x=4700, vert at x=6000 (1300 mm)
        (Point2D(x_mm=0.0, y_mm=4000.0), Point2D(x_mm=4700.0, y_mm=4000.0)),
        (Point2D(x_mm=6000.0, y_mm=0.0), Point2D(x_mm=6000.0, y_mm=6000.0)),
        # Left closing wall
        (Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=0.0, y_mm=6000.0)),
        # Blocked colinear pair at y=6000 separated by a crossing partition at x=2400
        (Point2D(x_mm=0.0, y_mm=6000.0), Point2D(x_mm=2000.0, y_mm=6000.0)),
        (Point2D(x_mm=2800.0, y_mm=6000.0), Point2D(x_mm=6000.0, y_mm=6000.0)),
        (Point2D(x_mm=2400.0, y_mm=4500.0), Point2D(x_mm=2400.0, y_mm=7500.0)),
    ]
    bridges = bridge_architectural_openings(walls)
    # Colinear bridge at y=0 (~1080 mm incl. 2x40 mm overlap) & T-jamb at y=4000 (~1380 mm)
    has_colinear = any(
        abs(b.coords[0][1]) < 20.0 and abs(b.coords[-1][1]) < 20.0 and 1000.0 <= b.length <= 1120.0
        for b in bridges
    )
    has_t_jamb = any(
        abs(b.coords[0][1] - 4000.0) < 20.0
        and abs(b.coords[-1][1] - 4000.0) < 20.0
        and 1300.0 <= b.length <= 1420.0
        for b in bridges
    )
    # Blocked pair at y=6000 must NOT jump across the x=2400 crossing partition!
    has_blocked = any(
        abs(b.coords[0][1] - 6000.0) < 20.0
        and min(b.coords[0][0], b.coords[-1][0]) < 2300.0
        and max(b.coords[0][0], b.coords[-1][0]) > 2500.0
        for b in bridges
    )
    assert has_colinear is True
    assert has_t_jamb is True
    assert has_blocked is False


def test_filter_non_room_polygons_prunes_wrappers_yards_ots_keeps_rooms_and_lift() -> None:
    """Rejects outer shells, hollow rings, C-yards, and O.T.S. X-voids; keeps rooms & lifts."""
    r1 = _rect_poly(2000, 2000, 6000, 6000)  # 16 m² bedroom
    r2 = _rect_poly(6000, 2000, 10000, 6000)  # 16 m² living
    r3 = _rect_poly(2000, 6000, 6000, 9000)  # 12 m² kitchen
    # Narrow interior corridor (1.2 m x 6.0 m) MUST be kept!
    corridor = _rect_poly(6000, 6000, 7200, 12000)
    # Compact square interior lift shaft (2.0 m x 2.0 m = 4.0 m², aspect 1.0) with X MUST be kept!
    lift = _rect_poly(7200, 6000, 9200, 8000)
    # Elongated exterior O.T.S. lightwell (1.0 m x 5.0 m = 5.0 m², aspect 5.0) with X MUST drop!
    ots_void = _rect_poly(10000, 2000, 11000, 7000)
    # Hollow annular exterior plot yard wrapping around the house MUST drop!
    hollow_yard = _rect_poly(0, 0, 13000, 14000).difference(_rect_poly(1800, 1800, 11200, 12200))
    # C-shaped exterior compound yard wrapping around left/bottom/right MUST drop!
    c_yard = _rect_poly(0, 0, 13000, 13000).difference(_rect_poly(1500, 1500, 11500, 13000))
    # Solid outer shell enclosing all rooms MUST drop!
    outer_shell = _rect_poly(1000, 1000, 12000, 13000)

    x_lines = [
        # Lift shaft X
        (Point2D(x_mm=7200.0, y_mm=6000.0), Point2D(x_mm=9200.0, y_mm=8000.0)),
        (Point2D(x_mm=7200.0, y_mm=8000.0), Point2D(x_mm=9200.0, y_mm=6000.0)),
        # Elongated O.T.S. lightwell X
        (Point2D(x_mm=10000.0, y_mm=2000.0), Point2D(x_mm=11000.0, y_mm=7000.0)),
        (Point2D(x_mm=10000.0, y_mm=7000.0), Point2D(x_mm=11000.0, y_mm=2000.0)),
    ]

    kept = filter_non_room_polygons(
        [r1, r2, r3, corridor, lift, ots_void, hollow_yard, c_yard, outer_shell],
        all_lines=x_lines,
    )
    kept_areas = sorted(round(p.area / 1e6, 1) for p in kept)
    # Only r1(16), r2(16), r3(12), corridor(7.2), lift(4.0) should remain!
    assert kept_areas == [4.0, 7.2, 12.0, 16.0, 16.0]


def test_integrate_detected_stairwells_lock_carve_replace_and_open_landing() -> None:
    """Locks compact stair rooms, carves stairs out of blobs, and adds open-landing stairs."""
    # 1. Compact stair room (2.4 x 4.0 m = 9.6 m²) with parallel treads -> locked
    compact_stair = _rect_poly(0, 0, 2400, 4000)
    # 2. Large open lobby (8.0 x 6.0 m = 48 m²) containing a stair flight -> carved cleanly
    big_lobby = _rect_poly(2400, 0, 10400, 6000)
    # 3. Open-landing staircase sitting 1.2 m above the lobby -> synthesized as new stair poly!
    stair_lines: list[tuple[Point2D, Point2D]] = []
    # Treads inside compact_stair (10 treads @ 280 mm pitch, 1.8 m wide)
    for k in range(10):
        y = 500.0 + k * 280.0
        stair_lines.append((Point2D(x_mm=300.0, y_mm=y), Point2D(x_mm=2100.0, y_mm=y)))
    # Treads inside big_lobby (10 treads @ 280 mm pitch, 2.0 m wide at x=8000..10000)
    for k in range(10):
        y = 1000.0 + k * 280.0
        stair_lines.append((Point2D(x_mm=8000.0, y_mm=y), Point2D(x_mm=10000.0, y_mm=y)))
    # Open unwalled staircase 1.2 m north of big_lobby (y=7200..9720)
    for k in range(10):
        y = 7200.0 + k * 280.0
        stair_lines.append((Point2D(x_mm=4000.0, y_mm=y), Point2D(x_mm=6000.0, y_mm=y)))

    res = integrate_detected_stairwells(
        [compact_stair, big_lobby],
        stair_layer_lines=stair_lines,
    )
    assert 0 in res.locked_room_indices
    # Lobby carved smaller + 2 new stair polygons (one carved from lobby, one open-landing)
    assert res.updated_room_polys[1].area < big_lobby.area - 3_000_000.0
    assert len(res.new_stair_polys) == 2


def test_plan_splitter_prunes_orphan_detail_and_merges_attached_stair_core() -> None:
    """Prunes tiny detached CAD detail boxes and re-attaches circulation-only stair cores."""
    # Major GF floorplan (x=0..10m, y=0..10m, 4 rooms)
    gf_rooms = [
        _make_room("R1", "LIVING ROOM", RoomType.LIVING_ROOM, 0, 0, 5000, 5000),
        _make_room("R2", "KITCHEN", RoomType.KITCHEN, 5000, 0, 10000, 5000),
        _make_room("R3", "BEDROOM", RoomType.BEDROOM, 0, 5000, 5000, 10000),
        _make_room("R4", "BATHROOM", RoomType.BATHROOM, 5000, 5000, 8000, 8000),
    ]
    # Attached stairwell core sitting 2.8 m south of GF sharing the same X range -> MUST stay GF!
    attached_stair = _make_room("R5", "Stairwell", RoomType.STAIRWELL, 2000, -5800, 6000, -2800)
    # Floating tiny untitled orphan detail box 15 m to the right (3 m²) -> MUST be pruned!
    orphan_box = _make_room("R6", "Room 6 (Unlabelled)", RoomType.STORAGE, 25000, 0, 26500, 2000)

    all_pairs = gf_rooms + [attached_stair, orphan_box]
    res = split_side_by_side_plans(
        rooms=[r for r, _ in all_pairs],
        room_poly_pairs=[(r.id, p) for r, p in all_pairs],
        text_labels=[],
        db_points=[],
    )
    kept_ids = {r.id for r in res.rooms}
    assert "R6" in res.excluded_room_ids
    assert "R6" not in kept_ids
    assert "R5" in kept_ids
    assert res.did_split_floors is False
    assert all(r.floor == "GF" for r in res.rooms)


def test_dxf_ingest_strips_borders_bridges_doorways_and_detects_stairs(tmp_path: Path) -> None:
    """End-to-end DXF: nested borders + un-arced doors + Stairs layer + floating orphan box."""
    doc = new_dxf("R2018")
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()

    # Outer concentric sheet frames + bottom titleblock on Walls layer
    for x0, y0, x1, y1 in ((-3000, -4000, 14000, 11000), (-2000, -2500, 13000, 10000)):
        for a, b in _rect_segs(x0, y0, x1, y1):
            msp.add_line((a.x_mm, a.y_mm), (b.x_mm, b.y_mm), dxfattribs={"layer": "A-WALL"})
    msp.add_line((-3000, -3200), (14000, -3200), dxfattribs={"layer": "A-WALL"})

    # Real 10 m x 8 m floorplan with un-arced 1.0 m interior doorways & dedicated stairwell
    # Outer perimeter (closed)
    for a, b in _rect_segs(0, 0, 10000, 8000):
        msp.add_line((a.x_mm, a.y_mm), (b.x_mm, b.y_mm), dxfattribs={"layer": "A-WALL"})
    # Interior vertical wall at x=5000 with 1000 mm un-arced doorway gap (y=3000..4000)
    msp.add_line((5000, 0), (5000, 3000), dxfattribs={"layer": "A-WALL"})
    msp.add_line((5000, 4000), (5000, 8000), dxfattribs={"layer": "A-WALL"})
    # Interior horizontal wall at y=4000 across left half (x=0..3800, 1200 mm T-jamb doorway!)
    msp.add_line((0, 4000), (3800, 4000), dxfattribs={"layer": "A-WALL"})
    # Interior horizontal wall at y=4000 across right half (x=5000..8800, 1200 mm T-jamb doorway!)
    msp.add_line((5000, 4000), (8800, 4000), dxfattribs={"layer": "A-WALL"})

    # Stair treads on explicit Stairs layer inside bottom-right room (x=5000..10000, y=0..4000)
    for k in range(10):
        x = 6000.0 + k * 280.0
        msp.add_line((x, 800.0), (x, 3200.0), dxfattribs={"layer": "Stairs"})

    # Room labels
    msp.add_text("LIVING ROOM", dxfattribs={"insert": (2500, 2000), "layer": "A-TEXT"})
    msp.add_text("BEDROOM", dxfattribs={"insert": (2500, 6000), "layer": "A-TEXT"})
    msp.add_text("KITCHEN", dxfattribs={"insert": (7500, 6000), "layer": "A-TEXT"})

    # Detached tiny orphan detail box floating 12 m away (2 m x 2 m = 4 m²)
    for a, b in _rect_segs(22000, 0, 24000, 2000):
        msp.add_line((a.x_mm, a.y_mm), (b.x_mm, b.y_mm), dxfattribs={"layer": "A-WALL"})

    dxf_path = tmp_path / "test_geom_reasoning.dxf"
    doc.saveas(str(dxf_path))

    bldg, _flags = ingest_dxf(dxf_path)
    rtypes = {r.normalized_type for r in bldg.rooms}
    assert len(bldg.rooms) == 4
    assert 70.0 <= bldg.total_floor_area_m2 <= 82.0
    assert RoomType.STAIRWELL in rtypes
    assert RoomType.LIVING_ROOM in rtypes
    assert RoomType.BEDROOM in rtypes
    assert RoomType.KITCHEN in rtypes
