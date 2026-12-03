"""Tests for Issue #5: spatial placement realism, switch logic & zero overlaps."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import ezdxf
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from cyelec.ingest.plan_splitter import select_accessible_db_location
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    FurnitureItem,
    Point2D,
    Room,
    RoomType,
    WallSegment,
    WindowOpening,
)
from cyelec.models.electrical import DesignOverrides, ResidentialSystemsBrief
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.floorplan.symbols import SvgDiscipline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.render.layout_dxf import export_electrical_layout_dxf


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[Point2D]:
    return [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y1),
        Point2D(x_mm=x0, y_mm=y1),
    ]


def _poly(pts: list[Point2D]) -> Polygon:
    return Polygon([(p.x_mm, p.y_mm) for p in pts])


def test_db_never_placed_in_bedroom_or_wet_room_or_closet() -> None:
    """select_accessible_db_location must skip master bedroom, closet & bathroom for lobby/hall."""
    rooms = [
        Room(
            id="R1",
            raw_label="Master Bedroom",
            normalized_type=RoomType.MASTER_BEDROOM,
            area_m2=28.0,
            polygon_mm=_rect(0, 0, 7000, 4000),
        ),
        Room(
            id="R2",
            raw_label="Walk-in Wardrobe Closet",
            normalized_type=RoomType.STORAGE,
            area_m2=4.5,
            polygon_mm=_rect(7000, 0, 9000, 2250),
        ),
        Room(
            id="R3",
            raw_label="Bathroom",
            normalized_type=RoomType.BATHROOM,
            area_m2=9.0,
            is_wet_room=True,
            polygon_mm=_rect(7000, 2250, 10000, 5250),
        ),
        Room(
            id="R4",
            raw_label="Entrance Lobby",
            normalized_type=RoomType.COMMON_LOBBY,
            area_m2=6.0,
            polygon_mm=_rect(0, 4000, 3000, 6000),
        ),
    ]
    polys = [_poly(r.polygon_mm) for r in rooms]
    host, pt = select_accessible_db_location(rooms, polys, [])
    assert host.id == "R4"
    assert host.normalized_type == RoomType.COMMON_LOBBY
    assert _poly(host.polygon_mm).buffer(10.0).contains(Point(pt.x_mm, pt.y_mm))

    # Even if ONLY a huge bedroom + a modest kitchen exist, DB must NEVER go in the bedroom
    bed_and_kitchen = [
        rooms[0],
        Room(
            id="R5",
            raw_label="Kitchen",
            normalized_type=RoomType.KITCHEN,
            area_m2=10.0,
            polygon_mm=_rect(0, 4000, 4000, 6500),
        ),
    ]
    host2, _pt2 = select_accessible_db_location(
        bed_and_kitchen, [_poly(r.polygon_mm) for r in bed_and_kitchen], []
    )
    assert host2.id == "R5"


def test_concave_l_shaped_plan_keeps_eac_meter_and_earth_pit_outside() -> None:
    """EAC-MC and TT Earth Pit must lie strictly outside concave L-shaped building footprints."""
    # Concave L-shape with DB tucked inside inner corner at (4850, 4850)
    r_west = Room(
        id="R1",
        raw_label="Living Room",
        normalized_type=RoomType.LIVING_ROOM,
        area_m2=40.0,
        polygon_mm=_rect(0, 0, 5000, 8000),
    )
    r_south = Room(
        id="R2",
        raw_label="Kitchen",
        normalized_type=RoomType.KITCHEN,
        area_m2=25.0,
        polygon_mm=_rect(5000, 0, 10000, 5000),
    )
    r_corr = Room(
        id="R3",
        raw_label="Corridor",
        normalized_type=RoomType.CORRIDOR,
        area_m2=8.0,
        polygon_mm=_rect(3000, 3000, 5000, 7000),
    )
    model = BuildingModel(
        project_name="Concave L-Shape Villa",
        building_type=BuildingType.INDEPENDENT_HOUSE,
        total_floor_area_m2=73.0,
        rooms=[r_west, r_south, r_corr],
        walls=[
            WallSegment(
                id="W1",
                start=Point2D(x_mm=0, y_mm=0),
                end=Point2D(x_mm=10000, y_mm=0),
                is_exterior=True,
            ),
            WallSegment(
                id="W2",
                start=Point2D(x_mm=10000, y_mm=0),
                end=Point2D(x_mm=10000, y_mm=5000),
                is_exterior=True,
            ),
            WallSegment(
                id="W3",
                start=Point2D(x_mm=10000, y_mm=5000),
                end=Point2D(x_mm=5000, y_mm=5000),
                is_exterior=True,
            ),
            WallSegment(
                id="W4",
                start=Point2D(x_mm=5000, y_mm=5000),
                end=Point2D(x_mm=5000, y_mm=8000),
                is_exterior=True,
            ),
            WallSegment(
                id="W5",
                start=Point2D(x_mm=5000, y_mm=8000),
                end=Point2D(x_mm=0, y_mm=8000),
                is_exterior=True,
            ),
            WallSegment(
                id="W6",
                start=Point2D(x_mm=0, y_mm=8000),
                end=Point2D(x_mm=0, y_mm=0),
                is_exterior=True,
            ),
        ],
        doors=[
            DoorOpening(
                id="D1",
                room_id="R3",
                hinge=Point2D(x_mm=4900, y_mm=4500),
                width_mm=900,
                angle_deg=90.0,
            ),
        ],
        windows=[],
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=4850, y_mm=4850)),
    )
    p2 = run_phase2_pipeline(model)
    footprint = unary_union([_poly(r.polygon_mm) for r in model.rooms])

    mtr = next(d for d in p2.spatial.devices if d.device_type == DeviceType.EAC_METER_CABINET)
    ep = next(d for d in p2.spatial.devices if d.device_type == DeviceType.EARTH_PIT)

    mtr_pt = Point(mtr.location_mm.x_mm, mtr.location_mm.y_mm)
    ep_pt = Point(ep.location_mm.x_mm, ep.location_mm.y_mm)
    assert not footprint.contains(mtr_pt)
    assert footprint.distance(mtr_pt) >= 110.0
    assert not footprint.contains(ep_pt)
    assert footprint.distance(ep_pt) >= 200.0


def test_kitchen_sfcu_avoids_glazing_and_switch_gang_way_svg_dxf_parity(
    tmp_path: Path,
) -> None:
    """Verify kitchen SFCU avoids glazing, 3G2W/1G-INT/1G-DIM parity on SVG+DXF, and 0 overlaps."""
    r_kl = Room(
        id="R1",
        raw_label="Kitchen Living",
        normalized_type=RoomType.KITCHEN_LIVING,
        area_m2=42.0,
        polygon_mm=_rect(0, 0, 7000, 6000),
        furniture=[
            FurnitureItem(
                id="F1",
                room_id="R1",
                furniture_type="dining_table",
                centroid_mm=Point2D(x_mm=2200, y_mm=3000),
                polygon_mm=_rect(1600, 2400, 2800, 3600),
            )
        ],
    )
    r_corr = Room(
        id="R2",
        raw_label="Corridor",
        normalized_type=RoomType.CORRIDOR,
        area_m2=10.5,
        polygon_mm=_rect(0, 6000, 7000, 7500),
    )
    r_lounge = Room(
        id="R3",
        raw_label="TV Lounge",
        normalized_type=RoomType.LIVING_ROOM,
        area_m2=15.0,
        polygon_mm=_rect(7000, 0, 10000, 5000),
    )
    south_patio_window = WindowOpening(
        id="WIN1",
        room_id="R1",
        start=Point2D(x_mm=400, y_mm=0),
        end=Point2D(x_mm=6600, y_mm=0),
    )
    model = BuildingModel(
        project_name="Cyprus Switch & Spatial Realism Test",
        building_type=BuildingType.INDEPENDENT_HOUSE,
        total_floor_area_m2=67.5,
        rooms=[r_kl, r_corr, r_lounge],
        walls=[
            WallSegment(
                id="W1",
                start=Point2D(x_mm=0, y_mm=0),
                end=Point2D(x_mm=10000, y_mm=0),
                is_exterior=True,
            ),
            WallSegment(
                id="W2",
                start=Point2D(x_mm=10000, y_mm=0),
                end=Point2D(x_mm=10000, y_mm=5000),
                is_exterior=True,
            ),
            WallSegment(
                id="W3",
                start=Point2D(x_mm=0, y_mm=7500),
                end=Point2D(x_mm=7000, y_mm=7500),
                is_exterior=True,
            ),
            WallSegment(
                id="W4",
                start=Point2D(x_mm=0, y_mm=0),
                end=Point2D(x_mm=0, y_mm=7500),
                is_exterior=True,
            ),
            WallSegment(
                id="W5",
                start=Point2D(x_mm=0, y_mm=6000),
                end=Point2D(x_mm=7000, y_mm=6000),
                is_exterior=False,
            ),
            WallSegment(
                id="W6",
                start=Point2D(x_mm=7000, y_mm=0),
                end=Point2D(x_mm=7000, y_mm=6000),
                is_exterior=False,
            ),
        ],
        doors=[
            DoorOpening(
                id="D1",
                room_id="R1",
                hinge=Point2D(x_mm=1000, y_mm=6000),
                width_mm=900,
                angle_deg=0.0,
            ),
            DoorOpening(
                id="D2",
                room_id="R1",
                hinge=Point2D(x_mm=7000, y_mm=2000),
                width_mm=900,
                angle_deg=90.0,
            ),
            DoorOpening(
                id="D3",
                room_id="R2",
                hinge=Point2D(x_mm=1000, y_mm=6000),
                width_mm=900,
                angle_deg=0.0,
            ),
            DoorOpening(
                id="D4",
                room_id="R2",
                hinge=Point2D(x_mm=3500, y_mm=6000),
                width_mm=900,
                angle_deg=0.0,
            ),
            DoorOpening(
                id="D5",
                room_id="R2",
                hinge=Point2D(x_mm=5800, y_mm=6000),
                width_mm=900,
                angle_deg=0.0,
            ),
            DoorOpening(
                id="D6",
                room_id="R3",
                hinge=Point2D(x_mm=7000, y_mm=2000),
                width_mm=900,
                angle_deg=90.0,
            ),
        ],
        windows=[south_patio_window],
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=6500, y_mm=6800)),
    )
    overrides = DesignOverrides(
        residential_brief=ResidentialSystemsBrief(include_decorative_wall_sconces=True),
    )
    p2 = run_phase2_pipeline(model, overrides=overrides)

    # 1. Kitchen SFCUs must NOT sit on the south patio glazing line (y = 0)
    win_line = LineString([(400, 0), (6600, 0)])
    fcus = [d for d in p2.spatial.devices if d.device_type == DeviceType.KITCHEN_FCU]
    assert len(fcus) == 3
    for fcu in fcus:
        assert win_line.distance(Point(fcu.location_mm.x_mm, fcu.location_mm.y_mm)) > 250.0

    # 2. Switch gang/way & group a/b/c correctness
    switches = [
        d
        for d in p2.spatial.devices
        if d.device_type in (DeviceType.SWITCH, DeviceType.DIMMER_SWITCH)
    ]
    r1_sw_types = {d.switch_type for d in switches if d.room_id == "R1"}
    r1_sw_groups = {d.switch_group for d in switches if d.room_id == "R1"}
    assert "3G2W" in r1_sw_types
    assert "1G2W" in r1_sw_types
    assert "a,b,c" in r1_sw_groups

    r1_lum_groups = {
        d.switch_group
        for d in p2.spatial.devices
        if d.room_id == "R1"
        and d.device_type
        in (DeviceType.LUMINAIRE, DeviceType.PENDANT_LIGHT, DeviceType.WALL_SCONCE)
    }
    assert {"a", "b", "c"}.issubset(r1_lum_groups)

    r2_sw_types = {d.switch_type for d in switches if d.room_id == "R2"}
    assert "1G-INT" in r2_sw_types
    assert "1G2W" in r2_sw_types

    r3_sw_types = {d.switch_type for d in switches if d.room_id == "R3"}
    assert "1G-DIM" in r3_sw_types

    # 3. SVG E-101 lighting sheet contains switch tags & 0 text/badge overlaps across all sheets
    svg_e101 = render_floorplan_svg(p2, discipline="lighting")
    assert "3G2W(a,b,c)" in svg_e101
    assert "1G-INT(a)" in svg_e101
    assert "1G-DIM(a)" in svg_e101
    assert "PD(b)" in svg_e101
    assert "WS(c)" in svg_e101

    for disc in ("combined", "lighting", "power", "elv"):
        svg = render_floorplan_svg(p2, discipline=cast(SvgDiscipline, disc))
        assert count_svg_text_bbox_overlaps(svg) == 0, f"Overlap found on {disc} sheet"

    # 4. DXF E-101 lighting export has matching tags & IEC switch blocks
    dxf_out = tmp_path / "E101_lighting.dxf"
    export_electrical_layout_dxf(p2, dxf_out, discipline="lighting")
    doc = ezdxf.readfile(str(dxf_out))
    msp = doc.modelspace()
    dxf_texts = [e.dxf.text for e in msp.query("TEXT")]
    dxf_blocks = {e.dxf.name for e in msp.query("INSERT")}
    assert any("3G2W(a,b,c)" in t for t in dxf_texts)
    assert any("1G-INT(a)" in t for t in dxf_texts)
    assert any("1G-DIM(a)" in t for t in dxf_texts)
    assert "CYELEC_SWITCH_INT" in dxf_blocks
    assert "CYELEC_SWITCH_2G2W" in dxf_blocks
