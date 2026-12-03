"""Regression tests for dedicated per-floor plans & cross-floor stairwell engineering."""

from __future__ import annotations

from pathlib import Path

import ezdxf
from fastapi.testclient import TestClient

from cyelec.api.app import app
from cyelec.floors import (
    compute_stairwell_floor_links,
    floor_display_name,
    floor_sort_key,
    ordered_building_floors,
    primary_floor_code,
)
from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
)
from cyelec.models.electrical import CircuitCategory, ReportLanguage
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.synth.benchmarks import generate_benchmark_dxf


def _rect_poly(x0: float, y0: float, w: float, h: float) -> list[Point2D]:
    return [
        Point2D(x_mm=x0, y_mm=y0),
        Point2D(x_mm=x0 + w, y_mm=y0),
        Point2D(x_mm=x0 + w, y_mm=y0 + h),
        Point2D(x_mm=x0, y_mm=y0 + h),
    ]


def _walls_for_rect(flr: str, x0: float, y0: float, w: float, h: float) -> list[WallSegment]:
    pts = _rect_poly(x0, y0, w, h)
    return [
        WallSegment(id=f"W_{flr}_{i}", start=pts[i], end=pts[(i + 1) % 4], is_exterior=True)
        for i in range(4)
    ]


def _build_multistorey_house(floors: list[str]) -> BuildingModel:
    """Build a deterministic 2- or 3-storey house with aligned side-by-side floor plans & stairs."""
    rooms: list[Room] = []
    walls: list[WallSegment] = []
    doors: list[DoorOpening] = []
    sub_boards: list[SubBoardSpec] = []

    for idx, flr in enumerate(floors):
        ox = idx * 18000.0
        # Main habitable room on this floor
        main_type = (
            RoomType.UTILITY
            if flr.startswith("B")
            else (RoomType.LIVING_ROOM if flr == "GF" else RoomType.BEDROOM)
        )
        r_main = Room(
            id=f"R_{flr}_MAIN",
            raw_label=f"{flr} Main Room",
            normalized_type=main_type,
            floor=flr,
            polygon_mm=_rect_poly(ox, 0.0, 6000.0, 5000.0),
            area_m2=30.0,
        )
        # Dedicated Stairwell room on every floor
        r_stair = Room(
            id=f"R_{flr}_STAIR",
            raw_label=f"Staircase {flr}",
            normalized_type=RoomType.STAIRWELL,
            floor=flr,
            polygon_mm=_rect_poly(ox + 6000.0, 0.0, 3200.0, 5000.0),
            area_m2=16.0,
        )
        rooms.extend([r_main, r_stair])
        walls.extend(_walls_for_rect(flr, ox, 0.0, 9200.0, 5000.0))
        doors.append(
            DoorOpening(
                id=f"D_{flr}_ST",
                room_id=r_stair.id,
                hinge=Point2D(x_mm=ox + 6000.0, y_mm=1000.0),
                width_mm=900.0,
                angle_deg=90.0,
                swing_dir="ccw",
            )
        )
        sub_boards.append(
            SubBoardSpec(
                board_id=f"DB-{flr}",
                floor=flr,
                location_mm=Point2D(x_mm=ox + 500.0, y_mm=2500.0),
                submain_length_m=4.0 + idx * 8.0,
            )
        )

    gf_sb = next((sb for sb in sub_boards if sb.floor == "GF"), sub_boards[0])
    return BuildingModel(
        project_name=f"Synthetic {len(floors)}-Storey Villa",
        building_type=BuildingType.INDEPENDENT_HOUSE,
        total_floor_area_m2=sum(r.area_m2 for r in rooms),
        rooms=rooms,
        walls=walls,
        doors=doors,
        db_anchor=DistributionBoardAnchor(id="MDB", location_mm=gf_sb.location_mm),
        sub_boards=sub_boards,
    )


def test_canonical_floor_ordering_and_bilingual_names() -> None:
    unordered = ["2F", "GF", "B1", "RF", "1F", "B2", "M"]
    assert sorted(unordered, key=floor_sort_key) == ["B2", "B1", "GF", "M", "1F", "2F", "RF"]
    assert primary_floor_code(["B1", "GF", "1F"]) == "GF"
    assert primary_floor_code(["1F", "2F"]) == "1F"
    assert floor_display_name("GF", ReportLanguage.EN) == "Ground Floor (GF)"
    assert floor_display_name("GF", ReportLanguage.EL) == "Ισόγειο (GF)"
    assert floor_display_name("1F", ReportLanguage.EN) == "First Floor (1F)"
    assert floor_display_name("1F", ReportLanguage.EL) == "1ος Όροφος (1F)"
    assert floor_display_name("B1", ReportLanguage.EL) == "Υπόγειο (B1)"


