"""Unit tests for user-editable labels/names across boards, circuits, items, and rooms."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cyelec.models import (
    BoardOverride,
    CircuitOverride,
    DesignOverrides,
    ReportLanguage,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_dxf, render_board_designs_svg
from cyelec.render.calc_report import render_calc_report_html, render_calc_report_md
from cyelec.render.floorplan_svg import render_floorplan_svg
from cyelec.render.layout_dxf import render_electrical_layout_dxf
from cyelec.render.riser_dxf import render_riser_and_db_dxf, render_riser_and_db_svg
from cyelec.render.schedule_xlsx import export_load_schedule_xlsx
from cyelec.render.sld import render_board_sld_svg, render_sld_dxf, render_sld_svg
from cyelec.synth.benchmarks import (
    build_cyprus_2storey_villa_model,
    build_cyprus_villa_pv_ev_model,
)


def _dxf_texts(doc) -> str:
    """Collect all TEXT/MTEXT strings from modelspace and block definitions."""
    out: list[str] = []
    for entity in doc.modelspace():
        et = entity.dxftype()
        if et == "TEXT":
            out.append(str(entity.dxf.text))
        elif et == "MTEXT":
            out.append(str(entity.text))
    for blk in doc.blocks:
        for entity in blk:
            et = entity.dxftype()
            if et == "TEXT":
                out.append(str(entity.dxf.text))
            elif et == "MTEXT":
                out.append(str(entity.text))
    return "\n".join(out)


def test_custom_label_schema_validation() -> None:
    """Short labels and custom tags enforce sensible bounds."""
    bo = BoardOverride(short_label="MDB-GF", display_name="Ground Main Panel")
    assert bo.short_label == "MDB-GF"

    co = CircuitOverride(
        circuit_id="C1", custom_tag="L1-DAY", description="Living Feature Lighting"
    )
    assert co.custom_tag == "L1-DAY"

    with pytest.raises(ValidationError):
        BoardOverride(short_label="X" * 21)

    with pytest.raises(ValidationError):
        CircuitOverride(circuit_id="C1", custom_tag="T" * 21)


def test_board_and_circuit_custom_labels_propagate_across_all_sheets_and_exports(
    tmp_path,
) -> None:
    """Renaming boards (short_label + display_name) & circuits (custom_tag + description)
    updates E-100, E-204, E-201 SLD, E-202 Riser, DXFs, XLSX, and Calc Report cleanly."""
    building = build_cyprus_2storey_villa_model()
    baseline = run_phase2_pipeline(building)
    main_id = building.db_anchor.id
    assert baseline.design.sub_mains, "2-storey villa should have sub-boards"
    sub_id = baseline.design.sub_mains[0].board_id
    first_c = baseline.design.circuits[0].spec.circuit_id

    overrides = DesignOverrides(
        report_language=ReportLanguage.EL,
        board_overrides={
            main_id: BoardOverride(
                short_label="KP-MAIN",
                display_name="Villa Master Panel",
            ),
            sub_id: BoardOverride(
                short_label="YP-1F",
                display_name="Upper Floor Panel",
            ),
        },
        circuit_overrides={
            first_c: CircuitOverride(
                circuit_id=first_c,
                custom_tag="L1-DAY",
                description="Feature Living Lights Custom",
            ),
        },
    )
    out = run_phase2_pipeline(building, overrides=overrides)
    design = out.design

    # Canonical IDs stay intact while custom display tags populate
    c0 = next(c for c in design.circuits if c.spec.circuit_id == first_c)
    assert c0.custom_tag == "L1-DAY"
    assert c0.spec.description == "Feature Living Lights Custom"
    assert c0.spec.description_is_custom is True

    main_board = next(b for b in design.din_rail_boards if b.board_id == main_id)
    assert main_board.short_label == "KP-MAIN"
    assert main_board.display_name == "Villa Master Panel"
    sub_board = next(b for b in design.din_rail_boards if b.board_id == sub_id)
    assert sub_board.short_label == "YP-1F"
    assert sub_board.display_name == "Upper Floor Panel"

    # E-100 floorplan SVG shows custom DB code + custom circuit tag
    fp_svg = render_floorplan_svg(out)
    assert "KP-MAIN" in fp_svg
    assert "L1-DAY" in fp_svg

    # E-204 Board Designs SVG & DXF
    e204_svg = render_board_designs_svg(design)
    assert "KP-MAIN" in e204_svg
    assert "Villa Master Panel" in e204_svg
    assert "YP-1F" in e204_svg
    assert "Upper Floor Panel" in e204_svg
    assert "L1-DAY" in e204_svg
    # Custom circuit description must be preserved verbatim even in EL mode!
    assert "Feature Living Lights Custom" in e204_svg
    # Parent board label on sub-board card uses parent's custom short_label
    assert "KP-MAIN" in e204_svg

    e204_dxf_txt = _dxf_texts(render_board_designs_dxf(design))
    assert "KP-MAIN" in e204_dxf_txt
    assert "YP-1F" in e204_dxf_txt
    assert "L1-DAY" in e204_dxf_txt

    # E-201 Master SLD, Per-Board SLD, and SLD DXF
    import re

    sld_svg = render_sld_svg(design)
    sld_visible = " ".join(re.sub(r"<[^>]+>", " ", sld_svg).split())
    assert "KP-MAIN" in sld_svg
    assert "Villa Master Panel" in sld_svg
    assert "YP-1F" in sld_svg
    assert "L1-DAY" in sld_svg
    assert "Feature Living Lights Custom" in sld_visible

    sub_sld_svg = render_board_sld_svg(design, sub_id)
    assert "YP-1F" in sub_sld_svg
    assert "KP-MAIN" in sub_sld_svg

    sld_dxf_txt = _dxf_texts(render_sld_dxf(design))
    assert "KP-MAIN" in sld_dxf_txt
    assert "YP-1F" in sld_dxf_txt
    assert "L1-DAY" in sld_dxf_txt

    # E-202 Riser SVG & DXF
    riser_svg = render_riser_and_db_svg(design)
    assert "KP-MAIN" in riser_svg
    assert "YP-1F" in riser_svg
    riser_dxf_txt = _dxf_texts(render_riser_and_db_dxf(design))
    assert "KP-MAIN" in riser_dxf_txt
    assert "YP-1F" in riser_dxf_txt

    # Floorplan DXF
    fp_dxf_txt = _dxf_texts(render_electrical_layout_dxf(out))
    assert "KP-MAIN" in fp_dxf_txt

    # Calculation report (MD & HTML) & XLSX export
    md = render_calc_report_md(design)
    html = render_calc_report_html(design)
    assert "KP-MAIN" in md and "YP-1F" in md and "L1-DAY" in md
    assert "KP-MAIN" in html and "YP-1F" in html and "L1-DAY" in html

    xlsx_path = tmp_path / "custom_labels.xlsx"
    export_load_schedule_xlsx(design, xlsx_path, spatial=out.spatial)
    assert xlsx_path.exists() and xlsx_path.stat().st_size > 2000


def test_device_and_room_custom_labels_on_floorplan_and_s6_cache_parity() -> None:
    """Renaming floorplan items (icon & badge devices) and rooms updates SVG/DXF/lumen_checks,
    preserves custom text verbatim in EL mode, and has bit-exact S6 cache parity."""
    building = build_cyprus_villa_pv_ev_model()
    base = run_phase2_pipeline(building)

    # Pick an icon device (SOCKET_TWIN or LUMINAIRE) and a badge device (e.g. SPLIT_AC / FCU)
    icon_dev = next(
        d
        for d in base.spatial.devices
        if d.device_type in (DeviceType.SOCKET_TWIN, DeviceType.LUMINAIRE, DeviceType.SWITCH)
    )
    badge_dev = next(
        d
        for d in base.spatial.devices
        if d.device_type
        not in (
            DeviceType.SOCKET_TWIN,
            DeviceType.LUMINAIRE,
            DeviceType.SWITCH,
            DeviceType.DIMMER_SWITCH,
            DeviceType.PENDANT_LIGHT,
            DeviceType.WALL_SCONCE,
        )
    )
    target_room = base.design.building.rooms[0]

    overrides = DesignOverrides(
        report_language=ReportLanguage.EL,
        room_label_overrides={target_room.id: "Master Lounge Custom"},
        device_label_overrides={
            icon_dev.device_id: "TV-SKT-1",
            badge_dev.device_id: "AC-MASTER-CUSTOM",
        },
    )

    # Warm session cache with baseline first, then run S6 cache replay vs uncached
    _ = run_phase2_pipeline(
        building,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
        use_cache=True,
    )
    cached = run_phase2_pipeline(building, overrides=overrides, use_cache=True)
    uncached = run_phase2_pipeline(building, overrides=overrides, use_cache=False)

    # Bit-exact parity between S6 cache replay and full uncached solve
    # (strip wall-clock timestamp_utc so a 1-second boundary tick cannot flake)
    cached_d = cached.design.model_dump(mode="json")
    uncached_d = uncached.design.model_dump(mode="json")
    cached_d.get("provenance", {}).pop("timestamp_utc", None)
    uncached_d.get("provenance", {}).pop("timestamp_utc", None)
    assert cached_d == uncached_d
    assert cached.spatial.model_dump(mode="json") == uncached.spatial.model_dump(mode="json")

    # Verify model updates
    rm = next(r for r in cached.design.building.rooms if r.id == target_room.id)
    assert rm.raw_label == "Master Lounge Custom"
    assert rm.label_is_custom is True

    lc = next(
        (x for x in cached.design.lumen_checks if x.room_id == target_room.id),
        None,
    )
    if lc is not None:
        assert lc.room_label == "Master Lounge Custom"

    d_icon = next(d for d in cached.spatial.devices if d.device_id == icon_dev.device_id)
    assert d_icon.label == "TV-SKT-1"
    assert d_icon.label_is_custom is True

    d_badge = next(d for d in cached.spatial.devices if d.device_id == badge_dev.device_id)
    assert d_badge.label == "AC-MASTER-CUSTOM"
    assert d_badge.label_is_custom is True

    # Verify custom room name and both device labels render on floorplan SVG (even in EL mode!)
    svg = render_floorplan_svg(cached)
    assert "Master Lounge Custom" in svg
    assert "TV-SKT-1" in svg
    assert "AC-MASTER-CUSTOM" in svg

    # Verify DXF also includes the custom room & device labels
    dxf_txt = _dxf_texts(render_electrical_layout_dxf(cached))
    assert "Master Lounge Custom" in dxf_txt
    assert "TV-SKT-1" in dxf_txt
    assert "AC-MASTER-CUSTOM" in dxf_txt
