"""Tests for Module A (Exterior Lighting & IP65 Power) and Module B (Cyprus Apartment Block).

Verifies:
- BS 7671 Sec. 714 & Reg. 411.3.3 exterior lighting & IP65 power across ALL whole buildings
  (commercial office, detached villa, and multi-unit apartment block)
- EN 12464-2 exterior illuminance check (EXT-SITE >= 20 lx) & BS 5266-1 Cl. 5.2.8 exit light
- Room taxonomy separation (parking_pilotis, underground_garage, common_lobby, meter_room)
- Auto-inference of BuildingType.APARTMENT_BLOCK
- Full EN 81-20 3-circuit lift package, communal staircase timer KT1 + PB-T, Grade A FACP/MCP/SND
- Residential plant room water booster pumps (& 4-storey fire booster, never 22 kW chiller)
- Underground garage CO/NO2 jet-fan extraction & stormwater/sewage sump pump
- EU EPBD Dynamic Load Managed DB-EV secondary board + EAC Central Meter Bank (EN & EL Greek)
"""

from __future__ import annotations

import pytest

from cyelec.ingest.dxf.geometry import _infer_building_type
from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    Point2D,
    Room,
    RoomType,
    WallSegment,
)
from cyelec.models.electrical import (
    CircuitCategory,
    DesignOverrides,
    ReportLanguage,
    ResidentialSystemsBrief,
)
from cyelec.models.spatial import DeviceType
from cyelec.pipeline import run_phase2_pipeline
from cyelec.render.board_designs import render_board_designs_svg
from cyelec.render.eac_forms import build_eac_application_rows
from cyelec.render.riser_dxf import render_riser_and_db_dxf, render_riser_and_db_svg
from cyelec.render.site_plan_dxf import render_site_plan_dxf, render_site_plan_svg
from cyelec.standards_loader import load_standards
from cyelec.synth._geom import rect_area_m2, rect_poly
from cyelec.synth.benchmarks import generate_benchmark_dxf


def _classify(raw_label: str) -> RoomType:
    """Match a room label using room_templates.yaml aliases (same logic as ingest)."""
    bundle = load_standards()
    norm = raw_label.strip().lower()
    for rtype, tmpl in bundle.room_templates.rooms.items():
        if norm in {a.lower() for a in tmpl.aliases_en} or norm in {
            a.lower() for a in tmpl.aliases_el
        }:
            return rtype
    raise AssertionError(f"Unmatched room label: {raw_label!r}")


# =============================================================================
# MODULE A — EXTERIOR LIGHTING & DEDICATED IP65 POWER (ALL WHOLE BUILDINGS)
# =============================================================================


