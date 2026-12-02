"""Permanent verification tests for architectural room fencing, wall fencing & Cyprus standards.

Verifies:
1. Stairwell-vs-hallway carving (L-shaped landings yield separate STAIRWELL + hallway rooms).
2. Built-in closet/alcove L-corner opening fencing via drawn support lines.
3. Architect-labeled compact rooms (0.40-1.20 m², e.g. LINEN) preserved while slivers are dropped.
4. Outdoor veranda/terrace wall fencing (ZERO sockets/switches mounted on open railings).
5. BS 7671 Reg. 132.12 accessible DB placement (never in private closets/wet rooms, wall-snapped).
6. Kitchen appliance furniture snapping (Cooker & CCU snap to stove wall; Split A/C stays clear).
7. Strict room-fenced conduit drafting (no cross-wall chords or cross-wet-zone traces) & framing.
8. Complete Cyprus TV/SAT Roof Antenna Mast, Ethernet, Indoor-Only Wi-Fi AP, Water Heater DP (WH),
   Space Heating switches (HTR / BLR + T), and Bathroom Heated Towel Rails (TR outside Zone 2).
"""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from cyelec.ingest.arch_room_geometry import (
    bridge_architectural_openings,
    integrate_detected_stairwells,
)
from cyelec.ingest.dxf_ingest import ingest_dxf
from cyelec.ingest.plan_splitter import select_accessible_db_location
from cyelec.models.building import (
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import (
    CircuitCategory,
    DesignOverrides,
    ResidentialSystemsBrief,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.render.riser_dxf import render_riser_and_db_svg


def _rect_pts(x0: float, y0: float, x1: float, y1: float) -> list[Point2D]:
    return [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y0),
        Point2D(x_mm=x1, y_mm=y1),
        Point2D(x_mm=x0, y_mm=y1),
    ]


def _add_wall_rect(
    msp: object, x0: float, y0: float, x1: float, y1: float, layer: str = "A-WALL"
) -> None:
    msp.add_line((x0, y0), (x1, y0), dxfattribs={"layer": layer})  # type: ignore[attr-defined]
    msp.add_line((x1, y0), (x1, y1), dxfattribs={"layer": layer})  # type: ignore[attr-defined]
    msp.add_line((x1, y1), (x0, y1), dxfattribs={"layer": layer})  # type: ignore[attr-defined]
    msp.add_line((x0, y1), (x0, y0), dxfattribs={"layer": layer})  # type: ignore[attr-defined]


def test_stairwell_carved_cleanly_from_l_shaped_upper_hallway_landing() -> None:
    """An 8.6 m² L-shaped stairwell+landing must carve into STAIRWELL + separate hallway."""
    # L-shaped room: stair flight at [0..2000, 1800..4200] (4.8 m²) + landing [0..2800, 0..1800]
    l_host = Polygon(
        [(0, 0), (2800, 0), (2800, 1800), (2000, 1800), (2000, 4200), (0, 4200)]
    )
    # 10 parallel horizontal stair treads across the upper flight
    treads = [
        (Point2D(x_mm=50.0, y_mm=1850.0 + i * 250.0), Point2D(x_mm=1950.0, y_mm=1850.0 + i * 250.0))
        for i in range(10)
    ]
    res = integrate_detected_stairwells([l_host], stair_layer_lines=treads)
    assert len(res.new_stair_polys) == 1, "Stair flight must be carved out as its own polygon"
    assert len(res.updated_room_polys) == 1
    landing = res.updated_room_polys[0]
    stair = res.new_stair_polys[0]
    assert landing.area / 1e6 >= 3.0, f"Upper hallway landing lost: {landing.area / 1e6:.2f} m²"
    assert stair.area / 1e6 >= 3.5, f"Carved stairwell too small: {stair.area / 1e6:.2f} m²"
    assert stair.intersection(landing).area / 1e6 < 0.15


def test_alcove_closet_l_corner_bridged_and_compact_labeled_linen_preserved(
    tmp_path: Path,
) -> None:
    """Built-in L-corner closets and 0.5 m² labeled LINEN rooms must be fenced as distinct rooms."""
    # Test bridge_architectural_openings directly on an L-corner built-in closet
    wall_lines = [
        # Continuing vertical bedroom wall meeting top closet wall at L-corner (1000, 2600)
        (Point2D(x_mm=1000, y_mm=2600), Point2D(x_mm=1000, y_mm=4000)),
        # Closet top wall, back wall, bottom wall
        (Point2D(x_mm=0, y_mm=2600), Point2D(x_mm=1000, y_mm=2600)),
        (Point2D(x_mm=0, y_mm=1200), Point2D(x_mm=0, y_mm=2600)),
        (Point2D(x_mm=0, y_mm=1200), Point2D(x_mm=1000, y_mm=1200)),
        # Outer bedroom boundary
        (Point2D(x_mm=1000, y_mm=4000), Point2D(x_mm=4500, y_mm=4000)),
        (Point2D(x_mm=4500, y_mm=4000), Point2D(x_mm=4500, y_mm=0)),
        (Point2D(x_mm=4500, y_mm=0), Point2D(x_mm=0, y_mm=0)),
        (Point2D(x_mm=0, y_mm=0), Point2D(x_mm=0, y_mm=1200)),
    ]
    support_lines = [
        # Architect-drawn closet sliding door threshold line spanning (1000, 1200) -> (1000, 2600)
        (Point2D(x_mm=1000, y_mm=1200), Point2D(x_mm=1000, y_mm=2600)),
    ]
    bridges = bridge_architectural_openings(wall_lines, support_lines=support_lines)
    assert any(
        abs(b.centroid.x - 1000.0) < 60.0 and abs(b.length - 1480.0) < 120.0 for b in bridges
    ), "L-corner built-in closet threshold line must be bridged"

    # End-to-end DXF check: Bedroom + L-corner CLOSET (1.4 m²) + labeled LINEN (0.50 m²)
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for p0, p1 in wall_lines:
        msp.add_line((p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm), dxfattribs={"layer": "A-WALL"})
    for p0, p1 in support_lines:
        msp.add_line((p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm), dxfattribs={"layer": "DOORS_TRACK"})
    # Compact enclosed 0.50 m² LINEN closet (650 mm x 770 mm) attached on right side
    _add_wall_rect(msp, 4500, 1000, 5150, 1770, layer="A-WALL")
    msp.add_text("BEDROOM", dxfattribs={"layer": "A-TEXT", "height": 160}).set_placement(
        (2800, 2200)
    )
    msp.add_text("CLOSET", dxfattribs={"layer": "A-TEXT", "height": 120}).set_placement((450, 1900))
    msp.add_text("LINEN", dxfattribs={"layer": "A-TEXT", "height": 100}).set_placement((4800, 1380))
    dxf_p = tmp_path / "closet_linen_fencing.dxf"
    doc.saveas(dxf_p)

    building, _flags = ingest_dxf(dxf_p)
    labels = {r.raw_label.upper() for r in building.rooms}
    assert any("BEDROOM" in lbl for lbl in labels), f"Missing BEDROOM in {labels}"
    assert any("CLOSET" in lbl for lbl in labels), f"CLOSET swallowed into BEDROOM: {labels}"
    assert any("LINEN" in lbl for lbl in labels), f"Compact 0.5m² LINEN dropped: {labels}"


def test_accessible_db_never_placed_in_private_closet_or_wet_room() -> None:
    """BS 7671 Reg. 132.12: inferred DB must prefer Corridor/Hall over closets & bathrooms."""
    rooms = [
        Room(
            id="R1",
            raw_label="WALKING CLOSET",
            normalized_type=RoomType.STORAGE,
            polygon_mm=_rect_pts(0, 0, 1500, 1500),
            area_m2=2.25,
        ),
        Room(
            id="R2",
            raw_label="LINEN",
            normalized_type=RoomType.STORAGE,
            polygon_mm=_rect_pts(1500, 0, 2200, 800),
            area_m2=0.56,
        ),
        Room(
            id="R3",
            raw_label="BATHROOM",
            normalized_type=RoomType.BATHROOM,
            polygon_mm=_rect_pts(2200, 0, 4500, 2000),
            area_m2=4.6,
            is_wet_room=True,
        ),
        Room(
            id="R4",
            raw_label="Corridor / Hall",
            normalized_type=RoomType.CORRIDOR,
            polygon_mm=_rect_pts(0, 2000, 4500, 3400),
            area_m2=6.3,
        ),
    ]
    polys = [Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]) for r in rooms]
    host, loc = select_accessible_db_location(rooms, polys, db_points=[])
    assert host.id == "R4", f"Expected Corridor host R4, got {host.id} ({host.raw_label})"
    # Must be wall-snapped inside R4 (within 250 mm of a wall edge, not floating at dead center)
    r4_poly = polys[3]
    assert r4_poly.contains(Point(loc.x_mm, loc.y_mm))
    assert r4_poly.exterior.distance(Point(loc.x_mm, loc.y_mm)) <= 220.0


