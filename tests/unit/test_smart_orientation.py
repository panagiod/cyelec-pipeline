"""Unit tests for smart inward wall orientation and manual rotation overrides."""

from __future__ import annotations

import math
from pathlib import Path

from shapely.geometry import Point, Polygon

from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import CustomDeviceSpec, DesignOverrides
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.dxf_layout.routes import _dxf_device_block_layer_rot
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.saas.revisions import carry_forward_overrides
from cyelec.spatial.placing.decollision import compute_smart_wall_angle_deg
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


def _make_rect_room(room_id: str, *, cw: bool = False) -> Room:
    pts = [
        Point2D(x_mm=0.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=0.0),
        Point2D(x_mm=4000.0, y_mm=3000.0),
        Point2D(x_mm=0.0, y_mm=3000.0),
    ]
    if cw:
        pts = list(reversed(pts))
    return Room(
        id=room_id,
        raw_label="Living Room",
        normalized_type=RoomType.LIVING_ROOM,
        floor="GF",
        polygon_mm=pts,
        area_m2=12.0,
    )


def test_smart_wall_angle_faces_inward_for_both_ccw_and_cw_rooms() -> None:
    """Left normal (-sin θ, cos θ) must point into the room regardless of polygon winding."""
    for cw in (False, True):
        room = _make_rect_room("R1", cw=cw)
        bldg = BuildingModel(
            project_name="Smart Orient Test",
            building_type=BuildingType.STUDIO,
            total_floor_area_m2=12.0,
            rooms=[room],
            db_anchor=DistributionBoardAnchor(location_mm=Point2D(x_mm=100.0, y_mm=100.0)),
        )
        # Bottom (y=0) -> 0°, Right (x=4000) -> 90°, Top (y=3000) -> 180°, Left (x=0) -> 270°
        assert compute_smart_wall_angle_deg(bldg, room, 2000.0, 50.0) == 0.0
        assert compute_smart_wall_angle_deg(bldg, room, 3950.0, 1500.0) == 90.0
        assert compute_smart_wall_angle_deg(bldg, room, 2000.0, 2950.0) == 180.0
        assert compute_smart_wall_angle_deg(bldg, room, 50.0, 1500.0) == 270.0

        # Exterior point strictly outside right facade faces outward (+X -> 270°)
        ext_ang = compute_smart_wall_angle_deg(bldg, None, 4600.0, 1500.0)
        assert ext_ang == 270.0


def test_all_auto_placed_wall_symbols_face_inward_on_apartment_3bed(tmp_path: Path) -> None:
    dxf_path = tmp_path / "apt3.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    res = run_phase2_pipeline(dxf_path)
    rpolys = {
        r.id: Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm])
        for r in res.design.building.rooms
    }
    wall_types = {
        "socket_twin",
        "switch",
        "dimmer_switch",
        "mirror_light",
        "wall_sconce",
        "fan_isolator_3p",
    }
    checked = 0
    outward: list[tuple[str, str, float]] = []
    for dev in res.spatial.devices:
        if dev.device_type.value not in wall_types:
            continue
        pt = Point(dev.location_mm.x_mm, dev.location_mm.y_mm)
        poly = rpolys.get(dev.room_id)
        # Sec 701 switches/fan isolators outside a wet room face into their containing room
        if poly is None or not poly.covers(pt):
            poly = next((cp for cp in rpolys.values() if cp.covers(pt)), poly)
        if poly is None or not poly.covers(pt):
            continue
        checked += 1
        rad = math.radians(dev.wall_angle_deg)
        nx, ny = -math.sin(rad), math.cos(rad)
        probe = Point(dev.location_mm.x_mm + nx * 60.0, dev.location_mm.y_mm + ny * 60.0)
        if not poly.covers(probe):
            outward.append((dev.device_id, dev.device_type.value, dev.wall_angle_deg))

    assert checked >= 35
    assert outward == [], f"Outward-facing wall symbols detected: {outward}"


def test_pipeline_custom_moved_and_manual_rotation_overrides_and_svg_dxf(tmp_path: Path) -> None:
    dxf_path = tmp_path / "apt3_rot.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED, out_dxf=dxf_path)
    base = run_phase2_pipeline(dxf_path)
    r0 = base.design.building.rooms[0]
    xs = [p.x_mm for p in r0.polygon_mm]
    ys = [p.y_mm for p in r0.polygon_mm]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)

    sock = next(d for d in base.spatial.devices if d.device_type.value == "socket_twin")
    ac = next(d for d in base.spatial.devices if d.device_type.value == "split_ac")

    overrides = DesignOverrides(
        custom_devices=[
            # Auto-oriented custom socket near right wall -> expects 90° (faces left into room)
            CustomDeviceSpec(
                device_id="CUST_AUTO_R",
                room_id=r0.id,
                device_type="socket_twin",
                x_mm=maxx - 20.0,
                y_mm=(miny + maxy) / 2.0,
            ),
            # Manually locked custom socket at 135°
            CustomDeviceSpec(
                device_id="CUST_LOCK_135",
                room_id=r0.id,
                device_type="socket_twin",
                x_mm=(minx + maxx) / 2.0,
                y_mm=miny + 20.0,
                wall_angle_deg=135.0,
            ),
        ],
        # Move existing socket to top wall without manual rotation -> smart auto-reorients to 180°
        moved_devices_mm={
            sock.device_id: Point2D(x_mm=(minx + maxx) / 2.0, y_mm=maxy - 20.0),
        },
        # Manually rotate a badge symbol (AC) -> rotates in both SVG & DXF
        device_rotation_overrides_deg={
            ac.device_id: 270.0,
        },
    )
    res = run_phase2_pipeline(dxf_path, overrides=overrides)
    by_id = {d.device_id: d for d in res.spatial.devices}

    assert by_id["CUST_AUTO_R"].wall_angle_deg == 90.0
    assert by_id["CUST_AUTO_R"].rotation_is_manual is False

    assert by_id["CUST_LOCK_135"].wall_angle_deg == 135.0
    assert by_id["CUST_LOCK_135"].rotation_is_manual is True

    assert by_id[sock.device_id].wall_angle_deg == 180.0
    assert by_id[sock.device_id].rotation_is_manual is False

    assert by_id[ac.device_id].wall_angle_deg == 270.0
    assert by_id[ac.device_id].rotation_is_manual is True

    _, _, dxf_rot = _dxf_device_block_layer_rot(by_id[ac.device_id])
    assert dxf_rot == 270.0

    svg = render_floorplan_svg(res, discipline="combined")
    assert 'data-device-id="CUST_AUTO_R"' in svg
    assert 'data-wall-angle="90.0"' in svg
    assert 'data-wall-angle="135.0"' in svg
    assert 'data-rot-manual="1"' in svg
    assert any(f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in res.design.review_flags)

    # Revision carry-forward preserves device_rotation_overrides_deg & switch_group_overrides
    prev = DesignOverrides(
        device_rotation_overrides_deg={"D1": 90.0, "D2": 180.0},
        switch_group_overrides={"SW1": "b"},
    )
    nxt = DesignOverrides(device_rotation_overrides_deg={"D2": 270.0})
    merged = carry_forward_overrides(prev, nxt)
    assert merged is not None
    assert merged.device_rotation_overrides_deg == {"D1": 90.0, "D2": 270.0}
    assert merged.switch_group_overrides == {"SW1": "b"}