@pytest.mark.parametrize(
    "template",
    [
        BenchmarkTemplate.COMMERCIAL_OFFICE,
        BenchmarkTemplate.VILLA_PV_EV,
        BenchmarkTemplate.VILLA_2STOREY,
        BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS,
    ],
)
def test_module_a_exterior_lighting_and_ip65_power_on_all_whole_buildings(
    template: BenchmarkTemplate,
) -> None:
    """Every whole building receives Sec. 714 exterior lighting, IP65 sockets, TWL & EN 12464-2."""
    model = generate_benchmark_dxf(template)
    res = run_phase2_pipeline(model)
    d = res.design
    sp = res.spatial

    # 1. Exterior lighting circuit with 45°C Cyprus outdoor derating & photocell/astro timer
    ext_light_circs = [
        c
        for c in d.circuits
        if c.spec.category == CircuitCategory.LIGHTING
        and (
            "photocell" in c.spec.description.lower()
            or "astro timer" in c.spec.description.lower()
        )
    ]
    assert len(ext_light_circs) == 1, f"{template.value} missing exterior lighting circuit"
    assert ext_light_circs[0].spec.ambient_temp_c == 45
    assert ext_light_circs[0].spec.rcd_protected is True

    # 2. Dedicated 30 mA RCBO exterior / outdoor IP65 socket radial (45°C)
    ext_sock_circs = [
        c
        for c in d.circuits
        if c.spec.category == CircuitCategory.SOCKET_RADIAL
        and (
            "outdoor" in c.spec.description.lower()
            or "external weatherproof ip65" in c.spec.description.lower()
        )
    ]
    assert ext_sock_circs, f"{template.value} missing dedicated 30 mA IP65 outdoor socket circuit"
    assert all(c.spec.rcd_protected and c.spec.rcd_idn_ma == 30 for c in ext_sock_circs)
    assert any(c.spec.ambient_temp_c == 45 for c in ext_sock_circs)

    # 3. Placed exterior fixtures: facade lights, IP65 sockets, bollards, final-exit emergency
    facade_lights = [x for x in sp.devices if x.device_type == DeviceType.EXTERIOR_FACADE_LIGHT]
    ext_sockets = [x for x in sp.devices if x.device_type == DeviceType.EXTERIOR_SOCKET_IP65]
    bollards = [x for x in sp.devices if x.device_type == DeviceType.GARDEN_BOLLARD]
    final_exit_em = [
        x
        for x in sp.devices
        if x.device_type == DeviceType.EMERGENCY_LUMINAIRE and "final-exit" in x.label.lower()
    ]
    assert len(facade_lights) >= 3
    assert all(x.ip_rating == "IP65" for x in facade_lights)
    assert len(ext_sockets) >= 2
    assert all(x.ip_rating == "IP65" for x in ext_sockets)
    assert len(bollards) >= 4
    if template != BenchmarkTemplate.VILLA_PV_EV:
        assert len(final_exit_em) >= 1
        assert all(x.ip_rating == "IP65" for x in final_exit_em)

    # 4. Astronomical Timeclock / Photocell DIN module TWL exists on a distribution board
    all_slots = [
        sl for brd in d.din_rail_boards for row in brd.rows for sl in row.slots
    ]
    assert any(sl.code == "TWL" and sl.kind == "timer" for sl in all_slots)

    # 5. EN 12464-2 Exterior Perimeter Photometric Check (EXT-SITE, >= 20 lx)
    ext_photo = next((p for p in d.lumen_checks if p.room_id == "EXT-SITE"), None)
    assert ext_photo is not None
    assert ext_photo.target_lux == 20
    assert ext_photo.achieved_lux >= 20.0
    assert ext_photo.compliant is True

    # 6. E-104 Site Plan & BOQ itemization
    site_svg = render_site_plan_svg(res)
    assert "EN 12464-2" in site_svg
    assert "IP65" in site_svg
    boq_descs = " ".join(item.description_en for item in d.boq.items)
    assert "Exterior Facade" in boq_descs
    assert "Exterior Socket" in boq_descs
    assert "Astronomical Timeclock" in boq_descs
    assert "Underground EAC Supply Trench" in boq_descs


def test_module_a_toggle_off_and_single_apartment_scope() -> None:
    """Disabling include_exterior_power_lighting suppresses Module A; single flat stays scoped."""
    villa = generate_benchmark_dxf(BenchmarkTemplate.VILLA_PV_EV)
    res_off = run_phase2_pipeline(
        villa,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(include_exterior_power_lighting=False)
        ),
    )
    assert not any(
        x.device_type == DeviceType.EXTERIOR_FACADE_LIGHT for x in res_off.spatial.devices
    )
    assert not any(
        x.device_type == DeviceType.EXTERIOR_SOCKET_IP65 for x in res_off.spatial.devices
    )
    assert not any(
        c.spec.category == CircuitCategory.LIGHTING
        and ("facade" in c.spec.description.lower() or "garden" in c.spec.description.lower())
        for c in res_off.design.circuits
    )

    # Single apartment unit does NOT get whole-building street trenching or perimeter floodlights
    apt = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
    res_apt = run_phase2_pipeline(apt)
    assert not any(
        x.device_type == DeviceType.EXTERIOR_FACADE_LIGHT for x in res_apt.spatial.devices
    )
    assert not any(
        "Underground EAC Supply Trench" in it.description_en for it in res_apt.design.boq.items
    )


# =============================================================================
# MODULE B — CYPRUS MULTI-UNIT APARTMENT BLOCK (ΠΟΛΥΚΑΤΟΙΚΙΑ)
# =============================================================================