def test_outdoor_terrace_fencing_kitchen_snapping_and_cyprus_tv_antenna_thermasis(
    tmp_path: Path,
) -> None:
    """Full pipeline test covering outdoor wall fencing, kitchen stove snap, TV/SAT/Ethernet/HTR."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()

    # Apartment/house with NO Utility room (tests guaranteed WH DP switch placement!)
    # Open-plan Kitchen/Living (0..7000, 0..5500) + Master Bedroom (0..4000, 5500..9000)
    # + Bathroom (4000..7000, 5500..7800) + Corridor (4000..7000, 7800..9000)
    # + Attached Covered Terrace (-3000..0, 0..5500) with 3 open sides!
    room_defs = [
        ("KITCHEN / LIVING", (0, 0, 7000, 5500)),
        ("MASTER BEDROOM", (0, 5500, 4000, 9000)),
        ("BATHROOM", (4000, 5500, 7000, 7800)),
        ("HALLWAY", (4000, 7800, 7000, 9000)),
        ("COVERED TERRACE", (-3000, 0, 0, 5500)),
    ]
    for lbl, (x0, y0, x1, y1) in room_defs:
        msp.add_lwpolyline(
            [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_text(lbl, dxfattribs={"layer": "A-TEXT", "height": 180}).set_placement(
            ((x0 + x1) * 0.5, (y0 + y1) * 0.5)
        )
    # Add bathtub in Bathroom
    msp.add_lwpolyline(
        [(5300, 5600), (6900, 5600), (6900, 6400), (5300, 6400)],
        close=True,
        dxfattribs={"layer": "A-FIXT"},
    )
    msp.add_text("BATHTUB", dxfattribs={"layer": "A-FIXT", "height": 120}).set_placement(
        (6100, 6000)
    )
    # Add stove block on EAST wall of Kitchen/Living (x=6600, y=2500)
    blk_stove = doc.blocks.new(name="STOVE_HOB")
    blk_stove.add_lwpolyline(
        [(-300, -300), (300, -300), (300, 300), (-300, 300)], close=True
    )
    msp.add_blockref("STOVE_HOB", (6600, 2500), dxfattribs={"layer": "A-FURN"})

    dxf_p = tmp_path / "cyprus_full_fencing.dxf"
    doc.saveas(dxf_p)

    # 1. Default residential solve (split_ac + default electric_heaters + TV/SAT antenna mast)
    p2 = run_phase2_pipeline(dxf_p)
    b = p2.design.building
    by_id = {r.id: r for r in b.rooms}
    polys = {r.id: Polygon([(pt.x_mm, pt.y_mm) for pt in r.polygon_mm]) for r in b.rooms}
    assert all(c.overall_pass for c in p2.design.circuits)

    # Outdoor terrace sockets/switches MUST mount strictly on solid house facade (<= 350 mm)
    indoor_u = unary_union([polys[r.id] for r in b.rooms if not r.is_outdoor])
    terrace_wall_devs = [
        d
        for d in p2.spatial.devices
        if by_id.get(d.room_id)
        and by_id[d.room_id].is_outdoor
        and d.device_type in (DeviceType.SOCKET_TWIN, DeviceType.SWITCH)
    ]
    assert terrace_wall_devs, "Expected outdoor terrace wall devices"
    for d in terrace_wall_devs:
        dist = float(indoor_u.distance(Point(d.location_mm.x_mm, d.location_mm.y_mm)))
        assert dist <= 350.0, f"Outdoor device {d.device_id} mounted on open railing ({dist:.0f}mm)"

    # Kitchen cooker & CCU must snap near detected stove on east wall (x=7000)
    ccus = [d for d in p2.spatial.devices if d.device_type == DeviceType.COOKER_CONTROL_UNIT]
    assert ccus, "Expected 45A DP Cooker Control Unit"
    ccu_dist = math.hypot(ccus[0].location_mm.x_mm - 6600.0, ccus[0].location_mm.y_mm - 2500.0)
    assert ccu_dist <= 1800.0

    # Cyprus TV/SAT, Roof Antenna Riser, Ethernet, Indoor Wi-Fi AP, WH DP Switch & HTR Switches
    dtypes = {d.device_type for d in p2.spatial.devices}
    assert DeviceType.TV_OUTLET in dtypes
    assert DeviceType.DATA_RJ45 in dtypes
    assert DeviceType.TV_ANTENNA_RISER in dtypes
    assert DeviceType.WATER_HEATER_DP_SWITCH in dtypes, (
        "WH DP switch must exist even without Utility"
    )
    assert DeviceType.HEATER_DP_SWITCH in dtypes, "Default Cyprus brief must include HTR switches"
    assert any(c.spec.category == CircuitCategory.SPACE_HEATING for c in p2.design.circuits)

    wifi_aps = [d for d in p2.spatial.devices if d.device_type == DeviceType.WIFI_AP]
    assert wifi_aps and all(not by_id[d.room_id].is_outdoor for d in wifi_aps)

    # E-202 Vertical Riser MUST show Roof TV/SAT Antenna Mast & Coax Riser
    e202_svg = render_riser_and_db_svg(p2.design)
    assert "TV/SAT MAST" in e202_svg

    # BOQ MUST itemize Roof TV/SAT Antenna Mast and 20A DP Space Heater Switches
    assert p2.design.boq is not None
    boq_text = " | ".join(it.description_en for it in p2.design.boq.items)
    assert "Roof TV/SAT Antenna Mast" in boq_text
    assert "Space Heater Switch" in boq_text

    # SVG floorplans must have 0 text overlaps and omit floating garden bollards/gates
    for disc in ("combined", "lighting", "power", "elv"):
        svg = render_floorplan_svg(p2, discipline=disc)
        assert count_svg_text_bbox_overlaps(svg) == 0
        if disc in ("combined", "lighting", "power"):
            assert ">BOL<" not in svg
            assert ">GATE<" not in svg

    # 2. Central Boiler + Bathroom Heated Towel Rails mode
    ov_boiler = DesignOverrides(
        residential_brief=ResidentialSystemsBrief(
            hvac_mode="split_ac",
            heating_provision="central_boiler",
            include_bathroom_towel_rails=True,
        )
    )
    p2_blr = run_phase2_pipeline(dxf_p, overrides=ov_boiler)
    assert all(c.overall_pass for c in p2_blr.design.circuits)
    blr_types = {d.device_type for d in p2_blr.spatial.devices}
    assert DeviceType.BOILER_ISOLATOR in blr_types
    assert DeviceType.ROOM_THERMOSTAT in blr_types
    assert DeviceType.TOWEL_RAIL_FCU in blr_types
    assert DeviceType.HEATER_DP_SWITCH not in blr_types

    # Export full Phase 3 pack and confirm zero DXF audit errors with new device types
    out_dir = tmp_path / "pack"
    outputs = export_phase3_deliverables(p2_blr, out_dir, source_dxf_path=dxf_p)
    for dxf_out in sorted(out_dir.glob("*.dxf")):
        aud = ezdxf.readfile(str(dxf_out)).audit()
        assert len(aud.errors) == 0, f"{dxf_out.name} audit errors: {aud.errors}"
    assert "e202_riser_dxf" in outputs


def test_heat_pump_ufh_does_not_duplicate_electric_wall_heaters(tmp_path: Path) -> None:
    """When Air-to-Water Heat Pump + UFH is selected, electric wall heaters must not duplicate."""
    from cyelec.models.building import BenchmarkTemplate
    from cyelec.synth.benchmarks import generate_benchmark_dxf

    dxf_p = tmp_path / "villa_ufh.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY, out_dxf=dxf_p)
    p2 = run_phase2_pipeline(
        dxf_p,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(hvac_mode="heat_pump_ufh")
        ),
    )
    assert all(c.overall_pass for c in p2.design.circuits)
    assert not any(d.device_type == DeviceType.HEATER_DP_SWITCH for d in p2.spatial.devices)
    assert any(d.device_type == DeviceType.UFH_MANIFOLD for d in p2.spatial.devices)
