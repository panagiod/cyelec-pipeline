"""Unit & integration tests for true Cyprus per-phase DIN-rail board layouts and RCBO/MCB modes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from cyelec.api.app import create_app
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import (
    DesignOverrides,
    ReportLanguage,
    ResidentialSystemsBrief,
)
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_dxf, render_board_designs_svg
from cyelec.render.eac_forms import render_eac_application_form_html
from cyelec.render.label_layout import count_svg_text_bbox_overlaps
from cyelec.render.riser_dxf import render_riser_and_db_svg
from cyelec.render.sld import render_sld_svg
from cyelec.synth.benchmarks import BenchmarkTemplate, generate_benchmark_dxf


def _small_1p_landlord_board() -> BuildingModel:
    """Construct a compact 1-phase Cyprus common-area supply (<9.2 kVA, 1x40A)."""
    rooms = [
        Room(
            id="R1",
            raw_label="Entrance Lobby",
            normalized_type=RoomType.CORRIDOR,
            polygon_mm=[
                Point2D(x_mm=0.0, y_mm=0.0),
                Point2D(x_mm=5000.0, y_mm=0.0),
                Point2D(x_mm=5000.0, y_mm=4000.0),
                Point2D(x_mm=0.0, y_mm=4000.0),
            ],
            area_m2=20.0,
        ),
        Room(
            id="R2",
            raw_label="Stairwell",
            normalized_type=RoomType.STAIRWELL,
            polygon_mm=[
                Point2D(x_mm=5000.0, y_mm=0.0),
                Point2D(x_mm=8000.0, y_mm=0.0),
                Point2D(x_mm=8000.0, y_mm=4000.0),
                Point2D(x_mm=5000.0, y_mm=4000.0),
            ],
            area_m2=12.0,
        ),
    ]
    return BuildingModel(
        project_name="Cyprus 1P Common Area Board Test",
        building_type=BuildingType.COMMON_AREA_SMALL,
        total_floor_area_m2=32.0,
        rooms=rooms,
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=500.0, y_mm=500.0)),
        pv_capacity_kva=0.0,
        ev_charger_kw=0.0,
    )


def test_villa_per_phase_rails_rcbo_vs_rccb_mcb_and_boq_savings() -> None:
    """Verify authentic MAIN/3P + L1 + L2 + L3 DIN rails in both RCBO and RCCB+MCB modes."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.VILLA_PV_EV)

    p2_rcbo = run_phase2_pipeline(
        bldg,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(final_circuit_protection="rcbo")
        ),
    )
    p2_mcb = run_phase2_pipeline(
        bldg,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(final_circuit_protection="rccb_mcb")
        ),
    )

    # 1. Both modes organize 3P DB1 onto MAIN/3P, L1, L2, L3 rails
    db_rcbo = p2_rcbo.design.din_rail_boards[0]
    db_mcb = p2_mcb.design.din_rail_boards[0]
    assert [r.rail_label for r in db_rcbo.rows[:4]] == ["MAIN / 3P", "L1", "L2", "L3"]
    assert [r.rail_label for r in db_mcb.rows[:4]] == ["MAIN / 3P", "L1", "L2", "L3"]

    # 2. RCBO mode: Q-L1/Q-L2/Q-L3 2P phase switches + 2M RCBOs on every phase rail
    rcbo_slots = [sl for r in db_rcbo.rows for sl in r.slots]
    assert [sl.code for sl in rcbo_slots if sl.kind == "phase_switch"] == ["Q-L1", "Q-L2", "Q-L3"]
    assert not any(sl.kind == "phase_rccb" for sl in rcbo_slots)
    assert not any(sl.kind == "mcb" for sl in rcbo_slots)
    assert all(sl.width_m == 2 for sl in rcbo_slots if sl.kind == "phase_switch")
    for ph in ("L1", "L2", "L3"):
        row = next(r for r in db_rcbo.rows if r.rail_label == ph)
        assert row.slots[0].code == f"Q-{ph}"
        assert all(sl.phase == ph for sl in row.slots if sl.kind != "spare")

    # 3. RCCB+MCB mode: Q-L1/L2/L3 phase switches + dedicated RCBOs + F-L1/L2/L3 RCCBs + 1M MCBs
    mcb_slots = [sl for r in db_mcb.rows for sl in r.slots]
    assert [sl.code for sl in mcb_slots if sl.kind == "phase_switch"] == ["Q-L1", "Q-L2", "Q-L3"]
    assert [sl.code for sl in mcb_slots if sl.kind == "phase_rccb"] == ["F-L1", "F-L2", "F-L3"]
    mcb_circuit_slots = [sl for sl in mcb_slots if sl.kind == "mcb"]
    ded_rcbo_slots = [sl for sl in mcb_slots if sl.kind == "rcbo"]
    assert len(mcb_circuit_slots) >= 15
    assert all(sl.width_m == 1 for sl in mcb_circuit_slots)

    ded_descs = {
        c.spec.description.lower()
        for c in p2_mcb.design.circuits
        if c.spec.circuit_id in {sl.circuit_id for sl in ded_rcbo_slots}
    }
    assert any("ev charger" in desc for desc in ded_descs)
    assert any("smoke" in desc for desc in ded_descs)

    # Every phase rail starts with Q-Lx, followed by dedicated RCBOs, then F-Lx, then group MCBs
    for ph in ("L1", "L2", "L3"):
        row = next(r for r in db_mcb.rows if r.rail_label == ph)
        assert row.slots[0].code == f"Q-{ph}" and row.slots[0].kind == "phase_switch"
        rccb_idx = next(i for i, sl in enumerate(row.slots) if sl.kind == "phase_rccb")
        assert rccb_idx >= 1
        for i, sl in enumerate(row.slots):
            if sl.kind == "rcbo":
                assert 0 < i < rccb_idx, (
                    f"Dedicated RCBO {sl.code} must sit between Q-{ph} and F-{ph}"
                )
            elif sl.kind == "mcb":
                assert i > rccb_idx, f"Group MCB {sl.code} must sit downstream of F-{ph}"

    # 4. Compact enclosure & genuine BOQ cost savings in RCCB+MCB mode
    assert db_mcb.total_modules_used < db_rcbo.total_modules_used
    assert p2_rcbo.design.boq is not None and p2_mcb.design.boq is not None
    assert p2_mcb.design.boq.subtotal_eur < p2_rcbo.design.boq.subtotal_eur - 200.0
    rcbo_boq_descs = " ".join(it.description_en for it in p2_rcbo.design.boq.items)
    mcb_boq_descs = " ".join(it.description_en for it in p2_mcb.design.boq.items)
    assert "Per-Phase Group Switch-Disconnector 2P" in rcbo_boq_descs
    assert "Per-Phase Group Switch-Disconnector 2P" in mcb_boq_descs
    assert "Per-Phase Group RCCB 2P 30 mA Type A" in mcb_boq_descs

    # 5. Review flag & cross-sheet parity (E-201, E-202, E-204 SVG/DXF, HMY 58.18-1)
    assert any(f.code == "EAC_SPLIT_PHASE_RCCB_MCB_MODE" for f in p2_mcb.design.review_flags)

    e204_rcbo = render_board_designs_svg(p2_rcbo)
    e204_mcb = render_board_designs_svg(p2_mcb)
    assert count_svg_text_bbox_overlaps(e204_rcbo) == 0
    assert count_svg_text_bbox_overlaps(e204_mcb) == 0
    assert "Q-L1" in e204_rcbo and "Q-L2" in e204_rcbo and "Q-L3" in e204_rcbo
    assert "Q-L1" in e204_mcb and "Q-L2" in e204_mcb and "Q-L3" in e204_mcb
    assert "F-L1" in e204_mcb and "F-L2" in e204_mcb and "F-L3" in e204_mcb

    dxf_mcb = render_board_designs_dxf(p2_mcb)
    dxf_texts = {e.dxf.text for e in dxf_mcb.modelspace().query("TEXT")}
    assert {"Q-L1", "Q-L2", "Q-L3", "F-L1", "F-L2", "F-L3"} <= dxf_texts
    assert any("R2 L1" in txt for txt in dxf_texts)

    sld_rcbo = render_sld_svg(p2_rcbo.design)
    sld_mcb = render_sld_svg(p2_mcb.design)
    assert "PER-PHASE ISOLATORS: Q-L1/L2/L3" in sld_rcbo
    assert "PER-PHASE Q-L1/L2/L3 + F-L1/L2/L3" in sld_mcb
    assert "MCB (F-L1)" in sld_mcb

    riser_mcb = render_riser_and_db_svg(p2_mcb)
    assert "[L1]" in riser_mcb and "[L2]" in riser_mcb and "[L3]" in riser_mcb

    form_rcbo = render_eac_application_form_html(p2_rcbo)
    form_mcb = render_eac_application_form_html(p2_mcb)
    assert "Q-L1/Q-L2/Q-L3" in form_rcbo
    assert "Q-L1/Q-L2/Q-L3" in form_mcb
    assert "F-L1/F-L2/F-L3" in form_mcb
    assert "MCB (RCCB)" in form_mcb