def test_module_b_room_taxonomy_and_building_type_inference() -> None:
    """EN/EL parking, lobby, and meter room aliases classify cleanly (never storage/plant)."""
    assert _classify("ΠΥΛΩΤΗ") == RoomType.PARKING_PILOTIS
    assert _classify("Covered Parking") == RoomType.PARKING_PILOTIS
    assert _classify("Carport") == RoomType.PARKING_PILOTIS
    assert _classify("ΧΩΡΟΣ ΣΤΑΘΜΕΥΣΗΣ") == RoomType.PARKING_PILOTIS

    assert _classify("ΥΠΟΓΕΙΟ ΓΚΑΡΑΖ") == RoomType.UNDERGROUND_GARAGE
    assert _classify("Underground Parking") == RoomType.UNDERGROUND_GARAGE
    assert _classify("Garage") == RoomType.UNDERGROUND_GARAGE

    assert _classify("ΚΟΙΝΟΧΡΗΣΤΟΣ ΧΩΡΟΣ") == RoomType.COMMON_LOBBY
    assert _classify("Common Area") == RoomType.COMMON_LOBBY
    assert _classify("Lift Lobby") == RoomType.COMMON_LOBBY
    assert _classify("ΠΛΑΤΥΣΚΑΛΟ") == RoomType.COMMON_LOBBY

    assert _classify("ΧΩΡΟΣ ΜΕΤΡΗΤΩΝ ΑΗΚ") == RoomType.METER_ROOM
    assert _classify("EAC Meter Room") == RoomType.METER_ROOM
    assert _classify("Switchroom") == RoomType.METER_ROOM

    # Auto-infer BuildingType.APARTMENT_BLOCK from communal rooms
    inferred_rooms = [
        Room(
            id="R1",
            raw_label="ΠΥΛΩΤΗ",
            normalized_type=RoomType.PARKING_PILOTIS,
            polygon_mm=rect_poly(0, 0, 10_000, 6_000),
            area_m2=60.0,
            is_outdoor=True,
        ),
        Room(
            id="R2",
            raw_label="ΕΙΣΟΔΟΣ",
            normalized_type=RoomType.COMMON_LOBBY,
            polygon_mm=rect_poly(10_000, 0, 14_000, 6_000),
            area_m2=24.0,
        ),
        Room(
            id="R3",
            raw_label="ΑΝΕΛΚΥΣΤΗΡΑΣ",
            normalized_type=RoomType.LIFT_SHAFT,
            polygon_mm=rect_poly(14_000, 0, 16_000, 3_000),
            area_m2=6.0,
        ),
        Room(
            id="R4",
            raw_label="ΧΩΡΟΣ ΜΕΤΡΗΤΩΝ ΑΗΚ",
            normalized_type=RoomType.METER_ROOM,
            polygon_mm=rect_poly(14_000, 3_000, 16_000, 6_000),
            area_m2=6.0,
        ),
    ]
    assert _infer_building_type(inferred_rooms) == BuildingType.APARTMENT_BLOCK