def test_two_storey_shared_stairwell_circuit_switches_and_per_floor_svg_isolation() -> None:
    model = _build_multistorey_house(["GF", "1F"])
    assert ordered_building_floors(model) == ["GF", "1F"]
    links = compute_stairwell_floor_links(model)
    assert links["GF"].role == "bottom" and links["GF"].next_floor == "1F"
    assert links["1F"].role == "top" and links["1F"].prev_floor == "GF"

    p2 = run_phase2_pipeline(model)

    # 1. BS 7671 Reg. 314.1: ONE shared stairwell lighting circuit from ONE board (DB-GF)
    stair_room_ids = {"R_GF_STAIR", "R_1F_STAIR"}
    stair_light_ckts = [
        c
        for c in p2.design.circuits
        if c.spec.category == CircuitCategory.LIGHTING and (set(c.spec.room_ids) & stair_room_ids)
    ]
    assert len(stair_light_ckts) == 1
    shared_ckt = stair_light_ckts[0]
    assert shared_ckt.spec.board_id == "DB-GF"
    assert set(shared_ckt.spec.room_ids) == stair_room_ids

    # 2. Cross-floor 2-way switching: 1x 1G2W on GF + 1x 1G2W on 1F, both bound to shared circuit
    gf_st_sw = [
        d
        for d in p2.spatial.devices
        if d.room_id == "R_GF_STAIR" and d.device_type == DeviceType.SWITCH
    ]
    f1_st_sw = [
        d
        for d in p2.spatial.devices
        if d.room_id == "R_1F_STAIR" and d.device_type == DeviceType.SWITCH
    ]
    assert len(gf_st_sw) == 1 and gf_st_sw[0].switch_type == "1G2W"
    assert len(f1_st_sw) == 1 and f1_st_sw[0].switch_type == "1G2W"
    assert gf_st_sw[0].circuit_id == shared_ckt.spec.circuit_id
    assert f1_st_sw[0].circuit_id == shared_ckt.spec.circuit_id
    assert gf_st_sw[0].switch_group == "s" and f1_st_sw[0].switch_group == "s"

    # 3. BS 5266-1 emergency light, BS 5839-6 smoke detector, and 0 tread sockets in stairwells
    for rid in stair_room_ids:
        r_devs = [d for d in p2.spatial.devices if d.room_id == rid]
        assert any(d.device_type == DeviceType.EMERGENCY_LUMINAIRE for d in r_devs)
        assert any(d.device_type == DeviceType.SMOKE_DETECTOR for d in r_devs)
        assert not any(d.device_type == DeviceType.SOCKET_TWIN for d in r_devs)
        lums = [d for d in r_devs if d.device_type == DeviceType.LUMINAIRE]
        assert len(lums) >= 2
        assert all(lum.circuit_id == shared_ckt.spec.circuit_id for lum in lums)
        assert all(lum.switch_group == "s" for lum in lums)

    # 4. Informative BS 7671 stairwell review flag emitted
    assert any(f.code == "STAIRWELL_SHARED_CROSS_FLOOR_CIRCUIT" for f in p2.design.review_flags)

    # 5. Per-floor SVG isolation, ISO sheet titles, vertical riser callouts & zero text overlaps
    svg_gf_lite = render_floorplan_svg(p2, discipline="lighting", floor="GF")
    svg_1f_lite = render_floorplan_svg(p2, discipline="lighting", floor="1F")
    svg_gf_pwr = render_floorplan_svg(p2, discipline="power", floor="GF")
    svg_1f_pwr = render_floorplan_svg(p2, discipline="power", floor="1F")

    assert 'data-floor="GF"' in svg_gf_lite
    assert "E-101-GF" in svg_gf_lite
    assert 'data-room-id="R_GF_STAIR"' in svg_gf_lite
    assert 'data-room-id="R_1F_STAIR"' not in svg_gf_lite
    assert 'data-board-id="DB-GF"' in svg_gf_lite
    assert 'data-board-id="DB-1F"' not in svg_gf_lite
    assert "↑ STRAP→1F" in svg_gf_lite

    assert 'data-floor="1F"' in svg_1f_lite
    assert "E-101-1F" in svg_1f_lite
    assert 'data-room-id="R_1F_STAIR"' in svg_1f_lite
    assert 'data-room-id="R_GF_STAIR"' not in svg_1f_lite
    assert 'data-board-id="DB-1F"' in svg_1f_lite
    assert 'data-board-id="DB-GF"' not in svg_1f_lite
    assert "↓ STRAP←GF" in svg_1f_lite
    shared_tag = shared_ckt.cyprus_short_tag or shared_ckt.spec.circuit_id
    assert f"{shared_tag}↓DB-GF" in svg_1f_lite

    # Vertical sub-main riser callouts on power sheets
    assert "↑ RISER→DB-1F (E-202)" in svg_gf_pwr
    assert "↓ SUB-MAIN←MDB (E-202)" in svg_1f_pwr

    # Strict zero-text-overlap check on every per-floor sheet
    for flr in ("GF", "1F"):
        for disc in ("combined", "lighting", "power", "elv"):
            svg = render_floorplan_svg(p2, discipline=disc, floor=flr)  # type: ignore[arg-type]
            overlaps = count_svg_text_bbox_overlaps(svg)
            assert overlaps == 0, f"Text overlap on {flr}/{disc}: {overlaps}"


