"""Deterministic R2018 DXF Single-Line Diagram (SLD) renderer with ISO Paper Space layouts."""

from __future__ import annotations

import math

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf

from cyelec.models.electrical import (
    EarthingSystem,
    ElectricalDesignResult,
)
from cyelec.render.i18n import (
    board_display_code,
    format_branding_line,
)
from cyelec.render.sld_svg_parts import _meter_tail_spec
from cyelec.render.text_fit import wrap_text_chars
from cyelec.solver.eac_compliance import iec_din_incomer_rating_a
from cyelec.solver.residential_engineering import is_spd_type12_required

SLD_DXF_LAYERS: dict[str, int] = {
    "E-SLD-BUS": 1,  # Red main busbars
    "E-SLD-DEV": 5,  # Blue protective devices / meter / SPD
    "E-SLD-WIRE": 7,  # White/black schematic conductors
    "E-SLD-EARTH": 3,  # Green earthing / PE / TT electrode
    "E-SLD-TEXT": 2,  # Yellow labels & ratings
    "E-SLD-TITLE": 8,  # Grey border & EAC/ETEK title block
}


def render_sld_dxf(result: ElectricalDesignResult) -> Drawing:
    """Render deterministic R2018 CAD DXF Single-Line Diagram on standardized E-SLD-* layers."""
    doc = new_dxf("R2018", setup=True)
    doc.header["$INSUNITS"] = 4  # Millimeters
    doc.header["$MEASUREMENT"] = 1

    for layer_name, color_idx in SLD_DXF_LAYERS.items():
        if layer_name not in doc.layers:
            doc.layers.add(layer_name, color=color_idx)

    msp = doc.modelspace()
    eac = result.eac_compliance
    circuits = list(result.circuits)
    if result.sub_mains:
        sm_order = {sm.board_id: i for i, sm in enumerate(result.sub_mains)}
        circuits.sort(key=lambda c: sm_order.get(c.spec.board_id, len(sm_order)))
    n = max(1, len(circuits))
    sub_board_ids = {sm.board_id for sm in result.sub_mains}
    lps_req = is_spd_type12_required(result)

    col_w = 2400.0
    margin = 1200.0
    sheet_w = max(32_000.0, 2.0 * margin + n * col_w)
    sub_shift = 2800.0 if result.sub_mains else 0.0
    sheet_h = 21_000.0 + sub_shift

    branding_line = format_branding_line(result.branding)
    # Drawing border & title strip
    msp.add_lwpolyline(
        [(0, 0), (sheet_w, 0), (sheet_w, sheet_h), (0, sheet_h)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )
    msp.add_line((0, 3200.0), (sheet_w, 3200.0), dxfattribs={"layer": "E-SLD-TITLE"})
    msp.add_text(
        f"SINGLE-LINE DIAGRAM — {result.building.project_name} ({eac.recommended_supply_tier})",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 360.0},
    ).set_placement((600.0, 2350.0))
    msp.add_text(
        (
            f"PROFILE: {eac.eac_profile.value} | EARTHING: {result.earthing_system.value} "
            f"(Ze/Ra={result.ze_or_ra_ohm:.1f} OHM) | "
            f"ETEK SIGN-OFF REQUIRED | SHA256: {result.provenance.input_sha256[:16]}"
        ),
        dxfattribs={"layer": "E-SLD-TEXT", "height": 220.0},
    ).set_placement((600.0, 1450.0))
    if branding_line:
        msp.add_text(
            f"PRACTICE / ETEK: {branding_line}",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
        ).set_placement((600.0, 650.0))

    # Main busbar (y = 14_500 + sub_shift mm)
    bus_x0 = margin
    bus_x1 = sheet_w - margin
    bus_y = 14_500.0 + sub_shift
    cx_inc = sheet_w / 2.0

    msp.add_line((bus_x0, bus_y), (bus_x1, bus_y), dxfattribs={"layer": "E-SLD-BUS"})
    msp.add_line(
        (bus_x0, bus_y - 250.0),
        (bus_x1, bus_y - 250.0),
        dxfattribs={"layer": "E-SLD-BUS"},
    )

    # EAC Meter, Meter Tails, Main Isolator, optional 100mA Type-S RCD, SPD & PV branch
    tail_spec = _meter_tail_spec(result)
    show_tt_rcd_s = result.earthing_system == EarthingSystem.TT and result.include_tt_main_rcd_s
    spare_ways = max(2, math.ceil(len(circuits) * 0.2))

    msp.add_line(
        (cx_inc, bus_y + 5300.0), (cx_inc, bus_y + 4250.0), dxfattribs={"layer": "E-SLD-WIRE"}
    )
    msp.add_lwpolyline(
        [
            (cx_inc - 1600.0, bus_y + 3250.0),
            (cx_inc + 1600.0, bus_y + 3250.0),
            (cx_inc + 1600.0, bus_y + 4250.0),
            (cx_inc - 1600.0, bus_y + 4250.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    msp.add_text(
        f"EAC METER {eac.recommended_supply_tier}",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
    ).set_placement((cx_inc - 1450.0, bus_y + 3650.0))
    msp.add_line(
        (cx_inc, bus_y + 3250.0), (cx_inc, bus_y + 2450.0), dxfattribs={"layer": "E-SLD-WIRE"}
    )
    msp.add_text(
        f"TAILS: {tail_spec}",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 175.0},
    ).set_placement((cx_inc + 220.0, bus_y + 2780.0))

    # Main Isolator box
    msp.add_lwpolyline(
        [
            (cx_inc - 1600.0, bus_y + 1550.0),
            (cx_inc + 1600.0, bus_y + 1550.0),
            (cx_inc + 1600.0, bus_y + 2450.0),
            (cx_inc - 1600.0, bus_y + 2450.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    dxf_incomer_a = iec_din_incomer_rating_a(eac.recommended_main_breaker_a)
    dxf_inc_lbl = (
        f"MAIN MCCB {dxf_incomer_a}A"
        if (eac.ct_metering_required or dxf_incomer_a > 100)
        else f"MAIN ISOLATOR {dxf_incomer_a}A"
    )
    msp.add_text(
        dxf_inc_lbl,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 210.0},
    ).set_placement((cx_inc - 1450.0, bus_y + 1900.0))
    msp.add_line((cx_inc, bus_y + 1550.0), (cx_inc, bus_y), dxfattribs={"layer": "E-SLD-WIRE"})

    # Optional 100mA Type-S Time-Delayed Main RCD on TT installations
    if show_tt_rcd_s:
        msp.add_lwpolyline(
            [
                (cx_inc - 1800.0, bus_y + 380.0),
                (cx_inc + 1800.0, bus_y + 380.0),
                (cx_inc + 1800.0, bus_y + 1200.0),
                (cx_inc - 1800.0, bus_y + 1200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        msp.add_text(
            f"MAIN RCD 100mA TYPE-S ({dxf_incomer_a}A)",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
        ).set_placement((cx_inc - 1650.0, bus_y + 700.0))

    # Surge Protection Device (Type 1+2 if LPS required, else Type 2 40kA) branched off incomer
    spd_x, spd_y = cx_inc - 4200.0, bus_y + 900.0
    msp.add_line((cx_inc, spd_y), (spd_x + 1600.0, spd_y), dxfattribs={"layer": "E-SLD-WIRE"})
    msp.add_lwpolyline(
        [
            (spd_x - 1600.0, spd_y - 480.0),
            (spd_x + 1600.0, spd_y - 480.0),
            (spd_x + 1600.0, spd_y + 480.0),
            (spd_x - 1600.0, spd_y + 480.0),
        ],
        close=True,
        dxfattribs={"layer": "E-SLD-DEV"},
    )
    spd_dxf_l1 = "SPD TYPE 1+2 (12.5kA 10/350)" if lps_req else "SPD TYPE 2 (40kA) + 32A MCB"
    spd_dxf_l2 = "In 20kA Up<=1.5kV Uc=275V HMY 58.18-1"
    msp.add_text(
        spd_dxf_l1,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 170.0},
    ).set_placement((spd_x - 1480.0, spd_y + 60.0))
    msp.add_text(
        spd_dxf_l2,
        dxfattribs={"layer": "E-SLD-TEXT", "height": 150.0},
    ).set_placement((spd_x - 1480.0, spd_y - 260.0))

    # Complete Earthing & Equipotential Bonding Block on left
    ex, ey = margin + 1600.0, bus_y + 2300.0
    msp.add_line((ex, ey + 600.0), (ex, ey), dxfattribs={"layer": "E-SLD-EARTH"})
    msp.add_line((ex - 450.0, ey), (ex + 450.0, ey), dxfattribs={"layer": "E-SLD-EARTH"})
    msp.add_line(
        (ex - 300.0, ey - 200.0), (ex + 300.0, ey - 200.0), dxfattribs={"layer": "E-SLD-EARTH"}
    )
    msp.add_line(
        (ex - 150.0, ey - 400.0), (ex + 150.0, ey - 400.0), dxfattribs={"layer": "E-SLD-EARTH"}
    )
    msp.add_text(
        f"{result.earthing_system.value} MET ({result.ze_or_ra_ohm:.1f} OHM)",
        dxfattribs={"layer": "E-SLD-EARTH", "height": 200.0},
    ).set_placement((ex - 1200.0, ey + 900.0))
    msp.add_text(
        "16mm2 Cu MEC + 10mm2 WATER/GAS BOND",
        dxfattribs={"layer": "E-SLD-EARTH", "height": 165.0},
    ).set_placement((ex - 1200.0, ey + 600.0))

    # Official 2026 EAC Annex 1 (PV) & Annex 2 (Storage) Hybrid PV + R1/R2 Curtailment Branch
    if result.building.pv_capacity_kva > 0.0:
        pv_x = bus_x1 - 2400.0
        pv_kva = result.building.pv_capacity_kva
        pvs_dxf = result.pv_storage_design
        msp.add_lwpolyline(
            [
                (pv_x - 1900.0, bus_y + 3200.0),
                (pv_x + 1900.0, bus_y + 3200.0),
                (pv_x + 1900.0, bus_y + 4300.0),
                (pv_x - 1900.0, bus_y + 4300.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-EARTH"},
        )
        msp.add_text(
            f"HYBRID PV {pv_kva:g} kVA (EN 50549-1 / EAC 2026 ANNEX 1-2)",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 145.0},
        ).set_placement((pv_x - 1780.0, bus_y + 3920.0))
        if pvs_dxf is not None:
            msp.add_text(
                (
                    f"{pvs_dxf.module_count}x{pvs_dxf.module_wp}Wp="
                    f"{pvs_dxf.array_dc_kwp:g}kWp ({pvs_dxf.strings_count}x"
                    f"{pvs_dxf.modules_per_string}s) Voc0={pvs_dxf.string_voc_cold_0c_v:.0f}V"
                ),
                dxfattribs={"layer": "E-SLD-TEXT", "height": 125.0},
            ).set_placement((pv_x - 1780.0, bus_y + 3620.0))
            if pvs_dxf.battery_enabled:
                msp.add_text(
                    (
                        f"BESS {pvs_dxf.battery_nominal_kwh:g}kWh LFP "
                        f"({pvs_dxf.battery_bus_voltage_v}V DC, {pvs_dxf.battery_max_power_kw:g}kW)"
                        + (" + EPS ATS" if pvs_dxf.eps_backup_enabled else "")
                    ),
                    dxfattribs={"layer": "E-SLD-TEXT", "height": 125.0},
                ).set_placement((pv_x - 1780.0, bus_y + 3340.0))
        msp.add_line(
            (pv_x, bus_y + 3200.0), (pv_x, bus_y + 2200.0), dxfattribs={"layer": "E-SLD-EARTH"}
        )
        msp.add_lwpolyline(
            [
                (pv_x - 1800.0, bus_y + 1300.0),
                (pv_x + 1800.0, bus_y + 1300.0),
                (pv_x + 1800.0, bus_y + 2200.0),
                (pv_x - 1800.0, bus_y + 2200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        msp.add_text(
            "EAC R1/R2 RX + AC ISOLATOR + BIDIR RCBO",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 150.0},
        ).set_placement((pv_x - 1680.0, bus_y + 1680.0))
        msp.add_line((pv_x, bus_y + 1300.0), (pv_x, bus_y), dxfattribs={"layer": "E-SLD-EARTH"})

    # 20% Spare Ways annotation at right end of main busbar
    msp.add_text(
        f"+{spare_ways} SPARE WAYS (20%)",
        dxfattribs={"layer": "E-SLD-TEXT", "height": 185.0},
    ).set_placement((bus_x1 - 2900.0, bus_y + 260.0))

    step_x = (bus_x1 - bus_x0) / max(1, n)
    sub_bus_y = bus_y - 2600.0

    # Optional Hierarchical Sub-Distribution Boards (MDB -> DB-GF / DB-1F, contiguous spans)
    if result.sub_mains:
        sub_box_top = bus_y - 700.0
        sub_box_bot = bus_y - 2000.0
        for sm in result.sub_mains:
            indices = [i for i, c in enumerate(circuits) if c.spec.board_id == sm.board_id]
            if not indices:
                continue
            sx0 = bus_x0 + step_x * min(indices) + 200.0
            sx1 = bus_x0 + step_x * (max(indices) + 1) - 200.0
            scx = (sx0 + sx1) / 2.0
            half_w = min(3200.0, max(2100.0, (sx1 - sx0) * 0.45))
            msp.add_line(
                (scx, bus_y - 250.0), (scx, sub_box_top), dxfattribs={"layer": "E-SLD-WIRE"}
            )
            msp.add_lwpolyline(
                [
                    (scx - half_w, sub_box_bot),
                    (scx + half_w, sub_box_bot),
                    (scx + half_w, sub_box_top),
                    (scx - half_w, sub_box_top),
                ],
                close=True,
                dxfattribs={"layer": "E-SLD-DEV"},
            )
            rcd_s = " + 100mA TYPE S" if sm.rcd_selective_type_s else ""
            p_code = board_display_code(result, sm.parent_board_id)
            b_code = board_display_code(result, sm.board_id)
            msp.add_text(
                f"{p_code}->{b_code} ({sm.floor}) {sm.breaker_in_a}A{rcd_s}",
                dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
            ).set_placement((scx - half_w + 180.0, sub_box_top - 480.0))
            msp.add_text(
                (
                    f"{sm.cable_mm2:g}/{sm.cpc_mm2:g}mm2 L={sm.length_m:.0f}m "
                    f"dV={sm.voltage_drop_pct:.2f}% "
                    f"CumL/P={sm.cumulative_lighting_vd_pct:.1f}/{sm.cumulative_power_vd_pct:.1f}%"
                ),
                dxfattribs={"layer": "E-SLD-TEXT", "height": 160.0},
            ).set_placement((scx - half_w + 180.0, sub_box_bot + 260.0))
            msp.add_line((scx, sub_box_bot), (scx, sub_bus_y), dxfattribs={"layer": "E-SLD-WIRE"})
            msp.add_line((sx0, sub_bus_y), (sx1, sub_bus_y), dxfattribs={"layer": "E-SLD-BUS"})

    # Final circuits
    for idx, circ in enumerate(circuits):
        s = circ.spec
        cx = bus_x0 + step_x * (idx + 0.5)
        # Drop wire from sub-board busbar (for sub-board circuits) or main MDB busbar (direct)
        c_tap_y = sub_bus_y if (result.sub_mains and s.board_id in sub_board_ids) else bus_y
        msp.add_line((cx, c_tap_y), (cx, 12_200.0), dxfattribs={"layer": "E-SLD-WIRE"})
        # Breaker rectangle
        msp.add_lwpolyline(
            [
                (cx - 750.0, 10_800.0),
                (cx + 750.0, 10_800.0),
                (cx + 750.0, 12_200.0),
                (cx - 750.0, 12_200.0),
            ],
            close=True,
            dxfattribs={"layer": "E-SLD-DEV"},
        )
        c_tag = circ.custom_tag or s.circuit_id
        msp.add_text(
            f"{c_tag} ({circ.phase.value})",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 220.0},
        ).set_placement((cx - 620.0, 11_750.0))
        msp.add_text(
            f"{circ.breaker_in_a}A {circ.breaker_curve.value}",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 190.0},
        ).set_placement((cx - 620.0, 11_200.0))
        # Feeder wire to load
        msp.add_line((cx, 10_800.0), (cx, 6_200.0), dxfattribs={"layer": "E-SLD-WIRE"})
        # Cable & status annotations
        msp.add_text(
            f"{circ.cable_mm2:g}/{circ.cpc_mm2:g}mm2 L={s.length_m:.0f}m",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
        ).set_placement((cx - 820.0, 8_600.0))
        msp.add_text(
            f"Ib={s.design_current_ib_a:.1f}A dV={circ.voltage_drop_pct:.1f}%",
            dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
        ).set_placement((cx - 820.0, 7_900.0))
        # Full circuit description, word-wrapped onto stacked TEXT lines (never truncated)
        for li, d_ln in enumerate(wrap_text_chars(s.description, 16)):
            msp.add_text(
                d_ln,
                dxfattribs={"layer": "E-SLD-TEXT", "height": 165.0},
            ).set_placement((cx - 820.0, 5_500.0 - li * 250.0))

    _add_sld_paper_space_sheet(doc, result, sheet_w=sheet_w, sheet_h=sheet_h)
    return doc


def _add_sld_paper_space_sheet(
    doc: Drawing,
    result: ElectricalDesignResult,
    *,
    sheet_w: float,
    sheet_h: float,
) -> None:
    """Create a print-ready ISO A3/A2/A1 Paper-Space layout tab for single_line_diagram.dxf."""
    from cyelec.render.paper import (
        ISO_MARGIN_BOTTOM_MM,
        ISO_MARGIN_LEFT_MM,
        ISO_MARGIN_RIGHT_MM,
        ISO_MARGIN_TOP_MM,
        select_schematic_paper,
    )

    paper = select_schematic_paper(
        preferred_paper=result.paper_size,
        circuit_count=len(result.circuits),
        board_count=max(1, len(result.din_rail_boards)),
        sheet_kind="sld",
    )
    paper_w, paper_h = paper.width_mm, paper.height_mm
    tab_name = f"EAC-SLD-{paper.code}"

    if tab_name in doc.layouts:
        doc.layouts.delete(tab_name)
    psp = doc.layouts.new(tab_name)
    psp.page_setup(
        size=(paper_w, paper_h),
        margins=(ISO_MARGIN_TOP_MM, ISO_MARGIN_RIGHT_MM, ISO_MARGIN_BOTTOM_MM, ISO_MARGIN_LEFT_MM),
        units="mm",
    )

    ix0, iy0 = ISO_MARGIN_LEFT_MM, ISO_MARGIN_BOTTOM_MM
    ix1, iy1 = paper_w - ISO_MARGIN_RIGHT_MM, paper_h - ISO_MARGIN_TOP_MM
    psp.add_lwpolyline(
        [(0.0, 0.0), (paper_w, 0.0), (paper_w, paper_h), (0.0, paper_h)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )
    psp.add_lwpolyline(
        [(ix0, iy0), (ix1, iy0), (ix1, iy1), (ix0, iy1)],
        close=True,
        dxfattribs={"layer": "E-SLD-TITLE"},
    )

    eac = result.eac_compliance
    br = result.branding
    firm = br.firm_name if br and br.firm_name else "ETEK LICENSED PRACTICE"
    eng = br.engineer_name if br and br.engineer_name else "ETEK REVIEW PENDING"
    reg = br.etek_reg_no if br and br.etek_reg_no else "ETEK-E"
    # Full-length title-block rows word-wrapped to the paper width; strip grows to fit.
    avail_mm = (ix1 - ix0) - 10.0
    tb_rows: list[tuple[str, float]] = [
        (f"SINGLE-LINE DIAGRAM ({tab_name}) — {result.building.project_name}", 3.4),
        (
            f"SUPPLY: {eac.recommended_supply_tier} | "
            f"EARTH: {result.earthing_system.value} ({result.ze_or_ra_ohm:.1f} OHM) | "
            f"FIRM: {firm} | ENG: {eng} ({reg}) | DWG E-201",
            2.4,
        ),
        (f"ETEK SIGN-OFF REQUIRED | SHA256: {result.provenance.input_sha256[:20]}", 2.1),
    ]
    tb_lines: list[tuple[str, float]] = [
        (ln, h)
        for txt, h in tb_rows
        for ln in wrap_text_chars(txt, max(20, int(avail_mm / (h * 0.62))))
    ]
    tb_h = max(26.0, 4.0 + sum(h * 1.75 for _, h in tb_lines) + 2.0)
    psp.add_line((ix0, iy0 + tb_h), (ix1, iy0 + tb_h), dxfattribs={"layer": "E-SLD-TITLE"})
    ty_mm = iy0 + tb_h - 2.0
    for ln, h in tb_lines:
        ty_mm -= h * 1.75  # top-down baselines with 0.75*h leading
        psp.add_text(ln, dxfattribs={"layer": "E-SLD-TEXT", "height": h}).set_placement(
            (ix0 + 5.0, ty_mm)
        )

    vp_w = (ix1 - ix0) - 8.0
    vp_h = (iy1 - (iy0 + tb_h)) - 8.0
    vp_cx = (ix0 + ix1) / 2.0
    vp_cy = (iy0 + tb_h) + 4.0 + (vp_h / 2.0)
    # Fit full SLD width & height comfortably inside the paper-space viewport
    vh_for_h = sheet_h * 1.06
    vh_for_w = (sheet_w * 1.06) * (vp_h / max(1.0, vp_w))
    psp.add_viewport(
        center=(vp_cx, vp_cy),
        size=(vp_w, vp_h),
        view_center_point=(sheet_w / 2.0, sheet_h / 2.0),
        view_height=max(vh_for_h, vh_for_w),
        dxfattribs={"layer": "E-SLD-TITLE"},
    )