def test_module_b_apartment_block_full_pipeline_en_and_el() -> None:
    """Full end-to-end verification of BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS (EN + EL)."""
    model = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS)
    res = run_phase2_pipeline(model)
    d = res.design
    sp = res.spatial

    # 1. Mandatory 3-phase supply & Cyprus EAC Multi-Meter Bank architecture
    assert d.building.building_type == BuildingType.APARTMENT_BLOCK
    assert d.eac_compliance.supply_phases == 3
    board_roles = {b.board_id: b.board_role for b in d.din_rail_boards}
    assert board_roles["MDB"] == "meter_bank"
    assert board_roles["DB-COM"] == "secondary_floor"
    assert board_roles["DB-1F"] == "secondary_floor"
    assert board_roles["DB-EV"] == "secondary_ev"

    # 1b. Independent EAC multi-meter bank: M-COM sized strictly from communal load (no CT
    # landlord sub-metering of flats), flats independently metered M-101..M-106, PV on DB-COM
    bank = d.eac_compliance.eac_meter_bank
    assert bank is not None
    assert bank.communal_meter_id == "M-COM"
    assert not bank.communal_ct_metering
    assert not d.eac_compliance.ct_metering_required
    assert bank.flat_count == 6
    assert bank.pv_tied_meter_id == "M-COM"
    assert bank.building_coincident_demand_kva > bank.communal_diversified_kva
    sm_by_id = {sm.board_id: sm for sm in d.sub_mains}
    assert sm_by_id["DB-COM"].independent_eac_meter and sm_by_id["DB-COM"].eac_meter_id == "M-COM"
    assert sm_by_id["DB-1F"].independent_eac_meter and sm_by_id["DB-1F"].eac_meter_id == "M-101"
    mdb_board = next(b for b in d.din_rail_boards if b.board_id == "MDB")
    mdb_slots = [sl for row in mdb_board.rows for sl in row.slots]
    assert any(sl.code == "EAC-BUS" for sl in mdb_slots)
    assert any(sl.code == "M-COM" for sl in mdb_slots)
    assert any(sl.code == "M-101" for sl in mdb_slots)
    assert not any(sl.code == "Q-PV" for sl in mdb_slots)
    db_com_board = next(b for b in d.din_rail_boards if b.board_id == "DB-COM")
    assert any(sl.code == "Q-PV" for row in db_com_board.rows for sl in row.slots)

    # 2. Communal rooms across GF & 1F route to DB-COM; Flat 101 & immersion route to DB-1F
    db_com_rooms = {
        rid for c in d.circuits if c.spec.board_id == "DB-COM" for rid in c.spec.room_ids
    }
    assert {"R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9"}.issubset(db_com_rooms)
    wh_circ = next(c for c in d.circuits if c.spec.category == CircuitCategory.WATER_HEATER)
    assert wh_circ.spec.board_id == "DB-1F"
    # Communal board lighting uses General/Circulation labels, never residential "Night / Sleeping"
    assert not any(
        "sleeping" in c.spec.description.lower()
        for c in d.circuits
        if c.spec.board_id == "DB-COM"
    )

    # 3. Full EN 81-20 3-circuit Lift Package + Q-LIFT + Pit 13A Socket + Top-of-Shaft Smoke
    lift_circs = [c for c in d.circuits if c.spec.category == CircuitCategory.LIFT]
    assert len(lift_circs) == 3
    assert any(c.spec.is_three_phase and c.breaker_curve.value == "D" for c in lift_circs)
    assert any("shaft lighting" in c.spec.description.lower() for c in lift_circs)
    assert any("car lighting" in c.spec.description.lower() for c in lift_circs)
    assert any(x.device_type == DeviceType.LIFT_ISOLATOR_3P for x in sp.devices)
    assert any(
        x.device_type == DeviceType.SOCKET_TWIN
        and x.room_id in ("R4", "R8")
        and x.ip_rating == "IP65"
        for x in sp.devices
    )
    assert any(
        x.device_type == DeviceType.SMOKE_DETECTOR and x.room_id in ("R4", "R8")
        for x in sp.devices
    )

    # 4. Staircase Timer KT1 + Push-Buttons PB-T + Communal Life Safety (FACP/MCP/SND/EXIT)
    db_com = next(b for b in d.din_rail_boards if b.board_id == "DB-COM")
    db_com_slots = [sl for row in db_com.rows for sl in row.slots]
    assert any(sl.code == "KT1" and sl.kind == "timer" for sl in db_com_slots)
    assert any(sl.code == "TWL" and sl.kind == "timer" for sl in db_com_slots)
    assert any(x.device_type == DeviceType.STAIRCASE_PUSHBUTTON for x in sp.devices)
    assert any(x.device_type == DeviceType.FIRE_ALARM_PANEL for x in sp.devices)
    assert any(x.device_type == DeviceType.FIRE_CALL_POINT for x in sp.devices)
    assert any(x.device_type == DeviceType.FIRE_SOUNDER for x in sp.devices)
    assert any(x.device_type == DeviceType.EXIT_SIGN for x in sp.devices)

    # 5. Residential Plant Room gets Cold-Water Booster Pump, NEVER a 22 kW commercial chiller
    assert any(
        c.spec.category == CircuitCategory.WATER_PUMP
        and "cold-water booster" in c.spec.description.lower()
        for c in d.circuits
    )
    assert not any("chiller" in c.spec.description.lower() for c in d.circuits)

    # 6. EU EPBD DB-EV Secondary Board (DLM + EV RCBOs) & Parking IP65/IK08 lighting
    db_ev = next(b for b in d.din_rail_boards if b.board_id == "DB-EV")
    ev_slots = [sl for row in db_ev.rows for sl in row.slots]
    assert any(sl.code == "Q-EV0" for sl in ev_slots)
    assert any(sl.code == "DLM" and sl.kind == "dlm" for sl in ev_slots)
    assert sum(1 for sl in ev_slots if sl.code.startswith("EV")) >= 2
    assert any(x.device_type == DeviceType.EV_SUB_DB for x in sp.devices)
    pilotis_lums = [
        x for x in sp.devices if x.room_id == "R1" and x.device_type == DeviceType.LUMINAIRE
    ]
    assert pilotis_lums and all(x.ip_rating == "IP65" for x in pilotis_lums)

    # 7. EAC Compliance Flags, Riser, Site Plan, EAC Form & BOQ
    flag_codes = {f.code for f in d.review_flags}
    assert "EAC_MULTI_UNIT_CENTRAL_METER_BANK" in flag_codes
    assert "EAC_METER_ROOM_DRY_SEPARATION" in flag_codes
    assert "EN81_20_LIFT_INDEPENDENT_CIRCUITS" in flag_codes
    assert "EPBD_EV_PARKING_AND_EN12464_2" in flag_codes

    riser_svg = render_riser_and_db_svg(res)
    assert "EAC METER BANK" in riser_svg
    assert "DB-EV" in riser_svg
    assert render_riser_and_db_dxf(res) is not None
    assert render_site_plan_dxf(res) is not None

    eac_rows = build_eac_application_rows(res)
    assert any("Central Meter Bank" in r[1] for r in eac_rows)

    boq_text = " ".join(it.description_en for it in d.boq.items)
    assert "EAC Central Multi-Unit Meter Bank" in boq_text
    assert "DB-EV" in boq_text
    assert "EV-Ready Parking Bay Pre-Wiring Duct" in boq_text
    assert "Q-LIFT" in boq_text
    assert "Staircase Time-Lag Relay" in boq_text

    # 8. Greek (EL) Bilingual Parity across E-202, E-204, E-104 & BOQ
    res_el = run_phase2_pipeline(
        model,
        overrides=DesignOverrides(report_language=ReportLanguage.EL),
    )
    riser_el = render_riser_and_db_svg(res_el)
    assert "ΜΕΤΡΗΤΕΣ ΑΗΚ" in riser_el
    e204_el = render_board_designs_svg(res_el)
    assert "ΥΠΟΠΙΝΑΚΑΣ EV (EPBD)" in e204_el or "ΤΜ.722 EV" in e204_el
    site_el = render_site_plan_svg(res_el)
    assert "Κεντρικός Πίνακας Μετρητών ΑΗΚ" in site_el
    boq_el = " ".join(it.description_el for it in res_el.design.boq.items)
    assert "Κεντρικός Πίνακας Μετρητών ΑΗΚ" in boq_el
    assert "Υποπίνακας Φόρτισης EV" in boq_el