def test_multifloor_and_commercial_per_phase_boards_skip_empty_1p_rails() -> None:
    """Secondary 1P+3P boards get L1/L2/L3 rails; pure-3P MDB1/SDB-HVAC stay compact 3P."""
    villa2 = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY)
    p2_v2 = run_phase2_pipeline(
        villa2,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(final_circuit_protection="rccb_mcb")
        ),
    )
    by_id_v2 = {b.board_id: b for b in p2_v2.design.din_rail_boards}
    assert all(r.rail_label not in ("L1", "L2", "L3") for r in by_id_v2["MDB"].rows)
    assert [r.rail_label for r in by_id_v2["DB-GF"].rows[:4]] == ["MAIN / 3P", "L1", "L2", "L3"]
    assert [r.rail_label for r in by_id_v2["DB-1F"].rows[:4]] == ["MAIN / 3P", "L1", "L2", "L3"]
    assert count_svg_text_bbox_overlaps(render_board_designs_svg(p2_v2)) == 0

    office = generate_benchmark_dxf(BenchmarkTemplate.COMMERCIAL_OFFICE)
    p2_off = run_phase2_pipeline(
        office,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(final_circuit_protection="rccb_mcb")
        ),
    )
    by_id_off = {b.board_id: b for b in p2_off.design.din_rail_boards}
    assert all(r.rail_label not in ("L1", "L2", "L3") for r in by_id_off["MDB1"].rows)
    assert all(r.rail_label not in ("L1", "L2", "L3") for r in by_id_off["SDB-HVAC"].rows)
    assert [r.rail_label for r in by_id_off["SDB-LP"].rows[:4]] == ["MAIN / 3P", "L1", "L2", "L3"]
    # Commercial safety circuits on SDB-LP stay dedicated RCBOs
    lp_ded_ids = {
        sl.circuit_id for r in by_id_off["SDB-LP"].rows for sl in r.slots if sl.kind == "rcbo"
    }
    lp_ded_descs = {
        c.spec.description.lower()
        for c in p2_off.design.circuits
        if c.spec.circuit_id in lp_ded_ids
    }
    assert any("fire alarm" in d for d in lp_ded_descs)
    assert any("emergency" in d for d in lp_ded_descs)
    assert any("ups" in d for d in lp_ded_descs)
    assert count_svg_text_bbox_overlaps(render_board_designs_svg(p2_off)) == 0


