"""Unit & integration tests for Issue #4 tender-grade photometrics:
- IESNA LM-63 (.ies) parser
- EULUMDAT (.ldt) parser
- Built-in polar candela profiles & 2D grid polar interpolation
- CIE 117 Unified Glare Rating (UGR) office compliance
- Cyprus EPBD Lighting Power Density (LPD W/m²) checks
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cyelec.models.building import Point2D, Room, RoomType
from cyelec.models.spatial import DeviceType, PlacedDevice
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.calc_report import render_calc_report_html, render_calc_report_md
from cyelec.solver.ies_ldt import (
    BUILTIN_POLAR_PROFILES,
    compute_cie117_ugr,
    parse_ies_text,
    parse_ldt_text,
)
from cyelec.solver.photometrics import evaluate_room_photometrics_2d
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf

_SAMPLE_IES = """IESNA:LM-63-2002
[TEST] CYELEC-LAB-01
[MANUFAC] CyprusLED Pro
[LUMCAT] PANEL-600-UGR19
[LUMINAIRE] 600x600 Micro-Prismatic LED Panel 36W 4000lm
TILT=NONE
1 4000 1.0 10 2 1 2 0.58 0.58 0.03
1.0 1.0 36.0
0 10 20 30 40 50 60 70 80 90
0 90
1740 1712 1620 1448 1180 820 420 112 24 0
1740 1712 1620 1448 1180 820 420 112 24 0
"""

_SAMPLE_LDT = "\n".join(
    [
        "CyprusLED Pro - EULUMDAT",  # 1: Company
        "1",  # 2: Ityp
        "1",  # 3: Isym (rotationally symmetric)
        "1",  # 4: Mc (1 C-plane)
        "0",  # 5: Dc
        "7",  # 6: Ng (7 gamma angles)
        "15",  # 7: Dg
        "LAB-REPORT-2026",  # 8: Measurement report
        "IP65 Linear LED Batten 36W 4100lm",  # 9: Luminaire name
        "BAT-IP65-36",  # 10: Luminaire number
        "bat_ip65.ldt",  # 11: File name
        "2026-01-15",  # 12: Date/user
        "1200",  # 13: Length mm
        "120",  # 14: Width mm
        "1200",  # 15: Luminous length mm
        "120",  # 16: Luminous width mm
        "65",  # 17: Height mm
        "0",  # 18: Luminous height C0
        "0",  # 19: Luminous height C90
        "0",  # 20: Luminous height C180
        "0",  # 21: Luminous height C270
        "95",  # 22: DFF %
        "100",  # 23: LORL %
        "1.0",  # 24: Conversion factor
        "0",  # 25: Tilt
        "1",  # 26: Number of lamp sets
        "1",  # 27: Number of lamps
        "LED 4000K",  # 28: Type of lamps
        "4100",  # 29: Total luminous flux (lm)
        "4000K",  # 30: Color temp
        "80",  # 31: CRI
        "36.0",  # 32: Wattage incl. ballast
        # 33..42: 10 direct ratios
        "0.5", "0.6", "0.68", "0.74", "0.79", "0.83", "0.86", "0.89", "0.91", "0.93",
        # C-plane angle (1)
        "0",
        # Gamma angles (7)
        "0", "15", "30", "45", "60", "75", "90",
        # Candela values (cd/klm, 7 values)
        "290", "280", "260", "225", "165", "95", "15",
    ]
)


def _make_office_room_and_panels() -> tuple[Room, list[PlacedDevice]]:
    room = Room(
        id="R-OFF-1",
        raw_label="Open Plan Office",
        normalized_type=RoomType.OPEN_OFFICE,
        floor="GF",
        polygon_mm=[
            Point2D(x_mm=0.0, y_mm=0.0),
            Point2D(x_mm=8000.0, y_mm=0.0),
            Point2D(x_mm=8000.0, y_mm=6000.0),
            Point2D(x_mm=0.0, y_mm=6000.0),
        ],
        area_m2=48.0,
        ceiling_height_mm=2800.0,
    )
    lums: list[PlacedDevice] = []
    idx = 1
    for x in (1350.0, 4000.0, 6650.0):
        for y in (1500.0, 4500.0):
            lums.append(
                PlacedDevice(
                    device_id=f"L{idx}",
                    room_id=room.id,
                    device_type=DeviceType.LUMINAIRE,
                    label=f"L{idx}",
                    location_mm=Point2D(x_mm=x, y_mm=y),
                    mounting_height_mm=2800.0,
                    luminaire_wattage_w=36.0,
                    lumens=4000,
                    luminaire_fixture_type="600x600 UGR<19 LED Panel",
                )
            )
            idx += 1
    return room, lums


def test_parse_ies_lm63_and_evaluate_2d_grid() -> None:
    """IESNA LM-63 parser extracts exact lumens, watts, area, polar curve & evaluates 2D lux."""
    prof = parse_ies_text(_SAMPLE_IES, profile_id="panel_ugr19_ies")
    assert prof.format_source == "ies_lm63"
    assert prof.total_lumens == pytest.approx(4000.0)
    assert prof.input_watts == pytest.approx(36.0)
    assert prof.luminous_area_m2 == pytest.approx(0.58 * 0.58, abs=0.001)
    assert len(prof.v_angles_deg) == 10
    assert prof.cd_per_klm[0] == pytest.approx(1740.0 / 4.0, abs=0.5)

    room, lums = _make_office_room_and_panels()
    grid = evaluate_room_photometrics_2d(room, lums, polar_profile=prof)
    assert grid.polar_profile_id == "panel_ugr19_ies"
    assert grid.avg_lux > 350.0
    assert grid.uniformity_u0 >= 0.50
    assert grid.ugr_target == pytest.approx(19.0)
    assert grid.ugr_estimated <= 19.5
    assert grid.ugr_compliant is True


def test_parse_eulumdat_ldt_and_evaluate_2d_grid() -> None:
    """EULUMDAT (.ldt) parser extracts flux, watts, luminous area, and cd/klm polar table."""
    prof = parse_ldt_text(_SAMPLE_LDT, profile_id="batten_ip65_ldt")
    assert prof.format_source == "eulumdat_ldt"
    assert "IP65 Linear LED Batten" in prof.label
    assert prof.total_lumens == pytest.approx(4100.0)
    assert prof.input_watts == pytest.approx(36.0)
    assert prof.luminous_area_m2 == pytest.approx(1.2 * 0.12, abs=0.001)
    assert prof.cd_per_klm[0] == pytest.approx(290.0)

    room, lums = _make_office_room_and_panels()
    grid = evaluate_room_photometrics_2d(room, lums, polar_profile=prof)
    assert grid.polar_profile_id == "batten_ip65_ldt"
    assert grid.avg_lux > 300.0


def test_cie117_ugr_microprismatic_panel_beats_bare_small_aperture() -> None:
    """Micro-prismatic 600×600 panel yields significantly lower CIE 117 UGR than wide batten."""
    room, lums = _make_office_room_and_panels()
    bounds = (0.0, 0.0, 8000.0, 6000.0)
    ugr_panel = compute_cie117_ugr(
        room_bounds_mm=bounds,
        ceiling_height_mm=2800.0,
        luminaires=lums,
        profile=BUILTIN_POLAR_PROFILES["office_panel_ugr19"],
        indirect_lux=140.0,
    )
    ugr_batten = compute_cie117_ugr(
        room_bounds_mm=bounds,
        ceiling_height_mm=2800.0,
        luminaires=lums,
        profile=BUILTIN_POLAR_PROFILES["ip65_batten"],
        indirect_lux=140.0,
    )
    assert ugr_panel < ugr_batten
    assert ugr_panel <= 19.0


def test_pipeline_populates_ugr_lpd_and_renders_calc_report(tmp_path: Path) -> None:
    """Commercial office pipeline populates UGR, LPD, and polar profile in reports."""
    dxf_path = tmp_path / "office_photo.dxf"
    generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE, out_dxf=dxf_path)
    design = run_phase2_pipeline(dxf_path).design

    assert len(design.lumen_checks) > 0
    for lc in design.lumen_checks:
        assert lc.polar_profile_id != ""
        assert lc.ugr_estimated is not None and 10.0 <= lc.ugr_estimated <= 30.0
        assert lc.lpd_w_per_m2 is not None and lc.lpd_w_per_m2 > 0.0

    md = render_calc_report_md(design)
    html = render_calc_report_html(design)
    assert "UGR / Lim" in md
    assert "LPD (W/m²)" in md
    assert "UGR" in html and "LPD" in html