def test_module_b_underground_garage_co_jetfan_sump_and_4storey_fire_pump() -> None:
    """Underground garage triggers CO/NO2 jet-fan & sump pump; 4-storey block adds fire booster."""
    rooms = [
        Room(
            id="R1",
            raw_label="ΥΠΟΓΕΙΟ ΓΚΑΡΑΖ / Underground Parking Garage",
            normalized_type=RoomType.UNDERGROUND_GARAGE,
            floor="B1",
            polygon_mm=rect_poly(0.0, 0.0, 14_000.0, 10_000.0),
            area_m2=rect_area_m2(0.0, 0.0, 14_000.0, 10_000.0),  # 140 m² -> 3P CO jet-fan
        ),
        Room(
            id="R2",
            raw_label="ΜΗΧΑΝΟΣΤΑΣΙΟ / Pump Plant Room",
            normalized_type=RoomType.PLANT_ROOM,
            floor="B1",
            polygon_mm=rect_poly(14_000.0, 0.0, 18_000.0, 5_000.0),
            area_m2=20.0,
        ),
        Room(
            id="R3",
            raw_label="ΧΩΡΟΣ ΜΕΤΡΗΤΩΝ ΑΗΚ / EAC Meter Room",
            normalized_type=RoomType.METER_ROOM,
            floor="GF",
            polygon_mm=rect_poly(0.0, 0.0, 4_000.0, 4_000.0),
            area_m2=16.0,
        ),
        Room(
            id="R4",
            raw_label="ΕΙΣΟΔΟΣ / Common Lobby (GF)",
            normalized_type=RoomType.COMMON_LOBBY,
            floor="GF",
            polygon_mm=rect_poly(4_000.0, 0.0, 10_000.0, 4_000.0),
            area_m2=24.0,
        ),
        Room(
            id="R5",
            raw_label="ΚΛΙΜΑΚΟΣΤΑΣΙΟ / Stairwell (1F)",
            normalized_type=RoomType.STAIRWELL,
            floor="1F",
            polygon_mm=rect_poly(4_000.0, 0.0, 8_000.0, 4_000.0),
            area_m2=16.0,
        ),
        Room(
            id="R6",
            raw_label="ΚΛΙΜΑΚΟΣΤΑΣΙΟ / Stairwell (2F)",
            normalized_type=RoomType.STAIRWELL,
            floor="2F",
            polygon_mm=rect_poly(4_000.0, 0.0, 8_000.0, 4_000.0),
            area_m2=16.0,
        ),
    ]
    walls = [
        WallSegment(
            id="W1",
            start=Point2D(x_mm=0.0, y_mm=0.0),
            end=Point2D(x_mm=18_000.0, y_mm=0.0),
            is_exterior=True,
        ),
        WallSegment(
            id="W2",
            start=Point2D(x_mm=18_000.0, y_mm=0.0),
            end=Point2D(x_mm=18_000.0, y_mm=10_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="W3",
            start=Point2D(x_mm=18_000.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=10_000.0),
            is_exterior=True,
        ),
        WallSegment(
            id="W4",
            start=Point2D(x_mm=0.0, y_mm=10_000.0),
            end=Point2D(x_mm=0.0, y_mm=0.0),
            is_exterior=True,
        ),
    ]
    model = BuildingModel(
        project_name="4-Storey Cyprus Apartment Block with Underground Garage",
        building_type=BuildingType.APARTMENT_BLOCK,
        units="mm",
        total_floor_area_m2=sum(r.area_m2 for r in rooms),
        rooms=rooms,
        walls=walls,
        db_anchor=DistributionBoardAnchor(
            id="MDB",
            location_mm=Point2D(x_mm=1_500.0, y_mm=2_000.0),
        ),
    )
    res = run_phase2_pipeline(
        model,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(
                building_height_m=14.0,
                apartment_count=8,
            )
        ),
    )
    d = res.design
    sp = res.spatial

    # 1. CO/NO2 3P Jet-Fan + Sump Pump in Underground Garage
    co_circ = next(
        (c for c in d.circuits if "co/no2" in c.spec.description.lower()), None
    )
    assert co_circ is not None
    assert co_circ.spec.is_three_phase is True
    assert any("sump pump" in c.spec.description.lower() for c in d.circuits)
    assert any(x.device_type == DeviceType.CO_JET_FAN for x in sp.devices)

    # 2. Fire-Fighting Booster & Jockey Pump (4 storeys / >= 12 m)
    fp_circ = next(
        (c for c in d.circuits if "fire-fighting booster" in c.spec.description.lower()), None
    )
    assert fp_circ is not None
    assert fp_circ.spec.is_three_phase is True
    assert fp_circ.breaker_curve.value == "D"

    # 3. Communal-only block (no dwelling rooms) does NOT emit a single-flat solar immersion heater
    assert not any(c.spec.category == CircuitCategory.WATER_HEATER for c in d.circuits)

    # 4. BOQ contains CO/NO2 Jet-Fan kit
    assert any("CO/NO2" in it.description_en for it in d.boq.items)


def test_apartment_block_12_flats_substation_escalation_with_direct_communal_meter() -> None:
    """12-flat block triggers >=150 kVA substation check while keeping M-COM direct-metered."""
    model = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_BLOCK_CYPRUS)
    res = run_phase2_pipeline(
        model,
        overrides=DesignOverrides(
            residential_brief=ResidentialSystemsBrief(
                apartment_count=12,
                apartment_supply_tier="3x40A",
            )
        ),
    )
    eac = res.design.eac_compliance
    bank = eac.eac_meter_bank
    assert bank is not None
    assert bank.flat_count == 12
    assert len(bank.entries) == 13  # 1x M-COM + 12x M-101..M-112
    assert bank.building_coincident_demand_kva >= 150.0
    assert eac.substation_consultation_required is True
    assert not bank.communal_ct_metering
    assert not eac.ct_metering_required
    assert bank.incoming_busbar_rating_a >= 250
    from cyelec.render.sld import render_sld_svg

    sld_svg = render_sld_svg(res.design)
    assert "EAC MULTI-METER BANK" in sld_svg
    assert "EAC METER M-101" in sld_svg
    assert "EAC METER M-COM" in sld_svg