def test_single_phase_board_supports_rcbo_and_rccb_mcb_modes() -> None:
    """Single-phase 1x40A board uses MAIN + L1 rails with F-L1 RCCB only in rccb_mcb mode."""
    studio = _small_1p_landlord_board()
    p2_rcbo = run_phase2_pipeline(
        studio,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(
                final_circuit_protection="rcbo",
                include_site_works=False,
                include_elv=False,
                include_electric_shutters=False,
                include_water_pumps=False,
                include_gate_motor=False,
                include_kitchen_fcus=False,
            )
        ),
    )
    p2_mcb = run_phase2_pipeline(
        studio,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(
                final_circuit_protection="rccb_mcb",
                include_site_works=False,
                include_elv=False,
                include_electric_shutters=False,
                include_water_pumps=False,
                include_gate_motor=False,
                include_kitchen_fcus=False,
            )
        ),
    )
    assert p2_rcbo.design.eac_compliance.supply_phases == 1
    assert p2_mcb.design.eac_compliance.supply_phases == 1

    rcbo_slots = [sl for r in p2_rcbo.design.din_rail_boards[0].rows for sl in r.slots]
    mcb_slots = [sl for r in p2_mcb.design.din_rail_boards[0].rows for sl in r.slots]
    assert not any(sl.kind in ("phase_switch", "phase_rccb") for sl in rcbo_slots)
    assert [sl.code for sl in mcb_slots if sl.kind == "phase_rccb"] == ["F-L1"]
    assert any(sl.kind == "mcb" for sl in mcb_slots)
    assert "GROUP RCCB: F-L1" in render_sld_svg(p2_mcb.design)


def test_greek_el_localization_and_workbench_ui_selector() -> None:
    """Verify EL localized drawings and EN/EL workbench #boardProtMode selector + API solve."""
    bldg = generate_benchmark_dxf(BenchmarkTemplate.VILLA_PV_EV)
    p2_el = run_phase2_pipeline(
        bldg,
        overrides=DesignOverrides(
            report_language=ReportLanguage.EL,
            residential_brief=ResidentialSystemsBrief(final_circuit_protection="rccb_mcb"),
        ),
    )
    e204_el = render_board_designs_svg(p2_el)
    sld_el = render_sld_svg(p2_el.design)
    assert count_svg_text_bbox_overlaps(e204_el) == 0
    assert "Διακ." in e204_el and "ΔΔΕ" in e204_el
    assert "ΑΝΑ ΦΑΣΗ: Q-L1/L2/L3 + F-L1/L2/L3" in sld_el

    from tests.spa_helpers import fetch_spa_bundle

    client = TestClient(create_app())
    en_spa = fetch_spa_bundle(client, "/")
    el_spa = fetch_spa_bundle(client, "/el")
    assert en_spa.config["uiLang"] == "en"
    assert el_spa.config["uiLang"] == "el"
    assert "boardProtMode" in en_spa.js
    assert "rccb_mcb" in en_spa.js
    assert "Αρχιτεκτονική Πίνακα (Ράγες ανά Φάση · RCBO ή MCB)" in el_spa.js
    assert "Διακόπτες Φάσης (Q-L1/L2/L3) + ΔΔΕ 30mA (F-L1/L2/L3) + MCB 1P" in el_spa.js

    resp_mcb = client.post(
        "/v1/solve/benchmark/villa_pv_ev",
        json={"residential_brief": {"final_circuit_protection": "rccb_mcb"}},
    )
    assert resp_mcb.status_code == 200
    body = resp_mcb.json()
    assert "Q-L1" in body["boards_svg"] and "F-L1" in body["boards_svg"]
    assert "MCB (F-L1)" in body["sld_svg"]