def test_three_storey_stairwell_places_intermediate_switch_on_middle_floor() -> None:
    model = _build_multistorey_house(["B1", "GF", "1F"])
    assert ordered_building_floors(model) == ["B1", "GF", "1F"]
    links = compute_stairwell_floor_links(model)
    assert links["B1"].role == "bottom"
    assert links["GF"].role == "middle"
    assert links["1F"].role == "top"

    p2 = run_phase2_pipeline(model)
    stair_room_ids = {"R_B1_STAIR", "R_GF_STAIR", "R_1F_STAIR"}
    stair_light_ckts = [
        c
        for c in p2.design.circuits
        if c.spec.category == CircuitCategory.LIGHTING and (set(c.spec.room_ids) & stair_room_ids)
    ]
    assert len(stair_light_ckts) == 1
    cid = stair_light_ckts[0].spec.circuit_id
    ctag = stair_light_ckts[0].cyprus_short_tag or cid
    assert stair_light_ckts[0].spec.board_id == "DB-GF"
    assert "Intermediate" in stair_light_ckts[0].spec.description

    b1_sw = [
        d
        for d in p2.spatial.devices
        if d.room_id == "R_B1_STAIR" and d.device_type == DeviceType.SWITCH
    ]
    gf_sw = [
        d
        for d in p2.spatial.devices
        if d.room_id == "R_GF_STAIR" and d.device_type == DeviceType.SWITCH
    ]
    f1_sw = [
        d
        for d in p2.spatial.devices
        if d.room_id == "R_1F_STAIR" and d.device_type == DeviceType.SWITCH
    ]
    assert [d.switch_type for d in b1_sw] == ["1G2W"]
    assert [d.switch_type for d in gf_sw] == ["1G-INT"]
    assert [d.switch_type for d in f1_sw] == ["1G2W"]
    assert b1_sw[0].circuit_id == gf_sw[0].circuit_id == f1_sw[0].circuit_id == cid

    svg_b1 = render_floorplan_svg(p2, discipline="lighting", floor="B1")
    svg_gf = render_floorplan_svg(p2, discipline="lighting", floor="GF")
    svg_1f = render_floorplan_svg(p2, discipline="lighting", floor="1F")
    assert "↑ STRAP→GF" in svg_b1
    assert f"{ctag}↑DB-GF" in svg_b1
    assert "↕ STRAP B1/1F" in svg_gf
    assert "1G-INT(s)" in svg_gf
    assert "↓ STRAP←GF" in svg_1f
    assert f"{ctag}↓DB-GF" in svg_1f


def test_api_preview_envelope_and_phase3_pack_emit_per_floor_sheets(tmp_path: Path) -> None:
    client = TestClient(app)

    # 1. Single-floor apartment stays backward compatible (no redundant floor_sheets)
    r1 = client.post("/v1/solve/benchmark/apartment_3bed")
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["floors"] == ["GF"]
    assert b1["floor_sheets"] == {}

    # 2. Multi-storey villa returns dedicated per-floor SVGs for GF and 1F
    r2 = client.post("/v1/solve/benchmark/villa_2storey")
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["floors"] == ["GF", "1F"]
    assert set(b2["floor_sheets"].keys()) == {"GF", "1F"}
    for flr in ("GF", "1F"):
        for sheet_k in ("combined", "lighting", "heatmap", "power", "elv"):
            svg_txt = b2["floor_sheets"][flr][sheet_k]
            assert f'data-floor="{flr}"' in svg_txt

    # 3. Phase 3 Deliverables Pack emits per-floor SVGs + ISO Paper-Space DXF tabs
    villa = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY)
    p2 = run_phase2_pipeline(villa)
    out = export_phase3_deliverables(p2, tmp_path / "pack", export_pdf=False)
    for flr_slug in ("gf", "1f"):
        for prefix in (
            "e100_combined",
            "e101_lighting",
            "e101_lighting_heatmap",
            "e102_power",
            "e103_elv",
        ):
            key = f"{prefix}_{flr_slug}_svg"
            assert key in out and out[key].is_file(), f"Missing deliverable {key}"

    dxf_doc = ezdxf.readfile(str(out["e101_lighting_dxf"]))
    layout_names = list(dxf_doc.layout_names())
    assert any("GF" in nm for nm in layout_names)
    assert any("1F" in nm for nm in layout_names)
