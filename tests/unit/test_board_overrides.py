"""Comprehensive unit tests for full interactive Distribution Board Overrides (BoardOverride)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cyelec.models import BoardOverride, DesignOverrides, Point2D
from cyelec.pipeline import run_phase1_pipeline, run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_dxf, render_board_designs_svg
from cyelec.render.sld import render_sld_svg
from cyelec.synth.benchmarks import (
    build_cyprus_2storey_villa_model,
    build_cyprus_villa_pv_ev_model,
)


def build_apartment_3bed_model():
    return build_cyprus_villa_pv_ev_model()


def build_villa_2storey_model():
    return build_cyprus_2storey_villa_model()


def test_board_override_schema_validation() -> None:
    """BoardOverride enforces strict extra='forbid' and realistic IEC/BS 7671 bounds."""
    ov = BoardOverride(
        display_name="Kitchen & Utility Panel",
        floor="GF",
        modules_per_row=24,
        min_rows=4,
        ip_rating="IP65",
        mounting="surface",
        min_spare_pct=30.0,
        protection_mode="rccb_mcb",
        main_isolator_a=125,
        spd_mode="type_1_2",
        is_three_phase=True,
        submain_length_m=18.5,
        installation_method="C",
        conductor_material="copper",
        insulation_type="xlpe_90c",
        submain_breaker_in_a=80,
        submain_cable_mm2=25.0,
        circuit_order=["C3", "C1"],
        location_mm=Point2D(x_mm=1500.0, y_mm=2200.0),
    )
    assert ov.modules_per_row == 24
    assert ov.ip_rating == "IP65"

    with pytest.raises(ValidationError):
        BoardOverride(unknown_field="boom")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        BoardOverride(modules_per_row=16)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        BoardOverride(main_isolator_a=10)


def test_single_board_enclosure_protection_spd_and_ordering_overrides() -> None:
    """Overriding main DB1 updates DIN rails, IP/mounting, isolator, SPD, BOQ & E-204 SVG/DXF."""
    building = build_apartment_3bed_model()
    baseline = run_phase1_pipeline(building)
    db_id = building.db_anchor.id
    l1_ckts = [
        c.spec.circuit_id
        for c in baseline.circuits
        if not c.spec.is_three_phase and c.phase.value == "L1"
    ]
    assert len(l1_ckts) >= 2
    reversed_l1 = list(reversed(l1_ckts))

    overrides = DesignOverrides(
        board_overrides={
            db_id: BoardOverride(
                display_name="Apartment Main Panel",
                modules_per_row=24,
                min_rows=5,
                ip_rating="IP55",
                mounting="surface",
                min_spare_pct=30.0,
                protection_mode="rccb_mcb",
                main_isolator_a=100,
                spd_mode="type_1_2",
                circuit_order=reversed_l1,
            )
        }
    )
    res = run_phase1_pipeline(building, overrides=overrides)
    brd = next(b for b in res.din_rail_boards if b.board_id == db_id)

    assert brd.display_name == "Apartment Main Panel"
    assert len(brd.rows) >= 5
    assert all(r.modules_capacity == 24 for r in brd.rows)
    assert brd.ip_rating == "IP55 / IK08"
    assert "Surface-Mounted" in brd.enclosure_spec
    assert brd.spare_pct >= 30.0

    # Isolator 100A and SPD Type 1+2
    all_slots = [sl for r in brd.rows for sl in r.slots]
    q0 = next(sl for sl in all_slots if sl.code == "Q0")
    assert q0.rating_a == 100
    spd = next(sl for sl in all_slots if sl.kind == "spd")
    assert "1+2" in spd.label

    # Per-board RCCB + MCB protection mode applied to both circuits & DIN slots
    assert any(sl.kind == "phase_rccb" for sl in all_slots)
    assert any("MCB (via F-" in c.device_label for c in res.circuits)

    # Explicit DIN circuit_order respected within MCB group (dedicated RCBOs stay upstream of F-L1)
    l1_mcb_cids = [
        sl.circuit_id
        for r in brd.rows
        if r.rail_phase == "L1"
        for sl in r.slots
        if sl.kind == "mcb" and sl.circuit_id in set(l1_ckts)
    ]
    expected_mcb_order = [cid for cid in reversed_l1 if cid in set(l1_mcb_cids)]
    assert len(l1_mcb_cids) >= 2
    assert l1_mcb_cids == expected_mcb_order

    # And in full RCBO mode, ALL L1 circuits follow exact circuit_order end-to-end
    res_rcbo = run_phase1_pipeline(
        building,
        overrides=DesignOverrides(
            board_overrides={
                db_id: BoardOverride(protection_mode="rcbo", circuit_order=reversed_l1)
            }
        ),
    )
    brd_rcbo = next(b for b in res_rcbo.din_rail_boards if b.board_id == db_id)
    l1_rcbo_cids = [
        sl.circuit_id
        for r in brd_rcbo.rows
        if r.rail_phase == "L1"
        for sl in r.slots
        if sl.circuit_id in set(l1_ckts)
    ]
    assert l1_rcbo_cids == reversed_l1

    # BOQ reflects IP55 surface-mounted board, 100A isolator, Type 1+2 SPD
    assert res.boq is not None
    sw_descs = " | ".join(
        it.description_en for it in res.boq.items if it.category == "Switchgear"
    )
    assert "IP55" in sw_descs
    assert "surface-mounted" in sw_descs
    assert "100 A" in sw_descs
    assert "SPD Type 1+2" in sw_descs

    # Interactive E-204 SVG & DXF carry display_name and clickable data-* hooks
    e204_svg = render_board_designs_svg(res)
    assert f'data-board-id="{db_id}"' in e204_svg
    assert f'data-circuit-id="{reversed_l1[0]}"' in e204_svg
    assert "Apartment Main Panel" in e204_svg

    dxf_doc = render_board_designs_dxf(res)
    dxf_texts = [e.dxf.text for e in dxf_doc.modelspace().query("TEXT")]
    assert any("Apartment Main Panel" in txt for txt in dxf_texts)


def test_spd_none_and_undersized_isolator_emit_bs7671_warnings() -> None:
    """Disabling SPD or undersizing main isolator removes SPD and emits BS 7671 warnings."""
    building = build_apartment_3bed_model()
    db_id = building.db_anchor.id
    res = run_phase1_pipeline(
        building,
        overrides=DesignOverrides(
            board_overrides={
                db_id: BoardOverride(
                    spd_mode="none",
                    main_isolator_a=32,
                )
            }
        ),
    )
    brd = next(b for b in res.din_rail_boards if b.board_id == db_id)
    assert not any(sl.kind == "spd" for r in brd.rows for sl in r.slots)

    flag_codes = {f.code for f in res.review_flags}
    assert "BOARD_SPD_DISABLED_WARNING" in flag_codes
    assert "BOARD_ISOLATOR_UNDERSIZED_WARNING" in flag_codes


def test_multifloor_subboard_feeder_overrides_per_board_protection_and_relocation() -> None:
    """Sub-board feeder overrides, per-board protection split, and floorplan relocation work E2E."""
    building = build_villa_2storey_model()
    baseline = run_phase2_pipeline(building)
    assert len(baseline.design.sub_mains) >= 2
    target_sb = baseline.design.sub_mains[0].board_id
    other_sb = baseline.design.sub_mains[1].board_id

    orig_sb_spec = next(sb for sb in building.sub_boards if sb.board_id == target_sb)
    moved_pt = Point2D(
        x_mm=round(orig_sb_spec.location_mm.x_mm + 2400.0, 1),
        y_mm=round(orig_sb_spec.location_mm.y_mm + 1200.0, 1),
    )

    overrides = DesignOverrides(
        board_overrides={
            target_sb: BoardOverride(
                display_name="Ground Floor Sub-Panel",
                protection_mode="rccb_mcb",
                ip_rating="IP65",
                spd_mode="type_2",
                submain_length_m=28.0,
                installation_method="E",
                conductor_material="aluminium",
                insulation_type="xlpe_90c",
                submain_breaker_in_a=80,
                submain_cable_mm2=25.0,
                location_mm=moved_pt,
            ),
            other_sb: BoardOverride(
                protection_mode="rcbo",
            ),
        }
    )

    # Verify both uncached AND incremental cached execution produce identical boards
    uncached = run_phase2_pipeline(building, overrides=overrides, use_cache=False)
    _ = run_phase2_pipeline(building, use_cache=True)
    cached = run_phase2_pipeline(building, overrides=overrides, use_cache=True)

    for res in (uncached, cached):
        sm = next(s for s in res.design.sub_mains if s.board_id == target_sb)
        assert sm.length_m == 28.0
        assert sm.installation_method == "E"
        assert sm.conductor_material == "aluminium"
        assert sm.insulation_type == "xlpe_90c"
        assert sm.breaker_in_a == 80
        assert sm.cable_mm2 == 25.0

        # Moved sub-board location propagated into solved building model
        sb_model = next(sb for sb in res.design.building.sub_boards if sb.board_id == target_sb)
        assert sb_model.location_mm == moved_pt

        # Per-board protection split: target_sb uses RCCB+MCB, other_sb stays RCBO
        brd_target = next(b for b in res.design.din_rail_boards if b.board_id == target_sb)
        brd_other = next(b for b in res.design.din_rail_boards if b.board_id == other_sb)
        assert brd_target.display_name == "Ground Floor Sub-Panel"
        assert brd_target.ip_rating == "IP65 / IK09"
        assert any(sl.kind == "spd" for r in brd_target.rows for sl in r.slots)
        assert any(sl.kind == "phase_rccb" for r in brd_target.rows for sl in r.slots)
        assert not any(sl.kind == "phase_rccb" for r in brd_other.rows for sl in r.slots)

    # SLD SVG carries clickable data-board-id on sub-boards
    sld_svg = render_sld_svg(uncached.design)
    assert f'data-board-id="{target_sb}"' in sld_svg
    assert uncached.spatial.total_conduit_m == cached.spatial.total_conduit_m


def test_undersized_submain_breaker_and_cable_overrides_trigger_bs7671_flags() -> None:
    """Forcing an undersized sub-main breaker or cable emits BS 7671 safety flags."""
    building = build_villa_2storey_model()
    target_sb = building.sub_boards[0].board_id
    res = run_phase1_pipeline(
        building,
        overrides=DesignOverrides(
            board_overrides={
                target_sb: BoardOverride(
                    submain_breaker_in_a=16,
                    submain_cable_mm2=1.5,
                )
            }
        ),
    )
    sm = next(s for s in res.sub_mains if s.board_id == target_sb)
    assert sm.breaker_in_a == 16
    assert sm.cable_mm2 == 1.5
    sm_codes = {f.code for f in sm.flags}
    assert "SUBMAIN_BREAKER_UNDERSIZED" in sm_codes
    assert not sm.thermal_pass or "SUBMAIN_VD_OVERRIDE_EXCEEDED" in sm_codes
