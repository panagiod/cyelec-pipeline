"""Permanent verification suite: 1:1 Architectural Fidelity & Per-Room Electrical Completeness.

Enforces two strict engineering laws across benchmarks, committed CAD/BIM fixtures, and real-world
multi-storey architectural CAD patterns:
1. **1:1 Architectural Plan Fidelity** — electrical plans MUST match the source architecture:
   no missing rooms/covered terraces/stairs/windows/wet-fixtures AND no invented fake walls/boxes.
2. **Complete Per-Room Electrical Provisions** — every room gets its full BS 7671 / Cyprus EAC /
   EN 12464-1 / BS 5266 electrical provisions with zero illegal wet sockets, zero floating devices,
   zero stacked devices, and 100% passing BS 7671 circuits.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import ezdxf
import pytest
from shapely.geometry import Polygon
from shapely.geometry import box as shapely_box

from cyelec.eval.plan_fidelity import evaluate_plan_fidelity
from cyelec.ingest import dwg_bridge
from cyelec.models.building import BenchmarkTemplate, Point2D, Room, RoomType
from cyelec.models.electrical import DesignOverrides, ResidentialSystemsBrief
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.synth.benchmarks import generate_benchmark_dxf

if TYPE_CHECKING:
    from ezdxf.layouts import Modelspace

REPO_ROOT = Path(__file__).resolve().parents[2]
CAD_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cad"


def _add_rect_walls(
    msp: Modelspace,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    layer: str = "A-WALL",
) -> None:
    msp.add_line((x0, y0), (x1, y0), dxfattribs={"layer": layer})
    msp.add_line((x1, y0), (x1, y1), dxfattribs={"layer": layer})
    msp.add_line((x1, y1), (x0, y1), dxfattribs={"layer": layer})
    msp.add_line((x0, y1), (x0, y0), dxfattribs={"layer": layer})


@pytest.mark.parametrize(
    ("template", "overrides"),
    [
        (BenchmarkTemplate.APARTMENT_3BED, None),
        (BenchmarkTemplate.VILLA_PV_EV, None),
        (BenchmarkTemplate.VILLA_2STOREY, None),
        (
            BenchmarkTemplate.VILLA_2STOREY,
            DesignOverrides(
                pv_capacity_kva=6.0,
                residential_brief=ResidentialSystemsBrief(
                    hvac_mode="heat_pump_ufh",
                    heat_pump_kw=6.0,
                    include_pool=True,
                    include_knx=True,
                    ev_charger_kw=11.0,
                ),
            ),
        ),
        (BenchmarkTemplate.COMMERCIAL_OFFICE, None),
        (BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS, None),
    ],
    ids=[
        "apartment_3bed",
        "villa_pv_ev",
        "villa_2storey",
        "villa_2storey_turnkey",
        "commercial_office",
        "apartment_block_cyprus",
    ],
)
def test_benchmark_plans_1to1_architecture_and_full_room_electrical_fidelity(
    tmp_path: Path,
    template: BenchmarkTemplate,
    overrides: DesignOverrides | None,
) -> None:
    """Every Cyprus benchmark must match architecture 1:1 (IoU >= 98%) with 0 electrical gaps."""
    dxf_path = tmp_path / f"{template.value}.dxf"
    ref_model = generate_benchmark_dxf(template, out_dxf=dxf_path)
    ref_polys = [Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]) for r in ref_model.rooms]

    res = run_phase2_pipeline(dxf_path, overrides=overrides)
    rep = evaluate_plan_fidelity(
        res,
        plan_name=template.value,
        source_dxf_path=dxf_path,
        reference_room_polys=ref_polys,
        min_wall_alignment_pct=94.0,
        min_footprint_iou_pct=98.0,
        max_invented_area_pct=1.0,
        max_missing_area_pct=1.0,
        require_wet_fixtures=True,
    )
    assert rep.passed, f"{template.value} failed fidelity verification: {rep.failure_reasons}"
    assert rep.architecture.room_count == len(ref_model.rooms)
    assert rep.architecture.footprint_iou_pct is not None
    assert rep.architecture.footprint_iou_pct >= 98.0


def test_committed_cad_dwg_and_ifc_fixtures_pass_full_plan_fidelity() -> None:
    """Committed real DWG & IFC fixtures must pass strict geometric and electrical verification."""
    import importlib.util

    has_ifc = importlib.util.find_spec("ifcopenshell") is not None
    has_dwg = dwg_bridge.is_dwg_converter_available()
    if not (has_ifc or has_dwg):
        pytest.skip("Optional [bim] (ifcopenshell) and DWG converter unavailable in base runner")

    ifc_path = CAD_FIXTURES / "cyprus_minimal_house.ifc"
    if has_ifc and ifc_path.is_file():
        res_ifc = run_phase2_pipeline(ifc_path)
        rep_ifc = evaluate_plan_fidelity(res_ifc, plan_name="cyprus_minimal_house.ifc")
        assert rep_ifc.passed, f"IFC fixture failed fidelity: {rep_ifc.failure_reasons}"

    dwg_path = CAD_FIXTURES / "cyprus_minimal_house.dwg"
    if has_dwg and dwg_path.is_file():
        with tempfile.TemporaryDirectory() as td:
            dxf_out, _ = dwg_bridge.convert_dwg_to_dxf(dwg_path, Path(td))
            res_dwg = run_phase2_pipeline(dxf_out)
            rep_dwg = evaluate_plan_fidelity(
                res_dwg,
                plan_name="cyprus_minimal_house.dwg",
                source_dxf_path=dxf_out,
            )
            assert rep_dwg.passed, f"DWG fixture failed fidelity: {rep_dwg.failure_reasons}"


def test_two_storey_real_cad_patterns_1to1_fidelity_no_missing_or_invented_parts(
    tmp_path: Path,
) -> None:
    """Full 2-storey real-world CAD fidelity test covering all 6 architectural edge cases:
    1. Metre-drawn CAD with liar $INSUNITS=1 (inches) and side-by-side GF + 1F plans.
    2. 2-bay West Covered Terrace with outer A-WALL columns & label only in the south bay
       (must recover FULL 2-bay terrace with ZERO missing north bay!).
    3. Non-A-WIND glazing & corner T-jamb windows on unmatched layers (must recover windows!).
    4. Bedroom with recessed 0.86x1.42 m built-in CLOSET + sliding door (no fake midpoint wall!).
    5. Bathrooms without A-FIXT blocks drawn via alcove tub/shower divider lines (must extract
       PlumbingFixture + Section 701 wet zones!).
    6. Cut-line L-turn staircases on both floors + crisp arch_underlay_lines on E-100 SVG!
    """
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 1  # Liar imperial inches on metre-drawn architectural CAD
    msp = doc.modelspace()

    # Helper for adding double-walled segments (in metres)
    def wall(ax: float, ay: float, bx: float, by: float) -> None:
        msp.add_line((ax, ay), (bx, by), dxfattribs={"layer": "A-WALL"})

    def slab(ax: float, ay: float, bx: float, by: float) -> None:
        msp.add_line((ax, ay), (bx, by), dxfattribs={"layer": "inne_gulv"})

    def glass(ax: float, ay: float, bx: float, by: float) -> None:
        msp.add_line((ax, ay), (bx, by), dxfattribs={"layer": "casa"})

    # ---------------- GROUND FLOOR (X = 100..109 m, Y = 10..20 m) ----------------
    # Main indoor Kitchen/Living/Dining shell: x=103.5..109.0 (5.5m) x y=10.0..19.0 (9.0m)
    # South wall with 4.0 m sliding glass door (104.2..108.2)
    wall(103.5, 10.0, 104.2, 10.0)
    wall(108.2, 10.0, 109.0, 10.0)
    glass(104.2, 10.0, 108.2, 10.0)
    # East wall with TWO 1.2 m windows (y=12..13.2 and y=16..17.2)
    wall(109.0, 10.0, 109.0, 12.0)
    wall(109.0, 13.2, 109.0, 16.0)
    wall(109.0, 17.2, 109.0, 19.0)
    glass(109.0, 12.0, 109.0, 13.2)
    glass(109.0, 16.0, 109.0, 17.2)
    # North wall with 1.8 m kitchen-to-laundry sliding glass door (105.5..107.3)
    wall(103.5, 19.0, 105.5, 19.0)
    wall(107.3, 19.0, 109.0, 19.0)
    glass(105.5, 19.0, 107.3, 19.0)
    # West wall with 1.8 m terrace sliding door (y=11.0..12.8)
    wall(103.5, 10.0, 103.5, 11.0)
    wall(103.5, 12.8, 103.5, 19.0)
    glass(103.5, 11.0, 103.5, 12.8)

    # GF L-shaped staircase treads in NW indoor corner (x=103.5..105.5, y=15.3..19.0)
    for k in range(10):
        ty = 15.4 + k * 0.27
        msp.add_line((103.55, ty), (104.55, ty), dxfattribs={"layer": "A-STAIR"})
    for k in range(4):
        tx = 104.60 + k * 0.27
        msp.add_line((tx, 18.0), (tx, 18.95), dxfattribs={"layer": "A-STAIR"})

    # GF Attached North LAUNDRY (x=103.5..109.0, y=19.0..20.2) under overhead pergola rafters
    slab(103.5, 20.2, 109.0, 20.2)
    slab(103.5, 19.0, 103.5, 20.2)
    slab(109.0, 19.0, 109.0, 20.2)
    for k in range(8):
        rx = 103.5 + k * 0.70
        slab(rx, 19.0, rx, 20.2)

    # GF 2-Bay West COVERED TERRACE (x=100.0..103.5, y=10.0..19.0 = 31.5 m²)
    # Column-grid divider line at y=14.5 splits it into South bay (labeled) & North bay (unlabeled!)
    slab(100.0, 10.0, 103.5, 10.0)
    slab(100.0, 14.5, 103.5, 14.5)
    slab(100.0, 19.0, 103.5, 19.0)
    slab(100.0, 10.0, 100.0, 19.0)
    # 3 real structural A-WALL columns along the outer West edge (x=100.0..100.25)
    for cy in (10.0, 14.5, 18.6):
        _add_rect_walls(msp, 100.0, cy, 100.25, cy + 0.40, layer="A-WALL")

    msp.add_text("KITCHEN", dxfattribs={"insert": (107.2, 17.5), "layer": "CASCO"})
    msp.add_text("LIVING", dxfattribs={"insert": (106.2, 12.2), "layer": "CASCO"})
    msp.add_text("UP", dxfattribs={"insert": (104.2, 18.5), "layer": "CASCO"})
    msp.add_text("LAUNDRY", dxfattribs={"insert": (106.2, 19.6), "layer": "CASCO"})
    msp.add_text("COVERED TERRACE", dxfattribs={"insert": (101.7, 12.2), "layer": "CASCO"})

    # ---------------- FIRST FLOOR (X = 120..129 m, Y = 10..19 m) ----------------
    # Main indoor shell: x=123.5..129.0 (5.5m) x y=10.0..19.0 (9.0m)
    # South wall (Master Bedroom) with 2.0 m window (125.0..127.0)
    wall(123.5, 10.0, 125.0, 10.0)
    wall(127.0, 10.0, 129.0, 10.0)
    glass(125.0, 10.0, 127.0, 10.0)
    # West wall (Master Bedroom + Stairwell) with 2.0 m sliding door (11.0..13.0)
    wall(123.5, 10.0, 123.5, 11.0)
    wall(123.5, 13.0, 123.5, 19.0)
    glass(123.5, 11.0, 123.5, 13.0)
    # North wall (Stair + Bedroom) with 1.2 m Bedroom window (126.5..127.7)
    wall(123.5, 19.0, 126.5, 19.0)
    wall(127.7, 19.0, 129.0, 19.0)
    glass(126.5, 19.0, 127.7, 19.0)
    # East wall:
    #   Master/Closet y=10.0..12.0, Bath2 y=12.0..14.0 (0.8m window 12.6..13.4),
    #   Bath1 y=14.0..15.7 (0.8m CORNER T-JAMB window 14.9..15.7 ending at partition y=15.7!),
    #   Bedroom y=15.7..19.0 (1.2m window 16.8..18.0)
    wall(129.0, 10.0, 129.0, 12.6)
    wall(129.0, 13.4, 129.0, 14.9)
    glass(129.0, 12.6, 129.0, 13.4)
    glass(129.0, 14.9, 129.0, 15.7)  # Corner T-jamb window!
    wall(129.0, 15.7, 129.0, 16.8)
    wall(129.0, 18.0, 129.0, 19.0)
    glass(129.0, 16.8, 129.0, 18.0)

    # Interior partitions on 1F:
    # Bedroom (y=15.7..19.0, x=125.5..129.0) with recessed 0.86x1.42 m built-in CLOSET alcove
    # at x=124.64..125.5, y=16.5..17.92 (closed by vertical sliding-door line at x=125.5!)
    wall(125.5, 19.0, 125.5, 17.92)
    wall(124.64, 17.92, 125.5, 17.92)
    wall(124.64, 16.50, 124.64, 17.92)
    wall(124.64, 16.50, 125.5, 16.50)
    slab(125.5, 16.50, 125.5, 17.92)  # Drawn closet sliding door!
    wall(125.5, 15.7, 129.0, 15.7)  # South wall of Bedroom / North wall of Bath 1
    # Doorway into Bedroom at x=124.64..125.5 on y=15.7 (bridged by 860 mm jamb gap)

    # Bath 1 (x=126.2..129.0, y=14.0..15.7 = 4.76 m²), alcove tub divider at x=128.2 (800x1700 mm)
    wall(126.2, 14.0, 126.2, 14.9)  # 0.8m doorway gap 14.9..15.7
    wall(126.2, 14.0, 129.0, 14.0)
    slab(128.2, 14.0, 128.2, 15.7)  # Drawn 800x1700 mm bathtub divider!

    # Bath 2 (x=127.4..129.0, y=12.0..14.0 = 3.2 m²), alcove tub divider at y=13.2 (800x1600 mm)
    wall(127.4, 12.0, 127.4, 14.0)
    wall(128.2, 12.0, 129.0, 12.0)  # 0.8m doorway gap 127.4..128.2
    slab(127.4, 13.2, 129.0, 13.2)  # Drawn 800x1600 mm bathtub divider!

    # Walking Closet (x=127.4..129.0, y=10.0..12.0 = 3.2 m²)
    wall(127.4, 10.0, 127.4, 11.2)  # 0.8m doorway gap 11.2..12.0

    # Master Bedroom North partition separating from Stairwell/Landing (y=14.0, x=123.5..126.2)
    wall(123.5, 14.0, 125.3, 14.0)  # 0.9m doorway gap 125.3..126.2

    # 1F Stairwell L-turn treads in NW corner (x=123.5..125.5, y=15.2..19.0)
    for k in range(10):
        ty = 15.4 + k * 0.27
        msp.add_line((123.55, ty), (124.55, ty), dxfattribs={"layer": "A-STAIR"})
    for k in range(4):
        tx = 124.60 + k * 0.27
        msp.add_line((tx, 18.0), (tx, 18.95), dxfattribs={"layer": "A-STAIR"})

    # 1F West Terraces: Covered Terrace (north) + Roofed Terrace (south)
    slab(120.0, 10.0, 123.5, 10.0)
    slab(120.0, 14.5, 123.5, 14.5)
    slab(120.0, 19.0, 123.5, 19.0)
    slab(120.0, 10.0, 120.0, 19.0)

    msp.add_text("BEDROOM", dxfattribs={"insert": (127.3, 17.4), "layer": "CASCO"})
    msp.add_text("CLOSET", dxfattribs={"insert": (125.05, 17.2), "layer": "CASCO"})
    msp.add_text("BATHROOM", dxfattribs={"insert": (127.2, 14.8), "layer": "CASCO"})
    msp.add_text("BATHROOM", dxfattribs={"insert": (128.0, 12.6), "layer": "CASCO"})
    msp.add_text("WALKING CLOSET", dxfattribs={"insert": (128.2, 11.0), "layer": "CASCO"})
    msp.add_text("MASTER BEDROOM", dxfattribs={"insert": (125.4, 12.0), "layer": "CASCO"})
    msp.add_text("DOWN", dxfattribs={"insert": (124.1, 17.0), "layer": "CASCO"})
    msp.add_text("COVERED TERRACE", dxfattribs={"insert": (121.7, 16.8), "layer": "CASCO"})
    msp.add_text("ROOFED TERRACE", dxfattribs={"insert": (121.7, 12.2), "layer": "CASCO"})

    dxf_path = tmp_path / "two_storey_real_patterns.dxf"
    doc.saveas(str(dxf_path))

    # Ground-truth architectural footprint (in mm) for BOTH floors:
    # GF: indoor 103.5..109 + Laundry 103.5..109 x 19..20.2 + FULL 2-bay Terrace 100..103.5
    # 1F: indoor 123.5..129 x 10..19 + FULL 2-bay Terrace 120..123.5 x 10..19
    ref_polys = [
        shapely_box(100_000, 10_000, 109_000, 19_000),
        shapely_box(103_500, 19_000, 109_000, 20_200),
        shapely_box(120_000, 10_000, 129_000, 19_000),
    ]

    res = run_phase2_pipeline(dxf_path)
    rep = evaluate_plan_fidelity(
        res,
        plan_name="two_storey_real_patterns",
        source_dxf_path=dxf_path,
        reference_room_polys=ref_polys,
        min_wall_alignment_pct=90.0,
        min_footprint_iou_pct=92.0,
        max_invented_area_pct=5.0,
        max_missing_area_pct=5.0,
        require_wet_fixtures=True,
    )
    assert rep.passed, f"2-storey real patterns failed fidelity: {rep.failure_reasons}"
    assert rep.architecture.floor_count == 2
    assert rep.architecture.stairwell_count == 2
    # All windows including wide 4.0 m sliding door & corner T-jamb Bath1 window recovered!
    assert rep.architecture.window_count >= 9
    assert rep.architecture.wet_rooms_without_fixtures == []
    assert len(res.spatial.wet_zones) >= 2
    # GF Covered Terrace MUST include BOTH bays (~31.5 m², NOT truncated to 15.75 m²!)
    gf_verandas = [
        r
        for r in res.design.building.rooms
        if r.floor == "GF" and r.normalized_type == RoomType.VERANDA
    ]
    assert sum(r.area_m2 for r in gf_verandas) >= 27.0
    # 1F Bedroom must NOT be sliced in half by a fake midpoint wall!
    f1_beds = [
        r
        for r in res.design.building.rooms
        if r.floor == "1F" and r.normalized_type == RoomType.BEDROOM
    ]
    assert f1_beds and max(r.area_m2 for r in f1_beds) >= 10.5
    # Architectural base underlay (stair treads, closet door, fixture lines) rendered on E-100 SVG!
    assert rep.architecture.arch_underlay_count >= 20
    e100_svg = render_floorplan_svg(res, discipline="combined")
    assert 'data-layer="arch_underlay"' in e100_svg


def test_multistorey_compact_kitchens_and_misaligned_wet_doors_fidelity(tmp_path: Path) -> None:
    """Every compact multi-storey residential kitchen (>=2.5 m²) must get a CCU + cooker circuit,
    and misaligned wet-room door angles must NEVER push switches/3P-fan isolators > 450 mm away."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()

    # Two side-by-side floors (GF & 1F), each with Living, Bedroom, compact 3.6 m² Kitchen, and Bath
    # with a deliberately misaligned door angle pointing perpendicular out of the bathroom!
    for _f_idx, (title, ox) in enumerate([("GROUND FLOOR", 0.0), ("FIRST FLOOR", 16000.0)]):
        # Living (0..4500 x 0..4500)
        msp.add_lwpolyline(
            [(ox, 0), (ox + 4500, 0), (ox + 4500, 4500), (ox, 4500)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_text("LIVING", dxfattribs={"insert": (ox + 2250, 2250), "layer": "A-TEXT"})
        # Compact 3.6 m² Kitchen (4500..6500 x 0..1800)
        msp.add_lwpolyline(
            [(ox + 4500, 0), (ox + 6500, 0), (ox + 6500, 1800), (ox + 4500, 1800)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_text("KITCHEN", dxfattribs={"insert": (ox + 5500, 900), "layer": "A-TEXT"})
        # Bathroom (4500..6500 x 1800..4500 = 5.4 m²) with misaligned perpendicular door arc!
        msp.add_lwpolyline(
            [(ox + 4500, 1800), (ox + 6500, 1800), (ox + 6500, 4500), (ox + 4500, 4500)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_text("BATHROOM", dxfattribs={"insert": (ox + 5500, 3150), "layer": "A-TEXT"})
        # Bathtub on A-FIXT
        msp.add_lwpolyline(
            [(ox + 5700, 2800), (ox + 6450, 2800), (ox + 6450, 4450), (ox + 5700, 4450)],
            close=True,
            dxfattribs={"layer": "A-FIXT"},
        )
        # Misaligned door arc at bathroom west wall (x=4500, y=2400) pointing straight WEST (180°)
        msp.add_arc(
            (ox + 4500, 2400),
            radius=900.0,
            start_angle=180.0,
            end_angle=270.0,
            dxfattribs={"layer": "A-DOOR"},
        )
        # Bedroom (0..4500 x 4500..8000)
        msp.add_lwpolyline(
            [(ox, 4500), (ox + 4500, 4500), (ox + 4500, 8000), (ox, 8000)],
            close=True,
            dxfattribs={"layer": "A-ROOM"},
        )
        msp.add_text("BEDROOM", dxfattribs={"insert": (ox + 2250, 6250), "layer": "A-TEXT"})
        # Outer walls so wall alignment checks run
        _add_rect_walls(msp, ox, 0, ox + 6500, 4500, layer="A-WALL")
        _add_rect_walls(msp, ox, 4500, ox + 4500, 8000, layer="A-WALL")
        msp.add_line((ox + 4500, 0), (ox + 4500, 4500), dxfattribs={"layer": "A-WALL"})
        msp.add_line((ox + 4500, 1800), (ox + 6500, 1800), dxfattribs={"layer": "A-WALL"})
        msp.add_text(title, dxfattribs={"insert": (ox + 3000, -1200), "layer": "A-TEXT"})

    dxf_path = tmp_path / "compact_multistorey.dxf"
    doc.saveas(str(dxf_path))

    res = run_phase2_pipeline(dxf_path)
    rep = evaluate_plan_fidelity(
        res,
        plan_name="compact_multistorey",
        source_dxf_path=dxf_path,
        require_wet_fixtures=True,
    )
    assert rep.passed, f"Compact multi-storey plan failed fidelity: {rep.failure_reasons}"
    kitchens = [r for r in res.design.building.rooms if r.normalized_type == RoomType.KITCHEN]
    assert len(kitchens) == 2
    for k in kitchens:
        k_devs = {d.device_type for d in res.spatial.devices if d.room_id == k.id}
        assert DeviceType.COOKER_OUTLET in k_devs
        assert DeviceType.COOKER_CONTROL_UNIT in k_devs
    assert rep.electrical.floating_indoor_devices == []


def test_verifier_strictly_rejects_missing_parts_invented_parts_and_electrical_defects() -> None:
    """Negative proof: the fidelity verifier MUST fail when architecture or electricals drift."""
    ref_model = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    ref_polys = [Polygon([(p.x_mm, p.y_mm) for p in r.polygon_mm]) for r in ref_model.rooms]
    base_res = run_phase2_pipeline(ref_model)
    assert evaluate_plan_fidelity(base_res, reference_room_polys=ref_polys).passed is True

    # 1. Missing real room -> MUST FAIL on missing architectural area!
    dropped_bldg = ref_model.model_copy(
        update={
            "rooms": ref_model.rooms[:-1],
            "total_floor_area_m2": sum(r.area_m2 for r in ref_model.rooms[:-1]),
        }
    )
    res_missing = run_phase2_pipeline(dropped_bldg)
    rep_missing = evaluate_plan_fidelity(res_missing, reference_room_polys=ref_polys)
    assert rep_missing.passed is False
    assert any("Missing architectural area" in r for r in rep_missing.failure_reasons)

    # 2. Invented fake room outside architecture -> MUST FAIL on invented non-existent area!
    fake_room = Room(
        id="R_FAKE",
        raw_label="Invented Box",
        normalized_type=RoomType.STORAGE,
        polygon_mm=[
            Point2D(x_mm=12000.0, y_mm=0.0),
            Point2D(x_mm=16000.0, y_mm=0.0),
            Point2D(x_mm=16000.0, y_mm=4000.0),
            Point2D(x_mm=12000.0, y_mm=4000.0),
        ],
        area_m2=16.0,
    )
    invented_bldg = ref_model.model_copy(
        update={
            "rooms": [*ref_model.rooms, fake_room],
            "total_floor_area_m2": ref_model.total_floor_area_m2 + 16.0,
        }
    )
    res_invented = run_phase2_pipeline(invented_bldg)
    rep_invented = evaluate_plan_fidelity(res_invented, reference_room_polys=ref_polys)
    assert rep_invented.passed is False
    assert any("Invented non-existent area" in r for r in rep_invented.failure_reasons)

    # 3. Illegal 13A twin socket inside a bathroom -> MUST FAIL on illegal wet socket!
    bath = next(r for r in ref_model.rooms if r.normalized_type == RoomType.BATHROOM)
    illegal_sock = PlacedDevice(
        device_id="S_ILLEGAL",
        room_id=bath.id,
        device_type=DeviceType.SOCKET_TWIN,
        label="Illegal Bathroom Socket",
        location_mm=bath.centroid_mm(),
        mounting_height_mm=450.0,
    )
    tampered_spatial = base_res.spatial.model_copy(
        update={"devices": [*base_res.spatial.devices, illegal_sock]}
    )
    tampered_res = base_res.model_copy(update={"spatial": tampered_spatial})
    rep_illegal = evaluate_plan_fidelity(tampered_res, reference_room_polys=ref_polys)
    assert rep_illegal.passed is False
    assert any("Illegal wet-room 13A sockets" in r for r in rep_illegal.failure_reasons)
